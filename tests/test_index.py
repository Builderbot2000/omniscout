import urllib.error

import pytest

from omniscout import links
from omniscout.index import Report, key, merge, read_report, render, web_url

BRIEF = {"title": "T", "looking_for": "L"}


def found(url, rating=3, **more):
    return {"url": url, "title": "t", "why": "w", "rating": rating, **more}


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("http://www.example.com/a/", "https://example.com/a"),
        ("https://example.com/a?utm_source=x&b=1", "https://EXAMPLE.com/a?b=1#part"),
        ("https://example.com:443/a?b=2&a=1", "https://example.com/a?a=1&b=2"),
    ],
)
def test_same_page(a, b):
    assert key(a) == key(b)


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("https://example.com/watch?v=1", "https://example.com/watch?v=2"),
        ("https://example.com/#/one", "https://example.com/#/two"),
        ("https://example.com/A", "https://example.com/a"),
    ],
)
def test_different_pages(a, b):
    assert key(a) != key(b)


def test_merge_keeps_the_best_rating_and_every_finder():
    entries = merge(
        [
            read_report({"findings": [found("https://a.com/x", 2, why="weak")]}, "One", "gpt"),
            read_report(
                {
                    "findings": [
                        found("https://a.com/x", 5, why="strong"),
                        found("https://b.com", 5),
                    ]
                },
                "Two",
                "claude",
            ),
        ]
    )
    assert [e.url for e in entries] == ["https://a.com/x", "https://b.com"]
    assert (entries[0].why, entries[0].angle) == ("strong", "Two")
    assert entries[0].found_by == ["gpt: One", "claude: Two"]


def test_bad_answers_are_skipped():
    answer = {
        "findings": [
            "text",
            found("javascript:alert(1)"),
            found("https://user:pw@example.com"),
            found("https://ok.com", "9", title=None),
            {"url": "https://also-ok.com"},
        ],
        "could_not_open": None,
        "gaps": "none",
    }
    report = read_report(answer, "A", "gpt")
    assert [(f["url"], f["rating"]) for f in report.findings] == [
        ("https://ok.com", 5),
        ("https://also-ok.com", 1),
    ]
    assert report.findings[0]["title"] == "https://ok.com"
    assert report.gaps == []


def test_web_url_rejects_broken_addresses():
    assert web_url("https://exa mple.com") is None
    assert web_url("https://[broken") is None
    assert web_url("https://example.com:port") is None


def test_page_text_cannot_add_markup():
    hostile = "![x](https://evil.example/p.png) <img src=x>\n# Heading"
    report = read_report({"findings": [found("https://a.com/<b>", title=hostile)]}, "A", "gpt")
    page = render(BRIEF, merge([report]), [], [report])
    assert "![" not in page.replace("\\!\\[", "")
    assert "<img" not in page.replace("\\<img", "")
    assert "\n# Heading" not in page
    assert "(<https://a.com/%3Cb%3E>)" in page


def test_index_lists_failed_scouts():
    page = render(BRIEF, [], [], [Report("A", "gpt", error="usage limit")])
    assert "No links were found." in page
    assert "gpt: A: usage limit" in page


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/",
        "http://169.254.169.254/latest",
        "http://[::1]/",
        "http://localhost/",
        "http://router.local/",
        "file:///etc/passwd",
    ],
)
def test_private_addresses_are_never_opened(url, monkeypatch):
    monkeypatch.setattr(links.urllib.request, "build_opener", lambda *a: pytest.fail("opened"))
    assert links.check(url)[0] == "dead"


@pytest.mark.parametrize(
    ("code", "state"), [(404, "dead"), (410, "dead"), (403, "unverified"), (503, "unverified")]
)
def test_only_missing_pages_count_as_dead(code, state, monkeypatch):
    class Opener:
        def open(self, request, timeout):
            raise urllib.error.HTTPError(request.full_url, code, "", {}, None)

    monkeypatch.setattr(links.urllib.request, "build_opener", lambda *a: Opener())
    assert links.check("https://93.184.215.14/")[0] == state
