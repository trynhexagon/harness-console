# Hermes Console

> Front-end prototype for the Hermes multi-agent console UI.
> Pure static React 18 + Babel standalone — no build step required.

[中文](#中文说明) · [English](#english)

---

## 中文说明

**Hermes Console** 是一个多 Agent 控制台 UI 的**前端原型**，用于探索"个人 AI Agent 编排平台"的桌面交互形态。

本仓库**仅包含 UI 原型代码**，不含后端、运行时或任何外部 API 调用。所有数据均为本地 mock。

### 功能预览

- **Projects** — 项目视图（项目状态卡片 / 进度 / 团队）
- **Skill Library** — Skill 库管理（版本 / 状态徽章 / 调用统计 / 代码片段）
- **Settings** — 设置面板（Token 配额 / 模型路由 / 缓存策略）
- **Tweaks Panel** — 调参面板（参数滑块 / 实时预览）

### 技术栈

- **React 18 + ReactDOM 18**（通过 [unpkg](https://unpkg.com) CDN）
- **Babel standalone**（浏览器端 JSX 即时编译，**仅适合原型**，不要用于生产）
- **纯 CSS**（无 Tailwind / SCSS / CSS-in-JS）
- **无 npm 依赖、无构建步骤**

### 本地预览

由于 Babel CDN 在 `file://` 协议下可能因 integrity 校验失败，**推荐起一个本地 http server**：

```bash
git clone https://github.com/superguo999/hermes-console.git
cd hermes-console
python3 -m http.server 8000
# 浏览器打开 http://localhost:8000/prototype/
```

或用 Node 的 `npx serve`：

```bash
npx serve .
# 浏览器打开 http://localhost:3000/prototype/
```

### 项目结构

```
hermes-console/
├── README.md
├── LICENSE                       Apache License 2.0
├── .gitignore
└── prototype/
    ├── index.html                入口 HTML（引用 React/Babel CDN）
    ├── style.css                 全部样式（~40KB）
    ├── data.js                   Mock 数据
    ├── app.jsx                   App 主壳 + 路由
    ├── components.jsx            通用组件
    ├── projects-view.jsx         项目视图
    ├── skill-library.jsx         Skill 库视图
    ├── settings-view.jsx         设置视图
    └── tweaks-panel.jsx          调参面板
```

### 状态与定位

- **阶段**：Prototype（仅交互原型，未做工程化）
- **路线图**：暂无；本仓库定位为**设计参考 + 二次开发起点**
- **Issue / PR**：欢迎，但作者回复可能不及时

### License

Apache License 2.0 — 详见 [LICENSE](LICENSE)。

---

## English

**Hermes Console** is a UI prototype for a multi-agent orchestration console — exploring desktop interaction patterns for a personal AI Agent platform.

This repo contains the **UI prototype only**. No backend, no runtime, no external API calls. All data is local mock.

### Stack

- React 18 + Babel standalone via CDN
- Pure CSS, no npm, no build step

### Run Locally

```bash
git clone https://github.com/superguo999/hermes-console.git
cd hermes-console
python3 -m http.server 8000
# Open http://localhost:8000/prototype/
```

### Status

Prototype only — intended as a design reference and starting point for further development.

Licensed under [Apache License 2.0](LICENSE).
