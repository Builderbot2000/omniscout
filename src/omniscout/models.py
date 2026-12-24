"""Which model each provider uses for which work."""

from __future__ import annotations

import tomllib
from pathlib import Path

from omniscout.providers import PROVIDERS

# Scouts do nearly all the reading, so they get a cheaper model. The lead studies examples, plans
# and looks for gaps: a few short calls a run. A provider left out here, or set to "default", uses
# its tool's own default model.
DEFAULTS: dict[str, dict[str, str]] = {
    "scouts": {"claude": "sonnet", "gpt": "gpt-6-luna", "deepseek": "deepseek-flash"},
    "lead": {},
}
FILE_NAME = "omniscout.toml"


class SettingsError(Exception):
    """The settings file cannot be used."""


class Models:
    def __init__(self, settings: dict[str, dict[str, str]] | None = None) -> None:
        self._by_role = {
            role: {**DEFAULTS[role], **(settings or {}).get(role, {})} for role in DEFAULTS
        }

    def get(self, role: str, provider: str) -> str | None:
        """The model to ask for, or None for the tool's own default."""
        model = self._by_role[role].get(provider)
        return None if model == "default" else model

    def override(self, role: str, choices: list[tuple[str, str]]) -> None:
        self._by_role[role].update(choices)

    def describe(self, role: str, providers: list[str]) -> str:
        return ", ".join(f"{p} {self.get(role, p) or '(tool default)'}" for p in providers)


def load(path: Path | None = None) -> Models:
    """Read the given file, or the first one found in this folder or the home folder."""
    if path is None:
        places = [Path(FILE_NAME), Path.home() / f".{FILE_NAME}"]
        path = next((place for place in places if place.is_file()), None)
    if path is None:
        return Models()
    try:
        settings = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        raise SettingsError(f"cannot read {path}: {error}") from None
    for role, choices in settings.items():
        if role not in DEFAULTS or not isinstance(choices, dict):
            raise SettingsError(f"{path}: use only the sections [scouts] and [lead], not {role}")
        for provider, model in choices.items():
            if provider not in PROVIDERS:
                raise SettingsError(f"{path}: {provider} is not one of {', '.join(PROVIDERS)}")
            if not isinstance(model, str) or not model:
                raise SettingsError(f"{path}: the model for {provider} must be a name in quotes")
    return Models(settings)
