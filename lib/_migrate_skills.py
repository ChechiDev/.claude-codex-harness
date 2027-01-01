#!/usr/bin/env python3
"""From the single link of .claude/skills to one link per skill, and back (Track 2, A4).

A project installed before it chose its packs (harness.toml [standards]) has one link to
all of the toolkit's skills/, where a pack has no place. `convert` puts in its place the
folder that a project which chose them at the start has, with the notices of its packs
(lib/_skill_links.py); `undo` puts the single link back. Without packs nothing changes.

Usage: python3 _migrate_skills.py convert | undo <project> [--apply [--yes]]
       (install.sh <project> --migrate-skills [--undo] [--apply] [--yes])

A dry-run (the plan) unless --apply, which is the human's. Every skill the single link
shows must be the same file through its own link, read before anything is replaced. Both
steps are made whole or not at all; neither commits. Links and notices go in git or out of
it (info/exclude) like the other links of the project. `undo` keeps no backup and needs
none: the folder has nothing but what the harness makes, or it refuses.
"""

from __future__ import annotations

import contextlib
import os
import secrets
import shlex
import sys
from collections.abc import Iterator, Mapping
from pathlib import Path

if __name__ == "__main__":  # first: see lib/__pycache__
    sys.pycache_prefix = None

import _config
import _skill_links
import _upgrade
from _skill_links import SKILLS
from _status import say
from _upgrade import TOOLKIT, MigrationError

SINGLE = _upgrade.link_target(SKILLS, "skills")
MEANWHILE = "the project changed before the answer: re-run; nothing was changed"
NOTHING = _skill_links.Wanted({}, {})  # with it, all that the harness made is left over


def convert(root: Path, apply: bool, yes: bool) -> int:
    _upgrade._check_link_dirs(root)
    if _is_folder(root):
        say("OK", f"{SKILLS} is already a folder: make harness-link keeps it up to date")
        return 0
    want = _wanted(root)
    if want is None:
        say("OK", f"harness.toml chooses no packs: {SKILLS} stays as it is")
        return 0
    before = _checked(root, want)
    plan = _convert_plan(want, before)
    if not apply:
        return _dry_run(root, plan, "")
    _confirm("--migrate-skills --apply", yes, plan)
    if _wanted(root) != want or _checked(root, want) != before:
        raise MigrationError(MEANWHILE)
    local = [] if _versioned(root) else [*want.links, *want.notices]
    _swap(root, _new_folder(root, want.links, before), want.notices, local)
    say("OK", f"{SKILLS} is a folder with {len(want.links)} links; no skill was lost")
    if _versioned(root):
        _upgrade._print_skills_commit(root, want, [])
    else:
        say("OK", "all out of git: any other clone or worktree with the single link runs this too")
    print(f"to undo it: {_command(root)} --undo --apply")
    return 0


def undo(root: Path, apply: bool, yes: bool) -> int:
    _upgrade._check_link_dirs(root)
    if (root / SKILLS).is_symlink():
        say("OK", f"{SKILLS} is already a single link: nothing to undo")
        return 0
    made = _made_by_the_harness(root)
    links = [rel for rel in made if not _skill_links.is_notice(rel)]
    notices = [rel for rel in made if _skill_links.is_notice(rel)]
    plan = [f"  {SKILLS}: a folder with {len(links)} links -> {SINGLE}"]
    plan += [f"  {rel}: deleted" for rel in notices]
    plan.append("  Claude keeps the general skills and stops getting the chosen packs")
    if not apply:
        return _dry_run(root, plan, " --undo")
    _confirm("--migrate-skills --undo --apply", yes, plan)
    if _made_by_the_harness(root) != made:  # its checks again too
        raise MigrationError(MEANWHILE)
    local = [] if _versioned(root) else [SKILLS]
    _swap(root, _new_link(root), dict.fromkeys(notices), local)
    say("OK", f"{SKILLS} is the single link again")
    if _versioned(root):
        _print_undo_commit(root)
    return 0


# ── checks: they raise, and write nothing ────────────────────────────────────


def _is_folder(root: Path) -> bool:
    path = root / SKILLS
    return path.is_dir() and not path.is_symlink()


def _versioned(root: Path) -> bool:
    return _upgrade._versions_links(root)


def _wanted(root: Path) -> _skill_links.Wanted | None:
    """What the project must have; None if it chooses no packs."""
    try:
        chosen = _config.load_standards(root)
        want = _skill_links.wanted(root) if chosen else None
    except _config.ConfigError as exc:
        raise MigrationError(f"{exc}; nothing was changed") from exc
    if want is not None and not want.complete:
        reasons = "; ".join((*want.unknown, *want.unusable))
        raise MigrationError(f"{reasons}; nothing was changed")
    return want


def _checked(root: Path, want: _skill_links.Wanted) -> dict[str, Path]:
    """The skills Claude has through the single link, once all allows the change."""
    _upgrade._check_link_dirs(root)
    _check_single_link(root)
    _check_room(root, want)
    _check_exclude(root)
    before = _visible(root / SKILLS)
    _check_kept(before, {Path(rel).name for rel in want.links})
    return before


def _check_anchor(root: Path) -> None:
    anchor = root / _upgrade.ANCHOR
    if not anchor.is_symlink() or anchor.resolve() != TOOLKIT.resolve():
        raise MigrationError(
            f"{_upgrade.ANCHOR} is not a link to {TOOLKIT}: run make harness-link first; "
            "nothing was changed"
        )


def _check_single_link(root: Path) -> None:
    stale = _upgrade._stale_tracked(root, _upgrade.LINKS)
    if stale:
        raise MigrationError(
            f"{', '.join(stale)}: tracked by git, and missing or not portable: restore it, or "
            f"{_upgrade._migrate_links_hint(root)}; nothing was changed"
        )
    if not _upgrade._is_link_to(root / SKILLS, SINGLE):
        raise MigrationError(
            f"{SKILLS} is not a link to {SINGLE}: run make harness-link first; nothing was changed"
        )
    _check_anchor(root)
    _check_all_or_none_tracked(root)


def _check_all_or_none_tracked(root: Path) -> None:
    if len({_upgrade._tracked(root, rel) for rel in _upgrade.LINKS}) > 1:
        raise MigrationError(
            f"git tracks only some of the harness links ({', '.join(_upgrade.LINKS)}): track "
            "all of them or none; nothing was changed"
        )


def _check_room(root: Path, want: _skill_links.Wanted) -> None:
    problem = _skill_links.folder_problem(root, want)
    taken = _skill_links.taken_notices(root, want)
    if taken and not problem:
        problem = f"{', '.join(taken)}: not made by the harness, whose notice goes there"
    if problem:
        raise MigrationError(f"{problem}; move it away, then re-run. Nothing was changed")
    old = _skill_links.leftovers(root, NOTHING, lambda _rel: False).removable
    if old:  # going back would delete them
        raise MigrationError(
            f"{', '.join(old)}: left over from an earlier folder of links; delete it, then "
            "re-run. Nothing was changed"
        )


def _check_exclude(root: Path) -> None:
    if not _versioned(root) and not _upgrade._exclude_is_the_clones(root):
        raise MigrationError(f"{_upgrade.EXCLUDE_LINKED}; nothing was changed")


def _visible(folder: Path) -> dict[str, Path]:
    """The skills in `folder`, those of a group too, and the file each one really is.
    Without what the tooling of this machine keeps there."""
    files = [*folder.glob("*/SKILL.md"), *folder.glob("*/*/SKILL.md")]
    found = {path.relative_to(folder): path.resolve() for path in files}
    return {
        rel.as_posix(): real
        for rel, real in sorted(found.items())
        if not rel.parts[0].startswith(".") and rel.parts[0] not in _skill_links.MACHINE_LOCAL
    }


def _check_kept(before: Mapping[str, Path], names: set[str]) -> None:
    lost = [rel for rel in before if rel.split("/")[0] not in names]
    if lost:
        raise MigrationError(
            f"Claude would lose {', '.join(lost)}: the harness makes no link to what leads "
            "outside the toolkit's skills/; nothing was changed"
        )


def _made_by_the_harness(root: Path) -> list[str]:
    """The links and notices to take away, once all allows it: the folder has nothing else."""
    _upgrade._check_link_dirs(root)
    if not _is_folder(root):
        raise MigrationError(f"{SKILLS} is missing: run make harness-link; nothing was changed")
    _check_anchor(root)
    _check_all_or_none_tracked(root)
    _check_exclude(root)
    made = _skill_links.leftovers(root, NOTHING, lambda _rel: False).removable
    own = [rel for name in os.listdir(root / SKILLS) if (rel := f"{SKILLS}/{name}") not in made]
    if own:
        raise MigrationError(
            f"{', '.join(sorted(own))}: not made by the harness, and a single link leaves no "
            "place for it; move it away, then re-run. Nothing was changed"
        )
    if all(_skill_links.is_notice(rel) for rel in made):
        raise MigrationError(f"{SKILLS} has no link of the harness; nothing was changed")
    return made


# ── the plan and its answer ──────────────────────────────────────────────────


def _convert_plan(want: _skill_links.Wanted, before: Mapping[str, Path]) -> list[str]:
    names = ", ".join(Path(rel).name for rel in want.links)
    return [
        f"  {SKILLS}: one link -> a folder with {len(want.links)} links: {names}",
        *(f"  {rel}: the notice of its pack" for rel in want.notices),
        f"  the {len(before)} skills Claude has there now stay, each one the same file",
    ]


def _command(root: Path) -> str:
    return f"bash {TOOLKIT}/install.sh {shlex.quote(str(root))} --migrate-skills"


def _dry_run(root: Path, plan: list[str], option: str) -> int:
    print("\n".join(plan))
    say("OK", "dry-run, nothing written")
    print(f"to write it: {_command(root)}{option} --apply")
    return 0


def _confirm(what: str, yes: bool, plan: list[str]) -> None:
    _upgrade._require_human(what)
    print("\n".join(plan))
    _upgrade._confirm(yes, "write it?")


def _print_undo_commit(root: Path) -> None:
    """Only what git does not have like this yet: before the commit of the conversion,
    going back leaves nothing to commit."""
    if not _upgrade._uncommitted(root, [SKILLS]):
        return
    removed = _upgrade._removed_not_committed(root, NOTHING)
    paths = [SKILLS, *filter(_skill_links.is_notice, removed)]
    print("this project versions its links: commit these:")
    print(f"  git add -A -- {' '.join(shlex.quote(rel) for rel in paths)}")


# ── the change ───────────────────────────────────────────────────────────────


def _beside(root: Path) -> Path:
    """A free name next to .claude/skills, where a relative link leads to the same place."""
    return root / f"{SKILLS}.{os.getpid()}-{secrets.token_hex(4)}"


def _make_links(folder: Path, links: Mapping[str, str]) -> None:
    folder.mkdir()
    for rel, entry in links.items():
        (folder / Path(rel).name).symlink_to(_upgrade.link_target(rel, entry))


def _new_folder(root: Path, links: Mapping[str, str], before: Mapping[str, Path]) -> Path:
    """The folder of links, beside the single one and read back: each skill is the same."""
    folder = _beside(root)
    with _all_or_nothing(folder):
        _make_links(folder, links)
        after = _visible(folder)
        changed = [rel for rel, real in before.items() if after.get(rel) != real]
        if changed:
            raise MigrationError(f"not the same skill through its own link: {', '.join(changed)}")
    return folder


def _new_link(root: Path) -> Path:
    link = _beside(root)
    with _all_or_nothing(link):
        link.symlink_to(SINGLE)
    return link


@contextlib.contextmanager
def _all_or_nothing(new: Path) -> Iterator[None]:
    """Takes `new` away if its step fails."""
    try:
        yield
    except BaseException as exc:
        _discard(new)
        if isinstance(exc, (OSError, MigrationError)):
            raise MigrationError(f"{exc}; nothing was changed") from exc
        raise


def _discard(path: Path) -> None:
    """Delete a link, or a folder with nothing but links; anything else stays."""
    if path.is_dir() and not path.is_symlink():
        for entry in path.iterdir():
            if entry.is_symlink():
                entry.unlink()
        path.rmdir()
    else:
        path.unlink(missing_ok=True)


def _swap(root: Path, new: Path, notices: Mapping[str, str | None], local: list[str]) -> None:
    """Put `new` in the place of .claude/skills, write the notices (None: delete it) and
    keep `local` (nothing if git has the links) out of git; on any error put it all back."""
    skills, old = root / SKILLS, _beside(root)
    had_rules = (root / _skill_links.RULES).exists()
    with _all_or_nothing(new):
        written = [*notices, *(_exclude_file(root) if local else [])]
        files: list[tuple[str, str | bytes | None]] = [
            (rel, _content(root / rel)) for rel in written
        ]
    try:
        os.rename(skills, old)
        os.rename(new, skills)
        _set_notices(root, notices)
        if local:
            _set_exclude(root, local)
    except BaseException as exc:
        if had_rules:
            with contextlib.suppress(OSError):  # then its files are named as not restored
                (root / _skill_links.RULES).mkdir(exist_ok=True)
        failed = _put_back(root, old, new, files)
        if not had_rules:
            _drop_empty_rules(root)
        if isinstance(exc, (OSError, ValueError, MigrationError)):
            rest = f" but these, fix them by hand: {', '.join(failed)}" if failed else ""
            raise MigrationError(f"{exc}; every change put back{rest}") from exc
        raise
    _drop_old(old)


def _content(path: Path) -> bytes | None:
    return path.read_bytes() if path.is_file() else None


def _exclude_file(root: Path) -> list[str]:
    target = _upgrade.exclude_target(root)
    return [str(target[0])] if target else []


def _put_back(
    root: Path, old: Path, new: Path, files: list[tuple[str, str | bytes | None]]
) -> list[str]:
    """Returns what could not be restored."""
    failed = _upgrade._undo(root, files)
    try:
        if os.path.lexists(old):
            _discard(root / SKILLS)
            os.rename(old, root / SKILLS)
        _discard(new)
    except OSError:
        failed.append(f"{SKILLS} (it was {old.name})")
    return failed


def _drop_old(old: Path) -> None:
    try:
        _discard(old)
    except OSError as exc:
        say("WARN", f"{old} is left over, delete it: {exc}")


def _drop_empty_rules(root: Path) -> None:
    with contextlib.suppress(OSError):  # it has something, or is not there
        (root / _skill_links.RULES).rmdir()


def _set_notices(root: Path, notices: Mapping[str, str | None]) -> None:
    texts = {rel: text for rel, text in notices.items() if text is not None}
    _skill_links.write_notices(root, texts)
    gone = [rel for rel in notices if rel not in texts]
    for rel in gone:
        (root / rel).unlink()
    if gone:
        _drop_empty_rules(root)


def _set_exclude(root: Path, local: list[str]) -> None:
    """The entries that `local` lacks go between two marks, so that going back takes away
    those and no other. info/exclude is one for every worktree: with more than one they
    stay, as another may still need them."""
    target = _upgrade.exclude_target(root)
    if target is None:
        return
    path, prefix = target[0], target[1].removesuffix(_upgrade.IGNORE_ENTRY)
    first = f"# harness --migrate-skills in {prefix} (--undo removes this block)\n".encode()
    last = f"# end of harness --migrate-skills in {prefix}\n".encode()
    text = _content(path) or b""
    if local == [SKILLS]:
        if len((_upgrade._git(root, "worktree", "list") or "").splitlines()) == 1:
            path.write_bytes(_without_block(text, first, last))
        _upgrade._exclude_local(root, local)
    else:  # a block also with no entry: going back takes away the last one
        shown = _upgrade._visible(root, local)
        path.parent.mkdir(parents=True, exist_ok=True)
        end = b"\n" if text and not text.endswith(b"\n") else b""
        entries = "".join(f"{prefix}{rel}\n" for rel in shown).encode()
        path.write_bytes(text + end + first + entries + last)
    still = _upgrade._visible(root, local)
    if still:
        raise MigrationError(f"git would show {', '.join(still)} (an ignore rule re-includes it)")


def _without_block(text: bytes, first: bytes, last: bytes) -> bytes:
    """Without the last block: an earlier one was left there for another worktree."""
    before, mark, rest = text.rpartition(first)
    _, end, after = rest.partition(last)
    return before + after if mark and end else text


def main(argv: list[str]) -> int:
    flags = {arg for arg in argv if arg in ("--apply", "--yes")}
    args = [arg for arg in argv if arg not in flags]
    steps = {"convert": convert, "undo": undo}
    if len(args) != 2 or args[0] not in steps:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        return steps[args[0]](Path(args[1]).resolve(), "--apply" in flags, "--yes" in flags)
    except MigrationError as exc:
        say("FAIL", f"refused: {exc}", sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
