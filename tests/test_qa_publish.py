import unittest

from scripts.qa_publish import check


URL = "https://example.org/episode/42"
INTRO = "2000 年 2 月 29 日，主持人甲和工程师乙讨论如何验证计算结果。"
LINK = "官方原片：" + URL
CUT = "【删减说明】因平台审核，删去约 15 秒有关预测的讨论。"


def draft(**fields):
    meta = dict(title="工程师乙怎样验证计算结果？", description=INTRO + "\n" + LINK,
                date="2000-02-29", participants=["甲", "乙"], source=URL,
                account="示例", uid=123, tags=["示例"], region="知识", copyright=2)
    meta.update(fields)
    return dict(kind="interview", metadata=meta, expected_uid="123", duration=120.2)


def published(**fields):
    cfg = draft(**fields)
    meta = cfg["metadata"]
    cfg.update(bv="BV0000000000", cid=1)
    cfg["public"] = dict(owner=dict(mid=123, name="示例"), bvid=cfg["bv"], cid=1,
                         state=0, title=meta["title"], desc=meta["description"],
                         copyright=meta["copyright"], duration=121)
    return cfg


def problems(cfg):
    errors, warnings = [], []
    check(cfg, lambda code, msg: errors.append(code), lambda code, msg: warnings.append(code))
    return errors, warnings


class PublishTest(unittest.TestCase):
    def test_valid_formats(self):
        for cfg in [draft(), published(original=True, copyright=1),
                    published(extended=True, description=INTRO + "\n\n专题背景\n01:25 举例\n\n" + LINK),
                    published(cut=True, description="\n\n".join([INTRO, CUT, LINK]))]:
            self.assertEqual(problems(cfg), ([], []))

    def test_dates_people_and_news(self):
        cfg = draft(date_basis="premiere", historical=True, participants=["乙", "丙"])
        self.assertCountEqual(problems(cfg)[0], ["metadata.premiere", "metadata.year", "metadata.participants"])
        cfg = draft(description="2000-02-29 首播，记者甲报道最新进展。\n官方原播：" + URL, participants=["甲"])
        cfg["kind"] = "news"
        self.assertEqual(problems(cfg), ([], []))
        for day in ["2001-02-29", "2000-02-02", None]:
            self.assertIn("metadata.date", problems(draft(date=day))[0])

    def test_copy(self):
        for extra in ["补源画质", "待填写", "原片许可", "备用回放", "以下是简介", "字幕：示例",
                      "谢谢观看", "封面照片来源", URL, "https://example.org/other", "\n"]:
            with self.subTest(extra=extra):
                self.assertTrue(problems(draft(extended=True, description=f"{INTRO}\n{extra}\n{LINK}"))[0])
        for source in ["https://[", "javascript:alert(1)", URL + "?v=2", "", None]:
            self.assertIn("metadata.source", problems(draft(source=source))[0])

    def test_cut(self):
        cfg = draft(title="完整访谈", description=INTRO + "\n" + CUT + "\n" + LINK)
        self.assertCountEqual(problems(cfg)[0], ["metadata.cut_format", "metadata.cut_title"])
        self.assertIn("metadata.cut_format", problems(draft(cut=True))[0])
        cfg = draft(description="\n\n".join([INTRO, "【删减说明】涉及传闻。", LINK]))
        errors, warnings = problems(cfg)
        self.assertCountEqual(errors, ["metadata.cut_reason", "metadata.cut_time"])
        self.assertIn("metadata.cut_claim", warnings)

    def test_templates_and_chapters(self):
        for text in ["本片保留英语原声及中英双语字幕。", "正片从提问开始，到回答结束。",
                     "中英字幕及封面改编：示例", "视频 03:10 发生断流。", "原片许可：示例"]:
            with self.subTest(text=text):
                cfg = draft(extended=True, description="\n".join([INTRO, text, LINK]))
                self.assertIn("metadata.copy", problems(cfg)[0])
        cfg = draft(description=INTRO + "他们也讨论模型许可协议和网络断流的影响。\n" + LINK)
        cfg["mode"] = "cut"
        self.assertEqual(problems(cfg), ([], []))
        cfg = draft(description=INTRO + "\n\n01:00 章节一\n00:59 章节二\n03:04 章节三\n" + LINK)
        self.assertEqual(problems(cfg)[0], ["metadata.lines"])
        cfg["metadata"]["extended"] = True
        self.assertEqual(problems(cfg), ([], ["metadata.chapter_order", "metadata.chapter_range"]))
        self.assertIn("metadata.lines", problems(draft(description=INTRO + "\n\n" + LINK))[0])

    def test_bad_metadata(self):
        for fields in [dict(uid="124"), dict(tags=[]), dict(tags=["AI", "ai"]),
                       dict(copyright=1), dict(copyright=True, original=True), dict(region=""),
                       dict(participants=[{}]), dict(participants=None), dict(title="修订版")]:
            with self.subTest(fields=fields):
                self.assertTrue(problems(draft(**fields))[0])
        cfg = draft()
        del cfg["expected_uid"]
        self.assertIn("metadata.uid", problems(cfg)[0])

    def test_readback(self):
        cfg = published()
        cfg["public"]["desc"] = cfg["public"]["desc"].replace("\n", "\r\n")
        self.assertEqual(problems(cfg), ([], []))
        del cfg["bv"]
        self.assertIn("public.bv", problems(cfg)[0])
        cfg = published()
        del cfg["cid"]
        for invalid in [None, False, -1, 0, "1", 1.5]:
            cfg["public"]["cid"] = invalid
            self.assertIn("public.cid", problems(cfg)[0])
        for key, value in [("bvid", "BV0000000001"), ("cid", 2), ("state", False),
                           ("owner", dict(mid=123, name="示例二")), ("owner", None), ("state", -1),
                           ("duration", float("nan")), ("duration", 117), ("copyright", 1),
                           ("title", "其他稿"), ("desc", INTRO + "\n\n" + LINK)]:
            with self.subTest(key=key, value=value):
                cfg = published()
                cfg["public"][key] = value
                self.assertTrue(problems(cfg)[0])
