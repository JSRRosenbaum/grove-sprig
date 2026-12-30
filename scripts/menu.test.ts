import { expect, test } from "bun:test";
import { readFile } from "node:fs/promises";

const source = (await readFile(new URL("../defaults/mods/menu/main.js", import.meta.url), "utf8"))
  .replace(/^import .*;\n/gm, "").replace("export default class Menu", "class Menu");

function element(): any {
  const node = { idValue: "", childNodes: [] as any[], handlers: {} as Record<string, Function> };
  const proxy: any = new Proxy(node, {
    get(target, key: string) {
      if (key === "id") return (value: string) => { node.idValue = value; return proxy; };
      if (key in target) return (target as any)[key];
      return (...args: any[]) => {
        if (key === "child") node.childNodes.push(args[0]);
        else if (key === "children") node.childNodes.push(...args[0]);
        else if (key === "on_click") node.handlers.click = args[0];
        else if (key === "when" && args[0]) args[1](proxy);
        return proxy;
      };
    },
  });
  return proxy;
}

function menu() {
  const calls: Array<{ name: string; args: unknown }> = [];
  const closed: unknown[] = [];
  const props = { tab: "space", target: { id: "s1" }, overlay: "space-menu" };
  const globals = {
    View: class {}, div: element, svg: element, h_flex: element, v_flex: element,
    run: (name: string, args: unknown) => calls.push({ name, args }),
    props: () => props, closeOverlay: (id: unknown) => closed.push(id), openOverlay() {},
    theme: () => ({ border: "#333", popover: "#111", foreground: "#eee", selected: "#444", hover: "#555", muted: "#aaa", dim: "#888" }),
    keys: () => [], window: () => ({ platform: "linux" }),
    terminals: () => [], spaces: () => [], panes: () => [],
    exec: async () => ({ code: 1, stdout: "", stderr: "" }),
  };
  const Menu = new Function(...Object.keys(globals), `${source}; return Menu;`)(...Object.values(globals));
  const view = new Menu();
  view.init({}, { focus_handle: () => ({ focus() {} }), spawn() {} });
  return { view, calls, closed };
}

test("the workspace context menu closes without asking for confirmation", () => {
  const { view, calls, closed } = menu();
  const root = view.render({ notify() {} });
  const items: any[] = [];
  const walk = (node: any) => {
    if (node?.idValue) items.push(node);
    (node?.childNodes ?? []).forEach(walk);
  };
  walk(root);
  expect(items.map((node) => node.idValue)).toContain("mi-0");
  const close = items.find((node) => node.idValue === "mi-1");
  expect(close).toBeDefined();
  close.handlers.click({}, { notify() {} });
  expect(calls).toEqual([{ name: "space.close", args: { id: "s1", confirmed: true } }]);
  expect(closed).toEqual(["space-menu"]);
});
