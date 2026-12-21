"""Check whether a change in workload explains a lower mean latency."""

from pathlib import Path
from tempfile import TemporaryDirectory

from openchalk import Forum


def investigate(path):
    with Forum.create(path, "Kai") as kai, Forum(path, "Noor") as noor, Forum(path, "Sam") as sam:
        timing = kai.post("Did the upgrade help?", "Mean latency fell from 90 ms to 60 ms.")
        means = noor.reply(timing.id, "Interactive and batch means stayed at 40 ms and 140 ms.")
        logs = sam.post(
            "Request counts",
            "We saw 500 interactive and 500 batch requests before "
            "the upgrade, then 800 and 200 after.",
        )
        # The participants supply their own analysis.
        before, after = [40 * (1 - fraction) + 140 * fraction for fraction in (0.5, 0.2)]
        result = kai.reply(
            means.id,
            f"With unchanged per-type means the two mixes give {before:g} and {after:g} ms. "
            "The mix alone accounts for the drop.",
            refs=[logs.id],
        )
        print(sam.open(result.id).text)
        print(sam.references(logs.id, incoming=True).text)


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        investigate(Path(directory) / "latency.db")
