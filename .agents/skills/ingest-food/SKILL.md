---
name: ingest-food
description: Rules for transcribing a food or drink receipt into hledger — printed itemization, modifiers, fees, vouchers, meal durations, and shared bills.
---

# ingest-food

This skill can settle what a food or drink page adds to the book. It covers which line on the print is a posting, how an extra or a discount joins it, and what time the block has. `ingest` owns intake, matching, the add, update or no-op choice, and the check gate; see `../../instructions/transaction-format.instructions.md` for the journal syntax and posting shape, and `../../instructions/editing-guidelines.instructions.md` for where an entry goes.

## When to use

A restaurant, cafe, canteen, takeaway, bakery, supermarket or app order can print a drink or dish line, a modifier, a service charge or a voucher. The postings land in `expenses:food and drinks:*`. A slip with only a sum has nothing to list here: carry the sum to `../ingest/SKILL.md` unchanged and say so in the report.

## Rules

**1. The print is the list, and one printed amount is one posting.** Every row the print prices — `0.00` included — is its own posting, and every item that row gathers (a slot, a `--` sub-line, a comma-separated pair, a component the print leaves unpriced, a component whose `@` price sits inside the row's own price) is its own `food_or_drink:` value on that posting; write them in print order, and `../ingest-tags/SKILL.md` rule 2 says what formatting does to that order. Never fold the print into one sum, and never stand a placeholder in for a line. A printed total larger than the lines covers another order that shares the print, so the entry books the lines' own sum: the 2026-11-25 HKUST ticket totals `131.00` while its lines add to `65.00`, and `65.00` is what it books. A total the print rounds to a whole dollar is not a larger sum either: the lines keep their own amounts and the difference takes its own posting, so `112.80` of lines against a printed `113.00` books `0.20` as `food_or_drink: rounding`. A `0.00` row whose cut the totals block prints apart, `1 少飯減$1` at `$0.0` against `折扣: -$1.0`, is that reduction's own posting, so the row's own words carry `-1.00`: the amount a row books is the effect the slip's own arithmetic gives it, never the figure printed beside it. The item amounts must also reach the printed total, so a digit that breaks that sum is re-read against the chain's own price for the repeated item, and the two together settle it: on the faded 2026-06-17 Saizeriya bill three 蒜香法包 at the chain's `12.00` each leave `25.00` for the 焗薯粒 row beside it, which is what `364.00` of lines require. A print that stops before its total is booked from the lines it does show, and the report says the total was missing.

**2. Free on paper is free on the print.** A part of a bundle has a `0.00` posting only when the print has it. A drink at no cost is `expenses:food and drinks:drinks`. Do not add a drink the print does not have. Drop a `$0` line that only has the service or the ordering mode (`堂食`, `外賣`, `自取`, `使用二維碼自助點餐`).

**3. Keep a charge apart.** A service charge, a charge to bring the food or a tip is its own `expenses:food and drinks:fees` posting with its words from the print. Never put it into a line.

**4. A modifier joins its item; two items never share one value.** Only what selects or changes an item — a spice, a milk or ice setting, a soup, a filling, a `轉` swap, `走…` — joins that item's value through `+` (`奶茶 + 多奶`, `麻辣湯底 + 10小辣`, `餃子 + 大白菜牛肉`). A dish, drink, topping or side the print lists is its own `food_or_drink` value even at `0.00`, carried on its own posting or beside the other values of that posting, and a change the print prices is its own posting (`轉烏冬` `5.00`, `轉蒟蒻麵底` `5.00`). For how the keys on one posting are separated, see `../ingest-tags/SKILL.md`.

**5. Drop the markers, keep the name.** Drop an order or service mark (`配`, `堂食`, `外賣`, `自取`, a leading `加:`, the menu number `（一）`/`（二）`, the set mark `餐`, `(早)`/`(午)`/`(晚)`/`(茶)`, a sub-line mark such as `**`, a stray leading `+`). Every other character on the print is the name, with the code on the line included (`091421 LA BOULANGERIE BREAD`), and a name the print cuts off stays cut off rather than completed. An option slot the print leaves unfilled (`不用加配, 謝謝`; a Cafe 100% `-- 不加配` sub-line) is not a line at all, and a slot it fills keeps the print's own words inside its dish name (`雞扒蘑菇汁桶飯(不用加配芝士)`).

**6. Read a misprint as the dish.** A name on the print that is a typo of the dish is written as the dish, and `易通粉` is `湯通粉`. A character the scan itself garbled is corrected the same way once the rest of the name makes the word certain: a TamJai slip's `士匪` is the chain's `土匪` chicken, and the report says the name was corrected rather than copied. Put the fix in the entry, never in `../ingest/food_translations.yml`, since that file is for another language, while this fixes a slip of the press. A cryptic short form on the print is the name: keep it as printed rather than expanding it into the dish.

**7. Split what the print splits.** A `・` between names, a slip sub-line prefix (`--`, `:`, `+`, `**`) or a `配` link between two dish names each keep their names apart rather than merging them into one name. Each name becomes its own `food_or_drink` value on the posting of the printed row it sits on (rule 1), and rule 4 decides whether it takes a `+` modifier.

**7a. Wrapped text is one name, not two items.** A name too long for its column continues on the next line, and that continuation carries no amount, no count and no mark of its own, so it is the same name rather than a second item: `C. 新餐肉素食` over `早餐` books `C. 新餐肉素食早餐`, and a line break inside one name joins with nothing. A continuation that names a food of its own is a component beside the name (rule 1), a line that only marks the service is dropped (rule 2), and a line the print marks with `:` or `--` is a modifier or a component by rules 4 and 7 rather than overflow. The reading is judged by what the line does to the name, never by its position alone.

**8. Write a count with `×`.** Write a count as `×` and a digit (`火腿 ×2`). For how a tag value holds a `"` or a comma, see the quote rule in `../ingest-tags/SKILL.md`.

**9. No read, no name.** A line you cannot read is `food_or_drink: (unknown)`, one per line on the print, and never put a made up name in place of the print. A token inside an otherwise readable line that will not resolve is left out of that name and reported, never guessed. A faint print is settled by the chain's own menu name only when every character that does read matches it, and the report says the name came from the menu rather than from the paper. A mark the print really carries, such as the underscore in `好_抵!!晚市1人套餐`, is part of the name and never a placeholder to fill.

**10. A voucher is a negative expense.** A coupon, cash card or points line on the print has its own negative `expenses:food and drinks:dining` posting. Its tag has the label from the print word for word. A discount the print names only by its rate takes its own negative posting too, with `discount: <rate>` (`5%`). The rest goes to who paid the bill (rule 12).

**11. Eating is `interval` desired, from order time to paid time.** Under `../ingest-time/SKILL.md`, parse the order or start time and the paid or end time, let the filename supply the end the print omits, keep the printed time at its precision, and compute `duration:` with zero-padded seconds. A slip that prints one clock still has an interval: that clock is the start, and the filename ends it. Two clocks seconds apart, the bill's own and the wallet's settle, are one moment rather than two ends, so that moment is the start and `time:` carries the bill's clock; clocks minutes apart, a `20:25` bill and a `20:58` settle, bound the interval on the paper. Leave out `duration:` under `PT2M`: time spent at the table is not a `duration:`.

**12. The payer divides the bill.** `../ingest-payer/SKILL.md` can settle who paid and which account pays the bill; this rule divides the bill once the payer is known and the end-of-run question in `../ingest/SKILL.md` confirms a shared consumption row over `50.00 HKD`. When one payment posting covers the whole bill, which a card or wallet charge does, the itemized expenses stay whole, every other person's share is one negative expense line `; others' share` on each account it touches, and their share is one positive `equity:friends:<uuid>` posting, or the `equity:kins:` account the prelude declares. When someone else paid their part at the counter, the payment posting never covers it, so no negative expense line appears and their share is one negative equity posting. If a friend puts money down for you and you will repay it as a loan, see `../ingest-lending/SKILL.md`.

**13. The language on the print wins.** Keep each name in the language on the print, with `../ingest/food_translations.yml` giving a name the owner has approved. Nothing else is translated, and a name the print does not carry at all is written in English.

## Procedure

**1.** Read the slip in full and list every line on it with its amount, plus every time, id and tender it has.

**2.** Map the payee through `../ingest/payee_mappings.yml` and order the id on the print by `../ingest/id_mappings.yml`.

**3.** Turn the lines on the print into postings in print order, using rule 1 to 9.

**4.** Add each extra charge, then the voucher line on the print, then any split.

**5.** Settle the tender on the print through `../ingest-payer/SKILL.md`. Close the block by rule 12: a pay side posting for the rest when your own account paid, and none when someone else paid.

**6.** Settle `time:` and `duration:` through `../ingest-time/SKILL.md`.

**7.** Hand the block to `../ingest/SKILL.md` for what to do; the check loop is `../fix-journals/SKILL.md`; the bank of worked examples is `../ingest/examples.md`.

## Worked example

```hledger
2025-03-04 (000-000000, 1A) Example Noodle House  ; activity: eating, duration: PT25M10S, eating: lunch, time: 12:30:00, timezone: UTC+08:00
    expenses:food and drinks:dining           40.00 HKD  ; food_or_drink: 招牌湯麵
    expenses:food and drinks:dining            0.00 HKD  ; food_or_drink: 熱奶茶 + 多奶
    expenses:food and drinks:fees              4.00 HKD  ; food_or_drink: 10% service charge
    expenses:food and drinks:dining          -20.00 HKD  ; food_or_drink: [電子現金券] $20 午餐券
    equity:friends:<uuid>                    -12.00 HKD  ; friend's share
    assets:digital:Octopus cards:<uuid>      -12.00 HKD
```

## Stop and ask

- A name or a price you cannot read, or a sum that does not match the lines on the print.
- A shared bill with no payer or split, or whose shares do not divide evenly.
- A voucher or discount line that has no match on the print.
- Two times on the print whose start and end are unclear; `../ingest-time/SKILL.md` settles which is which.
- A name with no approved map in `../ingest/food_translations.yml` when the owner wants English.
