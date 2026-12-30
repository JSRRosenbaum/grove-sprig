const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

function archiveFixture() {
  return [
    {
      schema: 1, archivedAt: 1800000100000,
      space: {
        id: "wA", name: "Athena", named: true, folder: "/work/athena", machine: "nix",
        tabs: [{ id: "tb1", index: 1, name: "tests", panes: [{ pane: "p1", terminal: "nix/t1", pane_name: "pytest", title: "pytest", status: "working", agent: "pi" }] }],
      },
      terminals: [{ terminal: "nix/t1", title: "pytest", agent: "pi", status: "working", cwd: "/work/athena", output: "Traceback\nsecret_keyword_failure\n$ " }],
    },
    {
      schema: 1, archivedAt: 1700000000000,
      space: {
        id: "wB", name: "Maple", named: true, folder: "/work/maple", machine: null,
        tabs: [{ id: "tb2", index: 1, name: "shell", panes: [{ pane: "p2", terminal: "t2", title: "zsh" }] }],
      },
      terminals: [{ terminal: "t2", title: "zsh", cwd: "/work/maple", output: "git status clean" }],
    },
  ];
}

async function host(entries = archiveFixture(), { readdirError = null } = {}) {
  const calls = [];
  let resolveCapture;
  const files = new Map(entries.map((entry, i) => [`${entry.archivedAt}-${i}.json`, JSON.stringify(entry)]));
  const input = () => {
    let value = "", handlers = {};
    return { on(name, fn) { handlers[name] = fn; }, value: () => value, set_value(next) { value = next; handlers.change?.(null, cx); }, focus() {} };
  };
  const cx = {
    focus_handle: () => ({ focus() {} }), notify() {}, stop_propagation() {},
    timer: { after() {} }, spawn(fn) { void fn(cx); },
  };
  const el = () => {
    const node = { childNodes: [], handlers: {} };
    const proxy = new Proxy(node, { get(target, key) {
      if (key in target) return target[key];
      return (...args) => {
        if (key === "id") target.id = args[0];
        else if (key === "child") target.childNodes.push(args[0]);
        else if (key === "children") target.childNodes.push(...args[0]);
        else if (key === "when") { if (args[0]) args[1](proxy); }
        else if (key === "on_click") target.handlers.click = args[0];
        return proxy;
      };
    } });
    return proxy;
  };
  const fsMock = {
    async readdir() {
      if (readdirError) throw readdirError;
      return [...files.keys()].map((name) => ({ name, is_dir: false }));
    },
    async readFile(file) {
      const name = String(file).split("/").pop();
      if (!files.has(name)) throw new Error("missing");
      return files.get(name);
    },
  };
  const sandbox = {
    fs: fsMock, View: class {}, div: el, v_flex: el, h_flex: el, svg: el, Input: { new: el }, InputState: { new: input },
    appHome: () => "/app", props: () => ({ overlay: "archive" }), theme: () => ({
      popover: "#111", background: "#000", canvas: "#000", foreground: "#fff", muted: "#888", dim: "#666",
      border: "#333", subtleBorder: "#333", hover: "#222", accent: "#abc", control: "#222", solid: "#abc",
      solid_foreground: "#000", accent_foreground: "#000", working: "#fc0", blocked: "#f00", done: "#0f0", idle: "#0a0",
    }),
    closeOverlay: (id) => calls.push(["close", id]),
    run: (name, args) => calls.push([name, args]),
    nextCommand: () => new Promise((resolve) => { resolveCapture = resolve; }),
  };
  let source = fs.readFileSync(path.join(__dirname, "main.js"), "utf8");
  source = source.replace(/^import .*;\n/gm, "").replace(/export default class Archive/, "class Archive").replace(/export function /g, "function ");
  vm.runInNewContext(`${source}\nglobalThis.Class = Archive;`, sandbox);
  const instance = new sandbox.Class();
  instance.init({}, cx);
  await new Promise((resolve) => setTimeout(resolve, 0));
  return { instance, calls, cx };
}

test("archive search matches workspace metadata and captured terminal output", async () => {
  const { instance } = await host();
  assert.deepEqual(Array.from(instance.rows(), (entry) => entry.space.name), ["Athena", "Maple"]);
  instance.input.set_value("secret_keyword_failure");
  assert.deepEqual(Array.from(instance.rows(), (entry) => entry.space.name), ["Athena"]);
  instance.input.set_value("maple shell");
  assert.deepEqual(Array.from(instance.rows(), (entry) => entry.space.name), ["Maple"]);
  instance.input.set_value("nix vulnerability");
  assert.equal(instance.rows().length, 0);
});

test("archive detail shows captured output and can reopen the workspace", async () => {
  const { instance, calls, cx } = await host();
  instance.openSelected(cx);
  assert.equal(instance.selected.space.name, "Athena");
  const texts = [];
  const collect = (node) => {
    if (typeof node === "string") texts.push(node);
    else for (const child of node.childNodes ?? []) collect(child);
  };
  collect(instance.render());
  assert.ok(texts.some((text) => text.includes("secret_keyword_failure")), "detail shows captured terminal output");
  instance.reopen(cx);
  assert.deepEqual(JSON.parse(JSON.stringify(calls)), [["close", "archive"], ["space.new", { machine: "nix", name: "Athena", folder: "/work/athena" }]]);
  instance.selected = instance.entries[1];
  instance.reopen(cx);
  assert.deepEqual(JSON.parse(JSON.stringify(calls.at(-1))), ["space.new", { machine: "", name: "Maple", folder: "/work/maple" }]);
});

test("archive escape backs out of detail and clears a list search before closing", async () => {
  const { instance, calls, cx } = await host();
  instance.selected = instance.entries[0];
  instance.key({ key: "escape" }, cx);
  assert.equal(instance.selected, null);
  instance.input.set_value("athena");
  instance.key({ key: "escape" }, cx);
  assert.equal(instance.query, "");
  assert.equal(calls.length, 0);
  instance.key({ key: "escape" }, cx);
  assert.deepEqual(calls, [["close", "archive"]]);
});

test("a missing archive directory is an empty archive, not an error", async () => {
  const { instance } = await host([], { readdirError: Object.assign(new Error("missing"), { code: "ENOENT" }) });
  assert.equal(instance.loading, false);
  assert.equal(instance.error, "");
  assert.equal(instance.rows().length, 0);
});
