"""FR-E1b · 宣传动画渲染器（自研纯 Python SVG motion graphics，SMIL 场景链）。

镜像 `backend/swimlane/` 的模块切分（layout / svggen / validate / render CLI），
并沿用其两条硬纪律：

1. **`pm_` 前缀避免与 vendored kernel 撞名**——`render_promo.py`（本包 CLI，与
   `render_swimlane.py`/`render_arch.py` 一样**以子进程运行、绝不 import 进主
   进程**）把 `backend/vendor/arch_diagram/` 放上 `sys.path`，好按引用复用其
   文本测量原语（`Measurer` / `fit_text_block` / `wrap_for_width` /
   `line_height`）与 PNG 光栅化（`animate.export_png` = rsvg-convert→cairosvg
   同一条链），同时 `import pm_layout`/`pm_svggen`/`pm_validate` 稳定解析到本包
   自己的兄弟模块，不受 sys.path 次序影响。

2. **主进程只 import `pm_spec`**（纯数据 + schema 预校验，无 flat 兄弟依赖，
   故 `from .promo_motion import pm_spec` 作为普通子包 import 完全安全）；
   `pm_layout`/`pm_svggen`/`pm_validate`/`render_promo` 是**子进程专属**（用
   flat `import` 风格 + vendored 依赖，只有脚本自身作为 __main__ 执行时才解析
   得到），与 `backend/swimlane/` 包内模块的定位一致。

动画语义对齐 remotion-video 五组件（Doc E §1）：title=大标题淡入上滑 /
typewriter=逐字显现 / features=列表逐条滑入 / stats=横条生长（ProgressBar 语义）
/ cta=脉冲强调。视频文件渲染（mp4）仍属排除项待拍板——本渲染器只产可循环播放
的动画 SVG + 首场静帧海报 PNG。
"""
