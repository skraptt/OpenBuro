"""Synthetic test data only: never real client data (CLAUDE.md §8)."""

from typing import Any

from fastapi.testclient import TestClient


def make_client(api: TestClient, headers: dict[str, str], **overrides: Any) -> dict[str, Any]:
    body = {"kind": "person", "name": "Deneme Müvekkil"} | overrides
    resp = api.post("/clients", json=body, headers=headers)
    assert resp.status_code == 201, resp.text
    return dict(resp.json())


def make_matter(api: TestClient, headers: dict[str, str], **overrides: Any) -> dict[str, Any]:
    if "client_id" not in overrides:
        overrides["client_id"] = make_client(api, headers)["id"]
    body = {
        "title": "Kira alacağı (örnek)",
        "pack_id": "tr",
        "file_numbers": {"esas": "2026/123"},
    } | overrides
    resp = api.post("/matters", json=body, headers=headers)
    assert resp.status_code == 201, resp.text
    return dict(resp.json())


def make_inbound(api: TestClient, headers: dict[str, str], **overrides: Any) -> dict[str, Any]:
    body = {
        "channel": "email",
        "source": "office-mailbox",
        "sender": "karsi.taraf@example.test",
        "subject": "Ödeme ihtarı (örnek)",
        "received_at": "2026-12-01T09:30:00+03:00",
        "body_text": "Sentetik test içeriği.",
    } | overrides
    resp = api.post("/inbound", json=body, headers=headers)
    assert resp.status_code == 201, resp.text
    return dict(resp.json())
