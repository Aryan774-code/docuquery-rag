# Security

## Reporting a problem

Please report security problems privately, not in a public issue. Use GitHub's
private vulnerability reporting for this repository: open the
[Security tab](https://github.com/Aryan774-code/docuquery-rag/security), choose
"Report a vulnerability" and describe what you found and how to reproduce it.

This is a small project maintained by one person in spare time. You can expect
an answer within about a week. Only the latest release gets fixes.

## What the tool does

docuquery reads `.txt` and `.md` files from a folder you name, writes one JSON
index file, and prints text. By default it makes no network connection. With
`--llm anthropic` it sends the question and the retrieved chunks to the
Anthropic API, or to the address in `--base-url` or `ANTHROPIC_BASE_URL`. With
`--embedder` or `--hybrid` it sends chunk text and queries to the embeddings
server you name, or runs a local model.

## What it protects against

- **Reading outside the folder.** A file that a symbolic link or a Windows junction
  in the document folder leads to is not read if it is outside that folder. An index file whose chunk paths are absolute or
  contain `..` is refused.
- **Overwriting your files.** `index` will not replace a file that is not a
  docuquery index unless you pass `--force`, and will not write the index over
  a document inside the indexed folder. The Python function `index_documents()`
  keeps to the same rules; its option is `force=True`.
- **Terminal escape sequences.** Control characters in documents, file names
  and queries are printed as visible escapes in text output, so a document
  cannot recolour the terminal, move the cursor or set the window title.
- **Malformed index files.** A damaged or hand-edited index is rejected with an
  error instead of a traceback. Property-based tests feed the loader damaged
  indexes to check this.
- **Leaking the API key.** The key is read from `ANTHROPIC_API_KEY` only, is
  passed to the SDK, and is never printed or written to the index. It is sent
  to the configured address only: redirects are not followed. If a server
  echoes the key in an error, it is replaced by `***` before the error is
  printed. The same holds for `DOCUQUERY_EMBEDDINGS_API_KEY` and the
  embeddings server; neither that key nor the server's address is stored in
  the vectors file. An address with a user name or password in it is refused.
- **Simple prompt injection.** With `--llm anthropic`, each chunk is wrapped
  in a tag named with a random marker that is new for every request, and the
  model is told that text inside is data. A document cannot close its tag or
  forge another source.

## What it does not protect against

- **Hostile documents and the model's answer.** The marker makes injection
  harder, not impossible. If you index text written by someone you do not
  trust, do not trust the model's answer about it, and do not feed that answer
  to anything that acts on it.
- **Text that a page hides.** HTML elements with the `hidden` attribute or an
  inline `display: none` are not indexed. Text hidden in any other way, for
  example by a style sheet, is, and can reach the model without anyone having
  seen it on the page.
- **`--json` output.** JSON output contains document text unchanged (in JSON
  escaping). A program that prints those strings to a terminal has to escape
  them itself.
- **Confidentiality of the index.** The index file contains the full text of
  every chunk, unencrypted. Protect it as you protect the documents.
- **What you send to the API.** With `--llm anthropic` the retrieved chunks
  leave your machine. Do not use it on documents you may not share. With an
  `http:` embedder the text of every chunk goes to the embeddings server.
- **The server you point it at.** `--base-url`, `ANTHROPIC_BASE_URL` and
  `--embeddings-url` are trusted as given. A plain `http://` address to
  another machine sends the key unencrypted; no warning is printed. Proxy
  settings in the environment (`HTTPS_PROXY`) are honoured as usual.
- **Confidentiality of the vectors.** Embedding vectors can reveal a good deal
  about the text they were made from. Protect `index.vectors.json` like the
  index.
- **Very large or deliberately slow inputs.** There is no limit on file size
  or count. The whole index is held in memory.
- **A hostile index file's content.** A well-formed index from someone else can
  contain any text and any file names inside the folder; loading it is safe,
  believing it is up to you.
- **Other users on the same machine.** Files are written with your default
  permissions.
