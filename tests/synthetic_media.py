"""Generate test-only English, Telugu, and mixed speech videos with eSpeak NG and FFmpeg."""

import argparse
import subprocess
import tempfile
import wave
from pathlib import Path


LINES = {
    "english": [
        ("en-us", "This lesson introduces arrays in Python."),
        ("en-us", "Next, use an index to read an element from the array."),
        ("en-us", "Finally, use a loop to print every element."),
    ],
    "telugu": [
        ("te", "నమస్కారం. ఈ రోజు మనం కంప్యూటర్ గురించి నేర్చుకుందాం."),
        ("te", "ఇప్పుడు ఒక చిన్న ఉదాహరణ చూద్దాం."),
        ("te", "చివరగా మనం నేర్చుకున్న విషయాలను గుర్తు చేసుకుందాం."),
    ],
    "mixed": [
        ("en-us", "This lesson introduces arrays in Python."),
        ("te", "ఇప్పుడు ఒక చిన్న ఉదాహరణ చూద్దాం."),
        ("en-us", "Finally, use a loop to print every element."),
    ],
}


def generate(output):
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as scratch:
        speech = Path(scratch) / "speech.wav"
        audio = Path(scratch) / "lesson.wav"
        for name, lines in LINES.items():
            with wave.open(str(audio), "wb") as track:
                track.setparams((1, 2, 22050, 0, "NONE", "not compressed"))
                for language, sentence in lines:
                    subprocess.run(["espeak-ng", "-v", language, "-s", "132", "-w", str(speech),
                                    sentence], check=True)
                    with wave.open(str(speech), "rb") as clip:
                        spoken = clip.readframes(clip.getnframes())
                        assert (clip.getnchannels(), clip.getsampwidth(), clip.getframerate()) == (1, 2, 22050)
                    track.writeframes(spoken)
                    track.writeframes(b"\0" * (12 * 22050 * 2 - len(spoken)))
            subprocess.run([
                "ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=24",
                "-i", str(audio), "-c:v", "libx264", "-threads", "2", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-shortest", str(output / f"{name}.mp4"),
            ], check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    generate(parser.parse_args().output)
