# ruff: noqa: E501
"""Security pack: public lookup, contact book, breach monitor, home network scan."""

import hashlib
import io
import json
import urllib.error
from datetime import datetime

import pytest

from openjarvis.desktop.router import parse_rules
from openjarvis.desktop.security import (
    SecurityPack,
    home_network,
    parse_arp,
    private_mac,
    spoken_email,
)


class _Resp(io.BytesIO):
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class Net:
    """Fake internet: {url substring: (status, body)}; records every URL."""

    def __init__(self, routes):
        self.routes, self.urls = routes, []

    def __call__(self, req, timeout=None):
        url = req.full_url
        self.urls.append(url)
        for key, (status, body) in self.routes.items():
            if key in url:
                data = body if isinstance(body, (bytes, str)) else json.dumps(body)
                data = data.encode() if isinstance(data, str) else data
                if status != 200:
                    raise urllib.error.HTTPError(url, status, "x", {}, io.BytesIO(data))
                return _Resp(data)
        raise AssertionError(f"unexpected request {url}")


def pack(tmp_path, routes=None, run=None, ip="192.168.1.10"):
    net = Net(routes or {})
    p = SecurityPack(
        tmp_path, opener=net, run=run or (lambda cmd, t: ""), my_ip=lambda: ip,
        now=lambda: datetime(2026, 12, 14, 9, 0),
    )
    return p, net


# ── voice commands ─────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "said, op, extra",
    [
        ("look up the company Infosys", "lookup", {"query": "the company infosys"}),
        ("look up github user torvalds", "lookup", {"query": "github user torvalds"}),
        ("add my email rahul dot k at gmail dot com", "add_email", {"text": "rahul dot k at gmail dot com"}),
        ("check if my email has been leaked", "breach", {}),
        ("have my accounts been hacked", "breach", {}),
        ("check if my password has been leaked", "password_help", {}),
        ("scan my wifi", "scan", {}),
        ("who is connected to my wifi", "scan", {}),
        ("are there any unknown devices", "scan", {}),
        ("call 192.168.1.5 my phone", "name_device", {"ip": "192.168.1.5", "name": "phone"}),
        ("trust all devices", "trust_all", {}),
        ("remember Rahul's email is rahul at gmail dot com", "contact_set", {"name": "rahul", "field": "email"}),
        ("note that I discussed the internship with Rahul", "contact_note", {"name": "rahul"}),
        ("what is Rahul's phone number", "contact_ask", {"name": "rahul", "field": "phone number"}),
        ("what did I discuss with Rahul last week", "contact_ask", {"name": "rahul", "days": 14}),
        ("forget contact Rahul", "contact_forget", {"name": "rahul"}),
        ("security status", "status", {}),
    ],
)
def test_voice_commands(said, op, extra):
    intent = parse_rules(said)
    assert intent.action is not None and intent.action.name == "security", said
    assert intent.action.params["op"] == op
    for k, v in extra.items():
        assert intent.action.params[k] == v, (k, intent.action.params)


@pytest.mark.parametrize(
    "said",
    [
        "turn off wifi", "remember to buy milk", "open youtube", "what is python", "scan this", "look up the weather",
        # questions about a feature are answered, not run
        "is the network scan safe", "how does the breach check work", "is it legal to scan my wifi",
        "explain how you check my email for leaks",
    ],
)
def test_other_commands_are_not_taken(said):
    intent = parse_rules(said)
    assert intent.action is None or intent.action.name != "security", said


def test_spoken_emails():
    assert spoken_email("rahul dot k at gmail dot com") == "rahul.k@gmail.com"
    assert spoken_email("My mail is Perarasu.M@Gmail.com.") == "perarasu.m@gmail.com"
    assert spoken_email("mahi underscore 07 at the rate yahoo dot co dot in") == "mahi_07@yahoo.co.in"
    assert spoken_email("no address here") is None


# ── 1. public lookup ───────────────────────────────────────────────────


def test_company_lookup_reads_wikipedia_and_names_the_source(tmp_path):
    p, net = pack(tmp_path, {
        "opensearch": (200, ["infosys", ["Infosys"], [""], ["https://en.wikipedia.org/wiki/Infosys"]]),
        "page/summary/Infosys": (200, {
            "extract": "Infosys Limited is an Indian multinational IT company. It is headquartered in Bengaluru. It was founded in 1981. More text.",
            "content_urls": {"desktop": {"page": "https://en.wikipedia.org/wiki/Infosys"}},
        }),
    })
    r = p.handle("lookup", query="the company infosys")
    assert r.ok and "Indian multinational" in r.message and "founded in 1981" in r.message
    assert "More text" not in r.message and "Source: https://en.wikipedia.org/wiki/Infosys" in r.message


def test_github_lookup_uses_the_public_api(tmp_path):
    p, net = pack(tmp_path, {
        "/users/torvalds/repos": (200, [{"name": "linux", "stargazers_count": 200000}, {"name": "subsurface", "stargazers_count": 3000}]),
        "/users/torvalds": (200, {"login": "torvalds", "name": "Linus Torvalds", "type": "User", "public_repos": 9,
                                   "followers": 250000, "html_url": "https://github.com/torvalds"}),
    })
    r = p.handle("lookup", query="github user torvalds")
    assert r.ok and "Linus Torvalds" in r.message and "linux (200000 stars)" in r.message


def test_private_person_dossiers_are_refused_without_any_request(tmp_path):
    p, net = pack(tmp_path)
    for q in ("where does Priya Sharma live", "phone number of my neighbour", "find all his accounts"):
        r = p.handle("lookup", query=q)
        assert not r.ok and "stalking" in r.message
    assert net.urls == []


# ── 2. contact book ────────────────────────────────────────────────────


def test_contact_book_remembers_only_what_you_say(tmp_path):
    p, _ = pack(tmp_path)
    assert p.handle("contact_set", name="rahul", field="email", value="rahul at gmail dot com").ok
    p.handle("contact_set", name="rahul", field="phone number", value="98400 12345")
    p.handle("contact_note", name="rahul", text="discussed the internship")
    assert p.handle("contact_ask", name="Rahul", field="email").message == "Rahul's email is rahul@gmail.com."
    assert "98400 12345" in p.handle("contact_ask", name="rahul", field="phone").message
    last_week = p.handle("contact_ask", name="rahool", field="notes", days=14).message  # fuzzy name
    assert "discussed the internship" in last_week and "On 14 December" in last_week
    assert not p.handle("contact_ask", name="Priya").ok
    assert p.handle("contact_forget", name="rahul").ok
    assert not p.handle("contact_ask", name="rahul").ok
    assert json.loads((tmp_path / "contacts.json").read_text())["people"] == {}


# ── 3. breaches ────────────────────────────────────────────────────────


def test_breach_check_for_your_own_email(tmp_path):
    p, net = pack(tmp_path, {
        "check-email/me%40gmail.com": (200, {"breaches": [["Canva", "LinkedIn"]]}),
        "check-email/clean%40gmail.com": (404, {"Error": "Not found"}),
    })
    assert not p.handle("breach").ok  # nothing registered yet
    p.handle("add_email", text="me at gmail dot com")
    p.handle("add_email", text="clean at gmail dot com")
    r = p.handle("breach")
    assert "me@gmail.com appears in 2 breaches: Canva, LinkedIn" in r.message
    assert "clean@gmail.com: no known breaches" in r.message
    assert "sent only the email address" in r.message
    assert p.status_line() == "Security: 1 of your 2 emails appear in known breaches."


def test_password_check_sends_only_five_hash_characters(tmp_path):
    from openjarvis.desktop.security import password_seen_count

    digest = hashlib.sha1(b"password123").hexdigest().upper()
    net = Net({"range/" + digest[:5]: (200, f"{digest[5:]}:251682\r\nAAAAABBBBBCCCCCDDDDDEEEEEFFFFF00000:3\r\n")})
    assert password_seen_count("password123", net) == 251682
    assert net.urls == ["https://api.pwnedpasswords.com/range/" + digest[:5]]
    assert "password123" not in net.urls[0] and digest[5:] not in net.urls[0]
    assert "never leaves this laptop" in SecurityPack(".", opener=net).handle("password_help").message


# ── 4. home network ────────────────────────────────────────────────────

ARP_WINDOWS = """
Interface: 192.168.1.10 --- 0x7
  Internet Address      Physical Address      Type
  192.168.1.1           a4-2b-b0-11-22-33     dynamic
  192.168.1.5           da-11-22-33-44-55     dynamic
  192.168.1.20          00-1a-2b-3c-4d-5e     dynamic
  192.168.1.255         ff-ff-ff-ff-ff-ff     static
  224.0.0.22            01-00-5e-00-00-16     static
"""


def test_arp_and_mac_helpers():
    table = parse_arp(ARP_WINDOWS)
    assert table["192.168.1.1"] == "a4:2b:b0:11:22:33" and "224.0.0.22" in table
    assert private_mac("da:11:22:33:44:55") and not private_mac("a4:2b:b0:11:22:33")
    assert str(home_network("192.168.1.10")) == "192.168.1.0/24"
    assert home_network("8.8.8.8") is None and home_network("127.0.0.1") is None


def test_scan_lists_devices_and_learns_names(tmp_path):
    pings = []

    def run(cmd, timeout):
        if cmd[0] == "ping":
            pings.append(cmd[-1])
            return ""
        return ARP_WINDOWS

    p, net = pack(tmp_path, run=run)
    r = p.handle("scan")
    assert len(pings) == 254 and all(ip.startswith("192.168.1.") for ip in pings)
    assert "192.168.1.5 unknown (private MAC, likely a phone or tablet)" in r.message
    assert "192.168.1.10 this laptop" in r.message and "224.0.0.22" not in r.message
    assert "no ports were scanned" in r.message and net.urls == []
    assert p.handle("name_device", ip="5", name="my phone").ok
    p.handle("trust_all")
    again = p.handle("scan")
    assert "192.168.1.5 my phone" in again.message and not again.data["unknown"]
    assert p.status_line() == "Security: no unknown devices on your Wi-Fi."


def test_public_networks_are_never_scanned(tmp_path):
    calls = []
    p, _ = pack(tmp_path, run=lambda cmd, t: calls.append(cmd) or "", ip="49.37.10.20")
    r = p.handle("scan")
    assert not r.ok and "only scan your own" in r.message and calls == []


def test_daily_check_reports_only_news(tmp_path):
    p, _ = pack(tmp_path, {"check-email/": (200, {"breaches": [["Canva"]]})})
    assert p.daily_check() == ""  # nothing registered: nothing checked
    p.handle("add_email", text="me at gmail dot com")
    p.state.save({**p.state.load(), "breaches": {"me@gmail.com": []}})
    assert p.daily_check() == "Security alert: 1 new breach for your email. Ask me for details."
    assert p.daily_check() == ""  # once a day
