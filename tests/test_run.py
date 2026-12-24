import json
import os
import signal
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from omniscout import links, store
from omniscout.cli import main
from omniscout.providers import PROVIDERS, ProviderError, extract_json
from omniscout.run import _example_urls


def scout(tmp_path, *extra):
    return main(["scout", "tiny robots", "--no-check", "--out", str(tmp_path / "runs"), *extra])


def only_run(tmp_path):
    (folder,) = [f for f in (tmp_path / "runs").iterdir() if f.name != "indexes"]
    return folder


def test_mixes_all_providers_into_one_index(tools, tmp_path, capsys):
    assert scout(tmp_path) == 0
    folder = only_run(tmp_path)

    data = json.loads((folder / "index.json").read_text())
    shared = data["links"][0]
    assert shared["title"] == "Shared page"
    assert sorted(f.split(":")[0] for f in shared["found_by"]) == sorted(PROVIDERS)
    assert len(data["links"]) == 5
    assert json.loads((folder / "status.json").read_text())["complete"] is True
    assert "A robot wakes up." in (folder / "index.md").read_text(encoding="utf-8")
    assert [m["url"] for m in data["could_not_open"]] == ["https://example.org/wall"]
    assert len(list((folder / "scouts").iterdir())) == 4
    # What a calling agent reads stays tiny.
    first, second = capsys.readouterr().out.splitlines()
    assert first == f"5 links: {folder / 'index.md'}"
    assert second.startswith("5 new in the index for this request: ")


def test_index_survives_a_run_that_is_stopped(tools, tmp_path, monkeypatch):
    def stop(job):
        raise KeyboardInterrupt

    # Finishing comes after the scouts, so this stops the run before it is marked complete.
    monkeypatch.setattr(store, "counts", stop)
    assert scout(tmp_path) == 130
    folder = only_run(tmp_path)
    data = json.loads((folder / "index.json").read_text(encoding="utf-8"))
    assert json.loads((folder / "status.json").read_text())["complete"] is False
    assert len(data["links"]) == 5


def test_failed_provider_is_replaced(tools, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_FAIL", "codex")
    assert scout(tmp_path, "--with", "gpt,claude", "--scouts", "2") == 0
    names = sorted(p.name for p in (only_run(tmp_path) / "scouts").iterdir())
    assert names == ["01-claude-angle-1.json", "02-claude-angle-2.json"]


def test_failed_scouts_are_in_the_status(tools, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_FAIL", "codex,agy")
    chosen = ["--with", "claude,gpt,gemini", "--scouts", "2", "--rounds", "1"]
    assert scout(tmp_path, *chosen) == 0
    status = json.loads((only_run(tmp_path) / "status.json").read_text())
    assert ["usage limit" in s["error"] for s in status["scouts"]] == [False, True]


def test_reports_when_everything_fails(tools, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("FAKE_FAIL", "codex,claude,agy,dsh")
    assert scout(tmp_path) == 1
    assert "usage limit reached" in capsys.readouterr().err


@pytest.mark.parametrize(("rounds", "reports"), [("1", 2), ("2", 4)])
def test_gaps_start_another_round(tools, tmp_path, monkeypatch, rounds, reports):
    monkeypatch.setenv("FAKE_GAPS", "1")
    assert scout(tmp_path, "--scouts", "2", "--rounds", rounds) == 0
    assert len(list((only_run(tmp_path) / "scouts").iterdir())) == reports


def test_dead_links_are_moved_out(tmp_path, monkeypatch):
    monkeypatch.setattr(
        links,
        "check",
        lambda url: ("dead", "page not found (404)") if "gone" in url else ("ok", ""),
    )
    ticket = make_ticket(tmp_path, check_links=True)
    urls = ["https://example.com/gone", "https://example.com/here"]
    finds = {"findings": [{"url": url, "title": url, "rating": 3} for url in urls]}
    answer = store.add(ticket, json.dumps(finds).encode("utf-16"))
    assert answer["dead"] == [{"url": urls[0], "reason": "page not found (404)"}]
    data = json.loads((tmp_path / "run" / "index.json").read_text(encoding="utf-8"))
    assert [link["url"] for link in data["links"]] == [urls[1]]
    assert data["could_not_open"][0]["reason"] == "page not found (404)"


def make_ticket(tmp_path, check_links=False):
    (tmp_path / "run" / "scouts").mkdir(parents=True)
    job = {
        "run": str(tmp_path / "run"),
        "combined": str(tmp_path / "combined"),
        "title": "Robots",
        "brief": {"title": "Robots", "looking_for": "robots"},
        "leave_out": [],
        "check_links": check_links,
    }
    return store.ticket(job, 1, "Angle", "claude")


def test_the_coordinator_leaves_every_find_in_place(tools, tmp_path, monkeypatch):
    before = {}

    def counts(job):
        for name in ("run", "combined"):
            for path in Path(job[name]).glob("*.*"):
                if path.name.startswith(("index", "links", "log")):
                    before[path] = path.read_bytes()
        return real(job)

    real = store.counts
    monkeypatch.setattr(store, "counts", counts)
    # A low limit steers the scouts; it must not drop what they added.
    assert scout(tmp_path, "--links", "1") == 0
    assert len(before) == 5
    assert all(path.read_bytes() == content for path, content in before.items())
    data = json.loads((only_run(tmp_path) / "index.json").read_text(encoding="utf-8"))
    assert len(data["links"]) == 5


def test_status_carries_no_content(tmp_path):
    ticket = make_ticket(tmp_path)
    finds = {"findings": [{"url": "https://example.com/a", "title": "A"}], "gaps": ["videos"]}
    store.add(ticket, json.dumps(finds).encode())
    assert store.status(ticket) == {"links": 1, "gaps": True}
    assert store.seen(ticket)["gaps"] == ["videos"]


def test_scouts_adding_at_once_lose_nothing(tmp_path):
    ticket = make_ticket(tmp_path)

    def add(n):
        finds = {"findings": [{"url": f"https://example.com/{n}", "title": str(n)}]}
        store.add(ticket, json.dumps(finds).encode())

    with ThreadPoolExecutor(8) as pool:
        list(pool.map(add, range(24)))
    state = json.loads((tmp_path / "combined" / "links.json").read_text(encoding="utf-8"))
    assert len(state["links"]) == store.status(ticket)["links"] == 24


def models_used(calls):
    """Model per tool, for the first (planning) call and for the scouts."""

    def model(call):
        args = call["args"]
        return args[args.index("--model") + 1] if "--model" in args else None

    lead, *scouts = calls
    return model(lead), {call["tool"]: model(call) for call in scouts}


def test_scouts_get_a_cheaper_model_by_default(tools, tmp_path):
    scout(tmp_path, "--with", "claude,gpt", "--scouts", "2")
    assert models_used(tools()) == (None, {"claude": "sonnet", "codex": "gpt-6-luna"})


def test_settings_file_and_flags_choose_models(tools, tmp_path):
    settings = tmp_path / "settings.toml"
    settings.write_text(
        '[scouts]\nclaude = "haiku"\ngpt = "default"\ngemini = "g"\n[lead]\nclaude = "opus"\n'
    )
    chosen = ["--with", "claude,gpt,gemini", "--scouts", "3", "--settings", str(settings)]
    scout(tmp_path, *chosen, "--scout-model", "gemini=flash")
    assert models_used(tools()) == ("opus", {"claude": "haiku", "codex": None, "agy": "flash"})


@pytest.mark.parametrize("text", ["[scout]\n", '[lead]\nbard = "x"\n', "[lead]\ngpt = 1\n", "["])
def test_bad_settings_are_explained(tools, tmp_path, text, capsys):
    settings = tmp_path / "settings.toml"
    settings.write_text(text)
    assert scout(tmp_path, "--settings", str(settings)) == 1
    assert str(settings) in capsys.readouterr().err
    assert tools() == []


def test_example_page_becomes_a_profile_for_every_step(tools, tmp_path):
    direction = "works like this:\nhttps://example.com/shared?\n"
    out = str(tmp_path / "runs")
    assert main(["scout", direction, "--no-check", "--with", "gpt,claude", "--out", out]) == 0
    probe, study, *rest = tools()
    assert "example.com" in probe["prompt"]
    assert "https://example.com/shared" in study["prompt"]
    assert len(rest) == 5
    assert all("rare-tag" in call["prompt"] for call in rest)
    folder = only_run(tmp_path)
    assert json.loads((folder / "profile.json").read_text())["essence"] == ["trust regained"]
    # The example itself is never offered back.
    links_found = json.loads((folder / "index.json").read_text())["links"]
    assert "Shared page" not in [link["title"] for link in links_found]


def test_another_provider_studies_what_the_first_cannot_open(tools, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_BLIND", "codex")
    out = str(tmp_path / "runs")
    args = ["scout", "like https://example.com/a", "--no-check", "--with", "gpt,claude"]
    assert main([*args, "--out", out]) == 0
    assert [c["tool"] for c in tools()[1:3]] == ["codex", "claude"]
    assert (only_run(tmp_path) / "profile.json").exists()


def test_run_goes_on_without_a_profile(tools, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_BLIND", "claude")
    out = str(tmp_path / "runs")
    args = ["scout", "like https://example.com/a", "--no-check", "--with", "claude"]
    assert main([*args, "--out", out]) == 0
    assert not (only_run(tmp_path) / "profile.json").exists()


@pytest.mark.parametrize(
    ("text", "urls"),
    [
        ("this:\nhttps://a.com/n1/\n?", ["https://a.com/n1/"]),
        ("like (https://a.com/x), or <https://b.com/y>.", ["https://a.com/x", "https://b.com/y"]),
        ("これhttps://a.com/n1/みたいな作品", ["https://a.com/n1/"]),
        ("no links here", []),
    ],
)
def test_finds_example_links(text, urls):
    assert _example_urls(text) == urls


def test_direction_from_a_file(tools, tmp_path):
    source = tmp_path / "direction.txt"
    source.write_text("静かな青春小説\n", encoding="utf-8")
    assert main(["scout", f"@{source}", "--no-check", "--out", str(tmp_path / "runs")]) == 0
    brief = json.loads((only_run(tmp_path) / "brief.json").read_text(encoding="utf-8"))
    assert brief["direction"] == "静かな青春小説"


def test_progress_survives_a_narrow_console(tools, tmp_path):
    env = {**os.environ, "PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0"}
    env["PYTHONPATH"] = str(Path(__file__).parents[1] / "src")
    code = "from omniscout import cli; cli.main(['doctor']); cli._say('小説')"
    run = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True)
    assert run.returncode == 0, run.stderr


def test_every_provider_follows_the_same_model_setting(tmp_path):
    for provider in PROVIDERS.values():
        call = provider.build("hi", {}, tmp_path, "chosen-model", 10)
        written = "".join(f.read_text() for f in tmp_path.iterdir())
        assert "chosen-model" in " ".join(call.args) + written, provider.name


def test_missing_provider_is_named(tools, tmp_path, capsys):
    (tools.bin / "agy").unlink()
    assert scout(tmp_path, "--with", "gemini") == 1
    assert "gemini (agy)" in capsys.readouterr().err


def test_failure_shows_the_tools_own_message(tools):
    envelope = '{"is_error": true, "result": "Not signed in", "uuid": "abc"}'
    (tools.bin / "claude").write_text(f"#!/bin/sh\necho '{envelope}'\nexit 1\n")
    with pytest.raises(ProviderError, match="^Claude Code: Not signed in$"):
        PROVIDERS["claude"].ask("hi", {}, timeout=10)


def test_slow_tool_is_stopped(tools, monkeypatch):
    monkeypatch.setenv("FAKE_HANG", "claude")
    began = time.monotonic()
    with pytest.raises(ProviderError, match="stopped after 1 seconds"):
        PROVIDERS["claude"].ask("hi", {}, timeout=1)
    assert time.monotonic() - began < 10


@pytest.mark.skipif(os.name != "posix", reason="uses POSIX signals")
def test_interrupt_ends_the_scouts(tools, tmp_path, monkeypatch):
    # The planner answers and the scouts hang, so the interrupt lands mid-scouting.
    monkeypatch.setenv("FAKE_HANG", "codex")
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).parents[1] / "src"))
    command = [sys.executable, "-m", "omniscout", "scout", "x", "--with", "claude,gpt"]
    run = subprocess.Popen([*command, "--out", str(tmp_path / "runs")], stderr=subprocess.PIPE)
    deadline = time.monotonic() + 20
    while not any(c["tool"] == "codex" for c in tools()):
        assert time.monotonic() < deadline
        time.sleep(0.05)
    run.send_signal(signal.SIGINT)
    _, err = run.communicate(timeout=15)
    assert run.returncode == 130
    assert b"stopped" in err


def test_extract_json_takes_the_answer_not_a_fragment():
    text = 'Like {"a": 1}. Answer:\n```json\n{"findings": [{"url": "https://x.y/{z}"}]}\n```'
    assert extract_json(text) == {"findings": [{"url": "https://x.y/{z}"}]}
    with pytest.raises(ProviderError):
        extract_json("nothing here {")
