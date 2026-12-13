---
name: ingest-transfer
description: Use when money moves between the owner's own accounts — a bank to bank transfer, a card payment, a withdrawal, a deposit, or a wallet top-up — so the entry carries no expense and no revenue.
---

# ingest-transfer

This aspect decides what a movement between the owner's own accounts contributes: which two accounts it joins, how a movement printed twice is claimed once, and when a fee is its own posting. `ingest` owns intake, matching, the add/update/no-op decision, and the verification gate; `../../instructions/transaction-format.instructions.md` owns the syntax; `../../instructions/accounts.instructions.md` owns the account meanings; `../fix-journals/SKILL.md` owns the check loop.

## When to use

A statement row whose counterparty is another account the preludes declare, a credit-card payment, a cash withdrawal, a deposit, or a wallet top-up. An Octopus reload is `../ingest-octopus/SKILL.md`'s, a movement that changes commodity is `../ingest-currency/SKILL.md`'s, a loan or a shared bill is `../ingest-lending/SKILL.md`'s, and a refund or a salary is `../ingest-income/SKILL.md`'s.

## Rules

1. **Two accounts, no third side.** A transfer posts the amount out of one asset or liability and into another, so the entry never touches an expense or a revenue account.
2. **One movement, one claim.** A sending row and its receiving row are two views of one movement. Claim it once, keyed on the amount, the two accounts, and the date, and the mirror row then takes `no action` because the entry already encodes it.
3. **A card payment clears the liability.** Paying a card bill posts from the bank to `liabilities:credit cards:<uuid>`, and it never repeats the purchase expenses the statement already holds.
4. **A fee is its own posting.** A transfer fee, a wire charge, or a withdrawal fee posts to `expenses:fees`, never folded into the moved amount.
5. **A wallet top-up is not spending.** The bank or cash side decreases and the wallet increases; the purchase that empties the wallet is its own claim later.

## Procedure

1. Read the description and the sign, and name the two accounts the movement joins.
2. Check whether the mirror row is already in the ledger on the same day for the opposite amount; if it is, claim the movement once and note the pair.
3. Post the two sides with the tags `../ingest-tags/SKILL.md` requires, then hand the claim back to `ingest` for matching and the gate.

## Worked example

A current-account statement prints `TRANSFER TO SAVINGS -1 000.00 HKD` at 09:15:00, and the savings statement prints `+1 000.00 HKD` that day:

```hledger
2026-07-03 <bank-uuid>  ; activity: transfer, time: 09:15:00, timezone: UTC+08:00
    assets:banks:<bank-uuid>:HKD savings      1 000.00 HKD
    assets:banks:<bank-uuid>:HKD current     -1 000.00 HKD
```

## Stop and ask

- A counterparty is not an account the preludes declare, so it may be a purchase or a loan instead.
- Two same-amount movements on one day would let the pair be matched wrongly.
- The two sides print different amounts, which means a fee or a rate the source did not print.
- A card payment's amount does not match the statement balance it is said to clear.
- A movement crosses a month boundary and the printed days differ.
