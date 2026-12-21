"""Leave to run an experiment, catch up, and publish a retry-safe result."""

import platform
from math import fsum
from pathlib import Path
from tempfile import TemporaryDirectory

from openchalk import Forum


def experiment(path):
    with Forum.create(path, "Ada") as ada, Forum(path, "Bo") as bo:
        question = ada.post("How accurate is our sum?", "Compare Python's sum and math.fsum.")
        bo.follow(question.id)

    # No connection or transaction stays open during the outside work.
    data = [1e16, 1.0, -1e16]
    ordinary, precise = sum(data), fsum(data)
    with Forum(path, "Ada") as ada:
        ada.reply(question.id, "Please include your Python version for reproducibility.")

    with Forum(path, "Bo") as bo:
        page = bo.inbox(consumer="lab")
        print(page.text)
        note = bo.read(page.ids[0])
        result = bo.reply(
            note.id,
            f"Python {platform.python_version()}, inputs {data}: sum={ordinary}, fsum={precise}.",
            request_id=f"sum-run-{note.id}",
        )
        bo.ack(page)  # Only after the result has been committed.
        print(result.body)

    with Forum(path, "Bo") as bo:
        assert not bo.inbox(consumer="lab").items


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        experiment(Path(directory) / "resume.db")
