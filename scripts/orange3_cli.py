#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "orange3>=3.38",
#     "PyQt6>=6.5",
#     "PyQt6-WebEngine>=6.5",
# ]
# ///
"""orange3_cli — drive Orange Data Mining (Orange3) workflows from the command line.

Built for AI agents: every command prints one JSON document to stdout, so the
agent can read results instead of guessing what a canvas looks like.

Commands
  doctor     report Python / Orange / Qt / add-on versions and install hints
  widgets    list or search registered widgets (core + installed add-ons)
  describe   show one widget's input/output channels and settings
  inspect    statically audit an .ows file (never unpickles anything)
  build      turn a TOML/JSON spec into a real .ows (optionally run + capture)
  run        load an .ows headlessly, wait for it to settle, report every widget
  gui        open an .ows in the Orange desktop app

Runs with any interpreter that can import Orange: the Python bundled with the
official Orange installer, or `uv run orange3_cli.py ...` (the inline script
metadata above makes uv build a cached environment automatically).
"""

from __future__ import annotations

import argparse
import ast
import base64
import json
import os
import pickletools
import re
import subprocess
import sys
import time
import warnings
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

__version__ = "0.1.2"

# Orange add-ons that matter for typical business-analytics coursework.
KNOWN_ADDONS = {
    "Orange3-Text": "text mining: Corpus, Preprocess Text, Bag of Words, Word Cloud, Topic Modelling, Document Embedding",
    "Orange3-Explain": "model explanation: Explain Model (SHAP), Feature Importance, ICE",
    "Orange3-Timeseries": "time series: ARIMA, VAR, periodogram, seasonal adjustment",
    "Orange3-Associate": "association rules: Frequent Itemsets, Association Rules",
    "Orange3-Network": "network analysis",
    "Orange3-Geo": "maps and geocoding",
}

RESAMPLING_ALIASES = {
    # Test and Score: friendlier spellings for OWTestAndScore.resampling
    "cross_validation": "KFold",
    "cv": "KFold",
    "kfold": "KFold",
    "cross_validation_by_feature": "FeatureFold",
    "random_sampling": "ShuffleSplit",
    "shuffle_split": "ShuffleSplit",
    "leave_one_out": "LeaveOneOut",
    "loo": "LeaveOneOut",
    "test_on_train": "TestOnTrain",
    "test_on_train_data": "TestOnTrain",
    "test_on_test": "TestOnTest",
    "test_on_test_data": "TestOnTest",
}

CONTINUOUS_OPS = {"==": 0, "=": 0, "!=": 1, "<": 2, "<=": 3, ">": 4, ">=": 5, "between": 6, "outside": 7, "defined": 8}
DISCRETE_OPS = {"==": 0, "=": 0, "is": 0, "!=": 1, "is not": 1, "in": 2, "defined": 3}
STRING_OPS = {
    "==": 0,
    "=": 0,
    "!=": 1,
    "<": 2,
    "<=": 3,
    ">": 4,
    ">=": 5,
    "between": 6,
    "outside": 7,
    "contains": 8,
    "not contains": 9,
    "startswith": 10,
    "not startswith": 11,
    "endswith": 12,
    "not endswith": 13,
    "defined": 14,
    "not defined": 15,
}


NODE_KEYS = {
    "id",
    "widget",
    "title",
    "position",
    "settings",
    "settings_after_data",
    "file",
    "dataset",
    "script",
    "script_file",
    "script_name",
    "roles",
    "conditions",
}


class CliError(Exception):
    """An expected, user-facing failure (bad spec, missing file, ...)."""


# ---------------------------------------------------------------------------
# Output helpers
# ---------------------------------------------------------------------------


def _configure_stdio() -> None:
    # Windows consoles default to a legacy code page; Chinese titles must survive.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass


def emit(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=_json_default))


def _json_default(val: Any) -> Any:
    if isinstance(val, Path):
        return str(val)
    if hasattr(val, "item"):
        try:
            return val.item()
        except (TypeError, ValueError):
            pass
    if hasattr(val, "tolist"):
        return val.tolist()
    if hasattr(val, "name") and type(val).__module__.startswith(("Orange", "orange")):
        return str(val.name)
    return str(val)


def log(msg: str) -> None:
    print(f"[orange3_cli] {msg}", file=sys.stderr, flush=True)


# ---------------------------------------------------------------------------
# Qt / Orange bootstrapping
# ---------------------------------------------------------------------------


class Runtime:
    """Owns the QApplication and the widget registry for one CLI invocation."""

    def __init__(self, headless: bool = True) -> None:
        if headless and not os.environ.get("QT_QPA_PLATFORM"):
            os.environ["QT_QPA_PLATFORM"] = "offscreen"
        # Chromium inside QtWebEngine (Word Cloud, Corpus Viewer, ...) cannot use a GPU offscreen.
        os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu")
        warnings.filterwarnings("ignore", category=SyntaxWarning)
        warnings.filterwarnings("ignore", category=DeprecationWarning)
        warnings.filterwarnings("ignore", category=FutureWarning)

        try:
            from AnyQt import QtWebEngineWidgets  # noqa: F401  must precede QApplication
        except ImportError:
            pass
        from AnyQt.QtCore import Qt
        from AnyQt.QtWidgets import QApplication

        app = QApplication.instance()
        if app is None:
            QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)
            app = QApplication([sys.argv[0]])
        app.setQuitOnLastWindowClosed(False)
        self.app = app
        self._registry = None
        # Same organisation/application names and settings format as Orange Desktop, so
        # QSettings (the trusted-workflow list) is shared with the GUI.
        from Orange.canvas import config as orange_config
        from orangecanvas import config as oc_config

        self.config = orange_config.Config()
        oc_config.set_default(self.config)
        self.config.init()
        self._isolate_widget_settings()

    def _isolate_widget_settings(self) -> None:
        """Give this process its own widget-settings folder.

        Orange stores each widget's last-used settings per user and applies them to every new widget.
        Sharing that folder would make builds depend on whatever ran before, and would overwrite the
        defaults the user sees in Orange Desktop. Must run before any widget class is imported.
        """
        import atexit
        import shutil
        import tempfile

        from orangewidget.settings import set_widget_settings_dir_components

        folder = tempfile.mkdtemp(prefix="orange3-cli-")
        atexit.register(shutil.rmtree, folder, ignore_errors=True)
        set_widget_settings_dir_components(folder, self.config.ApplicationVersion)

    @property
    def registry(self) -> Any:
        if self._registry is None:
            from orangecanvas.registry import WidgetRegistry, cache, set_global_registry
            from orangecanvas.registry.qt import QtRegistryHandler

            cfg = self.config
            reg = WidgetRegistry()
            handler = QtRegistryHandler(registry=reg)
            discovery = cfg.widget_discovery(handler, cached_descriptions=cache.registry_cache())
            discovery.run(cfg.widgets_entry_points())
            cache.save_registry_cache(discovery.cached_descriptions)
            set_global_registry(reg)
            self._registry = reg
        return self._registry

    def pump(self, ms: int) -> None:
        from AnyQt.QtCore import QEventLoop, QTimer

        loop = QEventLoop()
        QTimer.singleShot(max(1, ms), loop.quit)
        loop.exec()

    def wait_idle(self, scheme: Any, timeout: float, quiet: float = 0.8) -> bool:
        """Spin the event loop until no node is pending/blocking for `quiet` seconds."""
        sm = scheme.signal_manager
        deadline = time.monotonic() + timeout
        quiet_since: float | None = None
        while time.monotonic() < deadline:
            self.pump(25)
            busy = False
            for node in scheme.nodes:
                if sm.is_pending(node):
                    busy = True
                    break
                widget = scheme.widget_for_node(node)
                if widget is not None and (widget.isBlocking() or getattr(widget, "processingState", 0)):
                    busy = True
                    break
            if busy:
                quiet_since = None
            elif quiet_since is None:
                quiet_since = time.monotonic()
            elif time.monotonic() - quiet_since >= quiet:
                return True
        return False

    def resolve_widget(self, name: str) -> Any:
        reg = self.registry
        key = name.strip().lower()
        exact, partial = [], []
        for desc in reg.widgets():
            names = {desc.name.lower(), desc.qualified_name.lower(), desc.qualified_name.rsplit(".", 1)[-1].lower()}
            if key in names:
                exact.append(desc)
            elif key in desc.name.lower():
                partial.append(desc)
        if len(exact) == 1:
            return exact[0]
        if len(exact) > 1:
            # Obsolete widgets keep their old names; then prefer core Orange over add-ons.
            current = [
                d
                for d in exact
                if ".obsolete." not in d.qualified_name and "obsolete" not in (d.category or "").lower()
            ]
            if len(current) == 1:
                return current[0]
            core = [d for d in current if d.qualified_name.startswith("Orange.")]
            if len(core) == 1:
                return core[0]
            raise CliError(f"widget name {name!r} is ambiguous: {[d.qualified_name for d in exact]}")
        hint = [d.name for d in partial][:10]
        raise CliError(
            f"no widget named {name!r}"
            + (f"; did you mean one of {hint}?" if hint else "; run `widgets --search` to browse")
        )


# ---------------------------------------------------------------------------
# doctor
# ---------------------------------------------------------------------------


def _dist_version(name: str) -> str | None:
    from importlib import metadata

    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


def cmd_doctor(_args: argparse.Namespace) -> dict[str, Any]:
    from importlib import metadata

    report: dict[str, Any] = {
        "cli_version": __version__,
        "python": sys.version.split()[0],
        "python_executable": sys.executable,
        "platform": sys.platform,
    }
    orange_version = _dist_version("Orange3")
    report["orange3"] = orange_version
    if orange_version is None:
        report["ok"] = False
        report["hint"] = install_hint()
        return report

    try:
        import AnyQt
        from AnyQt.QtCore import QT_VERSION_STR

        report["qt_api"] = AnyQt.USED_API
        report["qt_version"] = QT_VERSION_STR
    except Exception as exc:  # Qt missing or broken is the most common install failure
        report["ok"] = False
        report["qt_error"] = f"{type(exc).__name__}: {exc}"
        report["hint"] = "Install a Qt binding next to Orange: PyQt6 + PyQt6-WebEngine (or PyQt5 + PyQtWebEngine)."
        return report

    try:
        from AnyQt import QtWebEngineWidgets  # noqa: F401

        report["webengine"] = True
    except ImportError:
        report["webengine"] = False

    installed = {}
    for dist in metadata.distributions():
        dist_name = dist.metadata["Name"] or ""
        if dist_name.lower().startswith(("orange3-", "orange-")) and dist_name.lower() not in (
            "orange-canvas-core",
            "orange-widget-base",
        ):
            installed[dist_name] = dist.version
    report["addons_installed"] = installed
    lower = {k.lower() for k in installed}
    report["addons_suggested"] = {k: v for k, v in KNOWN_ADDONS.items() if k.lower() not in lower}
    report["ok"] = True
    return report


def _candidate_pythons() -> list[Path]:
    """Interpreters that may carry Orange: official installers, conda envs, the current one."""
    home = Path.home()
    found: list[Path] = []
    if sys.platform == "darwin":
        for app in (
            Path("/Applications/Orange.app"),
            home / "Applications/Orange.app",
            *Path("/Applications").glob("Orange*.app"),
        ):
            if app.is_dir():
                found += sorted(app.glob("Contents/MacOS/python*"))
                found += sorted(app.glob("Contents/Frameworks/Python.framework/Versions/*/bin/python3"))
                found += sorted(app.glob("Contents/Resources/**/bin/python3"))
    elif os.name == "nt":
        # The official NSIS installer records its folder under Software\Orange\InstallDir.
        try:
            import winreg

            for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
                try:
                    with winreg.OpenKey(hive, r"Software\Orange") as key:
                        found.append(Path(winreg.QueryValueEx(key, "InstallDir")[0]) / "python.exe")
                except OSError:
                    pass
        except ImportError:
            pass
        roots = [Path(os.environ.get(v, "")) for v in ("LOCALAPPDATA", "PROGRAMFILES", "PROGRAMFILES(X86)")]
        for root in roots:
            if str(root) in ("", "."):
                continue
            found += sorted(root.glob("Programs/Orange*/python.exe")) + sorted(root.glob("Orange*/python.exe"))
        found += sorted(home.glob("*conda*/envs/orange3/python.exe"))
    # `uv tool install orange3 ...` keeps a persistent env with the orange-canvas launcher.
    uv_tools = [Path(os.environ["UV_TOOL_DIR"])] if os.environ.get("UV_TOOL_DIR") else []
    uv_tools += [home / ".local/share/uv/tools", Path(os.environ.get("APPDATA", home)) / "uv/data/tools"]
    for tools in uv_tools:
        found += [tools / "orange3/bin/python", tools / "orange3/Scripts/python.exe"]
    found += sorted(home.glob("*conda*/envs/orange3/bin/python")) + sorted(
        home.glob("miniforge3/envs/orange3/bin/python")
    )
    found.append(Path(sys.executable))
    uniq, seen = [], set()
    for f in found:
        key = os.path.normcase(str(f))
        if f.is_file() and key not in seen:
            seen.add(key)
            uniq.append(f)
    return uniq


def cmd_locate(_args: argparse.Namespace) -> dict[str, Any]:
    probe = "import importlib.metadata as m, AnyQt, AnyQt.QtCore; print(m.version('Orange3'), AnyQt.USED_API)"
    results = []
    for py in _candidate_pythons():
        try:
            out = subprocess.run([str(py), "-c", probe], capture_output=True, text=True, timeout=120)
        except (OSError, subprocess.TimeoutExpired) as exc:
            results.append({"python": str(py), "usable": False, "reason": str(exc)})
            continue
        if out.returncode == 0:
            version, qt_api = out.stdout.split()
            results.append({"python": str(py), "usable": True, "orange3": version, "qt_api": qt_api})
        else:
            results.append(
                {
                    "python": str(py),
                    "usable": False,
                    "reason": (out.stderr.strip().splitlines() or ["import failed"])[-1],
                }
            )
    usable = [r for r in results if r["usable"]]
    return {
        "candidates": results,
        "recommended": usable[0]["python"] if usable else None,
        "hint": None if usable else install_hint(),
    }


def install_hint() -> dict[str, str]:
    return {
        "desktop_app": "Download the official installer from https://orangedatamining.com/download/ "
        "(bundles its own Python; run this CLI with that python).",
        "uv": "uv run --with orange3-text scripts/orange3_cli.py doctor   # builds a cached env automatically",
        "pip": "python -m pip install orange3 PyQt6 PyQt6-WebEngine orange3-text",
    }


# ---------------------------------------------------------------------------
# widgets / describe
# ---------------------------------------------------------------------------


def _channel_info(ch: Any) -> dict[str, Any]:
    info = {"name": ch.name, "types": [t.rsplit(".", 1)[-1] for t in ch.types]}
    if getattr(ch, "flags", 0):
        info["default"] = bool(ch.default) if hasattr(ch, "default") else None
    return info


def cmd_widgets(args: argparse.Namespace) -> dict[str, Any]:
    rt = Runtime()
    query = (args.search or "").lower()
    category = (args.category or "").lower()
    items = []
    for desc in rt.registry.widgets():
        cat = desc.category or ""
        hay = f"{desc.name} {desc.description or ''} {' '.join(desc.keywords or [])}".lower()
        if query and query not in hay:
            continue
        if category and category not in cat.lower():
            continue
        items.append(
            {
                "name": desc.name,
                "category": cat,
                "project": desc.project_name,
                "inputs": [c.name for c in desc.inputs],
                "outputs": [c.name for c in desc.outputs],
            }
        )
    items.sort(key=lambda d: (d["category"], d["name"]))
    return {"count": len(items), "widgets": items}


def cmd_describe(args: argparse.Namespace) -> dict[str, Any]:
    rt = Runtime()
    desc = rt.resolve_widget(args.widget)
    from orangewidget.settings import SettingProvider

    out: dict[str, Any] = {
        "name": desc.name,
        "qualified_name": desc.qualified_name,
        "category": desc.category,
        "project": desc.project_name,
        "description": desc.description,
        "inputs": [_channel_info(c) for c in desc.inputs],
        "outputs": [_channel_info(c) for c in desc.outputs],
    }
    module_name, cls_name = desc.qualified_name.rsplit(".", 1)
    module = __import__(module_name, fromlist=[cls_name])
    cls = getattr(module, cls_name)
    provider = SettingProvider(cls)
    settings = {}
    for name, setting in provider.settings.items():
        if name.startswith("_") or name in ("savedWidgetGeometry", "controlAreaVisible", "__version__"):
            continue
        settings[name] = {
            "default": setting.default,
            "kind": "context" if type(setting).__name__ == "ContextSetting" else "plain",
        }
    out["settings"] = settings
    consts = {
        k: v
        for k, v in vars(cls).items()
        if re.fullmatch(r"[A-Z][A-Za-z]+", k) and isinstance(v, int) and not isinstance(v, bool)
    }
    if consts:
        out["integer_constants"] = consts
    if any(s["kind"] == "context" for s in settings.values()):
        out["note"] = (
            "context settings depend on the incoming data's columns; set them in a build spec "
            "with the dedicated keys (`roles`, `conditions`) or after data arrives"
        )
    return out


# ---------------------------------------------------------------------------
# inspect (static, safe)
# ---------------------------------------------------------------------------

_PATH_RE = re.compile(
    r"(?:[A-Za-z]:[\\/]|/|\.{1,2}[\\/])?[^\s'\"<>|]+\.(?:csv|tsv|tab|xlsx?|txt|json|pkl|pkcls|ows|py|conllu|docx?|pdf)(?:\.(?:gz|bz2|xz))?$",
    re.IGNORECASE,
)


def _strings_in_pickle(raw: bytes) -> list[str]:
    found = []
    try:
        for opcode, arg, _pos in pickletools.genops(raw):
            if isinstance(arg, str) and opcode.name not in ("GLOBAL", "STACK_GLOBAL", "INST"):
                found.append(arg)
    except Exception:  # malformed payloads are reported, never executed
        found.append("<unparseable pickle>")
    return found


# Modules whose classes legitimately appear in Orange's pickled widget settings.
_SAFE_PICKLE_MODULES = (
    "Orange.",
    "orangewidget.",
    "orangecanvas.",
    "orangecontrib.",
    "builtins",
    "collections",
    "copyreg",
    "datetime",
    "numpy",
    "_codecs",
    "AnyQt.",
    "PyQt5.",
    "PyQt6.",
)


def _pickle_globals(raw: bytes) -> list[str]:
    """Classes/functions a pickle would import when loaded, read from opcodes without loading it."""
    found: list[str] = []
    pushed: list[object] = []  # values of recent push opcodes (only strings matter)
    memo: dict[int, object] = {}
    try:
        for opcode, arg, _pos in pickletools.genops(raw):
            name = opcode.name
            if name in ("GLOBAL", "INST") and isinstance(arg, str):
                found.append(arg.replace(" ", "."))
            elif name == "STACK_GLOBAL":
                module, qual = (pushed[-2:] + [None, None])[:2] if len(pushed) >= 2 else (None, None)
                found.append(f"{module}.{qual}" if isinstance(module, str) and isinstance(qual, str) else "<dynamic>")
                pushed.append(None)
            elif name == "MEMOIZE":
                memo[len(memo)] = pushed[-1] if pushed else None
            elif name in ("PUT", "BINPUT", "LONG_BINPUT"):
                memo[int(arg)] = pushed[-1] if pushed else None
            elif name in ("GET", "BINGET", "LONG_BINGET"):
                pushed.append(memo.get(int(arg)))
            elif isinstance(arg, str) and name.endswith(("UNICODE", "STRING")):
                pushed.append(arg)
            elif opcode.stack_after:
                pushed.append(None)
    except Exception:
        found.append("<unparseable pickle>")
    return sorted(set(found))


def _walk_literal(value: Any, sink: list[str]) -> None:
    if isinstance(value, str):
        sink.append(value)
    elif isinstance(value, dict):
        for k, v in value.items():
            _walk_literal(k, sink)
            _walk_literal(v, sink)
    elif isinstance(value, (list, tuple, set)):
        for v in value:
            _walk_literal(v, sink)


def cmd_inspect(args: argparse.Namespace) -> dict[str, Any]:
    path = Path(args.ows).expanduser().resolve()
    if not path.is_file():
        raise CliError(f"file not found: {path}")
    root = ET.parse(path).getroot()
    nodes = []
    for el in root.findall("./nodes/node"):
        nodes.append(
            {
                "id": el.get("id"),
                "widget": el.get("name"),
                "class": el.get("qualified_name"),
                "title": el.get("title"),
                "project": el.get("project_name"),
                "position": el.get("position"),
            }
        )
    titles = {n["id"]: n["title"] for n in nodes}
    links = [
        {
            "from": f"{el.get('source_node_id')}:{titles.get(el.get('source_node_id'))}",
            "to": f"{el.get('sink_node_id')}:{titles.get(el.get('sink_node_id'))}",
            "channel": f"{el.get('source_channel')} -> {el.get('sink_channel')}",
            "enabled": el.get("enabled") == "true",
        }
        for el in root.findall("./links/link")
    ]

    files, scripts, formats = [], [], {}
    pickle_refs: set[str] = set()
    suspicious: list[dict[str, Any]] = []
    unknown_classes = [n for n in nodes if not (n["class"] or "").startswith(("Orange.", "orangecontrib."))]
    for el in root.findall("./node_properties/properties"):
        node_id = el.get("node_id")
        fmt = el.get("format")
        formats[fmt] = formats.get(fmt, 0) + 1
        text = el.text or ""
        strings: list[str] = []
        if fmt == "literal":
            try:
                value = ast.literal_eval(text)
            except (ValueError, SyntaxError):
                value = None
            _walk_literal(value, strings)
            if isinstance(value, dict):
                lib = value.get("scriptLibrary") or []
                idx = value.get("currentScriptIndex", 0)
                script = value.get("scriptText")
                if script is None and lib and 0 <= idx < len(lib):
                    script = lib[idx].get("script")
                if script:
                    scripts.append(
                        {
                            "node": f"{node_id}:{titles.get(node_id)}",
                            "chars": len(script),
                            "code": script if args.show_scripts else script[:400],
                        }
                    )
        elif fmt == "pickle":
            try:
                raw = base64.b64decode(text)
                strings = _strings_in_pickle(raw)
                globals_used = _pickle_globals(raw)
            except (ValueError, TypeError):
                strings, globals_used = [], ["<undecodable payload>"]
            pickle_refs.update(globals_used)
            odd = [g for g in globals_used if not g.startswith(_SAFE_PICKLE_MODULES)]
            if odd:
                suspicious.append({"node": f"{node_id}:{titles.get(node_id)}", "imports": odd})
        for s in strings:
            if _PATH_RE.search(s.strip()):
                candidate = Path(s)
                resolved = candidate if candidate.is_absolute() else path.parent / candidate
                files.append({"node": f"{node_id}:{titles.get(node_id)}", "path": s, "exists": resolved.exists()})
    # De-duplicate (RecentPath stores both abs_path and relpath).
    seen, uniq = set(), []
    for f in files:
        key = (f["node"], f["path"])
        if key not in seen:
            seen.add(key)
            uniq.append(f)
    return {
        "path": str(path),
        "title": root.get("title"),
        "description": root.get("description"),
        "node_count": len(nodes),
        "link_count": len(links),
        "nodes": nodes,
        "links": links,
        "property_formats": formats,
        "referenced_files": uniq,
        "python_scripts": scripts,
        "pickle_imports": sorted(pickle_refs),
        "suspicious_pickle_imports": suspicious,
        "non_orange_widgets": unknown_classes,
        "warnings": [
            w
            for w in (
                "Python Script nodes execute their code as soon as data reaches them, even when Orange "
                "discards unsafe (pickled) content; review the code before running."
                if scripts
                else None,
                "Pickled settings import modules outside Orange/Qt/numpy: do not load with --trust unless you know why."
                if suspicious
                else None,
                "Some widgets come from non-Orange packages; check that the add-on is legitimate."
                if unknown_classes
                else None,
            )
            if w
        ],
    }


# ---------------------------------------------------------------------------
# Spec loading
# ---------------------------------------------------------------------------


def load_spec(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise CliError(f"spec not found: {path}")
    if path.suffix.lower() == ".toml":
        import tomllib

        with open(path, "rb") as fh:
            spec = tomllib.load(fh)
    elif path.suffix.lower() == ".json":
        spec = json.loads(path.read_text(encoding="utf-8"))
    else:
        raise CliError("spec must be .toml or .json")
    if not isinstance(spec.get("nodes"), list) or not spec["nodes"]:
        raise CliError("spec needs a non-empty `nodes` list")
    for n in spec["nodes"]:
        unknown = set(n) - NODE_KEYS
        if "links" in unknown:
            raise CliError(
                f"node {n.get('id')!r} contains `links`: in TOML every key after a [[nodes]] header belongs to "
                "that node. Put `links = [...]` above the first [[nodes]], or use [[links]] tables."
            )
        if unknown:
            raise CliError(f"node {n.get('id')!r} has unknown keys {sorted(unknown)}; allowed: {sorted(NODE_KEYS)}")
        if "widget" not in n:
            raise CliError(f"node {n.get('id')!r} needs `widget`")
    ids = [n.get("id") for n in spec["nodes"]]
    if any(not isinstance(i, str) or not i for i in ids):
        raise CliError("every node needs a string `id`")
    if len(set(ids)) != len(ids):
        raise CliError(f"duplicate node ids: {sorted({i for i in ids if ids.count(i) > 1})}")
    links = []
    for raw in spec.get("links", []):
        if isinstance(raw, dict):
            link = {
                "from": raw.get("from"),
                "to": raw.get("to"),
                "source": raw.get("source_channel"),
                "sink": raw.get("sink_channel"),
            }
        elif isinstance(raw, (list, tuple)) and 2 <= len(raw) <= 4:
            padded = list(raw) + [None] * (4 - len(raw))
            link = {"from": padded[0], "to": padded[1], "source": padded[2], "sink": padded[3]}
        else:
            raise CliError(f"bad link {raw!r}: use [from, to] or [from, to, source_channel, sink_channel]")
        for end in ("from", "to"):
            if link[end] not in ids:
                raise CliError(f"link {raw!r} refers to unknown node {link[end]!r}")
        links.append(link)
    spec["_links"] = links
    return spec


def auto_layout(
    node_ids: list[str], links: list[dict[str, Any]], dx: float = 190.0, dy: float = 140.0
) -> dict[str, tuple[float, float]]:
    """Layered left-to-right layout: column = longest path from a source node."""
    parents: dict[str, list[str]] = {n: [] for n in node_ids}
    for link in links:
        parents[link["to"]].append(link["from"])
    depth: dict[str, int] = {}

    def visit(node: str, stack: set[str]) -> int:
        if node in depth:
            return depth[node]
        if node in stack:  # cycles are legal in Orange only via feedback; keep them on one column
            return 0
        stack.add(node)
        d = 0 if not parents[node] else 1 + max(visit(p, stack) for p in parents[node])
        stack.discard(node)
        depth[node] = d
        return d

    for n in node_ids:
        visit(n, set())
    children: dict[str, list[str]] = {n: [] for n in node_ids}
    for link in links:
        children[link["from"]].append(link["to"])
    # Pull side inputs (learners, preprocessors) right next to the widget they feed,
    # instead of stacking every source node in column 0.
    for n in node_ids:
        if not parents[n] and children[n]:
            depth[n] = max(depth[n], min(depth[c] for c in children[n]) - 1)
    columns: dict[int, list[str]] = {}
    for n in node_ids:
        columns.setdefault(depth[n], []).append(n)
    # One barycenter sweep: order each column by the mean row of its neighbours to cut crossings.
    row_of: dict[str, float] = {}
    for col in sorted(columns):
        members = columns[col]

        def key(n: str) -> float:
            ref = [row_of[p] for p in parents[n] if p in row_of]
            return sum(ref) / len(ref) if ref else float(node_ids.index(n))

        members.sort(key=key)
        for i, n in enumerate(members):
            row_of[n] = i - (len(members) - 1) / 2
    pos = {}
    for col, members in columns.items():
        for n in members:
            pos[n] = (col * dx, row_of[n] * dy)
    return pos


# ---------------------------------------------------------------------------
# Widget configuration
# ---------------------------------------------------------------------------


def _commit(widget: Any) -> str | None:
    for name in ("commit", "unconditional_commit", "apply", "send_data"):
        attr = getattr(widget, name, None)
        if attr is None:
            continue
        now = getattr(attr, "now", None)
        if callable(now):
            now()
            return f"{name}.now"
        if callable(attr):
            attr()
            return name
    return None


def _coerce_setting(owner_cls: type, key: str, current: Any, value: Any) -> Any:
    """Map friendly spec values onto what the widget stores (named int constants, tuples)."""
    if isinstance(value, str) and isinstance(current, int) and not isinstance(current, bool):
        name = RESAMPLING_ALIASES.get(value.lower(), value) if key == "resampling" else value
        const = getattr(owner_cls, name, None)
        if isinstance(const, int) and not isinstance(const, bool):
            return const
        raise CliError(f"{owner_cls.__name__}.{key} expects an int; {value!r} is not a known constant")
    if isinstance(current, tuple) and isinstance(value, list):
        return tuple(value)
    return value


def initial_properties(desc: Any, settings: dict[str, Any]) -> dict[str, Any]:
    """Build node.properties so the widget is *constructed* with these settings.

    This is exactly how Orange restores a saved .ows. Setting attributes after
    construction is not equivalent: widgets such as Preprocess Text build their
    internal pipeline in __init__ and ignore later attribute changes.
    """
    from orangecanvas.utils import name_lookup
    from orangewidget.settings import ContextSetting, SettingProvider

    cls = name_lookup(desc.qualified_name)
    provider = SettingProvider(cls)
    props: dict[str, Any] = {}
    for key, value in settings.items():
        head, _, rest = key.partition(".")
        if rest and head in provider.providers:
            sub = provider.providers[head]
            if rest not in sub.settings:
                raise CliError(f"{desc.name}: {head} has no setting {rest!r}")
            props.setdefault(head, {})[rest] = _coerce_setting(
                sub.provider_class, rest, sub.settings[rest].default, value
            )
            continue
        if key not in provider.settings:
            raise CliError(f'{desc.name} has no setting {key!r}; run `describe "{desc.name}"` to list settings')
        setting = provider.settings[key]
        if isinstance(setting, ContextSetting):
            raise CliError(
                f"{desc.name}.{key} is a context setting (depends on the input columns); "
                "use `roles` / `conditions` or `settings_after_data` instead"
            )
        props[key] = _coerce_setting(cls, key, setting.default, value)
    props["__version__"] = getattr(cls, "settings_version", 1)
    return props


def _variable_or_value(widget: Any, current: Any, value: Any) -> Any:
    """Column-valued settings (plot axes, colour, group-by) hold Variable objects, not names."""
    from Orange.data import Variable

    domain = None
    for attr in ("data", "dataset", "corpus", "input_data", "_data"):  # widgets name their input differently
        domain = getattr(getattr(widget, attr, None), "domain", None)
        if domain is not None:
            break
    if isinstance(value, str) and domain is not None and (current is None or isinstance(current, Variable)):
        if value in domain:
            return domain[value]
        if isinstance(current, Variable):
            raise CliError(
                f"column {value!r} not in the widget's input; available: "
                f"{[v.name for v in domain.variables + domain.metas][:30]}"
            )
    return value


def _fire_control_callbacks(target: Any, leaf: str, key: str) -> None:
    """Run what a user edit of this control would run (e.g. Test and Score re-scoring on a new target).

    Setting the attribute only updates the control; the widget's `callback=` hooks are
    FunctionCallback objects reachable through the control's call-front `opposite` links.
    """
    from orangewidget.gui import FunctionCallback

    for front in getattr(target, "controlled_attributes", {}).get(leaf, ()):
        opposite = getattr(front, "opposite", None) or ()
        for cb in opposite if isinstance(opposite, tuple) else (opposite,):
            if isinstance(cb, FunctionCallback):
                try:
                    cb(None)
                except Exception as exc:  # a callback may need data that has not arrived yet
                    log(f"callback for {key} failed: {type(exc).__name__}: {exc}")


def apply_settings(widget: Any, settings: dict[str, Any]) -> dict[str, Any]:
    applied = {}
    for key, value in settings.items():
        target = widget
        parts = key.split(".")
        for part in parts[:-1]:
            target = getattr(target, part)
        leaf = parts[-1]
        if not hasattr(target, leaf):
            raise CliError(f"{type(widget).__name__} has no setting {key!r}; run `describe` to list settings")
        current = getattr(target, leaf)
        coerced = _variable_or_value(widget, current, value)
        if coerced is value:
            coerced = _coerce_setting(type(target), leaf, current, value)
        setattr(target, leaf, coerced)
        _fire_control_callbacks(target, leaf, key)
        applied[key] = coerced.name if hasattr(coerced, "is_primitive") else coerced
    return applied


def set_file(widget: Any, file_path: Path) -> None:
    if not file_path.is_file():
        raise CliError(f"data file not found: {file_path}")
    if hasattr(widget, "add_path"):
        widget.add_path(str(file_path))
    if hasattr(widget, "LOCAL_FILE"):
        widget.source = widget.LOCAL_FILE
    if hasattr(widget, "load_data"):
        widget.load_data()
    elif hasattr(widget, "open_file"):
        widget.open_file(str(file_path))


def builtin_dataset(name: str) -> Path:
    """Path of a dataset shipped inside the Orange package (iris, titanic, heart_disease, ...)."""
    import Orange

    folder = Path(Orange.__file__).parent / "datasets"
    for candidate in (folder / name, folder / f"{name}.tab"):
        if candidate.is_file():
            return candidate
    available = sorted(p.stem for p in folder.glob("*.tab"))
    raise CliError(f"no built-in dataset {name!r}; available: {available}")


def set_script(widget: Any, script: str, name: str | None) -> None:
    if not hasattr(widget, "libraryList"):
        raise CliError(f"{type(widget).__name__} is not a Python Script widget")
    idx = widget.selectedScriptIndex() or 0
    item = widget.libraryList[idx]
    item.script = script
    if name:
        item.name = name
    widget.text.setPlainText(script)
    widget.commitChangesToLibrary()


def apply_roles(widget: Any, roles: dict[str, Any]) -> dict[str, Any]:
    """Select Columns: assign target / meta / ignored columns once data has arrived."""
    data = getattr(widget, "data", None)
    if data is None:
        raise CliError("Select Columns has no input data; check the upstream link")
    all_vars = list(data.domain.variables) + list(data.domain.metas)
    by_name = {v.name: v for v in all_vars}

    def pick(key: str) -> list[Any]:
        names = roles.get(key) or []
        if isinstance(names, str):
            names = [names]
        missing = [n for n in names if n not in by_name]
        if missing:
            raise CliError(f"Select Columns `{key}` has unknown columns {missing}; available: {list(by_name)[:30]}")
        return [by_name[n] for n in names]

    target = pick("target")
    metas = pick("metas")
    ignore = pick("ignore")
    taken = {v.name for v in target + metas + ignore}
    if roles.get("features"):
        features = [v for v in pick("features") if v.name not in taken]
        leftover = [v for v in all_vars if v.name not in taken and v not in features]
        ignore = ignore + leftover
    else:
        features = [v for v in all_vars if v.name not in taken]
    widget.class_attrs[:] = target
    widget.meta_attrs[:] = metas
    widget.used_attrs[:] = features
    widget.available_attrs[:] = ignore
    widget.update_domain_role_hints()
    _commit(widget)
    return {
        "target": [v.name for v in target],
        "metas": [v.name for v in metas],
        "features": len(features),
        "ignored": [v.name for v in ignore],
    }


def apply_conditions(widget: Any, conditions: list[Any]) -> list[str]:
    """Select Rows: replace all filter rows with [column, operator, value(s)] triples."""
    from Orange.data import ContinuousVariable, DiscreteVariable, StringVariable

    data = getattr(widget, "data", None)
    if data is None:
        raise CliError("Select Rows has no input data; check the upstream link")
    domain = data.domain
    widget.remove_all()
    described = []
    for cond in conditions:
        if not isinstance(cond, (list, tuple)) or len(cond) < 2:
            raise CliError(f"bad condition {cond!r}: use [column, operator, value] or [column, 'defined']")
        name, op = cond[0], str(cond[1]).lower()
        values = list(cond[2:])
        if len(values) == 1 and isinstance(values[0], (list, tuple)):
            values = list(values[0])
        if name not in domain:
            raise CliError(f"Select Rows: unknown column {name!r}")
        var = domain[name]
        if isinstance(var, ContinuousVariable):
            table, cvals = CONTINUOUS_OPS, [str(v) for v in values]
        elif isinstance(var, DiscreteVariable):
            table = DISCRETE_OPS
            unknown = [v for v in values if str(v) not in var.values]
            if unknown:
                raise CliError(f"Select Rows: {name!r} has no values {unknown}; values are {list(var.values)}")
            cvals = tuple(var.values.index(str(v)) + 1 for v in values) or (0,)
        elif isinstance(var, StringVariable):
            table, cvals = STRING_OPS, [str(v) for v in values]
        else:
            raise CliError(f"Select Rows: unsupported column type for {name!r}")
        if op not in table:
            raise CliError(f"Select Rows: operator {op!r} not valid for {name!r}; use one of {list(table)}")
        widget.add_row(var, table[op], cvals)
        described.append(f"{name} {op} {', '.join(map(str, values))}".strip())
    widget.conditions_changed()
    _commit(widget)
    return described


# ---------------------------------------------------------------------------
# Scheme session (build / run)
# ---------------------------------------------------------------------------


class Session:
    def __init__(self, rt: Runtime, basedir: Path) -> None:
        from orangewidget.workflow.widgetsscheme import WidgetsScheme

        self.rt = rt
        from orangecanvas.scheme.widgetmanager import WidgetManager

        self.scheme = WidgetsScheme()
        # Default policy is OnDemand: widgets that nobody "opens" never get created,
        # so their inputs stay pending forever in a headless session.
        self.scheme.widget_manager.set_creation_policy(WidgetManager.Immediate)
        self.scheme.set_runtime_env("basedir", str(basedir))
        self.basedir = basedir
        self.ids: dict[str, Any] = {}
        self._editor = None

    # -- loading -----------------------------------------------------------
    def load(self, ows: Path, trust: bool) -> dict[str, Any]:
        """Load like Orange Desktop does: pickled settings are restored only from trusted files.

        A file is trusted when Orange already trusts it (the user saved it, or `build` produced
        it on this machine) or when the caller passes trust=True after reviewing `inspect`.
        """
        from orangecanvas.scheme.readwrite import PickleFallback, scheme_load

        trusted = trust or is_trusted(ows)
        policy = PickleFallback.UNRESTRICTED if trusted else PickleFallback.RESTRICTED
        dropped: list[str] = []

        def on_error(exc: Exception) -> None:
            node = getattr(exc, "node", None)
            if node is not None and type(exc).__name__ in ("UnsupportedPickleFormatError", "UnsafeUnpicklingError"):
                dropped.append(node.title)
                return
            raise exc

        xml_ids = [el.get("id") for el in ET.parse(ows).getroot().findall("./nodes/node")]
        with open(ows, "rb") as fh:
            scheme_load(self.scheme, fh, registry=self.rt.registry, error_handler=on_error, pickle_fallback=policy)
        for xml_id, node in zip(xml_ids, self.scheme.nodes, strict=False):
            self.ids[str(xml_id)] = node
        reloaded = []
        for node in self.scheme.nodes:
            widget = self.scheme.widget_for_node(node)
            # File refuses to auto-load files over OWFile.SIZE_LIMIT (10 MB) when a workflow opens and waits
            # for the user to press Reload; a headless run has no user, so press it.
            too_big = getattr(getattr(widget, "Warning", None), "file_too_big", None)
            if too_big is not None and too_big.is_shown() and hasattr(widget, "load_data"):
                widget.load_data()
                reloaded.append(node.title)
        info: dict[str, Any] = {"trusted": trusted}
        if reloaded:
            info["reloaded_large_files"] = reloaded
            info["note"] = (
                "Orange Desktop will not auto-load these files (>10 MB) when the workflow opens; "
                "the user must press Reload in the File widget, or keep data files under 10 MB"
            )
        if dropped:
            info["settings_not_restored"] = dropped
            info["hint"] = (
                "these nodes store settings as pickle and the file is not trusted; review it with "
                "`inspect`, then rerun with --trust to restore them"
            )
        return info

    # -- building ----------------------------------------------------------
    def add_node(
        self,
        node_id: str,
        widget_name: str,
        title: str | None,
        position: tuple[float, float],
        settings: dict[str, Any] | None = None,
    ) -> Any:
        from orangecanvas.scheme import SchemeNode

        desc = self.rt.resolve_widget(widget_name)
        props = initial_properties(desc, settings) if settings else None
        node = SchemeNode(desc, title=title or desc.name, position=position, properties=props)
        self.scheme.add_node(node)
        self.ids[node_id] = node
        return node

    def connect(self, src_id: str, dst_id: str, source: str | None, sink: str | None) -> dict[str, str]:
        from orangecanvas.scheme.link import SchemeLink

        src, dst = self.ids[src_id], self.ids[dst_id]
        # Same ranking the canvas uses when you drag a link: free single inputs first,
        # then default channels. Explicit channels (weight < 0) only when named.
        proposals = sorted(self.scheme.propose_links(src, dst), key=lambda t: -t[2])
        if not proposals:
            raise CliError(
                f"no compatible channels {src.title!r} -> {dst.title!r}; outputs="
                f"{[c.name for c in src.output_channels()]} inputs={[c.name for c in dst.input_channels()]}"
            )

        def match(ch: Any, want: str | None) -> bool:
            return want is None or want.strip().lower() in (ch.name.lower(), getattr(ch, "id", "") or "")

        chosen = [(s, d, w) for s, d, w in proposals if match(s, source) and match(d, sink)]
        if source is None and sink is None:
            chosen = [c for c in chosen if c[2] >= 0]
        if not chosen:
            raise CliError(
                f"channels {source!r} -> {sink!r} not valid for {src.title!r} -> {dst.title!r}; "
                f"valid pairs: {[(s.name, d.name) for s, d, _ in proposals]}"
            )
        s_ch, d_ch, _weight = chosen[0]
        try:
            self.scheme.add_link(SchemeLink(src, s_ch, dst, d_ch))
        except Exception as exc:  # SchemeTopologyError, SinkChannelError, DuplicatedLinkError ...
            raise CliError(f"cannot link {src.title!r}.{s_ch.name} -> {dst.title!r}.{d_ch.name}: {exc}") from exc
        return {"from": src.title, "to": dst.title, "channel": f"{s_ch.name} -> {d_ch.name}"}

    def widget(self, node_id: str) -> Any:
        return self.scheme.widget_for_node(self.ids[node_id])

    def redeliver_inputs(self, node_id: str) -> None:
        node = self.ids[node_id]
        widget = self.scheme.widget_for_node(node)
        inputs = {
            getattr(sig, "name", None): sig
            for sig in vars(getattr(type(widget), "Inputs", object)).values()
            if hasattr(sig, "handler")
        }
        delivered = False
        for link in self.scheme.find_links(sink_node=node):
            sig = inputs.get(link.sink_channel.name)
            values = self.scheme.signal_manager.signals_on_link(link)
            if sig is None or not values or not getattr(sig, "single", True):
                continue  # multi-inputs take (index, value); leave those to the normal signal flow
            value = values[-1].value
            if hasattr(value, "value") and not hasattr(value, "domain"):
                value = value.value  # LazyValue
            getattr(widget, sig.handler)(value)
            delivered = True
        if delivered and hasattr(widget, "handleNewSignals"):
            widget.handleNewSignals()

    def save(self, out: Path) -> None:
        from orangecanvas.scheme.readwrite import scheme_to_ows_stream

        out.parent.mkdir(parents=True, exist_ok=True)
        self.scheme.sync_node_properties()
        with open(out, "wb") as fh:
            scheme_to_ows_stream(self.scheme, fh, pretty=True, pickle_fallback=True)

    # -- reporting ---------------------------------------------------------
    def node_report(self, node_id: str, sample_rows: int) -> dict[str, Any]:
        node = self.ids[node_id]
        widget = self.scheme.widget_for_node(node)
        rep: dict[str, Any] = {
            "id": node_id,
            "title": node.title,
            "widget": node.description.name,
            "messages": _messages(widget),
        }
        outputs = {}
        for link in self.scheme.find_links(source_node=node):
            sigs = self.scheme.signal_manager.signals_on_link(link)
            if sigs:
                outputs.setdefault(link.source_channel.name, _describe_value(sigs[-1].value, sample_rows))
        if outputs:
            rep["outputs"] = outputs
        rep.update(_widget_specific(widget, sample_rows))
        return rep

    def all_reports(self, sample_rows: int) -> list[dict[str, Any]]:
        return [self.node_report(nid, sample_rows) for nid in self.ids]

    # -- capture -----------------------------------------------------------
    def _canvas_editor(self) -> Any:
        if self._editor is None:
            from orangecanvas.document.schemeedit import SchemeEditWidget

            editor = SchemeEditWidget()
            editor.setRegistry(self.rt.registry)
            editor.setScheme(self.scheme)
            editor.resize(1600, 1000)
            self._editor = editor
        return self._editor

    def capture_canvas(self, out: Path, scale: float = 2.0) -> dict[str, Any]:
        from AnyQt.QtCore import QRectF
        from AnyQt.QtGui import QColor, QImage, QPainter

        editor = self._canvas_editor()
        editor.show()
        self.rt.pump(300)
        scene = editor.scene()
        scene.clearSelection()
        rect = scene.itemsBoundingRect().adjusted(-40, -40, 40, 40)
        if rect.isEmpty():
            rect = QRectF(0, 0, 800, 500)
        img = QImage(max(1, int(rect.width() * scale)), max(1, int(rect.height() * scale)), QImage.Format.Format_ARGB32)
        img.fill(QColor("white"))
        painter = QPainter(img)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        scene.render(painter, QRectF(img.rect()), rect)
        painter.end()
        out.parent.mkdir(parents=True, exist_ok=True)
        img.save(str(out))
        editor.hide()
        return {"canvas": str(out), "width": img.width(), "height": img.height()}

    def capture_widget(self, node_id: str, out: Path, width: int, height: int) -> str:
        widget = self.widget(node_id)
        widget.show()
        # Widgets restore their saved geometry on show(); size them afterwards or loaded
        # workflows keep whatever (often tiny offscreen) size was stored.
        widget.resize(width, height)
        # WebEngine-backed widgets (Word Cloud, Corpus Viewer) render asynchronously.
        has_web = any(type(c).__name__ in ("QWebEngineView", "WebviewWidget") for c in widget.findChildren(object))
        self.rt.pump(2500 if has_web else 500)
        if hasattr(widget, "on_cloud_pref_change"):
            # Word Cloud lays words out for the size it had when data arrived; redo it at capture size.
            widget.on_cloud_pref_change()
            self.rt.pump(2000)
        try:
            from orangewidget.widget import MessageOverlayWidget

            for bar in widget.findChildren(MessageOverlayWidget):
                bar.hide()
        except ImportError:
            pass
        self.rt.pump(60)
        out.parent.mkdir(parents=True, exist_ok=True)
        widget.grab().save(str(out))
        widget.hide()
        return str(out)

    def capture_all(self, out_dir: Path, width: int, height: int, only: list[str] | None) -> dict[str, Any]:
        result = self.capture_canvas(out_dir / "00_canvas.png")
        shots = []
        for i, (nid, node) in enumerate(self.ids.items(), start=1):
            if only and nid not in only and node.title not in only:
                continue
            fname = f"{i:02d}_{_slug(node.title)}.png"
            try:
                shots.append(
                    {"node": f"{nid}:{node.title}", "file": self.capture_widget(nid, out_dir / fname, width, height)}
                )
            except Exception as exc:
                shots.append({"node": f"{nid}:{node.title}", "error": f"{type(exc).__name__}: {exc}"})
        result["widgets"] = shots
        return result


def _check_only(session: Session, only: list[str] | None) -> None:
    if not only:
        return
    known = {nid for nid in session.ids} | {node.title for node in session.ids.values()}
    missing = [o for o in only if o not in known]
    if missing:
        raise CliError(
            f"--only: unknown nodes {missing}; use ids or titles: "
            f"{[f'{nid}:{n.title}' for nid, n in session.ids.items()]}"
        )


def _file_sha256(path: Path) -> str:
    import hashlib

    return hashlib.sha256(path.read_bytes()).hexdigest()


def _trust_manager() -> Any:
    from orangecanvas.application.utils.trustedworkflows import TrustedWorkflowsManager

    return TrustedWorkflowsManager()


def is_trusted(path: Path) -> bool:
    try:
        return _file_sha256(path) in _trust_manager().trusted_hashes()
    except ImportError:  # orange-canvas-core without the trust store (< 0.2.10)
        return True


def mark_trusted(path: Path) -> None:
    try:
        _trust_manager().add_trusted_hash(_file_sha256(path), path=str(path))
    except ImportError:
        pass


def _slug(text: str) -> str:
    cleaned = re.sub(r"[^\w\-. ]+", "_", text, flags=re.UNICODE).strip().replace(" ", "_")
    return re.sub(r"_+", "_", cleaned).strip("_") or "widget"


def _messages(widget: Any) -> list[str]:
    msgs = []
    for group in getattr(widget, "message_groups", ()):
        sev = {1: "info", 2: "warning", 3: "error"}.get(int(getattr(group, "severity", 0)), "info")
        for msg in getattr(group, "active", ()):
            msgs.append(f"{sev}: {msg.formatted}")
    return msgs


def _describe_value(val: Any, sample_rows: int) -> Any:
    if hasattr(val, "value") and not hasattr(val, "domain"):
        try:
            val = val.value  # LazyValue
        except Exception:
            pass
    if val is None:
        return None
    if hasattr(val, "domain") and hasattr(val, "__len__"):
        return _summarize_table(val, sample_rows)
    if hasattr(val, "actual") and hasattr(val, "predicted"):
        return {"type": "Results", "rows": len(val.actual), "models": len(val.predicted)}
    if hasattr(val, "shape") and type(val).__name__ == "DistMatrix":
        return {"type": "DistMatrix", "shape": list(val.shape)}
    name = getattr(val, "name", None)
    return {"type": type(val).__name__, **({"name": str(name)} if name else {})}


def _summarize_table(table: Any, sample_rows: int) -> dict[str, Any]:
    dom = table.domain
    summary: dict[str, Any] = {
        "type": type(table).__name__,
        "rows": len(table),
        "features": len(dom.attributes),
        "target": [c.name for c in dom.class_vars],
        "metas": [m.name for m in dom.metas][:20],
        "feature_names": [a.name for a in dom.attributes][:40],
    }
    if dom.class_var is not None and dom.class_var.is_discrete and len(table):
        col = table.get_column(dom.class_var)
        summary["target_counts"] = {v: int((col == i).sum()) for i, v in enumerate(dom.class_var.values)}
    if sample_rows:
        cols = list(dom.class_vars) + list(dom.metas[:3]) + list(dom.attributes[:6])
        summary["sample"] = [{v.name: _cell(table[i, v]) for v in cols} for i in range(min(sample_rows, len(table)))]
    return summary


def _cell(value: Any) -> Any:
    raw = getattr(value, "value", value)
    if isinstance(raw, float):
        return None if raw != raw else round(raw, 6)
    return str(raw) if not isinstance(raw, (int, str)) else raw


def _table_view(view: Any) -> dict[str, Any]:
    from AnyQt.QtCore import Qt

    model = view.model() if callable(getattr(view, "model", None)) else view.model
    headers = [model.headerData(c, Qt.Orientation.Horizontal) for c in range(model.columnCount())]
    rows = []
    for r in range(model.rowCount()):
        rows.append({str(headers[c]): model.index(r, c).data() for c in range(model.columnCount())})
    return {"headers": [str(h) for h in headers], "rows": rows}


def _widget_specific(widget: Any, sample_rows: int) -> dict[str, Any]:
    cls = type(widget).__name__
    out: dict[str, Any] = {}
    try:
        if cls in ("OWTestAndScore", "OWPredictions") and getattr(widget, "score_table", None) is not None:
            out["scores"] = _table_view(widget.score_table.view)["rows"]
        if cls == "OWConfusionMatrix" and getattr(widget, "results", None) is not None:
            from Orange.widgets.evaluate.owconfusionmatrix import confusion_matrix

            classes = list(widget.data.domain.class_var.values)
            out["confusion_matrices"] = {
                str(name): {
                    "classes": classes,
                    "matrix(rows=actual, cols=predicted)": confusion_matrix(widget.results, i).tolist(),
                }
                for i, name in enumerate(widget.learners)
            }
        if cls == "OWPythonScript" and hasattr(widget, "console"):
            text = widget.console.toPlainText() if hasattr(widget.console, "toPlainText") else ""
            out["console_tail"] = text[-3000:]
        if cls == "OWKMeans":
            if getattr(widget, "optimize_k", False):
                row = widget.selected_row()
                out["k"] = widget.k_from + row if row is not None else None
                out["silhouette_by_k"] = {
                    str(k): (round(float(v.silhouette), 4) if hasattr(v, "silhouette") else str(v))
                    for k, v in sorted(getattr(widget, "clusterings", {}).items())
                }
            else:
                out["k"] = getattr(widget, "k", None)
    except Exception as exc:
        out["summary_error"] = f"{type(exc).__name__}: {exc}"
    try:
        widget.create_report_html()
        html = getattr(widget, "report_html", "") or ""
        text = re.sub(r"<style.*?</style>|<script.*?</script>", " ", html, flags=re.S)
        text = re.sub(r"<img[^>]*>", "[image]", text)
        text = re.sub(r"<br\s*/?>|</(p|tr|h\d|li|table)>", "\n", text)
        text = re.sub(r"<[^>]+>", " ", text)
        text = re.sub(r"[ \t\r\f\v]+", " ", text)
        text = re.sub(r"\n\s*\n+", "\n", text).strip()
        if text:
            out["report"] = text[:2000]
    except Exception:
        pass  # many widgets cannot report before they have data
    return out


# ---------------------------------------------------------------------------
# build / run / gui
# ---------------------------------------------------------------------------


def cmd_build(args: argparse.Namespace) -> dict[str, Any]:
    spec_path = Path(args.spec).expanduser().resolve()
    spec = load_spec(spec_path)
    out = Path(args.output).expanduser().resolve() if args.output else spec_path.with_suffix(".ows")
    if out.suffix.lower() != ".ows":
        raise CliError("output must end with .ows")
    spec_dir = spec_path.parent
    # Paths in the .ows are stored relative to the workflow's folder, so data next to
    # the .ows travels with it (zip the folder and it still opens on another machine).
    rt = Runtime()
    session = Session(rt, out.parent)
    session.scheme.title = spec.get("title", "")
    session.scheme.description = spec.get("description", "")

    node_ids = [n["id"] for n in spec["nodes"]]
    layout = auto_layout(node_ids, spec["_links"], spec.get("dx", 190.0), spec.get("dy", 140.0))
    steps: list[dict[str, Any]] = []
    for n in spec["nodes"]:
        position = tuple(n["position"]) if n.get("position") else layout[n["id"]]
        node = session.add_node(n["id"], n["widget"], n.get("title"), position, n.get("settings"))
        widget = session.widget(n["id"])
        step: dict[str, Any] = {"id": n["id"], "title": node.title}
        if n.get("settings"):
            step["settings"] = {k: v for k, v in (node.properties or {}).items() if k != "__version__"}
        script = n.get("script")
        if n.get("script_file"):
            script = (spec_dir / n["script_file"]).read_text(encoding="utf-8")
        if script is not None:
            set_script(widget, script, n.get("script_name") or node.title)
            step["script_chars"] = len(script)
        if n.get("file"):
            set_file(widget, (spec_dir / n["file"]).resolve())
            step["file"] = n["file"]
        elif n.get("dataset"):
            set_file(widget, builtin_dataset(n["dataset"]))
            step["dataset"] = n["dataset"]
        steps.append(step)

    wired = [session.connect(lk["from"], lk["to"], lk["source"], lk["sink"]) for lk in spec["_links"]]
    _check_only(session, args.only)
    settled = rt.wait_idle(session.scheme, args.timeout)

    # Context settings only make sense once the upstream table is known.
    for n in spec["nodes"]:
        widget = session.widget(n["id"])
        step = next(s for s in steps if s["id"] == n["id"])
        if n.get("roles"):
            step["roles"] = apply_roles(widget, n["roles"])
            settled = rt.wait_idle(session.scheme, args.timeout)
        if n.get("conditions"):
            step["conditions"] = apply_conditions(widget, n["conditions"])
            settled = rt.wait_idle(session.scheme, args.timeout)
        if n.get("settings_after_data"):
            step["settings_after_data"] = apply_settings(widget, n["settings_after_data"])
            # Many widgets only react to these values through their own views (e.g. Box Plot's variable
            # lists). Re-delivering the input makes the widget store them in its context and rebuild from
            # it - the same state a user's clicks would leave behind - without per-widget code.
            session.redeliver_inputs(n["id"])
            _commit(widget)
            settled = rt.wait_idle(session.scheme, args.timeout)
        # Python Script re-runs on every new input; only a source script needs an explicit run.
        has_input = any(lk["to"] == n["id"] for lk in spec["_links"])
        if (n.get("script") is not None or n.get("script_file")) and not has_input:
            widget.commit()
            settled = rt.wait_idle(session.scheme, args.timeout)

    session.save(out)
    result: dict[str, Any] = {"ows": str(out), "settled": settled, "nodes": steps, "links": wired}
    if not args.no_trust:
        # Orange Desktop auto-trusts workflows the user saves; a build on this machine is the same act.
        mark_trusted(out)
        result["trusted_locally"] = True
    # Report from a fresh load of the saved file, not from the construction session: during
    # construction some widgets saw data before `roles`/`conditions` were applied and may keep
    # stale caches (k-Means did). A fresh load is exactly what the user gets in Orange Desktop.
    spec_ids = list(session.ids)
    session.scheme.clear()
    rt.pump(200)
    session = Session(rt, out.parent)
    session.load(out, trust=True)
    session.ids = dict(zip(spec_ids, session.ids.values(), strict=True))
    result["settled"] = rt.wait_idle(session.scheme, args.timeout)
    if args.capture:
        result["capture"] = session.capture_all(
            Path(args.capture).expanduser().resolve(), args.width, args.height, args.only
        )
    result["widgets"] = [
        r
        for r in session.all_reports(args.sample_rows)
        if not args.only or r["id"] in args.only or r["title"] in args.only
    ]
    result["problems"] = [
        f"{r['title']}: {m}" for r in result["widgets"] for m in r["messages"] if m.startswith(("error", "warning"))
    ]
    return result


def cmd_run(args: argparse.Namespace) -> dict[str, Any]:
    ows = Path(args.ows).expanduser().resolve()
    if not ows.is_file():
        raise CliError(f"file not found: {ows}")
    rt = Runtime()
    if not args.trust and not is_trusted(ows):
        audit = cmd_inspect(argparse.Namespace(ows=str(ows), show_scripts=False))
        if audit["python_scripts"] or audit["suspicious_pickle_imports"]:
            raise CliError(
                f"{ows.name} is not trusted on this machine and contains "
                f"{len(audit['python_scripts'])} Python Script node(s) that would execute on load"
                + (" and suspicious pickled imports" if audit["suspicious_pickle_imports"] else "")
                + ". Review `inspect --show-scripts` first; rerun with --trust only if the code is safe."
            )
    session = Session(rt, Path(args.basedir).expanduser().resolve() if args.basedir else ows.parent)
    load_info = session.load(ows, args.trust)
    _check_only(session, args.only)
    settled = rt.wait_idle(session.scheme, args.timeout)
    result: dict[str, Any] = {"ows": str(ows), "settled": settled, "title": session.scheme.title, **load_info}
    if args.capture:
        result["capture"] = session.capture_all(
            Path(args.capture).expanduser().resolve(), args.width, args.height, args.only
        )
    reports = session.all_reports(args.sample_rows)
    if args.only:
        reports = [r for r in reports if r["id"] in args.only or r["title"] in args.only]
    result["widgets"] = reports
    result["problems"] = [
        f"{r['title']}: {m}" for r in reports for m in r["messages"] if m.startswith(("error", "warning"))
    ]
    return result


def cmd_gui(args: argparse.Namespace) -> dict[str, Any]:
    cmd = [sys.executable, "-m", "Orange.canvas"]
    if args.ows:
        ows = Path(args.ows).expanduser().resolve()
        if not ows.is_file():
            raise CliError(f"file not found: {ows}")
        cmd.append(str(ows))
    env = {k: v for k, v in os.environ.items() if k != "QT_QPA_PLATFORM"}
    kwargs: dict[str, Any] = {"env": env, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    proc = subprocess.Popen(cmd, **kwargs)
    return {"launched": True, "pid": proc.pid, "command": cmd}


# ---------------------------------------------------------------------------
# entry point
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="orange3_cli", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("doctor", help="check the Orange installation of the running interpreter")
    sub.add_parser("locate", help="find interpreters that can run Orange (official installer, conda, current)")

    w = sub.add_parser("widgets", help="list/search registered widgets")
    w.add_argument("--search", "-s", help="keyword in name/description/keywords")
    w.add_argument("--category", "-c", help="category substring, e.g. Model, Evaluate, Text Mining")

    d = sub.add_parser("describe", help="channels and settings of one widget")
    d.add_argument("widget", help="widget name (e.g. 'Test and Score') or qualified name")

    i = sub.add_parser("inspect", help="static, safe audit of an .ows file")
    i.add_argument("ows")
    i.add_argument("--show-scripts", action="store_true", help="print full Python Script code")

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--timeout", type=float, default=180.0, help="seconds to wait for widgets to settle")
    common.add_argument("--capture", metavar="DIR", help="save canvas + widget screenshots into DIR")
    common.add_argument("--width", type=int, default=1200, help="widget screenshot width")
    common.add_argument("--height", type=int, default=800, help="widget screenshot height")
    common.add_argument("--sample-rows", type=int, default=3, help="sample rows per table in the report")
    common.add_argument("--only", nargs="+", help="node ids or titles to report/capture (canvas is always captured)")

    b = sub.add_parser("build", parents=[common], help="spec (.toml/.json) -> .ows, run and report")
    b.add_argument("spec")
    b.add_argument("-o", "--output", help="output .ows (default: spec name with .ows)")
    b.add_argument(
        "--no-trust", action="store_true", help="do not register the new .ows in Orange's trusted-workflow list"
    )

    r = sub.add_parser("run", parents=[common], help="run an .ows headlessly and report each widget")
    r.add_argument("ows")
    r.add_argument("--basedir", help="resolve relative data paths against this folder (default: .ows folder)")
    r.add_argument(
        "--trust",
        action="store_true",
        help="restore pickled settings even if Orange does not trust this file yet (inspect it first)",
    )

    g = sub.add_parser("gui", help="open the Orange desktop app (optionally with an .ows)")
    g.add_argument("ows", nargs="?")
    return p


COMMANDS = {
    "doctor": cmd_doctor,
    "locate": cmd_locate,
    "widgets": cmd_widgets,
    "describe": cmd_describe,
    "inspect": cmd_inspect,
    "build": cmd_build,
    "run": cmd_run,
    "gui": cmd_gui,
}


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    args = build_parser().parse_args(argv)
    try:
        emit(COMMANDS[args.command](args))
        return 0
    except CliError as exc:
        emit({"error": str(exc)})
        return 2
    except ModuleNotFoundError as exc:
        emit({"error": f"{exc}", "hint": install_hint()})
        return 3


if __name__ == "__main__":
    sys.exit(main())
