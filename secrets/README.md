# secrets

`secrets/mappings.yml` is flat: UUID keys at the top level, one string per key. SOPS leaves keys readable in the ciphertext and encrypts the values.

`bun run secrets list` and `bun run secrets grep <pattern>` read keys only. They work while locked and never call `sops`.

The owner starts `uv run --locked -m scripts.secrets daemon` with the decryption identity. Value commands go through its socket. It decrypts once, refreshes when the ciphertext changes, and locks after 600 seconds idle or 7200 seconds from start, clearing its in-memory copy.

`bun run secrets get <key>`, `bun run secrets reverse <value>`, `bun run secrets reverse --near <value>`, `bun run secrets set <key>`, `bun run secrets unset <key>`, and `bun run secrets status` need the daemon. `set` reads the value from one stdin line, never from argv.

A missing socket exits 3, and so does a socket path that holds something other than a socket. An expired or locked daemon exits 4. Both print `Values are unavailable. Pause and wait for the owner to start or restart scripts.secrets daemon.` A socket with no daemon listening follows that line with the path it tried and the OS error, so a client and a daemon started on different paths are visible. A daemon start that refuses because another daemon already owns the socket path exits 3, so a second start never disturbs the one serving. Agents do not retry with their own keys. `list`, `grep`, and `daemon` exit 3 on a mapping they cannot read or parse. A reload failure reports `refresh failed` and exits 1, except after a write, which reports the pair below: a sops refusal or crash, text that is not a mapping, and a vanished or unreadable file all take those paths. A write that does not land reports `write failed` and exits 1. A write reports `write applied, refresh failed` when the change landed and the cache could not be reloaded, and that answer exits 1.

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
