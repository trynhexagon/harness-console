"""T5 · 从**已通过 --check 的宣传动画 spec** 确定性推导两件 remotion-ready 交付件
（纯 Python，零额外 LLM 调用）——对齐本机 `remotion-video` v1.1 skill 的成片链
（AI 语音旁白 / Piper TTS / 字幕烧录 / BGM / ffmpeg）。

* `build_srt(spec)`：按场景 duration 累计出时间轴（`HH:MM:SS,mmm`），每场景的
  `lines` 逐条铺为字幕条目（单条 ≤2 行）。
* `build_voice_script(spec, version)`：分场景表（起止时刻 / 旁白文本〔heading+lines
  串联〕/ 语速建议〔字数÷时长〕）+ 尾部「本地渲染指引」（Piper 批量命令 +
  remotion-video v1.1 调用提示 + 按 style 的 BGM 建议）。

纯数据模块（只用 stdlib），主进程 `promo_service` 以 `from .promo_motion import
pm_deliverables` 直接调用；输入是 spec dict（scenes/kind/heading/lines/
duration_s），与 `pm_spec.validate_spec` 已保证的形状一致。
"""
from __future__ import annotations

from typing import List

# BGM 风格建议按 spec.style 映射（tech/minimal/energetic）
_BGM_BY_STYLE = {
    "tech": "电子/合成器低鼓点，冷色科技感，节拍克制不抢旁白（如 lo-fi tech、minimal synth）",
    "minimal": "舒缓钢琴/环境音，留白干净，衬托克制墨字调性",
    "energetic": "明快鼓点 + 弦乐推进，情绪上扬，配合橙紫活泼视觉",
}

_SUB_MAXLEN = 22          # 单行字幕字符软上限，超出折成 ≤2 行


def _fmt_srt_ts(t: float) -> str:
    ms = int(round(max(0.0, t) * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1_000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _mmss(t: float) -> str:
    total = int(round(max(0.0, t)))
    m, s = divmod(total, 60)
    return f"{m:02d}:{s:02d}"


def _is_ascii_word_char(ch: str) -> bool:
    return ch.isascii() and ch.isalnum()


def _good_break(text: str, i: str) -> bool:
    """i 处可断行：相邻是空格、或不落在一个 ASCII 单词/数字串内部（CJK 之间、
    标点旁均可断）——避免把 'Console' 折成 'Conso|le'。"""
    if not (1 <= i < len(text)):
        return False
    a, b = text[i - 1], text[i]
    if a == " " or b == " ":
        return True
    return not (_is_ascii_word_char(a) and _is_ascii_word_char(b))


def _wrap_two_rows(text: str) -> List[str]:
    """单条字幕 ≤2 行：超软上限则在中点最近的「合法断点」（词/CJK/标点边界）对半
    折（确定性，不依赖测量；不切断 ASCII 单词）。"""
    text = text.strip()
    if len(text) <= _SUB_MAXLEN:
        return [text] if text else [""]
    mid = len(text) // 2
    cut = None
    for off in range(len(text) // 2 + 1):
        for i in (mid - off, mid + off):
            if _good_break(text, i):
                cut = i
                break
        if cut is not None:
            break
    if cut is None:
        cut = mid
    a, b = text[:cut].strip(), text[cut:].strip()
    return [a, b] if b else [a]


def build_srt(spec: dict) -> str:
    """SRT 字幕：时间轴单调、总时长 = 各场景 duration 之和；字幕条数 = 各场景
    lines 条数之和（无 lines 的场景不产字幕，仅占时长）。"""
    scenes = spec.get("scenes", []) or []
    blocks: List[str] = []
    idx = 1
    t = 0.0
    for sc in scenes:
        dur = float(sc.get("duration_s", 0) or 0)
        lines = [str(x) for x in (sc.get("lines") or [])]
        n = len(lines)
        if n == 0:
            t += dur
            continue
        slice_d = dur / n
        for k, ln in enumerate(lines):
            start = t + k * slice_d
            end = t + (k + 1) * slice_d
            rows = _wrap_two_rows(ln)
            blocks.append("\n".join([str(idx), f"{_fmt_srt_ts(start)} --> {_fmt_srt_ts(end)}", *rows]))
            idx += 1
        t += dur
    return ("\n\n".join(blocks) + "\n") if blocks else ""


def _narration(sc: dict) -> str:
    heading = str(sc.get("heading", "")).strip()
    lines = [str(x).strip() for x in (sc.get("lines") or []) if str(x).strip()]
    return "，".join([p for p in [heading, *lines] if p])


def build_voice_script(spec: dict, version: int) -> str:
    """旁白配音稿 markdown：分场景表 + 本地渲染指引。每场景一行数据（行首标记
    `| S{i} |`，供计数）。"""
    scenes = spec.get("scenes", []) or []
    style = str(spec.get("style", "tech"))
    title = str(spec.get("title", ""))

    lines: List[str] = [
        f"# 宣传动画 · 旁白配音稿 · v{version}",
        "",
        f"> 由宣传动画 spec 确定性推导（零额外 LLM 调用），可直接喂给本机 "
        f"`remotion-video` v1.1 skill 的语音旁白链。标题：{title}｜风格：{style}",
        "",
        "## 分场景旁白",
        "",
        "| 场景 | 起止时刻 | 旁白文本 | 语速建议 |",
        "|---|---|---|---|",
    ]
    t = 0.0
    total_chars = 0
    for i, sc in enumerate(scenes, 1):
        dur = float(sc.get("duration_s", 0) or 0)
        narration = _narration(sc)
        chars = len(narration)
        total_chars += chars
        pace = (chars / dur) if dur > 0 else 0.0
        start, end = t, t + dur
        t = end
        # 表格单元内不能有裸竖线（会破表）→ 旁白里的分隔已用「，」，安全
        lines.append(f"| S{i} | {_mmss(start)}–{_mmss(end)} | {narration} | {pace:.1f} 字/秒 |")

    total_dur = t
    avg_pace = (total_chars / total_dur) if total_dur > 0 else 0.0
    lines += [
        "",
        f"合计：{len(scenes)} 个场景 · 总时长 {total_dur:.0f}s · 旁白约 {total_chars} 字 · 平均 {avg_pace:.1f} 字/秒。",
        "",
        "## 本地渲染指引",
        "",
        "> 本稿 + 同批 `字幕_vN.srt` 即可在本机 `remotion-video` v1.1 skill 内合成带旁白/字幕/BGM 的成片。",
        "",
        "### 1. Piper TTS 批量合成旁白（示例）",
        "",
        "```bash",
        "# 每个场景一句旁白 → wav（音色模型可替换；语速按上表建议微调）",
    ]
    for i, sc in enumerate(scenes, 1):
        narration = _narration(sc).replace('"', '\\"')
        lines.append(f'echo "{narration}" | piper --model zh_CN-huayan-medium.onnx --output_file scene{i}.wav')
    lines += [
        "```",
        "",
        "### 2. remotion-video skill（v1.1）成片",
        "",
        "- 调用本机 `remotion-video` skill 的语音旁白能力：AI 语音旁白 / Piper TTS / 字幕烧录 / BGM / ffmpeg 成片。",
        f"- 视觉底：同批产出的动画 SVG（`宣传动画_v{version}.svg`）与首场海报（`宣传动画_v{version}_海报.png`）。",
        f"- 字幕轨：直接引用同批 `字幕_v{version}.srt`（时间轴已与本稿对齐）。",
        "",
        "### 3. BGM 风格建议",
        "",
        f"- 依 spec.style=`{style}` → {_BGM_BY_STYLE.get(style, _BGM_BY_STYLE['tech'])}。",
        "",
    ]
    return "\n".join(lines)
