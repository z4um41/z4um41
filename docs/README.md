# Documents

Two documents are approved and current. Read them first. The rest explain
one mechanism each, or record a state the system has since left.

## Current

| Document | What it covers |
|---|---|
| [`ARCHITECTURE.md`](ARCHITECTURE.md) | The approved shape of ZAUM. Every change is checked against it. |
| [`BUILD_PLAN.md`](BUILD_PLAN.md) | The approved plan: stages, acceptance checks, and the owner's later decisions in section 8. |
| [`CONTEXT_WINDOW.md`](CONTEXT_WINDOW.md) | How a context is counted and fitted to a model's window. |

## Current mechanics, older vocabulary

These describe mechanisms that still run. They call the store behind them
the "being API", which the single Zaum API replaces.

| Document | What it covers |
|---|---|
| [`DIALOGUE_RECOVERY.md`](DIALOGUE_RECOVERY.md) | How dialogue work stopped by an authorization failure is recovered durably. |
| [`SAVED_TOOL_RESULTS.md`](SAVED_TOOL_RESULTS.md) | How large tool results are saved and read back. |
| [`INSIDE_TOOL_EXTENSIONS.md`](INSIDE_TOOL_EXTENSIONS.md) | How a tool is added to the inside's set. |
| [`REQUEST_FUNDING.md`](REQUEST_FUNDING.md) | Funding by envelope. Its `ask_outside` sections describe a tool the plan retires. |

## Historical

Kept as a record of how the design was reached. Where one disagrees with
`ARCHITECTURE.md`, the architecture holds. All but `BEINGS.md` live in
[`archive/`](archive/); `BEINGS.md` stays here because code comments across
the repository cite its path.

| Document | What it records |
|---|---|
| [`BEINGS.md`](BEINGS.md) | A sketch of nine beings, two of which exist. Code comments cite sections of an earlier version, a store and an API per being, whose text is not in this repository. |
| [`GITHUB_PARTICIPATION.md`](archive/GITHUB_PARTICIPATION.md) | GitHub tools for every being. The architecture gives them to one system only. |
| [`OWNER_CONTROL.md`](archive/OWNER_CONTROL.md), [`PRIME_BIRTH.md`](archive/PRIME_BIRTH.md) | How the first being was made by hand and controlled before births went through the API. |
| [`REFERENCE_MEMORY.md`](archive/REFERENCE_MEMORY.md), [`REFERENCE_READINESS.md`](archive/REFERENCE_READINESS.md) | An earlier offline reference build. |
| [`SKYWATCH_CUTOVER.md`](archive/SKYWATCH_CUTOVER.md), [`SKYWATCH_REFERENCE_RUNNER.md`](archive/SKYWATCH_REFERENCE_RUNNER.md) | One being's move between runtimes. |

## Elsewhere

- `openspec/changes/` holds one proposal per behavior change. To learn the
  concepts, start with `zaum-api`, `matrix-pair-dialogue`,
  `being-management`, `child-process-startup`, `outside-identity`,
  `memory-read-modes`, `one-send-tool` and `envelope-only-funding`.
- `deploy/*/README.md` and `deploy/*.md` are release runbooks for one host.
  Each is history once applied.
