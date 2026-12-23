---
name: ingest-income
description: Use when money comes to the owner, whether a salary, wage, freelance or tutoring payment, scholarship, interest, refund, or chargeback, and the entry has to say which side of the ledger it belongs on.
---

# ingest-income

This aspect decides what money coming in contributes: whether it is revenue in its own right or a reversal of an earlier expense, which account receives it, and how a withheld amount is separated from the gross. `ingest` owns intake, matching, the add/update/no-op decision, and the validation gate; `../../instructions/transaction-format.instructions.md` owns the syntax; `../../instructions/accounts.instructions.md` owns the account meanings; `../fix-journals/SKILL.md` owns the check loop.

## When to use

A statement row, payslip, invoice, or notification that increases an asset with money the owner keeps. A platform sale's gross, fee, and payout are `../ingest-platform/SKILL.md`'s, a second commodity is `../ingest-currency/SKILL.md`'s, money lent and repaid is `../ingest-lending/SKILL.md`'s, and money moving between the owner's own accounts is a transfer, never revenue. A refund the owner issues to a counterparty is `../ingest-platform/SKILL.md`'s.

## Rules

**1. Revenue or reversal.** New money is revenue. Money returning for something already bought is a reversal, posted negative to the same expense account, in the month the money arrived; it never reopens a closed month. A chargeback is a reversal.

**2. Gross before withheld.** A payslip that prints gross and a withheld amount posts the gross to revenue and the withholding to its own declared account. A net-only figure posts what arrived, and the difference is not invented.

**3. Interest and rewards are revenue.** A statement credit that offsets a purchase is a reversal instead; the printed wording decides, not the account.

**4. The receiving side names the account.** The money side is the actual bank, card, or wallet account, and the revenue or reversal is the other posting.

**5. No netting across classes.** A row holding a salary and a reimbursement for expenses advanced is two claims, each with its own account.

## Procedure

**1.** Read the printed description, the amount sign, and the account that received the money.

**2.** Decide revenue or reversal from the description, and stop when the wording supports both.

**3.** Pick the account from `../../instructions/accounts.instructions.md`, taking the most specific leaf the source supports.

**4.** Post the money side and the revenue side with the tags `../ingest-tags/SKILL.md` requires, then hand the claim back to `ingest` for matching and the gate; the bank of worked blocks is `../ingest/examples.md`.

## Worked example

A payslip prints a salary of 20 000.00 HKD, paid into the bank at 12:00:00:

```hledger
2026-06-30 <employer-uuid>  ; activity: paycheck, time: 12:00:00, timezone: UTC+08:00
    assets:banks:<bank-uuid>:HKD current   20 000.00 HKD
    revenues:incomes:work                 -20 000.00 HKD
```

A card prints `REFUND` at 13:00:00 for a 50.00 HKD meal:

```hledger
2026-07-02 Generic Cafe  ; activity: eating, time: 13:00:00, timezone: UTC+08:00
    expenses:food and drinks:dining        -50.00 HKD
    liabilities:credit cards:<uuid>         50.00 HKD
```

## Stop and ask

- The description supports both revenue and reversal.
- A refund names a purchase the ledger does not hold.
- A withheld amount has no declared account to carry it.
- The payer is a person, and whether it is a gift, a loan, or income changes the account.
- Only a net figure is printed and the gross decides the account.
