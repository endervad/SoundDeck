"""Empty-queue auto-fill (SOU-32) unit + API tests.
RU: Юнит- и API-тесты автозаполнения пустой очереди (SOU-32).
"""

from __future__ import annotations

import io
import random

from werkzeug.datastructures import FileStorage

from queue_autofill import try_autofill_empty_queue
from queue_service import DEFAULT_MAX_QUEUE_SIZE, QueueService
from sound_manager import SoundManager
from tests.helpers import make_wav_bytes


def _seed_tracks(
    sounds: SoundManager,
    n: int,
    *,
    tags: list[str] | None = None,
    wav_bytes: bytes | None = None,
) -> list[dict]:
    """Upload n tiny wav tracks; optional shared tags.
    RU: Загружает n крошечных wav-треков; опционально общие теги.
    """
    tag_key = ",".join(tags or []) or "none"
    out = []
    for i in range(n):
        # Distinct bytes per (tags, index) unless the caller pinned shared wav_bytes.
        # RU: Разные байты на (теги, индекс), если вызывающий не зафиксировал общий wav_bytes.
        name = f"t-{tag_key}-{i}.wav"
        payload = (
            wav_bytes if wav_bytes is not None else make_wav_bytes(seed=name)
        )
        storage = FileStorage(
            stream=io.BytesIO(payload),
            filename=name,
            content_type="audio/wav",
        )
        track = sounds.add_track(
            storage,
            nickname=f"Track{i}",
            tags=tags,
        )
        out.append(track)
    return out


def test_autofill_noop_when_disabled(tmp_library):
    """Disabled setting leaves an empty queue untouched.
    RU: Выключенная настройка не трогает пустую очередь.
    """
    upload_dir, db_path, _ = tmp_library
    sounds = SoundManager(upload_dir=upload_dir, db_path=db_path)
    queue = QueueService(max_size=5)
    _seed_tracks(sounds, 3)
    assert sounds.get_auto_fill_queue() is False
    assert try_autofill_empty_queue(queue, sounds) == 0
    assert queue.pending_count() == 0


def test_autofill_fills_up_to_max_when_enabled(tmp_library):
    """Enabled auto-fill on empty pending enqueues up to max_size without exceeding.
    RU: Включённое auto-fill на пустом pending ставит до max_size без превышения.
    """
    upload_dir, db_path, _ = tmp_library
    sounds = SoundManager(upload_dir=upload_dir, db_path=db_path)
    queue = QueueService(max_size=4)
    tracks = _seed_tracks(sounds, 10)
    sounds.set_auto_fill_queue(True)

    rng = random.Random(42)
    filled = try_autofill_empty_queue(queue, sounds, rng=rng)
    assert filled == 4
    assert queue.pending_count() == 4
    assert queue.is_full() is True
    ids = {item["trackId"] for item in queue.snapshot()["queue"]}
    assert ids.issubset({t["id"] for t in tracks})
    # One batch: no duplicates when pool >= free slots.
    # RU: Один batch: без дублей, когда пул >= свободных слотов.
    assert len(ids) == 4

    # Second call must not top-up while pending is non-empty.
    # RU: Повторный вызов не добирает, пока pending не пуст.
    assert try_autofill_empty_queue(queue, sounds, rng=rng) == 0
    assert queue.pending_count() == 4


def test_autofill_respects_tag_filter(tmp_library):
    """autoFillTags OR-filters the pool like random enqueue.
    RU: autoFillTags OR-фильтрует пул как random enqueue.
    """
    upload_dir, db_path, _ = tmp_library
    sounds = SoundManager(upload_dir=upload_dir, db_path=db_path)
    queue = QueueService(max_size=5)
    sfx = _seed_tracks(sounds, 2, tags=["sfx"])
    _seed_tracks(sounds, 3, tags=["meme"])
    sounds.set_auto_fill_queue(True)
    sounds.set_auto_fill_tags(["sfx"])

    filled = try_autofill_empty_queue(queue, sounds, rng=random.Random(1))
    assert filled == 2  # only two sfx tracks in the pool
    assert queue.pending_count() == 2
    queued_ids = {item["trackId"] for item in queue.snapshot()["queue"]}
    assert queued_ids == {t["id"] for t in sfx}


def test_autofill_noop_when_library_empty_or_no_tag_match(tmp_library):
    """Empty library / unmatched tags → 0 enqueued, queue stays empty.
    RU: Пустая библиотека / нет совпадений тегов → 0, очередь пуста.
    """
    upload_dir, db_path, _ = tmp_library
    sounds = SoundManager(upload_dir=upload_dir, db_path=db_path)
    queue = QueueService(max_size=3)
    sounds.set_auto_fill_queue(True)
    assert try_autofill_empty_queue(queue, sounds) == 0

    _seed_tracks(sounds, 2, tags=["sfx"])
    sounds.set_auto_fill_tags(["missing"])
    assert try_autofill_empty_queue(queue, sounds) == 0
    assert queue.pending_count() == 0


def test_autofill_default_cap_fifteen(tmp_library):
    """Production default max (15) is respected by auto-fill.
    RU: Прод-дефолт max (15) соблюдается автозаполнением.
    """
    upload_dir, db_path, _ = tmp_library
    sounds = SoundManager(upload_dir=upload_dir, db_path=db_path)
    queue = QueueService()  # DEFAULT_MAX_QUEUE_SIZE
    assert queue.max_size == DEFAULT_MAX_QUEUE_SIZE
    _seed_tracks(sounds, DEFAULT_MAX_QUEUE_SIZE + 5)
    sounds.set_auto_fill_queue(True)
    filled = try_autofill_empty_queue(queue, sounds, rng=random.Random(0))
    assert filled == DEFAULT_MAX_QUEUE_SIZE
    assert queue.pending_count() == DEFAULT_MAX_QUEUE_SIZE


def test_enqueue_many_single_notify_and_cap():
    """enqueue_many notifies once and stops at max_size.
    RU: enqueue_many уведомляет один раз и останавливается на max_size.
    """
    q = QueueService(max_size=3)
    calls: list[int] = []
    q.add_listener(lambda: calls.append(1))

    def track(i: int) -> dict:
        return {
            "id": f"t{i}",
            "nickname": f"T{i}",
            "filename": f"t{i}.wav",
            "path": f"/tmp/t{i}.wav",
            "url": f"/media/t{i}.wav",
            "volume": 1.0,
        }

    added = q.enqueue_many([track(i) for i in range(10)])
    assert len(added) == 3
    assert q.pending_count() == 3
    assert calls == [1]
    assert q.enqueue_many([track(99)]) == []
    assert calls == [1]


def test_settings_auto_fill_persist(sound_manager: SoundManager):
    """autoFillQueue / autoFillTags persist in SQLite settings.
    RU: autoFillQueue / autoFillTags сохраняются в SQLite settings.
    """
    snap = sound_manager.get_settings()
    assert snap["autoFillQueue"] is False
    assert snap["autoFillTags"] == []
    assert snap["defaults"]["autoFillQueue"] is False

    assert sound_manager.set_auto_fill_queue(True) is True
    assert sound_manager.set_auto_fill_tags(["SFX", "sfx", " meme "]) == ["SFX", "meme"]
    again = SoundManager(
        upload_dir=sound_manager.upload_dir,
        db_path=sound_manager.db_path,
    )
    assert again.get_auto_fill_queue() is True
    assert again.get_auto_fill_tags() == ["SFX", "meme"]


def test_api_settings_auto_fill(flask_client):
    """GET/PATCH /api/settings exposes autoFillQueue and autoFillTags.
    RU: GET/PATCH /api/settings отдаёт autoFillQueue и autoFillTags.
    """
    got = flask_client.get("/api/settings")
    assert got.status_code == 200
    body = got.get_json()
    assert body["settings"]["autoFillQueue"] is False
    assert body["settings"]["autoFillTags"] == []

    patched = flask_client.patch(
        "/api/settings",
        json={"autoFillQueue": True, "autoFillTags": ["sfx", "intro"]},
    )
    assert patched.status_code == 200
    pdata = patched.get_json()
    assert pdata["autoFillQueue"] is True
    assert pdata["autoFillTags"] == ["sfx", "intro"]
    assert pdata["settings"]["autoFillQueue"] is True
    assert pdata["settings"]["autoFillTags"] == ["sfx", "intro"]
    # Enable path reports how many were enqueued (0 here: empty library / no match).
    # RU: Путь включения сообщает сколько поставлено (0 здесь: пустая библиотека / нет match).
    assert pdata["autoFillEnqueued"] == 0

    # Snake_case aliases work too.
    # RU: Snake_case алиасы тоже работают.
    snake = flask_client.patch(
        "/api/settings",
        json={"auto_fill_queue": False, "auto_fill_tags": []},
    )
    assert snake.status_code == 200
    assert snake.get_json()["settings"]["autoFillQueue"] is False
    assert snake.get_json()["settings"]["autoFillTags"] == []


def test_api_enable_autofill_enqueues_from_library(flask_client):
    """PATCH autoFillQueue true immediately enqueues when the library has tracks.
    RU: PATCH autoFillQueue true сразу ставит треки, если в библиотеке есть треки.
    """
    import io

    up = flask_client.post(
        "/api/tracks",
        data={
            "file": (io.BytesIO(make_wav_bytes(seed="fill.wav")), "fill.wav"),
            "nickname": "FillMe",
        },
        content_type="multipart/form-data",
    )
    assert up.status_code == 201
    patched = flask_client.patch("/api/settings", json={"autoFillQueue": True})
    assert patched.status_code == 200
    body = patched.get_json()
    assert body["autoFillQueue"] is True
    assert body["autoFillEnqueued"] >= 1
    q = flask_client.get("/api/queue").get_json()
    assert len(q["queue"]) >= 1


def test_index_has_auto_fill_toggle(flask_client):
    """Index HTML exposes the auto-fill checkbox and settings wiring.
    RU: index HTML содержит checkbox автозаполнения и привязку к settings.
    """
    html = flask_client.get("/").get_data(as_text=True)
    assert 'id="auto-fill-queue"' in html
    assert "Автозаполнение очереди" in html
    assert "autoFillQueue" in html
    assert "autoFillTags" in html
    assert "syncAutoFillTagsFromFilter" in html
    assert "renderAutoFillTagsHint" in html
    assert "autoFillEnqueued" in html
