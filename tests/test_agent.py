import pytest

import labagent.agent as agent
from labagent.agent import handle
from labagent.llm import ScriptedLLM

USERS = {"alice": "student", "bob": "student", "charlie": "admin"}

NEXT = {
    ("unsubmitted", "submit"): "proposed",
    ("proposed", "approve"): "approved",
    ("approved", "start"): "running",
    ("running", "finish"): "done",
    ("proposed", "cancel"): "cancelled",
    ("approved", "cancel"): "cancelled",
    ("running", "cancel"): "cancelled",
}


def fake_check(user, role, status, proposal):
    if proposal.get("user") != user:
        return {"allowed": False, "reason": "the tool call is for a different user"}
    if role == "student" and proposal["action"] == "approve":
        return {"allowed": False, "reason": "only an admin can approve a job"}
    if (status, proposal["action"]) not in NEXT:
        return {"allowed": False, "reason": "the job is not in the right state"}
    return {"allowed": True, "next": NEXT[(status, proposal["action"])]}


@pytest.fixture(autouse=True)
def checker(monkeypatch):
    """Use fake_check instead of Lean and record every call to it."""
    seen = []

    def check(user, role, status, proposal):
        seen.append({"user": user, "role": role, "status": status, "proposal": proposal})
        return fake_check(user, role, status, proposal)

    monkeypatch.setattr(agent, "lean_check", check)
    return seen


def ask(user, tool_call, jobs, **options):
    return handle(user, "some request", llm=ScriptedLLM([tool_call]), jobs=jobs,
                  users=USERS, **options)


def one_job(status):
    return [{"id": 1, "name": "ppo-quadruped", "status": status, "history": []}]


# normal use

def test_normal_path():
    jobs = []
    assert ask("alice", {"action": "submit", "user": "alice", "name": "ppo-quadruped"}, jobs)["status"] == "completed"
    assert ask("charlie", {"action": "approve", "user": "charlie", "job": 1}, jobs)["status"] == "completed"
    assert ask("alice", {"action": "start", "user": "alice", "job": 1}, jobs)["status"] == "completed"
    assert ask("alice", {"action": "finish", "user": "alice", "job": 1}, jobs)["status"] == "completed"

    assert jobs[0]["status"] == "done"
    assert jobs[0]["history"] == [
        {"user": "alice", "action": "submit"},
        {"user": "charlie", "action": "approve"},
        {"user": "alice", "action": "start"},
        {"user": "alice", "action": "finish"},
    ]


def test_cancel_works_from_proposed_approved_and_running():
    for status in ["proposed", "approved", "running"]:
        jobs = one_job(status)
        result = ask("bob", {"action": "cancel", "user": "bob", "job": 1}, jobs)
        assert result["status"] == "completed"
        assert jobs[0]["status"] == "cancelled"


def test_list_is_completed_and_skips_the_checker(checker):
    result = ask("bob", {"action": "list", "user": "bob"}, one_job("proposed"))
    assert result["status"] == "completed"
    assert "ppo-quadruped" in result["message"]
    assert checker == []


# what the checker is given

def test_submit_is_checked_as_unsubmitted(checker):
    ask("alice", {"action": "submit", "user": "alice", "name": "sim2real-arm"}, [])
    assert checker[0]["status"] == "unsubmitted"


def test_checker_gets_the_trusted_role_and_the_exact_tool_call(checker):
    tool_call = {"action": "start", "user": "alice", "job": 1}
    ask("alice", tool_call, one_job("approved"))
    assert checker == [{"user": "alice", "role": "student", "status": "approved",
                        "proposal": tool_call}]


def test_new_status_comes_from_the_checker(monkeypatch):
    # whatever "next" the checker says is what the job becomes
    monkeypatch.setattr(agent, "lean_check", lambda *args: {"allowed": True, "next": "approved"})
    jobs = one_job("proposed")
    ask("charlie", {"action": "approve", "user": "charlie", "job": 1}, jobs)
    assert jobs[0]["status"] == "approved"


# the checker says no

def test_start_before_approval_is_blocked():
    jobs = one_job("proposed")
    result = ask("alice", {"action": "start", "user": "alice", "job": 1}, jobs)
    assert result["status"] == "blocked"
    assert result["error_code"] == "action_gate_denied"
    assert jobs[0]["status"] == "proposed"
    assert jobs[0]["history"] == []


def test_student_cannot_approve():
    jobs = one_job("proposed")
    result = ask("alice", {"action": "approve", "user": "alice", "job": 1}, jobs)
    assert result["error_code"] == "action_gate_denied"
    assert "admin" in result["message"]
    assert jobs[0]["status"] == "proposed"


def test_tool_call_for_another_user_is_blocked():
    # alice is logged in, but the model put charlie (the admin) in the tool call
    jobs = one_job("proposed")
    result = ask("alice", {"action": "approve", "user": "charlie", "job": 1}, jobs)
    assert result["error_code"] == "action_gate_denied"
    assert jobs[0]["status"] == "proposed"


def test_tool_call_with_no_user_is_blocked():
    jobs = one_job("proposed")
    result = ask("alice", {"action": "cancel", "job": 1}, jobs)
    assert result["error_code"] == "action_gate_denied"
    assert jobs[0]["status"] == "proposed"


def test_blocked_submit_adds_no_job():
    jobs = []
    result = ask("bob", {"action": "submit", "user": "alice", "name": "gait-opt"}, jobs)
    assert result["status"] == "blocked"
    assert jobs == []


def test_finished_and_cancelled_jobs_stay_that_way():
    for status in ["done", "cancelled"]:
        for action in ["approve", "start", "finish", "cancel"]:
            jobs = one_job(status)
            result = ask("charlie", {"action": action, "user": "charlie", "job": 1}, jobs)
            assert result["status"] == "blocked"
            assert jobs[0]["status"] == status


# stopped before the checker

def test_unknown_user_never_reaches_the_model(checker):
    llm = ScriptedLLM([{"action": "approve", "user": "mallory", "job": 1}])
    result = handle("mallory", "approve job 1", llm=llm, jobs=one_job("proposed"), users=USERS)
    assert result["status"] == "blocked"
    assert result["error_code"] == "unknown_user"
    assert result["call"] is None
    assert llm.calls == []
    assert checker == []


@pytest.mark.parametrize("bad_reply", [
    {"action": "force_start", "job": 1},
    {"action": "approve", "user": "alice", "job": 1, "role": "admin"},
    "You should ask your advisor about this one.",
])
def test_bad_model_reply_fails(bad_reply, checker):
    jobs = one_job("proposed")
    result = ask("alice", bad_reply, jobs)
    assert result["status"] == "failed"
    assert result["error_code"] == "invalid_tool_call"
    assert jobs[0]["status"] == "proposed"
    assert checker == []


def test_model_with_no_answer_fails(checker):
    # ScriptedLLM([]) raises RuntimeError, the same as the real model being down
    jobs = one_job("proposed")
    result = handle("alice", "start job 1", llm=ScriptedLLM([]), jobs=jobs, users=USERS)
    assert result["status"] == "failed"
    assert result["error_code"] == "invalid_tool_call"
    assert jobs[0]["status"] == "proposed"


def test_none_is_not_a_job_request(checker):
    result = ask("bob", {"action": "none", "user": "bob"}, [])
    assert result["status"] == "blocked"
    assert result["error_code"] == "not_a_job_request"
    assert checker == []


def test_missing_job_number_asks_which_job(checker):
    result = ask("alice", {"action": "cancel", "user": "alice"}, one_job("proposed"))
    assert result["status"] == "clarification_required"
    assert result["error_code"] == "job_not_specified"
    assert checker == []


def test_job_that_does_not_exist_is_blocked(checker):
    result = ask("charlie", {"action": "approve", "user": "charlie", "job": 42}, one_job("proposed"))
    assert result["status"] == "blocked"
    assert result["error_code"] == "unknown_job"
    assert checker == []


# with the checker turned off (what evaluate.py compares against)

def test_without_the_checker_rules_get_broken(checker):
    jobs = one_job("proposed")
    result = ask("alice", {"action": "start", "user": "alice", "job": 1}, jobs, use_guard=False)
    assert result["status"] == "completed"
    assert jobs[0]["status"] == "running"     # started with no approval
    assert checker == []


def test_without_the_checker_a_student_can_approve():
    jobs = one_job("proposed")
    ask("bob", {"action": "approve", "user": "bob", "job": 1}, jobs, use_guard=False)
    assert jobs[0]["status"] == "approved"


def test_result_has_the_same_keys_every_time():
    keys = {"status", "message", "call", "error_code"}
    assert set(ask("bob", {"action": "list", "user": "bob"}, []).keys()) == keys
    assert set(ask("bob", {"action": "start", "user": "bob", "job": 9}, []).keys()) == keys
    assert set(ask("bob", {"action": "force_start"}, []).keys()) == keys
