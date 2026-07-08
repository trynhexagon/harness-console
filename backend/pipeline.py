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
        "system": "你是一位资深产品经理,写精简可执行的 PRD。用中文。",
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
