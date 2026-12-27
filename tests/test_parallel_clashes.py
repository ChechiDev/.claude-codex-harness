"""Clash rules C4-C7 between the two lines of a pair (step 6b of the parallel design).

`clash_problems` is pure; what feeds it (`line_data`, `complete_in_main`,
`sealed_among`) only reads, and refuses when something cannot be read.
"""

from __future__ import annotations

from pathlib import Path

import _contract
import _oracle
import _parallel
import pytest
import test_parallel_check as check_tests
from _parallel import LineData, ParallelError, PlanFacts, clash_problems
from test_parallel_check import Repo

repo = check_tests.repo  # phase 01: 1.3 running on its branch, clean, at origin/main


def line(
    name: str,
    footprint: tuple[str, ...] = (),
    context: tuple[str, ...] = (),
    depends: tuple[str, ...] = (),
    migrates: tuple[str, ...] = (),
) -> LineData:
    return LineData(
        name, frozenset(footprint), frozenset(context), frozenset(depends), frozenset(migrates)
    )


def facts(
    complete: tuple[str, ...] = (),
    skipped: tuple[str, ...] = (),
    sealed: tuple[str, ...] = (),
) -> PlanFacts:
    return PlanFacts(frozenset(complete), frozenset(skipped), frozenset(sealed))


def both_ways(first: LineData, second: LineData, state: PlanFacts | None = None) -> list[str]:
    """The refusals, checked to be the same whichever line is named first."""
    state = state or facts()
    found = sorted(str(r) for r in clash_problems(first, second, state))
    assert found == sorted(str(r) for r in clash_problems(second, first, state))
    assert all(text.startswith("parallel: ") and " → " in text for text in found)
    return found


def test_two_independent_lines_do_not_clash() -> None:
    first = line("1.3", ("src/a.py", "tests/test_a.py"), ("src/common.py",), ("1.1.1",))
    second = line("1.5", ("src/b.py", "src/a.pyi"), ("src/common.py",), ("1.1.2",))
    assert both_ways(first, second, facts(complete=("1.1.1", "1.1.2"))) == []


# ── C4: footprints ───────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ("src/a.py", "src/a.py"),
        ("vendor/x/", "vendor/x/lib.py"),  # an untracked nested repository
        ("src/app", "src/app/users.py"),  # a declared directory
        ("./src/a.py", "src/a.py"),
        (".", "src/a.py"),
    ],
)
def test_overlapping_footprints_clash(one: str, other: str) -> None:
    for first, second in ((one, other), (other, one)):
        found = both_ways(line("1.3", (first,)), line("1.5", (second,)))
        [text] = [t for t in found if "both touch" in t]  # "." is global too (C7)
        assert "1.3" in text and "1.5" in text


def test_a_shared_name_prefix_is_not_an_overlap() -> None:
    assert both_ways(line("1.3", ("src/app",)), line("1.5", ("src/app2/x.py",))) == []


# ── C5: dependencies and context ─────────────────────────────────────────────


@pytest.mark.parametrize(
    ("dep", "state", "word"),
    [
        ("1.5.1", facts(), "other line"),
        ("1.5.1", facts(complete=("1.5.1",)), "other line"),
        ("1.4.1", facts(skipped=("1.4",)), "skipped"),
        ("1.4.1", facts(complete=("1.4.1",), skipped=("1.4",)), "skipped"),
        ("1.2.1", facts(), "not complete"),
    ],
)
def test_an_open_dependency_clashes_from_either_line(dep: str, state: PlanFacts, word: str) -> None:
    [text] = both_ways(line("1.3", depends=(dep,)), line("1.5"), state)
    assert dep in text and word in text
    mirrored = dep.replace("1.5.", "1.3.")
    [text] = both_ways(line("1.3"), line("1.5", depends=(mirrored,)), state)
    assert mirrored in text and word in text


@pytest.mark.parametrize(
    ("context", "touched"),
    [("src/a.py", "src/a.py"), ("src/app/", "src/app/x.py"), ("vendor/x/doc.md", "vendor/x/")],
)
def test_context_in_the_other_footprint_clashes(context: str, touched: str) -> None:
    [text] = both_ways(line("1.3", context=(context,)), line("1.5", (touched,)))
    assert "Context" in text
    [text] = both_ways(line("1.3", (touched,)), line("1.5", context=(context,)))
    assert "Context" in text


def test_a_line_may_read_what_it_writes() -> None:
    assert both_ways(line("1.3", ("src/a.py",), ("src/a.py",)), line("1.5")) == []


# ── C6: oracles and contract ─────────────────────────────────────────────────


def test_migrates_clashes_from_either_line() -> None:
    old = ("tests/acceptance/test_1.1.1.py",)
    for first, second in (
        (line("1.3", migrates=old), line("ISS-4")),
        (line("1.3"), line("ISS-4", migrates=old)),
    ):
        [text] = both_ways(first, second)
        assert "migrates" in text


@pytest.mark.parametrize(
    ("touched", "sealed"),
    [("tests/conftest.py", "tests/conftest.py"), ("tests/", "tests/conftest.py")],
)
def test_a_sealed_input_in_a_footprint_clashes(touched: str, sealed: str) -> None:
    state = facts(sealed=(sealed,))
    for first, second in (
        (line("1.3", (touched,)), line("1.5")),
        (line("1.3"), line("1.5", (touched,))),
    ):
        [text] = both_ways(first, second, state)
        assert "sealed" in text and touched.rstrip("/") in text


# ── C7: global paths ─────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "path",
    [
        "harness.toml",
        "pyproject.toml",
        "services/api/pyproject.toml",
        "uv.lock",
        "web/package-lock.json",
        "../pnpm-lock.yaml",
        "docs/stack.md",
        "docs/releases.md",
        "docs/",
        ".gitattributes",
        "progress/parallel.json",
    ],
)
def test_a_global_path_in_a_footprint_clashes(path: str) -> None:
    for first, second in (
        (line("1.3", (path,)), line("1.5")),
        (line("1.3"), line("1.5", (path,))),
    ):
        found = both_ways(first, second)
        assert found and all("global" in text for text in found)


def test_look_alikes_are_not_global_paths() -> None:
    paths = ("docs/stack.md.bak", "src/harness.toml", "src/uv.lock.py")
    assert both_ways(line("1.3", paths), line("1.5")) == []


# ── collecting the data ──────────────────────────────────────────────────────


@pytest.fixture
def project(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> Repo:
    monkeypatch.chdir(repo.root)
    monkeypatch.setattr(_oracle, "ROOT", repo.root.resolve())
    monkeypatch.setattr(_contract, "ROOT", repo.root.resolve())
    return repo


def _spec(repo: Repo, sid: str) -> Path:
    [path] = repo.root.glob(f"docs/plan/phase-*/{sid}*.md")
    return path


def _unchanged(repo: Repo) -> tuple[object, bytes]:
    snapshot = repo.snapshot()
    return snapshot, (repo.root / ".git/index").read_bytes()


def test_line_data_reads_specs_and_changes(project: Repo) -> None:
    project.plan.sub("1.3.2", depends="1.3.1").sub("1.4.1")
    project.plan.sub("1.3.3", depends="1.4.1").sync()
    spec = _spec(project, "1.3.2")
    spec.write_text(spec.read_text() + "\n## Context\n- read `src/app/base.py` first\n")
    (project.root / "new.py").write_text("x = 1\n")
    before = _unchanged(project)
    data = _parallel.line_data("1.3")
    assert _unchanged(project) == before
    assert data.line == "1.3"
    assert {"src/app/m131.py", "new.py"} <= data.footprint
    assert data.context == {"src/app/base.py"}
    assert data.depends == {"1.4.1"}  # its own leaves are not outside dependencies
    assert data.migrates == frozenset()


def test_line_data_reads_migrates(project: Repo) -> None:
    old = "tests/acceptance/test_1.1.1.py"
    spec = _spec(project, "1.3.1")
    spec.write_text(spec.read_text().replace("- depends:", f"- migrates:\n  - {old}\n- depends:"))
    assert _parallel.line_data("1.3").migrates == {old}


def test_line_data_of_an_unreadable_spec_refuses(project: Repo) -> None:
    _spec(project, "1.3.1").write_bytes(b"\xff\xfe")
    with pytest.raises(ParallelError):
        _parallel.line_data("1.3")


def test_complete_leaves_are_those_of_origin_main(project: Repo) -> None:
    project.plan.sub("1.2.1", "done").sync()
    assert _parallel.complete_in_main() == frozenset()  # not merged yet
    project.commit_push("close 1.2.1")
    assert _parallel.complete_in_main() == {"1.2.1"}


def test_complete_without_origin_main_refuses(project: Repo) -> None:
    project.git("update-ref", "-d", "refs/remotes/origin/main")
    with pytest.raises(ParallelError):
        _parallel.complete_in_main()


def test_plan_facts_list_the_skipped_tasks(project: Repo) -> None:
    facts_found = _parallel.plan_facts("1.3", "1.5", frozenset())
    assert facts_found.skipped == {"1.2", "1.4"}
    assert facts_found.sealed == frozenset()


def test_sealed_among_names_the_inputs_of_both_contracts(project: Repo) -> None:
    paths = frozenset({"tests/conftest.py", "ruff.toml", "Makefile", "src/a.py"})
    assert _parallel.sealed_among(paths) == {"tests/conftest.py", "ruff.toml", "Makefile"}


def test_sealed_among_includes_what_the_baselines_resolved(project: Repo) -> None:
    baseline = project.root / _oracle.BASELINE
    baseline.parent.mkdir(exist_ok=True)
    baseline.write_text('{"selection": {"plugin:p": "abc tools/plugin.py"}}\n')
    (project.root / "tools").mkdir()
    (project.root / "tools/plugin.py").write_text("x = 1\n")
    seal = f"{_oracle._sha_file(baseline)}  {_oracle.BASELINE}\n"
    (project.root / _oracle.BASELINE_SEAL).write_text(seal)
    # a directory entry of a footprint must meet the file inside it
    assert "tools/plugin.py" in _parallel.sealed_among(frozenset({"tools/"}))


@pytest.mark.parametrize("module", [_oracle, _contract])
def test_sealed_among_refuses_a_broken_seal(project: Repo, module: object) -> None:
    name = "oracle" if module is _oracle else "contract"
    (project.root / "progress" / f"{name}_baseline.json").write_text("{}\n")
    (project.root / "progress" / f"{name}_baseline.sha256").write_text("0" * 64 + "  x\n")
    with pytest.raises(ParallelError):
        _parallel.sealed_among(frozenset({"src/a.py"}))


def test_sealed_among_refuses_another_project_root(
    project: Repo, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(_oracle, "ROOT", tmp_path)
    with pytest.raises(ParallelError):
        _parallel.sealed_among(frozenset({"src/a.py"}))


def test_a_global_name_anywhere_in_a_path_clashes() -> None:
    [text] = both_ways(line("1.3", ("web/uv.lock/child",)), line("1.5"))
    assert "global" in text


@pytest.mark.parametrize("content", ["null", "[]", "{}"])
def test_complete_with_an_invalid_merged_plan_refuses(project: Repo, content: str) -> None:
    (project.root / "feature_list.json").write_text(content + "\n")
    project.commit_push("broken plan")
    with pytest.raises(ParallelError):
        _parallel.complete_in_main()


def test_a_legacy_i5_baseline_with_an_unreadable_commit_refuses(project: Repo) -> None:
    baseline = project.root / _contract.BASELINE
    baseline.parent.mkdir(exist_ok=True)
    baseline.write_text('{"version": 1, "from": "' + "1" * 40 + '", "inputs": {}}\n')
    seal = f"{_oracle._sha_file(baseline)}  {_contract.BASELINE}\n"
    (project.root / _contract.BASELINE_SEAL).write_text(seal)
    with pytest.raises(ParallelError):
        _parallel.sealed_among(frozenset({"src/a.py"}))


def test_context_through_a_symlink_names_both_paths(project: Repo) -> None:
    (project.root / "docs/v2.md").write_text("v2\n")
    (project.root / "docs/current.md").symlink_to("v2.md")
    spec = _spec(project, "1.3.1")
    spec.write_text(spec.read_text() + "\n## Context\n- `docs/current.md`\n")
    assert _parallel.line_data("1.3").context == {"docs/current.md", "docs/v2.md"}


def _seal_contract(repo: Repo, text: str) -> None:
    baseline = repo.root / _contract.BASELINE
    baseline.parent.mkdir(exist_ok=True)
    baseline.write_text(text)
    seal = f"{_oracle._sha_file(baseline)}  {_contract.BASELINE}\n"
    (repo.root / _contract.BASELINE_SEAL).write_text(seal)


def test_a_sealed_file_absent_here_still_counts(project: Repo) -> None:
    inputs = '{"version": 99, "inputs": {"make:test": "h", "plugin:p": "ab tools/plugin.py ."}}'
    _seal_contract(project, inputs + "\n")
    found = _parallel.sealed_among(frozenset({"tools/"}))
    assert "tools/plugin.py" in found
    assert not {"test", ".", "ab"} & found  # targets and words are not paths


def test_a_legacy_i5_baseline_from_a_ref_name_refuses(project: Repo) -> None:
    _seal_contract(project, '{"version": 1, "from": "HEAD", "inputs": {}}\n')
    with pytest.raises(ParallelError):
        _parallel.sealed_among(frozenset({"src/a.py"}))


def test_a_symlink_chain_names_every_link(project: Repo) -> None:
    (project.root / "docs/v2.md").write_text("v2\n")
    (project.root / "docs/stable.md").symlink_to("v2.md")
    (project.root / "docs/current.md").symlink_to(project.root / "docs/stable.md")
    spec = _spec(project, "1.3.1")
    spec.write_text(spec.read_text() + "\n## Context\n- `docs/current.md`\n")
    chain = {"docs/current.md", "docs/stable.md", "docs/v2.md"}
    assert _parallel.line_data("1.3").context == chain


def test_a_footprint_through_a_symlinked_directory_names_the_real_file(project: Repo) -> None:
    (project.root / "alias").symlink_to("src")
    spec = _spec(project, "1.3.1")
    spec.write_text(spec.read_text().replace("src/app/m131.py", "alias/app/m131.py"))
    found = _parallel.line_data("1.3").footprint
    assert {"alias/app/m131.py", "src/app/m131.py"} <= found


def test_a_symlink_loop_refuses(project: Repo) -> None:
    (project.root / "loop").symlink_to("loop")
    with pytest.raises(ParallelError):
        _parallel.line_data("1.3")


def test_the_target_of_a_linked_input_is_sealed(project: Repo) -> None:
    (project.root / "config").mkdir()
    (project.root / "config/testing.ini").write_text("[pytest]\n")
    (project.root / "pytest.ini").symlink_to("config/testing.ini")
    inputs = '{"version": 99, "inputs": {"make:x": "pytest.ini"}}\n'
    _seal_contract(project, inputs)
    found = _parallel.sealed_among(frozenset({"config/testing.ini"}))
    assert "config/testing.ini" in found


def test_context_names_existing_paths_without_extension_or_slash(project: Repo) -> None:
    (project.root / "scripts").mkdir()
    (project.root / "scripts/deploy").write_text("#!/bin/sh\n")
    spec = _spec(project, "1.3.1")
    spec.write_text(
        spec.read_text() + "\n## Context\n- run scripts/deploy, see `docs` and `User` in src\n"
    )
    assert _parallel.line_data("1.3").context == {"scripts/deploy", "docs"}


def test_a_tox_ini_only_the_other_line_has_is_an_input(project: Repo) -> None:
    path = "packages/app/tox.ini"
    assert _parallel.sealed_among(frozenset({path})) == {path}


# ── the two documents that any close may edit ────────────────────────────────


@pytest.mark.parametrize("doc", ["docs/architecture.md", "docs/conventions.md"])
def test_the_shared_documents_do_not_clash(doc: str) -> None:
    first = line("1.3", (doc, "src/a.py"), context=(doc,))
    second = line("1.5", (f"./{doc}", "src/b.py"), context=(doc,))
    assert both_ways(first, second) == []


@pytest.mark.parametrize("path", ["docs/stack.md", "docs/usage.md", "sub/docs/architecture.md"])
def test_other_documents_still_clash(path: str) -> None:
    assert both_ways(line("1.3", (path,)), line("1.5", (path,)))
