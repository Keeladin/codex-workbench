# Codex Workbench 0.1.14

A native Ubuntu desktop client using Python 3, GTK4, Libadwaita, VTE and Codex app-server.

Run: `/usr/bin/python3 workbench.py`

Install or refresh the custom GNOME application icon and user-local launcher with
`/usr/bin/python3 install_launcher.py` (no administrator privileges required).
The scalable original icon is `assets/codex-workbench.svg`. The launcher retains the existing
application ID and works with the GNOME application grid and pinned dock icon.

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
- Git inspector with colour-coded working-tree/staged unified diffs and untracked-file previews. Auto-refresh on watched file changes/turn completion and periodic polling when Git is visible. Stage and unstage selected paths, review/commit, fetch, pull and push from the compact toolbar. Pull is clean-tree, fast-forward-only; push reviews the remote destination and current branch/commit, with optional upstream tracking and no force/tags/submodule pushes. Git uses the user's normal identity, credentials, hooks and configuration. Git actions are human-operated, separate from the Codex sandbox.
- **Repository** menu: initialise, clone into a new folder, add/edit/remove remotes, create/switch/merge local branches, abort an in-progress merge, inspect the latest 100 commits and individual diffs, discard a specifically reviewed unstaged change or single untracked file. Switching/merging requires a clean tree. Discard preserves staged changes. Clone opens the new workspace.
- **GitHub** (Repository menu): sign in using the local official GitHub CLI (`gh auth login`), create an empty hosted repository, or publish the reviewed current branch to a new hosted repository and configure its local remote; private by default. Publishing a new hosted repository requires the repository root as the selected workspace. Review the exact branch, commit, committed file list and full reachable history scope (which may contain previously deleted files); the root and tip are revalidated before creating or pushing. The compact GitHub account indicator verifies the active CLI username on the Git tab, refreshes after login and can be clicked to recheck. Connectivity failures are shown as unverified, not signed out. GitHub sign-in and HTTPS Git credential setup are user-initiated; neither Workbench nor its test suite stores or copies authentication tokens. Additional GitHub actions may require network access.
- Local app-server initialize, list, start and resume conversations, turn events and interrupt. Search sessions by server-provided title, page through results, rename, archive, restore or permanently delete. Use the per-row ellipsis or the selected session's Actions menu, and the labelled Archived toggle to find archived sessions. Deletion requires explicit confirmation and uses the official single-thread Codex RPC, without manipulating conversation files. Archived sessions must be restored before resuming.
- Agent lifecycle is independently tracked by the session controller. Restore active turns on resume, keep workspace and Git mutations locked until a terminal turn state is confirmed, and interrupt only the exact active turn. RPC errors and timeouts are isolated by request; a disconnect retains conversation identity and visible history. Use Reconnect or Recheck session to reconcile with the server; uncertain prompts are never automatically resent. Detailed agent errors and server retry notices appear in the conversation and Activity. Unsent drafts and next-turn permission preferences are isolated by workspace/conversation in memory only; they are not persisted to disk. A slash command is blocked only when its first token matches a known reference command, so absolute paths work.
- Model and reasoning-effort pickers use the authenticated app-server catalog. Read-only / Never ask by default; workspace-write, On request and Untrusted options. Explicit one-time command/file/network reviews; incomplete or broad grants declined.

## Limitations

- Slash commands are reference-only in the GUI; execute them in the terminal. CLI help scanning is bounded and best-effort.
- File previews, repository status and diff sizes are bounded; file explorer is read-only, not an editor. Live watching is not an unlimited recursive filesystem scan.
- Commit includes all staged files in the repository, even when a subdirectory is selected; the review shows repository and staged paths. Pull is fast-forward-only and switching/merging requires a clean working tree. Merge conflicts require manual resolution or Abort merge. Each push requires a configured single supported destination and credentials; complex multi-URL or credential-bearing remote configurations must be reviewed or edited first. Branch controls operate on local branches; force push and arbitrary resets are intentionally unavailable.
- Session search matches extracted session titles, not full chat content. Older conversation history pagination remains a future improvement. Session operations use the installed Codex app-server protocol; unsupported CLI versions may reject specific methods. When an active turn cannot be verified after reconnect, Workbench deliberately keeps sending and workspace switching locked until reconciliation succeeds; it cannot guarantee an interrupted app-server process has preserved in-flight execution. Drafts are kept only while the application remains open.
- No persistent or broad permissions or full-access sandbox in this GUI. Configured tools/MCP may have their own capabilities and access controls.
- CLI install via npm is explicitly user-initiated. System prerequisites are not installed by the app.

## Tests

`/usr/bin/python3 -m unittest -v test_core` runs offline tests, including Git lifecycle, stage/unstage/commit, clone, branches, merge/abort, discard and sync against isolated temporary **local bare repositories** only. GitHub repository creation is mocked; publishing orchestration is tested against a local bare repository, not a real GitHub account.

`/usr/bin/python3 smoke_ui.py` runs opt-in GTK/VTE smoke checks in a desktop session. It uses temporary workspaces and fake session RPC responses, not the user's live sessions or model usage.

`/usr/bin/python3 test_app_server_lifecycle.py` runs an opt-in installed-CLI protocol check using an isolated temporary home, a loopback HTTP fixture (not OpenAI or GitHub), no live sign-in or account data, and an exact-turn interrupt. It checks active and idle thread resumption. The GTK smoke suite also injects request failure, timeout, failed interrupt, disconnection and late-response cases, and checks the root-only GitHub publication guard, workspace/conversation draft isolation and absolute-path prompts.
