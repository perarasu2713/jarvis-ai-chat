# ruff: noqa: E501
"""Saving cloud keys from the browser page and checking models."""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from openjarvis.server import cloud_keys_router, cloud_router
from openjarvis.server import fallback as fb


def client(tmp_path, monkeypatch, host=("127.0.0.1", 5000)):
    monkeypatch.setattr(cloud_router, "_CLOUD_ENV_FILE", tmp_path / "cloud-keys.env")
    for k in cloud_keys_router.KEY_NAMES:
        monkeypatch.delenv(k, raising=False)
    app = FastAPI()
    app.include_router(cloud_keys_router.router)
    return TestClient(app, client=host)


def test_save_status_remove_keeps_other_lines(tmp_path, monkeypatch):
    c = client(tmp_path, monkeypatch)
    (tmp_path / "cloud-keys.env").write_text("OPENAI_API_KEY=sk-old-1234567890\n")
    assert c.get("/v1/cloud-keys/status").json()["GEMINI_API_KEY"] is False
    r = c.post("/v1/cloud-keys", json={"key_name": "GEMINI_API_KEY", "key_value": "AQ.Ab8RN6Kxyz-123_456"})
    assert r.json() == {"key_name": "GEMINI_API_KEY", "set": True}
    text = (tmp_path / "cloud-keys.env").read_text()
    assert "OPENAI_API_KEY=sk-old-1234567890" in text and "GEMINI_API_KEY=AQ.Ab8RN6Kxyz-123_456" in text
    status = c.get("/v1/cloud-keys/status").json()
    assert status["GEMINI_API_KEY"] is True and "AQ." not in str(status)
    # replace, then remove
    c.post("/v1/cloud-keys", json={"key_name": "GEMINI_API_KEY", "key_value": "AQ.new-key-0987654321"})
    assert (tmp_path / "cloud-keys.env").read_text().count("GEMINI_API_KEY") == 1
    c.post("/v1/cloud-keys", json={"key_name": "GEMINI_API_KEY", "key_value": ""})
    assert "GEMINI" not in (tmp_path / "cloud-keys.env").read_text()


def test_rejects_unknown_names_bad_values_and_other_computers(tmp_path, monkeypatch):
    c = client(tmp_path, monkeypatch)
    assert c.post("/v1/cloud-keys", json={"key_name": "PATH", "key_value": "x" * 20}).status_code == 400
    assert c.post("/v1/cloud-keys", json={"key_name": "GEMINI_API_KEY", "key_value": "has space in it 123"}).status_code == 400
    remote = client(tmp_path, monkeypatch, host=("192.168.1.20", 5000))
    assert remote.post("/v1/cloud-keys", json={"key_name": "GEMINI_API_KEY", "key_value": "AQ.Ab8RN6Kxyz"}).status_code == 403


def test_check_models(tmp_path, monkeypatch):
    c = client(tmp_path, monkeypatch)

    async def avail():
        return fb.Availability(local_models=["qwen2.5:3b"], gemini_key=True, nim_models=[])

    async def fake_stream(engine, model, msgs, t, m):
        if model.startswith("gemini-flash-lite"):
            yield "OK"
        elif model == "qwen2.5:3b":
            yield "OK"
        else:
            raise RuntimeError("429 quota")
            yield ""

    monkeypatch.setattr(fb, "availability", avail)
    monkeypatch.setattr(fb, "open_model_stream", fake_stream)
    import openjarvis.server.chat_files as cf

    monkeypatch.setattr(cf, "installed_vision_model", lambda models=None: "qwen2.5vl:3b")
    monkeypatch.setattr(cf, "vision_models", lambda private=False: ["gemini-flash-latest", "local"])
    fb.COOLDOWN.until.clear()
    r = c.get("/v1/models/check").json()
    got = {x["model"]: x["ok"] for x in r["chat"]}
    assert got == {
        "gemini-flash-lite-latest": True,
        "gemini-3.1-flash-lite": False,
        "gemini-2.5-flash-lite": False,
        "qwen2.5:3b": True,
    }
    assert r["vision"][1] == {"model": "qwen2.5vl:3b", "ok": True}
    fb.COOLDOWN.until.clear()


def test_nvidia_key_saved_from_browser_is_used(tmp_path, monkeypatch):
    c = client(tmp_path, monkeypatch)
    monkeypatch.delenv("NIM_API_KEY", raising=False)
    monkeypatch.setattr(fb, "warm_up", lambda: None)
    assert c.get("/v1/cloud-keys/status").json()["NIM_API_KEY"] is False
    c.post("/v1/cloud-keys", json={"key_name": "NIM_API_KEY", "key_value": "nvapi-AbC123_xyz-456"})
    assert "NIM_API_KEY=nvapi-AbC123_xyz-456" in (tmp_path / "cloud-keys.env").read_text()
    assert fb.nim_api_key() == "nvapi-AbC123_xyz-456"
    assert c.get("/v1/cloud-keys/status").json()["NIM_API_KEY"] is True
    monkeypatch.delenv("NIM_API_KEY", raising=False)  # also found in the file alone
    assert fb.nim_api_key() == "nvapi-AbC123_xyz-456"
