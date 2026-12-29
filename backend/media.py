import json
import os
import re
import subprocess
import textwrap
import threading
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageStat

from . import state as s

TELUGU = re.compile(r"[\u0C05-\u0C39]")
ENGLISH = re.compile(r"[a-z]", re.I)
TOPIC_START = re.compile(r"^(?:next\b|now\b|finally\b|moving on\b|తర్వాత|ఇప్పుడు|చివరగా)", re.I)
CACHE_ENABLED = os.getenv("CP_MODEL_CACHE") != "0"
_models = {}
_model_lock = threading.Lock()


class MediaError(ValueError):
    pass


def run_media(executable, arguments, folder, timeout):
    try:
        return subprocess.run([executable, *arguments], cwd=folder, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              timeout=timeout, check=True).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise MediaError("Media tool failed or exceeded its deadline") from exc


def inspect_media(folder):
    result = run_media(os.getenv("CP_FFPROBE", "ffprobe"), [
        "-v", "error", "-protocol_whitelist", "file", "-f", "mov", "-enable_drefs", "0", "-show_streams",
        "-show_format", "-of", "json", "original.mp4"
    ], folder, 30)
    try:
        from fractions import Fraction

        info = json.loads(result)
        video = next(track for track in info["streams"] if track["codec_type"] == "video"
                     and not track.get("disposition", {}).get("attached_pic"))
        audio = next(track for track in info["streams"] if track["codec_type"] == "audio")
        duration = float(info["format"]["duration"])
        short, long = sorted((video["width"], video["height"]))
        valid = (
            "mp4" in info["format"]["format_name"].split(",")
            and video["codec_name"] == "h264" and audio["codec_name"] == "aac"
            and 0 < short <= min(s.MAX_WIDTH, s.MAX_HEIGHT) and 0 < long <= max(s.MAX_WIDTH, s.MAX_HEIGHT)
            and 0 < duration <= s.MAX_DURATION
            and 0 < Fraction(video["avg_frame_rate"]) <= 60
        )
    except (ValueError, KeyError, StopIteration, ZeroDivisionError, TypeError) as exc:
        raise MediaError("Expected MP4 with H.264 video and AAC audio") from exc
    if not valid:
        raise MediaError("Source exceeds media limits or uses unsupported codecs")
    return duration, video["index"], audio["index"]


def extract(folder, arguments, timeout):
    return run_media(os.getenv("CP_FFMPEG", "ffmpeg"), [
        "-nostdin", "-v", "error", "-protocol_whitelist", "file", "-threads", "2",
        "-f", "mov", "-enable_drefs", "0", "-i", "original.mp4", *arguments
    ], folder, timeout)


def cached(key, factory):
    """Load a model once per worker process instead of once per job."""
    if not CACHE_ENABLED:
        return factory()
    with _model_lock:
        model = _models.get(key)
        if model is None:
            model = factory()
            _models[key] = model
    return model


def whisper_model(path):
    def build():
        from faster_whisper import WhisperModel

        return WhisperModel(str(path), device="cpu", compute_type="int8", cpu_threads=2,
                            local_files_only=True)

    return cached(("whisper", str(path)), build)


def transcribe(folder, audio_index, language=None):
    from faster_whisper import decode_audio

    extract(folder, ["-map", f"0:{audio_index}", "-af", "aresample=async=1:first_pts=0",
                     "-ac", "1", "-ar", "16000",
                     "-t", str(s.MAX_DURATION), "audio.wav"], 120)
    model_path = model_directory("CP_WHISPER_MODEL", ("model.bin", "tokenizer.json"))
    model = whisper_model(model_path)
    recognizer = model
    if language == "te" and os.getenv("CP_TELUGU_MODEL"):
        telugu_path = model_directory("CP_TELUGU_MODEL", ("model.bin", "tokenizer.json"))
        recognizer = whisper_model(telugu_path)
    audio = decode_audio(str(folder / "audio.wav"), sampling_rate=16000)
    segments, info = recognizer.transcribe(audio, language=language, multilingual=language is None,
                                      vad_filter=True, vad_parameters={"threshold": 0.35},
                                      beam_size=3, chunk_length=15, condition_on_previous_text=False,
                                      temperature=(0.0, 0.2), max_new_tokens=160)
    rows = [(segment.start, segment.end, segment.text.strip()) for segment in segments
            if segment.text.strip()]
    if not rows:
        raise MediaError("No speech detected. Try a recording with clear speech.")
    has_telugu = any(TELUGU.search(text) for _, _, text in rows)
    if language == "te" and not has_telugu:
        raise MediaError("The speech model did not produce usable Telugu text for this recording.")
    if info.language not in {"en", "te"} and not has_telugu:
        raise MediaError("The speech model could not identify English or Telugu reliably.")
    return rows, model, audio


def model_directory(variable, required):
    path = Path(os.getenv(variable, "")).resolve()
    if not all((path / filename).is_file() for filename in required):
        raise MediaError(f"Offline model files are missing. Check {variable}.")
    return path


def translate(rows, whisper, audio):
    import ctranslate2
    import sentencepiece

    model_path = model_directory("CP_TRANSLATION_MODEL", ("model.bin", "source.spm",
                                                         "shared_vocabulary.json"))
    tokenizer = cached(("spm", str(model_path)),
                       lambda: sentencepiece.SentencePieceProcessor(model_file=str(model_path / "source.spm")))
    model = cached(("ct2", str(model_path)),
                   lambda: ctranslate2.Translator(str(model_path), device="cpu", compute_type="int8",
                                                  intra_threads=2))
    tracks = {"te": [], "en": []}
    for start, end, text in rows:
        if TELUGU.search(text):
            clip = audio[round(start * 16000):round(end * 16000)]
            translated, _ = whisper.transcribe(
                clip, task="translate", language="te", beam_size=3, without_timestamps=True,
                condition_on_previous_text=False, temperature=(0.0, 0.2), max_new_tokens=96,
            )
            english = " ".join(part.text.strip() for part in translated)
            telugu = text
        else:
            english = text
            tokens = tokenizer.encode(text, out_type=str)
            if len(tokens) > 128:
                raise MediaError("Caption segment exceeds the translation limit")
            result = model.translate_batch([tokens + ["</s>"]], beam_size=4, max_decoding_length=128)
            telugu = tokenizer.decode(result[0].hypotheses[0])
        tracks["en"].append((start, end, english))
        tracks["te"].append((start, end, telugu))
    return tracks


def timestamp(milliseconds):
    seconds, remainder = divmod(milliseconds, 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02},{remainder:03}"


def render_captions(tracks, duration):
    rendered = {}
    for language, pattern in (("te", TELUGU), ("en", ENGLISH)):
        cues = []
        end_previous = 0
        for start, end, raw in tracks[language]:
            start, end = round(start * 1000), round(end * 1000)
            text = " ".join(raw.split())
            cue = len(cues) + 1
            if not end_previous <= start < end <= round(duration * 1000):
                raise MediaError(f"Invalid timing in {language} caption {cue}. The cue overlaps or falls outside the video.")
            if not pattern.search(text):
                if language == "te":
                    raise MediaError(f"Telugu caption {cue} has no usable Telugu text. "
                                     "For Telugu-only speech, select Telugu before uploading.")
                raise MediaError(f"English caption {cue} has no usable English text.")
            lines = textwrap.wrap(text, width=42, break_long_words=False, break_on_hyphens=False)
            if len(lines) > 3 or any(len(line) > 42 for line in lines):
                raise MediaError(f"Overlong {language} caption requires review")
            cues.append(f"{len(cues) + 1}\n{timestamp(start)} --> {timestamp(end)}\n" + "\n".join(lines))
            end_previous = end
        if not cues:
            raise MediaError(f"No usable {language} captions")
        rendered[language] = "\n\n".join(cues) + "\n"
    return rendered


def write_captions(folder, tracks, duration):
    for language, caption in render_captions(tracks, duration).items():
        (folder / f"{language}.srt").write_text(caption, encoding="utf-8")


def parse_srt(text):
    def seconds(value):
        hours, minutes, rest = value.split(":")
        return int(hours) * 3600 + int(minutes) * 60 + float(rest.replace(",", "."))

    timestamp_pattern = r"\d{2}:[0-5]\d:[0-5]\d,\d{3}"
    rows = []
    for cue in re.split(r"\n\s*\n", text.strip().replace("\r", "")):
        lines = cue.splitlines()
        if len(lines) < 3 or not lines[0].isascii() or not lines[0].isdigit():
            raise MediaError("Each caption cue needs an index, a timing line and text.")
        timing = re.fullmatch(f"({timestamp_pattern}) --> ({timestamp_pattern})", lines[1])
        if not timing:
            raise MediaError("Use SRT timestamps in HH:MM:SS,mmm format.")
        rows.append((seconds(timing[1]), seconds(timing[2]), " ".join(lines[2:])))
    return rows


def draft_metadata(rows, duration):
    phrase = next((text for _, _, text in rows if text), "")
    title = re.sub(r"[<>]", "", phrase).strip()[:90] or "Concept explanation"
    chapters = [(0, "Introduction")]
    for start, _, text in rows:
        seconds = int(start)
        if seconds - chapters[-1][0] >= 10 and duration - seconds >= 10 and TOPIC_START.match(text):
            chapters.append((seconds, re.sub(r"[<>]", "", text).strip()[:65]))
    description = "Educational concept explanation."
    reason = "Chapters omitted because fewer than two distinct spoken transitions met the timing rules."
    if len(chapters) >= 3:
        for index, (seconds, text) in enumerate(chapters):
            label = f"{timestamp(seconds * 1000).split(',')[0]} {text}"
            candidate = description + ("\n\n" if index == 0 else "\n") + label
            if len(candidate.encode("utf-8")) > 5000:
                break
            description = candidate
        reason = "Review the suggested chapter titles and timestamps in the description."
    return {"title": title, "description": description, "category": "Education", "chapters_reason": reason}


def thumbnail(folder, duration, video_index=None):
    if video_index is None:
        image = Image.new("RGB", (1280, 720), "#142839")
        ImageDraw.Draw(image).text((64, 64), "CreatorPilot synthetic fixture", fill="white")
    else:
        candidates = []
        for fraction in (0.15, 0.4, 0.7):
            packet = extract(folder, ["-ss", str(duration * fraction), "-map", f"0:{video_index}",
                                      "-frames:v", "1", "-vf",
                                      "scale=1280:720:force_original_aspect_ratio=decrease",
                                      "-c:v", "mjpeg", "-threads", "1", "-f", "image2pipe", "pipe:1"], 45)
            if packet:
                with Image.open(BytesIO(packet), formats=["JPEG"]) as frame:
                    candidates.append(frame.convert("RGB"))
        if not candidates:
            raise MediaError("No usable frame could be extracted")
        candidate = max(candidates, key=frame_score)
        image = Image.new("RGB", (1280, 720), "#142839")
        image.paste(candidate, ((1280 - candidate.width) // 2, (720 - candidate.height) // 2))
    image.save(folder / "thumbnail.jpg", quality=85, optimize=True)
    if image.size != (1280, 720) or (folder / "thumbnail.jpg").stat().st_size >= 2_000_000:
        raise MediaError("Thumbnail validation failed")


def frame_score(frame):
    gray = frame.convert("L")
    gray.thumbnail((320, 180))
    brightness = ImageStat.Stat(gray).mean[0]
    if min(gray.size) < 3 or brightness < 12 or brightness > 243:
        return 0
    edges = gray.filter(ImageFilter.FIND_EDGES).crop((1, 1, gray.width - 1, gray.height - 1))
    return ImageStat.Stat(edges).mean[0]
