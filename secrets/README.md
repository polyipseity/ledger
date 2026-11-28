# secrets

`secrets/mappings.yml` is flat: UUID keys at the top level, one string per key. SOPS leaves keys readable in the ciphertext and encrypts the values.

`bun run secrets list` and `bun run secrets grep <pattern>` read keys only. They work while locked and never call `sops`.

The owner starts `uv run --locked -m scripts.secrets daemon` with the decryption identity. Value commands go through its socket. It decrypts once, refreshes when the ciphertext changes, and locks after 600 seconds idle or 7200 seconds from start, clearing its in-memory copy.

`bun run secrets get <key>`, `bun run secrets reverse <value>`, `bun run secrets reverse --near <value>`, `bun run secrets set <key>`, `bun run secrets unset <key>`, and `bun run secrets status` need the daemon. `set` reads the value from one stdin line, never from argv.

A missing socket exits 3. An expired or locked daemon exits 4. Both print `Values are unavailable. Pause and wait for the owner to start or restart scripts.secrets daemon.` Agents do not retry with their own keys.

## Owner steps

The owner runs `bun run secrets migrate <source>` once. It refuses to overwrite `secrets/mappings.yml`.

To rotate recipients, edit `.sops.yaml`, then run `sops updatekeys secrets/mappings.yml` while unlocked.

## Layout

`.sops.yaml` holds the recipients and the creation rule for `secrets/*.yml`. One key group means either key decrypts.
