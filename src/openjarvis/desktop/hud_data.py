"""Live numbers for the holographic HUD: GPU load, weather and network speed.

Every reading is optional. If a tool or the internet is missing the field is
simply left out, and the page shows a dash instead of a made-up number.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, Optional

# Open-Meteo is free and needs no API key.
_GEOCODE = "https://geocoding-api.open-meteo.com/v1/search?count=1&name={city}"
_FORECAST = (
    "https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}"
    "&current=temperature_2m,weather_code,is_day,relative_humidity_2m"
    "&daily=temperature_2m_max,temperature_2m_min,precipitation_probability_max,weather_code"
    "&forecast_days=7&timezone=auto"
)

# WMO weather codes -> short text and an icon name the page knows.
_WEATHER = {
    0: ("Clear", "sun"),
    1: ("Mostly clear", "sun"),
    2: ("Partly cloudy", "cloud"),
    3: ("Cloudy", "cloud"),
    45: ("Fog", "fog"),
    48: ("Fog", "fog"),
    51: ("Drizzle", "rain"),
    53: ("Drizzle", "rain"),
    55: ("Drizzle", "rain"),
    61: ("Rain", "rain"),
    63: ("Rain", "rain"),
    65: ("Heavy rain", "rain"),
    80: ("Showers", "rain"),
    81: ("Showers", "rain"),
    82: ("Heavy showers", "rain"),
    95: ("Thunderstorm", "storm"),
    96: ("Thunderstorm", "storm"),
    99: ("Thunderstorm", "storm"),
}


def _fetch_json(url: str, timeout: float = 6.0) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": "OpenJarvis-HUD"})
    with urllib.request.urlopen(req, timeout=timeout) as res:  # noqa: S310 (fixed https URLs)
        return json.loads(res.read().decode("utf-8"))


class LiveData:
    """Caches slow readings so the 2-second status poll stays fast."""

    def __init__(
        self,
        city: str = "",
        *,
        fetch_json: Callable[[str], Any] = _fetch_json,
        run: Optional[Callable[[list], str]] = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.city = city.strip()
        self._fetch = fetch_json
        self._run = run or self._run_cmd
        self._clock = clock
        self._lock = threading.Lock()
        self._weather: Dict[str, Any] = {}
        self._weather_at = -1e9
        self._weather_busy = False
        self._place: Optional[tuple] = None
        self._gpu: Dict[str, Any] = {}
        self._gpu_at = -1e9
        self._net_prev: Optional[tuple] = None
        self._smi = shutil.which("nvidia-smi")

    # ── GPU ───────────────────────────────────────────────────────────────
    @staticmethod
    def _run_cmd(cmd: list) -> str:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        out = subprocess.run(  # noqa: S603 (fixed command, no shell)
            cmd, capture_output=True, text=True, timeout=3, creationflags=flags
        )
        return out.stdout

    def gpu(self) -> Dict[str, Any]:
        if not self._smi:
            return {}
        now = self._clock()
        if now - self._gpu_at < 3:
            return self._gpu
        self._gpu_at = now
        try:
            line = (
                self._run(
                    [
                        self._smi,
                        "--query-gpu=utilization.gpu,memory.used,memory.total,temperature.gpu,name",
                        "--format=csv,noheader,nounits",
                    ]
                )
                .strip()
                .splitlines()[0]
            )
            util, used, total, temp, name = [x.strip() for x in line.split(",", 4)]
            self._gpu = {
                "gpu": float(util),
                "gpu_mem": round(float(used) / max(1.0, float(total)) * 100, 1),
                "gpu_temp": float(temp),
                "gpu_name": name,
            }
        except Exception:
            self._gpu = {}
        return self._gpu

    # ── weather ───────────────────────────────────────────────────────────
    def weather(self) -> Dict[str, Any]:
        if not self.city:
            return {}
        with self._lock:
            stale = self._clock() - self._weather_at > 15 * 60
            if stale and not self._weather_busy:
                self._weather_busy = True
                threading.Thread(target=self._update_weather, daemon=True).start()
            return dict(self._weather)

    def _update_weather(self) -> None:
        try:
            if self._place is None:
                data = self._fetch(_GEOCODE.format(city=urllib.parse.quote(self.city)))
                hit = (data.get("results") or [None])[0]
                if not hit:
                    raise ValueError("city not found")
                name = hit.get("name", self.city)
                self._place = (hit["latitude"], hit["longitude"], name)
            lat, lon, name = self._place
            data = self._fetch(_FORECAST.format(lat=lat, lon=lon))
            cur = data["current"]
            daily = data.get("daily") or {}
            text, icon = _WEATHER.get(int(cur.get("weather_code", -1)), ("", "cloud"))
            if icon == "sun" and not cur.get("is_day", 1):
                icon = "moon"
            result = {
                "temp": round(float(cur["temperature_2m"])),
                "city": name,
                "sky": text,
                "icon": icon,
                "lat": lat,
                "lon": lon,
            }
            first = lambda key: (daily.get(key) or [None])[0]  # noqa: E731
            if first("temperature_2m_max") is not None:
                result["high"] = round(float(first("temperature_2m_max")))
                result["low"] = round(float(first("temperature_2m_min")))
            if first("precipitation_probability_max") is not None:
                result["rain_chance"] = int(first("precipitation_probability_max"))
            if cur.get("relative_humidity_2m") is not None:
                result["humidity"] = int(cur["relative_humidity_2m"])
            week = []
            days = daily.get("time") or []
            for i in range(1, min(7, len(days))):
                try:
                    from datetime import date

                    day = date.fromisoformat(days[i]).strftime("%A")
                    sky = _WEATHER.get(int(daily["weather_code"][i]), ("", ""))[0]
                    rain = (daily.get("precipitation_probability_max") or [None] * 7)[i]
                    low = round(float(daily["temperature_2m_min"][i]))
                    high = round(float(daily["temperature_2m_max"][i]))
                    week.append(
                        f"{day} {low}-{high}°C {sky.lower()}"
                        + (f", rain {int(rain)}%" if rain is not None else "")
                    )
                except Exception:
                    continue
            if week:
                result["week"] = week
            today = _WEATHER.get(int(first("weather_code") or -1), ("", ""))[0]
            if today:
                result["today"] = today
            with self._lock:
                self._weather = result
                self._weather_at = self._clock()
        except Exception:
            with self._lock:  # try again in 2 minutes
                self._weather_at = self._clock() - 13 * 60
        finally:
            with self._lock:
                self._weather_busy = False

    # ── network ───────────────────────────────────────────────────────────
    def network(self) -> Dict[str, Any]:
        try:
            import psutil

            io = psutil.net_io_counters()
        except Exception:
            return {}
        now = self._clock()
        prev, self._net_prev = self._net_prev, (now, io.bytes_recv, io.bytes_sent)
        if prev is None or now <= prev[0]:
            return {}
        span = now - prev[0]
        return {
            "net_down": max(0.0, (io.bytes_recv - prev[1]) / span / 1024),
            "net_up": max(0.0, (io.bytes_sent - prev[2]) / span / 1024),
        }

    def disk(self) -> Dict[str, Any]:
        try:
            import psutil

            root = "C:\\" if os.name == "nt" else "/"
            return {"disk": psutil.disk_usage(root).percent}
        except Exception:
            return {}

    def weather_sentence(self) -> str:
        """For the chat prompt: real numbers instead of a guess."""
        w = self.weather()
        if not w:
            return ""
        parts = [
            f"Live weather in {w.get('city', self.city)} (Open-Meteo): "
            f"{w.get('temp')}°C now"
        ]
        if w.get("sky"):
            parts[0] += f", {w['sky'].lower()}"
        if w.get("high") is not None:
            parts.append(f"today {w['low']} to {w['high']}°C")
        if w.get("today"):
            parts.append(f"forecast: {w['today'].lower()}")
        if w.get("rain_chance") is not None:
            parts.append(f"chance of rain today {w['rain_chance']}%")
        if w.get("humidity") is not None:
            parts.append(f"humidity {w['humidity']}%")
        text = "; ".join(parts) + "."
        if w.get("week"):
            text += " Next days: " + "; ".join(w["week"]) + "."
        return text

    def system_sentence(self) -> str:
        """Live CPU / RAM / battery / disk / GPU numbers for the chat prompt."""
        parts = []
        try:
            import psutil

            parts.append(f"CPU {psutil.cpu_percent(interval=0.2):.0f}%")
            vm = psutil.virtual_memory()
            parts.append(f"RAM {vm.percent:.0f}% used of {vm.total / 2**30:.0f} GB")
            bat = psutil.sensors_battery()
            if bat is not None:
                plug = "charging" if bat.power_plugged else "on battery"
                parts.append(f"battery {bat.percent:.0f}% ({plug})")
        except Exception:
            pass
        d = self.disk().get("disk")
        if d is not None:
            parts.append(f"disk {d:.0f}% full")
        try:
            g = self.gpu()
            if g.get("gpu") is not None:
                parts.append(f"GPU {g['gpu']:.0f}% ({g.get('gpu_temp', 0):.0f}°C)")
        except Exception:
            pass
        if not parts:
            return ""
        return "Live PC status right now: " + ", ".join(parts) + "."

    def snapshot(self) -> Dict[str, Any]:
        data: Dict[str, Any] = {}
        for part in (self.gpu, self.weather, self.network, self.disk):
            try:
                data.update(part())
            except Exception:
                pass
        return data
