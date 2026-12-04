"""Run every check the project has, the same ones CI runs: ``python scripts/check.py``.

1. the unit tests (which include the docstring coverage test and the docstring examples),
2. pyflakes on the package (unused imports, undefined names),
3. the Sphinx documentation build, where any warning is an error.

Steps whose tool is not installed are skipped with a note; ``--fast`` skips the documentation build.
The test modules run side by side, a few at a time (``--serial`` runs them one after another in one process, as before).
"""
import concurrent.futures
import importlib.util
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def run(title: str, *command: str) -> bool:
    print(f"\n== {title}: {' '.join(command)}", flush=True)
    return subprocess.run([sys.executable, *command], cwd=ROOT).returncode == 0


def test_classes() -> list:
    """Every test class as a dotted name (``tests.test_web.FileTests``), the slow modules first so they start early."""
    import unittest

    sys.path.insert(0, str(ROOT))
    names = set()

    def walk(suite):
        for item in suite:
            if isinstance(item, unittest.TestSuite):
                walk(item)
            elif type(item).__name__ in ("_FailedTest", "ModuleImportFailure"):
                names.add(item.id().rsplit(".", 1)[0])             # an import error: its own run reports it
            else:
                names.add(f"{type(item).__module__}.{type(item).__name__}")

    walk(unittest.defaultTestLoader.discover(str(ROOT / "tests"), top_level_dir=str(ROOT)))
    slow = ("tests.test_web", "tests.test_examples", "tests.test_midi", "tests.test_tidal_extras")
    return sorted(names, key=lambda n: (not n.startswith(slow), n))


def run_tests_parallel(workers: int) -> bool:
    """Run each test module in a process of its own, ``workers`` at a time, and print a short report."""
    modules = test_classes()
    print(f"\n== tests: {len(modules)} groups, {workers} at a time", flush=True)
    started = time.perf_counter()

    def one(module):
        done = subprocess.run([sys.executable, "-m", "unittest", module], cwd=ROOT, capture_output=True, text=True,
                              encoding="utf-8", errors="replace")
        return module, done.returncode, done.stderr + done.stdout

    ran = skipped = 0
    failed = []
    with concurrent.futures.ThreadPoolExecutor(workers) as pool:
        for module, code, output in pool.map(one, modules):
            found = re.search(r"Ran (\d+) tests?", output)
            ran += int(found.group(1)) if found else 0
            skipped += sum(int(n) for n in re.findall(r"skipped=(\d+)", output))
            if code != 0:
                failed.append(module)
                print(f"\n---- {module} failed ----\n{output.rstrip()}\n", flush=True)
    seconds = time.perf_counter() - started
    print(f"Ran {ran} tests in {seconds:.1f}s" + (f" (skipped={skipped})" if skipped else ""))
    print("FAILED: " + ", ".join(failed) if failed else "OK")
    return not failed


def available(module: str) -> bool:
    return importlib.util.find_spec(module) is not None


def main(argv: list) -> int:
    if "--serial" in argv:
        results = {"tests": run("tests", "-m", "unittest", "discover", "-s", "tests", "-t", ".")}
    else:
        results = {"tests": run_tests_parallel(min(8, os.cpu_count() or 2))}
    if available("pyflakes"):
        results["pyflakes"] = run("pyflakes", "-m", "pyflakes", "pytidal")
    else:
        print("\n(pyflakes is not installed: pip install pyflakes)")
    if "--fast" in argv:
        print("\n(documentation build skipped by --fast)")
    elif available("sphinx") and available("furo") and available("myst_parser"):
        results["docs"] = run("documentation", "-m", "sphinx", "-W", "--keep-going", "-q", "-b", "html", "docs",
                              "docs/_build/html")
    else:
        print("\n(sphinx, furo or myst-parser is not installed: pip install -e \".[docs]\")")
    print("\n== summary")
    for name, ok in results.items():
        print(f"  {'ok  ' if ok else 'FAIL'} {name}")
    return 0 if all(results.values()) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
