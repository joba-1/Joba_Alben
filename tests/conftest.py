import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from joba_alben.config import Config
from joba_alben.db import Database
from joba_alben.importer import import_folder
from joba_alben.web import AppState, create_app

ORIGIN = "http://testserver"
SIDECAR = """## File

2024/07/{name}

## Technical Data

- Date taken: 2024:07
- Described by: test-model

## Locations

Porto, Malcesine, Italien (Ort vermutlich)

- name: Porto
- city: Malcesine

## People

Known: Anna, Max

## Title

Title {n}

## Description

English description {n}.

## Titel

Titel {n}

## Beschreibung

Deutsche Beschreibung {n}.

Stichwörter: Hafen, Boot
"""


def make_photos(folder: Path, n: int) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for i in range(n):
        w, h = (400, 300) if i % 2 == 0 else (300, 400)
        Image.new("RGB", (w, h), (40 * i % 255, 100, 150)).save(folder / f"p{i:02d}.jpg", quality=80)
        (folder / f"p{i:02d}.jpg.txt").write_text(SIDECAR.format(name=f"p{i:02d}.jpg", n=i), encoding="utf-8")


@pytest.fixture
def cfg(tmp_path):
    return Config.load(None, {
        "instance": {"name": "test", "title": "Test", "visibility": "public"},
        "server": {"public_origin": ORIGIN, "cookie_secure": False, "trusted_proxies": ["10.9.9.9"]},
        "data": {"dir": str(tmp_path / "data")},
        "admin": {"email": "admin@example.org", "name": "Admin"},
        "users": [{"email": "ute@example.org", "name": "Ute"}, {"email": "bea@example.org", "name": "Bea"}],
        "mail": {"backend": "log"},
        "images": {"thumb": 64, "display": 128, "large": 256, "quality": 40},
    })


@pytest.fixture
def state(cfg, tmp_path):
    st = AppState(cfg)
    make_photos(tmp_path / "src", 6)
    import_folder(cfg, st.db, tmp_path / "src", "admin@example.org", per_page=3, workers=1)
    return st


@pytest.fixture
def app(cfg, state):
    return create_app(cfg, state)


def login(client: TestClient, state: AppState, email: str, remember: bool = True) -> str:
    """Log in through the real code flow; returns the CSRF token."""
    r = client.post("/login/code", data={"email": email}, headers={"Origin": ORIGIN})
    assert r.status_code == 200
    body = state.mailer.outbox[-1].get_content()
    code = re.search(r"lautet:\s+(\d{6})", body).group(1)
    data = {"email": email, "code": code}
    if remember:
        data["remember"] = "1"
    r = client.post("/login/verify", data=data, headers={"Origin": ORIGIN}, follow_redirects=False)
    assert r.status_code == 303, r.text
    row = state.sdb.q1("SELECT csrf FROM session ORDER BY id DESC LIMIT 1")
    return row["csrf"]


@pytest.fixture
def client(app):
    return TestClient(app, base_url=ORIGIN)


@pytest.fixture
def ute(client, state):
    csrf = login(client, state, "ute@example.org")
    client.headers.update({"Origin": ORIGIN, "X-CSRF-Token": csrf})
    return client
