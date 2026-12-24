import json
import sys
from pathlib import Path

import pytest


@pytest.fixture
def tools(tmp_path, monkeypatch):
    """Put stand-ins for all four tools first on PATH; returns a reader of their calls."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    source = (Path(__file__).parent / "fake_tool.py").read_text()
    for name in ("codex", "claude", "agy", "dsh"):
        script = bin_dir / name
        script.write_text(f"#!{sys.executable}\n{source}")
        script.chmod(0o755)
    log = tmp_path / "calls.jsonl"
    log.touch()
    monkeypatch.setenv("PATH", str(bin_dir))
    monkeypatch.setenv("FAKE_LOG", str(log))
    # Scouts run `python -m omniscout` from their own folder.
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).parents[1] / "src"))
    # Keep the developer's own settings files out of the tests.
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)

    def calls():
        return [json.loads(line) for line in log.read_text().splitlines()]

    calls.bin = bin_dir
    return calls
