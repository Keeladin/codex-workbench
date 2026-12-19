# Install Codex Workbench 1.3.0

## First supported release
Ubuntu 26.04 LTS GNOME, tested on Ubuntu 26.04.1 and Codex CLI 0.178.0. Architecture-independent Python package; APT supplies GTK4 (4.22+), Libadwaita (1.9+), GTK4 VTE, Python 3.12+, Git, markdown-it and Pygments. Other Debian-derived distributions with these versions may work but are untested. Windows, macOS, Flatpak and Snap packages are not included. Codex CLI has its own platform requirements and evolving app-server protocol.

## Installation
Download the .deb and SHA256SUMS from an authorized release source into the same directory:
```sh
sha256sum --check --ignore-missing SHA256SUMS
sudo apt install ./codex-workbench_1.3.0_all.deb
codex-workbench --version
codex-workbench --check-dependencies
```
Proceed only if the specific package reports OK. Unsigned checksums detect corruption, not publisher authenticity. APT may ask for administrator approval. No maintainer scripts install or authenticate Codex.

Launch Codex Workbench from GNOME's app grid or run `codex-workbench`. Open Getting Started, choose or create a project directory, detect/install the official CLI, sign in and connect. Node.js/npm are optional for existing CLI installations; install them separately if needed for the user-local npm installer. The wizard installs the tested Codex CLI version (0.178.0); pre-existing CLI installations are detected and never automatically replaced. Ptyxis is required for external terminal login actions; GitHub CLI (gh) is optional for hosted-repository operations. Start with the read-only / Never ask defaults.

## Migrate from source
Finish active turns, close Workbench, install the package, and remove the existing user-local source launcher's override:
```sh
cd ~/Workspace/Projects/codex-workbench
/usr/bin/python3 install_launcher.py --remove
```
This checks that the launcher matches this checkout, removes the matching icon and refreshes your user icon cache. If the icon disappeared after an earlier migration, run the updated removal command again. It can refresh the cache even when the old files are already gone. Inspect customized launchers manually. The application ID, icon name and data location are retained; preferences, workspaces, agent/task records, local CLI, Git history and credentials are not removed. The system package is installed under /usr, not the checkout.

## Upgrade and uninstall

Finish active turns and copy any unsent drafts before closing Workbench. Drafts live only in memory. Follow the installation steps above with the verified new package.

Back up the application data directory before upgrading. Preserve it separately from the new ledger because an older application cannot enforce the new execution history. The 1.3.0 Linux package upgrades 1.2.0 in place using the existing application ID and data directory. Keep the old installer until you have confirmed the upgrade. After installing, run `codex-workbench --version` and confirm it prints `Codex Workbench 1.3.0`. Launch Workbench from the app grid and check the icon, account, workspace and saved sessions.

Avoid running source and packaged versions simultaneously. To uninstall, run the following command.
```sh
sudo apt remove codex-workbench
```
Remove/purge does not delete user data or the independent CLI. Back up the app's data directory ($XDG_DATA_HOME/codex-workbench, default ~/.local/share/codex-workbench) before deliberately removing local settings; it may contain a user-local CLI installation. Never delete Codex's own home/authentication or project folders just to uninstall Workbench.

## Source distribution and rebuilding
Extract the source archive, install the OS dependencies listed above, then run `/usr/bin/python3 workbench.py`. Source launcher installation: `/usr/bin/python3 install_launcher.py`.
Build the release with dpkg-deb available:
```sh
/usr/bin/python3 packaging/build_release.py
cd dist
sha256sum --check SHA256SUMS
```
The builder uses an explicit allowlist, normalized ownership/timestamps and deterministic compression, requiring no root, network or credentials. Default build epoch is the release date at UTC midnight; SOURCE_DATE_EPOCH overrides it deliberately. Assets are generated in dist/ (ignored by Git).

## License
MIT license: see LICENSE. System dependencies and the separately installed official Codex CLI retain their own licenses and terms and are not bundled. Codex Workbench is an independent application, not an official OpenAI product or endorsed by OpenAI. It does not bypass CLI authentication, execution restrictions, subscription requirements or usage charges. See SECURITY.md for trust boundaries.
