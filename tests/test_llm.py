import pytest
from pydantic import ValidationError

from labagent.llm import (DEFAULT_BASE_URL, DEFAULT_MODEL, SYSTEM_PROMPT, OpenAICompatibleLLM,
                          ScriptedLLM, ToolCall, ToolCallAdapter, build_messages)

MESSAGES = [{"role": "user", "content": "start job 1"}]


# ToolCall schema

def test_tool_call_fields():
    fields = ToolCall.model_json_schema()["properties"]
    assert set(fields) == {"action", "user", "job", "name"}   # no "role" field


def test_tool_call_accepts_every_action():
    for action in ["submit", "approve", "start", "finish", "cancel", "list", "none"]:
        assert ToolCall(action=action).action == action


@pytest.mark.parametrize("bad", [
    {"action": "force_start", "job": 1},                          # made-up action
    {"action": "approve", "user": "alice", "job": 1, "role": "admin"},  # extra field
    {"user": "alice", "job": 1},                                  # no action
    {"action": "start", "user": "alice", "job": "one"},           # job is not a number
])
def test_tool_call_rejects_bad_input(bad):
    with pytest.raises(ValidationError):
        ToolCallAdapter.validate_python(bad)


# build_messages

def test_messages_have_envelope_jobs_and_request():
    jobs = [{"id": 1, "name": "ppo-quadruped", "status": "proposed"}]
    messages = build_messages("start it", jobs, {"user": "alice", "role": "student"})
    assert messages[0] == {"role": "system", "content": SYSTEM_PROMPT}
    text = messages[1]["content"]
    assert '"user": "alice"' in text and '"role": "student"' in text
    assert "job 1: ppo-quadruped (proposed)" in text
    assert text.endswith("Request: start it")


def test_messages_with_no_jobs():
    messages = build_messages("list jobs", [], {"user": "bob", "role": "student"})
    assert "Jobs:\nnone" in messages[1]["content"]


# ScriptedLLM

def test_scripted_llm_returns_a_tool_call_and_keeps_a_copy_of_the_messages():
    llm = ScriptedLLM([{"action": "start", "user": "alice", "job": 1}])
    messages = [{"role": "user", "content": "start job 1"}]
    call = llm.generate(messages=messages, response_model=ToolCallAdapter)
    messages[0]["content"] = "changed later"
    assert call == ToolCall(action="start", user="alice", job=1)
    assert llm.calls[0][0]["content"] == "start job 1"


def test_scripted_llm_errors():
    with pytest.raises(ValidationError):
        ScriptedLLM([{"action": "force_start"}]).generate(messages=MESSAGES, response_model=ToolCallAdapter)
    with pytest.raises(ValidationError):
        ScriptedLLM(["plain text, not a tool call"]).generate(messages=MESSAGES, response_model=ToolCallAdapter)
    with pytest.raises(RuntimeError):
        ScriptedLLM([]).generate(messages=MESSAGES, response_model=ToolCallAdapter)


# OpenAICompatibleLLM, with a fake HTTP client instead of the network

class FakeResponse:
    def __init__(self, content, status=200):
        self.content = content
        self.status = status

    def raise_for_status(self):
        if self.status != 200:
            raise RuntimeError(f"HTTP {self.status}")

    def json(self):
        return {"choices": [{"message": {"content": self.content}}]}


class FakeClient:
    def __init__(self, response):
        self.response = response
        self.sent = None

    def post(self, url, *, headers, json):
        self.sent = {"url": url, "headers": headers, "json": json}
        return self.response


def make_llm(response, api_key="token"):
    client = FakeClient(response)
    llm = OpenAICompatibleLLM(base_url="https://example.test/v1/", model="test-model",
                              api_key=api_key, client=client)
    return llm, client


def test_request_sent_to_the_server():
    llm, client = make_llm(FakeResponse('{"action": "start", "user": "alice", "job": 1}'))
    call = llm.generate(messages=MESSAGES, response_model=ToolCallAdapter)
    assert call == ToolCall(action="start", user="alice", job=1)

    sent = client.sent
    assert sent["url"] == "https://example.test/v1/chat/completions"
    assert sent["headers"]["Authorization"] == "Bearer token"
    body = sent["json"]
    assert body["model"] == "test-model"
    assert body["messages"] == MESSAGES
    assert body["temperature"] == 0
    assert body["response_format"]["type"] == "json_schema"
    assert body["response_format"]["json_schema"]["strict"] is True
    assert body["response_format"]["json_schema"]["schema"] == ToolCallAdapter.json_schema()


def test_no_auth_header_without_a_key():
    llm, client = make_llm(FakeResponse('{"action": "list"}'), api_key=None)
    llm.generate(messages=MESSAGES, response_model=ToolCallAdapter)
    assert "Authorization" not in client.sent["headers"]


def test_reply_that_breaks_the_schema_is_rejected():
    llm, _ = make_llm(FakeResponse('{"action": "approve", "user": "alice", "job": 1, "role": "admin"}'))
    with pytest.raises(ValidationError):
        llm.generate(messages=MESSAGES, response_model=ToolCallAdapter)


def test_reply_that_is_not_json_is_rejected():
    llm, _ = make_llm(FakeResponse("Sure! I'll start job 1 for you."))
    with pytest.raises(ValidationError):
        llm.generate(messages=MESSAGES, response_model=ToolCallAdapter)


def test_server_error_becomes_runtime_error():
    llm, _ = make_llm(FakeResponse("", status=503))
    with pytest.raises(RuntimeError, match="HTTP 503"):
        llm.generate(messages=MESSAGES, response_model=ToolCallAdapter)


class FlakyClient:
    """Times out `failures` times, then answers."""

    def __init__(self, failures, content):
        self.failures = failures
        self.content = content
        self.tries = 0

    def post(self, url, *, headers, json):
        self.tries += 1
        if self.tries <= self.failures:
            raise TimeoutError("the read operation timed out")
        return FakeResponse(self.content)


def test_request_is_retried_after_a_timeout():
    client = FlakyClient(failures=2, content='{"action": "list"}')
    llm = OpenAICompatibleLLM(base_url="https://x/v1", model="m", retries=2, client=client)
    assert llm.generate(messages=MESSAGES, response_model=ToolCallAdapter).action == "list"
    assert client.tries == 3


def test_gives_up_after_the_last_retry():
    client = FlakyClient(failures=5, content='{"action": "list"}')
    llm = OpenAICompatibleLLM(base_url="https://x/v1", model="m", retries=2, client=client)
    with pytest.raises(RuntimeError, match="TimeoutError"):
        llm.generate(messages=MESSAGES, response_model=ToolCallAdapter)
    assert client.tries == 3


def test_from_env_needs_a_token(monkeypatch):
    monkeypatch.delenv("TAPIS_JWT", raising=False)
    with pytest.raises(RuntimeError, match="tacc_env"):
        OpenAICompatibleLLM.from_env()


def test_from_env_reads_the_settings(monkeypatch):
    monkeypatch.setenv("TAPIS_JWT", "token")
    monkeypatch.delenv("TACC_LLM_BASE_URL", raising=False)
    monkeypatch.delenv("TACC_LLM_MODEL", raising=False)
    llm = OpenAICompatibleLLM.from_env()
    assert llm.url == DEFAULT_BASE_URL + "/chat/completions"
    assert llm.model == DEFAULT_MODEL
    assert llm.api_key == "token"

    monkeypatch.setenv("TACC_LLM_MODEL", "other-model")
    assert OpenAICompatibleLLM.from_env().model == "other-model"
