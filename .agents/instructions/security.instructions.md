---
name: Security Practices
description: "Guidance for handling confidential data in this personal accounting system, including the SOPS mapping and UUID usage for privacy."
applyTo: "**"
---

# Security practices

**The agent never decrypts a mapping, never changes a confidential value, and never commits confidential data.** Reading a value goes through the daemon that value commands auto-start. That daemon decrypts once with the identity available to the calling process. Opening, editing, and committing the mapping are the owner's actions. The agent's part is the placeholder it can name without the value, and the question it asks when it needs more.

## Which file holds the secrets

The [secrets/mappings.yml](../../secrets/README.md) file carries UUID-to-string pairs, encrypted by SOPS with recipients in `.sops.yaml`. SOPS leaves keys in the clear, so `bun run secrets list` and `bun run secrets grep <pattern>` need no identity and never call `sops`. Values go through a daemon that value commands auto-start; it decrypts once with the caller's available identity, and the agent holds no decryption identity of its own.

The mapping holds account numbers and card numbers; personal names; home and workplace locations; institution names; and contact details. Only the ciphertext is committed. The plaintext the owner works with is never staged, quoted, or attached to a report.

## The custody boundary

One SOPS key group holds an age leg and a PGP leg, and either key decrypts. The GPG leg is the real boundary because its unlock is interactive: a process that cannot prompt cannot reach a value through it. The age leg comes from an SSH key, and the owner keeps that key passphrase-protected, because an unencrypted key would let any local process reach a value without a prompt. Value commands therefore start or reuse a daemon that decrypts with the caller's available identity, and the agent never supplies its own keys. A failed start exits 3 with the pause line and error; a daemon refusal exits 1. A locked or expired daemon is replaced automatically, and exit 4 remains only for a retried request that is still locked. [`secrets/README.md`](../../secrets/README.md) lists the causes, along with the endpoint and sandbox rules.

The daemon listens on loopback TCP `127.0.0.1` with an ephemeral port and a random token generated for each start. It publishes both in `.cache/ledger/daemon.json` (mode `0600`) under `.cache/ledger` (mode `0700`), created only after the first decrypt succeeds. A short-lived `.cache/ledger/daemon.lock` serializes startup claims. A live owner holds the lifetime lock `.cache/ledger/daemon.alive.lock`; when no owner holds it, a stale endpoint or reused port is replaced by a new daemon, so no manual endpoint removal is needed. `.cache` is already gitignored, and the endpoint file carries only the port and token, never mapping values. Agents never print the token. The current srt sandbox needs only its existing `allowLocalBinding: true`; another sandbox that denies loopback binding or omits `allowLocalBinding: true` exits 3 with the endpoint path and error. Do not change the sandbox allowlist or add a host service. No bypass is planned.

## What the journals carry

Journals and docs name a payee or an account by UUID placeholder, so an entry reads the same whether or not the reader can resolve it:

```hledger
2025-01-19 Generic Cafe
    expenses:food and drinks:dining       50.00 HKD
    assets:banks:<bank-uuid>             -50.00 HKD
```

The `<bank-uuid>` placeholder stands for a UUID whose pair sits in the mapping. A confidential value never enters a journal, a document, a commit message, or a test fixture; what enters is the UUID, and `.agents/skills/add-payee/SKILL.md` declares the prelude line that carries it. A confidential transcription may sit only in the gitignored workspace, and [`workspace.instructions.md`](workspace.instructions.md) governs it.

- **One entity keeps one UUID.** Reuse the pair a prelude already carries instead of minting a second one, so the ledger's history resolves consistently.
- **A new confidential entity needs a new UUID**, and that pair is the owner's to add.

## A mapping change is the owner's

When an entry needs a name the mapping does not hold, the agent stops and asks, naming what the owner has to add: the confidential string, the UUID the entry will carry, and where the pair belongs. The owner sets the pair through `bun run secrets set` (which auto-starts the daemon) and commits the re-encrypted mapping. The agent never edits the mapping, never decrypts or encrypts a value, and never commits it. `.agents/skills/add-payee/SKILL.md` is where that request is made from.

## When the agent stops and asks

- A printed name looks confidential — a person, an institution, an account or card number — and only a mapping pair could resolve it.
- A UUID in a prelude or a journal resolves to no pair the agent can see, and the task needs the name rather than the placeholder.
- A mapping change is required, since the owner adds the pair and the agent never does.
- A value command cannot reach or start the daemon, still reports locked after replacement, or resolves a key to nothing.
- A commit would include the mapping, or a file whose content came out of it.

What the agent may read instead is always at hand: the UUID a journal already carries, the placeholder a prelude declares, or a key listed by `bun run secrets list`. None is a secret on its own.

## Sharing

A journal handed outside the repository keeps its UUIDs and loses nothing: the recipient can read every entry and cannot resolve a name. Say so when handing one over, and never attach the mapping, a decrypted copy, or a screenshot of either.

## Recovery and diagnosis

- **A lost key or passphrase** makes the mapping unreadable. The journals stay valid and their UUIDs simply stop resolving. Recovery is the owner's: restore the key from backup, or rebuild the pairs and encrypt a new mapping.
- **A value command exits 3 or 4.** Exit 3 means the daemon could not be reached or started, or sent a malformed response. Common causes include no caller identity to decrypt the mapping or a sandbox refusal of loopback binding or of access to the endpoint directory or decrypt path; an unreadable mapping also exits 3. Exit 4 means a retried request is still locked. A missing, locked, or expired daemon is replaced automatically.

  No agent-side fix exists for a failed start or a still-locked retry, so report it and wait. Exit 3 prints the pause line, the endpoint path, and the error when a connection or start fails. A malformed response prints an `error:` line. Exit 4 prints the pause line.
- **A pair that resolves to nothing** is a question for the owner, never a value to invent or approximate.
