---
name: migrate
description: Close a month and open the next in the hledger ledger — run the boundary tool, verify the closing zeroes every balance while the opening restores it, and repair broken month boundaries in ascending order. Use for monthly migration, month-end closing, opening-balance repair, or a boundary that the verifier reports as missing or mismatched.
---

# migrate

A month boundary is two generated transactions: a `closing balances` at the end of one month and an `opening balances` at the start of the next. `scripts/clopen.py` derives both from the month's own balances, and this skill runs it, verifies the result, and repairs a chain that is already broken. The syntax of a boundary transaction is `../../instructions/transaction-format.instructions.md`'s, the command surface is `../../../AGENTS.md`'s, and a journal that does not parse is `../fix-journals/SKILL.md`'s.

## Prerequisites

- The month that ended is final: every transaction of it is entered and `bun run check:journal` is clean, because a closing is only as correct as the entries it sums.
- The working tree is clean, so the diff the tool writes is the only change in it and can be read as one.
- A boundary is written once. A second run refuses a month that already carries one, so a second run never means "try again": it means the first one is wrong, and that is a repair, not a retry.

## The invariant

The closing transaction zeroes every account whose hledger type is Asset, Liability, or Cash (never expenses or revenues, which hledger's own `close` does not touch, and never `equity:opening/closing balances` as a required line) and asserts each posting to zero, keeping the net on `equity:opening/closing balances`; the next month's opening transaction restores exactly those balances and asserts each one; therefore `opening(M+1)` equals `−closing(M)` for every account and commodity.

A wrong closing invalidates the next opening, so the two are repaired together and no edit touches one side alone. `uv run --locked -m scripts.clopen verify` reports every disagreement with that invariant as one defect line, and §Repairing a broken chain turns one defect into one repair.

## Procedure

**1.** `uv run --locked -m scripts.clopen close <YYYY-MM>`, naming the month that ended.

**2.** `uv run --locked -m scripts.clopen verify`, which prints one `journal:month: kind: detail` line per defect and exits 1 while any stands.

**3.** `bun run format:journal`, because the written block joins the journal's own text and the formatter sorts and reflows it.

**4.** `bun run check`, the static gate, before reporting anything.

The tool computes the boundary with hledger's own `close` and writes the result back rather than printing it to the terminal, so no figure passes through a copy step.

| where | header | postings |
| --- | --- | --- |
| appended to the month that ended | its last date, `closing balances` | every account in scope, amount negated, `= 0.00 <CUR>`, then the net on `equity:opening/closing balances` |
| inserted into the month after it | its first date, `opening balances` | the same accounts with the same figures, `= <amount> <CUR>`, then the net on `equity:opening/closing balances` |

Both headers carry `clopen:`, `time:` (`23:59:59` closing, `00:00:00` opening), and `timezone: UTC+08:00`, and the formatter sorts those tags. The net lands on `equity:opening/closing balances` in one of two forms, both of them normal output: a single line with no amount, which hledger infers, or one line per commodity with the amount written out. A block showing either form is never rewritten to match the other. The closing is appended to the end of its journal; the opening is inserted after the last `include` line, so the prelude still loads first. When the next month's journal does not exist, it is created with the current one's `include` lines and the opening.

## What clopen refuses

It processes each journal on its own, so a refusal in one journal family does not stop the other, and every refusal is information rather than a failure: the message names the file and the reason.

- **An existing closing** — the computed closing header is already in the month's journal, so the month was closed before. Nothing is written for that journal and the run exits 1; compare the existing boundary with the month's balances in §Repairing a broken chain instead of adding a second one.
- **An existing opening** — the next month already carries the opening this run would write, so the pair exists. Both refusals happen before either file is touched, so the month is left whole.
- **A journal hledger cannot parse** — the run fails for that file with hledger's message and writes nothing. Fix the journal first (`../fix-journals/SKILL.md`); no tool repairs a parse error by writing a boundary over it.
- **A period with no journal** — nothing is found, nothing is written, and the exit code is 0. That is not a migrated month: only `uv run --locked -m scripts.clopen verify` says whether a month has its boundaries.

## Journal families

`self.journal` and `self.alternatives.journal` are separate families with separate chains, and a boundary is only ever compared with the boundary in the previous journal of the same family — the previous one that exists, since a month the family skips keeps the link across the gap, and only an unreadable journal breaks it. `uv run --locked -m scripts.clopen close <YYYY-MM> <filename>` keeps the run to the family that filename names, and each further filename adds a family; a bare run covers every family the month has. One month can therefore be migrated in one family and not the other, and a family that was dormant for a month must not be resurrected silently: when the month's journal exists but the family was never used in it, name the other family as the only filename rather than letting a bare run create a boundary for a journal nobody is keeping. The verifier reports each family independently.

A family's two bounds come from its months at or before the current one: the opening bound is the newest month that opens, and every month at or before it must open; the closing bound is the newest month that closes, and every month at or before it must close. A month after both bounds is the family's live tail and expects neither block, so a family that closed June and carries transactions from July onwards is reported as `pending: <journal>: <months>` rather than as defects: the ledger has simply not been transcribed that far, and a pending line never changes the exit code. A month at or before either bound that misses that block is a defect, a closing with no opening is one at or before the current month because the tool writes the two together, and so is any boundary in a month after the current one. `scripts/clopen.py` owns the rule. Closing a pending month revives the family with a new journal, so whether the family continues is the owner's answer, not a repair: ask, and report the question instead of choosing.

## Future months

A month after the current month may exist as a scaffold — the `include` lines and nothing else — and must carry no boundary transaction: a closing there would assert balances that month cannot know, and an opening there would restore a closing that does not exist. `uv run --locked -m scripts.clopen verify` reports either as `unexpected_boundary`. The `close` subcommand is run for the month that ended and never for the month in progress, which would leave an opening in the month after it. The current month is the month of the last commit's committer date; `--now <YYYY-MM>` overrides it when that date names the wrong one: pass it the month in progress, never the month just closed, which would turn the opening just written into a future month's boundary.

## Never hand-copy output

Never transcribe another tool's boundary output into a journal, never type a boundary transaction in an editor, and never migrate two months in one step: each opening is the previous closing negated, so a batch hides which of the two a wrong figure came from. The tool exists because hand-copying lost postings, and the months it left unclosed in this repository still have to be repaired one pair at a time.

## Validation and report

Run, in order:

```sh
uv run --locked -m scripts.clopen verify
bun run format:journal
bun run check
```

A clean chain prints no `journal:month:` line, prints one `pending: <journal>: <months>` line for each family that has months after both of its bounds, and logs `0 boundary defect(s) for <YYYY-MM>`; a pending line is information and not a defect. Any defect line is one repair and belongs in §Repairing a broken chain. Report the months migrated and the journal families they were migrated in, the verifier's output verbatim (its defect lines, or the zero count), and the result of `bun run check`. §Examples shows the pair as the tool writes it, and a month whose closing was missing.

## A chain that is already broken

Read §Repairing a broken chain before the first repair. It holds the ordering law, one remedy per defect kind, the escalation rule, and the boundary between a broken journal, which is `../fix-journals/SKILL.md`'s, and a broken chain, which is this skill's.

## Repairing a broken chain

The invariant above is what a whole chain must satisfy; a repair is one step toward it, not a licence to edit boundaries by hand. `uv run --locked -m scripts.clopen verify` prints one `journal:month: kind: detail` line per defect and exits 1 while any stands, so its output is the work list and the report.

## The ordering law

Repair the oldest defect first. Every later month's opening was derived from an earlier closing, so regenerating a month while an earlier one is still wrong writes the same error forward. Re-run `uv run --locked -m scripts.clopen verify` over the whole chain after each month, and never batch two months into one change: the difference between two verifier runs is what proves the repair did what it claimed. A month that cannot be read breaks its chain in both directions, so its neighbours are never compared across it and their defects wait until it parses.

## One remedy per defect kind

| kind | what the verifier saw | remedy |
| --- | --- | --- |
| `missing_closing` | a past month at or before the family's closing bound has no `closing balances` transaction (a month after both bounds is listed as `pending:`, not as this defect) | `uv run --locked -m scripts.clopen close <that month>`, then re-verify. It writes that month's closing and the next month's opening together, or refuses when the next month already carries an opening, in which case delete that opening first and run it again. Do not expect a stale opening afterwards: either the tool wrote the right one or it wrote nothing. The next defect is the same one a month later — `missing_closing` for the following month, `missing_opening` where a following journal was left without one — because the chain is closed in ascending order, one month per run |
| `missing_opening` | a month at or before the family's opening bound, or, at or before the current month, carrying a closing, has no `opening balances` transaction | an opening is written by the run for the month **before** it: `uv run --locked -m scripts.clopen close <the month before it>`. Naming the month in the defect line closes that month instead and creates the month after it, which is the `unexpected_boundary` write §Future months forbids. When the earlier month still carries its closing, that command refuses, because it would rewrite the pair that closing belongs to: delete both boundaries of the pair, run `uv run --locked -m scripts.clopen close <the month before it>` and say in the report why the pause was forced |
| `opening_mismatch` | an opening does not negate the previous closing, per account and commodity | measure before touching either: `node_modules/.bin/hledger register -I <account> -f ledger/<year>/<year>-<month>/self.journal` over the month of the closing gives the balance the opening has to negate, so the account decides which side is stale. Then delete both boundary transactions of that pair — a hand edit, so report it — and run `uv run --locked -m scripts.clopen close <month of the closing>` to derive them again from one set of balances. The regenerated pair is the confirmation, not the argument: `git diff` shows which side moved, and the side that was already the tool's own output comes back byte-identical. When both sides move, neither was the tool's output, the diff identifies nothing, and the figure from `register` is the only evidence — say in the report that both boundaries were rewritten |
| `closing_not_zero` | a closing posting has no assertion, asserts something other than zero, or does not negate the month's balance | find the account with `node_modules/.bin/hledger register -I <account> -f ledger/<year>/<year>-<month>/self.journal` and compare it with the posting. Regenerate the pair rather than correcting the figure, and never weaken the assertion to match it |
| `closing_incomplete` | an account in scope carries a non-zero balance and the closing has no posting for it | regenerate the pair. A posting added by hand repairs the account and leaves the next opening short of it, which is the same defect a month later |
| `unexpected_boundary` | a month after the current month carries a boundary | delete that transaction, and stop: a boundary there means the tool ran for the month in progress. Never create a month to hold it |
| `unreadable` | hledger could not read the journal, or the month directory is not a calendar month | fix the parse error first (`../fix-journals/SKILL.md`), then re-verify; the directory name is not the diagnosis if the file also fails to parse |
| `boundary_unordered` | a boundary is not the month's first or last transaction, or its date, `time:` tag, or count is wrong | correct the date and the position only: opening on the month's first day and first in the file, closing on its last day and last in the file, `time:` `00:00:00` and `23:59:59` respectively. Two boundaries of one kind mean one is stale — compare both with the previous journal in the family before deleting either |

Regenerating always means the same three moves: delete the affected boundary transactions, `uv run --locked -m scripts.clopen close <month of the closing>`, `bun run format:journal`. Deleting a transaction is a hand edit even when the tool then rewrites it, so the record of it is `git diff` against HEAD: every journal is tracked and the prerequisites require a clean tree, so a committed boundary has a baseline and its removal shows up there. A boundary that was never committed has none, which is one reason for the clean tree — if the tree is not clean, quote the block in the report before deleting it.

## Escalation

Stop and report when the month just repaired still reports the defect it was repaired for, or when two consecutive verifier runs disagree about that month's pair. A defect that appears in a **later** month is not a regression: re-deriving a closing changes the next opening, and with it that month's balances, so `closing_not_zero` and `closing_incomplete` there — and `opening_mismatch` past it — are the expected ripple of a correct repair, repaired in the same ascending pass, one month at a time. A second attempt at the same command is not a diagnosis, and a chain that changes class at or before the repaired month is a question for the owner.

## Hand-off

A journal that does not parse, or an assertion inside a transaction that is not a boundary, is `../fix-journals/SKILL.md`'s job; a chain that parses but does not close is this skill's, and an assertion on a closing posting is this skill's too, because it is repaired by regenerating the pair (`closing_not_zero`). `bun run check` failing on an account, payee, tag, or commodity is never a boundary defect, and no repair here changes one.

## Examples

Two boundaries in the shape the tool writes them, and one month whose closing went missing. Accounts, UUIDs, and amounts are placeholders; the invariant above is what the figures have to satisfy.

## A clean month

`uv run --locked -m scripts.clopen close 2025-12` appends the closing to `ledger/2025/2025-12/self.journal` and inserts the opening into `ledger/2026/2026-01/self.journal` after its `include` line, creating that journal from the December one's `include` lines when it does not exist yet.

```hledger
2025-12-31 closing balances  ; clopen: , time: 23:59:59, timezone: UTC+08:00
    assets:banks:<bank-uuid>:HKD savings        1 000.00 HKD = 0.00 HKD
    assets:cash                                   200.00 HKD = 0.00 HKD
    liabilities:credit cards:<card-uuid>         -500.00 HKD = 0.00 HKD
    equity:opening/closing balances

2026-01-01 opening balances  ; clopen: , time: 00:00:00, timezone: UTC+08:00
    assets:banks:<bank-uuid>:HKD savings        1 000.00 HKD = 1 000.00 HKD
    assets:cash                                   200.00 HKD = 200.00 HKD
    liabilities:credit cards:<card-uuid>         -500.00 HKD = -500.00 HKD
    equity:opening/closing balances
```

`uv run --locked -m scripts.clopen verify` reports no defect for these two months, and `bun run check` passes on the reflowed file.

## A missing closing

The same December journal, holding those three balances and no boundary, verifies as `missing_closing` only while a later month's closing sets the family's closing bound; a December after both of the family's bounds is reported under `pending:` instead (§Journal families). While the bound reaches December, it verifies as:

```text
ledger/2025/2025-12/self.journal:2025-12: missing_closing: no closing balances transaction
```

`uv run --locked -m scripts.clopen close 2025-12` then writes the pair above, `bun run format:journal` reflows it, and the verifier reports no defect. The opening is written in the same run as the closing, so the pair never exists half-made; §Repairing a broken chain has the case where it already did.
