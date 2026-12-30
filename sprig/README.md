# Sprig customization bundle

The compact Rowan terminal interface for Herdr, built on the mods Herdr ships
and Kyle Avrett's [Square Dracula](https://github.com/kyle-avrett/herdr-square-dracula).
The front-end — the mods, the `rowan-terminal` layout and its theme — is the
app's own defaults: it is compiled into the app binary and written into the app
home when the app starts, so a release is one artifact and a machine never needs
a front-end payload. `sprig/` keeps what the binary cannot ship: the legacy key
profile, the OMP display companion installed beside `herdr-core`, the helper
modules the key profile calls, and the worktree plugin runtime. This directory
and the native app are maintained together in
[JSRRosenbaum/grove-sprig](https://github.com/JSRRosenbaum/grove-sprig). It ships
no personal machine connections, credentials, or running-session state. Runtime
`rowan-*` names are retained for installed-state compatibility.

![Square Dracula](preview.png)

## Requirements

- Herdr and herdr-core installed and working. Built on upstream Herdr app
  `master` (`51704c8`) with the `0.1.21` package version; the app and core
  revisions are pinned in `sprig/upstreams.json`.

- Python 3.11 or newer for the installer and its TOML configuration reader.
- Git, used by the Files, Changes, Spaces, and worktree panels.
- Fira Code for the intended terminal and interface typography. It is not bundled; Herdr uses
  its available fallback fonts when it is missing.

The layout carries its own Dracula colors, fonts, and terminal padding. The
legacy profile deliberately replaces global and terminal key scopes; the
previous `keys.json` is backed up for restoration.

## Install

From the **Sprig repository root**:

```sh
python3 sprig/install.py --legacy-config /path/to/original/herdr/config.toml
herdr-app do layout.switch --name rowan-terminal
```

New windows open on `rowan-terminal` on their own: it is the app's shipped
default. `layout.switch` only moves a window that is already running.

See the [root installation guide](../README.md#install-or-update-sprig-customizations)
for alternate configuration roots, backups and the update/rollback contract.
The installer compiles the original Herdr defaults and your TOML overrides into
the Rowan legacy profile. If `--legacy-config` is omitted, it discovers a local
Herdr config only when the location is unambiguous; without one, original
defaults are used. The selected file remains on your machine. It replaces the
Rowan layout, global, terminal, and Rowan Navigate key scopes to avoid newer
shortcuts intercepting keys intended for terminal programs. Other key sections,
settings, credentials, and state are preserved. Unsupported commands and
missing local absolute command dependencies stop installation before changes.
For remote source machines, pass `--legacy-machine-config NAME=PATH` once per
machine, using its exact core machine profile name and a local copy of that
machine's original TOML. By default, normal shortcuts and prefix come from the
frontend configuration; custom commands come from the focused source machine.
An unconfigured remote machine retains frontend normal keys but has no custom
commands. Use `--legacy-key-source server` to select each source machine's full
key profile instead. Remote command dependencies are checked on the source
machine when invoked, not against the frontend's filesystem. Source TOML paths
are not written into the installed profile.

Legacy `annotate.*` and `herdr-scifi-grid` entries are accepted in old profiles
but no longer installed or bound; OMP provides annotation directly.

The Square Dracula appearance is no longer a separate bundle: it lives in the
app's own mods, layout and theme. The upstream layout is attributed in `NOTICE`
and pinned in `upstreams.json`; its standalone installation instructions remain
available in the [upstream repository](https://github.com/kyle-avrett/herdr-square-dracula).

## Controls

- Select a space or tab by clicking it; right-click for its context menu.
  Closing a workspace from its context menu happens immediately; the keyboard
  workspace-close shortcut still asks for confirmation first.
- The `+` after the last tab opens terminal, agent, space, and worktree actions.
- New worktree immediately creates an automatically named branch from the current
  checkout and its workspace, without a naming prompt. Open worktree still shows
  the existing checkout picker; Remove worktree still requires confirmation.
- Files and Changes buttons open, switch, or close the right panel. The choice is remembered
  per space. Files previews and Changes diffs are read-only; there is no commit-entry row.
- Hover a terminal header to reveal split-right, split-down, zoom, and close buttons.
- The sidebar search button opens the picker; Escape dismisses it.
- Closing a workspace archives its tabs, agent sessions and captured terminal
  output. Open **Workspace archive** from the key guide (imported legacy profiles
  bind it to `prefix+/`; the shipped profile uses `Ctrl+Shift+A`), search by
  name, folder, session, agent or output text, inspect a session, or reopen the
  workspace on its original machine and folder.
- Pane context menus have one square frame, including on Herdr 0.1.7.

Settings, the command palette, confirmation dialogs, notifications, and terminal programs'
internal interfaces remain Herdr's or the program's own UI.

## Update or remove

Pull `grove-sprig/main` with `git pull --ff-only` and rerun
`python3 sprig/install.py` from the repository root. The ownership manifest
prevents removal of unrelated files. Existing settings and machine/session state
are not replaced, and the installer never touches the front-end files the app
owns. Do not run another installer concurrently.

Updating the frontend binary requires reopening its windows. Quit the frontend
and reopen it from your desktop launcher; existing terminals and agents stay
in herdr-core. Do not launch the frontend from an agent terminal, a background
job, or a session-owned service: the window shares that session's lifetime and
closes when the session ends. Closing a pane, tab, or space ends its terminals;
closing the window does not. If the executable path did not change,
`herdr-app do app.restart` relaunches it in its own session and keeps the
terminals running.

The installer also clears the retired bundle out of your app home: files an
earlier installer recorded, plus anything named `mods/rowan-*`,
`mods/square-dracula-*`, `layouts/rowan-terminal.*` or
`themes/rowan-terminal.*` — names the retired bundle owned and no shipped
default uses. Every removal is copied to the backup home first, and a
`manifest.json` there maps each path to its saved copy. Layouts, themes and mods
under any other name are yours and stay.

To remove the customization, first switch the selected window to another layout.
Use `.rowan-install-manifest.json` in your app home to identify the files the
installer owns; preserve unrelated files and personal keybindings. Backup
manifests map the replaced files to their saved copies. Terminals and workspaces
belong to herdr-core, not to this layout.

## What the mods access

These mods are the app's own and run with your user permissions.
They inspect live spaces, tabs, agents, folders, and git repositories. The machine dialog
reads `~/.ssh/config`; adding a machine can connect over SSH through `hc`. Worktree actions
create or remove checkouts only when explicitly invoked. There are no `fetch()` calls or
custom HTTP polling loops in these mods.

## Rowan terminal sidebar

The `rowan-terminal` layout ports the compact-herds sidebar behavior from
Joseph's Herdr TUI fork without changing the terminal renderer or moving any
programs. It uses `rowan-spaces`, `rowan-agents`, `rowan-empty`, and the app's
herd-scoped `picker`, `files`, `worktree`, `tabs`, `pane` and `menu`.

```sh
python3 sprig/install.py --legacy-config /path/to/original/herdr/config.toml
herdr-app check ~/.config/herdr-app/mods/rowan-spaces
herdr-app check ~/.config/herdr-app/mods/rowan-agents
herdr-app check ~/.config/herdr-app/mods/rowan-empty
```

The mods live in the app home once the app has started; the commands above check
them there. The installer updates the key profile, the OMP display companion
beside `herdr-core`, the legacy helper modules, and the worktree runtime. The
legacy profile replaces the Rowan, global, terminal, and Navigate key sections;
settings, zoom, and machine configuration remain unchanged. Existing files,
including the complete previous `keys.json`, are backed up under
`~/.local/state/herdr-app/rowan-sidebar-backup-*`; each `manifest.json` maps
destination paths to their original numbered copies. To restore previous keys,
copy the saved `keys.json` identified in that manifest back to the app home.
Use `--app-home` / `--agent-home` for explicit alternate installation roots.

- Herd tabs only switch. Empty herds disappear after their last machine moves;
  right-click a machine heading to move that profile to another or a new herd.
  Click a heading to fold it.
- Drag a **machine heading** onto another heading to reorder whole sections within
  the current herd, including Local. An accent line marks the destination; dropping
  outside the sidebar cancels. Right-click a heading for **Move section up/down**.
  Folded and offline sections can also be reordered. The order is saved per window
  and herd, survives profile rename and reload, and drives workspace keyboard
  navigation. Existing orders migrate once from Local-first/alphabetical ordering;
  newly discovered profiles append without reshuffling existing sections.
- The sidebar follows the legacy terminal reference: centered herd tabs, centered
  green machine separators, and dense single-line workspace rows with left status
  marks; workspace IDs appear in the hover tooltip. The large brand blocks are
  absent; the compact footer shows Keys unless hidden in Settings → Sprig.
  Sidebar text size is configured in Settings → Sprig instead. Machines use the
  available area while Agents is collapsed,
  or four fifths when expanded. Workspace rows never append branch metadata,
  including feature/worktree branches and `(detached)`. Explicit workspace names,
  tree gutters, status marks and `w…` tooltips are preserved.
- Secondary UI text is deliberately readable: the Rowan layout owns `muted`
  (`#929dbf`), `dim` (`#8b97ba`), and `unknown` (`#929dbf`) color overrides.
  Both secondary text colors exceed 4.5:1 against the selected-row background;
  these are UI-only overrides, not terminal ANSI or SGR dim changes. Machine-title
  caps use the same green as their horizontal rules, with a brighter title.
  Theme-file edits now repaint through the integrated upstream live-theme fix.
- Repository folding lives on the parent workspace's chevron instead of a duplicate
  repository-heading row; the selected child remains visible. Expanded rows reserve
  a fixed gutter for fold chevrons and tree branches **before** the status mark,
  keeping status marks and workspace names aligned even on ungrouped rows.
  Collapsed parents roll up hidden child attention. Drag a workspace row onto another row to reorder it
  within the same machine; an accent line marks the destination and the active
  workspace stays selected. Order is stored by Herdr Core, not a separate sidebar
  list; repository/worktree grouping still applies. Reorder arrows remain on hover.
  Releasing outside the sidebar cancels. Offline or cross-machine drops do nothing.
  Explicit reorder intent survives optimistic model updates and late write conflicts;
  it is retired only when the core-acknowledged order matches. Per-window machine
  section order is never imposed globally on the core.
- Repository hierarchy is presentation, not a filesystem migration. Repository
  membership is stored by unqualified workspace ID in the source core's
  `sprig-sidebar` document, separate from the built-in `herdr-app` layout.
  A reopened frontend restores matching checkout paths before Git discovery;
  other frontends share these facts, not this window's selection or fold state.
  Unknown folders still use one canonical `git rev-parse`, at most four at once.
  No full `git status` scan or separate `realpath` utility is needed.
  Linked worktrees outside the main checkout group by their shared Git directory;
  distinct repositories and machine/core profiles remain separate.
- Hierarchy reads reconcile every 15 seconds while connected, or after a workspace,
  path, acknowledged order or discovery change. Writes compare document versions
  and merge on conflict. A fresh source-core layout, read after the hierarchy,
  determines which workspace records may be removed; an offline or incomplete
  frontend list never proves deletion. Closing the displayed parent retains
  surviving group members. Cached non-repository results receive bounded
  revalidation; malformed/unknown schemas are left unchanged.
- This persistence feature requires the rebuilt Sprig frontend, which
  exposes asynchronous `readDocument` / `writeDocument` to mods over its existing
  core connection. **Do not install these new mods alone into an older frontend.**
  No herdr-core modification or core restart is required. Updating the frontend
  does require reopening its windows; keep the user's authored key profiles.
- `w1`, `w2`, … are persistent **display aliases**, not core/API workspace IDs.
  They remain bound to the full machine-profile/space identity across row reordering,
  reload, and profile rename. Separate profiles on one host are not merged.
- Workspace, herd, tab, and agent shortcuts follow the selected legacy TOML
  configuration (or original defaults when no config is found).
- Empty/unavailable selections show a non-terminal surface. The Rowan layout guards
  implicit create/rename, tab, pane, and paste shortcuts from acting on an off-herd
  workspace. Explicit external core commands remain independent of this UI.
- Agent rows retain priority/grouping, pins, nested agents, and authoritative activity.
  The panel starts collapsed: click the bottom `Agents ▸ N` strip to expand it and
  the `Agents ▾ N` header to collapse it. This preference survives reloads; scoped
  agent navigation continues to work while the panel is collapsed.
  Pin/unpin state now uses core terminal labels and is shared across clients.
  Legacy local pins migrate when their matching live terminal is observed; a shared
  `herdr.pin-migrated` marker prevents stale Sprig copies from undoing an explicit
  Sprig unpin. Clients that do not write this marker cannot fully order a concurrent
  legacy migration against an unpin.
  Pane navigation can focus Spaces or Agents. In Spaces, Up/Down moves the cursor,
  Enter selects a ready workspace in the herd, and Escape returns right. In Agents,
  Up/Down navigates, Enter selects, P toggles a shared pin, and Left/Right/Escape
  leaves the panel. Opening/closing a popup restores the mod's keyboard focus.
  Newly launched OMP sessions publish session title, resolved provider/model, context
  percentage, and measured last-turn cache-read/write counts when available.
  No quota limit or cache-warmth estimate is invented.
- The companion is `~/.omp/agent/extensions/rowan-omp-display.ts`. Existing OMP processes
  are not restarted or injected into; `/reload-plugins` does not load new hook code.
  Missing data is omitted. Labels are accepted only for a matching live OMP foreground
  PID and expire after ten minutes without a report. This is display metadata, not a
  lifecycle/session identity authority or a replacement for Herdr's managed hook.
- A rebuilt remote machine offers **Connect** in its heading. Repair is explicit,
  retains the SSH/via target and selected core session, and preserves herd placement
  and visible workspace tags when the machine identity changes. A failed re-pair
  remains retryable across reloads without removing the old binding a second time.
- The Files panel follows directory symlinks, marks children of new untracked
  folders, and preserves Windows Unicode/OneDrive paths. Git inspection suppresses
  optional index/fsmonitor writes to avoid watcher feedback.
- The + menu shows its cached agent list while refreshing the selected machine.
  Unmodified 1…9 launches an installed agent; Terminal/New workspace hints use
  effective configured shortcuts rather than hardcoded labels.

### Sidebar text size and panel controls

The **Settings → Sprig → Sidebar text size** control adjusts sidebar text
as a fraction of the terminal's configured font size, independently of global zoom. The default is **80%**
(previous compact text was about 67% with the nominal 15-unit terminal font).
The stepper changes it in five-percentage-point steps from 60% to 120%; Reset
returns it to 80%. Workspace rows and agent typography scale with it; the saved ratio
follows later terminal-size/zoom changes without changing those settings itself.
The sidebar footer now has only the Keys button; it no longer duplicates the
font-size controls.

Equivalent native mod commands:

```sh
herdr-app do rowan-spaces.font-ratio:100
herdr-app do rowan-spaces.font-smaller
herdr-app do rowan-spaces.font-larger
herdr-app do rowan-spaces.font-reset
herdr-app do rowan-agents.panel-toggle
herdr-app do rowan-agents.panel-expand
herdr-app do rowan-agents.panel-collapse
```

Preferences are persisted through Herdr shared state (`rowan.sidebar.fontRatio`,
`rowan.agents.collapsed`), not by changing terminal settings or writing layout state
files directly. Collapsing the panel does not stop or hide the agents from navigation.

### Ctrl+Space prefix

Herdr-app's native GPUI keymap accepts space-separated chords, not the TUI's
`prefix+...` keyword. The Rowan key overlay translates the configured Ctrl+Space:

| After Ctrl+Space | Action |
|---|---|
| `c`, `r`, `k` | New, rename, close tab |
| `v`, `h` | Split right, down |
| `Alt+arrow` | Focus adjacent pane |
| `Shift+C`, `Shift+R`, `Shift+K` | New, rename, close workspace |
| `s` | Ready workspaces/tabs in the current herd |
| `Shift+S` | Settings |
| `f`, `?` | Help |
| `d` | Detach this window; core terminals keep running |
| `Escape` | Cancel |

Standalone Ctrl+Space is consumed. With the Rowan native keyboard build, its
Escape continuation holds the real GPUI prefix until completion or cancellation;
a visible PREFIX indicator stays on while armed. Escape, unmatched continuation,
focus change and OS-window deactivation clear it. Ordinary unrelated chords retain
their native timeout. Terminal-specific overrides remain more specific than layout keys.

Direct **Alt+Left/Right** switches tabs; **Alt+1…9** selects a tab.
**Alt+Shift+Left/Right** reorders the exact live focused tab within its workspace,
with no action at an edge, stale focus, unavailable machine, or off-herd workspace.
**Ctrl+Alt+Up/Down** switches workspaces; **Ctrl+Alt+Left/Right** switches herds.

The centered **Keys** footer button (also available as `?` in the compact sidebar)
opens the searchable guide; sidebar text size lives in Settings → Sprig.
The guide resolves terminal > current layout > global bindings, labels mod-only
bindings, and searches readable action names as well as shortcut text.

The legacy compiler also routes reload, resize mode, custom shell/pane commands,
and worktree/Workthreads actions to their native/core implementations.
Dropped legacy annotation and sci-fi actions are ignored. Configuration edits
hot-reload normally.

### Clipboard shortcuts

Set `remote_image_paste = "Ctrl+V"` in the existing `[keys]` table of your
authored legacy profile and re-run `sprig/install.py --legacy-config <profile>`.
Use the frontend's profile, not another machine's clipboard or key configuration.
On Lappy, `~/.config/herdr-app/legacy-profile.toml` is the authored source; its
Ctrl+V assignment replaces the former Alt+V assignment without keeping an alias.

The configured action transfers clipboard images to remote terminals and pastes
frontend clipboard text there otherwise. Windows local text paste is terminal-side;
local Unix Ctrl+V remains the program's key. Ctrl+Shift+V supplies terminal-side
paste unless an explicit legacy shortcut already owns it. An imported custom
Alt+V binding is a profile choice, not a requirement for image paste.

Keyboard qualification on 2026-10-31 used the actual Ash-built native app on a
private Sway/XWayland display: Ctrl+Space held beyond one second; `f` and `?`
opened help; filtering, Escape/unmatched cancellation, OS deactivation without
focus loss, tab selection/reordering, workspace/pane navigation, footer discovery,
and detach without killing core terminals all ran through real input delivery.
No synthetic input was sent to the person's desktop.

Behavior checks:

```sh
node --experimental-vm-modules --test defaults/mods/rowan-spaces/navigation.test.mjs defaults/mods/rowan-agents/consumer.test.cjs defaults/mods/worktree/consumer.test.cjs
```

Rowan qualification on 2026-10-30: 22 behavior tests passed; all four mods have passed
native checks (the changed spaces/agents checked again after the controls update).
Real app commands exercised repository folding/navigation, machine membership,
empty-herd guards, exact selection restoration and stable labels after hot reload.
A fresh OMP published provider/model/context with zero model turns; measured cache
formatting and stale-data rejection were covered by isolated behavior tests.
The live app exercised panel expand/collapse, 95%/100%/80% ratio changes and saved
preferences surviving mod reload; main font/zoom/key/settings files stayed unchanged.
The existing OMP and shell PIDs survived unchanged. No Rust rebuild, legacy Herdr/Tern
cutover, fleet deployment, or model request was part of this sidebar installation.

To leave the sidebar immediately: switch to a previously installed personal layout
(or `herdr-app do layout.switch --name main` for the shipped layout).
For the exact prior Rowan appearance and keys, restore the files listed in the first
installation backup's manifest; keep backup originals until the result is verified.

## Gallery

See the [root README gallery](../README.md#gallery) for current Settings,
Workspace archive and Agents screenshots from Sprig.

[herdr.dev/layouts](https://herdr.dev/layouts/) indexes layouts and moderates
screenshots. [The upstream Square Dracula repository](https://github.com/kyle-avrett/herdr-square-dracula)
keeps the gallery recipe, screenshot, `layouts/` and `mods/` for the layout
Sprig's appearance derives from. Sprig itself is not a gallery entry: it is a
frontend whose default layout is `rowan-terminal`.

## Attribution

The appearance derives from the mods [Herdr](https://github.com/herdrdev/herdr-app)
ships and from [Square Dracula](https://github.com/kyle-avrett/herdr-square-dracula),
under the [Apache-2.0 license](LICENSE). [NOTICE](NOTICE) records the changes and
the Lucide and Feather icon licenses, and `upstreams.json` pins every imported
revision. Program icons and the Herdr brand image are supplied by your Herdr
installation, not copied into this repository.
