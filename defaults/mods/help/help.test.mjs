import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import {readFile} from 'node:fs/promises';

async function setup(bindings, layout = 'rowan-terminal', props = {}) {
  const calls = [];
  const store = {};
  function el() {
    const state = {items: []}; let proxy;
    proxy = new Proxy(state, {get(t, p) {
      if (p === 'child') return x => { t.items.push(x); return proxy; };
      if (p === 'children') return xs => { t.items.push(...xs); return proxy; };
      if (p === 'id') return t.id !== undefined ? t.id : id => { t.id = id; return proxy; };
      if (p === 'on_click') return t.click !== undefined ? t.click : click => { t.click = click; return proxy; };
      if (p === 'tooltip') return hint => { t.hint = hint; return proxy; };
      if (p === 'on_hover') return fn => { t.hover = fn; return proxy; };
      if (p === 'when') return (condition, fn) => condition ? fn(proxy) : proxy;
      if (p in t) return t[p];
      return () => proxy;
    }}); return proxy;
  }
  const context = vm.createContext({JSON, Set, Map, String, Object, Array});
  const modules = {
    'gpui-kit': {View: class {}, div: el, svg: () => el()},
    'gpui-base': {v_flex: el, h_flex: el, InputState: {new: () => ({on() {}, focus() {}, value() { return ''; }})}, Input: {new: el}},
    herdr: {keys: () => bindings, window: () => layout === null ? null : ({layout_name: layout}), props: () => props, closeOverlay() {},
      run: (cmd, args) => calls.push([cmd, args]), shared: key => store[key], setShared: (key, value) => { store[key] = value; }, theme: () => ({})},
  };
  const main = new vm.SourceTextModule(await readFile(new URL('./main.js', import.meta.url), 'utf8'), {context});
  await main.link(specifier => new vm.SyntheticModule(Object.keys(modules[specifier]), function () {
    for (const [name, value] of Object.entries(modules[specifier])) this.setExport(name, value);
  }, {context}));
  await main.evaluate();
  const help = new main.namespace.default();
  help.init({}, {timer: {after() {}}, focus_handle() {}});
  return {api: main.namespace, help, calls, store};
}

const binding = (section, keys, action) => ({section, keys, action});
const text = node => typeof node === 'string' ? node : (node?.items || []).map(text).join(' ');

test('effective bindings respect layout and terminal precedence and retain scoped mod keys', async () => {
  const list = [binding('global', 'ctrl-x', 'tab.new'), binding('layout:rowan-terminal', 'ctrl-x', 'tab.close'),
    binding('terminal', 'ctrl-x', 'terminal'), binding('layout:other', 'alt-x', 'tab.new'),
    binding('global', 'ctrl-y', 'tab.new'), binding('layout:rowan-terminal', 'ctrl-y', 'tab.close'),
    binding('mod:editor', 'ctrl-y', 'editor.save')];
  const {api} = await setup(list);
  const rows = api.effectiveBindings(list, 'rowan-terminal');
  assert.equal(rows.length, 2);
  assert.equal(rows[0].action, 'tab.close'); assert.equal(rows[1].section, 'mod:editor');
  const unknown = api.effectiveBindings(list, '');
  assert.equal(unknown.some(k => k.section.startsWith('layout:')), false);
});

test('guide shows readable guarded actions and filters both shortcut and action', async () => {
  const list = [binding('layout:rowan-terminal', 'ctrl-space alt-left', 'rowan-spaces.active:pane.go:left'),
    binding('layout:rowan-terminal', 'alt-shift-right', 'rowan-spaces.active:tab.move:right'),
    binding('mod:editor', 'ctrl-s', 'editor.save')];
  const {help} = await setup(list);
  const render = () => text(help.render({}));
  assert.match(render(), /Ctrl\+Space then Alt\+←/); assert.match(render(), /Focus pane left/);
  assert.match(render(), /Move tab right/); assert.match(render(), /in editor mod/);
  help.filter = 'move tab'; assert.match(render(), /Move tab right/); assert.doesNotMatch(render(), /Focus pane/);
  help.filter = 'ctrl+space'; assert.match(render(), /Focus pane left/); assert.doesNotMatch(render(), /Move tab/);
});

test('panel mode renders a bottom reference card and closes by hiding the panel', async () => {
  const list = [
    binding('layout:rowan-terminal', 'ctrl-space f', 'mod.open:rowan-help'),
    binding('layout:rowan-terminal', 'alt-1', 'rowan-spaces.active:tab.select:1'),
  ];
  const {help, calls} = await setup(list, 'rowan-terminal', {panel: true});
  const render = () => text(help.render({}));
  assert.match(render(), /Keybinds/);
  assert.match(render(), /Ctrl\+Space then F/);
  assert.match(render(), /Alt\+#/);
  assert.match(render(), /Select tab #/);
  assert.doesNotMatch(render(), /Select tab 1/);
  const find = (node, id) => typeof node === 'string' ? null : node.id === id ? node : (node.items || []).map(x => find(x, id)).find(Boolean);
  const settings = find(help.render({}), 'keybinds-settings');
  assert.ok(settings);
  settings.click();
  assert.equal(calls.at(-1)[0], 'app.settings');
  assert.equal(JSON.stringify(calls.at(-1)[1]), JSON.stringify({section: 'keybinds'}));
  assert.equal(find(help.render({}), 'keybinds-close'), undefined);
  help.filter = 'alt+#';
  assert.match(render(), /Alt\+#/);
  assert.doesNotMatch(render(), /Ctrl\+Space/);
});

test('panel notation toggle, legend, zoom and readable titles', async () => {
  const list = [
    binding('layout:rowan-terminal', 'ctrl-space shift-s', 'app.settings'),
    binding('layout:rowan-terminal', 'ctrl-alt-left', 'rowan-spaces.herd-prev'),
    binding('layout:rowan-terminal', 'ctrl-alt-down', 'rowan-spaces.workspace-next'),
  ];
  const {help, store} = await setup(list, 'rowan-terminal', {panel: true});
  const cx = {notify() {}};
  const render = () => text(help.render(cx));
  const find = (node, id) => typeof node === 'string' ? null : node.id === id ? node : (node.items || []).map(x => find(x, id)).find(Boolean);
  assert.match(render(), /Workspaces/);
  assert.match(render(), /Ctrl\+Space then Shift\+S/);
  assert.match(render(), /↑↓←→/);
  assert.match(render(), /Standard/);
  find(help.render(cx), 'keybinds-format').click();
  assert.equal(store['help.notation'], 'ahk');
  assert.match(render(), /C\+Space, Shift\+S/);
  assert.match(render(), /C\+A\+←/);
  assert.match(render(), /C Ctrl/);
  find(help.render(cx), 'keybinds-zoom-in').click();
  assert.equal(store['help.panelZoom'], 1.1);
  assert.match(render(), /110%/);
  find(help.render(cx), 'keybinds-zoom-out').click();
  assert.equal(store['help.panelZoom'], 1);
  find(help.render(cx), 'keybinds-zoom-out').click();
  assert.equal(store['help.panelZoom'], 0.9);
  find(help.render(cx), 'keybinds-zoom-reset').click();
  assert.equal(store['help.panelZoom'], 1);
  assert.match(render(), /100%/);
  store['help.panelZoom'] = 0.8;
  find(help.render(cx), 'keybinds-zoom-out').click();
  assert.equal(store['help.panelZoom'], 0.7);
});

test('numbered tab shortcuts collapse to one generic row', async () => {
  const list = ['1', '2', '3', '9'].map(n => binding('layout:rowan-terminal', `alt-${n}`, `rowan-spaces.active:tab.select:${n}`));
  const {api, help} = await setup(list, 'rowan-terminal', {panel: true});
  const collapsed = api.collapseTabSelects(list);
  assert.equal(collapsed.length, 1);
  assert.equal(collapsed[0].keys, 'alt-#');
  const rendered = text(help.render({}));
  assert.equal((rendered.match(/Select tab #/g) || []).length, 1);
  assert.match(rendered, /Alt\+#/);
});

test('rows sort by label and direction families condense to d-pad notation', async () => {
  const list = [
    binding('layout:rowan-terminal', 'ctrl-space alt-up', 'rowan-spaces.active:pane.go:up'),
    binding('layout:rowan-terminal', 'ctrl-space alt-left', 'rowan-spaces.active:pane.go:left'),
    binding('layout:rowan-terminal', 'alt-shift-right', 'rowan-spaces.active:tab.move:right'),
    binding('layout:rowan-terminal', 'alt-shift-left', 'rowan-spaces.active:tab.move:left'),
    binding('layout:rowan-terminal', 'ctrl-space v', 'rowan-spaces.active:pane.split:right'),
    binding('layout:rowan-terminal', 'ctrl-space h', 'rowan-spaces.active:pane.split:down'),
    binding('layout:rowan-terminal', 'ctrl-space shift-h', 'rowan-spaces.active:pane.swap:left'),
    binding('layout:rowan-terminal', 'ctrl-space shift-j', 'rowan-spaces.active:pane.swap:down'),
    binding('layout:rowan-terminal', 'ctrl-space shift-l', 'rowan-spaces.active:pane.swap:right'),
    binding('layout:rowan-terminal', 'ctrl-space alt-right', 'rowan-spaces.active:pane.go:right'),
    binding('layout:rowan-terminal', 'ctrl-space alt-down', 'rowan-spaces.active:pane.go:down'),
    binding('mod:rowan-navigate', 'h', 'rowan-navigate.pane-left'),
    binding('mod:rowan-navigate', 'j', 'rowan-navigate.pane-down'),
    binding('mod:rowan-navigate', 'k', 'rowan-navigate.pane-up'),
    binding('mod:rowan-navigate', 'l', 'rowan-navigate.pane-right'),
    binding('mod:rowan-navigate', 'up', 'rowan-navigate.workspace-up'),
    binding('mod:rowan-navigate', 'down', 'rowan-navigate.workspace-down'),
  ];
  const {help} = await setup(list, 'rowan-terminal', {panel: true});
  const rendered = text(help.render({}));
  assert.equal((rendered.match(/Focus pane/g) || []).length, 1);
  assert.match(rendered, /Ctrl\+Space then Alt\+↑↓←→/);
  assert.equal((rendered.match(/Move tab/g) || []).length, 1);
  assert.match(rendered, /Alt\+Shift\+←→/);
  assert.equal((rendered.match(/Split pane/g) || []).length, 1);
  assert.match(rendered, /Ctrl\+Space then H↓ V→/);
  assert.equal((rendered.match(/Swap pane/g) || []).length, 1);
  assert.match(rendered, /Ctrl\+Space then Shift\+J↓ H← L→/);
  assert.equal((rendered.match(/Pane direction/g) || []).length, 1);
  assert.match(rendered, /K↑ J↓ H← L→/);
  assert.match(rendered, /Workspace direction/);
  assert.match(rendered, /↑↓/);
  assert.match(rendered, /Navigate mode/);
  assert.doesNotMatch(rendered, /rowan-navigate mod|Split pane down|Focus pane left/);
});

test('rows follow semantic command order with destructive actions last', async () => {
  const list = [
    binding('layout:rowan-terminal', 'ctrl-space k', 'rowan-spaces.active:tab.close'),
    binding('layout:rowan-terminal', 'alt-right', 'rowan-spaces.active:tab.next'),
    binding('layout:rowan-terminal', 'ctrl-space r', 'rowan-spaces.active:tab.rename'),
    binding('layout:rowan-terminal', 'ctrl-space c', 'rowan-spaces.active:tab.new'),
  ];
  const {help} = await setup(list, 'rowan-terminal', {panel: true});
  const rendered = text(help.render({}));
  const positions = ['New tab', 'Next tab', 'Rename tab', 'Close tab'].map(label => rendered.indexOf(label));
  assert.ok(positions.every(position => position >= 0));
  assert.deepEqual([...positions].sort((a, b) => a - b), positions);
});

test('column flow splits tall groups and shares columns with narrow groups', async () => {
  const make = count => Array.from({length: count}, (_, i) => `r${i}`);
  const groups = [
    ['herds', make(3)], ['workspaces', make(8)], ['tabs', make(8)],
    ['panes', make(14)], ['terminal', make(4)], ['window', make(8)], ['mods', make(6)],
  ];
  const {api} = await setup([], 'rowan-terminal');
  const columns = api.flowColumns(groups, 5);
  assert.equal(columns.length, 5);
  const rows = columns.flatMap(col => col.filter(item => item.type === 'row').map(item => `${item.name}:${item.row}`));
  assert.equal(rows.length, groups.reduce((n, [, list]) => n + list.length, 0));
  assert.ok(columns.filter(col => col.some(item => item.name === 'panes')).length >= 2);
  assert.ok(columns.some(col => {
    const names = new Set(col.filter(item => item.type === 'row').map(item => item.name));
    return names.size >= 2;
  }));
  assert.ok(columns.some(col => col.some(item => item.type === 'header' && item.continued)));
});
 test('warning stays hidden when the chosen column layout fits the available body', async () => {
  const list = [
    binding('layout:rowan-terminal', 'ctrl-1', 'rowan-spaces.active:space.new'),
    binding('layout:rowan-terminal', 'ctrl-2', 'rowan-spaces.worktree-new'),
    binding('layout:rowan-terminal', 'ctrl-3', 'rowan-spaces.workspace-next'),
    binding('layout:rowan-terminal', 'ctrl-4', 'rowan-spaces.workspace-prev'),
    binding('layout:rowan-terminal', 'ctrl-5', 'rowan-spaces.active:space.rename'),
    binding('layout:rowan-terminal', 'ctrl-6', 'rowan-spaces.active:space.close'),
    binding('layout:rowan-terminal', 'ctrl-7', 'rowan-spaces.herd-prev'),
    binding('layout:rowan-terminal', 'ctrl-8', 'rowan-spaces.herd-next'),
    binding('layout:rowan-terminal', 'ctrl-9', 'tab.new'),
    binding('layout:rowan-terminal', 'ctrl-0', 'tab.prev'),
    binding('layout:rowan-terminal', 'ctrl-q', 'tab.next'),
    binding('layout:rowan-terminal', 'ctrl-w', 'tab.move:left'),
    binding('layout:rowan-terminal', 'ctrl-e', 'tab.rename'),
    binding('layout:rowan-terminal', 'ctrl-r', 'tab.close'),
    binding('layout:rowan-terminal', 'ctrl-t', 'tab.select:1'),
    binding('layout:rowan-terminal', 'ctrl-y', 'pane.copy_ref'),
    binding('layout:rowan-terminal', 'ctrl-u', 'pane.resize_mode'),
    binding('layout:rowan-terminal', 'ctrl-i', 'pane.split:down'),
    binding('layout:rowan-terminal', 'ctrl-o', 'pane.swap:right'),
    binding('layout:rowan-terminal', 'ctrl-p', 'pane.close'),
    binding('layout:rowan-terminal', 'ctrl-a', 'pane.cycle:next'),
    binding('layout:rowan-terminal', 'ctrl-s', 'app.help'),
    binding('layout:rowan-terminal', 'ctrl-d', 'app.settings'),
  ];
  const {help} = await setup(list, 'rowan-terminal', {panel: true});
  help.bodyWidth = 900;
  help.bodyHeight = 210;
  const rendered = text(help.render({}));
  assert.doesNotMatch(rendered, /Not all keybinds fit/);
});

test('favorites star persists and favorites-only view compresses the guide', async () => {
  const list = [
    binding('layout:rowan-terminal', 'ctrl-space shift-s', 'app.settings'),
    binding('layout:rowan-terminal', 'ctrl-alt-left', 'rowan-spaces.herd-prev'),
  ];
  const {help, store} = await setup(list, 'rowan-terminal', {panel: true});
  const cx = {notify() {}};
  store['help.favorites'] = [];
  const render = () => text(help.render(cx));
  const find = (node, predicate) => typeof node === 'string' ? null
    : predicate(node) ? node : (node.items || []).map(x => find(x, predicate)).find(Boolean);
  const stars = node => find(node, n => typeof n.id === 'string' && n.id.startsWith('keybind-star-'));
  assert.equal(stars(help.render(cx)), undefined);
  const row = find(help.render(cx), node => typeof node.id === 'string' &&
    node.id.startsWith('keybind-row-') && node.id.includes('app_settings'));
  assert.ok(row);
  row.hover(true, cx);
  const star = stars(help.render(cx));
  assert.ok(star);
  star.click();
  assert.equal(store['help.favorites'].length, 1);
  assert.equal(store['help.favorites'][0], 'app.settings@layout:rowan-terminal');
  const starred = stars(help.render(cx));
  assert.ok(starred);
  assert.match(text(starred), /★/);
  find(help.render(cx), node => node.id === 'keybinds-favorites-toggle').click();
  assert.equal(store['help.favoritesOnly'], true);
  const rendered = render();
  assert.match(rendered, /Open settings/);
  assert.doesNotMatch(rendered, /Previous herd/);
});

test('a standalone mod check shows global keys without inventing an active layout', async () => {
  const {help} = await setup([
    binding('global', 'ctrl-h', 'app.help'),
    binding('layout:rowan-terminal', 'ctrl-x', 'space.new'),
  ], null);
  const rendered = text(help.render({}));
  assert.match(rendered, /Show keybinds/);
  assert.doesNotMatch(rendered, /New workspace/);
});
