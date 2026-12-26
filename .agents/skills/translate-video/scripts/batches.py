"""Prepare small translation tasks and assemble numbered replies for subtitles.py."""

import argparse
import json
from pathlib import Path
import re
import tempfile
import unicodedata

from subtitles import fingerprint, read_cues, stamp


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"重复键 {key}")
        result[key] = value
    return result


def write_new(path, data, *, compact=False):
    formatting = {"separators": (",", ":")} if compact else {"indent": 2}
    text = json.dumps(data, ensure_ascii=False, **formatting) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        stream.write(text)


def split(cues, folder, size, *, compact=False):
    if size <= 0:
        raise ValueError("每批条数须为正数")
    if folder.exists():
        raise ValueError(f"{folder} 已存在，请用 status 续做或选择新目录")
    folder.parent.mkdir(parents=True, exist_ok=True)
    digest = fingerprint(cues)
    with tempfile.TemporaryDirectory(dir=folder.parent) as temp:
        staging = Path(temp) / "tasks"
        write_new(staging / "manifest.json", {"source_sha256": digest, "size": size})
        for offset in range(0, len(cues), size):
            end = min(offset + size, len(cues))
            job = f"{offset // size + 1:04d}"
            write_new(staging / f"{job}.json", {
                "reply": f"{job}.reply.json",
                "instruction": "只翻译 lines（开始时间、时长毫秒、原文），按编号返回 JSON 对象，值为中文译文。英文纠错或非英语源时值为含 zh 和 en 的对象。保留数字、否定、语气与归属。前后文只供参考。",
                "before": [c.text for c in cues[max(0, offset - 2):offset]],
                "lines": {str(i + 1): [stamp(cues[i].start), cues[i].end - cues[i].start, cues[i].text]
                          for i in range(offset, end)},
                "after": [c.text for c in cues[end:end + 2]],
            }, compact=compact)
        staging.rename(folder)
    print(f"{len(cues)} 条，{(len(cues) + size - 1) // size} 批，首批 {folder / '0001.json'}")


def parse_reply(path, numbers, cues):
    reply = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_object)
    if not isinstance(reply, dict):
        raise ValueError("须返回编号到译文的 JSON 对象")
    expected = {str(i) for i in numbers}
    if reply.keys() != expected:
        raise ValueError(f"缺少 {sorted(expected - reply.keys())}，多余 {sorted(reply.keys() - expected)}")
    rows = []
    for i in numbers:
        value = reply[str(i)]
        if isinstance(value, str):
            value = {"zh": value}
        if not isinstance(value, dict) or value.keys() - {"zh", "en"}:
            raise ValueError(f"#{i} 请填写译文或 zh、en 对象")
        en = value.get("en", cues[i - 1].text)
        zh = value.get("zh")
        if not all(isinstance(s, str) and s.strip() for s in (zh, en)):
            raise ValueError(f"#{i} 缺少双语文本")
        rows.append({"first": i, "last": i, "en": en.strip(), "zh": zh.strip()})
    return rows


def numeric_expressions(text):
    normalized = unicodedata.normalize("NFKC", text).replace("−", "-")
    return sorted(re.findall(r"[+-]?\d+(?:[.,]\d+)*%?", normalized))


def collect(cues, folder, output=None, *, hints=False):
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8-sig"))
    digest = fingerprint(cues)
    if manifest["source_sha256"] != digest:
        raise ValueError("原字幕内容或时间轴已变化，请另建批次目录")
    size = manifest["size"]
    if type(size) is not int or size <= 0:
        raise ValueError("批次大小无效")
    rows, problems = [], []
    extra = {p.name for p in folder.glob("*.reply.json")}
    for batch, first in enumerate(range(1, len(cues) + 1, size), 1):
        path = folder / f"{batch:04d}.reply.json"
        extra.discard(path.name)
        numbers = range(first, min(first + size, len(cues) + 1))
        if not path.is_file():
            problems.append(f"{path.name} 待译 #{first}–{numbers.stop - 1}")
            continue
        try:
            rows.extend(parse_reply(path, numbers, cues))
        except ValueError as error:
            problems.append(f"{path.name} {error}")
    problems.extend(f"未知批次 {name}" for name in sorted(extra))
    print(f"校验通过 {len(rows)}/{len(cues)} 条，待处理 {len(problems)} 批")
    for problem in problems[:10]:
        print(problem)
    if hints:
        edits = [r["first"] for r in rows if r["en"] != cues[r["first"] - 1].text.strip()]
        differences = [r["first"] for r in rows if numeric_expressions(r["en"]) != numeric_expressions(r["zh"])]
        print(json.dumps({"english_edits": edits, "number_differences": differences}, separators=(",", ":")))
    if output is not None:
        if problems:
            raise ValueError("请修正上述批次再合并")
        write_new(output, {"source_sha256": digest, "rows": rows})
        print(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("split", "status", "join"):
        command = commands.add_parser(action)
        command.add_argument("captions", type=Path)
        command.add_argument("folder", type=Path)
        if action == "split":
            command.add_argument("--size", type=int, default=40)
            command.add_argument("--compact", action="store_true", help="紧凑输出任务 JSON，保留字段和上下文")
        if action == "status":
            command.add_argument("--hints", action="store_true", help="列出英文修订和中英数字写法有差异的原编号")
        if action == "join":
            command.add_argument("translation", type=Path)
    args = parser.parse_args()
    try:
        cues = read_cues(args.captions)
        if args.action == "split":
            split(cues, args.folder, args.size, compact=args.compact)
        else:
            collect(cues, args.folder, getattr(args, "translation", None), hints=getattr(args, "hints", False))
    except (OSError, TypeError, ValueError, KeyError) as error:
        parser.exit(1, f"Error: {error}\n")


if __name__ == "__main__":
    main()
