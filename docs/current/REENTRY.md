# JAP Classic engineering re-entry

1. Resolve repository ID 1230805345 and origin independently. Read PROJECT-REENTRY.json,
   PROJECT-HYGIENE.json and PROJECT-LOCAL-WORKSPACE.json. Compare origin/main, branch,
   HEAD, open reviews, worktrees and local changes. Preserve unrelated work.
2. Read [scope](SOCIAL.md), [governance](governance.md), the [register](authority.json)
   and [diagrams](system-diagrams.md). Verify with
   `python3 scripts/check_classic_documentation_truth.py`. A failing check blocks
   claims based on the conflicting artifact. Repair drift and continue independent work.
3. Main remains the approved shared baseline. A reviewed local patch is scoped to its
   worktree pending merge. Never infer deployment, acceptance or permission from it.
   Reconcile the private order with this scope. Earlier Windows clone instructions
   are superseded by the WSL workspace contract. Never commit the private order.
4. Resume the last evidenced gap via [workflow](../guides/development-workflow.md).
   Record HEAD, uncommitted changes, command, exit status, environment, UTC time,
   result and next gap in the private job log. Revalidate after a revision, input
   or environment change. Missing evidence means unknown.
5. The [November source review](URLFINDER-SOURCE-INTEGRATION.md) records earlier
   inputs. Its pending status and old PR numbers are not current state. Verify
   the actual checkout. No installed version, imported census or live success is assumed.
