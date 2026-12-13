---
name: Critical Dependencies
description: "Use when a tool is missing, a version is wrong, or a script cannot find hledger, Python, the lockfile, or sops."
applyTo: "**"
---

# Dependencies

Five tools make up the machine surface. `README.md` holds the human install steps and the per-tool troubleshooting; this file holds what an agent needs to know about each.

| tool | what an agent needs to know |
| --- | --- |
| `bun` | the task surface. Every command is `bun run <name>` from the repository root, and `package.json` pins bun's own version in its `packageManager` field. |
| `uv` with Python 3.13 | runs `scripts/` and the tests. `pyproject.toml` requires 3.13, and `bun install` runs `uv sync` from its `prepare` script, which provisions the locked runtime dependencies (`anyio`, `asyncer`, `pydantic`, `pydantic-yaml`) together with the dev group that supplies `pytest`, `hypothesis`, `ruff`, and `ty`. |
| `hledger` | provisioned rather than installed by hand: `bun run hledger:install` writes `node_modules/.bin/hledger` at the version `scripts/install-hledger.mjs` pins, and `bun install` runs it. `scripts/utils/journals.py` resolves that path first and consults `PATH` only when the file is absent; with neither present it raises `FileNotFoundError` instead of running a different binary. |
| `sops` | reached through `bun run secrets`: key-only commands read the encrypted mapping, value commands speak to the owner-run daemon. An agent holds no decryption identity; a missing socket, an unreadable mapping, and an unusable socket path each exit 3, and a locked daemon exits 4. |
| `gpg` | signs git commits and holds the PGP leg of the SOPS recipient; agents never unlock it. |

## Troubleshooting

- **`hledger executable not found in node_modules/.bin/ or PATH`** — provisioning did not finish. `bun run hledger:install` writes the binary, and `--force` replaces a partial download.
- **`No module named 'scripts'`** — the module was run outside the repository root. The package imports relatively, so it runs only as `-m scripts.<mod>` from that root, or through its `bun run` name.
- **`uv sync` refuses the interpreter** — `pyproject.toml` requires Python 3.13. Install one with `uv python install 3.13`, then run `uv sync` again.
- **`ruff` or `ty` is missing** — both come from the dev group that `uv sync` installs, and `bun run check:py` runs `ruff check`, `ruff format --check`, and `ty check`.
- **A secrets command exits 3 or 4**: exit 3 means the daemon socket is missing or unreachable, the mapping cannot be read, or the socket path holds something that is not a socket; exit 4 means the daemon is locked or expired. Both tell the agent to pause and wait for the owner. No agent-side fix exists.
- **`gpg` cannot unlock a key**: signing and PGP decryption stop at the owner's keyring. Report the failure and wait for the owner; agents do not import keys or bypass the daemon.
