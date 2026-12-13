---
name: Private workspace
description: "Use when reading or writing `.agents/workspace/` — the gitignored area for private working notes, cached document facts, and open questions that must never be committed."
applyTo: ".agents/workspace/**"
---

# Private workspace

`.agents/workspace/` is the gitignored tree for private working notes and cached document facts: what each source said, what is unresolved, and what the run has finished. The originals and the OCR transcripts taken from them stay in the gitignored `sources/` tree that [`../skills/ingest-attachments/SKILL.md`](../skills/ingest-attachments/SKILL.md) uses, and no tracked file may point into either.

**Assume every document fact is private.** A receipt, a statement, a card history, a payee, an account number, or a name is confidential until the owner says otherwise, so a transcription belongs here rather than in a journal, a commit, a report, or a test fixture.

**The layout is yours.** Organize the folder for the work in front of you. Keep three things findable: what each source said, what is unresolved, and what the run has finished. A workable default is `documents/<year>-<month>/<source-slug>.md`, `questions.md`, and `status.md`, and the folder is named `documents` so it never collides with the `sources/` tree that holds the originals.

**Nothing here must survive a machine change.** No key material, no copy of `secrets/mappings.yml`, no decrypted value, and no decision that exists only in this folder. A fact that has to last goes into a journal, a prelude, or an instruction file; the workspace entry is a convenience the owner may delete at any time.

**Write facts, not conclusions.** Quote what the source printed, keep the row's own identifiers, and note the document's date and page. Later documents correct some of it, and a quoted fact can be re-judged while a summarised one cannot.

This folder is not scanned by the documentation contracts, is not linted, and is not part of the instruction budget, because it is not a tracked document. Its files may be written, rewritten, and deleted freely.
