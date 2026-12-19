// Harness Console — main app
// Three-pane enterprise console: Agent rail | Workflow + Chat | Memory & Skills inspector

const { useState, useEffect, useRef, useMemo, useCallback } = React;

// ─── T1: unified auth fetch wrapper ──────────────────────────────────────
// Every prototype/*.jsx file loads as a sequential <script> sharing one
// window (no module system), so this is defined once here (components.jsx
// loads 3rd — before projects-view/settings-view/agents-view/market-view/
// app.jsx) and consumed as a bare global everywhere else. Single place that
// (a) attaches a saved bearer token to every /api/ call and (b) reacts to a
// 401 by clearing it — no per-call-site duplication.
const HZ_TOKEN_KEY = 'hermes_token';
function hzGetToken() {
  try { return localStorage.getItem(HZ_TOKEN_KEY); } catch (e) { return null; }
}
function hzSetToken(token) {
  try {
    if (token) localStorage.setItem(HZ_TOKEN_KEY, token);
    else localStorage.removeItem(HZ_TOKEN_KEY);
  } catch (e) { /* localStorage unavailable — best effort only */ }
  // Same-origin cookie mirror: <a download> navigations can't carry an
  // Authorization header, so the backend also accepts this cookie as a
  // fallback on those routes. It stays in lockstep with the localStorage
  // token because every path that touches the token (login success, logout,
  // hzFetch's 401 clear) funnels through this one setter. The token is never
  // appended to any URL.
  try {
    document.cookie = token
      ? HZ_TOKEN_KEY + '=' + token + '; path=/; SameSite=Lax'
      : HZ_TOKEN_KEY + '=; path=/; Max-Age=0';
  } catch (e) { /* cookie write unavailable — header auth still works */ }
}
const hz401Listeners = new Set();
// Subscribe to "our session just got rejected" (401 while we HAD a token
// attached). Returns an unsubscribe fn — mirrors the effect-cleanup pattern
// used elsewhere in this file (see event-listener effects below).
function hzOn401(fn) { hz401Listeners.add(fn); return () => hz401Listeners.delete(fn); }
async function hzFetch(url, opts) {
  opts = opts || {};
  const token = hzGetToken();
  const headers = Object.assign({}, opts.headers || {});
  if (token) headers['Authorization'] = 'Bearer ' + token;
  const resp = await fetch(url, Object.assign({}, opts, { headers }));
  // Only react when WE attached a token and it got rejected (session
  // expired/invalid) — an anonymous 401 on a call nobody expected to be
  // authorized for shouldn't wipe state or pop a "please log in again"
  // toast; the caller's own error handling covers that case. Guarding on
  // `token` here is also what keeps this from looping: once cleared, later
  // 401s have no token to react to.
  if (resp.status === 401 && token) {
    hzSetToken(null);
    hz401Listeners.forEach((fn) => { try { fn(); } catch (e) {} });
  }
  return resp;
}

// ─── T5: centralized RBAC gate — one lookup table, no scattered ternaries ──
// Admin: 全部 | Engineer: 创建/删除/发布/下单/触发 Skill 进化，不可核准订单 |
// Reviewer: 只读+审计 | Viewer: 纯只读 (also can't run pipelines on the live page).
// evolve_skill (Wave 3, FR-D4): gates the Skill Library "触发进化" action —
// same tier as `publish` (Admin/Engineer only), given its own key per Doc D's
// explicit "hzCan('evolve_skill') 门控" wording rather than overloading `publish`.
const HZ_ROLE_PERMS = {
  Admin:    { create: true,  delete: true,  publish: true,  order_create: true,  order_manage: true,  pipeline_run: true, evolve_skill: true },
  Engineer: { create: true,  delete: true,  publish: true,  order_create: true,  order_manage: false, pipeline_run: true, evolve_skill: true },
  Reviewer: { create: false, delete: false, publish: false, order_create: false, order_manage: false, pipeline_run: true, evolve_skill: false },
  Viewer:   { create: false, delete: false, publish: false, order_create: false, order_manage: false, pipeline_run: false, evolve_skill: false },
};
function hzCan(role, action) {
  const perms = HZ_ROLE_PERMS[role] || HZ_ROLE_PERMS.Viewer;
  return !!perms[action];
}

// Wave 3 (FR-D2): demoSpeed/showWorkflow dropped — they only tuned the retired
// DEMO_SCRIPT playback speed and the retired Workflow strip's visibility (see
// the AgentRail/Workflow/Chat/Inspector retirement note further down this
// file). Console has no scripted-demo surface left to tune, so the Tweaks
// panel's "Demo" section is removed too (see app.jsx) — keeping these two
// keys around would just persist dead controls.
const TWEAK_DEFAULTS = /*EDITMODE-BEGIN*/{
  "theme": "light",
  "accent": "#C77A2E"
}/*EDITMODE-END*/;

// ─── glyph color helpers ────────────────────────────────────────────────
// AgentGlyph itself retired with AgentRail/Workflow/Chat (its only
// consumers) — see the retirement note below.

// ─── T2: Header tenant switcher — chip + dropdown + login/register modals ──
function TenantRoleBadge({ role }) {
  const cls = role === 'Admin' ? 'admin' : role === 'Engineer' ? 'engineer' : role === 'Reviewer' ? 'reviewer' : 'viewer';
  return <span className={`tn-role-badge ${cls}`}>{role || '—'}</span>;
}

// Shared shell for the login / register-tenant forms — same modal chrome
// (.hz-modal-*) that MarketView's "new version" modal also uses, so the two
// visually match without either file importing from the other.
function TenantAuthModal({ mode, onClose, onSuccess }) {
  const isRegister = mode === 'register';
  const [slug, setSlug] = useState('');
  const [name, setName] = useState(''); // register: 管理员名 · login: 用户名
  const [tenantName, setTenantName] = useState('');
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const slugValid = /^[a-z0-9-]{3,24}$/.test(slug);
  const slugTouched = slug.length > 0;

  async function submit() {
    if (busy) return;
    setError('');
    if (isRegister) {
      if (!tenantName.trim() || !slugValid || !name.trim() || !password) {
        setError('请完整填写各项；slug 需 3-24 位小写字母 / 数字 / 短横线');
        return;
      }
    } else if (!slug.trim() || !name.trim() || !password) {
      setError('请填写租户 slug、用户名与口令');
      return;
    }
    setBusy(true);
    try {
      const url = isRegister ? '/api/auth/register-tenant' : '/api/auth/login';
      const body = isRegister
        ? { tenant_name: tenantName.trim(), slug: slug.trim(), admin_name: name.trim(), password }
        : { slug: slug.trim(), name: name.trim(), password };
      const resp = await hzFetch(url, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      if (resp.status === 409) { setError('该 slug 已被占用，换一个试试'); setBusy(false); return; }
      if (resp.status === 401) { setError('用户名或口令不正确'); setBusy(false); return; }
      if (!resp.ok) { setError('操作失败：HTTP ' + resp.status); setBusy(false); return; }
      const j = await resp.json();
      if (!j || !j.token) { setError('响应异常：缺少 token'); setBusy(false); return; }
      hzSetToken(j.token);
      setBusy(false);
      onSuccess();
    } catch (e) {
      setBusy(false);
      setError('网络错误：' + (e?.message || '未知'));
    }
  }

  return (
    <div className="hz-modal-overlay" onClick={onClose}>
      <div className="hz-modal" onClick={(e) => e.stopPropagation()}>
        <div className="hz-modal-head">
          <span className="hz-modal-title">{isRegister ? '新建租户' : '登录'}</span>
          <div className="hz-modal-spacer" />
          <button className="hz-modal-close" onClick={onClose} aria-label="关闭">✕</button>
        </div>
        <div className="hz-modal-body">
          {isRegister && (
            <div className="hz-field">
              <label>租户名</label>
              <input value={tenantName} onChange={(e) => setTenantName(e.target.value)} placeholder="输入组织名称" />
            </div>
          )}
          <div className="hz-field">
            <label>Slug{isRegister ? '' : '（租户标识）'}</label>
            <input value={slug} onChange={(e) => setSlug(e.target.value.toLowerCase())} placeholder="fenghuang-tech"
                   onKeyDown={(e) => { if (e.key === 'Enter' && !isRegister) submit(); }} />
            {isRegister && slugTouched && (
              <div className={`hz-hint ${slugValid ? 'ok' : 'bad'}`}>
                {slugValid ? '✓ 格式正确' : '需 3-24 位小写字母 / 数字 / 短横线'}
              </div>
            )}
          </div>
          <div className="hz-field">
            <label>{isRegister ? '管理员名' : '用户名'}</label>
            <input value={name} onChange={(e) => setName(e.target.value)} placeholder="Admin" />
          </div>
          <div className="hz-field">
            <label>口令</label>
            <input type="password" value={password} onChange={(e) => setPassword(e.target.value)}
                   onKeyDown={(e) => { if (e.key === 'Enter') submit(); }} />
          </div>
          {error && <div className="hz-error">{error}</div>}
        </div>
        <div className="hz-modal-actions">
          <button className="hdr-btn" onClick={onClose} disabled={busy}>取消</button>
          <button className="hdr-btn primary" onClick={submit} disabled={busy}>
            {busy ? '处理中…' : (isRegister ? '创建租户' : '登录')}
          </button>
        </div>
      </div>
    </div>
  );
}

// project.workspace used to be a static breadcrumb span (hardcoded
// 'fenghuang-tech', click → back to Projects). It's now this dynamic chip
// fed by `me.tenant`; the equivalent "back to Projects" navigation still
// exists via NavRail's own Projects icon, so nothing is actually lost.
function TenantChip({ me, onAuthChanged }) {
  const [open, setOpen] = useState(false);
  const [modal, setModal] = useState(null); // null | 'login' | 'register'
  const wrapRef = useRef(null);

  useEffect(() => {
    if (!open) return undefined;
    function onDocClick(e) {
      if (wrapRef.current && !wrapRef.current.contains(e.target)) setOpen(false);
    }
    document.addEventListener('mousedown', onDocClick);
    return () => document.removeEventListener('mousedown', onDocClick);
  }, [open]);

  const authed = !!(me && me.authenticated);
  const tenantLabel = (me && me.tenant && (me.tenant.name || me.tenant.slug)) || 'fenghuang-tech';

  function logout() {
    hzSetToken(null);
    setOpen(false);
    onAuthChanged?.();
  }
  function onAuthSuccess() {
    setModal(null);
    setOpen(false);
    onAuthChanged?.();
  }

  return (
    <div className="tn-chip-wrap" ref={wrapRef}>
      <button type="button" className="tn-chip" onClick={() => setOpen((v) => !v)}>
        <span className="tn-chip-name">{tenantLabel}</span>
        <span className="tn-chip-caret">▾</span>
      </button>
      {open && (
        <div className="tn-dropdown">
          {authed ? (
            <>
              <div className="tn-dropdown-info">
                <div className="tn-dropdown-tenant">{tenantLabel}</div>
                <div className="tn-dropdown-user">
                  {me.user?.name || '—'} <TenantRoleBadge role={me.role} />
                </div>
              </div>
              <button className="tn-dropdown-item" onClick={logout}>登出</button>
            </>
          ) : (
            <>
              <div className="tn-dropdown-info">
                <div className="tn-dropdown-tenant">默认租户 · 未登录</div>
              </div>
              <button className="tn-dropdown-item" onClick={() => { setModal('login'); setOpen(false); }}>登录</button>
              <button className="tn-dropdown-item" onClick={() => { setModal('register'); setOpen(false); }}>新建租户</button>
            </>
          )}
        </div>
      )}
      {modal && <TenantAuthModal mode={modal} onClose={() => setModal(null)} onSuccess={onAuthSuccess} />}
    </div>
  );
}

// ─── Header ─────────────────────────────────────────────────────────────
// Wave 3 (FR-D2): dropped `runState`/`onRun`/`onReset` + the 启动/中断/重置
// buttons. Those controlled the retired DEMO_SCRIPT pipeline simulation
// (app.jsx's old runPipeline()) — with Chat/Workflow gone there's nothing
// left in Console for them to visibly drive, and keeping a "▶ 启动 Pipeline"
// button that silently did nothing would be worse than removing it. Real
// pipelines still run from the Live Pipeline page (`/`); Console is now a
// read-only monitor. The RUN·IDLE pill is "wired to real" per Doc D FR-D2:
// `monitorActive` reflects GET /api/monitor's running_run (owned by app.jsx's
// polling effect), not any local demo state.
function Header({ project, view, onBackToProjects, theme, onToggleTheme, me, onAuthChanged, monitorActive }) {
  const label = monitorActive ? 'ACTIVE' : 'IDLE';
  return (
    <header className="hdr">
      <div className="hdr-brand">
        <div className="hdr-logo">H</div>
        <div className="hdr-title">Harness Console<span className="v">v0.7.3</span></div>
      </div>
      <nav className="pagenav">
        <a className="pn" href="/">Live Pipeline</a>
        <a className="pn active" href="/console/">控制台</a>
      </nav>
      <div className="hdr-crumbs">
        <TenantChip me={me} onAuthChanged={onAuthChanged} />
        <span className="sep">/</span>
        <span className="cur">{project.name}</span>
      </div>
      <div className="hdr-spacer" />
      <div className={`hdr-run ${monitorActive ? 'running' : ''}`} title="实时反映 GET /api/monitor 的 running_run">
        <span className="dot" />
        <span>RUN · {label}</span>
      </div>
      {/* T5: theme toggle — reuses app.jsx's existing t.theme/setTweak('theme', v)
          chain via the onToggleTheme callback; no parallel state here. */}
      <button
        className="hdr-theme-toggle"
        onClick={onToggleTheme}
        title="切换深色/浅色"
        aria-label="切换深色/浅色"
      >
        {theme === 'dark' ? '☀️' : '🌙'}
      </button>
    </header>
  );
}

// ─── Shared: lightweight line-based markdown renderer ────────────────────
// T2 (Console artifact feed) and T3 (Skill Library content_md) both need to
// render server-authored markdown inside a React modal. Two prior-art
// implementations exist: backend/static/live.html's renderMarkdownLite
// (vanilla DOM, fenced-code + heading + list aware) and agents-view.jsx's
// MdViewerModal (React, per-line heading/rule/kv classification). live.html
// is a *separate* HTML document with its own script scope (no module system
// bridges it to this SPA), so it can't be imported here — only the React-side
// approach is reachable. Rather than duplicate agents-view.jsx's inline JSX,
// this extracts that same per-line classification into one shared component
// so both consumers (ConsoleMonitor's artifact modal, SkillLibraryView's
// detail drawer) render identically. Deliberately not fence-aware (unlike
// live.html's version) — content_md / doc artifacts here are short
// server-authored text, not documents with embedded code blocks or mermaid.
function MdLite({ text }) {
  const lines = String(text == null ? '' : text).split('\n');
  return (
    <div className="md-lite">
      {lines.map((l, i) => {
        const trimmed = l.trim();
        let cls = '';
        if (trimmed === '---' || trimmed === '***') cls = 'rule';
        else if (l.startsWith('### ')) cls = 'h3';
        else if (l.startsWith('## ')) cls = 'h2';
        else if (l.startsWith('# ')) cls = 'h1';
        else if (/^\s*[-*]\s+/.test(l)) cls = 'li';
        else if (/^[a-zA-Z_][a-zA-Z0-9_-]*:/.test(l)) cls = 'kv';
        return <div className={`md-ln ${cls}`} key={i}>{cls === 'rule' ? '' : (l || ' ')}</div>;
      })}
    </div>
  );
}

// ─── RETIRED (Wave 3, FR-D2) — DEMO_SCRIPT-driven Console UI ─────────────
// AgentGlyph / AgentRail / Workflow / Chat / MemoryInspector / SkillsInspector
// / Inspector formed the old Console view: a three-pane "Agent rail | Pipeline
// strip + scripted chat | Memory & Skills inspector" that played back
// window.DEMO_SCRIPT on a timer (app.jsx's runPipeline()) rather than showing
// anything real. Doc D FR-D2 retires this wholesale in favor of ConsoleMonitor
// below, a real-data dashboard driven by GET /api/monitor (running_run /
// recent_runs / recent_artifacts / recent_audit / usage). Kept here
// commented-out (not deleted) for reference/rollback, same convention as
// data.js's retired window.PROJECTS / window.DEMO_SCRIPT / window.MEMORY_LAYERS
// / window.SKILLS_BY_AGENT blocks. Grep-confirmed zero remaining consumers
// (app.jsx no longer renders any of these; the final Object.assign(window,…)
// at the bottom of this file no longer exports them).
//
// function AgentGlyph({ agent }) {
//   return (
//     <span className="agent-glyph" style={{ background: agent.color }}>
//       {agent.code.split('-')[0]}
//     </span>
//   );
// }
//
// // ─── Recent-runs formatting helpers (T2, FR-A6) ──────────────────────────
// function arDuration(r) {
//   if (r && r.started_at && r.finished_at) {
//     const ms = new Date(r.finished_at) - new Date(r.started_at);
//     if (isFinite(ms) && ms >= 0) {
//       const s = Math.round(ms / 1000);
//       const m = Math.floor(s / 60);
//       return m > 0 ? `${m}m${String(s % 60).padStart(2, '0')}s` : `${s}s`;
//     }
//   }
//   return null;
// }
// function arLabel(r) {
//   const id = r && r.id != null ? '#' + r.id : '';
//   const idea = (r && (r.idea_text || r.idea || r.title)) || '';
//   const short = idea.length > 14 ? idea.slice(0, 14) + '…' : idea;
//   return [id, short].filter(Boolean).join(' ') || '(无标题)';
// }
// function arStatusText(r) {
//   const s = (r && r.status) || '';
//   const dur = arDuration(r);
//   if (s === 'done' || s === '已完成') return dur ? `✓ ${dur}` : '✓';
//   if (s === 'error' || s === 'failed') return '✗ 失败';
//   if (s === 'running' || s === '进行中') return '● 运行中';
//   return s || '—';
// }
//
// // ─── Left rail — agent list ─────────────────────────────────────────────
// function AgentRail({ agents, activeId, runningId, completed, onSelect, recentRuns = [] }) {
//   return (
//     <aside className="rail">
//       <div className="rail-section">
//         <h4>Agents <span className="count">{agents.length}</span></h4>
//         {agents.map((a) => {
//           const isActive = a.id === activeId;
//           const isRunning = a.id === runningId;
//           const isDone = completed.has(a.id);
//           const status = isRunning ? 'running' : isDone ? 'done' : 'ready';
//           return (
//             <div
//               key={a.id}
//               className={`agent-card ${isActive ? 'active' : ''} ${isRunning ? 'running' : ''}`}
//               onClick={() => onSelect(a.id)}
//             >
//               <div className="agent-card-row">
//                 <AgentGlyph agent={a} />
//                 <span className="agent-name">{a.name}</span>
//                 <span className={`agent-status ${status}`}>
//                   {status === 'running' ? '运行中' : status === 'done' ? '已完成' : '就绪'}
//                 </span>
//               </div>
//               <div className="agent-meta">
//                 <span><b>{a.skills}</b> skills</span>
//                 <span><b>{a.runs}</b> runs</span>
//                 <span style={{ flex: 1, textAlign: 'right' }}>{a.code}</span>
//               </div>
//             </div>
//           );
//         })}
//       </div>
//
//       <div className="rail-spacer" />
//
//       <div className="rail-runs">
//         <h4 style={{ margin: '0 0 8px', color: 'var(--muted)', fontSize: 10, fontWeight: 600, letterSpacing: '0.08em', textTransform: 'uppercase' }}>
//           Recent runs
//         </h4>
//         {recentRuns.length === 0 ? (
//           <div className="run-item"><span style={{ color: 'var(--muted)' }}>暂无历史 run</span></div>
//         ) : (
//           recentRuns.slice(0, 6).map((r, i) => (
//             <div className="run-item" key={r && r.id != null ? r.id : i}>
//               <span>{arLabel(r)}</span>
//               <span className={(r && (r.status === 'done' || r.status === '已完成')) ? 'ok' : ''}>{arStatusText(r)}</span>
//             </div>
//           ))
//         )}
//       </div>
//     </aside>
//   );
// }
//
// // ─── Workflow strip ─────────────────────────────────────────────────────
// function Workflow({ agents, runningId, completed, activeId, onSelect, runState }) {
//   return (
//     <section className="wf">
//       <div className="wf-bg" />
//       <div className="wf-head">
//         <h3>Pipeline · 实时流转</h3>
//         <div className="legend">
//           <span><i style={{ background: 'var(--muted)' }} /> idle</span>
//           <span><i style={{ background: 'var(--accent)' }} /> running</span>
//           <span><i style={{ background: 'var(--green)' }} /> done</span>
//         </div>
//       </div>
//
//       <div className="wf-canvas">
//         {agents.map((a, i) => {
//           const isRunning = a.id === runningId;
//           const isDone = completed.has(a.id);
//           const isActive = a.id === activeId;
//           const cls = isRunning ? 'running' : isDone ? 'done' : (runState === 'idle' ? 'idle' : 'idle');
//           const nextDone = i < agents.length - 1
//             && (completed.has(a.id) || isRunning)
//             && (completed.has(agents[i + 1].id) || agents[i + 1].id === runningId);
//           const edgeFlowing = i < agents.length - 1
//             && completed.has(a.id)
//             && agents[i + 1].id === runningId;
//           const edgeDone = i < agents.length - 1
//             && completed.has(a.id) && completed.has(agents[i + 1].id);
//           return (
//             <React.Fragment key={a.id}>
//               <div
//                 className={`wf-node ${cls} ${isActive ? 'active' : ''}`}
//                 onClick={() => onSelect(a.id)}
//               >
//                 <div className="wf-node-head">
//                   <AgentGlyph agent={a} />
//                   <span className="wf-node-name">{a.name.replace(' Agent', '')}</span>
//                   <span className="wf-node-code">{a.code}</span>
//                 </div>
//                 <div className="wf-node-row">
//                   <span>状态</span>
//                   <span className="v">
//                     {isRunning ? '推理中…' : isDone ? '✓ 输出已就绪' : '待启动'}
//                   </span>
//                 </div>
//                 <div className="wf-node-row">
//                   <span>输出</span>
//                   <span className="v">
//                     {a.id === 'req' ? 'requirements.md'
//                       : a.id === 'prd' ? 'prd.v0.1.md'
//                       : 'prototype.html'}
//                   </span>
//                 </div>
//               </div>
//               {i < agents.length - 1 && (
//                 <div className={`wf-edge ${edgeFlowing ? 'flow' : ''} ${edgeDone ? 'done' : ''}`}>
//                   {edgeFlowing && <span className="pulse" />}
//                 </div>
//               )}
//             </React.Fragment>
//           );
//         })}
//       </div>
//     </section>
//   );
// }
//
// // ─── Chat ───────────────────────────────────────────────────────────────
// function Chat({ agent, messages, draft, setDraft, onSend, isAgentTyping, onPresetSelect, presetActive }) {
//   const bodyRef = useRef(null);
//   const taRef = useRef(null);
//
//   useEffect(() => {
//     if (bodyRef.current) {
//       bodyRef.current.scrollTop = bodyRef.current.scrollHeight;
//     }
//   }, [messages, isAgentTyping]);
//
//   useEffect(() => {
//     if (taRef.current) {
//       taRef.current.style.height = 'auto';
//       taRef.current.style.height = Math.min(140, taRef.current.scrollHeight) + 'px';
//     }
//   }, [draft]);
//
//   const onKey = (e) => {
//     if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
//       e.preventDefault();
//       onSend();
//     }
//   };
//
//   return (
//     <section className="chat">
//       <div className="chat-head">
//         <AgentGlyph agent={agent} />
//         <span className="who">{agent.name}</span>
//         <span className={`status-pill ${isAgentTyping ? 'running' : ''}`}>
//           {isAgentTyping ? 'Thinking' : 'Ready'}
//         </span>
//         <div className="chat-head-spacer" />
//         <span className="meta-stat">role · <b>{agent.role}</b></span>
//         <span className="meta-stat">skills · <b>{agent.skills}</b></span>
//       </div>
//
//       <div className="chat-body" ref={bodyRef}>
//         {messages.map((m, i) => (
//           <div key={i} className={`msg ${m.role} ${m.kind || ''}`}>
//             <div className="who-line">
//               {m.role === 'agent' && (
//                 <span className="glyph" style={{ background: agent.color }}>
//                   {agent.code.split('-')[0]}
//                 </span>
//               )}
//               <span>{m.role === 'user' ? '你' : (m.kind === 'tool' ? 'TOOL CALL' : m.kind === 'memory' ? 'MEMORY WRITE' : agent.name)}</span>
//               <span style={{ marginLeft: 'auto', fontFamily: 'var(--font-mono)', fontSize: 10, color: 'var(--muted)' }}>
//                 {m.t || ''}
//               </span>
//             </div>
//             <div className="body">{m.text}</div>
//           </div>
//         ))}
//         {isAgentTyping && (
//           <div className="msg" style={{ alignSelf: 'flex-start' }}>
//             <div className="who-line">
//               <span className="glyph" style={{ background: agent.color }}>
//                 {agent.code.split('-')[0]}
//               </span>
//               <span>{agent.name}</span>
//             </div>
//             <div className="typing">
//               <i /><i /><i />
//             </div>
//           </div>
//         )}
//       </div>
//
//       <div className="chat-input-wrap">
//         <div className="chat-input">
//           <textarea
//             ref={taRef}
//             placeholder={`向 ${agent.name} 输入需求或指令…`}
//             value={draft}
//             onChange={(e) => setDraft(e.target.value)}
//             onKeyDown={onKey}
//           />
//           <div className="chat-input-toolbar">
//             <div className="chips">
//               <span className="chip" onClick={() => onPresetSelect('feedback')}>
//                 ↦ 反馈管理系统
//               </span>
//               <span className="chip" onClick={() => onPresetSelect('coupon')}>
//                 ↦ 优惠券中台
//               </span>
//               <span className="chip" onClick={() => onPresetSelect('dashboard')}>
//                 ↦ 数据看板
//               </span>
//             </div>
//             <button
//               className="hdr-btn primary"
//               onClick={onSend}
//               disabled={!draft.trim() || isAgentTyping}
//             >
//               发送 <span className="kbd">⌘↵</span>
//             </button>
//           </div>
//         </div>
//       </div>
//     </section>
//   );
// }
//
// // ─── Memory inspector ───────────────────────────────────────────────────
// function MemoryInspector({ layers, writingLayerId, recentWrites }) {
//   const [expanded, setExpanded] = useState('L1');
//   return (
//     <div className="insp-body">
//       <div className="mem-intro">
//         Hermes 框架将记忆划分为 <b>四级</b>：从瞬时上下文到跨项目的长期沉淀。
//         每一级有不同的容量、写入频率与生命周期，Agent 推理时会按需召回相应层级。
//       </div>
//       {layers.map((l) => {
//         const isWriting = writingLayerId === l.id;
//         const fillPct = Math.min(100, (l.fill / l.capacity) * 100);
//         const isOpen = expanded === l.id;
//         const fresh = recentWrites.filter((w) => w.layerId === l.id);
//         return (
//           <div key={l.id} className={`mem-layer ${isWriting ? 'writing' : ''}`}>
//             <div className="mem-layer-head" onClick={() => setExpanded(isOpen ? null : l.id)}>
//               <div className="mem-layer-row">
//                 <span className="mem-id">{l.id}</span>
//                 <span className="mem-name">{l.name}</span>
//                 <span className="mem-en">{l.en}</span>
//               </div>
//               <div className="mem-bar">
//                 <div className="mem-bar-fill" style={{ width: `${fillPct}%` }} />
//               </div>
//               <div className="mem-stats">
//                 <span>使用 <span className="num">{l.fill.toLocaleString()}</span> / {l.capacity.toLocaleString()} {l.unit}</span>
//                 <span>{fillPct.toFixed(1)}%</span>
//               </div>
//             </div>
//             {isOpen && (
//               <div className="mem-layer-detail">
//                 <div className="mem-desc">{l.desc}</div>
//                 <div className="mem-decay">decay · {l.decay}</div>
//                 <div className="mem-items">
//                   {fresh.slice(-2).reverse().map((w, i) => (
//                     <div key={'new' + i} className="mem-item">
//                       <span>{w.t}</span>
//                       <span className="k">{w.s}</span>
//                       <span className="v">{w.d}<span className="new">NEW</span></span>
//                     </div>
//                   ))}
//                   {l.items.map((it, i) => (
//                     <div key={i} className="mem-item">
//                       <span>{it.t}</span>
//                       <span className="k">{it.s}</span>
//                       <span className="v">{it.d}</span>
//                     </div>
//                   ))}
//                 </div>
//               </div>
//             )}
//           </div>
//         );
//       })}
//     </div>
//   );
// }
//
// // ─── Skills inspector ───────────────────────────────────────────────────
// function SkillsInspector({ agentId, skills, flashSkill }) {
//   const max = Math.max(...skills.flatMap(s => s.trend), 1);
//   return (
//     <div className="insp-body">
//       <div className="skill-intro">
//         每次调用都会更新 Skill 的<b style={{ color: 'var(--ink-2)' }}> 经验向量</b>。
//         高频被调用的 Skill 准确率持续提升，并在 L3 长期记忆中沉淀为可复用模式。
//       </div>
//       {skills.length === 0 && (
//         <div className="skill-empty">该 Agent 暂未注册 Skill</div>
//       )}
//       {skills.map((s, i) => {
//         const isFlash = flashSkill === s.name;
//         return (
//           <div key={s.name} className={`skill ${isFlash ? 'flash' : ''}`}>
//             <div className="skill-row">
//               <span className="skill-name">{s.name}</span>
//               <span className="skill-inv">{s.invocations.toLocaleString()} 次</span>
//             </div>
//             <div className="skill-row-2">
//               <span className="skill-level" title={`Lv ${s.level}`}>
//                 {[1,2,3,4,5].map((n) => (
//                   <i key={n} className={n <= s.level ? 'on' : ''} />
//                 ))}
//               </span>
//               <div className="skill-spark">
//                 {s.trend.map((v, j) => (
//                   <i key={j}
//                      className={j === s.trend.length - 1 ? 'last' : ''}
//                      style={{ height: `${(v / max) * 100}%` }} />
//                 ))}
//               </div>
//               <span className="skill-delta">{s.delta}</span>
//             </div>
//           </div>
//         );
//       })}
//     </div>
//   );
// }
//
// // ─── Inspector tabs container ───────────────────────────────────────────
// function Inspector({ tab, setTab, layers, writingLayerId, recentWrites, agentId, skills, flashSkill }) {
//   return (
//     <aside className="inspector">
//       <div className="insp-tabs">
//         <button className={`insp-tab ${tab === 'memory' ? 'active' : ''}`} onClick={() => setTab('memory')}>
//           多层记忆 <span className="badge">{layers.length}</span>
//         </button>
//         <button className={`insp-tab ${tab === 'skills' ? 'active' : ''}`} onClick={() => setTab('skills')}>
//           Skills <span className="badge">{skills.length}</span>
//         </button>
//       </div>
//       {tab === 'memory' ? (
//         <MemoryInspector layers={layers} writingLayerId={writingLayerId} recentWrites={recentWrites} />
//       ) : (
//         <SkillsInspector agentId={agentId} skills={skills} flashSkill={flashSkill} />
//       )}
//     </aside>
//   );
// }

// ─── ConsoleMonitor (Wave 3, FR-D2) — real运行监控台 ──────────────────────
// Replaces AgentRail+Workflow+Chat+Inspector above. Pure display component:
// all data comes from `monitor` (app.jsx's GET /api/monitor poll, 3s interval,
// started/stopped by an effect keyed on `view` so polling stops the instant
// the user navigates away from Console — see app.jsx). This component owns no
// timers of its own except CmElapsed's 1s local tick (purely cosmetic — keeps
// the running run's elapsed time counting smoothly between 3s network polls).
//
// Layout: three columns reusing the existing console card language — RUNS
// timeline (own `cm-run-row` rows, not a table) | 产物 FEED (click → modal,
// reuses .proj-modal-* shell, unscoped/safe to reuse per that file's own
// comment) | side stack of Agent 动态 (audit log; recent_audit === null means
// "current role has no audit permission", not "empty") + usage (reuses the
// existing `.kpi` card exactly, same class ProjectsView/SkillLibrary use).

function cmRelativeTime(iso) {
  if (!iso) return '—';
  const t = new Date(iso).getTime();
  if (!isFinite(t)) return String(iso);
  const diffMs = Date.now() - t;
  const min = Math.floor(diffMs / 60000);
  if (min < 1) return '刚刚';
  if (min < 60) return `${min} 分钟前`;
  const hr = Math.floor(min / 60);
  if (hr < 24) return `${hr} 小时前`;
  const day = Math.floor(hr / 24);
  if (day < 7) return day === 1 ? '昨天' : `${day} 天前`;
  return new Date(iso).toISOString().slice(0, 10);
}
function cmRunStatusLabel(s) {
  return s === 'done' || s === '已完成' ? '已完成'
    : (s === 'error' || s === 'failed' || s === '失败') ? '失败'
    : (s === 'running' || s === '进行中') ? '运行中'
    : (s || '—');
}
function cmRunStatusClass(s) {
  return s === 'done' || s === '已完成' ? 'done'
    : (s === 'error' || s === 'failed' || s === '失败') ? 'failed'
    : (s === 'running' || s === '进行中') ? 'running' : '';
}
// 真实后端的图谱产物 type 是细分值（实测 diagram_flow；按 FR-D1 三型推断还会
// 有 diagram_business/diagram_product 一类）——所有 diagram* 前缀统一归"图谱"，
// 徽章配色也共用 .diagram 修饰类（见 cmArtifactTypeClass）。
// Doc E 新增：feedback_report（反馈分析·文档类）、promo_plan/promo*（宣传方案）、
// promo_animation（宣传动画·可播放 SVG，FR-E1b）——各给独立配色徽章
// （feedback=紫系、promo=琥珀系、promo_animation=青/accent 系，与琥珀拉开）。
// ⚠️ promo_animation 必须先于 `promo` 前缀判定命中，否则会被吞成"宣传方案"。
function cmArtifactTypeLabel(t) {
  if (t === 'doc') return '文档';
  if (t === 'pdf') return 'PDF';
  if (t === 'feedback_report') return '反馈分析';
  if (t === 'promo_animation') return '宣传动画';
  if (t && String(t).indexOf('promo') === 0) return '宣传方案';
  if (t && String(t).indexOf('diagram') === 0) return '图谱';
  return (t || '—');
}
function cmArtifactTypeClass(t) {
  if (t === 'feedback_report') return 'feedback';
  if (t === 'promo_animation') return 'promo-anim';
  if (t && String(t).indexOf('promo') === 0) return 'promo';
  if (t && String(t).indexOf('diagram') === 0) return 'diagram';
  return t || '';
}
const CM_AUDIT_ACTION_LABEL = {
  create: '创建', delete: '删除', update: '更新',
  worker_real_call: '五岗调用', agent_create: '创建 Agent', agent_delete: '删除 Agent',
  version_create: '创建新版本', publish: '发布版本',
  skill_create: '创建 Skill', skill_evolve: 'Skill 触发进化',
  skill_publish: 'Skill 发布新版本', skill_discard: 'Skill 放弃候选',
  order_create: '下单', order_approve: '核准订单', order_close: '关闭订单',
  login: '登录', register_tenant: '新建租户',
};
function cmAuditActionLabel(action) {
  return CM_AUDIT_ACTION_LABEL[action] || action || '—';
}

// Local 1s tick just for a smoothly-incrementing "已运行 Xs" readout between
// the outer 3s /api/monitor polls — doesn't refetch anything itself.
function CmElapsed({ startedAt }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, []);
  const startMs = startedAt ? new Date(startedAt).getTime() : NaN;
  if (!isFinite(startMs)) return <span>—</span>;
  const secs = Math.max(0, Math.floor((now - startMs) / 1000));
  const m = Math.floor(secs / 60), s = secs % 60;
  return <span className="cm-elapsed">{m > 0 ? `${m}m${String(s).padStart(2, '0')}s` : `${s}s`}</span>;
}

function CmRunningCard({ run }) {
  return (
    <div className="cm-running-card">
      <span className="cm-running-dot" />
      <div className="cm-running-body">
        <div className="cm-running-idea">{run.idea_text || run.idea || '(无标题)'}</div>
        <div className="cm-running-meta">
          <span>#{run.id}</span>
          <span>已运行 <CmElapsed startedAt={run.started_at} /></span>
        </div>
      </div>
    </div>
  );
}

function CmRunRow({ run }) {
  const cls = cmRunStatusClass(run.status);
  return (
    <div className="cm-run-row">
      <span className={`cm-run-dot ${cls}`} />
      <span className="cm-run-idea" title={run.idea_text || run.idea || ''}>{run.idea_text || run.idea || '(无标题)'}</span>
      <span className={`cm-run-status ${cls}`}>{cmRunStatusLabel(run.status)}</span>
      <span className="cm-run-time">{cmRelativeTime(run.started_at || run.created_at)}</span>
    </div>
  );
}

function CmArtifactRow({ artifact, onOpen }) {
  return (
    <div className="cm-artifact-row" onClick={() => onOpen(artifact)}>
      <span className={`cm-artifact-type-badge ${cmArtifactTypeClass(artifact.type)}`}>{cmArtifactTypeLabel(artifact.type)}</span>
      <span className="cm-artifact-name" title={artifact.filename || ''}>{artifact.filename || ('#' + artifact.id)}</span>
      <span className="cm-artifact-time">{cmRelativeTime(artifact.created_at)}</span>
    </div>
  );
}

// ─── Shared artifact viewer modal（联合追加：console 内所有 png/svg 产物
// 点击必须弹窗展示图片，不许跳走、不许当文本渲染乱码）──────────────────────
// 消费方：① ConsoleMonitor 产物 FEED（本文件下方）；② ProjectsView 项目详情
// 的 artifacts 行（projects-view.jsx——原「查看」是 target=_blank 新标签跳走，
// 已改为本 modal）。grep `/api/artifacts/` 清点过 prototype/ 全部引用，仅此
// 两处有"查看"入口，其余都是 download/print/pdf 导出链接（本就该跳）；
// live.html 是独立文档，其 openRunViewer 已按同思路单独修复。
// 分流规则：文件名后缀优先（.svg/.png → 图片；.md/.markdown/.txt → 文本），
// type 字段次之（diagram → 图片；doc → 文本；pdf → 新标签+下载提示），两者
// 都判不出时 fetch 一次按响应 content-type 兜底；仍未知 → 只给下载提示，绝不
// 把二进制当文本硬渲染。图片直接 <img src="/api/artifacts/{id}">（动态 SVG 的
// SMIL 原生自动播放），宽度受 .cm-modal-img 的 max-width:100% 约束，超高由
// .proj-modal-body 的 overflow-y 滚动。
// ESC 由调用方统一处理（与本库 MdViewerModal/ProjectDetailModal 的既有约定
// 一致——modal 自身不监听 document，避免"查看器嵌在另一个 modal 里"的场景下
// 两个监听器对同一次 ESC 各关各的）。
function hzArtifactKind(artifact) {
  const fn = String((artifact && artifact.filename) || '');
  if (/\.(svg|png)$/i.test(fn)) return 'image';
  // .srt（字幕）与 .md/.txt 一样归文本 → MdLite 按纯文本显示即可（成片交付包件）。
  if (/\.(md|markdown|txt|srt)$/i.test(fn)) return 'text';
  const t = artifact && artifact.type;
  if (t && String(t).indexOf('diagram') === 0) return 'image'; // diagram / diagram_flow / diagram_* 细分值
  // Doc E FR-E1b：promo_animation 的 svg=动画、png=海报，都是图片（svg 走 <object>
  // 自动播放）；必须先于下面 promo* 的文本兜底命中，否则会被当成 markdown。
  if (t === 'promo_animation') return 'image';
  // Doc E：feedback_report、promo_plan/promo*（宣传方案）、promo_voice（配音稿）都是
  // markdown 文档 → 归文本，走 MdLite 渲染（与 doc 同款查看/打印/PDF 操作组）。
  // promo_voice 由下面的 promo* 前缀命中 → 文本（文档）。
  if (t === 'doc' || t === 'feedback_report' || (t && String(t).indexOf('promo') === 0)) return 'text';
  if (t === 'pdf') return 'pdf';
  return 'probe'; // 后缀与 type 都判不出 → fetch 后按 content-type 兜底
}

function HzArtifactModal({ artifact, onClose }) {
  // mode: null(探测中) | image | text | pdf | unknown
  const [view, setView] = useState({ mode: null, text: null, loading: false, error: null });

  useEffect(() => {
    if (!artifact) { setView({ mode: null, text: null, loading: false, error: null }); return undefined; }
    const kind = hzArtifactKind(artifact);
    if (kind === 'image' || kind === 'pdf') {
      setView({ mode: kind, text: null, loading: false, error: null });
      return undefined; // 图片/PDF 不取正文——img src 由浏览器自己加载
    }
    // text 与 probe 都需要 fetch：text 取正文；probe 先看 content-type 再分流
    let alive = true;
    setView({ mode: kind === 'text' ? 'text' : null, text: null, loading: true, error: null });
    (async () => {
      try {
        const r = await hzFetch(`/api/artifacts/${encodeURIComponent(artifact.id)}`);
        if (!r.ok) throw new Error('HTTP ' + r.status);
        const ct = (r.headers.get('content-type') || '').toLowerCase();
        if (kind === 'probe') {
          if (ct.indexOf('image/') >= 0) { if (alive) setView({ mode: 'image', text: null, loading: false, error: null }); return; }
          if (ct.indexOf('pdf') >= 0) { if (alive) setView({ mode: 'pdf', text: null, loading: false, error: null }); return; }
          if (ct.indexOf('text') < 0 && ct.indexOf('json') < 0 && ct.indexOf('markdown') < 0) {
            if (alive) setView({ mode: 'unknown', text: null, loading: false, error: null });
            return;
          }
        }
        let text;
        if (ct.indexOf('json') >= 0) {
          const j = await r.json();
          text = j.content ?? j.text ?? j.body ?? JSON.stringify(j, null, 2);
        } else {
          text = await r.text();
        }
        if (alive) setView({ mode: 'text', text, loading: false, error: null });
      } catch (e) {
        if (alive) setView({ mode: 'text', text: null, loading: false, error: e?.message || '网络错误' });
      }
    })();
    return () => { alive = false; };
  }, [artifact]);

  if (!artifact) return null;
  const url = `/api/artifacts/${encodeURIComponent(artifact.id)}`;
  return (
    <div className="proj-modal-overlay" onClick={onClose}>
      <div className="proj-modal cm-artifact-modal" onClick={(e) => e.stopPropagation()}>
        <div className="proj-modal-head">
          <span className="proj-modal-title">{artifact.filename || `产物 #${artifact.id}`}</span>
          <span className={`cm-artifact-type-badge ${cmArtifactTypeClass(artifact.type)}`}>{cmArtifactTypeLabel(artifact.type)}</span>
          <div className="proj-modal-spacer" />
          <a className="av-modal-download-btn" href={`${url}/download`} download>下载</a>
          <button className="proj-modal-close" onClick={onClose} aria-label="关闭">✕</button>
        </div>
        <div className="proj-modal-body">
          {view.mode === 'image' && (
            /\.svg$/i.test(artifact.filename || '') ? (
              // SVG 用 <object> 嵌入：<img> 是"静态图像上下文"，部分浏览器/
              // 系统设置下不跑 SVG 内的 CSS @keyframes（动态图谱的流光动画会
              // 冻结）；<object> 给完整文档上下文，动画必跑。内容安全前提：
              // /api/artifacts 的 SVG 全部是确定性渲染器产物（无脚本、文本
              // 已转义），评审已核（对抗评审报告"已查·无问题"节）。
              <object className="cm-modal-img" style={{ width: '100%' }} data={url}
                      type="image/svg+xml" aria-label={artifact.filename || '产物图片'} />
            ) : (
              <img className="cm-modal-img" src={url} alt={artifact.filename || '产物图片'} />
            )
          )}
          {view.mode === 'pdf' && (
            <div className="proj-modal-empty">
              PDF 产物不支持内联预览。
              <div style={{ marginTop: 10 }}>
                <a className="av-modal-download-btn" style={{ textDecoration: 'none' }}
                   href={url} target="_blank" rel="noopener">在新标签页打开</a>
              </div>
            </div>
          )}
          {view.mode === 'unknown' && (
            <div className="proj-modal-empty">未知产物类型「{artifact.type || '—'}」，不做内联渲染，请用右上角「下载」查看。</div>
          )}
          {view.mode === 'text' && (
            view.loading ? <div className="proj-modal-empty">加载中…</div>
            : view.error ? <div className="proj-modal-empty error">加载失败：{view.error}</div>
            : /_worker-(report|kernel)\.md$/.test(artifact.filename || '') ? <WorkerMarkdown text={view.text} />
            : /_worker-receipt\.json$/.test(artifact.filename || '') ? <pre className="wr-json">{view.text}</pre>
            : <MdLite text={view.text} />
          )}
          {view.mode === null && view.loading && <div className="proj-modal-empty">加载中…</div>}
        </div>
      </div>
    </div>
  );
}

function CmAuditRow({ entry }) {
  return (
    <div className="cm-audit-row">
      <span className="cm-audit-action">{cmAuditActionLabel(entry.action)}</span>
      <span className="cm-audit-summary" title={entry.summary || ''}>{(entry.summary || '').replace(/^worker_real_call: /, '')}</span>
      <span className="cm-audit-time">{cmRelativeTime(entry.created_at)}</span>
    </div>
  );
}

function CmUsageCards({ usage }) {
  const u = usage || {};
  const items = [
    { label: 'Tokens（回执 / 估算）', value: u.tokens_est != null ? Number(u.tokens_est).toLocaleString() : '—' },
    { label: 'Runs', value: u.runs ?? '—' },
    { label: 'Agent 创建', value: u.creations ?? '—' },
    { label: '图谱', value: u.diagrams ?? '—' },
  ];
  return (
    <div className="cm-usage-grid">
      {items.map((k) => (
        <div className="kpi" key={k.label}>
          <div className="kpi-label">{k.label}</div>
          <div className="kpi-val">{k.value}</div>
        </div>
      ))}
    </div>
  );
}


// Subscribed only by Agents and Console. The library already owns its own poll.
function useDshBilling(enabled, identity) {
  const [frame, setFrame] = React.useState(null);
  React.useEffect(() => {
    setFrame(null);
    if (!enabled) return;
    let active = true, pending = null;
    async function tick() {
      if (!active || pending) return;
      pending = new AbortController();
      const deadline = setTimeout(() => pending.abort(), 8500);
      try {
        const r = await hzFetch('/api/skills/stats', {cache:'no-store', signal:pending.signal});
        if (!r.ok) throw new Error(r.status === 401 || r.status === 403 ? 'auth' : 'http');
        const stats = await r.json();
        if (!stats.dsh_summary || !stats.totals) throw new Error('stats');
        if (active) setFrame({stats, identity});
      } catch (e) {
        if (active) setFrame({identity, message:e.message === 'auth' ?
          '请登录有查看权限的账号' : '暂时无法读取，正在重试'});
      } finally {
        clearTimeout(deadline);
        pending = null;
      }
    }
    tick();
    const interval = setInterval(tick, 3500);
    return () => { active = false; clearInterval(interval); if (pending) pending.abort(); };
  }, [enabled, identity]);
  return enabled && frame?.identity === identity ? frame : null;
}

function dshBillingRow(stats, code) {
  if (stats?.dsh_counts_status !== "snapshot") return null;
  const [key, item] = Object.entries(stats?.totals || {}).find(([slug, v]) =>
    /^de0[1-5]-/.test(slug) && v.bound_agent?.code === code) || [];
  return item && { ...item, source: stats?.dsh_sources?.by_skill?.[key] };
}
function dshSourceText(s) {
  return s ? ('演示预置 ' + s.seed + ' · 实测 ' + s.live + (s.other ? ' · 其他 ' + s.other : ''))
           : '含演示预置，来源明细暂不可用';
}
function DshBillingStrip({frame, compact = false}) {
  const stats = frame?.stats, summary = stats?.dsh_counts_status === "snapshot" ? stats.dsh_summary : null;
  const sources = stats?.dsh_sources;
  const total = Object.entries(stats?.totals || {}).reduce((n, [s, v]) =>
    /^de0[1-5]-/.test(s) ? n + (v.events || 0) : n, 0);
  if (stats && !Object.keys(stats.totals || {}).some(s => /^de0[1-5]-/.test(s))) return null;
  const rowStyle = {display:'flex', gap:'8px 16px', alignItems:'baseline', flexWrap:'wrap'};
  return (
    <section aria-label="数字员工调用统计" style={{flex:'none', padding:'12px 16px',
      background:'var(--panel)', border:'1px solid var(--line)', borderRadius:10,
      fontSize:12, color:'var(--ink-2)', fontVariantNumeric:'tabular-nums'}}>
      <div style={rowStyle}>
        <b style={{fontSize:14, color:'var(--ink)'}}>账单数字员工</b>
        {summary ? <>
          <strong>今日 {summary.today_total} 次</strong>
          <span>{dshSourceText(stats.dsh_sources?.today)}</span>
          <span title={dshSourceText(sources?.week)}>本周 {summary.week_total} 次（{sources?.week ? '实测 ' + sources.week.live : '含预置'}）</span>
          <span title={dshSourceText(sources?.window)}>近 {stats.days} 天 {total} 次（{sources?.window ? '实测 ' + sources.window.live : '含预置'}）</span>
          <span style={{marginLeft:'auto',color:'var(--ink-3)'}}>每 3.5 秒刷新</span>
        </> : <span>{frame?.message || (stats?.dsh_counts_status === 'unavailable' ? '五岗统计待同步 · 当前调用数未知' : '正在读取五岗数据…')}</span>}
      </div>
      {summary && !compact && <div style={{display:'grid',gridTemplateColumns:'repeat(auto-fit,minmax(148px,1fr))',
        gap:8,marginTop:10}}>
        {['租赁报价','起租合规','变更稽核','套表调平','经营分析'].map((title,i) => {
          const code = 'DE-0' + (i+1), row = dshBillingRow(stats,code);
          return <div key={code} data-dsh-code={code} title={row?.bound_agent?.name || title}
            style={{padding:'8px 10px',background:'var(--bg)',borderRadius:7}}>
            <b style={{color:'var(--blue)'}}>{code}</b>　{title}
            <div style={{margin:'4px 0 2px',color:'var(--ink)'}}>
              {row ? <>今日 <b>{row.today_calls}</b>　周 <b>{row.week_calls}</b>　{stats.days} 天 <b>{row.events}</b></> : '数据暂缺'}
            </div>
            {row && <span style={{color:'var(--ink-3)',fontSize:11}}>今日 · {dshSourceText(row.source)}</span>}
          </div>;
        })}
      </div>}
    </section>
  );
}
Object.assign(window, {DshBillingStrip, dshBillingRow, dshSourceText, useDshBilling});

function ConsoleMonitor({ me, billing, monitor, monitorError, monitorLoaded }) {
  const [openArtifact, setOpenArtifact] = useState(null);

  // 产物查看器的 ESC 由调用方处理（HzArtifactModal 自身不监听 document，
  // 见其头注）——这里是 Console 用法的宿主。
  useEffect(() => {
    if (!openArtifact) return undefined;
    const onEsc = (e) => { if (e.key === 'Escape') setOpenArtifact(null); };
    document.addEventListener('keydown', onEsc);
    return () => document.removeEventListener('keydown', onEsc);
  }, [openArtifact]);

  const runningRun = monitor && monitor.running_run;
  const recentRuns = (monitor && Array.isArray(monitor.recent_runs)) ? monitor.recent_runs : [];
  const recentArtifacts = (monitor && Array.isArray(monitor.recent_artifacts)) ? monitor.recent_artifacts : [];
  // recent_audit: null (not undefined) means "current role has no audit
  // permission" per Doc D's contract — must stay distinguishable from "[]
  // empty" and from "not loaded yet" (monitor itself still null pre-first-fetch).
  const recentAudit = monitor ? monitor.recent_audit : undefined;
  const usage = monitor && monitor.usage;

  // Don't duplicate the running run in both the highlighted card AND the list
  // below it — recent_runs' relationship to running_run isn't pinned down by
  // the contract (may or may not include it), so filter defensively.
  const runningId = runningRun && runningRun.id;
  const listRuns = runningId != null ? recentRuns.filter((r) => r && r.id !== runningId) : recentRuns;

  return (
    <div className="console-monitor">
      <WorkerExecutionPanel me={me} readonly />
      <div className="cm-billing"><DshBillingStrip frame={billing}/></div>
      {monitorError && (
        <div className="av-fetch-warn cm-fetch-warn">加载监控数据失败：{monitorError}（3 秒后自动重试）</div>
      )}
      <div className="cm-grid">
        <section className="cm-col cm-runs">
          <div className="cm-col-head">RUNS 时间线</div>
          {!monitorLoaded ? (
            <div className="cm-empty">加载中…</div>
          ) : (
            <>
              {runningRun && <CmRunningCard run={runningRun} />}
              <div className="cm-run-list">
                {listRuns.length === 0 && !runningRun ? (
                  <div className="cm-empty">暂无 run — 在 <a href="/">Live Pipeline</a> 跑一次</div>
                ) : (
                  listRuns.map((r) => <CmRunRow key={r.id} run={r} />)
                )}
              </div>
            </>
          )}
        </section>

        <section className="cm-col cm-feed">
          <div className="cm-col-head">产物 FEED</div>
          {!monitorLoaded ? (
            <div className="cm-empty">加载中…</div>
          ) : recentArtifacts.length === 0 ? (
            <div className="cm-empty">暂无产物</div>
          ) : (
            <div className="cm-artifact-list">
              {recentArtifacts.map((a) => (
                <CmArtifactRow key={a.id} artifact={a} onOpen={setOpenArtifact} />
              ))}
            </div>
          )}
        </section>

        <aside className="cm-col cm-side">
          <div className="cm-col-head">动态</div>
          {recentAudit === null ? (
            <div className="cm-empty">当前角色无审计权限</div>
          ) : !monitorLoaded ? (
            <div className="cm-empty">加载中…</div>
          ) : !Array.isArray(recentAudit) || recentAudit.length === 0 ? (
            <div className="cm-empty">暂无动态</div>
          ) : (
            <div className="cm-audit-list">
              {recentAudit.map((e, i) => <CmAuditRow key={i} entry={e} />)}
            </div>
          )}
          <div className="cm-col-head cm-usage-head">用量</div>
          <CmUsageCards usage={usage} />
        </aside>
      </div>
      <HzArtifactModal artifact={openArtifact} onClose={() => setOpenArtifact(null)} />
    </div>
  );
}

Object.assign(window, {
  Header, ConsoleMonitor, MdLite, HzArtifactModal, hzArtifactKind,
  hzFetch, hzGetToken, hzSetToken, hzOn401, hzCan, HZ_ROLE_PERMS,
  TenantChip,
});

// dsh-metrics-v1
