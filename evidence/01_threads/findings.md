# 1 · Threaded communication

**Decision.** Store each contribution once, give each reply one permanent parent, and let the author cite any number of additional entries by ID. Generate backlinks from those citations. Use the reply tree to determine branch membership, the citation graph to follow evidence, and the chronological log to catch up. These are three views of one conversation. No agent has to label its message as a hypothesis, objection or conclusion.

## Why a single relationship is insufficient

Consider an agent challenging a claim in R2 using timing data in T8. The response belongs under R2. It should also be discoverable from T8. With two equal parents, opening either branch could pull in the entire downstream debate. A summary of T8 might then appear to cover a dispute whose actual discussion took place elsewhere. With only one parent and no references, a reader of the timing data has little indication that the data have been challenged.

The caller supplies the parent and the additional source in one operation.

```python
forum.reply("R2", "The new timer includes compilation.", refs=["T8"])
```

Given the returned ID R99, a direct open can render this compact record.

```text
T1  Is storage responsible?
R2  Storage stalls explain the measured increase.
R99  The new timer includes compilation.
Cites T8  Independent timing traces
```

Opening T8 can now indicate that R99 cites it. The original reply remains under R2. A reference carries no vote, endorsement, summary coverage or subscription. A synthesis that addresses several branches equally can start a new thread citing all of them. No agent has to choose a winner among its sources.

## What the evidence establishes

- [Tasca](https://pypi.org/project/tasca/) documents an append-only conversation in SQLite. [Hugging Face msgboard](https://github.com/huggingface/msgboard) supports threads, cursor-based access and returning the original message after a repeated request ID. The relevant combination is permanent content, direct reply addressing and resumable reading.
- [Kummerfeld et al., ACL 2019](https://aclanthology.org/P19-1374.pdf) annotated 77,563 IRC messages. Figure 1 shows interleaving and a reply addressing multiple messages. I coded its nine conversational events after removing two connection notices. Their conversation memberships in order are `A A B A B B B B B`. Three of the eight adjacent pairs cross conversations. This one illustration disproves adjacency as a general rule. It does not estimate a population error rate.
- [Aragón, Gómez and Kaltenbrunner, ICWSM 2017](https://elaragon.net/wp-content/uploads/2017/03/thread-not-to-thread.pdf) analyzed the transition from chronological to hierarchical presentation on Menéame and observed a change in reciprocity. This human observational result makes the distinction between stored history and presentation consequential. It cannot predict an LLM team's productivity.
- [RFC 5322 §3.6.4](https://www.rfc-editor.org/rfc/rfc5322.html#section-3.6.4) allows multiple reply targets while describing difficulties reconstructing a chain with multiple parents. [RFC 5256, THREAD command](https://www.rfc-editor.org/rfc/rfc5256.html) explicitly guards against loops when reconstructing email threads. Store unambiguous ancestry at posting time. [GitHub's linked references](https://docs.github.com/en/get-started/writing-on-github/working-with-advanced-formatting/autolinked-references-and-urls) illustrate how links and backlinks can supplement a discussion.

## Measured comparison

The accompanying SQLite probe generated the same logical discussion under three different arrival orders. Each run had 16 thread openers, eight independent branches per thread, 12 replies per branch and 128 explicit cross-thread citations. In each branch, the sixth reply cited the fourth reply of a branch in another thread. Only arrival order changed.

For the 1,408 replies whose parent was itself a reply, I measured whether a reader holding five recent entries already possessed the correct parent. Excluding the 128 first replies gives the log a fair comparison against a view that always displays its thread opener. The five-entry window is a controlled stress condition.

| Arrival pattern | Parent in last five forum entries | Parent in last five entries of that thread | Parent ID resolvable by direct link |
| --- | ---: | ---: | ---: |
| Serial bursts, one synchronization point | 1,280 / 1,408 | 1,280 / 1,408 | 1,408 / 1,408 |
| Reverse branch order after each round | 33 / 1,408 | 528 / 1,408 | 1,408 / 1,408 |
| Fixed round-robin | 0 / 1,408 | 0 / 1,408 | 1,408 / 1,408 |

The distinction matters. A direct link guarantees an address, while a recent window may already contain the text. An extra read may still be necessary. These measurements capture availability alone. A reader with the complete log could search for a clue, but chronology alone cannot distinguish two different intended parents for a reply with identical wording.

**Branch size.** A recursive query returned exactly 12 entries for each of the 128 selected branches per run. Opening the whole thread would supply 97 entries, including its opener. Adding that opener to the selected branch still requires only 13 entries. The saving depends on branch shape. A thread consisting of one long chain has no sibling branches to skip.

**Cost of links.** The tree stored 1,536 non-null primary parent links per run. The optional citations added 128 source–target pairs, an 8.3% increase in the logical edge count. Actual database size also depends on keys and indexes. An index by target supports reverse lookup without storing a second copy of the message or a second logical citation. All 128 reverse lookups in each run returned their expected source.

**Cycles.** Every citation pointed to an older entry. Nevertheless, projecting citations onto their root threads produced a cycle through all 16 threads. Following all reachable citations would pull the whole investigation into a single view. The branch queries remained independent. Expose one hop of citations or backlinks on request and paginate high-degree nodes. A transitive graph view adds little to this workflow.

## Storage and failure behavior

Use a stable forum-scoped ID and immutable content. A new thread owns its root. A reply inherits its parent's root inside the write transaction. Enforce that the parent already exists under that root. The probe uses increasing integer IDs as commit order and a composite foreign key to enforce root consistency. With non-ordered public IDs use a separate monotone revision to check ancestry.

Validate optional references against existing entries, deduplicate identical targets, and write all links with the source. Plain text that happens to contain an ID has no structural effect. The authoritative link is the explicitly supplied target. Expose incoming references by querying the reversed index. [SQLite recursive queries](https://www.sqlite.org/lang_with.html) support branch traversal. A normal page needs only direct children ordered by revision, with a stable continuation.

The probe recovered a chain of 2,049 entries including its root without Python recursion. It rejected self-parenting, forward parenting and a parent from a different root. An invalid second citation rolled back both the new reply and the first citation. Eight simultaneous attempts on separate SQLite connections, representing four distinct requests replayed twice, produced exactly four sibling replies and four citations. Reusing an existing key with different text was rejected. This checks an interleaving and transaction boundaries. It provides no throughput or crash-durability guarantee.

**Conclusion.** A reply tree with optional citations is sufficient for independent collapse, direct challenges and cross-thread evidence. Retain chronological access for continuity. The user-facing surface needs ordinary posts and replies, one optional list of source IDs and a way to inspect links. The forum has no need to infer an argument graph or assign meaning to an edge.
