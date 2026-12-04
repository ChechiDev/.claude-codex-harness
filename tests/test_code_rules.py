"""Two code rules for every Python project: imports at module top, one `try` per function.

They live in the global preferences, in the Python conventions template, in the
implementer role, in the `code` gate and in the shared `py-style` skill, and the
examples of the `py-*` skills follow them. `agents/` and `codex/` are linked live
into installed projects, so those two carry the rules themselves: a project whose
`docs/conventions.md` was copied before the rules still gets them. Only the `code`
gate reviews code; the other modes' files stay as they are.
"""

import ast
from collections.abc import Iterator
from pathlib import Path

import pytest

TOOLKIT = Path(__file__).resolve().parents[1]
GLOBAL = TOOLKIT / "global" / "CLAUDE.md"
CONVENTIONS = TOOLKIT / "templates" / "docs" / "conventions.md"
C_CONVENTIONS = TOOLKIT / "templates-c" / "docs" / "conventions.md"
IMPLEMENTER = TOOLKIT / "agents" / "implementer.md"
CODEX = TOOLKIT / "codex"
CODE_MODE = CODEX / "code-mode.md"
PY_STYLE = TOOLKIT / "skills" / "py-style"
SKILL = PY_STYLE / "SKILL.md"

IMPORTS_ES = (
    "Nunca imports dentro de funciones o métodos: ni para romper una referencia circular "
    "(se corrige el diseño) ni para retrasar la carga. Van arriba del módulo."
)
TRY_ES = (
    "Un solo `try` por función o método: sin `try` anidados; el interior se extrae a su "
    "propia función o método."
)


def _flat(path: Path) -> str:
    return " ".join(path.read_text(encoding="utf-8").split())


def test_global_preferences_carry_both_rules_verbatim() -> None:
    text = _flat(GLOBAL)
    assert IMPORTS_ES in text
    assert TRY_ES in text


@pytest.mark.parametrize("path", [CONVENTIONS, IMPLEMENTER, CODE_MODE, SKILL], ids=lambda p: p.name)
def test_python_docs_state_both_rules(path: Path) -> None:
    text = _flat(path).lower()
    for needle in (
        "inside a function or method",
        "circular import",
        "fix the design",
        "defer loading",
        "top of the module",
        "one `try` per function or method",
        "nested",
        "own function or method",
    ):
        assert needle in text, (path.name, needle)


def test_c_conventions_do_not_get_the_python_rules() -> None:
    text = _flat(C_CONVENTIONS)
    assert "one `try`" not in text
    assert "circular import" not in text


@pytest.mark.parametrize("path", [IMPLEMENTER, CODE_MODE], ids=lambda p: p.name)
def test_live_linked_roles_apply_the_rules_without_the_projects_conventions(path: Path) -> None:
    """codex/ and agents/ reach installed projects whose conventions.md predates the rules."""
    text = _flat(path)
    assert "Python projects" in text
    assert "even when the project's `docs/conventions.md` does not list them" in text


def test_code_gate_rejects_only_new_or_changed_code() -> None:
    text = _flat(CODE_MODE)
    for clause in (
        "**Code rules (Python projects)** → `CHANGES_REQUESTED`, citing `file:line`, for a"
        " violation the diff introduces (its unit tests included)",
        "an import the diff adds or moves inside a function or method",
        "a function or method that, after the diff, has a `try` the diff added and another"
        " `try` (in sequence or nested)",
        "its `except`/`else`/`finally` included",
        "Code the diff does not touch is not a finding: a pre-existing violation stays out"
        " of the verdict unless the diff adds to it.",
    ):
        assert clause in text, clause


@pytest.mark.parametrize("path", [CONVENTIONS, IMPLEMENTER, SKILL], ids=lambda p: p.name)
def test_one_try_counts_its_clauses_once(path: Path) -> None:
    text = _flat(path).replace("**", "")
    assert "One `try` per function or method (with its `except`/`else`/`finally`)" in text


def test_py_style_skill_scopes_the_rules_like_the_roles() -> None:
    """Claude and Codex both read the skill: it must not turn old debt into findings."""
    text = _flat(SKILL)
    assert "They apply to the code you add or change (production and unit tests)" in text
    assert "No imports inside functions or methods." in text
    assert "At most one `try` per function or method." in text


def _own_nodes(root: ast.AST) -> Iterator[ast.AST]:
    """The nodes of a scope, not descending into the functions defined inside it."""
    for child in ast.iter_child_nodes(root):
        yield child
        if not isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef):
            yield from _own_nodes(child)


def _breaks_a_rule(function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    nodes = list(_own_nodes(function))
    imports = [n for n in nodes if isinstance(n, ast.Import | ast.ImportFrom)]
    tries = [n for n in nodes if isinstance(n, ast.Try | ast.TryStar)]
    return bool(imports) or len(tries) > 1


def _belongs_to_the_header(node: ast.stmt) -> bool:
    """`__all__`, imports and an `if TYPE_CHECKING:` block of imports, no `else`."""
    match node:
        case ast.Import() | ast.ImportFrom():
            return True
        case ast.Assign(targets=[ast.Name(id="__all__")]):
            return True
        case ast.If(test=ast.Name(id="TYPE_CHECKING"), body=body, orelse=[]):
            return all(isinstance(n, ast.Import | ast.ImportFrom) for n in body)
    return False


def _late_imports(module: ast.Module) -> list[int]:
    """Lines of the module-level imports that come after the module's header."""
    body = module.body[1:] if ast.get_docstring(module) is not None else module.body
    end = next((i for i, n in enumerate(body) if not _belongs_to_the_header(n)), len(body))
    return [
        node.lineno
        for statement in body[end:]
        if not isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef)
        for node in (statement, *_own_nodes(statement))
        if isinstance(node, ast.Import | ast.ImportFrom)
    ]


SKILL_EXAMPLES = sorted((TOOLKIT / "skills").glob("py-*/assets/*.py"))


def _skill_id(path: Path) -> str:
    return f"{path.parts[-3]}/{path.name}"


@pytest.mark.parametrize("path", SKILL_EXAMPLES, ids=_skill_id)
def test_skill_examples_follow_the_rules(path: Path) -> None:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    broken = [
        node.name
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and _breaks_a_rule(node)
    ]
    assert broken == []


@pytest.mark.parametrize("path", SKILL_EXAMPLES, ids=_skill_id)
def test_skill_examples_keep_imports_before_the_first_definition(path: Path) -> None:
    assert _late_imports(ast.parse(path.read_text(encoding="utf-8"))) == []


def test_a_nested_function_counts_its_own_try() -> None:
    source = (
        "def outer():\n"
        "    try: pass\n"
        "    finally: pass\n"
        "    def inner():\n"
        "        try: pass\n"
        "        finally: pass\n"
    )
    outer = ast.parse(source).body[0]
    assert isinstance(outer, ast.FunctionDef)
    assert not _breaks_a_rule(outer)


@pytest.mark.parametrize(
    "late",
    [
        "x = 1\nimport os\n",
        "def f(): pass\nif TYPE_CHECKING:\n    import os\n",
        "x\n42\nimport os\n",
        "if TYPE_CHECKING:\n    pass\nelse:\n    run()\n    import os\n",
        "if TYPE_CHECKING:\n    class Example: pass\n    import os\n",
    ],
)
def test_a_late_module_import_is_detected(late: str) -> None:
    assert _late_imports(ast.parse(late)) == [late.count("\n")]


def test_implementer_applies_the_rules_to_what_it_adds_or_changes() -> None:
    assert "in all the code you add or change (production and unit tests)" in _flat(IMPLEMENTER)


def test_codex_writes_its_python_acceptance_tests_by_the_same_rules() -> None:
    """Plan mode writes code (the oracle): it points to the code gate's rules."""
    text = _flat(CODEX / "plan-mode.md")
    assert (
        "In Python they follow the code rules of `code-mode.md` (imports at the top of the"
        " module, one `try` per function)." in text
    )
    assert "circular import" not in text


@pytest.mark.parametrize(
    "path",
    sorted(p for p in CODEX.glob("*.md") if p.name not in {"code-mode.md", "plan-mode.md"}),
    ids=lambda p: p.name,
)
def test_gates_that_write_no_code_do_not_carry_the_rules(path: Path) -> None:
    text = _flat(path)
    assert "one `try`" not in text
    assert "circular import" not in text
