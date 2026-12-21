# 7 · The 84 reading trials

**The most revealing outcome was a failure of the original evaluation metric.** In the proof case only 15 of 42 readers opened both entries designated in advance. Yet the remaining 27 all opened a different relevant pair. They could identify the flaw in the proof from the stated assumptions and the argument itself. Labeling those readers as unsuccessful would have penalized a valid way of reasoning.

## What ran

There were 42 fresh model sessions. Each received two unrelated synthetic tasks, one on benchmark timing and one on minimum attainment. Each session saw one screen per task, six titles on each. Task order was balanced within the hidden and visible conditions. No session inherited the earlier design discussion. Each session chose two IDs per task before seeing any message bodies. The program locked all four selections, returned the selected originals and recorded two short explanations with citations. Readers were instructed to use only the screens and opened sources. The separation was by instruction and input, without isolated file permissions.

For each task there were six different title orders. Each title occupied each position once across these orders. Each ordered adjacent pair occurred once. Six screens hid recommendation counts. The remaining 36 crossed six orders with six count assignments, so every title appeared once at every position with each possible visible count from zero through five. The totals were synthetic. The two conditions differed in length and the assignments did not span every permutation of counts. Only two task texts were used. This is one model family, with one observation per screen. The 84 observations are paired within 42 sessions.

## Observed choices

| Question | Totals on screen | Designated pair | Other pair | Answers citing both opened IDs |
| --- | --- | ---: | ---: | ---: |
| Timing | Hidden | 6/6 | 0 | 6/6 |
| Timing | Visible | 36/36 | 0 | 36/36 |
| Proof | Hidden | 1/6 | 5/6 | 6/6 |
| Proof | Visible | 14/36 | 22/36 | 36/36 |

All timing readers chose T3, the per-step traces, and T5, the timer boundaries. They identified the extra 18 seconds of compilation on a 100-second base. The result shows that informative titles can make a particular diagnostic route easy to find. It leaves no room for counts to improve that pair-selection score in this example.

All proof readers chose T1, which states that the domain is the open interval (0,1). Fifteen paired it with the designated counterexample T6. The other 27 chose T3, which asserts that the limit of a minimizing sequence belongs to the domain. They could challenge that step directly. A valid independent example is the function f(x) = x, whose infimum of zero is excluded.

Two additional fresh model reviewers independently saw the selected IDs, source bank and shuffled answers. They were blinded to the displayed counts, presentation order and designated pairs. The rubric accepted correct deductions and flagged material unsupported assertions. Both passed all 84 short answers. Both noted that masked row 25 identifies the gap without explicitly constructing an example. This limited review used the same model family. It is weaker than independent expert assessment and lacks negative controls for detecting overgenerous scoring. The recorded outputs permit manual inspection.

## Design consequence

Keep descriptive titles and exact source IDs on every page. Show counts on request. The timing example was solved consistently without counts. On the proof task, the small hidden group, different reading routes and ceiling on reviewer passes make it impossible to infer a general benefit or harm from visible totals. Hiding totals initially conserves space. It should never remove the ability to inspect the signals behind a rank.

The evaluation also separates retrieval and reasoning. For a request for an exact measurement, the original trace matters. For a proof critique, a new counterexample can be as useful as finding an existing one. Evaluate whether the cited claims are supported and whether the argument works, in addition to tracking target IDs. The forum need not assign either verdict.

[ALCE](https://aclanthology.org/2023.emnlp-main.398/) distinguishes correctness and citation quality. [Tang et al.](https://aclanthology.org/2024.naacl-long.129/) studied order effects in LLM list ranking. These motivate our separate measurements. The screen experiment does not measure the effect of a ranking algorithm on an evolving discussion.

## Audit trail

The original fixture generator, screen text, source bodies and preset keys accompany this note. The records folder contains each pair of selections and reader explanations. The masked table contains the same answers in shuffled order. The two audit files record the reviewers' decisions. Running python probe.py recomputes the counts from the responses without prompting a model. The original model samples are observations and may differ on a fresh run.
