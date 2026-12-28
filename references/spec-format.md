# Build spec format

`orange3_cli.py build` reads a TOML (or JSON with the same structure) file and creates the
workflow exactly as Orange Desktop would when loading an `.ows`.

## Contents
- Top level
- Nodes
- Links
- How settings are applied
- Full example
- Errors you will see

## Top level

```toml
title = "Fraud risk: supervised models"      # shown in Orange's window title
description = "What the workflow does"
dx = 190                                       # optional auto-layout column spacing
dy = 140                                       # optional auto-layout row spacing

links = [ ... ]                                # MUST come before the first [[nodes]] (TOML rule)

[[nodes]]
...
```

TOML gotcha: every key written after a `[[nodes]]` header belongs to that node. Put `links`
above the first `[[nodes]]`, or write links as `[[links]]` tables. The CLI refuses a node that
contains `links` instead of silently building an unwired workflow.

## Nodes

| Key | Meaning |
|---|---|
| `id` (required) | your handle for links, e.g. `"rf"` |
| `widget` (required) | widget name as in Orange (`"Random Forest"`), class name (`"OWRandomForest"`) or qualified name |
| `title` | caption on the canvas; Chinese is fine and recommended for coursework screenshots |
| `position` | `[x, y]`; omit for automatic left-to-right layout |
| `settings` | plain widget settings, applied *before* the widget is constructed (see below) |
| `file` | data file for File / Corpus widgets, relative to the spec file |
| `dataset` | Orange built-in dataset instead of `file` (`iris`, `titanic`, `heart_disease`, `housing`, `zoo`, `brown-selected`) |
| `script` / `script_file` | code for a Python Script widget (`script_file` is relative to the spec) |
| `script_name` | name of the script in the widget's library (defaults to the title) |
| `roles` | Select Columns only: `{ target = "col", metas = [...], ignore = [...], features = [...] }`; omitted `features` = every remaining column |
| `conditions` | Select Rows only: list of `[column, operator, value...]` |
| `settings_after_data` | settings that only make sense once data has arrived (context settings such as Scatter Plot axes); applied after the upstream data settles |

### `conditions` operators

| Column type | Operators |
|---|---|
| numeric | `==` `!=` `<` `<=` `>` `>=` `between` (2 values) `outside` (2 values) `defined` |
| categorical | `is` (`==`) `is not` (`!=`) `in` (several values) `defined` |
| text | `==` `!=` `<` `<=` `>` `>=` `between` `outside` `contains` `not contains` `startswith` `not startswith` `endswith` `not endswith` `defined` `not defined` |

Several conditions are combined with AND. `Matching Data` carries rows that pass, `Unmatched Data`
the rest — wire both into Test and Score (`Data` and `Test Data`) for a rule-based hold-out.

## Links

```toml
links = [
  ["data", "roles"],                                  # channels chosen like a mouse drag in Orange
  ["split", "score", "Matching Data", "Data"],        # explicit source and sink channel
  ["split", "score", "Unmatched Data", "Test Data"],
]
```

or

```toml
[[links]]
from = "split"
to = "score"
source_channel = "Unmatched Data"
sink_channel = "Test Data"
```

Without channel names the CLI uses Orange's own ranking (free single inputs first, then default
channels), so `["lr", "score"]` wires Learner → Learner even when Data is already connected. Name
channels whenever a widget has several outputs of the same type (Select Rows, Data Sampler,
Confusion Matrix, Scatter Plot selections). `describe` lists every channel.

## How settings are applied

`settings` become the node's stored properties before the widget is created — the same path
Orange uses when it opens a saved file. This matters: several widgets (Preprocess Text,
Preprocess, Python Script, Bag of Words) build their internals in `__init__`, so changing
attributes afterwards would be silently ignored.

Conveniences:
- Integer settings accept the widget's named constants as strings:
  `resampling = "TestOnTest"` or the aliases `"test_on_test"`, `"cross_validation"`,
  `"random_sampling"`, `"leave_one_out"`, `"test_on_train"`; Data Sampler
  `sampling_type = "FixedProportion"`; Box Plot `compare = "CompareMedians"`.
- Lists become tuples where the widget stores tuples.
- Nested providers use dots: `"graph.point_width" = 12`.
- Unknown keys and context settings are rejected with the list of valid names.

Context settings (columns, selections) cannot go in `settings`; use `roles`, `conditions` or
`settings_after_data`.

## Full example

See `examples/classification-holdout.toml` and `examples/kmeans-segmentation.toml`, both runnable
on built-in data.

## Errors you will see

| Message | Fix |
|---|---|
| `widget name 'X' is ambiguous` / `no widget named` | use the exact Orange name or `widgets -s` |
| `cannot link ... 'Data' is already connected` | name the channels explicitly |
| `Select Columns has no input data` | the upstream link is wrong or the file failed to load (see File's messages) |
| `... is a context setting` | move it to `roles` / `conditions` / `settings_after_data` |
| `problems: ["k-Means: warning: Sparse data cannot be normalized"]` | set `normalize = false` for Bag-of-Words input |
| `settled: false` | raise `--timeout`, or a widget is waiting for a manual Apply (set its `auto_apply`/`autocommit` to true) |
