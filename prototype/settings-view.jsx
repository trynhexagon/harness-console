// Settings — 体现 Hermes 作为企业 Agent 底座的关键配置面

const { useState: useSV, useEffect: useEffectSV } = React;

const SETTINGS_SECTIONS = [
  { id: 'workspace', label: '工作区', desc: '名称、成员、归属' },
  { id: 'models', label: 'Agent 模型', desc: '每个 Agent 使用的 LLM' },
  { id: 'memory', label: '多层记忆策略', desc: '容量、TTL、淘汰' },
  { id: 'tools', label: '工具 & MCP', desc: '外部能力接入' },
  { id: 'rbac', label: '权限 & 审计', desc: 'RBAC 与操作日志' },
  { id: 'quota', label: '配额 & 成本', desc: '预算与限流' },
  { id: 'deploy', label: '部署', desc: '私有化与 endpoint' },
  { id: 'compliance', label: '数据合规', desc: 'PII / 留存' },
];

function Field({ label, hint, children }) {
  return (
    <div className="set-field">
      <div className="set-field-l">
        <div className="set-field-label">{label}</div>
        {hint && <div className="set-field-hint">{hint}</div>}
      </div>
      <div className="set-field-r">{children}</div>
    </div>
  );
}

function Toggle({ on, onChange }) {
  return (
    <button type="button" className="set-toggle" data-on={on ? '1' : '0'}
            onClick={() => onChange(!on)}><i /></button>
  );
}

function WorkspaceSection() {
  const [name, setName] = useSV('Fenghuang Tech');
  const [region, setRegion] = useSV('cn-shanghai');
  return (
    <>
      <h3 className="set-h3">工作区</h3>
      <Field label="工作区名称">
        <input className="proj-search" style={{ maxWidth: 320, width: '100%' }} value={name} onChange={(e) => setName(e.target.value)} />
      </Field>
      <Field label="部署区域" hint="数据驻留区域，创建后不可更改">
        <select className="proj-search" style={{ maxWidth: 220, width: '100%', appearance: 'auto' }} value={region} onChange={(e) => setRegion(e.target.value)}>
          <option value="cn-shanghai">cn-shanghai · 上海</option>
          <option value="cn-beijing">cn-beijing · 北京</option>
          <option value="ap-singapore">ap-singapore · 新加坡</option>
          <option value="us-west-2">us-west-2 · 俄勒冈</option>
        </select>
      </Field>
      <Field label="成员" hint="管理员可邀请成员、分配 Agent 与项目权限">
        <div className="set-members">
          <span className="owner-av" style={{ background: 'oklch(0.62 0.14 55)' }}>L</span>
          <span className="owner-av" style={{ background: 'oklch(0.55 0.13 240)' }}>Y</span>
          <span className="owner-av" style={{ background: 'oklch(0.58 0.11 160)' }}>L</span>
          <span className="owner-av" style={{ background: 'oklch(0.55 0.18 25)' }}>R</span>
          <span className="owner-av" style={{ background: 'var(--ink-3)' }}>+8</span>
          <button className="hdr-btn" style={{ marginLeft: 12 }}>邀请成员</button>
        </div>
      </Field>
    </>
  );
}

function ModelsSection() {
  const [health, setHealth] = useSV(null);
  const [error, setError] = useSV('');
  useEffectSV(() => {
    let active = true;
    hzFetch('/api/health').then(r => { if (!r.ok) throw Error('HTTP ' + r.status); return r.json(); })
      .then(j => { if (active) setHealth(j); }).catch(e => { if (active) setError(e.message); });
    return () => { active = false; };
  }, []);
  return <>
    <h3 className="set-h3">当前模型连接</h3>
    <p className="set-h3-sub">显示服务端实际配置。修改部署环境配置并重启后生效，密钥不在浏览器中展示。</p>
    {error && <div className="av-fetch-warn">连接信息加载失败：{error}</div>}
    {!health ? <p>正在读取模型配置…</p> : <div className="set-card"><div className="set-card-body">
      {[['Provider', health.provider], ['协议', health.protocol || 'chat-completions'],
        ['网关地址', health.base_url], ['主模型', health.model], ['规划 / 检查 / 评估', health.planner_model],
        ['执行', health.executor_model], ['模式', health.fake_mode ? '合成演示 · 未调用模型' : '真实调用模式'],
        ['凭据状态', health.fake_mode ? '演示模式无需凭据' : health.tenant_key_configured ? '已配置（不代表连接已验证）' : '未配置']].map(([label,value]) =>
          <Field key={label} label={label}><span style={{overflowWrap:'anywhere'}}>{value || '未配置'}</span></Field>)}
    </div></div>}
    <h3 className="set-h3">兼容模型网关</h3>
    <p className="set-h3-sub">通过 LLM_PROVIDER、LLM_BASE_URL、LLM_MODEL、LLM_API_KEY 接入兼容 Chat Completions 的网关；规划与执行可用 MODEL_PLANNER / MODEL_EXECUTOR 分别覆盖。当前单网关配置，工具调用与多模态需另行适配。</p>
    <h3 className="set-h3">外部数字员工</h3>
    <p className="set-h3-sub">DeepSeek Harness 的模型与权限由其运行时管理；Console 展示已登记的五岗定义和同步统计。</p>
  </>;
}

function MemorySection() {
  return (
    <>
      <h3 className="set-h3">多层记忆策略</h3>
      <p className="set-h3-sub">为每一级记忆配置容量、TTL 与淘汰策略。Hermes 推理时按需召回，越上层越快、越下层越完整。</p>
      <table className="set-table">
        <thead><tr><th>层级</th><th>容量</th><th>TTL</th><th>淘汰策略</th><th>加密</th><th>启用</th></tr></thead>
        <tbody>
          <tr>
            <td><span className="mem-id">L0</span> 即时上下文</td>
            <td>8,192 tokens</td><td>会话结束</td><td>LRU</td>
            <td>at-rest</td><td><Toggle on={true} onChange={() => {}} /></td>
          </tr>
          <tr>
            <td><span className="mem-id">L1</span> 任务记忆</td>
            <td>64 entries</td><td>7 天后归档</td><td>LRU</td>
            <td>at-rest</td><td><Toggle on={true} onChange={() => {}} /></td>
          </tr>
          <tr>
            <td><span className="mem-id">L2</span> 项目记忆</td>
            <td>512 entries</td><td>项目归档</td><td>importance score</td>
            <td>at-rest + transit</td><td><Toggle on={true} onChange={() => {}} /></td>
          </tr>
          <tr>
            <td><span className="mem-id">L3</span> 长期记忆</td>
            <td>16,384 entries</td><td>永久</td><td>定期 compact</td>
            <td>at-rest + transit + KMS</td><td><Toggle on={true} onChange={() => {}} /></td>
          </tr>
        </tbody>
      </table>
      <Field label="召回策略" hint="Agent 推理时按需从上至下检索，命中即返回">
        <div className="proj-filter-group">
          <button className="on">分级召回</button>
          <button>全量召回</button>
          <button>仅 L0+L1</button>
        </div>
      </Field>
      <Field label="跨项目共享 L3" hint="允许同工作区项目共享长期沉淀。关闭则每个项目隔离。">
        <Toggle on={true} onChange={() => {}} />
      </Field>
    </>
  );
}

function ToolsSection() {
  const tools = [
    { name: 'vector_search', kind: '内置', desc: '基于 embedding 的语义检索', status: 'on' },
    { name: 'graph_build', kind: '内置', desc: '构建依赖/流程图谱', status: 'on' },
    { name: 'jira-mcp', kind: 'MCP', desc: '读取/创建 Jira 工单', status: 'on' },
    { name: 'figma-mcp', kind: 'MCP', desc: '读写 Figma 文件', status: 'on' },
    { name: 'github-mcp', kind: 'MCP', desc: '代码仓与 PR 操作', status: 'on' },
    { name: 'slack-mcp', kind: 'MCP', desc: '发送通知与请求审批', status: 'off' },
    { name: 'sql-runner', kind: '自建', desc: '只读访问 BI 数仓', status: 'on' },
  ];
  return (
    <>
      <h3 className="set-h3">工具 & MCP</h3>
      <p className="set-h3-sub">Agent 可调用的外部能力。所有 MCP server 走统一沙箱 + 审计 + 配额。</p>
      <table className="set-table">
        <thead><tr><th>名称</th><th>类型</th><th>描述</th><th>状态</th><th></th></tr></thead>
        <tbody>
          {tools.map(t => (
            <tr key={t.name}>
              <td><code style={{ fontFamily: 'var(--font-mono)', fontSize: 12 }}>{t.name}</code></td>
              <td><span className="set-tag">{t.kind}</span></td>
              <td style={{ color: 'var(--ink-3)' }}>{t.desc}</td>
              <td><span className={`status-pill-table ${t.status === 'on' ? 'done' : 'queued'}`}>{t.status === 'on' ? '已启用' : '已禁用'}</span></td>
              <td style={{ textAlign: 'right' }}><button className="hdr-btn">配置</button></td>
            </tr>
          ))}
        </tbody>
      </table>
      <button className="hdr-btn primary" style={{ marginTop: 12 }}>+ 接入新工具</button>
    </>
  );
}

// T4: matrix stays the mock 4-column table (启动 Pipeline / 注册 Skill / 修改
// 记忆 / 查看审计 — a different axis than the real RBAC actions in T5's
// hzCan table); only the current-role row highlight + identity subtitle are
// real, sourced from `me`.
function RbacSection({ me }) {
  const role = me?.role || 'Admin';
  const rowCls = (r) => (r === role ? 'set-role-current' : '');
  return (
    <>
      <h3 className="set-h3">权限 & 审计</h3>
      <p className="set-h3-sub">
        基于角色的访问控制 (RBAC) + 全量操作审计。所有 Agent 调用、记忆写入、Skill 注册都有可追溯日志。
        <br />
        当前身份：<b style={{ color: 'var(--ink)' }}>{me?.tenant?.name || '—'}</b> · <b style={{ color: 'var(--ink)' }}>{me?.user?.name || '—'}</b> · <b style={{ color: 'var(--accent)' }}>{role}</b>
      </p>
      <Field label="角色矩阵">
        <table className="set-table" style={{ marginTop: 0 }}>
          <thead><tr><th>角色</th><th>启动 Pipeline</th><th>注册 Skill</th><th>修改记忆</th><th>查看审计</th></tr></thead>
          <tbody>
            <tr className={rowCls('Admin')}><td><b>Admin</b></td><td>✓</td><td>✓</td><td>✓</td><td>✓</td></tr>
            <tr className={rowCls('Engineer')}><td><b>Engineer</b></td><td>✓</td><td>✓</td><td>L0/L1</td><td>—</td></tr>
            <tr className={rowCls('Reviewer')}><td><b>Reviewer</b></td><td>✓</td><td>—</td><td>—</td><td>✓</td></tr>
            <tr className={rowCls('Viewer')}><td><b>Viewer</b></td><td>—</td><td>—</td><td>—</td><td>—</td></tr>
          </tbody>
        </table>
      </Field>
      <Field label="审计日志保留期">
        <select className="proj-search" style={{ width: 180, appearance: 'auto' }} defaultValue="365">
          <option value="30">30 天</option>
          <option value="90">90 天</option>
          <option value="365">365 天</option>
          <option value="forever">永久</option>
        </select>
      </Field>
      <Field label="敏感操作二次确认" hint="生产项目的 Pipeline 启动需 reviewer 双签">
        <Toggle on={true} onChange={() => {}} />
      </Field>
      <Field label="导出至 SIEM" hint="Splunk / Datadog / 阿里云 SLS">
        <Toggle on={false} onChange={() => {}} />
      </Field>
    </>
  );
}

// T4: real GET /api/usage — replaces the previous mock ¥ spend/budget numbers.
// Budget/cost tracking isn't implemented yet (Doc B scopes real billing out of
// this iteration), so the old "¥8,742 / ¥15,000 预算" progress bar is gone
// rather than kept as a now-fabricated number next to real ones.
function QuotaSection() {
  const [usage, setUsage] = useSV(null);
  const [error, setError] = useSV(null);
  const [loaded, setLoaded] = useSV(false);

  useEffectSV(() => {
    let alive = true;
    (async () => {
      try {
        const resp = await hzFetch('/api/usage');
        if (!resp.ok) throw new Error('HTTP ' + resp.status);
        const j = await resp.json();
        if (alive) { setUsage(j); setError(null); }
      } catch (e) {
        if (alive) setError(e?.message || '网络错误');
      } finally {
        if (alive) setLoaded(true);
      }
    })();
    return () => { alive = false; };
  }, []);

  const totals = (usage && usage.totals) || {};
  return (
    <>
      <h3 className="set-h3">配额 & 成本</h3>
      <p className="set-h3-sub">{(usage && usage.note) || '本月使用量估算 — 精确计费与预算控制待接入。'}</p>
      {error && <div className="av-fetch-warn">加载用量数据失败：{error}（后端可能未就绪，可稍后刷新重试）</div>}
      {!loaded ? (
        <div className="mk-empty">加载中…</div>
      ) : (
        <div className="set-quota-grid">
          <div className="set-quota-card">
            <div className="set-quota-label">预估 Tokens</div>
            <div className="set-quota-val">{totals.tokens_est != null ? totals.tokens_est.toLocaleString() : '—'}</div>
            <div className="set-quota-sub">{usage?.month || ''} · 估算值</div>
          </div>
          <div className="set-quota-card">
            <div className="set-quota-label">Runs</div>
            <div className="set-quota-val">{totals.runs ?? '—'}</div>
            <div className="set-quota-sub">Pipeline 运行次数</div>
          </div>
          <div className="set-quota-card">
            <div className="set-quota-label">Agent 创建</div>
            <div className="set-quota-val">{totals.creations ?? '—'}</div>
            <div className="set-quota-sub">creations</div>
          </div>
          <div className="set-quota-card">
            <div className="set-quota-label">架构图</div>
            <div className="set-quota-val">{totals.diagrams ?? '—'}</div>
            <div className="set-quota-sub">diagrams</div>
          </div>
        </div>
      )}
      <Field label="月度预算" hint="精确计费与预算控制待接入">
        <span style={{ color: 'var(--ink-3)', fontSize: 12.5 }}>未配置预算</span>
      </Field>
      <Field label="超预算行为">
        <div className="proj-filter-group">
          <button className="on">告警 + 降级</button>
          <button>仅告警</button>
          <button>停机</button>
        </div>
      </Field>
      <Field label="单 Pipeline 调用上限">
        <input className="proj-search" style={{ width: 120 }} defaultValue="200" /> <span style={{ marginLeft: 8, color: 'var(--ink-3)' }}>次</span>
      </Field>
    </>
  );
}

function DeploySection() {
  return (
    <>
      <h3 className="set-h3">部署</h3>
      <p className="set-h3-sub">支持 SaaS 多租户、私有化 (VPC / IDC) 与混合部署。所有数据流可走专线。</p>
      <Field label="部署形态">
        <div className="proj-filter-group">
          <button className="on">SaaS</button>
          <button>VPC 私有化</button>
          <button>IDC 物理机</button>
          <button>混合</button>
        </div>
      </Field>
      <Field label="API Endpoint">
        <code className="set-code">https://hermes.fenghuang-tech.io/v1</code>
      </Field>
      <Field label="开放 API" hint="允许外部系统通过 API 触发 Pipeline">
        <Toggle on={true} onChange={() => {}} />
      </Field>
      <Field label="出站白名单" hint="限制 Agent 能访问的外网域名">
        <code className="set-code">api.openai.com, api.anthropic.com, *.fenghuang-tech.io</code>
      </Field>
      <Field label="灰度通道" hint="可将部分 Pipeline 路由至新版本 Agent 进行 A/B">
        <Toggle on={false} onChange={() => {}} />
      </Field>
    </>
  );
}

function ComplianceSection() {
  return (
    <>
      <h3 className="set-h3">数据合规</h3>
      <p className="set-h3-sub">企业级合规要求：PII 脱敏、跨境管控、留存策略、数据出境审批。</p>
      <Field label="PII 自动检测与脱敏" hint="手机号 / 身份证 / 邮箱 / 信用卡 等">
        <Toggle on={true} onChange={() => {}} />
      </Field>
      <Field label="模型训练数据脱敏" hint="发送给 LLM 前替换为占位符，回填后再恢复">
        <Toggle on={true} onChange={() => {}} />
      </Field>
      <Field label="禁止数据出境" hint="所有请求必须落在境内 provider">
        <Toggle on={false} onChange={() => {}} />
      </Field>
      <Field label="对话与产物留存">
        <select className="proj-search" style={{ width: 180, appearance: 'auto' }} defaultValue="365">
          <option value="30">30 天</option>
          <option value="180">180 天</option>
          <option value="365">365 天</option>
          <option value="forever">永久</option>
        </select>
      </Field>
      <Field label="合规框架">
        <div className="set-tags-row">
          <span className="set-tag-on">ISO 27001</span>
          <span className="set-tag-on">SOC 2 Type II</span>
          <span className="set-tag-on">等保三级</span>
          <span className="set-tag">GDPR</span>
          <span className="set-tag">HIPAA</span>
        </div>
      </Field>
    </>
  );
}

function SettingsView({ me }) {
  const [section, setSection] = useSV('models');

  const sectionContent = {
    workspace: <WorkspaceSection />,
    models: <ModelsSection key={String(me?.tenant?.id) + String(me?.authenticated)} />,
    memory: <MemorySection />,
    tools: <ToolsSection />,
    rbac: <RbacSection me={me} />,
    quota: <QuotaSection />,
    deploy: <DeploySection />,
    compliance: <ComplianceSection />,
  };

  return (
    <div className="proj-view">
      <div className="proj-head">
        <div className="proj-head-l">
          <h1>Settings</h1>
          <p>模型连接读取实际服务端配置；权限与审计按当前身份展示。其余配置页为设计预览，交互不会保存到服务端。</p>
        </div>
      </div>
      <div className="set-shell">
        <nav className="set-nav">
          {SETTINGS_SECTIONS.map(s => (
            <button key={s.id} className={`set-nav-btn ${section === s.id ? 'on' : ''}`}
                    onClick={() => setSection(s.id)}>
              <div className="set-nav-label">{s.label}</div>
              <div className="set-nav-desc">{s.desc}</div>
            </button>
          ))}
        </nav>
        <div className="set-form">
          {sectionContent[section]}
        </div>
      </div>
    </div>
  );
}

Object.assign(window, { SettingsView });
