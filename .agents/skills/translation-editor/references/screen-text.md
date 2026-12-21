# 画面文字扫描与定稿

在项目根目录运行。把示例文件名换成本期路径，使用同剪辑、同起点、无新增字幕的原片。扫描可以使用对齐过的低分辨率副本。烧录始终回到干净原片。

## 候选扫描

需要 Python、FFmpeg、NumPy 和 OpenCV。提供 `--srt` 时复用相邻 translate-video 的字幕读取器。

```powershell
$tools = '.agents/skills/translation-editor/scripts'
python -X utf8 "$tools/scan_text.py" work/episode/source.mp4 work/episode/candidates.json --srt work/episode/source.srt
```

脚本每秒取 6 帧，找短时间内位置稳定的高亮字形。每项包括以秒为单位的 `start`、`end`、`screenshot`，表示疑似行位置的 `bbox` 和是否与 SRT 时间相交的 `srt_overlap`。未传 SRT 时该字段为空。扫描用 1280×720 等比居中画布，黑边只用于分析。遇竖屏或非 16:9，排版前按实际 ASS 画布重新定位。

这一步不做 OCR，候选框可能只包括部分文字。同一候选可能含多次近似换字，例如倒计时或只改了否定词。按截图时间定位并回看整个区间，逐一抄录、查时间边界和旁边的职级尾缀。重叠只表示同时出现，不能证明已有译文。快速切换、暗字、手写、片名动画、屏幕反光和移动标牌都可能漏检，静物也会误报。仍须通看原片并检查没有语音转写的区间。

## 已核画面清单

先用 translate-video 生成独立的 `bilingual.ass`、SRT 和可编辑稿。以底部居中的实际字幕宽度为准，轻微擦边仍可读时不动。`srt_overlap` 仅提示同屏，不能据此移动整句。逐帧核对进退场，记下真正遮挡的首帧和能归位的首帧。先试左右微移，放不下才抬高。

另写 UTF-8 数组 `screen.json`。下面的虚构示例假定第 1 条双语字幕为“准备好了吗？”和“Ready?”，起止恰好是第 1 秒和第 2 秒。

```json
[
  {"kind":"hard","cue":1,"start":1,"end":2,"en":"Ready?","zh":"准备好了吗？","x":640,"y":590,"font":"Microsoft YaHei","size":38},
  {"kind":"role","start":4,"end":7,"en":"Engineer","zh":"工程师","align":6,"x":1210,"y":668,"spacing":2,"fade":100},
  {"kind":"card","start":8,"end":10,"en":"Two days later","zh":"两天后","x":640,"y":420,"outline":0,"shadow":0}
]
```

- 每项必填 `kind`、`start`、`end`、`en`、`zh`、`x`、`y`。时间为秒，坐标以双语 ASS 的 PlayResX 和 720 高为准，左上为原点。`align` 用 ASS 键盘方位，4、5、6 分别为左中、居中、右中。默认 5。
- `hard` 仅用于实看过的原画英文对白。另填合并后的双语 ASS 中从 1 开始的对白序号 `cue`，不要填批次编号。脚本核对本条中英文和起止，匹配才在烧录版以中文替换双语，观众仍能读到原画英文。时间以 ASS 百分之一秒精度比对，换行须遵循定稿。若不同步，先回到独立稿拆分或校时，禁止直接丢掉一整条英文。
- `role`、`card`、`note` 增加中文职务、字卡和旁注，不替换对白。可选 `font`、`size`、`spacing`、`outline`、`shadow`、`fade`，分别为本机已安装的字体、字号、字距、描边、阴影和两端各自的淡入淡出毫秒数。原画硬切用 0。用 JSON 的 `\n` 手动分行，脚本不会自动防遮挡。
- 同屏多人、原字和口译不完全对应、特效字形或两段共用一个英文行时，先按真实覆盖范围分离。普通规则无法表达时，在独立的烧录稿做逐镜排版并记录原因。不要把扫描结果直接当画面清单使用。

## 预览与合成

沿用 [translate-video](../../translate-video/SKILL.md#小模型快速制作) 的源字幕、译稿和音轨。以下命令以第一条音轨为例，使用不同音轨时设置 `$audioIndex` 并同步到本期清单。每次换新目录。需要避让时在预览和定稿的 `build` 命令中加相同的 `--shift` 或 `--lift` 区间。避让只调普通对白，保留贴合原字的译文位置。

```powershell
$sub = '.agents/skills/translate-video/scripts/subtitles.py'
$audioIndex = 0
$plan = 'work/episode/screen.json'
python -X utf8 $sub build work/episode/source.srt work/episode/translation.json work/episode/source.mp4 work/episode/check-screen --screen-text $plan --audio-index $audioIndex --subs-only
if ($LASTEXITCODE -ne 0) { throw 'Check the translation and screen plan' }
Push-Location work/episode/check-screen
try {
    ffmpeg -nostdin -n -i ../source.mp4 -vf "trim=start_frame=45,settb=AVTB,setpts=PTS+1,ass=render.ass,setpts=PTS-1" -frames:v 1 -fps_mode passthrough -update 1 preview.png
    if ($LASTEXITCODE -ne 0) { throw 'Check the sample' }
} finally {
    Pop-Location
}
```

短片预览用从 0 开始的帧号替换 `45`，每帧另存。命令保留原片时间，渲染时临时加 1 微秒，避免整毫秒被向下取整。长片可提前定位到目标前的关键帧，再按原片时间戳取帧。高帧率的避让边界以实际烧录的 MP4 为准。

预览通过后正式生成。保留原声，只有封装不兼容时才按制作技能选择 `--aac`。

```powershell
python -X utf8 $sub build work/episode/source.srt work/episode/translation.json work/episode/source.mp4 outputs/episode --screen-text $plan --audio-index $audioIndex --deep
if ($LASTEXITCODE -ne 0) { throw 'Check the export' }
```

只需要从已有独立稿制作烧录文件时，也可单独运行 `python -X utf8 .agents/skills/translation-editor/scripts/screen_ass.py work/episode/check/bilingual.ass work/episode/screen.json work/episode/render.ass`。使用原始 Dual 双语稿，不能传旧烧录稿。独立命令不读取视频时长，正式制作优先用上面的 `build` 检查时间越界和音轨。

把 `qa.json` 的视频指向实际成片，字幕和可编辑稿指向同期完整双语版，`render_ass` 指向本次烧录稿。另存画面清单。执行[自动检查](../../../../docs/自动检查.md)，再逐处查看成片。每次避让核对冲突前一帧、首帧、末帧和恢复首帧，正常速度连播，检查中英是否一起移动、能否及时归位。另查英文首尾、硬切、淡入、短答及手机可读性。
