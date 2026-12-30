// The keybind list (Herdr's prefix+?), grouped, filterable by typing.
// Reads keys.json through keys(); edit keys.json to change any of them.

import { View, div } from "gpui-kit";
import { v_flex, h_flex, InputState, Input } from "gpui-base";
import { keys, props, closeOverlay, run, shared, setShared, theme, window } from "herdr";

const GROUPS = [
  ["herds", "Herds"], ["workspaces", "Workspaces"], ["tabs", "Tabs"], ["panes", "Panes"],
  ["agents", "Agents"], ["terminal", "Terminal"], ["window", "Window"], ["mods", "Mods"],
];
const GROUP_TITLE = Object.fromEntries(GROUPS);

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
    "legacy.plugin:worktrunk.open-current": ["workspaces", "Open worktrunk from current branch"],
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

export default class Help extends View {
  init(_props, cx) {
    this.filter = "";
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
    const all = effectiveBindings(keys(), layoutName).map(k => ({
      ...k, group: describe(k.action)[0],
      label: k.action === "rowan-spaces.prefix-cancel" && !k.keys.includes(" ") ? "Prefix" : describe(k.action)[1],
      shortcut: shortcut(k.keys, ahk),
    })).filter(k => !f || `${k.keys} ${k.shortcut} ${k.label} ${k.action} ${k.section}`.toLowerCase().includes(f));
    const groups = GROUPS.map(([name]) => [name, all.filter(k => k.group === name)])
      .filter(([, rows]) => rows.length > 0);
    const rowLabel = k => k.label + (k.section.startsWith("mod:") ? ` (in ${k.section.slice(4)} mod)` : k.section === "terminal" ? " (terminal)" : "");
    const groupTitle = name => GROUP_TITLE[name] ?? titleCase(name);
    const legend = ahk
      ? "C = Ctrl · A = Alt · Shift = Shift · ← Left · → Right · ↑ Up · ↓ Down · Esc Escape"
      : "← Left · → Right · ↑ Up · ↓ Down · Esc Escape";
    const setZoom = value => {
      setShared("help.panelZoom", Math.round(Math.min(1.6, Math.max(0.8, value)) * 20) / 20);
      cx.notify();
    };
    const setAhk = value => {
      setShared("help.notation", value ? "ahk" : "standard");
      cx.notify();
    };
    if (panel) {
      const bodySize = 12 * zoom;
      const groupSize = 11 * zoom;
      const rowHeight = 23 * zoom;
      const shortcutWidth = 172 * zoom;
      const groupWidth = 320 * zoom;
      const button = (id, label, hint, action) => div().id(id).h(26).px(7).rounded(6)
        .border_1().border_color(t.border).bg(t.surface).text_size(11).text_color(t.foreground)
        .cursor_pointer().hover(e => e.bg(t.hover)).tooltip(hint).on_click(action).child(label);
      return v_flex()
        .id("keybinds-panel")
        .track_focus(this.handle)
        .on_key_down((e, cx) => {
          if (e.key === "escape") {
            run("layout.hide", { id: "keybinds-panel" });
            cx.stop_propagation();
          }
        })
        .size_full().min_h(0).px(14).py(9).gap(7)
        .bg(t.popover).text_size(bodySize)
        .child(h_flex().min_h(28).flex_none().gap(8).items_center()
          .child(div().text_size(14).font_semibold().text_color(t.foreground).child("Keybinds"))
          .child(Input.new(this.input).h(26).w(240).px(8).rounded(6).border_1().border_color(t.accent).bg(t.background).text_size(11.5).text_color(t.foreground))
          .child(div().flex_1())
          .child(button("keybinds-format", ahk ? "AHK" : "Standard", "Toggle shortcut notation", () => setAhk(!ahk)))
          .child(button("keybinds-zoom-out", "A−", "Smaller key text", () => setZoom(zoom - 0.1)))
          .child(button("keybinds-zoom-in", "A+", "Larger key text", () => setZoom(zoom + 0.1)))
          .child(button("keybinds-close", "Esc", "Hide keybinds", () => run("layout.hide", { id: "keybinds-panel" }))))
        .when(!layoutName, e => e.child(div().text_color(t.dim).child("Layout unavailable; layout-specific shortcuts are not shown.")))
        .child(v_flex().flex_1().min_h(0).overflow_y_scrollbar().child(
          h_flex().items_start().flex_wrap().gap(22).children(groups.map(([name, rows]) =>
            v_flex().w(groupWidth).flex_none().gap(1)
              .child(div().text_size(groupSize).font_medium().text_color(t.dim).child(groupTitle(name)))
              .children(rows.map(k => h_flex().h(rowHeight).items_center().gap(8)
                .child(div().w(shortcutWidth).flex_none().truncate().text_size(bodySize).text_color(t.accent).child(k.shortcut))
                .child(div().flex_1().truncate().text_size(bodySize).text_color(t.foreground).child(rowLabel(k)))))))))
        .child(h_flex().flex_none().gap(12).items_center().text_size(10.5).text_color(t.dim)
          .child(div().flex_1().truncate().child(legend))
          .child(div().child(`${Math.round(zoom * 100)}%`)));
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
