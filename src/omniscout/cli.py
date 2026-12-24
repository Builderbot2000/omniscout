"""The omniscout command."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from omniscout import store
from omniscout.models import SettingsError, load
from omniscout.providers import PROVIDERS, Provider
from omniscout.run import Options, RunError, scouting_run


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        # Windows consoles may not have every character a title can contain.
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    args = _parser().parse_args(argv)
    if args.command == "doctor":
        return _doctor()
    if args.command in ("add", "seen"):
        return _store(args)
    return _scout(args)


def _parser() -> argparse.ArgumentParser:
    defaults = Options()
    parser = argparse.ArgumentParser(
        prog="omniscout",
        description="Send AI scouts across the web and get one ranked index of links.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    scout = commands.add_parser("scout", help="run scouts on a direction")
    scout.add_argument(
        "direction", type=_direction, help="what to look for, or @file to read it from a file"
    )
    scout.add_argument(
        "--with",
        dest="providers",
        type=_providers,
        metavar="NAMES",
        help=f"providers to mix, comma separated: {', '.join(PROVIDERS)} (default: all installed)",
    )
    scout.add_argument("--scouts", type=_between(1, 12), default=defaults.scouts, metavar="N")
    scout.add_argument("--links", type=_between(1, 200), default=defaults.links, metavar="N")
    scout.add_argument(
        "--rounds",
        type=_between(1, 3),
        default=defaults.rounds,
        metavar="N",
        help="most rounds to run; later ones only fill gaps (default: %(default)s)",
    )
    scout.add_argument(
        "--timeout",
        type=_between(10, 7200),
        default=defaults.timeout,
        metavar="SECONDS",
        help="longest one scout may take (default: %(default)s)",
    )
    for flag, work in (("--scout-model", "scouts"), ("--lead-model", "studying and planning")):
        scout.add_argument(
            flag,
            action="append",
            type=_model,
            default=[],
            metavar="PROVIDER=MODEL",
            help=f"model for {work}, such as claude=sonnet; repeatable",
        )
    scout.add_argument("--settings", type=Path, metavar="FILE", help="settings file to use")
    scout.add_argument("--no-check", action="store_true", help="skip checking that links open")
    scout.add_argument("--out", type=Path, default=Path("runs"), help="where runs are saved")
    commands.add_parser("doctor", help="show which providers are installed")
    add = commands.add_parser("add", help="used by scouts: put finds in the index")
    add.add_argument("ticket", type=Path)
    add.add_argument("file", type=Path)
    seen = commands.add_parser("seen", help="used by scouts: what is in the index already")
    seen.add_argument("ticket", type=Path)
    return parser


class _Direction(str):
    """What to look for, with the name of the file it came from."""

    name = ""


def _direction(text: str) -> str:
    name = ""
    if text.startswith("@"):
        name = Path(text[1:]).stem
        try:
            text = Path(text[1:]).read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError) as error:
            raise argparse.ArgumentTypeError(f"cannot read {text[1:]}: {error}") from None
    if not text.strip():
        raise argparse.ArgumentTypeError("say what to look for")
    direction = _Direction(text.strip())
    direction.name = name
    return direction


def _between(low: int, high: int):
    def number(text: str) -> int:
        value = int(text)
        if not low <= value <= high:
            raise argparse.ArgumentTypeError(f"must be from {low} to {high}")
        return value

    return number


def _providers(text: str) -> list[str]:
    names = list(dict.fromkeys(name.strip() for name in text.split(",") if name.strip()))
    unknown = [name for name in names if name not in PROVIDERS]
    if unknown or not names:
        raise argparse.ArgumentTypeError(f"choose from {', '.join(PROVIDERS)}")
    return names


def _model(text: str) -> tuple[str, str]:
    name, _, model = text.partition("=")
    if name not in PROVIDERS or not model:
        raise argparse.ArgumentTypeError("write it as provider=model, such as claude=sonnet")
    return name, model


def _say(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def _pick(names: list[str] | None) -> list[Provider]:
    chosen = [PROVIDERS[name] for name in names or PROVIDERS]
    missing = [provider for provider in chosen if provider.path() is None]
    if names and missing:
        raise RunError("not installed: " + ", ".join(f"{p.name} ({p.binary})" for p in missing))
    found = [provider for provider in chosen if provider not in missing]
    if not found:
        raise RunError("no provider is installed. See the README, then run `omniscout doctor`")
    return found


def _scout(args: argparse.Namespace) -> int:
    try:
        models = load(args.settings)
    except SettingsError as error:
        _say(f"omniscout: {error}")
        return 1
    models.override("scouts", args.scout_model)
    models.override("lead", args.lead_model)
    options = Options(
        scouts=args.scouts,
        links=args.links,
        rounds=args.rounds,
        timeout=args.timeout,
        models=models,
        check_links=not args.no_check,
        name=args.direction.name,
    )
    try:
        result = scouting_run(args.direction, _pick(args.providers), options, args.out, _say)
    except RunError as error:
        _say(f"omniscout: {error}")
        return 1
    except KeyboardInterrupt:
        _say("omniscout: stopped")
        return 130
    # Kept short on purpose: another agent may be the one reading this.
    print(f"{result.links} links: {result.folder / 'index.md'}")
    print(f"{result.new} new in the index for this request: {result.index}")
    if result.failed:
        print(f"{result.failed} scouts failed; see {result.folder / 'status.json'}")
    return 0


def _store(args: argparse.Namespace) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        if args.command == "add":
            answer = store.add(args.ticket, args.file.read_bytes())
        else:
            answer = store.seen(args.ticket)
    except (OSError, ValueError) as error:
        _say(f"omniscout: {error}")
        return 1
    print(json.dumps(answer, ensure_ascii=False))
    return 0


def _doctor() -> int:
    try:
        models = load()
    except SettingsError as error:
        _say(f"omniscout: {error}")
        return 1
    for provider in PROVIDERS.values():
        path = provider.path()
        note = f"; {provider.note}" if provider.note else ""
        state = f"installed at {path}. To sign in, {provider.login}{note}" if path else "missing"
        print(f"{provider.name:<9} {provider.tool:<17} {state}")
    for role in ("scouts", "lead"):
        print(f"models for {role}: {models.describe(role, list(PROVIDERS))}")
    return 0 if any(p.path() for p in PROVIDERS.values()) else 1
