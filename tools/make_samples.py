"""Make the example sounds for pages/48-examples/48-samples from scratch.

    python3 tools/make_samples.py

Writes boom.wav, snare.wav, zap.wav and chime.wav (22050 Hz, 16-bit, mono)
into pages/48-examples/48-samples, using only Python's standard library. Every sound is
built from sine waves and noise below, so there is nothing borrowed in them:
change the numbers to make your own. The server turns WAV files into the
C64's 4-bit samples (see docs/pages.md, "The sample player").
"""
import math
import random
import struct
import wave
from pathlib import Path

RATE = 22050
OUT = Path(__file__).resolve().parent.parent / "pages" / "48-examples/48-samples"


def save(name: str, samples: list):
    peak = max(1e-9, max(abs(s) for s in samples))
    frames = b"".join(struct.pack("<h", int(s / peak * 30000)) for s in samples)
    with wave.open(str(OUT / name), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(frames)
    print(f"{name}: {len(samples) / RATE:.2f} s")


def boom(seconds=0.35):
    """A kick drum: a sine sweeping down from 150 to 40 Hz, fading out."""
    out, phase = [], 0.0
    for i in range(int(RATE * seconds)):
        t = i / RATE
        freq = 40 + 110 * math.exp(-t * 18)
        phase += 2 * math.pi * freq / RATE
        out.append(math.sin(phase) * math.exp(-t * 9))
    return out


def snare(seconds=0.22, seed=64):
    """A snare: noise with a short 190 Hz body, both fading fast."""
    rnd = random.Random(seed)
    out = []
    for i in range(int(RATE * seconds)):
        t = i / RATE
        noise = rnd.uniform(-1, 1) * math.exp(-t * 18)
        body = math.sin(2 * math.pi * 190 * t) * math.exp(-t * 30) * 0.6
        out.append(noise + body)
    return out


def zap(seconds=0.30):
    """A laser zap: a square wave sweeping down from 2000 to 200 Hz."""
    out, phase = [], 0.0
    for i in range(int(RATE * seconds)):
        t = i / RATE
        freq = 200 + 1800 * (1 - t / seconds) ** 2
        phase += freq / RATE
        square = 1.0 if (phase % 1.0) < 0.5 else -1.0
        out.append(square * (1 - t / seconds))
    return out


def chime(seconds=0.80):
    """A bell: a few sine partials (523 Hz and friends), ringing out."""
    partials = [(523.25, 1.0, 3.0), (1046.5, 0.5, 4.5), (1567.98, 0.3, 6.0), (2637.0, 0.15, 8.0)]
    out = []
    for i in range(int(RATE * seconds)):
        t = i / RATE
        attack = min(1.0, t / 0.005)
        out.append(attack * sum(a * math.sin(2 * math.pi * f * t) * math.exp(-t * d)
                                for f, a, d in partials))
    return out


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    save("boom.wav", boom())
    save("snare.wav", snare())
    save("zap.wav", zap())
    save("chime.wav", chime())
