"""`make project-sync` (GitHub Project mirror, delivery 2).

A one-way, deterministic mirror of the plan (phases and tasks) into a GitHub
Project. Opt-in with `[project]` in harness.toml. Every test drives an in-memory
fake of GitHub through the injected runner: nothing here ever reaches the network.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import _config
import project_sync
import pytest
from conftest import TOOLKIT

PROJECT_TOML = '[project]\nowner = "acme"\nnumber = 7\n'
WRITE_VERBS = ("field-create", "item-create", "item-edit", "item-delete")
FULL_STATUS = ["Planned", "In progress", "In review", "Done", "Closed", "Superseded"]
MAP_DIR = Path("progress/project_items")


# ── a fake GitHub Project behind the runner ──────────────────────────────────


def _opt(args: Sequence[str], name: str) -> str | None:
    """The value of `--name=value` (the only form the adapter sends)."""
    found = [a.split("=", 1)[1] for a in args if a.startswith(f"--{name}=")]
    return found[-1] if found else None


@dataclass
class FakeGitHub:
    """GitHub as the adapter sees it: one Project, its fields and draft items, PRs."""

    status_options: list[str] = field(default_factory=lambda: list(FULL_STATUS))
    prs: list[dict[str, Any]] = field(default_factory=list)
    page_size: int = 2
    fail_at_write: int | None = None  # 1-based index of the write call that fails
    timeout_at_write: int | None = None
    lose_create_answer: bool = False  # create the item, then time out (answer lost)
    graphql_errors: bool = False
    before_delete: Callable[[dict[str, Any]], None] | None = None
    fail_delete: bool = False
    new_on_top: bool = False  # a new draft lands first (GitHub does not say where)
    calls: list[list[str]] = field(default_factory=list)
    timeouts: list[float] = field(default_factory=list)
    fields: list[dict[str, Any]] = field(default_factory=list)
    items: dict[str, dict[str, Any]] = field(default_factory=dict)
    seq: int = 0

    def __post_init__(self) -> None:
        self.fields = [
            {"id": "F_title", "name": "Title", "dataType": "TITLE"},
            {
                "id": "F_status",
                "name": "Status",
                "dataType": "SINGLE_SELECT",
                "options": [{"id": f"O_status_{n}", "name": n} for n in self.status_options],
            },
        ]

    # helpers for assertions
    @property
    def writes(self) -> list[list[str]]:
        edits = [c for c in self.calls if len(c) > 2 and c[1] == "project" and c[2] in WRITE_VERBS]
        return [*edits, *self.moves]

    @property
    def moves(self) -> list[list[str]]:
        """The position writes (GraphQL updateProjectV2ItemPosition)."""
        return [c for c in self.calls if c[1:3] == ["api", "graphql"] and _moving(c)]

    @property
    def order(self) -> list[str]:
        """The Project's items in their position (the order a view without sort shows)."""
        return list(self.items)

    def plan_order(self) -> list[str]:
        """The Plan ID of every item, in the Project's order."""
        return [str(self.items[i]["values"].get("Plan ID")) for i in self.order]

    def field_named(self, name: str) -> dict[str, Any]:
        return next(f for f in self.fields if f["name"] == name)

    def by_plan_id(self, plan_id: str) -> list[dict[str, Any]]:
        return [i for i in self.items.values() if i["values"].get("Plan ID") == plan_id]

    def one(self, plan_id: str) -> dict[str, Any]:
        found = [i for i in self.by_plan_id(plan_id) if i["values"].get("Status") != "Superseded"]
        assert len(found) == 1, found
        return found[0]

    # the runner
    def __call__(self, argv: Sequence[str], timeout: float) -> project_sync.Result:
        args = list(argv)
        self.calls.append(args)
        self.timeouts.append(timeout)
        if (len(args) > 2 and args[1] == "project" and args[2] in WRITE_VERBS) or _moving(args):
            n = len(self.writes)
            if self.timeout_at_write == n:
                raise subprocess.TimeoutExpired(args, timeout)
            if self.fail_at_write == n:
                return project_sync.Result(1, "", "HTTP 502: server error")
        handlers: dict[tuple[str, ...], Callable[[list[str]], project_sync.Result]] = {
            ("api", "graphql"): self._graphql,
            ("pr", "list"): self._pr_list,
            ("project", "field-create"): self._field_create,
            ("project", "item-create"): self._item_create,
            ("project", "item-edit"): self._item_edit,
            ("project", "item-delete"): self._item_delete,
        }
        handler = handlers.get(tuple(args[1:3]))
        if handler is None:
            return project_sync.Result(1, "", f"fake gh: unknown command {args[1:3]}")
        return handler(args[3:])

    def _pr_list(self, args: list[str]) -> project_sync.Result:
        assert "--state=all" in args
        prs = [{"isCrossRepository": False, **pr} for pr in self.prs]
        head = _opt(args, "head")
        prs = [pr for pr in prs if head is None or pr["headRefName"] == head]
        return project_sync.Result(0, json.dumps(prs), "")

    def _graphql(self, args: list[str]) -> project_sync.Result:
        pairs = {}
        for flag, value in zip(args[::2], args[1::2], strict=True):
            key, _, val = value.partition("=")
            pairs[key] = (flag, val)
        if _moving(["api", "graphql", *args]):
            return self._move(pairs)
        if "node(id: $item)" in pairs["query"][1]:
            return self._reread(pairs["item"][1])
        assert pairs["owner"] == ("-f", "acme")
        assert pairs["number"] == ("-F", "7")
        assert "query" in pairs
        start = int(pairs["cursor"][1]) if "cursor" in pairs else 0
        assert "orderBy: {field: POSITION, direction: ASC}" in pairs["query"][1]
        ids = self.order
        page = ids[start : start + self.page_size]
        more = start + self.page_size < len(ids)
        nodes = [self._node(self.items[i]) for i in page]
        if self.graphql_errors:
            answer = {"errors": [{"message": "Something went wrong"}], "data": None}
            return project_sync.Result(0, json.dumps(answer), "")
        project = {
            "id": "PVT_7",
            "fields": {"pageInfo": {"hasNextPage": False}, "nodes": self.fields},
            "items": {
                "pageInfo": {"hasNextPage": more, "endCursor": str(start + self.page_size)},
                "nodes": nodes,
            },
        }
        return project_sync.Result(
            0, json.dumps({"data": {"repositoryOwner": {"projectV2": project}}}), ""
        )

    def _node(self, item: dict[str, Any]) -> dict[str, Any]:
        values = []
        for name, value in item["values"].items():
            spec = self.field_named(name)
            ref = {"name": name}
            if spec["dataType"] == "TEXT":
                values.append(
                    {"__typename": "ProjectV2ItemFieldTextValue", "text": value, "field": ref}
                )
            elif spec["dataType"] == "NUMBER":
                values.append(
                    {
                        "__typename": "ProjectV2ItemFieldNumberValue",
                        "number": float(value),
                        "field": ref,
                    }
                )
            elif spec["dataType"] == "DATE":
                values.append(
                    {"__typename": "ProjectV2ItemFieldDateValue", "date": value, "field": ref}
                )
            else:
                values.append(
                    {
                        "__typename": "ProjectV2ItemFieldSingleSelectValue",
                        "name": value,
                        "field": ref,
                    }
                )
        values += item.get("other_nodes", [])  # value types the mirror does not read
        return {
            "id": item["id"],
            "isArchived": item.get("archived", False),
            "content": {
                "__typename": "DraftIssue",
                "id": item["content_id"],
                "title": item["title"],
                "body": item["body"],
                "assignees": {"totalCount": len(item.get("assignees", []))},
            },
            "fieldValues": {"pageInfo": {"hasNextPage": False}, "nodes": values},
        }

    def _move(self, pairs: dict[str, tuple[str, str]]) -> project_sync.Result:
        """updateProjectV2ItemPosition: the item right after `after`, or first without it."""
        assert all(flag == "-f" for flag, _ in pairs.values())
        assert pairs["project"][1] == "PVT_7"
        item = pairs["item"][1]
        after = pairs["after"][1] if "after" in pairs else None
        assert item in self.items and item != after and (after is None or after in self.items)
        moved = self.items.pop(item)
        ids = list(self.items)
        at = ids.index(after) + 1 if after is not None else 0
        ids.insert(at, item)
        everything = {**self.items, item: moved}
        self.items = {i: everything[i] for i in ids}
        answer = {"data": {"updateProjectV2ItemPosition": {"clientMutationId": None}}}
        return project_sync.Result(0, json.dumps(answer), "")

    def _field_create(self, args: list[str]) -> project_sync.Result:
        assert args[0] == "7" and _opt(args, "owner") == "acme"
        name, kind = _opt(args, "name"), _opt(args, "data-type")
        assert name and kind in ("TEXT", "SINGLE_SELECT", "DATE", "NUMBER")
        spec: dict[str, Any] = {"id": f"F_{name}", "name": name, "dataType": kind}
        if kind == "SINGLE_SELECT":
            opts = [a.split("=", 1)[1] for a in args if a.startswith("--single-select-options=")]
            spec["options"] = [{"id": f"O_{name}_{o}", "name": o} for o in opts]
        self.fields.append(spec)
        return project_sync.Result(0, json.dumps({"id": spec["id"]}), "")

    def _item_create(self, args: list[str]) -> project_sync.Result:
        assert args[0] == "7" and _opt(args, "owner") == "acme"
        assert "--format=json" in args and "--jq=.id" in args
        self.seq += 1
        item_id = f"PVTI_{self.seq:03d}"
        self.items[item_id] = {
            "id": item_id,
            "content_id": f"DI_{self.seq:03d}",
            "title": _opt(args, "title"),
            "body": _opt(args, "body") or "",
            "values": {},
        }
        if self.new_on_top:
            self.items = {item_id: self.items.pop(item_id), **self.items}
        if self.lose_create_answer:
            self.lose_create_answer = False
            raise subprocess.TimeoutExpired(["gh"], 30)
        return project_sync.Result(0, item_id + "\n", "")

    def _reread(self, item_id: str) -> project_sync.Result:
        """One item again (right before it is deleted); None once it is gone."""
        if self.before_delete is not None:  # someone touches it in the web meanwhile
            self.before_delete(self.items[item_id])
        node = self._node(self.items[item_id]) if item_id in self.items else None
        return project_sync.Result(0, json.dumps({"data": {"node": node}}), "")

    def _item_delete(self, args: list[str]) -> project_sync.Result:
        assert args[0] == "7" and _opt(args, "owner") == "acme"
        if self.fail_delete:
            return project_sync.Result(1, "", "HTTP 403: forbidden")
        item = self.items.pop(str(_opt(args, "id")))
        return project_sync.Result(0, item["id"] + "\n", "")

    def _item_edit(self, args: list[str]) -> project_sync.Result:
        target = _opt(args, "id")
        if target and target.startswith("DI_"):
            item = next(i for i in self.items.values() if i["content_id"] == target)
            if (title := _opt(args, "title")) is not None:
                item["title"] = title
            if (body := _opt(args, "body")) is not None:
                item["body"] = body
            return project_sync.Result(0, "{}", "")
        assert _opt(args, "project-id") == "PVT_7"
        item = self.items[str(target)]
        spec = next(f for f in self.fields if f["id"] == _opt(args, "field-id"))
        name = spec["name"]
        if "--clear" in args:
            item["values"].pop(name, None)
        elif (option := _opt(args, "single-select-option-id")) is not None:
            item["values"][name] = next(o["name"] for o in spec["options"] if o["id"] == option)
        elif (number := _opt(args, "number")) is not None:
            item["values"][name] = float(number)
        elif (date := _opt(args, "date")) is not None:
            item["values"][name] = date
        else:
            item["values"][name] = _opt(args, "text")
        return project_sync.Result(0, "{}", "")


def _moving(call: Sequence[str]) -> bool:
    return any(a.startswith("query=") and "updateProjectV2ItemPosition" in a for a in call)


# ── a project on disk ────────────────────────────────────────────────────────

TaskSpec = tuple[str, str, list[tuple[str, str, list[str]]]]  # id, title, subtasks


def _write_plan(
    root: Path, phases: dict[str, tuple[str, list[TaskSpec]]], tickets: dict[str, str] | None = None
) -> None:
    """docs/plan/ with the given phases, tasks and subtasks, then `make plan`."""
    plan = root / "docs" / "plan"
    if plan.exists():
        for path in sorted(plan.rglob("*"), reverse=True):
            path.unlink() if path.is_file() else path.rmdir()
    plan.mkdir(parents=True, exist_ok=True)
    (plan / "PLAN.md").write_text("# Project plan\n\n## Vision\nv.\n")
    (root / "progress").mkdir(exist_ok=True)
    for pid, (ptitle, tasks) in phases.items():
        body = ""
        folder = plan / f"phase-{pid}-p{pid}"
        for tid, ttitle, subs in tasks:
            ticket = f"- ticket: {tickets[tid]}\n" if tickets and tid in tickets else ""
            body += f"\n## {tid} {ttitle}\n{ticket}- layer: domain\n- goal: g.\n"
            for sid, status, files in subs:
                folder.mkdir(exist_ok=True)
                listed = "".join(
                    f"  - {f}\n" for f in files or [f"src/app/m{sid.replace('.', '')}.py"]
                )
                (folder / f"{sid}-s.md").write_text(
                    f"# {sid} Sub {sid}\n- status: {status}\n- layer: domain\n- depends: none\n"
                    f"- files:\n{listed}"
                    "- acceptance:\n"
                    f"  - AC1 | works | tests/acceptance/test_{sid}.py::test_ac1_works\n"
                )
        (plan / f"phase-{pid}-p{pid}.md").write_text(
            f"# Phase {pid} — {ptitle}\n- goal: g.\n{body}"
        )
    res = subprocess.run(
        ["python3", str(TOOLKIT / "lib" / "sync_plan.py")],
        cwd=root,
        text=True,
        capture_output=True,
        check=False,
    )
    assert res.returncode == 0, res.stdout + res.stderr


BASIC: dict[str, tuple[str, list[TaskSpec]]] = {
    "01": (
        "Foundations",
        [
            ("1.1", "Parser", [("1.1.1", "done", []), ("1.1.2", "in_progress", [])]),
            ("1.2", "Graph", [("1.2.1", "pending", [])]),
        ],
    ),
    "02": ("Delivery", []),
}


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "proj"
    root.mkdir()
    _write_plan(root, BASIC)
    (root / "harness.toml").write_text(PROJECT_TOML)
    monkeypatch.chdir(root)
    return root


def _run(gh: FakeGitHub, *args: str) -> int:
    return project_sync.main(list(args), runner=gh)


def _map(root: Path) -> list[dict[str, Any]]:
    folder = root / MAP_DIR
    return (
        [json.loads(p.read_text()) for p in sorted(folder.glob("*.json"))]
        if folder.is_dir()
        else []
    )


# ── config ───────────────────────────────────────────────────────────────────


def test_project_config_absent_is_none(tmp_path: Path) -> None:
    assert _config.load_project(tmp_path) is None
    (tmp_path / "harness.toml").write_text('[git]\nbranch = "feat/{task}-{slug}"\n')
    assert _config.load_project(tmp_path) is None


def test_project_config_valid(tmp_path: Path) -> None:
    (tmp_path / "harness.toml").write_text(PROJECT_TOML + 'timeout = 45\n[pr]\ngh = "/opt/gh"\n')
    cfg = _config.load_project(tmp_path)
    assert cfg == _config.ProjectConfig(owner="acme", number=7, timeout=45, gh="/opt/gh")
    (tmp_path / "harness.toml").write_text(PROJECT_TOML)
    cfg = _config.load_project(tmp_path)
    assert cfg is not None and cfg.timeout == _config.DEFAULT_PROJECT_TIMEOUT and cfg.gh == "gh"


@pytest.mark.parametrize(
    "body",
    [
        'owner = "acme"\n',  # no number
        "number = 7\n",  # no owner
        'owner = "acme"\nnumber = 0\n',
        'owner = "acme"\nnumber = true\n',
        'owner = "acme"\nnumber = "7"\n',
        'owner = "-acme"\nnumber = 7\n',
        'owner = "acme --web"\nnumber = 7\n',
        'owner = "ac\\nme"\nnumber = 7\n',
        'owner = "acme"\nnumber = 7\ntimeout = 0\n',
        'owner = "acme"\nnumber = 7\ntimeout = 9999\n',
        'owner = "acme"\nnumber = 7\nview = "board"\n',  # unknown key
    ],
)
def test_project_config_invalid_fails_closed(tmp_path: Path, body: str) -> None:
    (tmp_path / "harness.toml").write_text("[project]\n" + body)
    with pytest.raises(_config.ConfigError, match=r"\[project\]"):
        _config.load_project(tmp_path)


def test_project_config_not_a_table(tmp_path: Path) -> None:
    (tmp_path / "harness.toml").write_text('project = "acme/7"\n')
    with pytest.raises(_config.ConfigError, match=r"\[project\]"):
        _config.load_project(tmp_path)


# ── opt-in ───────────────────────────────────────────────────────────────────


def test_without_project_section_is_a_noop(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (project / "harness.toml").unlink()
    gh = FakeGitHub()
    assert _run(gh) == 0
    assert gh.calls == []
    out = capsys.readouterr()
    assert "no [project] in harness.toml" in out.out + out.err
    assert not (project / MAP_DIR).exists()


def test_invalid_config_fails_without_calling_gh(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (project / "harness.toml").write_text('[project]\nowner = "acme"\n')
    gh = FakeGitHub()
    assert _run(gh) == 1
    assert gh.calls == []
    assert "[project]" in capsys.readouterr().err


def test_stale_index_fails_without_calling_gh(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    spec = project / "docs/plan/phase-01-p01/1.2.1-s.md"
    spec.write_text(spec.read_text().replace("status: pending", "status: in_progress"))
    gh = FakeGitHub()
    assert _run(gh) == 1
    assert gh.calls == []
    assert "make plan" in capsys.readouterr().err


# ── first sync ───────────────────────────────────────────────────────────────


def test_first_sync_creates_fields_and_items(project: Path) -> None:
    gh = FakeGitHub()
    assert _run(gh) == 0
    names = [f["name"] for f in gh.fields]
    for name in (
        "Level",
        "Phase",
        "Subtasks",
        "Gate",
        "PR",
        "Started",
        "Finished",
        "Rounds",
        "Plan ID",
    ):
        assert name in names
    assert "Area" not in names  # no [[areas]]: no Area field
    assert gh.field_named("Level")["options"] == [
        {"id": "O_Level_Phase", "name": "Phase"},
        {"id": "O_Level_Task", "name": "Task"},
        {"id": "O_Level_Subtask", "name": "Subtask"},
    ]
    assert len(gh.items) == 7  # phases 01, 02, tasks 1.1, 1.2 and their 3 subtasks
    p1, t11, t12, p2 = gh.one("01"), gh.one("1.1"), gh.one("1.2"), gh.one("02")
    assert p1["title"] == "Phase 01 — Foundations"
    assert p1["values"] == {
        "Status": "In progress",
        "Level": "Phase",
        "Phase": "01",
        "Subtasks": "1/3",
        "Plan ID": "01",
    }
    assert t11["title"] == "1.1 Parser"
    assert t11["values"] == {
        "Status": "In progress",
        "Level": "Task",
        "Phase": "01",
        "Subtasks": "1/2",
        "Plan ID": "1.1",
    }
    assert "- [x] 1.1.1 Sub 1.1.1" in t11["body"]
    assert "- [ ] 1.1.2 Sub 1.1.2" in t11["body"]
    assert t12["values"]["Status"] == "Planned"
    assert p2["values"]["Status"] == "Planned"
    assert "Subtasks" not in p2["values"]
    entries = _map(project)
    assert sorted(e["plan_id"] for e in entries) == [
        "01",
        "02",
        "1.1",
        "1.1.1",
        "1.1.2",
        "1.2",
        "1.2.1",
    ]
    assert all(e["project"] == "acme/7" and not e["superseded"] for e in entries)
    t11_entry = next(e for e in entries if e["plan_id"] == "1.1")
    assert t11_entry["item"] == t11["id"] and t11_entry["branch"] == "feat/1.1-parser"


def test_every_call_carries_the_timeout(project: Path) -> None:
    gh = FakeGitHub()
    assert _run(gh, "--timeout", "12") == 0
    assert gh.timeouts and set(gh.timeouts) == {12.0}
    (project / "harness.toml").write_text(PROJECT_TOML + "timeout = 5\n")
    gh2 = FakeGitHub()
    assert _run(gh2) == 0
    assert set(gh2.timeouts) == {5.0}


def test_second_run_without_changes_writes_nothing(project: Path) -> None:
    gh = FakeGitHub()
    assert _run(gh) == 0
    before = json.dumps(_map(project), sort_keys=True)
    gh.calls.clear()
    assert _run(gh) == 0
    assert gh.writes == []
    assert json.dumps(_map(project), sort_keys=True) == before


def test_status_change_edits_only_what_changed(project: Path) -> None:
    gh = FakeGitHub()
    assert _run(gh) == 0
    spec = project / "docs/plan/phase-01-p01/1.1.2-s.md"
    spec.write_text(spec.read_text().replace("status: in_progress", "status: done"))
    _write_plan_sync(project)
    gh.calls.clear()
    assert _run(gh) == 0
    t11 = gh.one("1.1")
    assert t11["values"]["Status"] == "In review"  # all done, task-close pending
    assert t11["values"]["Subtasks"] == "2/2"
    assert "- [x] 1.1.2 Sub 1.1.2" in t11["body"]
    touched = {_opt(c, "id") for c in gh.writes}
    s112 = gh.one("1.1.2")  # its subtask's row too, now Done
    assert s112["values"]["Status"] == "Done"
    allowed = {t11["id"], t11["content_id"], gh.one("01")["id"], gh.one("01")["content_id"]}
    assert touched <= allowed | {s112["id"]}
    assert all(c[2] == "item-edit" for c in gh.writes)


def _write_plan_sync(root: Path) -> None:
    res = subprocess.run(
        ["python3", str(TOOLKIT / "lib" / "sync_plan.py")],
        cwd=root,
        text=True,
        capture_output=True,
        check=False,
    )
    assert res.returncode == 0, res.stdout + res.stderr


def test_task_closed_and_phase_statuses(project: Path) -> None:
    for sid in ("1.1.2", "1.2.1"):
        spec = project / f"docs/plan/phase-01-p01/{sid}-s.md"
        text = spec.read_text()
        spec.write_text(
            text.replace("status: in_progress", "status: done").replace(
                "status: pending", "status: done"
            )
        )
    _write_plan_sync(project)
    for name, verdict in (
        ("phase_review_01.md", "PHASE_APPROVED"),
        ("task_close_1.1.md", "TASK_CLOSE_APPROVED"),
    ):
        (project / "progress" / name).write_text(f"# Review\n\n**Verdict:** {verdict}\n")
    (project / "progress/plan_phase_01.sha256").write_text("x  docs/plan/phase-01-p01.md\n")
    gh = FakeGitHub()
    assert _run(gh) == 0
    # task flow: 1.1 closed (no git, no branch: nothing left to merge), 1.2 waits for its task-close
    assert gh.one("1.1")["values"]["Status"] == "Closed"
    assert gh.one("1.2")["values"]["Status"] == "In review"
    assert gh.one("01")["values"]["Status"] == "In review"
    (project / "progress/task_close_1.2.md").write_text("# R\n\n**Verdict:** TASK_CLOSE_APPROVED\n")
    (project / "progress/phase_close_01.md").write_text(
        "# R\n\n**Verdict:** PHASE_CLOSE_APPROVED\n"
    )
    assert _run(gh) == 0
    assert gh.one("01")["values"]["Status"] == "Closed"


def test_gate_and_rounds_from_review_history(project: Path) -> None:
    history = project / "progress/review_history"
    history.mkdir(parents=True)
    (history / "1.1.1.md").write_text(
        "# Review history: 1.1.1\n\n## Round 1: plan gate, PLAN_APPROVED (2026-12-01 10:00)\n\nx\n"
        "\n## Round 1: code gate, CHANGES_REQUESTED (2026-12-02 10:00)\n\nx\n"
        "\n## Round 2: code gate, APPROVED (2026-12-03 09:00)\n\nx\n"
    )
    (history / "1.1.2.md").write_text(
        "# Review history: 1.1.2\n\n"
        "## Round 1: plan gate, CHANGES_REQUESTED (2026-12-02 11:00)\n\nx\n"
    )
    (history / "phase-01.md").write_text(
        "# Review history: phase-01\n\n"
        "## Round 1: phase gate, PHASE_APPROVED (2026-11-30 08:00)\n\nx\n"
    )
    gh = FakeGitHub()
    assert _run(gh) == 0
    t11 = gh.one("1.1")["values"]
    assert t11["Rounds"] == 4.0
    assert t11["Gate"] == "code 1.1.1: APPROVED"
    assert gh.one("01")["values"]["Gate"] == "phase 01: PHASE_APPROVED"
    assert gh.one("01")["values"]["Rounds"] == 1.0
    assert "Rounds" not in gh.one("1.2")["values"]


# ── Areas ────────────────────────────────────────────────────────────────────

AREAS = (
    '\n[[areas]]\nname = "Input"\npaths = ["src/app/m111.py"]\n'
    '\n[[areas]]\nname = "Core"\npaths = ["src/core/**"]\n'
)


def test_area_field_with_areas(project: Path) -> None:
    (project / "harness.toml").write_text(PROJECT_TOML + AREAS)
    gh = FakeGitHub()
    assert _run(gh) == 0
    area = gh.field_named("Area")
    assert [o["name"] for o in area["options"]] == ["Input", "Core", "General"]
    assert gh.one("1.1")["values"]["Area"] == "Input"
    assert gh.one("1.2")["values"]["Area"] == "General"
    assert "Area" not in gh.one("01")["values"]  # phases have no Area


def test_a_project_with_the_old_unassigned_option_asks_for_general(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A Project mirrored before «General» replaced «Unassigned»: the sync stops before
    any write and names the option to add (docs: rename Unassigned to General)."""
    (project / "harness.toml").write_text(PROJECT_TOML + AREAS)
    gh = FakeGitHub()
    names = ["Input", "Core", "Unassigned"]
    options = [{"id": f"O_area_{n}", "name": n} for n in names]
    gh.fields.append(
        {"id": "F_area", "name": "Area", "dataType": "SINGLE_SELECT", "options": options}
    )
    assert _run(gh) == 1
    assert gh.writes == []
    assert 'field "Area" lacks the option(s) General' in capsys.readouterr().err


def test_area_name_with_comma_cannot_be_created(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (project / "harness.toml").write_text(
        PROJECT_TOML + '\n[[areas]]\nname = "Input, CLI"\npaths = ["src/**"]\n'
    )
    gh = FakeGitHub()
    assert _run(gh) == 1
    assert gh.writes == []
    assert "Area" in capsys.readouterr().err


def test_invalid_areas_fail_closed(project: Path) -> None:
    (project / "harness.toml").write_text(
        PROJECT_TOML + '\n[[areas]]\nname = "General"\npaths = ["x"]\n'
    )
    gh = FakeGitHub()
    assert _run(gh) == 1
    assert gh.calls == []


# ── the Project lacks what the mirror needs ──────────────────────────────────


def test_missing_status_options_stop_before_any_write(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    gh = FakeGitHub(status_options=["Todo", "In Progress", "Done"])  # a new Project's Status
    assert _run(gh) == 1
    assert gh.writes == []
    err = capsys.readouterr().err
    assert "Status" in err and "Planned" in err and "Superseded" in err and "In review" in err
    assert "In progress" not in err.split("lacks")[-1]  # "In Progress" matches, case aside


def test_field_with_wrong_type_fails_closed(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    gh = FakeGitHub()
    gh.fields.append({"id": "F_Rounds", "name": "Rounds", "dataType": "TEXT"})
    assert _run(gh) == 1
    assert gh.writes == []
    assert "Rounds" in capsys.readouterr().err


def test_dry_run_writes_nothing(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    gh = FakeGitHub()
    assert _run(gh, "--dry-run") == 0
    assert gh.writes == []
    assert not (project / MAP_DIR).exists()
    out = capsys.readouterr().out
    assert "create field Rounds" in out
    assert "create item 1.1" in out
    assert "dry run" in out


# ── untrusted text ───────────────────────────────────────────────────────────


def test_hostile_titles_stay_values(project: Path) -> None:
    phase = project / "docs/plan/phase-01-p01.md"
    phase.write_text(phase.read_text().replace("## 1.2 Graph", "## 1.2 --web @octocat `x` $(id)"))
    _write_plan_sync(project)
    gh = FakeGitHub()
    assert _run(gh) == 0
    for call in gh.writes:
        for arg in call[3:]:
            assert arg.startswith("--") and "=" in arg or arg == "7" or arg == "--clear", call
    title = gh.one("1.2")["title"]
    assert "\n" not in title and "$(id)" in title
    assert "@octocat" not in title  # mentions are neutralized
    assert "--web" in title


def test_title_sanitizer_is_one_line() -> None:
    assert project_sync.one_line("a\nb\r\tc d\x00e") == "a b c d e"
    assert project_sync.one_line("x" * 400) == "x" * 256
    assert project_sync.one_line("hi @bob and a@b.c") == "hi @⁠bob and a@⁠b.c"


# ── re-plan: pairing items with the new plan ─────────────────────────────────


def test_replan_renumbered_pairs_by_title(project: Path) -> None:
    gh = FakeGitHub()
    assert _run(gh) == 0
    parser, graph = gh.one("1.1")["id"], gh.one("1.2")["id"]
    _write_plan(
        project,
        {
            "01": (
                "Foundations",
                [
                    ("1.1", "Lexer", [("1.1.1", "pending", [])]),
                    ("1.2", "Parser", [("1.2.1", "done", []), ("1.2.2", "in_progress", [])]),
                    ("1.3", "Graph", [("1.3.1", "pending", [])]),
                ],
            ),
            "02": ("Delivery", []),
        },
    )
    gh.calls.clear()
    assert _run(gh) == 0
    assert gh.one("1.2")["id"] == parser and gh.one("1.2")["title"] == "1.2 Parser"
    assert gh.one("1.3")["id"] == graph
    lexer = gh.one("1.1")
    assert lexer["id"] not in (parser, graph) and lexer["title"] == "1.1 Lexer"
    cards = [i for i in gh.items.values() if i["values"]["Level"] in ("Phase", "Task")]
    assert len(cards) == 5
    assert not any(i["values"].get("Status") == "Superseded" for i in cards)
    # a subtask pairs only under its own task's card, by its title ("Sub <id>" here,
    # none kept): the old ones are Superseded, the new ones get cards, Lexer's too
    subs = [i for i in gh.items.values() if i not in cards]
    live = sorted(i["values"]["Plan ID"] for i in subs if i["values"]["Status"] != "Superseded")
    dead = sorted(i["values"]["Plan ID"] for i in subs if i["values"]["Status"] == "Superseded")
    assert live == ["1.1.1", "1.2.1", "1.2.2", "1.3.1"]
    assert dead == ["1.1.1", "1.1.2", "1.2.1"]
    entry = next(e for e in _map(project) if e["item"] == parser)
    assert entry["plan_id"] == "1.2"


def test_replan_pairs_by_branch_before_title(project: Path) -> None:
    (project / "harness.toml").write_text(PROJECT_TOML + '[git]\nbranch = "feat/{ticket}"\n')
    tickets = {"1.1": "T-1", "1.2": "T-2"}
    _write_plan(project, BASIC, tickets)
    gh = FakeGitHub()
    assert _run(gh) == 0
    parser = gh.one("1.1")["id"]
    renamed: dict[str, tuple[str, list[TaskSpec]]] = {
        "01": (
            "Foundations",
            [
                (
                    "1.1",
                    "Tokenizer and parser",
                    [("1.1.1", "done", []), ("1.1.2", "in_progress", [])],
                ),
                ("1.2", "Graph", [("1.2.1", "pending", [])]),
            ],
        ),
        "02": ("Delivery", []),
    }
    _write_plan(project, renamed, tickets)
    assert _run(gh) == 0
    assert gh.one("1.1")["id"] == parser
    assert gh.one("1.1")["title"] == "1.1 Tokenizer and parser"
    assert len(gh.items) == 7


def test_replan_unmatched_item_is_superseded_not_deleted(project: Path) -> None:
    gh = FakeGitHub()
    assert _run(gh) == 0
    graph = gh.one("1.2")["id"]
    _write_plan(
        project,
        {
            "01": (
                "Foundations",
                [
                    ("1.1", "Parser", [("1.1.1", "done", []), ("1.1.2", "in_progress", [])]),
                    ("1.2", "Graph engine", [("1.2.1", "pending", [])]),
                ],
            ),
            "02": ("Delivery", []),
        },
    )
    assert _run(gh) == 0
    assert gh.items[graph]["values"]["Status"] == "Superseded"
    assert gh.one("1.2")["id"] != graph
    old = next(e for e in _map(project) if e["item"] == graph)
    assert old["superseded"] is True
    gh.calls.clear()
    assert _run(gh) == 0
    assert gh.writes == []  # superseded stays superseded, nothing rewritten


def test_item_deleted_in_the_project_is_recreated(project: Path) -> None:
    gh = FakeGitHub()
    assert _run(gh) == 0
    graph = gh.one("1.2")["id"]
    del gh.items[graph]
    assert _run(gh) == 0
    assert gh.one("1.2")["id"] != graph
    assert graph not in {e["item"] for e in _map(project)}


def test_map_entries_of_another_project_are_left_alone(project: Path) -> None:
    folder = project / MAP_DIR
    folder.mkdir(parents=True)
    other = {
        "schema": 1,
        "project": "acme/8",
        "item": "PVTI_other",
        "level": "Task",
        "plan_id": "1.1",
        "title": "Parser",
        "branch": "feat/1.1-parser",
        "pr": None,
        "superseded": False,
    }
    (folder / "PVTI_other.json").write_text(json.dumps(other))
    gh = FakeGitHub()
    assert _run(gh) == 0
    assert json.loads((folder / "PVTI_other.json").read_text()) == other
    assert len(gh.items) == 7


def test_corrupt_map_entry_fails_closed(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    folder = project / MAP_DIR
    folder.mkdir(parents=True)
    (folder / "PVTI_bad.json").write_text("{not json")
    gh = FakeGitHub()
    assert _run(gh) == 1
    assert gh.writes == []
    assert "PVTI_bad.json" in capsys.readouterr().err


# ── failures ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("how", ["error", "timeout"])
def test_gh_failure_midway_keeps_the_map_and_the_next_run_resumes(
    project: Path, how: str, capsys: pytest.CaptureFixture[str]
) -> None:
    # 9 field-creates, then item-creates/edits: fail inside the item phase
    gh = FakeGitHub(fail_at_write=13) if how == "error" else FakeGitHub(timeout_at_write=13)
    assert _run(gh) == 1
    err = capsys.readouterr().err
    assert "item-" in err and "HTTP 502" in err if how == "error" else "timed out" in err
    for path in (project / MAP_DIR).glob("*"):
        if path.name == ".gitignore":  # the map ignores itself in git
            continue
        assert path.suffix == ".json"
        json.loads(path.read_text())
    mapped = {e["item"] for e in _map(project)}
    assert mapped == set(gh.items)  # every created item is in the map
    gh.fail_at_write = gh.timeout_at_write = None
    assert _run(gh) == 0
    assert len(gh.items) == 7  # no duplicates
    assert gh.one("1.1")["values"]["Status"] == "In progress"
    gh.calls.clear()
    assert _run(gh) == 0
    assert gh.writes == []


def test_gh_missing_is_a_failure(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    def runner(argv: Sequence[str], timeout: float) -> project_sync.Result:
        raise FileNotFoundError(argv[0])

    assert project_sync.main([], runner=runner) == 1
    assert "gh" in capsys.readouterr().err


def test_unreadable_project_fails(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    def runner(argv: Sequence[str], timeout: float) -> project_sync.Result:
        if argv[1:3] == ["pr", "list"]:
            return project_sync.Result(0, "[]", "")
        return project_sync.Result(0, json.dumps({"data": {"repositoryOwner": None}}), "")

    assert project_sync.main([], runner=runner) == 1
    assert "acme/7" in capsys.readouterr().err


def test_pr_list_failure_leaves_the_pr_field_alone(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    gh = FakeGitHub(prs=[{"number": 12, "headRefName": "feat/1.1-parser", "state": "OPEN"}])
    assert _run(gh) == 0
    assert gh.one("1.1")["values"]["PR"] == "#12"
    real = gh.__call__

    def flaky(argv: Sequence[str], timeout: float) -> project_sync.Result:
        if list(argv[1:3]) == ["pr", "list"]:
            return project_sync.Result(1, "", "no git remotes")
        return real(argv, timeout)

    gh.calls.clear()
    assert project_sync.main([], runner=flaky) == 0
    assert gh.one("1.1")["values"]["PR"] == "#12"
    assert gh.writes == []
    assert "PR" in capsys.readouterr().err


# ── a project already under way: rebuilt from progress/ and git ─────────────


def _git(root: Path, *args: str, date: str = "2026-11-02T10:00:00") -> None:
    env = {**os.environ, "GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date}
    env.update(
        GIT_AUTHOR_NAME="t",
        GIT_AUTHOR_EMAIL="t@e",
        GIT_COMMITTER_NAME="t",
        GIT_COMMITTER_EMAIL="t@e",
    )
    subprocess.run(["git", *args], cwd=root, env=env, check=True, capture_output=True, text=True)


def test_started_project_rebuilt_from_git(project: Path) -> None:
    root = project
    _git(root, "init", "-q", "-b", "main")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "chore: plan", date="2026-11-01T09:00:00")
    # task 1.1 on its branch: two closes, then a PR merge into main
    _git(root, "checkout", "-q", "-b", "feat/1.1-parser")
    (root / "a.txt").write_text("a")
    _git(root, "add", "a.txt")
    _git(root, "commit", "-q", "-m", "feat: lexer [1.1.1]", date="2026-11-03T10:00:00")
    spec = root / "docs/plan/phase-01-p01/1.1.2-s.md"
    spec.write_text(spec.read_text().replace("status: in_progress", "status: done"))
    _write_plan_sync(root)
    (root / "progress/task_close_1.1.md").write_text("# R\n\n**Verdict:** TASK_CLOSE_APPROVED\n")
    (root / "progress/phase_review_01.md").write_text("# R\n\n**Verdict:** PHASE_APPROVED\n")
    (root / "progress/plan_phase_01.sha256").write_text("x  docs/plan/phase-01-p01.md\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "feat: parser [1.1.2]", date="2026-11-05T10:00:00")
    _git(root, "checkout", "-q", "main")
    _git(
        root,
        "merge",
        "-q",
        "--no-ff",
        "feat/1.1-parser",
        "-m",
        "Merge pull request #12 from acme/feat/1.1-parser",
        date="2026-11-06T10:00:00",
    )
    # task 1.2 started on its branch, not merged
    _git(root, "checkout", "-q", "-b", "feat/1.2-graph")
    (root / "b.txt").write_text("b")
    _git(root, "add", "b.txt")
    _git(root, "commit", "-q", "-m", "wip: graph", date="2026-11-07T10:00:00")
    spec = root / "docs/plan/phase-01-p01/1.2.1-s.md"
    spec.write_text(spec.read_text().replace("status: pending", "status: in_progress"))
    _write_plan_sync(root)
    gh = FakeGitHub(prs=[{"number": 13, "headRefName": "feat/1.2-graph", "state": "OPEN"}])
    assert _run(gh) == 0
    t11 = gh.one("1.1")["values"]
    assert t11["Status"] == "Closed"
    assert t11["PR"] == "#12"
    assert t11["Started"] == "2026-11-03"
    assert t11["Finished"] == "2026-11-06"
    t12 = gh.one("1.2")["values"]
    assert t12["Status"] == "In progress"
    assert t12["PR"] == "#13"
    assert t12["Started"] == "2026-11-07"
    assert "Finished" not in t12
    p1 = gh.one("01")["values"]
    assert p1["Started"] == "2026-11-03" and "Finished" not in p1


# ── make project-sync ────────────────────────────────────────────────────────

FAKE_GH = """#!{python}
import json, sys
sys.path.insert(0, {tests!r})
sys.path.insert(0, {lib!r})
from pathlib import Path
from test_project_sync import FakeGitHub
state = Path({state!r})
gh = FakeGitHub()
if state.exists():
    data = json.loads(state.read_text())
    gh.fields, gh.items, gh.seq = data["fields"], data["items"], data["seq"]
res = gh(sys.argv, 30.0)
log = json.loads(state.read_text())["log"] if state.exists() else []
log.append(sys.argv[1:4])
state.write_text(json.dumps({{"fields": gh.fields, "items": gh.items, "seq": gh.seq, "log": log}}))
sys.stdout.write(res.stdout)
sys.stderr.write(res.stderr)
sys.exit(res.returncode)
"""


def _make_project(tmp_path: Path) -> Path:
    root = tmp_path / "mk"
    root.mkdir()
    _write_plan(root, BASIC)
    (root / "harness").symlink_to(TOOLKIT / "lib")
    (root / "Makefile").write_text(
        "verify:\n\t@true\nenv-check:\n\t@true\ninclude harness/harness.mk\n"
    )
    return root


def _make(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["make", "--no-print-directory", *args],
        cwd=root,
        text=True,
        capture_output=True,
        check=False,
    )


def test_make_target_noop_without_project(tmp_path: Path) -> None:
    root = _make_project(tmp_path)
    res = _make(root, "project-sync")
    assert res.returncode == 0, res.stdout + res.stderr
    assert "no [project] in harness.toml" in res.stdout + res.stderr


def test_make_target_with_flags_and_fake_gh(tmp_path: Path) -> None:
    root = _make_project(tmp_path)
    state = tmp_path / "gh_state.json"
    gh = tmp_path / "gh"
    gh.write_text(
        FAKE_GH.format(
            python=sys.executable,
            tests=str(TOOLKIT / "tests"),
            lib=str(TOOLKIT / "lib"),
            state=str(state),
        )
    )
    gh.chmod(0o755)
    (root / "harness.toml").write_text(PROJECT_TOML + f"[pr]\ngh = {json.dumps(str(gh))}\n")
    res = _make(root, "project-sync", "PROJECT_SYNC_FLAGS=--dry-run")
    assert res.returncode == 0, res.stdout + res.stderr
    assert "dry run" in res.stdout
    assert not (root / MAP_DIR).exists()
    res = _make(root, "project-sync")
    assert res.returncode == 0, res.stdout + res.stderr
    assert len(json.loads(state.read_text())["items"]) == 7
    log_before = len(json.loads(state.read_text())["log"])
    res = _make(root, "project-sync")
    assert res.returncode == 0, res.stdout + res.stderr
    new = json.loads(state.read_text())["log"][log_before:]
    assert all(c[:2] in (["api", "graphql"], ["pr", "list"]) for c in new), new


def test_runner_type_is_callable() -> None:
    runner: Callable[[Sequence[str], float], project_sync.Result] = project_sync.subprocess_runner
    assert callable(runner)


# ── review fixes (Codex round 1) ─────────────────────────────────────────────


def test_lost_create_answer_is_adopted_not_duplicated(project: Path) -> None:
    gh = FakeGitHub(lose_create_answer=True)
    assert _run(gh) == 1
    assert len(gh.items) == 1 and _map(project) == []  # created on GitHub, not in the map
    assert _run(gh) == 0
    assert len(gh.items) == 7
    assert {e["item"] for e in _map(project)} == set(gh.items)


def test_map_missing_on_another_machine_adopts_existing_items(project: Path) -> None:
    gh = FakeGitHub()
    assert _run(gh) == 0
    for path in (project / MAP_DIR).glob("*.json"):
        path.unlink()
    gh.calls.clear()
    assert _run(gh) == 0
    assert len(gh.items) == 7
    assert gh.writes == []  # the map is rebuilt from the bodies' markers, nothing rewritten
    assert len(_map(project)) == 7


def test_two_unmapped_items_for_one_unit_warn_and_are_left_alone(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    gh = FakeGitHub()
    assert _run(gh) == 0
    first = gh.one("1.2")
    gh.items["PVTI_999"] = {**first, "id": "PVTI_999", "content_id": "DI_999", "values": {}}
    for path in (project / MAP_DIR).glob("*.json"):
        path.unlink()
    gh.calls.clear()
    capsys.readouterr()
    assert _run(gh) == 0  # a WARN, never a FAIL: the human deletes the extra card
    assert gh.writes == []
    err = capsys.readouterr().err
    assert "[WARN]" in err and "PVTI_999" in err


def test_graphql_errors_fail_and_keep_the_map(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    gh = FakeGitHub()
    assert _run(gh) == 0
    before = _map(project)
    gh.graphql_errors = True
    gh.calls.clear()
    assert _run(gh) == 1
    assert gh.writes == [] and _map(project) == before
    assert "Something went wrong" in capsys.readouterr().err


@pytest.mark.parametrize(
    "items",
    [
        None,
        {"nodes": []},  # no pageInfo
        {"pageInfo": {"hasNextPage": True, "endCursor": ""}, "nodes": []},
    ],
)
def test_incomplete_project_read_fails(project: Path, items: object) -> None:
    def runner(argv: Sequence[str], timeout: float) -> project_sync.Result:
        project_node = {
            "id": "PVT_7",
            "fields": {"pageInfo": {"hasNextPage": False}, "nodes": []},
            "items": items,
        }
        answer = {"data": {"repositoryOwner": {"projectV2": project_node}}}
        return project_sync.Result(0, json.dumps(answer), "")

    assert project_sync.main([], runner=runner) == 1


def test_fork_pr_with_the_same_branch_is_ignored(project: Path) -> None:
    gh = FakeGitHub(
        prs=[
            {"number": 12, "headRefName": "feat/1.1-parser", "state": "OPEN"},
            {
                "number": 50,
                "headRefName": "feat/1.1-parser",
                "state": "MERGED",
                "isCrossRepository": True,
            },
        ]
    )
    assert _run(gh) == 0
    assert gh.one("1.1")["values"]["PR"] == "#12"


def test_pr_list_failure_never_guesses_a_status(project: Path) -> None:
    for sid in ("1.1.2",):
        spec = project / f"docs/plan/phase-01-p01/{sid}-s.md"
        spec.write_text(spec.read_text().replace("status: in_progress", "status: done"))
    _write_plan_sync(project)
    (project / "progress/task_close_1.1.md").write_text("# R\n\n**Verdict:** TASK_CLOSE_APPROVED\n")
    gh = FakeGitHub(prs=[{"number": 12, "headRefName": "feat/1.1-parser", "state": "OPEN"}])
    assert _run(gh) == 0
    assert gh.one("1.1")["values"]["Status"] == "In review"  # its PR is open
    real = gh.__call__

    def flaky(argv: Sequence[str], timeout: float) -> project_sync.Result:
        if list(argv[1:3]) == ["pr", "list"]:
            return project_sync.Result(1, "", "HTTP 503")
        return real(argv, timeout)

    gh.calls.clear()
    assert project_sync.main([], runner=flaky) == 0
    assert gh.one("1.1")["values"]["Status"] == "In review"  # not turned Closed blind
    assert gh.writes == []


def test_symlinked_map_dir_is_refused(project: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (project / MAP_DIR).symlink_to(outside)
    gh = FakeGitHub()
    assert _run(gh) == 1
    assert gh.writes == [] and list(outside.iterdir()) == []


def test_checklist_titles_are_literal_markdown(project: Path) -> None:
    spec = project / "docs/plan/phase-01-p01/1.2.1-s.md"
    spec.write_text(spec.read_text().replace("# 1.2.1 Sub 1.2.1", "# 1.2.1 [x](http://e) ![i](j)"))
    _write_plan_sync(project)
    gh = FakeGitHub()
    assert _run(gh) == 0
    body = gh.one("1.2")["body"]
    assert "\\[x\\]\\(http://e\\)" in body and "\\!\\[i\\]" in body


def test_owner_case_change_keeps_the_items(project: Path) -> None:
    gh = FakeGitHub()
    assert _run(gh) == 0
    for entry_path in (project / MAP_DIR).glob("*.json"):
        data = json.loads(entry_path.read_text())
        data["project"] = "ACME/7"
        entry_path.write_text(json.dumps(data))
    gh.calls.clear()
    assert _run(gh) == 0
    assert gh.writes == [] and len(gh.items) == 7


def test_merge_commit_on_another_branch_does_not_close_the_task(project: Path) -> None:
    root = project
    _git(root, "init", "-q", "-b", "main")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "chore: plan")
    spec = root / "docs/plan/phase-01-p01/1.1.2-s.md"
    spec.write_text(spec.read_text().replace("status: in_progress", "status: done"))
    _write_plan_sync(root)
    (root / "progress/task_close_1.1.md").write_text("# R\n\n**Verdict:** TASK_CLOSE_APPROVED\n")
    _git(root, "checkout", "-q", "-b", "feat/1.1-parser")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "feat: parser [1.1.2]", date="2026-11-05T10:00:00")
    _git(root, "checkout", "-q", "-b", "other", "main")
    (root / "c.txt").write_text("c")
    _git(root, "add", "c.txt")
    _git(
        root, "commit", "-q", "--allow-empty", "-m", "Merge pull request #9 from x/feat/1.1-parser"
    )
    _git(root, "checkout", "-q", "feat/1.1-parser")
    gh = FakeGitHub()
    assert _run(gh) == 0
    assert gh.one("1.1")["values"]["Status"] == "Done"  # closed, not merged into main
    assert "PR" not in gh.one("1.1")["values"]


# ── review fixes (Codex round 2) ─────────────────────────────────────────────


def test_merged_pr_into_another_branch_is_no_merge(project: Path) -> None:
    _git(project, "init", "-q", "-b", "main")
    _git(project, "add", "-A")
    _git(project, "commit", "-q", "-m", "chore: plan")
    spec = project / "docs/plan/phase-01-p01/1.1.2-s.md"
    spec.write_text(spec.read_text().replace("status: in_progress", "status: done"))
    _write_plan_sync(project)
    (project / "progress/task_close_1.1.md").write_text("# R\n\n**Verdict:** TASK_CLOSE_APPROVED\n")
    _git(project, "checkout", "-q", "-b", "feat/1.1-parser")
    _git(project, "add", "-A")
    _git(project, "commit", "-q", "-m", "feat: parser [1.1.2]")
    pr = {"number": 12, "headRefName": "feat/1.1-parser", "state": "MERGED"}
    gh = FakeGitHub(prs=[{**pr, "baseRefName": "staging"}])
    assert _run(gh) == 0
    assert gh.one("1.1")["values"]["Status"] == "Done"
    gh.prs = [{**pr, "baseRefName": "main"}]
    assert _run(gh) == 0
    assert gh.one("1.1")["values"]["Status"] == "Closed"


def test_superseded_draft_is_never_adopted(project: Path) -> None:
    gh = FakeGitHub()
    assert _run(gh) == 0
    old = gh.one("1.2")
    _write_plan(
        project,
        {
            "01": (
                "Foundations",
                [
                    ("1.1", "Parser", [("1.1.1", "done", []), ("1.1.2", "in_progress", [])]),
                    ("1.2", "Graph engine", [("1.2.1", "pending", [])]),
                ],
            ),
            "02": ("Delivery", []),
        },
    )
    assert _run(gh) == 0
    assert gh.items[old["id"]]["values"]["Status"] == "Superseded"
    new = gh.one("1.2")["id"]
    for path in (project / MAP_DIR).glob("*.json"):
        path.unlink()
    assert _run(gh) == 0  # both drafts carry the 1.2 marker: only the live one is adopted
    assert gh.one("1.2")["id"] == new
    assert old["id"] not in {e["item"] for e in _map(project)}


@pytest.mark.parametrize("where", ["progress/project_items", "progress"])
def test_map_path_that_is_a_file_fails_before_github(
    project: Path, where: str, capsys: pytest.CaptureFixture[str]
) -> None:
    target = project / where
    if target.is_dir():
        for child in sorted(target.rglob("*"), reverse=True):
            child.unlink() if child.is_file() else child.rmdir()
        target.rmdir()
    target.write_text("x")
    gh = FakeGitHub()
    assert _run(gh) == 1
    assert gh.calls == []
    assert "[FAIL]" in capsys.readouterr().err


def test_page_without_page_info_fails(project: Path) -> None:
    def runner(argv: Sequence[str], timeout: float) -> project_sync.Result:
        node = {
            "id": "PVT_7",
            "fields": {"pageInfo": {"hasNextPage": False}, "nodes": []},
            "items": {"nodes": []},
        }
        answer = {"data": {"repositoryOwner": {"projectV2": node}}}
        return project_sync.Result(0, json.dumps(answer), "")

    assert project_sync.main([], runner=runner) == 1


def test_stderr_is_redacted_before_it_is_cut() -> None:
    token = "ghp_" + "A" * 36
    text = "x" * 290 + " " + token
    assert "ghp_" not in project_sync._clean(text)


# ── review fixes (Codex round 3) ─────────────────────────────────────────────


def test_merged_into_another_branch_with_the_branch_deleted_is_done(project: Path) -> None:
    spec = project / "docs/plan/phase-01-p01/1.1.2-s.md"
    spec.write_text(spec.read_text().replace("status: in_progress", "status: done"))
    _write_plan_sync(project)
    (project / "progress/task_close_1.1.md").write_text("# R\n\n**Verdict:** TASK_CLOSE_APPROVED\n")
    _git(project, "init", "-q", "-b", "main")
    _git(project, "add", "-A")
    _git(project, "commit", "-q", "-m", "chore: plan")  # no task branch left
    pr = {"number": 12, "headRefName": "feat/1.1-parser", "state": "MERGED"}
    gh = FakeGitHub(prs=[{**pr, "baseRefName": "staging"}])
    assert _run(gh) == 0
    assert gh.one("1.1")["values"]["Status"] == "Done"


def test_unreadable_map_dir_fails_before_github(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = project / MAP_DIR
    folder.mkdir(parents=True)
    folder.chmod(0o000)
    try:
        if os.access(folder, os.R_OK):
            pytest.skip("running as a user that reads any directory")
        gh = FakeGitHub()
        assert _run(gh) == 1
        assert gh.calls == []
        assert "[FAIL]" in capsys.readouterr().err
    finally:
        folder.chmod(0o755)


def test_unknown_base_accepts_only_default_branch_targets(project: Path) -> None:
    spec = project / "docs/plan/phase-01-p01/1.1.2-s.md"
    spec.write_text(spec.read_text().replace("status: in_progress", "status: done"))
    _write_plan_sync(project)
    (project / "progress/task_close_1.1.md").write_text("# R\n\n**Verdict:** TASK_CLOSE_APPROVED\n")
    pr = {"number": 12, "headRefName": "feat/1.1-parser", "state": "MERGED"}
    gh = FakeGitHub(prs=[{**pr, "baseRefName": "staging"}])  # no git at all: base unknown
    assert _run(gh) == 0
    assert gh.one("1.1")["values"]["Status"] == "Done"
    gh.prs = [{**pr, "baseRefName": "main"}]
    assert _run(gh) == 0
    assert gh.one("1.1")["values"]["Status"] == "Closed"
