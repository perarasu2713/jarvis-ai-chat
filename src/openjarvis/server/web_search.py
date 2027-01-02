# ruff: noqa: E501
"""Free web search and page reading for Deep Research.

Search, best first (each one backs up the one before):
  1. Tavily with a free key (TAVILY_API_KEY, 1,000 searches a month, no card)
  2. Tavily without a key (free, for light use)
  3. DuckDuckGo through ddgs (often refuses cloud servers' addresses)
  4. Wikipedia's search API (always open, background facts only)

Tavily returns the text of each page. Pages that come without text are read
directly by :func:`read_page`, which only ever connects to public addresses.
"""

from __future__ import annotations

import asyncio
import html.parser
import io
import logging
import os
import re
import socket
import time
from collections import OrderedDict
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, quote, urljoin, urlsplit

import httpx

logger = logging.getLogger("openjarvis.server.web_search")
# shows in the host's log page (Render > Logs)
server_log = logging.getLogger("uvicorn.error")

Row = Dict[str, Any]  # title, url, text (snippet), raw (page text or ""), date, score

MAX_PAGE_BYTES = 3 * 1024 * 1024
MAX_PAGE_CHARS = 40_000
MAX_MARKUP_CHARS = 1_500_000
USER_AGENT = "Mozilla/5.0 (compatible; JarvisResearch/1.0; +https://github.com/perarasu2713/jarvis-ai-chat)"


# ── search services ─────────────────────────────────────────────────────


class SearchDown(RuntimeError):
    """This service can't be used now; skip it for ``seconds``."""

    def __init__(self, why: str, seconds: float) -> None:
        super().__init__(why)
        self.seconds = seconds


_skip_until: Dict[str, float] = {}
_cache: "OrderedDict[str, Tuple[float, List[Row], str]]" = OrderedDict()
CACHE_SECONDS, CACHE_SIZE = 1800, 40
_ddgs_lock = asyncio.Lock()


def reset() -> None:
    _skip_until.clear()
    _cache.clear()


def tavily_key() -> str:
    key = os.environ.get("TAVILY_API_KEY", "").strip()
    if key:
        return key
    try:
        from openjarvis.server.cloud_router import _load_keys

        return _load_keys().get("TAVILY_API_KEY", "").strip()
    except Exception:
        return ""


def _real_address(url: str) -> str:
    """A page opened through Google Translate or a Google redirect -> the page itself."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if host == "translate.google.com" or (host in ("www.google.com", "google.com") and parts.path == "/url"):
        inner = parse_qs(parts.query)
        for name in ("u", "url", "q"):
            if inner.get(name, [""])[0].startswith(("http://", "https://")):
                return inner[name][0]
    return url


def _row(title: Any, url: Any, text: Any, raw: Any = "", date: Any = "", score: Any = None) -> Optional[Row]:
    url = _real_address(str(url or "").strip())
    if urlsplit(url).scheme not in ("http", "https"):
        return None
    return {
        "title": " ".join(str(title or url).split())[:200],
        "url": url,
        "text": str(text or "")[:2000],
        "raw": str(raw or "")[:MAX_PAGE_CHARS],
        "date": str(date or "")[:40],
        "score": float(score) if isinstance(score, (int, float)) else None,
    }


async def _tavily(client: httpx.AsyncClient, query: str, limit: int, topic: str, key: str) -> List[Row]:
    base = os.environ.get("JARVIS_TAVILY_BASE", "https://api.tavily.com").rstrip("/")
    headers = {"Authorization": f"Bearer {key}"} if key else {"X-Tavily-Access-Mode": "keyless"}
    body = {
        "query": query[:390],
        "search_depth": "basic",  # 1 credit
        "topic": topic if topic in ("general", "news", "finance") else "general",
        "max_results": limit,
        "include_raw_content": True,
        "include_published_date": True,
    }
    for attempt in (1, 2):
        r = await client.post(f"{base}/search", json=body, headers=headers, timeout=25)
        if r.status_code == 429 and attempt == 1:
            try:
                wait = float(r.headers.get("retry-after", "1"))
            except ValueError:
                wait = 1.0
            if wait <= 3:
                await asyncio.sleep(max(0.5, wait))
                continue
        break
    if r.status_code in (401, 403):
        raise SearchDown("the key was refused" if key else "access without a key was refused", 1800)
    if r.status_code in (432, 433):
        raise SearchDown("this month's free searches are used up", 6 * 3600)
    if r.status_code == 429:
        raise SearchDown("too many searches just now", 60 if key else 600)
    if r.status_code >= 400:
        raise SearchDown(f"HTTP {r.status_code}", 60)
    try:
        rows = r.json().get("results")
    except (ValueError, AttributeError):
        rows = None
    if not isinstance(rows, list):  # without a key, the limit comes as a plain message
        raise SearchDown("it sent no results list (limit reached?)", 600)
    out = [_row(x.get("title"), x.get("url"), x.get("content"), x.get("raw_content"), x.get("published_date"), x.get("score"))
           for x in rows if isinstance(x, dict)]
    return [x for x in out if x]


async def _ddgs(query: str, limit: int) -> List[Row]:
    def go() -> List[Any]:
        from ddgs import DDGS

        return list(DDGS(timeout=7).text(query, max_results=limit) or [])

    try:
        async with _ddgs_lock:  # one at a time: it blocks bursts
            if _skip_until.get("duckduckgo", 0) > time.time():
                raise SearchDown("blocked a moment ago", _skip_until["duckduckgo"] - time.time())
            try:
                rows = await asyncio.wait_for(asyncio.to_thread(go), timeout=9)
            except Exception as exc:
                if "no results" not in str(exc).lower():
                    _skip_until["duckduckgo"] = time.time() + 180
                raise
    except SearchDown:
        raise
    except ImportError:
        raise SearchDown("ddgs isn't installed", 24 * 3600) from None
    except Exception as exc:
        # "no results" is an answer, not a fault
        if "no results" in str(exc).lower():
            return []
        raise SearchDown(type(exc).__name__, 180) from None
    out = [_row(r.get("title"), r.get("href") or r.get("url"), r.get("body")) for r in rows if isinstance(r, dict)]
    return [x for x in out if x]


async def _wikipedia(client: httpx.AsyncClient, query: str, limit: int) -> List[Row]:
    base = os.environ.get("JARVIS_WIKIPEDIA_BASE", "https://en.wikipedia.org").rstrip("/")
    r = await client.get(
        f"{base}/w/api.php",
        params={"action": "query", "format": "json", "generator": "search", "gsrsearch": query[:280], "gsrlimit": min(limit, 4),
                "prop": "extracts|info", "inprop": "url", "explaintext": 1, "exintro": 1, "exlimit": "max"},
        headers={"User-Agent": USER_AGENT},
        timeout=12,
    )
    if r.status_code >= 400:
        raise SearchDown(f"HTTP {r.status_code}", 120)
    pages = (r.json().get("query") or {}).get("pages") or {}
    out = []
    for p in sorted(pages.values(), key=lambda x: x.get("index", 99)):
        title = p.get("title", "")
        url = p.get("fullurl") or f"https://en.wikipedia.org/wiki/{quote(title.replace(' ', '_'))}"
        out.append(_row(f"{title} - Wikipedia", url, p.get("extract"), p.get("extract")))
    return [x for x in out if x]


async def encyclopedia(title: str, client: httpx.AsyncClient) -> Optional[Row]:
    """The Wikipedia article about *title*, as one solid source among others.
    Never raises: research goes on without it."""
    try:
        rows = await asyncio.wait_for(_wikipedia(client, title, 1), timeout=6)
    except Exception as exc:
        logger.info("no encyclopedia article: %s", type(exc).__name__)
        return None
    # no "raw": the whole article is read, not only its introduction
    return {**rows[0], "raw": "", "score": 0.7} if rows else None


async def search(query: str, *, limit: int = 6, topic: str = "general", client: Optional[httpx.AsyncClient] = None) -> Tuple[List[Row], str]:
    """(results, service used). ([], "") when no service could be reached."""
    query = " ".join(query.split())
    cache_key = f"{topic}|{limit}|{query.lower()}"
    hit = _cache.get(cache_key)
    if hit and time.time() - hit[0] < CACHE_SECONDS:
        return [dict(r) for r in hit[1]], hit[2]
    own = client is None
    client = client or httpx.AsyncClient(follow_redirects=False)
    answered = ""
    try:
        key = tavily_key()
        services: List[Tuple[str, Any]] = []
        if key:
            services.append(("tavily", lambda: _tavily(client, query, limit, topic, key)))
        services += [
            ("tavily (no key)", lambda: _tavily(client, query, limit, topic, "")),
            ("duckduckgo", lambda: _ddgs(query, limit)),
            ("wikipedia", lambda: _wikipedia(client, query, limit)),
        ]
        for name, call in services:
            if _skip_until.get(name, 0) > time.time():
                continue
            try:
                rows = await call()
            except SearchDown as exc:
                _skip_until[name] = time.time() + exc.seconds
                server_log.warning("Web search: %s unavailable: %s", name, exc)
                continue
            except Exception as exc:
                _skip_until[name] = time.time() + 60
                server_log.warning("Web search: %s failed: %s", name, type(exc).__name__)
                continue
            answered = answered or name
            if rows:
                _cache[cache_key] = (time.time(), [dict(r) for r in rows], name)
                while len(_cache) > CACHE_SIZE:
                    _cache.popitem(last=False)
                return rows, name
        return [], answered
    finally:
        if own:
            await client.aclose()


# ── reading a page ──────────────────────────────────────────────────────


def public_address(host: str) -> str:
    """One public IP of *host*. Raises when any of its addresses is private,
    so a link can't make this server open something inside its own network."""
    from openjarvis.security.ssrf import is_private_ip

    infos = socket.getaddrinfo(host, None, socket.AF_UNSPEC, socket.SOCK_STREAM)
    ips = [i[4][0] for i in infos]
    if not ips or any(is_private_ip(ip) for ip in ips):
        raise ValueError("not a public address")
    return next((ip for ip in ips if ":" not in ip), ips[0])


async def read_page(url: str, client: httpx.AsyncClient) -> str:
    """The readable text of a public web page or PDF ("" when it can't be read).

    Connects to the address that was checked (not to a second DNS answer), and
    checks again after every redirect.
    """
    try:
        for _hop in range(4):
            u = httpx.URL(url)
            if u.scheme not in ("http", "https") or not u.host or u.port not in (None, 80, 443) or u.userinfo:
                return ""
            ip = await asyncio.wait_for(asyncio.to_thread(public_address, u.host), timeout=5)
            request = client.build_request(
                "GET",
                u.copy_with(host=ip),
                headers={"Host": u.netloc.decode("ascii"), "User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml,application/pdf,text/plain;q=0.9",
                         "Accept-Language": "en,*;q=0.5"},
                extensions={"sni_hostname": u.host, "timeout": {"connect": 5, "read": 8, "write": 5, "pool": 5}},
            )
            r = await client.send(request, stream=True, follow_redirects=False)
            try:
                if r.is_redirect:
                    url = urljoin(str(u), r.headers.get("location", ""))
                    continue
                kind = r.headers.get("content-type", "").lower()
                if r.status_code != 200 or not ("html" in kind or "text/plain" in kind or "pdf" in kind):
                    return ""
                data = bytearray()
                async for chunk in r.aiter_bytes():
                    data += chunk
                    if len(data) > MAX_PAGE_BYTES:
                        if "pdf" in kind:
                            return ""
                        break
            finally:
                await r.aclose()
            if "pdf" in kind:
                return await asyncio.to_thread(pdf_text, bytes(data))
            m = re.search(r"charset=([\w-]+)", kind)
            try:
                markup = bytes(data).decode(m.group(1) if m else "utf-8", "replace")
            except LookupError:
                markup = bytes(data).decode("utf-8", "replace")
            if "text/plain" in kind:
                return markup[:MAX_PAGE_CHARS]
            return (await asyncio.to_thread(page_text, markup))[:MAX_PAGE_CHARS]
    except Exception as exc:
        logger.info("couldn't read a page: %s", type(exc).__name__)
    return ""


def pdf_text(data: bytes, pages: int = 15) -> str:
    try:
        import pypdfium2 as pdfium

        pdf = pdfium.PdfDocument(io.BytesIO(data))
        try:
            return "\n\n".join(pdf[i].get_textpage().get_text_range() for i in range(min(len(pdf), pages)))[:MAX_PAGE_CHARS]
        finally:
            pdf.close()
    except Exception:
        return ""


class _Page(html.parser.HTMLParser):
    """Collects readable text, and separately the text inside <article>/<main>.
    One pass with a stack depth limit, so a hostile page can't make it slow."""

    SKIP = frozenset("script style noscript nav header footer aside form svg iframe button template select".split())
    BLOCK = frozenset("p div br li tr h1 h2 h3 h4 h5 h6 section article main table ul ol dl dd dt pre blockquote figcaption".split())

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.all: List[str] = []
        self.main: List[str] = []
        self.title: List[str] = []
        self.skip = self.inside = 0
        self.in_title = False

    def _add(self, text: str) -> None:
        self.all.append(text)
        if self.inside:
            self.main.append(text)

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        if tag in self.SKIP:
            self.skip += 1
        elif tag == "title":
            self.in_title = True
        elif tag in ("article", "main"):
            self.inside += 1
        if not self.skip:
            if tag in self.BLOCK:
                self._add("\n")
            elif tag in ("td", "th"):
                self._add(" | ")

    def handle_startendtag(self, tag: str, attrs: Any) -> None:
        if tag == "br" and not self.skip:
            self._add("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self.SKIP:
            self.skip = max(0, self.skip - 1)
        elif tag == "title":
            self.in_title = False
        elif tag in ("article", "main"):
            self.inside = max(0, self.inside - 1)
        if tag in self.BLOCK and not self.skip:
            self._add("\n")

    def handle_data(self, data: str) -> None:
        if self.in_title and not self.skip:
            self.title.append(data)
        elif not self.skip:
            self._add(data)


def page_text(markup: str) -> str:
    """Main text of a page: menus, footers and forms are left out."""
    page = _Page()
    markup = markup[:MAX_MARKUP_CHARS]
    try:
        # small pieces with a time limit: odd markup can make the parser slow
        end = time.monotonic() + 3.0
        for i in range(0, len(markup), 20_000):
            page.feed(markup[i : i + 20_000])
            if len(page.rawdata) > 200_000 or time.monotonic() > end:
                break
    except Exception:
        logger.info("odd page markup; using what was read")
    main = "".join(page.main)
    text = main if len(main) > 1500 else "".join(page.all)
    lines = (" ".join(ln.split()) for ln in text.split("\n"))
    # very short lines are menus and lists of links
    kept = [ln for ln in lines if len(ln) > 25 or "|" in ln or any(c.isdigit() for c in ln)]
    title = " ".join("".join(page.title).split())[:200]
    return (f"{title}\n\n" if title else "") + "\n".join(kept)


__all__ = ["search", "encyclopedia", "read_page", "page_text", "public_address", "tavily_key", "reset"]
