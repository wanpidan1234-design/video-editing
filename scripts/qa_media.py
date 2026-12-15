"""Compare a local export to its source using ffprobe and FFmpeg."""

from __future__ import annotations

import json
import math
import re
import subprocess
from fractions import Fraction
from pathlib import Path


def _run(*args, timeout=120):
    result = subprocess.run(args, capture_output=True, timeout=timeout)
    if result.returncode:
        raise ValueError(result.stderr.decode("utf-8", "replace").strip()[-500:] or "解码失败")
    return result.stdout


def _probe(path, audio_index=0, *, single=False):
    if not path or not Path(path).is_file():
        raise ValueError(f"找不到媒体文件 {path}")
    data = json.loads(_run("ffprobe", "-v", "error", "-show_streams", "-show_format",
                           "-of", "json", path))
    streams = data["streams"]
    video = next((s for s in streams if s["codec_type"] == "video"
                  and not s.get("disposition", {}).get("attached_pic")), {})
    tracks = [s for s in streams if s["codec_type"] == "audio"]
    if single and len(tracks) > 1:
        raise ValueError("成片应只保留所选的原声音轨")
    if type(audio_index) is not int or audio_index < 0:
        raise ValueError("audio_index 须为从 0 开始的音轨序号")
    audio = tracks[audio_index] if audio_index < len(tracks) else {}
    return video, audio, float(data["format"].get("duration", 0))


def _ffmpeg(path, *args, seek=(), timeout=120):
    return _run("ffmpeg", "-nostdin", "-v", "error", "-xerror", *seek,
                "-i", path, *args, "-", timeout=timeout)


def _audio_hash(path, index):
    return _ffmpeg(path, "-map", f"0:a:{index}", "-c:a", "copy", "-abort_on", "empty_output",
                   "-f", "hash", "-hash", "sha256", timeout=1800)


def _fps(video):
    for field in ("avg_frame_rate", "r_frame_rate"):
        value = video.get(field)
        if value and value != "0/0" and Fraction(value) > 0:
            return float(Fraction(value))
    raise ValueError("无法读取帧率")


def _geometry(video):
    rotation = next((d["rotation"] for d in video.get("side_data_list", []) if "rotation" in d), 0)
    return video["width"], video["height"], video.get("sample_aspect_ratio", "1:1"), rotation % 360


def _covers(covers, error):
    for key, aspect in (("home", (4, 3)), ("space", (16, 9))):
        try:
            path = covers.get(key) if isinstance(covers, dict) else None
            video, _, _ = _probe(path)
            if not video or video.get("nb_frames", "1") != "1":
                raise ValueError("需提供静态图片")
            _ffmpeg(path, "-map", "0:V:0", "-frames:v", "1", "-abort_on", "empty_output",
                    "-f", "null")
            w, h = video["width"], video["height"]
            a, b = aspect
            if abs(w - h * a / b) > 1:
                error("cover_ratio", f"{key} 封面为 {w}×{h}，要求 {a}:{b}")
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            error("cover_decode", f"{key} 封面无法读取或解码，{exc}")


def _samples(srt, duration):
    """Use cue midpoints across the timeline and one gap if available."""
    cues = []
    if srt:
        stamp = r"(\d+):(\d+):(\d+)[,.](\d{3})"
        for match in re.findall(stamp + r"\s*-->\s*" + stamp, Path(srt).read_text(encoding="utf-8-sig")):
            h, m, s, ms, h2, m2, s2, ms2 = map(int, match)
            start = h * 3600 + m * 60 + s + ms / 1000
            end = h2 * 3600 + m2 * 60 + s2 + ms2 / 1000
            if 0 <= start < end <= duration + .1:
                cues.append((start, end))
    if not cues:
        return [(duration * f, False) for f in (.05, .5, .95)]
    points = [(sum(cues[i]) / 2, True) for i in sorted({0, len(cues) // 2, len(cues) - 1})]
    for (_, end), (start, _) in zip(cues, cues[1:]):
        if start - end >= .5:
            points.append(((end + start) / 2, False))
            break
    return points


def _frame(path, seconds):
    pixels = _ffmpeg(path, "-map", "0:V:0", "-vf", "scale=320:180,format=gray",
                     "-frames:v", "1", "-f", "rawvideo", seek=("-ss", f"{seconds:.3f}"))
    if len(pixels) != 320 * 180:
        raise ValueError("未取到完整画面")
    return pixels


def _flat_edges(pixels):
    # Ignore isolated corner pixels. Inspect strips about 2% of each dimension.
    strips = [pixels[:1280], pixels[-1280:]]
    for offset in (0, 314):
        strips.append(b"".join(pixels[i:i+6] for i in range(offset, len(pixels), 320)))
    return {side for side, strip in zip("上下左右", strips) if max(strip) - min(strip) < 12}


def _compare_frames(config, duration, warn):
    for t, with_text in _samples(config.get("srt"), duration):
        try:
            source, final = (_frame(config[name], t) for name in ("original", "video"))
        except (ValueError, subprocess.TimeoutExpired) as exc:
            warn("sample_failed", f"{t:.2f}s 画面抽样失败，{exc}")
            continue
        edges = _flat_edges(final) - _flat_edges(source)
        if edges:
            warn("padding", f"{t:.2f}s 疑似新增{'、'.join(sorted(edges))}边留白或黑边")
        changed = sum(abs(x - y) > 40 for x, y in zip(source, final))
        if changed > len(source) * .18:
            warn("composition", f"{t:.2f}s 大面积画面变化，请复查缩放、位移和同步")
        elif with_text and changed < 24:
            warn("burn_in", f"{t:.2f}s 字幕时段与原画近乎相同，请复查漏烧")


def _deep(path, warn):
    data = _ffmpeg(path, "-map", "0:V:0", "-map", "0:a:0", "-vf",
                   "blackdetect=d=0:pix_th=0.05,metadata=mode=print:key=lavfi.black_start:file=-",
                   "-abort_on", "empty_output_stream", "-f", "null", timeout=None)
    starts = re.findall(rb"lavfi.black_start=([^\s]+)", data)
    if starts:
        times = "、".join(t.decode("ascii") for t in starts[:10])
        warn("black_frame", f"发现 {len(starts)} 段疑似黑场，起点（秒）{times}")


def check(config: dict, error, warn) -> float | None:
    """Report deterministic failures and heuristic warnings. Return export seconds."""
    if "covers" in config:
        _covers(config["covers"], error)
    duration = None
    try:
        path, original = config.get("video"), config.get("original")
        video, audio, length = _probe(path, single=True)
        if not video or not audio:
            raise ValueError("成片须包含视频和音轨")
        duration = float(video.get("duration", length))
        if not math.isfinite(duration) or duration <= 0:
            duration = None
            raise ValueError("无法读取成片时长")
        fps = _fps(video)
        tolerance = max(.1, 1 / fps)
        if abs(float(audio.get("duration", length)) - duration) > tolerance:
            error("av_duration", "成片音轨与画面时长不一致")
        if abs(float(audio.get("start_time", 0)) - float(video.get("start_time", 0))) > tolerance:
            error("av_start", "成片音轨与画面起点不一致")

        index = config.get("audio_index", 0)
        source, sound, total = _probe(original, index)
        mode = config.get("mode", "full")
        if mode not in ("full", "transcode", "cut", "audio"):
            raise ValueError(f"未知模式 {mode}")
        if not sound or (mode != "audio" and not source):
            raise ValueError("原片缺少所需视频或音轨")
        if sound.get("channels") != audio.get("channels"):
            warn("channels", "原音轨与成片声道数不同")
        if mode != "audio":
            if _geometry(video) != _geometry(source):
                error("geometry", f"分辨率、像素比例或旋转发生变化 {_geometry(source)} → {_geometry(video)}")
            if abs(fps - _fps(source)) > .01:
                error("fps", f"帧率发生变化 {_fps(source):.4f} → {fps:.4f}")

        if mode in ("full", "transcode"):
            expected = source.get("duration", total)
            if not video.get("nb_frames") or not source.get("nb_frames"):
                warn("frame_count_unknown", "容器未提供帧数，无法比较")
            elif video["nb_frames"] != source["nb_frames"]:
                error("frame_count", f"帧数发生变化 {source['nb_frames']} → {video['nb_frames']}")
            if mode == "full" and _audio_hash(path, 0) != _audio_hash(original, index):
                error("audio_hash", f"成片主音轨与原片音轨 {index} 的 SHA-256 不同")
            _compare_frames(config, duration, warn)
        else:
            expected = config.get("expected_duration", sound.get("duration", total) if mode == "audio" else None)
        if isinstance(expected, bool) or expected is None or not math.isfinite(float(expected)) or float(expected) <= 0:
            error("expected_duration", "缺少有效的预期时长 expected_duration（秒）")
        elif abs(float(expected) - duration) > tolerance:
            error("duration", f"成片时长 {duration:.3f}s，预期 {float(expected):.3f}s")
        if config.get("deep"):
            _deep(path, warn)
    except (OSError, ValueError, TypeError, subprocess.TimeoutExpired) as exc:
        error("media", str(exc))
    return duration
