# Evaluation

`docuquery eval` measures the retrieval step: for a list of questions with
known source files, how often and how high do those files come up? This page
describes the bundled test set, shows its results, and explains how to score
your own documents.

## The question file

JSON Lines, one question per line:

```json
{"question": "How long does a rollback take?", "sources": ["deployment.md"]}
{"question": "What is the capital of France?", "sources": []}
{"question": "Can I undo a release?", "sources": ["deployment.md"], "kind": "paraphrase"}
```

- `sources` are the files that answer the question, written as they appear in
  citations: the path inside the document folder, with `/`. They are compared
  as exact paths.
- An empty `sources` list marks a question the documents do not answer. It
  passes when nothing at all is retrieved for it.
- `kind` is optional and can be any label. When the file has kinds, the scores
  are also printed per kind.

## The measures

- `rank`: the position of the first retrieved chunk that comes from an
  expected file, or `-` if there is none in the top k.
- `recall`: the share of a question's expected files that appear in the top k.
- `recall@1`, `recall@3`, `recall@k`: the mean of that share when only the
  first 1, 3 or k chunks are counted. For a question with two expected files,
  recall@1 can be 0.5 at most.
- `MRR`: the mean of `1 / rank`, counting 0 where there is no rank.
- Questions without an answer are left out of recall and MRR and counted on a
  line of their own.

## The bundled test set

**The data is synthetic.** `examples/handbook` holds 20 documents (about 2,900
words) about a community centre that does not exist, and
`examples/eval/handbook.jsonl` holds 73 questions about them. Both were written
by the author of the tool, alongside the tool, to have something harder than
the eight-question example. That makes it a fair demonstration of where lexical
retrieval works and fails, and a way to compare two versions of the tool. It
is not an independent benchmark, and the numbers say nothing certain about
your documents.

| Kind | Questions | What it tests |
| --- | --- | --- |
| `direct` | 20 | The question uses the document's own words. |
| `paraphrase` | 20 | The question uses other words: "bike" for "bicycle", "stink" for "smells". |
| `shared` | 16 | The question's words occur in several documents ("degrees", "members", "Tuesday"). |
| `multi` | 6 | Two or three documents answer the question. |
| `none` | 11 | The handbook has no answer. Eight of these share words with it. |

The full run, with the default settings:

```console
$ docuquery index examples/handbook --index handbook.json
Indexed 20 files into 76 chunks (799 distinct terms).
Index written to handbook.json
$ docuquery eval examples/eval/handbook.jsonl --index handbook.json
73 questions, top 4 chunks each

rank  recall  question
   1    1.00  How many items can I borrow from the library at a time?
   1    1.00  What is the water temperature of the main pool?
   1    1.00  How much does a full allotment plot cost per year?
   1    1.00  How often should I turn the compost heap?
   1    1.00  How often do I feed the sourdough starter?
   1    1.00  Which chopping board is for raw meat?
   1    1.00  When does the bicycle workshop run?
   1    1.00  Where is the defibrillator?
   1    1.00  How much does a colour page cost to print?
   1    1.00  How long does a session in the computer room last?
   1    1.00  How many people does the main hall hold?
   1    1.00  When is the volunteer induction evening?
   1    1.00  What does a family membership cost?
   1    1.00  What time does the film start on film night?
   1    1.00  How much does a market stall cost per day?
   1    1.00  How many pairs of binoculars can the bird group lend?
   1    1.00  Is there an audition for the choir?
   1    1.00  When is the fire alarm tested?
   1    1.00  How long are lost clothes and umbrellas kept?
   1    1.00  Which rooms have a hearing loop?
   1    1.00  What happens if I bring a book back late?
   1    1.00  Can my six-year-old swim alone?
   1    1.00  Am I allowed to spray weedkiller on my vegetables?
   1    1.00  Why does my heap stink?
   2    1.00  How do I know my leaven is active enough to bake with?
   -    0.00  How cold should the refrigerator be?
   -    0.00  My bike has a flat, who can fix it?
   1    1.00  What should I do if somebody scalds their arm?
   1    1.00  The internet stopped working on my laptop
   2    1.00  Will my documents still be on the desktop tomorrow?
   4    1.00  How late can a party go on in a hired room?
   1    1.00  Do I get my bus ticket refunded when I help out?
   1    1.00  Is it cheaper for pensioners to join?
   1    1.00  Can I reserve a seat for the movie?
   -    0.00  When do sellers have to move their vehicles?
   1    1.00  What should I wear to go and look at birds?
   2    1.00  Do I have to be able to read notes to sing along?
   -    0.00  Where do we gather after evacuating?
   1    1.00  I left my phone somewhere in the building
   1    1.00  Can I bring my guide dog into the café?
   1    1.00  How much is a ticket for members?
   1    1.00  What is the price per hour for the studio?
   1    1.00  What temperature should the oven be?
   2    1.00  How many degrees is the freezer?
   1    1.00  What happens on the first Monday of each month?
   1    1.00  What is on Tuesday mornings?
   1    1.00  Who helps beginners on Thursday afternoons?
   1    1.00  Which tools can be borrowed from the green shed?
   2    1.00  How much is the deposit and when do I get it back?
   1    1.00  What is not allowed near the pool?
   1    1.00  What do I pay per term?
   1    1.00  What do visitors need to connect to the network?
   1    1.00  What goes in the red folder at reception?
   1    1.00  Where does the water for the plots come from?
   1    1.00  What are the opening times at the weekend?
   1    1.00  What is kept in the safe?
   2    0.50  What are the rules about allergens?
   1    1.00  What happens on Fridays?
   2    1.00  What are the rules for dogs?
   1    0.50  How warm are the pool and the fridge?
   1    1.00  Where do the choir and the film club meet?
   1    1.00  Who has to take their rubbish away?
   -    pass  What is the capital of France? (no answer expected)
   -    fail  How do I reset my email password? (no answer expected)
   -    fail  Does the centre have a tennis court? (no answer expected)
   -    fail  What time does the café open? (no answer expected)
   -    fail  How much does a yoga class cost? (no answer expected)
   -    fail  Who is the mayor of Fernhill? (no answer expected)
   -    fail  Can I park my caravan overnight? (no answer expected)
   -    fail  Which cryptocurrency exchanges accept deposits? (no answer expected)
   -    fail  What is the boiling point of nitrogen? (no answer expected)
   -    pass  Is the sauna mixed? (no answer expected)
   -    pass  Quantum chromodynamics lecture schedule (no answer expected)

recall@1: 0.772
recall@3: 0.890
recall@4: 0.919
MRR: 0.867
no-answer questions with nothing retrieved: 3 of 11

kind        questions  recall@1  recall@3  recall@4    MRR
direct             20     1.000     1.000     1.000  1.000
paraphrase         20     0.600     0.750     0.800  0.688
shared             16     0.875     1.000     1.000  0.938
multi               6     0.306     0.694     0.833  0.833
none               11         -         -         -      -
```

### What fails, and why

- **Paraphrases with no shared word find nothing or the wrong file.** "How
  cold should the refrigerator be?" retrieves nothing: the document says
  "fridges" and "degrees". "My bike has a flat" finds the market page through
  the word "flat". This is the limit of lexical retrieval, and synonyms and
  embeddings are outside the scope of this tool.
- **Verb forms are not folded.** "hired" does not match "hire" or "hiring", so
  "How late can a party go on in a hired room?" ranks the right file fourth.
- **Short chunks with a rare word win.** "What are the rules about allergens?"
  ranks a one-sentence chunk first because it contains "about", which is not a
  stopword and is rare in this set, and BM25 favours short chunks.
- **Questions with several sources rarely fill the first places with different
  files.** recall@1 for `multi` cannot exceed 0.5 for two sources; recall@4 is
  the fairer number there.
- **Questions without an answer still retrieve something** whenever a word
  matches: "Who is the mayor of Fernhill?" finds the wireless network called
  Fernhill-Members.

### Can `--min-score` stop the no-answer questions?

Only at a high price. The same run with a score threshold:

| `--min-score` | recall@1 | recall@3 | MRR | `none` questions with nothing retrieved |
| --- | --- | --- | --- | --- |
| none | 0.772 | 0.890 | 0.867 | 3 of 11 |
| 3 | 0.750 | 0.847 | 0.823 | 3 of 11 |
| 4 | 0.694 | 0.750 | 0.734 | 5 of 11 |
| 5 | 0.565 | 0.589 | 0.589 | 6 of 11 |
| 6 | 0.532 | 0.540 | 0.548 | 11 of 11 |

BM25 scores of right and wrong chunks overlap, so no threshold separates them.

### Before and after

The set was scored with the 0.2.0 release and with this version. The results
are the same to three decimals: recall@1 0.772, recall@3 0.890, recall@4 0.919,
MRR 0.867, and 3 of 11. Building the set exposed no bug in retrieval, and
nothing in the tokenizer, the stopword list or the scoring was changed to move
these numbers. The plural rules added in 0.3.0 ("statuses", "indices") do not
affect any of the 73 questions.

A test (`tests/test_evaluation.py`) runs the set on every change and fails if
a score moves, in either direction, so a change to retrieval has to be made on
purpose and the tables updated.

## Hybrid search

`eval --hybrid` scores the hybrid search instead of plain BM25, with the same
question files and the same measures.

**There is no hybrid result on this page, on purpose.** What embeddings add
depends entirely on the embedding model, and the test suite is not allowed to
download or call one. The tests use a fake embedder that hashes the words of a
text into 16 numbers. It proves that vectors are stored, matched to the index
and fused with the BM25 ranking as documented. Its scores are not a
measurement of retrieval quality and are not reported anywhere.

What was measured for 0.4.0: the BM25 tables above were run again with the
default (non-hybrid) search and every number is unchanged from 0.3.0. The test
that pins them still passes without an edit.

To measure a real embedder yourself, with any OpenAI-compatible embeddings
server (replace `MODEL` and `URL`, for example `nomic-embed-text` and
`http://127.0.0.1:11434` for Ollama):

```bash
docuquery index examples/handbook --index hb.json --embedder http:MODEL --embeddings-url URL && docuquery eval examples/eval/handbook.jsonl --index hb.json --hybrid --embeddings-url URL
```

Compare the `paraphrase` row with the table above; that is where lexical
search is weakest. Two things to keep in mind when reading the result:

- The 11 `none` questions will all count as failures unless you pass
  `--min-similarity`, because without it every chunk has a vector rank and a
  hybrid search always returns `--top-k` chunks.
- `--hybrid-weight` (default 0.5) moves the result between the BM25 order (0)
  and the vector order (1). Try a few values, on questions you did not tune on.

## Scoring your own documents

1. Write 20 or more questions people really ask, with the files that answer
   them. Include questions asked in other words than the documents use, and a
   few the documents cannot answer.
2. `docuquery index your-docs --index mine.json`
3. `docuquery eval questions.jsonl --index mine.json`
4. Change one thing (`--chunk-size`, `--overlap`, `--top-k`) and compare.

`eval --json` gives the per-question results for a script.
