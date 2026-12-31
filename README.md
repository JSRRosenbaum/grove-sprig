# Sprig

Grove's terminal-first Herdr interface: compact herd/workspace navigation,
independent windows, readable terminal styling, and native prefix/help feedback.

**Canonical source: [JSRRosenbaum/grove-sprig](https://github.com/JSRRosenbaum/grove-sprig), branch `main`.**
This unofficial project consolidates our app and layout forks, retaining both
histories. The app lives at the root; its customization bundle lives in
[`sprig/`](sprig/README.md). No second customization checkout is needed.

Based on [Herdr app](https://github.com/herdrdev/herdr-app) and
[Kyle Avrett's Square Dracula](https://github.com/kyle-avrett/herdr-square-dracula).
This is not an official Herdr release. Existing executable/configuration names
(`herdr-app`, `rowan-terminal`, `rowan-*`) remain stable to preserve installed state.
See [provenance and upstream status](docs/sprig.md) for exact imported revisions,
license attribution, upgrade boundaries, and verification.

## Multiple windows

Launch `herdr-app` again to open another independent window. All windows use the
same configuration, layouts, mods and running herdr-core terminals. Opening a
window does not start another copy of an agent. Closing a window leaves those
terminals running.

Each window independently selects its workspace, tab and terminal pane, and keeps
its own live terminal scroll position. They are not mirrors of one viewport.
Each has a locked numeric slot and its own zoom, sidebar/mod state,
layout clicks, floating panels and saved placement. Slot 1 preserves the
existing state paths; later slots persist under `views/<id>/` and reuse their
own state when reopened. New slot directories are created automatically on
Windows too; they do not need to exist before launching another window. New
slots initially copy the first window's saved JSON view state, not its
configuration. Configuration edits are shared and hot-reload in all windows.
Spaces, tabs and splits remain shared core structure.
One window owns automatic alert sounds at a time.
Agent pins and seen status are shared through the core with other windows and
clients; workspace, pane focus, zoom and other view choices remain window-local.

Zoom shortcuts save `window.zoom` in that slot's `shared.json`; they do not
overwrite `settings.json`. The latter's `zoom` remains the initial default for
a window without an override.

```sh
herdr-app windows
herdr-app --window 2 status
herdr-app --window 2 ls
herdr-app --window 2 do space.select --id <space-id>
herdr-app --window 2 shot /tmp/herdr-window-2.png
```

Without `--window`, CLI requests use the only live window or the uniquely active
one. If several windows are open and none is uniquely active, the request fails
and asks for a target; it never guesses which window to change. An unavailable
explicit target fails without falling back to another window.

## Install or update Sprig customizations

Use the Sprig app build for independent windows and the native prefix/help patches.
An official Herdr installer does **not** install those patches. Sprig does not
publish release binaries or enable automatic upstream releases.

```sh
git clone --recurse-submodules https://github.com/JSRRosenbaum/grove-sprig.git
cd grove-sprig
python3 sprig/install.py
herdr-app do layout.switch --name rowan-terminal
```

The installer installs the complete mod dependency set, layout, theme, OMP display
companion and the effective legacy key profile. **Legacy keys replace global and
terminal captures**, rather than merging newer shortcuts that would steal program
input. Existing key files are backed up. Settings, machine connections, running
terminals and unrelated extensions are preserved.
Updates use the same command after `git pull --ff-only`. Owned stale files are removed.

Existing files are backed up under
`~/.local/state/herdr-app/rowan-sidebar-backup-*`. Installation validates all
assets before replacing files, refuses symlinks below installation roots, and
pre-stages rollback copies before changing live data. This is rollback for caught
I/O errors, not a crash/power-loss transaction; do not edit the same files concurrently.
The installer does not switch layouts, restart apps/cores, migrate sessions, or
copy credentials. Target an explicit window when more than one is open.

```sh
python3 sprig/install.py --app-home /path/to/app-config \
  --agent-home /path/to/omp-agent --backup-home /path/to/new-backup-directory
```

Pass `--legacy-config /path/to/old/config.toml` to select the original local
profile explicitly. Repeat `--legacy-machine-config NAME=/path/to/config.toml`
for connected servers. By default the frontend keeps its original normal keys,
prefix and prompts while custom commands come from the selected source. Use
`--legacy-key-source server` for the old explicit server-keymap policy.
Unknown servers get frontend normal keys, never local plugin commands.
`legacy-keys.json` stores compiled metadata, not the original configuration paths.

`HERDR_APP_HOME` and `PI_CODING_AGENT_DIR` select alternate default roots.
The detailed [customization guide](sprig/README.md) describes navigation and keys.

## Find your work

A **space** holds work on one machine, usually in one repo. Each space has **tabs**. Split a tab into **panes** to put terminals or mod panels beside each other.

An unnamed space follows its first terminal's folder. Name a space or tab when you want a label that stays.
New tabs start in the focused terminal's folder.

The agents sidebar brings agents from your spaces into one list, including workers started by another agent.
Agents that report status show as:

- **Working:** still busy.
- **Blocked:** waiting for you.
- **Done:** finished while you were looking elsewhere.
- **Idle:** not working, or a finished agent you have looked at.

Click an agent to see it. A worker without a pane opens in **peek**, over your tab. Keep it as a tab if you want it beside your other work.
Ctrl-click a live terminal address in terminal text to peek at it; use Cmd-click on macOS.
An address such as `t7` means a terminal on the same machine as the terminal showing it. `vps/t7` names one on another machine.

The window arranges terminals. The core runs them.
Closing the window leaves them running; closing a pane or tab ends its terminals.
After a reboot or core crash, kept panes get fresh shells in their last folders, not their old programs.

## Work on another machine

Add an SSH machine from Settings → Machines or the sidebar's Add machine action.
Pick a host from your SSH config or type how SSH reaches it.
Spaces on that machine run their terminals there, not on your computer.

Each machine keeps its spaces, tabs and splits in its core. Connected screens share that structure and the live terminals, but keep their own focus and zoom.
Remote work keeps running when your local window closes or your laptop sleeps, as long as the remote machine and core stay up.

## Make it yours

Open the command palette to find an action by name, or open Settings to change fonts, colors, sounds and other preferences.
The built-in layouts include Herdr, Terminals and Herdr 98.
A **layout** arranges the window. **Mods** are small JavaScript programs that draw its panels, menus and dialogs.

Duplicate a shipped layout or mod before changing its structure or code. Your copies stay yours; Herdr updates the shipped ones on start.
Save a personal layout, mod or key file and the window reloads it.
A broken edit keeps the last good version and reports the error.

The legacy profile's help key opens its searchable key guide. Newer global
shortcuts, including Ctrl+Shift+P, are not reserved in that profile. Other layouts
use `keys.json`; see [the keys section](defaults/AGENTS.md#keys-keysjson).
Sprig shows a window-local **PREFIX** bar along the bottom of the main
content, left-aligned after the visible sidebar and tracking its measured edge
when resized. It never covers the sidebar. Cancellation/help hints come from
GPUI's actual pending keymap.
App chords with an applicable Escape continuation stay armed until the next key
or cancellation; ordinary chords keep their normal timeout. The searchable key
guide shows active-layout/terminal precedence and readable action names.

[Layouts and mods](docs/mods.md) · [Commands](docs/commands.md)

## Updates and privacy

Installed releases check for updates in the background and download a new app beside the running one. It takes over when you quit and reopen, or choose the update action. Your terminals keep running in the core.
Settings → Updates shows what is available. What's New opens after an update; you can open it again from the command palette.
Builds from source do not update themselves.

Usage telemetry is on by default in releases. Turn it off in Settings → Privacy.
Mods are trusted code, not sandboxed extensions. Read [security and privacy](docs/security.md) before installing someone else's mod.

## For agents

```sh
herdr-app --skill
```

This prints the agent guide for driving the window. The herdr-core skill points agents here.
Use herdr-core for running and coordinating programs; use the app to change what you see.

```sh
herdr-app ls
herdr-app status
herdr-app commands
```

The first two inspect the open window. The command list also works without one.
See the [command reference](docs/commands.md) for arguments.

## Build from source

For bugs, mod API requests and code contributions, see [Contributing](CONTRIBUTING.md).

Clone this repo with its submodules. Use Rust 1.95.0 and Zig 0.16.0, the versions used in [CI](.github/workflows/ci.yml).
Linux needs the development packages listed in that workflow.

```sh
git clone --recurse-submodules https://github.com/JSRRosenbaum/grove-sprig.git
cd grove-sprig
just build
just test
just install
```

Install [just](https://github.com/casey/just) to use these recipes.
The platform installer builds a release and adds the app to your desktop.
On Linux it links to this checkout, so keep the checkout in place.
Quit and reopen Herdr to use the new build.

Build on **Ash**, not the live Rowan workstation. For deployment, transfer the
verified executable deliberately; do not restart another person's window or core.
`just test-sprig` runs the Python installer and Node consumer behavior suites;
`just test` includes them plus the existing Bun and Rust suites. Python 3.9+
and a current Node.js are required for customization checks.

Documentation checks also need [Bun](https://bun.sh): `just docs-check` checks generated pages and CLI examples; `just docs-generate` refreshes the reference pages.

To investigate responsiveness on Windows, Linux or macOS, keep the actual whole
OMP workload as the primary reproduction. The benchmark's Python workloads and
tiny echo terminal are controlled comparisons, not substitutes for it:

```sh
python scripts/bench.py --bin <app-executable> --set spinners --seconds 20 --events
python scripts/bench.py --bin <app-executable> --interactions --only typing --layout terminals --remote-target <ssh-alias> --wait-for-driver --driver-timeout 180
python scripts/bench.py --bin <app-executable> --interactions --only tab-first-view-in-window --window-count 2 --wait-for-driver --driver-timeout 180
```

The first command captures aggregate native events and per-view summaries;
`--only spinners` selects the quiet spinner scenario. The second measures local
and remote idle/busy typing controls using one SSH host or config alias per run
(use an alias for a custom port). The third selects a first view in a second
window: its cache status is unknown, not proof of a fully cold run. The runner
requires `hc` on PATH and uses its invoking Python; the remote fixture also
requires Python and an accessible remote `hc`. Rust CLI output is decoded as
UTF-8, including on Windows with a legacy locale. From Git Bash or MSYS, use
`--remote-python python3` instead of an absolute Unix path such as
`/usr/bin/python3`, which may be rewritten to a local Git path. The runner
creates a unique local app home, XDG state/config and core session, and a unique remote session when
requested, then cleans up its own processes and sessions. It prints the
artifact folder. `--app-template <app-home>` optionally stages visual and key
files transiently and retains a hash manifest, not the files; per-mod persisted
state and real workspace data are not copied.

For each controlled phase, inspect the artifact folder's `phase.json`, foreground
the indicated isolated window and write `{"scenario": "<name>", "action":
"start"}` to its `phase-control.json` before the timeout. Follow the prompt:
for typing, enter harmless ASCII in the focused fixture without pasting or
private text. Window-scoped synthetic key driving can be used as a separately
recorded control; the manual-driver source is not attested by the benchmark.
Keep the display awake and windows visible and unminimized. On Windows, run in
the active, unlocked interactive console session, not SSH Session 0. Before
starting an isolated core or app, and at phase boundaries, the runner requires
an active console session with matching standard user input and thread desktops.
A locked or secure desktop blocks GUI qualification; inaccessible or unknown
desktop state is unverified and also blocks it. Boundary spot checks cannot
prove that the session stayed unlocked between observations.
`python scripts/bench.py --desktop-check` reports this read-only check as JSON
without starting an app or core; an unqualified or unverified desktop exits
nonzero.
For interleaved A/B comparisons hold executable/source variant, power, layout,
geometry, selected view, activity and foreground state constant; inactive
windows may draw less. Windows window observations separately record geometric
visibility, OS foreground activity and display Hz, not continuous focus,
occlusion, presentation or desktop qualification.
Changes in sampled native bounds qualify movement or resize only; rectangle
sampling does not measure input or presentation latency. Bounds are screen
coordinates subject to DPI virtualization and window borders.

On Windows, native move and resize loops own the message pump. GPUI
services foreground tasks in bounded timer batches, executing a queued task
before checking the time budget so work still progresses. It yields to native
pointer input and window updates rather than draining an unbounded task queue.

CPU 100% means one core. Draws are window render calls; JS view timers measure
elapsed wall time, not CPU, and render-to-paint stops before scene finalization,
backend drawing, uploads and GPU presentation. The per-render `window_active`
value is GPUI's cached activity, not OS foreground state; `by_activity` groups
are `gpui_active`, `gpui_inactive` and `unknown`, including unknown when a
host sample lacks activity. Script-view summaries
separate engine closure success, error and unknown; legacy unknown is not
success, and success does not prove snapshot correctness or GPU presentation.
Summaries identify `window_id`/`view_id` and, for input, `terminal_view_id`,
address metadata and `input_kind`. Compare all observations and cancelled,
unresolved or dropped events with the conditional completed observed-focus
cohort; GPUI can coalesce focus-out A→B→A, so it does not prove continuous
focus. The OS key queue is unmeasured.

Native phase summaries use complete JSONL lines in the byte range
`[event_offset, event_end_offset)`, plus preceding static view, terminal and
host-function labels and capability markers, not earlier timing samples.
The end offset is captured after desktop and CPU sampling and a further 250 ms
asynchronous writer drain, before scanning the file. Consequently the interval
may include writes outside the measured time; it is not filtered by native
timestamps. Later appends cannot extend the summary. Incomplete lines remain
outside the snapshot.

Per-render host API argument, native and result stages report synchronous wall
time totals and actual stage-attempt counts, with static one-time labels rather than
private data. Nested calls and stages can overlap: do not add their totals as
exclusive CPU time or interpret per-render distributions as per-call percentiles.
Later asynchronous completion is not measured.

The local writer boundary ends when pipe writes are accepted, not when the core
or remote acknowledges them. Reader-to-UI starts at a complete frame, not
physical wire receipt, and includes routing, channel and scheduling time.
Receipt at or after enqueue-attempt start excludes already queued old output,
but the next data is still not guaranteed to be an echo. UI-ingest-to-CPU-paint
uses paired timestamps from the same interaction, not subtraction of p95s.
For keyboard and paste paint samples, `native.input_paint_freshness.by_window`
reports `fresh_vt_update_required` only when the capability marker is observed
for that window; absent, dropped or unattributed markers leave it `unverified`.
One window's marker does not establish freshness for another.
Earlier V3 samples may use cached VT frames. Freshness also applies to the
paired UI-ingest-to-paint metric, but proves neither echo nor presentation;
forwarded scroll has a separate paint stage.

Scroll and selection measurements track gesture state versions or a fresh VT
update through affected-terminal CPU paint. They distinguish coalesced newer
states, no-ops and censored observations; even matching versions do not prove
the original pixels were painted. Paste and forwarded-scroll DATA chains are
observational and do not guarantee an echo.

Missing metrics are NA/null, not zero. Native counters do not measure GPU or
physical input-to-screen latency. Use PresentMon or a short, bounded WPR trace
as separate presentation evidence; unsupported input fields remain NA and
cannot establish input-to-screen latency.

For Windows CPU/ETW profiling, build the release-equivalent `profiling` Cargo
profile on Ash (it inherits release with `debug = 2` and `strip = false`) and
use the matching app PDB GUID. For WPR, use a short Light memory plus
GPU/desktop/network capture (for example, 20 seconds), stop only your own
trace, and skip PdbGen to avoid a long NGEN merge.

`python scripts/bench_compare.py ghostty --root <artifact folder>` reuses a run’s fake agent for the macOS comparison. Benchmark checks: `python -m unittest discover -s scripts -p test_bench.py`.
