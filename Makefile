.PHONY: sync test format lint verify
PYTHON := .venv/bin/python

sync:
	uv sync --locked

test:
	$(PYTHON) -m unittest discover -s tests -v
	$(PYTHON) -m unittest discover -s apps/api/tests -v

format:
	.venv/bin/ruff format packages apps/miner apps/validator apps/api tests deploy/localnet

lint:
	.venv/bin/ruff check --select E4,E7,E9,F packages apps/miner apps/validator apps/api tests deploy/localnet

verify: lint test
	pnpm typecheck
	pnpm build
