import io
import json
import urllib.error
from email.message import Message

import pytest

from omniscout import links, searches
from omniscout.cli import main
from omniscout.run import _example_urls

LISTING = """<html><head><title>Results</title><script>var x = "<a href='/no'>no</a>";</script>
</head><body><nav><a href="/home">Home</a></nav><main>
<article><h2><a href="/item/1"><img alt="Cover"> First</a></h2>
<p>rare-tag, <b>calm</b></p></article>
<article><h2><a href="item/2">Second</a></h2></article>
<article><h2><a href="https://other.org/3">Third</a></h2></article>
</main><footer><a href="/about">About</a></footer></body></html>"""


@pytest.fixture(autouse=True)
def web(monkeypatch):
    """A small web: maps addresses to (body, type) or an HTTP status. Everything else is 404."""
    pages = {}
    opened = []

    def open_public(url, user_agent, timeout):
        opened.append(url)
        page = pages.get(url, 404)
        if isinstance(page, int):
            raise urllib.error.HTTPError(url, page, "", Message(), None)
        body, kind = page
        response = io.BytesIO(body if isinstance(body, bytes) else body.encode())
        response.headers = {"Content-Type": kind}
        return response

    monkeypatch.setattr(links, "open_public", open_public)
    pages["opened"] = opened
    return pages


def read(address):
    return searches.open_all([address])[address]


def test_html_results_keep_links_and_text(web):
    web["https://a.com/search?q=x"] = (LISTING, "text/html")
    assert read("https://a.com/search?q=x").splitlines() == [
        "[Cover First](/item/1)",
        "rare-tag, calm",
        "[Second](/item/2)",
        "[Third](https://other.org/3)",
    ]


def test_json_results_are_one_per_line_without_empty_fields(web):
    answer = {"count": 2, "items": [{"id": 1, "text": "あ" * 500, "x": None}, {"id": 2}]}
    web["https://a.com/api"] = (json.dumps(answer), "application/json")
    first, second = map(json.loads, read("https://a.com/api").splitlines())
    assert (first["id"], len(first["text"]), "x" in first) == (1, 200, False)
    assert second == {"id": 2}


def test_feeds_and_other_encodings_can_be_read(web):
    items = "".join(
        f"<item><title><![CDATA[題{n}]]></title><link>https://a.com/{n}</link></item>"
        for n in range(3)
    )
    feed = f'<?xml version="1.0" encoding="shift_jis"?><rss><channel>{items}</channel></rss>'
    web["https://a.com/feed"] = (feed.encode("shift_jis"), "application/rss+xml")
    text = read("https://a.com/feed")
    assert "題2" in text
    assert "https://a.com/2" in text


@pytest.mark.parametrize(
    ("page", "problem"),
    [
        (403, "site answered 403"),
        (("<html><body><div id=app></div></body></html>", "text/html"), "may need a browser"),
        (("[]", "application/json"), "no results"),
        ((b"%PDF-1.7", "application/pdf"), "not a page"),
    ],
)
def test_unreadable_searches_say_why(web, page, problem):
    web["https://a.com/s"] = page
    result = read("https://a.com/s")
    assert isinstance(result, searches.SearchError)
    assert problem in str(result)


def test_robots_rules_are_followed(web):
    web["https://a.com/robots.txt"] = ("User-agent: *\nDisallow: /search", "text/plain")
    web["https://a.com/search"] = web["https://a.com/tags"] = (LISTING, "text/html")
    assert "not to read" in str(read("https://a.com/search"))
    assert "First" in read("https://a.com/tags")
    assert "https://a.com/search" not in web["opened"]


def test_plan_addresses_are_encoded_and_bad_ones_dropped():
    good = {"address": "https://a.com/s?w=TS 友情&n=1", "shows": "x"}
    bad = [{"address": "file:///etc/passwd"}, {"address": "https://u:p@a.com/"}, {}, "no"]
    (search,) = searches.read_plan([*bad, good])
    assert search["address"] == "https://a.com/s?w=TS%20%E5%8F%8B%E6%83%85&n=1"
    assert search["item_address"] == ""


def test_shelf_shares_its_room():
    def search(name):
        return {"address": f"https://a.com/{name}", "shows": name, "item_address": ""}

    long = "\n".join(f"[row {n}](/{n})" for n in range(5000))
    text = searches.shelf([(search("one"), long), (search("two"), long)])
    assert len(text) <= searches.SHELF_CHARACTERS + 2
    assert text.count("[row 0](/0)") == 2
    assert text.endswith(")")
    assert searches.shelf([]) == ""


def test_private_addresses_are_refused(monkeypatch):
    monkeypatch.undo()
    assert "not a public address" in str(read("http://127.0.0.1:9/search"))


def run(tmp_path, monkeypatch, direction="stories", *extra, plan=()):
    monkeypatch.setenv("FAKE_SEARCHES", json.dumps(list(plan)))
    out = tmp_path / "runs"
    arguments = ["scout", direction, "--no-check", "--with", "gpt,claude", "--scouts", "2"]
    assert main([*arguments, "--out", str(out), *extra]) == 0
    (folder,) = out.iterdir()
    return folder


def scout_prompts(tools):
    return [c["prompt"] for c in tools() if "You are one of several web scouts" in c["prompt"]]


def test_results_reach_one_scout_whatever_the_site(tools, tmp_path, monkeypatch, web):
    web["https://a.com/s?q=x"] = (LISTING, "text/html")
    folder = run(tmp_path, monkeypatch, plan=[{"address": "https://a.com/s?q=x", "shows": "x"}])
    # Both angles planned the same search, and only one scout needs it.
    assert sorted(p.count("[Second](/item/2)") for p in scout_prompts(tools)) == [0, 1]
    saved = json.loads((folder / "searches" / "01-angle-1.json").read_text(encoding="utf-8"))
    assert saved["searches"][0]["problem"] == ""


def test_failed_search_is_replaced_once(tools, tmp_path, monkeypatch, web):
    web["https://b.org/tags/x"] = (LISTING, "text/html")
    failed = "https://a.com/s?q=x"
    fix = {"replaces": failed, "address": "https://b.org/tags/x", "shows": "x"}
    monkeypatch.setenv("FAKE_REPAIRS", json.dumps([fix]))
    folder = run(tmp_path, monkeypatch, plan=[{"address": failed, "shows": "x"}])
    asked = [c["prompt"] for c in tools() if "working replacement" in c["prompt"]]
    assert len(asked) == 1
    assert "site answered 404" in asked[0]
    assert any("[Cover First](/item/1)" in p for p in scout_prompts(tools))
    saved = json.loads((folder / "searches" / "01-angle-1.json").read_text(encoding="utf-8"))
    assert [s["problem"] for s in saved["searches"]] == ["site answered 404", ""]


def test_run_goes_on_when_no_search_works(tools, tmp_path, monkeypatch):
    folder = run(tmp_path, monkeypatch, plan=[{"address": "https://a.com/s", "shows": "x"}])
    assert (folder / "index.md").exists()
    assert not any("<results>" in p for p in scout_prompts(tools))


def test_an_api_address_is_not_an_example():
    text = "like https://a.com/work/1/ and search with https://api.a.com/works?out=json"
    assert _example_urls(text) == ["https://a.com/work/1/"]


def test_only_examples_are_kept_out_of_the_index(tools, tmp_path, monkeypatch):
    # The study says this link is a place to look, so its page may still be recommended.
    monkeypatch.setenv("FAKE_NOT_EXAMPLES", "https://example.com/claude")
    direction = "like https://example.com/shared/ but look at https://example.com/claude"
    folder = run(tmp_path, monkeypatch, direction, "--rounds", "1")
    found = json.loads((folder / "index.json").read_text())["links"]
    assert "https://example.com/claude" in [link["url"] for link in found]
    assert "Shared page" not in [link["title"] for link in found]
    assert len(json.loads((folder / "profile.json").read_text())["examples"]) == 1


def test_no_profile_when_no_link_is_an_example(tools, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_NOT_EXAMPLES", "https://example.com/shared/")
    folder = run(tmp_path, monkeypatch, "look on https://example.com/shared/")
    studies = [c for c in tools() if "Study the examples closely" in c["prompt"]]
    assert len(studies) == 1
    assert not (folder / "profile.json").exists()
