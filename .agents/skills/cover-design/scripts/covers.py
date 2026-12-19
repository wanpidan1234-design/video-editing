"""从已选无字原帧制作双比例封面。不会识别或擦除片内文字。"""

import argparse
import math
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory


SIZES = {"16x9": (1280, 720), "4x3": (1200, 900)}


def render(folder, name, *args):
    cmd = ["ffmpeg", "-nostdin", "-loglevel", "error", "-n", "-abort_on", "empty_output",
           *args, "-frames:v", "1", "-update", "1"]
    if name.endswith(".jpg"):
        cmd += ["-q:v", "2", "-pix_fmt", "yuvj444p"]
    subprocess.run([*cmd, name], cwd=folder, check=True)


def extract(folder, source, second, name, filters):
    try:
        # Some single-image demuxers return EOF on an explicit seek to zero.
        seek = ["-ss", f"{second:.6f}"] if second else []
        render(folder, name, *seek, "-i", source,
               "-map", "0:V:0", "-vf", filters)
    except subprocess.CalledProcessError:
        raise SystemExit(f"{second:g} 秒取帧失败，请检查视频和时间范围。") from None


def candidates(folder, source, times):
    # Preserve the full frame for comparison, including any baked-in captions.
    for i, second in enumerate(times):
        extract(folder, source, second, f"{i:02d}.png",
                "scale=320:180:force_original_aspect_ratio=decrease:reset_sar=1,"
                "pad=320:180:(ow-iw)/2:(oh-ih)/2")
    columns = min(4, len(times))
    rows = math.ceil(len(times) / columns)
    render(folder, "candidates.jpg", "-i", "%02d.png", "-vf",
           f"tile={columns}x{rows}:nb_frames={len(times)}:padding=4:margin=4")


def preview(folder):
    # One row per background. Both sizes use the exported JPEGs.
    inputs, filters = [], []
    for i, ratio in enumerate(SIZES):
        inputs.extend(["-i", f"cover-{ratio}.jpg"])
        filters.append(f"[{i}:v]split=2[s{i}][l{i}]")
        for size, width in (("s", 160), ("l", 240)):
            tag = f"{size}{i}"
            filters.append(f"[{tag}]scale={width}:-1,format=rgb24,split=2[a{tag}][b{tag}]")
            for row, color in (("a", "white"), ("b", "0x191919")):
                filters.append(f"[{row}{tag}]pad=iw+20:200:10:(oh-ih)/2:{color}[p{row}{tag}]")
    for row in "ab":
        filters.append(f"[p{row}s0][p{row}l0][p{row}s1][p{row}l1]hstack=4[{row}]")
    filters.append("[a][b]vstack")
    render(folder, "preview.jpg", *inputs, "-filter_complex", ";".join(filters))


def covers(folder, source, second, centers, zoom):
    extract(folder, source, second, "source-frame.png", "scale=round(iw*sar):ih,setsar=1")
    for ratio, (w, h) in SIZES.items():
        x, y = centers[ratio]
        render(folder, f"cover-{ratio}.jpg", "-i", "source-frame.png", "-vf",
               f"crop='min(iw,ih*{w}/{h})/{zoom}':'min(ih,iw*{h}/{w})/{zoom}':"
               f"iw*{x}-ow/2:ih*{y}-oh/2,scale={w}:{h}:flags=lanczos,setsar=1")
    preview(folder)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="本地原片或静态原图（用 --at 0）")
    parser.add_argument("out", type=Path, help="输出目录，同名文件不会覆盖")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--at", type=float, help="定稿原帧秒数")
    mode.add_argument("--candidates", type=float, nargs="+", help="按输入顺序预览多个秒数")
    parser.add_argument("--zoom", type=float, help="定稿放大倍数，默认 1，最小 1")
    for flag in ("center", "center-4x3", "center-16x9"):
        parser.add_argument("--" + flag, nargs=2, type=float, metavar=("X", "Y"),
                            help="主体在原画中的位置，左上 0 0，右下 1 1，默认居中")
    args = parser.parse_args()
    source = args.source.resolve()
    if not source.is_file():
        parser.error(f"找不到原片 {source}")
    times = args.candidates or [args.at]
    if not all(math.isfinite(t) and t >= 0 for t in times):
        parser.error("秒数必须是有限非负数")
    if args.zoom is not None and (args.candidates or not math.isfinite(args.zoom) or args.zoom < 1):
        parser.error("--zoom 仅适用于 --at，须为不小于 1 的有限数")
    centers = {}
    for key in ("center", "center_4x3", "center_16x9"):
        point = getattr(args, key)
        if point and (args.candidates or not all(0 <= v <= 1 for v in point)):
            parser.error("中心坐标仅适用于 --at，取值须在 0 到 1 之间")
    for ratio in SIZES:
        centers[ratio] = getattr(args, "center_" + ratio) or args.center or (0.5, 0.5)
    names = (["candidates.jpg"] if args.candidates else
             ["source-frame.png", "cover-16x9.jpg", "cover-4x3.jpg", "preview.jpg"])
    args.out.mkdir(parents=True, exist_ok=True)
    for name in names:
        if (args.out / name).exists() or (args.out / name).is_symlink():
            parser.error(f"{args.out / name} 已存在，请换目录")
    with TemporaryDirectory(dir=args.out) as folder:
        if args.candidates:
            candidates(folder, source, times)
        else:
            covers(folder, source, args.at, centers, args.zoom or 1)
        for name in names:
            with (Path(folder) / name).open("rb") as src, (args.out / name).open("xb") as dst:
                shutil.copyfileobj(src, dst)
            print(args.out / name)


if __name__ == "__main__":
    try:
        main()
    except (OSError, subprocess.CalledProcessError) as error:
        raise SystemExit(str(error)) from None
