# Codex Workbench 0.1.10

A native Ubuntu desktop client using Python 3, GTK4, Libadwaita, VTE and Codex app-server.

Run: `/usr/bin/python3 workbench.py`

## Getting started

Open **Getting Started** to choose an existing local project directory or create one in the native folder chooser, detect/install the official CLI (user-local npm installation), sign in through your existing terminal/browser or device code, and connect. Existing authenticated installations connect automatically. Workbench remembers your selected workspace; without one, conversations and the integrated terminal are disabled. Workbench uses existing CLI authentication and does not store credentials.

The integrated terminal uses GTK4 VTE (`gir1.2-vte-3.91` and `libvte-2.91-gtk4-0`). On Ubuntu, Workbench supports system bindings or matching typelibs in `$XDG_DATA_HOME/codex-workbench/typelibs` (default `~/.local/share/codex-workbench/typelibs`). If they are unavailable, use the external Ptyxis terminal. Markdown uses markdown-it-py, and syntax highlighting uses Pygments where available (plain-text/code fallback otherwise).

## Implemented

- Auto-discover folders under `~/Workspace/Projects`, choose additional project folders, and remember the active workspace. Independent animated workspace and inspector drawers. Drag their inner vertical dividers to resize; widths are remembered and adapt to available window space.
- Compact composer with expandable turn settings, visible permission summary, and Ctrl+Enter to send. Ctrl+B toggles workspaces; Ctrl+Shift+B toggles inspector; Ctrl+K opens command search.
- Bottom terminal drawer: click **Terminal** in the status bar or Ctrl+grave. A real local PTY shell starts in the selected workspace. Drag the thin divider at the top of the terminal to resize it; the chosen height is remembered across collapse/reopen and launches. When the divider has keyboard focus, Up/Down also adjust height. Collapsing reclaims the layout without stopping the shell. Switching workspaces preserves the existing shell rather than interrupting jobs; exit it and start another to use the new workspace. Terminal commands are user-operated and not subject to Codex sandbox permissions.
- Searchable, compact CLI reference with hover descriptions, copy buttons, and installed CLI help discovery (bounded).
- Native Markdown formatting for completed and resumed messages; fenced code has language-based syntax colouring (Pygments), copy buttons, and selectable text. Live deltas remain plain until completed. Links remain text; no external resources loaded.
- Lazy file tree with hidden-file toggle, bounded text previews, copy paths and enlarged preview. Live updates monitor the workspace root and expanded/visited directories (up to 128 monitors); manual refresh available.
- Git inspector with colour-coded working-tree/staged unified diffs and untracked-file previews. Auto-refresh on watched file changes/turn completion and periodic polling when Git is visible. Stage and unstage selected paths only. Commit requires a review of all staged files in the repository and an explicit message; push requires a remote and reviewed branch/commit, never force-pushes or pushes tags/submodules. Git uses the user's normal identity, credentials, hooks and configuration. Git actions are human-operated, separate from the Codex sandbox.
- Local app-server initialize, list, start and resume conversations, turn events and interrupt. Search sessions by server-provided title, page through results, rename, archive, restore or permanently delete. Use the per-row ellipsis or the selected session's Actions menu, and the labelled Archived toggle to find archived sessions. Deletion requires explicit confirmation and uses the official single-thread Codex RPC, without manipulating conversation files. Archived sessions must be restored before resuming.
- Model and reasoning-effort pickers use the authenticated app-server catalog. Read-only / Never ask by default; workspace-write, On request and Untrusted options. Explicit one-time command/file/network reviews; incomplete or broad grants declined.

## Limitations

- Slash commands are reference-only in the GUI; execute them in the terminal. CLI help scanning is bounded and best-effort.
- File previews, repository status and diff sizes are bounded; file explorer is read-only, not an editor. Live watching is not an unlimited recursive filesystem scan.
- Commit includes all staged files in the repository, even when a subdirectory is selected; the review shows repository and staged paths. Push requires an existing configured remote and credentials. No branch creation, merge, force-push or Git remote setup UI yet.
- Session search matches extracted session titles, not full chat content. Session operations use the installed Codex app-server protocol; unsupported CLI versions may reject specific methods.
- No persistent or broad permissions or full-access sandbox in this GUI. Configured tools/MCP may have their own capabilities and access controls.
- CLI install via npm is explicitly user-initiated. System prerequisites are not installed by the app.

## Tests

`/usr/bin/python3 -m unittest -v test_core` runs offline tests, including Git stage/unstage/commit and push to an isolated temporary **local bare repository** only.

`/usr/bin/python3 smoke_ui.py` runs opt-in GTK/VTE smoke checks in a desktop session. It uses temporary workspaces and fake session RPC responses, not the user's live sessions or model usage.
