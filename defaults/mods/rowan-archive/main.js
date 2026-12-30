// Searchable archive of closed workspaces and the terminal sessions they held.
import { View, div, svg } from "gpui-kit";
import { v_flex, h_flex, InputState, Input } from "gpui-base";
import { theme, props, closeOverlay, run, appHome } from "herdr";
import * as fs from "fs/promises";

const MONO = "JetBrains Mono";
const ARCHIVE_DIR = () => `${appHome()}/data/archives`;
const wordsOf = (query) => String(query ?? "").trim().toLowerCase().split(/\s+/).filter(Boolean);

function textOf(entry) {
  const space = entry?.space ?? {};
  const parts = [space.id, space.name, space.folder, space.machine, space.branch, space.status];
  for (const tab of space.tabs ?? []) {
    parts.push(tab.id, tab.name, tab.status);
    for (const pane of tab.panes ?? []) {
      parts.push(pane.pane, pane.terminal, pane.pane_name, pane.title, pane.name, pane.cwd, pane.branch, pane.status, pane.agent);
    }
  }
  for (const terminal of entry?.terminals ?? []) {
    parts.push(terminal.terminal, terminal.title, terminal.name, terminal.cwd, terminal.branch, terminal.status, terminal.agent, terminal.parent, terminal.output);
    for (const [key, value] of Object.entries(terminal.program ?? {})) parts.push(key, value);
  }
  return parts.filter((part) => part != null).join(" ").toLowerCase();
}

export function matches(entry, words) {
  if (!words.length) return true;
  const text = textOf(entry);
  return words.every((word) => text.includes(word));
}

function excerpt(entry, words) {
  if (!words.length) return "";
  const text = textOf(entry);
  const at = text.indexOf(words[0]);
  if (at < 0) return "";
  const source = [entry?.space?.name, entry?.space?.folder, ...(entry?.terminals ?? []).flatMap((t) => [t.title, t.output])]
    .filter(Boolean).join("\n");
  const lower = source.toLowerCase();
  const hit = lower.indexOf(words[0]);
  if (hit < 0) return "";
  const start = Math.max(0, hit - 30);
  const line = source.slice(start, hit + words[0].length + 100).replace(/\s+/g, " ").trim();
  return `${start > 0 ? "…" : ""}${line}${hit + words[0].length + 100 < source.length ? "…" : ""}`;
}

export function stamp(ms) {
  const date = new Date(Number(ms) || 0);
  if (Number.isNaN(date.getTime()) || !ms) return "unknown time";
  const now = Date.now();
  const delta = Math.max(0, now - date.getTime());
  const minutes = Math.floor(delta / 60000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}h ago`;
  const pad = (value) => String(value).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

const titleOf = (entry) => entry?.space?.name || entry?.space?.folder || "untitled workspace";
const tagOf = (entry) => entry?.space?.id || "";
const locals = (entry) => {
  const terminals = entry?.terminals ?? [];
  const agents = terminals.filter((t) => t.agent || t.status).length;
  const tabs = entry?.space?.tabs?.length ?? 0;
  return `${tabs} tab${tabs === 1 ? "" : "s"} · ${terminals.length} session${terminals.length === 1 ? "" : "s"}${agents ? ` · ${agents} agent${agents === 1 ? "" : "s"}` : ""}`;
};

export default class Archive extends View {
  init(_props, cx) {
    this.entries = [];
    this.loading = true;
    this.error = "";
    this.query = "";
    this.at = 0;
    this.scroll = 0;
    this.selected = null;
    this.handle = cx.focus_handle();
    this.handle.focus();
    this.input = InputState.new({ placeholder: "Search archived workspaces and sessions…" });
    this.input.on("change", (_e, cx) => {
      this.query = this.input.value();
      this.at = 0;
      this.scroll = 0;
      cx.notify();
    });
    this.input.on("submit", () => this.openSelected(cx));
    cx.timer.after(500, () => this.input.focus());
    this.input.focus();
    cx.spawn(async (cx) => {
      await this.load();
      cx.notify();
    });
  }

  async load() {
    const entries = [];
    try {
      const names = await fs.readdir(ARCHIVE_DIR(), { withFileTypes: true });
      for (const dirent of names) {
        if (dirent.is_dir || !/\.json$/i.test(dirent.name)) continue;
        try {
          const raw = await fs.readFile(`${ARCHIVE_DIR()}/${dirent.name}`, "utf8");
          const entry = JSON.parse(raw);
          if (entry?.schema === 1 && entry.space && Array.isArray(entry.terminals)) entries.push(entry);
        } catch {}
      }
    } catch (error) {
      if (error?.code !== "ENOENT") this.error = error?.message ?? String(error);
    }
    this.entries = entries.sort((a, b) => Number(b.archivedAt ?? 0) - Number(a.archivedAt ?? 0));
    this.loading = false;
  }

  rows() {
    const words = wordsOf(this.query);
    return this.entries.filter((entry) => matches(entry, words));
  }

  openSelected(cx) {
    if (this.selected) return;
    const rows = this.rows();
    const entry = rows[Math.max(0, Math.min(this.at, rows.length - 1))];
    if (!entry) return;
    this.selected = entry;
    this.handle.focus();
    cx.notify();
  }

  back(cx) {
    this.selected = null;
    this.handle.focus();
    this.input.focus();
    cx.notify();
  }

  reopen(cx) {
    const entry = this.selected;
    if (!entry?.space) return;
    const args = { machine: entry.space.machine ?? "" };
    if (entry.space.named && entry.space.name) args.name = entry.space.name;
    if (entry.space.folder) args.folder = entry.space.folder;
    closeOverlay(props().overlay);
    run("space.new", args);
    cx.notify();
  }

  key(event, cx) {
    const key = event.key;
    const rows = this.rows();
    if (this.selected) {
      if (key === "escape" || key === "backspace" || key === "left") this.back(cx);
      else if (key === "enter" || key === "r") this.reopen(cx);
      else return;
      cx.stop_propagation();
      return;
    }
    if (key === "escape") {
      if (this.query) { this.query = ""; this.input.set_value(""); this.at = 0; cx.notify(); }
      else closeOverlay(props().overlay);
    } else if (key === "down" || key === "j") {
      this.at = Math.min(Math.max(0, rows.length - 1), this.at + 1);
    } else if (key === "up" || key === "k") {
      this.at = Math.max(0, this.at - 1);
    } else if (key === "enter") {
      this.openSelected(cx);
    } else return;
    cx.stop_propagation();
    cx.notify();
  }

  listRow(entry, index, t) {
    const on = index === this.at;
    const words = wordsOf(this.query);
    const hint = excerpt(entry, words);
    return v_flex().id(`archive-${entry.space.id || index}`).flex_none().px(10).py(8).gap(2).rounded(7).cursor_pointer()
      .when(on, (el) => el.bg(t.hover))
      .hover((s) => s.bg(t.hover))
      .on_click((_e, cx) => { this.at = index; this.selected = entry; this.handle.focus(); cx.notify(); })
      .child(h_flex().gap(8).items_center()
        .child(svg("mods/workspace-chrome/clock.svg").size(13).flex_none().text_color(t.dim))
        .child(div().text_size(13).font_medium().text_color(t.foreground).truncate().child(titleOf(entry)))
        .when(tagOf(entry), (el) => el.child(div().text_size(11).text_color(t.dim).child(tagOf(entry))))
        .child(div().flex_1())
        .child(div().text_size(11).text_color(t.dim).child(stamp(entry.archivedAt))))
      .child(h_flex().gap(8).pl(21).items_center().text_size(11.5).text_color(t.muted)
        .child(div().truncate().child([entry.space.machine ?? "Local", entry.space.folder, locals(entry)].filter(Boolean).join(" · "))))
      .when(Boolean(hint), (el) => el.child(div().pl(21).text_size(11).text_color(t.dim).truncate().child(hint)));
  }

  detail(entry, t) {
    const space = entry.space;
    const terminalByAddr = new Map((entry.terminals ?? []).map((terminal) => [terminal.terminal, terminal]));
    const tabs = (space.tabs ?? []).map((tab) => v_flex().gap(4).child(
      h_flex().gap(8).items_center().text_size(11.5).font_semibold().text_color(t.muted).child(`Tab ${tab.index ?? ""} · ${tab.name ?? "tab"}`)
    ).child(v_flex().gap(5).children((tab.panes ?? []).map((pane) => {
      const terminal = terminalByAddr.get(pane.terminal) ?? pane;
      const status = terminal.status || pane.status;
      return v_flex().gap(3).p(8).rounded(6).border_1().border_color(t.subtleBorder ?? t.border).bg(t.canvas ?? t.background)
        .child(h_flex().gap(8).items_center().text_size(12)
          .child(div().font_medium().text_color(t.foreground).truncate().child(terminal.title || pane.title || pane.pane_name || pane.terminal || "session"))
          .when(status, (el) => el.child(div().text_size(11).text_color(t[status] ?? t.muted).child(status)))
          .when(terminal.agent, (el) => el.child(div().text_size(11).text_color(t.dim).child(terminal.agent))))
        .when(terminal.cwd, (el) => el.child(div().text_size(11).text_color(t.dim).truncate().child(terminal.cwd)))
        .when(terminal.output, (el) => el.child(div().text_size(11).font_family(MONO).text_color(t.muted).whitespace_pre().child(terminal.output)))
        .when(terminal.outputError, (el) => el.child(div().text_size(11).text_color(t.blocked).child(terminal.outputError)));
    }))));
    return v_flex().flex_1().min_h(0).gap(10)
      .child(h_flex().gap(8).items_center()
        .child(div().id("archive-back").px(8).py(3).rounded(6).border_1().border_color(t.border).bg(t.control).text_color(t.foreground).cursor_pointer()
          .on_click((_e, cx) => this.back(cx)).child("← Back"))
        .child(div().flex_1().min_w(0).truncate().text_size(15).font_semibold().text_color(t.foreground).child(titleOf(entry)))
        .when(tagOf(entry), (el) => el.child(div().text_size(11).text_color(t.dim).child(tagOf(entry))))
        .child(div().id("archive-reopen").px(10).py(3).rounded(6).bg(t.solid ?? t.accent).text_color(t.solid_foreground ?? t.accent_foreground).cursor_pointer()
          .on_click((_e, cx) => this.reopen(cx)).child("Reopen workspace")))
      .child(div().text_size(11.5).text_color(t.muted).child([
        space.machine ?? "Local", space.folder, space.branch, stamp(entry.archivedAt), locals(entry),
      ].filter(Boolean).join(" · ")))
      .child(v_flex().flex_1().min_h(0).gap(10).overflow_y_scrollbar().children(tabs.length ? tabs : [
        div().text_size(12).text_color(t.dim).child("This archive has no captured panes."),
      ]));
  }

  render() {
    const t = theme();
    const rows = this.rows();
    this.at = Math.max(0, Math.min(this.at, Math.max(0, rows.length - 1)));
    return v_flex().id("rowan-archive").track_focus(this.handle).size_full().min_h(0).p(18).gap(10).bg(t.popover).border_1().border_color(t.border)
      .text_size(13)
      .on_key_down((e, cx) => this.key(e, cx))
      .when(!this.selected, (el) => el
        .child(h_flex().items_center().gap(8)
          .child(div().flex_1().text_size(15).font_semibold().text_color(t.foreground).child("Workspace archive"))
          .child(div().id("archive-close").px(6).py(2).rounded(5).text_size(11).text_color(t.dim).cursor_pointer()
            .on_click(() => closeOverlay(props().overlay)).child("Esc")))
        .child(h_flex().h(36).flex_none().px(10).gap(8).items_center().rounded(9).border_1().border_color(t.accent).bg(t.background)
          .child(svg("mods/workspace-chrome/search.svg").size(15).text_color(t.dim))
          .child(Input.new(this.input).flex_1().h_full().text_size(12.8).text_color(t.foreground)))
        .child(v_flex().flex_1().min_h(0).gap(2).overflow_y_scrollbar()
          .when(this.loading, (el) => el.child(div().p(10).text_size(12).text_color(t.dim).child("Loading archive…")))
          .when(!this.loading && this.error, (el) => el.child(div().p(10).text_size(12).text_color(t.blocked).child(this.error)))
          .when(!this.loading && !this.error && !rows.length, (el) => el.child(div().p(10).text_size(12).text_color(t.dim).child(this.query ? "No archived workspaces match that search." : "No archived workspaces yet. Closing a workspace saves its tabs, terminals and captured output here.")))
          .children(rows.map((entry, index) => this.listRow(entry, index, t)))))
      .when(Boolean(this.selected), (el) => el.child(this.detail(this.selected, t)));
  }
}
