"""No test mocks a Pydantic model of the engine with a spec (#47).

`MagicMock(spec=Vyapti)` looks like a safe stand-in, but Pydantic fields are
not class attributes, so the spec does not carry them: the mock answers only
for what the test assigned by hand. The next time the engine reads a field
the author did not think of, a test about something else fails with
"Mock object has no attribute …". That happened at four sites before this
law. Build the real object instead — `anvikshiki_v4/tests/kb_builders.py`
has `vyapti()` and `knowledge_store()`.

The law scans every test module under the configured testpaths, finds mock
constructors given a spec, resolves the spec's name through the module's own
imports, and flags it when the name is a Pydantic model.
"""

import ast
import importlib
from pathlib import Path

from pydantic import BaseModel

REPO_ROOT = Path(__file__).resolve().parents[2]
MOCKS = {"Mock", "MagicMock", "NonCallableMock", "NonCallableMagicMock",
         "AsyncMock", "create_autospec"}


def _imported_names(tree):
    """name → (module, attribute) for every `from X import Y [as Z]`."""
    names = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            for alias in node.names:
                names[alias.asname or alias.name] = (node.module, alias.name)
    return names


def _spec_names(call):
    """The bare names a mock constructor call is given as its spec."""
    exprs = [kw.value for kw in call.keywords if kw.arg in ("spec", "spec_set")]
    func = call.func
    called = func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)
    if called == "create_autospec" and call.args:
        exprs.append(call.args[0])
    return [e.id for e in exprs if isinstance(e, ast.Name)]


def spec_mocked_models(source):
    """(line, name) for each mock in `source` spec'd on a Pydantic model."""
    tree = ast.parse(source)
    imported = _imported_names(tree)
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        called = func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)
        if called not in MOCKS:
            continue
        for name in _spec_names(node):
            if name not in imported:
                continue
            module, attr = imported[name]
            try:
                obj = getattr(importlib.import_module(module), attr)
            except (ImportError, AttributeError):
                continue
            if isinstance(obj, type) and issubclass(obj, BaseModel):
                found.append((node.lineno, name))
    return found


def test_the_law_sees_a_spec_mock_of_a_model():
    """Must fire: both import placements, keyword and positional spec."""
    source = (
        "from unittest.mock import MagicMock, create_autospec\n"
        "from anvikshiki_v4.schema import Vyapti, KnowledgeStore as KS\n"
        "a = MagicMock(spec=Vyapti)\n"
        "b = MagicMock(spec_set=KS)\n"
        "c = create_autospec(Vyapti)\n"
        "def f():\n"
        "    from anvikshiki_v4.schema import Hetvabhasa\n"
        "    return MagicMock(spec=Hetvabhasa)\n"
    )
    assert [name for _, name in spec_mocked_models(source)] == [
        "Vyapti", "KS", "Vyapti", "Hetvabhasa"
    ]


def test_the_law_leaves_other_mocks_alone():
    """Must not fire: plain mocks, and specs that are not Pydantic models."""
    source = (
        "from unittest.mock import MagicMock\n"
        "from anvikshiki_v4.argumentation import ArgumentationFramework\n"
        "a = MagicMock()\n"
        "b = MagicMock(spec=ArgumentationFramework)\n"
        "c = MagicMock(spec=['x', 'y'])\n"
    )
    assert spec_mocked_models(source) == []


def test_no_test_spec_mocks_an_engine_model(pytestconfig):
    files = sorted(
        p
        for t in pytestconfig.getini("testpaths")
        for p in (REPO_ROOT / t).rglob("*.py")
    )
    assert files, "the scan found no test files — the law is not looking"
    offenders = [
        f"{p.relative_to(REPO_ROOT)}:{line} spec={name}"
        for p in files
        for line, name in spec_mocked_models(p.read_text())
    ]
    assert offenders == [], (
        f"{offenders}: a spec'd mock of a Pydantic model answers only for "
        f"fields set by hand, so the next field the engine reads breaks an "
        f"unrelated test. Build the real object (tests/kb_builders.py)."
    )
