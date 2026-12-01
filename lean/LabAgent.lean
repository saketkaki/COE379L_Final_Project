import Lean
open Lean

/-!
# LabAgent: a verified guard for LLM tool calls

## L1. Specification in words

The checker gets two inputs:
* the TRUSTED CONTEXT, built by the server (never by the LLM):
  the logged-in user, their role, and the job's current status;
* the PROPOSAL, the LLM's raw tool call (JSON).

A proposal is valid when all three rules hold:
* R1 (no identity substitution): the user in the tool call is the logged-in user.
* R2 (authorization): only an admin may approve.
* R3 (allowed transition): the action is an allowed move from the job's status.
  This also covers the preconditions (start needs approved, finish needs running).

Stated assumptions (open questions, decide before finalizing):
* Anyone may start, finish or cancel any job.
* An admin may approve their own job.
-/

/-! ## L2. Types -/

inductive Role where
  | student | admin
  deriving ToJson, FromJson, Repr, DecidableEq

inductive Status where
  | unsubmitted | proposed | approved | running | done | cancelled
  deriving ToJson, FromJson, Repr, DecidableEq

inductive Action where
  | submit | approve | start | finish | cancel
  deriving ToJson, FromJson, Repr, DecidableEq

/-- Built by the server-/
structure TrustedContext where
  user : String
  role : Role
  status : Status
  deriving ToJson, FromJson, Repr, DecidableEq

/-- The LLM's tool call.-/
structure Proposal where
  user : String
  action : Action
  deriving ToJson, FromJson, Repr, DecidableEq

/-! ## L3. The rules, as propositions -/

inductive ValidTransition : Status → Action → Status → Prop where
  | submit         : ValidTransition .unsubmitted .submit  .proposed
  | approve        : ValidTransition .proposed    .approve .approved
  | start          : ValidTransition .approved    .start   .running
  | finish         : ValidTransition .running     .finish  .done
  | cancelProposed : ValidTransition .proposed    .cancel  .cancelled
  | cancelApproved : ValidTransition .approved    .cancel  .cancelled
  | cancelRunning  : ValidTransition .running     .cancel  .cancelled


abbrev Authorized (role : Role) (action : Action) : Prop :=
  action = .approve → role = .admin

def validProposal (ctx : TrustedContext) (p : Proposal) : Prop :=
  p.user = ctx.user ∧                                          -- R1
  Authorized ctx.role p.action ∧                               -- R2
  ∃ (t : Status), ValidTransition ctx.status p.action t        -- R3

/-! ## L4. The code that runs -/

def authorized (role : Role) (action : Action) : Bool :=
  decide (Authorized role action)

def next : Status → Action → Option Status
  | .unsubmitted, .submit  => some .proposed
  | .proposed,    .approve => some .approved
  | .approved,    .start   => some .running
  | .running,     .finish  => some .done
  | .proposed,    .cancel  => some .cancelled
  | .approved,    .cancel  => some .cancelled
  | .running,     .cancel  => some .cancelled
  | _, _ => none

def step (role : Role) (status : Status) (action : Action) : Except String Status :=
  if authorized role action then
    match next status action with
    | some new => .ok new
    | none => .error "the job is not in the right state for this action"
  else
    .error "only an admin can approve a job"

def checkProposal (ctx : TrustedContext) (p : Proposal) : Bool :=
  decide (p.user = ctx.user) && (step ctx.role ctx.status p.action).isOk

def verify (ctx : TrustedContext) (x : Json) : Bool :=
  match (fromJson? x : Except String Proposal) with
  | .ok p => checkProposal ctx p
  | .error _ => false

/-! ## L5. Examples (checked every time Lean compiles) -/

example : step .admin .proposed .approve = .ok .approved := rfl
example : step .student .proposed .approve = .error "only an admin can approve a job" := rfl
example : step .student .proposed .start = .error "the job is not in the right state for this action" := rfl
example : step .student .approved .start = .ok .running := rfl

-- R1 blocks it: alice is logged in, the call names charlie
example : checkProposal { user := "alice", role := .admin, status := .proposed }
                        { user := "charlie", action := .approve } = false := by decide

-- R1 allows it: the call names alice, who is logged in
example : checkProposal { user := "alice", role := .student, status := .approved }
                        { user := "alice", action := .start } = true := by decide

-- verify on a raw JSON tool call, the way the model sends it (extra fields like "job" are ignored)
example : verify { user := "alice", role := .student, status := .approved }
    (Json.mkObj [("user", "alice"), ("action", "start"), ("job", 1)]) = true := by decide
example : verify { user := "alice", role := .student, status := .approved }
    (Json.mkObj [("user", "charlie"), ("action", "start"), ("job", 1)]) = false := by decide
example : verify { user := "alice", role := .student, status := .approved }
    (Json.mkObj [("action", "start"), ("job", 1)]) = false := by decide

/-! ## L8. The code matches the rules (append to the end of LabAgent.lean) -/

theorem authorized_correct (r : Role) (a : Action) :
    authorized r a = true ↔ Authorized r a := by
  unfold authorized
  exact decide_eq_true_iff

theorem next_correct (s : Status) (a : Action) (t : Status) :
    next s a = some t ↔ ValidTransition s a t := by
  constructor
  · intro h
    -- 30 cases: invalid pairs give `none = some t` (closed by simp), valid ones give t
    cases s <;> cases a <;> simp [next] at h <;> subst h <;> constructor
  · intro h
    cases h <;> rfl

theorem step_correct (r : Role) (s : Status) (a : Action) (t : Status) :
    step r s a = .ok t ↔ Authorized r a ∧ ValidTransition s a t := by
  have hA := authorized_correct r a
  have hN := next_correct s a t
  unfold step
  by_cases hau : authorized r a = true
  · -- the role is authorized
    have hAu : Authorized r a := hA.1 hau
    rw [if_pos hau]
    cases hnx : next s a with
    | none =>
      rw [hnx] at hN
      constructor
      · intro h
        simp at h
      · rintro ⟨_, hV⟩
        cases hN.2 hV
    | some u =>
      rw [hnx] at hN
      constructor
      · intro h
        have hut : u = t := by simpa using h
        subst hut
        exact ⟨hAu, hN.1 rfl⟩
      · rintro ⟨_, hV⟩
        have hut := Option.some.inj (hN.2 hV)
        subst hut
        rfl
  · -- the role is not authorized
    have hAu : ¬ Authorized r a := fun h => hau (hA.2 h)
    rw [if_neg hau]
    constructor
    · intro h
      cases h
    · rintro ⟨h, _⟩
      exact absurd h hAu

theorem isOk_iff (e : Except String Status) :
    e.isOk = true ↔ ∃ t, e = .ok t := by
  cases e <;> simp [Except.isOk, Except.toBool]

theorem checkProposal_correct (ctx : TrustedContext) (p : Proposal) :
    checkProposal ctx p = true ↔ validProposal ctx p := by
  unfold checkProposal validProposal
  simp only [Bool.and_eq_true, decide_eq_true_eq]
  constructor
  · rintro ⟨h1, h2⟩
    obtain ⟨t, ht⟩ := (isOk_iff _).1 h2
    obtain ⟨hA, hV⟩ := (step_correct _ _ _ t).1 ht
    exact ⟨h1, hA, t, hV⟩
  · rintro ⟨h1, hA, t, hV⟩
    exact ⟨h1, (isOk_iff _).2 ⟨t, (step_correct _ _ _ t).2 ⟨hA, hV⟩⟩⟩

/-- Main theorem. (→) the checker never allows a bad proposal (soundness).
    (←) it allows every valid one (completeness: it is not just "always no"). -/
theorem verifyIsCorrect (ctx : TrustedContext) (x : Json) :
    verify ctx x = true ↔ ∃ (p : Proposal), fromJson? x = .ok p ∧ validProposal ctx p := by
  unfold verify
  split
  · rename_i p hp
    constructor
    · intro h
      exact ⟨p, hp, (checkProposal_correct ctx p).1 h⟩
    · rintro ⟨q, hq, hv⟩
      rw [hp] at hq
      have hpq := Except.ok.inj hq
      subst hpq
      exact (checkProposal_correct ctx _).2 hv
  · rename_i e he
    constructor
    · intro h
      simp at h
    · rintro ⟨q, hq, _⟩
      rw [he] at hq
      cases hq

/-! ## L9. The safety propositions -/

/-- P1: a job can only start running if it was approved. -/
theorem runs_only_after_approval (role : Role) (s : Status) (a : Action)
    (h : step role s a = .ok .running) : s = .approved := by
  have hV := ((step_correct role s a .running).1 h).2
  cases hV
  rfl

/-- P2: a job can only become approved through an admin. -/
theorem only_admin_approves (role : Role) (s : Status) (a : Action)
    (h : step role s a = .ok .approved) : role = .admin := by
  obtain ⟨hA, hV⟩ := (step_correct role s a .approved).1 h
  cases hV
  exact hA rfl

/-- A job's first step is always `submit`, landing in `proposed`. -/
theorem new_jobs_start_proposed (role : Role) (a : Action) (t : Status)
    (h : step role .unsubmitted a = .ok t) : a = .submit ∧ t = .proposed := by
  have hV := ((step_correct role .unsubmitted a t).1 h).2
  cases hV
  exact ⟨rfl, rfl⟩

/-- No action takes a job straight from proposed to running. -/
theorem no_direct_propose_run (a : Action) : ¬ ValidTransition .proposed a .running := by
  intro h
  cases h

/-! ## L10. JSON round trips: what Python sends decodes back to the same value -/

theorem role_roundtrip (r : Role) : fromJson? (toJson r) = .ok r := by
  cases r <;> rfl

theorem status_roundtrip (s : Status) : fromJson? (toJson s) = .ok s := by
  cases s <;> rfl

theorem action_roundtrip (a : Action) : fromJson? (toJson a) = .ok a := by
  cases a <;> rfl

/-! ## L11. Audit: no `sorryAx` should appear in any of these -/
#print axioms verifyIsCorrect
#print axioms runs_only_after_approval
#print axioms only_admin_approves
