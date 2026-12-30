// The keybind list (Herdr's prefix+?), grouped, filterable by typing.
// Reads keys.json through keys(); edit keys.json to change any of them.

import { View, div, svg } from "gpui-kit";
import { v_flex, h_flex, InputState, Input } from "gpui-base";
import { keys, props, closeOverlay, run, shared, setShared, theme, window } from "herdr";

const GROUPS = [
  ["herds", "Herds"], ["workspaces", "Workspaces"], ["navigate", "Navigate mode"],
  ["tabs", "Tabs"], ["panes", "Panes"], ["agents", "Agents"],
  ["terminal", "Terminal"], ["window", "Window"], ["mods", "Mods"],
];
const GROUP_TITLE = Object.fromEntries(GROUPS);

export const DEFAULT_FAVORITES = [
  "rowan-spaces.herd-prev@layout:rowan-terminal",
  "rowan-spaces.herd-next@layout:rowan-terminal",
  "rowan-spaces.active:space.rename@layout:rowan-terminal",
  "rowan-spaces.active:space.close@layout:rowan-terminal",
  "rowan-spaces.active:space.new@layout:rowan-terminal",
  "rowan-spaces.worktree-new@layout:rowan-terminal",
  "rowan-spaces.workspace-next@layout:rowan-terminal",
  "rowan-spaces.workspace-prev@layout:rowan-terminal",
  "tab.select:#@layout:rowan-terminal",
  "rowan-spaces.active:tab.prev@layout:rowan-terminal",
  "rowan-spaces.active:tab.next@layout:rowan-terminal",
  "rowan-spaces.active:tab.move:left@layout:rowan-terminal",
  "rowan-spaces.active:tab.move:right@layout:rowan-terminal",
  "rowan-spaces.active:tab.new@layout:rowan-terminal",
  "rowan-spaces.active:tab.close@layout:rowan-terminal",
  "rowan-spaces.active:tab.rename@layout:rowan-terminal",
  "rowan-spaces.active:pane.go:down@layout:rowan-terminal",
  "rowan-spaces.active:pane.go:left@layout:rowan-terminal",
  "rowan-spaces.active:pane.go:right@layout:rowan-terminal",
  "rowan-spaces.active:pane.go:up@layout:rowan-terminal",
  "rowan-spaces.active:pane.split:down@layout:rowan-terminal",
  "rowan-spaces.active:pane.split:right@layout:rowan-terminal",
  "rowan-spaces.active:pane.swap:right@layout:rowan-terminal",
  "rowan-spaces.active:pane.close@layout:rowan-terminal",
  "pane.cycle:next@layout:rowan-terminal",
  "pane.cycle:prev@layout:rowan-terminal",
  "pane.resize_mode@layout:rowan-terminal",
  "rowan-spaces.active:pane.split:*@layout:rowan-terminal",
  "rowan-spaces.active:tab.move:*@layout:rowan-terminal",
  "layout.toggle:sidebar@layout:rowan-terminal",
  "app.help@layout:rowan-terminal",
  "legacy.prefix_cancel@layout:rowan-terminal",
  "rowan-spaces.active:pane.swap:*@layout:rowan-terminal",
];

const MODIFIER_NAMES = {
  long: { ctrl: "Ctrl", alt: "Alt", shift: "Shift", cmd: "Cmd", space: "Space", escape: "Esc", left: "←", right: "→", up: "↑", down: "↓", pageup: "Page Up", pagedown: "Page Down" },
  ahk: { ctrl: "C", alt: "A", shift: "Shift", cmd: "Cmd", space: "Space", escape: "Esc", left: "←", right: "→", up: "↑", down: "↓", pageup: "Page Up", pagedown: "Page Down" },
};

export function shortcut(value, ahk = false) {
  const names = MODIFIER_NAMES[ahk ? "ahk" : "long"];
  return value.split(" ").map(stroke => stroke.split("-").map(part =>
    names[part] || (part.length === 1 ? part.toUpperCase() : part)).join("+")).join(ahk ? ", " : " then ");
}

const titleCase = text => text.replace(/[._]/g, " ").replace(/\b[a-z]/g, letter => letter.toUpperCase());

// Command-palette order: creation/open and navigation first, destructive
// actions last, so related workflows read naturally.
const ACTION_ORDER = [
  [/^(new|add|create)\b/, 10],
  [/^(open|go|show|pick|choose|select|focus|search|find)\b/, 20],
  [/\bpicker\b/, 20],
  [/^(next|previous|prev|cycle)\b/, 30],
  [/^(move|swap|split|resize|zoom)\b/, 40],
  [/^(copy|paste|edit|reload|repeat|toggle|reset|notification)\b/, 50],
  [/^rename\b/, 70],
  [/^(close|remove|delete|detach|cancel|hide)\b/, 90],
];
const actionRank = label => ACTION_ORDER.find(([pattern]) => pattern.test(label.toLowerCase()))?.[1] ?? 60;

export function describe(action) {
  const unwrapped = action.startsWith("rowan-spaces.active:") ? action.slice(20) : action;
  const labels = {
    "rowan-spaces.herd-prev": ["herds", "Previous herd"],
    "rowan-spaces.herd-next": ["herds", "Next herd"],
    "rowan-spaces.herd-add": ["herds", "New herd"],
    "rowan-spaces.workspace-prev": ["workspaces", "Previous workspace"],
    "rowan-spaces.workspace-next": ["workspaces", "Next workspace"],
    "rowan-spaces.worktree-new": ["workspaces", "New worktree"],
    "rowan-spaces.worktree-open": ["workspaces", "Open worktree"],
    "rowan-spaces.worktree-remove": ["workspaces", "Remove worktree"],
    "rowan-agents.agent-prev": ["agents", "Previous agent"],
    "rowan-agents.agent-next": ["agents", "Next agent"],
    "rowan-navigate.workspace-up": ["navigate", "Workspace direction up"],
    "rowan-navigate.workspace-down": ["navigate", "Workspace direction down"],
    "rowan-navigate.pane-left": ["navigate", "Pane direction left"],
    "rowan-navigate.pane-right": ["navigate", "Pane direction right"],
    "rowan-navigate.pane-up": ["navigate", "Pane direction up"],
    "rowan-navigate.pane-down": ["navigate", "Pane direction down"],
    "notification.open_target": ["window", "Open notification"],
    "app.help": ["window", "Show keybinds"],
    "app.settings": ["window", "Open settings"],
    "app.reload": ["window", "Reload config"],
    "app.zoom_in": ["window", "Zoom in"],
    "app.zoom_out": ["window", "Zoom out"],
    "app.zoom_reset": ["window", "Reset zoom"],
    "window.close": ["window", "Detach this window"],
    "layout.toggle:sidebar": ["window", "Toggle sidebar"],
    "mod.open:rowan-picker": ["workspaces", "Choose workspace"],
    "mod.open:rowan-navigate": ["workspaces", "Workspace picker"],
    "mod.open:rowan-goto": ["workspaces", "Go to workspace"],
    "mod.open:rowan-help": ["window", "Show keybinds"],
    "mod.open:rowan-archive": ["workspaces", "Search workspace archive"],
    "pane.copy_ref": ["panes", "Copy pane reference"],
    "pane.resize_mode": ["panes", "Resize pane mode"],
    "rowan-spaces.prefix-cancel": ["window", "Cancel prefix"],
    "legacy.prefix_cancel": ["window", "Cancel prefix"],
    "legacy.prefix_repeat": ["window", "Repeat prefix"],
    "legacy.plugin:workthreads.menu": ["workspaces", "Workthreads menu"],
    "legacy.plugin:worktrunk.open": ["workspaces", "Open worktrunk"],
    "legacy.plugin:worktrunk.open-current": ["workspaces", "Open worktrunk (current branch)"],
  };
  if (labels[unwrapped]) return labels[unwrapped];
  const [name, ...args] = unwrapped.split(":");
  const arg = args.join(" ");
  if (name === "rowan-spaces.workspace-select") return ["workspaces", `Select workspace ${arg}`];
  if (name === "rowan-spaces.herd-select") return ["herds", `Select herd ${arg}`];
  if (name === "tab.move") return ["tabs", `Move tab ${arg}`];
  if (name === "tab.select") return ["tabs", `Select tab ${arg}`];
  if (name.startsWith("rowan-navigate.")) return ["mods", `Navigate ${name.slice(15).replace("-", " ")}`];
  if (name.startsWith("pane.")) {
    const verbs = {go: "Focus pane", swap: "Swap pane", split: "Split pane", close: "Close pane", zoom: "Zoom pane", copy_ref: "Copy pane reference", resize_mode: "Resize pane mode"};
    return ["panes", `${verbs[name.slice(5)] || titleCase(name.slice(5))}${arg ? ` ${arg}` : ""}`];
  }
  if (name.startsWith("tab.") || name.startsWith("space.")) {
    const subject = name.startsWith("tab.") ? "tab" : "workspace";
    const verbs = {new: "New", close: "Close", rename: "Rename", prev: "Previous", next: "Next"};
    const verb = name.split(".")[1];
    return [subject === "tab" ? "tabs" : "workspaces", `${verbs[verb] || titleCase(verb)} ${subject}${arg ? ` ${arg}` : ""}`];
  }
  if (name.startsWith("agent.")) return ["agents", `${titleCase(name.slice(6))} agent${arg ? ` ${arg}` : ""}`];
  if (unwrapped.startsWith("send:")) return ["terminal", "Type " + JSON.stringify(unwrapped.slice(5))];
  if (name.startsWith("terminal.")) {
    const verbs = {copy: "Copy", paste: "Paste", paste_image: "Paste image", copy_mode: "Copy mode", edit_scrollback: "Edit scrollback", search: "Search"};
    return ["terminal", `${verbs[name.slice(9)] || titleCase(name.slice(9))}${arg ? ` ${arg}` : ""}`];
  }
  return [name.startsWith("rowan-") ? "mods" : "window", `${titleCase(name)}${arg ? ` ${arg}` : ""}`];
}

// Terminal is the deepest normal workflow context; mod bindings apply only
// inside their own mod and are listed separately, not as terminal bindings.
export function effectiveBindings(bindings, layoutName) {
  const priority = section => section === "terminal" ? 2 : section.startsWith("layout:") ? 1 : 0;
  const normal = bindings.filter(k => k.section === "global" || k.section === "terminal" ||
    (layoutName && k.section === `layout:${layoutName}`));
  const winners = new Map();
  for (const k of normal) {
    const previous = winners.get(k.keys);
    if (!previous || priority(k.section) > priority(previous.section)) winners.set(k.keys, k);
  }
  return [...winners.values(), ...bindings.filter(k => k.section.startsWith("mod:"))]
    .filter(k => k.action !== "terminal");
}

// Numbered tab bindings share one reference row (A+# / Alt+#) instead of
// listing nine near-identical shortcuts.
export function collapseTabSelects(bindings) {
  const out = [];
  let generic = false;
  for (const k of bindings) {
    if (/^(?:rowan-spaces\.active:)?tab\.select:\d+$/.test(k.action)) {
      if (!generic) {
        out.push({ ...k, keys: k.keys.replace(/\d+$/, "#"), action: "tab.select:#" });
        generic = true;
      }
      continue;
    }
    out.push(k);
  }
  return out;
}

// Pack groups into equal-width columns by height, allowing reordering for
// best fit and splitting a tall group with a repeated "(cont.)" header.
export function flowColumns(groups, count) {
  const columns = Math.max(1, Math.floor(count));
  const list = groups.map(([name, rows], index) => ({ name, rows, index, weight: rows.length + 1 }));
  if (!list.length) return Array.from({ length: columns }, () => []);
  const total = list.reduce((sum, group) => sum + group.weight, 0);
  const target = Math.max(1, Math.ceil(total / columns));
  const maxRows = Math.max(1, target - 1);
  const buckets = Array.from({ length: columns }, () => ({ chunks: [], weight: 0, first: Infinity }));
  const place = chunk => {
    let pick = 0;
    for (let i = 1; i < columns; i++) {
      const a = buckets[i], b = buckets[pick];
      if (a.weight < b.weight || (a.weight === b.weight && a.first > b.first)) pick = i;
    }
    const bucket = buckets[pick];
    bucket.chunks.push(chunk);
    bucket.weight += chunk.rows.length + 1;
    bucket.first = Math.min(bucket.first, chunk.index);
  };
  const ordered = [...list].sort((a, b) => b.weight - a.weight || a.index - b.index);
  const chunks = [];
  for (const group of ordered) {
    if (group.weight <= target) {
      chunks.push({ name: group.name, rows: group.rows, index: group.index, continued: false });
      continue;
    }
    for (let start = 0, part = 0; start < group.rows.length; start += maxRows, part++) {
      const rows = group.rows.slice(start, start + maxRows);
      chunks.push({ name: group.name, rows, index: group.index, continued: part > 0 });
    }
  }
  chunks.sort((a, b) => (b.rows.length + 1) - (a.rows.length + 1) || a.index - b.index || Number(a.continued) - Number(b.continued));
  for (const chunk of chunks) place(chunk);
  return [...buckets]
    .sort((a, b) => a.first - b.first)
    .map(bucket => {
      const items = [];
      for (const chunk of bucket.chunks) {
        items.push({ type: "header", name: chunk.name, continued: chunk.continued });
        for (const row of chunk.rows) items.push({ type: "row", name: chunk.name, row });
      }
      return items;
    });
}

const DIRECTIONS = ["up", "down", "left", "right"];

const ARROW = { up: "↑", down: "↓", left: "←", right: "→" };

function directionOf(row) {
  const action = row.action || "";
  const label = row.label || "";
  for (const dir of DIRECTIONS) {
    let baseAction = null;
    if (action.endsWith(`:${dir}`)) baseAction = action.slice(0, -(dir.length + 1));
    else if (action.endsWith(`-${dir}`)) baseAction = action.slice(0, -(dir.length + 1));
    if (!baseAction) continue;
    if (!label.toLowerCase().endsWith(` ${dir}`)) continue;
    return {
      dir,
      baseAction,
      baseLabel: label.slice(0, -(dir.length + 1)).trimEnd(),
    };
  }
  return null;
}

function commonPrefix(values) {
  let prefix = values[0] || "";
  for (const value of values.slice(1)) {
    let i = 0;
    while (i < prefix.length && i < value.length && prefix[i] === value[i]) i++;
    prefix = prefix.slice(0, i);
  }
  return prefix;
}

// Combine every direction family into one compact d-pad row, ordered
// Up, Down, Left, Right.
export function condenseDirectional(rows) {
  const placed = [];
  const families = new Map();
  for (const row of rows) {
    const info = directionOf(row);
    if (!info) {
      placed.push({ kind: "row", row });
      continue;
    }
    const key = [row.section, row.group, info.baseAction, info.baseLabel].join("|");
    let family = families.get(key);
    if (!family) {
      family = { kind: "family", info, rows: [] };
      families.set(key, family);
      placed.push(family);
    }
    family.rows.push({ ...row, direction: info.dir });
  }
  const out = [];
  for (const item of placed) {
    if (item.kind === "row") {
      out.push(item.row);
      continue;
    }
    const directions = [...new Set(item.rows.map(row => row.direction))];
    if (item.rows.length < 2 || directions.length < 2) {
      out.push(...item.rows);
      continue;
    }
    const ordered = DIRECTIONS.filter(dir => directions.includes(dir));
    const byDirection = new Map(item.rows.map(row => [row.direction, row]));
    const orderedRows = ordered.map(dir => byDirection.get(dir));
    const prefix = commonPrefix(orderedRows.map(row => row.shortcut));
    const arrowOnly = orderedRows.every(row => row.shortcut.slice(prefix.length) === ARROW[row.direction]);
    const combinedShortcut = arrowOnly
      ? prefix + ordered.map(dir => ARROW[dir]).join("")
      : prefix + orderedRows.map(row => row.shortcut.slice(prefix.length) + ARROW[row.direction]).join(" ");
    const first = orderedRows[0];
    const sourceFavoriteKeys = [...new Set(item.rows.map(row => `${row.action}@${row.section}`))];
    out.push({
      ...first,
      action: `${item.info.baseAction}:*`,
      keys: ordered.join(","),
      label: item.info.baseLabel,
      shortcut: combinedShortcut,
      directions: ordered,
      favoriteKeys: [...new Set([...sourceFavoriteKeys, `${item.info.baseAction}:*@${first.section}`])],
    });
  }
  return out;
}


export default class Help extends View {
  init(_props, cx) {
    this.filter = "";
    this.hovered = null;
    this.bodyWidth = 0;
    this.bodyHeight = 0;
    this.input = InputState.new({ placeholder: "Filter keybinds…" });
    this.input.on("change", (_e, cx) => { this.filter = this.input.value(); cx.notify(); });
    this.handle = cx.focus_handle();
    if (!props()?.panel) {
      this.input.focus();
      cx.timer.after(600, () => this.input.focus());
    }
  }

  render(cx) {
    const t = theme();
    const panel = Boolean(props()?.panel);
    const ahk = shared("help.notation") === "ahk";
    const savedZoom = Number(shared("help.panelZoom"));
    const zoom = Number.isFinite(savedZoom) ? Math.min(1.6, Math.max(0.8, savedZoom)) : 1;
    const f = this.filter.toLowerCase();
    const layoutName = window()?.layout_name;
    const favoriteKey = k => `${k.action}@${k.section}`;
    const favoriteId = k => `keybind-star-${favoriteKey(k).replace(/[^a-zA-Z0-9_-]/g, "_")}`;
    const normalizeFavoriteKey = key => key.replace(/^mod\.open:rowan-help@/, "app.help@");
    const storedFavorites = shared("help.favorites");
    const favorites = new Set((Array.isArray(storedFavorites) ? storedFavorites : DEFAULT_FAVORITES).map(normalizeFavoriteKey));
    const favoritesOnly = shared("help.favoritesOnly") === true;
    const rowFavoriteKeys = k => k.favoriteKeys || [favoriteKey(k)];
    const isFavorite = k => rowFavoriteKeys(k).some(key => favorites.has(key));
    const all = collapseTabSelects(effectiveBindings(keys(), layoutName)).map(k => ({
      ...k, group: describe(k.action)[0],
      label: k.action === "rowan-spaces.prefix-cancel" && !k.keys.includes(" ") ? "Prefix" : describe(k.action)[1],
      shortcut: shortcut(k.keys, ahk),
    })).filter(k => !f || `${k.keys} ${k.shortcut} ${k.label} ${k.action} ${k.section}`.toLowerCase().includes(f));
    const condensed = condenseDirectional(all);
    const matchedFavoriteKeys = new Set(condensed.flatMap(rowFavoriteKeys));
    const unassigned = favoritesOnly ? [...favorites]
      .filter(key => !matchedFavoriteKeys.has(key))
      .map(key => {
        const at = key.lastIndexOf("@");
        const action = at > 0 ? key.slice(0, at) : key;
        const section = at > 0 ? key.slice(at + 1) : "";
        if (action.endsWith(":*")) return null;
        const [group, label] = describe(action);
        return {
          action, section, keys: "", group: action.startsWith("rowan-navigate.") ? "navigate" : group,
          label, shortcut: "—", favoriteKeys: [key], unassigned: true,
        };
      })
      .filter(Boolean) : [];
    const visible = favoritesOnly ? [...condensed.filter(isFavorite), ...unassigned] : condensed;
    const rowLabel = k => k.label + (k.section.startsWith("mod:") && k.section !== "mod:rowan-navigate" ? ` (in ${k.section.slice(4)} mod)` : k.section === "terminal" ? " (terminal)" : "");
    const sortLabel = k => rowLabel(k).toLowerCase();
    const groups = GROUPS.map(([name]) => [name, visible.filter(k => k.group === name)
      .sort((a, b) => {
        const ar = actionRank(a.label), br = actionRank(b.label);
        if (ar !== br) return ar - br;
        const al = sortLabel(a), bl = sortLabel(b);
        if (al !== bl) return al < bl ? -1 : 1;
        if (a.shortcut !== b.shortcut) return a.shortcut < b.shortcut ? -1 : 1;
        return 0;
      })])
      .filter(([, rows]) => rows.length > 0);
    const groupTitle = name => GROUP_TITLE[name] ?? titleCase(name);
    const legend = ahk ? "C Ctrl · A Alt · ↑↓←→" : "↑↓←→";
    const setZoom = value => {
      setShared("help.panelZoom", Math.round(Math.min(1.6, Math.max(0.8, value)) * 20) / 20);
      cx.notify();
    };
    const setAhk = value => {
      setShared("help.notation", value ? "ahk" : "standard");
      cx.notify();
    };
    const toggleFavoritesOnly = () => {
      setShared("help.favoritesOnly", !favoritesOnly);
      cx.notify();
    };
    const toggleFavorite = k => {
      const keys = rowFavoriteKeys(k);
      const raw = Array.isArray(shared("help.favorites")) ? shared("help.favorites") : DEFAULT_FAVORITES;
      const current = raw.map(normalizeFavoriteKey);
      const has = keys.some(key => current.includes(key));
      const next = has ? current.filter(item => !keys.includes(item)) : [...current, favoriteKey(k)];
      setShared("help.favorites", next);
      cx.notify();
    };
    if (panel) {
      const bodySize = 12 * zoom;
      const groupSize = 11 * zoom;
      const rowHeight = (favoritesOnly ? 21 : 23) * zoom;
      const starWidth = Math.ceil(bodySize * 1.9);
      const button = (id, label, hint, action, active = false) => div().id(id).flex_none().h(26).px(7).rounded(6)
        .border_1().border_color(active ? t.accent : t.border).bg(active ? t.selected : t.surface).text_size(11).text_color(t.foreground)
        .cursor_pointer().hover(e => e.bg(t.hover)).tooltip(hint).on_click(action).child(label);
      const iconButton = (id, icon, hint, action) => div().id(id).flex_none().h(26).w(26).rounded(6)
        .items_center().justify_center().border_1().border_color(t.border).bg(t.surface)
        .cursor_pointer().hover(e => e.bg(t.hover)).tooltip(hint).on_click(action)
        .child(svg(icon).size(14).text_color(t.foreground));
      const cellWidth = text => Math.max(...Array.from(text).map(ch => /[←→↑↓·]/.test(ch) ? 0.82 : 0.62)) * bodySize * Array.from(text).length;
      const measuredWidth = this.bodyWidth > 120 ? this.bodyWidth : 1400;
      const measuredHeight = this.bodyHeight > 48 ? this.bodyHeight : 250;
      const headerHeight = Math.max(12, Math.round(groupSize * 1.5));
      const bodyAvailable = Math.max(40, measuredHeight - 16);
      const packedHeight = count => flowColumns(groups, count).reduce((max, column) => Math.max(max,
        column.reduce((sum, item) => sum + (item.type === "header" ? headerHeight : rowHeight) + 1, 0)), 0);
      const maxColumnsByWidth = Math.max(1, Math.min(6, Math.floor((measuredWidth - 12) / (260 * zoom))));
      const maxUsefulColumns = Math.max(1, Math.ceil((visible.length + groups.length) / 2));
      const widthCap = Math.min(maxColumnsByWidth, maxUsefulColumns);
      let columnCount = 0;
      const fitBudget = bodyAvailable * 1.12;
      for (let candidate = 1; candidate <= widthCap; candidate++) {
        if (packedHeight(candidate) <= fitBudget) { columnCount = candidate; break; }
      }
      const fitLimited = packedHeight(widthCap) > bodyAvailable * 1.15;
      if (!columnCount) columnCount = widthCap;
      const columns = flowColumns(groups, columnCount);
      const fitShape = `${visible.length}|${groups.length}|${zoom}|${favoritesOnly}|${f}`;
      if (fitLimited) {
        const desired = Math.min(600, Math.ceil(packedHeight(widthCap) + 80));
        const resizeKey = `${fitShape}|${desired}|${measuredHeight}`;
        if (desired > measuredHeight + 38 && this.fitResizeKey !== resizeKey) {
          this.fitResizeKey = resizeKey;
          run("layout.resize", { id: "keybinds-panel", px: desired });
        }
      }
      const bodyContent = visible.length === 0 && favoritesOnly
        ? div().py(12).text_color(t.dim).child(f ? "No favorites match this filter." : "No favorites yet — star a shortcut with ☆.")
        : h_flex().items_start().w_full().gap(favoritesOnly ? 14 : Math.round(18 * zoom)).children(
            columns.filter(column => column.length > 0).map(column => {
              const rowsInColumn = column.filter(item => item.type === "row").map(item => item.row);
              const shortcutWidth = Math.ceil(Math.max(...rowsInColumn.map(k => cellWidth(k.shortcut)), 16)) + 10;
              return v_flex().flex_1().min_w(0).gap(1)
                .children(column.map(item => {
                  if (item.type === "header") {
                    return div().text_size(groupSize).font_medium().text_color(t.dim)
                      .child(groupTitle(item.name) + (item.continued ? " (cont.)" : ""));
                  }
                  const k = item.row;
                  const rowKey = favoriteKey(k);
                  const starred = isFavorite(k);
                  const rowId = `keybind-row-${rowKey.replace(/[^a-zA-Z0-9_-]/g, "_")}`;
                  const showStar = starred || this.hovered === rowKey;
                  return h_flex().id(rowId).min_h(rowHeight).items_center().gap(6)
                    .on_hover((on, cx) => {
                      if (on) this.hovered = rowKey;
                      else if (this.hovered === rowKey) this.hovered = null;
                      cx.notify();
                    })
                    .child(div().flex_none().w(starWidth).h(rowHeight).items_center().justify_center()
                      .when(showStar, e => e.child(div().id(favoriteId(k)).flex_none()
                        .size_full().items_center().justify_center().cursor_pointer()
                        .tooltip(starred ? "Remove favorite" : "Favorite shortcut")
                        .text_size(bodySize).text_color(starred ? t.accent : t.dim)
                        .hover(e => e.text_color(t.foreground)).on_click(() => toggleFavorite(k))
                        .child(starred ? "★" : "☆"))))
                    .child(div().w(shortcutWidth).flex_none().text_size(bodySize).text_color(t.accent).child(k.shortcut))
                    .child(div().flex_1().min_w(0).text_size(bodySize).text_color(t.foreground).child(rowLabel(k)));
                }));
            }),
          );
      const body = v_flex().flex_1().min_h(0).overflow_y_scrollbar().px(14).pt(8).pb(6).child(bodyContent);
      return v_flex()
        .id("keybinds-panel")
        .track_focus(this.handle)
        .on_key_down((e, cx) => {
          if (e.key === "escape") {
            run("layout.hide", { id: "keybinds-panel" });
            cx.stop_propagation();
          }
        })
        .size_full().min_h(0)
        .bg(t.popover).text_size(bodySize)
        .when(!layoutName, e => e.child(div().px(14).pt(8).text_color(t.dim).child("Layout unavailable; layout-specific shortcuts are not shown.")))
        .child(v_flex().flex_1().min_h(0).min_w(0)
          .on_size_change((size, cx) => {
            const w = Math.round(size.width), h = Math.round(size.height);
            if (w !== this.bodyWidth || h !== this.bodyHeight) {
              this.bodyWidth = w;
              this.bodyHeight = h;
              cx.notify();
            }
          })
          .child(body))
        .child(h_flex().flex_none().min_h(38).py(5).px(14).gap(8).items_center().border_t_1().border_color(t.border)
          .child(h_flex().flex_1().min_w(0).gap(8).items_center()
            .child(div().flex_none().text_size(13).font_semibold().text_color(t.foreground).child("Keybinds"))
            .child(Input.new(this.input).h(26).w(220).flex_none().px(8).rounded(6).border_1().border_color(t.accent).bg(t.background).text_size(11.5).text_color(t.foreground)))
          .child(div().flex_none().text_size(10.5).text_color(fitLimited ? (t.blocked || t.accent) : t.dim)
            .child(fitLimited ? "Not all keybinds fit — scroll or enlarge" : legend))
          .child(h_flex().flex_1().min_w(0).gap(8).items_center().justify_end()
            .child(button("keybinds-favorites-toggle", favoritesOnly ? "★" : "☆", favoritesOnly ? "Show all keybinds" : "Show favorites only", toggleFavoritesOnly, favoritesOnly))
            .child(button("keybinds-format", ahk ? "AHK" : "Standard", "Toggle shortcut notation", () => setAhk(!ahk)))
            .child(button("keybinds-zoom-out", "A−", "Smaller key text", () => setZoom(zoom - 0.1)))
            .child(button("keybinds-zoom-reset", `${Math.round(zoom * 100)}%`, "Reset keybind text size", () => setZoom(1)))
            .child(button("keybinds-zoom-in", "A+", "Larger key text", () => setZoom(zoom + 0.1)))
            .child(iconButton("keybinds-settings", "mods/workspace-chrome/settings.svg", "Open Keybinds settings", () => run("app.settings", { section: "keybinds" })))));
    }
    return v_flex()
      .id("help")
      .track_focus(this.handle)
      .on_key_down((e, cx) => {
        if (e.key === "escape") return closeOverlay(props().overlay);
      })
      .size_full()
      .min_h(0)
      .p(18)
      .gap(14)
      .bg(t.popover)
      .text_size(12)
      .child(
        h_flex()
          .h(22)
          .items_center()
          .justify_between()
          .child(div().text_size(15).font_semibold().text_color(t.foreground).child("Keybinds"))
          .child(div().text_size(11).text_color(t.dim).child("Esc")),
      )
      .when(!layoutName, e => e.child(div().text_color(t.dim).child("Layout unavailable; layout-specific shortcuts are not shown.")))
      .child(Input.new(this.input).h(36).flex_none().px(10).rounded(9).border_1().border_color(t.accent).bg(t.background).text_size(12.8).text_color(t.foreground))
      .child(
        v_flex()
          .flex_1()
          .min_h(0)
          .overflow_y_scrollbar()
          .py(2)
          .gap(10)
          .children(
            groups.map(([name, rows]) =>
              v_flex()
                .gap(2)
                .child(div().text_size(11.5).font_medium().text_color(t.dim).child(groupTitle(name)))
                .children(
                  rows.map((k) =>
                    h_flex()
                      .h(32)
                      .px(8)
                      .rounded(7)
                      .items_center()
                      .child(div().w(220).flex_none().text_color(t.accent).child(k.shortcut))
                      .child(div().text_color(t.foreground).child(rowLabel(k))),
                  ),
                ),
            ),
          ),
      );
  }
}
