# Harness Console

**凤凰科技 · 多 Agent 工作台**　管理 Agent 团队、Skill 和项目，查看每次运行使用的模型、生成的报告和执行回执。支持 DeepSeek、Kimi 和兼容 Chat Completions 的模型网关。

[浏览系统截图](https://trynhexagon.github.io/harness-console/) · [快速体验](#快速体验) · [部署与模型配置](#部署与模型配置) · [更新记录](CHANGELOG.md) · [English](#english)

![五岗数字员工与运行记录](screenshots/agents.png)

## 五岗记录与报告

打开 **Agent 团队 → 五岗运行记录**，在「各岗最新」按岗位查看结果，或切换到「最近记录」按时间查看最近 30 条。两种视图都从这 30 条记录中取数。点击一行中的报告名称即可在页内预览，查看已归档的结果不会再次派工。

| 岗位 | 核对内容 |
| --- | --- |
| DE-01 租赁报价 | 站点类型、共享户数和待核实报价 |
| DE-02 起租合规 | 起租日期、签章和订单要件 |
| DE-03 变更稽核 | 订单变更与设备关联差异 |
| DE-04 套表调平 | 重复合计行、分表与总表差异 |
| DE-05 经营分析 | 月末计提和各类收入的环比变化 |

![DE-04 套表调平的核算报告与复核事项](screenshots/worker-report.png)

每次完成的派工归档三份文件。**模型报告**概述程序执行情况和复核事项，**核算报告**保留本机引擎输出，**执行回执**列出规划和复核两次模型响应的用量、响应标识以及产物清单。报告可以切换查看，也可以下载原件。运行记录中的「产物」是核算引擎输出的文件数，和 Console 归档的三份文件分别统计。

[查看模型报告](screenshots/model-report.png) · [查看执行回执](screenshots/execution-receipt.png) · [查看运行监控](screenshots/console.png)

所有公开截图均来自隔离的演示实例，使用合成数据。示例模型、时间、用量和报告仅供体验，五岗实测计数为 0。截图中的四条产品流水线使用内置示例生成，与五岗记录分开统计。

## 快速体验

安装 Docker 后，在仓库根目录运行以下命令。演示使用临时容器，无需密钥，也无需挂载数据目录。退出后容器内的数据随之清除。

```bash
git clone https://github.com/trynhexagon/harness-console.git
cd harness-console
docker build -t harness-console:demo .
docker run --rm -p 127.0.0.1:18082:8000 \
  -e HERMES_FAKE_LLM=1 -e HERMES_DEMO_FIVE=1 \
  -e LLM_PROVIDER=demo -e LLM_MODEL=demo-chat \
  -e LLM_BASE_URL=https://example.invalid/v1 -e TZ=Asia/Shanghai \
  harness-console:demo
```

打开 [五岗 Agent](http://127.0.0.1:18082/console/?view=agents&team=five) 或 [套表调平示例报告](http://127.0.0.1:18082/console/?view=agents&team=five&run=4&report=kernel&demo=1)。按 Esc 可关闭报告。

只有同时开启两个演示开关、未配置执行桥且处于默认组织时，接口才返回只读的五岗示例和 15 份示例文件。演示模式禁止真实派工。请使用独立的空数据目录，启动时会登记演示 Agent、Skill 和预置统计，监控区仍读取当前数据库。

## 工作流与视图

| 入口 | 功能 | 截图 |
| --- | --- | --- |
| `/console/?view=agents&team=five` | 岗位筛选、运行记录、三类报告和按权限派工 | [Agent 团队](screenshots/agents.png) |
| `/console/?view=console` | 只读五岗记录、统计、运行时间线、审计和用量 | [运行监控](screenshots/console.png) |
| `/console/?view=library` | 版本化 Skill、调用趋势和来源 | [Skill Library](screenshots/skill-library.png) |
| `/console/?view=projects` | 项目、关联运行及产物 | [项目](screenshots/projects.png) |
| `/console/?view=settings` | 当前模型配置、权限与审计，其余页签为设计预览 | [设置](screenshots/settings.png) |
| `/` | 需求分析 → PRD → 原型描述 → 宣传方案，支持手动分析反馈 | [Live Pipeline](screenshots/live-pipeline.png) |
| `/console/?view=market` | 发布目录和开通流程，支付仍为模拟实现 | — |

![五岗运行监控、实测与预置计数、流水线和产物](screenshots/console.png)

## 部署与模型配置

从 v0.7.3 起，产品名统一为 **Harness Console**。Hermes、OpenCode 和 DeepSeek Harness 是运行时名称。升级现有实例时，请继续使用原有数据目录和私有配置。Compose 服务名 `hermes`、`HERMES_*` 环境变量和 `hermes.db` 数据库文件名保持兼容。已有克隆可通过以下命令更新远程地址。

```bash
git remote set-url origin https://github.com/trynhexagon/harness-console.git
```

在仓库根目录创建私有配置。默认服务只绑定本机，数据持久化到 `./data`。首次部署请使用新的数据目录。

```bash
cp .env.example .env
chmod 600 .env
# 在 .env 中配置下文的一组网关参数
docker compose up --build -d
```

打开 [本机控制台](http://127.0.0.1:8000/console/?view=agents)。在 Settings 查看配置，或访问 `/api/health` 核对实际模式和模型。密钥已配置只表示存在对应凭据，鉴权结果以模型服务响应为准。

### DeepSeek

```dotenv
DEEPSEEK_API_KEY=填写自己的密钥
DEEPSEEK_BASE_URL=https://api.deepseek.com/v1
DEEPSEEK_MODEL=填写账户可用的模型标识
```

具体模型和参数见 [DeepSeek 开放平台文档](https://api-docs.deepseek.com/)。

### Kimi 或其他兼容网关

以下为 Kimi 联调示例。切换网关时，请一起替换服务商、地址、模型和密钥，按对应模型的要求调整采样参数。

```dotenv
LLM_PROVIDER=moonshot
LLM_BASE_URL=https://api.moonshot.cn/v1
LLM_MODEL=kimi-k2.6
LLM_API_KEY=填写自己的密钥
LLM_TEMPERATURE=0.6
LLM_THINKING=disabled
```

- 当 `LLM_PROVIDER`、`LLM_BASE_URL`、`LLM_MODEL`、`LLM_API_KEY` 任一非空时，密钥依次读取 `LLM_API_KEY__<SLUG>`、`LLM_API_KEY`。旧配置依次读取 `DEEPSEEK_API_KEY__<SLUG>`、`DEEPSEEK_API_KEY`。组织 slug 转大写并把连字符换成下划线。
- `LLM_TEMPERATURE=default` 会省略温度字段。网关不支持 `thinking` 时请留空 `LLM_THINKING`。
- 单个部署使用一个网关。Agent 创建流程可用 `MODEL_PLANNER` 和 `MODEL_EXECUTOR` 指定同网关下的角色模型。五岗规划与报告使用主模型，需支持非流式 Chat Completions、JSON 输出和用量回执。产品流水线使用 SSE 流式文本，支持可选的推理字段。工具调用、多模态和 Responses API 需另行适配。

### 接入真实五岗

真实派工需要默认组织已登记的 DE-01 至 DE-05、可用模型和独立核算环境。开源仓库包含执行桥和接口测试。业务核算引擎、输入表及凭据由部署者提供。新建普通 Agent 只生成能力定义。

1. 在隔离工作区提供 `engine/billing_5employees_engine.py` 及 `DE01_*/input_待处理表` 至 `DE05_*/input_待处理表`，每个岗位使用两份 XLSX 输入。适配器的参数与输出约定见 [执行桥](tools/worker_bridge.py) 和 [接口测试](tools/test_worker_bridge.py)。
2. 保持 `HERMES_FAKE_LLM=0`、`HERMES_DEMO_FIVE=0`，在 Console 和执行桥的私有配置中设置相同的随机 `WORKER_BRIDGE_TOKEN`。执行桥只监听 `127.0.0.1:18766`。在 Docker Desktop 下可将 Console 的 `WORKER_BRIDGE_URL` 配为 `http://host.docker.internal:18766`，先确认主机可达。
3. 在安装了核算引擎依赖的主机上启动执行桥，重建 Console 容器后，用默认组织 Admin 或 Engineer 从 Agent 页发起调用。

```bash
python3 tools/worker_bridge.py --workspace /your/isolated-worker-workspace \
  --config /your/private/runtime.env --state /your/private/worker-receipts
docker compose up -d --force-recreate
```

模型先规划，服务端校验岗位和允许的动作，本机引擎在独立目录核算，模型再根据岗位、状态、数量和输出摘要生成报告。原始工作簿与核算报告留在本机。重复的 `request_id` 不会重新派工。断线或重启后遇到不确定结果时，请先核查回执。

五岗统计按 `seed`、`live`、`other` 区分来源。首次成功派工时会冻结原统计基线，再叠加已完成的派工。请让 Console 独占写入 `data/dsh-five-counts.json`，避免其他同步器覆盖。快照缺失或损坏时界面显示待同步。

### 受控远程访问

远程部署请先在本机设置默认组织管理员密码，配置 TLS 反向代理和访问控制。请勿将免登录模式直接暴露到公网。

```bash
docker compose exec hermes python -m backend.admin_setup
# 在 .env 中设置 HERMES_REQUIRE_AUTH=1
docker compose up -d --force-recreate
```

默认组织为凤凰科技，登录标识为 `fenghuang-tech`，管理员为 `owner`。必须登录模式下，缺失、无效或过期的令牌会返回 401。仅默认组织已登录的管理员可注册新组织。当前使用单进程 SQLite，令牌有效期七天，尚未支持主动吊销和刷新。

## 验证

使用独立的临时容器运行测试。下列命令使用模拟 HTTP 服务与隔离数据库，无需调用付费模型。

```bash
docker build -t harness-console:test .
docker run --rm --network none harness-console:test python -m unittest backend.tests.console_v07_check -v
docker run --rm --network none harness-console:test python -m unittest backend.tests.worker_integration_check -v
docker run --rm --network none harness-console:test python backend/tests/tenant_isolation_check.py
docker run --rm --network none harness-console:test python backend/tests/skill_stats_check.py
```

## 项目结构

```text
backend/       FastAPI、SQLite、模型网关、运行与产物管理
prototype/     React 18 控制台和本地前端依赖，无需 npm 构建
tools/         可选的本机执行桥与独立测试
screenshots/   使用合成数据拍摄的系统截图
index.html     GitHub Pages 静态展示页
```

## English

Harness Console is a multi-agent workbench from Phoenix Technology. Manage agents, skills and projects, inspect recent runs, and open model reports, calculation reports and execution receipts in one place. The backend uses FastAPI, SQLite and configurable Chat Completions gateways, including DeepSeek and Kimi.

[Browse the screenshots](https://trynhexagon.github.io/harness-console/) or [run the local demo](#快速体验). All public examples use synthetic data. Live dispatch requires model credentials, registered roles and a separate local calculation engine. The demo never dispatches a worker or counts sample runs as live usage.

Licensed under [Apache 2.0](LICENSE).
