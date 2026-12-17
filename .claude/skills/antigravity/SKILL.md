---
name: antigravity
description: Work with Google Antigravity (agy, Gemini) as a second engineer. Use it to get an independent code review of the current changes before a commit, a second opinion on a design, or to hand off a well-specified task to run in a separate copy of the repo. Use when the user asks for an Antigravity or Gemini review, a second model's opinion, or to offload work to Antigravity, and before committing a large or risky change.
---

# Working with Antigravity

Antigravity's CLI (`agy`, Gemini models) is a different model family, so its blind spots differ from yours. You lead:
you brief it, judge what it says, and verify before anything changes. It never works in the user's folder. The bridge
script makes a throwaway local clone (no remote) for every run, so git-ignored private files (`job_data/`, `persona*.md`,
`memory.md`, `notes/`, `logs/`) aren't there. It never passes `--dangerously-skip-permissions`.

Script: `python .claude/skills/antigravity/agy_bridge.py` (run from the repo root). Results land in `.claude/agy/`.

## 1. Review (the default use)

Use this after a change you're about to commit, especially a large one or one that touches safety rules.

1. **Write a brief.** Antigravity has none of this conversation, so the brief carries everything. Save it as
   `.claude/agy/brief.md`:
   - what the project is, in a few lines;
   - what changed and why;
   - the rules the change must never break, as concrete statements it can try to break;
   - which files matter most;
   - how to run the tests. In this repo that is `python -m unittest discover -s tests` from `src/loop`. Don't use
     `-I`: Playwright is in user site-packages. Say "skip the browser tests" if time matters.
   - what it must not do: open real sites, call paid APIs or the Claude CLI, start servers.

   Put no personal data in the brief: no names, emails, or anything from `job_data/`.
2. **Run it:**
   `python .claude/skills/antigravity/agy_bridge.py review --brief .claude/agy/brief.md`

   `--since REF` reviews everything since a commit. `--no-tests` keeps it to reading. A review takes 2–15 minutes;
   run it in the background and keep working.
3. **Judge each finding before acting on it:**
   - Read the code it points to.
   - For a *suspected* finding, reproduce it (a quick probe or a test) before believing it.
   - Fix what's real, with a test.
   - Write down what's wrong and why: a misread, a rule that's intentional, or something already handled.
4. **One more round at most.** If you changed something substantial, or you rejected an important finding, run one
   more review with a brief that says what changed and why you disagreed. After that, stop: anything you still
   disagree on goes to the user, stated plainly, with both positions.
5. **Report to the user:** what Antigravity found, what you fixed (with test results), what you rejected and why, and
   any open disagreement.

## 2. Hand off a task

Use this for well-specified, self-contained work while you do something else: a refactor, tests for a module, a
mechanical change across files. Don't hand off anything that needs this conversation's context or the user's
decisions.

1. Write a brief: the goal, the files, the constraints, the tests to run, and when it's done.
2. `python .claude/skills/antigravity/agy_bridge.py task --brief .claude/agy/brief.md --name short-name`

   This runs on its own branch `agy/short-name`, in a copy made from your current folder (uncommitted work
   included), and saves the result as `.claude/agy/task-short-name.patch`.
3. **Review the patch as strictly as any code you didn't write:**
   - read the whole diff;
   - check it does the task and nothing else;
   - make sure no secrets or personal data appear.
4. If it's good, `... bring --name short-name` applies it to the user's folder, uncommitted. Then run the tests
   yourself. If it's not good, fix it or drop it.
5. Run `... clean --name short-name` when you're done; `clean` with no name removes every leftover copy.

## Limits

- **Quota:** the free plan has a weekly quota that scales with the work done, so don't spend it on trivial changes.
  `agy usage` shows what's left.
- **Never** add `--dangerously-skip-permissions`, never run it in the user's folder, and never commit or push
  anything it made without the user's say-so.
- **Its claims are evidence, not truth:** "confirmed" means it says it ran it. Re-check anything you'll act on.
- **If agy reports "auto-denied":** a command it needed isn't on the bridge's `ALLOW` list. Add a narrow rule there
  only if it's read-only or the project's tests.
