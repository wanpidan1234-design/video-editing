"""Offline checks for Bilibili metadata and saved public-page data."""

import math
import re
from datetime import date
from urllib.parse import urlsplit


def _text(value):
    return value.replace("\r\n", "\n").replace("\r", "\n") if isinstance(value, str) else ""


def _strings(value):
    return isinstance(value, list) and value and all(
        isinstance(item, str) and item.strip() and "\n" not in _text(item) for item in value
    )


def _url(value):
    try:
        url = urlsplit(value)
        return (url.scheme in ("http", "https") and url.hostname and url.username is None
                and url.port != 0 and not re.search(r'[\s<>"\\]', value) and value.count("://") == 1
                and (url.path.strip("/") or url.query))
    except ValueError:
        return False


def _date(meta, title, body, news, error):
    try:
        day = date.fromisoformat(_text(meta.get("date")))
        if day.isoformat() != meta["date"]:
            raise ValueError
    except ValueError:
        error("metadata.date", "请用 YYYY-MM-DD 填写已核实的日期")
        return
    compact = re.sub(r"\s*([年月日./-])\s*", r"\1", body)
    month_day = rf"(?:年0?{day.month}月0?{day.day}日|(?P<sep>[-./])0?{day.month}(?P=sep)0?{day.day}(?!\d))"
    stamp = rf"(?<!\d){day.year}" + month_day
    if not re.search(stamp, compact):
        error("metadata.date", "正文缺少已核实的完整日期")
    if (news or meta.get("date_basis") == "premiere") and not re.search("首发|首播|首次播出|首次发布", body):
        error("metadata.premiere", "请明确标注首发或首播日期")
    if meta.get("historical") and not re.search(rf"(?<!\d){day.year}(?!\d)", title):
        error("metadata.year", "历史补档标题须标明原访谈年份")


def _cut(title, description, error, warn):
    if re.search("完整|全程|未删减|无删减|无剪辑|全本", title):
        error("metadata.cut_title", "删减稿标题仍有完整性承诺")
    match = re.search(r"\n\n【删减说明】([^\n]*(?:\n[^\n]+)*)\n\n[^\n]+$", description)
    if not match or description.count("【删减说明】") != 1:
        error("metadata.cut_format", "原片链接前须单列【删减说明】，前后各隔一空行")
        return
    note = match[1]
    if "审核" not in note or not re.search("删|剪|移除|去掉|省去", note):
        error("metadata.cut_reason", "删减说明须明确因平台审核删减正片")
    if not re.search(r"\d+[:：][0-5]\d(?!\d)|[零一二三四五六七八九十百两半\d]+\s*(?:秒|分钟|分半|小时)", note):
        error("metadata.cut_time", "删减说明缺少实际位置或时长")
    if not re.search("涉及|有关|关于|讨论|话题|谈及|提及|提到", note):
        warn("metadata.cut_topic", "请确认删减说明交代了所涉话题")
    if re.search("传闻|传言|爆料", note) and not re.search("未经证实|未获证实|尚未证实|未核实", note):
        warn("metadata.cut_claim", "检查传闻是否保留了未经证实的限定")


def _chapters(body, duration, warn):
    # Only check likely chapter entries. Prose can refer to the original cut or a clock.
    previous = -1
    for stamp in re.findall(r"^(?:本版[：: ]*)?(\d{1,4}:\d\d(?::\d\d)?)(?=\s|$)", body, re.M):
        parts = [int(n) for n in stamp.split(":")]
        seconds = sum(n * 60**i for i, n in enumerate(reversed(parts)))
        if max(parts[1:]) >= 60 or seconds <= previous:
            warn("metadata.chapter_order", f"检查章节时间 {stamp} 的格式和先后顺序")
        if type(duration) in (int, float) and seconds >= duration:
            warn("metadata.chapter_range", f"章节时间 {stamp} 超出本版时长，请对照原片和本版")
        previous = seconds


def _copy(config, meta, error, warn):
    title = _text(meta.get("title"))
    description = _text(meta.get("description"))
    source = _text(meta.get("source"))
    body, _, last = description.rpartition("\n")
    news = config.get("kind") == "news"
    cut = meta.get("cut") is True or "【删减说明】" in body
    if not title.strip() or "\n" in title or re.search("删节版|删减版|修订版|重投版|重传版", title):
        error("metadata.title", "标题须为单行且无制作版本标签")
    if not body.strip() or description != description.strip() or re.search(r"\n[ \t]*\n[ \t]*\n", description):
        error("metadata.layout", "请检查正文、首尾空白与连续空行")
    if not news and not cut and meta.get("extended") is not True and "\n" in body:
        error("metadata.lines", "新访谈应为正文和原片直链两行，增补多段简介时设置 extended=true")
    if not _url(source) or not re.fullmatch(r"(?:(?:官方)?(?:原片|原播|原报道)(?:链接)?[：:]\s*)?"
                                            + re.escape(source), last):
        error("metadata.source", "简介末行须单列与来源字段一致的原片直链")
    if re.search(r"https?://|www\.", body, re.I):
        error("metadata.links", "正文含重复来源或附带链接")
    if title.strip() and title.strip() in body.splitlines():
        error("metadata.repeat", "正文重复了投稿标题")
    if re.search(r"待填写|待补充|占位符|\{\{.*?}}|\[(?:已核实|该场|填写|原片链接)|\b(?:TODO|TBD)\b", title + "\n" + body, re.I):
        error("metadata.placeholder", "标题或简介仍有模板占位符")
    for pattern, reason in (
        (r"(?:^|[。！？])\s*(?:原片许可|转载许可|许可协议|版权声明|录像|录影)(?:来源)?(?:[：:]|$)|本[场期]录像", "许可或录像介绍"),
        (r"补源|备用回放|封面(?:照片|素材|图片|图源|来源|改编)", "补源或封面来源"),
        (r"\d+[:：]\d+\s*(?:处|发生|出现|直播|原片|视频|短暂)*断流|断流.{0,12}\d+[:：]\d+", "断流时间码"),
        (r"^(?:中英双语|中英|双语|中文)?(?:字幕|翻译|制作|封面)(?:及封面改编)?[：:]|本频道.{0,12}(?:翻译|字幕|制作|改编)", "频道署名"),
        (r"本片保留.*?原声.*?字幕|正片从.*?开始[，, ]*到.*?结束", "原声字幕或正片起止模板"),
        (r"^(?:大家好|各位好|感谢观看|谢谢观看|欢迎收看|以下是|已为你|已为您)|(?:感谢|谢谢)(?:大家)?观看", "问候、致谢或助手答复"),
    ):
        if re.search(pattern, body, re.M):
            error("metadata.copy", f"正文含{reason}，请删除")
    introduction = body.partition("【删减说明】")[0]
    _date(meta, title, introduction, news, error)
    _chapters(introduction, config.get("duration"), warn)
    people = meta.get("participants")
    if not _strings(people) and not (news and people == []):
        error("metadata.participants", "请列出主持人、嘉宾或报道者的姓名")
    elif any(person.strip().casefold() not in introduction.casefold() for person in people):
        error("metadata.participants", "正文未提及名单中的全部人物")
    if cut:
        _cut(title, description, error, warn)


def _public(config, meta, public, error):
    if not isinstance(public, dict):
        error("public", "公开页记录须为对象")
        return
    owner = public.get("owner")
    if (not isinstance(owner, dict) or str(owner.get("mid")) != str(config.get("expected_uid"))
            or owner.get("name") != meta.get("account")):
        error("public.owner", "公开页 UP 主 UID 或昵称不符")
    bv = _text(public.get("bvid"))
    if not re.fullmatch(r"BV[A-Za-z0-9]{10}", bv) or config.get("bv") != bv:
        error("public.bv", "公开页稿号缺失、格式错误或不符")
    cid = public.get("cid")
    if type(cid) is not int or cid <= 0 or str(config.get("cid", cid)) != str(cid):
        error("public.cid", "公开页 CID 缺失、不是正整数或视频版本不符")
    if type(public.get("state")) is not int or public["state"] != 0:
        error("public.state", "公开页未确认稿件公开")
    if type(public.get("copyright")) is not int or public["copyright"] != meta.get("copyright"):
        error("public.copyright", "公开页创作声明与定稿不符")
    if public.get("title") != meta.get("title"):
        error("public.title", "公开标题与定稿不一致")
    if _text(public.get("desc")) != _text(meta.get("description")):
        error("public.desc", "公开简介正文、段落或链接与定稿不一致")
    local, online = config.get("duration"), public.get("duration")
    if not all(type(x) in (int, float) and 0 < x < math.inf for x in (local, online)) or abs(local - online) > 1:
        error("public.duration", "时长缺失、无效或与成片相差超过 1 秒")


def check(config: dict, error, warn):
    """Report discrepancies without accessing Bilibili or submitting a post."""
    meta = config.get("metadata")
    if not isinstance(meta, dict):
        error("metadata", "缺少投稿信息对象")
        return
    uid = str(config.get("expected_uid"))
    if not re.fullmatch("[1-9][0-9]*", uid) or uid != str(meta.get("uid")):
        error("metadata.uid", "授权 UID 缺失或与投稿账号不符")
    if not _strings([meta.get("account"), meta.get("region")]):
        error("metadata.account", "请填写投稿昵称和分区名称")
    expected = 1 if meta.get("original") is True else 2
    if type(meta.get("copyright")) is not int or meta["copyright"] != expected:
        error("metadata.copyright", "创作声明与原创或翻译转载类型不符")
    tags = meta.get("tags")
    if not _strings(tags) or len({tag.strip().casefold() for tag in tags}) != len(tags):
        error("metadata.tags", "生效标签列表缺失、为空或重复")
    for flag in ("historical", "cut", "original", "extended"):
        if flag in meta and not isinstance(meta[flag], bool):
            error(f"metadata.{flag}", f"{flag} 须为布尔值")
    _copy(config, meta, error, warn)
    if "public" in config:
        _public(config, meta, config["public"], error)
