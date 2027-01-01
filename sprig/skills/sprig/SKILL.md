---
name: sprig
description: Route Sprig desktop, terminal, workthread, and companion MCP tasks to the right manual or reference. Use when working with Sprig (herdr-app), herdr-core (hc), Sprig mods/layouts/keys, herdr-workthreads, or optional MCP servers available alongside Sprig.
---

# Sprig

Sprig packages the native desktop app (`herdr-app`), persistent terminal core (`hc`), customization runtime, and companion docs. Load only the manual or reference that matches the task.

## Route the request

- **Drive the window** (spaces, tabs, panes, layouts, mods, overlays, status, screenshots, checking a mod): run `herdr-app --skill`.
- **Run or coordinate terminals and agents** (start, read, wait, message, machines, templates): run `hc --skill`.
- **Manage multi-repo workthreads** (`herdr-workthreads` lifecycle, PR checks, closing vs. removing): read `plugin_runtimes/workthreads/skills/herdr-workthreads/SKILL.md` under `HERDR_APP_HOME` (default `~/.config/herdr-app`).
- **Register or inspect optional MCP servers** available alongside Sprig: read [MCP servers](references/mcps.md). Sprig does not auto-modify agent MCP configs; register an MCP only when the user asks.
- **Companion standalone skills** (for example `artifact-server`, when installed) are linked directly as sibling directories in `~/.agents/skills/` so agents can discover them on their own.

## Core guardrails

- Do not launch bare `herdr-app` inside an agent/tool session (it inherits session lifetime and gets `SIGHUP` when the session ends; Sprig refuses bare launches when tool-session markers are inherited). Ask the user to open Sprig from the desktop launcher, or use the detached service command documented in `herdr-app --skill`.
- Do not stop, signal, or restart the user's running `herdr-app` or `herdr-core` unless explicitly asked.
- Inspect live state with `herdr-app ls`, `herdr-app status`, and `hc ls` rather than guessing IDs.
