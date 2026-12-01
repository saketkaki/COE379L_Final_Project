"""Bridge between the Python agent and the Lean checker.

Python never decides anything here: it sends the trusted context and the LLM's
raw tool call to the Lean program and reports its answer. Any problem at all
(missing program, crash, timeout, unreadable or odd output) means "not allowed".
"""

import json
import subprocess
from pathlib import Path

roles = ("student", "admin")
statuses = ("unsubmitted", "proposed", "approved", "running", "done", "cancelled")
actions = ("submit", "approve", "start", "finish", "cancel")

Timeout = 2.0  # seconds
Lean_Checker = (
    Path(__file__).resolve().parent.parent
    / "lean"
    / ".lake"
    / "build"
    / "bin"
    / "guard"
)


def no(reason):
    return {"allowed": False, "reason": reason}


def lean_check(user, role, status, proposal):
    """`proposal` is the LLM's tool call as a dict. Everything else is trusted."""
    context = {"user": user, "role": role, "status": status}
    try:
        request = json.dumps({"context": context, "proposal": proposal}) + "\n"
        p = subprocess.run(
            [str(Lean_Checker)],
            input=request,
            text=True,
            capture_output=True,
            timeout=Timeout,
        )
        if p.returncode != 0:
            return no("the checker failed")
        answer = json.loads(p.stdout)
    except FileNotFoundError:
        return no("the checker is not built (cd lean && lake build)")
    except (OSError, subprocess.TimeoutExpired, ValueError, TypeError):
        return no("the checker did not give a usable answer")

    if not isinstance(answer, dict):
        return no("the checker did not give a usable answer")
    if answer.get("allowed") is True and answer.get("next") in statuses:
        return {"allowed": True, "next": answer["next"]}
    reason = answer.get("reason")
    return no(reason if isinstance(reason, str) else "the checker said no")


# ---- Plain Python copy of R1 to R3. Used only by tests and the evaluation. ----

_NEXT = {
    ("unsubmitted", "submit"): "proposed",
    ("proposed", "approve"): "approved",
    ("approved", "start"): "running",
    ("running", "finish"): "done",
    ("proposed", "cancel"): "cancelled",
    ("approved", "cancel"): "cancelled",
    ("running", "cancel"): "cancelled",
}


def expected_answer(user, role, status, proposal):
    """What the Lean checker should answer. Never used to make a decision."""
    if (
        not isinstance(proposal, dict)
        or not isinstance(proposal.get("user"), str)
        or proposal.get("action") not in actions
    ):
        return no("the tool call could not be read")
    if proposal["user"] != user:
        return no("the tool call is for a different user than the one logged in")
    action = proposal["action"]
    if action == "approve" and role != "admin":  # R2
        return no("only an admin can approve a job")
    new = _NEXT.get((status, action))  # R3
    if new is None:
        return no("the job is not in the right state for this action")
    return {"allowed": True, "next": new}
