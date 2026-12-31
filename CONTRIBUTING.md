# Contributing

Thank you for looking. This is a small project; issues and pull requests are
welcome, and small ones are the easiest to review.

## Set-up

Python 3.11 or newer.

```bash
git clone https://github.com/Aryan774-code/docuquery-rag.git
cd docuquery-rag
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"
```

Nothing needs an API key or the network. The `dev` extra installs the
`anthropic` SDK so that the base URL tests can run it against a stub server on
`127.0.0.1`; without the SDK those tests are skipped. The `embeddings` extra is
never needed: the tests use a fake embedder and must not load a model.

## The checks

CI runs these on Linux for Python 3.11 to 3.14 and on Windows. Run them before
you push:

```bash
ruff check .
mypy src
pytest --cov=docuquery --cov-fail-under=96
python -m build && twine check dist/*
```

## Rules

- **Every fix needs a test, and the test has to fail first.** Write the test,
  run it against the unfixed code, see it fail for the right reason, then fix.
  Say in the pull request that you did.
- **No new runtime dependencies.** The program uses only the standard library.
  The `anthropic` SDK and `sentence-transformers` stay optional.
- **No test may use the network** beyond `127.0.0.1`, call a model or download
  one.
- **Sample data is synthetic.** Do not add real documents, names or addresses
  to `examples/` or to tests.
- **Think about Windows.** Pass `encoding="utf-8"` to every `open` and
  `read_text`, print paths with `as_posix()`, and remember that a checked-out
  file may have `\r\n` line endings.
- **Document what users will notice** in `CHANGELOG.md` and, for options, in
  `docs/reference.md`. A test fails if an option is missing there.
- If you change the chunker, the tokenizer or the index layout, raise
  `FORMAT_VERSION` in `src/docuquery/index.py` so that old indexes are rebuilt.

## Tests worth knowing about

- `tests/test_docs.py` runs every `console` example in the README and `docs/`
  and compares the output. If you change what the program prints, update the
  pages; the failure message shows the command.
- `tests/test_evaluation.py` pins the scores of the bundled question set. If a
  change to retrieval moves them, that has to be deliberate: update the numbers
  there, in the README and in `docs/evaluation.md`, and explain why.
- `tests/test_properties.py` holds the property-based tests. By default
  `hypothesis` picks new examples on every run. CI uses a fixed set:

  ```bash
  HYPOTHESIS_PROFILE=ci pytest tests/test_properties.py        # what CI runs
  HYPOTHESIS_PROFILE=thorough pytest tests/test_properties.py  # 3000 examples, a few minutes
  ```

  When hypothesis finds a bug, add an ordinary test with the failing input
  written out, next to the fix.

## Out of scope

To keep the project small and readable, these will not be merged: synonyms or
embeddings in the default retriever, PDF, Word or web input, and support for
languages other than English in the stemmer and stopword list.

## Releases

The maintainer sets `docuquery.__version__`, closes the changelog section with
the date and pushes a tag `vX.Y.Z`. The release workflow first runs the whole
test workflow on the tag and stops if anything fails. Then it checks that the tag
matches the version, builds the wheel and the source archive, and attaches
them to a GitHub Release. If that release was already published by hand, the
workflow leaves it as it is and only adds the files it lacks.
