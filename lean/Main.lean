import LabAgent
open Lean

/-- One line of input: trusted context and the LLM's raw tool call-/
structure Input where
  context : TrustedContext
  proposal : Json
  deriving FromJson

def deny (reason : String) : Json :=
  Json.mkObj [("allowed", Json.bool false), ("reason", Json.str reason)]

def allow (t : Status) : Json :=
  Json.mkObj [("allowed", Json.bool true), ("next", toJson t)]

/-- The verdict. `allowed` is literally `verify`, the function we prove correct.
    Everything else here only builds the message. -/
def answer (inp : Input) : Json :=
  if verify inp.context inp.proposal then
    match (fromJson? inp.proposal : Except String Proposal) with
    | .ok p =>
      match step inp.context.role inp.context.status p.action with
      | .ok t => allow t
      | .error _ => deny "the checker could not compute the next status"
    | .error _ => deny "the tool call could not be read"
  else
    match (fromJson? inp.proposal : Except String Proposal) with
    | .error _ => deny "the tool call could not be read"
    | .ok p =>
      if p.user != inp.context.user then
        deny "the tool call is for a different user than the one logged in"
      else
        match step inp.context.role inp.context.status p.action with
        | .error msg => deny msg
        | .ok _ => deny "the checker said no"

def main : IO UInt32 := do
  let stdin ← IO.getStdin
  let line ← stdin.getLine
  match Json.parse line with
  | .error _ =>
    IO.println (deny "the input is not valid JSON").compress
    return 0
  | .ok j =>
    match (fromJson? j : Except String Input) with
    | .error _ =>
      IO.println (deny "the input is missing the context or proposal").compress
      return 0
    | .ok inp =>
      IO.println (answer inp).compress
      return 0
