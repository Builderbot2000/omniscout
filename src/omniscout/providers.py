"""How to run each provider's own command-line tool for one question.

Every provider is asked the same way: a prompt and a JSON schema go in, one JSON object comes
out. The tools run signed in as the user, so scouts get web access and as little else as each
tool lets us enforce.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import threading
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any


class ProviderError(Exception):
    """The provider's tool failed or did not return usable JSON."""


@dataclass(frozen=True)
class Call:
    """One command to run, and what to feed it on stdin."""

    args: list[str]
    stdin: str = ""


@dataclass(frozen=True)
class Provider:
    name: str
    tool: str
    binary: str
    build: Callable[[str, dict, Path, str | None, int], Call]
    parse: Callable[[str, Path], Any]
    login: str
    # Keys only this provider may see. They are removed from every other provider's environment.
    keys: tuple[str, ...] = ()
    note: str = ""
    # Where else to look when the tool is not on PATH.
    find: Callable[[], str | None] = lambda: None

    def path(self) -> str | None:
        return shutil.which(self.binary) or self.find()

    def ask(self, prompt: str, schema: dict, *, model: str | None = None, timeout: int) -> dict:
        path = self.path()
        if path is None:
            raise ProviderError(f"{self.tool} is not installed ({self.binary} not found)")
        # An empty directory keeps the tool away from the user's files and project settings.
        with TemporaryDirectory(prefix="omniscout-", ignore_cleanup_errors=True) as tmp:
            workdir = Path(tmp)
            call = self.build(prompt, schema, workdir, model, timeout)
            code, out, err = _run([path, *call.args], call.stdin, workdir, self._env(), timeout)
            if code != 0:
                if out.lstrip().startswith("{"):
                    self.parse(out, workdir)  # Raises the tool's own message when it has one.
                raise ProviderError(f"{self.tool} exited with {code}: {_tail(err or out)}")
            answer = self.parse(out, workdir)
        if not isinstance(answer, dict):
            raise ProviderError(f"{self.tool} did not return a JSON object")
        return answer

    def _env(self) -> dict[str, str]:
        foreign = {key for p in PROVIDERS.values() if p.name != self.name for key in p.keys}
        return {k: v for k, v in os.environ.items() if k not in foreign - set(self.keys)}


_lock = threading.Lock()
_running: set[subprocess.Popen] = set()
_stopping = False


def stop_all() -> None:
    """Stop every running tool and refuse to start more. Used when the person interrupts."""
    global _stopping
    with _lock:
        _stopping = True
        for process in _running:
            _kill(process)


def _run(
    args: list[str], stdin: str, cwd: Path, env: dict[str, str], timeout: int
) -> tuple[int, str, str]:
    with _lock:
        if _stopping:
            raise ProviderError("interrupted")
        try:
            process = subprocess.Popen(
                args,
                cwd=cwd,
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                start_new_session=os.name == "posix",
            )
        except OSError as error:
            raise ProviderError(f"could not start: {error}") from None
        _running.add(process)
    try:
        out, err = process.communicate(stdin, timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill(process)
        process.communicate()
        raise ProviderError(f"stopped after {timeout} seconds without an answer") from None
    except BaseException:
        _kill(process)
        process.communicate()
        raise
    finally:
        with _lock:
            _running.discard(process)
    return process.returncode, out, err


def _kill(process: subprocess.Popen) -> None:
    """Stop the tool and anything it started."""
    if os.name == "posix":
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    else:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True)


def _tail(text: str, limit: int = 300) -> str:
    return " ".join(text.split())[-limit:] or "no output"


def extract_json(text: str) -> dict:
    """Read a JSON object from an answer that may have prose or a code fence around it."""
    decoder = json.JSONDecoder()
    best: dict | None = None
    best_size = 0
    position = text.find("{")
    while position != -1:
        try:
            value, end = decoder.raw_decode(text, position)
        except json.JSONDecodeError:
            position = text.find("{", position + 1)
            continue
        if isinstance(value, dict) and end - position > best_size:
            best, best_size = value, end - position
        position = text.find("{", end)
    if best is None:
        raise ProviderError(f"no JSON in the answer: {_tail(text)}")
    return best


def _load(text: str) -> dict:
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        raise ProviderError(f"unreadable output: {_tail(text)}") from None
    if not isinstance(value, dict):
        raise ProviderError(f"unexpected output: {_tail(text)}")
    return value


@cache
def _codex_in_windows_app() -> str | None:
    """The Codex desktop app carries the tool, in a folder whose name changes with each update."""
    if os.name != "nt":
        return None
    ask = "(Get-AppxPackage OpenAI.Codex).InstallLocation"
    try:
        answer = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ask],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    for folder in answer.stdout.splitlines():
        tool = Path(folder.strip()) / "app" / "resources" / "codex.exe"
        if folder.strip() and tool.is_file():
            return str(tool)
    return None


def _with_schema(prompt: str, schema: dict) -> str:
    return (
        f"{prompt}\n\nReply with one JSON object and nothing else. It must match this JSON "
        f"schema:\n{json.dumps(schema)}"
    )


# GPT, through Codex

CODEX_OFF = (
    "shell_tool",
    "unified_exec",
    "apps",
    "plugins",
    "hooks",
    "browser_use",
    "computer_use",
    "image_generation",
)


def _build_codex(prompt: str, schema: dict, workdir: Path, model: str | None, timeout: int) -> Call:
    schema_file = workdir / "schema.json"
    schema_file.write_text(json.dumps(schema), encoding="utf-8")
    # The config key works on older versions too; the --web-search flag does not.
    args = ["exec", "-c", "web_search=live", "--sandbox", "read-only", "--skip-git-repo-check"]
    args += ["--ephemeral", "--ignore-user-config", "--ignore-rules", "--no-subagents"]
    for feature in CODEX_OFF:
        args += ["--disable", feature]
    args += ["--output-schema", str(schema_file), "-o", str(workdir / "answer.json")]
    if model:
        args += ["--model", model]
    return Call([*args, "-"], prompt)


def _parse_codex(out: str, workdir: Path) -> dict:
    answer = workdir / "answer.json"
    return extract_json(answer.read_text(encoding="utf-8") if answer.exists() else out)


# Claude, through Claude Code

# Without this rule, page reading moves to a built-in subagent that the tool limit below removes.
CLAUDE_SETTINGS = {"permissions": {"deny": ["Agent(web-fetch)"]}}


def _build_claude(
    prompt: str, schema: dict, workdir: Path, model: str | None, timeout: int
) -> Call:
    web = "WebSearch,WebFetch"
    args = ["-p", "--output-format", "json", "--json-schema", json.dumps(schema)]
    args += ["--tools", web, "--allowedTools", web, "--permission-prompts", "none"]
    args += ["--safe-mode", "--strict-mcp-config", "--no-session-persistence"]
    args += ["--settings", json.dumps(CLAUDE_SETTINGS)]
    if model:
        args += ["--model", model]
    return Call(args, prompt)


def _parse_claude(out: str, workdir: Path) -> dict:
    envelope = _load(out)
    if envelope.get("is_error"):
        raise ProviderError(f"Claude Code: {_tail(str(envelope.get('result')))}")
    if isinstance(envelope.get("structured_output"), dict):
        return envelope["structured_output"]
    return extract_json(str(envelope.get("result") or ""))


# Gemini, through Antigravity CLI


def _build_antigravity(
    prompt: str, schema: dict, workdir: Path, model: str | None, timeout: int
) -> Call:
    schema_file = workdir / "schema.json"
    schema_file.write_text(json.dumps(schema), encoding="utf-8")
    args = ["--output-format", "json", "--json-schema", str(schema_file), "--sandbox"]
    args += ["--print-timeout", f"{timeout}s"]
    if model:
        args += ["--model", model]
    return Call([*args, "-p", prompt])


def _parse_antigravity(out: str, workdir: Path) -> dict:
    envelope = _load(out)
    if envelope.get("status") != "SUCCESS":
        problem = envelope.get("error") or envelope.get("status")
        raise ProviderError(f"Antigravity CLI: {_tail(str(problem))}")
    if isinstance(envelope.get("structured_output"), dict):
        return envelope["structured_output"]
    return extract_json(str(envelope.get("response") or ""))


# DeepSeek, through DeepSeek Harness

DSH_OFF = (
    "tool-bash",
    "tool-pwsh",
    "tool-jobs",
    "tool-fs",
    "tool-fs-search",
    "tool-subagent",
    "tool-subagent-fork",
    "tool-subagent-control",
    "tool-workflow",
    "tool-skill",
)


def _build_dsh(prompt: str, schema: dict, workdir: Path, model: str | None, timeout: int) -> Call:
    rows = [f"- id: {tool}\n  disabled: true\n" for tool in DSH_OFF]
    if model:
        # A patch replaces the whole config of a row, so the provider has to be repeated.
        rows.append(
            "- id: agent-default-model\n  config:\n    provider: deepseek-official\n"
            f"    model: {json.dumps(model)}\n"
        )
    patch = workdir / "scout.yml"
    patch.write_text("".join(rows), encoding="utf-8")
    args = ["--profile", "headless", "--patch", str(patch)]
    args += ["--permission-mode", "read-only", "--approval-policy", "never", "-"]
    return Call(args, _with_schema(prompt, schema))


def _parse_dsh(out: str, workdir: Path) -> dict:
    return extract_json(out)


PROVIDERS: dict[str, Provider] = {
    p.name: p
    for p in (
        Provider(
            name="gpt",
            tool="Codex",
            binary="codex",
            build=_build_codex,
            parse=_parse_codex,
            login="run `codex login` and choose Sign in with ChatGPT",
            keys=("OPENAI_API_KEY", "CODEX_API_KEY"),
            find=_codex_in_windows_app,
        ),
        Provider(
            name="claude",
            tool="Claude Code",
            binary="claude",
            build=_build_claude,
            parse=_parse_claude,
            login="run `claude` once and sign in with your Claude plan",
            keys=("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN"),
        ),
        Provider(
            name="gemini",
            tool="Antigravity CLI",
            binary="agy",
            build=_build_antigravity,
            parse=_parse_antigravity,
            login="run `agy` once and sign in with Google",
            keys=("GEMINI_API_KEY", "GOOGLE_API_KEY"),
            note="allow page reading once, see the README",
        ),
        Provider(
            name="deepseek",
            tool="DeepSeek Harness",
            binary="dsh",
            build=_build_dsh,
            parse=_parse_dsh,
            login="set DEEPSEEK_API_KEY",
            keys=("DEEPSEEK_API_KEY",),
        ),
    )
}
