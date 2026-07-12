// Hermes Console — main app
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
// Admin: 全部 | Engineer: 创建/删除/发布/下单，不可核准订单 | Reviewer: 只读+审计 |
// Viewer: 纯只读 (also can't run pipelines on the live page).
const HZ_ROLE_PERMS = {
  Admin:    { create: true,  delete: true,  publish: true,  order_create: true,  order_manage: true,  pipeline_run: true },
  Engineer: { create: true,  delete: true,  publish: true,  order_create: true,  order_manage: false, pipeline_run: true },
  Reviewer: { create: false, delete: false, publish: false, order_create: false, order_manage: false, pipeline_run: true },
  Viewer:   { create: false, delete: false, publish: false, order_create: false, order_manage: false, pipeline_run: false },
};
function hzCan(role, action) {
  const perms = HZ_ROLE_PERMS[role] || HZ_ROLE_PERMS.Viewer;
  return !!perms[action];
}

const TWEAK_DEFAULTS = /*EDITMODE-BEGIN*/{
  "theme": "light",
  "demoSpeed": 1,
  "accent": "#C77A2E",
  "showWorkflow": true
}/*EDITMODE-END*/;

// ─── glyph color helpers ────────────────────────────────────────────────
function AgentGlyph({ agent }) {
  return (
    <span className="agent-glyph" style={{ background: agent.color }}>
      {agent.code.split('-')[0]}
    </span>
  );
}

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
              <input value={tenantName} onChange={(e) => setTenantName(e.target.value)} placeholder="例：凤凰科技" />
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
function Header({ runState, onRun, onReset, project, view, onBackToProjects, theme, onToggleTheme, me, onAuthChanged }) {
  const label = runState === 'idle' ? 'IDLE'
    : runState === 'done' ? 'COMPLETED'
    : 'RUNNING';
  return (
    <header className="hdr">
      <div className="hdr-brand">
        <div className="hdr-logo">H</div>
        <div className="hdr-title">HERMES<span className="v">v0.5.0-agents</span></div>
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
      <div className={`hdr-run ${runState}`}>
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
      {view === 'console' && runState === 'idle' && (
        <button className="hdr-btn primary" onClick={onRun}>
          ▶ 启动 Pipeline <span className="kbd">⌘↵</span>
        </button>
      )}
      {view === 'console' && runState === 'running' && (
        <button className="hdr-btn" onClick={onReset}>■ 中断</button>
      )}
      {view === 'console' && runState === 'done' && (
        <button className="hdr-btn" onClick={onReset}>↻ 重置</button>
      )}
    </header>
  );
}

// ─── Recent-runs formatting helpers (T2, FR-A6) ──────────────────────────
// "ar" prefix keeps these out of the way of other files' globals sharing this
// window (no module system here — everything loads as sequential <script>s).
function arDuration(r) {
  if (r && r.started_at && r.finished_at) {
    const ms = new Date(r.finished_at) - new Date(r.started_at);
    if (isFinite(ms) && ms >= 0) {
      const s = Math.round(ms / 1000);
      const m = Math.floor(s / 60);
      return m > 0 ? `${m}m${String(s % 60).padStart(2, '0')}s` : `${s}s`;
    }
  }
  return null;
}
function arLabel(r) {
  const id = r && r.id != null ? '#' + r.id : '';
  const idea = (r && (r.idea_text || r.idea || r.title)) || '';
  const short = idea.length > 14 ? idea.slice(0, 14) + '…' : idea;
  return [id, short].filter(Boolean).join(' ') || '(无标题)';
}
function arStatusText(r) {
  const s = (r && r.status) || '';
  const dur = arDuration(r);
  if (s === 'done' || s === '已完成') return dur ? `✓ ${dur}` : '✓';
  if (s === 'error' || s === 'failed') return '✗ 失败';
  if (s === 'running' || s === '进行中') return '● 运行中';
  return s || '—';
}

// ─── Left rail — agent list ─────────────────────────────────────────────
function AgentRail({ agents, activeId, runningId, completed, onSelect, recentRuns = [] }) {
  return (
    <aside className="rail">
      <div className="rail-section">
        <h4>Agents <span className="count">{agents.length}</span></h4>
        {agents.map((a) => {
          const isActive = a.id === activeId;
          const isRunning = a.id === runningId;
          const isDone = completed.has(a.id);
          const status = isRunning ? 'running' : isDone ? 'done' : 'ready';
          return (
            <div
              key={a.id}
              className={`agent-card ${isActive ? 'active' : ''} ${isRunning ? 'running' : ''}`}
              onClick={() => onSelect(a.id)}
            >
              <div className="agent-card-row">
                <AgentGlyph agent={a} />
                <span className="agent-name">{a.name}</span>
                <span className={`agent-status ${status}`}>
                  {status === 'running' ? '运行中' : status === 'done' ? '已完成' : '就绪'}
                </span>
              </div>
              <div className="agent-meta">
                <span><b>{a.skills}</b> skills</span>
                <span><b>{a.runs}</b> runs</span>
                <span style={{ flex: 1, textAlign: 'right' }}>{a.code}</span>
              </div>
            </div>
          );
        })}
      </div>

      <div className="rail-spacer" />

      <div className="rail-runs">
        <h4 style={{ margin: '0 0 8px', color: 'var(--muted)', fontSize: 10, fontWeight: 600, letterSpacing: '0.08em', textTransform: 'uppercase' }}>
          Recent runs
        </h4>
        {/* T2/FR-A6: sourced from dashboard.recent_runs (see app.jsx refreshDashboard) —
            was a hardcoded 4-row list, now the same fetch that feeds the Projects KPI
            cards, so this can't drift into its own "54 vs 12"-style stale number. */}
        {recentRuns.length === 0 ? (
          <div className="run-item"><span style={{ color: 'var(--muted)' }}>暂无历史 run</span></div>
        ) : (
          recentRuns.slice(0, 6).map((r, i) => (
            <div className="run-item" key={r && r.id != null ? r.id : i}>
              <span>{arLabel(r)}</span>
              <span className={(r && (r.status === 'done' || r.status === '已完成')) ? 'ok' : ''}>{arStatusText(r)}</span>
            </div>
          ))
        )}
      </div>
    </aside>
  );
}

// ─── Workflow strip ─────────────────────────────────────────────────────
function Workflow({ agents, runningId, completed, activeId, onSelect, runState }) {
  return (
    <section className="wf">
      <div className="wf-bg" />
      <div className="wf-head">
        <h3>Pipeline · 实时流转</h3>
        <div className="legend">
          <span><i style={{ background: 'var(--muted)' }} /> idle</span>
          <span><i style={{ background: 'var(--accent)' }} /> running</span>
          <span><i style={{ background: 'var(--green)' }} /> done</span>
        </div>
      </div>

      <div className="wf-canvas">
        {agents.map((a, i) => {
          const isRunning = a.id === runningId;
          const isDone = completed.has(a.id);
          const isActive = a.id === activeId;
          const cls = isRunning ? 'running' : isDone ? 'done' : (runState === 'idle' ? 'idle' : 'idle');
          const nextDone = i < agents.length - 1
            && (completed.has(a.id) || isRunning)
            && (completed.has(agents[i + 1].id) || agents[i + 1].id === runningId);
          const edgeFlowing = i < agents.length - 1
            && completed.has(a.id)
            && agents[i + 1].id === runningId;
          const edgeDone = i < agents.length - 1
            && completed.has(a.id) && completed.has(agents[i + 1].id);
          return (
            <React.Fragment key={a.id}>
              <div
                className={`wf-node ${cls} ${isActive ? 'active' : ''}`}
                onClick={() => onSelect(a.id)}
              >
                <div className="wf-node-head">
                  <AgentGlyph agent={a} />
                  <span className="wf-node-name">{a.name.replace(' Agent', '')}</span>
                  <span className="wf-node-code">{a.code}</span>
                </div>
                <div className="wf-node-row">
                  <span>状态</span>
                  <span className="v">
                    {isRunning ? '推理中…' : isDone ? '✓ 输出已就绪' : '待启动'}
                  </span>
                </div>
                <div className="wf-node-row">
                  <span>输出</span>
                  <span className="v">
                    {a.id === 'req' ? 'requirements.md'
                      : a.id === 'prd' ? 'prd.v0.1.md'
                      : 'prototype.html'}
                  </span>
                </div>
              </div>
              {i < agents.length - 1 && (
                <div className={`wf-edge ${edgeFlowing ? 'flow' : ''} ${edgeDone ? 'done' : ''}`}>
                  {edgeFlowing && <span className="pulse" />}
                </div>
              )}
            </React.Fragment>
          );
        })}
      </div>
    </section>
  );
}

// ─── Chat ───────────────────────────────────────────────────────────────
function Chat({ agent, messages, draft, setDraft, onSend, isAgentTyping, onPresetSelect, presetActive }) {
  const bodyRef = useRef(null);
  const taRef = useRef(null);

  useEffect(() => {
    if (bodyRef.current) {
      bodyRef.current.scrollTop = bodyRef.current.scrollHeight;
    }
  }, [messages, isAgentTyping]);

  useEffect(() => {
    if (taRef.current) {
      taRef.current.style.height = 'auto';
      taRef.current.style.height = Math.min(140, taRef.current.scrollHeight) + 'px';
    }
  }, [draft]);

  const onKey = (e) => {
    if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
      e.preventDefault();
      onSend();
    }
  };

  return (
    <section className="chat">
      <div className="chat-head">
        <AgentGlyph agent={agent} />
        <span className="who">{agent.name}</span>
        <span className={`status-pill ${isAgentTyping ? 'running' : ''}`}>
          {isAgentTyping ? 'Thinking' : 'Ready'}
        </span>
        <div className="chat-head-spacer" />
        <span className="meta-stat">role · <b>{agent.role}</b></span>
        <span className="meta-stat">skills · <b>{agent.skills}</b></span>
      </div>

      <div className="chat-body" ref={bodyRef}>
        {messages.map((m, i) => (
          <div key={i} className={`msg ${m.role} ${m.kind || ''}`}>
            <div className="who-line">
              {m.role === 'agent' && (
                <span className="glyph" style={{ background: agent.color }}>
                  {agent.code.split('-')[0]}
                </span>
              )}
              <span>{m.role === 'user' ? '你' : (m.kind === 'tool' ? 'TOOL CALL' : m.kind === 'memory' ? 'MEMORY WRITE' : agent.name)}</span>
              <span style={{ marginLeft: 'auto', fontFamily: 'var(--font-mono)', fontSize: 10, color: 'var(--muted)' }}>
                {m.t || ''}
              </span>
            </div>
            <div className="body">{m.text}</div>
          </div>
        ))}
        {isAgentTyping && (
          <div className="msg" style={{ alignSelf: 'flex-start' }}>
            <div className="who-line">
              <span className="glyph" style={{ background: agent.color }}>
                {agent.code.split('-')[0]}
              </span>
              <span>{agent.name}</span>
            </div>
            <div className="typing">
              <i /><i /><i />
            </div>
          </div>
        )}
      </div>

      <div className="chat-input-wrap">
        <div className="chat-input">
          <textarea
            ref={taRef}
            placeholder={`向 ${agent.name} 输入需求或指令…`}
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={onKey}
          />
          <div className="chat-input-toolbar">
            <div className="chips">
              <span className="chip" onClick={() => onPresetSelect('feedback')}>
                ↦ 反馈管理系统
              </span>
              <span className="chip" onClick={() => onPresetSelect('coupon')}>
                ↦ 优惠券中台
              </span>
              <span className="chip" onClick={() => onPresetSelect('dashboard')}>
                ↦ 数据看板
              </span>
            </div>
            <button
              className="hdr-btn primary"
              onClick={onSend}
              disabled={!draft.trim() || isAgentTyping}
            >
              发送 <span className="kbd">⌘↵</span>
            </button>
          </div>
        </div>
      </div>
    </section>
  );
}

// ─── Memory inspector ───────────────────────────────────────────────────
function MemoryInspector({ layers, writingLayerId, recentWrites }) {
  const [expanded, setExpanded] = useState('L1');
  return (
    <div className="insp-body">
      <div className="mem-intro">
        Hermes 框架将记忆划分为 <b>四级</b>：从瞬时上下文到跨项目的长期沉淀。
        每一级有不同的容量、写入频率与生命周期，Agent 推理时会按需召回相应层级。
      </div>
      {layers.map((l) => {
        const isWriting = writingLayerId === l.id;
        const fillPct = Math.min(100, (l.fill / l.capacity) * 100);
        const isOpen = expanded === l.id;
        const fresh = recentWrites.filter((w) => w.layerId === l.id);
        return (
          <div key={l.id} className={`mem-layer ${isWriting ? 'writing' : ''}`}>
            <div className="mem-layer-head" onClick={() => setExpanded(isOpen ? null : l.id)}>
              <div className="mem-layer-row">
                <span className="mem-id">{l.id}</span>
                <span className="mem-name">{l.name}</span>
                <span className="mem-en">{l.en}</span>
              </div>
              <div className="mem-bar">
                <div className="mem-bar-fill" style={{ width: `${fillPct}%` }} />
              </div>
              <div className="mem-stats">
                <span>使用 <span className="num">{l.fill.toLocaleString()}</span> / {l.capacity.toLocaleString()} {l.unit}</span>
                <span>{fillPct.toFixed(1)}%</span>
              </div>
            </div>
            {isOpen && (
              <div className="mem-layer-detail">
                <div className="mem-desc">{l.desc}</div>
                <div className="mem-decay">decay · {l.decay}</div>
                <div className="mem-items">
                  {fresh.slice(-2).reverse().map((w, i) => (
                    <div key={'new' + i} className="mem-item">
                      <span>{w.t}</span>
                      <span className="k">{w.s}</span>
                      <span className="v">{w.d}<span className="new">NEW</span></span>
                    </div>
                  ))}
                  {l.items.map((it, i) => (
                    <div key={i} className="mem-item">
                      <span>{it.t}</span>
                      <span className="k">{it.s}</span>
                      <span className="v">{it.d}</span>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}

// ─── Skills inspector ───────────────────────────────────────────────────
function SkillsInspector({ agentId, skills, flashSkill }) {
  const max = Math.max(...skills.flatMap(s => s.trend), 1);
  return (
    <div className="insp-body">
      <div className="skill-intro">
        每次调用都会更新 Skill 的<b style={{ color: 'var(--ink-2)' }}> 经验向量</b>。
        高频被调用的 Skill 准确率持续提升，并在 L3 长期记忆中沉淀为可复用模式。
      </div>
      {skills.length === 0 && (
        <div className="skill-empty">该 Agent 暂未注册 Skill</div>
      )}
      {skills.map((s, i) => {
        const isFlash = flashSkill === s.name;
        return (
          <div key={s.name} className={`skill ${isFlash ? 'flash' : ''}`}>
            <div className="skill-row">
              <span className="skill-name">{s.name}</span>
              <span className="skill-inv">{s.invocations.toLocaleString()} 次</span>
            </div>
            <div className="skill-row-2">
              <span className="skill-level" title={`Lv ${s.level}`}>
                {[1,2,3,4,5].map((n) => (
                  <i key={n} className={n <= s.level ? 'on' : ''} />
                ))}
              </span>
              <div className="skill-spark">
                {s.trend.map((v, j) => (
                  <i key={j}
                     className={j === s.trend.length - 1 ? 'last' : ''}
                     style={{ height: `${(v / max) * 100}%` }} />
                ))}
              </div>
              <span className="skill-delta">{s.delta}</span>
            </div>
          </div>
        );
      })}
    </div>
  );
}

// ─── Inspector tabs container ───────────────────────────────────────────
function Inspector({ tab, setTab, layers, writingLayerId, recentWrites, agentId, skills, flashSkill }) {
  return (
    <aside className="inspector">
      <div className="insp-tabs">
        <button className={`insp-tab ${tab === 'memory' ? 'active' : ''}`} onClick={() => setTab('memory')}>
          多层记忆 <span className="badge">{layers.length}</span>
        </button>
        <button className={`insp-tab ${tab === 'skills' ? 'active' : ''}`} onClick={() => setTab('skills')}>
          Skills <span className="badge">{skills.length}</span>
        </button>
      </div>
      {tab === 'memory' ? (
        <MemoryInspector layers={layers} writingLayerId={writingLayerId} recentWrites={recentWrites} />
      ) : (
        <SkillsInspector agentId={agentId} skills={skills} flashSkill={flashSkill} />
      )}
    </aside>
  );
}

Object.assign(window, {
  Header, AgentRail, Workflow, Chat, Inspector, AgentGlyph,
  hzFetch, hzGetToken, hzSetToken, hzOn401, hzCan, HZ_ROLE_PERMS,
  TenantChip,
});
