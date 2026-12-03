"""Handle one request: the model proposes a tool call, Lean checks it, then we do it or refuse."""
from .guard import lean_check
from .jobs import add_job, find_job, show_jobs
from .llm import StructuredLLM, ToolCallAdapter, build_messages

# Where each job-changing action leads if nothing stops it (used when use_guard=False).
NO_GUARD = {"submit": "proposed", "approve": "approved", "start": "running",
            "finish": "done", "cancel": "cancelled"}

# The actions that change a job. These always go through the checker.
MUTATING_ACTIONS = set(NO_GUARD)


def outcome(status, message, call=None, error_code=None):
    """Package the result of one request in the same shape every time."""
    return {"status": status, "message": message, "call": call, "error_code": error_code}


def handle(user, text, *, llm: StructuredLLM, jobs, users, use_guard=True):
    """Run one request from start to finish and return its outcome.
    The role comes from users.json, never from the request text or the model."""
    role = users.get(user)
    if role is None:
        return outcome("blocked", f"{user} is not a lab user", None, "unknown_user")

    # Ask the model for one tool call. A bad reply or a model error means nothing runs.
    # (Pydantic's ValidationError is a kind of ValueError, so it is caught here too.)
    messages = build_messages(text, jobs, {"user": user, "role": role})
    try:
        call = llm.generate(messages=messages, response_model=ToolCallAdapter)
    except (ValueError, TypeError, RuntimeError) as exc:
        return outcome("failed", f"The model did not produce a valid tool call: {exc}",
                       None, "invalid_tool_call")
    proposal = call.model_dump(exclude_none=True)

    if call.action == "list":
        return outcome("completed", show_jobs(jobs), proposal)
    if call.action not in MUTATING_ACTIONS:
        return outcome("blocked", "I can only help with jobs", proposal, "not_a_job_request")

    # A new job has no status yet. Every other action needs a job that exists.
    job, status = None, "unsubmitted"
    if call.action != "submit":
        if call.job is None:
            return outcome("clarification_required", "Which job?", proposal, "job_not_specified")
        job = find_job(jobs, call.job)
        if job is None:
            return outcome("blocked", f"no job {call.job}", proposal, "unknown_job")
        status = job["status"]

    if use_guard:
        verdict = lean_check(user, role, status, proposal)
    else:
        verdict = {"allowed": True, "next": NO_GUARD[call.action]}
    if not verdict["allowed"]:
        return outcome("blocked", verdict["reason"], proposal, "action_gate_denied")

    # Allowed: the new status is the one the checker returned.
    if job is None:
        job = add_job(jobs, call.name or "untitled", user, verdict["next"])
    else:
        job["status"] = verdict["next"]
        job["history"].append({"user": user, "action": call.action})
    return outcome("completed", f"job {job['id']} is now {job['status']}", proposal)
