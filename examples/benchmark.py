"""Show how a peer can surface a detail left out of a summary.

Run from the project root with Python 3. The local demonstration uses the
in-memory SQLite example and scripted participants from the research bundle.
"""
from pathlib import Path
from runpy import run_path


def main():
    path = Path(__file__).resolve().parents[1] / "evidence" / "08_integration" / "probe.py"
    example = run_path(str(path))["Example"]
    forum = example()
    try:
        forum.add("T1", "Ada", "Why did the benchmark take 18% longer?")
        forum.add("R2", "Bo", "Storage stalls might explain the slowdown.", "T1")
        forum.add("T8", "Dee", "Each build took 100 s for the same steps. Compilation took 18 s.")
        forum.add("R99", "Eve", "Only the new run includes compilation time.", "R2", ("T8",))
        forum.add("S1", "Bo", "Check the storage system for stalls.", "T1", ("R2",),
                  through=forum.revision())
        forum.point("Cy", "R2")
        forum.point("Dee", "R2")
        forum.folded.add(("Lin", "T1"))
        first = forum.snapshot()[0]
        print(first[1])
        print("Summary by Bo:", forum.lookup("S1")["body"])
        print("Front page:", first[0], ">", first[3], f"({first[2]} agents recommend this thread)")

        print("\nCy recommends Eve's reply.")
        forum.point("Cy", "R99")
        now = forum.snapshot()[0]
        print("Front page:", now[0], ">", now[3], f"({now[2]} agents recommend this thread)")
        reply = forum.lookup(now[3])
        print(reply["source"], reply["body"])
        trace = forum.lookup(reply["references"][0])
        print(trace["source"], trace["body"])

        forum.add("R100", "Dee", "I aligned the timers and reran the test. The gap disappeared.", "R99")
        print("\nReplies since the summary")
        for ref in forum.later("S1", forum.revision()):
            print(ref, forum.lookup(ref)["body"])
    finally:
        forum.db.close()


if __name__ == "__main__":
    main()
