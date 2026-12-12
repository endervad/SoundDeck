"""Shared test helpers.
RU: Общие вспомогательные функции для тестов.
"""

from __future__ import annotations

import hashlib
import io
import wave


def make_wav_bytes(
    seconds: float = 0.05,
    rate: int = 8000,
    *,
    seed: str | bytes | None = None,
) -> bytes:
    """Build a tiny valid WAV blob for upload/API tests.

    Optional ``seed`` paints unique PCM samples so byte-identical silence is not
    shared across uploads (content-hash duplicate detection needs distinct audio).
    RU: Собирает маленький валидный WAV для тестов загрузки/API.
    Опциональный ``seed`` красит уникальные PCM-сэмплы, чтобы одинаковая тишина
    не шарилась между загрузками (детект дублей по content-hash требует разного аудио).
    """
    buf = io.BytesIO()
    nframes = max(1, int(seconds * rate))
    frames = bytearray(b"\x00\x00" * nframes)
    if seed is not None:
        raw = seed if isinstance(seed, bytes) else str(seed).encode("utf-8")
        digest = hashlib.sha256(raw).digest()
        # Sprinkle digest bytes into little-endian PCM so hashes differ per seed.
        # RU: Вшиваем байты дайджеста в little-endian PCM, чтобы hash отличался по seed.
        for i, value in enumerate(digest):
            offset = (i * 2) % len(frames)
            frames[offset] = value
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(bytes(frames))
    return buf.getvalue()
