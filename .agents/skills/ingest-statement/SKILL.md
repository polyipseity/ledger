---
name: ingest-statement
description: Rules for matching a statement row to an entry that already exists — the match order, the two-minute window, the reload pair, and the rows that stop the batch.
---

# ingest-statement

This aspect decides what a statement, alert, or history row does to a journal that already holds an entry: which entry it matches, which of that entry's fields it may change, and when the row stops the run instead. `../ingest/SKILL.md` owns intake and the decision to write a new entry, and a row that matches nothing is reported to it rather than booked here. `../../instructions/transaction-format.instructions.md` owns the syntax, `../ingest-tags/SKILL.md` the tags, `../ingest-octopus/SKILL.md` the reload pair, and `../fix-journals/SKILL.md` the check loop.

## When to use

A bank, credit-card, or wallet statement, a bank alert, or an app history handed over to be reconciled against entries the journal already holds — the month's rows against the month's journal. A row with no entry behind it and no second source to book it from is a gap for `../ingest/SKILL.md` to fill, not something this aspect writes.

## Rules

**1. A row matches or reports; it never writes a new entry.** A written time takes the shape and precision `../ingest-time/SKILL.md` gives the entry. This aspect keeps which fields a match may change: the entry's `time:`, its date, its amount, and the `duration:` a row adds, on the terms rules 5 and 6 set.

**2. Not every printed line is a row to match.** A running-balance column, a summary line, and an opening or closing balance row state no transaction, so nothing is matched or reported for them; a page carrying no per-transaction row at all is `../ingest-attachments/SKILL.md`'s, and a CSV or app export with none is `../ingest-import/SKILL.md`'s.

**3. Match in this order and stop at the first hit.** The candidates come from the whole month's journal rather than a snippet of it, and the first hit wins: exact date, exact signed amount, and a detail both sides share — the payee the printed name maps to, or a reference the entry carries; then the signed amount with a reference alone; then the signed amount, the same payee, and a date within a day; then the same payee on the same day with the amount contradicted, which is a correction candidate rather than a match: stop there and report it with both figures, and write it only on confirmation.

**4. The date-wide fallback is the weakest and never stands alone.** Two reloads of one amount a day apart are ordinary, so the fallback is confirmed by the payee, and a reload never uses it at all (`../ingest-octopus/SKILL.md`).

**5. A clock difference of two minutes or less is written and reported.** A row that prints `12:34:56` against an entry holding `12:34`, or `12:36` or `12:32` against `12:34`, is applied without a question at the row's printed precision under `../ingest-time/SKILL.md`, and the table still lists both times. A row that prints a time against an entry holding none reports it as a change to confirm, because there is no difference to measure.

**6. Anything larger, a moved date, or a contradicted amount is confirmed first.** A time that differs by more than two minutes, a row that moves the entry's date, and an amount the row contradicts are reported with the entry's value and the row's value, and written only after the owner confirms. An amount change moves the counterpart posting with it, so the entry still balances. A row that settles a posting carried in another commodity is the exception: it takes the pair `../ingest-currency/SKILL.md` rule 9 gives it rather than moving a counterpart.

**7. The time is read in the zone the statement prints**, so a document from abroad keeps its own hour rather than being shifted into the home zone; what the `timezone:` key records, and the one zone it may name, is `../ingest-tags/SKILL.md`'s.

**8. A credit row is not income.** A row that credits the wallet takes a transfer's first leg, never revenue: no bank-to-wallet entry in `ledger/**` touches `revenues:*`. The pair's other leg and how the two move together are `../ingest-octopus/SKILL.md`'s.

**9. A number that identifies the wallet stays out.** Wallet, card, and bank account numbers reach no journal, file name, report, or `../ingest/id_mappings.yml`. A payee line in `ledger/**` that carries one is a defect to raise, never a shape to copy.

**10. An unmatched row is reported with its reason.** The report shows the row as the source renders it — its date, amount, and time — and says whether nothing matched or whether several candidates did.

**11. An ambiguous row stops the batch.** Several survivors that nothing distinguishes, or a row that could belong to two months, end the run at that row: a later row confirmed against a guess inherits the guess.

## Procedure

**1.** Name the statement, its period, the account it reports on, and the journal stream it reconciles against.

**2.** Take each row in the statement's own order, with its date, time, signed amount, and printed detail.

**3.** Resolve the match by rule 3, stopping at the first hit that survives rule 4.

**4.** Apply a clock difference of two minutes or less and list it; hold anything larger, a moved date, and a contradicted amount for confirmation.

**5.** Hand a credit's wallet side to `../ingest-octopus/SKILL.md` before moving to the next row.

**6.** Report every unmatched and ambiguous row with its reason, then hand the entries this aspect cannot place to `../ingest/SKILL.md`; the bank of worked blocks is `../ingest/examples.md`.

**7.** Run the check loop through `../fix-journals/SKILL.md` once the batch is settled.

## Worked example

The entry stood at `time: 12:34`; the statement row printed `12:34:56`, so the new time is written inside the two-minute window and the table lists `12:34 → 12:34:56` against the row.

```hledger
2025-03-04 (00000000, 00) Example Cafe  ; activity: eating, time: 12:34:56, timezone: UTC+08:00
    expenses:food and drinks:dining       35.00 HKD
    assets:digital:Octopus cards:<uuid>  -35.00 HKD
```

The same row printing 53.00 where the entry holds 35.00 is the correction case: the table carries `35.00 → 53.00`, and both postings move on confirmation.

```hledger
2025-03-04 (00000000, 00) Example Cafe  ; activity: eating, time: 12:34:56, timezone: UTC+08:00
    expenses:food and drinks:dining       53.00 HKD
    assets:digital:Octopus cards:<uuid>  -53.00 HKD
```

## Stop and ask

- A row with no match, or with several candidates that the amount and the payee do not separate.
- A change of more than two minutes, or a date.
- A row whose amount disagrees with the entry it otherwise matches, as when the shop split or discounted the charge.
- A document that prints a wallet or card number in full: the row is identified another way, never by recording it.
