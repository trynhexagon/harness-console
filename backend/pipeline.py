"""The Harness Console product pipeline — the four stages the console UI shows
(需求分析 → PRD → 原型 → 宣传方案), but each stage is a real DeepSeek call whose
output feeds the next. This is the vertical slice that makes the console
"real".

宣传方案段（FR-E1, 需求域 E）借鉴本机 `remotion-video-plugin` 的方法论
（分镜结构 / 预置组件词表 / 风格·分辨率预设）产出「宣传方案包」markdown，
不搬渲染链（node+ffmpeg，待拍板）；方案包内含仅用预置组件的 Remotion 组合
代码块，本地可闭环渲染。它是主管线第 4 段（原型描述天然是其输入，"产品→
宣传"路径线性完整），并入需求文档「## 宣传方案」节，不单独产 artifact。
"""

STAGES = [
    {
        "key": "req",
        "title": "需求分析",
        "system": "你是一位资深产品经理。用中文、结构化、克制地输出,不要客套话。",
        "prompt": (
            "基于下面的产品想法,做一份结构化需求分析:目标用户、核心痛点、"
            "关键功能(P0/P1)、成功指标、主要风险。每项简短。\n\n{context}"
        ),
    },
    {
        "key": "prd",
        "title": "PRD 编写",
        # M1 (Doc C §D): 固定章节骨架,让落盘文档跨 run 结构一致、可被后续
        # (PDF/绘图) 阶段稳定解析。只升级 system,不动 prompt / 其余 stage
        # (Doc B 原则 1 / NFR-1 — 不重写核心循环)。
        "system": (
            "你是一位资深产品经理,写精简可执行的 PRD。用中文。"
            "严格按以下 Markdown 二级标题输出,标题文字与顺序不变:"
            "## 背景 / ## 目标用户 / ## 痛点 / ## 功能需求列表(每条须带验收标准) / "
            "## 非功能需求 / ## 里程碑。"
            "「## 功能需求列表」的条目写完之后、「## 非功能需求」之前,必须追加一个 "
            "```mermaid 代码块(flowchart TD),用简洁的中文节点描述这份 PRD 的主流程"
            "(核心用户操作路径的关键步骤,4-8 个节点),不要额外解释文字,"
            "只要 ```mermaid 围栏代码块本体(FR-A3 轻量档渲染的数据源)。"
        ),
        "prompt": (
            "基于上面的需求分析,写一份精简 PRD:功能列表(带验收标准)、"
            "关键用户流程、非功能要求、里程碑。只写 P0 范围,别铺开。\n\n{context}"
        ),
    },
    {
        "key": "proto",
        "title": "原型描述",
        "system": "你是一位产品设计师,用文字描述界面与交互原型。用中文。",
        "prompt": (
            "基于上面的 PRD,描述关键界面与交互原型:主要页面、核心组件、"
            "关键交互流。用清单式文字,让工程师能据此直接开工。\n\n{context}"
        ),
    },
    {
        "key": "promo",
        "title": "宣传方案",
        # FR-E1（需求域 E）: 主管线第 4 段（收尾）。system 把 remotion-video 的
        # 预置组件词表 / 风格·分辨率预设写成硬约束,让产出的「宣传方案包」结构
        # 固定、且内含可直接放进 remotion-video 项目渲染的合法 JSX 组合代码块。
        "system": (
            "你是一位资深产品发布与增长营销策划(宣传方案师),借鉴 remotion-video "
            "程序化视频方法论产出「宣传方案包」。用中文、结构化、克制,不要客套话。"
            "严格按以下 Markdown 三级标题输出,标题文字与顺序一字不变:"
            "### 目标受众与钩子 / ### 分镜脚本 / ### 视频参数 / ### Remotion 组合代码 / "
            "### 发布渠道建议。硬约束:"
            "1)「### 分镜脚本」必须是一个 Markdown 表格,表头恰为五列且顺序为:"
            "场景 | 时长 | 画面 | 口播 | 字幕;每行一个分镜,共 4-6 行。"
            "2)「### 视频参数」必须写明风格与分辨率:风格只能取 tech / minimal / "
            "energetic 之一,分辨率只能取 1080p / 720p / vertical 之一,各附一句选择理由。"
            "3)「### Remotion 组合代码」必须且只能输出一个 ```jsx 围栏代码块,内容组件"
            "只允许使用这 5 个预置组件:TitleSlide、TypeWriter、MacTerminal、CodeBlock、"
            "ProgressBar(可配合 Remotion 原生 AbsoluteFill / Sequence 做布局与分镜编排,"
            "但不得引入其它自定义或第三方组件);代码块须是可直接放入 remotion-video "
            "项目渲染的合法 JSX(含 import 与一个默认导出的组合组件)。"
            "4)「### 发布渠道建议」给 3-5 条渠道与投放建议,清单式。"
            "5)篇幅纪律(实测教训:超长会被输出上限腰斩,丢失末尾小节):全包控制在"
            "约 1800 字内;分镜 4-5 行、画面/口播/字幕每格 ≤20 字;JSX ≤40 行;"
            "五个小节缺一不可——若篇幅吃紧,压缩分镜与渠道的文字,"
            "绝不允许省略「### Remotion 组合代码」的 jsx 代码块。"
            "只输出正文本身,不要在三级标题之外再加一级/二级标题,不要额外解释文字。"
        ),
        # 实测:宣传包(受众+分镜表+参数+JSX+渠道)在默认 3000 max_tokens 下被
        # 截断丢尾——promo 段单独提额,run_pipeline 读本字段(其余段缺省 3000)。
        "max_tokens": 4096,
        "prompt": (
            "基于上面的需求分析、PRD 与原型描述,为这个产品产出一份可直接落地的宣传"
            "方案包:提炼目标受众与传播钩子、编写五列分镜脚本表、给定视频风格与分辨率"
            "参数、输出一段仅用预置组件的 Remotion 组合代码、给出发布渠道建议。代码块"
            "须可直接放入 remotion-video 项目渲染。\n\n{context}"
        ),
    },
]


# §E Fake 模式: HERMES_FAKE_LLM=1 时 live pipeline 吐 4 段固定示例 markdown
# 代替真实 DeepSeek 调用（验证 / 省配额用）；SSE 事件序列与真实模式完全一致
# （app.py 里同样发 stage_start/content/stage_done，只是 content 来自这里而
#不是 stream_chat）。
FAKE_STAGE_ANSWERS: dict[str, str] = {
    "req": (
        "目标用户：中小型 SaaS 团队的产品经理与运营负责人。\n"
        "核心痛点：需求散落在聊天记录与文档里，缺少结构化沉淀，反复口头对齐耗时。\n"
        "关键功能（P0）：一句话输入 → 自动生成结构化需求分析；P1：历史需求检索与去重。\n"
        "成功指标：单次需求分析产出时间从 30 分钟降到 2 分钟以内。\n"
        "主要风险：模型对模糊输入的过度脑补，需要人工复核环节兜底。"
    ),
    "prd": (
        "## 背景\n一句话产品想法当前只能靠人工反复追问才能落成可执行需求。\n\n"
        "## 目标用户\n中小型 SaaS 团队的产品经理。\n\n"
        "## 痛点\n结构化需求产出慢，跨会话不可追溯。\n\n"
        "## 功能需求列表(每条须带验收标准)\n"
        "1. 一句话输入生成需求分析（验收：3 秒内首字返回，输出含目标用户/痛点/功能/指标/风险 5 项）\n"
        "2. 需求分析可落盘为版本化 Markdown（验收：同一想法重跑不覆盖历史版本）\n\n"
        "```mermaid\n"
        "flowchart TD\n"
        "    A[输入一句话产品想法] --> B[需求分析 Agent 生成结构化分析]\n"
        "    B --> C[PRD Agent 生成分章节 PRD]\n"
        "    C --> D[原型 Agent 生成交互原型描述]\n"
        "    D --> E[宣传方案 Agent 生成宣传方案包]\n"
        "    E --> F[四段落盘为版本化 Markdown]\n"
        "    F --> G[用户查看/下载文档]\n"
        "```\n\n"
        "## 非功能需求\n首 token 延迟不劣于现状；落盘操作不阻塞流式渲染。\n\n"
        "## 里程碑\nM1：持久层 + 落盘可下载。"
    ),
    "proto": (
        "主要页面：Live Pipeline 单页，顶部输入框 + 运行按钮。\n"
        "核心组件：四段卡片（需求分析 / PRD / 原型描述 / 宣传方案），每张卡片含状态标签与正文区。\n"
        "关键交互流：输入想法 → 点击运行 → 四段依次流式展开 → 完成后可在卡片外下载生成的文档。"
    ),
    "promo": (
        "### 目标受众与钩子\n"
        "目标受众：中小型 SaaS 团队的产品经理与运营负责人。\n"
        "传播钩子：一句话产品想法，30 分钟的需求整理压到 2 分钟——「说人话，出文档」。\n\n"
        "### 分镜脚本\n"
        "| 场景 | 时长 | 画面 | 口播 | 字幕 |\n"
        "|---|---|---|---|---|\n"
        "| 开场 | 0-3s | 深色背景标题浮现 | 产品经理还在手敲需求文档？ | 一句话，生成结构化需求 |\n"
        "| 痛点 | 3-8s | 散落的聊天记录与文档飞入 | 需求散落、反复对齐、越理越乱 | 30 分钟 → 反复返工 |\n"
        "| 方案 | 8-16s | 终端输入想法，四段卡片依次展开 | 输入想法，需求分析、PRD、原型、宣传方案自动生成 | 需求分析 · PRD · 原型 · 宣传 |\n"
        "| 证据 | 16-22s | 代码块高亮验收标准 | 每条功能都带可验收标准 | 可执行 · 可追溯 |\n"
        "| 收尾 | 22-27s | 进度条填满 + Logo | 30 分钟的活，2 分钟搞定 | Harness Console |\n\n"
        "### 视频参数\n"
        "风格：tech（贴合面向研发/产品团队的技术调性，深色背景 + 等宽字体更可信）。\n"
        "分辨率：1080p（官网首页与视频号/B 站横屏投放的通用规格）。\n\n"
        "### Remotion 组合代码\n"
        "```jsx\n"
        "import { AbsoluteFill, Sequence } from \"remotion\";\n"
        "import { TitleSlide, TypeWriter, MacTerminal, CodeBlock, ProgressBar } from \"./components\";\n"
        "\n"
        "export const PromoVideo = () => (\n"
        "  <AbsoluteFill style={{ backgroundColor: \"#0b1020\" }}>\n"
        "    <Sequence from={0} durationInFrames={90}>\n"
        "      <TitleSlide title=\"一句话，生成结构化需求\" subtitle=\"Harness Console\" />\n"
        "    </Sequence>\n"
        "    <Sequence from={90} durationInFrames={150}>\n"
        "      <TypeWriter text=\"输入产品想法 → 需求分析 → PRD → 原型 → 宣传方案\" />\n"
        "    </Sequence>\n"
        "    <Sequence from={240} durationInFrames={150}>\n"
        "      <MacTerminal command=\"hermes run '库存周转看板'\" />\n"
        "    </Sequence>\n"
        "    <Sequence from={390} durationInFrames={150}>\n"
        "      <CodeBlock language=\"markdown\" code=\"1. 一句话输入生成需求分析（验收：3 秒内首字返回）\" />\n"
        "    </Sequence>\n"
        "    <Sequence from={540} durationInFrames={90}>\n"
        "      <ProgressBar progress={1} label=\"30 分钟 → 2 分钟\" />\n"
        "    </Sequence>\n"
        "  </AbsoluteFill>\n"
        ");\n"
        "\n"
        "export default PromoVideo;\n"
        "```\n\n"
        "### 发布渠道建议\n"
        "- 官网首页 Hero 区自动循环播放（静音 + 字幕，1080p 横屏）。\n"
        "- 视频号 / B 站技术区投放，标题突出「30 分钟 → 2 分钟」。\n"
        "- 产品 X（Twitter）发布线程首条置顶，配 GIF 首帧。\n"
        "- 面向 PM 社群做 27 秒短片种草，引导试用。"
    ),
}


def build_document(*, run_id: int, idea: str, version: int, created: str, stage_answers: dict[str, str]) -> str:
    """Assemble the 落盘 markdown (Doc C §D + FR-E1): frontmatter + 四节, one
    per STAGES key. `stage_answers` maps STAGES[i]['key'] -> that stage's full
    streamed answer text. 第 4 节「## 宣传方案」是 FR-E1 增量（宣传方案包并入
    同一份需求文档,不单独产 artifact）。"""
    lines = [
        "---",
        f"run_id: {run_id}",
        f"idea: {idea}",
        f"version: {version}",
        f"created: {created}",
        "---",
        "",
        "## 需求分析",
        stage_answers.get("req", ""),
        "",
        "## PRD",
        stage_answers.get("prd", ""),
        "",
        "## 原型描述",
        stage_answers.get("proto", ""),
        "",
        "## 宣传方案",
        stage_answers.get("promo", ""),
    ]
    return "\n".join(lines)
