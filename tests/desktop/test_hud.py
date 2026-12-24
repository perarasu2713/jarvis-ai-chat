# ruff: noqa: E501
"""The Jarvis HUD server: page, 3D assets, live events, status, commands, security."""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request

import pytest

from openjarvis.desktop.hud import Hud


@pytest.fixture
def hud():
    calls = {"stop": 0, "commands": []}

    def on_command(text):
        calls["commands"].append(text)
        return {"kind": "done", "reply": f"ok: {text}"}

    h = Hud(
        on_stop=lambda: calls.__setitem__("stop", calls["stop"] + 1),
        on_command=on_command,
        status=lambda: {"cpu": 12.5, "ram": 40, "paused": False, "pending": ""},
    )
    h.start(port=0)
    h.calls = calls
    yield h
    h.stop()


def _post(h, path, body=None, headers=None):
    hdrs = {
        "Content-Type": "application/json",
        "X-Jarvis": "1",
        "Origin": h.url.rstrip("/"),
    }
    hdrs.update(headers or {})
    req = urllib.request.Request(
        h.url + path.lstrip("/"),
        data=json.dumps(body or {}).encode(),
        method="POST",
        headers=hdrs,
    )
    return urllib.request.urlopen(req, timeout=5)


def test_serves_the_3d_page_and_bundled_library(hud):
    html = urllib.request.urlopen(hud.url, timeout=5).read().decode()
    assert "J.A.R.V.I.S." in html and "OBJECT ANALYSIS" in html and "importmap" in html
    holo = urllib.request.urlopen(hud.url + "holo", timeout=5).read().decode()
    assert "JARVIS AI" in holo
    classic = urllib.request.urlopen(hud.url + "classic", timeout=5).read().decode()
    assert "J.A.R.V.I.S." in classic and "importmap" in classic
    js = urllib.request.urlopen(hud.url + "assets/three.module.min.js", timeout=5)
    assert js.headers["Content-Type"] == "application/javascript"
    assert len(js.read()) > 500_000
    bloom = urllib.request.urlopen(
        hud.url + "assets/jsm/postprocessing/UnrealBloomPass.js", timeout=5
    ).read()
    assert b"UnrealBloomPass" in bloom


def test_assets_cannot_escape_their_folder(hud):
    for path in [
        "assets/../hud.py",
        "assets/..%2Fhud.py",
        "assets/../../core/config.py",
    ]:
        with pytest.raises(urllib.error.HTTPError) as err:
            urllib.request.urlopen(hud.url + path, timeout=5)
        assert err.value.code == 404


def test_status_includes_recent_activity(hud):
    hud.emit("done", jarvis="Opening YouTube.")
    data = json.loads(urllib.request.urlopen(hud.url + "status", timeout=5).read())
    assert data["cpu"] == 12.5
    assert data["recent"][0]["text"] == "Opening YouTube."


def test_typed_command_goes_through_the_assistant(hud):
    res = _post(hud, "/command", {"text": "open youtube"})
    assert json.loads(res.read()) == {"kind": "done", "reply": "ok: open youtube"}
    assert hud.calls["commands"] == ["open youtube"]


def test_other_websites_cannot_send_commands(hud):
    for headers in ({"Origin": "https://evil.example"}, {"X-Jarvis": ""}):
        with pytest.raises(urllib.error.HTTPError) as err:
            _post(hud, "/command", {"text": "delete everything"}, headers)
        assert err.value.code == 403
    assert hud.calls["commands"] == []


def test_stop_button(hud):
    assert _post(hud, "/stop").status == 204
    assert hud.calls["stop"] == 1


def test_streams_live_events(hud):
    received = []

    def listen():
        with urllib.request.urlopen(hud.url + "events", timeout=5) as resp:
            for raw in resp:
                line = raw.decode().strip()
                if line.startswith("data: "):
                    received.append(json.loads(line[6:]))
                if len(received) >= 3:
                    return

    t = threading.Thread(target=listen, daemon=True)
    t.start()
    for _ in range(50):
        if hud._clients:
            break
        time.sleep(0.02)
    hud.emit("thinking", you="open youtube")
    hud.emit("speaking", jarvis="Opening YouTube.")
    t.join(timeout=5)
    assert received[0] == {"state": "idle"}
    assert received[1] == {"state": "thinking", "you": "open youtube"}
    assert received[2] == {"state": "speaking", "jarvis": "Opening YouTube."}


def test_level_updates_are_throttled():
    h = Hud()
    sent = []
    h._broadcast = lambda event: sent.append(event)
    for _ in range(20):
        h.level(0.5)
    assert len(sent) == 1


def test_mic_button_turns_listening_off_and_on(hud):
    assert hud.listening is True
    assert _post(hud, "/listen", {"enabled": False}).status == 204
    assert hud.listening is False
    data = json.loads(urllib.request.urlopen(hud.url + "status", timeout=5).read())
    assert data["listening"] is False
    _post(hud, "/listen", {"enabled": True})
    assert hud.listening is True


# ── holographic HUD: live data ───────────────────────────────────────────


def test_status_includes_live_data_and_survives_its_errors():
    class Live:
        def snapshot(self):
            return {"gpu": 32.0, "temp": 28, "city": "Chennai"}

    class Broken:
        def snapshot(self):
            raise RuntimeError("no gpu")

    h = Hud(status=lambda: {"cpu": 5}, live=Live())
    data = h.status_payload()
    assert data["gpu"] == 32.0 and data["city"] == "Chennai" and data["cpu"] == 5
    assert Hud(status=lambda: {"cpu": 5}, live=Broken()).status_payload()["cpu"] == 5


def test_live_data_weather_gpu_and_network():
    from openjarvis.desktop.hud_data import LiveData

    urls = []

    def fetch(url):
        urls.append(url)
        if "geocoding" in url:
            return {
                "results": [{"latitude": 13.08, "longitude": 80.27, "name": "Chennai"}]
            }
        return {"current": {"temperature_2m": 28.4, "weather_code": 3, "is_day": 1}}

    now = {"t": 1000.0}
    live = LiveData(
        "Chennai",
        fetch_json=fetch,
        run=lambda cmd: "32, 1500, 4096, 52, NVIDIA GeForce RTX 3050\n",
        clock=lambda: now["t"],
    )
    live._smi = "nvidia-smi"
    assert live.weather() == {}  # first call starts a background update
    for _ in range(50):
        if live.weather():
            break
        time.sleep(0.02)
    w = live.weather()
    assert (
        w["temp"] == 28
        and w["city"] == "Chennai"
        and w["sky"] == "Cloudy"
        and w["icon"] == "cloud"
    )
    assert "Chennai" in urls[0] and "latitude=13.08" in urls[1]
    g = live.gpu()
    assert g["gpu"] == 32.0 and g["gpu_temp"] == 52.0 and g["gpu_name"].endswith("3050")
    assert round(g["gpu_mem"]) == 37


def test_live_data_is_quiet_without_city_or_gpu():
    from openjarvis.desktop.hud_data import LiveData

    live = LiveData(
        "",
        fetch_json=lambda url: (_ for _ in ()).throw(
            AssertionError("no network calls")
        ),
    )
    live._smi = None
    assert live.weather() == {} and live.gpu() == {}


def test_live_data_weather_failure_shows_nothing():
    from openjarvis.desktop.hud_data import LiveData

    def fetch(url):
        raise OSError("offline")

    live = LiveData("Chennai", fetch_json=fetch)
    live.weather()
    time.sleep(0.1)
    assert live.weather() == {}


def test_project_builder_page_and_state(hud):
    html = urllib.request.urlopen(hud.url + "builder", timeout=5).read().decode()
    assert "JARVIS PROJECT BUILDER" in html and "SELF-REPAIR HISTORY" in html
    state = json.loads(
        urllib.request.urlopen(hud.url + "builder/state", timeout=5).read()
    )
    assert state == {"job": None, "history": [], "busy": False, "ready": False}
    try:
        urllib.request.urlopen(
            hud.url + "builder/screen?name=../../etc/passwd", timeout=5
        )
        raise AssertionError("should be refused")
    except urllib.error.HTTPError as exc:
        assert exc.code == 404


def test_builder_pause_and_resume_buttons(hud):
    from types import SimpleNamespace

    calls = []
    hud.builder = SimpleNamespace(pause=lambda: calls.append("pause") or True,
                                  resume=lambda: calls.append("resume") or False)

    def post(path):
        req = urllib.request.Request(hud.url + path, data=b"{}", method="POST",
                                     headers={"Content-Type": "application/json", "X-Jarvis": "1"})
        try:
            return urllib.request.urlopen(req, timeout=5).status
        except urllib.error.HTTPError as exc:
            return exc.code

    assert post("builder/pause") == 200 and post("builder/resume") == 409
    assert calls == ["pause", "resume"]
    html = urllib.request.urlopen(hud.url + "builder", timeout=5).read().decode()
    assert 'id="btnPause"' in html and 'id="askWhy"' in html
