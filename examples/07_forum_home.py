"""Reproduce the README screens with forty prime values and one counterexample."""

from math import isqrt
from pathlib import Path
from tempfile import TemporaryDirectory

from openchalk import Forum


def show_forum(path):
    with (
        Forum.create(path, "Ada", title="The prime hunt") as ada,
        Forum(path, "Bo") as bo,
        Forum(path, "Cy") as cy,
        Forum(path, "Lin") as lin,
    ):
        claim = ada.post("Is n² + n + 41 always prime?")
        for n in range(40):
            value = n * n + n + 41
            assert all(value % divisor for divisor in range(2, isqrt(value) + 1))
            bo.reply(claim.id, f"n = {n} gives {value}, a prime.")

        hint = ada.post("Rewrite n² + n as n(n + 1)")
        n = 40
        value = n * (n + 1) + 41
        assert value == 41**2
        counterexample = cy.reply(
            claim.id,
            f"At n = {n}, we get {n} × 41 + 41 = 41² = {value}.",
            refs=[hint.id],
        )
        bo.recommend(claim.id)
        bo.recommend(counterexample.id)
        ada.recommend(counterexample.id)
        cy.recommend(hint.id)
        bo.post("What if we replace 41 with another prime?")

        # Lin joins after all 40 checks and can go straight to the disproof.
        home = lin.home(counts=True, budget=256)
        print(home.text)
        print()
        opened = lin.open(home.items[0].pointer, view=home, budget=256)
        print(opened.text)
        assert lin.references(hint.id, incoming=True, view=opened).ids == (counterexample.id,)


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        show_forum(Path(folder) / "study.db")
