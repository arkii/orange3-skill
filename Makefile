.PHONY: help lint fmt test package

PYTHON ?= python3
OUT ?=

help:
	@echo "make lint     ruff check + format check"
	@echo "make fmt      apply ruff formatting"
	@echo "make test     build and re-run the examples with the Orange found by 'locate' (OUT=dir to keep outputs)"
	@echo "make package  build dist/orange3.skill (needs the skill-creator plugin)"

lint:
	uvx ruff check scripts assets tests
	uvx ruff format --check scripts assets tests

fmt:
	uvx ruff format scripts assets tests

test:
	$(PYTHON) tests/smoke.py $(if $(OUT),--out $(OUT))

package:
	@test -n "$(SKILL_CREATOR)" || { echo "set SKILL_CREATOR=<path to skill-creator skill dir>"; exit 1; }
	mkdir -p dist
	PYTHONPATH="$(SKILL_CREATOR)" uv run python "$(SKILL_CREATOR)/scripts/package_skill.py" . dist
