"""Check the bilingual exports produced by translate-video, without decoding video."""

import html
import json
import math
from pathlib import Path
import re
import runpy
import unicodedata


_renderer = runpy.run_path(str(Path(__file__).resolve().parents[1] /
                               ".agents/skills/translate-video/scripts/subtitles.py"))
screen_line = _renderer["screen_line"]
milliseconds = _renderer["milliseconds"]
HAN = re.compile(r"[\u3400-\u9fff\U00020000-\U000323af]")
OVERRIDE = re.compile(r"(?<!\\)\{[^{}]*\}")
MARGINS = ("MarginL", "MarginR", "MarginV")
DUAL_ENGLISH = _renderer["DUAL_ENGLISH"]


def parse_srt(text):
    for n, block in enumerate(re.split(r"\n(?:[ \t]*\n)+", text.strip()), 1):
        lines = block.splitlines()
        timing = _renderer["TIMING"].fullmatch(lines[1].strip()) if len(lines) >= 2 else None
        if not timing or lines[0].strip() != str(n):
            raise ValueError(f"SRT #{n} 编号或时间格式错误")
        start, end = map(milliseconds, timing.groups())
        yield start, end, [html.unescape(_renderer["TAGS"].sub("", t)).strip() for t in lines[2:]]


def _ass(text):
    canvas, styles, events = {}, {}, []
    fields = []
    for line in text.splitlines():
        key, _, value = line.strip().partition(":")
        if key in ("PlayResX", "PlayResY"):
            canvas[key] = int(value)
        elif key == "Format":
            fields = [field.strip() for field in value.split(",")]
        elif key in ("Style", "Dialogue"):
            values = value.strip().split(",", len(fields) - 1)
            if not fields or len(values) != len(fields):
                raise ValueError(f"ASS {key} 字段数量错误")
            item = dict(zip(fields, values))
            if key == "Style":
                styles[item["Name"]] = item
            else:
                events.append(item)
    width, height = canvas["PlayResX"], canvas["PlayResY"]
    if min(width, height) <= 0 or not events:
        raise ValueError("ASS 画布无效或没有对白")
    return width, height, styles, events


def _ass_time(value):
    if not re.fullmatch(r"\d+:[0-5]\d:[0-5]\d\.\d{2}", value):
        raise ValueError(f"ASS 时间格式错误 {value!r}")
    return milliseconds(value + "0")


def _plain(text):
    # Undo translate-video.literal only after removing real overrides and line breaks.
    text = OVERRIDE.sub("", text).replace(r"\h", " ")
    return [t.replace(r"\{", "{").replace(r"\}", "}").replace("\\\u200b", "\\").strip()
            for t in re.split(r"\\[Nn]", text)]


def _validate(n, kind, lines, error, warn):
    if len(lines) < 2 or not all(lines):
        error("subtitle.bilingual", f"{kind} #{n} 缺少双语对白或有空行")
        return
    if any(screen_line(line) != line for line in lines):
        error("subtitle.punctuation", f"{kind} #{n} 手动换行或收尾含普通尾标")
    if HAN.search(lines[-1]) and not HAN.search(lines[0]):
        error("subtitle.order", f"{kind} #{n} 疑似英文在上、中文在下")
    elif not HAN.search("".join(lines)) or not re.search("[a-zA-Z]", lines[-1]):
        warn("subtitle.language", f"{kind} #{n} 请核实双语是否齐全，纯数字或专名可保留")


def _joined(lines):
    text = " ".join(" ".join(lines).split())
    return re.sub(r"(?<=[\u3400-\u9fff]) (?=[\u3400-\u9fff])", "", text)


def _matches(source, lines):
    # A wrap can remove a comma from the written transcript, including before a quote.
    source = _joined([screen_line(t) for t in source.splitlines()])
    if source == _joined(lines):
        return True
    for line in lines:
        line = _joined([line])
        stem = line.rstrip(_renderer["CLOSING_MARKS"])
        if not stem or not source.startswith(stem):
            return False
        stop = len(stem)
        while stop < len(source) and source[stop] in "，。；：,;:." + _renderer["CLOSING_MARKS"]:
            stop += 1
        if screen_line(source[:stop]) != line:
            return False
        source = source[stop:].lstrip()
    return not source


def _editable(n, row, start, end, lines, error):
    if not isinstance(row, dict) or not all(isinstance(row.get(k), str) and row[k].strip()
                                           for k in ("zh", "en")):
        raise ValueError(f"editable #{n} 缺少双语文本")
    if "start" in row or "end" in row:
        if any(abs(round(float(row[k]) * 1000) - ms) > 1
               for k, ms in (("start", start), ("end", end))):
            error("subtitle.editable_time", f"editable #{n} 时间与 SRT 不符")
    if not any(_matches(row["zh"], lines[:i]) and _matches(row["en"], lines[i:])
               for i in range(1, len(lines))):
        error("subtitle.editable_text", f"editable #{n} 文本与 SRT 不符")


def _anchor(width, height, alignment, left, right, vertical):
    x = (left, (width + left - right) / 2, width - right)[(alignment - 1) % 3]
    y = height - vertical if alignment <= 3 else height / 2 if alignment <= 6 else vertical
    return alignment, x, y


def _layout(n, event, style, width, height, lines, error, warn):
    left, right, vertical = [int(event[k]) or int(style[k]) for k in MARGINS]
    size = float(style["Fontsize"])
    if (not math.isfinite(size) or size <= 0 or int(style["Alignment"]) not in range(1, 10)
            or min(left, right, vertical) < 0 or left + right >= width or vertical >= height):
        error("subtitle.layout", f"ASS #{n} 字号、对齐或边距无效")
        return
    tags = "".join(OVERRIDE.findall(event["Text"]))
    alignment = int((re.findall(r"\\an(\d+)", tags) or [style["Alignment"]])[-1])
    if alignment not in range(1, 10):
        error("subtitle.alignment", f"ASS #{n} 对齐方式无效")
    elif alignment > 3 or vertical > height / 2:
        warn("subtitle.alignment", f"ASS #{n} 字幕偏离画面下方，请核对是否确需避让原画文字")
    colour = style["PrimaryColour"].upper().removeprefix("&H").rstrip("&")
    if (not colour.endswith("FFFFFF") or colour.startswith("FF") and len(colour) == 8
            or re.search(r"\\(?:1?c|alpha|1a)&H", tags, re.I)):
        warn("subtitle.colour", f"ASS #{n} 复查白字、透明度与背景对比")
    position = _anchor(width, height, alignment, left, right, vertical)
    for x, y in re.findall(r"\\pos\(\s*([-\d.]+)\s*,\s*([-\d.]+)\s*\)", tags):
        position = alignment, float(x), float(y)
        if not (0 <= position[1] <= width and 0 <= position[2] <= height):
            error("subtitle.position", f"ASS #{n} 定位超出画布")
    sizes = [size] + [float(s) for s in re.findall(r"\\fs(\d+(?:\.\d+)?)", tags)]
    scale = float((re.findall(r"\\fscx(\d+(?:\.\d+)?)", tags) or [style["ScaleX"]])[-1]) / 100
    if min(sizes) <= 0 or not math.isfinite(scale) or scale <= 0:
        error("subtitle.layout", f"ASS #{n} 字号或缩放无效")
        return
    if min(sizes) * 720 / height < 22 or scale < .8:
        warn("subtitle.size", f"ASS #{n} 字号偏小或压缩较多，复查手机预览")
    if sizes[-1] >= size or (style.get("BorderStyle") == "1" and float(style["Outline"]) <= 0):
        warn("subtitle.style", f"ASS #{n} 复查中英字号层级和描边")
    if len(lines) > 3 or vertical + sum(sizes) > height or vertical < height * .025:
        warn("subtitle.occlusion", f"ASS #{n} 复查边缘、行数与遮挡")
    english = DUAL_ENGLISH.search(event["Text"]) if event["Style"] == "Dual" else None
    if english:
        chinese_lines = _plain(event["Text"][:english.start()])
        english_lines = _plain(event["Text"][english.end():])
        available = _renderer["available_width"](width, left, right)
        advance = _renderer["english_advance"]
        if any(advance(line) * sizes[-1] * scale > available for line in english_lines):
            warn("subtitle.width", f"ASS #{n} 英文估算行宽超出可用区域，实看折行或截字")
        minimum = min(sizes[-1], _renderer["ENGLISH_MIN_SIZE"] * height / 720)
        if len(english_lines) > 2:
            error("subtitle.english_lines", f"ASS #{n} 英文超过两行，请按原声停顿同步拆分中英对白")
        elif len(english_lines) == 2 and advance(" ".join(english_lines)) * minimum * scale <= available:
            warn("subtitle.english_wrap", f"ASS #{n} 英文两行可用可读字号放入一行，请复核手动断行")
        lines = chinese_lines
    for line in lines:
        em = sum(1 if unicodedata.east_asian_width(c) in "WF" else .5 for c in line)
        if em * (size if english or HAN.search(line) else sizes[-1]) * scale > width - left - right:
            warn("subtitle.width", f"ASS #{n} 估算行宽超出可用区域，实看折行或截字")
            break
    return position


def _render_layout(text, error, warn, scale=1):
    if type(scale) is not int or scale not in (1, 10):
        raise ValueError("烧录稿时间倍率必须是 1 或 10")
    width, height, styles, events = _ass(text)
    dialogues = [(n, e) for n, e in enumerate(events, 1) if e["Layer"] == "0" and e["Style"] == "Dual"]
    if not dialogues:
        return
    if "Dual" not in styles:
        error("subtitle.style", "烧录稿 ASS 引用未定义样式 Dual")
        return
    style = styles["Dual"]
    alignment = int(style["Alignment"])
    default_margins = [int(style[k]) for k in MARGINS]
    default = _anchor(width, height, alignment, *default_margins)
    stamp = _renderer["stamp"]
    runs = []
    for n, event in dialogues:
        start, end = (_ass_time(event[k]) // scale for k in ("Start", "End"))
        margins = [int(event[k]) or int(style[k]) for k in MARGINS]
        position = default
        if margins != default_margins or re.search(r"\\(?:pos\(|an\d)", "".join(OVERRIDE.findall(event["Text"]))):
            label = f"{n}（烧录稿 {stamp(start)}–{stamp(end)}）"
            position = _layout(label, event, style, width, height, _plain(event["Text"]), error, warn)
            if position is None:
                continue
        if runs and runs[-1][1:] == (start, position):
            start = runs.pop()[0]
        runs.append((start, end, position))

    for i, (start, end, position) in enumerate(runs):
        if position == default or not 0 < end - start < 120:
            continue
        if (i and runs[i - 1][1] == start) or (i + 1 < len(runs) and runs[i + 1][0] == end):
            warn("subtitle.position_flash", f"烧录稿 {stamp(start, scale == 1)}–{stamp(end, scale == 1)} "
                 "短时跳位，请逐帧复核避让起止和相邻画面")


def check(config: dict, error, warn):
    """Report blocking errors and review hints via callbacks accepting (code, message)."""
    def read(key):
        return Path(config[key]).read_text(encoding="utf-8-sig")

    try:
        cues = list(parse_srt(read("srt")))
        width, height, styles, events = _ass(read("ass"))
        rows = None
        if config.get("editable"):
            data = json.loads(read("editable"))
            rows = data["rows"] if isinstance(data, dict) else data
            if not isinstance(rows, list):
                raise ValueError("editable 应为数组或含 rows 的对象")
            if isinstance(data, dict) and "source_sha256" in data:
                expected = 1
                for n, row in enumerate(rows, 1):
                    first, last = row["first"], row["last"]
                    if type(first) is not int or type(last) is not int or first != expected or last < first:
                        raise ValueError(f"editable #{n} 原文编号不连续")
                    expected = last + 1
        if len(events) != len(cues) or (rows is not None and len(rows) != len(cues)):
            error("subtitle.count", f"SRT {len(cues)}，ASS {len(events)}，"
                  f"editable {len(rows) if rows is not None else '未提供'}")
        duration = config.get("duration")
        limit = round(duration * 1000) if duration is not None else None
        previous = ass_previous = 0
        for n, (start, end, lines) in enumerate(cues, 1):
            if start < previous or end <= start or (limit is not None and end > limit + 5):
                error("subtitle.timeline", f"SRT #{n} 时序、重叠或片长越界")
            previous = end
            _validate(n, "SRT", lines, error, warn)
            if end > start:
                cps = len(HAN.findall("".join(lines))) * 1000 / (end - start)
                if cps > 9:
                    warn("subtitle.density", f"SRT #{n} 中文 {cps:.1f} 字/秒，请复听实读")
                if end - start < 750 or end - start > 8000:
                    warn("subtitle.hold", f"SRT #{n} 停留 {(end-start)/1000:.2f} 秒，复核短句或停顿")
            if rows is not None and n <= len(rows):
                _editable(n, rows[n - 1], start, end, lines, error)
            if n > len(events):
                continue
            event = events[n - 1]
            a, b = _ass_time(event["Start"]), _ass_time(event["End"])
            if a < ass_previous or b <= a or max(abs(a - start), abs(b - end)) > 5:
                error("subtitle.ass_time", f"ASS #{n} 时序错误或与 SRT 偏差超过 5 毫秒")
            ass_previous = b
            displayed = _plain(event["Text"])
            if displayed != lines:
                _validate(n, "ASS", displayed, error, warn)
                if _joined(displayed) != _joined(lines):
                    error("subtitle.text", f"ASS #{n} 与 SRT 文本不符")
            if event["Style"] not in styles:
                error("subtitle.style", f"ASS #{n} 引用未定义样式")
                continue
            _layout(n, event, styles[event["Style"]], width, height, displayed, error, warn)
        if config.get("render_ass"):
            _render_layout(read("render_ass"), error, warn, config.get("render_time_scale", 1))
    except (OSError, ValueError, KeyError, TypeError, OverflowError) as exc:
        error("subtitle.invalid", f"字幕读取或格式错误：{exc}")
