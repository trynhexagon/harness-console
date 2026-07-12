"""The Hermes product pipeline — the same three stages the console UI shows
(需求分析 → PRD → 原型), but each stage is a real DeepSeek call whose output
feeds the next. This is the vertical slice that makes the console "real".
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
]


# §E Fake 模式: HERMES_FAKE_LLM=1 时 live pipeline 吐 3 段固定示例 markdown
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
        "    D --> E[三段落盘为版本化 Markdown]\n"
        "    E --> F[用户查看/下载文档]\n"
        "```\n\n"
        "## 非功能需求\n首 token 延迟不劣于现状；落盘操作不阻塞流式渲染。\n\n"
        "## 里程碑\nM1：持久层 + 落盘可下载。"
    ),
    "proto": (
        "主要页面：Live Pipeline 单页，顶部输入框 + 运行按钮。\n"
        "核心组件：三段卡片（需求分析 / PRD / 原型描述），每张卡片含状态标签与正文区。\n"
        "关键交互流：输入想法 → 点击运行 → 三段依次流式展开 → 完成后可在卡片外下载生成的文档。"
    ),
}


def build_document(*, run_id: int, idea: str, version: int, created: str, stage_answers: dict[str, str]) -> str:
    """Assemble the M1 落盘 markdown (Doc C §D): frontmatter + 三节, one per
    STAGES key. `stage_answers` maps STAGES[i]['key'] -> that stage's full
    streamed answer text."""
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
    ]
    return "\n".join(lines)
