"""Sphinx configuration for the pytidal documentation.

Build it with::

    pip install -e ".[docs]"
    python -m sphinx -b html docs docs/_build/html

The API reference is generated from the numpy-style docstrings in the package (``sphinx.ext.napoleon``); the guide
and the README are the Markdown files of the repository (``myst_parser``), so there is one source for each.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pytidal  # noqa: E402,F401  (the camelCase aliases are installed on import)

project = "pytidal"
author = "pytidal contributors"
copyright = "pytidal contributors"
release = "0.1.0"
version = release

extensions = [
    "sphinx.ext.autodoc",
    "sphinx.ext.autosummary",
    "sphinx.ext.napoleon",
    "sphinx.ext.viewcode",
    "sphinx.ext.doctest",
    "myst_parser",
]

source_suffix = {".rst": "restructuredtext", ".md": "markdown"}
root_doc = "index"
exclude_patterns = ["_build", "GUIDE.md", "PLAN_SOUNDFONT.md", "PROVENANCE.md", "Thumbs.db", ".DS_Store"]   # GUIDE.md: via user_guide.md

# ---- docstrings: numpy style -------------------------------------------------------------------------------------
napoleon_numpy_docstring = True
napoleon_google_docstring = False
napoleon_use_param = True
napoleon_use_rtype = True
napoleon_include_init_with_doc = False
napoleon_use_ivar = True              # "Attributes" sections become field lists, not a second description of the field
napoleon_preprocess_types = True

autosummary_generate = False
autodoc_member_order = "bysource"
autodoc_typehints = "description"
autodoc_default_options = {
    "members": True,
    "undoc-members": False,
    "show-inheritance": True,
}

# ---- markdown ----------------------------------------------------------------------------------------------------
myst_heading_anchors = 3
suppress_warnings = ["myst.header", "myst.xref_missing"]

# ---- extras ------------------------------------------------------------------------------------------------------
from docutils import nodes  # noqa: E402
from docutils.parsers.rst import Directive  # noqa: E402


class ControlsTable(Directive):
    """``.. pytidal-controls::`` : a table of every control, from ``pytidal.controls.CONTROL_DOCS``, by group."""

    def run(self):
        import importlib

        module = importlib.import_module("pytidal.controls")      # (pytidal.controls the name is the dict of functions)
        aliases = {}
        for alias, name in module._ALIASES.items():
            if alias != name:
                aliases.setdefault(name, []).append(alias)
        out = []
        groups = []
        for name, (group, _text) in module.CONTROL_DOCS.items():
            if group not in groups:
                groups.append(group)
        for group in groups:
            section = nodes.rubric(text=group)
            table = nodes.table()
            tgroup = nodes.tgroup(cols=2)
            table += tgroup
            for width in (22, 78):
                tgroup += nodes.colspec(colwidth=width)
            body = nodes.tbody()
            tgroup += body
            for name, (g, text) in module.CONTROL_DOCS.items():
                if g != group:
                    continue
                label = name + (f" (also {', '.join(sorted(aliases[name]))})" if name in aliases else "")
                row = nodes.row()
                for content, literal in ((label, True), (text[0].upper() + text[1:] + ".", False)):
                    entry = nodes.entry()
                    para = nodes.paragraph()
                    para += nodes.literal(text=content) if literal else nodes.Text(content)
                    entry += para
                    row += entry
                body += row
            out += [section, table]
        return out


def skip_camel_aliases(app, what, name, obj, skip, options):
    """The camelCase aliases (``degradeBy``) are mentioned once in the class docstring, not listed again."""
    if what == "class" and name != name.lower() and name[0].islower() and "_" not in name:
        import pytidal

        snake = "".join("_" + c.lower() if c.isupper() else c for c in name)
        if getattr(pytidal.Pattern, snake, None) is obj:
            return True
    return skip


def setup(app):
    app.add_directive("pytidal-controls", ControlsTable)
    app.connect("autodoc-skip-member", skip_camel_aliases)


# ---- html --------------------------------------------------------------------------------------------------------
html_theme = "furo"
html_title = "pytidal"
html_static_path = []
pygments_style = "friendly"
pygments_dark_style = "monokai"
