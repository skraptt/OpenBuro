"""End to end in a real browser (Chromium via Playwright), against a running server.

Covers what in-process tests cannot see: the strict CSP with the real HTMX file, the
cookies in a browser, redirects, and that no page logs an error to the console.
Set OPENBURO_SCREENSHOTS=<dir> to keep screenshots of each step.
"""

import os
import re
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pyotp
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from core.config import REPO_ROOT
from core.inbound.models import Channel, InboundItem
from tests.conftest import TEST_SECRET_KEY

playwright_sync = pytest.importorskip("playwright.sync_api")

SCHEMA = "web_e2e"
PASSWORD = "uzun-ve-guvenli-bir-parola"
CHROMIUM = os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture
def server(database_url: str, tmp_path: Path) -> Iterator[tuple[str, str]]:
    admin = create_engine(database_url)
    with admin.begin() as conn:
        conn.execute(text(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE"))
        conn.execute(text(f"CREATE SCHEMA {SCHEMA}"))
    url = make_url(database_url).update_query_dict({"options": f"-csearch_path={SCHEMA}"})
    url_text = url.render_as_string(hide_password=False)
    env = {k: v for k, v in os.environ.items() if not k.startswith("OPENBURO_")} | {
        "OPENBURO_DATABASE_URL": url_text,
        "OPENBURO_SECRET_KEY": TEST_SECRET_KEY,
        "OPENBURO_COOKIE_SECURE": "false",
        "OPENBURO_STORAGE_DIR": str(tmp_path / "files"),
    }
    migrate = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert migrate.returncode == 0, migrate.stderr
    port = _free_port()
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "core.api.app:app", "--port", str(port)],
        cwd=REPO_ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    base = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
                break
            except OSError:
                time.sleep(0.2)
        yield base, url_text
    finally:
        proc.terminate()
        proc.communicate(timeout=10)
        with admin.begin() as conn:
            conn.execute(text(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE"))
        admin.dispose()


def test_setup_login_and_inbox_in_a_browser(server: tuple[str, str]) -> None:
    base, url = server
    engine = create_engine(url)
    with Session(engine) as db:
        db.add(
            InboundItem(
                channel=Channel.MANUAL,
                subject="Deneme tebligatı",
                body_text="Sentetik içerik.",
                received_at=datetime(2026, 12, 2, 7, 30, tzinfo=UTC),
                attachments=[],
                references=[],
                extracted={},
            )
        )
        db.commit()
    engine.dispose()

    shots = os.environ.get("OPENBURO_SCREENSHOTS")
    errors: list[str] = []
    with playwright_sync.sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROMIUM) if CHROMIUM else p.chromium.launch()
        page = browser.new_page(locale="tr-TR", viewport={"width": 1100, "height": 800})
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(str(e)))

        def snap(name: str) -> None:
            if shots:
                page.screenshot(path=str(Path(shots) / f"{name}.png"), full_page=True)

        page.goto(base + "/inbox")
        assert page.url.endswith("/setup")
        snap("1-setup")
        page.fill("input[name=name]", "İlk Avukat")
        page.fill("input[name=email]", "ilk@example.test")
        page.fill("input[name=password]", PASSWORD)
        page.click("button[type=submit]:has-text('Hesabı oluştur')")
        page.wait_for_url(re.compile(r".*/enrol$"))
        snap("2-enrol")
        page.click("summary")  # show the key for manual entry
        secret = page.inner_text("code.secret").strip()
        page.fill("form[action='/enrol'] input[name=code]", pyotp.TOTP(secret).now())
        page.click("form[action='/enrol'] button[type=submit]")
        assert page.locator("ul.codes li").count() == 10
        snap("3-recovery-codes")
        page.click("a.button")
        page.wait_for_url(re.compile(r".*/inbox$"))
        assert "Deneme tebligatı" in page.content()
        snap("4-inbox")

        # HTMX: switching tabs swaps the list and updates the address bar.
        page.click("nav.tabs a[href='/inbox?tab=archived']")
        page.wait_for_url(re.compile(r".*tab=archived$"))
        assert page.locator("p.empty").is_visible()
        page.click("nav.tabs a[href='/inbox?tab=open']")
        page.click("text=Deneme tebligatı")
        page.wait_for_url(re.compile(r".*/inbox/[0-9a-f-]{36}$"))
        snap("5-item")
        page.click("form[action$='/archive'] button")
        assert page.locator(".alert.success").is_visible()

        # Log out: back to the login page, the inbox is closed again.
        page.click("form[action='/logout'] button")
        page.wait_for_url(re.compile(r".*/login$"))
        page.goto(base + "/inbox")
        assert page.url.endswith("/login")
        browser.close()
    assert errors == [], errors  # includes CSP violations
