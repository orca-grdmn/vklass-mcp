IMAGE ?= localhost/vklass-mcp:latest

.PHONY: sync test lint format check build run install-quadlet privacy-check secrets-scan install-hooks

sync:
	uv sync --all-groups

test:
	uv run pytest

lint:
	uv run ruff check .
	uv run mypy src

format:
	uv run ruff format .
	uv run ruff check --fix .

check: test lint

build:
	podman build --format docker -t $(IMAGE) -f Containerfile .

run:
	uv run vklass-mcp

install-quadlet:
	./scripts/install-quadlet.sh

privacy-check:
	python3 -I scripts/privacy_check.py --all
	python3 -I scripts/privacy_check.py --history main..HEAD

secrets-scan:
	@command -v betterleaks >/dev/null || { echo "betterleaks is not installed: https://github.com/betterleaks/betterleaks"; exit 1; }
	betterleaks git -v --redact --no-banner

install-hooks:
	git config core.hooksPath .githooks
	@echo "pre-commit hook enabled (privacy check, plus betterleaks when installed)"
