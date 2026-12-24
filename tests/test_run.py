import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from omniscout import links
from omniscout.cli import main
from omniscout.providers import PROVIDERS, ProviderError, extract_json
from omniscout.run import _example_urls


def scout(tmp_path, *extra):
    return main(["scout", "tiny robots", "--no-check", "--out", str(tmp_path / "runs"), *extra])


def only_run(tmp_path):
    (folder,) = (tmp_path / "runs").iterdir()
    return folder


def test_mixes_all_providers_into_one_index(tools, tmp_path, capsys):
    assert scout(tmp_path) == 0
    folder = only_run(tmp_path)

    data = json.loads((folder / "index.json").read_text())
    shared = data["links"][0]
    assert shared["title"] == "Shared page"
    assert sorted(f.split(":")[0] for f in shared["found_by"]) == sorted(PROVIDERS)
    assert len(data["links"]) == 5
    assert [m["url"] for m in data["could_not_open"]] == ["https://example.org/wall"]
    assert len(list((folder / "scouts").iterdir())) == 4
    # What a calling agent reads stays tiny.
    assert capsys.readouterr().out == f"5 links: {folder / 'index.md'}\n"


def test_failed_provider_is_replaced(tools, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_FAIL", "codex")
    assert scout(tmp_path, "--with", "gpt,claude", "--scouts", "2") == 0
    names = sorted(p.name for p in (only_run(tmp_path) / "scouts").iterdir())
    assert names == ["01-claude-angle-1.json", "02-claude-angle-2.json"]


def test_reports_when_everything_fails(tools, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("FAKE_FAIL", "codex,claude,agy,dsh")
    assert scout(tmp_path) == 1
    assert "usage limit reached" in capsys.readouterr().err


@pytest.mark.parametrize(("rounds", "reports"), [("1", 2), ("2", 3)])
def test_gaps_start_another_round(tools, tmp_path, monkeypatch, rounds, reports):
    monkeypatch.setenv("FAKE_GAPS", "1")
    assert scout(tmp_path, "--scouts", "2", "--rounds", rounds) == 0
    assert len(list((only_run(tmp_path) / "scouts").iterdir())) == reports


def test_dead_links_are_moved_out(tools, tmp_path, monkeypatch):
    monkeypatch.setattr(
        links,
        "check",
        lambda url: ("dead", "page not found (404)") if "shared" in url else ("ok", ""),
    )
    assert main(["scout", "robots", "--with", "claude", "--out", str(tmp_path / "runs")]) == 0
    data = json.loads((only_run(tmp_path) / "index.json").read_text())
    assert [link["url"] for link in data["links"]] == ["https://example.com/claude"]
    assert data["could_not_open"][-1]["reason"] == "page not found (404)"


def test_each_provider_sees_only_its_own_key(tools, tmp_path, monkeypatch):
    for key in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "DEEPSEEK_API_KEY"):
        monkeypatch.setenv(key, "x")
    scout(tmp_path)
    assert {c["tool"]: c["keys"] for c in tools()} == {
        "codex": ["OPENAI_API_KEY"],
        "claude": ["ANTHROPIC_API_KEY"],
        "agy": ["GEMINI_API_KEY"],
        "dsh": ["DEEPSEEK_API_KEY"],
    }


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
    study, *rest = tools()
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
    assert [c["tool"] for c in tools()[:2]] == ["codex", "claude"]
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
