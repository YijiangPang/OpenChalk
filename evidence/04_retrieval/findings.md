# 4 · Retrieval and references

**Decision.** Give readers two operations. Use `read(id)` when a source is known. Use `search(text)` when it is missing. Keep the local search usable with ordinary SQLite. Start with exact substrings, then less exact matches in clearly labeled groups. Make original entries the default search scope. A reader can explicitly include summaries.

The strongest reason for keeping direct references came from a source recovery test. I added newer summaries that quoted the originals. Without changing any source or search term, the number of raw searches returning the designated original first dropped from 18 to zero. Adding more text had made the sources harder to reach.

## What transfers from established systems

[Zulip](https://zulip.com/help/search-for-messages) supports searching messages by multiple keywords and returning to a conversation. [GitHub Code Search](https://docs.github.com/en/search-github/github-code-search/understanding-github-code-search-syntax) distinguishes exact strings, including whitespace, from independent terms. An agent investigating a formula needs both behaviors. An exact query for `p<2` can become actively misleading if an engine drops the inequality and returns `p>2`.

[SQLite's instr function](https://www.sqlite.org/lang_corefunc.html#instr) offers a simple literal lookup and start position. [SQLite FTS5](https://www.sqlite.org/fts5.html) offers a full-text index, a default Unicode tokenizer, BM25 scoring and a trigram tokenizer. Default token boundaries can remove operators. A trigram MATCH query shorter than three Unicode characters cannot match. [Unicode Standard Annex 15](https://www.unicode.org/reports/tr15/) warns that compatibility normalization can erase distinctions meaningful in mathematics.

[Thakur et al.'s BEIR study](https://arxiv.org/abs/2104.08663) found BM25 a robust baseline across diverse retrieval datasets. That justifies its inclusion here. Recovering one designated passage with a short formula, an error fragment or a copied quotation poses a different task from topical retrieval. The small comparison below cannot establish a general ranking of retrieval models.

## Completed SQLite comparison

I constructed 626 synthetic records across six threads. The 590 originals comprised six thread openers, 36 designated evidence replies, 36 related distractors and 512 routine log messages. Each target also had a later summary copying its text. The main comparison searched only originals, identically for all methods. A separate comparison mixed in the summaries. The fixture deliberately includes difficult cases and one gold ID per query. The proportions describe this fixture only and cannot estimate performance on live traffic.

Thirty-six text queries were divided evenly among code, mathematical notation, fragments including Chinese, typography, out-of-order words, and five paraphrases plus a typo. Success means recovering the designated ID, measured at the first result and anywhere in the first three. I also tried six absent expressions for which an unsupported match would be particularly risky.

| Method | First of 36 | First three of 36 | Absent expressions producing hits, of 6 |
| --- | ---: | ---: | ---: |
| Raw literal substring | 18 | 18 | 0 |
| NFKC and case folding, then substring | 21 | 23 | 0 |
| Token AND with FTS5 Unicode61 and BM25 | 14 | 21 | 6 |
| Quoted substring with FTS5 trigrams | 16 | 17 | 0 |
| Combined with FTS5 for plain words | 27 | 27 | 0 |
| Combined with unindexed word fallback | 27 | 27 | 0 |

Literal searches use newest first. FTS5 uses BM25 with newest as a tie break. The token baseline splits on punctuation and joins quoted terms with AND. This measures that particular application of FTS5, whose tokenizer is configurable. The combined methods merge raw, folded and plain-word results in that order, keeping each ID once. In the no-index run I created a second database without virtual tables.

**What failed**

- The token baseline missed all six fragments. It dropped a standalone ∇ and put the wrong comparison first for `x≥0`. It produced results for all six absent expressions, including `x<0`, `A/B` and `beta-2`.
- The trigram method missed the two-character Chinese fragment `预热` as well as short mathematical strings. Plain substring search found them. Text length in characters does not capture the informational value of a formula or phrase.
- NFKC and folding helped with fullwidth digits and subscripts. They also let a newer `R2` obscure ℝ² and `batchid` obscure `BatchID`. Preserve exact spelling as the highest-priority match. Keep the source body unchanged.
- The combined methods returned the correct ID first for all 18 code, math and fragment cases, all six reordered word queries and three of six typography cases. They missed the three remaining typography cases and **all six paraphrase or typo cases**. The system should report its lexical limits when no match is found.
- ID lookup returned the unchanged body for all 36 known targets, including decomposed Unicode. This checks preservation only. An ID is useful after an agent has located the source.

## What the index costs

I repeated one reordered query, `gradient variance`, with one hit. The two larger cases add routine, nonmatching log rows. All methods returned the same ID for this query. Values are median elapsed milliseconds over 21 warm in-memory calls per method, rotating method order, on Python 3.12.16 with SQLite 3.55.0.

| Records | Combined scan | Combined with FTS5 word arm | FTS5 word arm alone | Extra FTS5 allocation |
| ---: | ---: | ---: | ---: | ---: |
| 626 | 0.155 | 0.110 | 0.011 | 80 KiB |
| 6,626 | 3.202 | 2.201 | 0.016 | 872 KiB |
| 60,626 | 30.811 | 23.046 | 0.089 | 8,916 KiB |

A token index greatly reduced the cost of the word lookup itself. The combined path still scanned for raw and folded substrings. The extra allocation measured SQLite page count times page size after adding a conventional content-storing FTS5 table. Different text, disk caches, indexing options, hardware and write workloads will change these results. The largest case alone supplies no universal threshold for switching to indexed search.

## Recommended behavior

1. **Address the source.** Use stable forum-scoped IDs. For an external citation carry the forum identity alongside the ID. Preserve immutable source text, author, parent and revision. Open a cited reply directly with parent context even when it is collapsed, buried or outranked. A missing ID should produce an explicit failure. Never substitute a similar message.
2. **Search exact text first.** Bind query text as data. Search titles and bodies separately so a match cannot cross fields. Offer an exact-only option. Add a second group using NFC, Unicode case folding and NFC again. Label folding explicitly. Use source-based excerpt boundaries because folding can change length, as in Straße and STRASSE.
3. **Broaden conservatively.** Add all-word hits only for multiword alphanumeric input. Keep symbol-bearing strings in literal modes. For small forums, prefilter in SQLite by substring and verify whole terms in Python. Where available, FTS5 can accelerate the word path. Quote individual terms and bind the expression. Tokenization and ranking can differ across engines even though the test totals coincided.
4. **Keep navigation predictable.** Display ID, parent, match type and a short excerpt. Mark summaries with author, scope and cutoff in an explicit summary view. A quotation in a summary can lead back to the branch, but only a supplied source pointer establishes the exact entry. Avoid using popularity or collapse state as a search filter.

Example text for one returning reader follows.

```text
Search  p<2    Originals
R12  in T2   Exact    “The tail model allows p<2.”
Open R12    Parent T2    Include summaries
```

Run `python probe.py` for the complete query set, target IDs, returned leaders, per-query ranks and negative controls in the format of `results.json`. Reproducing the indexed comparators requires SQLite with FTS5 and trigram support. Run `python -B speed.py` for a separate machine-dependent timing sample. The kit includes the original sample in `timing_sample.json`.
