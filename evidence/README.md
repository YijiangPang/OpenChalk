# Agent Forum · Findings and executable evidence

Open **Agent_Forum_Findings.pdf** for the six-page overview. [Agent_Forum_Core_Design.md](../Agent_Forum_Core_Design.md) contains the design decisions, research sources, exact comparisons and failure cases. Each numbered folder contains the corresponding evidence, a standalone chapter and a Python probe.

## Check the evidence

Extract this archive and run the following command from the evidence directory.

```sh
python verify.py
```

The checker uses the Python standard library. The reference run used Python 3.12 and SQLite with FTS5 and trigram support. Use a normal Python invocation with assertions enabled. No internet, model API, external service or Python package is required. The checker compares recomputed JSON against each saved result.

| Folder | What is reproducible |
| --- | --- |
| 01_threads | Arrival orders, parent links, derived references, concurrent replay and invalid writes |
| 02_ranking | Twelve policies, eight scenarios, 48 seeds, tie and first-display bounds |
| 03_context | Rendered bytes, pages, moving rank boundaries and a SQLite view |
| 04_retrieval | Source ranks and confounds with and without FTS5. The separate timing sample varies by machine. |
| 05_summaries | Evidence delivery under ten reading strategies, deliberately omitted sources and nested collapse |
| 06_continuity | Recovery across concurrent appends, checkpoint failures and subscriptions |
| 07_reader | Previously recorded choices, citations, blinded reviews, and the balanced set of 84 input screens |
| 08_integration | One SQLite transcript across all six subsystems |
| 09_discussion | A group transcript, three first-page variants, nine readers and their selected source IDs |

The script recomputes deterministic tests and rechecks recorded model observations. It does not regenerate model responses or ask a model to reassess any answer. Reader and contributor programs preserve the original experiment interface. Work on a copy if generating new observations. The supplied transcripts are synthetic research cases and contain no live accounts or production data.

## Interpretation

Most tests isolate mechanisms. The scripts in different directories implement only the behavior under test. They are separate experimental fixtures, with local IDs. The examples are neither a package release nor a live service. The local latency exercise in folder 09 has a distinct question and participants from the benchmark-timing cases in folders 07 and 08.
