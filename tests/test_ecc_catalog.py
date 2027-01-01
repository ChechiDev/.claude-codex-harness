"""The ECC catalog (Track 2, E1): a copy of somebody else's skills and agents, never loaded.

`catalog/ecc/` is untrusted text kept to choose from. Nothing in the toolkit may run it, link
it, lint it, collect it or offer it to an agent, and it is the copy that was downloaded:
SOURCE.toml has the commit and the digest. These tests read it only as bytes and names.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import stat
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

import _read_rules
import pytest
from conftest import TOOLKIT
from i0_projects import install_project
from mypy.config_parser import parse_config_file
from mypy.find_sources import InvalidSourceList, create_source_list
from mypy.options import Options

CATALOG = TOOLKIT / "catalog"
ECC = CATALOG / "ecc"
COPIED = ("agents", "skills")
LOADED_FROM = ("agents", "codex", "global", "lib", "packs", "skills", "templates", "templates-c")
# Files and folders some tool reads by itself when it works in, or below, their folder.
SELF_LOADED = frozenset(
    {
        "CLAUDE.md", "CLAUDE.local.md", "AGENTS.md", "AGENTS.override.md", "GEMINI.md",
        ".claude", ".claude-plugin", ".codex", ".cursor", ".agents", ".mcp.json",
        ".git", ".gitattributes", ".gitmodules", "conftest.py",
    }
)  # fmt: skip


def _toml(path: Path) -> dict[str, Any]:
    return tomllib.loads(path.read_text("utf-8"))


def _entries(root: Path) -> list[Path]:
    """Everything below `root`, no link followed."""
    return sorted(
        Path(base) / name for base, dirs, files in os.walk(root) for name in [*dirs, *files]
    )


def _copied_files(ecc: Path) -> list[Path]:
    return [path for top in COPIED for path in _entries(ecc / top) if not path.is_dir()]


def _digest(ecc: Path) -> str:
    """One line per file, as `sha256sum` writes it, sorted by path."""
    rows = sorted(
        (path.relative_to(ecc).as_posix(), hashlib.sha256(path.read_bytes()).hexdigest())
        for path in _copied_files(ecc)
    )
    return hashlib.sha256("".join(f"{sha}  {rel}\n" for rel, sha in rows).encode()).hexdigest()


def _plain(path: Path) -> bool:
    """A folder or a file without execution permission: no link, no special file."""
    mode = path.lstat().st_mode
    return stat.S_ISDIR(mode) or (stat.S_ISREG(mode) and not mode & 0o111)


def _unsafe(root: Path, names: frozenset[str] = SELF_LOADED) -> list[str]:
    """What the catalog may not have: links, special files, executables, self-loaded names."""
    found = [path for path in _entries(root) if not _plain(path) or path.name in names]
    return [path.relative_to(root).as_posix() for path in found]


def _agent_name(path: Path) -> str:
    named = re.search(r"^name:\s*[\"']?([^\"'\s]+)", path.read_text("utf-8"), re.MULTILINE)
    return named[1] if named else path.stem


def _from_ecc(toolkit: Path) -> list[str]:
    """Agents with the name of one of ECC, and agents or skills that are its text."""
    names = set(_toml(ECC / "names.toml")["agents"])
    texts = {path.read_bytes() for path in _copied_files(ECC) if path.suffix == ".md"}
    agents = [p for p in _entries(toolkit / "agents") if p.suffix == ".md"]
    loaded = [p for top in LOADED_FROM for p in _entries(toolkit / top) if p.suffix == ".md"]
    found = {p for p in agents if names & {p.stem, _agent_name(p)}}
    found |= {p for p in loaded if p.read_bytes() in texts}
    return sorted(p.relative_to(toolkit).as_posix() for p in found)


def _links_into(folder: Path, catalog: Path) -> list[str]:
    links = [path for path in _entries(folder) if path.is_symlink()]
    return [str(path) for path in links if path.resolve().is_relative_to(catalog.resolve())]


# ── the copy ─────────────────────────────────────────────────────────────────


def test_the_source_is_one_commit_with_its_license() -> None:
    source = _toml(ECC / "SOURCE.toml")
    assert source["repo"] == "https://github.com/affaan-m/ECC"
    assert re.fullmatch(r"[0-9a-f]{40}", source["commit"])
    assert source["commit_date"] <= source["downloaded"]
    assert source["license"] == "MIT"
    text = (ECC / "LICENSE").read_text("utf-8")
    assert text.startswith("MIT License\n\nCopyright (c) ")
    assert "this permission notice shall be included in all" in text
    assert text.rstrip().endswith("SOFTWARE.")


def test_nobody_edited_the_copy() -> None:
    source, files = _toml(ECC / "SOURCE.toml"), _copied_files(ECC)
    assert len(files) == source["files"]
    assert sum(path.stat().st_size for path in files) == source["bytes"]
    assert _digest(ECC) == source["sha256"]


def test_the_digest_sees_an_edit_and_a_rename(tmp_path: Path) -> None:
    for top in COPIED:
        (tmp_path / top).mkdir()
    page = tmp_path / "agents/a.md"
    page.write_text("one")
    before = _digest(tmp_path)
    page.write_text("two")
    edited = _digest(tmp_path)
    page.rename(tmp_path / "skills/a.md")
    assert len({before, edited, _digest(tmp_path)}) == 3


def test_git_keeps_every_file_as_it_is() -> None:
    """An ignored file would be missing from the commit; a converted one, another file."""
    command = ["git", "ls-files", "-o", "-i", "--exclude-standard", "--", "catalog"]
    ignored = subprocess.run(command, cwd=TOOLKIT, text=True, capture_output=True, check=True)
    assert ignored.stdout == ""
    files = [path.relative_to(TOOLKIT).as_posix() for path in _copied_files(ECC)]
    command = ["git", "-c", "core.quotePath=false", "check-attr", "text", "--", *files]
    attr = subprocess.run(command, cwd=TOOLKIT, text=True, capture_output=True, check=True)
    assert attr.stdout.splitlines() == [f"{name}: text: unset" for name in files]


def test_only_the_expected_entries() -> None:
    assert {p.name for p in CATALOG.iterdir()} == {".gitattributes", ".ignore", "ecc"}
    expected = {"LICENSE", "SOURCE.toml", "names.toml", *COPIED}
    assert {p.name for p in ECC.iterdir()} == expected


def test_no_link_executable_or_self_loaded_file() -> None:
    assert _unsafe(ECC) == []
    assert _unsafe(CATALOG, SELF_LOADED - {".gitattributes"}) == []  # the one at the top is ours


def test_each_unsafe_kind_is_found(tmp_path: Path) -> None:
    (tmp_path / "good.md").write_text("x")
    (tmp_path / "run.sh").write_text("x")
    (tmp_path / "run.sh").chmod(0o755)
    (tmp_path / "file-link").symlink_to("good.md")
    (tmp_path / "broken-link").symlink_to("/nowhere")
    (tmp_path / "folder-link").symlink_to(tmp_path)
    os.mkfifo(tmp_path / "pipe")
    (tmp_path / "skill/.claude").mkdir(parents=True)
    (tmp_path / "skill/CLAUDE.md").write_text("x")
    assert _unsafe(tmp_path) == [
        "broken-link", "file-link", "folder-link", "pipe", "run.sh",
        "skill/.claude", "skill/CLAUDE.md",
    ]  # fmt: skip


def test_the_names_cover_the_copy() -> None:
    names, source = _toml(ECC / "names.toml"), _toml(ECC / "SOURCE.toml")
    assert set(names) == {"agents", "commands", "hooks", "skills"}
    # ECC's commands and hooks are not in the copy: only the digest shows a lost name
    listed_sha = hashlib.sha256((ECC / "names.toml").read_bytes()).hexdigest()
    assert listed_sha == source["names_sha256"]
    for kind, listed in names.items():
        assert listed == sorted(set(listed)), kind
    agents = [*(ECC / "agents").glob("*.md"), *(ECC / "skills").glob("*/agents/*.md")]
    assert {p.stem for p in agents} | {_agent_name(p) for p in agents} <= set(names["agents"])
    assert {p.name for p in (ECC / "skills").iterdir()} <= set(names["skills"])
    assert {"react-test", "react-review", "tdd"} <= set(names["commands"])
    assert {"pre:bash:dispatcher", "gateguard-fact-force"} <= set(names["hooks"])


# ── nobody loads it ──────────────────────────────────────────────────────────


def test_no_agent_or_skill_of_ecc_is_ours() -> None:
    assert _from_ecc(TOOLKIT) == []


def test_an_agent_of_ecc_is_found_by_name_and_by_text(tmp_path: Path) -> None:
    for top in LOADED_FROM:
        (tmp_path / top).mkdir()
    shutil.copy(ECC / "agents/react-reviewer.md", tmp_path / "agents/renamed.md")
    (tmp_path / "agents/planner.md").write_text("ours, with a name of theirs")
    (tmp_path / "agents/other.md").write_text("---\nname: tdd-guide\n---\n")
    (tmp_path / "agents/leader.md").write_text("---\nname: leader\n---\n")
    (tmp_path / "skills/react").mkdir()
    shutil.copy(ECC / "skills/react-patterns/SKILL.md", tmp_path / "skills/react/SKILL.md")
    assert _from_ecc(tmp_path) == [
        "agents/other.md", "agents/planner.md", "agents/renamed.md", "skills/react/SKILL.md",
    ]  # fmt: skip


def test_no_link_of_the_toolkit_leads_to_the_catalog() -> None:
    assert [link for top in LOADED_FROM for link in _links_into(TOOLKIT / top, CATALOG)] == []


def test_the_installers_do_not_name_the_catalog() -> None:
    files = [TOOLKIT / name for name in ("install.sh", "link-global.sh", "settings.json")]
    files += [p for p in _entries(TOOLKIT / "lib") if p.suffix in {".py", ".sh", ".mk"}]
    assert [p.name for p in files if "catalog/" in p.read_text("utf-8")] == []


def test_a_project_gets_no_permission_to_read_it() -> None:
    allowed = {f"Read(/{TOOLKIT}/{name}/**)" for name in ("skills", "packs")}
    assert set(_read_rules.rules(TOOLKIT)) == allowed


@pytest.mark.e2e
def test_an_installed_project_is_offered_none_of_it(tmp_path: Path) -> None:
    """What Claude, Codex and make load: .claude/ and harness/. The link .harness/toolkit
    goes to the whole toolkit, the catalog too, but nothing is loaded from it directly."""
    project = install_project(tmp_path, "python")
    tops = [p for p in (project.root / ".claude").iterdir() if p.is_dir()]
    offered = [Path(top.resolve()) for top in [*tops, project.root / "harness"]]
    assert {TOOLKIT / "agents", TOOLKIT / "skills", TOOLKIT / "codex"} <= set(offered)
    assert not [top for top in offered if CATALOG.is_relative_to(top)]
    assert not [top for top in offered if top.is_relative_to(CATALOG)]
    assert [link for top in [*offered, project.root] for link in _links_into(top, CATALOG)] == []
    texts = {path.read_bytes() for path in _copied_files(ECC)} - {b""}
    own = [p for p in _entries(project.root) if p.is_file() and ".venv" not in p.parts]
    assert project.root / "pyproject.toml" in own
    assert [str(path) for path in own if path.read_bytes() in texts] == []  # nor a copy


# ── no tool reads it ─────────────────────────────────────────────────────────


def _tool(*args: str) -> subprocess.CompletedProcess[str]:
    command = [sys.executable, "-m", *args]
    return subprocess.run(command, cwd=TOOLKIT, text=True, capture_output=True, check=False)


def test_ruff_skips_it() -> None:
    shown = _tool("ruff", "check", "--show-files", ".")
    assert shown.returncode == 0, shown.stderr
    files = [Path(line).relative_to(TOOLKIT) for line in shown.stdout.splitlines()]
    assert Path("tests/test_ecc_catalog.py") in files
    assert not [path for path in files if path.parts[0] == "catalog"]


def test_mypy_skips_it(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(TOOLKIT)
    options = Options()
    parse_config_file(options, lambda: None, "pyproject.toml")
    assert not [name for name in options.files or [] if Path(name).parts[0] in {"catalog", "."}]
    with pytest.raises(InvalidSourceList):  # no Python file is left in it
        create_source_list(["catalog"], options)


def test_pytest_skips_it_also_when_asked() -> None:
    """With the addopts of the CI, that replace those of pyproject.toml."""
    run = _tool(
        "pytest", "-o", "addopts=", "-q", "--collect-only", "-p", "no:cacheprovider", "catalog"
    )
    assert run.returncode == pytest.ExitCode.NO_TESTS_COLLECTED, run.stdout + run.stderr


@pytest.mark.skipif(shutil.which("rg") is None, reason="ripgrep is not installed")
@pytest.mark.parametrize(("where", "status"), [(".", 0), ("catalog/ecc", 1)])
def test_the_search_of_the_agents_skips_it(where: str, status: int) -> None:
    """Claude Code and Codex search with ripgrep: reading the catalog has to be on purpose."""
    command = ["rg", "--files", "--hidden", where]
    found = subprocess.run(command, cwd=TOOLKIT, text=True, capture_output=True, check=False)
    assert found.returncode == status, found.stderr  # 1: it found no file
    paths = [line.removeprefix("./") for line in found.stdout.splitlines()]
    assert not [path for path in paths if path.startswith("catalog/ecc/")]
