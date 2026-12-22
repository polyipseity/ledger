---
name: ingest-payer
description: Rules for deciding whether a receipt's payment is the owner's and which account settles it, using the printed-number lookup, the journal-frequency test, and the 50.00 HKD threshold.
---

# ingest-payer

This aspect decides whether a receipt's payment is the owner's and which account settles it. It chooses the lookup for a printed number and tests whether the journals prove a mapped account. The payer is the person or account that paid.

Merchant names and UUID masking belong to `../ingest-payee/SKILL.md`. Page text belongs to `../ingest-attachments/SKILL.md`. Other-person expense shapes belong to `../ingest-lending/SKILL.md`. Secret custody belongs to `../../instructions/security.instructions.md`. The command surface is `../../../secrets/README.md`. The surrounding flow belongs to `../ingest/SKILL.md`.

## When to use

A receipt prints a tender or any printed number, and the source does not supply the paying account. This aspect decides whether the owner paid and which account settles the bill before the block is written. A receipt paid by another person leaves here for `../ingest-lending/SKILL.md`.

## Rules

**1. The payer is the person or account that paid.** `../ingest-payee/SKILL.md` stays the merchant side, and this aspect settles who paid and which account settles the bill. Read the printed payment method (tender) and any printed number off the receipt; `../ingest-attachments/SKILL.md` owns the page text.

**2. The printed number chooses one literal lookup.** A full printed value uses `bun run secrets reverse <value>`. A printed trailing part of at least 4 characters uses `bun run secrets reverse --suffix <value>`. For a printed leading part of at least 4 characters, use `bun run secrets reverse --prefix <value>`. A printed value of at least 6 characters with an uncertain reading uses `bun run secrets reverse --near <value>`. The edge lookups match literally and return UUID keys only in mapping order. Exact reverse returns every matching key, and near matching scores from 6 characters while skipping values under 6.

**3. Lookups take the printed characters as they are.** Pass the literal printed characters and never add or strip characters on the mapping side; no mask or separator is normalized. A leading or trailing part under its floor is unusable. Never record the printed number itself: a lookup returns UUID keys alone, and a printed number that no mapping covers stops the receipt and asks.

**4. The journal-frequency test proves ownership.** A UUID counts as the owner's only when it passes this test. In the 12 months ending at the receipt's month, the UUID must appear as the paying posting under the account tree of the printed tender. It must do so in at least 3 distinct transactions across at least 2 months. Exclude `opening balances` and `closing balances` rows and reward or points accounts. A single sighting, a boundary-only posting, a tie between accounts, or the latest entry alone is not proof.

**5. Several keys are reduced by the frequency test.** When a lookup returns several keys, apply the frequency test to all of them. A candidate is usable only when exactly one key survives. No key, several keys that do not reduce to one, or a failed daemon stops the receipt and asks.

**6. Another person paid, so ask before writing.** Ask who paid. Route the booking to `../ingest-lending/SKILL.md`, using shape `(b)` when another person paid or the shape its rules select when the owner will repay. Ask the person and the split when the source does not state them, and ask whether the owner will repay when the source leaves that unclear. If no lending shape fits the receipt, stop and ask instead of inventing one.

**7. No usable number falls back to the tender and the threshold.** Without a usable number, use the printed tender. An amount strictly above 50.00 HKD (or equivalent) asks the owner; 50.00 HKD or less assumes personal and selects the account the frequency test proves. For another currency, use the receipt's printed HKD equivalent or a rate already recorded in the ledger near that date. With neither, treat the amount as above the threshold and ask. An unknown tender asks regardless of amount. `assets:cash` is the single declared cash account and needs no UUID frequency test, yet the amount rule still applies when no number exists.

**8. Value lookups use the daemon, not a local decrypt.** Follow `../../instructions/security.instructions.md` for secret custody and `../../../secrets/README.md` for the command surface. When the daemon is unavailable or locked, the receipt stops and asks, with no fallback guess.

**9. The run reports the result, never the number.** Write `payment resolved by mapping` when the mapping proved the account. Write `payment assumed personal under threshold` when the threshold assumed it. A stopped receipt gets one report bullet tied to its source row. Never report the printed number or any secret value.

## Procedure

**1.** Read the receipt's printed tender and any printed number. Take the receipt's amount and currency, and the date, as printed; take page text from `../ingest-attachments/SKILL.md` for a page.

**2.** When the number is searchable, run the lookup rule 2 names with the literal printed characters, and read only the UUID keys the command returns.

**3.** Apply the frequency test to every returned key and keep a candidate only from a unique survivor. No key, several keys that do not reduce to one, a key that fails the test, or an unavailable daemon stops the receipt and asks.

**4.** Route a receipt paid by another person through `../ingest-lending/SKILL.md` and rule 6 before any owner account is chosen.

**5.** With no usable number, apply the printed tender and the threshold; a known tender at or below 50.00 HKD assumes personal, and anything else asks.

**6.** Select the account only from the recurring matching candidate, and report the mapping match or the assumed threshold as rule 9 words it. Hand the block to `../ingest/SKILL.md`; the check loop is `../fix-journals/SKILL.md`.

## Worked example

A bakery receipt prints an Octopus tender and a total of 38.00 HKD, with no printed number. The tender is known and the amount is at or below 50.00 HKD, so the run reports `payment assumed personal under threshold`. The Octopus card whose postings recur through the journals settles the bill.

```hledger
2025-03-04 Example Bakery  ; activity: eating, time: 12:30, timezone: UTC+08:00
    expenses:food and drinks:snacks         38.00 HKD
    assets:digital:Octopus cards:<uuid>    -38.00 HKD
```

A searchable printed number instead resolves through the literal lookup and reports `payment resolved by mapping`, while a receipt paid by another person asks who paid and routes to `../ingest-lending/SKILL.md`.

## Stop and ask

- A searchable number that returns no unique mapping match, including several keys the frequency test does not reduce to one.
- A daemon that is unavailable or locked.
- A matched key that is not the owner's or does not recur in the journals.
- No frequent account, or several tied accounts, for the tender.
- An unknown tender.
- An amount over the threshold with no usable number.
- A non-HKD amount with no printed equivalent and no rate in the ledger near that date.
- A person unnamed, or a split or repayment that is unclear.
- A printed number that no mapping covers.
