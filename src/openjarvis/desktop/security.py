# ruff: noqa: E501
"""Jarvis security pack: four personal, legal tools.

1. Public lookup   - companies, public figures, open-source projects/profiles
                     from public sources (Wikipedia, GitHub's public API).
                     No dossiers on private people: no addresses, phone
                     numbers, family, or cross-site username hunting.
2. Contact book    - only what YOU tell Jarvis ("remember Rahul's email is ...",
                     "note that I discussed the internship with Rahul"), stored
                     on this laptop in ~/.openjarvis/contacts.json.
3. Breach monitor  - checks the email addresses you register as yours against
                     XposedOrNot (a free public breach database), and checks a
                     password with Have I Been Pwned's k-anonymity range API:
                     only the first 5 characters of its SHA-1 hash leave the PC.
4. Network scan    - lists the devices on YOUR private home network (ping sweep
                     + the Windows ARP table). Private address ranges only; no
                     port scanning, nothing is attacked or changed.

Every answer says what was done, what left the laptop, and what was stored.
"""

from __future__ import annotations

import concurrent.futures
import difflib
import hashlib
import ipaddress
import json
import re
import socket
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

USER_AGENT = "OpenJarvis-security/1.0 (personal assistant)"

# What chat knows about these features, so "how does the breach check work?"
# or "is the network scan safe?" get accurate answers.
SECURITY_EXPLAINER = """JARVIS SECURITY PACK (answer questions about these accurately and simply):
- Public lookup ("look up the company Infosys", "look up GitHub user torvalds"): reads public sources only,
  Wikipedia's page summary and GitHub's public profile API, and names the sources. It refuses dossiers on
  private people (home address, phone, family, tracking someone's accounts) because that is stalking and
  can be illegal; public figures, companies and public open-source profiles are fine.
- Contact book ("remember Rahul's email is rahul at gmail dot com", "note that I discussed the internship
  with Rahul", "what did I discuss with Rahul last week"): stores only what the user tells Jarvis, in
  contacts.json on this laptop. Nothing is uploaded. "Forget Rahul" deletes the contact.
- Breach monitor ("add my email ...", "check my email for breaches"): only for the user's own registered
  addresses. Sends the email address to XposedOrNot, a free public breach database, which answers with the
  names of known breaches. The startup greeting mentions new breaches. Passwords are never spoken: the user
  types one in the terminal with "jarvis security password"; Jarvis hashes it with SHA-1 and sends only the
  first 5 characters of the hash to Have I Been Pwned (k-anonymity), so the password itself never leaves the PC.
- Network scan ("scan my wifi", "who is on my network"): pings every address of the user's own private home
  network and reads the Windows ARP table to list devices (IP, MAC address, names the user gave). It only
  works on private ranges (192.168.x.x, 10.x.x.x, 172.16-31.x.x), never scans ports and changes nothing.
  The user can name devices ("call 192.168.1.5 my phone") or "trust all devices"; new unknown devices are
  reported. A MAC whose second character is 2, 6, A or E is a private/random MAC, usually a phone or tablet.
- Scanning or looking up other people's networks or accounts without permission is illegal; Jarvis refuses."""


@dataclass
class SecResult:
    ok: bool
    message: str
    data: Dict[str, Any] = field(default_factory=dict)


# ── small helpers ────────────────────────────────────────────────────────


def spoken_email(text: str) -> Optional[str]:
    """'rahul dot k at gmail dot com' / 'Rahul.K@Gmail.com.' -> 'rahul.k@gmail.com'."""
    t = (text or "").lower().strip()
    t = re.sub(r"\s+(?:at the rate(?: of)?|at)\s+", "@", t)
    t = re.sub(r"\s*\b(?:dot|period)\b\s*", ".", t)
    t = re.sub(r"\s*\b(?:underscore)\b\s*", "_", t)
    t = re.sub(r"\s*\b(?:dash|hyphen)\b\s*", "-", t)
    m = re.search(r"[a-z0-9._%+-]+\s*@\s*[a-z0-9-]+(?:\s*\.\s*[a-z0-9-]+)+", t)
    if not m:
        return None
    return re.sub(r"\s+", "", m.group(0)).strip(".")


def _json_get(opener: Callable[..., Any], url: str, timeout: float = 12.0) -> Tuple[int, Any]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with opener(req, timeout=timeout) as res:
            return getattr(res, "status", 200), json.loads(res.read().decode("utf-8", "replace") or "null")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(body)
        except ValueError:
            return exc.code, body


def _text_get(opener: Callable[..., Any], url: str, timeout: float = 12.0) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Add-Padding": "true"})
    with opener(req, timeout=timeout) as res:
        return res.read().decode("utf-8", "replace")


class _Store:
    def __init__(self, path: Path, empty: Dict[str, Any]) -> None:
        self.path = Path(path)
        self._empty = empty

    def load(self) -> Dict[str, Any]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return {**json.loads(json.dumps(self._empty)), **data}
        except (OSError, ValueError):
            return json.loads(json.dumps(self._empty))

    def save(self, data: Dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path)


# ── 2. contact book ─────────────────────────────────────────────────────


def _spoken_date(day: str) -> str:
    """'2026-12-14' -> '14 December' (said aloud)."""
    try:
        d = datetime.strptime(day, "%Y-%m-%d")
        return f"{d.day} {d:%B}"
    except ValueError:
        return day


class Contacts:
    FIELDS = {"email", "phone", "company", "role", "birthday", "github", "linkedin", "city"}

    def __init__(self, path: Path, now: Callable[[], datetime] = datetime.now) -> None:
        self.store = _Store(path, {"people": {}})
        self.now = now

    def _find(self, data: Dict[str, Any], name: str) -> Optional[str]:
        key = (name or "").strip().lower()
        people = data["people"]
        if key in people:
            return key
        close = difflib.get_close_matches(key, list(people), n=1, cutoff=0.7)  # "rahool" = "rahul"
        return close[0] if close else None

    def set(self, name: str, fieldname: str, value: str) -> SecResult:
        name, fieldname = name.strip(), fieldname.strip().lower()
        if fieldname in {"mail", "e-mail", "email address", "mail id", "email id"}:
            fieldname = "email"
        if fieldname in {"number", "phone number", "mobile", "mobile number", "contact number"}:
            fieldname = "phone"
        if fieldname == "email":
            value = spoken_email(value) or value
        data = self.store.load()
        key = self._find(data, name) or name.lower()
        person = data["people"].setdefault(key, {"name": name.title(), "notes": []})
        person[fieldname] = value.strip()
        self.store.save(data)
        return SecResult(True, f"Saved {person['name']}'s {fieldname}: {value.strip()}. It's stored only on this laptop.")

    def note(self, name: str, text: str) -> SecResult:
        data = self.store.load()
        key = self._find(data, name) or name.strip().lower()
        person = data["people"].setdefault(key, {"name": name.strip().title(), "notes": []})
        person.setdefault("notes", []).append({"date": self.now().strftime("%Y-%m-%d"), "text": text.strip()})
        self.store.save(data)
        return SecResult(True, f"Noted for {person['name']}: {text.strip()}.")

    def ask(self, name: str, fieldname: str = "", days: int = 0) -> SecResult:
        data = self.store.load()
        key = self._find(data, name)
        if key is None:
            return SecResult(False, f"I don't have anyone called {name} in your contacts. Tell me, for example: remember {name}'s email is ...")
        p = data["people"][key]
        f = (fieldname or "").lower()
        f = {"mail": "email", "number": "phone", "phone number": "phone", "mobile": "phone"}.get(f, f)
        if f and f not in {"notes", "discussion", "discuss", "talk"}:
            if p.get(f):
                return SecResult(True, f"{p['name']}'s {f} is {p[f]}.")
            return SecResult(False, f"I don't have {p['name']}'s {f} yet.")
        notes = p.get("notes", [])
        if days:
            since = (self.now() - timedelta(days=days)).strftime("%Y-%m-%d")
            notes = [n for n in notes if n["date"] >= since]
        facts = [f"{k} {v}" for k, v in p.items() if k in self.FIELDS and v]
        parts = []
        if facts and f not in {"notes", "discussion", "discuss", "talk"}:
            parts.append(f"{p['name']}: " + ", ".join(facts) + ".")
        if notes:
            parts.append("Notes: " + " ".join(f"On {_spoken_date(n['date'])}, {n['text']}." for n in notes[-5:]))
        elif f or days:
            parts.append(f"I have no notes about {p['name']}" + (f" from the last {days} days." if days else "."))
        return SecResult(True, " ".join(parts) or f"I only have {p['name']}'s name so far.", {"person": p})

    def forget(self, name: str) -> SecResult:
        data = self.store.load()
        key = self._find(data, name)
        if key is None:
            return SecResult(False, f"There's no {name} in your contacts.")
        gone = data["people"].pop(key)
        self.store.save(data)
        return SecResult(True, f"Deleted {gone['name']} and everything I had about them.")

    def names(self) -> List[str]:
        return [p["name"] for p in self.store.load()["people"].values()]


# ── 3. breach monitor ───────────────────────────────────────────────────


def email_breaches(email: str, opener: Callable[..., Any]) -> List[str]:
    """Known breaches for an email (XposedOrNot, free, no key). [] = none found."""
    status, data = _json_get(opener, "https://api.xposedornot.com/v1/check-email/" + urllib.parse.quote(email))
    if status == 404 or (isinstance(data, dict) and str(data.get("Error", "")).lower() == "not found"):
        return []
    if status != 200 or not isinstance(data, dict):
        raise RuntimeError(f"the breach database answered HTTP {status}")
    found = data.get("breaches") or []
    flat: List[str] = []
    for item in found:
        flat.extend(item if isinstance(item, list) else [item])
    return sorted({str(b) for b in flat if b})


def password_seen_count(password: str, opener: Callable[..., Any]) -> int:
    """How often a password appears in known leaks (HIBP k-anonymity: only 5 hash chars sent)."""
    digest = hashlib.sha1(password.encode("utf-8")).hexdigest().upper()  # noqa: S324 - HIBP protocol
    prefix, suffix = digest[:5], digest[5:]
    body = _text_get(opener, f"https://api.pwnedpasswords.com/range/{prefix}")
    for line in body.splitlines():
        h, _, count = line.strip().partition(":")
        if h == suffix:
            return int(count or 0)
    return 0


# ── 4. home network scan ────────────────────────────────────────────────


def _run(cmd: List[str], timeout: float = 5.0) -> str:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, creationflags=flags)  # noqa: S603
        return (out.stdout or "") + (out.stderr or "")
    except (OSError, subprocess.SubprocessError):
        return ""


def local_ip() -> str:
    """This laptop's address on the home network (no packet is sent)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return ""
    finally:
        s.close()


def home_network(ip: str) -> Optional[ipaddress.IPv4Network]:
    """The /24 around a PRIVATE address; None for anything public."""
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return None
    if not (addr.version == 4 and addr.is_private) or addr.is_loopback or addr.is_link_local:
        return None
    return ipaddress.ip_network(f"{ip}/24", strict=False)


_ARP_WIN = re.compile(r"^\s*(\d+\.\d+\.\d+\.\d+)\s+([0-9a-f]{2}(?:-[0-9a-f]{2}){5})\s+(\w+)", re.I | re.M)
_ARP_NIX = re.compile(r"\((\d+\.\d+\.\d+\.\d+)\) at ([0-9a-f]{1,2}(?::[0-9a-f]{1,2}){5})", re.I)


def parse_arp(text: str) -> Dict[str, str]:
    table: Dict[str, str] = {}
    for ip, mac, _kind in _ARP_WIN.findall(text):
        table[ip] = mac.lower().replace("-", ":")
    for ip, mac in _ARP_NIX.findall(text):
        table[ip] = mac.lower()
    return table


def private_mac(mac: str) -> bool:
    """Randomised 'private Wi-Fi address' (phones/tablets usually)."""
    return len(mac) > 1 and mac[1].lower() in "26ae"


def scan_network(
    network: ipaddress.IPv4Network,
    run: Callable[[List[str], float], str] = _run,
    *,
    workers: int = 64,
) -> Dict[str, str]:
    """Ping every host once (fills the ARP table), then read the ARP table.
    Returns {ip: mac} for the devices that answered or are known to Windows."""
    windows = sys.platform == "win32"

    def ping(ip: str) -> None:
        run(["ping", "-n", "1", "-w", "400", ip] if windows else ["ping", "-c", "1", "-W", "1", ip], 3.0)

    hosts = [str(h) for h in network.hosts()]
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(ping, hosts))
    table = parse_arp(run(["arp", "-a"], 8.0))
    return {
        ip: mac
        for ip, mac in table.items()
        if ipaddress.ip_address(ip) in network
        and mac not in {"ff:ff:ff:ff:ff:ff", "00:00:00:00:00:00"}
        and not ip.endswith(".255")
    }


# ── 1. public lookup ────────────────────────────────────────────────────

_PRIVATE_PERSON = re.compile(
    r"\b(?:home address|where (?:does|do|is) .{0,30}\b(?:live|stay)|lives? at|phone number of|mobile number of|"
    r"personal (?:number|email|details)|family members?|girlfriend|boyfriend|track|stalk|locate|dox|find (?:all )?(?:his|her|their) accounts?)\b",
    re.I,
)


def lookup_public(query: str, opener: Callable[..., Any]) -> SecResult:
    q = (query or "").strip(" .?!")
    if not q:
        return SecResult(False, "Who or what should I look up?")
    if _PRIVATE_PERSON.search(q):
        return SecResult(
            False,
            "I won't look up private details like where someone lives, their phone number or their accounts: "
            "that's stalking, and it can be illegal. I can look up companies, public figures and public "
            "open-source profiles.",
        )
    sources: List[str] = []
    parts: List[str] = []
    gh = re.match(r"^(?:the )?github (?:user|profile|account|org(?:anization)?|organisation)\s+@?([\w-]{1,39})$", q, re.I)
    if gh:
        status, data = _json_get(opener, "https://api.github.com/users/" + gh.group(1))
        if status != 200 or not isinstance(data, dict):
            return SecResult(False, f"GitHub has no public profile called {gh.group(1)}.")
        name = data.get("name") or data.get("login")
        bits = [f"{name} on GitHub ({data.get('type', 'User').lower()})"]
        if data.get("bio"):
            bits.append(f"bio: {data['bio'].strip()}")
        if data.get("company"):
            bits.append(f"company: {data['company'].strip()}")
        bits.append(f"{data.get('public_repos', 0)} public repositories, {data.get('followers', 0)} followers")
        status, repos = _json_get(opener, f"https://api.github.com/users/{gh.group(1)}/repos?sort=updated&per_page=30")
        if status == 200 and isinstance(repos, list) and repos:
            top = sorted(repos, key=lambda r: -int(r.get("stargazers_count") or 0))[:3]
            bits.append("most-starred repos: " + ", ".join(f"{r['name']} ({r.get('stargazers_count', 0)} stars)" for r in top))
        parts.append("; ".join(bits) + ".")
        sources.append(data.get("html_url") or f"https://github.com/{gh.group(1)}")
    else:
        topic = re.sub(r"^(?:the )?(?:company|organisation|organization|person|public figure)\s+", "", q, flags=re.I)
        status, found = _json_get(
            opener,
            "https://en.wikipedia.org/w/api.php?action=opensearch&limit=1&namespace=0&format=json&search="
            + urllib.parse.quote(topic),
        )
        title = found[1][0] if status == 200 and isinstance(found, list) and len(found) > 1 and found[1] else ""
        if not title:
            return SecResult(
                False,
                f"I couldn't find a public encyclopedia page for {topic}. I only look up companies, public "
                "figures and projects; for a GitHub profile say: look up GitHub user and the username.",
            )
        status, page = _json_get(opener, "https://en.wikipedia.org/api/rest_v1/page/summary/" + urllib.parse.quote(title.replace(" ", "_")))
        if status != 200 or not isinstance(page, dict):
            return SecResult(False, f"Wikipedia didn't return the page for {title}.")
        extract = re.split(r"(?<=[.!?])\s+", (page.get("extract") or "").strip())
        parts.append(" ".join(extract[:3]))
        sources.append(((page.get("content_urls") or {}).get("desktop") or {}).get("page") or f"https://en.wikipedia.org/wiki/{title}")
    msg = " ".join(parts) + " Source: " + ", ".join(sources) + ". I only read public pages; nothing about you was sent."
    return SecResult(True, msg, {"sources": sources})


# ── the facade the assistant calls ──────────────────────────────────────


class SecurityPack:
    def __init__(
        self,
        home: Path,
        *,
        opener: Optional[Callable[..., Any]] = None,
        run: Callable[[List[str], float], str] = _run,
        my_ip: Callable[[], str] = local_ip,
        now: Callable[[], datetime] = datetime.now,
    ) -> None:
        self.home = Path(home)
        self.opener = opener or urllib.request.urlopen
        self.run = run
        self.my_ip = my_ip
        self.now = now
        self.state = _Store(self.home / "security.json", {"emails": [], "breaches": {}, "devices": {}, "last_scan": {}})
        self.contacts = Contacts(self.home / "contacts.json", now=now)

    # emails ---------------------------------------------------------------
    def add_email(self, spoken: str) -> SecResult:
        email = spoken_email(spoken)
        if not email:
            return SecResult(False, "I didn't catch a full email address. Say it like: rahul dot k at gmail dot com.")
        data = self.state.load()
        if email not in data["emails"]:
            data["emails"].append(email)
            self.state.save(data)
        return SecResult(True, f"Added {email} as your email. I'll check it for data breaches; say 'check my email for breaches' any time.")

    def remove_email(self, spoken: str) -> SecResult:
        email = spoken_email(spoken) or ""
        data = self.state.load()
        if email not in data["emails"]:
            return SecResult(False, f"{email or 'That'} isn't on your list.")
        data["emails"].remove(email)
        data["breaches"].pop(email, None)
        self.state.save(data)
        return SecResult(True, f"Removed {email}.")

    def check_breaches(self) -> SecResult:
        data = self.state.load()
        if not data["emails"]:
            return SecResult(False, "You haven't added an email yet. Say: add my email, then the address. I only check your own addresses.")
        lines, new_total, errors = [], 0, []
        for email in data["emails"]:
            try:
                found = email_breaches(email, self.opener)
            except Exception as exc:
                errors.append(f"{email}: {exc}")
                continue
            before = set(data["breaches"].get(email, []))
            new = sorted(set(found) - before)
            new_total += len(new)
            data["breaches"][email] = found
            if not found:
                lines.append(f"{email}: no known breaches.")
            else:
                lines.append(
                    f"{email} appears in {len(found)} breach{'es' if len(found) != 1 else ''}: {', '.join(found[:6])}"
                    + (" and more" if len(found) > 6 else "")
                    + (f" ({len(new)} new since last check)" if before and new else "")
                    + "."
                )
        data["breach_checked"] = self.now().strftime("%Y-%m-%d")
        self.state.save(data)
        msg = " ".join(lines)
        if any("appears in" in ln for ln in lines):
            msg += " Change the password on those sites, and anywhere you reused it, and turn on two-step login."
        if errors:
            msg += " I couldn't check " + "; ".join(errors) + "."
        msg += " How it works: I sent only the email address to XposedOrNot, a free public breach database."
        return SecResult(not errors or bool(lines), msg, {"new": new_total})

    # network ----------------------------------------------------------------
    def scan(self) -> SecResult:
        mine = self.my_ip()
        net = home_network(mine)
        if net is None:
            return SecResult(False, "You don't seem to be on a private home network right now, so I won't scan. I only scan your own Wi-Fi or LAN.")
        devices = scan_network(net, self.run)
        data = self.state.load()
        known = data["devices"]
        lines, unknown = [], []
        for ip in sorted(devices, key=lambda a: int(a.rsplit(".", 1)[1])):
            mac = devices[ip]
            label = known.get(mac) or ("this laptop" if ip == mine else "")
            if not label:
                unknown.append(ip)
                label = "unknown" + (" (private MAC, likely a phone or tablet)" if private_mac(mac) else "")
            lines.append(f"{ip} {label}")
        if mine and mine not in devices:
            lines.insert(0, f"{mine} this laptop")
        data["last_scan"] = {"at": self.now().strftime("%Y-%m-%d %H:%M"), "devices": devices, "unknown": unknown}
        self.state.save(data)
        count = len(devices) + (0 if mine in devices else 1)
        msg = f"I found {count} device{'s' if count != 1 else ''} on your network {net}: " + "; ".join(lines) + "."
        if unknown:
            msg += (
                f" {len(unknown)} {'is' if len(unknown) == 1 else 'are'} not named yet. If you recognise one, say "
                f"for example: call {unknown[0]} my phone. If you don't, change your Wi-Fi password."
            )
        msg += " How it works: I pinged each address on your own network once and read Windows' device table; no ports were scanned and nothing was changed."
        return SecResult(True, msg, {"devices": devices, "unknown": unknown})

    def name_device(self, ip: str, name: str) -> SecResult:
        data = self.state.load()
        last = (data.get("last_scan") or {}).get("devices", {})
        if ip.isdigit():  # "call device 5 my phone" = the .5 address of the last scan
            ip = next((a for a in last if a.rsplit(".", 1)[1] == ip), ip)
        mac = last.get(ip)
        if not mac:
            return SecResult(False, f"I haven't seen {ip} in the last scan. Say 'scan my network' first.")
        data["devices"][mac] = name.strip()
        self.state.save(data)
        return SecResult(True, f"Okay, {ip} is {name.strip()}. I'll recognise it by its hardware address from now on.")

    def trust_all(self) -> SecResult:
        data = self.state.load()
        last = (data.get("last_scan") or {}).get("devices", {})
        if not last:
            return SecResult(False, "Scan your network first, then I can mark the devices as yours.")
        for ip, mac in last.items():
            data["devices"].setdefault(mac, f"device {ip}")
        self.state.save(data)
        return SecResult(True, f"Marked all {len(last)} devices as yours. I'll tell you when a new one joins.")

    # morning greeting ----------------------------------------------------------
    def status_line(self) -> str:
        """One short line for the welcome briefing (from saved results, no network)."""
        data = self.state.load()
        bits = []
        if data["emails"]:
            hit = [e for e, b in data["breaches"].items() if b]
            bits.append(
                f"{len(hit)} of your {len(data['emails'])} email{'s' if len(data['emails']) != 1 else ''} appear in known breaches"
                if hit
                else "no known breaches for your email" + ("s" if len(data["emails"]) != 1 else "")
            )
        unknown = (data.get("last_scan") or {}).get("unknown") or []
        if data.get("last_scan"):
            bits.append(f"{len(unknown)} unknown device{'s' if len(unknown) != 1 else ''} on your Wi-Fi" if unknown else "no unknown devices on your Wi-Fi")
        return ("Security: " + ", and ".join(bits) + ".") if bits else ""

    def daily_check(self) -> str:
        """Background check at startup: breaches once a day, a network scan. Returns news worth saying."""
        data = self.state.load()
        news = []
        if data["emails"] and data.get("breach_checked") != self.now().strftime("%Y-%m-%d"):
            r = self.check_breaches()
            if r.data.get("new"):
                news.append(f"{r.data['new']} new breach{'es' if r.data['new'] != 1 else ''} for your email")
        if data["devices"]:  # only once you've named/trusted your devices
            r = self.scan()
            if r.data.get("unknown"):
                news.append(f"{len(r.data['unknown'])} unknown device{'s' if len(r.data['unknown']) != 1 else ''} on your Wi-Fi")
        return ("Security alert: " + " and ".join(news) + ". Ask me for details.") if news else ""

    def handle(self, op: str, **p: Any) -> SecResult:
        """One entry point for the assistant's 'security' action."""
        op = (op or "").lower()
        if op == "lookup":
            return lookup_public(p.get("query", ""), self.opener)
        if op == "add_email":
            return self.add_email(p.get("text", ""))
        if op == "remove_email":
            return self.remove_email(p.get("text", ""))
        if op == "breach":
            return self.check_breaches()
        if op == "scan":
            return self.scan()
        if op == "name_device":
            return self.name_device(p.get("ip", ""), p.get("name", ""))
        if op == "trust_all":
            return self.trust_all()
        if op == "contact_set":
            return self.contacts.set(p.get("name", ""), p.get("field", ""), p.get("value", ""))
        if op == "contact_note":
            return self.contacts.note(p.get("name", ""), p.get("text", ""))
        if op == "contact_ask":
            return self.contacts.ask(p.get("name", ""), p.get("field", ""), int(p.get("days") or 0))
        if op == "contact_forget":
            return self.contacts.forget(p.get("name", ""))
        if op == "password_help":
            return SecResult(
                True,
                "For your safety I never listen to passwords out loud. In the terminal, type: jarvis security "
                "password. It hides what you type and sends only the first 5 characters of the password's "
                "SHA-1 hash to Have I Been Pwned, so the password itself never leaves this laptop.",
            )
        if op == "status":
            line = self.status_line()
            return SecResult(True, line or "No security checks yet. Say 'add my email' and 'scan my network' to start.")
        return SecResult(False, f"I don't know the security command {op}.")



