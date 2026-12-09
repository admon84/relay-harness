#!/usr/bin/env python3
"""The per-item options of the Relay queue.

An item sets an option with an indented line `relay: key=value`. One table lists the
keys, and the profiles are fixed lists of stages, so a queue cannot define its own.
The code here is pure. The queue and state scripts read the files.

An unknown or unusable option is a problem and never falls back to a default:
`profile=quik` must not start the full set of stages.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

PROFILES = {
    "full": ("brief", "plan", "impl", "review", "quality", "test_guide", "retro"),
    "quick": ("impl", "test_guide"),
    "review": ("branch_review",),
}
# A grouped item runs these after the last item of its group is on the run branch.
LATE_STAGES = ("test_guide", "retro")
PAUSE_AFTER = "after"

_OPTION_LINE = re.compile(r"\s*relay:(?P<option>.*)", re.IGNORECASE)
_UNINDENTED_OPTION = re.compile(r"relay:\s*\w+\s*=", re.IGNORECASE)
_GROUP_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")


class OptionError(ValueError):
    """A value that a key does not take. The message is for the user."""


def _profile(value: str) -> str:
    if value not in PROFILES:
        raise OptionError(f"profile is one of {', '.join(PROFILES)}, not `{value}`")
    return value


def _pause(value: str) -> str:
    if value != PAUSE_AFTER:
        raise OptionError(f"pause takes only `{PAUSE_AFTER}`, not `{value}`")
    return value


def _target(value: str) -> str:
    # A leading dash would read as a git option wherever the name is used on its own.
    if value.startswith("-") or any(char.isspace() for char in value):
        raise OptionError(f"target is the name of a branch, not `{value}`")
    return value


def _group(value: str) -> str:
    if not _GROUP_NAME.fullmatch(value):
        raise OptionError(f"group is a name of letters, digits, `-`, and `_`, not `{value}`")
    return value


@dataclass(frozen=True)
class Key:
    parse: Callable[[str], str]  # returns the value to store, or raises OptionError
    default: str | None = None


KEYS: Mapping[str, Key] = {
    "profile": Key(_profile, "full"),
    "target": Key(_target),
    "pause": Key(_pause),
    "group": Key(_group),
}


@dataclass(frozen=True)
class Options:
    """The options that one item sets. A key that it does not set has the default of the table."""

    values: tuple[tuple[str, str], ...] = ()

    def get(self, name: str) -> str | None:
        return dict(self.values).get(name, KEYS[name].default)

    @property
    def profile(self) -> str:
        return self.get("profile")  # type: ignore[return-value]

    @property
    def stages(self) -> tuple[str, ...]:
        return PROFILES[self.profile]

    @property
    def target(self) -> str | None:
        return self.get("target")

    @property
    def group(self) -> str | None:
        return self.get("group")

    @property
    def pauses(self) -> bool:
        return self.get("pause") == PAUSE_AFTER

    def to_json(self) -> dict[str, str]:
        return dict(self.values)

    @classmethod
    def from_json(cls, data: Mapping[str, str]) -> "Options":
        """Read stored options. A key that a later version removed must not break an old item."""
        return cls(tuple((name, value) for name, value in data.items() if name in KEYS))


@dataclass(frozen=True)
class Details:
    """The detail lines of an item, split into the text for the agents and the options."""

    text: tuple[str, ...] = ()
    options: Options = Options()
    problems: tuple[str, ...] = ()


def is_option_line(line: str) -> bool:
    return _OPTION_LINE.match(line) is not None


def is_meant_as_option(line: str) -> bool:
    """Whether a line outside every item was written as an option.

    An unindented line counts only in the full `relay: key=` form, so that a note
    that starts with "Relay:" stays a note.
    """
    return is_option_line(line) and (line[:1] in (" ", "\t") or _UNINDENTED_OPTION.match(line) is not None)


def _read_option(option: str, values: dict[str, str]) -> None:
    """Add one `key=value` pair to `values`, or raise OptionError."""
    name, separator, value = (part.strip() for part in option.partition("="))
    if not separator:
        raise OptionError(f"`relay: {option.strip()}` needs the form `relay: key=value`")
    if name not in KEYS:
        raise OptionError(f"`{name}` is not an option. The options are {', '.join(KEYS)}")
    if name in values:
        raise OptionError(f"{name} is set twice")
    if not value:
        raise OptionError(f"{name} has no value")
    values[name] = KEYS[name].parse(value)


def _conflicts(options: Options) -> list[str]:
    """The rules between keys. One line cannot test them, so they run after all lines."""
    problems = []
    if options.profile == "review" and not options.target:
        problems.append("a review item needs `relay: target=<branch>`")
    if options.profile != "review" and options.target:
        problems.append("target applies only to `profile=review`")
    if options.profile == "review" and options.group:
        problems.append("group does not apply to a review item, which has no late stage")
    return problems


def split_details(lines: Sequence[str]) -> Details:
    text: list[str] = []
    values: dict[str, str] = {}
    problems: list[str] = []
    for line in lines:
        match = _OPTION_LINE.match(line)
        if not match:
            text.append(line)
            continue
        try:
            _read_option(match.group("option"), values)
        except OptionError as error:
            problems.append(str(error))
    options = Options(tuple(values.items()))
    # A rule between keys on top of a bad line would report one mistake twice.
    return Details(tuple(text), options, tuple(problems or _conflicts(options)))
