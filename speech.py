"""
speech.py — 聲音相關：文字轉語音、PCM / WAV 轉換、在電腦上播放

眼鏡的喇叭和麥克風都用 8 kHz、16-bit、單聲道 PCM（跟官方 audio_clip_pcm 範例一樣）。

- 文字轉語音：用 macOS 內建的 `say`（免費、不用網路、美式英文）
  之後在手機上：iOS 內建語音或雲端 TTS，產生同樣格式的 PCM 再串流到眼鏡
- 模擬器限制：手機 → 眼鏡喇叭走的是另一條藍牙音訊通道，halo-emulator 沒有模擬，
  所以這裡改在電腦喇叭播放，代替骨傳導；麥克風那條（眼鏡 → 手機）模擬器有，照實走
"""
from __future__ import annotations

import io
import subprocess
import tempfile
import wave
from pathlib import Path

SAMPLE_RATE = 8000
SAMPLE_WIDTH = 2  # 16-bit

TEACHER_VOICE = "Samantha"  # 出題的老師（美式英文）
LEARNER_VOICE = "Reed"      # 模擬器裡代替「你」回答的聲音


def tts_pcm(text: str, voice: str = TEACHER_VOICE, rate: int = 160) -> bytes:
    """把英文句子念成 8 kHz 16-bit PCM"""
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "tts.wav"
        subprocess.run(
            ["say", "-v", voice, "-r", str(rate), "-o", str(out),
             "--file-format=WAVE", "--data-format=LEI16@8000", text],
            check=True,
        )
        with wave.open(str(out)) as w:
            return w.readframes(w.getnframes())


def pcm_to_wav(pcm: bytes) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(SAMPLE_WIDTH)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(pcm)
    return buf.getvalue()


def duration(pcm: bytes) -> float:
    return len(pcm) / (SAMPLE_RATE * SAMPLE_WIDTH)


def play_local(wav_path: Path) -> None:
    """在電腦喇叭播放（不等它播完），代替眼鏡的骨傳導喇叭"""
    subprocess.Popen(["afplay", str(wav_path)],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
