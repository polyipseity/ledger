---
name: ingest-time
description: Rules for identifying an entry's time value — desired interval or timestamp, document-then-filename source precedence, recorded precision, and duration calculation.
---

# ingest-time

This aspect settles an entry's time before its block is written: the desired shape, the source that supplies each value, the precision to record, and how `duration:` is calculated. `../ingest/SKILL.md` owns intake, matching, and the validation gate; `../ingest-tags/SKILL.md` owns the comment keys and their order; `../../instructions/transaction-format.instructions.md` owns the journal syntax.

## When to use

Every claim that carries, lacks, or updates a time, settled before its block is written. Class aspects declare any interval class and link this file; `../ingest-tags/SKILL.md` keeps the `time:`, `timezone:`, and `duration:` key names.

## Rules

**1. Shape by class and event.** Every claim has one desired shape: `interval` when the event has a meaningful start and end, and `timestamp` otherwise. Eating is `interval`, an Octopus reload's interval is its two legs, transport is `timestamp`, and a class whose aspect names no shape uses common sense about what the event is. An unresolved shape stops and asks.

**2. A timestamp is alone.** A timestamp-desired claim records one event time and never a `duration:`. Two printed moments do not make it an interval.

**3. An interval falls back to a timestamp.** An interval-desired claim uses start and end when both are known, writing `time:` from the start plus `duration:`. With no interval available it falls back to one timestamp, and it never invents a missing end to keep the interval.

**4. The document is first truth; the filename is second.** Parse the document's printed beginning and ending times for an interval, or its event moment for a timestamp. A cardholder copy's transaction clock counts as a printed ending time. Only for a missing time does a timestamp-desired claim read the filename as its timestamp, and an interval-desired claim read the filename as the one end the document left out. That end is the ending time, and it is the starting time when the document prints only its own ending. A receipt's single clock is the start, and the filename ends it. The clock completes the printed one; with neither printed it supplies only the timestamp fallback. A filename clock coarser than the printed time fixes that end at its own precision, so `T14` ends the interval at 14:00:00 rather than at an unknown second. The filename never replaces a printed time, and it never supplies a date, payee, identifier, or account.

**5. Use only an explicit filename clock.** A clock in the filename counts only when it is unambiguous and parseable; unrelated digits and an unparseable name are ignored. A clock that could be either end of an interval is ambiguous unless the document prints the other end. When printed and filename times conflict, the printed time wins and the report notes the ignored filename clock.

**6. Keep the source precision.** Written `time:` is `HH:MM` for a minute-only source and `HH:MM:SS` for a source printing seconds. Never add `:00` to a minute-only time and never drop nonzero seconds. A date-only source omits `time:`. A later update writes its winning source at that source's precision under `../ingest-statement/SKILL.md` or `../ingest-octopus/SKILL.md`.

**7. Calculate duration with zero-padded seconds.** For calculation only, treat an omitted seconds field on either end as `00`, subtract start from end, and write `duration:` in ISO-8601 with zero-valued units omitted (`PT25M`, `PT25M10S`, `PT1H`); `../ingest-food/SKILL.md` keeps its under-`PT2M` omission.

**8. Use the source zone.** `timezone:` follows the zone the source prints under `../ingest-tags/SKILL.md`; a filename clock adds no zone of its own and inherits the source's zone. A source from another country keeps its own wall clock and its own zone, so an 8:40 PM purchase in California reads `time: 20:40, timezone: UTC-07:00` and is never shifted into the owner's home zone or into UTC, because converting a printed local time invents a time rule 10 forbids.

**9. Only the event clock counts.** A document generation stamp, an export or download run time, an email arrival time, and an unrelated receipt footer code are not the event time; `../ingest-platform/SKILL.md` and `../ingest-import/SKILL.md` keep that boundary.

**10. Never invent a time or silently drop the choice.** A missing source time omits `time:`. A filename-derived value or an interval-to-timestamp fallback is named in the report note so the owner can see which truth was used.

**11. When common sense leaves the shape open, the input data decides.** For a class that declares no shape and an event that could fit either, read what the input supplies under rule 4: an available start and end make it an `interval`; a single event moment, or a filename-only clock, makes it a `timestamp`. If the input cannot settle it, stop and ask.

## Procedure

**1.** Read every printed clock and its displayed precision.

**2.** Take the desired shape from the owning aspect.

**3.** Choose interval or timestamp, then apply the document-then-filename precedence.

**4.** Compute `duration:` only for an interval, with zero-padded seconds.

**5.** Hand the time values and their provenance to the owning aspect and `../ingest/SKILL.md`.

**6.** Route unclear cases to Stop and ask.

## Worked example

The receipt prints start `12:30` at minute precision and the filename ends `12:55:10`. Record `time: 12:30` at the printed granularity, and `duration: PT25M10S` from the zero-padded `12:30:00` to `12:55:10`.

```hledger
2025-03-04 (000-000000, 1A) Example Noodle House  ; activity: eating, duration: PT25M10S, eating: lunch, time: 12:30, timezone: UTC+08:00
    expenses:food and drinks:dining       40.00 HKD  ; food_or_drink: 招牌湯麵
    assets:cash                          -40.00 HKD
```

## Stop and ask

- The class's desired shape is unclear.
- Two printed moments leave the start, end, or event timestamp unclear.
- The end precedes the start, or a clock crossing midnight has no date.
- The document and filename disagree in a way that changes the money's date or the chosen field.
- A needed filename clock is present but unparseable, or could be either end of an interval.
