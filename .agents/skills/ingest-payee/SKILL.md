---
name: ingest-payee
description: Rules for turning a printed or statement name into the payee a line carries — the mapping table's authority, the UUID mask, and the identifiers before it.
---

# ingest-payee

This aspect decides what a journal's payee line says: which declared payee a printed or statement name resolves to, when that payee is a UUID rather than a name, and how the identifiers ahead of it are ordered. `../ingest/SKILL.md` owns intake and the add/update/no-op decision, `../add-payee/SKILL.md` registering a new `payee` directive and its mapping entry, `../../instructions/transaction-format.instructions.md` the syntax, and `../fix-journals/SKILL.md` the check loop. Two of the three data files under `../ingest/` are this aspect's — `payee_mappings.yml` and `id_mappings.yml`; `food_translations.yml` is `../ingest-food/SKILL.md`'s.

## When to use

A source prints a merchant, a person, an institution, or a transfer label that no entry has carried before, or prints one the mapping lists without settling. Settle the payee before the block is written: `bun run check:journal` rejects an undeclared payee, and a name that reaches a journal unresolved stays in the file for good.

## Rules

**1. The table decides, and there is one table.** `../ingest/payee_mappings.yml` holds one alias per printed spelling, several of them resolving to a payee other aliases share, and every target is declared in `preludes/*.journal`. Before the lookup, a branch name, region, terminal code, or licence number on the printed name is ignored: the remaining name is what resolves, and no branch name, region, terminal code, or licence number appears as an alias in `payee_mappings.yml`. A printed name resolves through it, and an alias does not survive into a journal: `麥當勞`, `大家樂`, and `759阿信屋` appear in no header, because an alias is a lookup key rather than a payee.

**2. An unmatched name stops that entry until the owner names its target.** A guess writes nothing: once the owner confirms a target, the alias joins `payee_mappings.yml` in the same change when that target is already declared, and goes through `../add-payee/SKILL.md` when it is not. A logo the page prints illegibly states no name to match, so there the identifier shape decides instead (rule 7): the `9da2b39f` entry is one receipt number alone, and `9/098481` names that payee as surely as an alias would. `../ingest-octopus/SKILL.md` defers to this rule.

**3. A value is a list, and two targets are a question.** An alias may list two payees (`餐飲 / 會所` → `A-1 Bakery`, `Saizeriya`), so the row's amount, its items, and its venue select between them — the table cannot. Where they do not, the row stops.

**4. An alias equal to its only target is not listed**, because adding one would hide that the name already resolves.

**5. A confidential merchant becomes its UUID.** [secrets/mappings.yml](../../../secrets/mappings.yml) holds the UUID-to-name pairs, and the journal, the report, and the commit message carry the UUID alone, with the name never written beside it. Many of the preludes' `payee` lines are UUIDs, and one UUID is reused across every header that merchant appears in. A person's UUID starts under the `friends` accounts, which `../../instructions/accounts.instructions.md` makes the default, and the report names that family so the owner can reclassify it at the end of the run.

**6. The mapping is looked up, not decrypted.** `bun run secrets list` and `bun run secrets grep <pattern>` read keys while locked. A value lookup auto-starts the daemon, or replaces a locked or expired one after it stops. The daemon decrypts once with the caller's available identity and locks and exits after its bounded window. An unresolved confidential name is a question: the daemon returns the UUID, or the name stays unresolved; the daemon's answer carries the UUID and not the value.

**7. Identifier order and shape come from `id_mappings.yml`.** Each mapped payee gets a list of acceptable orders plus regex hints, and identifiers sit in parentheses before the payee, never in a tag — a large share of the ledger's headers already carry such a group. An identifier printed without a label, such as the digits beside a barcode, is recorded like a named one. `../ingest-tags/SKILL.md` owns the tags.

**8. A UUID payee that prints identifiers needs its own entry.** The mapping's key is the payee string, so some entries are keyed by a UUID.

**9. An identifier the mapping expects and the source lacks is written as one `?` per character of its width, after any known literal prefix, with a lone `?` when the width is unknown.** The gap stays visible in the payee line instead of shortening the group, and an identifier the source prints beyond the expected slots is carried after them. A slot is never optional inside an order: `id_mappings.yml` lists whole variants, so a payee whose print carries the table number only sometimes declares both `[receipt_id, table_number]` and `[receipt_id]`, and the entry follows the variant its print carries. An identifier the print partly obscures keeps its visible characters and takes one `?` per hidden character.

**10. A number that identifies the account is not an identifier.** Wallet, card, and bank numbers never enter a payee line or an `id_mappings.yml` key, whatever else `../ingest-statement/SKILL.md` excludes them from; a receipt number and a card number can look alike, and the mapping's regex hints are not licence to record the second.

**11. The table stays sorted and deduplicated, and a new id mapping is the owner's to confirm.** The aliases ascend by alias, so a new one is inserted at its sorted place rather than appended or grouped under its source; rule 4 forbids an identity alias, rule 2 governs a new one, and an `id_mappings.yml` entry is written only once the owner confirms its order and shape.

**12. The payee is written exactly as declared.** A branch name, region, terminal code, or licence number on the printed name is ignored before the lookup per rule 1, never appended to the payee or made a second declaration, and a name the declaration already carries is not stripped of it. A name that merely reads close to a declared payee is a different merchant, so `Itamomo` and `Itamama` are two restaurants and neither takes the other's alias: a printed spelling reaches its own declaration or stops at rule 2.

## Procedure

**1.** Take the name as printed, with the row's amount, items, venue, and any identifier.

**2.** Decide which authority answers: the SOPS mapping for a confidential name, `payee_mappings.yml` for an alias, a declaration in the preludes for a name already canonical, and `id_mappings.yml` when the page prints no legible name at all.

**3.** Resolve a multi-target alias from the row, and stop where the row does not decide.

**4.** Set the identifiers in the order `id_mappings.yml` gives, writing each missing one per rule 9.

**5.** Check the payee is declared; anything the table or the preludes lack is rule 2's to settle.

**6.** Hand the resolved payee line to `../ingest/SKILL.md`, and run the check loop through `../fix-journals/SKILL.md`; the bank of worked blocks is `../ingest/examples.md`.

## Worked example

The printed name is a confidential merchant, so the payee is its UUID and the identifier its mapping orders first leads the line.

```hledger
2025-03-04 (00000000) <uuid>  ; activity: eating, eating: lunch, time: 12:30:56, timezone: UTC+08:00
    expenses:food and drinks:dining           35.00 HKD
    assets:digital:Octopus cards:<uuid>      -35.00 HKD
```

## Stop and ask

- A printed name that no alias, no mapping pair, and no prelude declaration covers.
- An alias listing several targets that the row's amount, items, and venue do not separate.
- An identifier whose order or shape no `id_mappings.yml` entry gives.
- A name that could be personal, and so belongs behind a UUID, against one that could be a trading name.
- A mapping whose resolution would need a value command that cannot reach or start the daemon, or that still reports locked after replacement.
