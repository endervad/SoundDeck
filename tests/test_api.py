"""Flask API tests via test client (no Discord token).
RU: Тесты Flask API через test client (без Discord-токена).
"""

from __future__ import annotations

import io
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from tests.helpers import make_wav_bytes


def _upload(client, filename: str = "tone.wav", nickname: str | None = "Tone", tags: str = ""):
    """POST a multipart track upload to /api/tracks.
    RU: POST multipart-загрузки трека на /api/tracks.
    """
    data = {
        "file": (io.BytesIO(make_wav_bytes()), filename),
    }
    if nickname is not None:
        data["nickname"] = nickname
    if tags:
        data["tags"] = tags
    return client.post(
        "/api/tracks",
        data=data,
        content_type="multipart/form-data",
    )


def test_index_ok(flask_client):
    """Index page loads and uses askText modal instead of window.prompt.
    RU: Главная страница открывается и использует модал askText вместо window.prompt.
    """
    res = flask_client.get("/")
    assert res.status_code == 200
    assert b"SoundDeck" in res.data
    # Rename/Tags must use in-page askText modal — window.prompt is often blocked.
    # RU: Rename/Tags должны использовать askText — window.prompt часто блокируется.
    html = res.data.decode("utf-8")
    assert "function askText" in html
    assert 'id="text-modal"' in html
    assert 'prompt("Новый никнейм"' not in html
    assert 'prompt("Теги через запятую"' not in html
    # Library sort + existing-tag filter chips (clear filter included).
    # RU: Сортировка библиотеки + чипы фильтра по существующим тегам (со сбросом).
    assert 'id="track-sort"' in html
    assert 'id="tag-filter-chips"' in html
    assert 'id="btn-clear-tag-filter"' in html
    assert "function renderTagFilterChips" in html
    assert 'params.append("tag"' in html
    assert 'params.set("sort"' in html


def test_tracks_crud_and_media(flask_client):
    """Exercise track create/list/media/rename/tags/delete via the HTTP API.
    RU: Проверяет create/list/media/rename/tags/delete треков через HTTP API.
    """
    empty = flask_client.get("/api/tracks")
    assert empty.status_code == 200
    assert empty.get_json()["tracks"] == []

    created = _upload(flask_client, nickname="Alpha", tags="one, two")
    assert created.status_code == 201
    body = created.get_json()
    assert body["ok"] is True
    track = body["track"]
    assert track["nickname"] == "Alpha"
    assert track["tags"] == ["one", "two"]
    assert track["volume"] == 1.0
    track_id = track["id"]

    listed = flask_client.get("/api/tracks").get_json()["tracks"]
    assert len(listed) == 1
    assert listed[0]["volume"] == 1.0

    media = flask_client.get(track["url"])
    assert media.status_code == 200
    assert len(media.data) > 0
    media.close()

    renamed = flask_client.patch(
        f"/api/tracks/{track_id}",
        json={"nickname": "Beta"},
    )
    assert renamed.status_code == 200
    assert renamed.get_json()["track"]["nickname"] == "Beta"
    assert renamed.get_json()["track"]["id"] == track_id
    assert renamed.get_json()["track"]["filename"] == track["filename"]
    assert renamed.get_json()["track"]["tags"] == ["one", "two"]
    assert renamed.get_json()["track"]["volume"] == 1.0

    tagged = flask_client.patch(
        f"/api/tracks/{track_id}",
        json={"tags": ["sfx", "meme"]},
    )
    assert tagged.status_code == 200
    assert tagged.get_json()["track"]["tags"] == ["sfx", "meme"]
    assert tagged.get_json()["track"]["nickname"] == "Beta"

    volumed = flask_client.patch(
        f"/api/tracks/{track_id}",
        json={"volume": 1.5},
    )
    assert volumed.status_code == 200
    assert volumed.get_json()["track"]["volume"] == pytest.approx(1.5)
    assert volumed.get_json()["track"]["nickname"] == "Beta"

    clamped = flask_client.patch(
        f"/api/tracks/{track_id}",
        json={"volume": 99},
    )
    assert clamped.status_code == 200
    assert clamped.get_json()["track"]["volume"] == 2.0

    both = flask_client.patch(
        f"/api/tracks/{track_id}",
        json={"nickname": "Gamma", "tags": "intro, outro", "volume": 0.25},
    )
    assert both.status_code == 200
    assert both.get_json()["track"]["nickname"] == "Gamma"
    assert both.get_json()["track"]["tags"] == ["intro", "outro"]
    assert both.get_json()["track"]["volume"] == pytest.approx(0.25)

    cleared = flask_client.patch(
        f"/api/tracks/{track_id}",
        json={"tags": []},
    )
    assert cleared.status_code == 200
    assert cleared.get_json()["track"]["tags"] == []
    assert cleared.get_json()["track"]["volume"] == pytest.approx(0.25)

    missing_fields = flask_client.patch(f"/api/tracks/{track_id}", json={})
    assert missing_fields.status_code == 400

    deleted = flask_client.delete(f"/api/tracks/{track_id}")
    assert deleted.status_code == 200
    assert flask_client.get("/api/tracks").get_json()["tracks"] == []


def test_upload_and_update_tags(flask_client):
    """Upload with comma tags and PATCH normalized tag lists.
    RU: Загрузка с тегами через запятую и PATCH нормализованных списков тегов.
    """
    created = _upload(flask_client, nickname="Tagged", tags=" a , b,,c ")
    assert created.status_code == 201
    track = created.get_json()["track"]
    assert track["tags"] == ["a", "b", "c"]

    updated = flask_client.patch(
        f"/api/tracks/{track['id']}",
        json={"tags": ["x", " y ", "", "z"]},
    )
    assert updated.status_code == 200
    assert updated.get_json()["track"]["tags"] == ["x", "y", "z"]

    listed = flask_client.get("/api/tracks").get_json()["tracks"]
    assert listed[0]["tags"] == ["x", "y", "z"]


def test_list_tracks_filter_and_sort(flask_client):
    """GET /api/tracks supports tag OR-filter, sort modes, and availableTags.
    RU: GET /api/tracks поддерживает OR-фильтр тегов, режимы sort и availableTags.
    """
    _upload(flask_client, filename="a.wav", nickname="Charlie", tags="sfx, intro")
    _upload(flask_client, filename="b.wav", nickname="Alpha", tags="meme")
    _upload(flask_client, filename="c.wav", nickname="Bravo", tags="sfx, meme")

    empty_filter = flask_client.get("/api/tracks")
    assert empty_filter.status_code == 200
    body = empty_filter.get_json()
    assert body["ok"] is True
    assert body["sort"] == "index"
    assert body["filterTags"] == []
    assert body["availableTags"] == ["intro", "meme", "sfx"]
    assert [t["nickname"] for t in body["tracks"]] == ["Charlie", "Alpha", "Bravo"]
    assert all("createdAt" in t for t in body["tracks"])

    # OR-match: sfx matches Charlie + Bravo (not Alpha-only meme).
    # RU: ИЛИ: sfx → Charlie + Bravo (не Alpha только с meme).
    by_sfx = flask_client.get("/api/tracks?tag=sfx").get_json()
    assert by_sfx["filterTags"] == ["sfx"]
    assert [t["nickname"] for t in by_sfx["tracks"]] == ["Charlie", "Bravo"]
    # availableTags stays full-library even while filtered.
    # RU: availableTags остаётся по всей библиотеке даже при фильтре.
    assert by_sfx["availableTags"] == ["intro", "meme", "sfx"]

    # Repeated / comma tags de-dupe; OR across selected.
    # RU: Повтор / теги через запятую без дублей; ИЛИ по выбранным.
    multi = flask_client.get("/api/tracks?tags=meme,sfx&tag=meme").get_json()
    assert set(multi["filterTags"]) == {"meme", "sfx"}
    assert {t["nickname"] for t in multi["tracks"]} == {"Charlie", "Alpha", "Bravo"}

    by_name = flask_client.get("/api/tracks?sort=name").get_json()
    assert by_name["sort"] == "name"
    assert [t["nickname"] for t in by_name["tracks"]] == ["Alpha", "Bravo", "Charlie"]

    by_tag = flask_client.get("/api/tracks?sort=tag").get_json()
    assert by_tag["sort"] == "tag"
    # First tag A–Z: Alpha(meme), Bravo(sfx), Charlie(sfx) — meme before sfx;
    # among sfx, Bravo before Charlie by name.
    # RU: Первый тег A–Z: Alpha(meme), Bravo(sfx), Charlie(sfx) — meme раньше sfx;
    # среди sfx Bravo раньше Charlie по имени.
    assert [t["nickname"] for t in by_tag["tracks"]] == ["Alpha", "Bravo", "Charlie"]

    by_date = flask_client.get("/api/tracks?sort=date").get_json()
    assert by_date["sort"] == "date"
    assert len(by_date["tracks"]) == 3

    # Combined: filter meme + sort name → Alpha, Bravo.
    # RU: Вместе: фильтр meme + sort name → Alpha, Bravo.
    combo = flask_client.get("/api/tracks?tag=meme&sort=name").get_json()
    assert [t["nickname"] for t in combo["tracks"]] == ["Alpha", "Bravo"]

    bad = flask_client.get("/api/tracks?sort=nope")
    assert bad.status_code == 400
    assert "sort" in bad.get_json()["error"].lower()


def test_queue_endpoints(flask_client):
    """Cover enqueue/list/remove/clear queue HTTP endpoints.
    RU: Покрывает HTTP-эндпоинты enqueue/list/remove/clear очереди.
    """
    track = _upload(flask_client).get_json()["track"]

    missing = flask_client.post("/api/queue", json={})
    assert missing.status_code == 400

    enq = flask_client.post("/api/queue", json={"trackId": track["id"]})
    assert enq.status_code == 201
    body = enq.get_json()
    item_id = body["item"]["itemId"]
    assert len(body["queue"]) == 1
    assert body["item"]["volume"] == 1.0
    # Snapshot exposes pending-only maxSize (default 15; NP excluded).
    # RU: Snapshot отдаёт maxSize только для pending (дефолт 15; NP вне лимита).
    assert body["maxSize"] == 15

    q = flask_client.get("/api/queue").get_json()
    assert q["nowPlaying"] is None
    assert q["progress"] is None
    assert q["maxSize"] == 15
    assert q["queue"][0]["itemId"] == item_id
    assert q["queue"][0]["volume"] == 1.0

    removed = flask_client.delete(f"/api/queue/{item_id}")
    assert removed.status_code == 200
    assert removed.get_json()["queue"] == []

    flask_client.post("/api/queue", json={"trackId": track["id"]})
    cleared = flask_client.post("/api/queue/clear")
    assert cleared.status_code == 200
    assert cleared.get_json()["queue"] == []


def test_queue_enqueue_rejects_when_full(flask_client):
    """POST /api/queue and /api/queue/random return 409 when pending queue is full.
    RU: POST /api/queue и /api/queue/random возвращают 409 при полной pending-очереди.

    Fills the default 15 pending slots, then asserts RU error toast text, code,
    maxSize, and that length stays 15 (now-playing is not required for the cap).
    RU: Заполняет 15 pending-слотов по умолчанию, затем проверяет RU-текст тоста,
    code, maxSize и что длина остаётся 15 (now-playing для лимита не нужен).
    """
    from queue_service import DEFAULT_MAX_QUEUE_SIZE, QUEUE_FULL_ERROR_RU

    track = _upload(flask_client).get_json()["track"]
    for _ in range(DEFAULT_MAX_QUEUE_SIZE):
        res = flask_client.post("/api/queue", json={"trackId": track["id"]})
        assert res.status_code == 201

    snap = flask_client.get("/api/queue").get_json()
    assert len(snap["queue"]) == DEFAULT_MAX_QUEUE_SIZE
    assert snap["maxSize"] == DEFAULT_MAX_QUEUE_SIZE

    full = flask_client.post("/api/queue", json={"trackId": track["id"]})
    assert full.status_code == 409
    body = full.get_json()
    assert body["ok"] is False
    assert body["error"] == QUEUE_FULL_ERROR_RU
    assert body["code"] == "queue_full"
    assert body["maxSize"] == 15
    assert len(flask_client.get("/api/queue").get_json()["queue"]) == 15

    # Random enqueue shares the same pending cap / reject payload.
    # RU: Случайный enqueue использует тот же лимит pending / тот же отказ.
    random_full = flask_client.post("/api/queue/random", json={})
    assert random_full.status_code == 409
    rbody = random_full.get_json()
    assert rbody["error"] == QUEUE_FULL_ERROR_RU
    assert rbody["code"] == "queue_full"
    assert rbody["maxSize"] == 15
    assert len(flask_client.get("/api/queue").get_json()["queue"]) == 15

    # Batch enqueue also 409s when already full (zero added).
    # RU: Пакетный enqueue тоже даёт 409, когда уже полная (0 добавлено).
    batch_full = flask_client.post(
        "/api/queue/batch",
        json={"trackIds": [track["id"]]},
    )
    assert batch_full.status_code == 409
    assert batch_full.get_json()["error"] == QUEUE_FULL_ERROR_RU
    assert batch_full.get_json()["code"] == "queue_full"


def test_queue_batch_enqueue_partial_cap(flask_client):
    """POST /api/queue/batch enqueues in order and stops at the pending cap.
    RU: POST /api/queue/batch ставит по порядку и останавливается на лимите pending.

    Partial success returns 201 with enqueued/skippedDueToCap; missing id → 404
    before any enqueue; empty trackIds → 400.
    RU: Частичный успех → 201 с enqueued/skippedDueToCap; нет id → 404 до enqueue;
    пустой trackIds → 400.
    """
    from queue_service import DEFAULT_MAX_QUEUE_SIZE

    a = _upload(flask_client, filename="a.wav", nickname="A").get_json()["track"]
    b = _upload(flask_client, filename="b.wav", nickname="B").get_json()["track"]
    c = _upload(flask_client, filename="c.wav", nickname="C").get_json()["track"]

    missing = flask_client.post("/api/queue/batch", json={})
    assert missing.status_code == 400
    assert "trackIds" in missing.get_json()["error"]

    bad = flask_client.post(
        "/api/queue/batch",
        json={"trackIds": [a["id"], "missing-id"]},
    )
    assert bad.status_code == 404
    assert flask_client.get("/api/queue").get_json()["queue"] == []

    # Fill all but one slot, then ask for three — only one should land.
    # RU: Заполняем все слоты кроме одного, просим три — встанет только один.
    for _ in range(DEFAULT_MAX_QUEUE_SIZE - 1):
        assert flask_client.post("/api/queue", json={"trackId": a["id"]}).status_code == 201

    res = flask_client.post(
        "/api/queue/batch",
        json={"trackIds": [a["id"], b["id"], c["id"]]},
    )
    assert res.status_code == 201
    body = res.get_json()
    assert body["ok"] is True
    assert body["requested"] == 3
    assert body["enqueued"] == 1
    assert body["skippedDueToCap"] == 2
    assert len(body["items"]) == 1
    assert body["items"][0]["trackId"] == a["id"]
    assert len(body["queue"]) == DEFAULT_MAX_QUEUE_SIZE
    assert body["maxSize"] == DEFAULT_MAX_QUEUE_SIZE

    # Happy path on a cleared queue: all selected ids enqueue in order (deduped).
    # RU: Happy path на очищенной очереди: все выбранные id встают по порядку (без дублей).
    flask_client.post("/api/queue/clear")
    full = flask_client.post(
        "/api/queue/batch",
        json={"trackIds": [c["id"], b["id"], c["id"], a["id"]]},
    )
    assert full.status_code == 201
    fbody = full.get_json()
    assert fbody["enqueued"] == 3
    assert fbody["requested"] == 3
    assert fbody["skippedDueToCap"] == 0
    assert [item["trackId"] for item in fbody["items"]] == [c["id"], b["id"], a["id"]]


def test_bulk_tags_add_and_replace(flask_client):
    """POST /api/tracks/bulk-tags supports add (union) and replace modes.
    RU: POST /api/tracks/bulk-tags поддерживает режимы add (объединение) и replace.

    Missing id fails closed (no partial write). Invalid mode → 400.
    RU: Нет id — fail-closed (без частичной записи). Неверный mode → 400.
    """
    a = _upload(flask_client, filename="a.wav", nickname="A", tags="sfx").get_json()["track"]
    b = _upload(flask_client, filename="b.wav", nickname="B", tags="meme").get_json()["track"]

    bad_mode = flask_client.post(
        "/api/tracks/bulk-tags",
        json={"trackIds": [a["id"]], "tags": ["x"], "mode": "merge"},
    )
    assert bad_mode.status_code == 400

    missing = flask_client.post(
        "/api/tracks/bulk-tags",
        json={"trackIds": [a["id"], "nope"], "tags": ["live"], "mode": "add"},
    )
    assert missing.status_code == 404
    listed = {t["id"]: t for t in flask_client.get("/api/tracks").get_json()["tracks"]}
    assert listed[a["id"]]["tags"] == ["sfx"]
    assert listed[b["id"]]["tags"] == ["meme"]

    added = flask_client.post(
        "/api/tracks/bulk-tags",
        json={"trackIds": [a["id"], b["id"]], "tags": ["live", "SFX"], "mode": "add"},
    )
    assert added.status_code == 200
    tracks = {t["id"]: t for t in added.get_json()["tracks"]}
    # Existing "sfx" spelling kept; "SFX" not duplicated; "live" appended.
    # RU: Старое написание "sfx" сохраняется; "SFX" не дублируется; "live" добавляется.
    assert tracks[a["id"]]["tags"] == ["sfx", "live"]
    assert tracks[b["id"]]["tags"] == ["meme", "live", "SFX"]

    replaced = flask_client.post(
        "/api/tracks/bulk-tags",
        json={"trackIds": [a["id"], b["id"]], "tags": ["pack"], "mode": "replace"},
    )
    assert replaced.status_code == 200
    assert replaced.get_json()["mode"] == "replace"
    for t in replaced.get_json()["tracks"]:
        assert t["tags"] == ["pack"]

    cleared = flask_client.post(
        "/api/tracks/bulk-tags",
        json={"trackIds": [a["id"]], "tags": [], "mode": "replace"},
    )
    assert cleared.status_code == 200
    assert cleared.get_json()["tracks"][0]["tags"] == []


def test_multi_select_ui_contract(flask_client):
    """Index exposes library multi-select bar wired to batch enqueue + bulk tags.
    RU: Главная показывает панель multi-select, связанную с batch enqueue + bulk tags.

    Contract: selection bar ids, checkbox data-act, API paths, and mode strings.
    RU: Контракт: id панели выбора, data-act checkbox, пути API и строки mode.
    """
    html = flask_client.get("/").data.decode("utf-8")
    assert 'id="selection-bar"' in html
    assert 'id="btn-enqueue-selected"' in html
    assert 'id="btn-add-tags-selected"' in html
    assert 'id="btn-replace-tags-selected"' in html
    assert 'id="btn-select-all-visible"' in html
    assert 'id="btn-clear-selection"' in html
    assert 'data-act="select"' in html
    assert "/api/queue/batch" in html
    assert "/api/tracks/bulk-tags" in html
    assert 'bulkTagsSelected("add")' in html
    assert 'bulkTagsSelected("replace")' in html
    assert "JSON.stringify({ trackIds, tags, mode })" in html
    assert "selectedTrackIds" in html
    assert "enqueueSelectedTracks" in html
    assert "bulkTagsSelected" in html
    assert "В очередь" in html
    assert "Добавить теги" in html
    assert "Заменить теги" in html


def test_queue_random_empty_library(flask_client):
    """POST /api/queue/random returns 404 when the library has no tracks.
    RU: POST /api/queue/random возвращает 404, если в библиотеке нет треков.

    Covers the empty-library guard: exact error text, no `item`, queue unchanged.
    RU: Покрывает защиту пустой библиотеки: точный текст ошибки, нет `item`, очередь без изменений.
    """
    # Preconditions: fresh test DB has zero tracks and an empty play queue.
    # RU: Предусловия: чистая тестовая БД без треков и с пустой очередью.
    assert flask_client.get("/api/tracks").get_json()["tracks"] == []
    assert flask_client.get("/api/queue").get_json()["queue"] == []

    res = flask_client.post("/api/queue/random", json={})
    assert res.status_code == 404
    body = res.get_json()
    assert body["ok"] is False
    assert body["error"] == "Library is empty"
    assert "item" not in body
    # Failed pick must not leave a phantom queue row.
    # RU: Неудачный выбор не должен оставлять фантомную строку в очереди.
    snap = flask_client.get("/api/queue").get_json()
    assert snap["queue"] == []
    assert snap["nowPlaying"] is None

    # Body-less POST is the same path the UI uses (`body: "{}"` / empty JSON).
    # RU: POST без тела — тот же путь, что использует UI (`body: "{}"` / пустой JSON).
    again = flask_client.post("/api/queue/random")
    assert again.status_code == 404
    assert again.get_json()["error"] == "Library is empty"


def test_queue_random_happy_path_single_track(flask_client):
    """Happy path: sole library track is enqueued like POST /api/queue.
    RU: Happy path: единственный трек библиотеки ставится в очередь как POST /api/queue.

    With one track, random.choice has only one option — no monkeypatch needed.
    Asserts response shape parity with a normal enqueue of the same trackId.
    RU: С одним треком у random.choice один вариант — monkeypatch не нужен.
    Проверяет совпадение формы ответа с обычным enqueue того же trackId.
    """
    track = _upload(flask_client, nickname="Solo", tags="sfx").get_json()["track"]

    random_res = flask_client.post("/api/queue/random", json={})
    assert random_res.status_code == 201
    random_body = random_res.get_json()
    assert random_body["ok"] is True
    assert random_body["nowPlaying"] is None
    assert len(random_body["queue"]) == 1

    item = random_body["item"]
    assert item["trackId"] == track["id"]
    assert item["title"] == "Solo"
    assert item["filename"] == track["filename"]
    assert item["path"] == track["path"]
    assert item["url"] == track["url"]
    assert item["volume"] == 1.0
    assert item["itemId"]
    assert random_body["queue"][0]["itemId"] == item["itemId"]

    # Clear and compare field-for-field with the normal enqueue endpoint.
    # RU: Очищаем и сравниваем поля один-к-одному с обычным эндпоинтом enqueue.
    flask_client.post("/api/queue/clear")
    normal = flask_client.post("/api/queue", json={"trackId": track["id"]})
    assert normal.status_code == 201
    normal_item = normal.get_json()["item"]
    for key in ("trackId", "title", "filename", "path", "url", "volume"):
        assert item[key] == normal_item[key]


def test_queue_random_enqueues_uniform_choice(flask_client, monkeypatch):
    """Happy path (multi): POST /api/queue/random uses random.choice(list_tracks()).
    RU: Happy path (несколько): POST /api/queue/random использует random.choice(list_tracks()).

    Monkeypatches random.choice so CI asserts the exact picked trackId/title/volume
    and that the choice sequence contains every library id.
    RU: Патчит random.choice, чтобы CI проверял точные trackId/title/volume
    и что в sequence выбора есть каждый id библиотеки.
    """
    a = _upload(flask_client, nickname="A").get_json()["track"]
    b = _upload(flask_client, nickname="B").get_json()["track"]
    ids = {a["id"], b["id"]}
    seen_seqs: list[list[str]] = []

    def _pick_second(seq):
        """Record ids passed to choice, then return the second track.
        RU: Запоминает id, переданные в choice, затем возвращает второй трек.
        """
        seen_seqs.append([t["id"] for t in seq])
        return seq[1]

    # Force the second library track so the pick is deterministic in CI.
    # RU: Фиксируем второй трек библиотеки, чтобы выбор был детерминированным в CI.
    monkeypatch.setattr("app.random.choice", _pick_second)

    res = flask_client.post("/api/queue/random", json={})
    assert res.status_code == 201
    body = res.get_json()
    assert body["ok"] is True
    item = body["item"]
    assert item["trackId"] == b["id"]
    assert item["title"] == "B"
    assert item["volume"] == 1.0
    assert item["trackId"] in ids
    assert len(body["queue"]) == 1
    assert body["queue"][0]["itemId"] == item["itemId"]
    assert body["nowPlaying"] is None
    # choice must see the full library (order follows list_tracks / idx).
    # RU: choice должен видеть всю библиотеку (порядок как у list_tracks / idx).
    assert len(seen_seqs) == 1
    assert set(seen_seqs[0]) == ids

    # A second random enqueue appends another item (same path as POST /api/queue).
    # RU: Повторный random enqueue добавляет ещё один элемент (тот же путь, что POST /api/queue).
    def _pick_first(seq):
        """Return the first track for a deterministic second enqueue.
        RU: Возвращает первый трек для детерминированного второго enqueue.
        """
        return seq[0]

    monkeypatch.setattr("app.random.choice", _pick_first)
    again = flask_client.post("/api/queue/random")
    assert again.status_code == 201
    assert len(again.get_json()["queue"]) == 2
    assert again.get_json()["queue"][1]["trackId"] == a["id"]


def test_queue_random_button_in_index(flask_client):
    """Queue panel exposes «Случайный» wired to POST /api/queue/random.
    RU: Панель очереди показывает «Случайный», привязанный к POST /api/queue/random.

    Contract: button id, RU label, EN title tooltip, fetch path, and tags from filter chips.
    RU: Контракт: id кнопки, RU-подпись, EN title, путь fetch и теги из чипов фильтра.
    """
    html = flask_client.get("/").data.decode("utf-8")
    assert 'id="btn-random"' in html
    assert "Случайный" in html
    assert 'title="Random"' in html
    assert '/api/queue/random' in html
    # Random must send selectedFilterTags when a library tag filter is active.
    # RU: Random должен слать selectedFilterTags, когда активен фильтр тегов библиотеки.
    assert "selectedFilterTags" in html
    assert 'JSON.stringify({ tags: selectedFilterTags.slice() })' in html


def test_queue_random_respects_tag_filter(flask_client, monkeypatch):
    """POST /api/queue/random OR-filters the pool by tags (JSON body or query).
    RU: POST /api/queue/random OR-фильтрует пул по тегам (JSON-тело или query).
    """
    sfx = _upload(flask_client, filename="sfx.wav", nickname="Sfx", tags="sfx").get_json()["track"]
    meme = _upload(flask_client, filename="meme.wav", nickname="Meme", tags="meme").get_json()["track"]
    both = _upload(flask_client, filename="both.wav", nickname="Both", tags="sfx, meme").get_json()["track"]

    seen: list[list[str]] = []

    def _pick_first(seq):
        """Record pool ids, return the first candidate.
        RU: Запоминает id пула, возвращает первого кандидата.
        """
        seen.append([t["id"] for t in seq])
        return seq[0]

    monkeypatch.setattr("app.random.choice", _pick_first)

    res = flask_client.post("/api/queue/random", json={"tags": ["sfx"]})
    assert res.status_code == 201
    body = res.get_json()
    assert body["filterTags"] == ["sfx"]
    assert body["item"]["trackId"] == sfx["id"]
    assert set(seen[0]) == {sfx["id"], both["id"]}

    # No match → 404 with filter-specific message (library itself is not empty).
    # RU: Нет совпадений → 404 с сообщением про фильтр (библиотека сама не пуста).
    miss = flask_client.post("/api/queue/random", json={"tags": ["missing"]})
    assert miss.status_code == 404
    assert miss.get_json()["error"] == "No tracks match the selected tags"

    # Query param path (smoke / curl): same OR filter.
    # RU: Путь через query (smoke / curl): тот же OR-фильтр.
    seen.clear()
    via_q = flask_client.post("/api/queue/random?tag=meme")
    assert via_q.status_code == 201
    assert set(seen[0]) == {meme["id"], both["id"]}
    assert via_q.get_json()["filterTags"] == ["meme"]
    assert via_q.get_json()["item"]["trackId"] == meme["id"]


def test_delete_track_removes_from_queue(flask_client):
    """Deleting a library track also removes it from the play queue.
    RU: Удаление трека библиотеки также убирает его из очереди воспроизведения.
    """
    track = _upload(flask_client).get_json()["track"]
    flask_client.post("/api/queue", json={"trackId": track["id"]})
    flask_client.delete(f"/api/tracks/{track['id']}")
    assert flask_client.get("/api/queue").get_json()["queue"] == []


def test_delete_non_current_track_does_not_release(flask_client, monkeypatch):
    """Deleting a non-current track must not abort unrelated Discord playback.
    RU: Удаление не-текущего трека не должно прерывать чужое воспроизведение Discord.
    """
    import app as app_module

    current = _upload(flask_client, nickname="Current").get_json()["track"]
    other = _upload(flask_client, nickname="Other").get_json()["track"]
    app_module.queue.set_now_playing(
        {
            "itemId": "np1",
            "trackId": current["id"],
            "title": current["nickname"],
            "filename": current["filename"],
            "path": current["path"],
        }
    )
    release = MagicMock(return_value={"ok": True})
    monkeypatch.setattr(app_module.bot, "release_current_for_delete", release)
    monkeypatch.setattr(app_module.bot, "nudge_playback", MagicMock())
    monkeypatch.setattr(
        app_module.bot,
        "status",
        MagicMock(
            return_value={
                "connected": True,
                "playing": True,
                "paused": False,
            }
        ),
    )

    res = flask_client.delete(f"/api/tracks/{other['id']}")
    assert res.status_code == 200
    assert release.call_count == 0
    assert app_module.queue.snapshot()["nowPlaying"]["trackId"] == current["id"]


def test_delete_current_playing_track_releases(flask_client, monkeypatch):
    """Deleting the currently playing track should call release_current_for_delete.
    RU: Удаление текущего играющего трека должно вызывать release_current_for_delete.
    """
    import app as app_module

    track = _upload(flask_client, nickname="Playing").get_json()["track"]
    app_module.queue.set_now_playing(
        {
            "itemId": "np1",
            "trackId": track["id"],
            "title": track["nickname"],
            "filename": track["filename"],
            "path": track["path"],
        }
    )

    def _release(track_id: str):
        """Simulate release clearing nowPlaying for the deleted id.
        RU: Симулирует release, сбрасывающий nowPlaying для удаляемого id.
        """
        app_module.queue.remove_track(track_id)
        return {"ok": True}

    release = MagicMock(side_effect=_release)
    monkeypatch.setattr(app_module.bot, "release_current_for_delete", release)
    monkeypatch.setattr(app_module.bot, "nudge_playback", MagicMock())
    monkeypatch.setattr(
        app_module.bot,
        "status",
        MagicMock(
            return_value={
                "connected": True,
                "playing": True,
                "paused": False,
            }
        ),
    )

    res = flask_client.delete(f"/api/tracks/{track['id']}")
    assert res.status_code == 200
    assert release.call_count == 1
    assert release.call_args.args[0] == track["id"]
    assert app_module.queue.snapshot()["nowPlaying"] is None


def test_delete_current_paused_track_releases(flask_client, monkeypatch):
    """Deleting the current paused track should also call release_current_for_delete.
    RU: Удаление текущего трека на паузе тоже должно вызвать release_current_for_delete.
    """
    import app as app_module

    track = _upload(flask_client, nickname="Paused").get_json()["track"]
    app_module.queue.set_now_playing(
        {
            "itemId": "np1",
            "trackId": track["id"],
            "title": track["nickname"],
            "filename": track["filename"],
            "path": track["path"],
        }
    )

    def _release(track_id: str):
        """Simulate release clearing nowPlaying for a paused current track.
        RU: Симулирует release, сбрасывающий nowPlaying для текущего трека на паузе.
        """
        app_module.queue.remove_track(track_id)
        return {"ok": True}

    release = MagicMock(side_effect=_release)
    monkeypatch.setattr(app_module.bot, "release_current_for_delete", release)
    monkeypatch.setattr(app_module.bot, "nudge_playback", MagicMock())
    monkeypatch.setattr(
        app_module.bot,
        "status",
        MagicMock(
            return_value={
                "connected": True,
                "playing": False,
                "paused": True,
            }
        ),
    )

    res = flask_client.delete(f"/api/tracks/{track['id']}")
    assert res.status_code == 200
    assert release.call_count == 1
    assert app_module.queue.snapshot()["nowPlaying"] is None


def test_delete_unlink_failure_returns_json_error(flask_client, monkeypatch):
    """Bug 1: API delete returns JSON {"ok": false, "error": ...} on PermissionError (not HTML 500).
    RU: Баг 1: API delete возвращает JSON {"ok": false, "error": ...} при PermissionError (не HTML 500).
    """
    track = _upload(flask_client, nickname="Locked").get_json()["track"]
    track_id = track["id"]

    def _locked_unlink(self, *args, **kwargs):
        """Simulate a locked audio file during API delete.
        RU: Симулирует заблокированный аудиофайл во время API delete.
        """
        raise PermissionError("file in use")

    monkeypatch.setattr(Path, "unlink", _locked_unlink)
    monkeypatch.setattr("time.sleep", lambda _s: None)

    res = flask_client.delete(f"/api/tracks/{track_id}")
    assert res.status_code == 409
    body = res.get_json()
    assert body["ok"] is False
    assert "busy" in body["error"].lower()

    listed = flask_client.get("/api/tracks").get_json()["tracks"]
    assert any(t["id"] == track_id for t in listed)
    assert Path(track["path"]).exists()


def test_delete_busy_non_current_preserves_queue(flask_client, monkeypatch):
    """Regression: unlink-before-remove for non-current tracks.

    Why: previously DELETE called queue.remove_track before sounds.delete_track.
    A busy-file PermissionError (409) left the library row but wiped queue copies,
    so the UI showed a library track that was no longer queued.

    Checks: two queued copies of T; forced busy unlink → HTTP 409 JSON; both queue
    rows still present with trackId=T; library still lists T.
    RU: Регрессия: unlink до remove для не-текущих треков.

    Зачем: раньше DELETE вызывал queue.remove_track до sounds.delete_track.
    Busy-file PermissionError (409) оставлял строку в library, но сносил копии из
    queue — в UI трек был в библиотеке, но уже не в очереди.

    Проверяет: две копии T в queue; принудительный busy unlink → HTTP 409 JSON;
    обе строки queue на месте с trackId=T; library по-прежнему содержит T.
    """
    import app as app_module

    track = _upload(flask_client, nickname="Queued").get_json()["track"]
    flask_client.post("/api/queue", json={"trackId": track["id"]})
    flask_client.post("/api/queue", json={"trackId": track["id"]})
    assert len(flask_client.get("/api/queue").get_json()["queue"]) == 2

    def _locked_unlink(self, *args, **kwargs):
        """Simulate busy unlink for a queued (non-current) track.
        RU: Симулирует busy unlink для трека в очереди (не текущего).
        """
        raise PermissionError("file in use")

    monkeypatch.setattr(Path, "unlink", _locked_unlink)
    monkeypatch.setattr("time.sleep", lambda _s: None)
    monkeypatch.setattr(app_module.bot, "nudge_playback", MagicMock())

    res = flask_client.delete(f"/api/tracks/{track['id']}")
    assert res.status_code == 409
    snap = flask_client.get("/api/queue").get_json()
    assert len(snap["queue"]) == 2
    assert all(item["trackId"] == track["id"] for item in snap["queue"])


def test_delete_idle_nowplaying_still_releases(flask_client, monkeypatch):
    """Regression: release any connected current track, not only playing/paused.

    Why: between pop_next and voice.play (or after natural end before after clears
    nowPlaying) Discord status can be connected with playing=False and paused=False
    while nowPlaying still points at T. Skipping release raced FFmpeg and skipped
    the wait-for-after path.

    Checks: nowPlaying=T, status connected+idle; DELETE calls release_current_for_delete
    once; nowPlaying cleared; HTTP 200.
    RU: Регрессия: release для любого connected current, не только playing/paused.

    Зачем: между pop_next и voice.play (или после конца трека до очистки nowPlaying в
    after) Discord может быть connected при playing=False и paused=False, пока
    nowPlaying ещё указывает на T. Пропуск release гонялся с FFmpeg и миновал wait-for-after.

    Проверяет: nowPlaying=T, status connected+idle; DELETE один раз вызывает
    release_current_for_delete; nowPlaying сброшен; HTTP 200.
    """
    import app as app_module

    track = _upload(flask_client, nickname="IdleNP").get_json()["track"]
    app_module.queue.set_now_playing(
        {
            "itemId": "np1",
            "trackId": track["id"],
            "title": track["nickname"],
            "filename": track["filename"],
            "path": track["path"],
        }
    )

    def _release(track_id: str):
        """Simulate release for an idle current track.
        RU: Симулирует release для idle текущего трека.
        """
        app_module.queue.remove_track(track_id)
        return {"ok": True}

    release = MagicMock(side_effect=_release)
    monkeypatch.setattr(app_module.bot, "release_current_for_delete", release)
    monkeypatch.setattr(app_module.bot, "nudge_playback", MagicMock())
    monkeypatch.setattr(
        app_module.bot,
        "status",
        MagicMock(
            return_value={
                "connected": True,
                "playing": False,
                "paused": False,
            }
        ),
    )

    res = flask_client.delete(f"/api/tracks/{track['id']}")
    assert res.status_code == 200
    assert release.call_count == 1
    assert app_module.queue.snapshot()["nowPlaying"] is None


def test_delete_keeps_hold_during_unlink_then_nudge_clears(flask_client, monkeypatch):
    """Regression: delete-hold spans unlink; nudge_playback clears it afterward.

    Why: if _hold_advance dropped at the end of release, a concurrent enqueue could
    re-open the same file while Flask was still unlinking → Windows 409 / play-under-delete.
    Hold must stay True through sounds.delete_track and only clear in the finally nudge.

    Checks: during delete_track, bot._hold_advance is True; after DELETE returns,
    nudge has cleared hold to False; HTTP 200.
    RU: Регрессия: delete-hold перекрывает unlink; nudge_playback снимает его после.

    Зачем: если _hold_advance сбрасывался в конце release, concurrent enqueue мог снова
    открыть тот же файл, пока Flask ещё делал unlink → Windows 409 / play-under-delete.
    Hold должен оставаться True через sounds.delete_track и сниматься только в finally-nudge.

    Проверяет: во время delete_track bot._hold_advance == True; после DELETE nudge
    снял hold в False; HTTP 200.
    """
    import app as app_module

    track = _upload(flask_client, nickname="HoldWin").get_json()["track"]
    track_id = track["id"]
    app_module.queue.set_now_playing(
        {
            "itemId": "np1",
            "trackId": track_id,
            "title": track["nickname"],
            "filename": track["filename"],
            "path": track["path"],
        }
    )

    hold_during_unlink: list[bool] = []
    real_delete = app_module.sounds.delete_track

    def _release(tid: str):
        """Simulate successful current release that leaves hold set for unlink.
        RU: Симулирует успешный release текущего с hold до unlink.
        """
        app_module.bot._hold_advance = True
        app_module.queue.remove_track(tid)
        return {"connected": True, "playing": False, "paused": False}

    def _delete(tid: str):
        """Capture hold flag at the moment unlink/delete runs.
        RU: Фиксирует hold в момент unlink/delete.
        """
        hold_during_unlink.append(app_module.bot._hold_advance)
        return real_delete(tid)

    def _nudge():
        """Clear hold the same way real nudge_playback does after unlink.
        RU: Снимает hold так же, как реальный nudge_playback после unlink.
        """
        app_module.bot._hold_advance = False

    monkeypatch.setattr(
        app_module.bot,
        "status",
        MagicMock(
            return_value={"connected": True, "playing": True, "paused": False}
        ),
    )
    monkeypatch.setattr(app_module.bot, "release_current_for_delete", _release)
    monkeypatch.setattr(app_module.sounds, "delete_track", _delete)
    monkeypatch.setattr(app_module.bot, "nudge_playback", _nudge)

    res = flask_client.delete(f"/api/tracks/{track_id}")
    assert res.status_code == 200
    assert hold_during_unlink == [True]
    assert app_module.bot._hold_advance is False


def test_delete_release_failure_fails_closed_no_unlink(flask_client, monkeypatch):
    """Release failure must return 503 and keep the library file (no unlink).
    RU: Ошибка release должна вернуть 503 и сохранить файл библиотеки (без unlink).
    """
    import app as app_module

    track = _upload(flask_client, nickname="Stuck").get_json()["track"]
    track_id = track["id"]
    app_module.queue.set_now_playing(
        {
            "itemId": "np1",
            "trackId": track_id,
            "title": track["nickname"],
            "filename": track["filename"],
            "path": track["path"],
        }
    )

    def _release(_track_id: str):
        """Simulate Discord release raising before FFmpeg releases the file.
        RU: Симулирует падение Discord release до отпускания файла FFmpeg.
        """
        raise RuntimeError("voice client hung")

    nudge = MagicMock()
    monkeypatch.setattr(
        app_module.bot,
        "status",
        MagicMock(
            return_value={"connected": True, "playing": True, "paused": False}
        ),
    )
    monkeypatch.setattr(app_module.bot, "release_current_for_delete", _release)
    monkeypatch.setattr(app_module.bot, "nudge_playback", nudge)

    res = flask_client.delete(f"/api/tracks/{track_id}")
    assert res.status_code == 503
    body = res.get_json()
    assert body["ok"] is False
    assert "release" in body["error"].lower()
    nudge.assert_not_called()

    listed = flask_client.get("/api/tracks").get_json()["tracks"]
    assert any(t["id"] == track_id for t in listed)
    assert Path(track["path"]).exists()
    # nowPlaying left for the client to retry after a successful release later.
    # RU: nowPlaying остаётся — клиент может повторить после успешного release.
    assert app_module.queue.snapshot()["nowPlaying"]["trackId"] == track_id


def test_delete_nudge_after_release_even_if_unlink_busy(flask_client, monkeypatch):
    """After successful release, nudge must run even when unlink returns 409.
    RU: После успешного release nudge должен вызваться даже если unlink вернул 409.

    Prevents remaining queue items from staying idle after playback was stopped.
    RU: Не даёт оставшимся элементам очереди зависнуть после остановки playback.
    """
    import app as app_module

    track = _upload(flask_client, nickname="Busy").get_json()["track"]
    track_id = track["id"]
    app_module.queue.set_now_playing(
        {
            "itemId": "np1",
            "trackId": track_id,
            "title": track["nickname"],
            "filename": track["filename"],
            "path": track["path"],
        }
    )

    order: list[str] = []

    def _release(tid: str):
        """Record release and clear queue/nowPlaying for the deleted id.
        RU: Фиксирует release и очищает очередь/nowPlaying для удаляемого id.
        """
        order.append("release")
        app_module.queue.remove_track(tid)
        return {"connected": True, "playing": False, "paused": False}

    def _locked_unlink(self, *args, **kwargs):
        """Keep the file locked so delete_track raises SoundManagerError 409.
        RU: Держит файл заблокированным, чтобы delete_track бросил SoundManagerError 409.
        """
        order.append("unlink")
        raise PermissionError("file in use")

    def _nudge():
        """Record nudge that must still run after the busy unlink failure.
        RU: Фиксирует nudge, который всё равно должен выполниться после busy unlink.
        """
        order.append("nudge")

    monkeypatch.setattr(Path, "unlink", _locked_unlink)
    monkeypatch.setattr("time.sleep", lambda _s: None)
    monkeypatch.setattr(
        app_module.bot,
        "status",
        MagicMock(
            return_value={"connected": True, "playing": True, "paused": False}
        ),
    )
    monkeypatch.setattr(app_module.bot, "release_current_for_delete", _release)
    monkeypatch.setattr(app_module.bot, "nudge_playback", _nudge)

    res = flask_client.delete(f"/api/tracks/{track_id}")
    assert res.status_code == 409
    body = res.get_json()
    assert body["ok"] is False
    assert "busy" in body["error"].lower()
    assert order == ["release", "unlink", "unlink", "nudge"]  # retry then nudge
    assert Path(track["path"]).exists()
    listed = flask_client.get("/api/tracks").get_json()["tracks"]
    assert any(t["id"] == track_id for t in listed)


def test_rename_updates_queue_and_now_playing_titles(flask_client):
    """Bug 3: renaming a track refreshes title snapshots in queue and nowPlaying.
    RU: Баг 3: переименование трека обновляет снимки title в очереди и nowPlaying.
    """
    import app as app_module

    track = _upload(flask_client, nickname="OldName").get_json()["track"]
    flask_client.post("/api/queue", json={"trackId": track["id"]})
    app_module.queue.set_now_playing(
        {
            "itemId": "np1",
            "trackId": track["id"],
            "title": "OldName",
            "filename": track["filename"],
            "path": track["path"],
            "volume": 1.0,
        }
    )

    renamed = flask_client.patch(
        f"/api/tracks/{track['id']}",
        json={"nickname": "NewName"},
    )
    assert renamed.status_code == 200
    assert renamed.get_json()["track"]["nickname"] == "NewName"

    snap = flask_client.get("/api/queue").get_json()
    assert snap["nowPlaying"]["title"] == "NewName"
    assert snap["queue"][0]["title"] == "NewName"


def test_patch_volume_updates_queue_snapshot(flask_client):
    """PATCH volume refreshes volume on queued items and library track.
    RU: PATCH volume обновляет громкость у элементов очереди и трека библиотеки.
    """
    track = _upload(flask_client, nickname="Loud").get_json()["track"]
    flask_client.post("/api/queue", json={"trackId": track["id"]})

    patched = flask_client.patch(
        f"/api/tracks/{track['id']}",
        json={"volume": 1.75},
    )
    assert patched.status_code == 200
    assert patched.get_json()["track"]["volume"] == pytest.approx(1.75)

    snap = flask_client.get("/api/queue").get_json()
    assert snap["queue"][0]["volume"] == pytest.approx(1.75)
    listed = flask_client.get("/api/tracks").get_json()["tracks"]
    assert listed[0]["volume"] == pytest.approx(1.75)


def test_delete_current_track_releases_before_unlink(flask_client, monkeypatch):
    """Bug 4: deleting the current track must release (wait) before sounds.delete_track.
    RU: Баг 4: удаление текущего трека должно сделать release (с ожиданием) до delete_track.
    """
    import app as app_module

    track = _upload(flask_client, nickname="Playing").get_json()["track"]
    app_module.queue.set_now_playing(
        {
            "itemId": "np1",
            "trackId": track["id"],
            "title": track["nickname"],
            "filename": track["filename"],
            "path": track["path"],
        }
    )

    order: list[str] = []
    real_delete = app_module.sounds.delete_track

    def _release(track_id: str):
        """Record release ordering relative to delete_track and clear queue.
        RU: Фиксирует порядок release относительно delete_track и очищает очередь.
        """
        order.append("release")
        app_module.queue.remove_track(track_id)
        return {"connected": True, "playing": False, "paused": False}

    def _delete(track_id: str):
        """Wrap delete_track to record ordering relative to release.
        RU: Оборачивает delete_track, чтобы зафиксировать порядок относительно release.
        """
        order.append("delete")
        return real_delete(track_id)

    def _nudge():
        """Record post-unlink playback nudge.
        RU: Фиксирует nudge воспроизведения после unlink.
        """
        order.append("nudge")

    monkeypatch.setattr(
        app_module.bot,
        "status",
        MagicMock(
            return_value={
                "connected": True,
                "playing": True,
                "paused": False,
            }
        ),
    )
    monkeypatch.setattr(app_module.bot, "release_current_for_delete", _release)
    monkeypatch.setattr(app_module.bot, "nudge_playback", _nudge)
    monkeypatch.setattr(app_module.sounds, "delete_track", _delete)

    res = flask_client.delete(f"/api/tracks/{track['id']}")
    assert res.status_code == 200
    assert order == ["release", "delete", "nudge"]
    assert flask_client.get("/api/queue").get_json()["nowPlaying"] is None


def test_discord_status_without_token(flask_client):
    """Discord status reports disabled when no token is configured.
    RU: Статус Discord показывает disabled без настроенного токена.
    """
    res = flask_client.get("/api/discord/status")
    assert res.status_code == 200
    data = res.get_json()
    assert data["ok"] is True
    assert data["discord"]["enabled"] is False
    assert data["discord"]["connected"] is False
    assert data["discord"]["ready"] is False
    # Idle: both top-level and discord.progress stay null for pollers.
    # RU: Idle: и top-level, и discord.progress остаются null для опроса.
    assert data["progress"] is None
    assert data["discord"]["progress"] is None


def test_queue_and_discord_status_expose_now_playing_progress(flask_client, monkeypatch):
    """Queue + Discord status APIs expose elapsed/total once timing is stamped.
    RU: API очереди и Discord status отдают elapsed/total после штампа тайминга.
    """
    import app as app_module

    track = _upload(flask_client).get_json()["track"]
    app_module.queue.set_now_playing(
        {
            "itemId": "i1",
            "trackId": track["id"],
            "title": track["nickname"] or track["title"],
            "filename": track["filename"],
            "path": track["path"],
            "url": track["url"],
            "volume": 1.0,
        }
    )
    fixed_now = 1_700_000_050.0
    monkeypatch.setattr("queue_service.time.time", lambda: fixed_now)
    assert app_module.queue.set_now_playing_timing(
        duration_sec=200.0,
        started_at=fixed_now - 33.0,
    )

    q = flask_client.get("/api/queue").get_json()
    assert q["nowPlaying"]["elapsedSec"] == pytest.approx(33.0)
    assert q["nowPlaying"]["durationSec"] == 200.0
    assert q["progress"]["elapsedSec"] == pytest.approx(33.0)
    assert q["progress"]["durationSec"] == 200.0
    assert q["progress"]["trackId"] == track["id"]

    status = flask_client.get("/api/discord/status").get_json()
    assert status["progress"]["durationSec"] == 200.0
    assert status["discord"]["progress"]["elapsedSec"] == pytest.approx(33.0)


def test_discord_guilds_empty_without_token(flask_client):
    """Guild list is empty when the bot is disabled.
    RU: Список серверов пуст, когда бот выключен.
    """
    res = flask_client.get("/api/discord/guilds")
    assert res.status_code == 200
    assert res.get_json()["guilds"] == []


def test_discord_join_without_token(flask_client):
    """Join fails with a clear error when DISCORD_TOKEN is missing.
    RU: Join падает с понятной ошибкой, если нет DISCORD_TOKEN.
    """
    res = flask_client.post(
        "/api/discord/join",
        json={"guildId": "1", "channelId": "2"},
    )
    assert res.status_code == 400
    assert "DISCORD_TOKEN" in res.get_json()["error"]


def test_queue_skip_stop_without_token(flask_client):
    """Skip/stop return 400 when Discord bot is disabled.
    RU: Skip/stop возвращают 400, когда Discord-бот выключен.
    """
    skip = flask_client.post("/api/queue/skip")
    assert skip.status_code == 400
    stop = flask_client.post("/api/queue/stop")
    assert stop.status_code == 400


def test_leave_without_token_ok(flask_client):
    """Leave short-circuits cleanly when the bot is disabled / has no loop.
    RU: Leave корректно завершается, когда бот выключен / нет loop.
    """
    # leave() short-circuits when bot disabled / no loop.
    # RU: leave() коротко замыкается без бота / без loop.
    res = flask_client.post("/api/discord/leave")
    assert res.status_code == 200
    assert res.get_json()["discord"]["enabled"] is False
