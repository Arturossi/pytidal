"""Run every check the project has, the same ones CI runs: ``python scripts/check.py``.

1. the unit tests (which include the docstring coverage test and the docstring examples),
2. pyflakes on the package (unused imports, undefined names),
3. the Sphinx documentation build, where any warning is an error.

Steps whose tool is not installed are skipped with a note; ``--fast`` skips the documentation build.
"""
import importlib.util
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def run(title: str, *command: str) -> bool:
    print(f"\n== {title}: {' '.join(command)}", flush=True)
    return subprocess.run([sys.executable, *command], cwd=ROOT).returncode == 0


def available(module: str) -> bool:
    return importlib.util.find_spec(module) is not None


def main(argv: list) -> int:
    results = {"tests": run("tests", "-m", "unittest", "discover", "-s", "tests", "-t", ".")}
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
