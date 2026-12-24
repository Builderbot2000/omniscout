import io
import json
from urllib.parse import parse_qs, urlsplit

import pytest

from omniscout import sites
from omniscout.cli import main
from omniscout.run import _example_urls

API = "https://api.syosetu.com/novelapi/api/"
SEARCH = {
    "site": "syosetu",
    "words": "TS 友情",
    "without": "",
    "look_in": "tags",
    "status": "any",
    "order": "updated",
}


def novel(ncode, **changes):
    return {
        "title": f"題 {ncode}",
        "ncode": ncode,
        "writer": "作者",
        "story": "あらすじ" * 200,
        "keyword": "TS 友情",
        "general_lastup": "2026-12-01 10:00:00",
        "noveltype": 1,
        "end": 1,
        "general_all_no": 31,
        **changes,
    }


@pytest.fixture(autouse=True)
def syosetu(monkeypatch):
    """Stands in for the site: set .novels or .error, and read .queries."""

    class Site:
        novels = [novel("N0001AA"), novel("N0002AA", end=0), novel("N0003AA", noveltype=2, end=0)]
        error = None
        queries = []

    site = Site()
    site.queries = []

    def urlopen(request, timeout):
        assert request.full_url.startswith(API)
        site.queries.append(parse_qs(urlsplit(request.full_url).query))
        if site.error:
            raise site.error
        return io.BytesIO(json.dumps([{"allcount": 99}, *site.novels]).encode())

    monkeypatch.setattr(sites.urllib.request, "urlopen", urlopen)
    return site


def test_syosetu_search_uses_the_sites_filters(syosetu):
    search = {**SEARCH, "without": "BL", "status": "finished", "order": "points"}
    count, works = sites.run_search(search)
    (query,) = syosetu.queries
    assert query["word"] == ["TS 友情"]
    assert query["notword"] == ["BL"]
    assert (query["keyword"], query["type"], query["order"]) == (["1"], ["er"], ["hyoka"])
    assert count == 99
    assert works[0]["url"] == "https://ncode.syosetu.com/n0001aa/"
    assert [work["facts"].rsplit(", last", 1)[0] for work in works] == [
        "31 chapters, ongoing",
        "31 chapters, finished",
        "one-shot",
    ]
    assert len(works[0]["summary"]) == 200


def test_unusable_searches_are_dropped_and_choices_repaired():
    odd = {"site": "syosetu", "words": "TS", "order": "sideways"}
    found = sites.read_searches([odd, {**SEARCH, "words": " "}, {**SEARCH, "site": "x"}, "no"])
    assert found == [{**SEARCH, "words": "TS"}]
    assert sites.read_searches(None) == []


def test_shelf_takes_turns_skips_seen_works_and_stays_small():
    def work(name, size=10):
        return {"url": f"https://a.com/{name}", "summary": "x" * size}

    seen = {"a.com/1?"}
    shelf = sites.fill_shelf([[work(1), work(2), work(3)], [work(2), work(4)]], seen)
    assert [w["url"][-1] for w in shelf] == ["2", "4", "3"]
    assert sites.fill_shelf([[work(3), work(4)]], seen) == []
    many = [work(f"b{n}", 1000) for n in range(100)]
    assert 5 < len(sites.fill_shelf([many], seen)) < 12


def run(tmp_path, monkeypatch, direction="stories", *extra):
    monkeypatch.setenv("FAKE_SEARCHES", json.dumps([SEARCH]))
    out = tmp_path / "runs"
    arguments = ["scout", direction, "--no-check", "--with", "gpt,claude", "--scouts", "2"]
    assert main([*arguments, "--out", str(out), *extra]) == 0
    (folder,) = out.iterdir()
    return folder


def test_scouts_of_any_provider_are_handed_the_results(tools, tmp_path, monkeypatch, syosetu):
    direction = "like https://ncode.syosetu.com/n0002aa/"
    folder = run(tmp_path, monkeypatch, direction)
    scouts = [c["prompt"] for c in tools() if "You are one of several web scouts" in c["prompt"]]
    # Both angles ran the same search, so only one scout gets each work, and never the example.
    assert sorted(prompt.count("ncode.syosetu.com/n0001aa/") for prompt in scouts) == [0, 1]
    assert not any("題 N0002AA" in prompt for prompt in scouts)
    saved = json.loads((folder / "searches" / "01-angle-1.json").read_text(encoding="utf-8"))
    assert saved["searches"][0]["matches"] == 99
    assert len(saved["handed_over"]) == 2


@pytest.mark.parametrize("error", [OSError("no route"), ValueError("not JSON")])
def test_run_goes_on_when_the_site_does_not_answer(tools, tmp_path, monkeypatch, syosetu, error):
    syosetu.error = error
    folder = run(tmp_path, monkeypatch)
    assert (folder / "index.md").exists()
    saved = json.loads((folder / "searches" / "01-angle-1.json").read_text(encoding="utf-8"))
    assert saved["searches"][0]["error"] == str(error)


def test_an_api_address_is_not_an_example():
    text = f"like https://ncode.syosetu.com/n9270jl/ and search with {API}?out=json"
    assert _example_urls(text) == ["https://ncode.syosetu.com/n9270jl/"]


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
