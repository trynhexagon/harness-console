// Skill Library — real-data catalog + detail drawer + self-evolution (Wave 3, FR-D3/D4)
//
// SUPERSEDED (Wave 3): the old SKILL_CATALOG/SKILL_KPIS mock arrays (54
// hardcoded entries vs. the "54 已注册 Skill" KPI card also being a literal
// constant — the exact "54 vs 12" duplication bug Doc D calls out) and the
// master-detail sidebar layout are gone. This file now reads GET /api/skills
// for the list (count = real array length, not a separate hand-typed number)
// and GET /api/skills/{id} for the detail drawer (content_md + versions +
// evolutions), laid out as a card grid + modal (matching AgentsView's/
// MarketView's card-grid-then-modal pattern) rather than the old
// list+inline-panel split.
//
// API contract (see task handoff for the authoritative text):
//   GET  /api/skills                      -> {skills:[{id,slug,name,kind,origin,
//                                              description,status,published_version,
//                                              versions_count,evolutions_count}]}
//   GET  /api/skills/{id}                 -> {skill, content_md, versions[], evolutions[]}
//   POST /api/skills/{id}/evolve          -> SSE: status/draft_delta/exp_line/report/done/error
//   POST /api/skill-evolutions/{id}/decide  {decision:"publish"|"discard"}; 409 = already decided
// RBAC: evolve/decide gated by hzCan(me.role, 'evolve_skill') — Admin/Engineer only
// (components.jsx's HZ_ROLE_PERMS).

const {
  useState: useSL,
  useEffect: useEffectSL,
  useCallback: useCallbackSL,
  useRef: useRefSL,
} = React;

const SL_KIND_TABS = [
  { id: 'all', label: '全部' },
  { id: 'dsh', label: 'DeepSeek 数字员工' },
  { id: 'diagram', label: '图谱' },
  { id: 'doc', label: '文档' },
  { id: 'demo', label: '演示' },
];

function slKindLabel(k) {
  return k === 'diagram' ? '图谱' : k === 'doc' ? '文档' : k === 'demo' ? '演示' : (k || '—');
}
function slVersionStatusLabel(s) {
  return s === 'draft' ? 'DRAFT' : s === 'published' ? 'PUBLISHED' : s === 'deprecated' ? 'DEPRECATED' : (s || '—').toUpperCase();
}
// decision enum per Doc D T3 §2: pending(琥珀) / published(绿) / discarded(灰) —
// this is the evolution record's human verdict, distinct from a version's own
// draft/published/deprecated lifecycle status above.
function slDecisionLabel(d) {
  return d === 'published' ? '已发布' : d === 'discarded' ? '已放弃' : '待裁定';
}
function slDecisionClass(d) {
  return d === 'published' ? 'published' : d === 'discarded' ? 'discarded' : 'pending';
}
// Doc D doesn't pin down suggestion's exact enum — rendering whatever string
// the backend sends both as the badge's modifier class (falls back to the
// unmodified green base style for any unrecognized value) and, defensively,
// as its own label so an unexpected value still reads instead of showing blank.
function slSuggestionLabel(s) {
  return s === 'publish' ? '建议发布' : s === 'discard' ? '建议放弃' : s === 'inconclusive' ? '结论不明确' : (s || '');
}
function slFmtMetric(v) {
  if (v == null) return '—';
  if (typeof v === 'number') return Number.isInteger(v) ? String(v) : v.toFixed(2);
  if (typeof v === 'boolean') return v ? '✓' : '✗';
  return String(v);
}
// report.baseline / report.candidate shapes aren't pinned down by the
// contract beyond "指标对比" — defensively union whatever keys either side
// has rather than assuming a fixed metric set (diagram-kind skills likely
// report pass@1/pass@3-style numbers; doc-kind skills likely report a
// structural-completeness score — both should render through this same path).
function slReportMetricRows(report) {
  const baseline = (report && report.baseline) || {};
  const candidate = (report && report.candidate) || {};
  const keys = Array.from(new Set([...Object.keys(baseline), ...Object.keys(candidate)]));
  if (keys.length === 0) return [];
  return keys.map((k) => ({ k, baseline: slFmtMetric(baseline[k]), candidate: slFmtMetric(candidate[k]) }));
}
function slRelativeTime(iso) {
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

// ─── card grid ────────────────────────────────────────────────────────────
function SlCard({ dshStats, skill, series, totalStat, onOpen }) {
  const pub = skill.published_version;
  const boundAgent = skill.bound_agent || (totalStat && totalStat.bound_agent) || null;
  const snapshotMissing = !!boundAgent && dshStats?.dsh_counts_status !== "snapshot";
  const totalEvents = snapshotMissing ? null : (totalStat && totalStat.events) ?? 0;
  const todayCalls = (totalStat && totalStat.today_calls) ?? 0;
  const weekCalls = (totalStat && totalStat.week_calls) ?? 0;
  return (
    <button type="button" className="sl-card" onClick={onOpen}>
      <div className="sl-card-row">
        <span className="sl-card-name" title={skill.name}>{skill.name}</span>
        <span className={`sl-kind-badge ${skill.kind || ''}`}>{slKindLabel(skill.kind)}</span>
      </div>
      {boundAgent && (
        <div
          style={{
            display: 'inline-flex',
            alignItems: 'center',
            alignSelf: 'flex-start',
            gap: '4px',
            padding: '2.5px 9px',
            borderRadius: '999px',
            fontSize: '10.5px',
            fontWeight: 600,
            color: 'var(--blue)',
            background: 'var(--blue-soft)',
            border: '1px solid color-mix(in srgb, var(--blue) 36%, transparent)',
            lineHeight: 1.4,
            maxWidth: '100%',
            overflow: 'hidden',
            textOverflow: 'ellipsis',
            whiteSpace: 'nowrap',
          }}
          title={`🤖 ${boundAgent.runtime || 'DeepSeek'} · ${boundAgent.code || ''} ${boundAgent.name || ''}`.trim()}
        >
          {`🤖 ${boundAgent.runtime || 'DeepSeek'} · ${boundAgent.code || ''} ${boundAgent.name || ''}`.trim()}
        </div>
      )}
      <div className="sl-card-meta">
        <span className="sl-ver">{pub ? `v${pub.version}` : '未发布'}</span>
        {skill.origin === 'demo' && <span className="sl-demo-chip">演示条目</span>}
        {skill.status && <span className="sl-status-chip">{skill.status}</span>}
      </div>
      <div className="sl-card-desc">{skill.description || '—'}</div>
      {snapshotMissing && <div className="sl-card-desc">调用统计待同步 · 当前调用数未知</div>}
      {totalEvents > 0 && (
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            flexWrap: 'wrap',
            gap: '5px',
            padding: '4px 8px',
            borderRadius: '7px',
            background: todayCalls > 0 ? 'var(--accent-soft)' : 'var(--bg)',
            border: todayCalls > 0 ? '1px solid var(--accent-line)' : '1px solid var(--line)',
            fontFamily: 'var(--font-mono)',
            fontSize: '10.5px',
            color: 'var(--ink-2)',
            lineHeight: 1.4,
          }}
        >
          <span style={{ fontWeight: 700, color: todayCalls > 0 ? 'var(--accent)' : 'var(--ink-2)' }}>
            {`🔥 今日 ${todayCalls} 次`}
          </span>
          <span style={{ color: 'var(--muted)' }}>｜</span>
          <span style={{ fontWeight: 600 }}>{`本周 ${weekCalls} 次`}</span>
          <span style={{ color: 'var(--muted)' }}>｜</span>
          <span style={{ fontWeight: 600 }}>{`近 ${dshStats?.days || 84} 天 ${totalEvents} 次`}</span>
        </div>
      )}
      {/* 28 天迷你趋势（2026-07 图表增量）：series 缺失（demo/不可观测）时
          ScSparkline 返回 null——整个区域不渲染，卡片不为空数据留白。 */}
      {Array.isArray(series) && (
        <div className="sl-card-spark slc"><ScSparkline series={series} /></div>
      )}
      {boundAgent && /^de0[1-5]-/.test(skill.slug) && (
        <div style={{fontSize:11,color:'var(--ink-3)',lineHeight:1.6}}>
          <div>今日 · {dshSourceText(dshStats?.dsh_sources?.by_skill?.[skill.slug])}</div>
          {dshStats?.dsh_sources?.week_by_skill?.[skill.slug] &&
            <div>本周 · {dshSourceText(dshStats.dsh_sources.week_by_skill[skill.slug])}</div>}
          {dshStats?.dsh_sources?.window_by_skill?.[skill.slug] &&
            <div>近 {dshStats.days} 天 · {dshSourceText(dshStats.dsh_sources.window_by_skill[skill.slug])}</div>}
        </div>)}
      <div className="sl-card-foot">
        <span>版本 {skill.versions_count ?? 0}</span>
        <span>进化 {skill.evolutions_count ?? 0}</span>
      </div>
    </button>
  );
}

// ─── evolve SSE panel (status timeline + streaming draft + experiment lines
// + baseline-vs-candidate report + publish/discard) ────────────────────────
const SL_EVOLVE_STEP_LABELS = ['分析现版', '起草候选', '沙盒实验', '出具报告'];

function SlEvolvePanel({ panel, onDecide, decideBusy }) {
  return (
    <div className="skd-evolve-panel">
      <div className="skd-evolve-status-list">
        {panel.statusLines.length === 0 && panel.running && (
          <div className="skd-evolve-status-line"><span className="skd-evolve-step-idx">…</span><span>启动中…</span></div>
        )}
        {panel.statusLines.map((t, i) => (
          <div className="skd-evolve-status-line" key={i}>
            <span className="skd-evolve-step-idx">{i < SL_EVOLVE_STEP_LABELS.length ? SL_EVOLVE_STEP_LABELS[i] : `第 ${i + 1} 步`}</span>
            <span>{t}</span>
          </div>
        ))}
      </div>

      {panel.draft && (
        <div>
          <div className="proj-modal-section-label">候选内容（流式）</div>
          <pre className="skd-evolve-draft-pre">{panel.draft}</pre>
        </div>
      )}

      {panel.expLines.length > 0 && (
        <div>
          <div className="proj-modal-section-label">沙盒实验</div>
          {panel.expLines.map((l, i) => (
            <div className={`skd-evolve-exp-line ${l.ok ? 'ok' : 'bad'}`} key={i}>
              <span className="mark">{l.ok ? '✓' : (l.mark || '·')}</span><span>{l.text}</span>
            </div>
          ))}
        </div>
      )}

      {panel.report && (
        <div className="skd-report-card">
          <div className="proj-modal-section-label">报告</div>
          {slReportMetricRows(panel.report).length > 0 ? (
            <table className="skd-report-table">
              <thead><tr><th>指标</th><th>基线</th><th>候选</th></tr></thead>
              <tbody>
                {slReportMetricRows(panel.report).map((row) => (
                  <tr key={row.k}><td>{row.k}</td><td>{row.baseline}</td><td>{row.candidate}</td></tr>
                ))}
              </tbody>
            </table>
          ) : (
            <div className="skd-empty-line">报告未包含可对比指标</div>
          )}
          {panel.report.samples != null && (
            <div className="skd-report-samples">
              {/* 联合验收 Bug 1：report.samples 实测是 8 个逐样例明细对象的数组
                  （契约如此），直接作 React child 渲染抛 "Objects are not valid
                  as a React child"，且当时无错误边界 → 整个 App 被 React 卸载成
                  白屏。数组显示条数，标量原样显示；更深的形状异常由外层
                  SlErrorBoundary 兜底（见 SlDetailModal 内的包装）。 */}
              样例数：{Array.isArray(panel.report.samples) ? panel.report.samples.length : panel.report.samples}
            </div>
          )}
          {panel.report.suggestion && (
            <span className={`skd-suggestion-badge ${panel.report.suggestion}`}>{slSuggestionLabel(panel.report.suggestion) || panel.report.suggestion}</span>
          )}
          {panel.report.note && <div className="skd-report-note">{panel.report.note}</div>}
        </div>
      )}

      {panel.error && <div className="hz-error">{panel.error}</div>}

      {panel.done != null && panel.report && (
        <div className="skd-decide-actions">
          {/* P1-2: decide 请求 in-flight 期间禁用（decideBusy 与历史行的裁定
              按钮共用同一面旗，见 SlDetailModal），防双击/双开双裁。 */}
          <button className="hdr-btn" disabled={decideBusy} onClick={() => onDecide('discard')}>放弃</button>
          <button className="hdr-btn primary" disabled={decideBusy} onClick={() => onDecide('publish')}>{decideBusy ? '裁定中…' : '发布此版本'}</button>
        </div>
      )}
      {panel.running && <div className="skd-evolve-running-hint">进化中，请勿关闭此窗口…</div>}
    </div>
  );
}

// ─── minimal error boundary（联合验收 Bug 1 的第二道防线）───────────────────
// 进化面板渲染的是后端塑形的数据（report 的 metrics/samples/suggestion/note
// 等字段契约未完全钉死）。此前任何未预料的形状会让 React 在 render 抛错后把
// 整棵树卸载成白屏（实测复现）。这个极简 boundary 把爆炸半径钉死在面板内：
// 出错只在面板位置显示红字 + 提供「关闭面板」逃生口——面板可能在 running 态
// 崩溃，此时 modal 的 ✕ 和 ESC 都被 evolveRunning 禁用着，必须有独立复位
// 路径——绝不再把整个应用带崩。
// 生命周期说明：boundary 只在 evolvePanel != null 时挂载（见下方 render 处的
// 条件分支）；onReset 清空面板即整体卸载，下次触发进化重新挂载一个全新实例，
// error 态自然归零，无需 key 重置技巧。
class SlErrorBoundary extends React.Component {
  constructor(props) {
    super(props);
    this.state = { error: null };
  }
  static getDerivedStateFromError(error) {
    return { error };
  }
  componentDidCatch(error, info) {
    try { console.error('[SkillLibrary] 进化面板渲染出错:', error, info && info.componentStack); } catch (e) { /* console 不可用则静默 */ }
  }
  render() {
    if (this.state.error) {
      const msg = (this.state.error && this.state.error.message) ? this.state.error.message : String(this.state.error);
      return (
        <div className="skd-evolve-panel">
          <div className="hz-error">进化面板渲染出错：{msg} — 已隔离在面板内，应用其余部分不受影响；可关闭面板后重试，或刷新页面。</div>
          <div className="skd-decide-actions">
            <button className="hdr-btn" onClick={() => this.props.onReset?.()}>关闭面板</button>
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}

// ─── detail modal ─────────────────────────────────────────────────────────
// `stats` = SkillLibraryView 挂载时一次拉取的 GET /api/skills/stats 快照——
// 详情打开不再单独请求（任务契约）；stats 加载失败/未就绪时两个统计块显示
// 温和占位，不影响详情其余部分。
function SlDetailModal({ skillId, me, stats, onClose, onChanged }) {
  const [state, setState] = useSL({ loading: true, error: null, data: null });
  const [evolvePanel, setEvolvePanel] = useSL(null);
  // 联合追加：版本历史 [查看内容] 打开的版本 content_md 查看器
  // {version, status, text, loading}。这让进化产生的候选版本（draft）与发布版
  // 内容可以并排人工比对——正是"实验→人工裁定"要看的东西。
  const [versionViewer, setVersionViewer] = useSL(null);
  const [toast, setToast] = useSL('');
  const toastTimerRef = useRefSL(null);
  // P1-2: 裁定请求 in-flight 旗——面板按钮与历史行按钮共用这一面旗（UI 禁用
  // 走 state；再入闸走 ref，因为 setState 是异步的，双击第二下可能在重渲染
  // 落地前就到达，读 state 会拿到过期的 false）。
  const [decideBusy, setDecideBusy] = useSL(false);
  const decideBusyRef = useRefSL(false);
  // P1-4: 进化 SSE 的取消把手。fetch 挂上它的 signal 后，组件卸载（切走视图）
  // 或错误边界收面板时 abort()，服务端生成器随断连一起取消，不再后台烧配额。
  const evolveAbortRef = useRefSL(null);
  // P2-5: [查看内容] 竞态防护——记录"当前想看的目标版本 id"。快速连点两个
  // 版本时，慢的旧响应回来只在目标未变时才允许写入/收窗/弹 toast。
  const versionTargetRef = useRefSL(null);

  const canEvolve = hzCan(me?.role, 'evolve_skill');
  const evolveRunning = !!(evolvePanel && evolvePanel.running);

  const load = useCallbackSL(async () => {
    setState((s) => ({ loading: true, error: null, data: s.data }));
    try {
      const r = await hzFetch(`/api/skills/${encodeURIComponent(skillId)}`);
      if (!r.ok) throw new Error('HTTP ' + r.status);
      const j = await r.json();
      setState({ loading: false, error: null, data: j });
    } catch (e) {
      setState({ loading: false, error: e?.message || '网络错误', data: null });
    }
  }, [skillId]);

  useEffectSL(() => { load(); }, [load]);

  useEffectSL(() => {
    const onEsc = (e) => {
      if (e.key !== 'Escape') return;
      // 层级：先关嵌套的版本内容查看器，再一次 ESC 才轮到详情本身
      if (versionViewer) { setVersionViewer(null); return; }
      if (!evolveRunning) onClose();
    };
    document.addEventListener('keydown', onEsc);
    return () => document.removeEventListener('keydown', onEsc);
  }, [onClose, evolveRunning, versionViewer]);

  useEffectSL(() => () => { if (toastTimerRef.current) clearTimeout(toastTimerRef.current); }, []);

  // P1-4: 卸载即中止进化 SSE。modal 的 ✕/ESC/遮罩在 running 态都被禁用，但
  // 整个视图切走（app.jsx 卸载 SkillLibraryView）时 modal 会连带卸载——此前
  // 后台流继续读、后端继续跑（一次进化最多 32 次 LLM 调用）。abort 让浏览器
  // 断开连接，服务端 SSE 生成器随之取消。
  useEffectSL(() => () => { if (evolveAbortRef.current) evolveAbortRef.current.abort(); }, []);

  function showToast(text) {
    if (toastTimerRef.current) clearTimeout(toastTimerRef.current);
    setToast(text);
    toastTimerRef.current = setTimeout(() => setToast(''), 3200);
  }

  function applyEvolveEvent(ev) {
    setEvolvePanel((p) => {
      if (!p) return p;
      switch (ev.type) {
        case 'status':
          return { ...p, statusLines: [...p.statusLines, ev.text || ''] };
        case 'draft_delta':
          return { ...p, draft: p.draft + (ev.delta || '') };
        case 'exp_line':
          return { ...p, expLines: [...p.expLines, { mark: ev.mark || '·', text: ev.text || '', ok: !!ev.ok }] };
        case 'report':
          return { ...p, report: ev };
        case 'done':
          return { ...p, running: false, done: ev.evolution_id != null ? ev.evolution_id : true };
        case 'error':
          return { ...p, running: false, error: ev.message || '进化失败' };
        default:
          return p; // forward-compatible: ignore unknown event types
      }
    });
    if (ev.type === 'done') { load(); onChanged?.(); }
  }

  async function startEvolve() {
    if (evolveRunning) return;
    // P1-4: 每次进化配一个 AbortController，signal 挂进 fetch。abort 的两个
    // 触发点：① 组件卸载 cleanup（上方 effect）——切走视图不再后台烧配额；
    // ② 错误边界的 [关闭面板]（面板已崩、没人在看，同样不该继续烧）。
    const ctrl = new AbortController();
    evolveAbortRef.current = ctrl;
    setEvolvePanel({ running: true, statusLines: [], draft: '', expLines: [], report: null, done: null, error: null });
    try {
      const resp = await hzFetch(`/api/skills/${encodeURIComponent(skillId)}/evolve`, { method: 'POST', signal: ctrl.signal });
      if (resp.status === 403) { setEvolvePanel(null); showToast('无权限：需要 Admin 或 Engineer 角色'); return; }
      if (!resp.ok || !resp.body) throw new Error('HTTP ' + resp.status);
      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let buf = '';
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        let idx;
        while ((idx = buf.indexOf('\n\n')) >= 0) {
          const line = buf.slice(0, idx).trim();
          buf = buf.slice(idx + 2);
          if (!line.startsWith('data:')) continue;
          let ev;
          try { ev = JSON.parse(line.slice(5).trim()); } catch (e) { continue; }
          applyEvolveEvent(ev);
        }
      }
      // Stream ended without a terminal done/error event (connection dropped mid-flight).
      setEvolvePanel((p) => (p && p.running ? { ...p, running: false, error: p.error || '连接意外结束' } : p));
    } catch (e) {
      // P1-4: 主动 abort（卸载/收面板）会让 fetch 或 reader.read() 抛
      // AbortError——那是取消不是故障，静默退出即可（组件多半已卸载，也不该
      // 再 setState 弹"连接失败"）。
      if (ctrl.signal.aborted) return;
      setEvolvePanel((p) => (p ? { ...p, running: false, error: e?.message || '连接失败' } : p));
    } finally {
      if (evolveAbortRef.current === ctrl) evolveAbortRef.current = null;
    }
  }

  // 裁定入口有两个（联合验收缺口 2）：① SSE 面板报告下方的 [发布此版本]/[放弃]；
  // ② 进化历史里 pending 行的行尾小按钮——SSE 面板一旦关闭（误触遮罩/浏览器
  // 重启/面板渲染崩溃），pending 进化若无 ② 就成了孤儿，违反 FR-D4"人工裁定"
  // 闭环。两处共用这一个函数，evolutionId 由调用方显式传入。
  async function decide(evolutionId, decision) {
    // P1-2: 同步再入闸——双击/面板与历史行双开时，第二次调用直接弹回。
    if (decideBusyRef.current) return;
    // evolvePanel.done 在后端 done 事件缺 evolution_id 时是 true（布尔占位，
    // 见 applyEvolveEvent）——那不是可用的 id，不能拿去拼 URL。
    if (evolutionId == null || evolutionId === true) { showToast('缺少进化 ID，无法裁定'); return; }
    if (decision === 'publish' && !window.confirm('确认发布此候选版本？发布后旧版本将转为 deprecated。')) return;
    decideBusyRef.current = true;
    setDecideBusy(true); // 禁用全部裁定按钮（SSE 面板 + 历史行共用）
    try {
      const resp = await hzFetch(`/api/skill-evolutions/${encodeURIComponent(evolutionId)}/decide`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ decision }),
      });
      // 409 = 已被（并发地）裁定过 / 进化尚未就绪——刷新详情拿最新裁定状态。
      if (resp.status === 409) { showToast('该进化已被裁定或尚未就绪，已刷新'); clearPanelIfDecided(evolutionId); load(); return; }
      if (resp.status === 403) { showToast('无权限：需要 Admin 或 Engineer 角色'); return; }
      if (!resp.ok) { showToast('操作失败：HTTP ' + resp.status); return; }
      showToast(decision === 'publish' ? '已发布新版本' : '已放弃候选版本');
      clearPanelIfDecided(evolutionId);
      load();
      onChanged?.();
    } catch (e) {
      showToast('操作失败：网络错误');
    } finally {
      decideBusyRef.current = false;
      setDecideBusy(false);
    }
  }
  // 只有当被裁定的正是当前面板对应的那条进化时才收起面板——从历史行裁定
  // 另一条 pending 时，正在查看的面板不应被无关操作清掉。
  function clearPanelIfDecided(evolutionId) {
    setEvolvePanel((p) => (p && p.done === evolutionId ? null : p));
  }

  // 联合追加：拉取某版本的 content_md 原文（GET /api/skill-versions/{vid}/content
  // → text/plain；404 = 无内容 → toast 收窗，不渲染空白）。
  // P2-5 竞态防护：快速连点两个版本时，先点的慢响应可能在后点的窗口打开后才
  // 回来，直接 set 会用旧版本内容覆盖新窗（错误分支同理会错误地关掉新窗）。
  // 请求发起时把目标 id 记进 versionTargetRef，每个异步边界之后都核对
  // "当前查看目标是否还是我"，不是就整段丢弃。
  async function openVersionContent(v) {
    if (v.id == null) { showToast('缺少版本 ID，无法查看'); return; }
    versionTargetRef.current = v.id;
    setVersionViewer({ version: v.version, status: v.status, text: '', loading: true });
    const isCurrent = () => versionTargetRef.current === v.id;
    try {
      const resp = await hzFetch(`/api/skill-versions/${encodeURIComponent(v.id)}/content`);
      if (!isCurrent()) return; // 过期响应——用户已切去看别的版本
      if (resp.status === 404) { setVersionViewer(null); showToast('该版本无内容'); return; }
      if (!resp.ok) { setVersionViewer(null); showToast('加载失败：HTTP ' + resp.status); return; }
      const text = await resp.text();
      if (!isCurrent()) return;
      setVersionViewer((vv) => (vv ? { ...vv, text, loading: false } : vv));
    } catch (e) {
      if (!isCurrent()) return;
      setVersionViewer(null);
      showToast('加载失败：网络错误');
    }
  }

  const data = state.data;
  const skill = data && data.skill;
  const versions = (data && Array.isArray(data.versions)) ? data.versions : [];
  const evolutions = (data && Array.isArray(data.evolutions)) ? data.evolutions : [];

  return (
    <div className="proj-modal-overlay" onClick={() => { if (!evolveRunning) onClose(); }}>
      <div className="proj-modal skd-modal" onClick={(e) => e.stopPropagation()}>
        <div className="proj-modal-head">
          <span className="proj-modal-title">{skill ? skill.name : `Skill #${skillId}`}</span>
          {skill && <span className={`sl-kind-badge ${skill.kind || ''}`}>{slKindLabel(skill.kind)}</span>}
          {skill && skill.origin === 'demo' && <span className="sl-demo-chip">演示条目</span>}
          <div className="proj-modal-spacer" />
          <button className="proj-modal-close" onClick={onClose} aria-label="关闭" disabled={evolveRunning} title={evolveRunning ? '进化中，请稍候' : '关闭'}>✕</button>
        </div>
        <div className="proj-modal-body skd-body">
          {state.loading && !data && <div className="proj-modal-empty">加载中…</div>}
          {state.error && <div className="proj-modal-empty error">加载失败：{state.error}</div>}
          {!state.error && skill && (
            <>
              <div className="skd-desc">{skill.description || '（无描述）'}</div>

              <div className="proj-modal-section-label">使用说明 · content_md</div>
              <div className="skd-md-wrap">
                {data.content_md ? <MdLite text={data.content_md} /> : <div className="skd-empty-line">该 Skill 未提供 content_md</div>}
              </div>

              {/* ── 统计两块（2026-07 图表增量）：单 skill 热力图 + 构建历程。
                  数据来自列表视图一次拉取的 stats 快照；series 无此 slug =
                  映射覆盖不到（demo/mermaid-lite）或窗口内确无事件 → 空态
                  文案，不编数字。 */}
              <div className="proj-modal-section-label">使用热力图（{stats ? `${stats.days} 天` : '84 天'}）</div>
              <div className="slc skd-stats-block">
                {stats ? (
                  <>
                    <ScHeatmap series={stats.series && skill.slug ? stats.series[skill.slug] : null}
                               start={stats.start} days={stats.days} hoverUnit="次"
                               emptyText="暂无使用事件（口径见脚注）" />
                    <div className="slc-block-foot" title={stats.mapping_note}>{stats.mapping_note}</div>
                  </>
                ) : (
                  <div className="skd-empty-line">统计数据不可用（可回列表点"刷新"重试）</div>
                )}
              </div>

              <div className="proj-modal-section-label">构建历程</div>
              <div className="slc skd-stats-block">
                {stats ? (
                  <ScTimeline events={(stats.events || []).filter((ev) => ev.skill_slug === skill.slug)} />
                ) : (
                  <div className="skd-empty-line">统计数据不可用（可回列表点"刷新"重试）</div>
                )}
              </div>

              <div className="proj-modal-section-label">版本历史</div>
              <div className="skd-version-list">
                {versions.length === 0 && <div className="skd-empty-line" style={{ padding: '10px 12px' }}>暂无版本</div>}
                {versions.map((v) => (
                  <div className="skd-version-row" key={v.id}>
                    <span className="skd-ver">v{v.version}</span>
                    <span className={`skd-version-status ${v.status || ''}`}>{slVersionStatusLabel(v.status)}</span>
                    <span className="skd-version-changelog" title={v.changelog || ''}>{v.changelog || '—'}</span>
                    <span className="skd-version-time">{slRelativeTime(v.created_at)}</span>
                    {/* 联合追加：has_content（GET /api/skills/{id} versions[] 增量字段）
                        时提供 [查看内容]——draft 候选与 published 现版可并排比对。
                        只读操作，不设 RBAC 门槛。 */}
                    {v.has_content && (
                      <button className="skd-version-view-btn" onClick={() => openVersionContent(v)}>查看内容</button>
                    )}
                  </div>
                ))}
              </div>

              <div className="proj-modal-section-label">进化历史</div>
              <div className="skd-evo-list">
                {evolutions.length === 0 && <div className="skd-empty-line" style={{ padding: '10px 12px' }}>暂无进化记录</div>}
                {evolutions.map((e) => (
                  <div className="skd-evo-row" key={e.id}>
                    <span className={`skd-decision-badge ${slDecisionClass(e.decision)}`}>{slDecisionLabel(e.decision)}</span>
                    <span className="skd-evo-summary" title={e.summary || ''}>{e.summary || '—'}</span>
                    <span className="skd-evo-time">{slRelativeTime(e.decided_at || e.created_at)}</span>
                    {/* 联合验收缺口 2（FR-D4 人工裁定闭环）：pending 行自带裁定
                        入口。SSE 面板关闭后这里是该条进化仅剩的裁定路径。pending
                        判定复用 slDecisionClass，与左侧徽章的显示口径完全一致；
                        hzCan('evolve_skill') 门控与「触发进化」按钮同一变量。 */}
                    {slDecisionClass(e.decision) === 'pending' && canEvolve && (
                      <span className="skd-evo-row-actions">
                        {/* P1-2: decideBusy 与 SSE 面板按钮共用——任一处裁定
                            in-flight 时两处全部禁用，防双开双裁。 */}
                        <button className="skd-evo-row-btn primary" disabled={decideBusy} onClick={() => decide(e.id, 'publish')}>发布</button>
                        <button className="skd-evo-row-btn" disabled={decideBusy} onClick={() => decide(e.id, 'discard')}>放弃</button>
                      </span>
                    )}
                  </div>
                ))}
              </div>

              <div className="skd-evolve-zone">
                {!evolvePanel ? (
                  canEvolve ? (
                    <button className="hdr-btn primary" onClick={startEvolve}>触发进化</button>
                  ) : (
                    <div className="skd-noperm">仅 Admin / Engineer 可触发 Skill 进化</div>
                  )
                ) : (
                  <SlErrorBoundary onReset={() => {
                    // P1-4: 面板崩溃后没人在看这条流了，收面板时一并 abort，
                    // 否则后台 SSE 继续烧配额（与卸载 cleanup 同一把手）。
                    if (evolveAbortRef.current) { evolveAbortRef.current.abort(); evolveAbortRef.current = null; }
                    setEvolvePanel(null);
                  }}>
                    <SlEvolvePanel panel={evolvePanel} decideBusy={decideBusy} onDecide={(decision) => decide(evolvePanel.done, decision)} />
                  </SlErrorBoundary>
                )}
              </div>
            </>
          )}
        </div>
      </div>
      {/* 版本 content_md 查看器——嵌套在详情 modal 之上；点击遮罩只关自己
          （stopPropagation 阻断外层遮罩的 onClick），ESC 层级见上方 effect */}
      {versionViewer && (
        <div className="proj-modal-overlay" onClick={(ev) => { ev.stopPropagation(); setVersionViewer(null); }}>
          <div className="proj-modal skd-version-content-modal" onClick={(ev) => ev.stopPropagation()}>
            <div className="proj-modal-head">
              <span className="proj-modal-title">
                {(skill ? skill.name : `Skill #${skillId}`)} · v{versionViewer.version} · {slVersionStatusLabel(versionViewer.status)}
              </span>
              <div className="proj-modal-spacer" />
              <button className="proj-modal-close" onClick={() => setVersionViewer(null)} aria-label="关闭">✕</button>
            </div>
            <div className="proj-modal-body">
              {versionViewer.loading ? <div className="proj-modal-empty">加载中…</div> : <MdLite text={versionViewer.text} />}
            </div>
          </div>
        </div>
      )}
      {toast && <div className="av-toast">{toast}</div>}
    </div>
  );
}

// ─── main view ──────────────────────────────────────────────────────────────
// `authVersion`（app.jsx）：登录/登出/换租户时 bump——stats 与 skills 都是
// 租户视角数据，须随身份重拉（与 MarketView 同一模式）。
function SkillLibraryView({ me, authVersion }) {
  const [skills, setSkills] = useSL([]);
  const [loaded, setLoaded] = useSL(false);
  const [error, setError] = useSL(null);
  const [query, setQuery] = useSL('');
  const [kindFilter, setKindFilter] = useSL(() => {
    const q = new URLSearchParams(window.location.search);
    return q.get('view') === 'library' && q.get('kind') === 'dsh' ? 'dsh' : 'all';
  });
  const [selectedId, setSelectedId] = useSL(null);
  // 统计快照（2026-07 图表增量）：挂载时一次 GET /api/skills/stats，概览/
  // 卡片 sparkline/详情两块全部消费这一份；失败只打概览区横幅，其余功能照常。
  const [stats, setStats] = useSL(null);
  const [statsError, setStatsError] = useSL(null);
  const [statsLoading, setStatsLoading] = useSL(true);
  const refreshSilentBusyRef = useRefSL(false);
  const statsSilentBusyRef = useRefSL(false);

  const refresh = useCallbackSL(async () => {
    try {
      const resp = await hzFetch('/api/skills', { cache: 'no-store' });
      if (!resp.ok) throw new Error('HTTP ' + resp.status);
      const j = await resp.json();
      setSkills(Array.isArray(j.skills) ? j.skills : []);
      setError(null);
    } catch (e) {
      setError(e?.message || '网络错误');
    } finally {
      setLoaded(true);
    }
  }, []);

  const loadStats = useCallbackSL(async () => {
    setStatsLoading(true);
    try {
      const resp = await hzFetch('/api/skills/stats', { cache: 'no-store' });
      if (!resp.ok) throw new Error('HTTP ' + resp.status);
      const j = await resp.json();
      setStats(j);
      setStatsError(null);
    } catch (e) {
      setStatsError(e?.message || '网络错误');
    } finally {
      setStatsLoading(false);
    }
  }, []);

  // 静默轮询（3.5s）：不置 statsLoading(true)，避免热力图/排行条重挂载闪烁；
  // 演示者在旁边 DeepSeek Harness 点击 [▶ 立即派工] 后，3 秒内自动真实跳升 +1。
  const refreshSilent = useCallbackSL(async () => {
    if (refreshSilentBusyRef.current) return;
    refreshSilentBusyRef.current = true;
    try {
      const resp = await hzFetch('/api/skills', { cache: 'no-store' });
      if (!resp.ok) return;
      const j = await resp.json();
      if (Array.isArray(j.skills)) {
        setSkills(j.skills);
        setError(null);
        setLoaded(true);
      }
    } catch (e) {
      /* 静默轮询网络抖动不打断当前已渲染视图 */
    } finally {
      refreshSilentBusyRef.current = false;
    }
  }, []);

  const loadStatsSilent = useCallbackSL(async () => {
    if (statsSilentBusyRef.current) return;
    statsSilentBusyRef.current = true;
    try {
      const resp = await hzFetch('/api/skills/stats', { cache: 'no-store' });
      if (!resp.ok) throw new Error('HTTP ' + resp.status);
      const j = await resp.json();
      setStats(j);
      setStatsError(null);
    } catch (e) {
      setStatsError('当前连接异常，以下为上次同步结果');
    } finally {
      statsSilentBusyRef.current = false;
    }
  }, []);

  // authVersion 变化（登录/登出）→ 列表与统计都按新身份重拉；401 由 hzFetch
  // 统一清 token 并触发 app 级 onAuthChanged → authVersion bump → 走到这里。
  useEffectSL(() => { refresh(); loadStats(); }, [refresh, loadStats, authVersion]);

  useEffectSL(() => {
    const timer = setInterval(() => {
      refreshSilent();
      loadStatsSilent();
    }, 3500);
    return () => clearInterval(timer);
  }, [refreshSilent, loadStatsSilent, authVersion]);

  const refreshAll = useCallbackSL(() => { refresh(); loadStats(); }, [refresh, loadStats]);

  const list = skills.filter((s) => {
    const boundAgent = s.bound_agent || (stats?.totals?.[s.slug]?.bound_agent) || null;
    if (kindFilter === 'dsh') {
      if (!/^DE-0[1-5]$/.test(boundAgent?.code || '')) return false;
    } else if (kindFilter !== 'all' && s.kind !== kindFilter) {
      return false;
    }
    if (query.trim()) {
      const q = query.trim().toLowerCase();
      const hitName = String(s.name || '').toLowerCase().includes(q);
      const hitDesc = String(s.description || '').toLowerCase().includes(q);
      const hitSlug = String(s.slug || '').toLowerCase().includes(q);
      const hitAgentCode = String(boundAgent?.code || '').toLowerCase().includes(q);
      const hitAgentName = String(boundAgent?.name || '').toLowerCase().includes(q);
      if (!hitName && !hitDesc && !hitSlug && !hitAgentCode && !hitAgentName) return false;
    }
    return true;
  });

  return (
    <div className="proj-view">
      <div className="proj-head">
        <div className="proj-head-l">
          <h1>Skill Library</h1>
          <p>五岗调用包含演示预置与实测派工。点击技能卡可查看详情。</p>
        </div>
        <div className="proj-head-r">
          <button className="hdr-btn" onClick={refreshAll} title="重新拉取 Skill 列表与使用统计">刷新</button>
          {/* 旧「注册新 Skill」入口范围外（Doc B §9-5 待拍板），保留但不接线 */}
          <button className="hdr-btn primary" disabled title="范围外 — 待拍板（Doc B §9-5）">+ 注册新 Skill</button>
        </div>
      </div>

      {error && <div className="av-fetch-warn" style={{ margin: '12px 32px 0' }}>加载 Skill 列表失败：{error}（后端可能未就绪，可点击"刷新"重试）</div>}

      {/* 库级统计概览（2026-07 图表增量）：热力图 + 用量排行，插在头部与卡片
          网格之间；统计失败只在这块打横幅（SkillStatsOverview 内部），列表照常。 */}
      {kindFilter === 'dsh'
        ? <div style={{margin:'4px 32px 12px'}}><DshBillingStrip frame={{stats: statsError ? null : stats, message: statsError ? '统计暂不可用，正在重试' : ''}}/></div>
        : <SkillStatsOverview stats={stats} error={statsError} loading={statsLoading} />}

      <div className="proj-toolbar">
        <div className="proj-filter-group">
          {SL_KIND_TABS.map((k) => (
            <button key={k.id} className={kindFilter === k.id ? 'on' : ''} onClick={() => setKindFilter(k.id)}>{k.label}</button>
          ))}
        </div>
        <input className="proj-search" placeholder="按名称 / 描述 / 数字员工 (如 DE-01、租赁费) 搜索…" value={query} onChange={(e) => setQuery(e.target.value)} />
        <div className="proj-toolbar-spacer" />
        <span className="sl-count">{loaded ? `${list.length} / ${skills.length}` : '加载中…'}</span>
      </div>

      {!loaded ? (
        <div className="proj-empty">加载中…</div>
      ) : skills.length === 0 ? (
        <div className="proj-empty">暂无 Skill</div>
      ) : list.length === 0 ? (
        <div className="proj-empty">没有匹配当前筛选条件的 Skill</div>
      ) : (
        <div className="sl-grid">
          {list.map((s) => (
            <SlCard key={s.id} skill={s} dshStats={stats}
                    series={stats && stats.series ? stats.series[s.slug] : null}
                    totalStat={stats && stats.totals ? stats.totals[s.slug] : null}
                    onOpen={() => setSelectedId(s.id)} />
          ))}
        </div>
      )}

      {kindFilter === 'dsh' && <SkillStatsOverview stats={stats} error={statsError} loading={statsLoading} />}
      {selectedId != null && (
        <SlDetailModal skillId={selectedId} me={me} stats={stats}
                       onClose={() => setSelectedId(null)}
                       onChanged={refreshAll} />
      )}
    </div>
  );
}

Object.assign(window, { SkillLibraryView });

// dsh-metrics-v1
