# secrets

`secrets/mappings.yml` is flat: UUID keys at the top level, one string per key. SOPS leaves keys readable in the ciphertext and encrypts the values.

`bun run secrets list` and `bun run secrets grep <pattern>` read keys only. They work while locked and never call `sops`.

The value commands are `bun run secrets get <key>`, `bun run secrets reverse <value>`, `bun run secrets reverse --near <value>`, `bun run secrets reverse --prefix <value>`, `bun run secrets reverse --suffix <value>`, `bun run secrets set <key>`, `bun run secrets unset <key>`, and `bun run secrets status`. Any of them auto-starts the daemon when no live daemon owns the lifetime lock. `set` reads the value from one stdin line, never from argv. A write that could change key order rewrites the mapping through `sops` with top-level UUID keys sorted, and the daemon keeps them sorted on every insert, edit, or removal.

Give only one of `reverse --near`, `reverse --prefix`, or `reverse --suffix`. Prefix and suffix matching are literal and need at least 4 characters; a shorter needle returns no keys. For multiple matches, like exact `reverse`, they return every matching key in mapping order, without scores or a cap. They print UUID keys only, one per line. Near matching scores from 6 characters and still skips values under 6. No lookup normalizes a mask.

The daemon decrypts once at start with the identity available to the calling process. It refreshes on a request when the ciphertext changes. After 600 seconds idle or 7200 seconds from start, it clears its values and exits. The next value command then starts a replacement.

When a daemon is locked or expired, the next value command waits for it to stop, starts a replacement, and retries its request once. In a race to start a missing daemon, a client whose child loses the startup race continues with the daemon that won.

Value commands reach the daemon at the repo-local endpoint `.cache/ledger/daemon.json` (mode `0600`), inside `.cache/ledger` (mode `0700`), which the daemon creates only after the first decrypt succeeds. The endpoint file carries an ephemeral loopback port on `127.0.0.1` and a random token generated for that daemon start, never mapping values. `.cache` is already gitignored. A short-lived startup lock at `.cache/ledger/daemon.lock` keeps two starts from claiming the same endpoint. A live owner holds the lifetime lock `.cache/ledger/daemon.alive.lock`; when no owner holds it, a stale endpoint is replaced and a reused port is bypassed, so no manual endpoint removal is needed.

Inside the current srt sandbox, auto-start needs the sandbox's decrypt path for `sops` and its key access, plus the existing `allowLocalBinding: true` setting. Another sandbox that denies loopback binding or omits `allowLocalBinding: true` makes the value command exit 3 with the endpoint path and error. Do not change the sandbox allowlist or add a host service. No bypass is planned.

An endpoint path that exists and is not a regular file exits 3. A daemon start that refuses because another daemon owns the lifetime lock `.cache/ledger/daemon.alive.lock` also exits 3, so a second start never disturbs the one serving. A failed start, or a connection that fails after the retry, exits 3; exit 4 remains only when the retried request is still locked. Either failure prints the pause line followed by the endpoint path and error.

A malformed daemon response exits 3 with an `error:` line. Exit 4 prints the pause line alone. Exit codes remain 0 success, 1 daemon refusal, 2 usage, 3 unavailable daemon or I/O failure, and 4 a retried request still locked. Agents do not retry with their own keys.

`list`, `grep`, and `daemon` exit 3 on a mapping they cannot read or parse. A reload failure reports `refresh failed` and exits 1, except after a write, which reports the pair below: a sops refusal or crash, text that is not a mapping, and a vanished or unreadable file all take those paths. A write that does not land reports `write failed` and exits 1. A write reports `write applied, sort failed` when the change landed but the editor could not sort the mapping, and `write applied, refresh failed` when the change landed and the cache could not be reloaded; both answers exit 1.

## Owner steps

The migration is one-off and manual. Decrypt the old mapping yourself, flatten its `code words` section into top-level `UUID: "value"` lines, quote every value, and end the file with a newline. Use synthetic values only in examples; never paste a real value into a document or a shell history you keep.

Encrypt the flattened file yourself:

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

Check that the encrypted file ends with a byte `0a`. Then run `bun run secrets list` and confirm the key count and UUIDs. Then decrypt the new file yourself and compare every value against the flattened plaintext you started from, because `list` shows keys and cannot show that a value survived the round trip. Delete the plaintext only after that comparison. Remove the temporary plaintext through your own safe process; no agent opens, stages, or commits it.

To rotate recipients, edit `.sops.yaml`, then run `sops updatekeys secrets/mappings.yml` while unlocked.

## Layout

`.sops.yaml` holds the recipients and the creation rule for `secrets/*.yml`. One key group means either key decrypts.
