# 7-Agent Software Engineering Team (Claude Code)

Configured in `.claude/agents/` so Claude Code auto-discovers every role:

| Agent | Role | Model | Edit Scope |
|---|---|---|---|
| `pm` | Scoped tickets & acceptance criteria | `sonnet` | `.claude/tickets/*.md` |
| `architect` | APIs, contracts, file ownership & verification plan | `opus` | `.claude/designs/*.md` |
| `backend` | Python / MCP servers / speech / Win32 | `sonnet` | Assigned backend files only |
| `frontend` | HTML / CSS / JS / Three.js / extension UI + live tester | `sonnet` | Assigned frontend files only |
| `qa` | Writes & runs `unittest` / Playwright tests, reports bugs | `sonnet` | `src/loop/tests/**` only |
| `reviewer` | Read-only diff audit with severity & APPROVE / REQUEST CHANGES | `opus` | Read-only |
| `release` | Final checks, scoped commit (no `Co-Authored-By`), push on request | `sonnet` | Git stage/commit/push only |

## Workflow

```text
pm  ->  architect  ->  backend + frontend (parallel)  ->  qa  ->  reviewer  ->  release
  (.claude/tickets/)    (.claude/designs/)                ▲          │
                                                          └── fixes ─┘
```

## Example prompt to run the full pipeline in Claude Code

> Run the agent team on: **<describe your feature or bug>**.
> 1. Have `pm` write `.claude/tickets/<slug>.md` with acceptance criteria.
> 2. Have `architect` write `.claude/designs/<slug>.md` with contracts, disjoint file ownership, and verification commands.
> 3. Run `backend` and `frontend` in parallel on their assigned files.
> 4. Have `qa` add/run tests and report any failures (loop fixes back to `backend`/`frontend`).
> 5. Have `reviewer` audit `git diff` and give an `APPROVE` / `REQUEST CHANGES` verdict.
> 6. Stop before calling `release` — I'll approve committing/pushing.

## Using individual agents

- *"Use `pm` to scope adding <feature>."*
- *"Use `architect` to design `.claude/tickets/<slug>.md`."*
- *"Use `reviewer` to audit my current `git diff`."*
- *"Use `release` to commit just the files for `<slug>` (no push yet)."*
