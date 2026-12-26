"""按页读取双语 SRT。复审同一时间轴时只列改动、指定术语和相邻两条。"""

import argparse
import json
from pathlib import Path

if __package__:
    from .qa_subtitles import parse_srt
else:
    from qa_subtitles import parse_srt


def read_bilingual(path):
    cues = list(parse_srt(path.read_text(encoding="utf-8-sig")))
    previous = 0
    for number, (start, end, lines) in enumerate(cues, 1):
        if start < previous or end <= start or len(lines) < 2 or not all(lines):
            raise ValueError(f"{path.name} #{number} 时间轴或双语行无效")
        previous = end
    return cues


def review(current, baseline, terms, page, size):
    if page < 1 or size < 1:
        raise ValueError("页码和每页条数须为正数")
    result = {"mode": "full", "total": len(current)}
    targets = list(range(1, len(current) + 1))
    changed = {}
    if baseline is not None:
        if len(current) != len(baseline) or any(a[:2] != b[:2] for a, b in zip(current, baseline)):
            result["reason"] = "条数或时间轴变化，按新稿逐页全审"
        else:
            result["mode"] = "changes"
            targets = []
            for i, (_, _, lines) in enumerate(current, 1):
                old = baseline[i - 1][2]
                if old != lines:
                    changed[i] = old
                    targets.append(i)
                elif terms:
                    variants = (" ".join(lines).casefold(), "".join(lines).casefold())
                    if any(term in text for term in terms for text in variants):
                        targets.append(i)

    pages = max(1, (len(targets) + size - 1) // size)
    if page > pages:
        raise ValueError(f"只有 {pages} 页")
    focus = targets[(page - 1) * size:page * size]
    visible = set()
    for i in focus:
        visible.update(range(max(1, i - 2), min(len(current), i + 2) + 1))
    result.update(page=page, pages=pages, matched=len(targets), focus=focus,
                  previous={i: changed[i] for i in focus if i in changed},
                  lines={i: [start, end, *lines] for i, (start, end, lines) in enumerate(current, 1)
                         if i in visible})
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("current", type=Path)
    parser.add_argument("--against", type=Path, help="已全审的同剪辑旧版双语 SRT")
    parser.add_argument("--term", action="append", default=[], help="复审时补查同类词，允许重复传入")
    parser.add_argument("--page", type=int, default=1)
    parser.add_argument("--size", type=int, default=40)
    args = parser.parse_args()
    terms = [word.strip().casefold() for word in args.term]
    if terms and (not args.against or not all(terms)):
        parser.error("--term 需要非空术语和 --against")
    try:
        if args.against and args.against.samefile(args.current):
            raise ValueError("请使用独立保存的旧版")
        current = read_bilingual(args.current)
        baseline = read_bilingual(args.against) if args.against else None
        result = review(current, baseline, terms, args.page, args.size)
        print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
