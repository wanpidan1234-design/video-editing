"""Find stationary bright text candidates for manual review of a clean video."""

import argparse
from bisect import bisect_left, bisect_right
from collections import deque
import json
from pathlib import Path
import runpy
import subprocess

import cv2
import numpy as np


FPS, WIDTH, HEIGHT = 6, 1280, 720
NOTICE = (
    "非 OCR，只筛选稳定的高亮字形。静止画面、台标、纹理可能误报，"
    "暗字、短句和移动文字可能漏报。候选框可能缺字，请按 screenshot 秒数看原片整帧，逐镜核对内容及起止。"
    "同一候选可能含多屏相近文字，务必连看整段，核对数字和否定词。"
    "srt_overlap 只表示区间内有 SRT 字幕，不能证明已翻译。未提供 SRT 时为 null。"
)


def frames(path):
    # Use the display aspect ratio, including non-square pixels. Padding is analysis-only.
    filters = (f"fps={FPS}:start_time=0,"
               f"scale='min({WIDTH},{HEIGHT}*dar)':'min({HEIGHT},{WIDTH}/dar)',"
               f"setsar=1,format=gray,pad={WIDTH}:{HEIGHT}:(ow-iw)/2:(oh-ih)/2:black")
    command = ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-threads", "4",
               "-i", str(path.resolve()), "-map", "0:V:0", "-vf", filters, "-f", "rawvideo", "-"]
    with subprocess.Popen(command, stdout=subprocess.PIPE) as proc:
        while data := proc.stdout.read(WIDTH * HEIGHT):
            if len(data) != WIDTH * HEIGHT:
                raise ValueError("FFmpeg 输出帧不完整")
            yield np.frombuffer(data, np.uint8).reshape(HEIGHT, WIDTH)
        if proc.wait():
            raise ValueError("FFmpeg 解码失败")


def line_boxes(mask):
    """Vote for a common baseline among small, bright connected components."""
    boxes = cv2.connectedComponentsWithStats(mask, connectivity=8)[2][1:]
    _, y, w, h, area = boxes.T
    keep = (w >= 2) & (w <= 62) & (h >= 6) & (h <= 50) & (area >= 14)
    boxes = boxes[keep]
    if len(boxes) < 4:
        return
    bottoms = (y + h)[keep]
    votes = np.convolve(np.bincount(bottoms, minlength=HEIGHT + 1), np.ones(5), "same")
    while votes.max() >= 4:
        peak = votes.argmax()
        votes[max(0, peak - 10):peak + 12] = 0
        row = boxes[np.abs(bottoms - peak) <= 3]
        x1, y1 = row[:, :2].min(axis=0)
        x2, y2 = (row[:, :2] + row[:, 2:4]).max(axis=0)
        if 38 < x2 - x1 < len(row) * 54 and (len(row) > 8 or np.median(row[:, 3]) >= 9):
            yield [int(x1), int(y1), int(x2), int(y2)], len(row)


def scan(images, times=None):
    recent = deque(maxlen=3)
    previous, candidates = [], []
    count = 0
    for count, gray in enumerate(images, 1):
        detail = cv2.subtract(gray, cv2.blur(gray, (13, 13)))
        recent.append(cv2.bitwise_and(cv2.inRange(gray, 184, 255), cv2.inRange(detail, 38, 255)))
        if len(recent) < 3:
            continue
        stable = recent[0] & recent[1] & recent[2]
        current = []
        for box, score in line_boxes(stable):
            # A change of caption can leave overlapping fragments at the old baseline.
            x1, y1, x2, y2 = box
            peak = max(cv2.countNonZero(m[y1:y2, x1:x2]) for m in recent)
            if cv2.countNonZero(stable[y1:y2, x1:x2]) < 0.55 * peak:
                continue
            match = next((item for item in previous
                          if abs(item["bbox"][3] - box[3]) <= 8
                          and max(item["bbox"][0], box[0]) < min(item["bbox"][2], box[2])), None)
            if match is None:
                match = {"start": round((count - 3) / FPS, 3)}
                candidates.append(match)
            else:
                previous.remove(match)
            match["end"] = round(count / FPS, 3)
            if score > match.get("_score", 0):
                match.update(_score=score, bbox=box, screenshot=round((count - 1.5) / FPS, 3))
            current.append(match)
        previous = current
    if count == 0:
        raise ValueError("未解码出视频帧")
    for item in candidates:
        del item["_score"]
        item["srt_overlap"] = None
        if times is not None:
            starts, ends = times
            start, end = round(item["start"] * 1000), round(item["end"] * 1000)
            item["srt_overlap"] = bisect_left(starts, end) > bisect_right(ends, start)
    return candidates


def cue_times(srt):
    reader = Path(__file__).resolve().parents[2] / "translate-video/scripts/subtitles.py"
    if not reader.is_file():
        raise ValueError("--srt 需要相邻的 translate-video/scripts/subtitles.py")
    cues = runpy.run_path(str(reader))["read_cues"](srt)
    return [cue.start for cue in cues], sorted(cue.end for cue in cues)


def main():
    parser = argparse.ArgumentParser(description=__doc__, epilog=NOTICE)
    parser.add_argument("input_video", type=Path, metavar="INPUT_VIDEO")
    parser.add_argument("output_json", type=Path, metavar="OUTPUT_JSON")
    parser.add_argument("--srt", type=Path, help="可选的 UTF-8 SRT 文件")
    args = parser.parse_args()
    if args.output_json.exists():
        parser.error(f"输出已存在，请另选文件名 {args.output_json}")
    cv2.setNumThreads(1)
    try:
        candidates = scan(frames(args.input_video), cue_times(args.srt) if args.srt else None)
        report = {"notice": NOTICE, "fps": FPS, "time_unit": "seconds",
                  "canvas": [WIDTH, HEIGHT], "bbox_format": "x1,y1,x2,y2 (fit, center padded)",
                  "candidates": candidates}
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        with args.output_json.open("x", encoding="utf-8") as stream:
            json.dump(report, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
    except (OSError, ValueError, cv2.error) as exc:
        parser.error(str(exc))
    print(f"{len(candidates)} 个候选，已写入 {args.output_json}\n{NOTICE}")


if __name__ == "__main__":
    main()
