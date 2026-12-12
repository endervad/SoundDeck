"""Shared pytest fixtures — hermetic temp DB/uploads, no Discord token.
RU: Общие фикстуры pytest — временные DB/uploads, без Discord-токена.
"""

from __future__ import annotations

import io
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from werkzeug.datastructures import FileStorage

from tests.helpers import make_wav_bytes


@pytest.fixture(autouse=True)
def _clear_discord_env(monkeypatch):
    """Ensure Discord env vars are unset for hermetic offline tests.
    RU: Гарантирует отсутствие Discord env-переменных для офлайн-тестов.
    """
    for key in (
        "DISCORD_TOKEN",
        "DISCORD_GUILD_ID",
        "DISCORD_VOICE_CHANNEL_ID",
    ):
        monkeypatch.delenv(key, raising=False)


@pytest.fixture(autouse=True)
def _mock_discord_client(monkeypatch):
    """Never construct a real discord.Client during tests.
    RU: Не создавать реальный discord.Client в тестах.

    Supports @client.event so bot handlers bind like discord.py.
    RU: Поддерживает @client.event, чтобы хендлеры бота вешались как в discord.py.
    """
    fake = MagicMock(name="DiscordClient")
    fake.user = None
    fake.guilds = []

    def event(coro):
        """Bind an event coroutine onto the fake client (discord.py Client.event).
        RU: Вешает event-корутину на фейковый клиент (как Client.event в discord.py).
        """
        setattr(fake, coro.__name__, coro)
        return coro

    fake.event = event

    def _factory(*_args, **_kwargs):
        """Return the shared fake Discord client instance.
        RU: Возвращает общий фейковый экземпляр Discord-клиента.
        """
        return fake

    monkeypatch.setattr("discord.Client", _factory)
    monkeypatch.setattr("bot.discord.Client", _factory)
    return fake


@pytest.fixture
def tmp_library(tmp_path: Path):
    """Provide isolated upload_dir + db_path + backgrounds_dir under pytest tmp_path.
    RU: Даёт изолированные upload_dir + db_path + backgrounds_dir под tmp_path pytest.
    """
    upload_dir = tmp_path / "uploads"
    backgrounds_dir = tmp_path / "backgrounds"
    db_path = tmp_path / "sounddeck.db"
    upload_dir.mkdir()
    backgrounds_dir.mkdir()
    return upload_dir, db_path, backgrounds_dir


@pytest.fixture
def sound_manager(tmp_library):
    """SoundManager bound to the temporary library paths.
    RU: SoundManager, привязанный к временным путям библиотеки.
    """
    from sound_manager import SoundManager

    upload_dir, db_path, _backgrounds_dir = tmp_library
    return SoundManager(upload_dir=upload_dir, db_path=db_path)


@pytest.fixture
def queue_service():
    """Fresh in-memory QueueService instance.
    RU: Свежий экземпляр QueueService в памяти.
    """
    from queue_service import QueueService

    return QueueService()


@pytest.fixture
def wav_bytes():
    """Raw WAV bytes used by upload fixtures (default seed).
    RU: Сырые байты WAV для фикстур загрузки (seed по умолчанию).
    """
    return make_wav_bytes(seed="default")


@pytest.fixture
def wav_file_storage():
    """Factory that builds Werkzeug FileStorage WAV uploads.
    RU: Фабрика Werkzeug FileStorage для WAV-загрузок.

    Each filename gets distinct audio bytes so multi-track tests do not trip
    content-hash duplicate detection (SOU-51).
    RU: Каждое имя файла даёт свои байты аудио, чтобы мульти-трек тесты не
    спотыкались о детект дублей по content-hash (SOU-51).
    """

    def _factory(filename: str = "tone.wav", *, seed: str | None = None) -> FileStorage:
        """Create a FileStorage; ``seed`` defaults to ``filename`` for unique content.
        RU: Создаёт FileStorage; ``seed`` по умолчанию = ``filename`` для уникального контента.
        """
        return FileStorage(
            stream=io.BytesIO(make_wav_bytes(seed=seed if seed is not None else filename)),
            filename=filename,
            content_type="audio/wav",
        )

    return _factory


@pytest.fixture
def sample_track(sound_manager, wav_file_storage):
    """Pre-inserted library track for rename/tags/delete tests.
    RU: Заранее вставленный трек библиотеки для тестов rename/tags/delete.
    """
    return sound_manager.add_track(
        wav_file_storage("hello.wav"),
        nickname="Hello",
        tags=["demo", "test"],
    )


@pytest.fixture
def flask_client(tmp_library):
    """Flask test client bound to temp upload/db/backgrounds; Discord bot not started.
    RU: Flask test client на временных upload/db/backgrounds; Discord-бот не запускается.
    """
    import app as app_module

    upload_dir, db_path, backgrounds_dir = tmp_library
    flask_app = app_module.create_app(
        upload_dir=upload_dir,
        db_path=db_path,
        backgrounds_dir=backgrounds_dir,
        start_bot=False,
    )
    flask_app.config["TESTING"] = True
    return flask_app.test_client()
