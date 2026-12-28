# Installing Orange for this skill

The CLI needs a Python where `import Orange` and a Qt binding (PyQt6 or PyQt5, with WebEngine for
text widgets) work. `orange3_cli.py locate` finds such interpreters; `doctor` checks the current one.

## Contents
- Which way to install
- Option A: official installer
- Option B: uv tool (persistent env)
- Option C: uv run (zero-install, temporary)
- Option D: pip / conda into an existing environment
- Add-ons
- Troubleshooting

## Which way to install

| | Official installer | `uv tool install` | `uv run --with` | pip / conda |
|---|---|---|---|---|
| Who | non-developers, Windows/macOS | developers, agents | one-off checks | people with an existing data env |
| GUI launcher | Start menu / Applications | `orange-canvas` | no (env is temporary) | `python -m Orange.canvas` |
| Add-ons | Options → Add-ons (GUI) | `uv tool install ... --with orange3-text` | `--with orange3-text` | `pip install orange3-text` |
| Size | ~1 GB (bundled Python) | ~1.3 GB with Text | cached in uv | depends |
| Agent can drive it | yes, via the bundled Python (`locate`) | yes | yes | yes |
| Risk | none | needs uv | none | Qt conflicts with other GUI libs in the same env |

Recommendation: classmates install the official app (they will use the GUI anyway, and one
install serves both the human and the agent). Developers use `uv tool install`. Avoid mixing
Orange into a busy data-science env: Orange pins scikit-learn/numpy ranges and pulls a full Qt.

Orange's pieces on PyPI: `orange3` (library + widgets), `orange-canvas-core` (canvas framework),
`orange-widget-base` (widget framework) — installed together by `orange3`. Qt is deliberately
*not* a dependency, so pip/uv installs must add `PyQt6` + `PyQt6-WebEngine` (or PyQt5 +
PyQtWebEngine). `import Orange` alone (no Qt) is enough for scripting with `Orange.data` /
`Orange.classification`, but not for `.ows`, widgets or screenshots.

## Option A: official installer

Download from https://orangedatamining.com/download/ (unmodified mirror: file names and
checksums in https://llmpool.net/down/orange/README.txt and `.../SHA256SUMS`; download URL =
`https://llmpool.net/down/orange/<file name>`):
- Windows: `Orange3-<ver>-x86_64.exe` (installer) or the `.zip` portable build.
- macOS: the `arm64` dmg for Apple Silicon, `x86_64` for Intel. Drag Orange to Applications.

Then `python3 scripts/orange3_cli.py locate` (any Python ≥ 3.8 can run `locate`) reports the
bundled interpreter. Use it as `$PY`. Where the installers put it:

- macOS: `/Applications/Orange.app/Contents/MacOS/python`
- Windows: `<install folder>\python.exe`; the folder is recorded in the registry at
  `HKCU\Software\Orange\InstallDir` (or `HKLM\...` for all-users installs), usually
  `%LOCALAPPDATA%\Programs\Orange` or `C:\Program Files\Orange`.

On Windows without any system Python, call the CLI with that `python.exe` directly:
`& "$env:LOCALAPPDATA\Programs\Orange\python.exe" scripts\orange3_cli.py doctor`.

## Option B: uv tool (persistent env)

```bash
uv tool install orange3 --with PyQt6 --with PyQt6-WebEngine --with orange3-text
# GUI:      orange-canvas
# Python:   $(uv tool dir)/orange3/bin/python        (Windows: ...\orange3\Scripts\python.exe)
```

Add more add-ons later by re-running with extra `--with` (e.g. `--with orange3-explain`) and
`--force`. `locate` finds this env automatically.

## Option C: uv run (zero-install, temporary)

The CLI has inline script metadata (PEP 723), so

```bash
uv run --with orange3-text scripts/orange3_cli.py doctor
```

builds a cached environment on first use. Good for `build`/`run`/`inspect`; do not use it for
`gui`, because the environment is removed when the command ends.

## Option D: pip / conda

```bash
python -m pip install orange3 PyQt6 PyQt6-WebEngine orange3-text
# or
conda create -n orange3 -c conda-forge orange3 orange3-text
```

## Add-ons

| Package | Gives |
|---|---|
| Orange3-Text | Corpus, Preprocess Text, Bag of Words, Word Cloud, Topic Modelling, Document Embedding, Sentiment |
| Orange3-Explain | Explain Model (SHAP), Feature Importance, ICE |
| Orange3-Timeseries | ARIMA, VAR, seasonal decomposition |
| Orange3-Associate | Frequent Itemsets, Association Rules |

Extra Python packages for Python Script widgets (e.g. `jieba` for Chinese segmentation) go into the
same environment: in the official app via Options → Add-ons → "Add more…" (type the PyPI name), in
uv via `--with jieba`.

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `doctor`: `qt_error` | Qt binding missing → install PyQt6 + PyQt6-WebEngine into the same env |
| `webengine: false` | Word Cloud / Corpus Viewer screenshots blank → add PyQt6-WebEngine |
| Text Mining widgets missing from `widgets` | Orange3-Text not installed in *this* interpreter |
| macOS "Orange is damaged / can't be opened" | right-click → Open once, or allow in System Settings → Privacy & Security |
| Windows console shows garbled Chinese | the CLI forces UTF-8 output; if piping into another tool, set `PYTHONIOENCODING=utf-8` |
| First `widgets`/`build` takes ~30 s | widget registry discovery; cached afterwards |
