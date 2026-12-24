# ledger

I keep my personal double-entry ledger here as plain-text [hledger](https://hledger.org) journals. Plain text lets me read and edit the history with normal tools and compare changes over time. The journals live in `ledger/`, the shared definitions in `preludes/`, and the small Python helpers in `scripts/`. Bun runs the common tasks.

Licensed under [LICENSE.txt](LICENSE.txt).

## Setup

You need these tools:

- `git`
- `bun` (pinned in `package.json`)
- `uv` with Python 3.13 or newer
- `gpg`
- `sops`

Run `bun install` once from the repo root. It syncs the Python packages, puts the managed `hledger` binary in `node_modules/.bin/hledger`, and registers the `prek` hooks. If `uv` needs an interpreter, `uv sync` can fetch Python 3.13.

## Tasks

Run from the repo root as `bun run <name>`:

- `format` rewrites journals and Markdown. It also runs Prettier and Ruff.
- `check` runs the journal check and Markdown lint. It also runs Prettier and the Ruff and ty checks.
- `test` runs pytest.

For one file type, use `check:journal` and `format:journal`. The same pairs exist for `md` and `py`. The pre-commit hook formats and type-checks. The pre-push hook runs tests.

`test_repository_boundary_chain_is_complete` stays skipped until the month boundary work ends. `uv run --locked -m scripts.clopen verify` lists boundary defects and months with no blocks. A clean report does not prove every month is closed. When the verifier reports no defects, remove the skip and delete this paragraph.

## Journals

`ledger/index.journal` includes `self.journal` for liquid assets and `self.alternatives.journal` for illiquid ones. Put an entry in `ledger/<year>/<year>-<month>/<name>.journal`, using the month of its date. `preludes/` defines the account names and payee list. It also defines commodities and tags. [AGENTS.md](AGENTS.md) has the full layout and the journal rules.

## Secrets

Journals use UUID placeholders instead of real names and account numbers. [secrets/mappings.yml](secrets/mappings.yml) maps each UUID to its real value. The file is flat `UUID: "value"` YAML encrypted with SOPS using `.sops.yaml`. Keys stay readable; values do not. One SOPS key group holds an age key and a PGP key, and either key decrypts. Only the encrypted file belongs in the repo, so a journal can be shared without exposing its details.

The `bun run secrets` commands split by what they touch. `list` and `grep <pattern>` read keys only. They work while locked and never call `sops`. `get`, `reverse`, `set`, `unset`, and `status` reach the daemon, which starts when no live one owns the lock. `set` reads one value line from stdin, never argv. A write that can change key order sorts the top-level UUID keys through `sops`, so the file stays sorted on every write.

`reverse` takes one matching flag at a time. Prefix and suffix match literal values of at least 4 characters, and a shorter needle returns no keys. Those, like an exact match, keep file order and cap nothing. Near matching starts at 6 characters and scores shared runs. It skips values under 6 and caps results. Every mode prints UUID keys only, one per line. No lookup normalizes a mask.

The daemon decrypts once at start with the key available to the caller, then reloads when the encrypted file changes. It clears its values after 600 seconds idle or 7200 seconds total, so a locked or expired daemon makes the next value command wait for it to stop. That command starts a replacement and retries once. If two clients race to start one, the loser keeps using the daemon that won.

The daemon listens on loopback `127.0.0.1` with a fresh port and token. After the first decrypt works, it writes both to `.cache/ledger/daemon.json` (mode `0600`) inside `.cache/ledger` (mode `0700`). That file holds no mapping values, and `.cache` is gitignored. A live owner holds `.cache/ledger/daemon.alive.lock`, and when no owner holds it a stale endpoint is replaced on its own.

Inside the srt sandbox, value commands need `allowLocalBinding: true` and access to `sops` and its key. A sandbox without loopback binding makes them exit 3. Do not change the allowlist or bypass the daemon.

### Owner changes to the mapping

The owner alone decrypts and changes `secrets/mappings.yml`, and commits it. Agents ask for a key instead of writing a value. `.sops.yaml` holds the two recipients and the creation rule for `secrets/*.yml`. To rebuild the file, write a flat `UUID: "value"` YAML file yourself with quoted values and a final newline. Then encrypt it:

```bash
sops --config .sops.yaml encrypt \
  --age age19swk9khuy2t2t7z6u5j7krj87l2t6t5m9wk7r7dnp6p4xcwz9ucq8zlxp7 \
  --pgp F45098829935F40E47717018FBA5C89B3E700B7339A67CD0E1AD1361C25E7CFD \
  --filename-override secrets/mappings.yml \
  --input-type yaml \
  --output-type yaml \
  --output secrets/mappings.yml \
  /path/to/flattened.yml
```

Check that the file ends with a newline. `bun run secrets list` should show the UUID keys. Decrypt it yourself and compare each value. Delete the plaintext only after that, with your own safe process. No agent opens or commits it. Never put a real value in a doc or a shell history you keep. To change recipients, edit `.sops.yaml` and run `sops updatekeys secrets/mappings.yml` while unlocked.

## Troubleshooting

If `hledger` is missing, run `bun run hledger:install`. Add `--force` to replace a partial or wrong download. The scripts use `node_modules/.bin/hledger` before anything on `PATH`.

If `uv` refuses its Python, run `uv python install 3.13` and then `uv sync`. A partial sync leaves a Python tool missing. Run `uv sync` by hand to see the error.

If a secrets command fails, its exit code says why:

| Code | Meaning |
| --- | --- |
| 0 | success |
| 1 | a daemon refusal |
| 2 | a usage error |
| 3 | an unavailable daemon or I/O failure |
| 4 | a retried request that is still locked |

The `list`, `grep`, and `daemon` commands exit 3 on a mapping they cannot read or parse. A reload failure reports `refresh failed` and exits 1. If a write fails before it lands, it reports `write failed`. If it lands but sorting fails, it reports `write applied, sort failed`; if the cache reload then fails, `write applied, refresh failed`. Each exits 1. A failed start exits 3, printing the pause line and then the endpoint path with its error. A daemon start that refuses because another owns the lifetime lock also exits 3. A malformed response exits 3 with an `error:` line, and exit 4 prints the pause line alone. The daemon needs `sops` and the owner's key. Agents never unlock keys or bypass the daemon. Run `bun run secrets status` to check or start it.

Every task reads `PATH`. `command -v bun uv sops` shows what your shell finds.

<!-- agents-skill-writing-lint: ignore-file[readability]: technical reference, and the Dale-Chall familiar list marks ordinary finance and tooling nouns such as journal, values, command, and daemon as unfamiliar -->
