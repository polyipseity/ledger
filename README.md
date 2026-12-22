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

`bun run secrets list` and `bun run secrets grep <pattern>` read keys without any identity. The value commands are `bun run secrets get <key>`, `reverse`, `reverse --near <value>`, `reverse --prefix <value>`, `reverse --suffix <value>`, `set`, `unset`, and `status`, and any of them auto-starts the daemon when no live daemon owns the lifetime lock.

Give only one of `--near`, `--prefix`, or `--suffix`. Prefix and suffix matching are literal and need at least 4 characters; a shorter needle returns no keys. For multiple matches, like exact `reverse`, they return every matching key in mapping order, without scores or a cap. They print UUID keys only, one per line. Near matching scores from 6 characters and still skips values under 6. No lookup normalizes a mask.

The daemon decrypts once at start with the identity available to the calling process. It refreshes on a request when the ciphertext changes. After 600 seconds idle or 7200 seconds from start, it clears its values and exits. When a daemon is locked or expired, the next value command waits for it to stop, starts a replacement, and retries its request once.

Value commands talk to the daemon over loopback TCP on `127.0.0.1`, using an ephemeral port and a random token generated for each daemon start. The daemon publishes both in `.cache/ledger/daemon.json` (mode `0600`), inside `.cache/ledger` (mode `0700`), which it creates only after the first decrypt succeeds. A short-lived startup lock at `.cache/ledger/daemon.lock` keeps two daemons from claiming the same endpoint. A live owner holds the lifetime lock `.cache/ledger/daemon.alive.lock`; when no owner holds it, a stale endpoint is replaced and a reused port is bypassed, so no manual endpoint removal is needed. `.cache` is already gitignored, and the endpoint file holds only the port and token, never mapping values.

Inside the current srt sandbox, value commands need only the existing `allowLocalBinding: true` setting plus the sandbox's usual decrypt path for `sops` and its key. Another sandbox that denies loopback binding or omits `allowLocalBinding: true` makes the command exit 3 with the endpoint path and error. Do not change the sandbox allowlist or add a host service. No bypass is planned.

Exit codes stay as documented below: 0 success, 1 daemon refusal, 2 usage, 3 unavailable daemon or I/O failure, and 4 a retried request that is still locked. A confidential value never belongs in a journal, a document, or a commit.

## Editor setup

In VS Code with Copilot Chat, enable `chat.useAgentsMdFile` and leave `chat.useNestedAgentsMdFiles` disabled, so the single root `AGENTS.md` is the file that loads as context.

Prettier formats the code and data files, configured by `.prettierrc.mjs` and `.editorconfig`, and `markdownlint-cli2` handles Markdown, configured by `.markdownlint-cli2.mjs` and `.markdownlint.jsonc`. `bun run check:prettier` and `bun run format:prettier` check and rewrite the files Prettier covers.

## Troubleshooting

**`hledger` is missing.** `bun install` provisions it into `node_modules/.bin/hledger`, and every script prefers that file over anything on your `PATH`. When provisioning did not finish, `bun run hledger:install` writes the binary and `--force` replaces a partial or wrong-version download. To use a hand-installed hledger instead, install one from [hledger.org](https://hledger.org) or with `brew install hledger` on macOS and `apt install hledger` on Debian and Ubuntu.

**The Python interpreter is too old.** `pyproject.toml` requires 3.13 or newer, and `uv sync` downloads a matching interpreter when none is installed. If it refuses the one it finds, install a known-good version with `uv python install 3.13` and run `uv sync` again.

**`uv sync` did not finish.** It provisions the runtime dependencies and the dev group that `ruff`, `ty`, and `pytest` come from, so a partial sync fails the Python checks. Run `uv sync` by hand to see its error; `--locked` reproduces what CI installs from `uv.lock`.

**`sops` is missing.** The owner needs it to create or rotate the mapping, and an auto-started daemon needs it to decrypt. Agents read keys with `bun run secrets list` and `grep` without calling `sops`. A value command that must start the daemon exits 3 with the pause line and an error naming `sops`.

**`gpg` is locked.** The owner must unlock the keyring. An auto-started daemon decrypts with the identity available to the calling process. A locked keyring fails that start, so the value command exits 3 with the pause line and an error naming the failing `sops` command. Agents never import keys, unlock agents, or bypass the secrets daemon.

**A value command fails inside an srt sandbox.** Auto-start needs the sandbox to allow the daemon's decrypt path: `sops` and its key access. The current srt sandbox also needs its existing `allowLocalBinding: true` to reach `127.0.0.1` over loopback. Another sandbox that denies loopback binding or omits `allowLocalBinding: true` makes the command exit 3 with the endpoint path and error; `secrets/README.md` covers the endpoint rules. Do not change the allowlist or add a host service. Never bypass the daemon.

**A secrets command exits 1, 2, 3, or 4.** Exit 1 means the command failed and printed an `error:` line. Exit 2 means the command itself was wrong, such as a pattern that is not a regular expression. Exit 3 means the daemon could not be reached or started, answered with a malformed response, or the mapping cannot be read or parsed. Exit 4 means a retried request is still locked. A failed daemon start or a connection that fails after the retry exits 3 with the pause line, the endpoint path, and the error. `list` or `grep` on an unreadable mapping exits 3 with an `error:` line; a value command that cannot start its daemon prints the pause line and the daemon's error. Exit 4 prints the pause line. `bun run secrets status` reports the daemon state and can trigger auto-start or replacement itself.

**A task cannot find `bun`, `uv`, or `sops`.** Every task reads `PATH`. `command -v bun uv sops` names the ones your shell resolves.

**The shell scripts will not run on Windows.** Each module that ships a wrapper has a `.sh` and a `.bat` one side by side; both change to the repository root themselves, so either runs from any directory. There is no PowerShell script left to need an execution policy.
