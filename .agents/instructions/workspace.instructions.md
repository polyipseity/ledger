---
name: Private workspace
description: "Use when reading or writing `.agents/workspace/` — the gitignored area for the originals a run read, the transcriptions it took from them, private working notes, cached document facts, and open questions that must never be committed."
applyTo: ".agents/workspace/**"
---

# Private workspace

`.agents/workspace/` is the gitignored tree for everything a run must not commit: the originals it read, the transcriptions it took from them, the working notes it keeps, and the open questions. No tracked file may point into it.

**Assume every document fact is private.** A receipt, a statement, a card history, a payee, an account number, or a name is confidential until the owner says otherwise, so a transcription belongs here rather than in a journal, a commit, a report, or a test fixture.

**The layout of the notes is yours.** The agent tracks whatever notes it needs inside this folder, in any structure it chooses, including subfolders it creates. A plain file at the top of the folder is enough when the work is small; a folder per month or per source is fine when it is not. Nothing outside asks for a particular file name or a particular set of files.

**Nothing here must survive a machine change.** No key material, no copy of `secrets/mappings.yml`, no decrypted value, and no decision that exists only in this folder. A fact that has to last goes into a journal, a prelude, or an instruction file; the note is a convenience the owner may delete at any time.

**Write facts, not conclusions.** Quote what the source printed, keep the row's own identifiers, and note the document's date and page. Later documents correct some of it, and a quoted fact can be re-judged while a summarised one cannot.

**Incomplete pairs leave one line each.** A pair booked from one side adds a concise line to `incomplete-pairs.md` here: date, pair, what is booked, what is missing, journal, and source. During intake a run checks this note for open rows a source may fill; a later source fills the missing values and removes the line.

This folder is not scanned by the documentation contracts, is not linted, and is not part of the instruction budget, because it is not a tracked document. Its notes may be written, rewritten, and deleted freely.

**A file the owner places is the owner's, wherever it sits.** A receipt, a statement, a scan, or a whole folder arrives because the owner put it there, and its name, place, and grouping are the owner's decisions. A run reads it where it lies and never deletes, moves, renames, or reorganizes it, and never tidies a folder the owner arranged, because a later round cannot tell a file the owner meant to keep from one it would have discarded. The owner moves their own material when they are ready, and a run that thinks a file belongs elsewhere says so and leaves it alone.
