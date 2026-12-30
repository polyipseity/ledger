---
name: ingest-payer
description: Rules for deciding whether a receipt's payment is the owner's and which account settles it, using the printed-number lookup, the journal-frequency test, and the 50.00 HKD threshold.
---

# ingest-payer

This skill decides if the owner paid a slip and which account pays the bill. It picks the search for a number on the slip and tests if the ledger can prove an account from the map. The payer is the person or account that paid. The end-of-run shared-consumption question in `../ingest/SKILL.md` is independent and never changes who paid.

For name and mask, see `../ingest-payee/SKILL.md`. For page text, see `../ingest-attachments/SKILL.md`. For a cost shape with another person, see `../ingest-lending/SKILL.md`. For who may hold a secret, see `../../instructions/security.instructions.md`. For how to run a secret command, see `../../../README.md`. For the full flow, see `../ingest/SKILL.md`.

## When to use

A slip has a tender or a number on it, and the source does not give the paying account. This skill settles if the owner paid and which account must pay the bill before the block is written. Send a slip paid by another person to `../ingest-lending/SKILL.md`.

## Rules

**1. The payer is the person or account that paid.** For the merchant side, see `../ingest-payee/SKILL.md`. This skill must settle who paid and which account must pay the bill. Read the way the bill was paid (the tender) and any number on the slip. For page text, see `../ingest-attachments/SKILL.md`. `assets:digital:Octopus` is the Octopus app wallet and `assets:digital:Octopus cards` the physical card; they are separate accounts, so the tender names which one paid. A bill shared with another person prints whichever card settled it, so a tender that resolves to no card of yours never proves you paid: the owner's answer decides, and `../ingest-lending/SKILL.md` shape (b) then carries no payment posting. A wallet tender the book holds no account for, such as `支付寶` or WeChat Pay, is that same case: the owner names who paid, and the friend who funded it takes the equity posting.

**2. Pick one exact search for the number on the slip.** Run `bun run secrets reverse <value>` for a full value. Take `bun run secrets reverse --suffix <value>` for a tail of at least four. Use `bun run secrets reverse --prefix <value>` for a head of at least four. When you are not sure of the read, run `bun run secrets reverse --near <value>` for a value of at least six. A head or tail search must match the print as written and can give only `UUID` keys in map order. The exact search can give every match. Use a near search for six or more and skip any value under six.

**3. Keep the print exact.** Pass the exact print as the needle; never trim or pad it to force a match, and do not normalize a mask or separator. A head or tail under its floor cannot be used. Never record the number itself: a search can give only `UUID` keys. A masked card number that no map resolves still carries the card tender, so run the frequency test of rule 4 over the card accounts under that tender: use the account at any amount when exactly one passes, and otherwise stop the slip and ask. Rule 7's cap does not apply once that test leaves one account. One card account can print more than one ending, because a phone wallet presents a device number of its own and a replaced card brings a new one, so an ending that resolves to no key never rules that account out.

**4. Use the frequency test to prove the owner.** A `UUID` counts for the owner only when it does pass this test. In the twelve months that end at the month on the slip, the `UUID` must be the paying posting under the account tree of the tender on the slip. It must do so in at least three separate entries across at least two months. Leave out any `opening balances` or `closing balances` row, and any reward or points account. One sighting, a posting only at the boundary, a tie between accounts, or the last entry alone is not proof.

**5. The frequency test can cut more than one key to one.** When a search can give more than one key, run the test on each. Use a key only when one is left. No key, more than one key that does not cut to one, or a daemon that is not up must stop the slip and ask.

**6. Ask who paid when another person paid, before you write.** Ask who paid. Send the booking to `../ingest-lending/SKILL.md`, with shape `(b)` when another person paid, or the shape its rules give when the owner will repay. Ask for the person and the split when the slip does not give them, and ask if the owner will repay when the slip does not make that clear. If no lending shape fits the slip, stop and ask instead of making one up.

**7. A slip with no number to search falls back to the tender and the `50.00 HKD` threshold.** Without a number you can use, use the tender on the slip. An amount more than `50.00 HKD` (or the same in another currency) must ask the owner; `50.00 HKD` or less assumes personal; pick the account the test can prove. For money in another currency, use the `HKD` equal on the slip or a rate already in the ledger near that date. With neither, treat the amount as above the cap and ask. An unknown tender must ask no matter the amount. `assets:cash` is the one cash account in the prelude and needs no `UUID` frequency test, yet the amount rule still holds when no number is there. A receipt class that prints no tender at all is asked once: the answer is written as a comment on that payee's `../ingest/id_mappings.yml` row, so a later slip of the class never asks again.

**8. Use the daemon, not a local decrypt, to search a value.** Follow `../../instructions/security.instructions.md` for secret custody and `../../../README.md` for the command list. When the daemon is not up or is locked, the slip must stop and ask, with no guess to fall back on.

**9. Report what the run found, never the number.** Write `payment resolved by mapping` when the map gave the account. Write `payment assumed personal under threshold` when the cap set it. For a slip that must stop, add one report bullet for its source row. Never report the number on the slip or any secret value.

## Procedure

**1.** Read the tender and any number on the slip. Take the amount and currency, and the date, as written; take page text from `../ingest-attachments/SKILL.md` for a page.

**2.** When the number is one you can search, use the search from rule 2 on the exact print. Read only the `UUID` keys the command can give.

**3.** Run the frequency test on every key it can give, and keep a key only when one is left. No key, or more than one key that does not cut to one, must stop the slip and ask. A key that does not pass the test, or a daemon that is not up, must also stop the slip and ask.

**4.** Send a slip paid by another person through `../ingest-lending/SKILL.md` and rule 6 before you pick any owner account.

**5.** With no number you can use, use the tender on the slip and the cap. Treat a known tender at or below `50.00 HKD` as personal, and ask on anything else.

**6.** Pick the account only from the one key the test left, and report a map match or the assumed cap with the words in rule 9. Hand the block to `../ingest/SKILL.md`; the check loop is `../fix-journals/SKILL.md`.

## Worked example

A bakery slip for `38.00 HKD` has an Octopus tender and no number on it. The tender is known and the amount is at or below `50.00 HKD`, so the run must report `payment assumed personal under threshold`. The Octopus card whose postings recur through the ledger pays the bill.

```hledger
2025-03-04 Example Bakery  ; activity: eating, time: 12:30, timezone: UTC+08:00
    expenses:food and drinks:snacks         38.00 HKD
    assets:digital:Octopus cards:<uuid>    -38.00 HKD
```

For a number on the slip, run the exact search and report `payment resolved by mapping`. When another person paid the slip, ask who paid and go to `../ingest-lending/SKILL.md`.

## Stop and ask

- A number you can search with no single map match, or more than one key the test cannot cut to one.

- A daemon that is down or locked.

- A match that is not the owner or does not come back in the ledger.

- No frequent account, or more than one account in a tie, for the tender.

- An unknown tender.

- An amount over the cap with no usable number.

- Money not in `HKD` with no equal on the slip and no rate in the ledger near that date.

- A person the slip does not name, or a split or plan to repay that is not clear.

- A number that no map covers.
