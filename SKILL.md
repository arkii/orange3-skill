---
name: orange3
description: >-
  Build, run and screenshot real Orange Data Mining (Orange3) workflows from the command line
  via scripts/orange3_cli.py: turn a TOML spec into an .ows that opens in Orange Desktop, run any
  .ows headlessly and read every widget's results as JSON (Test and Score metrics, confusion
  matrices, k-Means silhouettes, word clouds, Python Script output), export the canvas
  (组件连线图) and widget screenshots, audit untrusted .ows files safely, find or install Orange.
  Use this whenever the user mentions Orange, Orange3, Orange Data Mining, 橙子软件, .ows files,
  Orange 组件/小部件/工作流/连线图/截图, or a course or homework that asks for "用 Orange 完成"
  classification, clustering (k-Means, RFM 客户分群), text mining (词云, 词袋, TF-IDF,
  Word2Vec, BERT) or model evaluation (精确率, 召回率, AUC, 混淆矩阵) — even if they only say
  "做个 Orange 流程" or "帮我截 Orange 的图". Not for plain pandas/sklearn analysis that never
  needs an Orange workflow.
---

# Orange3 workflows for agents

Orange is a GUI tool: analyses live in a canvas of widgets wired together, saved as `.ows`.
An agent cannot click, so `scripts/orange3_cli.py` drives Orange's own engine instead. It builds
genuine workflows (the same scheme objects the desktop app uses), runs them headlessly, and
reports what every widget produced. Results come from Orange itself, not from a re-implementation,
which is what matters when a teacher or reviewer asks for "the Orange workflow and screenshots".

Every command prints one JSON document on stdout (logs go to stderr), so read the JSON rather
than guessing.

## 0. Find an interpreter that has Orange

The CLI must run inside a Python that can `import Orange`. Find one first:

```bash
python3 scripts/orange3_cli.py locate        # needs no Orange; probes installer / uv / conda envs
```

Use `recommended` from the output as `$PY` for every later command. If nothing is usable,
install Orange — read `references/install.md` and pick with the user:

| Situation | Choice |
|---|---|
| Classmate / non-developer, wants to click around in Orange too | Official installer from orangedatamining.com (bundled Python; `locate` finds it) |
| Developer or agent machine, wants one persistent env + `orange-canvas` launcher | `uv tool install orange3 --with PyQt6 --with PyQt6-WebEngine --with orange3-text` |
| Quick one-off without installing anything | `uv run --with orange3-text scripts/orange3_cli.py ...` (inline deps; env is temporary, so don't use it for `gui`) |

Then `$PY scripts/orange3_cli.py doctor` confirms Orange, Qt and add-ons (Text Mining needs `Orange3-Text`).

## 1. Build a workflow (the main loop)

1. **Know the data first.** Column names, which column is the target, which are ids/time.
   Read the CSV header (pandas or `head`), and decide roles before writing the spec.
2. **Write a spec** (`workflow.toml`): nodes = widgets with settings, links = wires.
   Full format: `references/spec-format.md`. Widget names, channels and settings for common
   analyses: `references/widgets.md`. Unsure about a widget? `$PY scripts/orange3_cli.py describe "Test and Score"`.
3. **Build, run and capture in one go:**
   ```bash
   $PY scripts/orange3_cli.py build workflow.toml -o out/workflow.ows --capture out/shots
   ```
4. **Read the JSON before claiming success.** Require `settled: true` and an empty `problems`
   list; then check each widget's `outputs` row counts, `target_counts`, `scores`,
   `confusion_matrices`, `console_tail` (Python Script prints) and `report`. A widget that
   received nothing shows no `outputs` — that usually means a wrong channel or column name.
5. **Look at `out/shots/00_canvas.png`** (the 组件连线图). If wires cross badly, give nodes
   explicit `position = [x, y]` and rebuild. Widget screenshots are `NN_<title>.png`.
6. **Hand over.** Keep the data file next to the `.ows` (paths are stored relative to it, so the
   folder can be zipped and opened elsewhere). Open it for the user with
   `$PY scripts/orange3_cli.py gui out/workflow.ows`.

Iterate on the spec, not on the `.ows`: the spec is readable, diffable and rebuildable.

## 2. Run or check an existing .ows

```bash
$PY scripts/orange3_cli.py inspect someone.ows          # static: nodes, links, files, Python code; never unpickles
$PY scripts/orange3_cli.py run someone.ows --capture shots [--only 6 "Test and Score"]
```

`.ows` files can carry two kinds of code: Python Script widgets (stored as plain text and executed
as soon as data reaches them — Orange's "Discard Unsafe Content" does not stop them) and pickled
settings (Orange 3.41+ restores these only from *trusted* files). So:

- `inspect` reports `python_scripts`, `pickle_imports`, `suspicious_pickle_imports` (pickles that
  would import anything outside Orange/Qt/numpy) and `non_orange_widgets`. Read it first and
  summarise the scripts for the user.
- `run` refuses an untrusted file that contains Python Script nodes or suspicious pickles. Pass
  `--trust` only after you (and the user) are satisfied the code is harmless. Untrusted files
  without code run with pickled settings dropped (`settings_not_restored` lists the nodes).
- Files built by this CLI on this machine are registered as trusted, like Orange trusting what you
  saved. A classmate opening your `.ows` sees Orange's normal "Load Unsafe" prompt.

## 3. Things that silently go wrong (and why)

- **Chinese text.** Orange3-Text has no Chinese segmenter; its tokenizer splits on punctuation, so
  a whole clause becomes one "word" and Bag of Words / Word Cloud look plausible but are wrong.
  Build the corpus with `assets/zh_corpus.py` in a Python Script widget (pre-segmented column or
  jieba), and keep Tokenization *out* of Preprocess Text. See `references/widgets.md` § Text.
- **Context settings** (which columns are target/meta, Select Rows filters, plotted variables)
  depend on the incoming columns and cannot be set like plain settings. Use the spec keys
  `roles` (Select Columns), `conditions` (Select Rows) or `settings_after_data`.
- **Index-valued settings.** Some settings store a list index, not the value: Test and Score
  `n_folds` indexes `[2, 3, 5, 10, 20]` (default 2 → 5 folds), Logistic Regression `C_index`
  indexes a C grid. `describe` shows defaults and named constants.
- **Leakage through random splits.** Data Sampler and Test and Score's cross-validation shuffle
  rows. For panel/time data (company-year, customer-month) split by a rule with Select Rows
  (`[["year", "<=", 2018]]`) and score with `resampling = "test_on_test"`; fit imputation or
  scaling inside the learner's Preprocessor input or after the split, not on the full table.
- **Reproducibility.** Random Forest needs `use_random_state = true`; Data Sampler `use_seed = true`.
- **Python Script** is the escape hatch for anything Orange lacks (custom splits, features,
  thresholds). It reads `in_data`, writes `out_data`; `print()` shows up as `console_tail`.
- **Document Embedding (SBERT etc.)**: Orange3-Text ≥ 1.18 runs the models locally but downloads
  them from Hugging Face on first use (hundreds of MB; in mainland China set `HF_ENDPOINT` to a
  mirror). Older Orange3-Text versions sent the text to a biolab server — check `doctor` before
  using it on confidential data.
- **Data files over 10 MB** are not auto-loaded by the File widget when a workflow opens (Orange's
  `SIZE_LIMIT`); `build`/`run` press Reload for you (`reloaded_large_files` in the JSON), but a human
  opening the `.ows` must click Reload. Keep coursework data under 10 MB (fewer decimals, only needed
  columns) so the workflow opens ready to screenshot.
- **Big tables.** Widgets run on the event loop; raise `--timeout` (default 180 s) for tens of
  thousands of rows with forests or t-SNE.
- **Screenshots for coursework.** The headless captures are real Orange renderings and fine for
  reports and self-checks. If the assignment wants proof of hands-on use, also have the user open
  the `.ows` with `gui`, click Run where needed and take their own screenshot.

## Command reference

| Command | Purpose |
|---|---|
| `locate` | find Pythons with Orange (official installer, uv tool, conda, current) |
| `doctor` | versions of Orange / Qt / add-ons in the running interpreter |
| `widgets [-s kw] [-c category]` | list registered widgets (core + installed add-ons) |
| `describe "<widget>"` | input/output channels, settings with defaults, named constants |
| `inspect x.ows [--show-scripts]` | safe static audit: nodes, links, data files, Python code |
| `build spec.toml -o x.ows [--capture DIR] [--only ...]` | spec → `.ows`, run, report, screenshots |
| `run x.ows [--capture DIR] [--only ...] [--trust]` | run an existing workflow headlessly and report |
| `gui [x.ows]` | open Orange Desktop (detached) |

Common flags for `build`/`run`: `--timeout`, `--width/--height` (widget screenshots),
`--sample-rows` (rows per table in the report; 0 to shrink output).

Runnable examples on Orange's built-in data: `examples/classification-holdout.toml`,
`examples/kmeans-segmentation.toml`.
