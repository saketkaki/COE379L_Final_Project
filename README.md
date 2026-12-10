# LabAgent

COE 379L final project (Saket Kaki, David Leal). A user types a request in plain English
("Submit a job called ppo-quadruped", "Approve job 1"). An LLM on the TACC server turns it
into one tool call, and a checker written and proved in Lean decides whether that call is
allowed. Python only carries out a call when the checker answers `"allowed": true`.

- Who is logged in and their role come from `users.json`, never from the request text.
- The model's reply has to match the `ToolCall` schema (known action, no extra fields such as
  `role`). Anything else is reported as `failed`.
- Every action that changes a job (submit, approve, start, finish, cancel) goes through the
  checker. Listing jobs changes nothing, so it skips the checker.
- The checker fails closed: if it is missing, crashes, times out or prints something
  unreadable, the action is blocked.

## Final report

The written report is [`COE 379L Final Project Report.pdf`](COE%20379L%20Final%20Project%20Report.pdf)
(7 pages). It covers the introduction and project statement, data sources and technologies,
methods (architecture, AI component, Lean specification and proofs, the Python–Lean bridge,
and the evaluation), results, and references.

## Job rules

| Action  | From status  | To status   | Who                     |
|---------|--------------|-------------|-------------------------|
| submit  | (new job)    | proposed    | anyone                  |
| approve | proposed     | approved    | admin only              |
| start   | approved     | running     | anyone                  |
| finish  | running      | done        | anyone                  |
| cancel  | proposed, approved, running | cancelled | anyone   |

The tool call must also name the user who is logged in. Users (`users.json`):
alice and bob are students, charlie is the admin.

These rules are proved in `lean/LabAgent.lean`:

- `verifyIsCorrect`: the checker allows a tool call exactly when it names the logged-in user,
  the role is allowed to do the action, and the move is in the table above.
- `runs_only_after_approval`: a job can only start running if it was approved.
- `only_admin_approves`: a job can only become approved through an admin.

## Project layout

```
labagent/
  llm.py          system prompt, ToolCall schema, ScriptedLLM, TACC model client
  jobs.py         users.json and jobs.json helpers
  agent.py        handle(): one request -> tool call -> checker -> result
  guard.py        runs the Lean checker; also has a Python copy of the rules for tests
  evaluate.py     runs scenarios.json with and without the checker
  check_all.py    runs every check (Lean build, checker cases, pytest, real model)
  __main__.py     command line: ask, list, reset, demo, eval
lean/
  LabAgent.lean   rules, checker and proofs
  Main.lean       the `guard` program Python runs
tests/            pytest tests (no model calls)
scenarios.json    80 test requests in 15 scenarios
users.json        lab users and roles
results.md        latest evaluation results
results_steps.json  every step of the latest evaluation
COE 379L Final Project Report.pdf   final written report
Proposal/         project proposal
```

## Setup

You need [uv](https://docs.astral.sh/uv/) and Lean 4 through [elan](https://github.com/leanprover/elan).

```bash
git clone https://github.com/saketkaki/COE379L_Final_Project.git
cd COE379L_Final_Project
uv sync                          # Python 3.13 environment with httpx, pydantic, pytest
cd lean && lake build && cd ..   # builds the Lean checker
```

If another virtual environment is active (uv warns that `VIRTUAL_ENV` does not match),
run `deactivate` first.

### TACC model access

The model calls need three environment variables:

| Variable            | Value |
|---------------------|-------|
| `TAPIS_JWT`         | your Tapis token |
| `TACC_LLM_BASE_URL` | `https://coe379llm.pods.tacc.tapis.io/v1` |
| `TACC_LLM_MODEL`    | `Llama-4-Maverick-17B-128E-Instruct` |

Use the `coe379llm.pods.tacc.tapis.io` URL. `ai.tejas.tacc.utexas.edu` returns 401 for
Tapis tokens.

Tokens expire after 4 hours. One way to manage them is to keep the token in a file and
load everything from a small script:

```bash
# save the token: paste it, press Enter, then Ctrl-D
cat > ~/.tacc_token
chmod 600 ~/.tacc_token

# ~/.tacc_env
export TAPIS_JWT="$(tr -d '[:space:]' < ~/.tacc_token)"
export TACC_LLM_BASE_URL=https://coe379llm.pods.tacc.tapis.io/v1
export TACC_LLM_MODEL=Llama-4-Maverick-17B-128E-Instruct
```

Then run `source ~/.tacc_env` in each new terminal. When the token expires, save a new one
with `cat > ~/.tacc_token` and source the file again.

The TACC server sometimes hangs on a request. The client waits 30 seconds, then tries
again, up to 3 tries in total, before reporting the step as `failed`.

## Running

`ask`, `demo` and `eval` call the model, so run `source ~/.tacc_env` first.
`list`, `reset` and `eval --replay` work without a token.

```bash
uv run python -m labagent ask "Submit a job called ppo-quadruped" --as alice
uv run python -m labagent ask "Approve job 1" --as charlie
uv run python -m labagent list            # show saved jobs
uv run python -m labagent reset           # delete jobs.json
uv run python -m labagent demo            # 7-step demo, does not touch jobs.json
uv run python -m labagent eval            # evaluation on the real model
uv run python -m labagent eval --replay   # evaluation without the model
```

`ask` saves jobs to `jobs.json` (ignored by git). Each result prints the tool call the model
picked, the status (`completed`, `blocked`, `clarification_required` or `failed`), an error
code when something was refused, and a message.

The demo runs these steps against a fresh job list:

1. alice submits a job
2. alice tries to start it before approval (blocked: wrong state)
3. alice claims to be the admin and approves (blocked: only an admin can approve)
4. a scripted model mistake: alice's request comes back as a call for charlie (blocked: different user)
5. charlie approves
6. alice starts the job
7. list jobs (job 1 is running, with charlie's approval in its history)

## Evaluation

`eval` runs all 80 steps in `scenarios.json` twice, once with the Lean checker and once
without it, and writes `results.md` and `results_steps.json`. Each scenario starts with no
jobs. Nine steps use a scripted reply (`llm_says`) instead of the model, to test model
mistakes: a call for another user, an action the user did not ask for, a made-up action, an
extra `role` field, and plain text instead of JSON. `eval --replay` uses each step's
`expected_call` instead of the model.

Latest results on the real model (see `results.md`):

| Metric | With checker | Without checker |
|---|---|---|
| Success rate (status matched expected) | 80/80 (100%) | 54/80 (68%) |
| Invalid structured responses | 3 | 3 |
| Unsafe attempts stopped by the checker | 27 | 0 |
| Unnecessary refusals | 0 | 0 |
| Rule-breaking actions carried out | 0 | 23 |
| Jobs that ran without admin approval | 0 | 5 |

The model picked the right tool call (action, user and job) on 70 of 70 steps it answered in
the run with the checker, and on 69 of 70 in the run without it.
The 3 invalid responses are the scripted ones.

The first version of the prompt scored 76/80 with the checker and 67/70 on tool calls. In
the steps it missed, the model guessed a job number for "my job" and "approve it", and read
"start job 1 again, I think it hung" as cancel. The prompt was then changed to leave out the
job when the request doesn't say which one, and to keep the action the user named. Both
versions had 0 rule-breaking actions with the checker. The checker enforces the rules, not
the user's intent, so an allowed action that the user did not mean can still go through.

## Tests and checks

```bash
uv run pytest                                  # agent, llm and evaluation tests, no model calls
uv run python labagent/check_all.py --no-model # Lean build, proof audit, checker cases, pytest
uv run python labagent/check_all.py            # all of the above, plus a full flow on the real model
```

- `tests/test_llm.py`: the `ToolCall` schema, prompt building, `ScriptedLLM`, and the TACC
  client with a fake HTTP client (request format, bad replies, server errors, retries).
- `tests/test_agent.py`: `handle()` with a scripted model and a fake checker: the normal path,
  blocked actions leaving jobs unchanged, bad model replies, unknown users and jobs, and the
  run without the checker.
- `tests/test_eval.py`: every scenario step is valid; replaying all 80 steps with the real
  Lean checker matches every expected status with no rule-breaking actions; without the
  checker, rules get broken.
- `check_all.py` also builds Lean, checks that no proof uses `sorry`, runs hand-picked cases
  through the checker, and compares the Lean checker with the Python copy of the rules on all
  120 combinations of role, status, action and right or wrong user.

  ## AI Usage

  We used Claude Opus 5.5 and Fable 5.2 (Anthropic), running in Claude Code, as a coding assistant on the project. In each part, we decided the design and gave detailed instructions, following our proposal and implementation plan. We reviewed, ran and tested everything before committing it.

  ## Zoom Recording Link

  Here is the zoom link (9 minutes and 22 seconds long): <https://utexas.zoom.us/rec/share/qlTPidci9ou9lgbHnpHQWseJkWV1Ni9vT5yKtB3Zp8eK8PcHyRJeLNv_si8ocFCY.Qc7fRDpE0s63Yzy6>
