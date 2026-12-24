---
name: Critical Dependencies
description: "Use when a tool is missing, a version is wrong, or a script cannot find hledger, Python, the lockfile, or sops."
applyTo: "**"
---

# Dependencies

Five tools make up the machine surface. `README.md` holds the human install steps, the secrets commands and their causes, and the per-tool troubleshooting; this file holds what an agent needs to know about each.

| tool | what an agent needs to know |
| --- | --- |
| `bun` | the task surface. Every command is `bun run <name>` from the repository root, and `package.json` pins bun's own version in its `packageManager` field. |
| `uv` with Python 3.13 | runs `scripts/` and the tests. `pyproject.toml` requires 3.13, and `bun install` runs `uv sync` from its `prepare` script, which provisions the locked runtime dependencies (`anyio`, `asyncer`, `pydantic`, `pydantic-yaml`) together with the dev group that supplies `pytest`, `hypothesis`, `ruff`, and `ty`. |
| `hledger` | provisioned rather than installed by hand: `bun run hledger:install` writes `node_modules/.bin/hledger` at the version `scripts/install-hledger.mjs` pins, and `bun install` runs it. `scripts/utils/journals.py` resolves that path first and consults `PATH` only when the file is absent; with neither present it raises `FileNotFoundError` instead of running a different binary. |
| `sops` | reached through `bun run secrets`: key-only commands read the encrypted mapping; value commands auto-start the daemon, or replace a locked or expired one once it stops. It decrypts once with the caller's available identity and clears its values when the idle or hard window closes. An agent holds no decryption identity; `bun run secrets` exits 1, 2, 3, or 4, and [`README.md`](../../README.md#troubleshooting) lists the causes. |
| `gpg` | signs git commits and holds the PGP leg of the SOPS recipient; agents never unlock it. |

## Troubleshooting

- **`hledger executable not found in node_modules/.bin/ or PATH`** — provisioning did not finish. `bun run hledger:install` writes the binary, and `--force` replaces a partial download.
- **`No module named 'scripts'`** — the module was run outside the repository root. The package imports relatively, so it runs only as `-m scripts.<mod>` from that root, or through its `bun run` name.
- **`uv sync` refuses the interpreter** — `pyproject.toml` requires Python 3.13. Install one with `uv python install 3.13`, then run `uv sync` again.
- **`ruff` or `ty` is missing** — both come from the dev group that `uv sync` installs, and `bun run check:py` runs `ruff check`, `ruff format --check`, and `ty check`.
- **A secrets command exits 1, 2, 3, or 4**: exit 1 is a refusal printed as an `error:` line, and exit 2 is a malformed command, such as a pattern that is not a regular expression. Exit 3 also covers a failed auto-start, and exit 4 only a retried request still locked. [`README.md`](../../README.md#troubleshooting) lists every cause and the repo-local TCP endpoint rules.

  The current srt sandbox needs only its existing `allowLocalBinding: true` and the daemon's decrypt path. Another sandbox that denies loopback binding or omits `allowLocalBinding: true` makes the command exit 3 with the endpoint path and error. No agent-side fix exists for a failed start or still-locked retry, so report and wait. Do not change the sandbox allowlist or add a host service. Never bypass the daemon.
- **`gpg` cannot unlock a key**: signing and PGP decryption stop at the owner's keyring. Report the failure and wait for the owner; agents do not import keys or bypass the daemon.
