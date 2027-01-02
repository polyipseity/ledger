---
name: ingest-attachments
description: Rules for transcribing a scan, photo, or PDF into a journal entry — printed text only, identifiers bounded by the mappings, and what an uncertain read must never become.
---

# ingest-attachments

This aspect decides what may be taken out of an image or a PDF and what may not: the printed text, never a value inferred from the layout, a logo, or memory, and never a string that identifies an account. `ingest` owns intake, matching, the add/update/no-op decision, and the validation gate; `../ingest-tags/SKILL.md` owns the metadata the transcribed entry carries; `../ingest-payee/SKILL.md` owns resolving the name printed on the page.

## When to use

A photographed receipt, a wallet or banking-app screenshot, a statement exported as a PDF, an e-ticket, an invoice, or the OCR text produced from one. The originals and the transcriptions taken from them belong in the gitignored workspace, which `../../instructions/workspace.instructions.md` governs.

## Rules

**1. The page is the first truth.** Transcribe the printed text: payee, date, time, amounts, item names, and printed identifiers; a value you cannot point at on the page is not transcribed, and a plausible guess is the same defect as an invented one. A time the page leaves out may come only from the filename under `../ingest-time/SKILL.md`, and no other field is inferred from the filename.

**2. The ledger keeps the transcription, not the image.** No attachment, page rendering, or OCR text is copied into `ledger/**` or anywhere else tracked; the scan stays where it was read, and only its text reaches the journal.

**3. Identifiers come from the mapping.** Record the printed keys that `../ingest/id_mappings.yml` names for that payee, in its order. One it excludes — a bank account identifier, a constant debtor-reference token — and any bare card, wallet, or account number on the page stay out of the journal, the filename, and the report.

**4. The filename is not an identifier.** A scan name never stands in for a receipt, order, or transaction id, and never becomes part of an account. The only filename role is the time source `../ingest-time/SKILL.md` defines.

**5. A page can hold several transactions, and an entry several pages.** Each transaction the page prints is its own claim, and the pages of one long receipt pair as a single entry.

**6. A page whose rows state no amount for a transaction is a summary, not a claim.** A summary page, a month's summary, or a run of rows carrying only balances gives no transaction an amount, so it stops the run and asks; an amount that is printed but illegible is rule 7's case.

**7. An unreadable field goes to the owner, not to a fabricated value.** Where the merchant, the amount, or the tender cannot be read, the entry takes `0.00` or the amount that is known and carries no status marker, since a marker records a debt between people or a future-dated entry still pending, and an unread field is neither; its header carries no scan name or other note about the source, the scan is named in the workspace note and the report, and the run asks.

**8. Two readings are reported, not chosen.** A character that could be read two ways, and whose reading would change an amount, a date, or a payee, is quoted both ways in the report. A line the printer emphasises doubles every stroke, so what looks printed twice is one name read once, and a digit that still shows two shapes is settled by the row that must agree with it. A run of one repeated digit is where a read slips, so an identifier or an amount is counted character by character rather than eyeballed, and that count is checked against a width the mapping states or the row's own arithmetic demands: a `004100019` item code reads nine digits, not the eight an eye reports.

**9. Nothing is dropped silently.** Every attachment either produces an entry or is named in the report as unprocessed.

## Procedure

**1.** Read every page, note whether it is a summary, and list the transactions it holds with the text each one prints.

**2.** Transcribe the printed fields of each transaction: payee, date, amounts, item names, identifiers, tender. Settle the time through `../ingest-time/SKILL.md`.

**3.** Resolve the payee (`../ingest-payee/SKILL.md`) and the printed key set (`../ingest/id_mappings.yml`), and hand the printed tender and any payment number to `../ingest-payer/SKILL.md` without recording the number.

**4.** Build each entry, leaving the metadata to `../ingest-tags/SKILL.md` and the itemization to the aspect that owns the accounts involved.

**5.** Flag every page you could not read, quoting both readings.

**6.** Hand the entries to `../ingest/SKILL.md` and the unprocessed attachments to the report; the check loop is `../fix-journals/SKILL.md`; the bank of worked blocks is `../ingest/examples.md`.

## Worked example

```hledger
2025-03-04 ! unknown  ; activity: consumption, time: 12:00, timezone: UTC+08:00
    equity:unknown                             0.00 HKD
    assets:digital:Octopus cards:<uuid>        0.00 HKD
```

## Stop and ask

- A field that decides money — an amount, a date, or a payee — is illegible, or two readings disagree in a digit.
- The page shows a card, wallet, or account number that no mapping covers; name the kind of number, never the number.
- An attachment produces no entry, or an entry rests on a page that is missing.
- A receipt and its scan disagree on the payee, the date, or the total.
