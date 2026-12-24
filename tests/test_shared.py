import json

from omniscout import store
from omniscout.cli import main


def run(tmp_path, *extra):
    source = tmp_path / "robots.txt"
    source.write_text("tiny robots", encoding="utf-8")
    out = str(tmp_path / "runs")
    args = ["scout", f"@{source}", "--no-check", "--with", "claude", "--scouts", "1"]
    assert main([*args, "--out", out, *extra]) == 0
    return tmp_path / "runs" / "indexes" / "robots"


def saved(folder):
    return json.loads((folder / "links.json").read_text(encoding="utf-8"))


def test_runs_of_one_request_add_to_one_index(tools, tmp_path, capsys):
    folder = run(tmp_path)
    first = saved(folder)["links"]
    capsys.readouterr()
    run(tmp_path)
    again = saved(folder)["links"]
    assert [e["url"] for e in again] == [e["url"] for e in first]
    assert all(len(e["seen_in"]) == 2 for e in again)
    assert "0 new in the index" in capsys.readouterr().out


def test_scouts_look_up_what_was_found(tools, tmp_path):
    run(tmp_path)
    run(tmp_path)
    # The coordinator hands over no pages; the scout asks the index itself.
    prompt = tools()[-1]["prompt"]
    assert "https://example.com/claude" not in prompt
    ticket = sorted((tmp_path / "runs").glob("*/tickets/*.json"))[-1]
    found = store.seen(ticket)["already_found"]
    assert "https://example.com/claude" in [page["url"] for page in found]


def test_a_deleted_entry_stays_deleted(tools, tmp_path):
    folder = run(tmp_path)
    page = folder / "index.md"
    lines = page.read_text(encoding="utf-8").split("\n")
    kept = [line for line in lines if "(<https://example.com/claude>)" not in line]
    page.write_text("\n".join(kept), encoding="utf-8")
    run(tmp_path)
    state = saved(folder)
    assert "https://example.com/claude" not in [e["url"] for e in state["links"]]
    assert [e["url"] for e in state["removed"]] == ["https://example.com/claude"]
