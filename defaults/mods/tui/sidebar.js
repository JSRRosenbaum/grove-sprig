// The TUI's spaces sidebar: state icon, space, branch, ahead/behind/dirty over
// a bold $topic; ordering, nesting and drag as in the shipped `spaces` mod.
// prefix+w: j/k or arrows move, Enter shows that space, Space folds its
// worktrees, Esc goes back.
import { h_flex, ScrollHandle, v_flex } from 'gpui-base';
import { div, } from 'gpui-kit';
import { agents, checking, focused, machines, nextCommand, openOverlay, panes, run, settings, spaces, watchFolder, window, } from 'herdr';
import { colors } from "./colors.js";
import { check, parseWhere, where } from "./git.js";
import { branchRow, gutter, stateIcon, topicRow } from "./sidebar-row.js";
import { keyName, machineKey, sidebarSizes, spaceLabel, spaceTopic, unfolded, worstStatus, } from "./logic.js";
// A repository nobody's terminal touched is still read this often (ms).
const FALLBACK = 60_000;
const AT_ONCE = 6;
// A new space waits this long for its git before it is listed anyway (ms).
const NEW_SPACE_WAIT = 1500;
const localRepo = (repo) => JSON.stringify([null, repo]);
// Folds outlive the app in the mod's storage, which may be missing or refuse.
const loadFolds = (key) => {
    try {
        const v = JSON.parse(localStorage.getItem(key) ?? '[]');
        return new Set(Array.isArray(v) ? v.filter((x) => typeof x === 'string') : []);
    }
    catch {
        return new Set();
    }
};
const saveFolds = (key, folds) => {
    try {
        localStorage.setItem(key, JSON.stringify([...folds]));
    }
    catch {
        // Folds then last until the app quits.
    }
};
const toggle = (folds, item, key) => {
    if (!folds.delete(item)) {
        folds.add(item);
    }
    saveFolds(key, folds);
};
// Remote machines that can't be asked now; this computer always can.
const downMachines = () => new Set(machines()
    .filter((m) => m.name !== null && m.layout !== 'ready')
    .map((m) => m.name));
export class Sidebar {
    // Per `where` key; null: no repository there.
    git = new Map();
    checked = new Map();
    unsure = new Set();
    pending = new Set();
    refreshing = false;
    busy = new Map();
    ready = new Map();
    at = new Map();
    watching = new Map();
    shown = new Set(spaces().map((s) => s.id));
    born = new Map();
    ordering;
    pressed;
    over;
    rows = [];
    // Whether the last frame drew the keyboard as here.
    drawnFocused = false;
    scroll = ScrollHandle.new();
    handle;
    // The space under the keyboard cursor while navigating.
    cursor;
    // The cursor the list was last scrolled to, so a mouse scroll isn't undone.
    revealed;
    foldedMachines = loadFolds('folded-machines');
    foldedRepos = loadFolds('folded-repos');
    // Repositories with worktrees nested under their main checkout.
    parents = new Set();
    machinesSeen = '';
    navigate(cx) {
        const sp = spaces();
        this.cursor = (sp.find((s) => s.active) ?? sp[0])?.id;
        this.handle?.focus();
        cx.notify();
    }
    // Back to the shown tab's focused pane. pane.go doesn't work here: the
    // sidebar took the keyboard itself, so Herdr still counts from that pane.
    leave() {
        this.cursor = undefined;
        const tab = focused()?.tab;
        const mine = panes().filter((p) => p.tab === tab);
        const pane = (mine.find((p) => p.focused) ?? mine[0])?.pane;
        if (pane) {
            run('pane.focus', { pane });
        }
        else {
            run('pane.go', { direction: 'right' });
        }
    }
    key(e, cx) {
        const { rows } = this;
        const i = rows.findIndex((r) => r.w.id === this.cursor);
        const go = (n) => {
            const r = rows[Math.max(0, Math.min(rows.length - 1, n))];
            if (r) {
                this.cursor = r.w.id;
            }
        };
        switch (keyName(e)) {
            case 'j':
            case 'down': {
                go(i + 1);
                break;
            }
            case 'k':
            case 'up': {
                go(i - 1);
                break;
            }
            case 'g': {
                go(0);
                break;
            }
            case 'G': {
                go(rows.length - 1);
                break;
            }
            case 'enter':
            case 'l': {
                this.choose();
                break;
            }
            case 'escape':
            case 'q':
            case 'h': {
                this.leave();
                break;
            }
            case 'space': {
                this.foldAt(rows[i]);
                break;
            }
            default: {
                const n = /^[1-9]$/.exec(keyName(e))?.[0];
                if (!n) {
                    return;
                }
                go(Number(n) - 1);
                this.choose();
            }
        }
        cx.stop_propagation();
        cx.notify();
    }
    // Folds or unfolds the worktrees the row heads or sits in; a cursor on a
    // worktree that folds away moves up to its main checkout.
    foldAt(r) {
        const repo = r?.under ?? (r?.g && this.parents.has(r.g.repo) ? r.g.repo : undefined);
        if (!repo) {
            return;
        }
        toggle(this.foldedRepos, repo, 'folded-repos');
        if (r?.under !== undefined && this.foldedRepos.has(repo)) {
            this.cursor = this.rows.find((m) => m.under === undefined && m.g?.repo === repo)?.w.id;
        }
    }
    // Another space: showing it moves the keyboard to its pane. The same space:
    // nothing changes, so the keyboard is given back by hand.
    choose() {
        const id = this.cursor;
        if (id && id !== spaces().find((s) => s.active)?.id) {
            run('space.select', { id });
            this.cursor = undefined;
        }
        else {
            this.leave();
        }
    }
    // ---- git (cloned) ----
    checkNew(cx) {
        const now = Date.now();
        const sp = spaces();
        const ps = panes();
        const due = this.due(now, sp, ps);
        const down = downMachines();
        for (const k of due) {
            if (down.has(parseWhere(k)[0])) {
                due.delete(k);
            }
        }
        if (due.size > 0) {
            this.refreshGit(due, cx);
        }
        this.reorder(sp, this.nest(sp, ps));
        if (sp.every((s) => this.shown.has(s.id))) {
            return;
        }
        this.admit(now, sp, ps);
        cx.notify();
    }
    // A new space is listed once its git is read, so it lands nested at once.
    admit(now, sp, ps) {
        for (const w of sp) {
            if (this.shown.has(w.id)) {
                continue;
            }
            const born = this.born.get(w.id) ?? now;
            this.born.set(w.id, born);
            if (!this.git.has(where(w, ps)) && now - born <= NEW_SPACE_WAIT) {
                continue;
            }
            this.shown.add(w.id);
            this.born.delete(w.id);
        }
    }
    forget(keys) {
        for (const k of this.git.keys()) {
            if (keys.has(k)) {
                continue;
            }
            this.git.delete(k);
            this.checked.delete(k);
            this.unsure.delete(k);
        }
        const repos = new Set(this.git
            .values()
            .filter((g) => g !== null)
            .map((g) => g.repo));
        for (const [repo, watch] of this.watching) {
            if (repos.has(localRepo(repo))) {
                continue;
            }
            this.watching.delete(repo);
            watch.cancel();
        }
    }
    due(now, sp, ps) {
        const at = new Map(sp.map((s) => [s.id, where(s, ps)]));
        const keys = new Set(at.values().filter((k) => parseWhere(k)[1]));
        this.forget(keys);
        const due = new Set(keys.values().filter((k) => !this.git.has(k)));
        for (const [id, k] of at) {
            const was = this.at.get(id);
            if (was && was !== k && keys.has(k)) {
                due.add(k);
            }
        }
        this.at = at;
        for (const k of this.settledKeys(sp, ps, keys)) {
            due.add(k);
        }
        for (const k of this.reconnectedKeys(keys)) {
            due.add(k);
        }
        for (const k of this.staleKeys(now, keys)) {
            due.add(k);
        }
        return due;
    }
    // While the window is in use, a repository is read again now and then.
    staleKeys(now, keys) {
        if (!window()?.active) {
            return [];
        }
        return keys
            .values()
            .filter((k) => Boolean(this.git.get(k)) || this.unsure.has(k))
            .filter((k) => now - (this.checked.get(k) ?? 0) > FALLBACK)
            .toArray();
    }
    // A terminal that went back to its prompt may have changed its repository.
    settledKeys(sp, ps, keys) {
        const spaceOf = new Map(sp.flatMap((s) => s.tabs.map((t) => [t.id, s])));
        const busy = new Map();
        const out = [];
        for (const p of ps) {
            const s = spaceOf.get(p.tab);
            if (!s || !p.terminal) {
                continue;
            }
            const now = p.status === 'working' || !(p.program.shell || p.program.agent);
            busy.set(p.pane, now);
            const key = this.at.get(s.id);
            if (!now && key && this.busy.get(p.pane)) {
                out.push(...this.sameRepo(key, keys));
            }
        }
        this.busy = busy;
        return out;
    }
    // A machine whose layout came back is read again.
    reconnectedKeys(keys) {
        const out = [];
        for (const m of machines()) {
            const ready = m.layout === 'ready';
            if (ready && this.ready.get(m.name) === false) {
                out.push(...[...keys].filter((k) => parseWhere(k)[0] === m.name));
            }
            this.ready.set(m.name, ready);
        }
        return out;
    }
    sameRepo(key, keys) {
        const repo = this.git.get(key)?.repo;
        return [key, ...(repo ? [...keys].filter((k) => this.git.get(k)?.repo === repo) : [])];
    }
    refreshGit(keys, cx) {
        for (const k of keys) {
            this.pending.add(k);
        }
        if (this.refreshing) {
            return;
        }
        this.refreshing = true;
        cx.spawn(async (cx) => {
            while (this.pending.size > 0) {
                const batch = [...this.pending];
                this.pending.clear();
                let next = 0;
                const worker = async () => {
                    for (let k = batch[next++]; k !== undefined; k = batch[next++]) {
                        await this.read(k, cx);
                    }
                };
                await Promise.all(Array.from({ length: Math.min(AT_ONCE, batch.length) }, worker));
            }
            this.refreshing = false;
            cx.notify();
        });
    }
    async read(key, cx) {
        this.checked.set(key, Date.now());
        this.unsure.delete(key);
        try {
            const { git, watch } = await check(key);
            if (git === undefined) {
                this.doubt(key);
            }
            else {
                this.git.set(key, git);
            }
            if (watch) {
                this.watch(watch, cx);
            }
        }
        catch {
            this.doubt(key);
        }
    }
    // The check could not tell: keep what was known, and ask again later.
    doubt(key) {
        if (!this.git.has(key)) {
            this.git.set(key, null);
        }
        this.unsure.add(key);
    }
    watch(repo, cx) {
        if (this.watching.has(repo)) {
            return;
        }
        const first = watchFolder(repo);
        this.watching.set(repo, first);
        cx.spawn(async (cx) => {
            let current = first;
            try {
                for (;;) {
                    await current;
                    if (this.watching.get(repo) !== current) {
                        return;
                    }
                    const mine = localRepo(repo);
                    const keys = this.git
                        .entries()
                        .filter(([, g]) => g?.repo === mine)
                        .map(([k]) => k)
                        .toArray();
                    if (keys.length === 0) {
                        break;
                    }
                    this.refreshGit(keys, cx);
                    current = watchFolder(repo);
                    this.watching.set(repo, current);
                }
            }
            catch {
                // A watch the app reclaimed: the fallback timer reads the repository.
            }
            if (this.watching.get(repo) === current) {
                this.watching.delete(repo);
            }
        });
    }
    orderingDue(now) {
        const o = this.ordering;
        if (!o || now - o.at < 1000) {
            return false;
        }
        return o.machines.every((name) => machines().some((m) => m.name === name && m.layout === 'ready'));
    }
    nest(sp, ps) {
        const list = sp.map((w, i) => ({
            w,
            i,
            g: this.git.get(where(w, ps)) ?? null,
            machine: w.machine,
            under: undefined,
        }));
        const mains = new Set(list.filter((r) => r.g && !r.g.linked).map((r) => r.g?.repo));
        const nested = (r) => Boolean(r.g?.linked && mains.has(r.g.repo));
        const out = [];
        const placed = new Set();
        for (const r of list) {
            if (nested(r)) {
                continue;
            }
            out.push({
                ...r,
                tree: undefined,
            });
            if (!r.g || r.g.linked || placed.has(r.g.repo)) {
                continue;
            }
            const { repo } = r.g;
            placed.add(repo);
            const kids = list.filter((k) => nested(k) && k.g?.repo === repo);
            for (const [n, k] of kids.entries()) {
                out.push({
                    ...k,
                    tree: n === kids.length - 1 ? '└─' : '├─',
                    under: repo,
                });
            }
        }
        return out;
    }
    // Moves the app's spaces into the nested order, once per change of it.
    reorder(sp, out) {
        const order = sp.map((w) => w.id);
        const target = out.map((r) => r.w.id);
        const key = JSON.stringify([order, target, machines()]);
        if (order.every((id, i) => id === target[i])) {
            this.ordering = undefined;
            return;
        }
        if (this.ordering?.key === key && !this.orderingDue(Date.now())) {
            return;
        }
        const moved = new Set();
        for (const [i, r] of out.entries()) {
            const from = order.indexOf(r.w.id);
            if (from === i) {
                continue;
            }
            run('space.move', {
                id: r.w.id,
                index: i + 1,
            });
            moved.add(r.w.machine);
            order.splice(i, 0, ...order.splice(from, 1));
        }
        this.ordering = {
            key,
            at: Date.now(),
            machines: [...moved],
        };
    }
    // The rows on screen, numbered as they show: folded ones are skipped.
    ordered(listed) {
        return unfolded(listed, this.foldedMachines, this.foldedRepos).map((r, k) => ({
            ...r,
            n: k + 1,
        }));
    }
    // ---- drawing ----
    row({ w, i, n, g, tree }, t, z, ag, ps, kids) {
        // A folded main checkout stands for its worktrees too.
        const folded = g !== null && kids.length > 0 && this.foldedRepos.has(g.repo);
        const ids = new Set([w.id, ...(folded ? kids.map((k) => k.w.id) : [])]);
        const status = worstStatus(ag.filter((a) => ids.has(a.space)).map((a) => a.status));
        const topic = spaceTopic(w, ps);
        const nav = this.cursor === w.id && (this.handle?.is_focused() ?? false);
        const meta = g && branchRow(g, t, z);
        return h_flex()
            .relative()
            .id(`tui-space-${w.id}`)
            .flex_none()
            .items_start()
            .gap(6)
            .py(3)
            .pl(6)
            .pr(8)
            .border_l_2()
            .border_color(w.active ? t.accent : t.chrome)
            .when(w.active, (el) => el.bg(t.raised))
            .when(nav, (el) => el.bg(t.selected))
            .when(!w.active && !nav, (el) => el.hover((s) => s.bg(t.hover)))
            .when(this.pressed === w.id && this.over !== w.id, (el) => el.opacity(0.5))
            .map((el) => this.dropLine(el, w, i, t))
            .on_mouse_down('left', () => {
            this.pressed = w.id;
            this.over = w.id;
        })
            .on_mouse_move((_e, cx) => {
            const source = spaces().find((s) => s.id === this.pressed);
            const over = source?.machine === w.machine ? w.id : undefined;
            if (this.pressed === undefined || this.over === over) {
                return;
            }
            this.over = over;
            cx.notify();
        })
            .on_mouse_up('left', (_e, cx) => {
            this.drop(w);
            cx.notify();
        })
            .on_mouse_down('right', () => {
            openOverlay({
                mod: 'menu',
                kind: 'popup',
                width: 200,
                height: 260,
                props: {
                    tab: 'space',
                    target: { id: w.id },
                },
            });
        })
            .child(gutter(n, w.active, status, tree, t, z))
            .child(v_flex()
            .flex_1()
            .min_w(0)
            .gap(1)
            .child(this.nameLine(w, g, kids, t, z))
            .map((el) => (meta ? el.child(meta) : el))
            .map((el) => (topic ? el.child(topicRow(topic, t, z)) : el)));
    }
    // The name, with the fold toggle of a repository that has worktrees.
    nameLine(w, g, kids, t, z) {
        return h_flex()
            .h(z.line)
            .items_center()
            .child(div()
            .flex_1()
            .min_w(0)
            .truncate()
            .text_color(w.active ? t.accent : t.foreground)
            .when(w.active, (el) => el.font_bold())
            .child(spaceLabel(w.name)))
            .when(g !== null && kids.length > 0, (el) => el.child(this.foldToggle(w, g?.repo ?? '', kids, t, z)));
    }
    // ▾ over a repository's worktrees; folded, ▸ and how many, in accent when
    // the shown space is among them.
    foldToggle(w, repo, kids, t, z) {
        const folded = this.foldedRepos.has(repo);
        const hidesShown = folded && kids.some((k) => k.w.active);
        return div()
            .id(`tui-fold-${w.id}`)
            .flex_none()
            .px(3)
            .text_size(z.small)
            .text_color(hidesShown ? t.accent : t.dim)
            .hover((s) => s.text_color(t.accent))
            .on_mouse_down('left', (_e, cx) => {
            cx.stop_propagation();
            toggle(this.foldedRepos, repo, 'folded-repos');
            cx.notify();
        })
            .child(folded ? `▸${String(kids.length)}` : '▾');
    }
    // `── name ───`, clickable to fold the machine's spaces. A machine that
    // can't be reached says so; a folded one shows its worst agent and count.
    machineRule(m, listed, ag, t, z) {
        const key = machineKey(m);
        const folded = this.foldedMachines.has(key);
        const mine = listed.filter((r) => r.w.machine === m);
        const ids = new Set(mine.map((r) => r.w.id));
        const status = worstStatus(ag.filter((a) => ids.has(a.space)).map((a) => a.status));
        const layout = m === null ? 'ready' : machines().find((x) => x.name === m)?.layout;
        return h_flex()
            .id(`tui-machine-${m ?? 'local'}`)
            .h(z.line)
            .px(6)
            .items_center()
            .text_size(z.small)
            .gap(6)
            .text_color(t.dim)
            .hover((s) => s.bg(t.hover))
            .on_click((_e, cx) => {
            toggle(this.foldedMachines, key, 'folded-machines');
            cx.notify();
        })
            .child(folded ? '─▸' : '──')
            .child(div()
            .when(folded && mine.some((r) => r.w.active), (el) => el.text_color(t.accent))
            .child(m ?? 'local'))
            .when(layout === 'loading', (el) => el.child(div().text_color(t.working).child('◐')))
            .when(layout === 'unavailable', (el) => el.child(div().text_color(t.blocked).child('unreachable')))
            .child(div().flex_1().h(1).bg(t.border))
            .when(folded, (el) => el.child(stateIcon(status, t, z)).child(div().child(String(mine.length))));
    }
    // Keeps the keyboard cursor's row on screen, once per move of it.
    reveal(entries) {
        const { cursor } = this;
        if (cursor === this.revealed) {
            return;
        }
        this.revealed = cursor;
        const index = entries.findIndex((e) => 'row' in e && e.row.w.id === cursor);
        if (index !== -1) {
            this.scroll.scroll_to_item(index);
        }
    }
    // While a row is dragged over another one: a line where it would land.
    dropLine(el, w, i, t) {
        if (this.pressed === undefined || this.over !== w.id || this.pressed === w.id) {
            return el;
        }
        const { pressed } = this;
        const fromIndex = spaces().findIndex((s) => s.id === pressed);
        return el.child(div()
            .absolute()
            .left(0)
            .right(0)
            .h(1)
            .bg(t.accent)
            .when(fromIndex < i, (line) => line.bottom(0))
            .when(fromIndex > i, (line) => line.top(0)));
    }
    drop(w) {
        const from = this.pressed;
        const { over } = this;
        this.pressed = undefined;
        this.over = undefined;
        if (from !== undefined && over === w.id && from !== w.id) {
            const index = spaces().findIndex((s) => s.id === w.id);
            if (index !== -1) {
                run('space.move', {
                    id: from,
                    index: index + 1,
                });
            }
        }
        else if (from === w.id) {
            run('space.select', { id: w.id });
        }
    }
    init(cx) {
        this.handle = cx.focus_handle();
        // Nothing redraws the list when a click elsewhere takes the keyboard:
        // poll for it, or the navigation hint and cursor stay on screen.
        cx.timer.every(250, (cx) => {
            const now = this.handle?.is_focused() ?? false;
            if (now === this.drawnFocused) {
                return;
            }
            if (!now) {
                this.cursor = undefined;
            }
            cx.notify();
        });
        if (checking()) {
            return;
        }
        cx.timer.every(250, (cx) => {
            this.checkNew(cx);
            // Nothing else redraws the rules when a machine drops or comes back.
            const seen = JSON.stringify(machines());
            if (seen === this.machinesSeen) {
                return;
            }
            this.machinesSeen = seen;
            cx.notify();
        });
        cx.spawn(async (cx) => {
            for (;;) {
                const c = await nextCommand();
                if (c === 'focus' || c === 'navigate') {
                    this.navigate(cx);
                }
            }
        });
    }
    render() {
        const t = colors();
        const z = sidebarSizes(settings().font_size);
        const listed = this.nest(spaces(), panes()).filter((r) => this.shown.has(r.w.id));
        const kidsOf = Map.groupBy(listed.filter((r) => r.under !== undefined), (r) => r.under ?? '');
        this.parents = new Set(kidsOf.keys());
        const rows = this.ordered(listed);
        this.rows = rows;
        const ag = agents();
        const ps = panes();
        const remote = [...new Set(listed.map((r) => r.w.machine).filter((m) => m !== null))].toSorted((a, b) => a.localeCompare(b));
        const entries = [null, ...remote].flatMap((m) => [
            ...(remote.length > 0 ? [{ head: m }] : []),
            ...rows.filter((r) => r.w.machine === m).map((row) => ({ row })),
        ]);
        this.reveal(entries);
        const kids = (r) => r.g && r.under === undefined ? (kidsOf.get(r.g.repo) ?? []) : [];
        const children = entries.map((e) => 'row' in e
            ? this.row(e.row, t, z, ag, ps, kids(e.row))
            : this.machineRule(e.head, listed, ag, t, z));
        const focusedNow = this.handle?.is_focused() ?? false;
        this.drawnFocused = focusedNow;
        return v_flex()
            .id('tui-spaces')
            .map((el) => (this.handle ? el.track_focus(this.handle) : el))
            .on_key_down((e, cx) => {
            this.key(e, cx);
        })
            .size_full()
            .min_h(0)
            .bg(t.chrome)
            .text_size(z.name)
            .child(h_flex()
            .h(z.header)
            .pl(16)
            .pr(6)
            .items_center()
            .justify_between()
            .text_size(z.small)
            .text_color(t.dim)
            .child(focusedNow ? div().text_color(t.accent).child('Spaces  j/k ⏎ esc') : 'Spaces')
            .child(div()
            .id('tui-space-new')
            .px(5)
            .hover((s) => s.bg(t.hover).text_color(t.foreground))
            .on_click(() => {
            run('space.new');
        })
            .child('+')))
            .child(v_flex()
            .id('tui-spaces-list')
            .flex_1()
            .min_h(0)
            .overflow_y_scrollbar()
            .track_scroll(this.scroll)
            .on_mouse_up('left', (_e, cx) => {
            this.pressed = undefined;
            cx.notify();
        })
            .children(children));
    }
}
