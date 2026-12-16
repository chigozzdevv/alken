.PHONY: sync test format lint verify replay-yesterday preview
PYTHON := .venv/bin/python

sync:
	uv sync --locked

replay-yesterday:
	uv run --no-sync --env-file .env alken replay --yesterday

preview:
	uv run --no-sync --env-file .env alken-api preview

test:
	$(PYTHON) -m unittest discover -s tests -v
	$(PYTHON) -m unittest discover -s server/tests -v

format:
	.venv/bin/ruff format sdk subnet/miner subnet/validator server tests deploy

lint:
	.venv/bin/ruff check --select E4,E7,E9,F sdk subnet/miner subnet/validator server tests deploy

verify: lint test
	pnpm typecheck
	pnpm build
