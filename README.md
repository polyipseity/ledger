# ledger

A personal double-entry ledger in [hledger](https://hledger.org) plain text: journals under `ledger/`, shared account and payee definitions under `preludes/`, and Python tooling under `scripts/` driven by a small Bun task surface.

This repository is licensed under the terms in [LICENSE.txt](LICENSE.txt).

## Prerequisites

- **git**
- **gpg**: signs commits and carries the PGP leg of the SOPS recipient; the owner unlocks it.
- **bun** — runs every task here; `package.json` pins the version in its `packageManager` field.
- **uv** with **Python 3.13 or newer** — runs the scripts and the test suite. `pyproject.toml` requires 3.13, and `uv sync` downloads a matching interpreter when none is installed.
- **sops** — the owner needs it to create and rotate the encrypted mapping; agents reach the mapping through `bun run secrets`.
- **hledger** — nothing separate to install: `bun install` fetches the managed binary, and the scripts prefer it to any `hledger` on your `PATH`.

## Setup

Run `bun install` once from the repository root. Its `prepare` script provisions the Python dependencies with `uv sync`, installs the managed hledger binary into `node_modules/.bin/hledger`, and registers the git hooks with `prek`.

The shell and batch files beside each Python module (`scripts/check.sh`, `scripts/check.bat`, and their siblings) invoke the module directly and change to the repository root themselves, as a convenience for a human without bun or uv.

## Validate and format by hand

- `bun run format` rewrites what it can: journals, Markdown, Prettier-handled files, and Python.
- `bun run check` is the gate that has to pass: the journal check, Markdown lint, the Prettier check, and the Ruff and `ty` passes over Python.
- For one concern at a time, use its pair: `bun run check:journal` and `bun run format:journal` for journals, `bun run check:md` and `bun run format:md` for Markdown, `bun run check:py` and `bun run format:py` for Python.
- `bun run test` runs the pytest suite.

The hooks do overlapping work — a pre-commit pass formats and type-checks, a pre-push pass runs the suite — so a clean `bun run format` and `bun run check` keep a commit quiet, and `bun run test` keeps a push quiet.

CI (`.github/workflows/ci.yml`) runs `bun install --frozen-lockfile --ignore-scripts` and `uv sync --locked`, so the `prepare` script that installs the hooks does not run there, and it installs the hledger binary in its own step before `bun run test` and the `bun run check` that `bun run build` chains.

One pytest case is skipped on purpose: `test_repository_boundary_chain_is_complete`. `uv run --locked -m scripts.clopen verify` reports every boundary defect it finds, and the count moves as months are added. Keep the skip until migration is finished and the verifier reports no defects, though a clean report does not prove every month is closed: a month after both of a family's newest boundaries expects neither block, and the verifier lists those months as `pending:` lines instead of defects. The owner must remove the skip then; the skip is not a CI gate. Remove this paragraph with the skip.

[`AGENTS.md`](AGENTS.md) holds the full command table, one row per task, with guidance on when to reach for each.

## Where a transaction goes

`ledger/index.journal` includes the two streams: `self.journal` for liquid assets and `self.alternatives.journal` for illiquid ones. A transaction belongs in `ledger/<year>/<year>-<month>/<name>.journal`, and the month in that path is the month of the transaction date. `preludes/` is the single source of account, commodity, payee, and tag definitions; [`AGENTS.md`](AGENTS.md) describes the rest of the layout and the rules each journal file follows.

## Confidential data

Journals name payees and accounts by UUID placeholder. Each placeholder resolves through [secrets/mappings.yml](secrets/README.md), a SOPS-encrypted file whose keys stay readable while its values do not. The owner creates it once and rotates its recipients through `.sops.yaml`.

`bun run secrets list` and `bun run secrets grep <pattern>` read keys without any identity. Values come from the daemon the owner starts with `uv run --locked -m scripts.secrets daemon`; `bun run secrets get <key>`, `reverse`, `set`, `unset`, and `status` go through it. A missing ledger secrets socket exits 3; a locked or expired daemon exits 4. Both tell the agent to wait for the owner, and the exit 3 message also names the socket path it tried with the OS error. A confidential value never belongs in a journal, a document, or a commit.

## Editor setup

In VS Code with Copilot Chat, enable `chat.useAgentsMdFile` and leave `chat.useNestedAgentsMdFiles` disabled, so the single root `AGENTS.md` is the file that loads as context.

Prettier formats the code and data files, configured by `.prettierrc.mjs` and `.editorconfig`, and `markdownlint-cli2` handles Markdown, configured by `.markdownlint-cli2.mjs` and `.markdownlint.jsonc`. `bun run check:prettier` and `bun run format:prettier` check and rewrite the files Prettier covers.

## Troubleshooting

**`hledger` is missing.** `bun install` provisions it into `node_modules/.bin/hledger`, and every script prefers that file over anything on your `PATH`. When provisioning did not finish, `bun run hledger:install` writes the binary and `--force` replaces a partial or wrong-version download. To use a hand-installed hledger instead, install one from [hledger.org](https://hledger.org) or with `brew install hledger` on macOS and `apt install hledger` on Debian and Ubuntu.

**The Python interpreter is too old.** `pyproject.toml` requires 3.13 or newer, and `uv sync` downloads a matching interpreter when none is installed. If it refuses the one it finds, install a known-good version with `uv python install 3.13` and run `uv sync` again.

**`uv sync` did not finish.** It provisions the runtime dependencies and the dev group that `ruff`, `ty`, and `pytest` come from, so a partial sync fails the Python checks. Run `uv sync` by hand to see its error; `--locked` reproduces what CI installs from `uv.lock`.

**`sops` is missing.** The owner needs it to create or rotate the mapping. Agents read keys with `bun run secrets` without calling `sops`, and value commands report a missing daemon instead of a missing binary.

**`gpg` is locked.** The owner must unlock the keyring. Agents never import keys, unlock agents, or bypass the secrets daemon.

**A secrets command exits 1, 2, 3, or 4.** Exit 1 means the command failed and printed an `error:` line; exit 2 means the command itself was wrong, such as a pattern that is not a regular expression; exit 3 means the daemon socket is missing or unusable, or the mapping cannot be read or parsed; exit 4 means the daemon is locked or expired. `bun run secrets status` reports the daemon state; only the owner can start it again with the decryption identity.

**A task cannot find `bun`, `uv`, or `sops`.** Every task reads `PATH`. `command -v bun uv sops` names the ones your shell resolves.

**The shell scripts will not run on Windows.** Each module that ships a wrapper has a `.sh` and a `.bat` one side by side; both change to the repository root themselves, so either runs from any directory. There is no PowerShell script left to need an execution policy.
