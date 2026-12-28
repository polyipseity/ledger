---
name: ingest
description: Ingest financial source material (receipt, invoice, email, statement, app history, CSV, screenshot, OCR text) into the hledger ledger as new, updated, unchanged, or (rarely) removed transactions. Use for any request that brings outside data into the journals. Routes to ingest-* aspect skills for transaction-type rules.
---

# ingest

This file takes one page from outside and settles what it becomes in the book. It finds which record fits a row, picks one of four choices, and sets what the run reports.

This file has intake and matching. It also has the choice for each row and the batch rule. It has the rule for a page no routing table row names and for a later page. The workspace and the gate below are in it too. The accounting shape and the rules for decisions on each class of transactions and receipt payer case belong to the sixteen aspect skills beside it. Time identification is `../ingest-time/SKILL.md`'s. Those skills are reached through the routing table rather than restated here. The syntax rule is in `../../instructions/transaction-format.instructions.md`; the way to edit is in `../../instructions/editing-guidelines.instructions.md`; and what to run is in `../../../AGENTS.md`.

## Inputs and claims

Before anything is written, take this field list off the page and note for each field whether the page wrote it or left it out. The list is the date, the signed amount and what it is counted in. It also carries every printed time candidate and whether it shows minutes or seconds, plus any clock in the filename. `../ingest-time/SKILL.md` chooses what the entry records. It holds who paid or who was paid as written. It also has each printed line, every written number and the way the row came in. That way is the app, bank or card page, alert, email or page that made it.

**The way the bill was paid and its written number join that field list.** Take both as the page has them and note when one is out.

**One row from a page is one claim**, and the claim is only what that field list has. `../ingest-import/SKILL.md` turns a file, email or history into claims. A row with two moves is two claims.

**Write the marks on the page as they are.** A mark you cannot see is not changed into one you can see. Do not fill in a short name. A field the page does not have is out and is in the report. A good guess is as wrong as a value you made up. A branch name, region, or terminal code on a printed merchant is ignored before the payee lookup, so it enters neither the payee nor `./payee_mappings.yml`, and Octopus is the Octopus app wallet while Octopus cards is the physical card.

**A row has no account work yet.** The account, name, tag and line are for the file that owns them to add. The state mark is for `../../instructions/transaction-format.instructions.md` to set.

## Target journal

`ledger/<year>/<year>-<month>/<name>.journal`, and the month is the date of the record. That date is the day the money went, never the day you read the page or got it. The month tree has `self.journal` and `self.alternatives.journal`. Each record is in the file for its month.

- **The liquid stream is the default.** `self.journal` gets any bank, cash, card, wallet, reward or object row. `self.alternatives.journal` gets only an illiquid holding. `../../instructions/alternatives-journal.instructions.md` has the rule.
- **No record is in a year file, `ledger/index.journal`, or a prelude.** The first two include and the third declares. `../../instructions/architecture.instructions.md` has the tree. The rule for where to put a file is in `../../instructions/editing-guidelines.instructions.md`.

## What to do

There are four choices. Each row has one, and each has a test for it:

**1.** `no action` when an old record has all that the page has. It has the same date, amount, name and printed line. The numbers and time marks match too. Report the match and change nothing.

**2.** `update` when a match exists and the page adds or fixes a field. Such a field is a time gap inside the aspect's window, a `duration:`, a printed line or a written number. It is also a name map or an amount the page does not match. Change only a line or two and keep each line the page does not touch. The file with the rule has the field a match may touch. `../ingest-statement/SKILL.md` and `../ingest-octopus/SKILL.md` each have it for their row.

**3.** `add` when no record in the book is for the row.

**4.** `remove` is only for a duplicate. Use this choice also when the owner took the page back or no page can fix a record. Always go through `../ingest-remove/SKILL.md`. Its evidence-test and balance-sweep run before you cut anything.

**An amount the page does not match is a change.** The record and the page are still about one row, so set the value there. Use remove only for a row that should not be there at all. The match steps below keep a record from another place out of that fix.

The run does the same thing if you do it twice. If you go over the same page again, the run has no `add` and no `update` row. A row for a step the first pass took means you cannot find the first pass record. That is a fault, not a row to skip.

## Later documents

When a page after the first fills in, fixes or goes against a record the first page made, change the record rather than make a copy. The more specific source wins a field, on the confirmation the owning aspect requires. A statement wins the time, the date and the amount it prints. A receipt wins the items and the printed venue. Confirmations win the time. The time shape and precision are `../ingest-time/SKILL.md`'s.

Two pages just as exact that disagree stop the row. When the run does a fix, list it as an `update` in the report with the value before and after. Keep the old value in the workspace so the owner can see what it was and why. A date change across a month boundary has the same yes as any other date change. If the closed month loses the record, run the boundary fix `../migrate/SKILL.md` has. A change there breaks the closing block and the opening that comes after it.

## Matching procedure

**1.** Take each match from the managed binary, scoped to the day of the row: `node_modules/.bin/hledger print -f ledger/index.journal -O json 'date:<YYYY-MM-DD>'`. When the book file will not load, fall back to `rg -n -e '<YYYY-MM-DD>' -e '<printed amount>'` over the month file. Hand the load failure to `../fix-journals/SKILL.md`.

**2.** Match on the date, the signed amount and the name the row resolves to (`../ingest-payee/SKILL.md`). The amount is the one on the line the money went through: the bank, card, wallet or cash side. Never take the first or biggest line of the record. The one number on the page is on the record twice, plus on the cost side and minus on the side that paid. So the amount of the record is one line, not a sum.

Check each match on those keys. A match that is off on the date by more than a day is not a match. A row with no match is an `add`. When a match is one day out and its amount is not the same, the result is an `add` too. Correct an amount only on the same day. If a match has the same name and date while the amount is not the same, `../ingest-statement/SKILL.md` rules: say both numbers and write it only on a yes. One that has the same date and amount while the name is not the same stops the row instead, because one of the two is wrong.

**3.** Match the time by the range its class gives: the written minute for transport, and ±90 minutes from the written time for dining and shopping. The time used for the class window is the one `../ingest-time/SKILL.md` selects. A bank row uses the weaker order `../ingest-statement/SKILL.md` has. A reload is never matched by a window at all (`../ingest-octopus/SKILL.md`).

**4.** Read the header line of each match still in play before you act. Never act on a read from earlier in the run.

**5.** Pair one record with one row and one row with one record. A claim that several candidates fit equally stops the batch. So does a second row that comes to a record another row already has; §Stop and ask has both cases.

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
| the time to record, an interval or timestamp, or a filename carrying a clock | `../ingest-time/SKILL.md` |
| a photo, PDF, screenshot, or the OCR text taken from one | `../ingest-attachments/SKILL.md` |
| an existing entry to delete | `../ingest-remove/SKILL.md` |

Read this file, then only the aspects the routing table names. Every claim also routes to `../ingest-time/SKILL.md` before a block is written. A picture of a receipt still routes to `../ingest-attachments/SKILL.md` for the page. It also routes to `../ingest-food/SKILL.md` when print lines exist, and to `../ingest-payer/SKILL.md` when a tender prints. A wallet row routes twice as well: `../ingest-statement/SKILL.md` for the credit and `../ingest-octopus/SKILL.md` for the card leg. Never read every aspect at once. A rule that holds for one kind of record belongs in that aspect, not here.

## A page no aspect covers

Never write a page whose class no row names by guess. Take the accounting shape from the nearest aspect, then stop and ask the owner to name the class. Any rule made up once repeats in every later run. The row is `stopped` in the report. Add it, with the page it came from, to the workspace's open questions.

The shape decides, not the file type. A PDF bill and a picture of a bill are one class. A bank page and a bank export are one class too.

Once the owner names the class, record the answer in the same change that writes the record. For a new class, add a row to the routing table and a rule or worked example in the aspect that owns it. If a class already matches an aspect, add the missing rule there. Ask once per class. If an answer stays only in the workspace, it comes back the next time the class appears.

## Batch and delegate

Write one to three claims here directly, one at a time. Settle each before you read the next. For four or more, assign one `ledger-entry-writer` child for each claim. Each child returns a block and its status. Join the blocks. Sort them by date into the target journal. Then run the single gate pass below. In this mode a child never edits a journal, because the join and the ordering are what the batch has to get right once.

## Workspace

The gitignored workspace holds whatever the run tracks between pages and between runs. It holds page text and open questions. The run keeps its own notes too. The layout is for the run to pick. [`../../instructions/workspace.instructions.md`](../../instructions/workspace.instructions.md) governs it. A fact that must stay across a machine change never goes there.

## Validation gate

Run `bun run check:journal` over the ledger. Next run `bun run format:journal`. Then run `bun run check` once for each batch. Never run `bun run format` mid-batch. It reaches files the batch never touched. A check that names files uses the `-m` form. `bun run check:journal` is two commands joined by `&&` (`uv run --locked -m scripts.check && uv run --locked -m scripts.format --check`). A value given to `bun run check:journal` reaches the `scripts.format --check` part. The check step still checks the whole ledger. Name each file by its path from the repository root. Run the check step itself: `uv run --locked -m scripts.check ledger/<year>/<year>-<month>/self.journal`. A check that fails is not for the run to argue with. `../fix-journals/SKILL.md` says what kind it is first, before anything else happens. A month's opening and closing blocks are generated rather than edited. `../migrate/SKILL.md` owns them.

## Report

One table for each run, in page order. It holds one row for each page row, and a row that stopped gets one too:

| column | holds |
| --- | --- |
| source | the file, message, or screen, with the row's number or printed sequence in it |
| action | `add`, `update`, `no action`, `remove`, or `stopped` |
| date | the date the entry takes, `YYYY-MM-DD` |
| payee | the payee line as written: printed identifiers first, the declared payee after |
| amount | the signed amount and commodity, as the journal writes it |
| file | `ledger/<year>/<year>-<month>/<name>.journal` |
| note | one clause: what an update changed, why a row stopped, the named filename-derived time or timestamp fallback, or the account family a new person was assumed to be in |

Every change the run makes goes in the table. A clock time off by two minutes or less is written without asking and still shown. More than two minutes goes in with what it was and what it is now. A moved date or an amount the page says is different also goes in with what it was and what it is now. Each still needs `../ingest-statement/SKILL.md` to say yes.

A row with no match stays in the table and says why. That can mean no record could fit. Or it can mean several entries that the amount, the payee and the time do not separate. A row held by a bullet below is another case. Never drop a row to make the table look done.

Quote a removal as `../ingest-remove/SKILL.md` says. The report lets the owner put the record back.

Every open point is closed before the run ends. One that needs the owner's decision is asked with the question tool, and the answer is written in that same run; one that needs no decision is stated as the fact it is and closes there. The run never ends holding a point it has not asked, and a row that still cannot be settled names the page row it holds and says why no answer could close it.

After the table and its open points, ask once whether anyone shared a consumption row over `50.00 HKD` (or its HKD equal). This question is independent of `../ingest-payer/SKILL.md`'s payer check: list each candidate by date, payee, and amount, ask who shared it, and resolve a recipient name through `./payee_mappings.yml` or [secrets/mappings.yml](../../../secrets/mappings.yml). A confirmed shared bill follows `../ingest-lending/SKILL.md`.

The table is for one run, never a running list. The workspace holds what the run has done and what it still has to do, in any form the agent picks. It ends the run. It does not carry its state to the next one.

## Names and secrets

The table carries UUIDs and the aspects' generic payees. It carries its own amounts too. It never carries a confidential shop name or a wallet or card number. It also carries no bank account number or a bank page's account summary. A scan name that holds one of those stays out as well. When naming a row would need one of those, report the row by its date and amount and time instead.

## Stop and ask

- A printed name no `./payee_mappings.yml` alias or [secrets/mappings.yml](../../../secrets/mappings.yml) pair covers, nor a prelude payee.
- An alias with several targets that the row's amount, items and venue do not separate.
- Several candidate entries that the amount, the payee and the time do not reduce to one.
- A row whose amount matches a record while its name points elsewhere; one is wrong.
- A second row reaching a record another row claimed.
- A sum matching no single posting or several payers' shares.
- An item no approved `./food_translations.yml` entry covers.
- A class no routing table names, or two equally specific sources at odds on one field.
- Any other doubt about the date, amount, payee or posting.

## Learn as you go

Settle a new shop or alias or number shape or line name in the same change that writes the record. `./payee_mappings.yml` and `./id_mappings.yml` are `../ingest-payee/SKILL.md`'s. `./food_translations.yml` is `../ingest-food/SKILL.md`'s. A one-class rule goes under that aspect's Rules heading. Never add a lessons file or a prose rule a test could assert. An unmatched payee stops the record until the owner names its match; the alias joins `./payee_mappings.yml` in that same change, and it goes ahead only afterwards. An unfamiliar page class or field shape goes in the owning aspect or routing table or data file it governs, in that change. A rule the owner states follows the same path in that change. Nothing learned about a page class stays only in the workspace.

## Data files

- In `./payee_mappings.yml`, each printed name without its branch, region, or terminal code maps to a payee the preludes declare, one target unless the row separates several payees.
- Each mapped payee's number order lives in `./id_mappings.yml`, with regex hints for the shapes it accepts.
- Item translations live in `./food_translations.yml`, added only with the owner's approval.
- The shared bank of worked examples lives in `./examples.md`, one for each shape the aspects describe. Read the case matching the aspect before writing rather than building it again from a finished record.

Nothing in this directory is named with the `ingest-` prefix. That prefix names the aspect skill directories beside it. A file with one reads as a skill to every check that reads links or quoted names.
