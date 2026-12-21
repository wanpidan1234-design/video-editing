---
name: translate-video
description: 从视频链接或本地文件制作中英双语字幕视频。支持高清选源、离线转写、小模型分批翻译与续做、字幕避让、烧录及验收。
---

# 视频翻译与双语字幕

项目内译制先读[封面与成片制作规范](../../../制作规范.md)。译文内容、风格、术语和各类场景按[翻译总编](../translation-editor/SKILL.md)处理。本技能负责选源、转写、分批续做、时间轴、排版、烧录和验收。

中英字幕叠在原画内，默认底部居中，中文在上、英文在下。英文先试一行，稍长时只缩小英文，仍放不下才排两行。轻微擦边且双方清楚可读时不动。真正挡住信息时先左右微移，再考虑上移。保持原画构图和比例，禁止扩画布、加固定通栏或缩小原画。改版用干净原片与定稿时间轴重导。

优先使用用户指定的剪辑版本。用户要求找原片时，区分首播机构、收录网页和媒体托管方，记录实际取得的版本、时长和清晰度。默认交付原声、中上英下的同色白字黑描边 MP4 和 UTF-8 双语 SRT；需要原版时保留下载的原文件。

## 小模型快速制作

在项目根目录执行。先看本期本机记录，复用核实过的同版原片、时间轴和译稿。已有定稿从第 3 步的字幕快检开始。新片只需把以下路径换成本期路径，每批只读任务文件、必要术语和疑点片段。下载母版时可并行核实术语、用同剪辑参考版转写和选帧。交付前核对两版时长、帧数及首中尾声音是否对齐。

1. 按下文选源，有同剪辑字幕直接使用。缺字幕时用装有 faster-whisper、NumPy 的 Python 执行下列转写。默认使用本机缓存的 small 模型、CPU int8 和第一条音轨。可用 `--model` 指定本地模型目录，`--audio-index` 选音轨，`--language auto` 自动识别。只在本地加载模型。先看 `source.asr.json` 中的 `review`，对照原画、原声与 `words` 校正低置信词和断句。检查长空白和画面硬字幕，必要时局部复转。

   ```powershell
   $tools = '.agents/skills/translate-video/scripts'
   $asrPython = 'python'
   if (Test-Path -LiteralPath work/asr-python.txt) {
       $asrPython = (Get-Content -LiteralPath work/asr-python.txt -Raw -Encoding UTF8).Trim()
   }
   & $asrPython -X utf8 "$tools/transcribe.py" work/episode/source.mp4 work/episode/source.srt --language en
   ```

   使用独立转写环境时，可将已核实的 Python 可执行文件路径单独一行存入本机 `work/asr-python.txt`。按需用 `--prompt` 传入本期核实过的专名。

2. 英文源默认每批 40 条，前后各附最多两条只读上下文。每个小模型领取一个独立的 `0001.json` 等任务，只写该任务指定的 `0001.reply.json`。不同批次可并行。脚本负责编号、时间和原文，模型负责翻译和判断。三方审校同样可按批进行，修订后重点复查改动和相邻对白。

   ```powershell
   $tools = '.agents/skills/translate-video/scripts'
   $captions = 'work/episode/source.srt'
   $jobs = 'work/episode/batches'
   python -X utf8 "$tools/batches.py" split $captions $jobs --size 40
   python -X utf8 "$tools/batches.py" status $captions $jobs
   ```

   `lines` 的每项依次为开始时间、持续毫秒、原文。回复只写编号与中文，例如 `{"1":"开始检查","2":{"zh":"准备好了吗？","en":"Are you ready?"}}`。英文纠错或非英语源才需逐条提供 `en`。续做用 status 查缺漏，只补错误批次。编号缺失、重复、多余、空译文或源时间轴变化都会阻止合并。修改源字幕后另建目录，逐条核对再复用译文。

3. 合并到新文件，跨批检查上下句，合并碎句、完成三方审校。先用 `--subs-only` 试排，核对实际画面后再烧录。普通对白在底部能居中就居中，姓名条的显示时间只作排查线索。

   - 确有遮挡时，中英一起向空的一侧微移。用 `--shift 起秒 止秒 DX`，负数向左，正数向右。保持同一句英文的字号和断行稳定。若横移会挤出新行，减小位移或改用 `--lift 起秒 止秒 底边距`。距离以 720 高画布为准，底边距是绝对值。
   - 起点取首个冲突帧，终点取首个可恢复帧，按原片帧时间填写秒数。譬如 30 fps 从第 0 帧计数，只有第 32 至 58 帧需要右移，写 `--shift 1.066667 1.966667 90`。两种参数均可重复，同轴重叠时仅在重叠部分以后一个为准。仅整条都要抬高才设 `margin_v`，0 沿用全局底边距。
   - 一段连续遮挡内，多个标签先后出现时，尽量找一个能全程避开的稳定位置。图表下沿还有空间时，可在播放器安全区内小幅调低底边距，保持底部居中。复查每次移动的落点，避免移到别的标签上，或在上下两端来回跳动。
   - 独立 ASS 只能表示 10 毫秒。检测到帧率超过 100 fps 且指定了避让时，`build` 烧录 MP4 会把移动对白的定位精度提高到 1 毫秒，再恢复原始时间戳。此时用原始参数直接导出 MP4，单独拿 `render.ass` 重压会丢失精度。变帧率另按原片时间戳核对实际边界、帧数和时长。

   逐镜翻译人物职务和字卡，检查无声处及转写空档。原片已有英文硬字幕时，仅在对应区间补中文，跟随原字的样式和出入点。按[画面译文清单与预览](../translation-editor/references/screen-text.md)传 `--screen-text work/episode/screen.json`。使用画面译文或分时避让时，脚本生成并烧录 `render.ass`，只在烧录稿中拆分位置变化，独立双语 ASS、SRT 仍一条对白对应一个编号。下例适用于无需额外排版的片源。

   ```powershell
   $draft = 'work/episode/translation.json'
   python -X utf8 "$tools/batches.py" join $captions $jobs $draft
   python -X utf8 "$tools/subtitles.py" build $captions $draft work/episode/source.mp4 work/episode/check --subs-only
   python -X utf8 "$tools/subtitles.py" build $captions $draft work/episode/source.mp4 outputs/episode --deep
   ```

   `--deep` 全片解码并输出 `media-qa.json`。预览和定稿使用同一组参数。对照原片、成片的遮挡前一帧、冲突首帧、冲突末帧、恢复首帧，连播上下句确认没有提前移动、延迟归位或跳行。另抽查首尾、硬字幕、密集台词及警告。封面只从干净原片选。本期参数和审校结果留在本机。

   局部重烧时，从目标之前开始解码，按原片实际时间戳截取首帧和结束边界。用人物动作或滚动文字核对片段首尾及接缝两侧的同一帧。即使总帧数和输出时间戳相同，按平均帧率反推的起点也可能漏掉一帧。

## 自动检查

手动任务和定时器共用[自动检查用法](../../../docs/自动检查.md)。在项目根目录执行。先按期填写本地清单，实际来源档位和三份审校记录只保存在本机。随附 build 在临时目录先校验字幕，再校验成片，失败不会交付输出目录。单独复制技能时也需要仓库 scripts 目录。

- 自定义烧录或修改时间轴后执行 `python -X utf8 scripts/quality.py subtitles work/episode/qa.json`。使用分层烧录稿时，清单另填 `render_ass`，按 `subtitle.position_flash` 的起止时间复看短暂跳位。专用脚本、硬件编码和补源片也适用。
- B 站上传前执行 `python -X utf8 scripts/quality.py preflight work/episode/qa.json --deep --report work/episode/preflight.json`。新闻发群前改用 news 阶段，按原播区间和群内回执查重。仅交本地成片用 media 阶段。
- 非零退出先修复并重跑该阶段。按报告中的字幕编号或时间连同相邻镜头复听复看。代码检查可验证文件与记录，不能代替语义、来源、音画和真实手机预览审校。密度、画面变化、边缘留白等是复核提示。

## 从片源取得时间轴

制作封面时用[封面设计技能](../cover-design/SKILL.md)选材与试排。核对原声和时间轴时一并记下人物自然反应与演示结果对应的时间点，从干净原片取帧，供双比例构图和交付复核使用。

1. 对本地视频用 ffprobe 探测。找原片时，默认优先寻找同一完整节目的 4K（2160p）及更高清版本，包括 8K（4320p）。用节目名、采访者、日期核对播出方官网、官方频道及可信存档。即使先找到 1080p，也要查有无更高清的公开版本。对照开头、结尾和时长，记录所选版本明确列出的条款；原页未标明许可也可进入制作流程。
2. 用 `yt-dlp -F --list-subs <URL>` 或播放器的 HLS/DASH 清单，逐来源记录视频轨的实际宽高，按分辨率去重，从高到低列出所有可用档位及来源链接。缩略图和预览图单独排除。注明有凭证限制的档位、已知升频版本或尚未核实的高清线索。选择能取得的最高真实分辨率与指定语言音轨，若未找到 4K，说明核查范围及实际选用档位。区分片源档位、成片像素和发布平台的播放档位。清单用于选源，按需交付多档文件。

   区分人工字幕与自动字幕，以清单里的真实语言 ID 替换占位符。保存工作和交付文件到本次任务目录，在项目中工作时可用已被 Git 忽略的 `work/` 和 `outputs/`。

   ```powershell
   yt-dlp --no-playlist --abort-on-unavailable-fragments -N 8 -f "bv+ba/b" --write-subs --write-auto-subs --sub-langs "<语言ID>" --sub-format "vtt/srt/best" -o "work/source.%(ext)s" "<URL>"
   ffprobe -v error -show_streams -show_format -of json "<下载文件>"
   ```

3. 优先选择与成片同一剪辑的英文 VTT/SRT，已有可选文本字幕轨可用 FFmpeg 抽取。只有音轨时，使用可用的语音转写工具对该文件生成原语时间码，例如已安装 OpenAI Whisper CLI 时运行 `whisper "<文件>" --language en --task transcribe --output_format srt --output_dir work`。其他源语言传实际语言，并在编辑稿中同时写中译和英译。图像字幕可 OCR 后对时。外部逐字稿适合核对疑词；不同剪辑应按本片音轨重新对时。滚动自动字幕先去掉重复文本并对齐，或直接从音轨转写。

## 制作字幕与成片

使用随附的 [subtitles.py](scripts/subtitles.py)，要求 Python 3.9+、ffprobe 以及支持 libass、libx264 的 FFmpeg。有 Pillow 和 Segoe UI 时按字形测算英文宽度，缺少任一项则按字符估算，须实看最终字体。以下为项目根目录下的 PowerShell 示例。原片带英文硬字幕时，给 `build` 加 `--subs-only`，按上文第 3 步另做烧录稿。

```powershell
$sub = '.agents/skills/translate-video/scripts/subtitles.py'
python -X utf8 $sub prepare work/source.en.vtt work/translation.json
# 由当前 agent 根据上下文翻译、校对并保存 translation.json，然后继续 build
python -X utf8 $sub build work/source.en.vtt work/translation.json work/source.mp4 outputs/translated
```

- **翻译由执行 skill 的 agent 完成。** 分批阅读有前后文的源句，填写每行的 `zh`，核对 `en` 中的人名、数字、术语、否定句和换人处。保留说话者的观点与不确定性。prepare 初始化时将源文本放入 `en`，非英语输入需同时译成英文。长视频分批回写同一文件，最后核验全部条目。
- 每行含原字幕编号 `first`、`last`。一个句子被切碎时可合并相邻行，取第一条的开始和最后一条的结束，两种语言都填入合并后的完整文本。build 检查字幕来源指纹、编号完整覆盖、双语非空和全片时间边界。若报大幅重叠，检查是否是滚动字幕、同时对白或错误片源；重新整理原时间轴后再 prepare。
- 中英文默认白色 `#FFFFFF`，普通画面底边距 36。仅全片都有固定冲突时才用全局 `--margin`。可调参数见 `build --help`。
- 清掉源稿按行宽机械插入的英文换行，保留必要的换人、语义断行和原片硬字幕分行。每条中英对应同一意群。英文默认 26，逐条试到 22。仍排不下一行时，复核两行的断点，避免拆开姓名、数字与单位或否定短语。两行也难读就按原声停顿同步拆条，切勿删词硬塞。
- 译稿可保留书面标点。导出 SRT 和 ASS 时共用同一份屏显文字，省去中英普通行尾句号、逗号、分号和冒号，保留问叹、省略、闭引号及缩写点。译稿中的实际换行可指定语义断行。按项目规范复查跨条问句、字面符号、专名及自动折行；用最终烧录 MP4 的手机尺寸样片确认。
- 输出目录包含 `bilingual.srt`、可继续编辑的 `bilingual.ass` 和 `bilingual.mp4`。只需要字幕可加 `--subs-only`。默认映射第一条普通视频流和第一条音轨，以 H.264 CRF 17 / veryfast 烧录，复制原音频；使用多语音源时通过 `--audio-index` 指定 ffprobe 中的音频序号（从 0 开始，仅数音频流）。MP4 容器无法承载源音频时，用 `--aac` 转码后重试。

## 译文对抗审校

初译完成后，让领域专家、语言专家和视频制作者分别独立审校。三方先结合原声、带时间码的双语稿及上下文形成判断，再交换异议。视频制作者还要观看实际烧录预览，在投稿前复核定稿。

- **领域审校**逐项核对概念、专名、数字、单位、因果、比较对象与观点归属。保留嘉宾的预测和不确定语气。嘉宾自己的事实错误可另注，字幕须准确传达原意。
- **语言审校**对照英文检查漏译、增译、否定、语气、指代和跨字幕断句。连读上下句，检查中文是否自然、术语是否一致，并考虑屏幕停留时间。
- **视频制作者审校**把译文当作观众边看边读的屏幕文字。按全片时间轴筛出停留过短、信息密集或跨条难懂的句子，优先保留主语、动作、否定、数字及语气，压缩赘词。按意群断句，保持人名、术语和数值单位完整。结合声画检查起落点、说话人切换与字幕所指的画面，避免答案提前出现。用手机尺寸以正常速度复看高风险片段、补源接缝及复杂画面，确认中英两行有层次、对比清楚，且不遮脸、图表或来源署名。修改后连同上下条回放，核对导出视频与 SRT 同步。
- 问题记录到时间码，附原句、现译、建议改法和理由。主审逐条裁定；有歧义、疑似转写错误或审校意见相反时，回听对应原声并参考上下文，专名和技术术语可查一手资料。证据不足的保留疑点。
- 将采纳的修改同步到可编辑稿、中英字幕及待交付成片。请审校方复核修改句、相邻字幕和同类词的其他出现位置，再检查时间轴与双语对应。交付时说明实际审校范围及尚存疑点。

## 验收与交付

用 ffprobe 核对分辨率、时长与音轨；在开头、中段、结尾及较长台词处抽帧检查换行、字形、台标和横幅遮挡。需要验证音频无重编码时，对两份文件的对应音轨运行 `ffmpeg -v error -i <文件> -map 0:a:0 -c copy -f hash -hash sha256 -` 比对哈希。报告实际获取的画质和 ASR/校译范围。

用户要求发送时，按本次指定的渠道和群名发送。Telegram 可使用本机 telegram-web skill，原版和 SRT 作为文件发送，烧录版作为视频发送。检查正确会话、附件和上传完成状态后报告。改版先核对群里已有版本，避免重复上传。
