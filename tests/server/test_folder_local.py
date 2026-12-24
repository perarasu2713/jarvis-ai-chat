# ruff: noqa: E501
"""Folders read straight from this computer's disk."""

import os

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from openjarvis.server import chat_files_router as R
from openjarvis.server import folder_local as L
from openjarvis.server.chat_files import Extractor, FileStore


def make_project(root):
    files = {
        "lib/main.dart": "void main() => runApp(const ShopApp());",
        "lib/services/api_service.dart": "const baseUrl = 'https://fakestoreapi.com';",
        "pubspec.yaml": "name: shop_app",
        "build/app/out.flat": "x" * 100,
        ".dart_tool/pkg.json": "{}",
        "android/app/release.apk": "PK",
        "assets/logo.png": "png",
        "pubspec.lock": "lock",
    }
    for rel, body in files.items():
        p = root / "flutter_project_1" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body)
    return root / "flutter_project_1"


@pytest.fixture
def app(tmp_path, monkeypatch):
    R.set_store(FileStore(tmp_path / "store", Extractor(describe_image=lambda *a, **k: "", vision_available=lambda: False)))
    a = FastAPI()
    a.include_router(R.router)
    yield a
    R.set_store(None)


def test_read_folder_skips_junk_and_lists_it(tmp_path):
    proj = make_project(tmp_path)
    ex = Extractor(describe_image=lambda *a, **k: "", vision_available=lambda: False)
    name, files, unread, tree, skipped = L.read_folder(str(proj), ex)
    assert name == "flutter_project_1"
    assert sorted(p for p, _ in files) == ["flutter_project_1/lib/main.dart", "flutter_project_1/lib/services/api_service.dart", "flutter_project_1/pubspec.yaml"]
    assert "flutter_project_1/build/  [skipped: build/cache folder]" in tree
    assert "release.apk" in tree and "[skipped: binary]" in tree and "[skipped: image]" in tree and "[skipped: generated]" in tree
    assert skipped == 5 and unread == []


def test_unopenable_files_are_reported_not_fatal(tmp_path, monkeypatch):
    proj = make_project(tmp_path)
    real_open = open

    def flaky_open(path, *a, **k):
        if str(path).endswith("api_service.dart"):
            raise PermissionError("cloud file")
        return real_open(path, *a, **k)

    monkeypatch.setattr("builtins.open", flaky_open)
    ex = Extractor(describe_image=lambda *a, **k: "", vision_available=lambda: False)
    _n, files, unread, _t, _s = L.read_folder(str(proj), ex)
    assert len(files) == 2 and unread == ["flutter_project_1/lib/services/api_service.dart"]


def test_picker_then_read(app, tmp_path, monkeypatch):
    proj = make_project(tmp_path)
    monkeypatch.setattr(L, "picker_available", lambda: True)
    monkeypatch.setattr(L, "pick_folder", lambda: str(proj))
    c = TestClient(app)
    assert c.get("/v1/chat-files/folder/local").json() == {"available": True}
    r = c.post("/v1/chat-files/folder/local", json={}).json()
    assert r["kind"] == "folder" and r["name"] == "flutter_project_1" and r["read"] == 3 and r["skipped"] == 5
    f = R.get_store().get(r["id"])
    assert f.chunks[0].where == "folder tree" and any("fakestoreapi" in ch.text for ch in f.chunks)


def test_cancelled_picker(app, monkeypatch):
    monkeypatch.setattr(L, "picker_available", lambda: True)
    monkeypatch.setattr(L, "pick_folder", lambda: None)
    assert TestClient(app).post("/v1/chat-files/folder/local", json={}).json() == {"cancelled": True}


def test_path_and_errors(app, tmp_path):
    proj = make_project(tmp_path)
    c = TestClient(app)
    assert c.post("/v1/chat-files/folder/local", json={"path": str(proj)}).json()["read"] == 3
    r = c.post("/v1/chat-files/folder/local", json={"path": str(tmp_path / "nope")})
    assert r.status_code == 400 and "doesn't exist" in r.json()["detail"]


def test_only_from_this_computer(app, tmp_path):
    proj = make_project(tmp_path)
    c = TestClient(app, client=("192.168.1.9", 5000))
    assert c.get("/v1/chat-files/folder/local").json() == {"available": False}
    assert c.post("/v1/chat-files/folder/local", json={"path": str(proj)}).status_code == 403


def test_windows_picker_command(monkeypatch):
    calls = []

    class Done:
        stdout = "C:\\Users\\arasu\\OneDrive\\Desktop\\flutter_project_1"

    monkeypatch.setattr(L.platform, "system", lambda: "Windows")
    monkeypatch.setattr(L.subprocess, "run", lambda args, **k: calls.append(args) or Done())
    assert L.pick_folder() == "C:\\Users\\arasu\\OneDrive\\Desktop\\flutter_project_1"
    assert calls[0][0] == "powershell" and "FolderBrowserDialog" in calls[0][-1] and "-STA" in calls[0]
