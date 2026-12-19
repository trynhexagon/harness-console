// Harness Console — App orchestrator

const { useState: useStateApp, useEffect: useEffectApp, useRef: useRefApp, useMemo: useMemoApp, useCallback: useCallbackApp } = React;

// T5: shared 'hermes_theme' localStorage key with /live.html — priority
// localStorage → prefers-color-scheme → light. Only read once at module load to
// seed useTweaks' initial state; all *writes* flow through the existing
// setTweak('theme', v) path (see the data-theme effect below), so this stays the
// single source of truth rather than a parallel mechanism.
function hzInitialTheme() {
  try {
    const saved = localStorage.getItem('hermes_theme');
    if (saved === 'light' || saved === 'dark') return saved;
  } catch (e) { /* localStorage unavailable — fall through */ }
  try {
    if (window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches) return 'dark';
  } catch (e) { /* matchMedia unavailable — fall through */ }
  return 'light';
}

// Mirrors the GET /api/auth/me "not logged in" fallback documented in the
// API contract (authenticated:false, default tenant 凤凰科技/fenghuang-tech,
// Admin) so `me` is never null/undefined before the first real fetch lands —
// Header/AgentsView/SettingsView/MarketView all read me.tenant/me.role
// unconditionally.
function hzDefaultMe() {
  return {
    tenant: { id: null, slug: 'fenghuang-tech', name: '凤凰科技' },
    user: { id: null, name: 'Admin', role: 'Admin' },
    role: 'Admin',
    authenticated: false,
  };
}

function App() {
  const [t, setTweak] = useTweaks({ ...TWEAK_DEFAULTS, theme: hzInitialTheme() });

  // --- top-level view: 'console' | 'projects' | 'library' | 'settings' | 'agents' | 'market' ---
  // Default stays 'projects' (unchanged) unless the page was opened with ?goal=...
  // (arrival from the Live page's "新建 Agent" quick-entry card), in which case we
  // land directly on the Agents view so AgentsView's own mount effect can pick up
  // the ?goal= param, prefill the composer, and clear the query string.
  const [view, setView] = useStateApp(() => {
    try {
      const q = new URLSearchParams(window.location.search);
      if (q.get('goal')) return 'agents';
      const v = q.get('view');
      return ['library', 'agents', 'console', 'market', 'settings'].includes(v) ? v : 'projects';
    } catch (e) {
      return 'projects';
    }
  });
  // --- selected project (M3, FR-A6: real data — see refreshProjects/refreshDashboard
  // below; window.PROJECTS mock array is no longer the source, see data.js) ---
  const [projectsList, setProjectsList] = useStateApp([]);
  const [projectsLoaded, setProjectsLoaded] = useStateApp(false);
  const [projectsError, setProjectsError] = useStateApp(null);
  const [dashboard, setDashboard] = useStateApp(null);
  const [dashboardError, setDashboardError] = useStateApp(null);

  // --- Agents registry (M1 iteration) ---
  // Canonical agents state lives here (mirrors how `projects` is already lifted to
  // App level) so both the NavRail badge count and the Agents view stay in sync
  // off a single GET /api/agents fetch + explicit refreshAgents() after mutations.
  const [agentsList, setAgentsList] = useStateApp([]);
  const [agentsMeta, setAgentsMeta] = useStateApp({ builtin_count: 0, user_count: 0 });
  const [agentsLoaded, setAgentsLoaded] = useStateApp(false);
  const [agentsError, setAgentsError] = useStateApp(null);
  const refreshAgents = useCallbackApp(async () => {
    try {
      const resp = await hzFetch('/api/agents');
      if (!resp.ok) throw new Error('HTTP ' + resp.status);
      const j = await resp.json();
      setAgentsList(Array.isArray(j.agents) ? j.agents : []);
      setAgentsMeta({ builtin_count: j.builtin_count ?? 0, user_count: j.user_count ?? 0 });
      setAgentsError(null);
    } catch (e) {
      setAgentsError(e?.message || '网络错误');
    } finally {
      setAgentsLoaded(true);
    }
  }, []);
  // fetched once when the console loads (not lazily on first visit to the Agents view)
  useEffectApp(() => { refreshAgents(); }, [refreshAgents]);

  // --- Projects + dashboard (M3, FR-A6) ---
  // Same lifted-to-App pattern as agentsList/refreshAgents above, and for the same
  // reason: Doc B's implementation constraint requires the Projects KPI cards and
  // the Projects table to read off ONE fetch each rather than independently-
  // hardcoded numbers (the exact "54 vs 12" duplication bug Doc A flagged).
  // ProjectsView just renders whatever these hold.
  const refreshProjects = useCallbackApp(async () => {
    try {
      const resp = await hzFetch('/api/projects');
      if (!resp.ok) throw new Error('HTTP ' + resp.status);
      const j = await resp.json();
      setProjectsList(Array.isArray(j.projects) ? j.projects : []);
      setProjectsError(null);
    } catch (e) {
      setProjectsError(e?.message || '网络错误');
    } finally {
      setProjectsLoaded(true);
    }
  }, []);
  const refreshDashboard = useCallbackApp(async () => {
    try {
      const resp = await hzFetch('/api/dashboard');
      if (!resp.ok) throw new Error('HTTP ' + resp.status);
      const j = await resp.json();
      setDashboard(j);
      setDashboardError(null);
    } catch (e) {
      setDashboardError(e?.message || '网络错误');
    }
  }, []);
  const refreshProjectsAndDashboard = useCallbackApp(() => {
    refreshProjects();
    refreshDashboard();
  }, [refreshProjects, refreshDashboard]);
  useEffectApp(() => { refreshProjectsAndDashboard(); }, [refreshProjectsAndDashboard]);

  // --- Auth / tenant state (Wave 2, T1 + T2) ------------------------------
  // `me` mirrors GET /api/auth/me exactly: {tenant,user,role,authenticated}.
  // Seeded with hzDefaultMe() so Header/AgentsView/SettingsView/MarketView
  // never have to special-case a null `me` while the first fetch is in
  // flight — they all read me.tenant/me.role/me.authenticated directly.
  const [me, setMe] = useStateApp(hzDefaultMe);
  // Bumped on every login/logout so an already-mounted view that owns its
  // own fetch (MarketView) knows to re-fetch for the new identity even
  // though its props otherwise wouldn't change.
  const [authVersion, setAuthVersion] = useStateApp(0);
  const billing = useDshBilling(view === 'console' || view === 'agents', authVersion);
  const [authToast, setAuthToast] = useStateApp('');
  const authToastTimerRef = useRefApp(null);
  const refreshMe = useCallbackApp(async () => {
    try {
      const resp = await hzFetch('/api/auth/me');
      if (!resp.ok) throw new Error('HTTP ' + resp.status);
      const j = await resp.json();
      setMe(j);
    } catch (e) {
      // best-effort: keep whatever `me` currently holds (the safe default,
      // or the last known-good value) rather than blanking auth state on a
      // transient network error.
    }
  }, []);
  const onAuthChanged = useCallbackApp(() => {
    refreshMe();
    refreshAgents();
    refreshProjectsAndDashboard();
    setAuthVersion((v) => v + 1);
  }, [refreshMe, refreshAgents, refreshProjectsAndDashboard]);
  useEffectApp(() => { refreshMe(); }, [refreshMe]);
  // hzFetch (components.jsx) fires this once per session when a saved token
  // gets rejected with 401 — clear+refresh everything and surface a
  // transient notice (not a modal — see T1's "不无限循环" requirement: this
  // only ever fires from hzFetch's own token-present guard, never retries).
  useEffectApp(() => hzOn401(() => {
    onAuthChanged();
    setAuthToast('登录已过期，请重新登录');
    if (authToastTimerRef.current) clearTimeout(authToastTimerRef.current);
    authToastTimerRef.current = setTimeout(() => setAuthToast(''), 4000);
  }), [onAuthChanged]);

  // --- Console monitor (Wave 3, FR-D2) ---------------------------------
  // Owned at App level (same lifted-state pattern as agents/projects above)
  // rather than inside ConsoleMonitor itself, so the polling lifecycle is
  // driven by `view` here in one place: the effect below only runs its
  // interval while view === 'console', and its cleanup (returned from the
  // effect, fired on every dependency change INCLUDING view changing away
  // from 'console') clears the interval — satisfying Doc D's "轮询在离开视图
  // 时停止（防泄漏）" requirement. `monitor` also feeds Header's RUN·IDLE/
  // ACTIVE pill via monitorActive below, so Header needs it regardless of
  // which view is active — hence lifting rather than scoping to the view.
  // （此块声明在 auth 块之后：effect 依赖 authVersion，const 有 TDZ，放前面
  // 会在首次渲染时抛 ReferenceError。）
  const [monitor, setMonitor] = useStateApp(null);
  const [monitorError, setMonitorError] = useStateApp(null);
  const [monitorLoaded, setMonitorLoaded] = useStateApp(false);
  useEffectApp(() => {
    // P2-7: 每次本 effect 重新评估（进入/离开 console、登录/登出 bump
    // authVersion）都先把上一轮快照清成初始态——否则：① 切出 console 后轮询
    // 虽停，monitor 里冻着最后一次 running_run，Header 的 RUN 徽章会永远停在
    // ACTIVE；② 登出/换租户后残留上一租户的运行状态。清空让徽章立即回 IDLE，
    // 回到 console 时下面的 tick() 会以当前身份重新拉取。
    setMonitor(null);
    setMonitorError(null);
    setMonitorLoaded(false);
    if (view !== 'console') return undefined;
    let cancelled = false;
    async function tick() {
      try {
        const resp = await hzFetch('/api/monitor');
        if (!resp.ok) throw new Error('HTTP ' + resp.status);
        const j = await resp.json();
        if (!cancelled) { setMonitor(j); setMonitorError(null); }
      } catch (e) {
        if (!cancelled) setMonitorError(e?.message || '网络错误');
      } finally {
        if (!cancelled) setMonitorLoaded(true);
      }
    }
    tick();
    const timer = setInterval(tick, 3000);
    return () => { cancelled = true; clearInterval(timer); };
  }, [view, authVersion]);

  // theme (T5) — single mounting chain for both the header toggle and the Tweaks
  // panel's existing radio: both just call setTweak('theme', v); this effect is the
  // only place that touches the DOM attribute + persists to the cross-page
  // localStorage key, so there is no separate/parallel theme mechanism.
  useEffectApp(() => {
    document.documentElement.setAttribute('data-theme', t.theme);
    try { localStorage.setItem('hermes_theme', t.theme); } catch (e) { /* best-effort persistence */ }
  }, [t.theme]);
  const onToggleTheme = useCallbackApp(() => {
    setTweak('theme', t.theme === 'dark' ? 'light' : 'dark');
  }, [t.theme, setTweak]);

  // accent override
  useEffectApp(() => {
    if (t.accent) {
      document.documentElement.style.setProperty('--accent', t.accent);
      // build soft + line variants
      document.documentElement.style.setProperty('--accent-soft', t.accent + '1A');
      document.documentElement.style.setProperty('--accent-line', t.accent + '70');
    }
  }, [t.accent]);

  return (
    <div className="app">
      <Header
        project={{
          workspace: 'fenghuang-tech',
          name: view === 'console' ? '运行监控'
            : view === 'agents' ? 'Agents'
            : view === 'market' ? 'Market'
            : view === 'library' ? 'Skill Library'
            : view === 'settings' ? 'Settings'
            : '所有项目',
        }}
        view={view}
        onBackToProjects={() => setView('projects')}
        theme={t.theme}
        onToggleTheme={onToggleTheme}
        me={me}
        onAuthChanged={onAuthChanged}
        monitorActive={!!(monitor && monitor.running_run)}
      />
      <div className="app-body">
        <NavRail view={view} setView={setView} agentsCount={agentsList.length} />
        {view === 'console' && (
          <ConsoleMonitor key={authVersion} me={me} billing={billing}
            monitor={monitor}
            monitorError={monitorError}
            monitorLoaded={monitorLoaded}
          />
        )}
        {view === 'agents' && (
          <AgentsView authVersion={authVersion} billing={billing}
            agents={agentsList}
            agentsMeta={agentsMeta}
            agentsLoaded={agentsLoaded}
            agentsError={agentsError}
            refreshAgents={refreshAgents}
            me={me}
          />
        )}
        {view === 'market' && (
          <MarketView key={authVersion} me={me} authVersion={authVersion} onNavigate={setView} />
        )}
        {view === 'projects' && (
          <ProjectsView
            projects={projectsList}
            projectsLoaded={projectsLoaded}
            projectsError={projectsError}
            dashboard={dashboard}
            onRefresh={refreshProjectsAndDashboard}
            onNewProject={() => { window.location.href = '/'; }}
          />
        )}
        {/* authVersion（2026-07 图表增量）：Library 自持 stats/skills 两个
            fetch，登录/登出时靠它重拉（同 MarketView 的既有模式）。 */}
        {view === 'library' && <SkillLibraryView key={authVersion} me={me} authVersion={authVersion} />}
        {view === 'settings' && <SettingsView me={me} />}
      </div>

      {authToast && <div className="av-toast">{authToast}</div>}

      <TweaksPanel title="Tweaks">
        <TweakSection label="Appearance">
          <TweakRadio
            label="Theme"
            value={t.theme}
            options={['light', 'dark']}
            onChange={(v) => setTweak('theme', v)}
          />
          <TweakColor
            label="Accent"
            value={t.accent}
            options={['#C77A2E', '#3D5BC4', '#1F8A5B', '#7A5AE0']}
            onChange={(v) => setTweak('accent', v)}
          />
        </TweakSection>
      </TweaksPanel>
    </div>
  );
}

ReactDOM.createRoot(document.getElementById('root')).render(<App />);

// dsh-metrics-v1
