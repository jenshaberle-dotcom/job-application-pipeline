# Development workflow

Follow [re-entry](../current/REENTRY.md) and [scope](../current/SOCIAL.md).
Use the WSL main checkout and one registered worktree from PROJECT-LOCAL-WORKSPACE.json.
Keep Windows tools, private orders and runtime data in DevHome. No Windows clone.
Inspect existing checkouts before provisioning. Never silently relocate a prior checkout.
Use current origin/main for new work. Resume an existing worktree after checking
identity, branch, status, open changes and any applicable lease. Keep main clean.

## One product cycle

1. NOVI checks for a live writer and assigns the full outcome to one native Codex
   context. Keep the task ID, worktree and private evidence path together.
2. Codex reproduces a gap, integrates a working change, runs focused tests,
   commits locally where authorized and records remaining acceptance IDs.
3. NOVI checks the diff and adds unseen negative cases. Rerun existing tests
   unchanged. Route failures to the same context. Continue through other gaps
   without asking for checkpoint approval.
4. Only when separately authorized, schedule a bounded follow-up while work
   remains. Distinguish a scheduled check from an observed run. During sleep
   or quota exhaustion preserve state. Do not wake the machine. On return inspect
   the actual checkout and task before resuming. Never start a second writer.
5. On completion deliver a runnable build, evidence and known gaps. Stop any
   order-specific follow-up. If fully blocked, state the smallest missing decision.
   No PRs, merges, branch deletion or external releases.

## Session backup · owner amendment 2026-12-30

The sole exception to local-only commits is NOVI's end-of-session backup of
`feature/classic-social` to the same branch on the verified public origin.
Check the exact outgoing range including history, authors, messages and blobs
for personal data, secrets, private orders, fixtures and evidence before any push.
Stop on ambiguity, divergence or privacy risk. Only fast-forward or create that
branch. Verify the remote hash or record the blocker privately. No force, main,
tags, production or additional rights. Codex does not push. This never changes
Freeze-II, and a backup is neither a release nor acceptance.

## Evidence and document maintenance

Run from the checkout root with Python 3. Use UTF-8. Review the diff before
changing [the register](../current/authority.json). For each changed input
confirm permitted use and dependencies. For a new maintained document add its
path and role. Record SHA-256 over UTF-8 bytes with CRLF normalized to LF.
Use `python3 scripts/check_classic_documentation_truth.py` to see changed paths
and proposed digests. Never bulk-approve changes. Validate negative cases too.

```bash
git status --short --branch
git worktree list
python3 scripts/check_documentation_references.py --json
python3 scripts/check_documentation_architecture.py --json
python3 scripts/check_adr_rebaseline.py --json
python3 scripts/check_classic_documentation_truth.py
python3 -m unittest discover -s tests -p test_social_authority.py
git diff --check
```

Record commands and failures. Also run relevant product tests and actual Windows
acceptance. Legacy CI may remain unavailable. Local success cannot substitute for
required PR checks. Compare retained sources with [the review](../current/URLFINDER-SOURCE-INTEGRATION.md)
before reusing them. Never publish raw responses or credentials.
