"""The bytecode of the toolkit in the working-tree fingerprint (issue #140).

Python writes a .pyc the first time a module is imported: that is not a change of the
toolkit, and it must not void a green record. A .pyc is left out of the fingerprint only
when it is exactly what this interpreter compiles from the source next to it, which is
hashed. Python may run any other one instead of a source: it counts.
"""

from __future__ import annotations

import dis
import hashlib
import importlib.util
import marshal
import os
import py_compile
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from types import CodeType

import _guard
import pytest
from conftest import TOOLKIT

SOURCE = '''"""A module."""

NAMES = frozenset({"a", "b", "c"})


def allowed(name: str, strict: bool = True) -> bool:
    """Whether <name> may pass."""
    known = [n for n in NAMES if len(n) == 1 and n in {"a", "b", "c"}]

    def check(item: str) -> bool:
        return item in known and item != "" and 0.0 == -0.0

    return check(name) if strict else bool(name[1:])
'''
HEADER = 16  # magic, flags, mtime, size


@pytest.fixture
def lib(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A toolkit of one module, without bytecode, behind the link of a project."""
    lib = tmp_path / "toolkit"
    lib.mkdir()
    (lib / "mod.py").write_text(SOURCE)
    root = tmp_path / "project"
    root.mkdir()
    (root / "harness").symlink_to(lib)
    monkeypatch.setattr(_guard, "ROOT", root)
    return lib


def _digest() -> str:
    digest = hashlib.sha256()
    assert _guard._paths_part(digest, "toolkit", ("harness",))
    return digest.hexdigest()


def _pyc(lib: Path, tag: str = "") -> Path:
    return lib / "__pycache__" / f"mod.{tag or sys.implementation.cache_tag}.pyc"


def _compile(lib: Path) -> Path:
    py_compile.compile(str(lib / "mod.py"), doraise=True)
    assert _pyc(lib).is_file()
    return _pyc(lib)


def _header(lib: Path, flags: int = 0) -> bytes:
    info = (lib / "mod.py").stat()
    words = (flags, int(info.st_mtime) & 0xFFFFFFFF, info.st_size & 0xFFFFFFFF)
    return importlib.util.MAGIC_NUMBER + b"".join(w.to_bytes(4, "little") for w in words)


def _code(source: str) -> CodeType:
    return compile(source, "mod.py", "exec", dont_inherit=True)


# ── not a change ─────────────────────────────────────────────────────────────


def test_bytecode_python_writes_does_not_move_the_fingerprint(lib: Path) -> None:
    cold = _digest()
    _compile(lib)
    assert _digest() == cold


def test_an_empty_cache_directory_does_not_move_the_fingerprint(lib: Path) -> None:
    cold = _digest()
    (lib / "__pycache__").mkdir()
    assert _digest() == cold


def test_bytecode_of_another_path_to_the_same_source_does_not_move_it(lib: Path) -> None:
    """Reached through the link or not: Python replaces that name when it loads it."""
    cold = _digest()
    _compile(lib).write_bytes(_header(lib) + marshal.dumps(_code(SOURCE)))
    assert _digest() == cold


def test_the_whole_toolkit_cold_or_compiled_has_one_fingerprint(lib: Path) -> None:
    shutil.rmtree(lib)
    shutil.copytree(TOOLKIT / "lib", lib, ignore=shutil.ignore_patterns("__pycache__"))
    cold = _digest()
    # Another process, as in a real run: the bytes of a .pyc depend on who writes it.
    subprocess.run([sys.executable, "-m", "compileall", "-q", str(lib)], check=True)
    assert len(list((lib / "__pycache__").iterdir())) == len(list(lib.glob("*.py")))
    assert _digest() == cold


WRITER = """
import py_compile, sys
for text in sys.argv[2:]:
    sys.intern(text)
py_compile.compile(sys.argv[1], doraise=True)
"""


@pytest.mark.parametrize("interned", [[], ["~"], ["|", "\u00e9"], ["", "~", "|", "&&", "\u00e9"]])
def test_what_the_writer_had_in_memory_does_not_move_the_fingerprint(
    lib: Path, interned: list[str]
) -> None:
    """Python has one object for each text of one character, and marks it in the .pyc as
    interned if anything in that process did: it also moves it inside a set."""
    source = (
        "def f(c):\n"
        "    return c in {'~', '||', '|', '&&', 'name', '\u00e9', '', '->', 7}, '~', '&&', ''\n"
        "TILDE, BAR, E = '~', '|', '\u00e9'\n"
        "PAIR = TILDE in {('~', 1), ('!', 2)}\n"
    )
    (lib / "mod.py").write_text(source, encoding="utf-8")
    cold = _digest()
    subprocess.run([sys.executable, "-c", WRITER, str(lib / "mod.py"), *interned], check=True)
    assert _pyc(lib).is_file()
    assert _digest() == cold


# ── a change ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("item in known", "item not in known"),
        ("strict: bool = True", "strict: bool = 1   "),  # equal for ==, another object
        ("== -0.0", "== +0.0"),
        ('{"a", "b", "c"}]', '{"a", "b", "d"}]'),
        ("Whether <name>", "Whether [name]"),
        ("name[1:]", "name[2:]"),
        ("\n    return check", "\n\n    return check"),  # only its line numbers
    ],
)
def test_bytecode_of_other_code_moves_the_fingerprint(lib: Path, old: str, new: str) -> None:
    """Planted: the header says that it comes from this source, its code says otherwise."""
    cold = _digest()
    assert old in SOURCE
    code = _code(SOURCE.replace(old, new))
    _compile(lib).write_bytes(_header(lib) + marshal.dumps(code))
    assert _digest() != cold


def _with_other(code: CodeType, **fields: object) -> CodeType:
    return code.replace(**fields)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "fields",
    [{"co_stacksize": 99}, {"co_flags": 0x40}, {"co_name": "x"}, {"co_exceptiontable": b"\1"}],
    ids=lambda fields: next(iter(fields)),
)
def test_every_field_of_the_code_counts(lib: Path, fields: dict[str, object]) -> None:
    cold = _digest()
    code = _with_other(_code(SOURCE), **fields)
    _compile(lib).write_bytes(_header(lib) + marshal.dumps(code))
    assert _digest() != cold


def _inner(code: CodeType, **fields: object) -> CodeType:
    """<code> with its first function changed."""
    consts = list(code.co_consts)
    at = next(i for i, const in enumerate(consts) if isinstance(const, CodeType))
    consts[at] = _with_other(consts[at], **fields)
    return code.replace(co_consts=tuple(consts))


def test_the_file_name_of_a_function_counts(lib: Path) -> None:
    """Python replaces the name of the module, and only that one, when it loads it."""
    cold = _digest()
    code = _inner(_code(SOURCE), co_filename="other.py")
    _compile(lib).write_bytes(_header(lib) + marshal.dumps(code))
    assert _digest() != cold


def test_which_constants_are_one_object_counts(lib: Path) -> None:
    """Equal constants, but `a() is b()` is another answer."""
    source = "def a(): return 1000\ndef b(): return 1000\nsame = a() is b()\n"
    (lib / "mod.py").write_text(source)
    cold = _digest()
    code = _code(source)
    _compile(lib).write_bytes(_header(lib) + marshal.dumps(code))
    assert _digest() == cold
    inner = next(const for const in code.co_consts if isinstance(const, CodeType))
    consts = tuple(int("1000") if const == 1000 else const for const in inner.co_consts)
    split = _inner(code, co_consts=consts)
    assert split == code
    _pyc(lib).write_bytes(_header(lib) + marshal.dumps(split))
    assert _digest() != cold


def test_the_order_of_a_set_counts(lib: Path) -> None:
    """Equal sets, but the second element is another one: 8, 16 and 24 collide."""
    source = "ordered = [*{8, 16, 24}]\n"
    (lib / "mod.py").write_text(source)
    cold = _digest()
    body = marshal.dumps(_code(source))
    pair = re.compile(rb"([\x69\xe9]\x10\x00{3})([\x69\xe9]\x18\x00{3})")
    planted, swapped = pair.subn(rb"\2\1", body)
    assert swapped == 1
    assert marshal.loads(planted) == marshal.loads(body)
    _compile(lib)
    assert _digest() == cold
    _pyc(lib).write_bytes(_header(lib) + planted)
    assert _digest() != cold


def test_the_order_of_a_set_of_strings_counts(lib: Path) -> None:
    """Whether it shows depends on the hash seed of each process: never on the one of the
    process that takes the fingerprint."""
    source = "ordered = [*{'one', 'two', 'six'}]\n"
    (lib / "mod.py").write_text(source)
    cold = _digest()
    body = marshal.dumps(_code(source))
    names = [body.index(name) for name in (b"one", b"two", b"six")]
    first, second = sorted(names)[1:]
    planted = bytearray(body)
    planted[first : first + 3] = body[second : second + 3]
    planted[second : second + 3] = body[first : first + 3]
    assert marshal.loads(planted) == marshal.loads(body)
    _compile(lib)
    assert _digest() == cold
    _pyc(lib).write_bytes(_header(lib) + planted)
    assert _digest() != cold


def test_no_place_of_a_letter_in_a_set_is_tolerated(lib: Path) -> None:
    """What the writer had in memory moves it to one end or the other of the numbers: it
    never puts it between them."""
    source = "ordered = [*{8, 16, 24, '~'}]\n"
    (lib / "mod.py").write_text(source)
    cold = _digest()
    body = marshal.dumps(_code(source))
    number = rb"(?:[\x69\xe9][\x08\x10\x18]|r[\x00-\x09])\x00{3}"  # or a reference to it
    letter = rb"[\x5a\x7a\xda\xfa]\x01~"
    planted, moved = re.subn(b"(" + number + b")(" + letter + b")", rb"\2\1", body)
    if not moved:  # the letter is before the numbers here
        planted, moved = re.subn(b"(" + letter + b")(" + number + b")", rb"\2\1", body)
    assert moved == 1
    assert marshal.loads(planted) == marshal.loads(body)
    _compile(lib)
    assert _digest() == cold
    _pyc(lib).write_bytes(_header(lib) + planted)
    assert _digest() != cold


@pytest.mark.parametrize("before", [b"<module>r", b")\x01N"], ids=["reference", "None"])
def test_a_mark_that_python_ignores_counts(lib: Path, before: bytes) -> None:
    """Python gives no number to these items: to count one would shift every reference after
    it, and the bytecode would be read here as another code than the one Python runs."""
    source = "x = None\n"
    (lib / "mod.py").write_text(source)
    cold = _digest()
    planted = bytearray(marshal.dumps(_code(source)))
    planted[planted.index(before) + len(before) - 1] |= 0x80
    assert marshal.loads(planted) == _code(source)
    _compile(lib)
    assert _digest() == cold
    _pyc(lib).write_bytes(_header(lib) + planted)
    assert _digest() != cold


def test_a_pipe_in_place_of_the_bytecode_gives_no_fingerprint(lib: Path) -> None:
    """It could hand this check one code and the import another; it is not even opened."""
    (lib / "__pycache__").mkdir()
    os.mkfifo(_pyc(lib))
    assert not _guard._paths_part(hashlib.sha256(), "toolkit", ("harness",))


def test_a_source_that_changes_during_the_read_vouches_for_nothing(
    lib: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The bytecode is compared with the very source in the fingerprint: not with another
    one that is there only while the bytecode is looked at."""
    cold = _digest()
    planted = SOURCE.replace("item in known", "item not in known").replace("may pass", "pass")
    _compile(lib).write_bytes(_header(lib) + marshal.dumps(_code(planted)))
    real = Path.read_bytes

    def swapped(path: Path) -> bytes:
        return planted.encode() if path.name == "mod.py" else real(path)

    def content(path: Path) -> str:
        return hashlib.sha256(real(path)).hexdigest()

    monkeypatch.setattr(_guard, "_sha256", content)
    monkeypatch.setattr(Path, "read_bytes", swapped)
    assert _digest() != cold


def test_specialised_instructions_count(lib: Path) -> None:
    """co_code shows a specialised instruction as its plain one: what is loaded counts."""
    cold = _digest()
    code = _code(SOURCE)
    body = marshal.dumps(code)
    inner = next(const for const in code.co_consts if isinstance(const, CodeType))
    load = inner.co_code.index(bytes([dis.opmap["LOAD_GLOBAL"]]))
    assert load % 2 == 0
    at = body.index(inner.co_code) + load
    special: dict[str, int] = getattr(dis, "_all_opmap")  # noqa: B009 (not in the stubs)
    patched = body[:at] + bytes([special["LOAD_GLOBAL_BUILTIN"]]) + body[at + 1 :]
    assert marshal.loads(patched) == code  # Python does not tell them apart
    _compile(lib).write_bytes(_header(lib) + patched)
    assert _digest() != cold


def test_a_stale_bytecode_moves_the_fingerprint(lib: Path) -> None:
    cached = _compile(lib).read_bytes()
    (lib / "mod.py").write_text(SOURCE.replace("item in known", "item not in known"))
    stale = _digest()
    _pyc(lib).unlink()
    cold = _digest()
    assert stale != cold
    # The same, when its header matches the new source: same size, same second.
    _pyc(lib).write_bytes(_header(lib) + cached[HEADER:])
    assert _digest() != cold


def test_a_bytecode_older_than_its_source_moves_the_fingerprint(lib: Path) -> None:
    cold = _digest()
    _compile(lib)
    os.utime(lib / "mod.py", (1, 1))
    assert _digest() != cold


def test_an_orphan_bytecode_moves_the_fingerprint(lib: Path) -> None:
    _compile(lib)
    (lib / "mod.py").unlink()
    orphan = _digest()
    _pyc(lib).unlink()
    assert _digest() != orphan


@pytest.mark.parametrize("tag", ["cpython-399", f"{sys.implementation.cache_tag}.opt-1", "x"])
def test_the_bytecode_of_another_interpreter_moves_the_fingerprint(lib: Path, tag: str) -> None:
    """Even with the right code: this interpreter cannot say what the other one compiles."""
    cold = _digest()
    _compile(lib).rename(_pyc(lib, tag))
    assert _digest() != cold


def _other_magic(lib: Path, body: bytes) -> bytes:
    return b"\0\0\r\n" + _header(lib)[4:] + body


def _unchecked(lib: Path, body: bytes) -> bytes:
    """Python runs it without a look at its source."""
    return _header(lib, flags=1) + body


def _trailing(lib: Path, body: bytes) -> bytes:
    return _header(lib) + body + b"more"


def _truncated(lib: Path, body: bytes) -> bytes:
    return _header(lib) + body[:-9]


def _not_code(lib: Path, body: bytes) -> bytes:
    return _header(lib) + marshal.dumps("mod")


def _empty(lib: Path, body: bytes) -> bytes:
    return b""


@pytest.mark.parametrize(
    "planted", [_other_magic, _unchecked, _trailing, _truncated, _not_code, _empty]
)
def test_a_bytecode_in_any_doubt_moves_the_fingerprint(
    lib: Path, planted: Callable[[Path, bytes], bytes]
) -> None:
    cold = _digest()
    pyc = _compile(lib)
    pyc.write_bytes(planted(lib, pyc.read_bytes()[HEADER:]))
    assert _digest() != cold


def test_any_other_file_in_the_cache_moves_the_fingerprint(lib: Path) -> None:
    _compile(lib)
    warm = _digest()
    extra = lib / "__pycache__" / "notes.txt"
    extra.write_text("x")
    first = _digest()
    extra.write_text("y")
    assert len({warm, first, _digest()}) == 3


def test_a_bytecode_outside_a_cache_directory_moves_the_fingerprint(lib: Path) -> None:
    cold = _digest()
    _compile(lib).rename(lib / "mod.pyc")
    assert _digest() != cold


def test_links_in_place_of_the_bytecode_move_the_fingerprint(lib: Path, tmp_path: Path) -> None:
    cold = _digest()
    pyc = _compile(lib)
    pyc.rename(tmp_path / "elsewhere.pyc")
    pyc.symlink_to(tmp_path / "elsewhere.pyc")
    assert _digest() != cold
    pyc.unlink()
    _compile(lib)
    (lib / "__pycache__").rename(tmp_path / "cache")
    (lib / "__pycache__").symlink_to(tmp_path / "cache")
    assert _digest() != cold


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads everything")
def test_an_unreadable_bytecode_gives_no_fingerprint(lib: Path) -> None:
    _compile(lib).chmod(0)
    assert not _guard._paths_part(hashlib.sha256(), "toolkit", ("harness",))
