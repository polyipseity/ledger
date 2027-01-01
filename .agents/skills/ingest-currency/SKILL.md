---
name: ingest-currency
description: Rules for transcribing a currency or points conversion into hledger — the conversion equity pair, the printed rate, and the fee that stays out of it.
---

# ingest-currency

This aspect decides what an exchange contributes: the pair of postings that carry both commodities, the rate the source prints, and the postings around them. `ingest` owns intake, matching, the add/update/no-op decision, and the validation gate; `../../instructions/transaction-format.instructions.md` owns the syntax, `../ingest-tags/SKILL.md` the tags, and `../fix-journals/SKILL.md` the check loop.

## When to use

A source that exchanges one commodity for another: a bank or card foreign-exchange notice, a platform payout settled in a second currency, a points redemption, or a statement row whose two amounts sit in different commodities. A purchase made abroad that is simply charged in another commodity is an expense in that commodity and needs nothing here.

## Rules

**1. Every conversion is one pair.** One posting per commodity on `equity:conversions:<PAIR>`, inside the transaction that moved the money — a sale, a redemption, an exchange — rather than in an entry of its own, as the `2026-01-19` sale and the `2026-04-13` redemption carry theirs.

**2. The pair name is a declared account.** `<PAIR>` is the two commodities in the order `preludes/self.journal` declares them (`HKD-USD`, `EUR-HKD`, `HKD-KRW`, `HKD-_PT/B`, `HKD-_PT/D`, `_PT/E-_PT/F`); a pair with no `account` line stops the entry.

**3. Each commodity balances across the entry, and the pair account keeps a balance.** The two legs sit in different commodities, so they never offset each other: what must cancel is each commodity across the whole transaction, and `bun run check:journal` is the gate that proves it. No `= 0.00` assertion goes on a conversion posting, because the pair subaccount accumulates — `2026-01` opens with 502.16 USD on `equity:conversions:HKD-USD:USD`, and `2025-07-09`'s `HKD-KRW` conversion pairs 85.01 HKD with 14 500.00 KRW.

**4. `rate:` is exact from the printed amounts, and its direction is fixed.** Compute the rate from the two printed amounts to a reasonable number of decimals; the printed rate is the rounded check it must round to, not a value to copy when it disagrees. The rate on a leg converts that leg's commodity into the other, so the leg's amount times the rate equals the other side — never the inverse; a `HKD-USD` entry carries HKD per USD on the USD leg (`128.00 USD × 7.8296875 = 1 002.20 HKD` for a printed `Rate 7.83`), and the `_PT/E-_PT/F` entry carries `_PT/F` per `_PT/E`.

**5. A conversion is not an expense.** Nothing about the exchange itself lands in `expenses:*`; the postings beside the pair are the account that gave up one commodity and the one that took the other.

**6. A fee is its own posting.** A commission or spread charged beside the exchange goes on the payment-fee account — `expenses:fees:Stripe` and `expenses:fees:Buy Me a Coffee` in the `2026-01-19` sale — never folded into a leg, which would corrupt the rate.

**7. Points convert the same way.** A points-for-currency or point-to-point conversion takes the same pair, with `rate: 1` where the source converts one for one (`2026-04-13` turns `_PT/D` into HKD that way), and each points commodity stays in the account that holds it.

**8. A conversion contributes no marker.** The entry's own event decides its marker — the `2026-01-19` sale is `*`, the `2026-04-13` redemption carries none — and the conversion legs never warrant one of their own.

**9. A foreign-currency card charge settles in the card's own commodity.** A purchase charged in another commodity is an expense in that commodity, and its card posting carries that commodity until a card statement prints the settled amount. That statement updates the entry rather than adding one: the card posting takes the settled amount, the expense keeps its printed commodity, and `equity:conversions:<PAIR>` carries one leg per commodity with no `rate:`, because the statement prints two amounts rather than a rate. Until it arrives, the row stands booked at the printed amount and is named as an open amount, so a later document can fill it, and no rate of convenience settles it in the meantime.

## Procedure

**1.** Read the source for both amounts, both commodities, the printed rate, and any fee.

**2.** Match the pair to a declared `equity:conversions` account.

**3.** Write one leg per commodity, each carrying the amount that side of the conversion moves, with the rate on the leg the source prices.

**4.** Add the fee posting, then the accounts the money moved between, and set the activity to `transfer`, since value moves between your own holdings.

**5.** Hand the block to `../ingest/SKILL.md` for the action decision; the check loop is `../fix-journals/SKILL.md`; the bank of worked blocks is `../ingest/examples.md`.

## Worked example

```hledger
2025-03-04 Example Exchange  ; activity: transfer, time: 10:15, timezone: UTC+08:00
    assets:cash                               100.00 USD
    equity:conversions:HKD-USD:USD           -100.00 USD  ; rate: 7.78000
    equity:conversions:HKD-USD:HKD            778.00 HKD
    expenses:fees:banking                       5.00 HKD
    assets:banks:<bank-uuid>:HKD savings     -783.00 HKD
```

## Stop and ask

- A pair with no declared `equity:conversions` account.
- A source that prints no rate, or a rate that contradicts its own amounts.
- A fee the source does not print separately, so the rate and the charge cannot be told apart.
- Two amounts of which only the converted total is legible.
