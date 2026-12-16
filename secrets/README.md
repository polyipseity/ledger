# secrets

`secrets/mappings.yml` is flat: UUID keys at the top level, one string per key. SOPS leaves keys readable in the ciphertext and encrypts the values.

`bun run secrets list` and `bun run secrets grep <pattern>` read keys only. They work while locked and never call `sops`.

The value commands are `bun run secrets get <key>`, `bun run secrets reverse <value>`, `bun run secrets reverse --near <value>`, `bun run secrets set <key>`, `bun run secrets unset <key>`, and `bun run secrets status`. Any of them auto-starts the daemon when no daemon answers. `set` reads the value from one stdin line, never from argv.

The daemon decrypts once at start with the identity available to the calling process. It refreshes on a request when the ciphertext changes. After 600 seconds idle or 7200 seconds from start, it clears its values and exits. The next value command then starts a replacement.

When a daemon is locked or expired, the next value command waits for it to stop, starts a replacement, and retries its request once. In a race to start a missing daemon, a client whose child loses the bind continues with the daemon that won.

The socket path is `$XDG_RUNTIME_DIR/ledger-secrets.sock` when `XDG_RUNTIME_DIR` is set. Otherwise it falls back to `$XDG_CACHE_HOME/ledger/secrets.sock`, or `$HOME/.cache/ledger/secrets.sock` when `XDG_CACHE_HOME` is unset, so a changed `TMPDIR` does not move it. The daemon creates a missing fallback directory only after the first decrypt succeeds. Inside an srt sandbox, auto-start succeeds only when the sandbox allows the daemon's decrypt path: the `sops` process and its key access. It must also allow the socket bind and access to the socket directory. When the srt sandbox denies the fallback bind under `$HOME/.cache/ledger` with `Operation not permitted`, the value command exits 3 with that path and error.

A socket path that holds something other than a socket exits 3. A daemon start that refuses because another daemon already owns the socket path also exits 3, so a second start never disturbs the one serving. A failed start, or a connection that fails after the retry, exits 3; exit 4 remains only when the retried request is still locked. Either failure prints the pause line followed by the socket path and error. That makes a client and a manually started daemon on different paths visible. A malformed daemon response exits 3 with an `error:` line. Exit 4 prints the pause line alone. Exit codes remain 0 success, 1 daemon refusal, 2 usage, 3 unavailable daemon or I/O failure, and 4 a retried request still locked. Agents do not retry with their own keys.

`list`, `grep`, and `daemon` exit 3 on a mapping they cannot read or parse. A reload failure reports `refresh failed` and exits 1, except after a write, which reports the pair below: a sops refusal or crash, text that is not a mapping, and a vanished or unreadable file all take those paths. A write that does not land reports `write failed` and exits 1. A write reports `write applied, refresh failed` when the change landed and the cache could not be reloaded, and that answer exits 1.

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
