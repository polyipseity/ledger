---
name: add-payee
description: Register a new payee, merchant, person, organization, or confidential UUID in the correct preludes journal file, keeping strict lexicographical order. Use whenever a transaction names a payee that is not declared yet.
---

# add-payee

This skill adds one `payee` declaration to a prelude file. What a journal's payee line says — which declared payee a printed name resolves to, when that payee is a UUID, and how the identifiers ahead of it are ordered — is `../ingest-payee/SKILL.md`'s, and confidentiality is `../../instructions/security.instructions.md`'s.

## When to use

- A transaction names a payee that no prelude declares, which `bun run check:journal` reports as an undeclared payee.
- A row in `../ingest/payee_mappings.yml` names a canonical payee that is missing from the preludes.
- A person, institution, or account appears for the first time, and its name or UUID has to be declared before the entry carrying it can be written.

## Rules

**1. A `payee` line lives in a prelude, never in a journal.** `preludes/self.journal` takes the main stream's merchants, people, institutions, and UUIDs, and `preludes/self.alternatives.journal` an alternatives-only payee. The three prelude files declare every payee between them, and no journal under `ledger/**` declares one.

**2. `preludes/index.journal` gains none of them.** Its six declarations are the structural names that generated blocks and transfers carry — `opening balances`, `closing balances`, `self`, `unknown`, `adjustment`, `depreciation`.

**3. Insert at the name's own byte-lexicographic place.** The declarations form one alphabetical block, so the new line goes between the two it sorts between; digits and `*`-masked names sort by those characters, and a UUID by its first hex digit rather than beside the person it names.

**4. Add one line; ordering that is already broken is not this change's.** The insertion goes into its sorted position, `../../instructions/editing-guidelines.instructions.md` owns the ordering convention, and no neighbour is re-sorted to meet it. An inversion you notice is reported rather than repaired inside an unrelated edit, because restoring existing order is a change of its own. Nothing is reflowed, and no existing line is deleted or renamed as part of adding one.

**5. One line per canonical name.** A second spelling of one merchant passes the check and splits every report that groups by payee; a printed variant reaches the declared name through an alias row in `../ingest/payee_mappings.yml`, never through a second declaration. A branch name, region, or terminal code is ignored before the lookup and enters neither an alias row nor the canonical name. A brand is declared with ordinary capitalization whatever case its logo or print uses: `payee Adidas`, never the logo's `adidas`, and `payee Itamama`, never `itamama`. A lowercase declaration is only for a name whose ordinary spelling is lowercase, and the owner confirms it before it is written; a lowercase logo or an all-lowercase print is never evidence for that form.

**6. A confidential name is declared as its UUID.** The name never enters a prelude: the pair stays in [secrets/mappings.yml](../../../secrets/mappings.yml), the `payee` line carries the UUID alone, and the owner sets the pair through the daemon as `../../instructions/security.instructions.md` sets out. A person's own accounts start under `friends`, which `../../instructions/accounts.instructions.md` makes the default, and the report states it so the owner can reclassify at the end.

## Procedure

**1.** Read the block and find the name's neighbours: `rg -n '^payee ' preludes/self.journal`, or the alternatives prelude when the entry lands there.

**2.** Insert `payee <name>` between them, touching no other line; `## Worked example` shows the same insertion for a simple name. Capitalize a brand name before inserting it, per rule 5.

**3.** Run `bun run check:journal`: a compound over the whole ledger that takes no file argument, and the only automated check a prelude edit gets — it fails on a payee no prelude declares, though not on one merely out of order. The formatter covers the monthly journals alone, so it cannot rewrite a prelude and is not run for one.

**4.** Confirm the line is there exactly once, in place: `rg -n '^payee <name>$' preludes/self.journal`.

## Stop and ask

- The name fits two merchants, or one merchant is written two ways in the sources.
- The name is confidential and the mapping holds no UUID for it.
- The merchant already resolves through `../ingest/payee_mappings.yml` to a declared payee, so what is missing is the alias rather than the declaration.

## Worked example

1. Open `preludes/self.journal` and find the payee block.
2. Insert `payee Example Books` in byte-lexicographic order between the declarations it sorts between.
3. Run `bun run check:journal`.

The insertion leaves every neighbouring line in place:

```hledger
payee Example Bakery
payee Example Books
payee Example Cafe
payee Example Deli
```
