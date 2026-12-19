"""Transcribe local media into an SRT draft and a word-level ASR review file, offline."""

import argparse
from dataclasses import asdict
import html
import json
from pathlib import Path
import subprocess

from subtitles import CLOSING_MARKS, LEXICAL_PERIOD, Cue, stamp


LOW_CONFIDENCE = 0.60


def group_words(words):
    """Prefer breaths and punctuation, including across Whisper segment boundaries."""
    group = []
    for word in words:
        if group:
            prev = group[-1]
            gap = word["start"] - prev["end"]
            elapsed = prev["end"] - group[0]["start"]
            tail = prev["word"].rstrip().rstrip(CLOSING_MARKS)
            stop = tail.endswith((".", "?", "!", "。", "？", "！")) and not LEXICAL_PERIOD.search(tail)
            clause = tail.endswith((",", "，", ";", "；", ":", "：")) and elapsed >= 2
            if gap >= 0.62 or (elapsed >= 0.8 and (stop or clause or len(group) >= 17 or elapsed >= 5.5)):
                yield group
                group = []
        group.append(word)
    if group:
        yield group


def make_cues(words, duration_ms):
    groups = list(group_words(words))
    if not groups:
        raise ValueError("No speech detected. Check the audio index and language.")
    cues, review = [], []
    for i, group in enumerate(groups):
        start = max(0, round(group[0]["start"] * 1000))
        limit = duration_ms
        if i + 1 < len(groups):
            limit = min(limit, round(groups[i + 1][0]["start"] * 1000))
        end = min(limit, max(start + 800, round(group[-1]["end"] * 1000)))
        if end <= start:
            raise ValueError(f"Invalid ASR time at cue {i + 1} near {stamp(start)}")
        text = "".join(w["word"] for w in group)
        cues.append(Cue(start, end, " ".join(text.split())))
        weak = [w["word"].strip() for w in group if w["probability"] < LOW_CONFIDENCE]
        if weak:
            review.append({"cue": i + 1, "start": stamp(start), "end": stamp(end), "words": weak})
    return cues, review


def load_model(name):
    try:
        from faster_whisper import WhisperModel
        from faster_whisper.utils import download_model
    except ImportError as exc:
        raise ValueError(f"Use a Python environment with faster-whisper installed ({exc})") from exc

    folder = Path(name).expanduser()
    if not folder.is_dir():
        folder = Path(download_model(name, local_files_only=True))
    # WhisperModel can fetch a fallback tokenizer even with local_files_only=True.
    if not (folder / "tokenizer.json").is_file():
        raise ValueError(f"Missing tokenizer.json in {folder}. Specify a complete local --model.")
    return WhisperModel(str(folder), device="cpu", compute_type="int8", local_files_only=True)


def transcribe(args):
    sidecar = args.output.with_suffix(".asr.json")
    if args.output.suffix.lower() != ".srt" or args.audio_index < 0:
        raise ValueError("Choose a .srt output and a non-negative --audio-index")
    for path in (args.output, sidecar):
        if path.exists():
            raise FileExistsError(f"Choose a new output, file exists: {path}")
    source = args.media.resolve(strict=True)
    if not source.is_file():
        raise ValueError("Expected a local media file")
    model = load_model(args.model)
    import numpy as np

    # Retain an audio track's initial delay and timestamp gaps on the media timeline.
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-protocol_whitelist", "file,pipe",
           "-i", str(source), "-map", f"0:a:{args.audio_index}", "-ac", "1", "-af",
           "aresample=16000:async=1:first_pts=0", "-f", "f32le", "-"]
    audio = np.frombuffer(subprocess.check_output(cmd), dtype="<f4")
    if not audio.size:
        raise ValueError("No audio samples decoded")
    segments, info = model.transcribe(
        audio, language=None if args.language == "auto" else args.language,
        initial_prompt=args.prompt, word_timestamps=True, vad_filter=True,
        condition_on_previous_text=False,
    )
    words = [asdict(w) for segment in segments for w in segment.words if w.word.strip()]
    cues, review = make_cues(words, round(len(audio) / 16))
    data = {"model": args.model, "audio_index": args.audio_index, "language": info.language,
            "low_confidence_below": LOW_CONFIDENCE, "review": review, "words": words}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with sidecar.open("x", encoding="utf-8") as raw:
        json.dump(data, raw, ensure_ascii=False, indent=2)
    with args.output.open("x", encoding="utf-8") as srt:
        for i, cue in enumerate(cues, 1):
            text = html.escape(cue.text, quote=False)
            srt.write(f"{i}\n{stamp(cue.start)} --> {stamp(cue.end)}\n{text}\n\n")
    print(f"{info.language}: {len(cues)} cues in {args.output}, {len(review)} to review in {sidecar}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("media", type=Path)
    parser.add_argument("output", type=Path, help="New .srt path (also writes .asr.json)")
    parser.add_argument("--language", default="auto", help="Source language code, default: auto")
    parser.add_argument("--audio-index", type=int, default=0, help="Zero-based audio track index")
    parser.add_argument("--model", default="small", help="Cached model name or local CTranslate2 directory")
    parser.add_argument("--prompt", help="Optional names or terms in the source language")
    try:
        transcribe(parser.parse_args())
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Error: {error}\n")


if __name__ == "__main__":
    main()
