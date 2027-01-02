# Troubleshooting

The errors a new user is most likely to see, with what they mean and what to
do. Errors go to stderr and start with `error:`; warnings start with
`warning:` and do not stop the run. The examples are real output.

## `docuquery: command not found`

The virtual environment is not active, or the package is not installed in it.
Activate it (`source .venv/bin/activate`, on Windows `.venv\Scripts\activate`)
and run `pip install -e .` in the clone. `python -m docuquery` works wherever
the package is installed, even if the `docuquery` script is not on the path.

## "no index at ...; run 'docuquery index <dir>' first"

```console
$ docuquery ask "How long does a rollback take?"
error: no index at .docuquery/index.json; run 'docuquery index <dir>' first
```

`ask`, `search`, `status` and `eval` read `.docuquery/index.json` in the
**current folder**. Either you have not built an index yet, or you built it
from another folder. Run `docuquery index <dir>` here, or point at the file
with `--index PATH`.

## "no .txt or .md content found"

```console
$ docuquery index examples/eval
warning: handbook.jsonl: none of its 73 lines has text in the field 'text'; name the fields to index with --jsonl-text-field
warning: qa.jsonl: none of its 8 lines has text in the field 'text'; name the fields to index with --jsonl-text-field
error: no .txt or .md content found under examples/eval, nor any in .html, .htm, .rst or .jsonl files
```

Only files ending in `.txt`, `.md`, `.html`, `.htm`, `.rst` or `.jsonl` are
read, hidden files and folders (names that start with a dot) are skipped, and
empty files produce nothing. Check that you passed the folder that holds the
documents. A `.jsonl` file is indexed record by record from the fields named
with `--jsonl-text-field` (default `text`); the two files above are question
sets, with no such field. PDF and Word files are not supported; convert them
to text first. See [features/formats.md](features/formats.md).

## "exists and is not a docuquery index"

```console
$ echo "{}" >> package.json
$ docuquery index examples/docs --index package.json
error: package.json exists and is not a docuquery index; choose another --index path, or pass --force to replace the file
```

`index` will not replace a file that it did not write. This usually means a
mistyped `--index`. If the file really is an old index that got damaged
(truncated, or not JSON any more), pass `--force` to replace it. In Python,
`index_documents()` raises `ValueError` for the same reason; there it is `force=True`.

## "unsupported index format"

The index was written by another version of docuquery. Stored chunks are only
valid for the version that made them, so build the index again:
`docuquery index <dir>`. Version 0.10.0 uses format 8, versions 0.9.0 to 0.9.2 format 7, versions 0.8.0 and 0.8.1 format 6, version 0.7.0 format 5 and
versions 0.3.0 to 0.6.0 format 4; an older index is rebuilt automatically the first
time you run `index`, with the chunk settings and the JSON Lines fields it had. If you use `--hybrid`, give `--embedder`
in that run as well. Vectors of text that did not change are reused.

## "No indexed passage matches the question."

```console
$ docuquery index examples/docs
Indexed 3 files into 9 chunks (157 distinct terms).
Index written to .docuquery/index.json
$ docuquery ask "How can I undo a launch?"
Question: How can I undo a launch?

Answer (extractive):
  No indexed passage matches the question.
```

Retrieval is by words, not by meaning. The documents say "roll back" and
"release", and the question shares no word with them apart from stopwords. Ask
with the words the documents use:

```console
$ docuquery search "roll back a release" --top-k 1
Query: roll back a release

[1] deployment.md:12-17  (score 5.283)  Deployment guide > Rollback
    ## Rollback To roll back a release, run `harbor release rollback` with the version tag of the last healthy build. A rollback takes about four minutes because...
```

There are no synonyms and no embeddings in this tool. See "Limitations" in the
[README](../README.md#limitations).

## The answer quotes sentences that do not answer the question

The extractive answerer returns the sentences that share the most words with
the question, and BM25 returns a chunk whenever any word matches. Neither
judges relevance. Use `search` to see the scores, then `--min-score` to drop
weak chunks, `--top-k 1` to use only the best one, or `--llm anthropic` to have
a model write the answer.

## The answer is out of date

`ask` and `search` never look at the documents, only at the index.

```console
$ echo "A new line." >> examples/docs/faq.txt
$ docuquery status
Index .docuquery/index.json, built 2026-12-29T03:37:07+00:00 from examples/docs

Changed (1):
  faq.txt

The index is out of date. Run 'docuquery index examples/docs' to update it.
```

Run `docuquery index <dir>` again after editing documents.

## "not a directory: ...; pass the document folder"

`status` compares against the folder that was given to `index`, as it was
typed then. If that was a relative path and you are now somewhere else, pass
the folder: `docuquery status path/to/docs`.

## "warning: ... is not valid UTF-8; the invalid bytes were replaced"

The file is in another encoding (often Windows-1252 or UTF-16). It was indexed
anyway, with `�` where bytes could not be read, so words with accents may not
be found. Save the file as UTF-8 and run `index` again. For an HTML file it is
enough to name the right character set, such as `<meta charset="windows-1252">`;
the warning means that it names none, an unknown one, or one that does not fit.

## "warning: ...: no visible text was found in it"

The HTML file has content, but nothing a reader would see: its text is put on
the page by a script, which docuquery does not run, or all of it is
[hidden](features/formats.md#hidden-text-and-pages-without-text). Nothing of the
file is in the index. Save the page from the browser after it has loaded, or
export it as text.

## "warning: skipped ...: it resolves to a file outside the document folder"

A symbolic link in the folder points outside it. For a Windows junction the warning
says `a folder outside`, once for the whole folder. What the link
leads to is never read. Copy the file into the folder if you want it indexed.

## "warning: skipped ...: it cannot be read" or "the folder cannot be listed"

You have no permission for that file or folder, or it is on a drive that is not
there now. `index` leaves it out, drops what the index held of it and exits with
3. `status` counts the same files as removed and says how many of them it could
not read. To keep them in the index, make them readable before you run `index`;
if you already ran it, make them readable and run it again.

## "ANTHROPIC_API_KEY is not set" or "the 'anthropic' package is not installed"

Both only concern `--llm anthropic`. Install the extra with
`pip install -e ".[anthropic]"` and set `ANTHROPIC_API_KEY` in the environment.
Everything else works without them.

## "no vectors at ...", "the vectors are out of date" or "made with the embedder ..."

`--hybrid` needs vectors that were made for the current index by the embedder
you are searching with. Each message names the command that makes them:
`docuquery index <dir> --embedder <name>`, with the same `--embeddings-url`.
Run it after every `docuquery index` that changed the documents or the
JSON Lines fields; `index` without `--embedder` does not update vectors and warns when it leaves stale
ones behind. Search without `--hybrid` is never affected.

## "the embeddings server at ... could not be reached" or "answered HTTP ..."

The address in `--embeddings-url` or `DOCUQUERY_EMBEDDINGS_URL` is wrong, the
server is not running, or it does not serve `POST /v1/embeddings`. The address
may be the server itself, its `/v1` path or the full path. A redirect counts
as a failure, because following it would send your key to another address.
"did not answer with JSON" usually means the address points at a web page.

## "Anthropic request failed" after setting `--base-url` or `ANTHROPIC_BASE_URL`

The request went to the address you configured, not to Anthropic. Check that
the server is running, that it serves `POST /v1/messages`, and that
`ANTHROPIC_API_KEY` holds the key that server expects. Remember that
`ANTHROPIC_BASE_URL` is read from the environment even when you did not mean
to set it for docuquery; `--base-url` overrides it.

## `index` exits with 3

The index was written, but at least one file or folder was left out. The warnings on
stderr, and `skipped` in `--json` output, say which and why.

## "warning: the answer was cut off at the limit of ... tokens"

The model's reply reached `--max-tokens`. The partial answer was printed.
Raise `--max-tokens` to get a complete one.

## Strange characters such as `\x1b` in the output

Control characters in documents, file names and questions are shown as escapes
so that a document cannot change your terminal's colours or title. The text in
`--json` output is unchanged.

## Windows notes

- Line endings do not matter: `\r\n` files give the same chunks and line
  numbers as `\n` files.
- Paths in citations and in `--source` patterns always use `/`.
- If the console cannot show a character, it is printed as `?` in text output
  and as a JSON escape with `--json`. Set `PYTHONUTF8=1` for full UTF-8 output.
