#!/usr/bin/env python3
"""FR-A5 · 20 例 spike — DeepSeek 产 arch-diagram spec 的可靠性摸底。

Doc B FR-A5 AC: "20 例 spike 跑完，产出一份'DeepSeek 产 spec 一次通过率'数据，
作为 M2 排期输入"。跑法：20 条复杂度递增的需求摘要，逐例走
「LLM 产 spec → schema 预校验 → render --check」，统计 pass@1（首次尝试即
通过）与 pass@3（重试到上限内通过，上限与生产管线一致，见
`diagram_service.MAX_ATTEMPTS`）。

刻意直接复用 `diagram_service.get_spec` / `diagram_service.run_render` 这两个
生产代码路径本身（而不是重新实现一份平行逻辑）——这样 spike 数字反映的就是
生产管线真实会遇到的可靠性，不会因为两份实现悄悄 drift 而失真。

用法（从仓库根目录）：
    python3 backend/scripts/spike_arch_spec.py

读取 DEEPSEEK_API_KEY：优先用已经 export 的环境变量；找不到则尝试从仓库根
目录的 `.env` 读（不依赖 python-dotenv —— 本次迭代批准的新依赖不含它，这里
自己写了一个足够用的 KEY=VALUE 解析器）。也可以设 HERMES_FAKE_LLM=1 跑一次
零网络调用的冒烟自检（这时 pass@1/pass@3 只验证 schema+render 链路本身是否
工作，不代表真实 LLM 可靠性 —— 报告里会显式标注）。

串行跑、每例超时 60s、单例失败（含超时）不中断整体，继续跑下一例。结果打印
到 stdout，并写入 `data/spike-arch-spec-report.md`（`data/` 路径尊重
HERMES_DATA_DIR，与其余持久化产物同规矩）。
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
import tempfile
import time
from dataclasses import dataclass, field
from typing import Optional

# backend/scripts/spike_arch_spec.py -> backend/scripts -> backend -> 仓库根目录
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)


def _load_dotenv_if_present(repo_root: str) -> None:
    """极简 .env 解析（KEY=VALUE，跳过空行/# 注释），只在对应环境变量尚未
    设置时才写入 —— 已 export 的真实环境变量优先级更高。必须在 import
    backend.* 之前调用：agents_service.FAKE 是模块导入时就读 env 算出来的。"""
    path = os.path.join(repo_root, ".env")
    if not os.path.isfile(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key:
                os.environ.setdefault(key, value)


_load_dotenv_if_present(_REPO_ROOT)

from backend import arch_spec_schema, db  # noqa: E402
from backend.diagram_service import MAX_ATTEMPTS, get_spec, run_render  # noqa: E402

# T4 修复：原 60s 包住整个 3-attempt 循环——`diagram_service._SPEC_TIMEOUT_S`
# 单次尝试就给到 120s，3 次顶格加渲染开销轻松超过 60s，之前"②超时"这个
# spike 失败模式的真正来源就是这道墙，不是生产管线本身跑不完。改成
# 3×单次超时+冗余，不再让 harness 自己的墙比被测代码的重试预算还紧。
PER_EXAMPLE_TIMEOUT_S = 420

# 20 例，复杂度大致递增：单用户 CRUD → 多方协作/强一致/多子系统集成。
EXAMPLES: list[dict] = [
    {"id": "e01", "label": "简单待办事项 CRUD 应用",
     "text": "一个单用户待办事项管理应用。用户在网页端创建/编辑/删除/勾选完成待办项，"
             "数据存在关系型数据库里，后端提供 REST API，前端是单页应用。无需登录注册，"
             "无需多用户协作。"},
    {"id": "e02", "label": "个人博客/内容管理系统",
     "text": "一个个人博客系统。作者在后台撰写/编辑 Markdown 文章并发布，读者在前台浏览"
             "文章列表与详情、按标签筛选、留言评论。需要一个简单的对象存储放文章配图，"
             "一个数据库存文章/标签/评论。"},
    {"id": "e03", "label": "短链接生成服务",
     "text": "一个 URL 短链接服务。用户提交长链接生成短码，访问短链接跳转回原始链接，"
             "后台记录点击次数与来源。需要缓存层加速高频短码的跳转查询，数据库持久化"
             "短码映射。"},
    {"id": "e04", "label": "单门店预约系统",
     "text": "一个理发店/诊所类单门店预约系统。顾客在小程序端选时段下单预约，商家在后台"
             "查看当日预约列表、接受/取消预约，系统在预约前发短信提醒。数据库存预约与"
             "顾客信息，短信走第三方短信网关。"},
    {"id": "e05", "label": "基础电商商城（单店铺）",
     "text": "一个单店铺电商网站：商品目录浏览、加入购物车、下单结算、订单查询。需要"
             "商品库、订单库、库存扣减逻辑，支付走第三方支付网关回调，后台有商品/订单"
             "管理界面。"},
    {"id": "e06", "label": "多商户电商市场平台",
     "text": "一个多商户电商市场：多个商户各自入驻开店、上架商品，买家跨店下单，平台"
             "统一收单再按商户结算分账。需要商户中心、买家端、平台运营后台三个前端面，"
             "订单/结算/商户资质审核等多个子系统。"},
    {"id": "e07", "label": "IoT 设备远程管理平台",
     "text": "工业 IoT 设备远程管理平台：现场设备通过 MQTT 上报状态与遥测数据，网关做"
             "协议转换与缓冲，后端消费消息队列写入时序数据库，前端仪表盘实时展示设备"
             "状态并支持下发控制指令，异常状态触发告警通知。"},
    {"id": "e08", "label": "即时通讯/聊天应用",
     "text": "一个即时通讯应用：用户一对一或群组聊天，消息通过 WebSocket 长连接实时"
             "推送，离线消息落库、上线后拉取补齐，支持图片/文件消息，需要在线状态"
             "服务与推送通知服务配合。"},
    {"id": "e09", "label": "视频点播/流媒体平台",
     "text": "一个视频点播平台：创作者上传视频，后端转码成多码率 HLS 切片存对象存储，"
             "CDN 分发播放，前端播放器按网络状况自适应码率；用户端有点赞/收藏/评论/"
             "推荐列表。"},
    {"id": "e10", "label": "社交动态信息流应用",
     "text": "一个社交类应用：用户发布图文动态，关注其他用户后在首页看到关注对象的"
             "动态信息流（按时间/热度排序），支持点赞评论转发，写入量大读取量更大，"
             "信息流需要一层缓存/预计算的 feed 生成服务。"},
    {"id": "e11", "label": "CI/CD 构建流水线工具",
     "text": "一个 CI/CD 平台：代码仓库 push 触发 webhook，调度器把构建任务分发到"
             "一组构建 worker 执行（拉代码/装依赖/跑测试/打包/部署），构建日志实时"
             "流式回传前端，制品存到制品仓库，支持流水线可视化编排。"},
    {"id": "e12", "label": "系统监控与告警平台",
     "text": "一个可观测性平台：各业务服务的 agent 采集指标/日志/链路追踪数据，经"
             "采集管道写入时序数据库与日志存储，规则引擎对指标做阈值/异常检测触发"
             "告警，告警经去重分组后按值班表路由到不同通知渠道，前端提供仪表盘与"
             "告警管理界面。"},
    {"id": "e13", "label": "统一身份认证/SSO 提供方",
     "text": "一个企业级统一身份认证平台：作为 OAuth2/OIDC 提供方，接入多个下游业务"
             "系统做单点登录，管理用户/组织/角色/权限，支持多因子认证，审计所有登录与"
             "授权事件。"},
    {"id": "e14", "label": "银行核心记账/支付系统",
     "text": "一个银行核心记账系统：处理账户开户、转账、支付指令，核心是一个强一致的"
             "复式记账引擎（借贷两条腿），对接清算网关做跨行清算，所有资金变动写不可"
             "篡改的流水，需要对账系统定期核对内外部账本一致性。"},
    {"id": "e15", "label": "电子病历/医疗记录系统",
     "text": "一个医院电子病历系统：医生录入门诊/住院病历，护士录入医嘱执行记录，"
             "系统需要与检验检查系统、药房系统对接获取报告与用药记录，所有数据访问"
             "按角色做严格权限与脱敏控制，留存完整审计日志满足合规要求。"},
    {"id": "e16", "label": "物流供应链追踪平台",
     "text": "一个跨企业物流供应链追踪平台：货物从生产商经多级仓库、承运商运输到"
             "终端客户，每个环节（入库/出库/在途/签收）上报状态事件，平台聚合成一条"
             "端到端的物流轨迹供各参与方查询，涉及仓储系统、运输管理系统、多家承运商"
             "接口的对接集成。"},
    {"id": "e17", "label": "多租户 SaaS 项目管理工具",
     "text": "一个多租户 SaaS 项目管理工具（类似 Jira）：每个租户（企业客户）数据"
             "严格隔离，租户内多用户协作管理项目/看板/工单，提供 Webhook 与开放 API"
             "供第三方集成，按租户订阅套餐做功能与配额限制，需要计量计费系统统计"
             "各租户用量。"},
    {"id": "e18", "label": "推荐引擎系统",
     "text": "一个内容推荐引擎：离线批处理任务从用户行为日志训练协同过滤/内容特征"
             "模型产出候选集，在线服务对候选集做实时重排（结合用户实时上下文特征），"
             "推荐结果经 A/B 实验框架分流评估效果，需要特征存储、模型服务、实验平台"
             "三块协同。"},
    {"id": "e19", "label": "游戏后端与实时匹配系统",
     "text": "一个多人对战游戏后端：玩家登录后进入匹配队列，匹配服务按段位/延迟撮合"
             "对局并分配到一台游戏服务器实例，对局内状态通过 UDP/WebSocket 低延迟"
             "同步，对局结束后战绩写入数据库并更新段位分，需要一套服务器集群的弹性"
             "扩缩容与房间调度。"},
    {"id": "e20", "label": "多 Agent 编排与工具路由平台",
     "text": "一个 AI Agent 编排平台：一个 orchestrator agent 接收任务后拆解并分派"
             "给多个专职 sub-agent（各自挂载不同工具/技能），子任务结果汇总回"
             "orchestrator 做下一步决策；系统还包含一层长短期记忆存储供 agent 检索"
             "历史上下文、一层工具路由/权限网关控制每个 agent 能调用哪些外部工具，"
             "以及一层执行轨迹审计日志。"},
]


@dataclass
class SpikeResult:
    id: str
    label: str
    pass_at_1: bool = False
    pass_at_3: bool = False
    attempts: int = 0
    elapsed_s: float = 0.0
    error: Optional[str] = None
    failure_modes: list = field(default_factory=list)


async def _run_one(example: dict) -> SpikeResult:
    """一例的完整 attempt 循环，与 `diagram_service.generate_arch_diagram_stream`
    的重试契约一致（同一个 MAX_ATTEMPTS、同一套 get_spec/run_render）。

    T4 修复（2026-07 迭代，喂给 sonnet5 的原始故障归因"③解析异常未走重试"）：
    此前 `get_spec(...)` 调用没有包在 per-attempt 的 try/except 里——一旦模型
    输出解析失败（截断/非 JSON），异常会直接冲出整个 `for` 循环，被最外层的
    `except Exception` 捕获并把整例判为 ERROR，attempt 2/3 根本没有机会跑，
    等于对"解析失败"这一种失败模式完全不重试。这与生产代码
    `diagram_service.generate_arch_diagram_stream` 的行为不一致——那边
    `get_spec` 调用本就包在 for 循环内的 try/except 里，解析失败会正常
    `continue` 到下一次尝试。本模块的 docstring 说"与生产管线重试契约一致"，
    实际实现却在这一点上和生产 drift 了——这里补上同样的 per-attempt
    try/except，让 spike 数字反映真实的生产重试行为。"""
    result = SpikeResult(id=example["id"], label=example["label"])
    t0 = time.monotonic()
    feedback = ""
    try:
        for attempt in range(1, MAX_ATTEMPTS + 1):
            result.attempts = attempt
            try:
                spec = await get_spec(example["text"], example["label"], feedback)
            except Exception as exc:
                failures = [f"spec 生成/解析失败：{type(exc).__name__}: {exc}",
                            "你的输出不是完整 JSON（可能被截断），只输出紧凑 JSON，压缩层数/节点数/label 长度，总长度控制在 2500 字符以内"]
                result.failure_modes.append({"attempt": attempt, "stage": "parse", "detail": failures})
                feedback = "；".join(failures)
                continue

            problems = arch_spec_schema.validate_spec(spec)
            if problems:
                result.failure_modes.append({"attempt": attempt, "stage": "schema", "detail": problems})
                feedback = "schema 预校验未通过，请修正后重新输出完整 spec JSON：" + "；".join(problems)
                continue

            outdir = tempfile.mkdtemp(prefix=f"spike-{example['id']}-a{attempt}-")
            spec_path = os.path.join(outdir, "spec.json")
            try:
                with open(spec_path, "w", encoding="utf-8") as f:
                    json.dump(spec, f, ensure_ascii=False)
                try:
                    report = run_render(spec_path, outdir, "arch")
                except Exception as exc:
                    result.failure_modes.append({"attempt": attempt, "stage": "render_crash", "detail": str(exc)})
                    feedback = f"渲染子进程失败：{exc}"
                    continue

                passed = bool(report.get("ok"))
                if passed:
                    if attempt == 1:
                        result.pass_at_1 = True
                    result.pass_at_3 = True
                    break

                failures = [f"{c['name']}: {c.get('detail')}" for c in report.get("checks", [])
                            if c.get("status") == "fail"]
                result.failure_modes.append({"attempt": attempt, "stage": "check", "detail": failures})
                feedback = "render --check 未通过，请修正以下问题后重新产出完整 spec JSON：" + "；".join(failures)
            finally:
                shutil.rmtree(outdir, ignore_errors=True)
    except Exception as exc:
        result.error = f"{type(exc).__name__}: {exc}"
    result.elapsed_s = round(time.monotonic() - t0, 2)
    return result


def _render_report_md(results: list[SpikeResult]) -> str:
    n = len(results)
    pass1 = sum(1 for r in results if r.pass_at_1)
    pass3 = sum(1 for r in results if r.pass_at_3)
    errors = sum(1 for r in results if r.error)
    avg_elapsed = round(sum(r.elapsed_s for r in results) / n, 2) if n else 0.0
    fake_mode = os.environ.get("HERMES_FAKE_LLM", "0") == "1"

    lines = [
        "# FR-A5 Spike：DeepSeek 产 arch-diagram spec 可靠性",
        "",
        f"- 日期：{db.now_iso()}",
        f"- planner model：{os.environ.get('MODEL_PLANNER', 'deepseek-v4-pro')}",
        "- fake 模式：" + (
            "是（HERMES_FAKE_LLM=1，本次数字只验证 schema+render 链路本身是否工作，"
            "不代表真实 LLM 可靠性 —— 重跑前记得清掉这个环境变量）"
            if fake_mode else "否（真实模型调用）"
        ),
        f"- 样例数：{n}",
        f"- **pass@1（一次通过率）：{pass1}/{n}（{round(pass1 / n * 100) if n else 0}%）**",
        f"- **pass@3（重试后通过率，上限 {MAX_ATTEMPTS} 次）：{pass3}/{n}（{round(pass3 / n * 100) if n else 0}%）**",
        f"- 异常（非 schema/check 失败，如超时/网络错误）：{errors}/{n}",
        f"- 平均耗时：{avg_elapsed}s/例",
        "",
        "## 逐例结果",
        "",
        "| # | id | label | pass@1 | pass@3 | attempts | elapsed_s | error |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for i, r in enumerate(results, 1):
        lines.append(
            f"| {i} | {r.id} | {r.label} | {'✓' if r.pass_at_1 else ''} | {'✓' if r.pass_at_3 else ''} | "
            f"{r.attempts} | {r.elapsed_s} | {r.error or ''} |"
        )

    lines += ["", "## 失败模式明细（按例，仅列有失败/异常记录的例）", ""]
    any_failure = False
    for r in results:
        if not r.failure_modes and not r.error:
            continue
        any_failure = True
        lines.append(f"### {r.id} · {r.label}")
        if r.error:
            lines.append(f"- 异常：{r.error}")
        for fm in r.failure_modes:
            detail = fm["detail"]
            detail_str = "；".join(detail) if isinstance(detail, list) else str(detail)
            lines.append(f"- attempt {fm['attempt']}（{fm['stage']}）：{detail_str}")
        lines.append("")
    if not any_failure:
        lines.append("（全部样例首次尝试即通过，无失败记录）")

    return "\n".join(lines)


async def main() -> None:
    fake_mode = os.environ.get("HERMES_FAKE_LLM", "0") == "1"
    print(f"FR-A5 spike：{len(EXAMPLES)} 例，planner model = "
          f"{os.environ.get('MODEL_PLANNER', 'deepseek-v4-pro')}"
          + ("（HERMES_FAKE_LLM=1，冒烟自检模式）" if fake_mode else ""))

    results: list[SpikeResult] = []
    for i, example in enumerate(EXAMPLES, 1):
        print(f"[{i}/{len(EXAMPLES)}] {example['id']} · {example['label']} … ", end="", flush=True)
        try:
            result = await asyncio.wait_for(_run_one(example), timeout=PER_EXAMPLE_TIMEOUT_S)
        except asyncio.TimeoutError:
            result = SpikeResult(id=example["id"], label=example["label"],
                                  error=f"超时（>{PER_EXAMPLE_TIMEOUT_S}s）", elapsed_s=float(PER_EXAMPLE_TIMEOUT_S))
        results.append(result)
        status = "pass@1" if result.pass_at_1 else ("pass@3(重试后)" if result.pass_at_3 else
                                                      ("ERROR" if result.error else "FAIL"))
        print(f"{status} · {result.attempts} 次尝试 · {result.elapsed_s}s" + (f" · {result.error}" if result.error else ""))

    report_md = _render_report_md(results)
    print("\n" + "=" * 72)
    print(report_md)

    os.makedirs(db.DATA_DIR, exist_ok=True)
    report_path = os.path.join(db.DATA_DIR, "spike-arch-spec-report.md")
    with open(report_path, "w", encoding="utf-8") as f:
        f.write(report_md)
    print(f"\n报告已写入：{report_path}")


if __name__ == "__main__":
    asyncio.run(main())
