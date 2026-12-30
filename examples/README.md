# Examples

Everything in this folder is synthetic sample data written for docuquery.
Nothing here is real: not the companies, the people, the prices or the rules.

- `docs/` - three short documents about a fictional service called Harbor.
  The README and the tutorial use them.
- `eval/qa.jsonl` - eight easy questions about `docs/`.
- `handbook/` - twenty documents about a community centre that does not exist.
  The topics differ, but many words (fees, hours, bookings, water, degrees)
  come up in several files, which is what makes ranking them hard.
- `eval/handbook.jsonl` - questions about `handbook/` with the files that
  answer them. Each has a `kind`: `direct` (uses the document's own words),
  `paraphrase` (asks in other words), `shared` (its words occur in several
  files), `multi` (more than one file answers it) and `none` (the handbook has
  no answer; the list of sources is empty).
- `formats/` - one HTML page, one reStructuredText file and one JSON Lines
  file about a museum, a boat house and a book catalogue, all invented.
  [docs/features/formats.md](../docs/features/formats.md) indexes them.

See [docs/evaluation.md](../docs/evaluation.md) for how the set is scored.
