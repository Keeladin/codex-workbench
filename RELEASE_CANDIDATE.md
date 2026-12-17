# Codex Workbench 0.9.0 — Release candidate 1 (historical)

The 0.9.0 milestone prioritizes security and stability rather than new feature panels. The version displayed in the application remains 0.9.0; the local Git release-candidate tag identifies the exact candidate build.

## Acceptance checklist

- Python sources compile.
- 64 offline tests: original 54 plus 10 targeted hardening regressions.
- Native GTK smoke suite: existing workspace, session, history, agent, workflow, Git, terminal, settings and accessibility workflows; stale approval click regression.
- Installed Codex CLI app-server lifecycle test through the production RPC transport, using isolated loopback fixtures. No live model, user-session, GitHub or MCP-account changes.
- Git diff whitespace check; clean working tree after the release commit.

## Manual release gate still outstanding

Before calling this 1.0 production-ready, manually restart Workbench and use it in ordinary development. Verify actual account sign-in, reconnect with an active session, approval preview/decline, attachment selection, worktree and Git behavior, and compact drawer layout. Test packaging/update/uninstall on a fresh user profile, supported distribution/CLI versions, and establish a vulnerability reporting, dependency review and signed release process. No live sign-in changes, remote push, installer changes, or forced app restart are part of this candidate.

See SECURITY.md for trust boundaries, recovery and limitations.
