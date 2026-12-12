"""SoundDeck local UI + JSON API. Flask thread + Discord asyncio bot in one process.
RU: Локальный UI и JSON API SoundDeck. Поток Flask + asyncio-бот Discord в одном процессе.
"""

from __future__ import annotations

import atexit
import logging
import os
import random
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask, jsonify, render_template, request, send_from_directory

from bot import DiscordBotService
from queue_service import QueueFullError, QueueService
from sound_manager import SoundManager, SoundManagerError

load_dotenv()

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("sounddeck")

BASE_DIR = Path(__file__).resolve().parent
# Local defaults live under data/ (aligned with Docker ./data → /data).
# RU: Локальные defaults под data/ (как Docker ./data → /data).
DATA_DIR = BASE_DIR / "data"

# Module-level handles rebound by create_app() / tests.
# RU: Модульные хендлы, которые create_app()/тесты переназначают.
UPLOAD_DIR = DATA_DIR / "uploads"
BACKGROUNDS_DIR = DATA_DIR / "backgrounds"
DB_PATH = DATA_DIR / "sounddeck.db"
# Allowed background extensions → MIME (case-insensitive listing/serve).
# RU: Разрешённые расширения фонов → MIME (список/отдача без учёта регистра).
BACKGROUND_MIME_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
}
BACKGROUND_EXTENSIONS = frozenset(BACKGROUND_MIME_TYPES)
sounds: SoundManager
queue: QueueService
bot: DiscordBotService
app: Flask


def list_background_files(directory: Path | None = None) -> list[str]:
    """Return sorted allowed image basenames from the backgrounds folder.
    RU: Возвращает отсортированные имена разрешённых картинок из папки фонов.

    Missing or empty directory → []. Unsupported extensions are ignored.
    RU: Нет папки или она пуста → []. Неподдерживаемые расширения игнорируются.
    """
    root = Path(directory) if directory is not None else BACKGROUNDS_DIR
    if not root.is_dir():
        return []
    names: list[str] = []
    for path in root.iterdir():
        if path.is_file() and path.suffix.lower() in BACKGROUND_EXTENSIONS:
            names.append(path.name)
    return sorted(names, key=str.casefold)


def create_app(
    *,
    upload_dir: str | Path | None = None,
    db_path: str | Path | None = None,
    backgrounds_dir: str | Path | None = None,
    start_bot: bool = False,
) -> Flask:
    """Build (or rebuild) the Flask app and shared services.
    RU: Собирает (или пересобирает) Flask-приложение и общие сервисы.

    Tests pass temporary upload/db/backgrounds paths. Production defaults: data/ under BASE_DIR.
    RU: В тестах — временные пути upload/db/backgrounds; в проде — defaults под BASE_DIR/data/.
    """
    global UPLOAD_DIR, BACKGROUNDS_DIR, DB_PATH, sounds, queue, bot, app

    # Explicit args win; else SOUNDDECK_* env (Docker mounts); else data/ under BASE_DIR.
    # RU: Явные args важнее; иначе SOUNDDECK_* env (Docker); иначе data/ под BASE_DIR.
    UPLOAD_DIR = Path(
        upload_dir
        if upload_dir is not None
        else (os.getenv("SOUNDDECK_UPLOAD_DIR") or DATA_DIR / "uploads")
    )
    BACKGROUNDS_DIR = Path(
        backgrounds_dir
        if backgrounds_dir is not None
        else (os.getenv("SOUNDDECK_BACKGROUNDS_DIR") or DATA_DIR / "backgrounds")
    )
    DB_PATH = Path(
        db_path
        if db_path is not None
        else (os.getenv("SOUNDDECK_DB_PATH") or DATA_DIR / "sounddeck.db")
    )
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    # Backgrounds dir is optional; create so users have a place to drop images.
    # RU: Папка фонов необязательна; создаём, чтобы было куда класть картинки.
    BACKGROUNDS_DIR.mkdir(parents=True, exist_ok=True)
    # Parent of the DB file (e.g. /data when DB is /data/sounddeck.db) — SOU-46.
    # RU: Родитель файла БД (напр. /data при БД /data/sounddeck.db) — SOU-46.
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)

    flask_app = Flask(__name__)
    flask_app.config["MAX_CONTENT_LENGTH"] = 50 * 1024 * 1024

    sounds = SoundManager(upload_dir=UPLOAD_DIR, db_path=DB_PATH)
    queue = QueueService()
    bot = DiscordBotService(queue=queue, sounds=sounds)

    _register_routes(flask_app)

    if start_bot:
        bot.start()

    app = flask_app
    return flask_app


def _error(message: str, status: int = 400, **extra):
    """Return a JSON error payload with the given HTTP status.
    RU: Возвращает JSON с ошибкой и указанным HTTP-статусом.

    Optional ``extra`` keys (e.g. code/maxSize) are merged into the body.
    RU: Опциональные ключи ``extra`` (например code/maxSize) попадают в тело.
    """
    payload = {"ok": False, "error": message, **extra}
    return jsonify(payload), status


def _queue_full_response(exc: QueueFullError):
    """JSON 409 when pending queue is at the size cap (enqueue rejected).
    RU: JSON 409, когда ожидающая очередь на лимите (enqueue отклонён).

    ``error`` is the RU toast string; EN equivalent: "Queue is full (max N)".
    RU: ``error`` — RU-строка для тоста; EN: "Queue is full (max N)".
    """
    return _error(
        exc.message,
        409,
        code="queue_full",
        maxSize=exc.max_size,
    )


def _parse_tags(raw) -> list[str]:
    """Normalize tags from a comma-separated string or JSON list.
    RU: Нормализует теги из строки через запятую или JSON-списка.
    """
    if raw is None:
        return []
    if isinstance(raw, list):
        return [str(t).strip() for t in raw if str(t).strip()]
    if isinstance(raw, str):
        return [t.strip() for t in raw.split(",") if t.strip()]
    raise SoundManagerError("tags must be a list or comma-separated string", 400)


def _parse_track_ids(raw) -> list[str]:
    """Normalize track ids from a JSON list or comma-separated string.
    RU: Нормализует id треков из JSON-списка или строки через запятую.

    De-dupes while preserving first-seen order (multi-select can send repeats).
    RU: Убирает дубли, сохраняя порядок первого вхождения (multi-select может слать повторы).
    """
    if raw is None:
        return []
    if isinstance(raw, list):
        values = [str(t).strip() for t in raw if str(t).strip()]
    elif isinstance(raw, str):
        values = [t.strip() for t in raw.split(",") if t.strip()]
    else:
        raise SoundManagerError("trackIds must be a list or comma-separated string", 400)
    seen: set[str] = set()
    unique: list[str] = []
    for track_id in values:
        if track_id in seen:
            continue
        seen.add(track_id)
        unique.append(track_id)
    return unique


def _parse_bool(raw, default: bool = False) -> bool:
    """Parse a form/JSON truthy flag (1/true/yes/on).
    RU: Парсит truthy-флаг из form/JSON (1/true/yes/on).

    Used for multipart autoLoudness on POST /api/tracks (unchecked → omitted → default).
    RU: Для multipart autoLoudness на POST /api/tracks (снятый checkbox → нет поля → default).
    """
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


def _register_routes(flask_app: Flask) -> None:
    """Attach HTTP routes and error handlers to the Flask app.
    RU: Вешает HTTP-маршруты и обработчики ошибок на Flask-приложение.
    """

    @flask_app.errorhandler(SoundManagerError)
    def handle_sound_error(exc: SoundManagerError):
        """Map SoundManagerError to a JSON HTTP error response.
        RU: Преобразует SoundManagerError в JSON HTTP-ответ с ошибкой.
        """
        return _error(exc.message, exc.status_code)

    @flask_app.errorhandler(QueueFullError)
    def handle_queue_full(exc: QueueFullError):
        """Map QueueFullError to HTTP 409 with RU error + maxSize.
        RU: Преобразует QueueFullError в HTTP 409 с RU-ошибкой и maxSize.
        """
        return _queue_full_response(exc)

    @flask_app.get("/")
    def index():
        """Serve the main soundboard HTML page.
        RU: Отдаёт главную HTML-страницу саундборда.
        """
        return render_template("index.html")

    @flask_app.get("/api/tracks")
    def api_list_tracks():
        """List library tracks as JSON; optional tag filter + sort query params.

        Query:
          - tags / tag: comma-separated or repeated; OR-match (any selected tag)
          - sort: index | name | date | tag (default index)

        Response also includes `availableTags` (unique tags in the full library)
        so the UI can render filter chips even while a filter is active.

        RU: Список треков библиотеки в JSON; опциональный фильтр тегов + сортировка.
        Query:
          - tags / tag: через запятую или повтором; ИЛИ (любой выбранный тег)
          - sort: index | name | date | tag (по умолчанию index)
        В ответе также `availableTags` (уникальные теги всей библиотеки),
        чтобы UI рисовал чипы фильтра даже при активном фильтре.
        """
        raw_tags: list[str] = []
        # Support ?tags=a,b and repeated ?tag=a&tag=b
        # RU: Поддержка ?tags=a,b и повторов ?tag=a&tag=b
        for key in ("tags", "tag"):
            values = request.args.getlist(key)
            for value in values:
                raw_tags.extend(_parse_tags(value))
        # De-dupe while preserving order for stable tests/UI.
        # RU: Убираем дубли, сохраняя порядок для стабильных тестов/UI.
        seen: set[str] = set()
        filter_tags: list[str] = []
        for tag in raw_tags:
            fold = tag.casefold()
            if fold not in seen:
                seen.add(fold)
                filter_tags.append(tag)

        sort = (request.args.get("sort") or SoundManager.SORT_INDEX).strip().lower()
        tracks = sounds.list_tracks(tags=filter_tags or None, sort=sort)
        return jsonify(
            {
                "ok": True,
                "tracks": tracks,
                "availableTags": sounds.list_all_tags(),
                "sort": sort,
                "filterTags": filter_tags,
            }
        )

    @flask_app.post("/api/tracks")
    def api_add_track():
        """Upload a new audio file (optional nickname/tags/autoLoudness).
        RU: Загружает новый аудиофайл (никнейм/теги/autoLoudness необязательны).

        autoLoudness measures FFmpeg loudnorm input_i and sets track.volume to
        the global target LUFS without re-encoding the file.
        RU: autoLoudness меряет FFmpeg loudnorm input_i и ставит track.volume под
        глобальный target LUFS без перекодирования файла.
        """
        file = request.files.get("file")
        nickname = request.form.get("nickname")
        tags = _parse_tags(request.form.get("tags", ""))
        auto_raw = request.form.get("autoLoudness")
        if auto_raw is None:
            auto_raw = request.form.get("auto_loudness")
        auto_loudness = _parse_bool(auto_raw, default=False)
        track = sounds.add_track(
            file,
            nickname=nickname,
            tags=tags,
            auto_loudness=auto_loudness,
        )
        return jsonify({"ok": True, "track": track}), 201

    @flask_app.post("/api/tracks/bulk-tags")
    def api_bulk_tags():
        """Bulk add or replace tags on many library tracks (SOU-33 multi-select).
        RU: Пакетно добавить или заменить теги у многих треков (multi-select SOU-33).

        JSON body:
          - trackIds (or track_ids): non-empty list of library ids
          - tags: list or comma string (may be empty for replace→clear)
          - mode: ``add`` (union merge) or ``replace`` (default; set exact list)

        Missing id → 404 with no writes. Returns updated ``tracks`` in request order.
        RU: Нет id → 404 без записи. Возвращает обновлённые ``tracks`` в порядке запроса.
        """
        data = request.get_json(silent=True) or {}
        track_ids = _parse_track_ids(data.get("trackIds", data.get("track_ids")))
        if not track_ids:
            return _error("trackIds is required")
        if "tags" not in data:
            return _error("tags is required")
        mode = data.get("mode", "replace")
        tags = _parse_tags(data.get("tags"))
        updated = sounds.update_tags_bulk(track_ids, tags, mode=str(mode))
        return jsonify({"ok": True, "tracks": updated, "mode": str(mode).strip().lower() or "replace"})

    @flask_app.get("/api/settings")
    def api_get_settings():
        """Return global app settings (LUFS, background rotate, auto-fill).
        RU: Возвращает глобальные настройки (LUFS, смена фонов, автозаполнение).
        """
        return jsonify({"ok": True, "settings": sounds.get_settings()})

    @flask_app.patch("/api/settings")
    def api_patch_settings():
        """Update settings: LUFS, background rotate, and/or auto-fill queue.
        RU: Обновляет настройки: LUFS, смену фонов и/или автозаполнение очереди.

        Changing the LUFS target alone does not recompute existing track volumes —
        use POST /api/settings/recompute-volumes for that.
        Auto-fill (``autoFillQueue`` / ``autoFillTags``) controls stall-time refill
        of an empty pending queue up to the queue max (see SOU-32).
        RU: Смена цели LUFS сама по себе не пересчитывает volume существующих треков —
        для этого POST /api/settings/recompute-volumes.
        Автозаполнение (``autoFillQueue`` / ``autoFillTags``) управляет дозаполнением
        пустой pending-очереди при простое до лимита очереди (SOU-32).
        """
        data = request.get_json(silent=True) or {}
        has_lufs = "targetLufs" in data or "target_lufs" in data
        has_rotate = (
            "backgroundRotateSeconds" in data or "background_rotate_seconds" in data
        )
        has_auto_fill = "autoFillQueue" in data or "auto_fill_queue" in data
        has_auto_tags = "autoFillTags" in data or "auto_fill_tags" in data
        if not has_lufs and not has_rotate and not has_auto_fill and not has_auto_tags:
            return _error(
                "targetLufs, backgroundRotateSeconds, autoFillQueue, "
                "or autoFillTags is required",
            )
        payload: dict = {"ok": True, "settings": None}
        if has_lufs:
            raw = data.get("targetLufs", data.get("target_lufs"))
            payload["targetLufs"] = sounds.set_target_lufs(raw)
        if has_rotate:
            raw_rotate = data.get(
                "backgroundRotateSeconds",
                data.get("background_rotate_seconds"),
            )
            payload["backgroundRotateSeconds"] = sounds.set_background_rotate_seconds(
                raw_rotate
            )
        if has_auto_fill:
            raw_fill = data.get("autoFillQueue", data.get("auto_fill_queue"))
            payload["autoFillQueue"] = sounds.set_auto_fill_queue(raw_fill)
        if has_auto_tags:
            raw_tags = data.get("autoFillTags", data.get("auto_fill_tags"))
            payload["autoFillTags"] = sounds.set_auto_fill_tags(raw_tags)
        # Enabling auto-fill (or changing its tags while on) must refill now — do not
        # wait for the next idle stall / queue notify (SOU-45).
        # RU: Включение auto-fill (или смена тегов при вкл) дозаполняет сейчас — не ждать
        # следующего idle stall / notify очереди (SOU-45).
        fill_now = payload.get("autoFillQueue") is True or (
            has_auto_tags and sounds.get_auto_fill_queue()
        )
        if fill_now:
            try:
                payload["autoFillEnqueued"] = bot.request_autofill()
            except Exception:  # noqa: BLE001
                # Settings already persisted; playback wake is best-effort.
                # RU: Settings уже сохранены; пробуждение playback — best-effort.
                payload["autoFillEnqueued"] = 0
        payload["settings"] = sounds.get_settings()
        return jsonify(payload)

    @flask_app.post("/api/settings/recompute-volumes")
    def api_recompute_volumes():
        """Remeasure all library tracks and set volume toward the global LUFS target.
        RU: Переизмеряет все треки библиотеки и ставит volume под глобальную цель LUFS.

        Body is unused (target comes from settings). Response includes updated/failed/
        unchanged counts plus a fresh tracks list for the UI.
        Refreshes queue/nowPlaying volume snapshots for every updated trackId so
        the next Discord play picks up the new gain without re-enqueue.
        Files are not re-encoded.
        RU: Тело запроса не нужно (цель из settings). В ответе — updated/failed/
        unchanged и свежий список tracks для UI.
        Обновляет снимки volume в очереди/nowPlaying для каждого изменённого trackId,
        чтобы следующий Discord play взял новый gain без повторного enqueue.
        Файлы не перекодируются.
        """
        result = sounds.recompute_all_volumes()
        # Keep in-memory queue snapshots aligned with the rewritten library volumes.
        # RU: Держим снимки очереди в памяти в синхроне с переписанными volume библиотеки.
        for item in result.get("updated") or []:
            track_id = item.get("id")
            if track_id is not None:
                queue.update_track_volume(track_id, item["volume"])
        return jsonify({"ok": True, **result, "tracks": sounds.list_tracks()})

    @flask_app.patch("/api/tracks/<track_id>")
    def api_update_track(track_id: str):
        """Update track nickname, tags, and/or volume via JSON body.
        RU: Обновляет никнейм, теги и/или громкость трека через JSON-тело.

        Nickname changes also refresh matching queue/nowPlaying title snapshots.
        Volume changes refresh volume snapshots on queued/nowPlaying items.
        RU: Смена никнейма также обновляет снимки title в очереди/nowPlaying.
        Смена громкости обновляет снимки volume у элементов очереди/nowPlaying.
        """
        data = request.get_json(silent=True) or {}
        if "nickname" not in data and "tags" not in data and "volume" not in data:
            return _error("nickname, tags, or volume is required")
        track = None
        if "nickname" in data:
            track = sounds.rename_track(track_id, data.get("nickname"))
            queue.update_track_title(
                track_id,
                track.get("nickname") or track.get("title") or track_id,
            )
        if "tags" in data:
            track = sounds.update_tags(track_id, _parse_tags(data.get("tags")))
        if "volume" in data:
            track = sounds.update_volume(track_id, data.get("volume"))
            queue.update_track_volume(track_id, track["volume"])
        return jsonify({"ok": True, "track": track})

    @flask_app.delete("/api/tracks/<track_id>")
    def api_delete_track(track_id: str):
        """Delete a track from library/queue; wait for FFmpeg release before unlink.
        RU: Удаляет трек из библиотеки/очереди; ждёт отпускания FFmpeg до unlink.

        When current and Discord is connected: release (stop without advancing, wait for after),
        then unlink, then nudge (nudge also clears delete hold). Release on any current id while
        connected — not only playing/paused — so idle nowPlaying gaps still wait for FFmpeg.
        Non-current: unlink first, then remove from queue (409 keeps queue entries). Release
        failure fails closed (no unlink). After a successful release, nudge still runs even if
        unlink returns 409 so remaining queue items start.
        RU: Если текущий и Discord подключён: release (stop без продвижения, ждать after),
        затем unlink, затем nudge (nudge также снимает delete-hold). Release для любого текущего
        id при connected — не только playing/paused — чтобы idle nowPlaying тоже ждал FFmpeg.
        Не-текущий: сначала unlink, потом remove из очереди (409 сохраняет queue). Ошибка
        release — fail-closed (без unlink). После успешного release nudge всё равно вызывается
        даже при 409 на unlink, чтобы стартовали остальные.
        """
        # Capture before release/remove clears nowPlaying for this id.
        # RU: Запоминаем до того, как release/remove сбросят nowPlaying для этого id.
        now = queue.snapshot().get("nowPlaying")
        was_current = bool(now and now.get("trackId") == track_id)

        released = False
        should_nudge = False
        try:
            if was_current and bot.status().get("connected"):
                try:
                    bot.release_current_for_delete(track_id)
                    released = True
                    # Playback stopped / queue cleared for this id — wake remaining items
                    # even if the subsequent unlink fails (busy file → 409).
                    # RU: Playback остановлен / очередь очищена для id — будим остальные
                    # даже если последующий unlink упадёт (занятый файл → 409).
                    should_nudge = True
                except Exception:  # noqa: BLE001
                    logger.exception("Release before delete failed")
                    return _error(
                        "Failed to release track from playback; try again",
                        503,
                    )

            # Unlink before dropping non-released queue rows so a busy-file 409 keeps queue state.
            # RU: Unlink до очистки queue (без release), чтобы busy-file 409 сохранил состояние очереди.
            track = sounds.delete_track(track_id)
            if not released:
                queue.remove_track(track_id)
            should_nudge = True
            return jsonify({"ok": True, "track": track})
        finally:
            # Safe to advance once released and/or unlinked / gone from the queue.
            # RU: Можно продвигать очередь после release и/или unlink / очистки очереди.
            if should_nudge:
                try:
                    bot.nudge_playback()
                except Exception:  # noqa: BLE001
                    logger.exception("Nudge after delete failed")

    @flask_app.get("/media/<path:filename>")
    def media(filename: str):
        """Serve an uploaded audio file for browser preview.
        RU: Отдаёт загруженный аудиофайл для превью в браузере.
        """
        return send_from_directory(UPLOAD_DIR, filename)

    @flask_app.get("/api/backgrounds")
    def api_list_backgrounds():
        """List user-supplied backgrounds for the rotating UI layer.
        RU: Список пользовательских фонов для вращающегося слоя UI.

        Empty / missing folder → `{ok:true, backgrounds:[]}`.
        Allowed: `.jpg`/`.jpeg`/`.png`/`.webp`/`.gif`.
        RU: Пустая/отсутствующая папка → `{ok:true, backgrounds:[]}`.
        Разрешено: `.jpg`/`.jpeg`/`.png`/`.webp`/`.gif`.
        """
        names = list_background_files(BACKGROUNDS_DIR)
        return jsonify(
            {
                "ok": True,
                "backgrounds": [
                    {"name": name, "url": f"/backgrounds/{name}"} for name in names
                ],
            }
        )

    @flask_app.get("/backgrounds/<path:filename>")
    def serve_background(filename: str):
        """Serve one allowed image from the backgrounds folder with correct MIME.
        RU: Отдаёт одну разрешённую картинку из папки фонов с верным MIME.

        Unsupported extension or missing → 404. Path is constrained to BACKGROUNDS_DIR.
        RU: Неподдерживаемое расширение или нет файла → 404. Путь ограничен BACKGROUNDS_DIR.
        """
        # Reject unsupported extensions before send_from_directory.
        # RU: Отклоняем неподдерживаемые расширения до send_from_directory.
        suffix = Path(filename).suffix.lower()
        mime = BACKGROUND_MIME_TYPES.get(suffix)
        if mime is None:
            return _error(
                "Only .jpg / .jpeg / .png / .webp / .gif backgrounds are served",
                404,
            )
        return send_from_directory(BACKGROUNDS_DIR, filename, mimetype=mime)

    @flask_app.get("/api/queue")
    def api_queue():
        """Return the current Discord play queue snapshot.
        RU: Возвращает снимок текущей очереди воспроизведения Discord.
        """
        return jsonify({"ok": True, **queue.snapshot()})

    @flask_app.post("/api/queue")
    def api_enqueue():
        """Enqueue a library track for Discord playback.
        RU: Ставит трек из библиотеки в очередь Discord.

        Pending queue is capped (default 15; now-playing excluded). Full → 409
        with RU ``error`` «Очередь заполнена (макс. N)» (toast via UI ``api()``).
        RU: Ожидающая очередь ограничена (по умолчанию 15; now-playing не в лимите).
        Полная → 409 с RU ``error`` «Очередь заполнена (макс. N)» (тост через UI ``api()``).
        """
        data = request.get_json(silent=True) or {}
        track_id = data.get("trackId") or data.get("track_id")
        if not track_id:
            return _error("trackId is required")
        track = sounds.get_track(track_id)
        if track is None:
            return _error("Track not found", 404)
        try:
            item = queue.enqueue(track)
        except QueueFullError as exc:
            return _queue_full_response(exc)
        # Queue listener kicks Discord playback when the bot is already in a VC.
        # RU: Слушатель очереди запускает воспроизведение, если бот уже в голосовом канале.
        return jsonify({"ok": True, "item": item, **queue.snapshot()}), 201

    @flask_app.post("/api/queue/batch")
    def api_enqueue_batch():
        """Enqueue many library tracks in order (SOU-33 multi-select).
        RU: Ставит много треков библиотеки в очередь по порядку (multi-select SOU-33).

        JSON ``trackIds`` / ``track_ids`` (list or comma string). Resolves all ids
        first (missing → 404, nothing enqueued). Then ``enqueue_many`` under one lock
        until the pending cap; fills as many as fit (partial success is OK).

        Already full with zero added → same 409 as single enqueue. One notify for
        the whole batch so Discord pump does not wake N times.

        RU: JSON ``trackIds`` / ``track_ids`` (список или строка через запятую).
        Сначала резолвит все id (нет → 404, ничего не ставит). Затем ``enqueue_many``
        под одним lock до лимита pending; сколько влезло — столько и ставит (частичный
        успех ок). Уже полная и 0 добавлено → тот же 409, что одиночный enqueue.
        Один notify на весь batch — Discord pump не будится N раз.
        """
        data = request.get_json(silent=True) or {}
        track_ids = _parse_track_ids(data.get("trackIds", data.get("track_ids")))
        if not track_ids:
            return _error("trackIds is required")
        # Resolve every id before mutating the queue (fail closed on bad ids).
        # RU: Резолвим каждый id до изменения очереди (fail-closed при плохих id).
        tracks: list[dict] = []
        for track_id in track_ids:
            track = sounds.get_track(track_id)
            if track is None:
                return _error(f"Track not found: {track_id}", 404)
            tracks.append(track)
        items = queue.enqueue_many(tracks)
        requested = len(tracks)
        enqueued = len(items)
        skipped = requested - enqueued
        if enqueued == 0:
            # Same reject payload as POST /api/queue when pending is already full.
            # RU: Тот же отказ, что POST /api/queue, когда pending уже полная.
            return _queue_full_response(QueueFullError(max_size=queue.max_size))
        return jsonify(
            {
                "ok": True,
                "items": items,
                "enqueued": enqueued,
                "requested": requested,
                "skippedDueToCap": skipped,
                **queue.snapshot(),
            }
        ), 201

    @flask_app.post("/api/queue/random")
    def api_enqueue_random():
        """Enqueue one uniformly random track from the library (optional tag filter).
        RU: Ставит в очередь один равномерно случайный трек (опциональный фильтр тегов).

        Optional JSON body `{ "tags": ["sfx", ...] }` (or comma string) OR-filters
        the pool the same way as GET /api/tracks — so the UI «Случайный» button can
        respect the library tag chips. Empty tags / omitted → full library.

        Picks with random.choice over the filtered list; same enqueue path as
        POST /api/queue (same pending-size cap / 409 when full). Empty pool → 404:
        "Library is empty" (no filter) or "No tracks match the selected tags".

        RU: Опциональное JSON-тело `{ "tags": ["sfx", ...] }` (или строка через
        запятую) OR-фильтрует пул как GET /api/tracks — кнопка «Случайный» учитывает
        чипы тегов библиотеки. Пустые/нет тегов → вся библиотека.
        Выбор через random.choice по отфильтрованному списку; тот же enqueue и
        лимит pending / 409 при переполнении. Пустой пул → 404:
        "Library is empty" (без фильтра) или "No tracks match the selected tags".
        """
        data = request.get_json(silent=True) or {}
        filter_tags = _parse_tags(data.get("tags")) if "tags" in data else []
        # Also allow query ?tag= / ?tags= for easy curl smoke tests.
        # RU: Также query ?tag= / ?tags= для удобного curl smoke.
        for key in ("tags", "tag"):
            for value in request.args.getlist(key):
                filter_tags.extend(_parse_tags(value))
        # De-dupe case-insensitively, preserve order.
        # RU: Убираем дубли без учёта регистра, сохраняя порядок.
        seen: set[str] = set()
        unique_tags: list[str] = []
        for tag in filter_tags:
            fold = tag.casefold()
            if fold not in seen:
                seen.add(fold)
                unique_tags.append(tag)

        tracks = sounds.list_tracks(tags=unique_tags or None)
        if not tracks:
            if unique_tags:
                return _error("No tracks match the selected tags", 404)
            return _error("Library is empty", 404)
        # Uniform among the (possibly filtered) pool; repeats across calls are fine.
        # RU: Равномерно среди (возможно отфильтрованного) пула; повторы между вызовами ок.
        track = random.choice(tracks)
        try:
            item = queue.enqueue(track)
        except QueueFullError as exc:
            return _queue_full_response(exc)
        # Queue listener kicks Discord playback when the bot is already in a VC.
        # RU: Слушатель очереди запускает воспроизведение, если бот уже в голосовом канале.
        return jsonify(
            {
                "ok": True,
                "item": item,
                "filterTags": unique_tags,
                **queue.snapshot(),
            }
        ), 201

    @flask_app.delete("/api/queue/<item_id>")
    def api_dequeue(item_id: str):
        """Remove one item from the play queue by itemId.
        RU: Удаляет один элемент из очереди по itemId.
        """
        if not queue.remove(item_id):
            return _error("Queue item not found", 404)
        return jsonify({"ok": True, **queue.snapshot()})

    @flask_app.post("/api/queue/clear")
    def api_queue_clear():
        """Clear pending queue items without stopping now-playing.
        RU: Очищает ожидающие элементы очереди, не останавливая текущий трек.
        """
        queue.clear(clear_now_playing=False)
        return jsonify({"ok": True, **queue.snapshot()})

    @flask_app.post("/api/queue/skip")
    def api_queue_skip():
        """Skip the currently playing Discord track.
        RU: Пропускает текущий играющий трек в Discord.
        """
        try:
            status = bot.skip()
        except Exception as exc:  # noqa: BLE001
            return _error(str(exc), 400)
        return jsonify({"ok": True, "discord": status, **queue.snapshot()})

    @flask_app.post("/api/queue/stop")
    def api_queue_stop():
        """Stop Discord playback and clear the queue.
        RU: Останавливает воспроизведение Discord и очищает очередь.
        """
        try:
            status = bot.stop_playback()
        except Exception as exc:  # noqa: BLE001
            return _error(str(exc), 400)
        return jsonify({"ok": True, "discord": status, **queue.snapshot()})

    @flask_app.get("/api/discord/status")
    def api_discord_status():
        """Return Discord bot connection/playback status plus queue snapshot.
        RU: Возвращает статус бота Discord (связь/воспроизведение) и снимок очереди.
        """
        return jsonify({"ok": True, "discord": bot.status(), **queue.snapshot()})

    @flask_app.get("/api/discord/guilds")
    def api_discord_guilds():
        """List Discord guilds and voice channels visible to the bot.
        RU: Список серверов Discord и голосовых каналов, видимых боту.
        """
        try:
            guilds = bot.list_guilds() if bot.enabled else []
        except Exception as exc:  # noqa: BLE001
            return _error(str(exc), 400)
        return jsonify({"ok": True, "guilds": guilds, "discord": bot.status()})

    @flask_app.post("/api/discord/join")
    def api_discord_join():
        """Join a Discord voice channel (guildId/channelId or .env defaults).
        RU: Подключается к голосовому каналу Discord (guildId/channelId или значения из .env).
        """
        data = request.get_json(silent=True) or {}
        guild_id = data.get("guildId") or data.get("guild_id")
        channel_id = data.get("channelId") or data.get("channel_id")
        try:
            status = bot.join(
                int(guild_id) if guild_id not in (None, "") else None,
                int(channel_id) if channel_id not in (None, "") else None,
            )
        except Exception as exc:  # noqa: BLE001
            return _error(str(exc), 400)
        return jsonify({"ok": True, "discord": status, **queue.snapshot()})

    @flask_app.post("/api/discord/leave")
    def api_discord_leave():
        """Leave the current Discord voice channel and clear playback state.
        RU: Выходит из текущего голосового канала Discord и сбрасывает состояние воспроизведения.
        """
        try:
            status = bot.leave()
        except Exception as exc:  # noqa: BLE001
            return _error(str(exc), 400)
        return jsonify({"ok": True, "discord": status, **queue.snapshot()})

    @flask_app.post("/api/discord/skip")
    def api_discord_skip():
        """Alias for queue skip under the Discord API prefix.
        RU: Алиас skip очереди под префиксом Discord API.
        """
        return api_queue_skip()

    @flask_app.post("/api/discord/stop")
    def api_discord_stop():
        """Alias for queue stop under the Discord API prefix.
        RU: Алиас stop очереди под префиксом Discord API.
        """
        return api_queue_stop()


def _startup() -> None:
    """Prepare data/uploads, data/backgrounds, DB parent, then start Discord for __main__.
    RU: Готовит data/uploads, data/backgrounds, родителя БД и запускает Discord для __main__.
    """
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    BACKGROUNDS_DIR.mkdir(parents=True, exist_ok=True)
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    bot.start()


# Default app instance for `flask run` / imports; bot starts only via __main__.
# RU: Экземпляр приложения по умолчанию для `flask run`/импортов; бот стартует только из __main__.
create_app(start_bot=False)
atexit.register(lambda: bot.stop() if bot else None)


if __name__ == "__main__":
    _startup()
    # Localhost-only for v1 (no auth).
    # RU: В v1 слушаем только localhost (без авторизации).
    host = os.getenv("FLASK_HOST", "127.0.0.1")
    port = int(os.getenv("FLASK_PORT", "5000"))
    # use_reloader=False so the Discord thread is not double-started.
    # RU: use_reloader=False, чтобы поток Discord не стартовал дважды.
    app.run(host=host, port=port, debug=False, use_reloader=False, threaded=True)
