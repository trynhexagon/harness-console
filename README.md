# Hermes Console

**凤凰科技 · 多 Agent 工作台** — 管理 Agent 定义、Skill、项目、运行记录与产物。支持 DeepSeek 和可配置的 Chat Completions 模型网关。

[English](#english) · [更新记录](CHANGELOG.md) · [部署说明](#部署与模型配置)

![Agent 团队：全宽工作台与五岗数字员工](screenshots/agents.png)

## 0.7.1：可验收的五岗执行链

可选链路：真实模型规划 → 程序闸校验岗位 → 本机核算适配器 → 模型基于程序证据写回执 → 报告归档与实测计数。Agent 页提供逐岗按钮，Console 展示阶段、模型回执、产物和同步状态。每个请求使用独立输出目录；重复 request_id 不重派；断线或重启后的不确定执行需人工核查，不自动算成成功。

`tools/worker_bridge.py` 仅绑定回环地址，使用私有令牌，仅接受五岗白名单。需自行提供匹配的本机核算引擎与验收输入，它们不随仓库分发。使用 Docker Desktop 时可配置 `WORKER_BRIDGE_URL=http://host.docker.internal:18766`，两端使用同一私有 `WORKER_BRIDGE_TOKEN`。

```bash
python tools/worker_bridge.py --workspace /your/isolated-worker-workspace \
  --config /your/private/runtime.env --state /your/private/worker-receipts
```

对于有固定采样要求的网关，可用 `LLM_TEMPERATURE` 和 `LLM_THINKING=enabled|disabled` 配置；`LLM_TEMPERATURE=default` 表示不传温度。参数约束以实际 provider 为准。本机联调使用兼容网关的 Kimi，不能解释为失效的 DeepSeek 凭据已恢复。真实模型联调证据与业务输入保留在私有工作区，公开截图仍只使用合成数据。

## 0.7 带来了什么

- **Agent 团队**：自适应全宽布局；团队成员与创建面板分列；五岗、内置、自建分类和名称/编号/能力搜索。
- **五岗数字员工**：租赁报价、起租合规、变更稽核、套表调平、经营分析。展示登记定义、能力文件与同步统计；执行发生在另行接入的 DeepSeek Harness，创建定义不等于部署运行时。
- **模型网关**：保留原有 DeepSeek 配置；增加 `LLM_PROVIDER / LLM_BASE_URL / LLM_MODEL / LLM_API_KEY`，规划和执行模型默认跟随主模型。兼容范围是流式 Chat Completions，网关仍需逐一联调。
- **统计来源**：演示预置、实测派工、其他来源分开计数；缺失或损坏的五岗快照显示“待同步”，不能解释为零调用。
- **部署边界**：默认仅监听本机；提供必须登录模式与交互式管理员密码初始化，用于受控部署。

本仓已经包含 FastAPI 后端和 SQLite 持久化，**不再是仅有 mock 数据的前端原型**。前端仍使用 React 18 + 浏览器 Babel，无 npm 构建步骤。

## 工作流与视图

| 入口 | 内容 |
|---|---|
| `/` | Live Pipeline：需求 → PRD → 原型描述 → 宣传方案，人工触发反馈分析 |
| `/console/?view=agents` | Agent 创建、登记、删除、能力文件与五岗统计 |
| `/console/?view=projects` | 项目与流水线产物 |
| `/console/?view=library` | 版本化 Skill、调用统计、演示/实测来源 |
| `/console/?view=console` | 运行时间线、产物、审计、用量 |
| `/console/?view=settings` | 当前模型与网关配置（只读）、权限与审计；其他配置页仍为设计预览 |
| `/console/?view=market` | 发布目录和开通流程；支付仍为桩实现 |

![运行监控](screenshots/console.png)
![Skill Library](screenshots/skill-library.png)

以上均为真实界面配合全合成数据的截图。截图中的调用量是演示预置，实测为 0；未连接客户系统、未调用付费模型、未包含客户输入或组织资料。

## 部署与模型配置

```bash
git clone https://github.com/trynhexagon/hermes-console.git
cd hermes-console
cp .env.example .env
chmod 600 .env
# 在 .env 填入自己的模型配置
docker compose up --build -d
# Live: http://localhost:8000/
# Console: http://localhost:8000/console/?view=agents
```

### DeepSeek

```dotenv
DEEPSEEK_API_KEY=填写自己的密钥
DEEPSEEK_BASE_URL=https://api.deepseek.com/v1
DEEPSEEK_MODEL=deepseek-v4-pro
```

模型名称与接口以 [DeepSeek 官方文档](https://api-docs.deepseek.com/) 为准。切换模型后，`/api/health` 和 Agent 页显示实际配置。

### 其他兼容网关

```dotenv
LLM_PROVIDER=compatible
LLM_BASE_URL=https://your-gateway.example/v1
LLM_MODEL=your-model-id
LLM_API_KEY=填写该网关的密钥
# 可选的角色模型覆盖；不填则均跟随 LLM_MODEL
# MODEL_PLANNER=planner-model-id
# MODEL_EXECUTOR=executor-model-id
```

选择任何非空通用 `LLM_*` 配置后，凭据只从 `LLM_API_KEY__<SLUG>` → `LLM_API_KEY` 解析，不会把旧 DeepSeek key 发给新网关。旧模式使用 `DEEPSEEK_API_KEY__<SLUG>` → `DEEPSEEK_API_KEY`。租户 slug 转为大写并将 `-` 替换为 `_`。

当前适配单个网关端点；角色可指定该网关下的不同模型，尚不支持一次运行跨多个 provider 端点。已覆盖文本和可选 `reasoning_content` / `reasoning` 流；工具调用、多模态、Responses API 不在本版协议范围。

### 全合成五岗展示

只在独立的演示数据目录启用：

```dotenv
HERMES_FAKE_LLM=1
HERMES_DEMO_FIVE=1
```

启动后登记五个合成定义、样例 Skill 和明确标注 `seed` 的调用快照。不会启动 DeepSeek Harness、安装插件或执行真实账单任务。真实接入由外部受控同步器写入 `data/dsh-five-counts.json`：

```json
{"version":1,"tenant":1,"days":{"2026-01-01":{"de01-tower-rent-quote":{"seed":3,"live":0,"other":0}}}}
```

只接收白名单五岗 slug 的按日汇总，不接收原始客户事件。当前映射限定默认组织，不宣称可自动发现任意外部 Agent。组织归属为凤凰科技，五岗是能力分类。

### 受控远程访问

可部署在其他 Docker 主机。默认 `HERMES_BIND_HOST=127.0.0.1`；通过 TLS 反向代理和访问控制提供远程入口。首次启动后，在容器中交互设置默认组织管理员密码：

```bash
docker compose exec hermes python -m backend.admin_setup
```

随后在 `.env` 设置 `HERMES_REQUIRE_AUTH=1` 并重建容器：

```bash
docker compose up -d --force-recreate
```

登录组织 `fenghuang-tech`、用户 `owner`。必须登录模式下，缺失、无效或过期 token 返回 401；新增组织仅允许默认组织的已认证 Admin，匿名注册被拒绝。不要将免登录演示模式直接暴露到公网。当前仍有七天 token、无吊销/刷新、单进程 SQLite 等限制，本版不是完整的企业公网多租户服务。

## 验证

```bash
docker compose exec hermes python -m unittest backend.tests.console_v07_check -v
docker compose exec -e HERMES_DEMO_FIVE=0 -e HERMES_REQUIRE_AUTH=0 hermes python backend/tests/tenant_isolation_check.py
docker compose exec -e HERMES_DEMO_FIVE=0 -e HERMES_REQUIRE_AUTH=0 hermes python backend/tests/skill_stats_check.py
```

新回归使用模拟 HTTP 网关和隔离数据库，检查凭据族隔离、文本/推理 SSE、流式错误、认证及合成五岗。协议测试不等于某个远端模型的实测通过。

## 项目结构

```text
backend/       FastAPI、SQLite、Agent/Skill/项目/市场/监控、产物渲染
prototype/     React 控制台与本地固定版本 vendor 资源
screenshots/   全合成数据的产品截图
```

`.env`、`data/`、业务输入、数据库和运行产物不入库。独立 Agent Service 实验分支未在本版合并，避免把另一条线的实现或验收混作本版能力。

## English

Hermes Console is Phoenix Technology's multi-agent workbench, with a FastAPI backend and SQLite persistence. Version 0.7 adds a responsive Agent workspace, search and category filters, five externally executed digital-worker definitions, and configurable Chat Completions gateways.

The screenshots use synthetic definitions and explicitly seeded counts. Registering an Agent does not deploy a runtime. Gateway protocol tests use mocked HTTP; individual providers require integration testing. Remote deployment requires strict authentication, administrator setup, a TLS reverse proxy and access control. This remains a single-process workbench, with experimental market/payment features.

Licensed under [Apache 2.0](LICENSE).
