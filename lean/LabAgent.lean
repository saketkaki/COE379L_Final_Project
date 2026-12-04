import Lean
open Lean


/-
LabAgent: a verified checker for tool calls proposed by an LLM.
This follows the verified checker pattern from the course.


The checker gets two things:
  - the trusted context: who is logged in, their role, and the job's status.
    The server builds this, not the LLM.
  - the proposal: the tool call the LLM made (untrusted JSON).


Rules:
  R1: no identity substitution (the call is for the logged in user)
  R2: only an admin can approve a job
  R3: the action has to be an allowed move from the job's current status


Assumptions: anyone can start, finish or cancel a job,
and an admin can approve their own job.
-/




-- ============================================================
-- Lean Types
-- ============================================================


inductive Role where
  | student
  | admin
  deriving ToJson, FromJson, Repr, DecidableEq, Inhabited


-- unsubmitted is a job that doesn't exist yet, so submit goes through the checker too
inductive Status where
  | unsubmitted
  | proposed
  | approved
  | running
  | done
  | cancelled
  deriving ToJson, FromJson, Repr, DecidableEq, Inhabited


inductive Action where
  | submit
  | approve
  | start
  | finish
  | cancel
  deriving ToJson, FromJson, Repr, DecidableEq, Inhabited


-- built by the server, never by the LLM
structure TrustedContext where
  user : String
  role : Role
  status : Status
  deriving ToJson, FromJson, Repr, DecidableEq, Inhabited


-- the LLM's tool call (extra fields like "job" are ignored when reading it)
structure Proposal where
  user : String
  action : Action
  deriving ToJson, FromJson, Repr, DecidableEq, Inhabited




-- ============================================================
-- Specification
-- ============================================================


-- the moves a job is allowed to make (abbrev so Lean can decide it)
abbrev AllowedMove (s : Status) (a : Action) : Prop :=
  (s = .unsubmitted ∧ a = .submit) ∨
  (s = .proposed ∧ a = .approve) ∨
  (s = .approved ∧ a = .start) ∨
  (s = .running ∧ a = .finish) ∨
  (a = .cancel ∧ (s = .proposed ∨ s = .approved ∨ s = .running))


def validProposal (ctx : TrustedContext) (p : Proposal) : Prop :=


  -- R1: No identity substitution
  p.user = ctx.user ∧


  -- R2: Only an admin can approve
  (p.action = .approve → ctx.role = .admin) ∧


  -- R3: The action is an allowed move from the job's status
  AllowedMove ctx.status p.action




-- ============================================================
-- The Lean Checker
-- ============================================================


def checkProposal (ctx : TrustedContext) (p : Proposal) : Bool :=


  -- Rule 1: No identity substitution
  decide (p.user = ctx.user) &&


  -- Rule 2: Only an admin can approve
  decide (p.action = .approve → ctx.role = .admin) &&


  -- Rule 3: The action is an allowed move from the job's status
  decide (AllowedMove ctx.status p.action)


def verify (ctx : TrustedContext) (x : Json) : Bool :=
  match (fromJson? x : Except String Proposal) with
  | .ok p    => checkProposal ctx p
  | .error _ => false




-- ============================================================
-- State transitions
-- ============================================================


-- the new status after an allowed move, or none if the move isn't allowed
def transition? : Status → Action → Option Status
  | .unsubmitted, .submit  => some .proposed
  | .proposed,    .approve => some .approved
  | .approved,    .start   => some .running
  | .running,     .finish  => some .done
  | .proposed,    .cancel  => some .cancelled
  | .approved,    .cancel  => some .cancelled
  | .running,     .cancel  => some .cancelled
  | _,            _        => none




-- ============================================================
-- Examples
-- ============================================================


def sampleContext : TrustedContext :=
  { user := "alice", role := .student, status := .approved }


-- alice starts an approved job: allowed
def goodProposal : Proposal := { user := "alice", action := .start }


-- alice (a student) tries to approve: blocked by R2
def studentApprove : Proposal := { user := "alice", action := .approve }


-- the call names charlie while alice is logged in: blocked by R1
def wrongUser : Proposal := { user := "joe", action := .start }


-- alice finishes a job that isn't running: blocked by R3
def tooEarly : Proposal := { user := "alice", action := .finish }


#eval verify sampleContext (toJson goodProposal)     -- true
#eval verify sampleContext (toJson studentApprove)   -- false
#eval verify sampleContext (toJson wrongUser)        -- false
#eval verify sampleContext (toJson tooEarly)         -- false


example : checkProposal sampleContext goodProposal = true := by decide
example : checkProposal sampleContext studentApprove = false := by decide
example : checkProposal sampleContext wrongUser = false := by decide
example : checkProposal sampleContext tooEarly = false := by decide




-- ============================================================
-- Verification
-- ============================================================


-- checkProposal is true exactly when the proposal is valid.
-- The two functions have the same shape, so simp finishes it.
theorem checkProposal_correct (ctx : TrustedContext) (p : Proposal) :
    checkProposal ctx p = true ↔ validProposal ctx p := by
  unfold checkProposal validProposal
  simp only [Bool.and_eq_true, decide_eq_true_eq]
  constructor
  · -- checker says yes, so all three rules hold
    rintro ⟨⟨h1, h2⟩, h3⟩
    exact ⟨h1, h2, h3⟩
  · -- all three rules hold, so the checker says yes
    rintro ⟨h1, h2, h3⟩
    exact ⟨⟨h1, h2⟩, h3⟩


-- verify is true exactly when the JSON reads as a valid proposal.
-- (->) the checker never allows a bad proposal.
-- (<-) the checker allows every good one, so it isn't just "always false".
theorem verifyIsCorrect (ctx : TrustedContext) (x : Json) :
    verify ctx x = true ↔ ∃ (p : Proposal), fromJson? x = .ok p ∧ validProposal ctx p := by
  unfold verify
  split
  · -- the JSON read as a proposal p
    rename_i p hp
    constructor
    · intro h
      exact ⟨p, hp, (checkProposal_correct ctx p).1 h⟩
    · rintro ⟨q, hq, hv⟩
      rw [hp] at hq
      have hpq := Except.ok.inj hq
      subst hpq
      exact (checkProposal_correct ctx _).2 hv
  · -- the JSON could not be read, so verify is false
    rename_i e he
    constructor
    · intro h
      simp at h
    · rintro ⟨q, hq, _⟩
      rw [he] at hq
      cases hq


-- transition? gives a new status exactly for the moves in the specification
theorem transition_matches_spec (s : Status) (a : Action) :
    transition? s a ≠ none ↔ AllowedMove s a := by
  cases s <;> cases a <;> simp [transition?, AllowedMove]




-- ============================================================
-- Safety properties
-- ============================================================


-- helper: the only move that ends in approved is approve
theorem approved_means_approve (s : Status) (a : Action)
    (h : transition? s a = some .approved) : a = .approve := by
  -- check every (status, action) pair
  cases s <;> cases a <;> first | rfl | simp [transition?] at h


-- P1: a job can only start running if it was approved
theorem runs_only_after_approval (s : Status) (a : Action)
    (h : transition? s a = some .running) : s = .approved := by
  cases s <;> cases a <;> first | rfl | simp [transition?] at h


-- P2: if the checker lets a job become approved, the request came from an admin
theorem only_admin_approves (ctx : TrustedContext) (p : Proposal)
    (hcheck : checkProposal ctx p = true)
    (h : transition? ctx.status p.action = some .approved) :
    ctx.role = .admin := by
  have hvalid := (checkProposal_correct ctx p).1 hcheck
  unfold validProposal at hvalid
  obtain ⟨_, hR2, _⟩ := hvalid
  exact hR2 (approved_means_approve ctx.status p.action h)


-- a new job's first move always ends in proposed
theorem new_jobs_start_proposed (a : Action) (t : Status)
    (h : transition? .unsubmitted a = some t) : t = .proposed := by
  cases a <;> simp [transition?] at h <;> first | exact h.symm | exact h


-- no action takes a job straight from proposed to running
theorem no_direct_propose_run (a : Action) :
    transition? .proposed a ≠ some .running := by
  cases a <;> simp [transition?]




-- check that none of the main proofs use sorry
#print axioms verifyIsCorrect
#print axioms runs_only_after_approval
#print axioms only_admin_approves
