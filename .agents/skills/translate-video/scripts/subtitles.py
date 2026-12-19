"""Prepare an editable bilingual transcript and render it against the chosen video."""

import argparse
from dataclasses import dataclass
from fractions import Fraction
import hashlib
import html
import json
from pathlib import Path
import re
import runpy
import subprocess
import sys
import tempfile


@dataclass(frozen=True)
class Cue:
    start: int
    end: int
    text: str


STAMP = r"(?:\d{2,}:)?[0-5]\d:[0-5]\d[.,]\d{3}"
TIMING = re.compile(rf"({STAMP})\s+-->\s+({STAMP})(?:[ \t].*)?")
TAGS = re.compile(r"</?(?:i|b|u|font|c|v|lang|ruby|rt)(?:[.\s][^>]*)?>|<" + STAMP + ">", re.I)


def milliseconds(stamp):
    clock, ms = re.split(r"[.,]", stamp)
    total = 0
    for part in clock.split(":"):
        total = total * 60 + int(part)
    return total * 1000 + int(ms)


def read_cues(path):
    cues = []
    data = path.read_text(encoding="utf-8-sig").strip()
    for block in re.split(r"\n[ \t]*\n", data):
        lines = block.splitlines()
        head = lines[0].split()
        if head and head[0] in {"WEBVTT", "NOTE", "REGION", "STYLE"}:
            continue
        idx = 0 if "-->" in lines[0] else 1
        match = TIMING.fullmatch(lines[idx].strip()) if idx < len(lines) else None
        if not match:
            raise ValueError(f"Invalid cue near: {lines[0][:100]}")
        text = html.unescape(TAGS.sub("", " ".join(lines[idx + 1:]))).strip()
        start, end = map(milliseconds, match.groups())
        if not text or end <= start or (cues and start < cues[-1].start):
            raise ValueError(f"Empty or unordered cue {len(cues) + 1}")
        cues.append(Cue(start, end, text))
    if not cues:
        raise ValueError("No timed cues in the source captions")
    return cues


def fingerprint(cues):
    values = [[c.start, c.end, c.text] for c in cues]
    return hashlib.sha256(json.dumps(values, ensure_ascii=False).encode("utf-8")).hexdigest()


def prepare(args):
    cues = read_cues(args.captions)
    data = {"source_sha256": fingerprint(cues), "rows": [
        {"first": i, "last": i, "en": c.text, "zh": ""} for i, c in enumerate(cues, 1)
    ]}
    args.translation.parent.mkdir(parents=True, exist_ok=True)
    with args.translation.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    print(f"Prepared {len(cues)} cues: {args.translation}")


def probe(path):
    command = ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)]
    return json.loads(subprocess.check_output(command, encoding="utf-8"))


def media_info(path):
    data = probe(path)
    videos = [s for s in data["streams"] if s["codec_type"] == "video" and
              not s.get("disposition", {}).get("attached_pic")]
    if not videos:
        raise ValueError("No ordinary video stream")
    video = videos[0]
    duration = video.get("duration") or data["format"].get("duration")
    if duration in (None, "N/A"):
        duration = data["format"].get("duration")
    if duration in (None, "N/A"):
        raise ValueError("Cannot determine media duration")
    ratio = video.get("display_aspect_ratio", "")
    aspect = Fraction(ratio.replace(":", "/")) if re.fullmatch(r"[1-9]\d*:[1-9]\d*", ratio) else Fraction(video["width"], video["height"])
    rotation = next((s["rotation"] for s in video.get("side_data_list", []) if "rotation" in s), 0)
    if int(rotation) % 180 == 90:
        aspect = 1 / aspect
    audio = [s for s in data["streams"] if s["codec_type"] == "audio"]
    return video["index"], audio, round(float(duration) * 1000), round(720 * aspect)


def translated_events(cues, path, duration):
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    return validate_events(cues, data, duration)


def validate_events(cues, data, duration):
    if data.get("source_sha256") != fingerprint(cues):
        raise ValueError("Translation belongs to different source captions")
    next_id = 1
    events = []
    for row in data["rows"]:
        first, last = row["first"], row["last"]
        if type(first) is not int or type(last) is not int or first != next_id or not first <= last <= len(cues):
            raise ValueError(f"Expected source cue {next_id}; got range {first}..{last}")
        zh, en = row["zh"], row["en"]
        if not all(isinstance(s, str) and s.strip() for s in (zh, en)):
            raise ValueError(f"Missing translation at cue {first}")
        start = cues[first - 1].start
        end = max(c.end for c in cues[first - 1:last])
        limit = min(cues[last].start, duration) if last < len(cues) else duration
        if end > limit + 5 or min(end, limit) <= start:
            raise ValueError(f"Timeline overlap or media duration mismatch at cue {last}")
        zh = "\n".join(" ".join(line.split()) for line in zh.strip().splitlines() if line.strip())
        en = "\n".join(" ".join(line.split()) for line in en.strip().splitlines() if line.strip())
        events.append((start, min(end, limit), zh, en))
        next_id = last + 1
    if next_id != len(cues) + 1:
        raise ValueError(f"Incomplete source coverage from cue {next_id}")
    return events


def stamp(ms, ass=False):
    if ass:
        ms = ((ms + 5) // 10) * 10
    h, rem = divmod(ms, 3600000)
    m, rem = divmod(rem, 60000)
    s, frac = divmod(rem, 1000)
    if ass:
        return f"{h}:{m:02}:{s:02}.{frac // 10:02}"
    return f"{h:02}:{m:02}:{s:02},{frac:03}"


def literal(text):
    # Prevent subtitle text from becoming an ASS line break or style override.
    return text.replace("\\", "\\\u200b").replace("{", r"\{").replace("}", r"\}")


CLOSING_MARKS = '”’」』》〉】）)]}"\''
# These periods belong to the word itself, including at a subtitle boundary.
LEXICAL_PERIOD = re.compile(
    r"(?<![A-Za-z])(?:(?:[A-Za-z]\.){2,}|(?:Mr|Mrs|Ms|Dr|Prof|Sr|Jr|St|Inc|Ltd|Co|Corp|vs|etc)\.)$"
)


def screen_line(line):
    """Remove ordinary terminal stops from one display line, retaining the transcript."""
    text = line.rstrip()
    suffix = ""
    while text:
        last = text[-1]
        if last in CLOSING_MARKS:
            suffix = last + suffix
        elif last not in "，。；：,;:.":
            break
        elif last == "." and (text.endswith("...") or LEXICAL_PERIOD.search(text)):
            break
        text = text[:-1].rstrip()
    return text + suffix


def write_subtitles(folder, events, width, args, *, margins=None):
    rgb = args.color.removeprefix("#")
    if not re.fullmatch(r"[0-9A-Fa-f]{6}", rgb):
        raise ValueError("Use a six-digit RGB color such as #FFFFFF")
    color = f"&H00{rgb[4:]}{rgb[2:4]}{rgb[:2]}".upper()
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: 720
WrapStyle: 0
ScaledBorderAndShadow: yes
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Dual,Microsoft YaHei,{args.zh_size},{color},{color},&H30000000,&H55000000,-1,0,0,0,100,100,0,0,1,2,1,2,30,30,{args.margin},1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    with (folder / "bilingual.srt").open("w", encoding="utf-8-sig") as srt, (folder / "bilingual.ass").open("w", encoding="utf-8-sig") as ass:
        ass.write(header)
        for i, (start, end, zh, en) in enumerate(events, 1):
            if stamp(start, True) == stamp(end, True):
                raise ValueError(f"Cue {i} is too short for ASS precision; merge or retime it")
            zh, en = ("\n".join(map(screen_line, value.splitlines())) for value in (zh, en))
            if not zh.strip() or not en.strip():
                raise ValueError(f"Cue {i} contains no dialogue after display punctuation cleanup")
            srt.write(f"{i}\n{stamp(start)} --> {stamp(end)}\n{zh}\n{en}\n\n")
            zh_ass = r"\N".join(map(literal, zh.splitlines()))
            en_ass = r"\N".join(map(literal, en.splitlines()))
            text = rf"{zh_ass}\N{{\fnSegoe UI\fs{args.en_size}\b0}}{en_ass}"
            margin = margins[i - 1] if margins is not None else 0
            if type(margin) is not int or not 0 <= margin < 720:
                raise ValueError(f"Invalid margin_v at cue {i}, expected 0..719")
            ass.write(f"Dialogue: 0,{stamp(start, True)},{stamp(end, True)},Dual,,0,0,{margin},,{text}\n")


def build(args):
    # Import only for a build. The standalone text helpers also serve the checker.
    sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "scripts"))
    import quality

    if args.output.exists():
        raise ValueError(f"Choose a new output directory: {args.output}")
    if min(args.zh_size, args.en_size) < 1 or not 0 <= args.margin < 720:
        raise ValueError("Font sizes must be positive and margin must be in [0,720)")
    source = args.video.resolve(strict=True)
    video_index, audio, duration, width = media_info(source)
    data = json.loads(args.translation.read_text(encoding="utf-8-sig"))
    events = validate_events(read_cues(args.captions), data, duration)
    margins = [row.get("margin_v", 0) for row in data["rows"]]
    for start, end, value in getattr(args, "lift", []):
        if not (0 <= start < end and end <= duration / 1000 + .005 and
                value.is_integer() and 0 < value < 720):
            raise ValueError("--lift requires start/end seconds within the video and a margin of 1..719")
        for i, (begin, finish, _, _) in enumerate(events):
            if begin < end * 1000 and finish > start * 1000:
                margins[i] = int(value)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.output.parent) as tmp:
        folder = Path(tmp) / "result"
        folder.mkdir()
        write_subtitles(folder, events, width, args, margins=margins)
        config = dict(srt=folder / "bilingual.srt", ass=folder / "bilingual.ass",
                      editable=args.translation, duration=duration / 1000)
        quality.require("subtitles", config)
        burn = "bilingual.ass"
        if getattr(args, "screen_text", None):
            plan = json.loads(args.screen_text.read_text(encoding="utf-8-sig"))
            tool = Path(__file__).resolve().parents[2] / "translation-editor/scripts/screen_ass.py"
            compose = runpy.run_path(str(tool))["build"]
            rendered, count = compose(config["ass"].read_text(encoding="utf-8-sig"), plan, duration)
            burn = "render.ass"
            (folder / burn).write_text(rendered, encoding="utf-8-sig")
            print(f"Added {len(plan)} screen translations, retaining {count} on-screen English cues")
        if not args.subs_only:
            if not 0 <= args.audio_index < len(audio):
                raise ValueError("Requested audio stream is unavailable")
            cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-i", str(source),
                   "-map", f"0:{video_index}", "-map", f"0:a:{args.audio_index}", "-vf",
                   f"ass={burn},pad=ceil(iw/2)*2:ceil(ih/2)*2", "-c:v", "libx264",
                   "-pix_fmt", "yuv420p", "-preset", "veryfast", "-crf", "17"]
            cmd += ["-c:a", "aac", "-b:a", "192k"] if args.aac else ["-c:a", "copy"]
            subprocess.run(cmd + ["-movflags", "+faststart", "bilingual.mp4"], cwd=folder, check=True)
            config.update(original=source, video=folder / "bilingual.mp4",
                          mode="transcode" if args.aac else "full", audio_index=args.audio_index)
            if getattr(args, "deep", False):
                result = quality.run("media", config, deep=True)
                quality.show(result)
                if not result["ok"]:
                    raise ValueError("Deep media check failed")
                (folder / "media-qa.json").write_text(
                    json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            else:
                quality.require("media", config)
        folder.rename(args.output)
    print(f"Exported {len(events)} bilingual cues: {args.output}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    edit = commands.add_parser("prepare", help="Create a JSON translation draft from VTT/SRT")
    render = commands.add_parser("build", help="Export a reviewed translation into a new directory")
    for command in [edit, render]:
        command.add_argument("captions", type=Path)
        command.add_argument("translation", type=Path)
    render.add_argument("video", type=Path)
    render.add_argument("output", type=Path)
    mode = render.add_mutually_exclusive_group()
    mode.add_argument("--subs-only", action="store_true")
    mode.add_argument("--deep", action="store_true", help="Decode the entire export and save media-qa.json")
    render.add_argument("--lift", nargs=3, type=float, action="append", default=[],
                        metavar=("START", "END", "MARGIN"),
                        help="Set bottom margin for cues overlapping this interval in seconds. Repeatable.")
    render.add_argument("--color", default="#FFFFFF", help="Shared RGB text color")
    render.add_argument("--screen-text", type=Path, help="Reviewed translation-editor JSON for a separate render.ass")
    render.add_argument("--margin", type=int, default=36, help="Bottom margin on a 720-unit canvas")
    render.add_argument("--zh-size", type=int, default=35)
    render.add_argument("--en-size", type=int, default=26)
    render.add_argument("--audio-index", type=int, default=0)
    render.add_argument("--aac", action="store_true", help="Encode AAC instead of copying input audio")
    args = parser.parse_args()
    try:
        (prepare if args.command == "prepare" else build)(args)
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Error: {error}\n")


if __name__ == "__main__":
    main()
