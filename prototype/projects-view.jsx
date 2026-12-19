// Harness Console — Projects view + NavRail

const { useState: usePV, useMemo: useMV, useEffect: useEV } = React;

// Inline SVG icons (avoid emoji)
const Icon = {
  console: <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6"><rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 9h18"/><path d="M7 14l3 2-3 2"/><path d="M13 18h4"/></svg>,
  projects: <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6"><rect x="3" y="5" width="18" height="14" rx="2"/><path d="M3 10h18"/><path d="M8 5v14"/></svg>,
  library: <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6"><path d="M4 5a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2v14"/><path d="M4 5v15a1 1 0 0 0 1 1h15"/><path d="M8 7v10"/><path d="M12 7v10"/></svg>,
  settings: <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 0 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 0 1 0-4h.1A1.7 1.7 0 0 0 4.6 9a1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 0 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 0 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/></svg>,
  agents: <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6"><rect x="5" y="8" width="14" height="11" rx="3"/><path d="M9 8V6a3 3 0 0 1 6 0v2"/><path d="M9.5 13.2h.01M14.5 13.2h.01"/><path d="M9 17h6"/><path d="M4 12H2M22 12h-2"/></svg>,
  market: <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6"><path d="M4 8l1.4-4h13.2L20 8"/><path d="M4 8h16v2.2a2 2 0 0 1-3.6 1.2 2 2 0 0 1-3.4 0 2 2 0 0 1-3.4 0 2 2 0 0 1-3.6-1.2V8z"/><path d="M5.2 11.6V19a1 1 0 0 0 1 1h11.6a1 1 0 0 0 1-1v-7.4"/><path d="M9.5 20v-4.5a1 1 0 0 1 1-1h3a1 1 0 0 1 1 1V20"/></svg>,
  plus: <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.8"><path d="M8 3v10M3 8h10"/></svg>,
  search: <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6"><circle cx="7" cy="7" r="4"/><path d="m13 13-3-3"/></svg>,
  info: <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5"><circle cx="8" cy="8" r="6.25"/><path d="M8 7.2v4M8 5.1v.01"/></svg>,
  refresh: <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6"><path d="M13.5 8a5.5 5.5 0 1 1-1.6-3.9M13.5 2.5v3h-3"/></svg>,
};

function NavRail({ view, setView, agentsCount }) {
  // Order follows the design's intent (Projects/Console/Agents/Skill Library/Settings)
  // adapted to this rail's existing order: Agents is inserted right after Console,
  // the other four items are untouched (NFR-5 — don't disturb existing views/order).
  const items = [
    { id: 'console', label: 'Console', icon: Icon.console },
    { id: 'agents', label: 'Agents', icon: Icon.agents, badge: agentsCount },
    { id: 'market', label: 'Market', icon: Icon.market },
    { id: 'projects', label: 'Projects', icon: Icon.projects },
    { id: 'library', label: 'Skill Library', icon: Icon.library },
    { id: 'settings', label: 'Settings', icon: Icon.settings },
  ];
  return (
    <nav className="navrail">
      {items.map((item) => (
        <button
          key={item.id}
          className={`nav-btn ${view === item.id ? 'active' : ''}`}
          onClick={() => setView(item.id)}
          title={item.label}
        >
          {item.icon}
          {typeof item.badge === 'number' && item.badge > 0 && (
            <span className="nav-badge">{item.badge > 99 ? '99+' : item.badge}</span>
          )}
          <span className="nav-tip">{item.label}</span>
        </button>
      ))}
      <div className="navrail-spacer" />
      <div className="nav-divider" />
      <div className="nav-footnote" title="Harness Console · Agent 中台">
        {Icon.info}
        <span className="nav-tip">Harness Console<br />Agent 中台</span>
      </div>
    </nav>
  );
}

// ─── Real-data helpers (M3, FR-A6) ────────────────────────────────────────
// "pv" prefix keeps these out of the way of other files' globals — no module
// system here, every .jsx loads as a sequential <script> sharing one window.
//
// Backend status enum (per API contract) is Chinese and already pre-bucketed:
// 进行中 / 排队暂停 / 需关注 / 已完成 — this REPLACES the old mock's five-value
// English enum (running/done/queued/paused/failed) and its two *inconsistent*
// derived groupings (a "排队 / 暂停" KPI card vs a "需关注" filter tab that
// silently meant different things). One mapping table now drives both the
// filter tabs' labels AND the CSS status classes, so there is exactly one
// place that says what each status means.
const PV_STATUS_STYLE = { '进行中': 'running', '排队暂停': 'paused', '需关注': 'failed', '已完成': 'done' };
const PV_STATUSES = ['进行中', '排队暂停', '需关注', '已完成'];
// Doc E ⑤：宣传方案段并入 stage 映射。后端 stage 字段兼容 promo 与中文 '宣传方案'
// 两种写法（未命中时下方 `|| p.stage` 仍会原样显示，不至于空白）。
const PV_STAGE_LABEL = { req: '需求分析', prd: 'PRD 编写', proto: '原型设计', promo: '宣传方案', '宣传方案': '宣传方案', done: '已完成' };

function pvFormatDuration(seconds) {
  if (seconds == null || !isFinite(seconds)) return '—';
  const s = Math.round(seconds);
  const m = Math.floor(s / 60);
  const rem = s % 60;
  return m > 0 ? `${m}m ${rem}s` : `${rem}s`;
}
function pvRelativeTime(iso) {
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
// Contract only says the project object has an `owner` field with no
// substructure specified. Support both a plain string and a mock-shaped
// {name,initial,color} object defensively rather than assume one and crash.
function pvOwner(owner) {
  if (!owner) return { name: '—', initial: '?', color: 'var(--ink-3)' };
  if (typeof owner === 'string') {
    return { name: owner, initial: owner.slice(0, 1).toUpperCase() || '?', color: 'var(--ink-3)' };
  }
  return {
    name: owner.name || '—',
    initial: owner.initial || (owner.name ? owner.name.slice(0, 1).toUpperCase() : '?'),
    color: owner.color || 'var(--ink-3)',
  };
}

// Doc E ⑤：四段管线 req→prd→proto→promo（done 落在所有阶段点之后 → 全亮）。
// 兼容后端把 stage 写成中文 '宣传方案' 的情形。
const STAGE_INDEX = { req: 0, prd: 1, proto: 2, promo: 3, '宣传方案': 3, done: 4, '已完成': 4 };

function MiniPipeline({ project }) {
  const idx = STAGE_INDEX[project.stage] ?? 0;
  const styleStatus = PV_STATUS_STYLE[project.status] || project.status;
  const stages = ['req', 'prd', 'proto', 'promo'];
  return (
    <div className="mini-pipe">
      {stages.map((s, i) => {
        let cls = '';
        if (styleStatus === 'done' || i < idx) cls = 'done';
        else if (i === idx) {
          if (styleStatus === 'running') cls = 'run';
          else if (styleStatus === 'failed') cls = 'fail';
          else if (styleStatus === 'paused') cls = '';
        }
        return (
          <React.Fragment key={s}>
            <span className={`dot ${cls}`} />
            {i < stages.length - 1 && (
              <span className={`ln ${i < idx || styleStatus === 'done' ? 'done' : ''}`} />
            )}
          </React.Fragment>
        );
      })}
    </div>
  );
}

function StatusPill({ status }) {
  const cls = PV_STATUS_STYLE[status] || 'queued';
  return <span className={`status-pill-table ${cls}`}>{status || '—'}</span>;
}

// ─── Project detail modal (M3, FR-A6 AC: "点进去能看到关联产出") ───────────
// New CSS classes (.proj-modal-*) rather than reusing agents-view.jsx's
// .av-modal-* — those depend on --av-overlay/--fable/--sonnet, which are only
// defined scoped under .agents-view (see style.css) and would silently
// resolve to nothing outside that subtree.
function ProjectDetailModal({ detail, onClose, onOpenArtifact }) {
  if (!detail) return null;
  const { loading, error, project, runs } = detail;
  const owner = project ? pvOwner(project.owner) : null;
  return (
    <div className="proj-modal-overlay" onClick={onClose}>
      <div className="proj-modal" onClick={(e) => e.stopPropagation()}>
        <div className="proj-modal-head">
          <span className="proj-modal-title">{project ? `#${project.id} ${project.name}` : `项目 #${detail.id}`}</span>
          {project && <StatusPill status={project.status} />}
          <div className="proj-modal-spacer" />
          <button className="proj-modal-close" onClick={onClose} aria-label="关闭">✕</button>
        </div>
        <div className="proj-modal-body">
          {loading && <div className="proj-modal-empty">加载中…</div>}
          {error && <div className="proj-modal-empty error">加载失败：{error}</div>}
          {!loading && !error && project && (
            <>
              <div className="proj-modal-meta-row">
                <span>负责人 <b>{owner.name}</b></span>
                <span>Skill 调用 <b>{project.skill_calls ?? '—'}</b></span>
                <span>产出 <b>{project.artifact_count ?? runs.reduce((n, r) => n + ((r.artifacts && r.artifacts.length) || 0), 0)}</b></span>
                <span>Run 数 <b>{project.run_count ?? runs.length}</b></span>
                <span>更新 <b>{pvRelativeTime(project.updated_at)}</b></span>
              </div>
              <div className="proj-modal-section-label">关联 RUNS</div>
              {runs.length === 0 && <div className="proj-modal-empty">该项目暂无关联 run</div>}
              {runs.map((r) => (
                <div className="proj-modal-run" key={r.id}>
                  <div className="proj-modal-run-head">
                    <span className="t">{String(r.started_at || r.created_at || '').replace('T', ' ').slice(0, 16)}</span>
                    <span className="idea">{r.idea_text || r.idea || '(无标题)'}</span>
                    <span className="st">{r.status || ''}</span>
                  </div>
                  {Array.isArray(r.artifacts) && r.artifacts.length > 0 ? (
                    <div className="proj-modal-artifacts">
                      {r.artifacts.map((a) => (
                        <div className="proj-modal-artifact" key={a.id}>
                          <span className="fn">{a.filename || a.type}</span>
                          <span className="ver">{a.version != null ? 'v' + a.version : ''}</span>
                          {/* 联合追加：查看改为共享产物查看器 modal（HzArtifactModal，
                              components.jsx）——原 target=_blank 直开 /api/artifacts/{id}
                              会跳走，且 png/svg 之外的类型可能被浏览器当文本渲染。 */}
                          <button type="button" className="proj-modal-artifact-view" onClick={() => onOpenArtifact?.(a)}>查看</button>
                          <a download href={`/api/artifacts/${encodeURIComponent(a.id)}/download`}>下载</a>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <div className="proj-modal-artifacts-empty">无产出</div>
                  )}
                </div>
              ))}
            </>
          )}
        </div>
      </div>
    </div>
  );
}

function ProjectsView({ projects = [], projectsLoaded = false, projectsError = null, dashboard, onRefresh, onNewProject }) {
  const [filter, setFilter] = usePV('all');
  const [query, setQuery] = usePV('');
  const [detail, setDetail] = usePV(null); // { id, loading, error, project, runs }
  // 联合追加：项目详情里点「查看」打开的产物（共享 HzArtifactModal）。状态提到
  // 本层而非塞进 ProjectDetailModal，是为了让下面这一个 ESC 监听按"先关查看器、
  // 再关详情"的层级处理——查看器 modal 自身不监听 document（见 HzArtifactModal
  // 头注），避免同一次 ESC 把两层一起关掉。
  const [artifactView, setArtifactView] = usePV(null);

  useEV(() => {
    if (!detail && !artifactView) return undefined;
    const onEsc = (e) => {
      if (e.key !== 'Escape') return;
      if (artifactView) { setArtifactView(null); return; }
      setDetail(null);
    };
    document.addEventListener('keydown', onEsc);
    return () => document.removeEventListener('keydown', onEsc);
  }, [detail, artifactView]);

  async function openDetail(id) {
    setDetail({ id, loading: true, error: null, project: null, runs: [] });
    try {
      const resp = await hzFetch('/api/projects/' + encodeURIComponent(id));
      if (!resp.ok) throw new Error('HTTP ' + resp.status);
      const j = await resp.json();
      // Contract says "project + runs"; be defensive about whether that's a
      // nested {project:{...}, runs:[...]} or a flat {...projectFields, runs:[...]}.
      const project = j.project || j;
      const runs = Array.isArray(j.runs) ? j.runs : (Array.isArray(project && project.runs) ? project.runs : []);
      setDetail({ id, loading: false, error: null, project, runs });
    } catch (e) {
      setDetail({ id, loading: false, error: e?.message || '网络错误', project: null, runs: [] });
    }
  }

  const filtered = useMV(() => {
    let list = projects;
    if (filter !== 'all') list = list.filter(p => p.status === filter);
    if (query.trim()) {
      const q = query.toLowerCase();
      list = list.filter(p =>
        String(p.name || '').toLowerCase().includes(q) ||
        String(p.id).includes(q) ||
        pvOwner(p.owner).name.toLowerCase().includes(q)
      );
    }
    return list;
  }, [projects, filter, query]);

  const filters = useMV(() => ([
    { id: 'all', label: `全部 ${projects.length}` },
    ...PV_STATUSES.map(s => ({ id: s, label: `${s} ${projects.filter(p => p.status === s).length}` })),
  ]), [projects]);

  const kpis = useMV(() => {
    const d = dashboard || {};
    const p = d.projects || {};
    // Honest mapping only — no fabricated deltas (the old mock's "+1 vs 昨天"
    // style captions aren't backed by any field in the dashboard contract, so
    // captions below are static/descriptive rather than invented trend numbers.
    return [
      { label: '进行中', value: p.active ?? '—', sub: 'running / queued', tone: 'accent' },
      { label: '需关注', value: p.attention ?? '—', sub: 'paused / failed', tone: 'muted' },
      { label: '本周完成', value: p.done_week ?? '—', sub: '近 7 天', tone: 'green' },
      { label: '平均 Pipeline 时长', value: pvFormatDuration(d.avg_run_seconds), sub: '全部 run 平均', tone: 'green' },
      { label: '累计产出 Artifact', value: d.artifact_total ?? '—', sub: 'doc / diagram / pdf', tone: 'ink' },
      { label: '已注册 Agent', value: d.agent_total ?? '—', sub: '内置 + 用户创建', tone: 'ink' },
    ];
  }, [dashboard]);

  return (
    <div className="proj-view">
      <div className="proj-head">
        <div className="proj-head-l">
          <h1>项目</h1>
          <p>所有由 Harness Console 的 Live Pipeline 驱动的工作流。新建项目将依次经过 需求分析 → PRD → 原型 → 宣传方案 四阶段。</p>
        </div>
        <div className="proj-head-r">
          <button className="hdr-btn">导入需求</button>
          <button className="hdr-btn primary" onClick={onNewProject}>
            {Icon.plus} 新建项目
          </button>
        </div>
      </div>

      {projectsError && (
        <div className="av-fetch-warn" style={{ margin: '12px 32px 0' }}>
          加载项目列表失败：{projectsError}（后端可能未就绪，可点击"刷新"重试）
        </div>
      )}

      <div className="proj-kpis">
        {kpis.map((k) => (
          <div className="kpi" key={k.label}>
            <div className="kpi-label">{k.label}</div>
            <div className={`kpi-val ${k.tone}`}>{k.value}</div>
            <div className="kpi-sub">{k.sub}</div>
          </div>
        ))}
      </div>

      <div className="proj-toolbar">
        <div className="proj-filter-group">
          {filters.map(f => (
            <button key={f.id} className={filter === f.id ? 'on' : ''} onClick={() => setFilter(f.id)}>
              {f.label}
            </button>
          ))}
        </div>
        <input
          className="proj-search"
          type="text"
          placeholder="搜索项目编号、名称、负责人…"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        <div className="proj-toolbar-spacer" />
        <button className="hdr-btn" onClick={onRefresh} title="重新拉取项目与仪表盘数据">
          {Icon.refresh} 刷新
        </button>
        <button className="hdr-btn">导出 CSV</button>
        <button className="hdr-btn">列设置</button>
      </div>

      <div className="proj-table-wrap">
        {!projectsLoaded ? (
          <div className="proj-empty">加载中…</div>
        ) : filtered.length === 0 && projects.length === 0 ? (
          <div className="proj-empty">
            还没有项目 — 在 <a href="/">Live Pipeline</a> 跑一次需求并「转为项目」
          </div>
        ) : filtered.length === 0 ? (
          <div className="proj-empty">没有匹配当前筛选条件的项目</div>
        ) : (
          <table className="proj-table">
            <thead>
              <tr>
                <th className="col-id">编号</th>
                <th className="col-priority">P</th>
                <th className="col-name">项目</th>
                <th className="col-stage">Pipeline 阶段</th>
                <th className="col-progress">进度</th>
                <th className="col-skills">Skill 调用</th>
                <th className="col-owner">负责人</th>
                <th className="col-updated">更新</th>
                <th className="col-status">状态</th>
              </tr>
            </thead>
            <tbody>
              {filtered.map(p => {
                const owner = pvOwner(p.owner);
                const styleStatus = PV_STATUS_STYLE[p.status] || '';
                return (
                  <tr key={p.id} onClick={() => openDetail(p.id)}>
                    <td className="col-id">#{p.id}</td>
                    <td className="col-priority"><span className={`priority ${p.priority || ''}`}>{p.priority || '—'}</span></td>
                    <td className="col-name">
                      <b>{p.name}</b>
                      <span>{PV_STAGE_LABEL[p.stage] || p.stage || ''}</span>
                    </td>
                    <td className="col-stage"><MiniPipeline project={p} /></td>
                    <td className="col-progress">
                      <div className={`progress-bar ${styleStatus}`}>
                        <i style={{ width: `${p.progress || 0}%` }} />
                      </div>
                      <div className="progress-num">{p.progress ?? 0}%</div>
                    </td>
                    <td className="col-skills">{p.skill_calls ?? '—'}</td>
                    <td className="col-owner">
                      <div className="owner">
                        <span className="owner-av" style={{ background: owner.color }}>{owner.initial}</span>
                        <span>{owner.name}</span>
                      </div>
                    </td>
                    <td className="col-updated">{pvRelativeTime(p.updated_at)}</td>
                    <td className="col-status"><StatusPill status={p.status} /></td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </div>

      <ProjectDetailModal detail={detail} onClose={() => setDetail(null)} onOpenArtifact={setArtifactView} />
      <HzArtifactModal artifact={artifactView} onClose={() => setArtifactView(null)} />
    </div>
  );
}

function PlaceholderView({ title, desc }) {
  return (
    <div className="placeholder-view">
      <div>
        <h2>{title}</h2>
        <p>{desc}</p>
      </div>
    </div>
  );
}

Object.assign(window, { NavRail, ProjectsView, PlaceholderView, Icon });
