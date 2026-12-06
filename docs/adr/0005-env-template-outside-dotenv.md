# ADR 0005 — The environment template lives outside `.env`

## Context

A boilerplate needs a discoverable, committed template that documents every variable,
and it must never contain a real secret. The conventional path is `.env.example`, but
this repository is built by a coding harness whose safety policy refuses to write any
`.env*` path — including a placeholder template. Committing real secrets is equally out
of the question.

## Decision

Keep the template at `config/env.example` and copy it with a make target.

- `config/env.example` is committed, holds placeholders only (including
  `MCP_SERVERS=[]`), and its first lines say it is a template to copy.
- `make env` runs `cp config/env.example .env` and refuses to overwrite an existing
  `.env` (`.env already exists, leaving it untouched`).
- `.gitignore` ignores `.env` and `.env.*` so a filled-in copy can never be committed.
- `Settings` reads `.env` through `pydantic-settings` (`env_file=".env"`), so nothing in
  the code depends on the template's location: a real deployment injects plain
  environment variables and needs no `.env` at all.
- `deploy/docker-compose.yml` mounts the file as `../.env` with `required: false`, which
  keeps `docker compose -f deploy/docker-compose.yml up` working before anyone has run
  `make env`.

## Consequences

- The template is not where some readers expect it. Every place that mentions it —
  README, `docs/deployment.md`, this ADR — points at `config/env.example` and `make env`.
- Because `make env` never overwrites, changing defaults in the template does not
  silently change a deployment's `.env`; that is intentional, but it means an existing
  `.env` has to be updated by hand when a new variable appears.
- The compose file's `required: false` means a missing `.env` is not an error: the
  container starts with the credential-free defaults, which is exactly the documented
  zero-credential behaviour.
- If a future harness drops the `.env*` restriction, moving the template to
  `.env.example` is a rename plus the `make env` source path; nothing else depends on it.
