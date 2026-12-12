"""SoundManager SQLite + uploads CRUD tests.
RU: Тесты CRUD SoundManager (SQLite + uploads).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from sound_manager import SoundManagerError
from tests.helpers import make_wav_bytes


def test_add_list_and_stable_id(sound_manager, wav_file_storage):
    """Adding a track persists file + metadata and is listable by id.
    RU: Добавление трека сохраняет файл + метаданные и доступно по id в списке.
    """
    track = sound_manager.add_track(wav_file_storage("clip.wav"), nickname="Clip")
    assert track["index"] == 1
    assert track["originalName"] == "clip.wav"
    assert track["nickname"] == "Clip"
    assert track["tags"] == []
    assert track["volume"] == 1.0
    assert track["filename"].endswith(".wav")
    assert Path(track["path"]).exists()

    listed = sound_manager.list_tracks()
    assert len(listed) == 1
    assert listed[0]["id"] == track["id"]
    assert listed[0]["volume"] == 1.0


def test_add_defaults_nickname_from_stem(sound_manager, wav_file_storage):
    """Nickname defaults to the original filename stem when omitted.
    RU: Никнейм по умолчанию берётся из stem исходного имени файла.
    """
    track = sound_manager.add_track(wav_file_storage("my-sound.wav"))
    assert track["nickname"] == "my-sound"
    assert track["originalName"] == "my-sound.wav"


def test_add_with_tags(sound_manager, wav_file_storage):
    """Tags provided on add are stored and returned by get_track.
    RU: Теги при добавлении сохраняются и возвращаются через get_track.
    """
    track = sound_manager.add_track(
        wav_file_storage("tagged.wav"),
        nickname="Tagged",
        tags=["sfx", "meme"],
    )
    assert track["tags"] == ["sfx", "meme"]
    fetched = sound_manager.get_track(track["id"])
    assert fetched is not None
    assert fetched["tags"] == ["sfx", "meme"]


def test_rename_nickname_keeps_file_id(sound_manager, sample_track):
    """Rename changes display name only; id/filename/path stay stable.
    RU: Rename меняет только отображаемое имя; id/filename/path остаются.
    """
    old_id = sample_track["id"]
    old_filename = sample_track["filename"]
    old_path = Path(sample_track["path"])

    renamed = sound_manager.rename_track(old_id, "New Nick")
    assert renamed["id"] == old_id
    assert renamed["filename"] == old_filename
    assert renamed["nickname"] == "New Nick"
    assert renamed["title"] == "New Nick"
    assert renamed["originalName"] == sample_track["originalName"]
    assert old_path.exists()


def test_rename_empty_nickname_rejected(sound_manager, sample_track):
    """Blank nicknames are rejected with HTTP 400 semantics.
    RU: Пустые никнеймы отклоняются со статусом 400.
    """
    with pytest.raises(SoundManagerError) as exc:
        sound_manager.rename_track(sample_track["id"], "   ")
    assert exc.value.status_code == 400


def test_rename_missing_track(sound_manager):
    """Renaming an unknown id raises 404.
    RU: Rename неизвестного id даёт 404.
    """
    with pytest.raises(SoundManagerError) as exc:
        sound_manager.rename_track("missing", "Nope")
    assert exc.value.status_code == 404


def test_update_tags(sound_manager, sample_track):
    """update_tags replaces the stored tag list.
    RU: update_tags заменяет сохранённый список тегов.
    """
    updated = sound_manager.update_tags(sample_track["id"], ["a", "b"])
    assert updated["tags"] == ["a", "b"]


def test_update_volume_clamps_and_persists(sound_manager, sample_track):
    """update_volume clamps to 0–2 and persists on get/list.
    RU: update_volume ограничивает 0–2 и сохраняется в get/list.
    """
    low = sound_manager.update_volume(sample_track["id"], -5)
    assert low["volume"] == 0.0
    high = sound_manager.update_volume(sample_track["id"], 9)
    assert high["volume"] == 2.0
    mid = sound_manager.update_volume(sample_track["id"], 1.25)
    assert mid["volume"] == pytest.approx(1.25)
    fetched = sound_manager.get_track(sample_track["id"])
    assert fetched is not None
    assert fetched["volume"] == pytest.approx(1.25)
    assert sound_manager.list_tracks()[0]["volume"] == pytest.approx(1.25)


def test_update_volume_rejects_non_numeric(sound_manager, sample_track):
    """Non-numeric volume values raise SoundManagerError 400.
    RU: Нечисловая громкость даёт SoundManagerError 400.
    """
    with pytest.raises(SoundManagerError) as exc:
        sound_manager.update_volume(sample_track["id"], "loud")
    assert exc.value.status_code == 400


def test_volume_column_migrated_for_legacy_schema(tmp_path, wav_file_storage):
    """Opening a pre-volume SQLite DB adds the volume column safely.
    RU: Открытие старой SQLite БД без volume безопасно добавляет колонку.
    """
    import sqlite3

    from sound_manager import SoundManager

    db_path = tmp_path / "legacy.db"
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir()
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE tracks (
                id TEXT PRIMARY KEY,
                idx INTEGER NOT NULL UNIQUE,
                filename TEXT NOT NULL UNIQUE,
                original_name TEXT NOT NULL,
                nickname TEXT NOT NULL,
                tags TEXT NOT NULL DEFAULT '[]',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.execute(
            """
            INSERT INTO tracks (id, idx, filename, original_name, nickname, tags)
            VALUES ('legacy1', 1, 'legacy1.wav', 'legacy.wav', 'Legacy', '[]')
            """
        )
        conn.commit()

    manager = SoundManager(upload_dir=upload_dir, db_path=db_path)
    with sqlite3.connect(db_path) as conn:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(tracks)").fetchall()}
    assert "volume" in cols

    track = manager.get_track("legacy1")
    assert track is not None
    assert track["volume"] == 1.0
    updated = manager.update_volume("legacy1", 0.5)
    assert updated["volume"] == pytest.approx(0.5)

    # New inserts still work after migration.
    # RU: Новые вставки после миграции тоже работают.
    added = manager.add_track(wav_file_storage("fresh.wav"), nickname="Fresh")
    assert added["volume"] == 1.0


def test_delete_removes_db_and_file(sound_manager, sample_track):
    """delete_track removes both the DB row and the audio file.
    RU: delete_track удаляет и строку БД, и аудиофайл.
    """
    path = Path(sample_track["path"])
    assert path.exists()
    sound_manager.delete_track(sample_track["id"])
    assert sound_manager.get_track(sample_track["id"]) is None
    assert sound_manager.list_tracks() == []
    assert not path.exists()


def test_delete_unlink_permission_error_keeps_db_row(sound_manager, sample_track, monkeypatch):
    """Bug 1 unit: busy-file unlink maps to SoundManagerError 409 and keeps the DB row.
    RU: Юнит бага 1: занятый файл при unlink → SoundManagerError 409, строка БД сохраняется.
    """
    path = Path(sample_track["path"])
    assert path.exists()
    track_id = sample_track["id"]

    def _locked_unlink(self, *args, **kwargs):
        """Simulate a Windows/FFmpeg file lock on every unlink attempt.
        RU: Симулирует блокировку файла Windows/FFmpeg на каждой попытке unlink.
        """
        raise PermissionError("file in use")

    monkeypatch.setattr(Path, "unlink", _locked_unlink)
    monkeypatch.setattr("time.sleep", lambda _s: None)

    with pytest.raises(SoundManagerError) as exc:
        sound_manager.delete_track(track_id)
    assert exc.value.status_code == 409
    assert "busy" in exc.value.message.lower()

    # DB row and on-disk file remain consistent for a later retry.
    # RU: Строка БД и файл на диске остаются согласованными для повторной попытки.
    kept = sound_manager.get_track(track_id)
    assert kept is not None
    assert kept["id"] == track_id
    assert path.exists()


def test_delete_missing(sound_manager):
    """Deleting a missing track raises 404.
    RU: Удаление отсутствующего трека даёт 404.
    """
    with pytest.raises(SoundManagerError) as exc:
        sound_manager.delete_track("nope")
    assert exc.value.status_code == 404


def test_reject_unsupported_extension(sound_manager, wav_file_storage):
    """Unsupported file extensions are rejected.
    RU: Неподдерживаемые расширения файлов отклоняются.
    """
    with pytest.raises(SoundManagerError) as exc:
        sound_manager.add_track(wav_file_storage("notes.txt"))
    assert exc.value.status_code == 400


def test_add_track_rejects_duplicate_content_hash(sound_manager, wav_file_storage):
    """Byte-identical uploads are rejected; different content with same name is allowed.
    RU: Байт-идентичные загрузки отклоняются; разный контент с тем же именем — ок.

    Uniqueness is SHA-256 of file bytes (not nickname / stored UUID filename).
    RU: Уникальность — SHA-256 байтов файла (не никнейм / не UUID filename в БД).
    """
    from sound_manager import DUPLICATE_TRACK_CODE, DUPLICATE_TRACK_ERROR_RU

    first = sound_manager.add_track(
        wav_file_storage("boom.wav", seed="same-audio"),
        nickname="Boom",
    )
    assert first["contentHash"]
    assert len(sound_manager.list_tracks()) == 1

    with pytest.raises(SoundManagerError) as exc:
        sound_manager.add_track(
            wav_file_storage("other-name.wav", seed="same-audio"),
            nickname="Other",
        )
    assert exc.value.status_code == 409
    assert exc.value.code == DUPLICATE_TRACK_CODE
    assert DUPLICATE_TRACK_ERROR_RU in exc.value.message
    assert "Boom" in exc.value.message
    assert exc.value.extra["existingTrack"]["id"] == first["id"]
    # No second file / row was created.
    # RU: Вторая копия файла / строки не создана.
    assert len(sound_manager.list_tracks()) == 1
    assert len(list(Path(sound_manager.upload_dir).glob("*.wav"))) == 1

    # Same original filename but different bytes must still succeed.
    # RU: То же original filename, но другие байты — всё ещё успех.
    second = sound_manager.add_track(
        wav_file_storage("boom.wav", seed="different-audio"),
        nickname="Boom2",
    )
    assert second["id"] != first["id"]
    assert second["contentHash"] != first["contentHash"]
    assert len(sound_manager.list_tracks()) == 2


def test_content_hash_backfill_on_legacy_schema(tmp_path, wav_file_storage):
    """Opening a pre-hash DB adds content_hash and backfills from on-disk files.
    RU: Открытие БД без hash добавляет content_hash и заполняет его с диска.
    """
    import hashlib
    import sqlite3

    from sound_manager import SoundManager

    db_path = tmp_path / "legacy.db"
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir()
    audio = make_wav_bytes(seed="legacy-backfill")
    (upload_dir / "legacy1.wav").write_bytes(audio)
    expected = hashlib.sha256(audio).hexdigest()

    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE tracks (
                id TEXT PRIMARY KEY,
                idx INTEGER NOT NULL UNIQUE,
                filename TEXT NOT NULL UNIQUE,
                original_name TEXT NOT NULL,
                nickname TEXT NOT NULL,
                tags TEXT NOT NULL DEFAULT '[]',
                volume REAL NOT NULL DEFAULT 1.0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.execute(
            """
            INSERT INTO tracks (id, idx, filename, original_name, nickname, tags)
            VALUES ('legacy1', 1, 'legacy1.wav', 'legacy.wav', 'Legacy', '[]')
            """
        )
        conn.commit()

    manager = SoundManager(upload_dir=upload_dir, db_path=db_path)
    track = manager.get_track("legacy1")
    assert track is not None
    assert track["contentHash"] == expected

    # Re-uploading the same bytes hits the backfilled hash.
    # RU: Повторная загрузка тех же байтов попадает в backfill-hash.
    with pytest.raises(SoundManagerError) as exc:
        manager.add_track(wav_file_storage("again.wav", seed="legacy-backfill"))
    assert exc.value.status_code == 409


def test_index_increments(sound_manager, wav_file_storage):
    """Library index increments for each added track.
    RU: Индекс библиотеки увеличивается для каждого добавленного трека.
    """
    a = sound_manager.add_track(wav_file_storage("a.wav"), nickname="A")
    b = sound_manager.add_track(wav_file_storage("b.wav"), nickname="B")
    assert a["index"] == 1
    assert b["index"] == 2
    assert [t["nickname"] for t in sound_manager.list_tracks()] == ["A", "B"]


def test_list_tracks_filter_sort_and_tags(sound_manager, wav_file_storage):
    """list_tracks OR-filters by tags; sort by name/index/tag; list_all_tags unique.
    RU: list_tracks OR-фильтрует по тегам; sort name/index/tag; list_all_tags уникален.
    """
    sound_manager.add_track(
        wav_file_storage("1.wav"), nickname="Zebra", tags=["sfx", "loud"]
    )
    sound_manager.add_track(
        wav_file_storage("2.wav"), nickname="Apple", tags=["meme"]
    )
    sound_manager.add_track(
        wav_file_storage("3.wav"), nickname="Mango", tags=["sfx"]
    )

    assert sound_manager.list_all_tags() == ["loud", "meme", "sfx"]

    by_sfx = sound_manager.list_tracks(tags=["SFX"])  # case-insensitive
    assert [t["nickname"] for t in by_sfx] == ["Zebra", "Mango"]

    by_name = sound_manager.list_tracks(sort="name")
    assert [t["nickname"] for t in by_name] == ["Apple", "Mango", "Zebra"]

    by_tag = sound_manager.list_tracks(sort="tag")
    assert [t["nickname"] for t in by_tag] == ["Apple", "Mango", "Zebra"]

    none = sound_manager.list_tracks(tags=["missing"])
    assert none == []

    with pytest.raises(SoundManagerError) as exc:
        sound_manager.list_tracks(sort="bogus")
    assert exc.value.status_code == 400

    # createdAt is exposed on track dicts.
    # RU: createdAt отдаётся в словаре трека.
    assert sound_manager.list_tracks()[0].get("createdAt") is not None


def test_db_parent_dir_created_for_nested_path(tmp_path, wav_file_storage):
    """SoundManager creates missing parent dirs for a nested SQLite path (SOU-46).
    RU: SoundManager создаёт отсутствующие parent-каталоги для вложенного пути SQLite (SOU-46).
    """
    from sound_manager import SoundManager

    nested = tmp_path / "data" / "nested" / "sounddeck.db"
    assert not nested.parent.exists()
    manager = SoundManager(upload_dir=tmp_path / "uploads", db_path=nested)
    assert nested.parent.is_dir()
    assert nested.is_file()
    track = manager.add_track(wav_file_storage("nest.wav"), nickname="Nest")
    assert manager.get_track(track["id"]) is not None


def test_db_path_directory_raises_clear_error(tmp_path):
    """If db_path is a directory (Docker missing-file mount), raise SoundManagerError.
    RU: Если db_path — каталог (Docker mount отсутствующего файла) — SoundManagerError.
    """
    from sound_manager import SoundManager

    bogus = tmp_path / "sounddeck.db"
    bogus.mkdir()
    with pytest.raises(SoundManagerError) as exc:
        SoundManager(upload_dir=tmp_path / "uploads", db_path=bogus)
    assert exc.value.status_code == 500
    assert "directory" in exc.value.message.lower()
