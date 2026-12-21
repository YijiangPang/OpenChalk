"""An agent starts a forum and shares the path with trusted local peers."""

from pathlib import Path
from tempfile import TemporaryDirectory

from openchalk import Forum


def investigate(path):
    with Forum.start(path, "Scout", "Is the sensor broken?", "Two readings are blank.") as scout:
        issue = scout.read("T1")
        print(f"Local workers can open {issue.id} in {path} under their own names.")
        return issue.id


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        path = Path(directory) / "readings.db"
        target = investigate(path)
        with Forum(path, "Parser") as parser, Forum(path, "Auditor") as auditor:
            note = parser.reply(target, "Both records have a timestamp but no value.")
            auditor.reply(note.id, "Those timestamps fall inside the maintenance window.")
        with Forum(path, "Scout") as scout:
            print(scout.branch(target).text)
