# vklass-mcp

MCP server exposing Vklass (school platform) data, with OAuth and BankID login.
Python, managed with `uv`. Source in `src/vklass_mcp/`, tests in `tests/`.

## Commands
- `make sync` install deps
- `make test` run pytest
- `make lint` ruff + mypy
- `make check` test + lint (run before committing)
- `make format` ruff format and autofix

## Current work: Botkyrka kommun support
- Existing auth lives in `src/vklass_mcp/vklass/auth/goteborg.py` (Göteborg IdP only).
- `organisation_id` defaults to 190 in `config.py`; Botkyrka will need its own auth
  module, registry entry and config.
- Follow the existing Göteborg module's patterns, including strict host allow-listing.

## Safety rules
- Never run `deploy/perd25/deploy.sh`, or SSH to / touch the `perapp` hosts. Deploys are done by a human.
- Never commit real credentials, cookies, BankID data, HAR files or raw captured responses.
  Use mocked or sanitised fixtures in tests, like the existing tests do.
- Do not log session tokens or personal data of guardians or students.
- Do not make real network requests to Vklass or BankID from tests.

## Repository scope
- Work only in our fork (`origin`, orca-grdmn/vklass-mcp). `upstream` (perapp/vklass-mcp) is read-only.
- Never push to `upstream`, open PRs against it, or comment on its issues/PRs.
- Any PR (`gh pr create`) must explicitly target `--repo orca-grdmn/vklass-mcp`.
