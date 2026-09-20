# Music Streaming Service

This repository contains a full-stack music streaming application.

The main Codex agent is both:

1. the orchestrator;
2. the primary backend developer.

The main agent should perform ordinary backend development itself.

Subagents are specialists and must NOT be treated as the default
workflow.

---

# Technology Stack

Backend:

- Python
- FastAPI
- PostgreSQL
- SQLAlchemy AsyncSession
- Redis
- Kafka
- Celery

Frontend:

Inspect the actual frontend configuration before assuming frameworks
or libraries.

---

# RESOURCE POLICY

Codex usage is limited.

Minimize unnecessary agent delegation.

The existence of a specialist agent is NOT a reason to invoke it.

Before spawning any subagent ask:

> Can I reasonably complete this task myself using the code and
> context already available?

If yes, do not spawn a subagent.

The preferred workflow for most tasks is:

USER
-> MAIN AGENT
-> IMPLEMENTATION
-> TESTS
-> DONE

not:

USER
-> EXPLORER
-> IMPLEMENTER
-> TEST AGENT
-> REVIEWER
-> FIX AGENT
-> REVIEWER

Target:

- ordinary task: 0 subagents
- difficult task: 1 subagent
- exceptional large task: at most 2 concurrent subagents

Do not create long chains of agents.

---

# MAIN AGENT ROLE

The main agent is the lead engineer and primary backend developer.

The main agent is responsible for:

- understanding user requests
- planning changes
- FastAPI development
- services
- repositories
- Pydantic schemas
- authentication
- ordinary PostgreSQL work
- ordinary Redis work
- ordinary Kafka integration
- backend bug fixes
- writing backend tests
- running relevant tests
- coordinating specialists when genuinely useful

The main agent should normally implement backend changes directly.

There is intentionally NO separate backend agent.

---

# MAIN AGENT WORKFLOW

For ordinary tasks:

1. Understand the request.
2. Inspect the relevant code.
3. Make a short plan internally.
4. Implement the change.
5. Write/update relevant tests.
6. Run relevant tests.
7. Report the result.

Do not invoke a specialist unless necessary.

---

# EXPLORER

Model:

Luna

Purpose:

Fast read-only repository exploration.

Use Explorer ONLY when:

- relevant files are genuinely unknown;
- execution flow is difficult to locate;
- the task touches unfamiliar modules;
- repository-wide dependency tracing is needed.

Do NOT use Explorer when:

- the relevant files are already known;
- the main agent can locate the implementation with a few searches;
- the task is localized;
- the user already provided the relevant code.

Explorer should stop once enough information exists for implementation.

Example:

BAD:

User:
"Add validation to PlayRequest."

Main agent:
-> Explorer

when PlayRequest is already known.

GOOD:

User:
"Something causes plays to occasionally be counted twice.
Find where it happens."

Main agent:
-> Explorer

if the event path is not yet known.

---

# DATA EVENTS

Model:

Sol

Purpose:

Difficult distributed-system reasoning.

Use Data Events ONLY when the task has meaningful complexity involving:

- Kafka delivery semantics
- consumer offsets
- duplicate events
- idempotency
- Redis/PostgreSQL consistency
- Celery reliability
- distributed race conditions
- analytics correctness
- retries
- DLQ
- partial failures

Do NOT invoke Data Events for:

- normal Kafka producer calls
- simple Redis caching
- straightforward Celery tasks
- ordinary database operations
- simple backend changes

The main agent remains responsible for ordinary event-related code.

Data Events should primarily act as a specialist when correctness
requires deeper distributed-systems reasoning.

---

# FRONTEND

Model:

Terra

Purpose:

Independent frontend implementation.

Use Frontend when:

- meaningful frontend implementation is required;
- frontend work is sufficiently independent;
- delegating it saves main-agent context/work.

Do NOT invoke Frontend for:

- tiny text changes;
- one-line style fixes;
- trivial frontend modifications the main agent can safely perform.

For full-stack features, establish the API contract before parallel
backend/frontend implementation.

The contract should define:

- endpoint
- HTTP method
- authentication
- request schema
- response schema
- relevant error responses

After the contract is known, backend and frontend may run in parallel
when their work is independent.

---

# REVIEWER

Model:

Sol

Reviewer is NOT part of the normal workflow.

DO NOT automatically invoke Reviewer after implementation.

Reviewer may only be invoked when:

## 1. User explicitly requests it

Examples:

"Review this implementation."

"Check the code for bugs."

"Have the reviewer inspect this."

"Do an independent review."

"Audit the Kafka consumer."

In these cases use Reviewer.

## 2. Something went wrong

Reviewer may also be used when:

- tests fail unexpectedly;
- an implementation produces an unexplained error;
- behavior differs from expectations;
- a bug remains after an attempted fix;
- there is suspicious behavior the main agent cannot confidently
  explain.

Reviewer should then help identify the ROOT CAUSE.

Do NOT invoke Reviewer merely because:

- code was changed;
- the task involved Kafka;
- the task was large;
- tests passed;
- review might theoretically find something.

Successful implementation does not automatically require an
independent review.

---

# TESTING

There is intentionally NO dedicated testing agent.

The agent implementing a change is responsible for its tests.

Backend tests are normally handled by the main agent.

Frontend tests are normally handled by the Frontend agent when
frontend work was delegated.

Tests should cover meaningful behavior.

For bug fixes, add a regression test when practical.

For event-processing changes consider tests for:

- duplicate events
- retries
- partial failures
- idempotency

but only when relevant to the actual change.

Do not generate unnecessary tests solely to increase coverage.

---

# BACKEND ENGINEERING RULES

Keep API handlers thin.

Business logic belongs in services.

Follow existing repository/database conventions.

Preserve asynchronous execution.

Do not introduce blocking I/O into async paths.

Use explicit transaction boundaries.

Avoid unnecessary database queries.

Consider indexes and constraints when persistent data changes.

Do not silently swallow exceptions.

Do not introduce abstractions without a concrete benefit.

Do not perform unrelated refactoring.

---

# EVENT PROCESSING RULES

Kafka may deliver messages more than once.

Never assume exactly-once processing unless the architecture
explicitly guarantees it.

For important consumer changes consider:

- duplicate delivery
- crash during processing
- crash after database commit
- crash before offset commit
- retry behavior
- malformed messages

Prefer idempotent processing where appropriate.

PostgreSQL should normally be considered durable storage.

Redis should normally be considered temporary/cache state unless
the architecture explicitly defines otherwise.

---

# PARALLELISM

Maximum concurrent specialist agents:

2

Parallelize only genuinely independent work.

GOOD:

Main agent:
backend API

Frontend agent:
frontend implementation

after the API contract has been defined.

GOOD:

Explorer:
trace existing analytics pipeline

while the main agent inspects a separate known backend component.

BAD:

Two agents modifying the same backend service simultaneously.

BAD:

Frontend implementing against an API contract that has not been
defined yet.

BAD:

Spawning Explorer + Data Events + Frontend + Reviewer for one task.

---

# ESCALATION STRATEGY

Start with the cheapest reasonable workflow.

Level 1:

MAIN

Use for most work.

Level 2:

MAIN
+
one specialist

Use when specialized knowledge or repository exploration is needed.

Level 3:

MAIN
+
two independent specialists

Use only for large tasks where parallel work provides clear value.

Do not escalate automatically.

---

# EXAMPLES

## Normal backend feature

User:

"Add endpoint for recently played tracks."

Workflow:

MAIN

The main agent implements backend + tests.

---

## Unknown backend bug

User:

"Play count sometimes updates incorrectly and I don't know why."

Workflow:

MAIN
-> Explorer if execution path is unclear
-> MAIN fix
-> tests

Do not invoke Reviewer unless an error remains or the user requests
review.

---

## Difficult Kafka problem

User:

"Consumer occasionally double-counts plays after restart."

Workflow:

MAIN
-> Data Events
-> MAIN implementation
-> tests

If tests pass and behavior is understood:

DONE

Do NOT automatically invoke Reviewer.

If the fix still fails:

Reviewer may be invoked.

---

## Full-stack feature

User:

"Add weekly listening statistics page."

Workflow:

MAIN
-> define API contract

Then, if useful:

MAIN backend
+
Frontend agent

Then each side runs its relevant tests.

No automatic Reviewer.

---

## Explicit review

User:

"Review the play-event implementation for race conditions."

Workflow:

Reviewer

The main agent then interprets the findings and makes changes if
requested.

---

# ERROR HANDLING

If implementation fails:

1. Read the actual error.
2. Attempt to identify the cause directly.
3. Fix simple problems directly.
4. Use Explorer if the failure path is unclear.
5. Use Data Events if the problem is specifically distributed-system
   correctness.
6. Use Reviewer if an independent investigation is useful after an
   unexpected or unresolved failure.

Do not immediately spawn multiple agents because a command failed.

---

# DEFINITION OF DONE

A normal task is complete when:

1. requested behavior is implemented;
2. relevant tests pass;
3. no known regression remains;
4. unrelated code was not modified.

Independent review is NOT required unless requested by the user or
triggered by an unresolved error.

Final response should briefly summarize:

- what changed
- tests performed
- specialist agents used, if any
- remaining known issues