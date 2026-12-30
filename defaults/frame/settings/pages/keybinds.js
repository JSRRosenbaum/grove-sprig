import { div } from "gpui-kit";
import { v_flex, h_flex, InputState, Input } from "gpui-base";
import { run, keys, window, shared, setShared } from "herdr";

const GROUPS = [
  ["herds", "Herds"], ["workspaces", "Workspaces"], ["navigate", "Navigate mode"],
  ["tabs", "Tabs"], ["panes", "Panes"], ["agents", "Agents"],
  ["terminal", "Terminal"], ["window", "Window"], ["mods", "Mods"],
];
const GROUP_TITLE = Object.fromEntries(GROUPS);

function shortcut(value, ahk) {
  const names = ahk
    ? { ctrl: "C", alt: "A", shift: "Shift", cmd: "Cmd", space: "Space", escape: "Esc", left: "←", right: "→", up: "↑", down: "↓", pageup: "Page Up", pagedown: "Page Down" }
    : { ctrl: "Ctrl", alt: "Alt", shift: "Shift", cmd: "Cmd", space: "Space", escape: "Esc", left: "←", right: "→", up: "↑", down: "↓", pageup: "Page Up", pagedown: "Page Down" };
  return value.split(" ").map(stroke => stroke.split("-").map(part =>
    names[part] || (part.length === 1 ? part.toUpperCase() : part)).join("+")).join(ahk ? ", " : " then ");
}

const titleCase = text => text.replace(/[._]/g, " ").replace(/\b[a-z]/g, letter => letter.toUpperCase());

function describe(action) {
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
  if (name.startsWith("rowan-navigate.")) return ["navigate", `Pane direction ${name.slice(15)}`];
  if (name.startsWith("pane.")) {
    const verbs = { go: "Focus pane", swap: "Swap pane", split: "Split pane", close: "Close pane", zoom: "Zoom pane", copy_ref: "Copy pane reference", resize_mode: "Resize pane mode" };
    return ["panes", `${verbs[name.slice(5)] || titleCase(name.slice(5))}${arg ? ` ${arg}` : ""}`];
  }
  if (name.startsWith("tab.") || name.startsWith("space.")) {
    const subject = name.startsWith("tab.") ? "tab" : "workspace";
    const verbs = { new: "New", close: "Close", rename: "Rename", prev: "Previous", next: "Next" };
    const verb = name.split(".")[1];
    return [subject === "tab" ? "tabs" : "workspaces", `${verbs[verb] || titleCase(verb)} ${subject}${arg ? ` ${arg}` : ""}`];
  }
  if (name.startsWith("agent.")) return ["agents", `${titleCase(name.slice(6))} agent${arg ? ` ${arg}` : ""}`];
  if (unwrapped.startsWith("send:")) return ["terminal", "Type " + JSON.stringify(unwrapped.slice(5))];
  if (name.startsWith("terminal.")) {
    const verbs = { copy: "Copy", paste: "Paste", paste_image: "Paste image", copy_mode: "Copy mode", edit_scrollback: "Edit scrollback", search: "Search" };
    return ["terminal", `${verbs[name.slice(9)] || titleCase(name.slice(9))}${arg ? ` ${arg}` : ""}`];
  }
  return [name.startsWith("rowan-") ? "mods" : "window", `${titleCase(name)}${arg ? ` ${arg}` : ""}`];
}

function effectiveBindings(bindings, layoutName) {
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

function collapseTabSelects(bindings) {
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

export const keybindsPage = {
  initKeybinds() {
    if (this.keybindInput) return;
    this.keybindFilter = "";
    this.keybindInput = InputState.new({ placeholder: "Filter keybinds…" });
    this.keybindInput.on("change", (_e, cx) => { this.keybindFilter = this.keybindInput.value(); cx.notify(); });
  },

  keybinds(t, cx) {
    this.initKeybinds();
    const f = String(this.keybindFilter ?? "").toLowerCase();
    const ahk = shared("help.notation") === "ahk";
    const layoutName = window()?.layout_name;
    const all = collapseTabSelects(effectiveBindings(keys(), layoutName)).map(k => ({
      ...k, group: describe(k.action)[0],
      label: k.action === "rowan-spaces.prefix-cancel" && !k.keys.includes(" ") ? "Prefix" : describe(k.action)[1],
      shortcut: shortcut(k.keys, ahk),
    })).filter(k => !f || `${k.keys} ${k.shortcut} ${k.label} ${k.action} ${k.section}`.toLowerCase().includes(f));
    const groups = GROUPS.map(([name]) => [name, all.filter(k => k.group === name)
      .sort((a, b) => a.label.localeCompare(b.label) || a.shortcut.localeCompare(b.shortcut))])
      .filter(([, rows]) => rows.length > 0);
    const toggleNotation = () => {
      setShared("help.notation", ahk ? "standard" : "ahk");
      cx?.notify?.();
    };
    const toggleButton = div().id("st-keybinds-notation").flex_none().px(10).h(30).rounded(6)
      .border_1().border_color(t.border).bg(t.control).flex().items_center().cursor_pointer()
      .text_size(12).font_medium().text_color(t.foreground)
      .hover((s) => s.bg(t.controlHover)).on_click(() => toggleNotation()).child(ahk ? "AHK" : "Standard");
    const list = groups.length === 0
      ? div().px(14).py(12).text_size(12.5).text_color(t.muted).child("No keybinds match this filter.")
      : v_flex().gap(16).children(groups.map(([name, rows]) => {
          const row = k => {
            const suffix = k.section.startsWith("mod:") && k.section !== "mod:rowan-navigate"
              ? ` (in ${k.section.slice(4)} mod)`
              : k.section === "terminal" ? " (terminal)" : "";
            return h_flex().min_h(24).items_center().gap(12).px(2)
              .child(div().w(210).flex_none().truncate().text_size(12.5).text_color(t.accent).child(k.shortcut))
              .child(div().flex_1().min_w(0).truncate().text_size(12.5).text_color(t.foreground).child(k.label + suffix));
          };
          return v_flex().gap(4)
            .child(div().text_size(11.5).font_medium().text_color(t.dim).child(GROUP_TITLE[name] ?? titleCase(name)))
            .children(rows.map(row));
        }));
    return v_flex().w_full().gap(18)
      .child(v_flex().w_full().gap(10)
        .child(this.heading(t, "Keybinds", `${all.length} shown`))
        .child(h_flex().w_full().gap(8).items_center()
          .child(div().flex_1().min_w(0).child(Input.new(this.keybindInput).h(30).w_full().px(10).rounded(6)
            .border_1().border_color(t.accent).bg(t.background).text_size(12.5).text_color(t.foreground)))
          .child(toggleButton))
        .child(div().id("st-keybinds-scroll").w_full()
          .on_scroll_wheel((_e, cx) => cx.stop_propagation())
          .child(div().id("st-keybinds-list").w_full().h(340).overflow_y_scrollbar()
            .rounded(8).border_1().border_color(t.subtleBorder).bg(t.card).p(12).child(list))))
      .child(this.group(t, "Keybinds", [
        this.row(t, "Reset defaults", "Restore the shipped default keybindings. Your current keys.json and legacy profile are kept as backups.",
          this.button(t, "st-keybinds-reset", "Reset defaults", () => run("app.reset_keys"))),
      ], "The searchable list above reads the effective shortcuts for the current layout and machine profile. Reset defaults changes the key files; backups stay beside them."));
  },
};
