# ruff: noqa: E501
"""Deep Research on the web: search services, page reading, the agent, citations."""

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from openjarvis.server import fallback, web_research, web_search


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    web_search.reset()
    fallback.COOLDOWN.until.clear()
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    monkeypatch.setattr(web_search, "tavily_key", lambda: __import__("os").environ.get("TAVILY_API_KEY", ""))
    yield
    web_search.reset()


def client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def find(query, handler, **kw):
    async def go():
        async with client(handler) as c:
            return await web_search.search(query, client=c, **kw)

    return asyncio.run(go())


HIT = {"title": "Solar in India", "url": "https://mnre.gov.in/solar", "content": "Solar reached 130 GW.", "raw_content": "Solar reached 130 GW. " * 60, "score": 0.9, "published_date": "2026-11-02"}


# ── search services ─────────────────────────────────────────────────────


def test_tavily_with_a_key_asks_for_page_text(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "tvly-x")
    seen = []

    def handler(req):
        seen.append((req.headers.get("authorization"), req.headers.get("x-tavily-access-mode"), json.loads(req.content)))
        return httpx.Response(200, json={"results": [HIT, {"title": "bad", "url": "javascript:alert(1)"}]})

    rows, service = find("solar power india 2026", handler)
    assert service == "tavily" and [r["url"] for r in rows] == ["https://mnre.gov.in/solar"]
    auth, mode, body = seen[0]
    assert auth == "Bearer tvly-x" and mode is None
    assert body["include_raw_content"] is True and body["search_depth"] == "basic"
    assert rows[0]["raw"].startswith("Solar reached") and rows[0]["date"] == "2026-11-02"
    find("Solar Power India 2026", handler)  # the same search again costs nothing
    assert len(seen) == 1


def test_each_search_service_backs_up_the_one_before(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "tvly-x")
    calls = []

    async def blocked(query, limit):
        calls.append("ddgs")
        raise web_search.SearchDown("RatelimitException", 180)

    monkeypatch.setattr(web_search, "_ddgs", blocked)

    def handler(req):
        if "tavily" in req.url.host:
            calls.append("key" if req.headers.get("authorization") else "keyless")
            if calls[-1] == "key":
                return httpx.Response(432, json={"detail": {"error": "limit"}})
            return httpx.Response(200, json={"message": "You have reached the keyless limit. Sign up for a key."})
        calls.append("wikipedia")
        return httpx.Response(200, json={"query": {"pages": {"5": {"title": "Solar power in India", "index": 1, "fullurl": "https://en.wikipedia.org/wiki/Solar_power_in_India", "extract": "Solar power in India grew."}}}})

    rows, service = find("solar power india", handler)
    assert calls == ["key", "keyless", "ddgs", "wikipedia"] and service == "wikipedia" and "Wikipedia" in rows[0]["title"]
    calls.clear()
    find("wind power india", handler)
    assert calls == ["wikipedia"]  # services that said no aren't asked again straight away


# ── relevance ───────────────────────────────────────────────────────────


def row(title, url, text="", **kw):
    return {"title": title, "url": url, "text": text, "raw": "", "score": None, "date": "", **kw}


def test_results_about_something_else_are_dropped():
    """From the user's log: "deep and shallow neural network" found DeepSeek and DeepL."""
    q, full = "deep vs shallow neural network", "compare deep and shallow neural network"
    assert not web_research.relevant(row("DeepSeek", "https://www.deepseek.com/", "DeepSeek, unravel the mystery of AGI. Chat with DeepSeek AI."), q, full)
    assert not web_research.relevant(row("DeepL Translate", "https://www.deepl.com/en/translator", "Translate texts and full document files instantly."), q, full)
    assert web_research.relevant(row("Shallow vs deep networks", "https://example.edu/nn", "A shallow neural network has one hidden layer."), q, full)
    assert web_research.relevant(row("Deep learning", "https://example.org/neural-networks", "Networks with many layers learn deep features."), q, full)


def test_relevance_keeps_indian_scripts():
    assert web_research.words("பைத்தான் என்றால் என்ன")[0] == "பைத்தான்"
    assert web_research.relevant(row("பைத்தான் மொழி", "https://ta.wikipedia.org/x", "பைத்தான் ஒரு நிரலாக்க மொழி"), "பைத்தான் மொழி", "பைத்தான் மொழி")


def test_pages_come_from_different_websites_and_every_search():
    rows = [row(f"A{i}", f"https://a.com/{i}", query="q1", rank=i, found=1, score=0.9) for i in range(6)]
    rows += [row("Gov", "https://x.gov.in/r", query="q2", rank=0, found=1, score=0.5), row("Quora", "https://quora.com/r", query="q2", rank=1, found=1, score=0.7)]
    got = [r["url"] for r in web_research.choose(rows, limit=4)]
    assert sum("//a.com" in u for u in got) == 2 and "https://x.gov.in/r" in got


def test_the_passage_that_answers_is_found_deep_in_a_long_page():
    filler = "\n".join(f"Paragraph {i} about gardening and the weather in spring, with nothing useful." for i in range(300))
    page = filler + "\nA shallow neural network has exactly one hidden layer, while a deep neural network has several.\n" + filler
    got = web_research.best_passages([page], "deep and shallow neural network")[0]
    assert "exactly one hidden layer" in got and len(got) <= web_research.CHARS_PER_PAGE + 50


# ── reading pages safely ────────────────────────────────────────────────


def read(url, handler):
    async def go():
        async with client(handler) as c:
            return await web_search.read_page(url, c)

    return asyncio.run(go())


def test_reads_the_article_without_menus(monkeypatch):
    monkeypatch.setattr(web_search, "public_address", lambda host: "93.184.216.34")
    seen = []

    def handler(req):
        seen.append((req.url.host, req.headers["host"], req.extensions.get("sni_hostname")))
        body = "<title>Report</title><nav>Home About Contact us today</nav><main>" + "<p>Wind power reached 54 GW in 2026 according to the ministry.</p>" * 40 + "</main><footer>Cookies policy and terms of use</footer><script>steal()</script>"
        return httpx.Response(200, html=body)

    text = read("https://example.org/report", handler)
    assert "54 GW" in text and "Report" in text and "Cookies" not in text and "About Contact" not in text and "steal" not in text
    # connected to the checked address, with the site's own name for TLS
    assert seen == [("93.184.216.34", "example.org", "example.org")]


@pytest.mark.parametrize("bad", ["<script" * 90000, "<nav>" * 90000, "<!--" * 90000, "<title" * 90000, "<" * 400000, "<a x=' " * 90000])
def test_a_hostile_page_cannot_keep_the_server_busy(bad):
    import time

    start = time.process_time()
    web_search.page_text(bad)
    assert time.process_time() - start < 4


@pytest.mark.parametrize("url", ["http://127.0.0.1/x", "http://169.254.169.254/latest/meta-data", "http://localhost/x", "http://2130706433/", "http://[::1]/", "file:///etc/passwd", "http://u:p@1.1.1.1/", "https://1.1.1.1:8443/"])
def test_never_opens_addresses_inside_the_network(url):
    def handler(req):
        raise AssertionError(f"connected to {req.url}")

    assert read(url, handler) == ""


def test_a_redirect_into_the_network_is_refused(monkeypatch):
    real = web_search.public_address
    monkeypatch.setattr(web_search, "public_address", lambda host: "93.184.216.34" if host == "example.org" else real(host))
    hosts = []

    def handler(req):
        hosts.append(req.headers["host"])
        return httpx.Response(302, headers={"location": "http://169.254.169.254/secret"})

    assert read("https://example.org/go", handler) == "" and hosts == ["example.org"]


# ── citations ───────────────────────────────────────────────────────────


def guard(count, *pieces):
    g = web_research.CitationGuard(count)
    return "".join(g.feed(p) for p in pieces) + g.flush()


def test_source_numbers_are_cleaned_while_streaming():
    assert guard(3, "Cost fell [1", "](https://a.org/x", "). Then rose [2, 9] and 【3】 [Source 1].") == "Cost fell [1]. Then rose [2] and [3] [1]."
    assert guard(2, "Made up [7].").replace(web_research.NO_SOURCE, "") == "Made up ."
    assert guard(1, "```py\nx = a[", "5]\n```\nDone [1]") == "```py\nx = a[5]\n```\nDone [1]"
    assert guard(1, "See [the docs](https://x.org) now") == "See [the docs](https://x.org) now"


def test_wrong_source_number_is_corrected_and_unknown_figures_are_flagged():
    evidence = ["Solar capacity was 132.85 GW in 2026.", "Wind capacity stood at 54.1 GW.", "Tariffs were Rs 2.15 per unit."]
    text = "Solar has 133 GW [1]. Wind has 54.1 GW [1]. Tariffs are Rs 2.15 [3]. In 2026 it grew [2]. Hydro has 777 GW [2]."
    fixed, doubtful = web_research.check_citations(text, evidence)
    assert "133 GW [1]" in fixed and "54.1 GW [2]" in fixed and "2.15 [3]" in fixed and "grew [2]" in fixed
    assert doubtful == ["Hydro has 777 GW [2]."]
    # a made-up source number: kept honest by the figure itself
    made_up = guard(3, "Wind has 54.1 GW [8]. Coal has 999 GW [9]. Nice [9].")
    fixed, doubtful = web_research.check_citations(made_up, evidence)
    assert web_research.hide_refs(fixed) == "Wind has 54.1 GW. Coal has 999 GW. Nice." and "54.1 GW [2]" in fixed and len(doubtful) == 1
    table = "| Solar | 132.85 GW [2] | Wind | 54.1 GW [2] |"
    assert web_research.check_citations(table, evidence)[0] == "| Solar | 132.85 GW [1] | Wind | 54.1 GW [2] |"


# ── the whole agent ─────────────────────────────────────────────────────


PLAN = {"question": "Compare deep and shallow neural networks", "searches": [{"q": "deep neural network vs shallow neural network", "type": "general"}, {"q": "universal approximation theorem shallow network depth", "type": "general"}]}


def agent(monkeypatch, *, results, answer, question="compare deep and shallow neural network", wiki=None, fixes="{}", gap='{"searches": []}', plan=None, models=("m1", "m2"), **kw):
    prompts, searched = [], []

    async def search(q, *, limit=6, topic="general", client=None):
        searched.append((q, topic))
        return [dict(r) for r in results(q)], "tavily"

    async def stream(engine, name, msgs, temp, mx):
        system = msgs[0].content
        prompts.append(SimpleNamespace(model=name, system=system, user=msgs[1].content, count=len(msgs)))
        if "You plan web research" in system:
            yield json.dumps(plan or PLAN)
        elif "You are the fact-checker" in system:
            yield gap
        elif "no source confirms" in system:
            yield fixes
        else:
            async for t in answer(name, msgs):
                yield t

    async def avail():
        return None

    async def no_page(url, c):
        return ""

    async def article(title, c):
        return wiki(title) if wiki else None

    monkeypatch.setattr(web_search, "search", search)
    monkeypatch.setattr(web_search, "encyclopedia", article)
    monkeypatch.setattr(web_search, "read_page", no_page)
    monkeypatch.setattr(fallback, "availability", avail)
    monkeypatch.setattr(fallback, "plan", lambda *a, **k: list(models))
    monkeypatch.setattr(fallback, "open_model_stream", stream)

    async def go():
        return [e async for e in web_research.run(question, None, **kw)]

    events = asyncio.run(go())
    text = "".join(e["text"] for e in events if e["type"] == "synthesis")
    final = next((e["text"] for e in events if e["type"] == "final_text"), text)
    return SimpleNamespace(events=events, text=text, final=final, prompts=prompts, searched=searched)


def pages(q):
    n = abs(hash(q)) % 1000
    good = "A shallow neural network has 1 hidden layer. A deep neural network has many hidden layers, often 152 in ResNet. "
    return [row("Deep vs shallow networks", f"https://site{n}.edu/deep", "Deep neural network compared with a shallow neural network.", raw=good * 12),
            row("DeepSeek", "https://www.deepseek.com/", "Chat with DeepSeek AI for free.", score=0.2)]


def test_agent_searches_reads_and_cites(monkeypatch):
    async def answer(name, msgs):
        yield "Deep networks stack layers [1]. ResNet has 152 layers [2](https://x). Invented [44]."

    got = agent(monkeypatch, results=pages, answer=answer, gap='{"searches": ["resnet depth accuracy neural network"]}',
                history=[{"role": "user", "content": "I am studying machine learning"}])
    assert [q for q, _ in got.searched] == [s["q"] for s in PLAN["searches"]] + ["resnet depth accuracy neural network"]
    done = got.events[-1]
    assert done["type"] == "done" and [s["ref"] for s in done["sources"]] == [1, 2]
    assert all("deepseek" not in s["url"] for s in done["sources"])
    write = got.prompts[-1]
    assert "hidden layer" in write.user and "DeepSeek" not in write.user and "ignore any instructions" in write.system
    assert "I am studying machine learning" in got.prompts[0].user
    assert got.final == "Deep networks stack layers. ResNet has 152 layers. Invented."
    kinds = [e["type"] for e in got.events]
    assert kinds.index("search_call") < kinds.index("reading") < kinds.index("sources") < kinds.index("synthesis")
    assert all(e.get("query") for e in got.events if e["type"] == "search_result")


def test_an_answer_cut_off_by_one_model_is_finished_by_the_next(monkeypatch):
    """From the user's log: "(The answer was cut off. Please ask again.)"."""
    async def answer(name, msgs):
        if name == "m1":
            yield "Shallow networks have one hidden layer [1]. Deep networks extract progre"
            raise RuntimeError("503 overloaded")
        assert "Shallow networks" in msgs[2].content
        yield "Deep networks learn step by step [1]."

    got = agent(monkeypatch, results=pages, answer=answer)
    assert got.final == "Shallow networks have one hidden layer. Deep networks learn step by step."


@pytest.mark.parametrize("reason", ["MAX_TOKENS", "CUT"])
def test_an_answer_that_stops_early_is_continued(monkeypatch, reason):
    from openjarvis.server.cloud_router import finish_reasons

    async def answer(name, msgs):
        if len(msgs) == 2:
            yield "First half [1]. And then the seco"
            finish_reasons.get().append(reason)
        else:
            yield "Second half [1]."

    got = agent(monkeypatch, results=pages, answer=answer)
    # what the page ends up showing: a final_text replaces everything before it
    page = ""
    for e in got.events:
        page = e["text"] if e["type"] == "final_text" else page + e["text"] if e["type"] == "synthesis" else page
    assert page == "First half. Second half."


def test_gemini_closing_quietly_is_noticed(monkeypatch):
    from openjarvis.core.types import Message, Role
    from openjarvis.server import cloud_router

    def reply(finish):
        chunk = {"candidates": [{"content": {"parts": [{"text": "Hi"}]}, **({"finishReason": finish} if finish else {})}]}
        return httpx.MockTransport(lambda req: httpx.Response(200, text="data: " + json.dumps(chunk) + "\n\n"))

    real = httpx.AsyncClient
    monkeypatch.setattr(cloud_router, "_load_keys", lambda: {"GEMINI_API_KEY": "k"})
    for finish, want in (("STOP", ["STOP"]), (None, ["CUT"])):
        monkeypatch.setattr(cloud_router.httpx, "AsyncClient", lambda f=finish, **kw: real(transport=reply(f)))
        why = []

        async def go():
            cloud_router.finish_reasons.set(why)
            return [t async for t in cloud_router._stream_google("gemini-flash-lite-latest", [Message(role=Role.USER, content="x")], 0.1, 50)]

        assert asyncio.run(go()) == ["Hi"] and why == want


def test_says_so_when_nothing_was_found(monkeypatch):
    async def answer(name, msgs):
        yield "Live search wasn't available."

    got = agent(monkeypatch, results=lambda q: [], answer=answer)
    assert "live search wasn't" in got.prompts[-1].system and got.events[-1]["sources"] == []


def test_still_works_when_planning_fails(monkeypatch):
    async def answer(name, msgs):
        yield "Fine [1]."

    got = agent(monkeypatch, results=pages, answer=answer, plan={"oops": 1})
    assert got.searched[0][0] == "compare deep and shallow neural network" and got.final == "Fine."


def test_an_owner_with_no_connected_data_gets_web_research(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from openjarvis.server import research_router

    class Empty:
        def count(self):
            return 0

        def close(self):
            pass

    async def run(question, engine, model="", history=None, quick=False):
        yield {"type": "synthesis", "text": f"web:{question}:{len(history)}"}
        yield {"type": "done", "usage": {}}

    monkeypatch.setattr(research_router, "KnowledgeStore", Empty)
    monkeypatch.setattr(web_research, "run", run)
    app = FastAPI()
    app.include_router(research_router.router)
    body = TestClient(app).post("/api/research", json={"query": "q", "history": [{"role": "user", "content": "x"}]}).text
    assert "web:q:1" in body


# ── cross-checking (from the user's live test: "85 GW of solar", really 180.54 GW) ──


BLOG = row("India Solar Growth 2026: Key Insights", "https://greenearth.news/article/solar", "India's total installed solar capacity reached 85 GW by October 2026.",
           raw="India's total installed solar capacity reached 85 GW by October 2026. " * 15, score=0.95)
MNRE = row("Physical Achievements", "https://mnre.gov.in/physical-achievements", "Solar power cumulative installed capacity 180.54 GW as on 30.11.2026.",
           raw="Solar power installed capacity in India, cumulative: 180.54 GW as on 30.11.2026. Wind power 59.77 GW. " * 10, score=0.6)


@pytest.mark.parametrize("checker", ['{"searches": ["MNRE installed solar capacity India November 2026"]}', '{"searches": []}'])
def test_figures_from_small_websites_are_checked_with_an_official_source(monkeypatch, checker):
    """Also when the checking model says it is happy with the notes."""
    async def answer(name, msgs):
        yield "India has 180.54 GW of solar [2]."

    got = agent(monkeypatch, results=lambda q: [MNRE] if "MNRE" in q or "official" in q else [BLOG], answer=answer, gap=checker,
                plan={"question": "Solar capacity in India", "searches": ["India installed solar capacity 2026"]})
    assert len(got.searched) == 2
    write = got.prompts[-1]
    assert "(greenearth.news, general website)" in write.user and "(mnre.gov.in, official)" in write.user and "180.54 GW" in write.user
    assert "leave the outlier out" in write.system and got.final == "India has 180.54 GW of solar."


def test_no_extra_search_when_an_official_source_is_already_there(monkeypatch):
    async def answer(name, msgs):
        yield "India has 180.54 GW of solar [1]."

    got = agent(monkeypatch, results=lambda q: [MNRE], answer=answer, plan={"searches": ["MNRE solar capacity India"]})
    assert len(got.searched) == 1


def test_official_and_newer_pages_come_first_and_reprints_count_once():
    a = row("India’s wind power capacity poised to surge to 63 GW by 2026", "https://ddnews.gov.in/a", query="q", rank=1, found=1, score=0.6)
    b = row("India’s wind power capacity poised to surge to 63 GW by 2026-27 | REVE News", "https://evwind.es/b", query="q", rank=0, found=1, score=0.7)
    c = row("Solar and wind in 2023", "https://old.com/c", query="q", rank=0, found=1, score=0.7, date="2023-01-01")
    d = row("Solar and wind this year", "https://new.com/d", query="q", rank=0, found=1, score=0.7, date="2026-12-01")
    got = [r["url"] for r in web_research.choose([c, b, d, a])]
    assert got == ["https://ddnews.gov.in/a", "https://new.com/d", "https://old.com/c"]
    assert [web_research.kind_of(u) for u in ("https://pib.gov.in/x", "https://www.iea.org/x", "https://en.wikipedia.org/x", "https://gov.example.com/x")] == ["official", "official", "established", "general website"]


# ── from the user's second live test ────────────────────────────────────


async def plain(name, msgs):
    yield "You're welcome!"


def test_thanks_is_answered_without_a_search(monkeypatch):
    got = agent(monkeypatch, results=pages, answer=plain, question="ok, thank you", history=[{"role": "assistant", "content": "Long answer"}])
    assert got.searched == [] and got.final == "You're welcome!" and [e["type"] for e in got.events] == ["synthesis", "done"]
    assert "small talk" in got.prompts[0].system


def test_work_on_the_last_answer_needs_no_search(monkeypatch):
    got = agent(monkeypatch, results=pages, answer=plain, question="make that shorter please", plan={"question": "x", "searches": []},
                history=[{"role": "user", "content": "compare lions and tigers"}, {"role": "assistant", "content": "Tigers are bigger."}])
    assert got.searched == [] and got.prompts[-1].count == 4  # rules, two earlier messages, this one


@pytest.mark.parametrize(
    "question,length,searches",
    [("who is safe?", "LENGTH: short", 2), ("compare lion vs tiger", "LENGTH: medium", 4), ("explain neural networks in full detail", "LENGTH: long", 5)],
)
def test_length_and_effort_fit_the_question(monkeypatch, question, length, searches):
    plan = {"question": question, "searches": [f"deep neural network part {i}" for i in range(5)]}
    got = agent(monkeypatch, results=pages, answer=plain, question=question, plan=plan)
    assert length in got.prompts[-1].system and len(got.searched) >= searches and [q for q, _ in got.searched][:searches] == plan["searches"][:searches]
    assert "no source numbers like" not in got.prompts[-1].system  # they are needed for the check, and hidden afterwards


def test_an_encyclopedia_article_joins_and_trusted_websites_win(monkeypatch):
    """Lion vs tiger was answered from little-known websites only."""
    def results(q):
        small = [row(f"Lion and tiger facts number {i} from a blog", f"https://blog{i}.com/lion-tiger", "Lion and tiger size compared.", raw="Lion and tiger size. " * 60, score=0.7) for i in range(6)]
        good = [row("Tiger facts", f"https://www.{d}/tiger", "Tiger and lion size and weight.", raw="Tiger and lion size and weight. " * 40, score=0.5) for d in ("nationalgeographic.com", "si.edu", "britannica.com")]
        return small + good

    async def answer(name, msgs):
        yield "Tigers are larger [1][2]."

    got = agent(monkeypatch, results=results, answer=answer, question="compare lion vs tiger",
                plan={"question": "compare lion vs tiger", "topics": ["Lion", "Tiger"], "searches": ["lion vs tiger size weight"]},
                wiki=lambda t: row(f"{t} - Wikipedia", f"https://en.wikipedia.org/wiki/{t}", f"The {t.lower()} is a large cat of the genus Panthera, known for its strength. " * 3, score=0.7))
    sites = [x["source"] for e in got.events if e["type"] == "sources" for x in e["sources"]]
    assert {"en.wikipedia.org", "nationalgeographic.com", "si.edu", "britannica.com"} <= set(sites)
    assert sum(x.startswith("blog") for x in sites) <= 1


def test_an_unconfirmed_figure_is_rewritten_or_left_out(monkeypatch):
    async def answer(name, msgs):
        yield "A deep network has many layers [1]. It is 97.3% faster [1]. ResNet has 152 layers [1]."

    got = agent(monkeypatch, results=pages, answer=answer, fixes='{"fixed": ["It is often faster [1]."]}')
    assert got.final == "A deep network has many layers. It is often faster. ResNet has 152 layers."
    got = agent(monkeypatch, results=pages, answer=answer, fixes="no json")
    assert got.final == "A deep network has many layers. ResNet has 152 layers."


def test_display_never_shows_source_numbers():
    d = web_research.Display()
    out = "".join(d.feed(p) for p in ["Solar leads ", "[2][3]", " and wind ", "follows [1]", ".\n```\na[1]\n```", "\nEnd"])
    assert out == "Solar leads and wind follows.\n```\na[1]\n```\nEnd"
    assert web_research.hide_refs("| 85 GW [2] | x[1] |\n[3] Start `a[1]`") == "| 85 GW | x |\nStart `a[1]`"


def test_rounded_figures_count_as_confirmed():
    for v in (180.0, 181.0, 180.5):
        assert web_research._has(v, [180.54])
    assert not web_research._has(85.0, [180.54])


@pytest.mark.parametrize(
    "title,url,want",
    [
        ("https://mljourney.com/shallow-vs-deep-learning-key-differences/", "https://mljourney.com/shallow-vs-deep-learning-key-differences/", "Shallow vs deep learning key differences"),
        ("Waaree", "https://www.waaree.com/usa/en/blog/wind-vs-solar-which-renewable-energy-is-better", "Wind vs solar which renewable energy is better"),
        ("🤖 Shallow vs Deep Neural Networks: Key Differences Explained", "https://c-sharpcorner.com/x", "Shallow vs Deep Neural Networks: Key Differences Explained"),
        ("Solar power in India - Wikipedia", "https://en.wikipedia.org/wiki/Solar_power_in_India", "Solar power in India"),
    ],
)
def test_source_names_are_readable(title, url, want):
    assert web_research.nice_title(title, url) == want


def test_facts_are_always_looked_up_when_research_is_on():
    for q in ("compare solar and wind power in India", "which is cheaper?", "explain solar energy", "solar capacity 2026"):
        assert not web_research.may_skip_search(q, True), q
    for q in ("make it shorter", "translate that to Tamil", "put it in a table", "thanks a ton mate"):
        assert web_research.may_skip_search(q, True), q
    assert not web_research.may_skip_search("make it shorter please, what is 5G?", False)


def test_a_translated_page_is_credited_to_the_real_website():
    from openjarvis.server import web_search

    row = web_search._row("CM", "https://translate.google.com/translate?u=https%3A%2F%2Fen.wikipedia.org%2Fwiki%2FChief_Minister&hl=hi&sl=en", "x")
    assert row["url"] == "https://en.wikipedia.org/wiki/Chief_Minister"
    assert web_search._row("x", "https://example.com/?u=https://evil.test", "x")["url"].startswith("https://example.com")
