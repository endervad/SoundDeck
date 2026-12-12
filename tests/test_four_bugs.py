"""Dedicated regression tests for SoundDeck delete/playback bugfixes.
RU: Отдельные регрессионные тесты багфиксов delete/playback SoundDeck.

Bugs covered:
1. PermissionError on unlink → JSON {"ok": false, "error": ...} (not HTML 500)
2. Invalid DISCORD_GUILD_ID / DISCORD_VOICE_CHANNEL_ID must not crash create_app
3. Rename updates in-memory queue / nowPlaying titles
4. Delete current track: release (wait for FFmpeg/after) before unlink
5. Non-current busy unlink must preserve queue rows (unlink before remove_track)
6. Idle nowPlaying (connected, not playing/paused) still calls release
7. Delete hold stays through unlink; nudge clears it

RU: Покрытые баги:
1. PermissionError при unlink → JSON {"ok": false, "error": ...} (не HTML 500)
2. Некорректные DISCORD_GUILD_ID / DISCORD_VOICE_CHANNEL_ID не роняют create_app
3. Rename обновляет title в памяти у queue / nowPlaying
4. Удаление текущего трека: release (ожидание FFmpeg/after) до unlink
5. Busy unlink не-текущего сохраняет queue (unlink до remove_track)
6. Idle nowPlaying (connected, не playing/paused) всё равно вызывает release
7. Delete-hold держится через unlink; nudge его снимает
"""

from __future__ import annotations

import io
from pathlib import Path
from unittest.mock import MagicMock

from tests.helpers import make_wav_bytes


def _upload(client, filename: str = "tone.wav", nickname: str | None = "Tone"):
    """POST a multipart library track for bug-regression fixtures.
    RU: POST multipart-трека библиотеки для фикстур регрессии багов.
    """
    data = {"file": (io.BytesIO(make_wav_bytes(seed=filename)), filename)}
    if nickname is not None:
        data["nickname"] = nickname
    return client.post(
        "/api/tracks",
        data=data,
        content_type="multipart/form-data",
    )


def _now_playing_item(track: dict, item_id: str = "np-bug"):
    """Build a minimal nowPlaying snapshot dict for a library track.
    RU: Собирает минимальный снимок nowPlaying для трека библиотеки.
    """
    return {
        "itemId": item_id,
        "trackId": track["id"],
        "title": track.get("nickname") or track.get("title") or track["id"],
        "filename": track["filename"],
        "path": track["path"],
    }


# --- Bug 1: PermissionError → structured JSON error ---------------------------------


def test_bug1_permission_error_delete_returns_json_not_html(flask_client, monkeypatch):
    """Bug 1: busy-file unlink must yield JSON {"ok": false, "error": ...}, never HTML 500.
    RU: Баг 1: занятый файл при unlink даёт JSON {"ok": false, "error": ...}, не HTML 500.

    Asserts status 409, application/json Content-Type, ok=false, and no HTML body.
    RU: Проверяет статус 409, Content-Type application/json, ok=false и отсутствие HTML.
    """
    track = _upload(flask_client, nickname="Locked").get_json()["track"]
    track_id = track["id"]

    def _locked_unlink(self, *args, **kwargs):
        """Simulate a persistent Windows/FFmpeg file lock on every unlink.
        RU: Симулирует стойкую блокировку файла Windows/FFmpeg на каждом unlink.
        """
        raise PermissionError("file in use")

    monkeypatch.setattr(Path, "unlink", _locked_unlink)
    monkeypatch.setattr("time.sleep", lambda _s: None)

    res = flask_client.delete(f"/api/tracks/{track_id}")

    assert res.status_code == 409
    assert "application/json" in (res.content_type or "")
    raw = res.get_data(as_text=True).lower()
    assert "<html" not in raw
    assert "<!doctype" not in raw

    body = res.get_json()
    assert body == {
        "ok": False,
        "error": body["error"],
    }
    assert body["ok"] is False
    assert isinstance(body["error"], str) and body["error"]
    assert "busy" in body["error"].lower()

    # Library stays consistent so the client can retry after stop.
    # RU: Библиотека остаётся согласованной, чтобы клиент мог повторить после stop.
    listed = flask_client.get("/api/tracks").get_json()["tracks"]
    assert any(t["id"] == track_id for t in listed)
    assert Path(track["path"]).exists()


# --- Bug 2: invalid Discord env must not crash create_app -----------------------------


def test_bug2_invalid_discord_env_does_not_crash_create_app(tmp_path, monkeypatch):
    """Bug 2: non-numeric DISCORD_* IDs must not raise in create_app; app still serves.
    RU: Баг 2: нечисловые DISCORD_* ID не должны ронять create_app; приложение отвечает.

    Asserts defaults become None and /api/tracks returns JSON after boot.
    RU: Проверяет, что defaults → None и /api/tracks после старта отдаёт JSON.
    """
    import app as app_module

    monkeypatch.setenv("DISCORD_GUILD_ID", "abc")
    monkeypatch.setenv("DISCORD_VOICE_CHANNEL_ID", "not-a-number")

    flask_app = app_module.create_app(
        upload_dir=tmp_path / "uploads",
        db_path=tmp_path / "sounddeck.db",
        start_bot=False,
    )
    assert flask_app is not None
    assert app_module.bot.default_guild_id is None
    assert app_module.bot.default_channel_id is None

    client = flask_app.test_client()
    res = client.get("/api/tracks")
    assert res.status_code == 200
    body = res.get_json()
    assert body["ok"] is True
    assert body["tracks"] == []


def test_bug2_optional_int_rejects_non_numeric_discord_values():
    """Bug 2 helper: _optional_int treats invalid Discord env strings as unset (None).
    RU: Хелпер бага 2: _optional_int трактует некорректные Discord env-строки как unset (None).
    """
    from bot import _optional_int

    assert _optional_int("abc") is None
    assert _optional_int("12.5") is None
    assert _optional_int("guild-1") is None
    assert _optional_int("42") == 42


# --- Bug 3: rename refreshes queue / nowPlaying titles --------------------------------


def test_bug3_rename_updates_queue_and_now_playing_titles(flask_client):
    """Bug 3: PATCH nickname refreshes matching queue and nowPlaying title snapshots.
    RU: Баг 3: PATCH nickname обновляет снимки title в очереди и nowPlaying.

    Asserts /api/queue shows the new name for both nowPlaying and queued copies.
    RU: Проверяет, что /api/queue показывает новое имя и в nowPlaying, и в очереди.
    """
    import app as app_module

    track = _upload(flask_client, nickname="OldName").get_json()["track"]
    flask_client.post("/api/queue", json={"trackId": track["id"]})
    app_module.queue.set_now_playing(_now_playing_item(track, "np1"))

    renamed = flask_client.patch(
        f"/api/tracks/{track['id']}",
        json={"nickname": "NewName"},
    )
    assert renamed.status_code == 200
    assert renamed.get_json()["track"]["nickname"] == "NewName"

    snap = flask_client.get("/api/queue").get_json()
    assert snap["ok"] is True
    assert snap["nowPlaying"]["trackId"] == track["id"]
    assert snap["nowPlaying"]["title"] == "NewName"
    assert snap["queue"][0]["trackId"] == track["id"]
    assert snap["queue"][0]["title"] == "NewName"


def test_bug3_tags_only_patch_keeps_queue_titles(flask_client):
    """Bug 3 edge: tags-only PATCH must not wipe existing queue/nowPlaying titles.
    RU: Край бага 3: PATCH только тегов не должен затирать title в очереди/nowPlaying.
    """
    import app as app_module

    track = _upload(flask_client, nickname="KeepMe").get_json()["track"]
    flask_client.post("/api/queue", json={"trackId": track["id"]})
    app_module.queue.set_now_playing(_now_playing_item(track, "np1"))

    tagged = flask_client.patch(
        f"/api/tracks/{track['id']}",
        json={"tags": ["live", "fx"]},
    )
    assert tagged.status_code == 200
    assert tagged.get_json()["track"]["tags"] == ["live", "fx"]

    snap = flask_client.get("/api/queue").get_json()
    assert snap["nowPlaying"]["title"] == "KeepMe"
    assert snap["queue"][0]["title"] == "KeepMe"


def test_bug3_update_track_title_notifies_listeners(queue_service):
    """Bug 3 unit: update_track_title updates snapshots and notifies queue listeners.
    RU: Юнит бага 3: update_track_title обновляет снимки и уведомляет слушателей очереди.
    """
    from queue_service import QueueService

    assert isinstance(queue_service, QueueService)
    queue_service.enqueue(
        {
            "id": "t1",
            "nickname": "Old",
            "filename": "t1.wav",
            "path": "/tmp/t1.wav",
            "url": "/media/t1.wav",
        }
    )
    queue_service.pop_next()
    calls: list[int] = []
    queue_service.add_listener(lambda: calls.append(1))

    count = queue_service.update_track_title("t1", "New")
    assert count == 1
    assert queue_service.snapshot()["nowPlaying"]["title"] == "New"
    assert calls == [1]


# --- Bug 4: release (wait for after) before unlink when deleting current track --------


def test_bug4_delete_current_playing_releases_before_unlink(flask_client, monkeypatch):
    """Bug 4: deleting the current playing track releases before delete_track/unlink.
    RU: Баг 4: удаление текущего играющего трека делает release до delete_track/unlink.

    Asserts call order is ["release", "delete", "nudge"] while Discord reports playing.
    RU: Проверяет порядок ["release", "delete", "nudge"], пока Discord сообщает playing.
    """
    import app as app_module

    track = _upload(flask_client, nickname="Playing").get_json()["track"]
    app_module.queue.set_now_playing(_now_playing_item(track))

    order: list[str] = []
    real_delete = app_module.sounds.delete_track

    def _release(track_id: str):
        """Record release before library delete and drop queue entries.
        RU: Фиксирует release до удаления из библиотеки и чистит очередь.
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
        """Record post-unlink nudge.
        RU: Фиксирует nudge после unlink.
        """
        order.append("nudge")

    monkeypatch.setattr(
        app_module.bot,
        "status",
        MagicMock(
            return_value={"connected": True, "playing": True, "paused": False}
        ),
    )
    monkeypatch.setattr(app_module.bot, "release_current_for_delete", _release)
    monkeypatch.setattr(app_module.bot, "nudge_playback", _nudge)
    monkeypatch.setattr(app_module.sounds, "delete_track", _delete)

    res = flask_client.delete(f"/api/tracks/{track['id']}")
    assert res.status_code == 200
    assert order == ["release", "delete", "nudge"]
    assert flask_client.get("/api/queue").get_json()["nowPlaying"] is None


def test_bug4_delete_current_paused_releases_before_unlink(flask_client, monkeypatch):
    """Bug 4: deleting the current paused track also releases before unlink.
    RU: Баг 4: удаление текущего трека на паузе тоже делает release до unlink.

    Asserts release precedes delete when Discord reports paused (not playing).
    RU: Проверяет, что release идёт до delete, когда Discord сообщает paused (не playing).
    """
    import app as app_module

    track = _upload(flask_client, nickname="Paused").get_json()["track"]
    app_module.queue.set_now_playing(_now_playing_item(track))

    order: list[str] = []
    real_delete = app_module.sounds.delete_track

    def _release(track_id: str):
        """Record release for a paused current track.
        RU: Фиксирует release для текущего трека на паузе.
        """
        order.append("release")
        app_module.queue.remove_track(track_id)
        return {"connected": True, "playing": False, "paused": False}

    def _delete(track_id: str):
        """Wrap delete_track after paused-track release.
        RU: Оборачивает delete_track после release для трека на паузе.
        """
        order.append("delete")
        return real_delete(track_id)

    monkeypatch.setattr(
        app_module.bot,
        "status",
        MagicMock(
            return_value={"connected": True, "playing": False, "paused": True}
        ),
    )
    monkeypatch.setattr(app_module.bot, "release_current_for_delete", _release)
    monkeypatch.setattr(app_module.bot, "nudge_playback", MagicMock())
    monkeypatch.setattr(app_module.sounds, "delete_track", _delete)

    res = flask_client.delete(f"/api/tracks/{track['id']}")
    assert res.status_code == 200
    assert order == ["release", "delete"]


def test_bug4_release_unlocks_file_so_unlink_succeeds(flask_client, monkeypatch):
    """Bug 4: release first unlocks a Discord hold so the subsequent unlink can succeed.
    RU: Баг 4: сначала release снимает захват Discord, поэтому последующий unlink успешен.

    Unlink raises PermissionError until release runs, then delete returns 200.
    RU: Unlink бросает PermissionError, пока не выполнен release; затем delete → 200.
    """
    import app as app_module

    track = _upload(flask_client, nickname="Held").get_json()["track"]
    track_id = track["id"]
    app_module.queue.set_now_playing(_now_playing_item(track))

    held = {"by_discord": True}
    order: list[str] = []
    real_unlink = Path.unlink

    def _release(tid: str):
        """Release the simulated Discord/FFmpeg file hold, then record release.
        RU: Отпускает симулированный захват Discord/FFmpeg и фиксирует release.
        """
        order.append("release")
        held["by_discord"] = False
        app_module.queue.remove_track(tid)
        return {"connected": True, "playing": False, "paused": False}

    def _unlink(self, *args, **kwargs):
        """Fail while Discord holds the file; succeed after release unlocked it.
        RU: Падает, пока Discord держит файл; успех после того, как release отпустил его.
        """
        order.append("unlink")
        if held["by_discord"]:
            raise PermissionError("file in use")
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", _unlink)
    monkeypatch.setattr("time.sleep", lambda _s: None)
    monkeypatch.setattr(
        app_module.bot,
        "status",
        MagicMock(
            return_value={"connected": True, "playing": True, "paused": False}
        ),
    )
    monkeypatch.setattr(app_module.bot, "release_current_for_delete", _release)
    monkeypatch.setattr(app_module.bot, "nudge_playback", MagicMock())

    res = flask_client.delete(f"/api/tracks/{track_id}")
    assert res.status_code == 200
    assert res.get_json()["ok"] is True
    assert order[0] == "release"
    assert "unlink" in order
    assert order.index("release") < order.index("unlink")
    assert flask_client.get("/api/tracks").get_json()["tracks"] == []
    assert not Path(track["path"]).exists()


def test_bug4_release_failure_fails_closed_keeps_file(flask_client, monkeypatch):
    """Bug 4 follow-up: release error must not proceed to unlink (503 JSON).
    RU: Дополнение бага 4: ошибка release не должна доходить до unlink (503 JSON).
    """
    import app as app_module

    track = _upload(flask_client, nickname="Stuck").get_json()["track"]
    track_id = track["id"]
    app_module.queue.set_now_playing(_now_playing_item(track))

    monkeypatch.setattr(
        app_module.bot,
        "status",
        MagicMock(
            return_value={"connected": True, "playing": True, "paused": False}
        ),
    )
    monkeypatch.setattr(
        app_module.bot,
        "release_current_for_delete",
        MagicMock(side_effect=RuntimeError("hang")),
    )
    nudge = MagicMock()
    monkeypatch.setattr(app_module.bot, "nudge_playback", nudge)

    res = flask_client.delete(f"/api/tracks/{track_id}")
    assert res.status_code == 503
    assert res.get_json()["ok"] is False
    nudge.assert_not_called()
    assert Path(track["path"]).exists()
    assert any(
        t["id"] == track_id
        for t in flask_client.get("/api/tracks").get_json()["tracks"]
    )


def test_bug4_nudge_runs_when_unlink_busy_after_release(flask_client, monkeypatch):
    """Bug 4 follow-up: nudge after release even when unlink is still busy (409).
    RU: Дополнение бага 4: nudge после release даже если unlink ещё занят (409).
    """
    import app as app_module

    track = _upload(flask_client, nickname="Busy").get_json()["track"]
    track_id = track["id"]
    app_module.queue.set_now_playing(_now_playing_item(track))

    order: list[str] = []

    def _release(tid: str):
        """Record release then clear queue state for the id.
        RU: Фиксирует release и очищает состояние очереди для id.
        """
        order.append("release")
        app_module.queue.remove_track(tid)
        return {"connected": True, "playing": False, "paused": False}

    def _locked_unlink(self, *args, **kwargs):
        """Fail unlink to force 409 after release already stopped playback.
        RU: Ломает unlink, чтобы получить 409 после того, как release уже остановил playback.
        """
        order.append("unlink")
        raise PermissionError("file in use")

    def _nudge():
        """Record nudge that must follow the busy unlink failure.
        RU: Фиксирует nudge, который должен идти после ошибки busy unlink.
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
    assert res.get_json()["ok"] is False
    assert order[0] == "release"
    assert "nudge" in order
    assert order.index("release") < order.index("nudge")
    assert Path(track["path"]).exists()


# --- Bug 5+: queue preserve / idle release / hold-through-unlink -----------------------


def test_bug5_busy_non_current_delete_preserves_queue(flask_client, monkeypatch):
    """Bug 5 regression: non-current busy unlink must not desync queue vs library.

    Why / Зачем: remove_track-before-unlink dropped queue rows on 409 while the DB
    row remained — UI/library and Discord queue disagreed.
    Checks / Проверяет: 2 queued copies survive HTTP 409; track still in library.
    RU: Регрессия бага 5: busy unlink не-текущего не рассинхронизирует queue и library.
    """
    import app as app_module

    track = _upload(flask_client, nickname="Queued").get_json()["track"]
    flask_client.post("/api/queue", json={"trackId": track["id"]})
    flask_client.post("/api/queue", json={"trackId": track["id"]})

    def _locked_unlink(self, *args, **kwargs):
        """Force busy-file 409 without releasing a current track.
        RU: Форсирует busy-file 409 без release текущего трека.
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
    assert any(
        t["id"] == track["id"]
        for t in flask_client.get("/api/tracks").get_json()["tracks"]
    )


def test_bug6_idle_nowplaying_still_releases_before_unlink(flask_client, monkeypatch):
    """Bug 6 regression: idle nowPlaying (connected, not playing/paused) still releases.

    Why / Зачем: gating release on playing|paused skipped the FFmpeg wait in the
    between-tracks window and raced unlink.
    Checks / Проверяет: call order is ["release", "delete"] with idle Discord status.
    RU: Регрессия бага 6: idle nowPlaying (connected, не playing/paused) всё равно release.
    """
    import app as app_module

    track = _upload(flask_client, nickname="IdleNP").get_json()["track"]
    app_module.queue.set_now_playing(_now_playing_item(track))

    order: list[str] = []
    real_delete = app_module.sounds.delete_track

    def _release(tid: str):
        """Record idle-current release ordering.
        RU: Фиксирует порядок release для idle current.
        """
        order.append("release")
        app_module.queue.remove_track(tid)
        return {"connected": True, "playing": False, "paused": False}

    def _delete(tid: str):
        """Record delete after idle release.
        RU: Фиксирует delete после idle release.
        """
        order.append("delete")
        return real_delete(tid)

    monkeypatch.setattr(
        app_module.bot,
        "status",
        MagicMock(
            return_value={"connected": True, "playing": False, "paused": False}
        ),
    )
    monkeypatch.setattr(app_module.bot, "release_current_for_delete", _release)
    monkeypatch.setattr(app_module.bot, "nudge_playback", MagicMock())
    monkeypatch.setattr(app_module.sounds, "delete_track", _delete)

    res = flask_client.delete(f"/api/tracks/{track['id']}")
    assert res.status_code == 200
    assert order == ["release", "delete"]


def test_bug7_hold_stays_through_unlink_until_nudge(flask_client, monkeypatch):
    """Bug 7 regression: hold spans unlink; nudge is what clears it.

    Why / Зачем: clearing hold at end of release opened a re-pump window before
    unlink finished (same file busy / play-under-delete).
    Checks / Проверяет: hold True inside delete_track; False after nudge in finally.
    RU: Регрессия бага 7: hold перекрывает unlink; снимает его именно nudge.
    """
    import app as app_module

    track = _upload(flask_client, nickname="Hold").get_json()["track"]
    track_id = track["id"]
    app_module.queue.set_now_playing(_now_playing_item(track))

    hold_during_unlink: list[bool] = []
    real_delete = app_module.sounds.delete_track

    def _release(tid: str):
        """Leave hold set after release, matching bot._release_current_for_delete.
        RU: Оставляет hold после release, как bot._release_current_for_delete.
        """
        app_module.bot._hold_advance = True
        app_module.queue.remove_track(tid)
        return {"connected": True, "playing": False, "paused": False}

    def _delete(tid: str):
        """Observe hold while unlink runs.
        RU: Наблюдает hold, пока идёт unlink.
        """
        hold_during_unlink.append(bool(app_module.bot._hold_advance))
        return real_delete(tid)

    def _nudge():
        """Clear hold as nudge_playback does after unlink.
        RU: Снимает hold, как nudge_playback после unlink.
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
