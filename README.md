# Codex Workbench 0.1.5

A local native Ubuntu client using Python 3, GTK4, Libadwaita and Codex app-server.
Run: `/usr/bin/python3 workbench.py`

## Getting started

Use Getting Started to detect the official CLI, install it in your user-local app-data directory, and sign in through Ptyxis or device code. Workbench checks login status automatically and connects at startup when already authenticated; Finish & connect refreshes the connection. The application does not read or store secrets; it uses the existing CLI authentication.

## Implemented in 0.1

- Auto-discover project folders under ~/Workspace/Projects, open additional folders and persist them.
- Native workspace navigator, conversation surface and Git status/activity panels. Compact composer with expandable turn-settings popover, visible permission summary, growing input and Ctrl+Enter to send. Independent animated workspace and inspector drawers remember visibility across launches. Ctrl+B toggles workspaces; Ctrl+Shift+B toggles inspector; Ctrl+K opens command search.
- Searchable offline starter reference with row tooltips, status, copy buttons, and a scan of installed CLI help (up to 50 command nodes).
- Local app-server client: initialize, list, start and resume conversations, turn events and interrupt. Model and reasoning-effort pickers query the authenticated app-server catalog and apply supported choices to the next turn.
- Read-only (default) or workspace-write sandbox, with Never ask (default), On request and Untrusted approval policies. Workspace-write enables workspace and standard temporary writes; network is restricted by default. Explicit one-time command/file/network reviews appear in the inspector approval queue; incomplete or broad grants are declined. Configured tools/MCP may have separate capabilities and their own access controls.
- External Ptyxis terminal scoped to the selected project.
- Getting Started wizard, explicit user-local npm install, terminal login and verification.

## Limitations

- Slash commands are reference-only in this GUI; execute in CLI terminal. No complete slash metadata discovery, and some examples may vary by version.
- CLI help scanning is bounded and best-effort; help formatting varies across versions.
- Native app-server integration is implemented against official protocol but requires an installed CLI and authenticated account to validate live turns. One-time approvals only; full access, persistent rules and additional permission-profile grants are not supported. Agent graph, full diff viewer, integrated PTY, full paginated history and command arguments are future phases.
- Workspace metadata in XDG data dir; Codex CLI itself controls conversation storage and auth.
- CLI install uses npm registry and network access, explicitly initiated by user. No system-wide installs.
