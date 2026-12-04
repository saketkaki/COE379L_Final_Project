import LabAgent
open Lean


-- Reads one line of JSON from stdin and prints one line of JSON.
--
-- input:  {"context": {"user": ..., "role": ..., "status": ...},
--          "proposal": {"user": ..., "action": ..., "job": ...}}
-- output: {"allowed": true, "next": "running"}
--     or  {"allowed": false, "reason": "..."}


structure Input where
  context : TrustedContext
  proposal : Json
  deriving FromJson


def deny (reason : String) : Json :=
  Json.mkObj [("allowed", Json.bool false), ("reason", Json.str reason)]


def allow (t : Status) : Json :=
  Json.mkObj [("allowed", Json.bool true), ("next", toJson t)]


-- the new status for an allowed proposal
def nextStatus (ctx : TrustedContext) (x : Json) : Option Status :=
  match (fromJson? x : Except String Proposal) with
  | .ok p    => transition? ctx.status p.action
  | .error _ => none


-- why the proposal was blocked, checking R1, then R2, then R3
def reason (ctx : TrustedContext) (x : Json) : String :=
  match (fromJson? x : Except String Proposal) with
  | .error _ => "the tool call could not be read"
  | .ok p =>
    if p.user != ctx.user then
      "the tool call is for a different user than the one logged in"
    else if p.action == .approve && ctx.role != .admin then
      "only an admin can approve a job"
    else
      "the job is not in the right state for this action"


-- The yes or no comes from verify, which is the function we proved correct.
-- The rest only picks the message.
def answer (inp : Input) : Json :=
  if verify inp.context inp.proposal then
    match nextStatus inp.context inp.proposal with
    | some t => allow t
    | none   => deny "the checker could not compute the next status"
  else
    deny (reason inp.context inp.proposal)


def main : IO Unit := do
  let line ← (← IO.getStdin).getLine
  match Json.parse line with
  | .error _ =>
    IO.println (deny "the input is not valid JSON").compress
  | .ok j =>
    match (fromJson? j : Except String Input) with
    | .error _ =>
      IO.println (deny "the input is missing the context or proposal").compress
    | .ok inp =>
      IO.println (answer inp).compress
