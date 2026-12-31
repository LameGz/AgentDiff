# AgentDiff

**Find where coding agents disagree about the same project.**

<p align="center">
  <img src="docs/assets/agentdiff.svg" width="100%" alt="AgentDiff. Two agents disagree about retrying a write after a missing receipt.">
</p>

<p align="center">
  <b>One developer running multiple coding agents—or a small team sharing one Git repo.</b><br>
  Zero-setup working-tree impact checks, auto-invalidating local verifications, dirty-worktree AI handoffs, and offline cognitive-diff audits.<br>
  Pure Python 3.10+ standard library. Zero runtime dependencies. Local CLI + stdio MCP. No background server.
</p>

<p align="center">
  <a href="README.md">中文</a> · <a href="#daily-zero-setup-loop">Daily loop</a> · <a href="#compare-independent-audits">Compare independent audits</a> · <a href="#try-it-offline">Try it offline</a> · <a href="#start-with-one-developer">Start with one developer</a> · <a href="docs/migration.md">Migration</a> · <a href="LICENSE">MIT</a>
</p>

## Daily zero-setup loop

No `plan.json` or daemon needed. Run inside any Git repository:

```sh
# 1. Instant post-edit check: reverse imports, untested affected tests, assertion-drop warnings, sibling worktree collisions
agentdiff check

# 2. Record a real verification (optionally bound to a SPEC.md line) that auto-invalidates when covered files change
agentdiff verify --spec SPEC.md:18 -- pytest tests/test_audit_match.py

# 3. Hand off across windows/models even on a dirty working tree (separates tool-observed facts from soft notes)
agentdiff continue save --done "Fixed cross-file conflict masking" --next "Add 3-report regression tests"
agentdiff continue show
```

Local stdio MCP (`agentdiff mcp`) exposes `agentdiff_check` (read-only), `agentdiff_continue`, `agentdiff_team`, and `agentdiff_handoff` without ever executing shell commands.

## The merge was clean. Why are there two photos?

Five developers in one office check out the same commit. One agent handles album writes. It plans to pause if the phone loses the receipt. Another handles recovery. It remembers a project where retrying was safe. The two agents edit different files. Both changes merge cleanly. On restart, the app may save the same photo twice.

## Compare independent audits

Have each agent review the same Git revision independently. Write the findings in separate Markdown files, ideally one per line with a source location. You can compare them before anyone has named a shared assumption or created a plan.

```sh
agentdiff team compare ../album.md ../recovery.md --format html --output ../audit.html
```

| One agent writes | Another writes | What to review |
| --- | --- | --- |
| Pause if the receipt is missing. | Retry on a lost response. | Conflicting behavior under the same condition |
| Timeout is 3 seconds. | Timeout is 3000 ms. | They agree on the duration |
| `MAX_JOBS=4` | `MAX_JOBS=7` | Two values for one setting. Check the cited Python assignment |

An agent that only reviewed the interface has no recorded position on these questions. The report keeps each quote and its source. Agreement alone does not establish correctness.

The default comparison runs offline. Its rules cover a subset of Chinese and English statements, and overlapping citations surface shared code locations for review. An existing agent can propose semantic groupings with exact quotes via `--interpretation` (verified against the snapshot and source text). [Input format, evidence checks and optional model access](docs/audit-comparison.md)

With a shared [five-person plan](docs/examples/team-five.json), put reports in `TEAM/audits/` and run `agentdiff team brief`. The summary links findings to owners and dependent tasks. Only the team can decide what to adopt.

## Try it offline

Start with Git and Python 3.10+ (zero third-party runtime dependencies).

```sh
git clone https://github.com/LameGz/AgentDiff.git
cd AgentDiff
python -m pip install -e .
python examples/audit_demo.py --html audit.html
python examples/team_demo.py --html team.html
```

Open `audit.html` to compare [three sample reports](examples/audit_demo.py). Open `team.html` to follow the five stages in Chinese. A teammate without AgentDiff confirms the decision in Markdown. A second person checks the submitted evidence, releasing the recovery task. Then an ordinary commit changes the album API. Three tasks need review, while the other two can proceed. The [demo](examples/team_demo.py) uses real Git commits and small Python checks in a temporary repository. Participants are simulated. No models or services are required. [Assertions](tests/test_team_walkthrough.py) · [Concurrent claims on separate branches](tests/test_team_git_merge.py)

## Start with one developer

In a repository with a commit, choose a file or directory you care about.

```sh
agentdiff team init --goal "Avoid duplicate writes" --watch src/album.py --owner Lin
agentdiff team brief
```

- **Only you use it.** The plan stays in the checkout's Git directory. Check the impact of teammates' ordinary commits after pulling. For several tasks, use `team init --plan <file>` instead.
- **Only your teammates use it.** Read their generated `TEAM/README.md`. Submit code as usual or add one Markdown update under `TEAM/updates/`. The README is a snapshot. Ask for a fresh one when its revision is stale.
- **Several people use it.** Review the local plan before running `team share`. Commit the resulting `TEAM/` through normal Git review. Private updates stay local. Use `team brief --member Lin` or call the read-only `agentdiff_team` MCP tool in the target workspace.

Only assumptions explicitly recorded in plans or updates affect task readiness. The tool cannot infer private discussions, authenticate names, see unmerged work on other machines or reserve a file globally. [Team guide in Chinese](docs/team.md) · [Design notes](docs/team-research.md)

## Hand off an individual task

Run `python examples/handoff_demo.py` for a separate handoff workflow keyed by Git remote, branch and task.

Two tasks import different functions from the same Python file. Both snapshots start from the same saved handoff.

| Change relative to the saved commit | Review first | Review later |
| --- | --- | --- |
| Edit only the body of `billing.price()` | Cart | Invoice |
| Edit only the body of `billing.receipt()` | Invoice | Cart |

Both tasks stay on the review list. For simple Python modules, AgentDiff compares function bodies and follows possible callers within the module. It checks named imports at both revisions. Ambiguous imports, classes, decorators, changed signatures and other inconclusive cases retain file-level review. [Demo assertions](tests/test_handoff_walkthrough.py) · [Symbol analysis](app/handoff_symbols.py)

## Inspect a plan

From the repository root, run a read-only check against a [four-task plan](docs/examples/agentdiff-dependencies.json) with deliberately missing dependencies.

```sh
python -m app.main handoff discover --workspace . --task self-audit --plan docs/examples/agentdiff-dependencies.json
```

`audit_sources.py` imports core path and digest helpers from `core_utils.py`, and `audit_render.py` imports HTML/Markdown escaping from `team_render.py`. Look at `suggested_reads`, `suggested_needs` and the file and line references in `evidence`. The scan uses committed files and leaves the plan untouched.

During review, both Git snapshots are checked for static Python, JavaScript, TypeScript and Dart imports. The scanner follows up to four import hops through intermediate files. Dynamic imports and complex aliases can be missed. Treat the report as a guide for human review and keep running your tests.

## Use it in your repository

Start on a named branch with a commit and a configured `origin`. Choose a stable task name.

```sh
agentdiff handoff save --task export --done "Resumed an interrupted batch" --next "Check what happens when the album receipt is missing"
agentdiff handoff resume --task export
```

Add `--plan path/to/plan.json` on save for task-level review. Use `--after` with the version you last read when updating a handoff. New plans use version 3. Use a separate task and `--declared-only` with a plan if older clients need version 2.

| Result | Action |
| --- | --- |
| `ready` | Read the notes and verify the next step. |
| `missing` | Check the repository, branch, task and sync progress. |
| `review` | Check local edits or the impact report. Use local `resume --inspect` for paths and candidate notes. |
| `conflict` | Review both offline updates before explicitly merging them. |

Use Git to sync the code. Transfer the complete handoff directory separately through a trusted private channel. The default is `%APPDATA%/agentdiff/handoffs` on Windows and `~/.agentdiff/handoffs` elsewhere. Set `AGENTDIFF_HANDOFF_DIR` outside the checkout to override it. Notes are plaintext. Keep secrets out. Scope matching does not provide OS isolation.

To use MCP, launch `agentdiff mcp` in the target checkout or set `AGENTDIFF_WORKSPACE`. It runs as a pure local stdio process with no HTTP server, exposing only `agentdiff_team` (read-only) and `agentdiff_handoff`. Only the local CLI accepts a plan path, `--inspect`, or `--provider`.

[Handoff guide](docs/task-handoff.md) · [Agent protocol](skills/agentdiff/SKILL.md) · [Changelog](CHANGELOG.md)
