# 登记簿

`records/` 内每场一份 UTF-8 JSON，是本地视频历史、内容知识库和制作经验的共同数据源。实际记录与生成的三份 Markdown 文件均被 Git 忽略。本目录在公开仓库中仅保留这份说明。首次使用时先执行 `rebuild` 创建空登记簿，再按字段表在 `work/` 内填写新记录。

```sh
python scripts/interview_history.py add work/new-interview.json
python scripts/interview_history.py update work/edited-interview.json --expected 制作中
python scripts/interview_history.py update work/submitting.json --expected 制作中 --qa work/episode/qa.json
python scripts/interview_history.py update work/submitted.json --expected 提交中
python scripts/interview_history.py update work/published.json --expected 已送审 --qa work/episode/qa.json
python scripts/interview_history.py rebuild
```

新增或更新时传入完整记录，可复制一个相近的场次为起点。先按活动日期、人物、主办方去重；工具也会检查记录 ID、原片链接的常见 YouTube 变体及重复 BV。重跑或从中断中恢复，应先读现有状态。若另一个任务已改变该状态，更新会停止，便于先核对哪一方已完成工作。

| 字段 | 含义 |
|---|---|
| `id`、`date`、`kind`、`guest`、`event` | 稳定标识、活动日期、类型、嘉宾与场次；只有首发日期时在备注中说明 |
| `source`、`rights`、`quality` | 可追溯的原片地址、已知条款或“未标明”、真实画质及与补源有关的差异 |
| `status` | 候选、待授权、制作中、提交中、已送审、已发布、已退回或已搁置 |
| `track` | 选题时归入“最新访谈”或“历史补档”；登记以往非访谈稿件可选“其他历史项目” |
| `first_published` | 首次公开的带时区时间。新稿可由公开页 pubdate 填入，原稿修订沿用旧值 |
| `recorded_date`、`date_basis`、`early_recording` | 录制日优先。未知时用 premiere 表示按官方首发日代算。已知早录晚发标 true 并在本地写依据 |
| `bv`、`verified` | 已送审须有稿号；已发布另须记录公开页面、账号或时长的核验结果 |
| `memo`、`notes` | 独立撰写的节目摘要及可复用的知识条目。数字、观点和预测应能定位到来源 |
| `topics` | 可选主题词列表，供内容知识库把不同年份、嘉宾谈及的同一问题串起来 |
| `lessons` | 可选案例数组。每项分别以 `issue`、`fix`、`verify` 保存实际问题、处理与验证结果，以生成制作经验 |

仅因原页未标许可而留下的旧“待授权”条目可恢复为“候选”。明确受限的条目记录具体原因；访问限制与转载条款分开记。新增条目必须先成功登记，再开始制作。多个执行实例争取同一候选时，用 `--expected 候选` 将其更新为“制作中”，仅成功的实例继续。接手续作时先核对已有成片、上传回执或创作中心状态。表格只给“已发布”记录生成播放链接。命令会重新生成三份索引，直接编辑索引的改动会被覆盖。
