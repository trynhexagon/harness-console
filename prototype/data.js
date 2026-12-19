// Mock data for Harness Console

window.HERMES_AGENTS = [
  {
    id: 'req',
    name: '需求分析 Agent',
    code: 'REQ-01',
    role: 'Requirements Analyst',
    desc: '从模糊业务描述中提炼用户故事、场景与边界条件',
    color: 'oklch(0.62 0.14 55)',
    skills: 18,
    runs: 247,
  },
  {
    id: 'prd',
    name: 'PRD 编写 Agent',
    code: 'PRD-02',
    role: 'Product Doc Writer',
    desc: '基于已确认需求生成结构化 PRD，含验收标准',
    color: 'oklch(0.55 0.13 240)',
    skills: 22,
    runs: 189,
  },
  {
    id: 'proto',
    name: '原型设计 Agent',
    code: 'PRT-03',
    role: 'Prototype Designer',
    desc: '依据 PRD 输出可交互低保真原型与组件结构',
    color: 'oklch(0.58 0.11 160)',
    skills: 14,
    runs: 132,
  },
  // Doc E ⑨：新增两内置 Agent 的 settings 演示卡（供 settings-view 的
  // ModelsSection 渲染每 Agent 模型配置）。id 需与 settings-view.jsx
  // ModelsSection 的 models 默认键一致（promo / feedback），否则会索引 undefined。
  // skills/runs 为演示数值，与 mock 其余条目同为占位。
  {
    id: 'promo',
    name: '宣传方案 Agent',
    code: 'PRM-05',
    role: 'Promo Planner',
    desc: '把原型描述转成宣传方案包：分镜脚本、视频参数与发布渠道建议',
    color: 'oklch(0.62 0.14 80)',
    skills: 9,
    runs: 0,
  },
  {
    id: 'feedback',
    name: '反馈分析 Agent',
    code: 'FBK-06',
    role: 'Feedback Analyst',
    desc: '对真实用户反馈做主题聚类与情感分析，逐条回链需求生成改进意见',
    color: 'oklch(0.55 0.16 320)',
    skills: 7,
    runs: 0,
  },
];

// SUPERSEDED (Wave 3, FR-D2): the old Console view rendered a MemoryInspector
// + SkillsInspector fed by these two mock structures (multi-layer "memory
// fill" bars and a hardcoded per-demo-agent skill trend list). Console is now
// a real monitoring dashboard (ConsoleMonitor in components.jsx, driven by
// GET /api/monitor) and Skill Library is now real-data-driven (GET
// /api/skills — see skill-library.jsx), so neither structure has a remaining
// consumer. Grep-confirmed zero remaining consumers of window.MEMORY_LAYERS /
// window.SKILLS_BY_AGENT after that switch. Commented out (not deleted) —
// same treatment as window.PROJECTS above — so the original mock shape stays
// available for reference/rollback.
//
// window.MEMORY_LAYERS = [
//   {
//     id: 'L0',
//     name: '即时上下文',
//     en: 'Immediate Context',
//     desc: '当前 turn 的输入、思考与工具调用',
//     capacity: 8192,
//     unit: 'tokens',
//     fillBase: 1840,
//     decay: '会话结束即清空',
//     items: [
//       { t: '14:32:08', s: 'user_input', d: '电商 App 用户反馈管理系统' },
//       { t: '14:32:09', s: 'tool_call', d: 'search_similar_projects()' },
//       { t: '14:32:11', s: 'reasoning', d: '识别核心实体: 反馈/标签/工单' },
//     ],
//   },
//   {
//     id: 'L1',
//     name: '任务记忆',
//     en: 'Task Memory',
//     desc: '本次任务从启动到结束的所有中间产物',
//     capacity: 64,
//     unit: 'entries',
//     fillBase: 12,
//     decay: '任务完成 7 天后归档',
//     items: [
//       { t: '14:31', s: 'goal', d: '完成需求 → PRD → 原型 全链路' },
//       { t: '14:32', s: 'subtask', d: '需求拆解 (REQ-01)' },
//       { t: '14:32', s: 'artifact', d: 'requirements.draft.v1' },
//     ],
//   },
//   {
//     id: 'L2',
//     name: '项目记忆',
//     en: 'Project Memory',
//     desc: '跨任务共享的项目级知识、术语、决策',
//     capacity: 512,
//     unit: 'entries',
//     fillBase: 287,
//     decay: '项目归档前持久化',
//     items: [
//       { t: '04-22', s: 'glossary', d: '工单状态机 = open|triaged|resolved' },
//       { t: '04-19', s: 'decision', d: '反馈分类采用 4 大类 + 标签' },
//       { t: '04-15', s: 'persona', d: 'P1: 客服主管, 高频用户' },
//     ],
//   },
//   {
//     id: 'L3',
//     name: '长期记忆',
//     en: 'Long-term Memory',
//     desc: '跨项目沉淀的模式、最佳实践、Skill 索引',
//     capacity: 16384,
//     unit: 'entries',
//     fillBase: 9421,
//     decay: '永久',
//     items: [
//       { t: '历史', s: 'pattern', d: 'B 端反馈系统 12 例最佳实践' },
//       { t: '历史', s: 'skill_idx', d: '54 个 Skill 调用经验向量' },
//       { t: '历史', s: 'failure', d: '常见 PRD 漏洞 23 类' },
//     ],
//   },
// ];
//
// window.SKILLS_BY_AGENT = {
//   req: [
//     { name: '用户故事拆解', invocations: 312, level: 4, trend: [4,5,6,8,9,11,14,16,18,22,28,34], delta: '+3 today' },
//     { name: '边界条件枚举', invocations: 198, level: 3, trend: [2,3,3,5,6,7,9,12,14,15,17,20], delta: '+2 today' },
//     { name: '相似项目检索', invocations: 421, level: 5, trend: [8,10,13,15,18,22,28,33,38,42,47,52], delta: '+5 today' },
//     { name: '利益相关者识别', invocations: 87, level: 2, trend: [1,2,2,3,3,4,5,6,6,7,8,10], delta: '+1 today' },
//     { name: '业务目标对齐', invocations: 156, level: 3, trend: [3,4,5,7,8,9,11,13,14,15,16,18], delta: '+2 today' },
//   ],
//   prd: [
//     { name: '验收标准生成', invocations: 267, level: 4, trend: [3,5,7,9,11,14,17,20,22,25,28,32], delta: '+4 today' },
//     { name: '功能列表结构化', invocations: 198, level: 3, trend: [2,4,5,7,9,11,13,15,17,19,21,24], delta: '+3 today' },
//     { name: '依赖关系标注', invocations: 124, level: 3, trend: [1,2,3,4,5,6,8,10,11,13,15,17], delta: '+1 today' },
//     { name: '指标定义', invocations: 89, level: 2, trend: [1,1,2,3,3,4,5,6,7,8,9,11], delta: '+2 today' },
//   ],
//   proto: [
//     { name: '组件树搭建', invocations: 178, level: 3, trend: [2,3,4,6,8,10,12,14,16,18,20,23], delta: '+3 today' },
//     { name: '交互流程图', invocations: 142, level: 3, trend: [1,2,3,5,7,9,11,13,15,16,18,20], delta: '+2 today' },
//     { name: '空状态设计', invocations: 67, level: 2, trend: [0,1,1,2,3,3,4,5,6,7,8,9], delta: '+1 today' },
//   ],
// };

// 项目列表 — 控制台承载的并发工作流
//
// SUPERSEDED (M3, FR-A6): Projects view now reads real data from GET /api/projects
// + GET /api/dashboard (fetched once in app.jsx, see refreshProjects/refreshDashboard),
// not this static array. Grep-confirmed zero remaining consumers of window.PROJECTS /
// window.PROJECT_KPIS after that switch (projects-view.jsx was the only reader of
// PROJECT_KPIS; app.jsx was the only reader of PROJECTS) — commented out rather than
// deleted so the original mock shape stays available for reference/rollback.
//
// window.PROJECTS = [
//   {
//     id: 2891, name: '反馈管理系统', workspace: 'fenghuang-tech',
//     stage: 'proto', stageProgress: 0.6, status: 'running',
//     progress: 78, owner: { name: '陈立', initial: 'L', color: 'oklch(0.62 0.14 55)' },
//     updated: '2 分钟前', duration: '4m12s',
//     storyCount: 27, skillCalls: 142, priority: 'P1',
//     desc: '客服 + 产品双角色，看板式工单流转',
//   },
//   {
//     id: 2890, name: '优惠券中台 v2', workspace: 'fenghuang-tech',
//     stage: 'done', stageProgress: 1, status: 'done',
//     progress: 100, owner: { name: '王雨', initial: 'Y', color: 'oklch(0.55 0.13 240)' },
//     updated: '38 分钟前', duration: '6m48s',
//     storyCount: 41, skillCalls: 218, priority: 'P0',
//     desc: '模板配置 + 发放策略 + 防薅风控',
//   },
//   {
//     id: 2889, name: '客服工作台改版', workspace: 'fenghuang-tech',
//     stage: 'prd', stageProgress: 0.3, status: 'paused',
//     progress: 42, owner: { name: '李煜', initial: 'L', color: 'oklch(0.58 0.11 160)' },
//     updated: '2 小时前', duration: '—',
//     storyCount: 18, skillCalls: 67, priority: 'P2',
//     desc: '快捷指令 + 多渠道收件箱',
//   },
//   {
//     id: 2888, name: '业务数据看板', workspace: 'fenghuang-tech',
//     stage: 'done', stageProgress: 1, status: 'done',
//     progress: 100, owner: { name: '张然', initial: 'R', color: 'oklch(0.55 0.18 25)' },
//     updated: '昨天', duration: '3m52s',
//     storyCount: 22, skillCalls: 121, priority: 'P1',
//     desc: '多租户、可拖拽组件、定时邮件',
//   },
//   {
//     id: 2887, name: '会员等级体系', workspace: 'fenghuang-tech',
//     stage: 'req', stageProgress: 0.4, status: 'running',
//     progress: 18, owner: { name: '陈立', initial: 'L', color: 'oklch(0.62 0.14 55)' },
//     updated: '5 分钟前', duration: '0m44s',
//     storyCount: 6, skillCalls: 14, priority: 'P1',
//     desc: '积分体系 + 权益矩阵 + 升级路径',
//   },
//   {
//     id: 2886, name: '订单履约追踪', workspace: 'fenghuang-tech',
//     stage: 'proto', stageProgress: 0.2, status: 'queued',
//     progress: 65, owner: { name: '王雨', initial: 'Y', color: 'oklch(0.55 0.13 240)' },
//     updated: '3 小时前', duration: '—',
//     storyCount: 31, skillCalls: 89, priority: 'P2',
//     desc: '全链路状态机 + 异常告警',
//   },
//   {
//     id: 2885, name: 'AB 实验平台 v3', workspace: 'fenghuang-tech',
//     stage: 'done', stageProgress: 1, status: 'done',
//     progress: 100, owner: { name: '李煜', initial: 'L', color: 'oklch(0.58 0.11 160)' },
//     updated: '昨天', duration: '5m22s',
//     storyCount: 35, skillCalls: 174, priority: 'P0',
//     desc: '分流引擎 + 显著性自动判定',
//   },
//   {
//     id: 2884, name: '推送中心重构', workspace: 'fenghuang-tech',
//     stage: 'prd', stageProgress: 0.7, status: 'failed',
//     progress: 56, owner: { name: '张然', initial: 'R', color: 'oklch(0.55 0.18 25)' },
//     updated: '2 天前', duration: '2m08s',
//     storyCount: 14, skillCalls: 38, priority: 'P2',
//     desc: 'PRD Agent 调用超时，需复跑',
//   },
//   {
//     id: 2883, name: '搜索召回优化', workspace: 'fenghuang-tech',
//     stage: 'done', stageProgress: 1, status: 'done',
//     progress: 100, owner: { name: '陈立', initial: 'L', color: 'oklch(0.62 0.14 55)' },
//     updated: '3 天前', duration: '7m13s',
//     storyCount: 19, skillCalls: 152, priority: 'P1',
//     desc: '词向量 + 多路融合 + 兜底策略',
//   },
//   {
//     id: 2882, name: '个性化推荐 v4', workspace: 'fenghuang-tech',
//     stage: 'done', stageProgress: 1, status: 'done',
//     progress: 100, owner: { name: '王雨', initial: 'Y', color: 'oklch(0.55 0.13 240)' },
//     updated: '4 天前', duration: '8m41s',
//     storyCount: 48, skillCalls: 256, priority: 'P0',
//     desc: '冷启动 + 多样性约束 + 实时反馈',
//   },
// ];
//
// window.PROJECT_KPIS = [
//   { label: '进行中', value: 2, sub: '+1 vs 昨天', tone: 'accent' },
//   { label: '排队 / 暂停', value: 2, sub: '需关注', tone: 'muted' },
//   { label: '本周完成', value: 5, sub: '准时 100%', tone: 'green' },
//   { label: '平均 Pipeline 时长', value: '5m 21s', sub: '↓ 12% vs 上周', tone: 'green' },
//   { label: '累计 Skill 调用', value: '12,847', sub: '+218 今日', tone: 'ink' },
//   { label: 'L3 长期记忆', value: '9.4k', sub: '条沉淀模式', tone: 'ink' },
// ];

// SUPERSEDED (Wave 3, FR-D2): 演示对话脚本 — drove the old Console view's
// scripted req→prd→proto chat playback (app.jsx's runPipeline() typed these
// lines into the Chat pane on a timer). Console is now a real monitoring
// dashboard (ConsoleMonitor in components.jsx, GET /api/monitor polling) with
// no chat surface to play a script into — retired together with
// AgentRail/Workflow/Chat/Inspector (see components.jsx's retirement note).
// Grep-confirmed zero remaining consumers of window.DEMO_SCRIPT. Commented
// out (not deleted) — same treatment as window.PROJECTS above.
//
// window.DEMO_SCRIPT = {
//   req: [
//     { role: 'agent', text: '收到。我先确认核心目标：构建一套面向客服与产品团队的 App 用户反馈管理系统，对吗？', delay: 800 },
//     { role: 'agent', kind: 'tool', text: 'recall_pattern("B端反馈系统")  →  命中 12 条历史模式', delay: 1100 },
//     { role: 'agent', text: '识别出 4 个核心实体：反馈条目、标签体系、工单流转、看板视图。我建议先从这四块拆 user story。', delay: 1400 },
//     { role: 'agent', kind: 'memory', text: '已写入 项目记忆: 核心实体清单 v0.1', delay: 900 },
//     { role: 'agent', text: '需求分析草稿已就绪，27 条 user story + 8 类边界条件。是否移交给 PRD Agent？', delay: 1200 },
//   ],
//   prd: [
//     { role: 'agent', text: '已接收 27 条 user story。开始结构化 PRD…', delay: 800 },
//     { role: 'agent', kind: 'tool', text: 'apply_skill("验收标准生成") × 27', delay: 1500 },
//     { role: 'agent', text: 'PRD v0.1 生成完毕：4 章节，27 个功能点，每个功能附 3-5 条 AC。', delay: 1100 },
//   ],
//   proto: [
//     { role: 'agent', text: '基于 PRD 开始搭建组件树…', delay: 700 },
//     { role: 'agent', kind: 'tool', text: 'compose_layout("看板 + 详情抽屉")', delay: 1200 },
//     { role: 'agent', text: '原型 v0.1 已输出：5 个核心页面 + 12 个组件。可在右侧 Skills 面板查看本轮新增能力。', delay: 1300 },
//   ],
// };
