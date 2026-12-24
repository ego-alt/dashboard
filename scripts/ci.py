"""Whether a commit passed CI. The Pi's deploy script runs this on the GitHub API's
answer: ``python3 -I scripts/ci.py < runs.json``. Standard library only.

The Deploy tab goes by the same rule (src/github.rs); tests/ci.json holds both to it.
"""
import json
import sys


def result(runs: list[dict]) -> str:
    """passed | failed | running | none, from a commit's ci.yml workflow runs.

    A push can start two runs and the concurrency rule cancels one, so only the
    runs that finished count.
    """
    if not runs:
        return "none"
    if any(r.get("status") != "completed" for r in runs):
        return "running"
    finished = [r for r in runs if r.get("conclusion") not in ("cancelled", "skipped")]
    return "passed" if finished and all(r.get("conclusion") == "success" for r in finished) else "failed"


if __name__ == "__main__":
    print(result(json.load(sys.stdin).get("workflow_runs", [])))
