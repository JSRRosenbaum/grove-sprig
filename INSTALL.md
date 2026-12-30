# Installing Sprig

Sprig is distributed as an **unsigned development preview** of the native
frontend plus a matching customization bundle. Release packages include the
app, `herdr-core`, licenses and a `Verify-Package.py` checker. Do not use the
upstream Herdr updater to install a Sprig preview.

The current download and exact version links live in
[README.md](README.md#get-sprig). Each extracted package also has a
platform-specific `INSTALL.md`; this page covers the repository, source
checkout and shared update rules.

## Requirements

| Target | Requirements and limits |
| --- | --- |
| Linux x86-64 | glibc **2.44+**, system graphics/font libraries, Python 3.11+. The archive is not a generic NixOS or older-distribution build. |
| Windows x64 | Windows x86-64, Python 3.11+. Preview builds are unsigned. Keep ConPTY files in their relative locations. |
| macOS / ARM | No downloadable build in this preview. |

You also need `herdr-core` (and its `hc` command) for terminals. A release
archive supplies a companion core; a source checkout expects a compatible
`herdr-core` on `PATH` or one selected from the setup screen.

## Install from a release archive

1. Download the Linux archive or Windows ZIP from the
   [latest preview release](README.md#get-sprig).
2. Extract it into a **new versioned directory**. Keep the working installation
   intact until the new one is verified.
3. Verify the outer archive against the release's `SHA256SUMS`.
4. Run the bundled verifier from inside the extracted directory:
   - Linux: `python3 Verify-Package.py`
   - Windows: `python Verify-Package.py`
5. Follow the extracted `INSTALL.md` for the platform-specific launcher and
   companion-core steps.

### Linux x86-64

The package places the app at `bin/herdr-app` and the companion core at
`bin/herdr-core`. Keep the previous binary and launcher for rollback, then
point your launcher at the new absolute `bin/herdr-app` path (or copy it into a
new versioned `~/.local/share/herdr-app-builds/sprig-<short>/` directory and
repoint `~/.local/bin/herdr-app`). Reopen only the frontend; terminals and
agents stay in `herdr-core`.

Start the window from the desktop launcher or a desktop shortcut. Never launch
it from inside an agent tool/session or a named service: the window would
inherit that session's lifetime and can receive `SIGHUP` when the session ends.
Sprig refuses bare launches from OMP/tool-session environments; use the
[detached `systemd-run` example](GETTING-STARTED.md#2-start-the-window-from-your-desktop)
if a tool must open it.

### Windows x64

The ZIP has `bin\herdr-app.exe`, `bin\herdr-core.exe`, ConPTY support files,
`customizations\` and `Verify-Package.py`. Install as the desktop user, replace
only the frontend executable after making a backup, and keep the ConPTY files
in their relative locations. Update taskbar pins as well as Start menu
shortcuts when changing the launcher path. Preview builds are unsigned and may
be built with Ghostty SIMD disabled; use them only where you can verify the
result.

## Build from source

The native Rust app is at the repository root; `sprig/` holds the supported
customization bundle and legacy integration. Follow
[CONTRIBUTING.md](CONTRIBUTING.md) for toolchain prerequisites and `just`
recipes:

```sh
git clone --branch main --recurse-submodules \
  https://github.com/JSRRosenbaum/grove-sprig.git
cd grove-sprig
just build
just test
just install
```

`just test-sprig` runs the customization checks; `just docs-check` checks
generated references and CLI examples. Source builds do not update themselves.
For agent-driven changes, inspect first with:

```sh
herdr-app --skill
herdr-app windows
herdr-app --window 1 status
```

Use a real window ID from `windows`; do not assume `1` when several windows are
open. Never run a build on a live agent host while another session depends on
its app or core; build and deploy deliberately.

## First launch and herdr-core

On startup Sprig connects to `herdr-core` through `hc connect`. If the core is
missing, too old or incompatible, the setup screen explains the mismatch and
can:

- install a core;
- update the core (existing terminals keep running);
- choose a specific `herdr-core` binary; or
- switch between Windows and WSL on Windows hosts.

If you manage cores yourself, `hc update` updates the local core of the same
generation; `hc server status` reports its state. The packaged companions are
matched to the release that contains them. Closing the frontend does not stop
the core or its programs.

## Install or update customizations

The app binary embeds the Sprig mods, `rowan-terminal` layout and theme, the
built-in **TUI mode** layout (`tui`, with its mod and Gruber Darker Renaissance
theme), and writes its shipped defaults into the app home on launch. The `sprig/` bundle
adds what the binary cannot ship: the legacy key-profile installer, the OMP
display companion and the worktree runtime.

From the repository root:

```sh
python3 sprig/install.py --legacy-config /path/to/your/authored-config.toml
herdr-app windows
herdr-app --window <ID> do layout.switch --name rowan-terminal
```

On Windows use `python` for the installer. Omit `--legacy-config` only when
you intend profile discovery or original defaults. Use
`--legacy-machine-config NAME=PATH` for a remote machine's authored profile,
and `--app-home`, `--agent-home` or `--backup-home` for alternate roots.

The installer backs up replaced files, replaces global/terminal key scopes
from the chosen profile, preserves settings and credentials, and does not
restart apps or cores. Do not edit the same files concurrently with an
install. See the [customization guide](sprig/README.md) for precedence,
remote-machine behavior and the full rollback contract.

## Update and rollback

- Update the **frontend and its matching customization bundle together**.
  Newer hierarchy and archive mods can require APIs absent from older
  frontends.
- Reopen only the frontend after replacing the app binary; live terminals and
  agents belong to `herdr-core`.
- Keep the previous binary and launcher until the new window renders and
  `herdr-app --version` succeeds. Rollback is repointing the launcher to the
  previous versioned directory (or restoring the previous Windows executable).
- `sprig/install.py` writes an ownership manifest and backups. Use its
  manifest and backup directory to restore replaced files; preserve files the
  manifest does not claim.
- A workspace archive is stored under the app home's `data/archives/`
  directory. Removing an app binary does not delete those archives.

## Security and privacy

Layouts, mods and themes are trusted local code: mods have command, network and
file access for your app home and user account. Review third-party code before
installing it. Telemetry is on by default in release builds and can be disabled
in **Settings → Privacy**; see [docs/security.md](docs/security.md) for what is
sent and what stays on disk.
