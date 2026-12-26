"""Compare trusted public RSS snapshots and reported BVs without updating receipts."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from ipaddress import ip_address, ip_network
import json
from pathlib import Path
import re
import socket
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
import xml.etree.ElementTree as ET


WORK = Path(__file__).resolve().parents[1] / "work"
VIEW = "https://api.bilibili.com/x/web-interface/view?bvid="
FIELDS = ("cid", "title", "desc")
LIMIT = 16 * 1024 * 1024
PROXY_DNS = ip_network("198.18.0.0/15")


class Invalid(ValueError):
    """Safe diagnostic without response bodies, account fields or URLs."""


def validate_url(url):
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username is not None:
        raise Invalid("仅支持公开 HTTPS 地址")
    addresses = socket.getaddrinfo(parts.hostname, parts.port or 443, type=socket.SOCK_STREAM)
    if not addresses:
        raise Invalid("非公网地址")
    for record in addresses:
        address = ip_address(record[4][0])
        # Some local proxies return synthetic addresses for public DNS names.
        synthetic = address in PROXY_DNS and re.search(r"\.[a-z][a-z0-9-]*\.?$", parts.hostname)
        if not address.is_global and not synthetic:
            raise Invalid("非公网地址")


class PublicRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        validate_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(url):
    if not url.startswith(VIEW):
        validate_url(url)
    request = Request(url, headers={"User-Agent": "Mozilla/5.0"})
    if url.startswith(VIEW):
        request.add_header("Referer", "https://www.bilibili.com/")
    with build_opener(PublicRedirect).open(request, timeout=20) as response:
        data = response.read(LIMIT + 1)
        if response.status != 200 or not data or len(data) > LIMIT:
            raise Invalid("响应不完整或过大")
        return data


def feed(url):
    items = ET.fromstring(fetch(url)).findall("./channel/item")
    rows = [[item.findtext(key) for key in ("title", "pubDate", "link")] for item in items]
    if not rows or any(not (row[0] or "").strip() for row in rows):
        raise Invalid("RSS 缺少条目或标题")
    return rows


def public(bv, uid, prior):
    if not re.fullmatch(r"BV[a-zA-Z0-9]{10}", bv):
        raise Invalid("稿号格式错误")
    result = json.loads(fetch(VIEW + bv))
    code = result["code"]
    if type(code) is not int or code != 0:
        raise Invalid(f"API {code}" if type(code) is int else "API 状态缺失")
    data = result["data"]
    if data["bvid"] != bv or str(data["owner"]["mid"]) != uid:
        raise Invalid("稿号或作者不符")
    state = data["state"]
    if type(state) is not int or state != 0:
        raise Invalid(f"state {state}" if type(state) is int else "公开状态缺失")
    if (type(data["cid"]) is not int or data["cid"] <= 0 or not isinstance(data["desc"], str)
            or not isinstance(data["title"], str) or not data["title"].strip()):
        raise Invalid("公开版本字段异常")
    if not isinstance(prior, dict) or any(prior.get(k) is None for k in FIELDS):
        raise Invalid("播报记录缺少版本字段")
    changed = [k for k in FIELDS if str(prior[k]).strip() != str(data[k]).strip()]
    return dict(state=state, author_ok=True, changed=changed, **{k: data[k] for k in FIELDS})


def difference(rows, other):
    remaining = Counter(map(tuple, other))
    delta = []
    for row in rows:
        key = tuple(row)
        if remaining[key]:
            remaining[key] -= 1
        else:
            delta.append(row)
    return delta


def feed_changes(rows, previous):
    if previous and len(rows) > len(previous) and previous[0] in rows:
        start = rows.index(previous[0])
        end = start + len(previous)
        if end < len(rows) and rows[start:end] == previous:
            delta = {"tail": rows[end:]}
            if start:
                delta["added"] = rows[:start]
            return delta
    return {"added": difference(rows, previous), "removed": difference(previous, rows)}


def local(path):
    resolved = Path(path).resolve()
    root = WORK.resolve()
    if not resolved.is_relative_to(root) or ":" in resolved.relative_to(root).as_posix():
        raise Invalid("路径必须位于 work 下")
    return resolved


def unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise Invalid("JSON 含重复键")
    return data


def load(path):
    data = json.loads(local(path).read_text(encoding="utf-8-sig"), object_pairs_hook=unique)
    if not isinstance(data, dict):
        raise Invalid("需要 JSON 字典")
    return data


def reason(exc):
    if isinstance(exc, HTTPError):
        return f"HTTP {exc.code}"
    return str(exc) if isinstance(exc, Invalid) else type(exc).__name__


def save_snapshot(output, files):
    with TemporaryDirectory(dir=output.parent) as temp:
        staged = Path(temp) / "snapshot"
        staged.mkdir()
        for name, data in files.items():
            with (staged / f"{name}.json").open("x", encoding="utf-8") as stream:
                json.dump(data, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
        staged.rename(output)


def scan(previous, output):
    old = load(previous)
    if not old or any(not isinstance(rows, list) or any(
            not isinstance(row, list) or len(row) != 3
            or any(v is not None and not isinstance(v, str) for v in row)
            for row in rows) for rows in old.values()):
        raise Invalid("快照须含 RSS 地址及三列条目数组，可用 [] 初始化")
    output = local(output)
    if output.exists():
        raise Invalid("输出目录已存在，请核对上次结果或使用新目录")
    output.parent.mkdir(parents=True, exist_ok=True)
    feeds = old.copy()
    records = {}
    changes = {"feeds": {}, "public": {}}
    errors = {"feeds": {}, "public": {}}
    try:
        uid = str(load(WORK / "qa-settings.json")["expected_uid"])
        reported = load(WORK / "telegram-video-reports.json")["reported"]
        if not re.fullmatch("[1-9][0-9]*", uid) or not isinstance(reported, dict):
            raise Invalid("账号配置或播报记录异常")
    except (OSError, ValueError, KeyError) as exc:
        errors["public"]["config"] = reason(exc)
        reported = {}

    with ThreadPoolExecutor(max_workers=6) as pool:
        jobs = {url: pool.submit(feed, url) for url in old}
        videos = {bv: pool.submit(public, bv, uid, prior) for bv, prior in reported.items()}
        for index, (url, job) in enumerate(jobs.items(), 1):
            try:
                rows = job.result()
            except Exception as exc:
                errors["feeds"][url] = reason(exc)
                print(f"RSS #{index} 未核 {reason(exc)}")
                continue
            feeds[url] = rows
            if rows != old[url]:
                delta = feed_changes(rows, old[url])
                changes["feeds"][url] = delta
                added, removed = len(delta.get("added", [])), len(delta.get("removed", []))
                if added or removed:
                    print(f"RSS #{index} +{added} -{removed}")
                if "tail" in delta:
                    print(f"RSS #{index} 尾部首次见 {len(delta['tail'])} 条，核对日期")
                elif not added and not removed:
                    print(f"RSS #{index} 顺序变化")
        for index, (bv, job) in enumerate(videos.items(), 1):
            try:
                records[bv] = job.result()
            except Exception as exc:
                errors["public"][bv] = reason(exc)
                label = bv if re.fullmatch(r"BV[a-zA-Z0-9]{10}", bv) else f"#{index}"
                print(f"{label} 未核 {reason(exc)}")
                continue
            if fields := records[bv]["changed"]:
                changes["public"][bv] = fields
                print(bv, ",".join(fields))
    if "config" in errors["public"]:
        print("公开稿件未核", errors["public"]["config"])
    save_snapshot(output, dict(feeds=feeds, public=records, changes=changes, errors=errors))
    print(f"RSS 已核 {len(old)-len(errors['feeds'])} 变动 {len(changes['feeds'])} "
          f"公开稿件已核 {len(records)} 变动 {len(changes['public'])} "
          f"未核 {sum(map(len, errors.values()))}")
    return int(any(errors.values()))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("previous", help="work 下的 RSS 快照 JSON")
    parser.add_argument("output", help="work 下尚不存在的目录")
    args = parser.parse_args(argv)
    try:
        return scan(args.previous, args.output)
    except (ValueError, OSError) as exc:
        parser.error(reason(exc))


if __name__ == "__main__":
    raise SystemExit(main())
