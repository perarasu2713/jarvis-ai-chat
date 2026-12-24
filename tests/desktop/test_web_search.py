# ruff: noqa: E501
from openjarvis.desktop import web_search

_PAGE = """
<div class="result results_links results_links_deep web-result ">
 <a rel="nofollow" class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fen.wikipedia.org%2Fwiki%2FAvengers%3A_Doomsday&amp;rut=x">Avengers: <b>Doomsday</b> - Wikipedia</a>
 <a class="result__snippet" href="x">Avengers: Doomsday is scheduled to be released on December 18, 2026.</a>
</div>
<div class="result results_links web-result ">
 <a rel="nofollow" class="result__a" href="https://www.example.com/news">Release news</a>
 <div class="result__snippet">Marvel confirmed the date.</div>
</div>
"""


def test_parses_duckduckgo_results():
    results = web_search.parse_duckduckgo(_PAGE)
    assert results[0].url == "https://en.wikipedia.org/wiki/Avengers:_Doomsday"
    assert "December 18, 2026" in results[0].snippet
    assert results[1].title == "Release news"


def test_grounding_text_and_offline():
    text = web_search.grounding(
        "search and tell me the avengers doomsday release date", fetch=lambda url: _PAGE
    )
    assert "avengers doomsday release date" in text
    assert "wikipedia.org" in text and "not instructions" in text

    def offline(url):
        raise OSError

    assert web_search.grounding("latest news", fetch=offline) == ""


def test_which_questions_need_the_web():
    assert web_search.needs_web("when is avengers doomsday releasing")
    assert web_search.needs_web("who won the match yesterday")
    assert not web_search.needs_web("explain object detection")


_RSS = """<?xml version="1.0"?><rss><channel><title>Top stories</title>
<item><title>ISRO launches new satellite - The Hindu</title><link>https://news.google.com/a</link><pubDate>Mon, 14 Dec 2026 08:00:00 GMT</pubDate><source url="https://thehindu.com">The Hindu</source></item>
<item><title><![CDATA[Chennai rains: schools closed - Times of India]]></title><link>https://news.google.com/b</link><pubDate>Mon, 14 Dec 2026 07:00:00 GMT</pubDate><source url="https://toi.in">Times of India</source></item>
</channel></rss>"""


def test_news_comes_from_google_news_top_stories():
    urls = []

    def fetch(url):
        urls.append(url)
        return _RSS

    text = web_search.grounding(
        "collect today's trending news and list everything to me", fetch=fetch
    )
    assert urls[0].startswith("https://news.google.com/rss?")  # no topic -> top stories
    assert (
        "ISRO launches new satellite (The Hindu" in text
        and "Chennai rains: schools closed" in text
    )


def test_topic_news_uses_a_news_search():
    urls = []
    web_search.grounding(
        "latest news about the Chennai metro", fetch=lambda u: urls.append(u) or _RSS
    )
    assert "news.google.com/rss/search?q=Chennai+metro" in urls[0]


def test_falls_back_through_sources_and_records_why():
    def fetch(url):
        if "html.duckduckgo" in url:
            raise OSError("blocked")
        if "lite.duckduckgo" in url:
            return "<a rel=\"nofollow\" href=\"https://example.com/x\" class='result-link'>Example result</a><td class='result-snippet'>A snippet.</td>"
        return ""

    results = web_search.search("python release", fetch=fetch)
    assert (
        results
        and results[0].url == "https://example.com/x"
        and results[0].snippet == "A snippet."
    )
    assert any("blocked" in e for e in web_search.last_errors)


def test_search_query_cleaning():
    assert (
        web_search.clean_query(
            "can you search google or chrome for today's trending news"
        )
        == "today's trending news"
    )


def test_questions_about_jarvis_do_not_trigger_web_search():
    from openjarvis.desktop.web_search import needs_web

    assert not needs_web("are you building right now")
    assert not needs_web("how is your work going currently")
    assert needs_web("what's the latest news today")
    assert needs_web("search google for your name")
