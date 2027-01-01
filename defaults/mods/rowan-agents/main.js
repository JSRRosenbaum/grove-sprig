// Agents in grouped or priority views; parents take their most urgent sub-agent's place.
// A viewed done agent stays in Done until left.

// Modified from Herdr 0.1.7 for Square Dracula.
// Upstream: https://github.com/herdrdev/herdr-app (Apache-2.0).

import { View, div, image, svg } from "gpui-kit";
import { v_flex, h_flex } from "gpui-base";
import { agents, terminals, panes, focused, spaces, run, theme, settings, shared, setShared, setAgentOrder, openOverlay, closeOverlay, props, nextCommand } from "herdr";

const clean = (s) => (s ?? "").replace(/^[^\p{L}\p{N}]+/u, "").trim();

// Labels are display-only and expire; core foreground and status remain authoritative.
function metadata(terminal, now) {
  if (!terminal || terminal.state !== "live" || terminal.report?.app !== "omp") return null;
  try {
    const m = JSON.parse(terminal.labels?.["rowan.omp"] ?? "null");
    if (!m || m.v !== 1 || !Number.isInteger(m.pid) || m.pid !== terminal.foreground?.pid ||
        typeof m.session !== "string" || !m.session || !Number.isFinite(m.at) ||
        m.at > now + 30000 || now - m.at > 600000) return null;
    return m;
  } catch { return null; }
}
function metadataLines(m) {
  if (!m) return [];
  const lines = [];
  const model = [m.provider, m.model].filter(s => typeof s === "string" && s);
  if (model.length) lines.push(model.join(" / "));
  if (Number.isFinite(m.context) && m.context >= 0) lines.push(`Context ${Math.round(m.context)}%`);
  if (Number.isFinite(m.cacheRead) && m.cacheRead >= 0) lines.push(`Cache read ${m.cacheRead}`);
  if (Number.isFinite(m.cacheWrite) && m.cacheWrite >= 0) lines.push(`Cache write ${m.cacheWrite}`);
  return lines;
}

function lead(tab, all = panes()) {
  const mine = all.filter(p => p.tab === tab.id && p.terminal);
  return mine.find(p => p.program?.agent) ?? mine.find(p => p.focused) ?? mine[0];
}

function title(tab, l) {
  const prog = l?.program?.name;
  const live = clean(l?.title);
  const telling = live && live !== prog && !/^[~/]|^[A-Za-z]:\\/.test(live) && !live.includes("@") && live.toLowerCase() !== l?.program?.key;
  return (tab.name === prog || !tab.named) && telling ? live : tab.name;
}
const RANK = { blocked: 4, done: 3, working: 2, idle: 1, dormant: 0 };
// A sub-agent without a pane isn't in agents(): its raw word, error counting as
// blocked. It's never done: it reports to its parent, and the parent's done is the news.
const kidStatus = (k, listed) => {
  const s = listed.get(k.address) ?? k.status;
  return s === "error" ? "blocked" : s === "done" ? "idle" : s;
};
const SORTS = [
  { id: "priority", label: "Priority", icon: "clock" },
  { id: "grouped", label: "Grouped by space", icon: "layers" },
];
const sortOf = () => SORTS.find((s) => s.id === shared("agents.sort")) ?? SORTS[0];
const SECTION = { 4: "Needs you", 3: "Done", 2: "Working", 1: "Idle" };
const SECTION_STATUS = { 4: "blocked", 3: "done", 2: "working" };

function duration(ms) {
  const m = Math.floor(ms / 60000);
  if (m < 1) return "<1m";
  if (m < 60) return `${m}m`;
  const h = Math.floor(m / 60);
  return h < 24 ? `${h}h` : `${Math.floor(h / 24)}d`;
}

// The agent's icon from the app's program table: a one-color glyph or a picture.
function icon(p, size, color) {
  if (!p?.icon) return null;
  return p.tint ? svg(p.icon).size(size).flex_none().text_color(color) : image(p.icon).w(size).h(size).flex_none();
}

export default class Agents extends View {
  init(_props, cx) {
    if (props()?.sortMenu) return;
    this.folded = new Set();
    // Each agent's last state and when it changed (ms), kept across restarts.
    this.changed = JSON.parse(localStorage.getItem("changed") ?? "{}");
    this.pendingPins = JSON.parse(localStorage.getItem("pins") ?? "[]");
    if (!this.pendingPins.length) localStorage.removeItem("pins");
    this.migratingPins = new Set();
    this.handle = cx.focus_handle();
    cx.timer.every(30000, (cx) => cx.notify());
    this.order = [];
    this.syncPanelSize(cx);
    cx.spawn(async (cx) => {
      for (;;) {
        const command = await nextCommand();
        if (command === "focus") {
          this.handle.focus();
          cx.notify();
          continue;
        }
        if (command === "panel-toggle" || command === "panel-expand" || command === "panel-collapse" ||
            command === "rowan-agents.panel-toggle" || command === "rowan-agents.panel-expand" || command === "rowan-agents.panel-collapse") {
          const action = command.split(".").at(-1);
          this.setPanelCollapsed(action === "panel-toggle" ? !this.panelCollapsed() : action === "panel-collapse", cx);
          continue;
        }
        if (command !== "agent-next" && command !== "agent-prev") continue;
        const scope = shared("rowan.sidebar.scope");
        const ids = new Set(Array.isArray(scope?.spaceIds) ? scope.spaceIds : []);
        const current = new Set(agents().filter(a => ids.has(a.space)).map(a => a.address));
        const order = this.order.filter(address => current.has(address));
        if (!order.length) continue;
        const index = order.indexOf(focused()?.agent);
        const next = index < 0 ? (command === "agent-next" ? 0 : order.length - 1)
          : (index + (command === "agent-next" ? 1 : -1) + order.length) % order.length;
        run("agent.focus", { terminal: order[next] });
      }
    });
  }

  panelCollapsed() { return shared("rowan.agents.collapsed") !== false; }

  syncPanelSize(cx) {
    const collapsed = this.panelCollapsed();
    if (this.panelSizeDesired === collapsed) return;
    this.panelSizeDesired = collapsed;
    const request = this.panelSizeRequest = (this.panelSizeRequest ?? 0) + 1;
    cx.spawn(async () => {
      if (this.panelSizeRequest !== request) return;
      run("layout.resize", collapsed ? { id: "agents", px: 28 } : { id: "agents", weight: 1 });
    });
  }

  setPanelCollapsed(collapsed, cx) {
    setShared("rowan.agents.collapsed", collapsed);
    this.syncPanelSize(cx);
    cx.notify();
  }

  font(size) { return this.fontSize * size / 13; }
  rowHeight(base) { return Math.max(base, Math.ceil(this.fontSize + 12)); }

  // Stamps agents whose state changed. Done and idle count as one: looking at a
  // finished agent turns done into idle, and looking isn't the agent doing anything.
  track(list, now) {
    let dirty = false;
    for (const a of list) {
      const s = a.status === "done" ? "idle" : a.status;
      if (this.changed[a.address]?.s === s) continue;
      this.changed[a.address] = { s, at: now };
      dirty = true;
    }
    if (!dirty) return;
    // Gone and old: the list alone is empty right after a start.
    const listed = new Set(list.map((a) => a.address));
    for (const [k, c] of Object.entries(this.changed)) if (!listed.has(k) && now - c.at > 30 * 86400000) delete this.changed[k];
    localStorage.setItem("changed", JSON.stringify(this.changed));
  }

  // Retire legacy pins only after the shared decision has been observed.
  // A shared marker distinguishes an explicit unpin from an untouched terminal.
  migratePins(all, listed) {
    const live = new Map(all.filter(t => t.state === "live").map(t => [t.address, t]));
    const agentsByAddress = new Map(listed.map(a => [a.address, a]));
    const pending = this.pendingPins.filter(address => {
      const terminal = live.get(address);
      const agent = agentsByAddress.get(address);
      if (!terminal || !agent) return true;
      if (terminal.labels?.["herdr.pin-migrated"] || agent.pinned) return false;
      if (!this.migratingPins.has(address)) {
        this.migratingPins.add(address);
        run("terminal.pin", { terminal: address, pinned: true });
      }
      return true;
    });
    if (pending.length === this.pendingPins.length) return;
    this.pendingPins = pending;
    if (pending.length) localStorage.setItem("pins", JSON.stringify(pending));
    else localStorage.removeItem("pins");
  }

  key(e, cx) {
    if (e.modifiers?.control || e.modifiers?.platform || e.modifiers?.alt) return;
    const scope = shared("rowan.sidebar.scope");
    const ids = new Set(Array.isArray(scope?.spaceIds) ? scope.spaceIds : []);
    const current = new Map(agents().filter(a => ids.has(a.space)).map(a => [a.address, a]));
    const list = (this.visibleAgents ?? []).map(a => current.get(a.address)).filter(Boolean);
    const index = list.findIndex(a => a.address === this.cursor);
    if (e.key === "down" || e.key === "up") {
      if (this.panelCollapsed()) this.setPanelCollapsed(false, cx);
      else if (list.length) this.cursor = list[index < 0 ? (e.key === "down" ? 0 : list.length - 1)
        : (index + (e.key === "down" ? 1 : -1) + list.length) % list.length].address;
    } else if (e.key === "enter") {
      const agent = list[index];
      if (agent) { this.cursor = null; run("pane.focus", { pane: agent.pane }); }
      else if (this.panelCollapsed()) this.setPanelCollapsed(false, cx);
    } else if (e.key === "p") {
      const agent = list[index];
      if (agent) run("terminal.pin", { terminal: agent.address, pinned: !agent.pinned });
    } else if (e.key === "left" || e.key === "right" || e.key === "escape") {
      this.cursor = null;
      run("pane.go", { direction: e.key === "left" ? "left" : "right" });
    } else return;
    cx.stop_propagation();
    cx.notify();
  }

  since(a) {
    return this.changed[a.address]?.at ?? 0;
  }

  // Looking at a done agent makes it idle; it stays with Done until you leave
  // it rather than drop away under you. Any other change moves it at once.
  hold(list) {
    const cur = list.find((a) => a.focused);
    const same = cur && cur.address === this.held?.address;
    // Arriving, or any change but done turning idle, sets what it was.
    if (!same || cur.status !== "idle") this.held = cur ? { address: cur.address, rank: RANK[cur.status] ?? 0 } : null;
  }

  rank(a) {
    const sawDone = a.address === this.held?.address && this.held.rank === RANK.done && a.status === "idle";
    return sawDone ? RANK.done : RANK[a.status] ?? 0;
  }

  sortMenu(t) {
    const on = sortOf().id;
    return v_flex()
      .w_full()
      .border_1()
      .border_color(t.border)
      .bg(t.popover)
      .text_size(12.8)
      .child(div().px(8).pt(4).pb(6).text_size(11).text_color(t.dim).child("Sort agents"))
      .children(SORTS.map((s) => h_flex()
        .id(`sort-${s.id}`)
        .h(31)
        .px(13)
        .gap(9)
        .items_center()
        .text_color(t.foreground)
        .hover((el) => el.bg(t.hover))
        .on_click(() => {
          setShared("agents.sort", s.id);
          closeOverlay(props().overlay);
        })
        .child(svg(`mods/workspace-chrome/${s.icon}.svg`).size(14).flex_none().text_color(t.muted))
        .child(div().flex_1().child(s.label))
        .when(s.id === on, (el) => el.child(svg("mods/workspace-chrome/check.svg").size(14).flex_none().text_color(t.foreground)))));
  }

  peek(addr) {
    run("terminal.peek", { terminal: addr });
  }

  // Live sub-agents of `addr`, depth first, each with the tree lines in front of it.
  tree(all, addr, lead = []) {
    const kids = all.filter((k) => k.parent === addr && k.state === "live");
    return kids.flatMap((k, i) => {
      const last = i === kids.length - 1;
      return [
        { t: k, lines: [...lead, last ? "└" : "├"] },
        ...this.tree(all, k.address, [...lead, last ? "" : "│"]),
      ];
    });
  }

  subRow(t, s, shown, compact) {
    const k = s.t;
    const st = kidStatus(k, this.listed);
    const pic = icon(k.program, 14, t.foreground);
    const on = k.address === shown;
    return h_flex()
      .id(`sub-${k.address}`)
      .pl(47)
      .pr(16)
      .h(this.rowHeight(26))
      .flex_none()
      .gap(0)
      .items_center()
      .text_size(this.font(12.5))
      .when(on, (el) => el.bg(t.raised))
      .hover((s) => s.bg(t.hover))
      .on_click(() => this.peek(k.address))
      .children(s.lines.map(l => div().self_start().mt(-4).w(9).h(17).mr(4).flex_none()
        .when(Boolean(l), el => el.border_l(1.5).border_color(t.input))
        .when(l === "└" || l === "├", el => el.border_b(1.5).rounded_bl(6))))
      .when(Boolean(pic), el => el.child(div().mr(8).child(pic)))
      .child(div().flex_1().truncate().text_color(on ? t.foreground : t.muted).child(
        // Same rule as the lead rows: the heading carries the hostname, so
        // an id of the form `nix/t13` shows as `t13`.
        k.address?.includes("/") && (k.name || "").startsWith(`${k.address.split("/")[0]}/`)
          ? k.name.slice(k.address.split("/")[0].length + 1)
          : k.name || k.template || k.program?.name || k.address))
      .child(this.status(t, { status: st }, compact));
  }

  // compact: a ! for blocked where a header already says "Needs you".
  status(t, a, compact = false) {
    const color = t[a.status] ?? t.dim;
    if (a.status === "working") return svg("mods/workspace-chrome/spinner.svg").size(12).mx(1).flex_none().text_color(t.working).spin(900);
    if (a.status === "blocked" && compact) return div().size(this.rowHeight(14) - 12).flex_none().bg(t.blocked + "26").text_size(this.font(10.5)).font_bold().text_color(t.blocked).flex().items_center().justify_center().child("!");
    if (a.status === "blocked") return div().flex_none().px(6).h(this.rowHeight(18) - 4).bg(t.blocked + "26").text_size(this.font(10.5)).font_semibold().text_color(t.blocked).flex().items_center().child("Needs you");
    if (a.status === "dormant" && compact) return div().size(this.rowHeight(14) - 12).flex_none().bg(t.muted + "22").text_size(this.font(9.5)).font_semibold().text_color(t.muted).flex().items_center().justify_center().child("z");
    if (a.status === "dormant") return div().flex_none().px(6).h(this.rowHeight(18) - 4).bg(t.muted + "22").text_size(this.font(10.5)).font_semibold().text_color(t.muted).flex().items_center().child("Sleeping");
    // Idle: a ring; done: a dot.
    if (a.status === "idle") return div().size(7).mx(3).flex_none().rounded(4).border(1.5).border_color(t.idle ?? t.dim);
    return div().size(7).mx(3).flex_none().rounded(4).bg(a.status === "done" ? color : t.dim + "00");
  }

  render(cx) {
    const t = theme();
    const metrics = shared("rowan.sidebar.metrics");
    const nominal = settings().font_size;
    this.fontSize = Number.isFinite(metrics?.fontSize) && metrics.fontSize > 0
      ? metrics.fontSize : (Number.isFinite(nominal) && nominal > 0 ? nominal : 15) * 0.8;
    if (props()?.sortMenu) return this.sortMenu(t);
    this.syncPanelSize(cx);
    const panelCollapsed = this.panelCollapsed();
    const collapsed = shared("sidebar.collapsed") === true;
    const sort = sortOf();
    const scope = shared("rowan.sidebar.scope");
    const spaceIds = new Set(Array.isArray(scope?.spaceIds) ? scope.spaceIds : []);
    const allAgents = agents();
    let list = allAgents.filter(a => spaceIds.has(a.space));
    this.listed = new Map(list.map((a) => [a.address, a.status]));
    const all = terminals();
    this.migratePins(all, allAgents);
    const shown = focused()?.agent;
    const now = Date.now();
    const terminalsByAddress = new Map(all.map((k) => [k.address, k]));
    const liveMeta = new Map();
    for (const a of list) {
      const meta = metadata(terminalsByAddress.get(a.address), now);
      if (meta) liveMeta.set(a.address, meta);
    }
    const paneList = panes();
    this.track(list, now);
    this.hold(list);
    const byPriority = sort.id === "priority";
    const urgency = new Map(list.map((a) => [a.address, Math.max(this.rank(a), ...this.tree(all, a.address).map((s) => RANK[kidStatus(s.t, this.listed)] ?? 0))]));
    const rankOf = (a) => urgency.get(a.address);
    if (byPriority) list = [...list].sort((x, y) => rankOf(y) - rankOf(x) || this.since(y) - this.since(x) || y.seq - x.seq);
    const pinned = list.filter(a => a.pinned);
    const rest = list.filter(a => !a.pinned);
    list = [...pinned, ...rest];
    setAgentOrder(list.map((a) => a.address));
    this.order = list.map(a => a.address);
    if (panelCollapsed) { this.visibleAgents = []; this.cursor = null; }

    if (panelCollapsed) return h_flex()
      .track_focus(this.handle).on_key_down((e, cx) => this.key(e, cx))
      .id("agents-panel-toggle")
      .size_full().px(8).items_center().gap(4)
      .bg(t.chrome).border_t(1).border_color(t.border)
      .text_size(this.font(11.5)).text_color(t.dim).cursor_pointer()
      .hover(el => el.text_color(t.foreground))
      .on_click((_e, cx) => this.setPanelCollapsed(false, cx))
      .child(collapsed ? `▸ ${list.length}` : `Agents ▸ ${list.length}`);

    const withKids = (a, i) => {
      const subs = collapsed ? [] : this.tree(all, a.address);
      const r = row(a, i, subs);
      if (this.folded.has(a.address)) return [r];
      return [r, ...subs.map((s) => this.subRow(t, s, shown, byPriority))];
    };

    // The fold chevron; folded, the count too, colored by the most urgent one.
    const fold = (a, subs) => {
      const sts = subs.map((s) => kidStatus(s.t, this.listed));
      const top = sts.reduce((m, s) => ((RANK[s] ?? 0) > (RANK[m] ?? 0) ? s : m), null);
      const open = !this.folded.has(a.address);
      return div()
        .id(`fold-${a.address}`)
        .h(18)
        .px(3)
        .gap(3)
        .flex()
        .items_center()
        .text_size(this.font(11))
        .text_color(open ? t.dim : (t[top] ?? t.dim))
        .cursor_pointer()
        .hover((s) => s.bg(t.hover).text_color(t.foreground))
        .on_click((_e, cx) => {
          cx.stop_propagation();
          open ? this.folded.add(a.address) : this.folded.delete(a.address);
          cx.notify();
        })
        .child(svg(`mods/workspace-chrome/chevron-${open ? "down" : "right"}.svg`).size(11).flex_none())
        .when(!open, (el) => el.child(String(subs.length)));
    };

    // A row reads "space \u00b7 detail": the detail is a tab someone named or the
    // agent's own title, never an automatic tab number unless two rows would
    // otherwise read the same.
    const tabs = new Map();
    for (const s of spaces()) for (const tab of s.tabs) tabs.set(tab.id, tab);
    const label = (a) => {
      const tab = tabs.get(a.tab);
      const live = liveMeta.get(a.address);
      const raw = (typeof live?.title === "string" && live.title) || (tab ? title(tab, lead(tab, paneList)) : a.title || a.program?.name || "");
      // The machine heading above the rows carries the hostname; an id like
      // `nix/tb88425372e98f4f` never fits the row, and the prefix hides the
      // part that matters. Show the id alone.
      const machine = a.address.includes("/") ? a.address.split("/")[0] : null;
      return machine && raw.startsWith(`${machine}/`) ? a.address.split("/").pop() : raw;
    };
    const labels = new Map(list.map((a) => [a.address, label(a)]));
    const spaceCounts = new Map();
    for (const a of list) spaceCounts.set(a.space, (spaceCounts.get(a.space) ?? 0) + 1);
    const detail = new Map(list.map((a) => {
      const text = labels.get(a.address);
      return [a.address, /^\d+$/.test(text) ? null : text];
    }));
    const seen = {};
    for (const a of list) { const k = `${scope?.labels?.[a.space] ?? a.space_name}\u0000${detail.get(a.address) ?? ""}`; seen[k] = (seen[k] ?? 0) + 1; }
    for (const a of list) {
      if (detail.get(a.address) == null && seen[`${scope?.labels?.[a.space] ?? a.space_name}\u0000`] > 1) detail.set(a.address, labels.get(a.address));
    }

    const row = (a, i, subs = []) => {
      const pic = icon(a.program, 16, t.foreground);
      const more = detail.get(a.address);
      // An agent on another machine (`vps/t7`) says which.
      const machine = a.address.includes("/") ? a.address.split("/")[0] : null;
      if (collapsed) {
        return h_flex()
          .id(`ag-${a.address}`)
          .h(this.rowHeight(26))
          .px(8)
          .flex_none()
          .items_center()
          .gap(4)
          .hover((s) => s.bg(t.hover))
          .on_click(() => run("pane.focus", { pane: a.pane }))
          .child(div().flex_1().min_w(0).whitespace_nowrap().text_right().text_color(t.muted).child(String(i + 1)))
          .child(h_flex().w(14).flex_none().items_center().justify_center().child(this.status(t, a, true)));
      }
      const when = this.since(a);
      const idle = a.status === "idle" && !a.focused;
      const isPinned = a.pinned;
      const pin = div()
        .id(`pin-${a.address}`)
        .flex_none()
        .p(2)
        .text_color(t.dim)
        .cursor_pointer()
        .hover((s) => s.bg(t.hover).text_color(t.foreground))
        .tooltip(isPinned ? "Unpin" : "Pin to the top")
        .on_click((_e, cx) => {
          cx.stop_propagation();
          run("terminal.pin", { terminal: a.address, pinned: !isPinned });
          // The row moves away from under the pointer, and no hover-out comes.
          this.hovered = null;
          cx.notify();
        })
        .child(svg(`mods/workspace-chrome/${isPinned ? "pin-off" : "pin"}.svg`).size(13));
      // A single agent in a space is represented by the workspace title and its
      // stable tag; multi-agent spaces still need the title/model lines below.
      const single = spaceCounts.get(a.space) === 1;
      const full = byPriority || isPinned || single;
      const tag = scope?.labels?.[a.space] || null;
      const labelText = labels.get(a.address);
      const titleName = single ? a.space_name || tag || labelText : null;
      const name = full ? tag || a.space_name || labelText : more ?? (/^\d+$/.test(labelText) ? a.program?.name || labelText : labelText);
      const tagName = single && tag && tag !== titleName ? tag : null;
      const info = shared("rowan.agents.details") === false ? [] : metadataLines(liveMeta.get(a.address));
      const detailsLine = info.join(" · ");
      const secondary = single ? [] : [full && more ? more : null, detailsLine || null].filter(Boolean);
      const line = h_flex()
        .id(`ag-${a.address}`)
        .px(16)
        .h(this.rowHeight(30))
        .flex_none()
        .items_center()
        .gap(9)
        .when(a.focused || this.cursor === a.address, (el) => el.bg(t.selected))
        .cursor_pointer()
        .hover((s) => s.bg(t.hover))
        .on_hover((on, cx) => {
          if (on) this.hovered = a.address;
          else if (this.hovered === a.address) this.hovered = null;
          cx.notify();
        })
        .on_click(() => run("pane.focus", { pane: a.pane }))
        .when(Boolean(pic), el => el.child(div().id(`agent-fold-${a.address}`)
          .when(subs.length > 0, el => el.on_click((_e, cx) => {
            cx.stop_propagation();
            this.folded.has(a.address) ? this.folded.delete(a.address) : this.folded.add(a.address);
            cx.notify();
          })).child(pic)))
        .child(div().flex_1().min_w(0).flex().items_center().gap(6)
          .child(div().min_w(0).truncate().text_color(idle ? t.muted : t.foreground).child(titleName ?? name))
          .when(Boolean(tagName), el => el.child(div().flex_none().text_size(this.font(10.5)).text_color(t.dim).child(tagName))))
        .when(Boolean(machine), el => el.child(div().text_size(this.font(10)).text_color(t.dim).child(machine)))
        .when(subs.length > 0, el => el.child(fold(a, subs)))
        .when(this.hovered === a.address, el => el.child(pin))
        .when(this.hovered !== a.address && Boolean(when), el => el.child(div().flex_none().text_size(this.font(11)).text_color(t.dim).child(duration(now - when))))
        .child(this.status(t, a, byPriority && !isPinned));
      return v_flex().flex_none().child(line)
        .children(secondary.map((text) => div().pl(41).pr(16).pb(3).text_size(this.font(10.5))
          .truncate().tooltip(text).text_color(t.dim).child(text)));
    };

    // Groups in list order: spaces (grouped) or priority sections. Agents of a
    // space are next to each other in agents(), so neighbours make a group.
    const groups = pinned.length ? [{ id: "pinned", label: "Pinned", status: null, members: pinned }] : [];
    for (const a of rest) {
      const r = rankOf(a) || RANK.idle;
      const id = byPriority ? `sec-${r}` : `sp-${a.space}`;
      if (groups.at(-1)?.id === id) groups.at(-1).members.push(a);
      else groups.push({ id, label: byPriority ? SECTION[r] : scope?.labels?.[a.space] || a.space_name || "", status: byPriority ? SECTION_STATUS[r] : null, members: [a] });
    }

    // A group's header; it folds the group. Folded, it says how many and the most urgent state.
    const header = (g) => {
      const open = !this.folded.has(g.id);
      const top = g.members.reduce((m, a) => ((RANK[a.status] ?? 0) > (RANK[m] ?? 0) ? a.status : m), null);
      return h_flex()
        .id(g.id)
        .px(16)
        .pt(8)
        .h(this.rowHeight(30))
        .flex_none()
        .gap(6)
        .items_center()
        .text_size(this.font(11))
        .font_medium()
        .cursor_pointer()
        .hover((s) => s.text_color(t.foreground))
        .on_click((_e, cx) => {
          open ? this.folded.add(g.id) : this.folded.delete(g.id);
          cx.notify();
        })
        .child(div().truncate().text_color(t[g.status] ?? t.dim).child(g.label))
        .when(byPriority || !open, (el) => el.child(div().text_color(t.dim).child(String(g.members.length))))
        .child(div().flex_1())
        .when(!open, (el) => el
          .when(!byPriority && top && top !== "idle", (el) => el.child(this.status(t, { status: top }, true)))
          .child(svg("mods/workspace-chrome/chevron-right.svg").size(11).flex_none().text_color(t.dim)));
    };
    const soloGroup = (g) => !byPriority && g.id !== "pinned" && g.members.length === 1;
    this.visibleAgents = collapsed ? list : groups.flatMap(g => !soloGroup(g) && this.folded.has(g.id) ? [] : g.members);
    if (!this.visibleAgents.some(a => a.address === this.cursor)) this.cursor = null;
    const rows = collapsed
      ? list.flatMap(withKids)
      : groups.flatMap((g) => soloGroup(g) ? g.members.flatMap(withKids) : [header(g), ...(this.folded.has(g.id) ? [] : g.members.flatMap(withKids))]);

    return v_flex()
      .track_focus(this.handle).on_key_down((e, cx) => this.key(e, cx))
      .size_full()
      .min_h(0)
      .bg(t.chrome)
      .border_t(1)
      .border_color(t.border)
      .text_size(this.fontSize)
      .child(
        h_flex().id("agents-panel-toggle")
          .px(8).h(this.rowHeight(28)).flex_none().items_center().gap(4)
          .cursor_pointer().hover(el => el.text_color(t.foreground))
          .on_click((_e, cx) => this.setPanelCollapsed(true, cx))
          .child(div().flex_1().text_size(this.font(11.5)).font_medium().text_color(t.dim)
            .child(collapsed ? `▾ ${list.length}` : `Agents ▾ ${list.length}`))
          .when(!collapsed, el => el.child(
            div().id("ag-sort").text_size(this.font(11)).text_color(t.dim)
              .hover(s => s.text_color(t.foreground))
              .on_click((_e, cx) => {
                cx.stop_propagation();
                openOverlay({ mod: "rowan-agents", kind: "popup", frame: "none", width: 200, height: 140, props: { sortMenu: true } });
              })
              .tooltip(`Sort agents: ${sort.label}`)
              .child(svg(`mods/workspace-chrome/${sort.icon}.svg`).size(14))))
      )
      .when(list.length === 0 && !collapsed, (el) =>
        el.child(div().px(12).text_size(this.font(12)).text_color(t.dim).child(scope ? "No agents in this herd." : "Loading herd…")),
      )
      .child(v_flex().id("ag-list").flex_1().min_h(0).overflow_y_scrollbar().mode("always").children(rows))
      .when(collapsed, el => el.child(
        h_flex().h(28).items_center().justify_center().child(
          div().id("collapse").text_size(this.font(13)).text_color(t.dim)
            .hover(s => s.text_color(t.foreground))
            .on_click(() => {
              setShared("sidebar.collapsed", false);
              run("layout.resize", { id: "sidebar", px: shared("sidebar.width") ?? 240 });
            }).child("»"),
        ),
      ));
  }
}
