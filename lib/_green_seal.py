#!/usr/bin/env python3
"""Reusable green check: what the green record does not see, and the output of its run.

`run_check.sh --record` writes .git/harness-check.ok (issue #55): the fingerprint of the
tree (`_guard.py fingerprint`) a clean, green `make check` ran on. That record says the
TREE is green. To hand the same run to the next step instead of running the suite again
(`run_check.sh --reuse`), three more things must hold, and this script keeps them next to
the record, in .git/harness-check.log:

- the files on disk are the ones of that run, byte for byte: git reports a tracked file
  after its own conversions (line endings, filters, core.fileMode), which can hide a change,
  and a link as its target path only;
- the environment is the one of that run: the variables the check sees, the tools it
  finds on PATH, the interpreter and the packages of the project's virtualenv, and the
  root .env* files (by size and time: they hold secrets, so they are never read);
- the output of that run, whole: a gate gives its reviewer the real log, never a claim.

Anything missing, unreadable or in doubt means no reuse: the suite runs.

A partial check (`run_check.sh --subset`: the tests of one task) has a record of its own,
.git/harness-check-partial.log, bound to the list of tests it ran. The two are never each
other: another file, another first word, and no harness-check.ok, which is what the PR, a
manual commit and the Stop hook read.

  env                      print the digest of those files and that environment (exit 1:
                           cannot tell)
  write <fp> <env> <body> [<list>]
                           save <body> (a file) as the output of the green run <fp> <env>;
                           <list>, the digest of its tests: of the partial one
  read <fp> <env> [<list>] print that output (exit 1: none for exactly this state)
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import unquote, urlparse

if __name__ == "__main__":  # first: see lib/__pycache__
    sys.pycache_prefix = None

TOOLKIT = Path(__file__).resolve().parent.parent
LOG_NAME = "harness-check.log"
MAGIC = "harness-green-check-1"
PARTIAL_LOG_NAME = "harness-check-partial.log"
PARTIAL_MAGIC = "harness-partial-check-1"

# Variables that differ between Claude's shell, its hooks and a gate and that say nothing
# about the check. A fixed list: any other difference means another environment.
NOISE = frozenset(
    {
        "_", "PWD", "OLDPWD", "SHLVL", "TERM", "COLORTERM", "COLUMNS", "LINES",
        "AI_AGENT", "CLAUDECODE", "CLAUDE_EFFORT", "CLAUDE_ENV_FILE", "CLAUDE_PID",
        "CLAUDE_PROJECT_DIR", "COREPACK_ENABLE_AUTO_PIN", "GIT_EDITOR",
        "NoDefaultCurrentDirectoryInExePath",
        "HARNESS_CODEX_MODE", "HARNESS_FRESH_CHECK", "HARNESS_RUN_CHECK",
    }
)  # fmt: skip
NOISE_PREFIX = "CLAUDE_CODE_"
# Claude Code puts its own `rm` wrapper first on the PATH of its shell, not of its hooks.
RM_GUARD = "/.claude/rm-guard/"
# What the check starts by name: a new version of one is another environment.
TOOLS = ("make", "uv", "python3", "python", "bash", "sh", "git", "cc", "gcc", "clang")


def _stat(path: str | Path) -> str:
    info = os.stat(path)
    return f"{info.st_size}\0{info.st_mtime_ns}"


def _variables() -> Iterator[str]:
    for name, value in sorted(os.environ.items()):
        if name in NOISE or name.startswith(NOISE_PREFIX):
            continue
        if name == "PATH":
            value = os.pathsep.join(p for p in value.split(os.pathsep) if RM_GUARD not in f"{p}/")
        yield f"var\0{name}\0{value}"


def _tools() -> Iterator[str]:
    for name in TOOLS:
        found = shutil.which(name)
        yield f"tool\0{name}\0" + (
            f"{os.path.realpath(found)}\0{_stat(found)}" if found else "absent"
        )
    yield f"python\0{sys.version}"


def _file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else "absent"


def _inside(path: Path, *roots: Path) -> bool:
    real = path.resolve()
    return any(real.is_relative_to(root.resolve()) for root in roots)


def _sources(entry: Path) -> Iterator[Path]:
    """The directories an installed package or a .pth file takes its code from in place."""
    if entry.suffix == ".pth":
        for line in entry.read_text(encoding="utf-8", errors="surrogateescape").splitlines():
            if line.strip() and not line.startswith(("#", "import ", "import\t")):
                yield entry.parent / line.strip()
        return
    origin = entry / "direct_url.json"
    if origin.is_file():
        found = json.loads(origin.read_bytes())
        if found.get("dir_info", {}).get("editable"):
            yield Path(unquote(urlparse(found["url"]).path))


def _virtualenv(root: Path) -> Iterator[str]:
    """The interpreter of the project's virtualenv and the packages installed in it."""
    venv = root / os.environ.get("UV_PROJECT_ENVIRONMENT", ".venv")
    if not os.path.lexists(venv):
        yield "venv\0absent"
        return
    yield f"venv\0{_file(venv / 'pyvenv.cfg')}"
    python = venv / "bin" / "python"
    yield f"venv-python\0{os.path.realpath(python)}\0{_stat(python)}"
    for site in sorted(venv.glob("lib/python*/site-packages")):
        for name in sorted(os.listdir(site)):
            entry = site / name
            if name.endswith((".dist-info", ".egg-info", ".pth")):
                for source in _sources(entry):
                    if source.exists() and not _inside(source, root, venv):
                        raise OSError(f"{name} runs code from {source}, outside the project")
            if name.endswith((".dist-info", ".egg-info")):
                yield f"dist\0{name}\0{_file(entry / 'RECORD')}\0{_file(entry / 'direct_url.json')}"
            elif name.endswith(".pth"):
                yield f"pth\0{name}\0{_file(entry)}"


def _env_files(root: Path) -> Iterator[str]:
    for path in sorted(root.glob(".env*")):
        yield f"env-file\0{path.name}\0{_stat(path)}"


def _raw_file(name: str, path: Path) -> str:
    return f"raw\0{name}\0{stat.S_IMODE(path.stat().st_mode):o}\0{_file(path)}"


def _unreadable(error: OSError) -> None:
    raise error


def _linked_directory(name: str, path: Path, root: Path) -> Iterator[str]:
    """What is behind a link to a directory: nothing more to read inside the project, every
    file in the toolkit; anywhere else nobody watches it."""
    if _inside(path, root):
        return
    if not _inside(path, TOOLKIT):
        raise OSError(f"{name} links to a directory outside the project")
    for folder, folders, files in os.walk(path, onerror=_unreadable):
        folders[:] = sorted(set(folders) - {"__pycache__"})
        if any(Path(folder, entry).is_symlink() for entry in folders):  # not walked
            raise OSError(f"{folder} links to a directory")
        for entry in sorted(files):
            yield _raw_file(f"{name}/{os.path.relpath(folder, path)}/{entry}", Path(folder, entry))


def _files(root: Path) -> Iterator[str]:
    """Every tracked or untracked file as it is on disk (a deleted one is in the git
    status), and what is behind each link. A repository inside the tree (a submodule, or an
    untracked one) is a name for git: nothing says what it holds, so nothing is reused."""
    res = subprocess.run(
        ["git", "ls-files", "-z", "-c", "-o", "--exclude-standard"],
        cwd=root,
        capture_output=True,
        check=False,
    )
    if res.returncode != 0:
        raise OSError("git ls-files failed")
    for name in sorted(set(res.stdout.decode("utf-8", "surrogateescape").split("\0")) - {""}):
        path = root / name
        if path.is_symlink():
            yield f"link\0{name}\0{os.readlink(path)}"
            if path.is_dir():
                yield from _linked_directory(name, path, root)
        elif path.is_dir():
            raise OSError(f"{name} is a repository inside the project")
        if path.is_file():
            yield _raw_file(name, path)


def environment_digest(root: Path) -> str:
    """One digest of the raw tracked files and of what the check depends on outside the
    tree. Raises OSError when a part cannot be read, or the tree holds files that nothing
    describes."""
    digest = hashlib.sha256()
    sources = (_files, _virtualenv, _env_files)
    for source in (_variables(), _tools(), *(read(root) for read in sources)):
        for part in source:
            data = part.encode("utf-8", "surrogateescape")
            digest.update(f"{len(data)}\0".encode() + data)
    return digest.hexdigest()


def log_path(root: Path, tests: str = "") -> Path:
    res = subprocess.run(
        ["git", "rev-parse", "--git-path", PARTIAL_LOG_NAME if tests else LOG_NAME],
        cwd=root,
        text=True,
        capture_output=True,
        check=False,
    )
    if res.returncode != 0 or not res.stdout.strip():
        raise OSError("not a git repository")
    return root / res.stdout.strip()


def _header(fp: str, env: str, stamp: str, body: bytes, tests: str = "") -> bytes:
    said = f"{f'{PARTIAL_MAGIC}:{tests}' if tests else MAGIC} {fp} {env} {stamp}"
    return f"{said} {hashlib.sha256(said.encode() + body).hexdigest()}".encode()


def save(root: Path, fp: str, env: str, body: bytes, tests: str = "") -> None:
    """Replace the saved run in one step (0600: a test log may hold project data). <tests>:
    the digest of the list of a partial run, which goes to its own record."""
    if not fp or not env:
        raise ValueError("no fingerprint to save the output for")
    target = log_path(root, tests)
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    fd, tmp = tempfile.mkstemp(prefix=f"{LOG_NAME}.", dir=target.parent)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(_header(fp, env, stamp, body, tests) + b"\n" + body)
        os.replace(tmp, target)
    finally:
        Path(tmp).unlink(missing_ok=True)


def load(root: Path, fp: str, env: str, tests: str = "") -> tuple[str, bytes] | None:
    """(when it ran, its output) of the green run of exactly this state, or None. With
    <tests>, of the partial run of that list; without it, of the full one."""
    head, _, body = log_path(root, tests).read_bytes().partition(b"\n")
    fields = head.decode("ascii", "replace").split(" ")
    stamp = fields[3] if len(fields) == 5 else ""
    if not fp or not env or head != _header(fp, env, stamp, body, tests):
        return None
    return stamp, body


def _list_digest(args: list[str]) -> str:
    """The digest of the list of a partial run, "" when none is given. An empty one is a
    caller's mistake: it must not turn a partial run into a full one."""
    if args and not args[0]:
        raise ValueError("an empty digest of the list of tests")
    return args[0] if args else ""


def _env(root: Path, args: list[str]) -> int:
    print(environment_digest(root))
    return 0


def _write(root: Path, args: list[str]) -> int:
    save(root, args[0], args[1], Path(args[2]).read_bytes(), _list_digest(args[3:]))
    return 0


def _read(root: Path, args: list[str]) -> int:
    found = load(root, args[0], args[1], _list_digest(args[2:]))
    if found is None:
        return 1
    stamp, body = found
    sys.stdout.buffer.write(f"── output of that run ({stamp}) ──\n".encode() + body)
    return 0


# command -> what runs it, and how many arguments it takes.
COMMANDS = {"env": (_env, (0,)), "write": (_write, (3, 4)), "read": (_read, (2, 3))}


def main(argv: list[str]) -> int:
    if not argv or argv[0] not in COMMANDS or len(argv) - 1 not in COMMANDS[argv[0]][1]:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        return COMMANDS[argv[0]][0](Path.cwd(), argv[1:])
    except (OSError, ValueError, KeyError, AttributeError) as exc:
        print(f"green check: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
