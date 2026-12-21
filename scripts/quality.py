"""Local release checks. Never post, edit a ledger or call a remote service."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
from urllib.parse import urlsplit

if __package__:
    from . import qa_media, qa_publish, qa_subtitles
else:
    import qa_media, qa_publish, qa_subtitles

STAGES = ("subtitles", "media", "metadata", "preflight", "submit", "published", "readback", "news")
ROOT = Path(__file__).resolve().parents[1]


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def load_config(path, stage):
    path = Path(path).resolve()
    cfg = read(path)
    if not isinstance(cfg, dict):
        raise ValueError("清单应为 JSON 对象")
    settings = ROOT / "work/qa-settings.json"
    expected_account = None
    if (stage in ("preflight", "submit", "published", "readback", "metadata")
            and cfg.get("kind") in ("interview", "documentary") and settings.is_file()
            and path.is_relative_to(ROOT / "work")):
        profile = read(settings)
        uid = profile.get("expected_uid")
        if uid is not None and str(cfg.get("expected_uid")) != str(uid):
            raise ValueError("预期 UID 与本机访谈授权配置不一致")
        expected_account = profile.get("expected_account")
    base = path.parent

    def absolute(value):
        if not isinstance(value, str) or not value.strip():
            raise ValueError("文件路径为空或格式错误")
        return str((base / value).resolve())

    for k in ("original", "video", "srt", "ass", "render_ass", "editable", "full_backup"):
        if k in cfg:
            cfg[k] = absolute(cfg[k])
    for k in ("reviews", "covers"):
        if k in cfg:
            cfg[k] = {role: absolute(file) for role, file in cfg[k].items()}
    if "video" in cfg:
        for ext in ("ass", "srt"):
            cfg.setdefault(ext, str(Path(cfg["video"]).with_suffix("." + ext)))
    for key, stages in {"metadata": ("metadata", "preflight", "submit", "published", "readback"),
                        "public": ("published", "readback"), "form": ("submit",), "ledger": ("news",)}.items():
        if stage not in stages:
            cfg.pop(key, None)
        elif isinstance(cfg.get(key), str):
            cfg[key] = read(absolute(cfg[key]))
    if expected_account is not None:
        meta = cfg.get("metadata")
        if not isinstance(meta, dict) or meta.get("account") != expected_account:
            raise ValueError("投稿昵称与本机授权配置不一致")
    return cfg


def _link(url):
    p = urlsplit(url)
    return p.scheme in ("http", "https") and p.hostname and not p.username


def production(cfg, error, warn):
    if cfg.get("kind") not in ("interview", "documentary", "news"):
        error("kind", "请选择 interview、documentary 或 news")
    if not cfg.get("editable"):
        error("editable", "缺少可编辑双语稿")
    paths = set()
    for role in ("domain", "language", "editor"):
        path = Path(cfg.get("reviews", {}).get(role, ""))
        if not path.is_file() or not path.read_text(encoding="utf-8-sig").strip() or path in paths:
            error("reviews", f"{role} 缺少独立、非空的审校记录")
        paths.add(path)
    if not isinstance(cfg.get("context"), str) or not cfg["context"].strip():
        error("context", "缺少逐期调查结论或本地记录位置")
    if cfg.get("rights") not in ("unmarked", "permitted"):
        error("rights", "未填写使用条件，或存在明确限制、付费墙或待提交证明")
    if cfg.get("rights") == "permitted" and not cfg.get("rights_basis"):
        error("rights", "已获许可须记录依据，原页未标明用 unmarked")
    if not _link(cfg.get("source", "")):
        error("source", "缺少有效的取材来源")
    if cfg.get("mode") == "audio" and cfg.get("kind") == "news":
        return
    if cfg.get("mode") == "audio":
        error("source.audio", "访谈和纪录片应有视频原画")
        return
    heights = cfg.get("available_heights")
    if not isinstance(heights, list) or not heights or not all(type(h) is int and h > 0 for h in heights):
        error("source.quality", "缺少实测可取得的原片档位 available_heights")
    else:
        src, _, _ = qa_media._probe(cfg["original"])
        if src.get("height") != max(heights):
            error("source.quality", "原片与最高可得真实档位不一致")
        if max(heights) < 2160 and not cfg.get("quality_notes"):
            error("source.quality", "请记录 4K/8K、其他实际档位以及不可用原因")
    if cfg.get("mode") in ("cut", "transcode"):
        warn("source.manual", "有剪辑、补源或转码，请按镜头和原声复核接缝与同步")


def news(cfg, error):
    data = cfg["news"]
    for key in ("program_id", "title", "station", "language", "air_date", "region", "event", "caption"):
        if not isinstance(data.get(key), str) or not data[key].strip():
            error("news.field", f"缺少新闻字段 {key}")
            return
    datetime.strptime(data["air_date"], "%Y-%m-%d")
    a, b = data["start"], data["end"]
    if not (0 <= a < b and abs(b - a - cfg["duration"]) <= 1):
        error("news.boundary", "原播起止秒与成片时长不符")
    for value in (data["title"], data["station"], data["air_date"], cfg["source"]):
        if value not in data["caption"]:
            error("news.caption", "群说明需含标题、电台、首播日期与原播链接")
    if cfg.get("mode") == "audio" and not data.get("card_checked"):
        error("news.card", "请实看新闻卡并核对来源、日期与纯音频标识")
    ledger = cfg["ledger"]
    if not isinstance(ledger, list):
        raise ValueError("新闻回执索引应为数组")
    for row in ledger:
        if not row.get("message_id"):
            continue
        same = (row["program_id"], row["start"], row["end"]) == (data["program_id"], a, b)
        if same or (row["event"] == data["event"] and not data.get("update_reason")):
            error("news.duplicate", "同段已有交付回执，或同事件缺少实质更新理由")
            break


def publication(cfg, stage, error, warn):
    meta = cfg["metadata"]
    qa_publish.check(cfg, error, warn)
    if stage == "metadata":
        return
    if stage == "readback":
        if not cfg.get("cid") or not cfg.get("public"):
            error("readback", "仅改文案需保留旧 CID 和实际公开页回读")
        return
    if not cfg.get("covers"):
        error("covers", "投稿缺少两版封面")
    if cfg.get("kind") == "interview" and not cfg.get("record_id"):
        error("record", "请先登记访谈")
    if meta.get("cut"):
        backup = Path(cfg.get("full_backup", ""))
        if cfg.get("mode") != "cut" or not backup.is_file() or not backup.stat().st_size or backup.samefile(cfg["video"]):
            error("cut.backup", "审核删减稿需标记 cut 模式并保留另一份本地完整版")
    if stage == "submit":
        form = cfg["form"]
        for k in ("uid", "account", "title", "description", "source", "region", "tags", "copyright"):
            if (str(form.get(k)) != str(meta.get(k)) if k == "uid" else form.get(k) != meta.get(k)):
                error("form." + k, f"投稿页面回读 {k} 与定稿不一致")
        if form.get("covers_checked") is not True:
            error("form.covers", "请核对两个实际上传预览")
        if cfg.get("bv") != form.get("bv"):
            error("form.bv", "原稿编辑页与登记稿号不同")
    if stage == "published":
        if not cfg.get("public"):
            error("public", "缺少公开页回读")
        if cfg.get("playback_checked") is not True:
            error("playback", "尚未验证公开播放")


def run(stage, cfg, deep=False):
    """Run checks even when an earlier independent check failed."""
    result = {"stage": stage, "time": datetime.now(timezone.utc).isoformat(), "errors": [], "warnings": []}

    def error(code, message):
        result["errors"].append({"code": code, "message": message})

    def warn(code, message):
        result["warnings"].append({"code": code, "message": message})

    def attempt(part, fn, *args):
        try:
            return fn(*args)
        except (OSError, KeyError, ValueError, TypeError, AttributeError, IndexError, OverflowError,
                subprocess.SubprocessError) as exc:
            error(part + ".input", f"缺少输入或数据无效 {exc}")

    if stage not in STAGES:
        raise ValueError(f"未知阶段 {stage}")
    cfg = dict(cfg, deep=deep)
    if stage not in ("metadata", "subtitles", "readback"):
        if cfg.get("original") and cfg.get("video") and Path(cfg["original"]).resolve() == Path(cfg["video"]).resolve():
            error("media.same", "原片和成片不能指向同一文件")
        cfg["duration"] = attempt("media", qa_media.check, cfg, error, warn)
        result["duration"] = cfg["duration"]
    if stage not in ("metadata", "readback"):
        attempt("subtitle", qa_subtitles.check, cfg, error, warn)
    if stage in ("preflight", "submit", "published", "news"):
        attempt("production", production, cfg, error, warn)
    if stage in ("preflight", "submit", "published", "metadata", "readback"):
        attempt("publication", publication, cfg, stage, error, warn)
    if stage == "news":
        if cfg.get("kind") != "news":
            error("news.kind", "新闻须使用独立记录")
        attempt("news", news, cfg, error)
    result["ok"] = not result["errors"]
    return result


def show(result):
    for key in ("errors", "warnings"):
        counts = Counter()
        for item in result[key]:
            code = item["code"]
            counts[code] += 1
            if counts[code] <= 3:
                print(f"{key} [{code}] {item['message']}", file=sys.stderr)
        for code, count in counts.items():
            if count > 3:
                print(f"{key} [{code}] 共 {count} 条，完整列表见 JSON 报告", file=sys.stderr)


def require(stage, cfg):
    result = run(stage, cfg)
    show(result)
    if not result["ok"]:
        raise ValueError(f"{stage} 检查未通过，修正后重试")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("stage", choices=STAGES)
    p.add_argument("manifest", type=Path)
    p.add_argument("--deep", action="store_true", help="全片解码和黑场检测")
    p.add_argument("--report", type=Path, help="保存完整 JSON 报告到 work 或 outputs")
    args = p.parse_args()
    try:
        cfg = load_config(args.manifest, args.stage)
        result = run(args.stage, cfg, args.deep)
        if args.report:
            dest = args.report.resolve()
            if not any(folder in dest.parents for folder in (ROOT / "work", ROOT / "outputs")) or dest.suffix != ".json":
                raise ValueError("报告应存到 work/ 或 outputs/ 下的独立 JSON 文件")
            if dest == args.manifest.resolve() or (dest.exists() and not {"errors", "warnings", "stage"} <= read(dest).keys()):
                raise ValueError("拒绝覆盖输入或非检查报告")
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        show(result)
        print(f"{args.stage} errors={len(result['errors'])} warnings={len(result['warnings'])}")
        return 0 if result["ok"] else 1
    except (OSError, ValueError, AttributeError, TypeError) as exc:
        print(f"检查输入错误 {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    sys.exit(main())
