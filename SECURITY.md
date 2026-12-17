# Security and stability — 1.0.0

## Trust boundary

Codex Workbench is a local GTK client, not an isolation boundary or a replacement for the Codex CLI sandbox. Only choose repositories, executables, integrations and skills you trust. Workbench runs as the desktop account; its file explorer, Git actions, integrated terminal and configuration manager are not constrained by an agent's sandbox. The app-server and installed CLI are trusted local executables. Worktrees share Git metadata. User/system Git filters, hooks and credential helpers may execute local code; configuration and remotes should be reviewed before use. MCP servers and skills can have independent permissions. An approval may permit an operation outside the sandbox.

## Release hardening (introduced in 0.9.0)

- Decode bounded 8 MiB UTF-8 JSON-lines app-server frames; reject malformed envelopes, duplicate fields, invalid IDs, invalid Unicode, non-finite numbers and excessive nesting/complexity. Bound the GUI event backlog. Stop the affected transport on invalid input or stalled/partial writes, with no automatic resend or approval replay. Connection recovery uses exact conversation/turn identities; unknown resumed permission settings disable steering, approval acceptance and interactive answers, while interruption remains available once the active turn is verified.
- Require exact scoped approval details and a complete bounded preview. Changed file patches invalidate old button callbacks; no persistent permission grants. Require explicit human review on new foreground turns.
- Open file previews and snapshot content via no-follow directory descriptors. Reject symlink escapes and non-regular preview targets. Check attachment identity again before sending, refuse modified images, and bound prompt size.
- Strip inherited Git repository redirection and config-injection variables; disable external Git transport helpers, fsmonitor and untracked-cache optimizations. Block repository-local executable filters on affected operations. Refuse a clone when Git URL rewriting changes the reviewed destination. Bound Git subprocess output and execution time.
- Save workspace and layout state with a private application directory, owner-only atomic writes, size limits and no symlink destinations. Preserve unreadable or invalid state instead of silently replacing it. Settings → Diagnostics reports local-state errors. Preferences/workflow lock contention fails promptly instead of blocking the GUI.

## Recovery and limitations

If a connection fails, recheck the session; do not assume an interrupted process or remote action stopped. Reconcile uncertain delivery before resending. If local state is unreadable, inspect the app's own data directory after closing Workbench and back up the affected file before moving it aside; Restore layout deliberately resets layout only. Do not delete Codex's session/auth data. Image paths are revalidated just before submission; the CLI opens them later, so this is not a race-free content snapshot. Repository checks cannot prevent all concurrent filesystem/configuration changes by another process under the same account. Existing OS permissions, Codex sandbox implementation and installed tools remain essential.

This is an engineering hardening pass, not a penetration test, complete security audit, third-party CVE assessment, or independently certified/signed distribution. Report suspected security issues privately with a minimal reproduction and redacted information. Never attach credentials, raw configuration, full conversations, or sensitive project paths to public issues. No diagnostic report is uploaded automatically.

The 1.0 distribution builder excludes local state and credentials through an explicit source manifest, uses no package maintainer scripts, and supplies reproducible unsigned SHA-256 checksums. Verify the release origin independently. Native dependencies and the official CLI are obtained separately; this is not a dependency vulnerability certification.
