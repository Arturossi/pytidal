"""The docstrings are part of the product: they build the API reference, and their examples must keep working.

* every public module, class, function and method has a docstring;
* a public function that takes arguments describes them in a numpy-style ``Parameters`` section, and one that
  returns something says so in ``Returns`` (or ``Yields``);
* the ``>>>`` examples in the docstrings are run.
"""
import ast
import doctest
import importlib
import pathlib
import unittest

PACKAGE = pathlib.Path(__file__).resolve().parent.parent / "pytidal"

# modules whose examples are run (the others have none yet, or need hardware)
DOCTEST_MODULES = [
    "pytidal.pattern", "pytidal.mini", "pytidal.controls", "pytidal.more", "pytidal.scheduler", "pytidal.samples",
    "pytidal.export", "pytidal.viz", "pytidal.rolledit", "pytidal.midi", "pytidal.audio", "pytidal.tags",
    "pytidal.loopcheck", "pytidal.lint", "pytidal.doctor", "pytidal.sf2", "pytidal.osc", "pytidal.web", "pytidal.repl",
]

# every module of the package must be complete; the browser server's request handler is plumbing
EXEMPT = {("web", "_Handler")}


def public_items(path: pathlib.Path):
    """Yield ``(qualified name, node)`` for the public classes, functions and methods of a module file."""
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))

    def walk(node, prefix):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if child.name.startswith("_"):
                    continue
                name = prefix + child.name
                yield name, child
                if isinstance(child, ast.ClassDef):
                    yield from walk(child, name + ".")

    yield "<module>", tree
    yield from walk(tree, "")


def needs_sections(node) -> tuple:
    """(needs Parameters, needs Returns) for a function node."""
    if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return False, False
    if any(isinstance(d, ast.Name) and d.id == "property" or isinstance(d, ast.Attribute) and d.attr in ("setter", "getter")
           for d in node.decorator_list):
        return False, False                                   # a property is described by its one line
    args = [a.arg for a in node.args.posonlyargs + node.args.args + node.args.kwonlyargs if a.arg not in ("self", "cls")]
    args += [a.arg for a in (node.args.vararg, node.args.kwarg) if a is not None]
    own = list(own_nodes(node))
    returns = any(isinstance(n, ast.Return) and n.value is not None for n in own)
    yields = any(isinstance(n, (ast.Yield, ast.YieldFrom)) for n in own)
    return bool(args), returns or yields


def own_nodes(function):
    """The nodes of a function's own body, not those of the functions and lambdas defined inside it."""
    todo = list(ast.iter_child_nodes(function))
    while todo:
        node = todo.pop()
        yield node
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            todo.extend(ast.iter_child_nodes(node))


class CoverageTests(unittest.TestCase):
    def test_every_public_item_has_a_numpy_style_docstring(self):
        problems = []
        for path in sorted(PACKAGE.glob("*.py")):
            module = path.stem
            if module == "__main__":
                continue
            for name, node in public_items(path):
                if (module, name.split(".")[0]) in EXEMPT:
                    continue
                doc = ast.get_docstring(node)
                where = f"{module}.{name}"
                if not doc:
                    problems.append(f"{where}: no docstring")
                    continue
                if name == "<module>" or isinstance(node, ast.ClassDef):
                    continue
                params, returns = needs_sections(node)
                if node.name == "__init__":
                    continue
                if params and "Parameters\n" not in doc and "----------" not in doc:
                    problems.append(f"{where}: no Parameters section")
                if returns and "Returns\n" not in doc and "Yields\n" not in doc:
                    problems.append(f"{where}: no Returns section")
        self.assertEqual(problems, [], "\n" + "\n".join(problems[:60]) + (f"\n... and {len(problems) - 60} more" if len(problems) > 60 else ""))


class ExampleTests(unittest.TestCase):
    def test_the_examples_in_the_docstrings_run(self):
        failures = []
        for name in DOCTEST_MODULES:
            module = importlib.import_module(name)
            result = doctest.testmod(module, optionflags=doctest.ELLIPSIS | doctest.NORMALIZE_WHITESPACE, verbose=False)
            if result.failed:
                failures.append(f"{name}: {result.failed} of {result.attempted} examples failed (run doctest on it for details)")
        self.assertEqual(failures, [])


if __name__ == "__main__":
    unittest.main()
