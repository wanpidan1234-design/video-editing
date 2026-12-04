# AI 访谈双语制作

一套面向 AI 访谈的选片、双语字幕制作和 B 站投稿流程。支持按原片实际清晰度选源、保留英语原声，以及从领域、语言、视频制作三个角度审校。

| 从这里开始 | 内容 |
|---|---|
| [项目工作约定](AGENTS.md) | 从发现访谈到公开核验的完整流程 |
| [视频翻译技能](.agents/skills/translate-video/SKILL.md) | 选源、时间轴、翻译、审校和 FFmpeg 烧录 |
| [B 站投稿技能](.agents/skills/bilibili-publish/SKILL.md) | 封面、创作声明、审核及原稿修订 |
| [本地登记簿用法](library/README.md) | 在自己的机器上维护历史列表、主题知识库和制作经验 |

每轮同时寻找新访谈和历史补档。历史选题可追溯到两个月以前，选择依据是资料价值及现有知识库的缺口，活动日期与转载日期分别核实。

需要 Python 3.9+，制作视频还需支持 libass 的 FFmpeg 和 ffprobe。查询在线视频格式可使用 yt-dlp。运行以下命令可检查字幕工具参数，并从登记记录重建三个 Markdown 索引。

```sh
python .agents/skills/translate-video/scripts/subtitles.py --help
python scripts/interview_history.py rebuild
```

定时任务在运营者自己的环境运行。可将巡检设为每两小时执行，每轮同时检查新增节目和历史选题，调用本项目技能处理公开可取得的原片，按项目约定记录已知限制。公开仓库只包含流程、用法、技能和通用工具；首次克隆后，本地登记簿从空库开始。实际选题、视频历史、内容知识库、逐片复盘、视频文件与账号凭证都保留在本机。

代码、项目文档和本项目技能采用 [MIT 许可证](LICENSE)。第三方录像、肖像和标识各自适用原权利人的条款。
