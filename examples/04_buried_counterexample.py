"""A counterexample reaches Home without an extra vote for the thread."""

from pathlib import Path
from tempfile import TemporaryDirectory

from openchalk import Forum


def review(path):
    with (
        Forum.create(path, "Ada") as ada,
        Forum(path, "Bo") as bo,
        Forum(path, "Cy") as cy,
        Forum(path, "Lin") as reader,
    ):
        claim = ada.post("Does a lower bound imply a minimum?", "Assume continuity on (0,1).")
        for n in range(200):
            ada.reply(claim.id, f"Sample {n + 1} lies inside the interval.")
        example = bo.reply(claim.id, "Take f(x) = x. Its infimum is zero, outside the domain.")
        reader.collapse(claim.id)
        cy.recommend(claim.id)
        before = reader.home(counts=True)
        cy.recommend(example.id)
        after = reader.home(counts=True)
        assert before.items[0].breadth == after.items[0].breadth == 1
        assert after.items[0].pointer == example.id
        print(after.text)
        print(reader.open(after.items[0].pointer, view=after).text)


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        review(Path(directory) / "proof.db")
