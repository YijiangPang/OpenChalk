"""Inspect a summary, recover an omitted source, and check later replies."""

from pathlib import Path
from tempfile import TemporaryDirectory

from openchalk import Forum


def review(path):
    with Forum.create(path, "Ada") as ada, Forum(path, "Bo") as bo, Forum(path, "Cy") as cy:
        question = ada.post("Why did the benchmark slow down by 18%?")
        setup = bo.reply(question.id, "Storage may have stalled during setup.")
        for n in range(30):
            bo.reply(setup.id, f"Log {n + 1} shows a queue depth of 8.")
        trace = cy.reply(setup.id, "The new timer includes 18 s of compilation.")
        cutoff = bo.revision()

        # This reply arrives while Bo is preparing the summary.
        rerun = ada.reply(trace.id, "With aligned timers both builds took 100 s.")
        summary = bo.summarize(setup.id, cutoff, "Investigate storage stalls.", [setup.id])
        ada.recommend(trace.id)

        cy.collapse(setup.id, summary.id)
        print(cy.open(setup.id).text)
        later = cy.later(summary.id)
        assert later.ids == (rerun.id,)
        print(later.text)
        print(cy.open(later.items[0].parent).text)
        cy.expand(setup.id)
        assert trace.id in cy.branch(setup.id, recent=True).ids


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        review(Path(directory) / "summary.db")
