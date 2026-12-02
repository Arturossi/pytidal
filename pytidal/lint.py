"""Check a song file before it runs: syntax, mini-notation, sound names, method names and arity, undefined names.

    lint(code) -> [{"line": 3, "col": 12, "end_line": 3, "end_col": 17, "severity": "warning", "message": "..."}]

Lines count from 1, columns from 0. Severities: "error" (it will not run, or will fail when it does), "warning"
(it runs but probably not as meant), "info" (a hint). Nothing is executed: the code is only parsed.

What it knows about is the library itself: a chain such as s("bd").fast(2).gain(0.5) is recognised as a pattern, so a
misspelt `.fats(2)` is reported (with a suggestion) while `song.tracks` on an ordinary object is left alone.
"""
from __future__ import annotations

import ast
import builtins
import difflib
import inspect
import re

# the names a song file can use without importing anything (see repl.build_namespace)
COMMANDS = ("hush", "goto", "loop", "unloop", "where", "sections", "mute", "unmute", "solo", "unsolo", "tracks", "cps",
            "setcps", "play", "render", "write_wav", "scheduler")
SOUND_FUNCTIONS = {"s", "sound"}
NOTE_FUNCTIONS = {"note"}
MINI_ONLY = {"struct", "mask", "fast", "slow", "early", "late", "segment", "ply", "iter", "iter_back", "degrade_by",
             "sometimes_by", "somecycles_by", "euclid", "euclid_inv", "euclid_legato", "chunk", "arp", "every",
             "fade_in", "fade_out", "crossfade_loop", "slice", "splice", "chop", "swing", "rolled_by", "press_by", "linger",
             "rot", "hurry", "off", "inside", "outside"}
INSTANCE_ATTRS = {"query", "marks", "length", "loop_start"}
SIGNALS = {"silence", "sine", "cosine", "saw", "isaw", "tri", "square", "rand", "perlin"}
PATTERN_FUNCTIONS = {"stack", "cat", "slowcat", "seq", "sequence", "fastcat", "timecat", "polymeter", "arrange", "pure",
                     "reify", "mini", "run", "randcat", "wchoose", "choose", "irand", "choose_by", "signal", "steady",
                     "choose_cycles", "chooseCycles", "cc"}


def namespace_names() -> set:
    """Every name a song file starts with.

    Returns
    -------
    set of str
        The library's exported names, the commands (``hush``, ``goto``, ...) and ``d1`` to ``d12``.
    """
    import pytidal

    return set(pytidal.__all__) | set(COMMANDS) | {f"d{i}" for i in range(1, 13)}


def _pattern_class():
    from .pattern import Pattern

    return Pattern


def known_sounds() -> set:
    """The sound names that ``s("...")`` understands right now.

    Returns
    -------
    set of str
        Built-in drums, oscillators and instruments, the soundfont names, and the samples you have registered.
    """
    from .audio import DRUM_ALIASES, DRUMS, INSTRUMENT_NAMES, WAVES
    from .samples import sample_names
    from .sf2 import GM_NAMES, PIECES

    names = set(DRUMS) | set(DRUM_ALIASES) | set(WAVES) | set(INSTRUMENT_NAMES) | set(PIECES) | {"gm_drums"}
    names |= {f"gm_{n}" for n in GM_NAMES}
    names |= set(sample_names())
    return names


def _is_gm_name(name: str) -> bool:
    from .sf2 import gm_program

    return gm_program(name) is not None


def _diag(node, message, severity, line=None, col=None, end_line=None, end_col=None) -> dict:
    return {"line": line or node.lineno, "col": node.col_offset if col is None else col,
            "end_line": end_line or getattr(node, "end_lineno", None) or node.lineno,
            "end_col": end_col if end_col is not None else (getattr(node, "end_col_offset", None) or node.col_offset + 1),
            "severity": severity, "message": message}


def _close(word: str, options) -> str:
    matches = difflib.get_close_matches(word, sorted(options), n=2, cutoff=0.6)
    return f"; did you mean {' or '.join(repr(m) for m in matches)}?" if matches else ""


class _Linter(ast.NodeVisitor):
    def __init__(self, code: str, names: set, defined: set = frozenset()):
        from .controls import _ALIASES, CONTROL_NAMES

        self.code = code
        self.out: list = []
        self.names = set(names) | {"__file__", "__name__", "__doc__", "__spec__", "__package__", "__builtins__"}
        self.Pattern = _pattern_class()
        self.pattern_attrs = {n for n in dir(self.Pattern) if not n.startswith("__")} | INSTANCE_ATTRS
        self.controls = set(CONTROL_NAMES) | set(_ALIASES)
        self.mini_functions = self.controls | MINI_ONLY
        self.sounds = known_sounds()
        self.pattern_vars: set = set()
        self.stored: set = set(defined)           # names that exist already (an earlier run defined them)
        self.dynamic = False        # the file runs other code (exec, import *): names may appear that we cannot see

    # ---- helpers -------------------------------------------------------------------------------
    def is_pattern(self, node) -> bool:
        """Does this expression build a pattern (so its methods are the Pattern's)?"""
        if isinstance(node, ast.Name):
            return node.id in SIGNALS or node.id in self.pattern_vars
        if isinstance(node, ast.Call):
            f = node.func
            if isinstance(f, ast.Name):
                return f.id in self.controls or f.id in PATTERN_FUNCTIONS
            if isinstance(f, ast.Attribute):
                return self.is_pattern(f.value)
            return False
        if isinstance(node, ast.BinOp):
            return self.is_pattern(node.left) or self.is_pattern(node.right)
        return False

    def string_range(self, node):
        """(column of the first character after the opening quotes, length of the text) of a one-line string
        constant without escapes, else None."""
        seg = ast.get_source_segment(self.code, node)
        if not seg or node.lineno != node.end_lineno:
            return None
        quote = re.search(r"'''|\"\"\"|'|\"", seg)
        if not quote or "\\" in seg:
            return None
        return node.col_offset + quote.end(), len(seg) - quote.end() - len(quote.group())

    # ---- visiting ------------------------------------------------------------------------------
    def visit_Assign(self, node):
        self.generic_visit(node)
        is_pat = self.is_pattern(node.value)
        for target in node.targets:
            for name in ast.walk(target):
                if isinstance(name, ast.Name) and isinstance(name.ctx, ast.Store):
                    self.shadow_check(name)
                    if is_pat and isinstance(target, ast.Name):
                        self.pattern_vars.add(name.id)
                    elif isinstance(target, ast.Name):
                        self.pattern_vars.discard(name.id)

    def visit_For(self, node):
        for name in ast.walk(node.target):
            if isinstance(name, ast.Name):
                self.shadow_check(name)
        self.generic_visit(node)

    def shadow_check(self, name):
        if name.id in self.names and name.id not in ("scheduler",):
            self.out.append(_diag(name, f"'{name.id}' hides pytidal's own {name.id}; later lines that use "
                                        f"{name.id}(...) will break. Pick another name.", "warning"))

    def visit_Lambda(self, node):
        # a lambda handed to a pattern method receives a pattern
        saved = set(self.pattern_vars)
        if getattr(node, "_pattern_arg", False):
            self.pattern_vars |= {a.arg for a in node.args.args}
        self.generic_visit(node)
        self.pattern_vars = saved

    def visit_Attribute(self, node):
        self.generic_visit(node)
        if self.is_pattern(node.value) and isinstance(node.ctx, ast.Load):
            if node.attr not in self.pattern_attrs:
                self.out.append(_diag(node, f"patterns have no '{node.attr}'{_close(node.attr, self.pattern_attrs)}",
                                      "error", col=node.end_col_offset - len(node.attr)))

    def visit_Call(self, node):
        f = node.func
        # lambdas passed to a pattern method get the pattern as their argument
        if isinstance(f, ast.Attribute) and self.is_pattern(f.value):
            for arg in list(node.args) + [k.value for k in node.keywords]:
                if isinstance(arg, ast.Lambda):
                    arg._pattern_arg = True
        self.generic_visit(node)
        name = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else None
        if name is None:
            return
        pattern_call = isinstance(f, ast.Attribute) and self.is_pattern(f.value)
        top_call = isinstance(f, ast.Name) and (name in self.controls or name in PATTERN_FUNCTIONS)
        if pattern_call or top_call:
            self.check_strings(node, name)
        if pattern_call and name in self.pattern_attrs and name not in INSTANCE_ATTRS:
            self.check_arity(node, getattr(self.Pattern, name), name, bound=True)
        elif isinstance(f, ast.Name) and (name in PATTERN_FUNCTIONS or (
                name in self.names and name not in COMMANDS and not re.fullmatch(r"d\d+", name))):
            self.check_top_arity(node, name)

    def visit_Name(self, node):
        if self.dynamic:
            return
        if isinstance(node.ctx, ast.Load) and node.id not in self.stored and node.id not in self.names \
                and not hasattr(builtins, node.id):
            self.out.append(_diag(node, f"'{node.id}' is not defined{_close(node.id, self.names | self.stored)}",
                                  "error"))

    # ---- strings in calls ------------------------------------------------------------------------
    def check_strings(self, call, name):
        if not call.args or not isinstance(call.args[0], ast.Constant) or not isinstance(call.args[0].value, str):
            return
        arg = call.args[0]
        text = arg.value
        if name in self.mini_functions or name in SOUND_FUNCTIONS or name in NOTE_FUNCTIONS:
            from .mini import mini

            try:
                mini(text)
            except Exception as err:                       # noqa: BLE001 (MiniError, or a bad number...)
                self.out.append(_diag(arg, f"mini-notation: {err}", "error"))
                return
        where = self.string_range(arg)
        if name in SOUND_FUNCTIONS and where:
            base = where[0]
            for m in re.finditer(r"[A-Za-z0-9_]+", text):
                word = m.group(0)
                if word.isdigit() or re.fullmatch(r"\d+(\.\d+)?", word):
                    continue
                if text[max(m.start() - 1, 0)] == ":" and m.start() > 0:        # the sample number after "name:"
                    continue
                if word in self.sounds or _is_gm_name(word) or word.startswith("gm_"):
                    continue
                self.out.append(_diag(arg, f"unknown sound '{word}'{_close(word, self.sounds)}", "warning",
                                      line=arg.lineno, col=base + m.start(), end_line=arg.lineno, end_col=base + m.end()))
        if name in NOTE_FUNCTIONS and where:
            from .controls import is_note_name

            base = where[0]
            for m in re.finditer(r"[A-Za-z_#][A-Za-z0-9_#]*", text):
                if not is_note_name(m.group(0)):
                    self.out.append(_diag(arg, f"'{m.group(0)}' is not a note name (c3, eb4, f#2...)", "warning",
                                          line=arg.lineno, col=base + m.start(), end_line=arg.lineno,
                                          end_col=base + m.end()))

    # ---- argument counts -------------------------------------------------------------------------
    def check_arity(self, call, function, name, bound):
        try:
            params = list(inspect.signature(function).parameters.values())
        except (TypeError, ValueError):
            return
        if bound:
            params = params[1:]
        self.arity(call, params, name)

    def check_top_arity(self, call, name):
        import pytidal

        function = getattr(pytidal, name, None)
        if function is None or not callable(function) or isinstance(function, type):
            return
        try:
            params = list(inspect.signature(function).parameters.values())
        except (TypeError, ValueError):
            return
        self.arity(call, params, name)

    def arity(self, call, params, name):
        if any(isinstance(a, ast.Starred) for a in call.args) or any(k.arg is None for k in call.keywords):
            return
        params = [p for p in params if not p.name.startswith("_")]      # private parameters (_name) are not for users
        if any(p.kind == p.VAR_POSITIONAL for p in params):
            maximum = None
        else:
            maximum = sum(1 for p in params if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD))
        given = len(call.args)
        keyword_names = {k.arg for k in call.keywords}
        positional = [p for p in params if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
        required = [p for p in positional if p.default is p.empty]
        missing = [p.name for i, p in enumerate(required) if i >= given and p.name not in keyword_names]
        unknown = [k for k in keyword_names if not any(p.name == k for p in params)
                   and not any(p.kind == p.VAR_KEYWORD for p in params)]
        shown = ", ".join(p.name for p in positional) or "nothing"
        if maximum is not None and given > maximum:
            self.out.append(_diag(call, f"{name}() takes at most {maximum} argument{'s' if maximum != 1 else ''} "
                                        f"({shown}) but you gave {given}", "error"))
        elif missing:
            self.out.append(_diag(call, f"{name}() is missing {', '.join(missing)} (it takes: {shown})", "error"))
        elif unknown:
            self.out.append(_diag(call, f"{name}() has no argument called {', '.join(unknown)} (it takes: {shown})",
                                  "error"))

    # ---- bare n() numbers ------------------------------------------------------------------------
    def hint_bare_n(self, tree):
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in ("s", "sound"):
                names, cur = [], node
                while isinstance(cur, ast.Call) and isinstance(cur.func, ast.Attribute):
                    names.append(cur.func.attr)
                    cur = cur.func.value
                if isinstance(cur, ast.Call) and isinstance(cur.func, ast.Name) and cur.func.id == "n":
                    pass
                else:
                    continue
                if "scale" in names or "note" in names:
                    continue
                arg = node.args[0] if node.args else None
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str) and arg.value in self.sounds \
                        and arg.value not in ("bd", "sn", "hh", "oh", "cp", "rim"):
                    self.out.append(_diag(cur, "n(...) numbers are MIDI notes (0 is far below hearing): add "
                                               ".scale(\"C:minor\") or use note(\"c3 e3\")", "info"))


def lint(code: str, names: set | None = None, defined: set | None = None) -> list:
    """Find the problems in a song file's text.

    The code is only parsed, never run, so this is safe to call on anything.

    Parameters
    ----------
    code : str
        The text of the song or of a block of it.
    names : set of str, optional
        The library's own names; naming a variable like one of them is a warning. Defaults to :func:`namespace_names`.
    defined : set of str, optional
        Other names known to exist, such as the ones an earlier run in the editor created: using them is fine and reusing
        them is not shadowing.

    Returns
    -------
    list of dict
        The problems, most useful first. Each is ``{"line", "col", "end_line", "end_col", "severity", "message"}`` with lines
        counted from 1 and columns from 0; ``severity`` is ``"error"``, ``"warning"`` or ``"info"``. It never raises on bad
        code: a syntax error is reported as an error.

    Examples
    --------
    >>> from pytidal.lint import lint
    >>> lint('d1(s("bd*2 [sn cp]"))')
    []
    >>> [(d["severity"], d["line"]) for d in lint('d1(s("bd*2 [sn"))')]
    [('error', 1)]
    """
    if names is None:
        names = namespace_names()
    try:
        tree = ast.parse(code)
    except SyntaxError as err:
        line = err.lineno or 1
        col = max((err.offset or 1) - 1, 0)
        end_col = (err.end_offset - 1) if getattr(err, "end_offset", None) else col + 1
        return [{"line": line, "col": col, "end_line": getattr(err, "end_lineno", None) or line,
                 "end_col": max(end_col, col + 1), "severity": "error", "message": f"syntax: {err.msg}"}]
    linter = _Linter(code, names, defined or set())
    for node in ast.walk(tree):                                          # every name the file defines, anywhere
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            linter.stored.add(node.id)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            linter.stored.add(node.name)
            if not isinstance(node, ast.ClassDef):
                a = node.args
                linter.stored |= {x.arg for x in a.args + a.kwonlyargs + a.posonlyargs}
                linter.stored |= {x.arg for x in (a.vararg, a.kwarg) if x}
        elif isinstance(node, ast.Lambda):
            a = node.args
            linter.stored |= {x.arg for x in a.args + a.kwonlyargs + a.posonlyargs}
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                linter.stored.add((alias.asname or alias.name).split(".")[0])
                if alias.name == "*":
                    linter.dynamic = True
        elif isinstance(node, ast.ExceptHandler) and node.name:
            linter.stored.add(node.name)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("exec", "eval", "execfile"):
            linter.dynamic = True
    linter.visit(tree)
    linter.hint_bare_n(tree)
    seen, out = set(), []
    for d in sorted(linter.out, key=lambda d: (d["line"], d["col"], d["message"])):
        key = (d["line"], d["col"], d["message"])
        if key not in seen:
            seen.add(key)
            out.append(d)
    return out[:100]
