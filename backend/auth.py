"""FR-B4 · JWT auth + multi-tenant request context — stdlib only (no PyJWT).

Doc B FR-B4: "认证方案 MVP 用 JWT：token 里带 tenant_id 与 role，后端每次请求
解码后作为查询过滤条件的强制来源（不是前端传什么就信什么）". This module is
the single place that (a) mints/verifies tokens, (b) hashes/verifies
passwords, (c) resolves a request's `Ctx` (tenant + user + role identity).

**显式设计假设（M5 打底范围，不是疏漏）**：默认租户（`db.DEFAULT_TENANT_ID` /
`fenghuang-tech`）在无 token 或 token 失效时永远回退为可用身份（Admin 角色）
——这是刻意保留的免登录演示体验（Doc A/B 的 Live Pipeline 一直是"打开即用"，
这次迭代不能砸了这个体验）。真正的隔离边界落在"租户 2 及以后"：这些租户的
数据只能通过一个有效 token 访问，token 无效时只会看到默认租户自己的数据，
不会看到任何其他租户的数据。默认租户的 admin 用户（id=1）本身没有
`password_hash`（迁移后为 NULL）——`verify_password` 对 NULL hash 恒返回
False，所以默认租户无法被"显式登录"，只能通过无 token 回退访问，这是
故意的（防止有人用一个万能密码登进默认租户，同时又不破坏免登录体验）。

JWT：手写 HS256（header.payload.signature，base64url 无填充），密钥是启动
时生成一次、落盘复用的 64 字节随机值（`data/secret.key`，0600），不是环境变量
——本地单机产品，落盘密钥足够，换环境重新生成即视为全体 token 失效（可接受，
MVP 无跨机器共享 token 的需求）。

密码哈希：`hashlib.pbkdf2_hmac`（stdlib）+ `secrets` 随机盐，600000 轮
（对齐 2023+ OWASP PBKDF2-SHA256 建议量级），格式
`pbkdf2_sha256$<iterations>$<salt_b64>$<hash_b64>`，不依赖任何第三方哈希库。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import stat
import threading
import time
from dataclasses import dataclass
from typing import Optional

from fastapi import HTTPException, Request

from . import db

TOKEN_TTL_SECONDS = 7 * 24 * 3600  # 7 天，Doc B FR-B4："token 过期与刷新机制…留到 M5 设计阶段细化"——本期只锁 7 天固定有效期，不做刷新
SLUG_PATTERN = re.compile(r"^[a-z0-9-]{3,24}$")
VALID_ROLES = ("Admin", "Engineer", "Reviewer", "Viewer")

_PBKDF2_ALGO_TAG = "pbkdf2_sha256"
_PBKDF2_ITERATIONS = 600_000

_SECRET_LOCK = threading.Lock()
_secret_cache: Optional[bytes] = None


# --------------------------------------------------------------------------
# Secret key — generated once, persisted to data/secret.key (0600)
# --------------------------------------------------------------------------

def _secret_path() -> str:
    return os.path.join(db.DATA_DIR, "secret.key")


def get_secret() -> bytes:
    global _secret_cache
    if _secret_cache is not None:
        return _secret_cache
    with _SECRET_LOCK:
        if _secret_cache is not None:
            return _secret_cache
        os.makedirs(db.DATA_DIR, exist_ok=True)
        path = _secret_path()
        try:
            # O_CREAT|O_EXCL: atomically create-or-fail so two racing workers
            # at cold start can't each mint a different secret.
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            try:
                secret = secrets.token_bytes(64)
                os.write(fd, secret)
            finally:
                os.close(fd)
        except FileExistsError:
            with open(path, "rb") as f:
                secret = f.read()
        # Belt-and-suspenders: enforce 0600 even if the file pre-existed with
        # looser perms (e.g. copied in from elsewhere).
        try:
            os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
        except OSError:
            pass
        _secret_cache = secret
        return secret


# --------------------------------------------------------------------------
# JWT — stdlib HS256
# --------------------------------------------------------------------------

def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(s: str) -> bytes:
    pad = "=" * (-len(s) % 4)
    return base64.urlsafe_b64decode(s + pad)


def create_token(payload: dict) -> str:
    header = {"alg": "HS256", "typ": "JWT"}
    header_b64 = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    payload_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    sig = hmac.new(get_secret(), signing_input, hashlib.sha256).digest()
    return f"{header_b64}.{payload_b64}.{_b64url_encode(sig)}"


def decode_token(token: str) -> Optional[dict]:
    """Returns the payload dict if signature valid and not expired, else
    None. Never raises — every failure mode (malformed, bad signature,
    expired, non-JSON payload) is treated identically by callers: fall back
    to the default-tenant Ctx."""
    if not token or token.count(".") != 2:
        return None
    header_b64, payload_b64, sig_b64 = token.split(".")
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    try:
        actual_sig = _b64url_decode(sig_b64)
    except Exception:
        return None
    expected_sig = hmac.new(get_secret(), signing_input, hashlib.sha256).digest()
    if not hmac.compare_digest(expected_sig, actual_sig):
        return None
    try:
        payload = json.loads(_b64url_decode(payload_b64))
    except Exception:
        return None
    exp = payload.get("exp")
    if isinstance(exp, (int, float)) and time.time() > exp:
        return None
    return payload


def make_user_token(*, tenant_id: int, user_id: int, role: str, slug: str) -> str:
    now = int(time.time())
    return create_token({
        "tenant_id": tenant_id, "user_id": user_id, "role": role, "slug": slug,
        "iat": now, "exp": now + TOKEN_TTL_SECONDS,
    })


# --------------------------------------------------------------------------
# Password hashing — stdlib pbkdf2_hmac
# --------------------------------------------------------------------------

def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _PBKDF2_ITERATIONS)
    return f"{_PBKDF2_ALGO_TAG}${_PBKDF2_ITERATIONS}${base64.b64encode(salt).decode('ascii')}${base64.b64encode(dk).decode('ascii')}"


def verify_password(password: str, stored_hash: Optional[str]) -> bool:
    """False for any malformed/missing hash — including the default
    tenant's admin user, whose `password_hash` is NULL post-migration (see
    module docstring: intentionally un-loginable)."""
    if not stored_hash:
        return False
    try:
        algo, iterations_s, salt_b64, hash_b64 = stored_hash.split("$")
        if algo != _PBKDF2_ALGO_TAG:
            return False
        iterations = int(iterations_s)
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(hash_b64)
    except (ValueError, TypeError):
        return False
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return hmac.compare_digest(dk, expected)


# --------------------------------------------------------------------------
# Request context
# --------------------------------------------------------------------------

@dataclass
class Ctx:
    tenant_id: int
    tenant_slug: str
    tenant_name: str
    user_id: int
    user_name: str
    role: str
    authenticated: bool

    def tenant_dict(self) -> dict:
        return {"id": self.tenant_id, "slug": self.tenant_slug, "name": self.tenant_name}

    def user_dict(self) -> dict:
        return {"id": self.user_id, "name": self.user_name, "role": self.role}


def _default_ctx() -> Ctx:
    return Ctx(
        tenant_id=db.DEFAULT_TENANT_ID, tenant_slug=db.DEFAULT_TENANT_SLUG, tenant_name="凤凰科技",
        user_id=db.DEFAULT_USER_ID, user_name="owner", role="Admin", authenticated=False,
    )


_COOKIE_NAME = "hermes_token"


def _extract_token(request: Request) -> Optional[str]:
    """`Authorization: Bearer` header first; falls back to the
    `hermes_token` cookie when absent. The cookie fallback exists for
    browser navigations that don't carry custom headers — `<a href
    download>` (MD/PNG/PDF downloads, `/print`, `/pdf`) — where a tenant-2+
    user would otherwise silently fall back to the default tenant and hit a
    404 on their own artifact. This module never sets the cookie (no
    `Set-Cookie` on login/register responses) — the frontend owns writing a
    non-HttpOnly cookie with the same JWT it already gets back from
    login/register; this is read-only here. Deliberately **no** query-
    string token support: credentials in a URL end up in browser history
    and server access logs."""
    authz = request.headers.get("Authorization", "")
    if authz.startswith("Bearer "):
        token = authz[len("Bearer "):].strip()
        if token:
            return token
    cookie_token = request.cookies.get(_COOKIE_NAME)
    return cookie_token.strip() if cookie_token else None


def get_ctx(request: Request) -> Ctx:
    """FastAPI dependency. Trusts a cryptographically-valid token's claims
    directly (Doc B FR-B4: "解码后作为查询过滤条件的强制来源") — no extra DB
    round-trip to re-verify tenant/user still exist, since nothing in this
    iteration ever renames/deletes a tenant or changes a user's role after
    creation. Any decode failure (missing header/cookie, malformed token,
    bad signature, expired) falls back to the default-tenant identity
    rather than erroring the request — every route stays usable without a
    token, per the "免登录演示体验是保留项" design assumption above."""
    token = _extract_token(request)
    if token:
        payload = decode_token(token)
        if payload is not None:
            try:
                return Ctx(
                    tenant_id=int(payload["tenant_id"]), tenant_slug=str(payload["slug"]),
                    tenant_name=payload.get("tenant_name") or str(payload["slug"]),
                    user_id=int(payload["user_id"]), user_name=payload.get("user_name") or "",
                    role=str(payload["role"]), authenticated=True,
                )
            except (KeyError, ValueError, TypeError):
                pass  # malformed claims → fall through to default
    if os.getenv("HERMES_REQUIRE_AUTH", "0") == "1":
        raise HTTPException(status_code=401, detail="Authentication required")
    return _default_ctx()


# --------------------------------------------------------------------------
# RBAC — endpoint-specific allow-lists (Doc B FR-B4 + task RBAC matrix,
# Settings mock 权威 for the base shape; Admin/Engineer/Reviewer/Viewer).
# Each route calls `forbid(ctx, {"Admin", "Engineer"})`; a non-None return
# is a ready-to-return JSONResponse.
# --------------------------------------------------------------------------

def forbid(ctx: Ctx, allowed_roles: set) -> Optional[dict]:
    """Returns a 403 payload dict if ctx.role isn't in allowed_roles, else
    None. Kept as a plain dict (not JSONResponse) so callers can decide
    status_code inline, consistent with the rest of app.py's route bodies
    (they all build JSONResponse at the return site, not deep in a helper)."""
    if ctx.role in allowed_roles:
        return None
    return {"error": "forbidden", "required_role": sorted(allowed_roles)}


# --------------------------------------------------------------------------
# Register / login — business logic lives here (thin DB CRUD in db.py)
# --------------------------------------------------------------------------

def register_tenant(*, tenant_name: str, slug: str, admin_name: str, password: str) -> tuple[int, dict]:
    tenant_name = (tenant_name or "").strip()
    slug = (slug or "").strip().lower()
    admin_name = (admin_name or "").strip()
    if not tenant_name or not admin_name or not password:
        return 400, {"error": "missing_fields"}
    if not SLUG_PATTERN.match(slug):
        return 400, {"error": "invalid_slug", "message": "slug 必须是 3-24 位小写字母/数字/连字符"}
    if db.get_tenant_by_slug(slug) is not None:
        return 409, {"error": "slug_taken"}

    tenant_id = db.insert_tenant(slug=slug, name=tenant_name)
    user_id = db.insert_user(tenant_id=tenant_id, name=admin_name, role="Admin",
                              password_hash=hash_password(password))
    token = make_user_token(tenant_id=tenant_id, user_id=user_id, role="Admin", slug=slug)
    return 200, {
        "token": token,
        "tenant": {"id": tenant_id, "slug": slug, "name": tenant_name},
        "user": {"id": user_id, "name": admin_name, "role": "Admin"},
        "authenticated": True,
    }


def login(*, slug: str, name: str, password: str) -> tuple[int, dict]:
    slug = (slug or "").strip().lower()
    name = (name or "").strip()
    tenant = db.get_tenant_by_slug(slug)
    if tenant is None:
        return 401, {"error": "invalid_credentials"}
    user = db.get_user_by_tenant_and_name(tenant["id"], name)
    if user is None or not verify_password(password or "", user["password_hash"]):
        return 401, {"error": "invalid_credentials"}
    token = make_user_token(tenant_id=tenant["id"], user_id=user["id"], role=user["role"], slug=slug)
    return 200, {
        "token": token,
        "tenant": {"id": tenant["id"], "slug": tenant["slug"], "name": tenant["name"]},
        "user": {"id": user["id"], "name": user["name"], "role": user["role"]},
        "authenticated": True,
    }


def me_payload(ctx: Ctx) -> dict:
    # Display the current organization name even for an existing login or a local demo.
    # Identity, permissions and tenant boundaries continue to come from the original context.
    tenant = ctx.tenant_dict()
    row = db.get_tenant(ctx.tenant_id)
    if row and row["slug"] == ctx.tenant_slug:
        tenant["name"] = row["name"]
    return {
        "tenant": tenant,
        "user": ctx.user_dict(),
        "role": ctx.role,
        "authenticated": ctx.authenticated,
    }
