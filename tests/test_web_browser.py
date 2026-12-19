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
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pyotp
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from core.assistant.models import ReplyDraft
from core.audit.service import Actor
from core.config import REPO_ROOT, Settings
from core.deadlines import service as deadlines
from core.inbound.models import Channel, InboundItem
from core.packs.interface import DeadlineContext
from core.packs.loader import discover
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
        item = InboundItem(
            channel=Channel.MANUAL,
            subject="Deneme tebligatı",
            body_text="Sentetik içerik.",
            received_at=datetime(2026, 12, 2, 7, 30, tzinfo=UTC),
            attachments=[],
            references=[],
            extracted={},
        )
        db.add(item)
        db.flush()
        # A reply draft as the assistant would have written it (AI is off in this server).
        db.add(
            ReplyDraft(
                inbound_item_id=item.id,
                provider="fake",
                model="fake-draft",
                language="auto",
                subject="Re: Deneme tebligatı",
                body="Sayın Müvekkil,\n\nBelgeyi aldık.\n\n[SIGNATURE]",
                notes=["Tarihi kontrol edin."],
                redacted=True,
                edited=False,
            )
        )
        # A deadline the pipeline proposed from a guessed service date, a few days ago.
        pack = discover(Settings().packs_dir)["tr"].pack
        trigger = date.today() - timedelta(days=3)
        computation = deadlines.compute_with(pack, "tr", "hmk.istinaf", trigger, DeadlineContext())
        deadlines.add_computed(
            db,
            computation,
            Actor.system(),
            matter_id=None,
            inbound_item_id=None,
            propose=True,
            service_estimate="Tebliğ tarihi TAHMİNİDİR (sentetik test).",
        )
        db.commit()
    engine.dispose()

    shots = os.environ.get("OPENBURO_SCREENSHOTS")
    errors: list[str] = []
    with playwright_sync.sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROMIUM) if CHROMIUM else p.chromium.launch()
        context = browser.new_context(locale="tr-TR", viewport={"width": 1100, "height": 800})
        context.grant_permissions(["clipboard-read", "clipboard-write"])
        page = context.new_page()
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
        # The reply draft: app.js copies its text (and runs under the strict CSP).
        assert page.locator(
            "details.draft[open] summary:has-text('Re: Deneme tebligatı')"
        ).is_visible()
        page.click("button[data-copy]")
        page.wait_for_selector("button[data-copy]:has-text('Kopyalandı')")
        copied = page.evaluate("navigator.clipboard.readText()")
        assert copied.startswith("Sayın Müvekkil,")
        page.click("form[action$='/archive'] button")
        assert page.locator(".alert.success").is_visible()

        # Approvals: confirm the guessed service date, then approve the deadline.
        page.click("nav a[href='/approvals']")
        page.wait_for_url(re.compile(r".*/approvals$"))
        snap("6-approvals")
        page.click("text=İstinaf başvurusu (hukuk)")
        page.wait_for_url(re.compile(r".*/approvals/deadline/[0-9a-f-]{36}$"))
        assert page.locator("form[action$='/approve']").count() == 0
        snap("7-deadline-estimated")
        page.fill("input[name=trigger_date]", trigger.isoformat())
        page.click("form[action$='/recompute'] button")
        page.wait_for_url(re.compile(r".*done=recomputed$"))
        page.click("form[action$='/approve'] button")
        page.wait_for_url(re.compile(r".*done=deadline_approve$"))
        assert page.locator(".badge.status-approved").is_visible()
        snap("8-deadline-approved")

        page.click("nav a[href='/calendar']")
        page.wait_for_url(re.compile(r".*/calendar$"))
        # Due within the next 14 days, so it is in the "upcoming" list whatever the month.
        assert page.locator("section.card li a:has-text('İstinaf başvurusu')").is_visible()
        snap("9-calendar")
        page.set_viewport_size({"width": 390, "height": 800})
        assert page.locator("table.month").is_hidden()
        assert page.locator("section.agenda").is_visible()
        snap("10-calendar-phone")
        page.set_viewport_size({"width": 1100, "height": 800})

        # Clients and matters: create both, find the matter by its file number (HTMX search).
        page.click("nav a[href='/office/matters']")
        page.click("a[href='/office/clients']")
        page.click("a.button[href='/office/clients/new']")
        page.fill("input[name=name]", "Sentetik Müvekkil A.Ş.")
        page.check("input[name=kind][value=organization]")
        page.click("form button[type=submit]:has-text('Kaydet')")
        page.wait_for_url(re.compile(r".*done=client_created$"))
        page.click("a.button:has-text('Yeni dosya')")
        page.fill("input[name=title]", "Sentetik alacak davası")
        page.fill("textarea[name=file_numbers]", "esas: 2026/987")
        page.click("form button[type=submit]:has-text('Kaydet')")
        page.wait_for_url(re.compile(r".*done=matter_created$"))
        snap("11-matter")
        page.goto(base + "/office/matters")
        page.fill("input[name=q]", "2026/987")
        page.wait_for_url(re.compile(r".*q=2026%2F987.*"))
        assert page.locator("#matter-list a:has-text('Sentetik alacak davası')").is_visible()

        # Administration: the first user is an admin.
        page.click("nav a[href='/admin/users']")
        snap("12-users")
        page.click("a[href='/admin/system']")
        assert page.locator("table.checks").is_visible()
        snap("13-system")
        page.click("a[href='/admin/audit']")
        assert page.locator("code:has-text('matter.create')").first.is_visible()

        # Log out: back to the login page, the inbox is closed again.
        page.click("form[action='/logout'] button")
        page.wait_for_url(re.compile(r".*/login$"))
        page.goto(base + "/inbox")
        assert page.url.endswith("/login")
        browser.close()
    assert errors == [], errors  # includes CSP violations
