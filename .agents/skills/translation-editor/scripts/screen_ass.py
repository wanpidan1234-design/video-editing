"""Create a separate burn-in ASS from a checked bilingual ASS and reviewed picture text."""

import argparse
import json
import math
from pathlib import Path
import re
import runpy


subtitle = runpy.run_path(str(Path(__file__).resolve().parents[2] / "translate-video/scripts/subtitles.py"))
# Size, tracking, outline, shadow and fade-in/out (ms) at PlayResY 720.
DEFAULTS = {"hard": (39, 0, .8, 1, 0), "role": (32, 2, .6, 1, 100),
            "card": (41, 2, .6, 1, 0), "note": (33, 1, 1, 1, 60)}
FIELDS = {"kind", "start", "end", "x", "y", "align", "en", "zh", "cue",
          "font", "size", "spacing", "outline", "shadow", "fade"}
LANGUAGE_BREAK = subtitle["DUAL_ENGLISH"]


def number(value, low, high):
    if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError(f"需要 {low} 到 {high} 之间的数值，收到 {value!r}")
    return value


def clean(text):
    if not isinstance(text, str) or not text.strip() or "\r" in text or "\x00" in text:
        raise ValueError("缺少有效原文或译文")
    return text.strip()


def ass_text(text):
    return r"\N".join(subtitle["literal"](subtitle["screen_line"](s)) for s in text.splitlines())


def layer(item, width, lines, indices, replaced):
    if not isinstance(item, dict) or set(item) - FIELDS:
        raise ValueError("画面文字条目不是对象或含未知字段")
    kind = item["kind"]
    size, spacing, outline, shadow, fade = DEFAULTS[kind]
    zh, en = clean(item["zh"]), clean(item["en"])
    if not re.search(r"[\u3400-\u9fff]", zh) and not (
            kind == "hard" and re.fullmatch(r"[\d\s、，.:%+/-]+", zh) and re.search(r"\d", zh)):
        raise ValueError("画面译文缺少中文")
    a, b = (round(number(item[k], 0, 35999) * 1000) for k in ("start", "end"))
    start, end = (subtitle["stamp"](t, True) for t in (a, b))
    if b <= a or start == end:
        raise ValueError("时间倒置或不足一个 ASS 时间单位")
    x, y = number(item["x"], 0, width), number(item["y"], 0, 720)
    align = item.get("align", 5)
    if type(align) is not int or align not in range(1, 10):
        raise ValueError("align 应为 1–9")
    font = clean(item.get("font", "Microsoft YaHei"))
    if not re.fullmatch(r"[\w .-]+", font):
        raise ValueError("字体名含 ASS 控制符或无效字符")
    size = number(item.get("size", size), 1, 200)
    spacing = number(item.get("spacing", spacing), 0, 50)
    outline = number(item.get("outline", outline), 0, 16)
    shadow = number(item.get("shadow", shadow), 0, 16)
    fade = round(number(item.get("fade", min(fade, (b-a)//2)), 0, (b-a)//2))
    if kind == "hard":
        n = item.get("cue")
        if type(n) is not int or not 1 <= n <= len(indices) or n in replaced:
            raise ValueError("英文硬字幕须一一对应未处理的对白编号")
        original = lines[indices[n-1]].split(",", 9)
        # Refuse to suppress English unless both timing and both texts match the same Dual cue.
        if len(original) != 10 or original[1:4] != [start, end, "Dual"]:
            raise ValueError(f"第 {n} 条与原字时间不符，先按原字范围拆条、对时")
        actual_zh, size_tag, actual_en = LANGUAGE_BREAK.split(original[9])
        expected_en = ass_text(en)
        if actual_en != expected_en and "\n" not in en and r"\N" in actual_en:
            fitted, fitted_size = subtitle["fit_english"](subtitle["screen_line"](en), width, float(size_tag))
            if fitted_size == float(size_tag):
                expected_en = ass_text(fitted)
        if actual_zh != ass_text(zh) or actual_en != expected_en:
            raise ValueError(f"第 {n} 条双语与画面记录不符，请复核后重新生成")
        replaced.add(n)
    elif "cue" in item:
        raise ValueError("只有已核对的英文硬字幕能替换对白")
    tags = (rf"\an{align}\pos({x},{y})\q2\fn{font}\b0\fs{size}\fsp{spacing}"
            rf"\bord{outline}\shad{shadow}\blur0.35\fad({fade},{fade})")
    return f"Dialogue: 1,{start},{end},Dual,,0,0,0,,{{{tags}}}{ass_text(zh)}"


def build(text, items, duration_ms=None):
    if not isinstance(items, list) or not items:
        raise ValueError("请输入非空的已核对画面文字数组")
    lines = text.splitlines()
    width = next((int(s.split(":")[1]) for s in lines if s.startswith("PlayResX:")), 0)
    indices = [i for i, s in enumerate(lines) if s.startswith("Dialogue:")]
    if (width <= 0 or "PlayResY: 720" not in lines or not indices
            or not any(s.startswith("Style: Dual,") for s in lines)):
        raise ValueError("请提供 translate-video 生成的双语 ASS")
    if ("[Events]" not in lines or lines.index("[Events]") > indices[0]
            or any(line.strip().startswith("[") for line in lines[indices[0]:])):
        raise ValueError("需要以 [Events] 为末段的标准双语稿")
    for i in indices:
        fields = lines[i].split(",", 9)
        if (len(fields) != 10 or fields[0] != "Dialogue: 0" or fields[3] != "Dual"
                or len(LANGUAGE_BREAK.findall(fields[9])) != 1):
            raise ValueError("需要未经替换的双语稿，不能使用已经合成过的烧录稿")
    replaced, extra = set(), []
    for i, item in enumerate(items, 1):
        try:
            extra.append(layer(item, width, lines, indices, replaced))
            if duration_ms is not None and round(item["end"] * 1000) > duration_ms + 5:
                raise ValueError("画面译文超出片长")
        except (ValueError, KeyError, TypeError) as exc:
            raise ValueError(f"画面条目 {i} 处理失败，{exc}") from exc
    skip = {indices[n-1] for n in replaced}
    remaining = [line for i, line in enumerate(lines) if i not in skip]
    return "\n".join(remaining + extra) + "\n", len(skip)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bilingual", type=Path)
    parser.add_argument("screen_json", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        items = json.loads(args.screen_json.read_text(encoding="utf-8-sig"))
        result, count = build(args.bilingual.read_text(encoding="utf-8-sig"), items)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf-8-sig") as stream:
            stream.write(result)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(f"已排入 {len(items)} 条画面译文，其中 {count} 条沿用原片英文。请实看合成预览。")


if __name__ == "__main__":
    main()
