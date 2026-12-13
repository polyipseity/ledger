---
name: ingest-income
description: Use when a source carries money in — a salary, a wage, a freelance or tutoring payment, a scholarship, interest, a refund, or a chargeback — and the entry has to say which side of the ledger it belongs on.
---

# ingest-income

This aspect decides what money coming in contributes: whether it is revenue in its own right or a reversal of an earlier expense, which account receives it, and how a withheld amount is separated from the gross. `ingest` owns intake, matching, the add/update/no-op decision, and the verification gate; `../../instructions/transaction-format.instructions.md` owns the syntax; `../../instructions/accounts.instructions.md` owns the account meanings; `../fix-journals/SKILL.md` owns the check loop.

## When to use

A statement row, payslip, invoice, platform balance, or notification that increases an asset. A platform sale's gross, fee, and payout are `../ingest-platform/SKILL.md`'s, a second commodity is `../ingest-currency/SKILL.md`'s, and money lent and repaid is `../ingest-lending/SKILL.md`'s.

## Rules

1. **Revenue or reversal.** New money is revenue. Money returning for something already bought is a reversal, posted negative to the same expense account, in the month the money arrived; a chargeback is a reversal.
2. **The reversal takes its own month.** It never reopens a closed month, so the original expense and its reversal can sit in different files.
3. **Gross before withheld.** A payslip that prints gross and a withheld amount posts the gross to revenue and the withholding to its own declared account. A net-only figure posts what arrived, and the difference is not invented.
4. **Interest and rewards are revenue.** A statement credit that offsets a purchase is a reversal instead; the printed wording decides, not the account.
5. **The receiving side names the account.** The money side is the actual bank, card, or wallet account, and the revenue or reversal is the other posting.
6. **No netting across classes.** A row holding a salary and a reimbursement for expenses advanced is two claims, each with its own account.

## Procedure

1. Read the printed description, the amount sign, and the account that received the money.
2. Decide revenue or reversal from the description, and stop when the wording supports both.
3. Pick the account from `../../instructions/accounts.instructions.md`, taking the most specific leaf the source supports.
4. Post the money side and the revenue side, with `time:` at the printed precision.
5. Match against the day's candidates before writing, then run the gate.

## Worked example

A payslip prints gross 20,000.00 HKD, tax withheld 1,200.00 HKD, and net 18,800.00 HKD paid into the bank:

```hledger
2026-06-30 <employer-uuid>
    assets:banks:<bank-uuid>:HKD current   18800.00 HKD
    expenses:fees:Hong Kong Government       1200.00 HKD
    revenues:incomes:work                 -20000.00 HKD
```

A card prints `REFUND` for a 50.00 HKD meal:

```hledger
2026-07-02 Generic Cafe
    expenses:food and drinks:dining        -50.00 HKD
    assets:banks:<bank-uuid>:HKD current    50.00 HKD
```

## Stop and ask

- The description supports both revenue and reversal.
- A refund names a purchase the ledger does not hold.
- Only a net figure is printed and the gross would have to be computed.
- A withholding, levy, or deduction has no declared account.
- The payer is a person, and whether it is a gift, a loan, or income changes the account.
