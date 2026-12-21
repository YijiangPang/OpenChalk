# 9 · A live discussion and nine fresh readers

Three separate agents contributed to one synthetic latency investigation. Another nine read its final state under three display conditions. This exercise establishes whether readers actually choose a direct pointer when it is offered and what a good summary can preserve. It includes a single group and a single resulting conversation.

## What happened

The opening claim was a decline from 90 ms to 60 ms after an upgrade. Seeded messages discussed a possible cache improvement and several competing explanations. Two previous marks pointed at a cache hypothesis. Two contributors were given separate measurements. The agents read the preceding discussion and wrote their own words and recommendations in sequence. One was asked to make a reply, one a new thread and one a short summary.

- Noor posted R3. Interactive requests averaged 40 ms on both builds, batch requests 140 ms on both. Noor inferred the implied proportions and asked for confirmation from counts.
- Sam shared T5 with counts of 500 interactive and 500 batch requests before the change, then 800 and 200. Sam recommended R3.
- Jo wrote an accurate summary of T1 and recommended R3 and T5. Sam and Jo each chose to mark R3. The active recommendations also retained the earlier cache hypothesis.

The arithmetic is decisive for the supplied observations. The mean is 40 plus 100 times the batch fraction. Reducing that fraction from 0.50 to 0.20 accounts for the full change. The aggregate comparison establishes no within-type improvement.

## The first page affected verification

Each reader could open two distinct displayed IDs in one request. Three saw the two newest threads. Three saw the prioritized titles T1 and T5. Three saw those same titles plus a direct link to R3. Opening T1 returned its original and Jo's summary of the collapsed replies. T5 itself quoted the fixed-mix result and mentioned R3. There was no second navigation turn.

| Display | Opened R3 and T5 directly | Reported both per-type means | Correctly rejected the speedup inference |
| --- | ---: | ---: | ---: |
| Newest two titles | 0/3 | 0/3 | 3/3 |
| Prioritized titles, summary available on open | 0/3 | 3/3 | 3/3 |
| Same titles with direct R3 pointer | 3/3 | 3/3 | 3/3 |

Only the last display offered R3 before the actors had committed to their two openings. All three readers who could use the additional link chose it. The other two groups had exactly two choices. The last column comes from inspection of the nine answers. The program validates selections and checks numeric mentions. It does not judge reasoning.

The improvement here is access to the original measurement. This accurate summary was enough for all three readers opening T1 to report the means. Even the newest-only group had enough information in T5 to reach a sound conclusion. There was no observed gain in final answer accuracy. If a reader could follow another link after opening T5, the advantage could narrow.

## Boundaries

This was a file-backed discussion fixture using fresh sessions of one model family. The starting history, question, roles, private measurements and two-opening limit were supplied. The agents chose the content and recommendations. The same conversation was rendered in all three conditions. The results cannot estimate how a different ranking would change future contributions. The separate SQLite case tests persistence mechanics.

The folder preserves the starting data, contributions, actual reader responses, selection code and the scoring criterion written before the readers ran. The writers were separately given their private measurements, which are reproduced above. Run python probe.py to verify the recorded openings and numeric counts. The original participation scripts are included for inspection and protect recorded first actions from overwriting.
