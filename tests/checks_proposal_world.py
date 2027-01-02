"""A project, a small toolkit index and a fake Codex, for the tests of the proposal of checks
(test_checks_propose.py, test_checks_apply.py)."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

import _checks
import _standards
import pytest

CHECKS = """
[stability]
summary = "Errors, time limits and concurrency"
base = true
globs = ["**"]
gates = ["plan", "code"]
size = 5000
[stability.points]
errors = "any project"
timeouts = "waits for something outside: network, process"

[component]
summary = "Components on their own"
base = true
globs = ["**/*.tsx"]
gates = ["code"]
size = 3000
[component.points]
states = "renders an interface"

[contract]
summary = "The API keeps its contract"
globs = ["src/api/**"]
gates = ["plan", "code"]
size = 4000
[contract.points]
schema = "has an API"
versions = "has an API with versions"

[ui]
summary = "The interface can be used by anyone"
globs = ["**/*.tsx"]
gates = ["code"]
size = 2000

[canary]
summary = "Part of the traffic first"
globs = ["**"]
gates = ["releases"]
size = 2000
"""
PACKS = """
[react]
summary = "How to write React"
globs = ["**/*.tsx"]
gates = ["plan", "code"]
size = 900

[secure]
summary = "How to handle untrusted input"
globs = ["**/*.py"]
gates = ["plan", "code"]
size = 900
"""
# Codex as the harness calls it: it keeps what it got and answers what the test left.
FAKE = """#!/usr/bin/env python3
import os, pathlib, sys
here = pathlib.Path(__file__).parent
args = sys.argv[1:]
(here / "args").write_text("\\n".join(args))
(here / "prompt").write_text(sys.stdin.read())
(here / "schema").write_text(pathlib.Path(args[args.index("--output-schema") + 1]).read_text())
print("SESSION OF CODEX")
if (here / "answer").exists():
    pathlib.Path(args[args.index("-o") + 1]).write_bytes((here / "answer").read_bytes())
sys.exit(int(os.environ.get("FAKE_CODEX_RC", "0")))
"""
Answer = dict[str, Any]


def says(name: str, use: bool, reason: str, **points: str) -> Answer:
    left = [{"point": point, "reason": why} for point, why in points.items()]
    return {"name": name, "use": use, "reason": reason, "not_applicable": left}


def base(name: str, reason: str, **points: str) -> Answer:
    """A base check has no `use`: it always applies."""
    return {k: v for k, v in says(name, True, reason, **points).items() if k != "use"}


def library() -> Answer:
    """A Python library: no API, no interface and no network."""
    return {
        "project": "a library that parses dates",
        "base": [
            base("stability", "parse() can fail", timeouts="it makes no network calls"),
            base("component", "only for interface files", states="it has no interface"),
        ],
        "checks": [
            says("contract", False, "it has no API: nothing listens"),
            says("ui", False, "it has no interface"),
        ],
        "packs": [
            {"name": "react", "use": False, "reason": "there is no React in pyproject.toml"},
            {"name": "secure", "use": True, "reason": "it parses text of others"},
        ],
    }


def entry(answer: Answer, kind: str, name: str) -> Answer:
    found: Answer = next(x for x in answer[kind] if x["name"] == name)
    return found


class World:
    """A git project with its toolkit index and a Codex that answers `answer`."""

    def __init__(self, tmp: Path) -> None:
        self.root = tmp / "proj"
        self.bin = tmp / "bin"
        self.logs = tmp / "logs"
        for folder in (self.root, self.bin, self.logs):
            folder.mkdir()
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        (self.bin / "codex").write_text(FAKE)
        (self.bin / "codex").chmod(0o755)
        self.proposal = self.root / ".git" / "harness-checks" / "proposal.toml"
        self.toml = self.root / "harness.toml"

    def answers(self, answer: Answer | str) -> None:
        text = answer if isinstance(answer, str) else json.dumps(answer)
        (self.bin / "answer").write_text(text)

    def got(self, what: str) -> str:
        return (self.bin / what).read_text()

    def write(self, rel: str, text: str) -> None:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def make_world(tmp: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    world = World(tmp)
    for module, text, name in ((_checks, CHECKS, "checks"), (_standards, PACKS, "packs")):
        index = tmp / f"{name}.toml"
        index.write_text(text)
        monkeypatch.setattr(module, "INDEX", index)
    monkeypatch.setenv("PATH", f"{world.bin}:{os.environ['PATH']}")
    monkeypatch.setenv("TMPDIR", str(world.logs))
    monkeypatch.setattr("tempfile.tempdir", None)
    monkeypatch.chdir(world.root)
    return world
