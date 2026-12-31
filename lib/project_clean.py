#!/usr/bin/env python3
"""`make project-clean`: delete the Superseded cards that `make project-sync` keeps.

project-sync deletes a dropped task or subtask by itself only with a fingerprint of what
it last wrote on the card (project_sync.Drops). The cards an earlier release left
Superseded have none. This command, run by hand (no gate ever does), lists every
Superseded card: the ones it would delete, and the ones it keeps, each with why. A card
is on the first list only when all of this holds:

  its card    in this clone's map with the same branch, Superseded, a draft, nobody
              assigned, not archived, no Gate, Rounds, PR, Started nor Finished, no subtask
              done, no field the mirror does not write
  its text    as this clone's fingerprint of it says or, only when there is none, exactly
              the title and text the mirror wrote (before cards told their story) for a plan
              that git has
  the plan    approved, and neither it, nor the base's (origin's tip), nor its branch's
              has a unit of that level and title any more
  git         no plan in the history of any branch has it started (a task: any of its
              subtasks), no commit and no gate round is its own; a task: no branch, no PR
  a task      none of its subtasks' cards stays

A git or GitHub failure is never a proof: the card stays. One without a fingerprint is
marked: whoever reviews the list stands in for that proof (user decision, 2026-12-29).
Phases always stay.

Nothing is deleted without the code the list prints, a digest of every Superseded card as
it was then, of what was said about it, of the plan and of the base's commit: with any
change since, the code no longer fits and nothing is deleted. Each card is read again right before.

  project_clean.py [--timeout SECONDS] [-v]     list, write nothing
  project_clean.py --delete=CODE                delete exactly what that list said

Exit: 0 listed, deleted, or no [project]; 1 a failure (config, plan index, gh, another
run or gate in progress, a code that no longer fits, a card that changed); 2 usage.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

if __name__ == "__main__":  # first: see lib/__pycache__
    sys.pycache_prefix = None

import _config
import plan_status
import project_sync as mirror
from _project_card import one_line
from _status import say

RE_CODE = re.compile(r"[0-9a-f]{12}")
NO_PROOF = "no fingerprint"
FIELDS = ("title", "status", "level", "phase", "plan id", "area", "release")  # any value
SHOWN_MAX = 100
JOINT = "\u2060"  # what _project_card.literal puts in a host name
# What keeps a card, whichever it is: the proofs of this whole checkout.
NO_GIT = "outside a git repository nothing proves that nobody worked on it"
NO_HISTORY = "git cannot read the whole history (a shallow clone, or a failure)"
NO_BASE = "the base's plan cannot be read"
BEHIND = "this clone's base is not origin's latest, or origin does not answer (git fetch, merge)"


@dataclass(frozen=True)
class Verdict:
    item: mirror.Item
    card: mirror.Card
    why: tuple[str, ...]  # why it stays; empty: it would go
    proven: bool  # this clone's fingerprint says nobody touched its text

    @property
    def goes(self) -> bool:
        return not self.why


# ── why a card stays ─────────────────────────────────────────────────────────


@dataclass
class Judge:
    """Says of each Superseded card why it stays (nothing: it would go)."""

    root: Path
    git: mirror.GitFacts
    scope: mirror.Scope
    data: dict[str, Any]
    entries: dict[str, mirror.Entry]  # this clone's map, by item
    items: dict[str, mirror.Item]
    areas: Sequence[_config.Area] = ()
    releases: Mapping[str, str] = field(default_factory=dict)  # {phase: its release}
    everywhere: list[str] = field(default_factory=list)  # what keeps every card

    def __post_init__(self) -> None:
        self.plan = mirror.plan_units(json.dumps(self.data))
        self.drops = mirror.Drops(self.root, self.git, self.data, self.scope)
        self.history: mirror.History | None = None
        if self.scope.solo:
            self.everywhere = [NO_GIT]
            return
        self.history = self.drops.traces.history
        if self.history is None or not self.git.whole() or not self.git.refs_known:
            self.everywhere.append(NO_HISTORY)
        if self.scope.base_plan is None:
            self.everywhere.append(NO_BASE)
        elif not self.scope.current():
            self.everywhere.append(BEHIND)

    def verdicts(self) -> list[Verdict]:
        """Every Superseded card, in the Project's order; the subtasks are judged first."""
        cards = [c for i in self.items.values() if (c := mirror.card_of(i)) is not None]
        found: dict[str, Verdict] = {}
        for card in sorted(cards, key=lambda c: c.level != mirror.SUBTASK):
            if card.superseded:
                going = [i for i, v in found.items() if v.goes]
                found[card.item] = self._verdict(card, going)
        return [found[i] for i in self.items if i in found]

    def _verdict(self, card: mirror.Card, going: Iterable[str]) -> Verdict:
        item = self.items[card.item]
        if card.level not in mirror.DELETABLE:
            return Verdict(item, card, ("phases are never deleted",), False)
        proven = self._proven(item)
        why = [*self.everywhere, *_touched(item, card), *self._known(card)]
        why += self._text(item, card, proven)
        if not self.everywhere:
            why += [*self._planned(card), *self._worked(card)]
        if card.level == mirror.TASK:
            left = mirror.cards_under(card, self.items.values(), self.entries, going)
            why += [f"{len(left)} of its subtasks' cards stay ({', '.join(left)})"] if left else []
        return Verdict(item, card, tuple(why), proven)

    def _proven(self, item: mirror.Item) -> bool:
        entry = self.entries.get(item.id)
        now = mirror.fingerprint(item.title, item.body, item.values)
        return entry is not None and entry.digest == now

    def _known(self, card: mirror.Card) -> list[str]:
        """This clone's map has the card, and as its text says (its branch decides which
        PR and which refs are asked about)."""
        entry = self.entries.get(card.item)
        if entry is None:
            return ["it is not in this clone's map: run it from the clone that mirrored it"]
        if entry.digest == mirror.STARTED:
            return ["this clone's sync saw it started"]
        if entry.digest and not entry.planned:  # its Status is not in the fingerprint
            return ["this clone does not know that it was only planned when it was superseded"]
        same = (entry.level, entry.plan_id, entry.branch) == (card.level, card.plan_id, card.branch)
        return [] if same else ["its text names another unit or branch than this clone's map"]

    def _text(self, item: mirror.Item, card: mirror.Card, proven: bool) -> list[str]:
        if proven or self.history is None:
            return []
        entry = self.entries.get(item.id)
        if entry is not None and entry.digest == mirror.STARTED:
            return []  # _known keeps it
        if entry is not None and entry.digest:
            return ["it changed since this clone's sync wrote it (its fingerprint differs)"]
        mine = [u for u in self.history.units if (u.level, u.plan_id) == (card.level, card.plan_id)]
        above = self._above(card)
        if card.level == mirror.SUBTASK and above.level != mirror.TASK:
            return ["the task card its text names is not in the Project"]
        mine = [u for u in mine if u.title == card.title and u.task in ("", above.title)]
        if any(_as_written(item, card, u) for u in mine):
            return self._values(item, [u for u in mine if _as_written(item, card, u)])
        return ["its text is not one the mirror wrote for a plan git has (edited by hand?)"]

    def _values(self, item: mirror.Item, units: Iterable[mirror.PastUnit]) -> list[str]:
        """With no fingerprint, its Subtasks, Area and Release must be what the plan gives it
        (an empty Area or Release says nothing: the project may not have had them then)."""
        area, release = item.values.get("area"), item.values.get("release")
        areas = {plan_status.task_area(u.files, self.areas) or _config.GENERAL for u in units}
        released = {self.releases.get(_phase_id(u.plan_id)) for u in units}
        why = []
        counts = {f"0/{len(u.subs)}" if u.subs else None for u in units}
        if (item.values.get("subtasks") or None) not in counts:
            why.append("its Subtasks is not the count of its text")
        if area not in (None, "") and not (self.areas and area in areas):
            why.append("its Area is not the one the plan gives it (changed by hand?)")
        if release not in (None, "") and release not in released:
            why.append("its Release is not the one the plan gives it (changed by hand?)")
        return why

    def _planned(self, card: mirror.Card) -> list[str]:
        """The plans that still have it, by its title (its number may be another's now)."""
        title, level = card.title, card.level
        if not title:
            return ["the Project does not show its title"]
        why = []
        if not self.drops.approved(self._task(card), self._above(card)):
            why.append("the plan here is not approved and sealed as it is now")
        if self.plan is None or mirror.has_unit(self.plan, title, level=level):
            why.append("the plan here still has a unit with its title")
        if mirror.has_unit(self.scope.base_plan or (), title, level=level):
            why.append("the base's plan still has a unit with its title")
        if not card.branch:
            why.append("its card does not say its branch")
        elif not self._branch_dropped(card):
            why.append(f"its branch {card.branch} still has it, or git cannot tell")
        return why

    def _branch_dropped(self, card: mirror.Card) -> bool:
        ref = self.git.ref(card.branch)
        units = self.git.plan_at(ref) if ref is not None else set()
        if units is None or mirror.has_unit(units, card.title, level=card.level):
            return False
        return self.git.published_without(card.branch, card.title, card.level)

    def _above(self, card: mirror.Card) -> mirror.Card:
        """A subtask's task card, when it is there (else, and for a task, itself)."""
        item = self.items.get(card.parent)
        return (mirror.card_of(item) if item else None) or card

    def _task(self, card: mirror.Card) -> str | None:
        """The plan's task a subtask card was under, by its title."""
        above = self._above(card)
        named = [i for lv, i, t in self.plan or () if lv == mirror.TASK and t == above.title]
        return named[0] if card.level == mirror.SUBTASK and len(named) == 1 else None

    def _worked(self, card: mirror.Card) -> list[str]:
        """The traces of work in git, in progress/ and, a task's, on its branch."""
        why = self.drops.traces.of(card, self._above(card))
        if card.level == mirror.TASK and card.branch and self.scope.worked(card.branch):
            why.append(f"its branch {card.branch} exists or had a PR (or GitHub did not say)")
        return why


def _phase_id(plan_id: str) -> str:
    """The phase of a plan id ("" when it has none)."""
    first = plan_id.partition(".")[0]
    return f"{int(first):02d}" if first.isascii() and first.isdigit() else ""


def _touched(item: mirror.Item, card: mirror.Card) -> list[str]:
    """What the card itself shows of somebody's work or hand."""
    filled = {k: v for k, v in item.values.items() if v not in (None, "")}
    why = [f"it has a value in {name}" for name in _shown_work(filled, card)]
    known = {*FIELDS, *mirror.WORK_FIELDS, "subtasks", mirror.CHANGELOG.casefold()}
    why += [
        f"it has a value in {one_line(k, 60)}, not the mirror's"
        for k in sorted(filled.keys() - known)
    ]
    wanted = {"level": card.level, "phase": _phase_id(card.plan_id), "plan id": card.plan_id}
    why += [
        f"its {k.title() if k != 'plan id' else 'Plan ID'} is not the one its text says"
        for k, v in wanted.items()
        if filled.get(k) != v
    ]
    marks = (
        (item.others > 0, "it has a value in a field the mirror does not write"),
        (item.content_id is None, "it is no longer a draft"),
        (item.archived, "somebody archived it"),
        (item.assignees != 0, "it is assigned to somebody (or GitHub does not say)"),
        (card.conflict, "its text names several units"),
        (not card.names, "its text lost the mirror's marker"),
    )
    return [*why, *(said for holds, said in marks if holds)]


def _shown_work(filled: Mapping[str, mirror.Value], card: mirror.Card) -> list[str]:
    """The mirror's own fields that say its work began."""
    names = {"pr": "PR"}
    out = [names.get(k, k.title()) for k in mirror.WORK_FIELDS if k in filled]
    changelog = filled.get(mirror.CHANGELOG.casefold())
    if card.level == mirror.SUBTASK:
        out += ["Subtasks"] if "subtasks" in filled else []
        out += [mirror.CHANGELOG] if changelog is not None else []
    else:
        out += ["Subtasks"] if "subtasks" in filled and card.done != 0 else []
        out += [mirror.CHANGELOG] if changelog not in (None, mirror.NO) else []
    return out


def _as_written(item: mirror.Item, card: mirror.Card, unit: mirror.PastUnit) -> bool:
    """The title and the whole text an earlier release wrote for that unit, not started
    (its marker says what the card's does: _known and _text check it)."""
    if item.title != mirror.item_title(unit.level, unit.plan_id, unit.title):
        return False
    over = unit.plan_id.rpartition(".")[0]
    owner = f"task {over}" if unit.level == mirror.SUBTASK else f"phase {_phase_id(over)}"
    head = f"{unit.level} {unit.plan_id} of {owner}."
    marker = mirror.marker(unit.level, unit.plan_id, card.branch, card.parent)
    rows = [*unit.rows, ""] if unit.rows else []
    body = "\n".join([head, "", *rows, f"_{mirror.NOTICE}_", marker])
    # a later release added invisible joints to the plan's text
    return mirror.same_text(item.body.replace(JOINT, ""), body.replace(JOINT, ""))


# ── the list and the order ───────────────────────────────────────────────────


def code_of(against: Sequence[object], verdicts: Sequence[Verdict]) -> str:
    """A digest of the whole list: every card as it is, what is said about it, and what it
    was judged against (the Project, the plan here, the base's commit)."""
    rows = [[asdict(v.item), v.why, v.proven] for v in verdicts]
    text = json.dumps([*against, rows], sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def show(key: str, code: str, verdicts: Sequence[Verdict]) -> None:
    if not verdicts:
        print(f"project-clean: no Superseded card in Project {key}")
        return
    going, staying = [v for v in verdicts if v.goes], [v for v in verdicts if not v.goes]
    print(f"project-clean: Superseded cards of Project {key} (nothing deleted)")
    print(f"\nWould be deleted ({len(going)}):")
    for verdict in going:
        note = "" if verdict.proven else f" · {NO_PROOF}"
        print(f"  [DELETE] {_label(verdict)}{note}")
    print(f"\nKept ({len(staying)}):")
    for verdict in staying:
        print(f"  [KEEP]   {_label(verdict)}")
        for why in verdict.why:
            print(f"      - {why}")
    if any(not v.proven for v in going):
        print(
            f"\n{NO_PROOF}: this clone has no record of what the sync last wrote on that card. "
            "Nothing shows\nthat anybody worked on it or edited it: open it and look before you "
            "order the deletion."
        )
    if going:
        print(f"\nTo delete exactly those {len(going)} (it cannot be undone):")
        print(f'  make project-clean PROJECT_CLEAN_FLAGS="--delete={code}"')


def _label(verdict: Verdict) -> str:
    card = verdict.card
    title = one_line(verdict.item.title, SHOWN_MAX)
    return f"{card.plan_id}  {card.level} · {title} · {card.item}"


def delete(root: Path, gh: mirror.GitHub, going: Sequence[Verdict], mine: Iterable[str]) -> None:
    """Subtasks first. Any doubt stops it: what is left stays."""
    known = set(mine)
    order = sorted(going, key=lambda v: v.card.level != mirror.SUBTASK)
    for done, verdict in enumerate(order):
        _delete_one(gh, verdict, f"{done} of {len(order)} deleted, the rest stays")
        print(f"deleted {_label(verdict)}")
        if verdict.item.id in known:
            (mirror.map_dir(root) / f"{verdict.item.id}.json").unlink(missing_ok=True)
    print(f"project-clean: {len(order)} card(s) deleted from Project {gh.key}")


def _delete_one(gh: mirror.GitHub, verdict: Verdict, so_far: str) -> None:
    label = one_line(verdict.item.title, SHOWN_MAX)
    try:
        gone = gh.delete_item(verdict.item)
    except mirror.SyncError as exc:
        raise mirror.SyncError(f"{label}: {exc}; {so_far}") from exc
    if not gone:
        raise mirror.SyncError(f"{label} changed just now; {so_far}: run make project-clean again")


# ── entry point ──────────────────────────────────────────────────────────────


def clean(
    root: Path,
    pcfg: _config.ProjectConfig,
    runner: mirror.Runner,
    timeout: float,
    code: str | None,
) -> int:
    cfg = _config.load(root)
    data = mirror.read_plan(root)
    if code is not None:
        mirror.no_gate_running(root, None)
        mirror.no_pending_repair(root)
    gh = mirror.GitHub(pcfg, runner, timeout)
    entries = {e.item: e for e in mirror.load_map(root) if gh.owns(e)}
    items = gh.read().items
    old = [c.branch for i in items.values() if (c := mirror.card_of(i)) is not None]
    pulls = mirror.list_pulls(gh, [*mirror.plan_branches(data, cfg), *old])
    facts = mirror.GitFacts()
    facts.tips = {}  # many cards share a branch: origin is asked once for each
    scope = mirror.scope_of(facts, pulls, mirror.is_solo(root, facts))
    plan = mirror.release_plan(root, [str(p["id"]) for p in data["phases"]])
    releases = plan.phases if plan is not None else {}
    judge = Judge(root, facts, scope, data, entries, items, cfg.areas, releases)
    verdicts = judge.verdicts()
    now = code_of([gh.key, data, facts.base_sha], verdicts)
    if code is None:
        show(gh.key, now, verdicts)
        return 0
    if code != now:
        raise mirror.SyncError(
            "a card, the plan or git changed since the list with that code (or it is not its "
            "code): nothing deleted; run make project-clean and review the list again"
        )
    delete(root, gh, [v for v in verdicts if v.goes], entries)
    return 0


def _code(text: str) -> str:
    if not RE_CODE.fullmatch(text):
        raise argparse.ArgumentTypeError("the 12-character code that make project-clean printed")
    return text


def _seconds(text: str) -> int:
    if not text.isdecimal() or not 1 <= int(text) <= _config.PROJECT_TIMEOUT_MAX:
        raise argparse.ArgumentTypeError(f"1-{_config.PROJECT_TIMEOUT_MAX} seconds")
    return int(text)


def _args(argv: list[str]) -> argparse.Namespace:
    ap = argparse.ArgumentParser(prog="project_clean.py", description="make project-clean")
    ap.add_argument("--delete", type=_code, metavar="CODE", help="delete what that list said")
    ap.add_argument("--timeout", type=_seconds, help="seconds per gh call")
    ap.add_argument("-v", "--verbose", action="store_true", help="log every gh call")
    return ap.parse_args(argv)


def main(argv: list[str], runner: mirror.Runner | None = None) -> int:
    args, root = _args(argv), Path.cwd()
    mirror.set_logging(args.verbose)
    try:
        pcfg = _config.load_project(root)
        if pcfg is None:
            print(f"project-clean: no [project] in {_config.CONFIG_FILE}: nothing to do (opt-in)")
            return 0
        timeout = float(args.timeout or pcfg.timeout)
        with mirror.terminable(), mirror.one_run(root):
            return clean(root, pcfg, runner or mirror.subprocess_runner, timeout, args.delete)
    except (_config.ConfigError, mirror.SyncError, OSError) as exc:
        say("FAIL", f"project-clean: {exc}", sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
