---
name: ingest
description: Ingest financial source material (receipt, invoice, email, statement, app history, CSV, screenshot, OCR text) into the hledger ledger as new, updated, unchanged, or (rarely) removed transactions. Use for any request that brings outside data into the journals. Routes to ingest-* aspect skills for transaction-type rules.
---

# ingest

This skill takes one piece of outside material and settles what it becomes in the journal: which entries its claims match, which of four actions each claim takes, and what the run reports. It owns intake, matching, the action decision, the batching rule, the unrouted-source and later-document rules, the workspace, and the validation gate. The accounting shape and the decision rules for one class of transaction belong to the fifteen aspect skills beside it, reached through the routing table rather than restated here. Journal syntax is `../../instructions/transaction-format.instructions.md`'s, editing rules are `../../instructions/editing-guidelines.instructions.md`'s, and the command surface is `../../../AGENTS.md`'s.

## Inputs and claims

Take these fields off the source before anything is written, and note for each whether the source printed it or left it out: the date; the time and the precision it is printed at; the signed amount and its commodity; the payer or payee exactly as printed; the line items; every printed identifier; and the channel the row came through — the app, statement, alert, email, or page that produced it.

- **The payment method and any printed payment number join those fields.** Take both from the source as printed and note when the source omits one.
- **One source row is one claim**, and the claim is only what those fields hold. `../ingest-import/SKILL.md` turns an export, an email, or a history into claims; a row carrying two movements is two claims.
- **Transcribe printed characters exactly.** A character you cannot see is not normalised into one you can, a truncated name is not completed, and a field the source omits stays absent and is reported; a plausible guess is the same defect as an invented value.
- **A claim carries no accounting.** Accounts, payees, tags, and postings are an aspect skill's to add, and a status marker is `../../instructions/transaction-format.instructions.md`'s to define.

## Target journal

`ledger/<year>/<year>-<month>/<name>.journal`, and the month is the transaction's own date — the day the money moved, never the day the material was read or handed over. The monthly tree holds two file names, `self.journal` and `self.alternatives.journal`, and every transaction sits in a file named for its own month.

- **The liquid stream is the default.** `self.journal` takes banks, cash, cards, wallets, rewards, and objects; `self.alternatives.journal` takes the illiquid holdings alone, and `../../instructions/alternatives-journal.instructions.md` draws the line.
- **A year file, `ledger/index.journal`, and the preludes take no transaction.** The first two include and the third declares; `../../instructions/architecture.instructions.md` holds the tree and `../../instructions/editing-guidelines.instructions.md` the placement rules.

## Action decision

Four actions, decided per claim, each with the test that selects it:

1. **no action** when an existing entry already encodes every claim the source supplies — the same date, amount, payee, items, identifiers, and timing metadata. Report the matched entry and edit nothing.
2. **update** when a match exists and the source adds or corrects a field: a clock difference inside the aspect's window, a `duration:`, item lines, a printed identifier, a payee mapping, an amount the source contradicts. Patch the minimum lines and preserve every line the source does not contradict; which fields a match may touch is the matching aspect's to say, and `../ingest-statement/SKILL.md` and `../ingest-octopus/SKILL.md` both state it for their own rows.
3. **add** when no entry in the ledger accounts for the claim.
4. **remove** only for a duplicate, a source the owner has withdrawn, or an entry no source can repair, always through `../ingest-remove/SKILL.md`, whose evidence test and balance sweep run before anything is deleted.

**A contradicting amount is an update.** The entry and the source still describe one claim, so the value is corrected in place; removal is reserved for a claim that should not exist at all, and the matching procedure below is what keeps a different merchant's entry out of that correction.

The run is idempotent by construction: a second pass over the same source reports zero add and zero update rows, and a claim that asks for an action it already took means the first pass's entry cannot be identified, which is a defect rather than a row to skip.

## Later documents

A later source corrects, completes, or contradicts an entry an earlier source produced, and the entry is edited rather than duplicated. The more specific source wins a field, on the confirmation the owning aspect requires: a statement wins the time, the date, and the amount it prints, a receipt wins the items and the printed venue, and a confirmation wins the time.

Two equally specific sources that disagree stop the row. Each applied correction is an `update` in the report with the value before and after, and the superseded value is kept in the workspace so the owner can see what changed and why. A date that moves an entry across a month boundary is confirmed like any other date change, and when the closed month loses the entry the move goes through the boundary repair `../migrate/SKILL.md` owns, because editing there breaks the closing block and the opening that follows it.

## Matching procedure

1. Take the candidates from the managed binary, scoped to the claim's own day: `node_modules/.bin/hledger print -f ledger/index.journal -O json 'date:<YYYY-MM-DD>'`. When the journal will not parse, fall back to `rg -n -e '<YYYY-MM-DD>' -e '<printed amount>'` over the month's file, and hand the parse failure to `../fix-journals/SKILL.md`.
2. Key the match on the date, the signed amount, and the payee the claim resolves to (`../ingest-payee/SKILL.md`). The amount is the one on the posting the money moved through — the bank, card, wallet, or cash side — never the entry's first or largest posting, because the source's one figure reaches the entry twice, positive on the expense side and negative on the side that paid, so "the entry's amount" names one posting rather than a sum. A candidate that disagrees on the date by more than a day is not a candidate, and a claim with no candidate is an **add**. A candidate exactly one day out whose amount also differs is an add rather than a correction question, because the correction is a same-day affair. A candidate that agrees on the payee and the date while the amount differs is the correction case `../ingest-statement/SKILL.md` governs: reported with both figures, written only on confirmation. One that agrees on both the date and the amount while the payee disagrees stops the row instead, because one of the two is wrong.
3. Match the time at the tolerance its class allows: the printed minute for transport, and ±90 minutes from the printed time for dining and shopping. A statement row follows the weaker order `../ingest-statement/SKILL.md` sets out, and a reload is never matched by a window at all (`../ingest-octopus/SKILL.md`).
4. Re-read each surviving candidate's header line before acting. No decision rests on a read taken earlier in the run.
5. Pair one entry with one source row and one source row with one entry. A claim that several candidates fit equally stops the batch, and so does a second row reaching an entry another row already claimed; §Stop and ask holds both cases.

## Aspect routing table

| the source or the claim carries | the aspect to read |
| --- | --- |
| food, drink, dining, or a receipt with item lines | `../ingest-food/SKILL.md` |
| a receipt with a tender, payment method, or printed payment number whose paying account is not supplied by a statement | `../ingest-payer/SKILL.md` |
| a fare, toll, transit payment, or its reward accrual | `../ingest-transport/SKILL.md` |
| a loan, an IOU, a shared bill, or a settlement | `../ingest-lending/SKILL.md` |
| a second commodity, an exchange, or a points redemption | `../ingest-currency/SKILL.md` |
| a platform sale, fee, refund, or payout | `../ingest-platform/SKILL.md` |
| a salary, a wage, a refund paid to the owner, a chargeback, or interest | `../ingest-income/SKILL.md` |
| a CSV, an email, an export, or a run that repeats monthly | `../ingest-import/SKILL.md` |
| a bank, credit-card, or wallet statement row | `../ingest-statement/SKILL.md` |
| Octopus card history | `../ingest-octopus/SKILL.md` |
| a move between the owner's own accounts, or a card payment | `../ingest-transfer/SKILL.md` |
| an unknown merchant name, an alias, or a UUID question | `../ingest-payee/SKILL.md` |
| a tag, a comment key, or a posting's shape | `../ingest-tags/SKILL.md` |
| a photo, PDF, screenshot, or the OCR text taken from one | `../ingest-attachments/SKILL.md` |
| an existing entry to delete | `../ingest-remove/SKILL.md` |

Read this file, then exactly the aspects the route names: a photographed receipt routes three ways, `../ingest-attachments/SKILL.md` for the page, `../ingest-food/SKILL.md` when item lines exist, and `../ingest-payer/SKILL.md` when a tender prints. A wallet statement row routes twice as well, `../ingest-statement/SKILL.md` for the credit and `../ingest-octopus/SKILL.md` for the card leg. Never read every aspect at once. A rule that holds for one class of transaction belongs in that aspect, not here.

## A source no aspect covers

A document whose class no row names is not written from improvisation. Take the accounting shape from the closest aspect, then stop and ask the owner to name the class, because a rule invented once is a rule every later run repeats. The row is `stopped` in the report, and the question joins the workspace's open questions with the source it came from.

The shape decides, not the file type. A PDF invoice and a photographed invoice are one class, and a statement page and a statement export are one class.

Once the owner names the class, record the answer in the same change that writes the entry: a new class adds a row to the routing table and a rule or worked example in the aspect that owns it, and a class that already matches an aspect gains the missing rule there. The question is asked once per class, and an answer that stays only in the workspace comes back the next time the class appears.

## Batching and delegation

One to three claims are written here directly, one at a time, each settled before the next is read. Four or more are one `ledger-entry-writer` child per claim: each returns a formatted block plus its status, and this session merges the blocks, sorts them into the target journal's chronological order, and runs the single validation pass below. In this mode a child never edits a journal, because the merge and the ordering are what the batch has to get right once.

## Workspace

The gitignored workspace is where the run tracks whatever it needs between sources and between runs: transcriptions, open questions, and its own notes, in whatever layout it chooses. [`../../instructions/workspace.instructions.md`](../../instructions/workspace.instructions.md) governs it, and a fact that has to survive a machine change never goes there.

## Validation gate

`bun run check:journal` over the ledger, then `bun run format:journal`, then `bun run check` once per batch. Never `bun run format` mid-batch, because it reaches files the batch never touched.

- **A check scoped to files takes the module form.** `bun run check:journal` is a compound (`uv run --locked -m scripts.check && uv run --locked -m scripts.format --check`), so an argument handed to the bun name lands on the formatter half while the checker still sweeps the whole ledger. Name the files repository-relative and run the checker itself: `uv run --locked -m scripts.check ledger/<year>/<year>-<month>/self.journal`.
- **A failing check is not the run's to argue with.** `../fix-journals/SKILL.md` classifies it before anything else proceeds. A month's opening and closing blocks are generated rather than edited, and `../migrate/SKILL.md` owns them.

## Report

One table per run, in source order, one row per source row, and a row that stopped gets one too:

| column | holds |
| --- | --- |
| source | the file, message, or screen, with the row's number or printed sequence in it |
| action | `add`, `update`, `no action`, `remove`, or `stopped` |
| date | the date the entry takes, `YYYY-MM-DD` |
| payee | the payee line as written: printed identifiers first, the declared payee after |
| amount | the signed amount and commodity, as the journal writes it |
| file | `ledger/<year>/<year>-<month>/<name>.journal` |
| note | one clause: what an update changed, or why a row stopped |

Below the table:

- **Every applied change appears in the table.** A clock difference of two minutes or less is written without a question and still listed; a larger one, a moved date, or a contradicted amount is listed with both values and waits for the confirmation `../ingest-statement/SKILL.md` requires.
- **An unmatched row stays in the table** with its reason: no candidate at all, several candidates that the amount, the payee, and the time do not separate, or a row held for a question below. It is never dropped to make the table look finished.
- **A removal is quoted as `../ingest-remove/SKILL.md` requires**, because the report is what lets the owner put the entry back.
- **Every question is a bullet under the table**, naming the source row it holds; nothing is deferred without one.
- **The table records one run, never a tracker.** What that run has finished and what it still owes is tracked in the workspace however the agent chooses, so the table closes the run rather than carrying its state into the next one.

## Confidentiality

The table carries UUIDs, the aspects' generic payees, and its own amounts. It never carries a confidential merchant's name, a wallet, card, or bank account number, a statement's account summary, or a scan name that holds one; a row whose identity would need one is reported by its date, amount, and time instead.

## Stop and ask

- A printed name that no `./payee_mappings.yml` alias, [secrets/mappings.yml](../../../secrets/README.md) pair, or prelude declaration covers.
- An alias with several targets that the row's amount, items, and venue do not separate.
- Several candidate entries that the amount, the payee, and the time do not reduce to one.
- A row whose amount matches an entry while its name points elsewhere, since one of the two is wrong.
- A second source row that reaches an entry another source row already claimed.
- An aggregate total that matches no single posting, or matches several payers' shares.
- An item the source prints in a form no approved translation covers.
- A class no routing row names, or two equally specific sources that disagree about one field.
- Any other ambiguity in the date, the amount, the payee, or the posting.

## Learn as you go

A merchant, an alias, an identifier shape, or an item translation that the sources have not carried before is settled in the same change that writes the entry: `./payee_mappings.yml` and `./id_mappings.yml` are `../ingest-payee/SKILL.md`'s, `./food_translations.yml` is `../ingest-food/SKILL.md`'s, and a rule that only one class of transaction needs goes into that aspect's Rules section. Never add a lessons file, and never record in prose a rule that a test could assert. An unmatched payee stops the entry until the owner names its target; the alias joins `./payee_mappings.yml` in that same change and the entry proceeds only afterwards. An unfamiliar document class, a field shape, or a rule the owner states is recorded in the owning aspect, the routing table, or the data file it governs, in the change that applies it. Nothing learned about a source class is left in the workspace alone.

## Data files

- `./payee_mappings.yml` — each printed name's mapping onto a payee the preludes declare, one target unless the row separates several.
- `./id_mappings.yml` — each mapped payee's identifier order, with regex hints for the shapes it accepts.
- `./food_translations.yml` — item translations, added only with the owner's approval.
- `./examples.md` — the shared bank of worked examples, one per shape the aspects describe; read the case matching the aspect before writing rather than reconstructing it from a finished entry.

Nothing in this directory is named with the `ingest-` prefix, because that prefix names the aspect skill directories beside it and a file wearing one reads as a skill to every reference check.
