// Modified from Herdr 0.1.7 for Square Dracula.
// Upstream: https://github.com/herdrdev/herdr-app (Apache-2.0).

import { View, div, svg } from "gpui-kit";
import { v_flex, h_flex } from "gpui-base";
import { spaces, machines, panes, agents, run, openOverlay, exec, hc, readDocument, writeDocument, theme, shared, setShared, watchFolder, window, focused, nextCommand, settings, keys, appHome } from "herdr";

// Where a space is now: its first terminal's live folder, else where it was made.
// `ps`: panes(), read once by the caller (each read copies every pane).
function place(s, ps) {
  const tabs = new Set((s.tabs ?? []).map((c) => c.id));
  return ps.find((p) => tabs.has(p.tab) && p.cwd)?.cwd || s.folder;
}
const where = (s, ps) => JSON.stringify([s.machine ?? null, place(s, ps)]);
const base = (path) => path.replace(/\/+$/, "").split("/").pop();
const PLACEHOLDER_TITLES = new Set(["", "tmp", "temp", "home", "~", "/", "workspace", "untitled", "new space", "scratch", "scratchpad"]);
const TERMINAL_LIKE_NAME = /^(?:[A-Za-z0-9_-]+\/)?t(?=[0-9a-z]*[0-9])[0-9a-z]+$/;
const SPACE_ID_NAME = /^sp[0-9a-f]{16,}$/i;
const TITLE_PREFIX = /^([A-Z0-9][A-Z0-9._-]{1,15})\s*:\s*(.*)$/;
const TITLE_STOP = new Set(["The", "This", "That", "There", "Fix", "Add", "Update", "Restore", "Review", "Check", "Inspect", "Plan", "Implement", "Investigate", "Document", "Assess"]);
const rawAgentTitle = (agent) => {
  let s = String(agent?.title ?? "").trim().replace(/\s+/g, " ");
  return s.replace(/^π\s*[:>]\s*/u, "").replace(/^[^\p{L}\p{N}[(]+/u, "").trim();
};
const shortenTitle = (s, max = 28) => {
  const chars = [...s];
  if (chars.length <= max) return s;
  const prefix = chars.slice(0, max - 1).join("");
  const cut = prefix.lastIndexOf(" ");
  return `${(cut >= 12 ? prefix.slice(0, cut) : prefix).trimEnd()}…`;
};
const cleanWord = (word) => word.replace(/^[("'`]+|[),.;:!?…"'`]+$/g, "");
const isProperWord = (word) => /^[A-Z][A-Za-z0-9#+.-]*$/.test(word) && !TITLE_STOP.has(word);
const compactAgentTitle = (raw) => {
  const match = raw.match(TITLE_PREFIX);
  if (!match) return shortenTitle(raw);
  const [, tag, rest] = match;
  const words = rest.split(/\s+/).filter(Boolean);
  const proper = [];
  for (let i = 1; i < words.length; i++) {
    const word = cleanWord(words[i]);
    if (isProperWord(word)) proper.push(word);
  }
  const unique = [...new Set(proper)];
  if (unique.length === 1) return unique[0];
  // Two adjacent proper names ("Claude Code", "PA Titans") name the task
  // better than an opaque tag; connector-separated pairs ("Risk of Rain")
  // keep the tag so they are not reduced to "Risk Rain".
  for (let i = 1; i + 1 < words.length; i++) {
    const a = cleanWord(words[i]), b = cleanWord(words[i + 1]);
    if (isProperWord(a) && isProperWord(b)) return `${a} ${b}`;
  }
  return tag;
};
const autoName = (space, list = []) => {
  const raw = String(space?.name ?? "").trim();
  const lower = raw.toLowerCase();
  if (!space?.named) return PLACEHOLDER_TITLES.has(lower) || TERMINAL_LIKE_NAME.test(raw) || SPACE_ID_NAME.test(raw);
  const folder = base(String(space.folder ?? "").replace(/[\\/]+$/, "")).toLowerCase();
  if (PLACEHOLDER_TITLES.has(lower) && (lower === folder || ["~", "/"].includes(lower))) return true;
  if (TERMINAL_LIKE_NAME.test(raw) || SPACE_ID_NAME.test(raw)) return true;
  return list.some((a) => a.space === space.id && (a.address === raw || a.address?.endsWith(`/${raw}`)));
};
const agentTag = (agent) => rawAgentTitle(agent).match(TITLE_PREFIX)?.[1] ?? "";
const autoTitleSource = (space, list = []) =>
  autoName(space, list) || list.some((a) => a.space === space.id && (
    rawAgentTitle(a) === String(space?.name ?? "").trim() || agentTag(a) === String(space?.name ?? "").trim()
  ));

/** Turn an agent's terminal title into a space title, dropping its icon and generic prefixes. */
export function cleanAgentSpaceTitle(agent) {
  const raw = rawAgentTitle(agent);
  if (!raw) return "";
  const s = compactAgentTitle(raw);
  if (!s || PLACEHOLDER_TITLES.has(s.toLowerCase()) || TERMINAL_LIKE_NAME.test(s) || SPACE_ID_NAME.test(s)) return "";
  if (/^([~/]|[A-Za-z]:\\)/.test(s) || /^\d+$/.test(s)) return "";
  const program = agent?.program?.name ?? "";
  return program && s.toLowerCase() === program.toLowerCase() ? "" : s;
}

/** An automatic title for an unnamed space whose folder name is only a placeholder such as `tmp`. */
export function autoSpaceTitle(space, list = []) {
  if (!space || !autoTitleSource(space, list)) return "";
  const mine = list.filter((a) => a.space === space.id);
  const current = String(space.name ?? "").trim().toLowerCase();
  for (const a of [...mine.filter((a) => a.focused), ...mine.filter((a) => !a.focused)]) {
    const title = cleanAgentSpaceTitle(a);
    if (title && title.toLowerCase() !== current) return title;
  }
  return "";
}
// Changes made outside Herdr (an editor's save, a commit in another app): looked
// for this often, in repos the list shows, while the window is in front.
const FALLBACK = 60000;

// A space speaks up only when something in it needs you.
export function glyph(status) {
  return status === "idle" ? "○" : status === "blocked" || status === "done" || status === "working" ? "●" : "·";
}

export function tone(t, status) {
  return t[status] ?? t.unknown;
}

/// Machine headings use an R/A/G status color: ready is green, loading or
/// reconnecting is amber, and offline is a dark tone by default.
export function machineTone(t, layout, state, busy = false, dimOffline = true) {
  if (layout === "ready") return t.idle;
  if (layout === "loading" || busy || state === "connecting" || state === "reconnecting") return t.working;
  return dimOffline ? (t.offline ?? t.border ?? t.dim ?? t.unknown) : t.blocked;
}

export default class Spaces extends View {
  init(_props, cx) {
    this.git = {}; this.checked = {}; this.unsure = new Set(); this.pending = new Set(); this.inFlight = new Set(); this.gitMachine = {}; this.ids = {};
    this.hierarchy = new Map(); this.verified = new Map(); this.gitRevision = 0;
    this.busy = {}; this.ready = {}; this.at = {}; this.watching = new Set();
    this.shown = new Set(spaces().map(s => s.id)); this.born = {}; this.machines = [];
    this.autoTitlePending = new Map();
    this.tagChecked = false; this.tagCheckAt = Date.now();
    this.handle = cx.focus_handle();
    this.reconnecting = JSON.parse(localStorage.getItem("machines.reconnecting") ?? "{}");
    for (const state of Object.values(this.reconnecting)) state.busy = false;
    this.folded = new Set(JSON.parse(localStorage.getItem("machines.folded") ?? "[]"));
    this.repoFolded = new Set(JSON.parse(localStorage.getItem("repos.folded") ?? "[]"));
    this.state = JSON.parse(localStorage.getItem("rowan.state") ?? "null") || {
      herds: [{id: 0, members: ["@local"], last: null}], active: 0, labels: {}, nextLabel: 1
    };
    this.state.profiles ??= {};
    this.pruneEmptyHerds(null, this.state.active);
    this.menuMachine = null; this.selecting = null; this.scopeJson = "";
    this.autoInstallHooks(cx);
    this.refreshMachines(cx);
    cx.timer.every(15000, cx => this.refreshMachines(cx));
    cx.timer.every(250, cx => this.checkNew(cx));
    cx.spawn(async cx => { for (;;) { const command = await nextCommand(); this.command(command, cx); cx.notify(); } });
  }
  save() { localStorage.setItem("rowan.state", JSON.stringify(this.state)); }
  herd() { return this.state.herds.find(h => h.id === this.state.active) || this.state.herds[0]; }
  pruneEmptyHerds(preferId = null, keepId = null) {
    const kept = this.state.herds.filter(h => h.members.length > 0 || h.id === keepId);
    if (!kept.length) kept.push({id: 0, members: [], last: null, sectionOrder: true});
    this.state.herds = kept;
    if (!this.state.herds.some(h => h.id === this.state.active)) {
      const preferred = preferId != null ? this.state.herds.find(h => h.id === preferId) : null;
      this.state.active = (preferred ?? this.state.herds[0]).id;
    }
  }
  machineKey(machine) {
    if (machine == null) return "@local";
    const current = this.machines.find(m => m.name === machine && m.id);
    if (current) return `id:${current.id}`;
    const found = Object.entries(this.state.profiles).find(([, name]) => name === machine);
    return found ? found[0] : `name:${machine}`;
  }
  // The token a machine's discovered facts are filed under. Learning a machine's
  // id is the same machine: what was already found for it is relabelled, not
  // thrown away, so a machine list arriving late cannot dissolve the groups the
  // person arranged. A machine that changes id is a different machine, and its
  // facts go.
  identity(on) {
    const key = this.machineKey(on);
    const seen = this.ids[on ?? ""];
    if (!key.startsWith("id:")) {
      this.ids[on ?? ""] = seen && seen.startsWith("id:") ? seen : key;
      return this.ids[on ?? ""];
    }
    this.ids[on ?? ""] = key;
    if (seen && !seen.startsWith("id:")) {
      for (const k of Object.keys(this.gitMachine)) if (JSON.parse(k)[0] === (on ?? null)) this.gitMachine[k] = key;
      const slot = this.hierarchy.get(on ?? null);
      if (slot && slot.identity === seen) slot.identity = key;
    }
    return key;
  }
  machineName(key) { return key === "@local" ? null : this.state.profiles[key] ?? key.slice(5); }
  spaceKey(s) {
    const prefix = s.machine ? `${s.machine}/` : "";
    const localId = prefix && s.id.startsWith(prefix) ? s.id.slice(prefix.length) : s.id;
    return JSON.stringify([this.machineKey(s.machine), localId]);
  }
  inventory(sp) {
    let changed = false;
    for (const m of this.machines) {
      if (!m.id || !m.name) continue;
      const id = `id:${m.id}`, old = `name:${m.name}`;
      const replaced = Object.entries(this.state.profiles).find(([key, name]) =>
        key !== id && name === m.name && !this.machines.some(other => `id:${other.id}` === key))?.[0];
      if (replaced) {
        for (const herd of this.state.herds)
          herd.members = [...new Set(herd.members.map(key => key === replaced ? id : key))];
        for (const [key, value] of Object.entries(this.state.labels)) {
          const parts = JSON.parse(key);
          if (parts[0] !== replaced) continue;
          this.state.labels[JSON.stringify([id, parts[1]])] ??= value;
          delete this.state.labels[key];
        }
        delete this.state.profiles[replaced];
        changed = true;
      }
      const previous = this.state.profiles[id];
      if (previous && previous !== m.name) {
        const prefix = `${previous}/`, replacement = `${m.name}/`;
        const renamed = value => typeof value === "string" && value.startsWith(prefix)
          ? replacement + value.slice(prefix.length) : value;
        for (const h of this.state.herds) {
          if (!h.members.includes(id) || !h.last?.space?.startsWith(prefix)) continue;
          h.last = {space: renamed(h.last.space), tab: renamed(h.last.tab), pane: renamed(h.last.pane)};
        }
        if (this.folded.delete(previous)) {
          this.folded.add(m.name);
          localStorage.setItem("machines.folded", JSON.stringify([...this.folded]));
        }
        let repoChanged = false;
        for (const repo of [...this.repoFolded]) {
          const parts = JSON.parse(repo);
          if (parts[0] !== previous) continue;
          this.repoFolded.delete(repo); this.repoFolded.add(JSON.stringify([m.name, parts[1]]));
          repoChanged = true;
        }
        if (repoChanged) localStorage.setItem("repos.folded", JSON.stringify([...this.repoFolded]));
        this.selecting = null;
      }
      if (previous !== m.name) { this.state.profiles[id] = m.name; changed = true; }
      for (const h of this.state.herds) {
        const i = h.members.indexOf(old);
        if (i >= 0) { h.members[i] = id; changed = true; }
      }
      for (const [key, value] of Object.entries(this.state.labels)) {
        const parts = JSON.parse(key);
        if (parts[0] === old) { this.state.labels[JSON.stringify([id, parts[1]])] = value; delete this.state.labels[key]; changed = true; }
      }
    }
    const keys = new Set(["@local", ...this.machines.map(m => this.machineKey(m.name)), ...machines().map(m => this.machineKey(m.name)), ...Object.keys(this.reconnecting).map(name => this.machineKey(name)), ...sp.map(s => this.machineKey(s.machine))]);
    for (const key of keys) if (!this.state.herds.some(h => h.members.includes(key))) { this.state.herds[0].members.push(key); changed = true; }
    for (const h of this.state.herds) if (!h.sectionOrder) {
      h.members.sort((a,b) => a === "@local" ? -1 : b === "@local" ? 1 : this.machineName(a).localeCompare(this.machineName(b)));
      h.sectionOrder = true; changed = true;
    }
    for (const s of sp) {
      const key = this.spaceKey(s);
      if (!this.state.labels[key]) { this.state.labels[key] = `w${(this.state.nextLabel++).toString(36).toUpperCase()}`; changed = true; }
    }
    if (changed) this.save();
  }
  label(s) { return this.state.labels[this.spaceKey(s)]; }
  remember(sp, ps) {
    const f = focused(), h = this.herd();
    if (this.selecting) {
      if (f?.space === this.selecting.space && (!this.selecting.tab || f.tab === this.selecting.tab) && (!this.selecting.pane || f.pane === this.selecting.pane)) this.selecting = null;
      else if (Date.now() < this.selecting.until && sp.some(s => s.id === this.selecting.space)) return;
      else this.selecting = null;
    }
    const s = sp.find(s => s.id === f?.space && h.members.includes(this.machineKey(s.machine)));
    if (!s || !s.tabs.some(t => t.id === f.tab)) return;
    const pane = ps.some(p => p.tab === f.tab && p.pane === f.pane) ? f.pane : null;
    const last = {space: s.id, tab: f.tab, pane};
    if (JSON.stringify(h.last) !== JSON.stringify(last)) { h.last = last; this.save(); }
  }
  select(s, last) {
    if (!s || !this.herd().members.includes(this.machineKey(s.machine))) return;
    if (machines().find(m => m.name === s.machine)?.layout !== "ready") return;
    const tab = last && s.tabs.find(t => t.id === last.tab);
    const pane = tab && panes().find(p => p.tab === tab.id && p.pane === last.pane);
    this.selecting = {space: s.id, tab: tab?.id || null, pane: pane?.pane || null, until: Date.now() + 1500};
    run("space.select", {id: s.id});
    if (tab) run("tab.select", {id: tab.id});
    if (pane) run("pane.focus", {pane: pane.pane});
  }
  switchHerd(id) {
    const target = this.state.herds.find(h => h.id === id);
    if (!target || id === this.state.active) return;
    this.remember(spaces(), panes()); this.selecting = null;
    this.drag = null; this.machineDrag = null;
    this.state.active = id; this.menuMachine = null;
    this.pruneEmptyHerds(id, id);
    this.save();
    const available = spaces().filter(s => target.members.includes(this.machineKey(s.machine)) &&
      machines().some(m => m.name === s.machine && m.layout === "ready"));
    const remembered = available.find(s => s.id === target.last?.space);
    const first = this.ordered().map(r => r.w).find(s => available.some(a => a.id === s.id)) ?? available[0];
    if (remembered) this.select(remembered, target.last);
    else if (first) this.select(first, null);
  }
  command(c, cx) {
    if (c.startsWith("remove-machine:")) {
      const [, encoded, countText, confirmed] = c.split(":");
      let machine;
      try { machine = decodeURIComponent(encoded); } catch { return; }
      if (!machine) return;
      if (confirmed === "run") { this.removeMachine(machine, cx); return; }
      const count = Number(countText);
      if (count > 0) {
        openOverlay({mod: "confirm", kind: "dialog", props: {
          title: `Remove ${machine}?`,
          detail: `${count} visible space${count === 1 ? "" : "s"} will no longer appear in this registry. Its running terminals keep running there and are only forgotten here.`,
          command: {name: `rowan-spaces.remove-machine:${encodeURIComponent(machine)}:0:run`} }});
        return;
      }
      this.removeMachine(machine, cx);
      return;
    }
    const h = this.herd(), all = this.state.herds, at = all.indexOf(h);
    if (c === "prefix-cancel") return;
    const worktree = /^worktree-(new|open|remove)(?::(.+))?$/.exec(c);
    if (worktree) {
      let target = focused()?.space;
      if (worktree[2]) { try { target = decodeURIComponent(worktree[2]); } catch { return; } }
      const current = spaces().find(s => s.id === target && h.members.includes(this.machineKey(s.machine)));
      if (!current || !machines().some(m => m.name === current.machine && m.layout === "ready")) return;
      const action = worktree[1];
      const folder = (focused()?.space === current.id && focused()?.cwd) || place(current, panes());
      openOverlay({mod: "worktree", kind: "dialog", frame: "none",
        ...(action === "open" ? {width: 560, height: 480} : {width: 460, height: 280}),
        props: {space: current.id, machine: current.machine, folder, action}});
      return;
    }
    if (c === "focus") {
      this.cursor = focused()?.space;
      this.handle.focus();
      return;
    }
    if (c.startsWith("machine-reconnect:")) {
      let name; try { name = decodeURIComponent(c.slice(18)); } catch { return; }
      const machine = this.machines.find(m => m.name === name) ?? this.reconnecting[name]?.machine;
      if (cx && machine && h.members.includes(this.machineKey(name))) this.reconnect(machine, cx);
      return;
    }
    if (c === "font-smaller") { this.setFontRatio(this.fontMetrics().ratio * 100 - 5); return; }
    if (c === "font-larger") { this.setFontRatio(this.fontMetrics().ratio * 100 + 5); return; }
    if (c === "font-reset") { this.setFontRatio(80); return; }
    if (/^font-ratio:\d+(?:\.\d+)?$/.test(c)) { this.setFontRatio(Number(c.slice(11))); return; }
    if (c === "inspect") setShared("rowan.sidebar.inspect", {state: this.state, order: this.ordered().map(r => r.w.id), repos: this.ordered().filter(r => r.g).map(r => r.g.repo), hierarchy: [...this.hierarchy.values()].map(s => ({machine: s.on, identity: s.identity, attempted: s.attempted, busy: s.busy, error: s.error}))});
    else if (c.startsWith("active:")) this.activeCommand(c.slice(7));
    else if (c === "herd-add") this.addHerd();
    else if (/^herd-select:\d+$/.test(c)) this.switchHerd(Number(c.slice(12)));
    else if (c.startsWith("machine-reorder:")) {
      const match = /^machine-reorder:([^:]+):(up|down)$/.exec(c);
      if (match) {
        let name; try { name = decodeURIComponent(match[1]); } catch { return; }
        this.shiftMachine(this.profileKey(name), match[2] === "up" ? -1 : 1);
      }
    } else if (c.startsWith("machine-move:")) {
      const match = /^machine-move:([^:]+):(\d+)$/.exec(c);
      if (match) {
        let name; try { name = decodeURIComponent(match[1]); } catch { return; }
        const key = this.profileKey(name), target = all.find(x => x.id === Number(match[2]));
        if (target && all.some(x => x.members.includes(key))) this.moveMachine(key, target);
      }
    } else if (c.startsWith("machine-toggle:")) {
      let name; try { name = decodeURIComponent(c.slice(15)); } catch { return; }
      const key = this.profileKey(name);
      if (h.members.includes(key)) this.toggleMachine(key);
    } else if (c.startsWith("repo-toggle:")) {
      let repo; try { repo = decodeURIComponent(c.slice(12)); } catch { return; }
      if (this.ordered().some(r => r.g?.repo === repo)) this.toggleRepo(repo);
    }
    else if (c === "herd-prev" || c === "herd-next") this.switchHerd(all[(at + (c === "herd-next" ? 1 : -1) + all.length) % all.length].id);
    else if (c === "workspace-prev" || c === "workspace-next" || /^workspace-select:\d+$/.test(c)) {
      const numeric = c.startsWith("workspace-select:");
      const rows = this.ordered().filter(r => h.members.includes(this.machineKey(r.w.machine)) &&
        (numeric || machines().some(m => m.name === r.w.machine && m.layout === "ready")));
      if (!rows.length) return;
      const i = rows.findIndex(r => r.w.id === focused()?.space);
      const n = c.startsWith("workspace-select:") ? Number(c.slice(17)) - 1 : i < 0 ? (c === "workspace-next" ? 0 : rows.length - 1) : (i + (c === "workspace-next" ? 1 : -1) + rows.length) % rows.length;
      if (rows[n]) this.select(rows[n].w, null);
    }
  }
  keyboard(event, cx) {
    if (event.modifiers.control || event.modifiers.platform || event.modifiers.alt) return;
    const rows = this.ordered().filter(r => machines().some(m => m.name === r.w.machine && m.layout === "ready"));
    if (event.key === "escape") {
      this.cursor = null;
      run("pane.go", {direction: "right"});
    } else if ((event.key === "up" || event.key === "down") && rows.length) {
      const index = rows.findIndex(r => r.w.id === (this.cursor ?? focused()?.space));
      const next = index < 0 ? (event.key === "down" ? 0 : rows.length - 1)
        : (index + (event.key === "down" ? 1 : -1) + rows.length) % rows.length;
      this.cursor = rows[next].w.id;
    } else if (event.key === "enter") {
      const row = rows.find(r => r.w.id === this.cursor);
      if (row) { this.cursor = null; this.select(row.w, null); }
    } else return;
    cx.stop_propagation();
    cx.notify();
  }
  fontMetrics() {
    const saved = shared("rowan.sidebar.fontRatio");
    const ratio = typeof saved === "number" && Number.isFinite(saved) && saved >= 0.6 && saved <= 1.2 ? saved : 0.8;
    const configured = settings().font_size;
    const terminalSize = typeof configured === "number" && Number.isFinite(configured) && configured > 0 ? configured : 15;
    const fontSize = Math.round(terminalSize * ratio * 100) / 100;
    return {ratio, fontSize, rowHeight: Math.ceil(fontSize * 1.45)};
  }
  setFontRatio(percent) {
    if (!Number.isFinite(percent)) return;
    const ratio = Math.max(60, Math.min(120, Math.round(percent / 5) * 5)) / 100;
    if (shared("rowan.sidebar.fontRatio") !== ratio) setShared("rowan.sidebar.fontRatio", ratio);
  }
  activeCommand(action) {
    const current = spaces().find(s => s.id === focused()?.space &&
      this.herd().members.includes(this.machineKey(s.machine)));
    if (!current || !machines().some(m => m.name === current.machine && m.layout === "ready")) return;
    if (action === "space.new") { run("space.new", {machine: current.machine}); return; }
    if (action === "space.rename") { run("space.rename", {id: current.id}); return; }
    if (action === "space.close") { run("space.close", {id: current.id}); return; }
    const move = /^tab\.move:(left|right)$/.exec(action);
    if (move) {
      const index = current.tabs.findIndex(t => t.id === focused()?.tab);
      const target = index + (move[1] === "left" ? -1 : 1);
      if (index >= 0 && target >= 0 && target < current.tabs.length)
        run("tab.move", {id: current.tabs[index].id, index: target + 1});
      return;
    }
    const simple = ["tab.new", "tab.close", "tab.rename", "tab.next", "tab.prev",
      "pane.close", "pane.zoom", "terminal.copy", "terminal.paste", "terminal.paste_image"];
    if (simple.includes(action)) { run(action); return; }
    const tab = /^tab\.select:([1-9])$/.exec(action);
    if (tab) { run("tab.select", {index: Number(tab[1])}); return; }
    const pane = /^pane\.(go|swap|split):(left|right|up|down)$/.exec(action);
    if (pane && (pane[1] !== "split" || pane[2] === "right" || pane[2] === "down")) {
      run(`pane.${pane[1]}`, {direction: pane[2]});
    }
  }
  profileKey(name) {
    if (name === "@local" || name.startsWith("id:") || name.startsWith("name:")) return name;
    return this.machineKey(name);
  }
  addHerd() {
    const id = Math.max(...this.state.herds.map(x => x.id)) + 1;
    this.state.herds.push({id, members: [], last: null, sectionOrder: true}); this.switchHerd(id);
    this.save();
  }
  toggleMachine(key) {
    const machine = this.machineName(key);
    this.folded.has(machine) ? this.folded.delete(machine) : this.folded.add(machine);
    localStorage.setItem("machines.folded", JSON.stringify([...this.folded]));
  }
  toggleRepo(repo) {
    this.repoFolded.has(repo) ? this.repoFolded.delete(repo) : this.repoFolded.add(repo);
    localStorage.setItem("repos.folded", JSON.stringify([...this.repoFolded]));
  }
  reorderMachine(key, target) {
    const members = this.herd().members, from = members.indexOf(key), to = members.indexOf(target);
    if (from < 0 || to < 0 || from === to) return;
    members.splice(to, 0, members.splice(from, 1)[0]);
    this.menuMachine = null; this.save();
  }
  shiftMachine(key, direction) {
    const members = this.herd().members, from = members.indexOf(key);
    if (from >= 0 && members[from + direction]) this.reorderMachine(key, members[from + direction]);
  }
  startMachineDrag(key, event) {
    this.drag = null; this.menuMachine = null;
    this.machineDrag = this.herd().members.includes(key)
      ? {key, herd: this.herd().id, start: event.position, moved: false, over: null} : null;
  }
  dragMachineOver(key, event, cx) {
    const d = this.machineDrag;
    if (!d || d.herd !== this.herd().id) return;
    if (!d.moved && Math.hypot(event.position.x - d.start.x, event.position.y - d.start.y) < 4) return;
    const over = key !== d.key && this.herd().members.includes(key) ? key : null;
    if (!d.moved || d.over !== over) { d.moved = true; d.over = over; cx.notify(); }
  }
  finishMachineDrag(key, cx) {
    const d = this.machineDrag; this.machineDrag = null;
    if (!d || d.herd !== this.herd().id || !this.herd().members.includes(d.key)) return;
    if (d.moved && d.over === key) this.reorderMachine(d.key, key);
    else if (!d.moved && d.key === key) this.toggleMachine(key);
    cx.notify();
  }
  startDrag(w, event) {
    this.machineDrag = null;
    this.cursor = null;
    this.drag = machines().some(m => m.name === w.machine && m.layout === "ready")
      ? {id: w.id, start: event.position, moved: false, over: null} : null;
  }
  dragOver(w, event, cx) {
    const d = this.drag;
    if (!d) return;
    if (!d.moved && Math.hypot(event.position.x - d.start.x, event.position.y - d.start.y) < 4) return;
    const source = spaces().find(s => s.id === d.id);
    const over = source && source.machine === w.machine && w.id !== source.id ? w.id : null;
    if (!d.moved || d.over !== over) {
      d.moved = true; d.over = over; cx.notify();
    }
  }
  finishDrag(w, cx) {
    const d = this.drag; this.drag = null;
    if (!d) return;
    const all = spaces(), source = all.find(s => s.id === d.id), target = all.find(s => s.id === w.id);
    if (source && target && source.machine === target.machine &&
        this.herd().members.includes(this.machineKey(source.machine)) &&
        machines().some(m => m.name === source.machine && m.layout === "ready")) {
      if (d.moved && d.over === target.id) this.queueMove(source, target);
      else if (!d.moved && source.id === target.id) this.select(source, null);
    }
    cx.notify();
  }
  cancelDrag(cx) {
    if (this.drag || this.machineDrag) { this.drag = null; this.machineDrag = null; cx.notify(); }
  }
  moveSpace(w, direction) {
    const same = this.ordered().map(r => r.w).filter(s => s.machine === w.machine);
    const i = same.findIndex(s => s.id === w.id), other = same[i + direction];
    if (!other || machines().find(m => m.name === w.machine)?.layout !== "ready") return;
    this.queueMove(w, other);
  }
  queueMove(source, target) {
    const ids = spaces().filter(s => s.machine === source.machine).map(s => s.id);
    const from = ids.indexOf(source.id), to = ids.indexOf(target.id);
    if (from < 0 || to < 0 || from === to) return;
    ids.splice(to, 0, ids.splice(from, 1)[0]);
    this.ordering = {machine: source.machine, ids, at: 0};
    this.reconcileOrder(Date.now());
  }
  reconcileOrder(now) {
    const pending = this.ordering;
    if (!pending) return;
    const all = spaces().slice(), current = all.filter(s => s.machine === pending.machine).map(s => s.id);
    // A new/deleted workspace invalidates this explicit drag; never reorder it by guess.
    if (current.length !== pending.ids.length || current.some(id => !pending.ids.includes(id)) ||
        !this.herd().members.includes(this.machineKey(pending.machine))) {
      this.ordering = null;
      return;
    }
    const machine = machines().find(m => m.name === pending.machine);
    // spaces() is optimistic; only the core's document can retire this intent.
    if (machine?.space_order?.length === pending.ids.length &&
        machine.space_order.every((id, i) => id === pending.ids[i])) { this.ordering = null; return; }
    if (current.every((id, i) => id === pending.ids[i])) return;
    if (now - pending.at < 1000 || machine?.layout !== "ready") return;
    pending.at = now;
    for (let i = 0; i < pending.ids.length; i++) {
      const from = current.indexOf(pending.ids[i]);
      if (from === i) continue;
      const index = all.findIndex(s => s.id === current[i]);
      run("space.move", {id: pending.ids[i], index: index + 1});
      const moved = all.splice(all.findIndex(s => s.id === pending.ids[i]), 1)[0];
      all.splice(index, 0, moved);
      current.splice(i, 0, current.splice(from, 1)[0]);
    }
  }
  moveMachine(key, target) {
    if (target.members.includes(key)) { this.menuMachine = null; return; }
    for (const h of this.state.herds) h.members = h.members.filter(k => k !== key);
    target.members.push(key);
    this.pruneEmptyHerds(target.id);
    this.menuMachine = null; this.save();
  }
  moveToNewHerd(key) {
    if (!this.state.herds.some(h => h.members.includes(key))) return;
    this.remember(spaces(), panes());
    for (const h of this.state.herds) h.members = h.members.filter(k => k !== key);
    const id = Math.max(0, ...this.state.herds.map(x => x.id)) + 1;
    const target = {id, members: [key], last: null, sectionOrder: true};
    this.state.herds.push(target);
    this.pruneEmptyHerds(id, id);
    this.state.active = id; this.menuMachine = null; this.selecting = null;
    this.save();
    const available = spaces().filter(s => this.machineKey(s.machine) === key &&
      machines().some(m => m.name === s.machine && m.layout === "ready"));
    const first = this.ordered().map(r => r.w).find(s => available.some(a => a.id === s.id)) ?? available[0];
    if (first) this.select(first, null);
  }
  autoInstallHooks(cx) {
    if (shared("rehydrate.autoInstall") !== true) return;
    const last = Number(shared("rehydrate.autoInstall.at") ?? 0);
    const now = Date.now();
    if (Number.isFinite(last) && now - last < 60000) return;
    setShared("rehydrate.autoInstall.at", now);
    cx?.spawn?.(async () => {
      try {
        await exec("node", [`${appHome()}/mods/revive/revive.mjs`, "install", "--no-shell", "--remove-shell"]);
      } catch { /* the Rehydrate settings page reports setup errors */ }
    });
  }
  autoTitle(sp, list, cx) {
    const pending = this.autoTitlePending ??= new Map();
    const ids = new Set(sp.map(s => s.id));
    for (const id of [...pending.keys()]) if (!ids.has(id)) pending.delete(id);
    const now = Date.now();
    for (const s of sp) {
      if (!autoTitleSource(s, list)) { pending.delete(s.id); continue; }
      const name = autoSpaceTitle(s, list);
      if (!name) continue;
      const last = pending.get(s.id);
      if (last && last.name === name && now - last.at < 60000) continue;
      pending.set(s.id, {name, at: now});
      run("space.rename", {id: s.id, name});
    }
    cx?.notify?.();
  }
  checkNew(cx) {
    const now = Date.now();
    const sp = spaces();
    const tagCheck = !this.tagChecked && now - this.tagCheckAt < 10000;
    const needTitle = tagCheck || sp.some(s => autoName(s) || String(s.name ?? "").includes(":"));
    let agentList = [];
    if (needTitle) {
      try { agentList = agents(); } catch { /* agent inventory is optional */ }
    }
    if (tagCheck && (agentList.length > 0 || now - this.tagCheckAt >= 10000)) this.tagChecked = true;
    this.autoTitle(sp, agentList, cx);
    for (const s of sp) if (!this.shown.has(s.id)) this.born[s.id] ??= now;
    this.syncHierarchy(cx);
    const due = this.due(now, sp, panes());
    if (due.size) this.refreshGit(due, cx);
    this.reconcileOrder(now);
    if (sp.some((s) => !this.shown.has(s.id))) cx.notify();
  }

  // Core stores the facts, not this window's ordering, selection or fold state.
  // A first document read precedes Git discovery; later reads share other
  // frontends' changes without rescanning their checkouts.
  syncHierarchy(cx) {
    const now = Date.now(), sp = spaces(), ps = panes();
    for (const m of machines()) {
      const on = m.name ?? null, identity = this.identity(on);
      let slot = this.hierarchy.get(on);
      if (!slot || slot.identity !== identity) {
        for (const key of Object.keys(this.git)) if (JSON.parse(key)[0] === on && this.gitMachine[key] !== identity) {
          delete this.git[key]; delete this.checked[key]; delete this.gitMachine[key];
          this.unsure.delete(key); this.verified.delete(key);
        }
        slot = {on, identity, ready: false, attempted: false, busy: false, dirty: true, next: 0, error: null};
        this.hierarchy.set(on, slot);
      }
      if (m.layout !== "ready") { slot.ready = false; continue; }
      if (!slot.ready) { slot.ready = true; slot.attempted = false; slot.next = 0; }
      const signature = JSON.stringify([
        sp.filter(s => (s.machine ?? null) === on).map(s => [s.id, place(s, ps)]).sort((a,b) => a[0].localeCompare(b[0])),
        m.space_order ?? null
      ]);
      if (signature !== slot.signature) { slot.signature = signature; slot.dirty = true; }
      if (slot.busy || (!slot.dirty && now < slot.next)) continue;
      slot.busy = true; slot.dirty = false; slot.next = now + 15000;
      cx.spawn(async cx => {
        try {
          await this.refreshHierarchy(slot, cx);
          slot.error = null;
        } catch (error) {
          slot.error = String(error.message ?? error);
          slot.next = Date.now() + 15000;
        } finally {
          slot.attempted = true; slot.busy = false;
          cx.notify();
        }
      });
    }
  }
  hierarchyCurrent(slot) {
    return this.hierarchy.get(slot.on) === slot && slot.identity === this.machineKey(slot.on) &&
      machines().some(m => (m.name ?? null) === slot.on && m.layout === "ready");
  }
  hierarchyValue(value) {
    if (value === null) return {schema: 1, spaces: {}};
    if (!value || value.schema !== 1 || !value.spaces || typeof value.spaces !== "object" || Array.isArray(value.spaces))
      throw new Error("Unsupported sprig-sidebar document; left unchanged");
    return value;
  }
  restoreHierarchy(slot, document, cx) {
    const ps = panes();
    for (const s of spaces()) {
      if ((s.machine ?? null) !== slot.on) continue;
      const id = JSON.parse(this.spaceKey(s))[1], entry = document.spaces[id], key = where(s, ps);
      if (!entry || entry.cwd !== place(s, ps) || this.verified.has(key) || this.inFlight.has(key)) continue;
      const g = entry.git;
      if (g !== null && (!g || typeof g.name !== "string" || typeof g.commonDir !== "string" || typeof g.linked !== "boolean")) continue;
      const info = g === null ? null : {name: g.name, repo: JSON.stringify([slot.on, g.commonDir]), linked: g.linked};
      if (!(key in this.git) || JSON.stringify(this.git[key]) !== JSON.stringify(info)) {
        this.git[key] = info; this.checked[key] = Date.now();
        if (info === null) this.unsure.add(key);
      }
      this.gitMachine[key] = slot.identity;
      if (info && !slot.on) this.watch(g.commonDir, cx);
    }
  }
  async refreshHierarchy(slot, cx) {
    const options = {on: slot.on};
    // Read hierarchy first: a layout read before it could miss a workspace
    // another frontend has already added to the newer hierarchy snapshot.
    let snapshot = await readDocument("sprig-sidebar", options);
    let layout = await readDocument("herdr-app", options);
    for (let attempt = 0; attempt < 3; attempt++) {
      if (!this.hierarchyCurrent(slot)) return;
      const document = this.hierarchyValue(snapshot.value);
      if (layout.value !== null && (!Array.isArray(layout.value?.spaces) ||
          layout.value.spaces.some(s => !s || typeof s.id !== "string")))
        throw new Error("Cannot reconcile sidebar without a valid workspace document");
      const live = new Set((layout.value?.spaces ?? []).map(s => s.id));
      this.restoreHierarchy(slot, document, cx);
      const next = {...document, spaces: {...document.spaces}}, revisions = new Map(), ps = panes();
      // Only a fresh source-core layout can remove metadata. Missing optimistic
      // spaces(), a loading layout, and disconnected machines are not deletion.
      for (const id of Object.keys(next.spaces)) if (!live.has(id)) delete next.spaces[id];
      for (const s of spaces()) {
        if ((s.machine ?? null) !== slot.on) continue;
        const id = JSON.parse(this.spaceKey(s))[1], key = where(s, ps);
        if (!live.has(id) || !this.verified.has(key) || this.gitMachine[key] !== slot.identity || this.unsure.has(key)) continue;
        const info = this.git[key];
        if (info === undefined) continue;
        next.spaces[id] = {cwd: place(s, ps), git: info === null ? null :
          {name: info.name, commonDir: JSON.parse(info.repo)[1], linked: info.linked}};
        revisions.set(key, this.verified.get(key));
      }
      let result;
      if (JSON.stringify(next) !== JSON.stringify(document)) {
        result = await writeDocument("sprig-sidebar", next, snapshot.version, options);
        if (!this.hierarchyCurrent(slot)) return;
      }
      if (!result || result.written) {
        for (const [key, revision] of revisions) if (this.verified.get(key) === revision) this.verified.delete(key);
        return;
      }
      snapshot = result;
      layout = await readDocument("herdr-app", options);
    }
    throw new Error("Sidebar changed concurrently; will reconcile on the next read");
  }

  // Places whose git could have changed: new ones (a new space, a cd), where a
  // command or an agent's turn just ended (a checkout, a commit, edits), those on
  // a machine that is back, and repos in view whose fallback is due.
  due(now, sp, ps) {
    // Moved there: what it knew of that place may be old.
    const at = {};
    for (const s of sp) at[s.id] = where(s, ps);
    const keys = new Set(Object.values(at).filter((k) => JSON.parse(k)[1]));
    for (const k of keys) {
      const on = JSON.parse(k)[0], identity = this.identity(on);
      if (k in this.gitMachine && this.gitMachine[k] !== identity) {
        delete this.git[k]; delete this.checked[k]; delete this.gitMachine[k]; this.unsure.delete(k);
        this.verified.delete(k);
      }
    }
    const due = new Set([...keys].filter((k) => !(k in this.git) && !this.inFlight.has(k) && !this.pending.has(k)));
    for (const [id, k] of Object.entries(at)) if (this.at[id] && this.at[id] !== k && keys.has(k)) due.add(k);
    this.at = at;
    const spaceOf = {};
    for (const s of sp) for (const t of s.tabs ?? []) spaceOf[t.id] = s;
    const busy = {};
    for (const p of ps) {
      if (!p.terminal || !spaceOf[p.tab]) continue;
      busy[p.pane] = p.status === "working" || !(p.program?.shell || p.program?.agent);
      if (this.busy[p.pane] && !busy[p.pane]) this.sameRepo(at[spaceOf[p.tab].id], keys).forEach((k) => due.add(k));
    }
    this.busy = busy;
    for (const m of machines()) {
      const ready = m.layout === "ready";
      if (ready && this.ready[m.name] === false) for (const k of keys) if (JSON.parse(k)[0] === m.name) due.add(k);
      this.ready[m.name] = ready;
    }
    if (window()?.active) {
      for (const k of keys) {
        const asks = this.git[k] || this.unsure.has(k);
        if (asks && !this.inFlight.has(k) && !this.pending.has(k) && !this.folded.has(JSON.parse(k)[0]) && now - (this.checked[k] ?? 0) > FALLBACK) due.add(k);
      }
    }
    return new Set([...due].filter(k => {
      const slot = this.hierarchy.get(JSON.parse(k)[0]);
      return !slot || (slot.ready && slot.attempted);
    }));
  }

  // Places sharing a repository may need rediscovery after a worktree operation.
  sameRepo(key, keys) {
    const repo = this.git[key]?.repo;
    return [key, ...(repo ? [...keys].filter((k) => this.git[k]?.repo === repo) : [])];
  }

  refreshMachines(cx) {
    cx.spawn(async cx => {
      try { const r = await hc(["machine", "ls", "--json"]); if (r.code === 0) this.machines = (JSON.parse(r.stdout).machines ?? []).filter((m) => !m.temporary); } catch {}
      cx.notify();
    });
  }
  removeMachine(machine, cx) {
    cx.spawn(async cx => {
      let result;
      try {
        result = await hc(["machine", "rm", machine, "--json"]);
      } catch (error) {
        result = {code: 1, stderr: String(error), stdout: ""};
      }
      let failure = null;
      try {
        failure = result.code === 0 ? null : (JSON.parse(result.stdout || result.stderr).error ??
          {message: (result.stderr || result.stdout).trim()});
      } catch {
        failure = {message: (result.stderr || result.stdout || "The command returned an unreadable result.").trim()};
      }
      if (failure) this.removeError = {machine, message: failure.message || String(failure)};
      else {
        this.removeError = null;
        const key = Object.entries(this.state.profiles).find(([, name]) => name === machine)?.[0] ??
          this.state.herds.flatMap(herd => herd.members).find(member => this.machineName(member) === machine) ??
          `name:${machine}`;
        for (const herd of this.state.herds) herd.members = herd.members.filter(member => member !== key);
        delete this.state.profiles[key];
        this.pruneEmptyHerds();
        this.save();
        this.menuMachine = null;
        this.refreshMachines(cx);
      }
      cx.notify();
    });
  }
  rebuilt(machine) {
    return machine?.state === "unreachable" && /^a different core answers there \("[^"]+"\)$/.test(machine.why ?? "");
  }
  reconnect(machine, cx) {
    const name = machine.name;
    if ((!this.rebuilt(machine) && !this.reconnecting[name]) || this.reconnecting[name]?.busy) return;
    const state = this.reconnecting[name] ??= {machine, removed: false};
    state.busy = true;
    state.error = null;
    const save = () => localStorage.setItem("machines.reconnecting", JSON.stringify(this.reconnecting));
    save(); cx.notify();
    cx.spawn(async cx => {
      try {
        const ask = async args => {
          const reply = await hc([...args, "--json"]);
          if (reply.code !== 0) {
            let message;
            try { message = JSON.parse(reply.stdout || reply.stderr).error?.message; } catch {}
            throw new Error(message || reply.stderr || reply.stdout || "Couldn't connect.");
          }
        };
        if (!state.removed) { await ask(["machine", "rm", name]); state.removed = true; save(); }
        const args = ["machine", "add"];
        if (machine.via) args.push("--via", machine.target); else args.push(machine.target);
        args.push("--name", name);
        if (machine.session) args.push("--session", machine.session);
        await ask(args);
        this.folded.delete(name);
        localStorage.setItem("machines.folded", JSON.stringify([...this.folded]));
        delete this.reconnecting[name];
      } catch (error) {
        state.error = String(error.message ?? error);
        state.busy = false;
      }
      save(); this.refreshMachines(cx); cx.notify();
    });
  }

  // Publish a complete discovery batch rather than moving worktrees one by one.
  refreshGit(keys, cx) {
    for (const k of keys) this.pending.add(k);
    if (this.refreshing) return;
    this.refreshing = true;
    cx.spawn(async (cx) => {
      while (this.pending.size) {
        const keys = [...this.pending];
        this.pending.clear();
        keys.forEach(k => this.inFlight.add(k));
        const results = new Array(keys.length);
        let next = 0;
        await Promise.all(Array.from({length: Math.min(4, keys.length)}, async () => {
          for (;;) {
            const i = next++;
            if (i >= keys.length) return;
            results[i] = await this.identify(keys[i]);
          }
        }));
        for (let i = 0; i < keys.length; i++) {
          const key = keys[i], result = results[i], on = JSON.parse(key)[0];
          if (result.machine !== this.identity(on)) { this.pending.add(key); continue; }
          this.checked[key] = Date.now();
          this.gitMachine[key] = result.machine;
          if (result.unsure) this.unsure.add(key); else this.unsure.delete(key);
          if (result.info !== undefined) this.git[key] = result.info;
          if (result.info !== undefined) {
            this.verified.set(key, ++this.gitRevision);
            const slot = this.hierarchy.get(on);
            if (slot) slot.dirty = true;
          }
          else this.git[key] ??= null;
          if (result.info && !on) this.watch(JSON.parse(result.info.repo)[1], cx);
        }
        this.syncHierarchy(cx);
        cx.notify();
        keys.forEach(k => this.inFlight.delete(k));
      }
      const used = new Set(Object.values(this.git).filter(Boolean).map((g) => JSON.parse(g.repo)).filter(([on]) => !on).map(([, repo]) => repo));
      for (const repo of this.watching) if (!used.has(repo)) this.watching.delete(repo);
      this.refreshing = false;
      cx.notify();
    });
  }

  // Repository identity does not require scanning a worktree's status.
  async identify(key) {
    const [on, cwd] = JSON.parse(key), machine = this.machineKey(on);
    try {
      const r = await exec("git", ["rev-parse", "--path-format=absolute", "--show-toplevel", "--git-common-dir"], { cwd, on });
      if (r.code !== 0)
        return /not a git repository/i.test(r.stderr) ? {machine, info: null} : {machine, unsure: true};
      // Git's absolute path format is canonical; no separate realpath process
      // is needed (and that Unix utility is not available on every Windows host).
      const [top, repo] = r.stdout.trim().split(/\r?\n/).map(line => line.trim());
      if (!top || !repo) return {machine, unsure: true};
      const name = repo.endsWith("/.git") ? base(repo.slice(0, -5)) : base(repo).replace(/\.git$/, "");
      const info = { name, repo: JSON.stringify([on, repo]), linked: repo !== `${top}/.git` };
      return {machine: this.identity(on), info};
    } catch {
      return {machine, unsure: true};
    }
  }


  watch(repo, cx) {
    if (this.watching.has(repo)) return;
    this.watching.add(repo);
    cx.spawn(async (cx) => {
      try {
        while (this.watching.has(repo)) {
          await watchFolder(repo);
          const mine = JSON.stringify([null, repo]);
          if (this.watching.has(repo)) this.refreshGit(Object.keys(this.git).filter((k) => this.git[k]?.repo === mine), cx);
        }
      } catch { this.watching.delete(repo); }
    });
  }


  menu(w) { openOverlay({mod: "menu", kind: "popup", frame: "none", width: 200, height: 260, props: {tab: "space", target: {id: w.id}}}); }
  ordered() {
    const sp = spaces(), ps = panes();
    for (const w of sp) if (!this.shown.has(w.id) && (where(w, ps) in this.git || Date.now() - (this.born[w.id] ??= Date.now()) > 1500)) this.shown.add(w.id);
    const list = sp.map(w => ({w, g: this.git[where(w, ps)] ?? null}));
    // A repository is scoped by the complete machine profile and canonical common dir.
    const out = [], emitted = new Set();
    for (const r of list) {
      if (!r.g) { out.push(r); continue; }
      if (emitted.has(r.g.repo)) continue;
      emitted.add(r.g.repo);
      out.push(...list.filter(x => x.g?.repo === r.g.repo).sort((a,b) => Number(a.g.linked) - Number(b.g.linked)));
    }
    // Machine headings determine the actual sidebar and keyboard order.
    const keys = this.herd().members;
    return keys.flatMap(k => out.filter(r => this.machineKey(r.w.machine) === k && this.shown.has(r.w.id)));
  }
  row(r, t, compact, machines) {
    const w = r.w, active = w.active;
    const ready = machines.some(m => m.name === w.machine && m.layout === "ready");
    const status = r.groupStatus ?? w.status;
    const drop = this.drag?.moved && this.drag.over === w.id;
    const all = drop ? spaces() : [];
    const below = drop && all.findIndex(s => s.id === this.drag.id) < all.findIndex(s => s.id === w.id);
    const line = h_flex().relative().id(`space-${w.id}`).h(this.metrics.rowHeight).flex_none().px(compact ? 3 : 14).gap(4).items_center()
      .when(active, e => e.bg(t.selected)).hover(e => e.bg(t.hover)).cursor_pointer()
      .tooltip(this.label(w) || "…")
      .when(this.cursor === w.id, e => e.border_1().border_color(t.accent))
      .on_hover((on, cx) => {
        this.hoveredSpace = on ? w.id : this.hoveredSpace === w.id ? null : this.hoveredSpace;
        cx.notify();
      })
      .on_mouse_down("left", event => this.startDrag(w, event))
      .on_mouse_move((event, cx) => this.dragOver(w, event, cx))
      .on_mouse_up("left", (_event, cx) => this.finishDrag(w, cx))
      .on_mouse_down("right", () => this.menu(w))
      .when(this.drag?.moved && this.drag.id === w.id, e => e.opacity(0.6))
      .when(drop, e => e.child(div().absolute().left(0).right(0).h(2).bg(t.accent)
        .when(below, e => e.bottom(0)).when(!below, e => e.top(0))))
      .when(!compact, e => e.child(div().w(Math.ceil(this.metrics.fontSize * 1.4)).flex_none().text_color(t.muted)
        .when(Boolean(r.foldRepo), e => e.cursor_pointer()
          .on_mouse_down("left", (_e, cx) => cx.stop_propagation())
          .on_click((_e, cx) => { cx.stop_propagation(); this.toggleRepo(r.foldRepo); cx.notify(); }))
        .child(r.foldRepo ? (this.repoFolded.has(r.foldRepo) ? "▸" : "▾") : (r.tree || ""))))
      .child(div().w(this.metrics.fontSize * 0.8).flex_none().text_color(ready ? tone(t, status) : t.muted)
        .child(ready ? glyph(status) : "·"));
    if (compact) return line;
    return line
      .child(div().flex_1().min_w(0).truncate().text_color(t.foreground)
        .when(active, e => e.font_semibold()).child(w.name))
      .when(this.hoveredSpace === w.id, e => e
        .child(div().id(`space-up-${w.id}`).text_color(t.muted).cursor_pointer()
          .on_mouse_down("left", (_e, cx) => cx.stop_propagation())
          .on_click((_e,cx) => { cx.stop_propagation(); this.moveSpace(w, -1); }).child("↑"))
        .child(div().id(`space-down-${w.id}`).text_color(t.muted).cursor_pointer()
          .on_mouse_down("left", (_e, cx) => cx.stop_propagation())
          .on_click((_e,cx) => { cx.stop_propagation(); this.moveSpace(w, 1); }).child("↓")));
  }
  grouped(t, compact, rows, machines) {
    const h = this.herd();
    const keys = h.members;
    const dimOffline = shared("rowan.sidebar.offlineDim") !== false;
    return keys.flatMap((key, index) => {
      const machine = this.machineName(key);
      const layout = machines.find(m => m.name === machine)?.layout;
      const repair = this.reconnecting[machine];
      const profile = this.machines.find(m => m.name === machine) ?? repair?.machine;
      const rebuilt = this.rebuilt(profile) || Boolean(repair);
      const statusTone = machineTone(t, layout, profile?.state, repair?.busy, dimOffline);
      const folded = this.folded.has(machine), mine = rows.filter(r => this.machineKey(r.w.machine) === key);
      const drop = this.machineDrag?.moved && this.machineDrag.over === key;
      const below = drop && keys.indexOf(this.machineDrag.key) < index;
      const head = h_flex().relative().id(`machine-${key}`).h(Math.ceil(this.metrics.fontSize * 2.6)).flex_none().px(compact ? 3 : 30).gap(3)
        .items_center().text_size(this.metrics.fontSize).text_color(t.foreground).cursor_pointer()
        .tooltip("Drag onto another machine heading to reorder; right-click for section controls")
        .on_mouse_down("left", event => this.startMachineDrag(key, event))
        .on_mouse_move((event, cx) => this.dragMachineOver(key, event, cx))
        .on_mouse_up("left", (_event, cx) => this.finishMachineDrag(key, cx))
        .on_mouse_down("right", (_e,cx) => { this.menuMachine = this.menuMachine === key ? null : key; cx.notify(); })
        .when(this.machineDrag?.moved && this.machineDrag.key === key, e => e.opacity(0.6))
        .when(drop, e => e.child(div().absolute().left(0).right(0).h(2).bg(t.accent)
          .when(below, e => e.bottom(0)).when(!below, e => e.top(0))))
        .child(div().flex_1().h(1).bg(statusTone))
        .when(!compact, e => e.child(h_flex().flex_none().gap(4).items_center()
          .child(div().text_color(statusTone).child("┤"))
          .child(div().font_semibold().text_color(t.ansi15).child(machine || "Local"))
          .when(folded, e => e.child(div().text_color(t.muted).child("▸")))
          .child(div().text_color(statusTone).child("├"))))
        .child(div().flex_1().h(1).bg(statusTone))
        .when(rebuilt && !compact, e => e.child(div().id(`machine-connect-${machine}`).flex_none()
          .text_color(repair?.error ? t.blocked : t.muted).cursor_pointer()
          .tooltip(repair?.error || "This machine was rebuilt. Connect to its new core identity.")
          .on_mouse_down("left", (_e,cx) => cx.stop_propagation())
          .on_click((_e,cx) => { cx.stop_propagation(); this.reconnect(profile, cx); })
          .child(repair?.busy ? "Connecting…" : "Connect")))
        .when(layout === "loading" && !rebuilt, e => e.child(div().flex_none().text_color(statusTone).child("…")));
      const menu = this.menuMachine === key ? [
        ...[[-1, "Move section up"], [1, "Move section down"]].filter(([direction]) => keys[index + direction]).map(([direction, label]) =>
          h_flex().id(`reorder-${key}-${direction}`).h(this.metrics.rowHeight + 4).px(14)
            .text_size(this.metrics.fontSize).text_color(t.foreground).cursor_pointer().hover(e => e.bg(t.hover))
            .on_click((_e,cx) => { this.shiftMachine(key, direction); cx.notify(); }).child(label)),
        ...this.state.herds.map(target => h_flex().id(`move-${key}-${target.id}`).h(this.metrics.rowHeight + 4).px(14)
          .text_size(this.metrics.fontSize).text_color(t.foreground).cursor_pointer().hover(e => e.bg(t.hover))
          .on_click((_e,cx) => { this.moveMachine(key, target); cx.notify(); })
          .child(`Move to herd ${target.id}${target.id === h.id ? " ✓" : ""}`)),
        h_flex().id(`move-${key}-new`).h(this.metrics.rowHeight + 4).px(14)
          .text_size(this.metrics.fontSize).text_color(t.foreground).cursor_pointer().hover(e => e.bg(t.hover))
          .on_click((_e,cx) => { this.moveToNewHerd(key); cx.notify(); }).child("Move to new herd"),
        ...(layout === "ready" ? [div().h(this.metrics.rowHeight + 4).px(14).text_color(t.foreground)
          .cursor_pointer().on_click(() => run("space.new", {machine: machine ?? ""})).child("New workspace")] : []),
        ...(machine ? [div().h(this.metrics.rowHeight + 4).px(14).text_color(t.blocked)
          .cursor_pointer().on_click((_e, cx) => {
            const count = mine.length;
            openOverlay({mod: "confirm", kind: "dialog", props: {
              title: `Remove ${machine}?`,
              detail: `Forget ${machine} from this machine registry? Its running terminals keep running there; they are only forgotten here.`,
              command: {name: `rowan-spaces.remove-machine:${encodeURIComponent(machine)}:${count}`} }});
            cx.notify();
          }).child("Remove machine")] : []),
        ...(this.removeError ? [div().h(this.metrics.rowHeight + 4).px(14).text_color(t.blocked)
          .child(`${this.removeError.machine}: ${this.removeError.message}`)] : []),
      ] : [];
      if (folded || rebuilt) return [head, ...menu];
      const content = [], emitted = new Set();
      for (const r of mine) {
        if (!r.g) { content.push(this.row(r,t,compact,machines)); continue; }
        const repo = r.g.repo;
        if (emitted.has(repo)) continue;
        emitted.add(repo);
        const group = mine.filter(x => x.g?.repo === repo), closed = this.repoFolded.has(repo);
        const root = group.find(child => !child.g.linked) || group[0];
        const rest = group.filter(child => child !== root);
        const groupStatus = closed ? ["blocked", "done", "working", "idle"].find(status => group.some(child => child.w.status === status)) : null;
        content.push(this.row({...root, groupStatus, foldRepo: rest.length ? repo : null}, t, compact, machines));
        for (const [index, child] of rest.entries()) if (!closed || child.w.active) {
          content.push(this.row({...child, tree: child.g.linked ? (index === rest.length - 1 ? "└─" : "├─") : null}, t, compact, machines));
        }
      }
      return [head, ...menu, ...content];
    });
  }
  render(cx) {
    const t = theme(), compact = shared("sidebar.collapsed") === true, sp = spaces(), ps = panes();
    // One machine inventory per render: readiness and the headings read this,
    // not a fresh host conversion for every row.
    const inventory = machines();
    this.metrics = this.fontMetrics();
    const metricKey = JSON.stringify(this.metrics);
    if (metricKey !== this.metricKey) {
      this.metricKey = metricKey;
      setShared("rowan.sidebar.metrics", this.metrics);
    }
    this.inventory(sp); this.remember(sp, ps);
    const h = this.herd(), scoped = sp.filter(s => h.members.includes(this.machineKey(s.machine)));
    const current = scoped.find(s => s.id === focused()?.space);
    const selectedReady = Boolean(current && inventory.some(m => m.name === current.machine && m.layout === "ready"));
    const rows = this.ordered();
    const scope = {herd: h.id, machineKeys: h.members.map(key => this.machineName(key) ?? "@local"), spaceIds: scoped.map(s => s.id), orderedIds: rows.map(r => r.w.id), labels: Object.fromEntries(scoped.map(s => [s.id, this.label(s)])), selectedReady, empty: scoped.length === 0};
    const surface = selectedReady ? "rowan-workspace" : "rowan-empty";
    if (surface !== this.surfaceDesired) {
      this.surfaceDesired = surface;
      cx.spawn(async () => {
        if (this.surfaceDesired === surface) run("layout.select", {stack: "rowan-surface", child: surface});
      });
    }
    const json = JSON.stringify(scope);
    if (json !== this.scopeJson) { this.scopeJson = json; setShared("rowan.sidebar.scope", scope); }
    const tabs = h_flex().w_full().h(this.metrics.rowHeight + 6).flex_none().px(14).gap(3).items_center().justify_center().text_size(this.metrics.fontSize).text_color(t.muted);
    for (const item of this.state.herds) tabs.child(h_flex().id(`herd-${item.id}`).px(5).py(3).gap(2).items_center().cursor_pointer()
      .when(item.id === h.id, e => e.bg(t.selected).text_color(t.foreground)).hover(e => e.bg(t.hover))
      .tooltip(`Herd ${item.id}`).on_click((_e,cx) => { this.switchHerd(item.id); cx.notify(); })
      .child(String(item.id)));
    tabs.child(div().id("herd-add").px(5).cursor_pointer().hover(e => e.bg(t.hover)).on_click((_e,cx) => { this.addHerd(); cx.notify(); }).child("+"));
    const ratioControl = (id, label, hint, action) => div().id(id).px(3).cursor_pointer()
      .text_color(t.muted).hover(e => e.text_color(t.foreground).bg(t.hover))
      .tooltip(hint).on_click(action).child(label);
    const layoutName = window()?.layout_name;
    const bindings = keys().filter(k => k.section === "global" || k.section === "terminal" ||
      (layoutName && k.section === `layout:${layoutName}`));
    const priority = s => s === "terminal" ? 2 : s.startsWith("layout:") ? 1 : 0;
    const help = bindings.find(k => k.action === "app.help" &&
      !bindings.some(other => other.keys === k.keys && priority(other.section) > priority(k.section)));
    const helpHint = help ? `Keybinds (${help.keys})` : "Keybinds";
    return v_flex().size_full().min_h(0).pt(12).bg(t.chrome).text_size(this.metrics.fontSize).child(tabs)
      .track_focus(this.handle).on_key_down((event, cx) => this.keyboard(event, cx))
      .on_mouse_up("left", (_e, cx) => this.cancelDrag(cx))
      .on_hover((on, cx) => { if (!on) this.cancelDrag(cx); })
      .child(v_flex().flex_1().min_h(0).overflow_y_scrollbar().mode("always")
        .when(h.members.length === 0, e => e.child(div().id("empty-herd").px(12).py(8).text_color(t.dim).child("Empty herd — move a machine here from its heading menu.")))
        .children(this.grouped(t, compact, rows, inventory)))
      .when(shared("rowan.sidebar.footer") !== false, e => e
        .child(h_flex().id("sidebar-help").relative().h(this.metrics.rowHeight + 4).flex_none().items_center().justify_center()
          .child(ratioControl("sidebar-help-button", compact ? "?" : "Keys", helpHint, () => run("app.help")))
          .child(div().id("sidebar-settings-button").absolute().right(6).top(0).bottom(0).flex().items_center().px(3).cursor_pointer()
            .text_color(t.muted).hover(e => e.text_color(t.foreground).bg(t.hover))
            .tooltip("Settings").on_click(() => run("app.settings"))
            .child(svg("mods/workspace-chrome/settings.svg").size(14).flex_none()))));
  }
}
