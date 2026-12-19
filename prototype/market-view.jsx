// Harness Console — Market view (T3, Wave 2 iteration)
// Three sections: AGENT 市场 (versions + publish) · 更新动态 (feed) · 货架 & 订单.
// API contract:
//   GET  /api/market            -> { agents: [AgentCard + {published_version, versions[]}], feed: [...] }
//   POST /api/agents/{id}/versions          {version, changelog}
//   POST /api/agent-versions/{vid}/publish
//   GET  /api/listings          -> { listings: [{id, agent_version_id, agent_name, code, version,
//                                                 pricing_model, price, entitled}] }
//   POST /api/listings          {...}   (not exercised by this UI — listings are seeded/managed elsewhere)
//   GET  /api/orders            -> { orders: [{id, listing_id, agent_name, code, version, pricing_model,
//                                               price, status, created_at}] }
//   POST /api/orders                       {listing_id}
//   POST /api/orders/{id}/approve | close  (Admin only)
//
// "mk" prefix keeps helpers clear of other files' globals (no module system —
// every .jsx loads as a sequential <script> sharing one window). hzFetch/hzCan
// come from components.jsx, which loads before this file (see index.html).

const {
  useState: useStateMK,
  useEffect: useEffectMK,
  useCallback: useCallbackMK,
  useRef: useRefMK,
} = React;

// ─── helpers ──────────────────────────────────────────────────────────────
function mkRelativeTime(iso) {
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
function mkPricingLabel(model) {
  return model === 'free' ? '免费'
    : model === 'subscription' ? '订阅'
    : model === 'per_call' ? '按次'
    : model === 'per_token' ? '按 token'
    : (model || '—');
}
// Doc B explicitly scopes real payment channels out of this iteration (order
// model + gateway hook only) — every non-free price is deliberately labeled
// "占位" so nobody mistakes this for a live billing surface.
function mkPriceLine(listing) {
  const price = listing.price;
  if (listing.pricing_model === 'free' || price == null) return '免费';
  if (listing.pricing_model === 'subscription') return `¥${price}/月 · 占位`;
  if (listing.pricing_model === 'per_call') return `¥${price}/次 · 占位`;
  if (listing.pricing_model === 'per_token') return `¥${price}/千 token · 占位`;
  return `¥${price} · 占位`;
}
function mkOrderStatusLabel(s) {
  return s === 'created' ? '待处理'
    : s === 'paid' ? '已支付'
    : s === 'provisioned' ? '已开通'
    : s === 'closed' ? '已关闭'
    : (s || '—');
}

// ─── new-version modal (Admin/Engineer) ────────────────────────────────────
function MkNewVersionModal({ agent, onClose, onSubmitted }) {
  const [version, setVersion] = useStateMK('');
  const [changelog, setChangelog] = useStateMK('');
  const [busy, setBusy] = useStateMK(false);
  const [error, setError] = useStateMK('');

  async function submit() {
    if (busy) return;
    if (!version.trim()) { setError('请填写版本号，例如 v0.2.0'); return; }
    setBusy(true); setError('');
    try {
      const resp = await hzFetch(`/api/agents/${encodeURIComponent(agent.id)}/versions`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ version: version.trim(), changelog: changelog.trim() }),
      });
      if (resp.status === 403) { setError('无权限：需要 Admin 或 Engineer 角色'); setBusy(false); return; }
      if (!resp.ok) { setError('创建失败：HTTP ' + resp.status); setBusy(false); return; }
      setBusy(false);
      onSubmitted();
    } catch (e) {
      setBusy(false);
      setError('网络错误：' + (e?.message || '未知'));
    }
  }

  return (
    <div className="hz-modal-overlay" onClick={onClose}>
      <div className="hz-modal wide" onClick={(e) => e.stopPropagation()}>
        <div className="hz-modal-head">
          <span className="hz-modal-title">新版本 · {agent.name}</span>
          <div className="hz-modal-spacer" />
          <button className="hz-modal-close" onClick={onClose} aria-label="关闭">✕</button>
        </div>
        <div className="hz-modal-body">
          <div className="hz-field">
            <label>版本号</label>
            <input value={version} onChange={(e) => setVersion(e.target.value)}
                   placeholder="v0.2.0" onKeyDown={(e) => { if (e.key === 'Enter') submit(); }} />
          </div>
          <div className="hz-field">
            <label>Changelog</label>
            <textarea rows={4} value={changelog} onChange={(e) => setChangelog(e.target.value)}
                      placeholder="本次更新了什么…" />
          </div>
          {error && <div className="hz-error">{error}</div>}
        </div>
        <div className="hz-modal-actions">
          <button className="hdr-btn" onClick={onClose} disabled={busy}>取消</button>
          <button className="hdr-btn primary" onClick={submit} disabled={busy}>{busy ? '提交中…' : '创建 Draft'}</button>
        </div>
      </div>
    </div>
  );
}

// ─── AGENT 市场 card ────────────────────────────────────────────────────────
function MkAgentCard({ agent, canManage, onNewVersion, onPublish, onViewFile }) {
  const [historyOpen, setHistoryOpen] = useStateMK(false);
  const pub = agent.published_version;
  const versions = Array.isArray(agent.versions) ? agent.versions : [];
  return (
    <article className="mk-card">
      <div className="mk-card-row">
        <span className="mk-card-name">{agent.name}</span>
        <span className="mk-card-code">{agent.code}</span>
        <span className="mk-card-spacer" />
        <span className={`mk-ver-badge ${pub ? '' : 'none'}`}>{pub ? `v${pub.version}` : '未发布'}</span>
      </div>
      <div className="mk-card-role">{agent.role}</div>
      <div className="mk-card-desc">{agent.desc}</div>
      {pub && pub.changelog && <div className="mk-changelog">{pub.changelog}</div>}
      <div className="mk-card-actions">
        <button className="mk-card-btn" onClick={() => setHistoryOpen((v) => !v)}>
          {historyOpen ? '收起版本历史' : '版本历史'} ({versions.length})
        </button>
        {canManage && <button className="mk-card-btn primary" onClick={() => onNewVersion(agent)}>+ 新版本</button>}
      </div>
      {historyOpen && (
        <div className="mk-history">
          {versions.length === 0 && <div style={{ fontSize: 11, color: 'var(--muted)' }}>暂无版本</div>}
          {versions.map((v, i) => (
            <div className="mk-history-row" key={v.id ?? `${v.version}-${i}`}>
              <span className="mk-history-ver">v{v.version}</span>
              <span className={`mk-history-status ${v.status}`}>
                {v.status === 'draft' ? 'DRAFT' : v.status === 'published' ? 'PUBLISHED' : 'DEPRECATED'}
              </span>
              <span className="mk-history-changelog" title={v.changelog || ''}>{v.changelog || '—'}</span>
              <span className="mk-history-time">{mkRelativeTime(v.created_at)}</span>
              {canManage && v.status === 'draft' && (
                <button className="mk-history-publish" onClick={() => onPublish(v, agent)}>发布</button>
              )}
              {/* 联合追加：查看该版本的关键 md 快照（has_files 来自 GET /api/market
                  的 versions[] 增量字段）。draft 行同样显示入口——后端按权限决定
                  404 与否，前端如实 toast，不在这里预判。 */}
              {v.has_files && (
                <span className="mk-history-files">
                  <button className="mk-history-file-btn" onClick={() => onViewFile(agent, v, 'agent_md', 'Agent.md')}>Agent.md</button>
                  <button className="mk-history-file-btn" onClick={() => onViewFile(agent, v, 'memory_md', 'Memory.md')}>Memory.md</button>
                </span>
              )}
            </div>
          ))}
        </div>
      )}
    </article>
  );
}

// ─── 货架 listing card ──────────────────────────────────────────────────────
function MkListingCard({ listing, canOrder, onOrder, onTrial }) {
  return (
    <article className="mk-card">
      <div className="mk-card-row">
        <span className="mk-card-name">{listing.agent_name}</span>
        <span className="mk-card-code">{listing.code} · v{listing.version}</span>
        <span className="mk-card-spacer" />
        <span className={`mk-pricing-badge ${listing.pricing_model}`}>{mkPricingLabel(listing.pricing_model)}</span>
      </div>
      <div className="mk-price-line">{mkPriceLine(listing)}</div>
      <div className="mk-card-actions">
        {listing.entitled ? (
          <span className="mk-entitled-chip">已开通</span>
        ) : (
          canOrder && <button className="mk-card-btn primary" onClick={() => onOrder(listing)}>下单开通</button>
        )}
        <button className="mk-card-btn" onClick={onTrial}>试用</button>
      </div>
    </article>
  );
}

// ─── 版本文件查看器（联合追加：Market 版本历史可看该版本 Agent.md/Memory.md
// 快照）。GET /api/agent-versions/{vid}/file/{agent_md|memory_md} → text/plain
// 原文；404 = 无快照/无权 → 调用方 toast、不开窗。复用 .proj-modal-* 壳 +
// MdLite（与 ConsoleMonitor/SkillLibrary 的查看器同一套语言，双主题天然继承）。
// ESC 由 MarketView 的 effect 处理（本库 modal 不自监听 document 的既有约定）。
function MkVersionFileModal({ viewer, onClose }) {
  if (!viewer) return null;
  return (
    <div className="proj-modal-overlay" onClick={onClose}>
      <div className="proj-modal mk-file-modal" onClick={(e) => e.stopPropagation()}>
        <div className="proj-modal-head">
          <span className="proj-modal-title">{viewer.agentName} · v{viewer.version} · {viewer.fileLabel}</span>
          <div className="proj-modal-spacer" />
          <button className="proj-modal-close" onClick={onClose} aria-label="关闭">✕</button>
        </div>
        <div className="proj-modal-body">
          {viewer.loading ? <div className="proj-modal-empty">加载中…</div> : <MdLite text={viewer.text} />}
        </div>
      </div>
    </div>
  );
}

// ─── main view ──────────────────────────────────────────────────────────────

function DshLocalPreview({me, authVersion, marketAgents, listings}) {
  const [state, setState] = useStateMK(null);
  const tenant = me?.tenant?.id;
  const identity = String(authVersion) + '/' + String(tenant);
  useEffectMK(() => {
    if (tenant == null) return;
    const request = new AbortController();
    let active = true;
    hzFetch('/api/agents', {cache:'no-store', signal: request.signal})
      .then(r => { if (!r.ok) throw new Error(); return r.json(); })
      .then(({agents}) => {
        if (!active || !Array.isArray(agents)) return;
        const visible = agents.filter(a => a.owner_tenant_id === tenant && a.origin === 'user'
          && a.runtime === 'deepseek-harness' && /^DE-0[1-5]$/.test(a.code) && a.entitled !== false)
          .sort((a,b) => a.code.localeCompare(b.code));
        setState({identity, visible});
      }).catch(() => { if (active) setState({identity, error:true}); });
    return () => { active = false; request.abort(); };
  }, [identity,tenant]);
  if (state?.identity !== identity || tenant == null) return null;
  if (state.error) return <div className="av-fetch-warn">无法读取本地数字员工，请检查当前账号的查看权限。</div>;
  const rows = state.visible.filter(a =>
    !marketAgents.some(m => m.id === a.id && m.published_version) && !listings.some(l => l.code === a.code));
  if (rows.length === 0) return null;
  return (
    <section className="mk-section" aria-label="账单数字员工本地预览">
      <div className="mk-section-head" style={{flexWrap:'wrap'}}>
        <h3>账单数字员工 · 本地预览（{rows.length} 岗）</h3>
        <span style={{fontSize:12,color:'var(--ink-3)'}}>当前租户可见 · 未发布 · 未上架</span>
        <span className="mk-section-rule" />
        <a style={{color:'var(--blue)',fontSize:13}} href="?view=agents">查看 Agents</a>
        <a style={{color:'var(--blue)',fontSize:13}} href="?view=library&amp;kind=dsh">查看五岗技能</a>
      </div>
      <div style={{display:'grid',gap:12,gridTemplateColumns:'repeat(auto-fit,minmax(158px,1fr))'}}>
        {rows.map(a => <article key={a.id} data-dsh-preview={a.code}
          style={{padding:14,borderRadius:10,border:'1px solid var(--line)',background:'var(--panel)'}}>
          <b style={{fontSize:12,color:'var(--blue)'}}>{a.code}</b>
          <div style={{fontSize:14,lineHeight:1.5,color:'var(--ink)',margin:'7px 0'}}>{a.name}</div>
          <span style={{fontSize:11,color:'var(--ink-3)'}}>DeepSeek Harness</span>
        </article>)}
      </div>
    </section>
  );
}

function MarketView({ me, authVersion, onNavigate }) {
  const [market, setMarket] = useStateMK(null);
  const [marketError, setMarketError] = useStateMK(null);
  const [listings, setListings] = useStateMK([]);
  const [listingsError, setListingsError] = useStateMK(null);
  const [orders, setOrders] = useStateMK([]);
  const [ordersError, setOrdersError] = useStateMK(null);
  const [loaded, setLoaded] = useStateMK(false);
  const [newVersionAgent, setNewVersionAgent] = useStateMK(null);
  const [fileViewer, setFileViewer] = useStateMK(null); // {agentName, version, fileLabel, text, loading}
  // P2-5 竞态防护（与 skill-library.jsx openVersionContent 同修）：记录"当前
  // 想看的目标"。目标键 = 版本 id + 文件名——同一版本的 Agent.md / Memory.md
  // 也是两个不同目标，连点它们同样会竞态。
  const fileTargetRef = useRefMK(null);
  const [toast, setToast] = useStateMK({ text: '', visible: false });
  const toastTimerRef = useRefMK(null);

  function showToast(text) {
    if (toastTimerRef.current) clearTimeout(toastTimerRef.current);
    setToast({ text, visible: true });
    toastTimerRef.current = setTimeout(() => setToast((t) => ({ ...t, visible: false })), 3000);
  }
  useEffectMK(() => () => { if (toastTimerRef.current) clearTimeout(toastTimerRef.current); }, []);

  // 版本文件查看器的 ESC（modal 自身不监听 document，宿主统一处理）
  useEffectMK(() => {
    if (!fileViewer) return undefined;
    const onEsc = (e) => { if (e.key === 'Escape') setFileViewer(null); };
    document.addEventListener('keydown', onEsc);
    return () => document.removeEventListener('keydown', onEsc);
  }, [fileViewer]);

  const refresh = useCallbackMK(async () => {
    const jsonOrThrow = async (r) => { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); };
    const [mRes, lRes, oRes] = await Promise.allSettled([
      hzFetch('/api/market').then(jsonOrThrow),
      hzFetch('/api/listings').then(jsonOrThrow),
      hzFetch('/api/orders').then(jsonOrThrow),
    ]);
    if (mRes.status === 'fulfilled') { setMarket(mRes.value); setMarketError(null); }
    else setMarketError(mRes.reason?.message || '网络错误');
    if (lRes.status === 'fulfilled') { setListings(Array.isArray(lRes.value.listings) ? lRes.value.listings : []); setListingsError(null); }
    else setListingsError(lRes.reason?.message || '网络错误');
    if (oRes.status === 'fulfilled') { setOrders(Array.isArray(oRes.value.orders) ? oRes.value.orders : []); setOrdersError(null); }
    else setOrdersError(oRes.reason?.message || '网络错误');
    setLoaded(true);
  }, []);

  // Re-fetch on mount AND whenever the header's tenant switcher logs in/out
  // (authVersion bumps in app.jsx's onAuthChanged) — otherwise an already-
  // mounted Market tab would keep showing the previous tenant's entitlements.
  useEffectMK(() => { refresh(); }, [refresh, authVersion]);

  const canManage = hzCan(me?.role, 'create'); // +新版本 / 发布 share one permission tier
  const canOrder = hzCan(me?.role, 'order_create');
  const canManageOrders = hzCan(me?.role, 'order_manage');

  async function handlePublish(v, agent) {
    // Contract gap: GET /api/market's versions[] is documented as
    // {version,status,changelog,created_at} with no `id`, but publish needs
    // one (vid). Reading v.id optimistically — if the backend doesn't
    // actually send it this 404s cleanly (toast, not a crash) rather than
    // guessing a fake id. Flagged in the handoff report.
    try {
      const resp = await hzFetch(`/api/agent-versions/${encodeURIComponent(v.id)}/publish`, { method: 'POST' });
      if (resp.status === 403) { showToast('无权限：需要 Admin 或 Engineer 角色'); return; }
      if (!resp.ok) { showToast('发布失败：HTTP ' + resp.status); return; }
      showToast(`已发布「${agent.name}」v${v.version}`);
      refresh();
    } catch (e) { showToast('发布失败：网络错误'); }
  }

  // 联合追加：拉取该版本的 md 快照原文。404（无快照或无权，draft 尤其常见）
  // → toast「该版本无内容快照」并收起窗口，不硬渲染空内容。
  // P2-5 竞态防护：快速连点两个版本（或同版本的两个文件）时，先点的慢响应
  // 可能在后点的窗口打开后才回来，直接 set 会用旧内容覆盖新窗（错误分支同理
  // 会错误地关掉新窗）。请求发起时记下目标键，每个异步边界后核对目标未变才生效。
  async function handleViewFile(agent, v, fileKey, fileLabel) {
    if (v.id == null) { showToast('缺少版本 ID，无法查看'); return; }
    const target = `${v.id}:${fileKey}`;
    fileTargetRef.current = target;
    setFileViewer({ agentName: agent.name, version: v.version, fileLabel, text: '', loading: true });
    const isCurrent = () => fileTargetRef.current === target;
    try {
      const resp = await hzFetch(`/api/agent-versions/${encodeURIComponent(v.id)}/file/${fileKey}`);
      if (!isCurrent()) return; // 过期响应——用户已切去看别的版本/文件
      if (resp.status === 404) { setFileViewer(null); showToast('该版本无内容快照'); return; }
      if (!resp.ok) { setFileViewer(null); showToast('加载失败：HTTP ' + resp.status); return; }
      const text = await resp.text();
      if (!isCurrent()) return;
      setFileViewer((fv) => (fv ? { ...fv, text, loading: false } : fv));
    } catch (e) {
      if (!isCurrent()) return;
      setFileViewer(null);
      showToast('加载失败：网络错误');
    }
  }

  async function handleOrder(listing) {
    try {
      const resp = await hzFetch('/api/orders', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ listing_id: listing.id }),
      });
      if (resp.status === 403) { showToast('无权限：需要 Admin 或 Engineer 角色'); return; }
      if (!resp.ok) { showToast('下单失败：HTTP ' + resp.status); return; }
      showToast(`已下单「${listing.agent_name}」`);
      refresh();
    } catch (e) { showToast('下单失败：网络错误'); }
  }

  async function handleOrderAction(order, action) {
    try {
      const resp = await hzFetch(`/api/orders/${encodeURIComponent(order.id)}/${action}`, { method: 'POST' });
      if (resp.status === 409) { showToast('操作失败：订单当前状态不允许该操作'); return; }
      if (resp.status === 403) { showToast('无权限：仅 Admin 可操作'); return; }
      if (!resp.ok) { showToast('操作失败：HTTP ' + resp.status); return; }
      showToast(action === 'approve' ? '已核准订单' : '已关闭订单');
      refresh();
    } catch (e) { showToast('操作失败：网络错误'); }
  }

  const agents = (market && Array.isArray(market.agents)) ? market.agents : [];
  // Defensive sort (newest first) — if the backend already returns feed
  // pre-sorted this is a stable no-op; if not, the UI still reads correctly.
  const feed = (market && Array.isArray(market.feed))
    ? [...market.feed].sort((a, b) => new Date(b.created_at || 0) - new Date(a.created_at || 0))
    : [];

  return (
    <div className="proj-view">
      <div className="proj-head">
        <div className="proj-head-l">
          <h1>Market</h1>
          <p>Agent 市场 · 版本发布 · 货架与订单。市场为平台级公共资产，全租户共享可见。</p>
        </div>
        <div className="proj-head-r">
          <button className="hdr-btn" onClick={refresh} title="重新拉取市场数据">刷新</button>
        </div>
      </div>

      <div className="mk-body">
        {loaded && !marketError && !listingsError &&
          <DshLocalPreview me={me} authVersion={authVersion} marketAgents={agents} listings={listings}/>}
        <section className="mk-section">
          <div className="mk-section-head"><h3>AGENT 市场</h3><span className="mk-section-rule" /></div>
          {marketError && <div className="av-fetch-warn">加载市场数据失败：{marketError}（后端可能未就绪，可点击"刷新"重试）</div>}
          {!loaded ? (
            <div className="mk-empty">加载中…</div>
          ) : agents.length === 0 ? (
            <div className="mk-empty">暂无已注册 Agent</div>
          ) : (
            <div className="mk-grid">
              {agents.map((a) => (
                <MkAgentCard key={a.id} agent={a} canManage={canManage}
                             onNewVersion={setNewVersionAgent} onPublish={handlePublish}
                             onViewFile={handleViewFile} />
              ))}
            </div>
          )}
        </section>

        <section className="mk-section">
          <div className="mk-section-head"><h3>更新动态</h3><span className="mk-section-rule" /></div>
          <div className="mk-feed">
            {!loaded ? (
              <div className="mk-feed-empty">加载中…</div>
            ) : feed.length === 0 ? (
              <div className="mk-feed-empty">暂无发布动态</div>
            ) : (
              feed.map((f, i) => (
                <div className="mk-feed-row" key={i}>
                  <span className="mk-feed-code">{f.code}</span>
                  <span className="mk-feed-ver">v{f.version}</span>
                  <span className="mk-feed-changelog">{f.changelog || '—'}</span>
                  <span className="mk-feed-time">{mkRelativeTime(f.created_at)}</span>
                </div>
              ))
            )}
          </div>
        </section>

        <section className="mk-section">
          <div className="mk-section-head"><h3>货架</h3><span className="mk-section-rule" /></div>
          {listingsError && <div className="av-fetch-warn">加载货架失败：{listingsError}（后端可能未就绪，可点击"刷新"重试）</div>}
          {!loaded ? (
            <div className="mk-empty">加载中…</div>
          ) : listings.length === 0 ? (
            <div className="mk-empty">暂无上架 Listing</div>
          ) : (
            <div className="mk-grid">
              {listings.map((l) => (
                <MkListingCard key={l.id} listing={l} canOrder={canOrder}
                               onOrder={handleOrder} onTrial={() => onNavigate?.('agents')} />
              ))}
            </div>
          )}
        </section>

        <section className="mk-section">
          <div className="mk-section-head"><h3>订单</h3><span className="mk-section-rule" /></div>
          {ordersError && <div className="av-fetch-warn">加载订单失败：{ordersError}（后端可能未就绪，可点击"刷新"重试）</div>}
          {!loaded ? (
            <div className="mk-empty">加载中…</div>
          ) : orders.length === 0 ? (
            <div className="mk-empty">暂无订单</div>
          ) : (
            <div className="mk-orders-table-wrap">
              <table className="proj-table" style={{ border: 0, borderRadius: 0 }}>
                <thead>
                  <tr>
                    <th className="col-id">订单</th><th>Agent</th><th className="col-id">版本</th>
                    <th>定价</th><th>金额</th><th className="col-status">状态</th><th className="col-updated">创建</th>
                    {canManageOrders && <th>操作</th>}
                  </tr>
                </thead>
                <tbody>
                  {orders.map((o) => (
                    <tr key={o.id}>
                      <td className="col-id">#{o.id}</td>
                      <td>{o.agent_name} <span style={{ color: 'var(--muted)', fontFamily: 'var(--font-mono)', fontSize: 10.5 }}>{o.code}</span></td>
                      <td className="col-id">v{o.version}</td>
                      <td><span className={`mk-pricing-badge ${o.pricing_model}`}>{mkPricingLabel(o.pricing_model)}</span></td>
                      <td>{o.pricing_model === 'free' || o.price == null ? '—' : '¥' + o.price}</td>
                      <td className="col-status"><span className={`mk-order-status ${o.status}`}>{mkOrderStatusLabel(o.status)}</span></td>
                      <td className="col-updated">{mkRelativeTime(o.created_at)}</td>
                      {canManageOrders && (
                        <td style={{ whiteSpace: 'nowrap' }}>
                          {o.status === 'created' && <button className="mk-card-btn" onClick={() => handleOrderAction(o, 'approve')}>核准</button>}
                          {o.status === 'provisioned' && <button className="mk-card-btn" onClick={() => handleOrderAction(o, 'close')}>关闭</button>}
                        </td>
                      )}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      </div>

      {newVersionAgent && (
        <MkNewVersionModal
          agent={newVersionAgent}
          onClose={() => setNewVersionAgent(null)}
          onSubmitted={() => {
            const name = newVersionAgent.name;
            setNewVersionAgent(null);
            showToast(`已创建「${name}」新草稿版本`);
            refresh();
          }}
        />
      )}
      <MkVersionFileModal viewer={fileViewer} onClose={() => setFileViewer(null)} />
      {toast.visible && <div className="av-toast">{toast.text}</div>}
    </div>
  );
}

Object.assign(window, { MarketView });

// dsh-metrics-v1
