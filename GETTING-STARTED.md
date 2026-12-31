# Getting started with Sprig

Sprig is a native desktop frontend for **herdr-core**. The core owns the
terminals and running agents; Sprig owns the window, sidebar, mods and input.
Closing a frontend window does not stop the programs inside the core.

If you only want to install the preview build, use the
[downloadable packages](README.md#get-sprig) and the platform notes in
[INSTALL.md](INSTALL.md). This page walks through the first useful session.

## 1. Start with a running core

A packaged release includes a matching `herdr-core` under `bin/`; source builds
use the `herdr-core` and `hc` already on your `PATH`.

On launch, Sprig looks for a compatible core. If one is missing, outdated or
incompatible, the setup screen offers to install or update it, or lets you pick
a specific `herdr-core` binary. Updating the core keeps its terminals running.
See [INSTALL.md](INSTALL.md#first-launch-and-herdr-core) for the details.

## 2. Start the window from your desktop

Launch Sprig from the desktop application launcher (or a desktop shortcut),
not from an agent tool, a terminal owned by an agent, or a named background
service. A window started inside an agent session inherits that session's
lifetime: when the session ends it can receive `SIGHUP` and close. Sprig
refuses bare launches from OMP/tool-session environments with a message
pointing back here.

Closing the frontend never stops the terminals running in `herdr-core`; this
is only about keeping the window itself alive. If a tool must start a window,
detach it into an independent user service, for example on Linux:

```sh
systemd-run --user --collect --same-dir \
  --setenv=DISPLAY --setenv=WAYLAND_DISPLAY --setenv=XDG_RUNTIME_DIR \
  --setenv=DBUS_SESSION_BUS_ADDRESS /path/to/herdr-app
```

On Windows, launch from the Start menu, taskbar, or a desktop shortcut. Do not
start `herdr-app.exe` from a command running inside an agent session.

## 3. Open the first workspace

The first-run Welcome overlay introduces the layout. Dismiss it when you are
ready, then create a workspace with the **+** control beside the tabs, or from
the command palette (`Ctrl+Shift+P`):

- A **workspace** belongs to a machine and a folder.
- A **tab** holds one or more panes.
- A **pane** runs a terminal, shell, coding agent or mod page.

Closing a workspace from its right-click menu happens immediately. Closing a
workspace from the keyboard keeps the confirmation dialog. Either way, Sprig
saves the workspace's tabs, sessions and captured terminal output to the
Archive before ending its terminals. A pane or tab close ends its terminals;
closing only the frontend window does not.

## 4. Add another machine

Open **Settings → Machines** (or **Settings → Your herd** when the herd feature
is enabled) and choose **Add a machine** / **Set up**. You can import an SSH
host or link the herd's computers and phone. Terminals started on a remote
machine run there, so closing this frontend does not stop them.

From a terminal, `hc machine ls` shows the machine profiles the core knows.
Sprig remembers each workspace's machine; it is shown under the sidebar
heading and in the workspace archive.

## 5. Learn the controls

Sprig supports both its shipped profile and imported legacy Herdr keys. Use
the **Keys** control at the bottom of the sidebar (or the command palette) to
open the searchable key guide. The guide reflects the effective bindings for
the focused machine/profile, so it is the source of truth rather than a
memorized shortcut list.

The shipped profile is Rowan's selected `Ctrl+Space` profile: `Ctrl+Space`
then `c`, `r`, `k` creates, renames or closes a tab; `v` or `h` splits right
or down; `Alt+Arrow` focuses a pane; `Shift+C`, `Shift+R`, `Shift+K` manages
workspaces; `Shift+S` opens Settings; `d` detaches the window; and `Escape`
cancels. `Ctrl+Space` then `/` opens the workspace archive and `Ctrl+Space`
then `i` copies a pane reference. Direct bindings include `Alt+1…9` for tabs,
`Alt+Left/Right` for previous/next tab, `Alt+Shift+Left/Right` to move a tab,
`Ctrl+Alt+Up/Down` for workspaces, and `Ctrl+Alt+Left/Right` for herds. If you
imported a legacy profile, expect its prefix and custom commands; type `/` in
the key guide to filter the bindings.

Useful things to try:

1. Split the focused pane with the split controls in the terminal header.
2. Open **Files** or **Changes** from the tab bar to inspect the workspace.
3. Right-click a workspace or terminal for its context menu.
4. Open **Settings → Sprig** to adjust sidebar text size, footer visibility,
   offline machine tone, agent grouping and agent details.
5. Try the built-in **TUI mode** layout in **Settings → Look** (or with
   `Ctrl+Shift+L`): `Ctrl+B` opens a bottom which-key hint for prefix, resize
   and copy modes, and the sidebar shows the TUI-style space rows.

## 6. Close, reopen and recover

Closing the frontend leaves its programs in `herdr-core`. Launch `herdr-app`
again to open a new independent window on the same workspaces. A second window
can show a different workspace, tab, pane and zoom from the first.

After a host reboot or core crash, kept terminals can recover as fresh shells;
Sprig does not pretend a killed process is still running. Closed workspaces
remain searchable in the archive. If you need to return to the default screen,
use **Settings → Look** or the app reset command.

### Bring coding agents back with Rehydrate

The built-in **Rehydrate** feature records coding-agent sessions on each
terminal and offers safe recovery after a reboot, a core restart, or a crash.
It supports OMP, Claude Code, Codex, pi, Antigravity CLI, Crush, OpenCode,
Droid, Cursor, Copilot CLI, Grok and Muse, plus custom OMP launchers such as
Aurora.

Open **Settings → Rehydrate**:

1. Turn on **Automatic hook setup** once per computer. Sprig installs or repairs
   Revive's recording hooks or extensions for the agents found on that machine,
   and keeps them updated at startup and whenever this page opens. It
   records sessions only; the shell auto-resume hook is intentionally not
   installed, so a reboot cannot start a herd all at once. It does not start an
   agent.
2. Choose **Remember running** to record sessions that were already open
   before the hooks were installed.
3. After a reboot or core restart, choose **Recover sessions**. It resumes
   remembered sessions one at a time, picks the newest record when a session
   has duplicate labels, skips sessions already running, failed records, and
   stale or missing transcripts, and never enables Continue (no automatic
   re-running of unfinished tools).
4. Open **Revive** to inspect remembered sessions, resume one by hand, fork a
   conversation, or configure reboot messages. `mod.open:revive` opens the
   same dialog from a key binding.

Recovery leaves permission and sandbox bypass flags out. A session whose
folder is missing or unsafe is kept on record and explained rather than
guessed. The engine is `defaults/mods/revive/revive.mjs`; inherited from the
MIT-licensed `dmazlum/herdr-revive` project, with Sprig additions for Crush,
Aurora and safe serialized recovery. Its source is embedded in the app binary,
so updating Sprig also updates the engine. Hooks saved in agents keep pointing
at the installed mod folder.

## 7. Make it yours

The shipped sidebar, layout, themes and mods are part of the app build; a
release is one coherent artifact. See the
[customization guide](sprig/README.md) for the legacy key profile installer,
profiles, remote machines and rollback. Layouts and mods are documented in
[docs/mods.md](docs/mods.md), and every app command is listed in
[docs/commands.md](docs/commands.md).

## Next steps

- [Install and update Sprig](INSTALL.md)
- [Controls and key profiles](sprig/README.md#controls)
- [Commands and CLI](docs/commands.md)
- [Security and privacy](docs/security.md)
- [Build from source](README.md#build-from-source)
