"""The deployment files: HTTPS through caddy, the app itself not published."""

import re

import yaml

from core.config import REPO_ROOT

COMPOSE = yaml.safe_load((REPO_ROOT / "docker-compose.yml").read_text("utf-8"))
CADDYFILE = (REPO_ROOT / "deploy" / "Caddyfile").read_text("utf-8")
SERVICES = COMPOSE["services"]


def test_only_caddy_is_published() -> None:
    published = {name for name, svc in SERVICES.items() if svc.get("ports")}
    assert published == {"caddy"}
    assert set(SERVICES["caddy"]["ports"]) == {"443:443", "80:80"}


def test_images_are_pinned() -> None:
    for name, svc in SERVICES.items():
        if "image" in svc:
            assert re.search(r":\d+(\.\d+)*(-[a-z]+)?$", svc["image"]), name


def test_app_trusts_forwarded_addresses_only_behind_caddy() -> None:
    assert SERVICES["api"]["environment"]["FORWARDED_ALLOW_IPS"] == "*"
    assert "ports" not in SERVICES["api"]
    dockerfile = (REPO_ROOT / "Dockerfile").read_text("utf-8")
    assert "--proxy-headers" in dockerfile


def test_caddyfile_uses_the_local_ca_and_proxies_to_the_app() -> None:
    assert "tls internal" in CADDYFILE and "local_certs" in CADDYFILE
    assert "reverse_proxy api:8000" in CADDYFILE
    assert "Strict-Transport-Security" in CADDYFILE
    assert "/data" in " ".join(SERVICES["caddy"]["volumes"])  # the CA survives restarts


def test_env_example_documents_the_site_address() -> None:
    example = (REPO_ROOT / ".env.example").read_text("utf-8")
    assert "OPENBURO_SITE_ADDRESS=" in example and "OPENBURO_TLS_DEFAULT_NAME=" in example
