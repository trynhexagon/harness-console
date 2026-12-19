// Harness Console — Agents view (创建 / 删除 Agent，M1 迭代)
// Implements "Hermes Agent 管理原型.dc.html" (2026-07-12 Claude Design handoff).
// API contract: GET/POST/DELETE /api/agents* — see task handoff for exact SSE event shapes.

const {
  useState: useStateAV,
  useEffect: useEffectAV,
  useRef: useRefAV,
} = React;

// ─── static content lifted verbatim from the design spec ────────────────
const AV_EXAMPLE_CHIPS = [
  { label: '例：竞品监测', text: '盯住我们三个主要竞品的产品动态和定价变化，每周给我一份对比摘要' },
  { label: '例：周报整理', text: '把团队每周的项目进展和 Pipeline 运行记录自动汇总成一份周报，周五下班前给我' },
];
const AV_RUNTIME_OPTIONS = [
  { key: 'hermes', label: '◇ Hermes' },
  { key: 'opencode', label: '⌘ OpenCode' },
];

// ─── small helpers (av-prefixed to stay clear of other files' globals) ──
function avKbSize(text) {
  return ((text || '').length / 1024).toFixed(1) + ' KB';
}
function avKbFromNumber(n) {
  return typeof n === 'number' && isFinite(n) ? n.toFixed(1) + ' KB' : null;
}
// Wave 3 rebrand: the non-Hermes runtime is now labeled "OpenCode" everywhere
// (dropped "Claude Code" branding from the picker/labels). `rt` can still be
// the legacy 'claude-code' value on agents created before this change — both
// that and the new 'opencode' value fall through to the same label so old
// registry rows don't show a stale/wrong runtime tag.
function avRtLabel(rt) {
  if (rt === 'deepseek-harness' || rt === 'deepseek') return '🤖 DeepSeek Harness';
  return rt === 'hermes' ? '◇ Hermes' : '⌘ OpenCode';
}
function avRoleColorClass(role) {
  const r = (role || '').toLowerCase();
  if (r.includes('exec') || r.includes('sonnet')) return 'sonnet';
  return 'fable'; // planner / checker / evaluator / unknown
}
function avArtifactChipClass(done, active) {
  return done ? 'ready' : active ? 'generating' : '';
}
function avArtifactChipText(cls) {
  return cls === 'ready' ? '✓ 就绪' : cls === 'generating' ? '生成中' : '待生成';
}
function avMakeInitialSteps() {
  return [0, 1, 2, 3, 4].map((i) => ({
    index: i, id: '', title: '', model: '', role: '', status: 'pending', lines: [],
  }));
}
function avDownloadBlob(filename, text) {
  try {
    const blob = new Blob([text], { type: 'text/markdown;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url; a.download = filename;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 4000);
    return true;
  } catch (e) {
    return false;
  }
}

// ─── Agent registry card ─────────────────────────────────────────────────
// T6: showEntitlement gates the "未开通" chip (only meaningful once you're
// looking at a non-default tenant's market-driven access, not for the
// default fenghuang-tech tenant or while logged out — see AgentsView below
// for the exact condition). T5: canDelete hides the delete action for
// Reviewer/Viewer without touching the built-in-agent protection above it.
function AgentCard({ billingRow, agent, isNew, onOpenFile, onDelete, canDelete, showEntitlement }) {
  const builtin = !!agent.builtin;
  const notEntitled = showEntitlement && agent.entitled === false;
  return (
    <article className="av-card">
      <div className="av-card-row">
        <span
          className="av-card-dot"
          style={{
            background: builtin ? 'var(--green)' : 'var(--accent)',
            boxShadow: isNew ? '0 0 10px var(--accent)' : 'none',
          }}
        />
        <span className="av-card-name">{agent.name}</span>
        {isNew && <span className="av-card-new">NEW</span>}
        {notEntitled && <span className="av-card-unentitled">未开通</span>}
        <span className="av-card-spacer" />
        <span className="av-card-runtime">{avRtLabel(agent.runtime)}</span>
      </div>
      <div className="av-card-codeline">
        <span className="av-card-code">{agent.code}</span>
        <span className="av-card-role">{agent.role}</span>
      </div>
      {billingRow && <div style={{fontSize:12,color:'var(--ink-2)'}}>
        <strong>今日 {billingRow.today_calls} 次</strong> · 本周 {billingRow.week_calls} 次
        <div style={{color:'var(--ink-3)'}}>今日{dshSourceText(billingRow.source)}</div></div>}
      <div className="av-card-desc">
        {agent.desc}
        {notEntitled && <div className="av-card-desc-sub">在 Market 开通后可用</div>}
      </div>
      <div className="av-card-actions">
        <button className="av-card-btn" onClick={() => onOpenFile(agent, 'Agent.md')}>Agent.md</button>
        <button className="av-card-btn" onClick={() => onOpenFile(agent, 'Memory.md')}>Memory.md</button>
      </div>
      <div className="av-card-footer">
        <span className="av-card-meta">{agent.created_label || agent.created_at || ''}</span>
        <span className="av-card-meta">v{agent.version}</span>
        <span className="av-card-spacer" />
        {builtin ? (
          <span className="av-card-builtin-tag">内置 · 不可删除</span>
        ) : canDelete ? (
          <button className="av-card-delete-btn" onClick={() => onDelete(agent)}>删除</button>
        ) : null}
      </div>
    </article>
  );
}

// ─── Create pipeline panel (steps + artifacts + eval report) ────────────
function CreatePipelinePanel(props) {
  const {
    panelRef, agentPreRef, memoryPreRef, evalRef,
    genFailed, creating, genDone, genName, genCode, genRuntime,
    plannerModel, executorModel, elapsed, steps,
    agentMdText, agentMdDone, agentMdSizeKb,
    memoryMdText, memoryMdDone, memoryMdSizeKb,
    evalReport, onClose, onViewAgent, onDownloadAgent, onViewMemory, onDownloadMemory,
  } = props;

  const dotCls = genFailed ? 'failed' : (!creating && genDone) ? 'done' : '';
  const title = genFailed
    ? `创建失败「${genName}」`
    : creating
      ? `正在创建「${genName}」`
      : genDone
        ? `已注册「${genName}」`
        : `创建「${genName}」`;

  const agentChipCls = avArtifactChipClass(agentMdDone, steps[1]?.status === 'active');
  const memoryChipCls = avArtifactChipClass(memoryMdDone, steps[2]?.status === 'active');
  const agentSize = agentMdDone ? (avKbFromNumber(agentMdSizeKb) || avKbSize(agentMdText)) : avKbSize(agentMdText);
  const memorySize = memoryMdDone ? (avKbFromNumber(memoryMdSizeKb) || avKbSize(memoryMdText)) : avKbSize(memoryMdText);
  const agentCursor = creating && !agentMdDone ? '▌' : '';
  const memoryCursor = creating && !memoryMdDone && agentMdDone ? '▌' : '';
  const evalStep = steps.find((s) => (s.role || '').toLowerCase().includes('eval')) || steps[4];

  return (
    <section ref={panelRef} className="av-gen-panel">
      <div className="av-gen-head">
        <span className={`av-gen-dot ${dotCls}`} />
        <div className="av-gen-title">{title}</div>
        <div className="av-gen-meta">
          {genCode ? `${genCode} · ` : ''}{avRtLabel(genRuntime)} · planner={plannerModel || '…'} / executor={executorModel || '…'}
        </div>
        <span className="av-gen-spacer" />
        <div className="av-gen-elapsed">{elapsed.toFixed(1)}s</div>
        {!creating && <button className="av-gen-collapse" onClick={onClose}>收起</button>}
      </div>
      <div className="av-gen-body">
        <div className="av-steps-col">
          {steps.map((s, i) => (
            <div className="av-step" key={s.index ?? i}>
              <div className="av-step-rail">
                <span className={`av-step-icon ${s.status || ''}`}>
                  {s.status === 'done' ? '✓' : s.status === 'failed' ? '✗' : s.status === 'active' ? '●' : '○'}
                </span>
                {i < steps.length - 1 && <span className="av-step-connector" />}
              </div>
              <div className="av-step-body">
                <div className="av-step-headline">
                  <span className={`av-step-badge ${avRoleColorClass(s.role)} ${s.status === 'pending' ? 'pending' : ''}`}>
                    {s.model || (s.status === 'pending' ? '…' : '')}
                  </span>
                  <span className={`av-step-title ${s.status === 'pending' ? 'pending' : ''}`}>{s.title || '等待中…'}</span>
                </div>
                {s.lines.map((ln, j) => (
                  <div className="av-step-line" key={j}>
                    <span className={`av-step-line-mark ${ln.ok ? 'ok' : ''}`}>{ln.mark}</span>
                    <span className="av-step-line-text">{ln.text}</span>
                  </div>
                ))}
              </div>
            </div>
          ))}
        </div>
        <div className="av-artifacts-col">
          <div className="av-artifacts-label">产物 · ARTIFACTS</div>

          <div className="av-artifact">
            <div className="av-artifact-head">
              <span className="av-artifact-tag">MD</span>
              <span className="av-artifact-name">Agent.md</span>
              <span className={`av-artifact-chip ${agentChipCls}`}>{avArtifactChipText(agentChipCls)}</span>
              <span className="av-artifact-spacer" />
              <span className="av-artifact-size">{agentSize}</span>
              {agentMdDone && (
                <>
                  <button className="av-artifact-btn" onClick={onViewAgent}>查看</button>
                  <button className="av-artifact-btn" onClick={onDownloadAgent}>下载</button>
                </>
              )}
            </div>
            <pre ref={agentPreRef} className="av-artifact-pre agent">{agentMdText}{agentCursor}</pre>
          </div>

          <div className="av-artifact">
            <div className="av-artifact-head">
              <span className="av-artifact-tag">MD</span>
              <span className="av-artifact-name">Memory.md</span>
              <span className={`av-artifact-chip ${memoryChipCls}`}>{avArtifactChipText(memoryChipCls)}</span>
              <span className="av-artifact-spacer" />
              <span className="av-artifact-size">{memorySize}</span>
              {memoryMdDone && (
                <>
                  <button className="av-artifact-btn" onClick={onViewMemory}>查看</button>
                  <button className="av-artifact-btn" onClick={onDownloadMemory}>下载</button>
                </>
              )}
            </div>
            <pre ref={memoryPreRef} className="av-artifact-pre memory">{memoryMdText}{memoryCursor}</pre>
          </div>

          {evalReport && (
            <div className="av-eval-card" ref={evalRef}>
              <div className="av-eval-head">
                {/* fallback 用角色词而非写死模型名——正常路径 evalStep.model 来自
                    SSE step 事件（后端真实模型），fallback 只在事件缺失时兜底 */}
                <span className="av-eval-badge">{evalStep?.model || '规划模型'}</span>
                <span className="av-eval-title">评估报告</span>
                <span className="av-eval-spacer" />
                <span className="av-eval-verdict">{evalReport.verdict}</span>
              </div>
              {evalReport.scores.map((sc, i) => (
                <div className="av-eval-score-row" key={i}>
                  <span className="av-eval-score-k">{sc.k}</span>
                  <div className="av-eval-bar"><i style={{ width: `${sc.v}%` }} /></div>
                  <span className="av-eval-score-v">{sc.v}</span>
                </div>
              ))}
              <div className="av-eval-note">{evalReport.note}</div>
            </div>
          )}
        </div>
      </div>
    </section>
  );
}

// ─── MD file viewer modal ─────────────────────────────────────────────────
function MdViewerModal({ viewer, onClose }) {
  if (!viewer) return null;
  const lines = (viewer.text || '').split('\n');
  return (
    <div className="av-modal-overlay" onClick={onClose}>
      <div className="av-modal-viewer" onClick={(e) => e.stopPropagation()}>
        <div className="av-modal-head">
          <span className="av-artifact-tag">MD</span>
          <span className="av-modal-filename">{viewer.fileLabel}</span>
          <span className="av-modal-agent-chip">{viewer.agentLabel}</span>
          <span className="av-modal-spacer" />
          {viewer.downloadHref ? (
            <a className="av-modal-download-btn" href={viewer.downloadHref} download>下载 .md</a>
          ) : (
            <button className="av-modal-download-btn" onClick={viewer.onDownload}>下载 .md</button>
          )}
          <button className="av-modal-close-btn" onClick={onClose}>✕</button>
        </div>
        <div className="av-modal-body">
          {viewer.loading ? (
            <div className="ln">加载中…</div>
          ) : (
            lines.map((l, i) => {
              const trimmed = l.trim();
              let cls = '';
              if (trimmed === '---') cls = 'rule';
              else if (l.startsWith('# ')) cls = 'h1';
              else if (l.startsWith('## ')) cls = 'h2';
              else if (l.startsWith('### ')) cls = 'h3';
              else if (/^[a-z_]+:/.test(l)) cls = 'kv';
              return <div className={`ln ${cls}`} key={i}>{l || ' '}</div>;
            })
          )}
        </div>
        <div className="av-modal-meta">{viewer.meta}</div>
      </div>
    </div>
  );
}

// ─── Delete confirmation modal ────────────────────────────────────────────
function DeleteConfirmModal({ target, input, onInput, onCancel, onConfirm }) {
  if (!target) return null;
  const disabled = input.trim() !== target.name;
  return (
    <div className="av-modal-overlay" onClick={onCancel}>
      <div className="av-modal-delete" onClick={(e) => e.stopPropagation()}>
        <div className="av-delete-head">
          <span className="av-delete-icon">!</span>
          <div>
            <div className="av-delete-title">删除 Agent</div>
            <div className="av-delete-code">{target.code} · 此操作不可恢复</div>
          </div>
        </div>
        <div className="av-delete-body">
          将永久删除「<b>{target.name}</b>」及其 <code>Agent.md</code> 与 <code>Memory.md</code> 两个文件，注册表条目与记忆分层数据一并清除。
          <span className="danger"> 删除后不可恢复。</span>
        </div>
        <div className="av-delete-confirm">
          <div className="av-delete-confirm-label">输入 Agent 名称以确认 : <code>{target.name}</code></div>
          <input
            className="av-delete-input"
            value={input}
            onChange={(e) => onInput(e.target.value)}
            placeholder={target.name}
          />
        </div>
        <div className="av-delete-actions">
          <button className="av-delete-cancel" onClick={onCancel}>取消</button>
          <button className="av-delete-confirm-btn" disabled={disabled} onClick={onConfirm}>确认删除</button>
        </div>
      </div>
    </div>
  );
}

// ─── Main view ─────────────────────────────────────────────────────────────
function AgentsView({ authVersion, billing, agents = [], agentsMeta = {}, agentsLoaded = false, agentsError = null, refreshAgents, me }) {
  const [query, setQuery] = useStateAV('');
  const [category, setCategory] = useStateAV(() => new URLSearchParams(location.search).get('team') === 'five' ? 'dsh' : 'all');
  const isDsh = a => a.runtime === 'deepseek-harness' || a.runtime === 'deepseek';
  const visibleAgents = agents.filter(a =>
    (category === 'all' || (category === 'dsh' ? isDsh(a) : category === 'builtin' ? a.builtin : !a.builtin && !isDsh(a))) &&
    [a.name, a.code, a.role, a.desc].join(' ').toLowerCase().includes(query.toLowerCase()))
    .sort((a,b) => category === 'dsh' ? a.code.localeCompare(b.code) : 0);
  // T5: Viewer/Reviewer can't create or delete; T6: the "未开通" chip only
  // means anything once you're a real (non-default) tenant looking at the
  // shared registry — logged out or on the default fenghuang-tech tenant,
  // everything is implicitly available, so it stays hidden.
  const canCreate = hzCan(me?.role, 'create');
  const canDelete = hzCan(me?.role, 'delete');
  const showEntitlement = !!(me && me.authenticated && me.tenant && me.tenant.slug !== 'fenghuang-tech');

  // 联合追加修复：页头徽章的模型名改为真实值——此前写死 fable5/sonnet5，与
  // 实际能力不符（全系统现跑 deepseek-v4-pro）。角色是产品概念（紫/琥珀双徽章
  // 视觉保留），模型名必须来自 GET /api/health 的 planner_model/executor_model；
  // 挂载时拉一次，失败或字段缺失则保持空串 → 徽章只显示角色词不带模型名。
  // 将来真接入别的模型只改后端 env（MODEL_PLANNER/MODEL_EXECUTOR），这里自动
  // 跟随，无需再改前端。
  const [avModels, setAvModels] = useStateAV({ planner: '', executor: '' });
  useEffectAV(() => {
    let alive = true;
    (async () => {
      try {
        const r = await hzFetch('/api/health');
        if (!r.ok) return;
        const j = await r.json();
        if (alive) setAvModels({ planner: j.planner_model || '', executor: j.executor_model || '', fake: j.fake_mode });
      } catch (e) { /* 取不到就只显示角色词 */ }
    })();
    return () => { alive = false; };
  }, []);

  const [composerText, setComposerText] = useStateAV('');
  const [runtime, setRuntime] = useStateAV('hermes');

  const [creating, setCreating] = useStateAV(false);
  const [genVisible, setGenVisible] = useStateAV(false);
  const [genDone, setGenDone] = useStateAV(false);
  const [genFailed, setGenFailed] = useStateAV(false);
  const [genName, setGenName] = useStateAV('');
  const [genCode, setGenCode] = useStateAV('');
  const [genRuntime, setGenRuntime] = useStateAV('hermes');
  const [plannerModel, setPlannerModel] = useStateAV('');
  const [executorModel, setExecutorModel] = useStateAV('');
  const [elapsed, setElapsed] = useStateAV(0);
  const [steps, setSteps] = useStateAV([]);

  const [agentMdText, setAgentMdText] = useStateAV('');
  const [agentMdDone, setAgentMdDone] = useStateAV(false);
  const [agentMdSizeKb, setAgentMdSizeKb] = useStateAV(null);
  const [memoryMdText, setMemoryMdText] = useStateAV('');
  const [memoryMdDone, setMemoryMdDone] = useStateAV(false);
  const [memoryMdSizeKb, setMemoryMdSizeKb] = useStateAV(null);
  const [evalReport, setEvalReport] = useStateAV(null);

  const [justRegisteredId, setJustRegisteredId] = useStateAV(null);
  const [viewer, setViewer] = useStateAV(null);
  const [deleteTarget, setDeleteTarget] = useStateAV(null);
  const [deleteInput, setDeleteInput] = useStateAV('');
  const [toast, setToast] = useStateAV({ text: '', visible: false });

  const panelRef = useRefAV(null);
  const agentPreRef = useRefAV(null);
  const memoryPreRef = useRefAV(null);
  const evalRef = useRefAV(null);
  const mountedRef = useRefAV(true);
  const terminalRef = useRefAV(true);
  const elapsedTimerRef = useRefAV(null);
  const toastTimerRef = useRefAV(null);
  const newTimerRef = useRefAV(null);

  // ---- toast ----
  function showToast(text) {
    if (toastTimerRef.current) clearTimeout(toastTimerRef.current);
    setToast({ text, visible: true });
    toastTimerRef.current = setTimeout(() => setToast((t) => ({ ...t, visible: false })), 3000);
  }

  // ---- lifecycle: mount/unmount, ?goal= prefill, ESC handling ----
  useEffectAV(() => {
    mountedRef.current = true;
    try {
      const params = new URLSearchParams(window.location.search);
      const goal = params.get('goal');
      if (goal) {
        setComposerText(goal);
        showToast('已带入 Agents 创建入口 — 选择运行时后创建');
        const url = new URL(window.location.href);
        url.searchParams.delete('goal');
        window.history.replaceState(null, '', url.pathname + url.search + url.hash);
      }
    } catch (e) { /* location parsing best-effort only */ }

    function onEsc(e) {
      if (e.key === 'Escape') { setViewer(null); setDeleteTarget(null); setDeleteInput(''); }
    }
    document.addEventListener('keydown', onEsc);
    return () => {
      mountedRef.current = false;
      document.removeEventListener('keydown', onEsc);
      if (elapsedTimerRef.current) clearInterval(elapsedTimerRef.current);
      if (toastTimerRef.current) clearTimeout(toastTimerRef.current);
      if (newTimerRef.current) clearTimeout(newTimerRef.current);
    };
  }, []);

  // ---- auto-scroll streaming previews to bottom ----
  useEffectAV(() => {
    if (agentPreRef.current && !agentMdDone) agentPreRef.current.scrollTop = agentPreRef.current.scrollHeight;
  }, [agentMdText]);
  useEffectAV(() => {
    if (memoryPreRef.current && !memoryMdDone) memoryPreRef.current.scrollTop = memoryPreRef.current.scrollHeight;
  }, [memoryMdText]);

  // ---- scroll the gen panel into view when it appears ----
  useEffectAV(() => {
    if (genVisible) {
      requestAnimationFrame(() => {
        try { panelRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' }); } catch (e) {}
      });
    }
  }, [genVisible]);

  function startElapsedTimer() {
    if (elapsedTimerRef.current) clearInterval(elapsedTimerRef.current);
    elapsedTimerRef.current = setInterval(() => setElapsed((e) => +(e + 0.1).toFixed(1)), 100);
  }
  function stopElapsedTimer() {
    if (elapsedTimerRef.current) { clearInterval(elapsedTimerRef.current); elapsedTimerRef.current = null; }
  }

  // ---- SSE event handlers ----
  function onStart(ev) {
    if (!mountedRef.current) return;
    setGenName(ev.name || composerText.slice(0, 24) || '新 Agent');
    setGenCode(ev.code || '');
    setGenRuntime(ev.runtime || runtime);
    setPlannerModel(ev.planner_model || '');
    setExecutorModel(ev.executor_model || '');
  }
  function onStep(ev) {
    if (!mountedRef.current || typeof ev.index !== 'number') return;
    setSteps((prev) => prev.map((s, i) => (i === ev.index ? {
      ...s,
      id: ev.id || s.id,
      status: ev.status || s.status,
      model: ev.model || s.model,
      role: ev.role || s.role,
      title: ev.title || s.title,
    } : s)));
  }
  function onStepLine(ev) {
    if (!mountedRef.current || typeof ev.index !== 'number') return;
    setSteps((prev) => prev.map((s, i) => (i === ev.index ? {
      ...s, lines: [...s.lines, { mark: ev.mark || '·', text: ev.text || '', ok: !!ev.ok }],
    } : s)));
  }
  function onArtifactDelta(ev) {
    if (!mountedRef.current) return;
    if (ev.artifact === 'agent_md') setAgentMdText((prev) => prev + (ev.delta || ''));
    else if (ev.artifact === 'memory_md') setMemoryMdText((prev) => prev + (ev.delta || ''));
  }
  function onArtifactDone(ev) {
    if (!mountedRef.current) return;
    if (ev.artifact === 'agent_md') { setAgentMdDone(true); setAgentMdSizeKb(ev.size_kb ?? null); }
    else if (ev.artifact === 'memory_md') { setMemoryMdDone(true); setMemoryMdSizeKb(ev.size_kb ?? null); }
  }
  // T4 fix: check_report used to append BOTH a summary line AND one line per item —
  // but the backend already streams one step_line per check item as it validates, so
  // the item-level detail was rendered twice. check_report now only owns a single
  // summary badge line ("确定性检查 6/6 通过"), tagged via `_summary` so a later
  // check_report (e.g. after a retry attempt) *replaces* it in place instead of
  // appending a duplicate — the per-item detail lines stay exclusively step_line's job.
  function onCheckReport(ev) {
    if (!mountedRef.current) return;
    setSteps((prev) => {
      let idx = prev.findIndex((s) => (s.role || '').toLowerCase().includes('check'));
      if (idx < 0) idx = 3;
      const items = Array.isArray(ev.items) ? ev.items : [];
      const okOf = (it) => !!(it && (it.ok ?? it.passed ?? it.pass ?? true));
      const passedCount = items.filter(okOf).length;
      const total = items.length;
      const attemptPrefix = ev.attempt && ev.attempt > 1 ? `第 ${ev.attempt} 次尝试 · ` : '';
      const summaryLine = {
        mark: ev.passed ? '✓' : '·',
        text: `${attemptPrefix}确定性检查 ${passedCount}/${total || passedCount} 通过`,
        ok: !!ev.passed,
        _summary: true,
      };
      return prev.map((s, i) => (i === idx
        ? { ...s, lines: [...s.lines.filter((ln) => !ln._summary), summaryLine] }
        : s));
    });
  }
  function onEvalReport(ev) {
    if (!mountedRef.current) return;
    setEvalReport({
      verdict: ev.verdict || '',
      scores: Array.isArray(ev.scores) ? ev.scores : [],
      note: ev.note || '',
    });
    requestAnimationFrame(() => {
      try { evalRef.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' }); } catch (e) {}
    });
  }
  function onRegistered(ev) {
    terminalRef.current = true;
    stopElapsedTimer();
    if (!mountedRef.current) return;
    const agent = ev.agent || {};
    setGenDone(true);
    setCreating(false);
    refreshAgents?.();
    if (agent.id) {
      setJustRegisteredId(agent.id);
      if (newTimerRef.current) clearTimeout(newTimerRef.current);
      newTimerRef.current = setTimeout(() => { if (mountedRef.current) setJustRegisteredId(null); }, 9000);
    }
    showToast(`已注册「${agent.name || genName}」· 生成 Agent.md / Memory.md 共 2 个文件`);
  }
  function handleStreamFailure(err) {
    if (terminalRef.current) return;
    terminalRef.current = true;
    stopElapsedTimer();
    if (!mountedRef.current) return;
    setGenFailed(true);
    setCreating(false);
    showToast('创建失败：' + (err?.message || '网络中断'));
  }
  function handleEvent(ev) {
    if (!ev || typeof ev !== 'object') return;
    switch (ev.type) {
      case 'start': onStart(ev); break;
      case 'step': onStep(ev); break;
      case 'step_line': onStepLine(ev); break;
      case 'artifact_delta': onArtifactDelta(ev); break;
      case 'artifact_done': onArtifactDone(ev); break;
      case 'check_report': onCheckReport(ev); break;
      case 'eval_report': onEvalReport(ev); break;
      case 'registered': onRegistered(ev); break;
      case 'error': handleStreamFailure(new Error(ev.message || '创建失败')); break;
      default: break; // forward-compatible: ignore unknown event types
    }
  }

  async function startCreate() {
    const text = composerText.trim();
    if (!text) { showToast('先用一句话描述目的与目标'); return; }
    if (creating) return;

    terminalRef.current = false;
    setCreating(true);
    setGenVisible(true); setGenDone(false); setGenFailed(false);
    setGenName(text.slice(0, 24)); setGenCode(''); setGenRuntime(runtime);
    setPlannerModel(''); setExecutorModel('');
    setSteps(avMakeInitialSteps());
    setAgentMdText(''); setAgentMdDone(false); setAgentMdSizeKb(null);
    setMemoryMdText(''); setMemoryMdDone(false); setMemoryMdSizeKb(null);
    setEvalReport(null);
    setElapsed(0);
    startElapsedTimer();

    try {
      const resp = await hzFetch('/api/agents/create', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ goal: text, runtime }),
      });
      if (!resp.ok || !resp.body) throw new Error('HTTP ' + resp.status);
      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let buf = '';
      while (true) {
        if (!mountedRef.current) break;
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
          handleEvent(ev);
        }
      }
    } catch (e) {
      handleStreamFailure(e);
    } finally {
      if (!terminalRef.current) handleStreamFailure(new Error('连接意外结束'));
      stopElapsedTimer();
      if (mountedRef.current) setCreating(false);
    }
  }

  function onComposerKeyDown(e) {
    if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
      e.preventDefault();
      e.stopPropagation(); // keep the existing global ⌘/Ctrl+Enter (old pipeline) from also firing
      startCreate();
    }
  }

  // ---- viewers / downloads ----
  function openGenViewer(kind) {
    const isAgent = kind === 'agent';
    const text = isAgent ? agentMdText : memoryMdText;
    const fileLabel = isAgent ? 'Agent.md' : 'Memory.md';
    setViewer({
      fileLabel,
      agentLabel: `${genName}${genCode ? ' · ' + genCode : ''}`,
      text,
      loading: false,
      meta: `markdown · ${avKbSize(text)} · ${executorModel || '执行模型'} 生成 · 创建流程进行中`,
      downloadHref: null,
      onDownload: () => avDownloadBlob(`${genCode || 'agent'}-${fileLabel}`, text),
    });
  }
  async function openRegistryViewer(agent, fileLabel) {
    const key = fileLabel === 'Agent.md' ? 'agent_md' : 'memory_md';
    const agentLabel = `${agent.name} · ${agent.code}`;
    setViewer({
      fileLabel, agentLabel, text: '', loading: true, meta: '',
      downloadHref: `/api/agents/${encodeURIComponent(agent.id)}/file/${key}/download`,
      onDownload: null,
    });
    try {
      const resp = await hzFetch(`/api/agents/${encodeURIComponent(agent.id)}/file/${key}`);
      if (!resp.ok) throw new Error('HTTP ' + resp.status);
      const text = await resp.text();
      const kb = avKbSize(text);
      const meta = agent.builtin
        ? `markdown · ${kb} · 迁移自 pipeline.py 静态定义`
        : `markdown · ${kb} · ${agent.executor_model || '模型'} 生成 · 确定性闸 6/6 通过`;
      setViewer((v) => (v && v.agentLabel === agentLabel && v.fileLabel === fileLabel) ? { ...v, text, loading: false, meta } : v);
    } catch (e) {
      setViewer((v) => (v && v.agentLabel === agentLabel && v.fileLabel === fileLabel)
        ? { ...v, text: '加载失败：无法读取文件（' + (e?.message || '网络错误') + '）', loading: false }
        : v);
    }
  }

  // ---- delete ----
  function requestDelete(agent) { setDeleteTarget(agent); setDeleteInput(''); }
  function cancelDelete() { setDeleteTarget(null); setDeleteInput(''); }
  async function confirmDelete() {
    if (!deleteTarget || deleteInput.trim() !== deleteTarget.name) return;
    try {
      const resp = await hzFetch(`/api/agents/${encodeURIComponent(deleteTarget.id)}`, {
        method: 'DELETE',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ confirm_name: deleteInput.trim() }),
      });
      if (resp.status === 200 || resp.status === 204) {
        showToast(`已删除「${deleteTarget.name}」及其 Agent.md / Memory.md · 不可恢复`);
        setDeleteTarget(null); setDeleteInput('');
        refreshAgents?.();
      } else if (resp.status === 403) {
        showToast('内置 Agent 不可删除');
      } else if (resp.status === 400) {
        showToast('名称不匹配');
      } else {
        showToast(`删除失败：HTTP ${resp.status}`);
      }
    } catch (e) {
      showToast('删除失败：网络错误');
    }
  }

  const countLabel = agentsLoaded
    ? `${agents.length} 个 · 内置 ${agentsMeta.builtin_count ?? 0} · 用户创建 ${agentsMeta.user_count ?? 0}`
    : '加载中…';
  const createDisabled = creating || !composerText.trim() || !canCreate;

  return (
    <div className="agents-view">
      <div className="av-head">
        <div><div className="av-eyebrow">WORKFORCE / 智能体工作台</div><h2>Agent 团队</h2></div>
        <div className={`av-count ${agentsLoaded ? '' : 'loading'}`}>{countLabel}</div>
        <div className="av-head-spacer" />
        <div className="av-role-badges">
          {avModels.fake && <span className="av-role-badge sonnet">合成演示 · 未调用模型</span>}
          {/* 角色词是产品概念，模型名是 /api/health 实时值（见上方 avModels）。
              类名 fable/sonnet 只是历史遗留的颜色 token（紫/琥珀），不再是模型宣称。 */}
          <span className="av-role-badge fable">规划 / 检查 / 评估{avModels.planner ? ` · ${avModels.planner}` : ''}</span>
          <span className="av-role-badge sonnet">执行{avModels.executor ? ` · ${avModels.executor}` : ''}</span>
        </div>
      </div>

      <DshBillingStrip frame={billing} compact/>
      <WorkerExecutionPanel key={authVersion} me={me} />
      {agentsError && (
        <div className="av-fetch-warn">加载 Agent 列表失败：{agentsError}（后端可能未就绪，可稍后刷新页面重试）</div>
      )}


      {genVisible && (
        <CreatePipelinePanel
          panelRef={panelRef} agentPreRef={agentPreRef} memoryPreRef={memoryPreRef} evalRef={evalRef}
          genFailed={genFailed} creating={creating} genDone={genDone}
          genName={genName} genCode={genCode} genRuntime={genRuntime}
          plannerModel={plannerModel} executorModel={executorModel} elapsed={elapsed} steps={steps}
          agentMdText={agentMdText} agentMdDone={agentMdDone} agentMdSizeKb={agentMdSizeKb}
          memoryMdText={memoryMdText} memoryMdDone={memoryMdDone} memoryMdSizeKb={memoryMdSizeKb}
          evalReport={evalReport}
          onClose={() => setGenVisible(false)}
          onViewAgent={() => openGenViewer('agent')}
          onDownloadAgent={() => avDownloadBlob(`${genCode || 'agent'}-Agent.md`, agentMdText)}
          onViewMemory={() => openGenViewer('memory')}
          onDownloadMemory={() => avDownloadBlob(`${genCode || 'agent'}-Memory.md`, memoryMdText)}
        />
      )}

      <div className="av-workspace">
      <section className="av-catalog">
        <div className="av-registry-label-row">
          <div className="av-registry-label">团队成员 · {visibleAgents.length}</div>
          <div className="av-registry-rule" />
        </div>
        <div className="av-catalog-tools">
          <div className="av-tabs" aria-label="Agent 分类">
            {[['all','全部'],['dsh','五岗数字员工'],['builtin','内置能力'],['custom','自建 Agent']].map(([id,label]) =>
              <button key={id} type="button" aria-pressed={category === id} onClick={() => setCategory(id)}>{label}</button>)}
          </div>
          <input aria-label="搜索 Agent" placeholder="搜索名称、编号、能力…" value={query} onChange={e => setQuery(e.target.value)} />
        </div>
        <div className="av-registry-grid">
          {visibleAgents.length === 0 ? (
            <div className="av-registry-empty">{agentsLoaded ? '没有匹配的 Agent，请调整分类或搜索条件' : '加载中…'}</div>
          ) : (
            visibleAgents.map((a) => (
              <AgentCard
                key={a.id}
                agent={a} billingRow={a.runtime === 'deepseek-harness' && dshBillingRow(billing?.stats,a.code)}
                isNew={a.id === justRegisteredId}
                onOpenFile={openRegistryViewer}
                onDelete={requestDelete}
                canDelete={canDelete}
                showEntitlement={showEntitlement}
              />
            ))
          )}
        </div>
      </section>
        <aside className="av-create-aside">
          <div className="av-aside-intro"><span>扩展团队</span><p>将目标变成可复用的 Agent，能力文件与记忆独立管理。</p></div>
      <section className={`av-composer ${canCreate ? '' : 'disabled'}`}>
        <div className="av-composer-label">
          ◈ 新建 AGENT<span className="hint"> — 用一句话描述目的与目标</span>
        </div>
        <textarea
          rows={2}
          value={composerText}
          onChange={(e) => setComposerText(e.target.value)}
          onKeyDown={onComposerKeyDown}
          disabled={!canCreate}
          placeholder="例：盯住我们三个主要竞品的产品动态和定价变化，每周给我一份对比摘要"
        />
        <div className="av-composer-row">
          <div className="av-runtime-toggle">
            {AV_RUNTIME_OPTIONS.map((rt) => (
              <button key={rt.key} className={runtime === rt.key ? 'on' : ''} disabled={!canCreate} onClick={() => setRuntime(rt.key)}>
                {rt.label}
              </button>
            ))}
          </div>
          <div className="av-runtime-hint">运行时</div>
          <div className="av-row-spacer" />
          {AV_EXAMPLE_CHIPS.map((c) => (
            <button key={c.label} className="av-chip" disabled={!canCreate} onClick={() => setComposerText(c.text)}>{c.label}</button>
          ))}
          <button className="av-create-btn" disabled={createDisabled} onClick={startCreate}>◈ 创建 Agent</button>
        </div>
        <div className="av-pipeline-hint">
          创建管线 : 规划 → 生成 Agent.md + Memory.md → 检查(确定性闸) → 评估 → 注册 · ⌘/Ctrl+Enter 快速创建
        </div>
      </section>
          <div className="av-runtime-note"><strong>DeepSeek Harness 数字员工</strong><p>五岗通过本机核算引擎处理隔离输入。创建 Agent 只登记能力文件，实际派工需单独接入运行环境。</p></div>
        </aside>
      </div>

      <MdViewerModal viewer={viewer} onClose={() => setViewer(null)} />
      <DeleteConfirmModal
        target={deleteTarget} input={deleteInput}
        onInput={setDeleteInput} onCancel={cancelDelete} onConfirm={confirmDelete}
      />
      {toast.visible && <div className="av-toast">{toast.text}</div>}
    </div>
  );
}

Object.assign(window, { AgentsView });

// dsh-metrics-v1
