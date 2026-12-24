import json

import pytest

from omniscout import searches, sites
from omniscout.cli import main

RECORD = {
    "site": "api.example.com",
    "rules": ["put words in word="],
    "example_address": "https://api.example.com/s?word=robot",
    "nothing_address": "https://api.example.com/s?word=qzxvkjw",
}


def run(tmp_path):
    direction = "robots from https://www.example.com/"
    out = str(tmp_path / "runs")
    return main(["scout", direction, "--no-check", "--with", "claude", "--out", out])


def saved(tmp_path):
    return json.loads((tmp_path / ".omniscout" / "sites" / "example.com.json").read_text())


def probes(tools):
    return [c for c in tools() if "Learn how each one can be" in c["prompt"]]


def serve(monkeypatch, nothing):
    pages = {RECORD["example_address"]: "result\\n" * 20, RECORD["nothing_address"]: nothing}
    monkeypatch.setattr(searches, "open_all", lambda addresses: {a: pages[a] for a in addresses})


@pytest.mark.parametrize(
    ("address", "site"),
    [
        ("https://api.syosetu.com/novelapi/api/", "syosetu.com"),
        ("syosetu.org", "syosetu.org"),
        ("https://www.bbc.co.uk/x", "bbc.co.uk"),
        ("../../etc", ""),
    ],
)
def test_subdomains_share_a_site(address, site):
    assert sites.name(address) == site


def test_a_site_is_probed_once_and_remembered(tools, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_SITES", json.dumps([RECORD]))
    serve(monkeypatch, "none")
    assert run(tmp_path) == 0
    assert saved(tmp_path)["rules"] == ["put words in word="]
    assert run(tmp_path) == 0
    assert len(probes(tools)) == 1
    assert "put words in word=" in tools()[-1]["prompt"]


def test_rules_that_ignore_the_words_are_not_saved(tools, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_SITES", json.dumps([RECORD]))
    serve(monkeypatch, "result\\n" * 20)
    assert run(tmp_path) == 0
    assert not (tmp_path / ".omniscout").exists()
    assert len(probes(tools)) == 2
    assert "nonsense word returned as much" in probes(tools)[1]["prompt"]


def test_a_broken_search_makes_the_site_be_learned_again(tools, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_SITES", json.dumps([RECORD]))
    serve(monkeypatch, "none")
    assert run(tmp_path) == 0
    broken = [{"address": RECORD["example_address"], "problem": "ignored the words"}]
    monkeypatch.setenv("FAKE_BROKEN", json.dumps(broken))
    assert run(tmp_path) == 0
    assert len(probes(tools)) == 2
    assert "ignored the words" in probes(tools)[1]["prompt"]
    assert "problems" not in saved(tmp_path)
