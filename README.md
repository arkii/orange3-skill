# orange3 skill — let an AI agent build, run and screenshot Orange workflows

An [Agent Skill](https://docs.claude.com/en/docs/agents-and-tools/agent-skills) for
[Orange Data Mining](https://orangedatamining.com/) (Orange3). It lets Claude Code, WorkBuddy,
Codex or any agent that can run shell commands produce **real Orange workflows**: `.ows` files
that open in Orange Desktop, screenshots of the canvas (组件连线图) and of each widget, and the
numbers every widget computed (AUC / precision / recall, confusion matrices, silhouette scores,
word clouds, Python Script output) as JSON.

适用场景：课程作业要求"先用 Orange 完成基本分析流程并附组件连线图截图"，或者想让 AI 帮你在 Orange 里搭分类、聚类、文本分析流程。AI 写一份声明式配置，脚本调用 Orange 自己的引擎生成工作流、跑出结果、截好图，你再用 Orange 打开核对。

## What it does

| Command | |
|---|---|
| `locate` | find a Python that has Orange (official installer, `uv tool`, conda) |
| `doctor` | Orange / Qt / add-on versions |
| `widgets`, `describe` | browse widgets, channels, settings and their defaults |
| `build spec.toml -o x.ows --capture shots/` | spec → `.ows`, run headlessly, report every widget, screenshots |
| `run x.ows` | run an existing workflow headlessly and report |
| `inspect x.ows` | static, safe audit (never unpickles): nodes, links, data files, embedded Python |
| `gui x.ows` | open it in Orange Desktop |

A spec is a short TOML file:

```toml
title = "Three models on a hold-out"
links = [
  ["data", "roles"], ["roles", "split"],
  ["split", "score", "Matching Data", "Data"], ["split", "score", "Unmatched Data", "Test Data"],
  ["lr", "score"], ["rf", "score"], ["score", "cm"],
]

[[nodes]]
id = "data"
widget = "File"
file = "train.csv"

[[nodes]]
id = "roles"
widget = "Select Columns"
roles = { target = "fraud", metas = ["Stkcd", "year"] }

[[nodes]]
id = "split"
widget = "Select Rows"
conditions = [["year", "<=", 2018]]

[[nodes]]
id = "lr"
widget = "Logistic Regression"
settings = { class_weight = true }

[[nodes]]
id = "rf"
widget = "Random Forest"
settings = { n_estimators = 300, use_random_state = true }

[[nodes]]
id = "score"
widget = "Test and Score"
settings = { resampling = "test_on_test" }

[[nodes]]
id = "cm"
widget = "Confusion Matrix"
```

## Install

1. Install Orange — either the official app from <https://orangedatamining.com/download/>
   (simplest for non-developers; an unmodified mirror is listed in
   <https://llmpool.net/down/orange/README.txt> — download links are that folder + file name) or
   `uv tool install orange3 --with PyQt6 --with PyQt6-WebEngine --with orange3-text`.
   Comparison and troubleshooting: [references/install.md](references/install.md).
2. Install the skill:
   - Claude Code: `git clone https://github.com/arkii/orange3-skill ~/.claude/skills/orange3`
   - Other agents (WorkBuddy, Codex, ...): clone anywhere and point the agent at `SKILL.md`
     ("read SKILL.md in this folder and follow it"), or copy the folder into the agent's skills
     directory if it supports Agent Skills.
3. Check: `python3 scripts/orange3_cli.py locate`, then `<that python> scripts/orange3_cli.py doctor`.

## Layout

```
SKILL.md                    instructions the agent reads
scripts/orange3_cli.py      the CLI (single file, stdlib + Orange)
references/                 spec format, widget cookbook, install guide
assets/zh_corpus.py         Python Script widget body for Chinese text corpora
examples/*.toml             runnable specs on Orange's built-in datasets
tests/smoke.py              end-to-end check (make test)
```

## Notes

- Workflows produced by `build` are real Orange schemes saved by Orange's own writer, so they
  open in Orange Desktop exactly like hand-made ones. Orange 3.41+ asks before loading pickled
  settings from files it did not save itself; `build` registers its output as trusted on the
  machine that built it, and anyone else opening the file sees Orange's normal "Load Unsafe"
  prompt.
- Orange3-Text has no Chinese segmenter. Use `assets/zh_corpus.py` (pre-segmented column or
  jieba) — see [references/widgets.md](references/widgets.md#text-mining).
- Tested with Orange 3.41.0, Orange3-Text 1.18.1, PyQt6 6.12 on macOS (Apple Silicon); the
  code paths for Windows (installer discovery, UTF-8 console, detached GUI launch) follow
  Orange's installer layout but have not been exercised on Windows yet.

## Development

```bash
make lint   # ruff
make test   # builds and re-runs the examples with the Orange found by `locate`
```

## Credits

Design informed by [CieL7s/orange-mcp](https://github.com/CieL7s/orange-mcp) (MIT), an MCP server
for Orange. This project is an independent implementation packaged as a skill + CLI instead of an
MCP server, with PyQt5/PyQt6 support via AnyQt, declarative specs, trusted-workflow handling and
Chinese text support.

## License

MIT — see [LICENSE](LICENSE).
