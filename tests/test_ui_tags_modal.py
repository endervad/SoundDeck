"""UI contract + optional Selenium coverage for Rename/Tags askText modal.
RU: Контракт UI + опциональный Selenium для модала Rename/Tags (askText).
"""

from __future__ import annotations

import io
import re
import threading
from urllib.request import urlopen

import pytest
from werkzeug.serving import make_server

from tests.helpers import make_wav_bytes


def _html(flask_client) -> str:
    """Fetch the index HTML as a UTF-8 string.
    RU: Загружает HTML главной страницы как UTF-8 строку.
    """
    res = flask_client.get("/")
    assert res.status_code == 200
    return res.data.decode("utf-8")


def test_asktext_modal_markup_and_handlers(flask_client):
    """Index HTML exposes askText modal and Rename/Tags PATCH handlers.
    RU: HTML главной содержит модал askText и обработчики Rename/Tags через PATCH.
    """
    html = _html(flask_client)

    assert 'id="text-modal"' in html
    assert 'id="text-modal-input"' in html
    assert 'id="text-modal-ok"' in html
    assert 'id="text-modal-cancel"' in html
    assert "function askText" in html
    # No live window.prompt(...) calls (comment may still mention the word).
    # RU: Нет живых вызовов prompt(...) (в комментарии слово может остаться).
    assert re.search(r'(?<![\w.])prompt\s*\(', html) is None
    assert "await askText(" in html

    # Rename / Tags go through askText, then PATCH JSON bodies.
    # RU: Rename / Tags идут через askText, затем PATCH JSON.
    assert "await askText({" in html
    assert 'data-act="rename"' in html
    assert 'data-act="tags"' in html
    assert re.search(
        r'data-act="rename"[\s\S]*?askText\(\{[\s\S]*?title:\s*"Rename"',
        html,
    )
    assert re.search(
        r'data-act="tags"[\s\S]*?askText\(\{[\s\S]*?title:\s*"Tags"',
        html,
    )
    assert 'JSON.stringify({ nickname: next })' in html
    assert 'JSON.stringify({ tags: nextTags })' in html
    # Per-track volume slider PATCHes { volume } and clamps browser preview to 0–1.
    # RU: Слайдер громкости трека шлёт PATCH { volume } и клипует превью браузера до 0–1.
    assert 'data-act="volume"' in html
    assert 'JSON.stringify({ volume: next })' in html
    assert "preview.volume = Math.min(1, clampVolume(t.volume))" in html
    assert "function clampVolume" in html


def test_api_helper_merges_json_content_type_header(flask_client):
    """Frontend api() helper keeps Content-Type when merging headers.
    RU: Хелпер api() сохраняет Content-Type при слиянии заголовков.
    """
    html = _html(flask_client)
    # Destructure option headers so Content-Type is not clobbered by ...options.
    # RU: Деструктурируем headers, чтобы ...options не затёр Content-Type.
    assert "const { headers: optionHeaders, ...rest } = options;" in html
    assert 'Content-Type": "application/json"' in html or "Content-Type': 'application/json'" in html
    assert "fetch(path, { ...rest, headers })" in html


def test_now_playing_progress_helpers_in_index(flask_client):
    """Index shows elapsed/total for now-playing via formatClock / formatProgressLabel.
    RU: Главная показывает elapsed/total для now-playing через formatClock / formatProgressLabel.
    """
    html = _html(flask_client)
    assert "function formatClock" in html
    assert "function formatProgressLabel" in html
    assert "formatProgressLabel(np, data.progress)" in html
    assert 'class="time"' in html
    assert "elapsedSec" in html
    assert "durationSec" in html


def test_upload_progress_bar_contract_in_index(flask_client):
    """Index upload form shows byte progress (XHR onprogress) then a processing stage.
    RU: Форма загрузки показывает прогресс байтов (XHR onprogress), затем этап обработки.
    """
    html = _html(flask_client)

    assert 'id="upload-form"' in html
    assert 'id="upload-progress"' in html
    assert 'id="upload-progress-bar"' in html
    assert 'id="upload-progress-label"' in html
    assert 'id="upload-submit"' in html
    assert "function setUploadProgress" in html
    assert "function uploadTrackWithProgress" in html
    # Byte % via XHR upload.onprogress; fetch cannot report upload progress.
    # RU: % байтов через XHR upload.onprogress; fetch не умеет прогресс загрузки.
    assert "xhr.upload.onprogress" in html
    assert 'onProgress({ phase: "processing" })' in html or "phase: \"processing\"" in html
    assert "Обработка…" in html
    assert "Загрузка…" in html
    # Submit uses the XHR helper, not bare fetch/api for multipart create.
    # RU: Submit идёт через XHR-хелпер, не через голый fetch/api для multipart create.
    assert "uploadTrackWithProgress(fd" in html
    assert re.search(
        r'upload-form[\s\S]*?uploadTrackWithProgress',
        html,
    ) or "await uploadTrackWithProgress" in html


def test_patch_tags_and_nickname_api_contract(flask_client):
    """PATCH nickname/tags (incl. invalid tags and missing track) via API.
    RU: PATCH никнейма/тегов (включая невалидные теги и отсутствующий трек) через API.
    """
    created = flask_client.post(
        "/api/tracks",
        data={
            "file": (io.BytesIO(make_wav_bytes()), "tone.wav"),
            "nickname": "ModalTrack",
            "tags": "seed",
        },
        content_type="multipart/form-data",
    )
    assert created.status_code == 201
    track_id = created.get_json()["track"]["id"]

    renamed = flask_client.patch(
        f"/api/tracks/{track_id}",
        json={"nickname": "FromModal"},
        headers={"Content-Type": "application/json"},
    )
    assert renamed.status_code == 200
    assert renamed.get_json()["track"]["nickname"] == "FromModal"
    assert renamed.get_json()["track"]["tags"] == ["seed"]

    tagged = flask_client.patch(
        f"/api/tracks/{track_id}",
        json={"tags": ["modal", "ok"]},
        headers={"Content-Type": "application/json"},
    )
    assert tagged.status_code == 200
    assert tagged.get_json()["track"]["tags"] == ["modal", "ok"]

    bad = flask_client.patch(
        f"/api/tracks/{track_id}",
        json={"tags": 123},
        headers={"Content-Type": "application/json"},
    )
    assert bad.status_code == 400

    missing = flask_client.patch(
        "/api/tracks/does-not-exist",
        json={"nickname": "Nope"},
        headers={"Content-Type": "application/json"},
    )
    assert missing.status_code == 404


@pytest.fixture
def live_app_url(tmp_library):
    """Background Werkzeug server for Selenium (bot not started).
    RU: Фоновый Werkzeug-сервер для Selenium (бот не запускается).
    """
    import app as app_module

    upload_dir, db_path, _backgrounds_dir = tmp_library
    flask_app = app_module.create_app(
        upload_dir=upload_dir,
        db_path=db_path,
        start_bot=False,
    )
    flask_app.config["TESTING"] = True

    with flask_app.test_client() as client:
        res = client.post(
            "/api/tracks",
            data={
                "file": (io.BytesIO(make_wav_bytes()), "live.wav"),
                "nickname": "LiveSeed",
                "tags": "old",
            },
            content_type="multipart/form-data",
        )
        assert res.status_code == 201

    server = make_server("127.0.0.1", 0, flask_app, threaded=True)
    port = server.server_port
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{port}"
    with urlopen(url + "/") as resp:
        assert resp.status == 200
    yield url
    server.shutdown()


@pytest.mark.timeout(30)
def test_selenium_rename_and_tags_modal(live_app_url):
    """Selenium: cancel/rename/tags through the in-page askText modal.
    RU: Selenium: отмена/rename/tags через in-page модал askText.
    """
    selenium = pytest.importorskip("selenium")
    from selenium import webdriver
    from selenium.webdriver.chrome.options import Options
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support import expected_conditions as EC
    from selenium.webdriver.support.ui import WebDriverWait

    options = Options()
    options.add_argument("--headless=new")
    options.add_argument("--disable-gpu")
    options.add_argument("--window-size=1400,1000")

    try:
        driver = webdriver.Chrome(options=options)
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chrome WebDriver unavailable: {exc}")

    wait = WebDriverWait(driver, 12)

    def first_name():
        """Read the first library track display name from the DOM.
        RU: Читает отображаемое имя первого трека библиотеки из DOM.
        """
        return driver.find_element(By.CSS_SELECTOR, "#track-list > li.item .name").text

    def first_chips():
        """Read tag chips for the first library track.
        RU: Читает чипы тегов первого трека библиотеки.
        """
        item = driver.find_element(By.CSS_SELECTOR, "#track-list > li.item")
        return [el.text for el in item.find_elements(By.CSS_SELECTOR, ".tag-chip")]

    try:
        driver.get(live_app_url + "/")
        wait.until(
            EC.presence_of_element_located(
                (By.CSS_SELECTOR, '#track-list > li.item [data-act="rename"]')
            )
        )

        # Cancel path: modal opens then closes without saving.
        # RU: Путь отмены: модал открывается и закрывается без сохранения.
        driver.find_element(By.CSS_SELECTOR, '#track-list > li.item [data-act="rename"]').click()
        wait.until(EC.visibility_of_element_located((By.ID, "text-modal-input")))
        assert "open" in driver.find_element(By.ID, "text-modal").get_attribute("class")
        driver.find_element(By.ID, "text-modal-cancel").click()
        wait.until(EC.invisibility_of_element_located((By.CSS_SELECTOR, "#text-modal.open")))
        assert first_name() == "LiveSeed"

        # Rename via modal OK.
        # RU: Rename через модал (OK).
        driver.find_element(By.CSS_SELECTOR, '#track-list > li.item [data-act="rename"]').click()
        wait.until(EC.visibility_of_element_located((By.ID, "text-modal-input")))
        inp = driver.find_element(By.ID, "text-modal-input")
        inp.clear()
        inp.send_keys("SeleniumRename")
        driver.find_element(By.ID, "text-modal-ok").click()
        wait.until(lambda _d: first_name() == "SeleniumRename")

        # Tags via modal OK.
        # RU: Теги через модал (OK).
        driver.find_element(By.CSS_SELECTOR, '#track-list > li.item [data-act="tags"]').click()
        wait.until(EC.visibility_of_element_located((By.ID, "text-modal-input")))
        inp = driver.find_element(By.ID, "text-modal-input")
        inp.clear()
        inp.send_keys("selenium, modal")
        driver.find_element(By.ID, "text-modal-ok").click()
        wait.until(lambda _d: first_chips() == ["selenium", "modal"])
        assert first_name() == "SeleniumRename"
    finally:
        driver.quit()
