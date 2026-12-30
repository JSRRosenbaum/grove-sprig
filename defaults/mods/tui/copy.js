// Copy mode: a vim-style cursor kept by the mod, shown as the terminal's
// selection. Keys change the state at once; sync.ts draws it.
import { h_flex, v_flex } from 'gpui-base';
import { focused, notify, panes, run, terminalRows } from 'herdr';
import { div } from 'gpui-kit';
import { hintLine } from "./hint.js";
import {} from "./colors.js";
import { select, selectAtCursor, shown } from "./sync.js";
import { MOVES, colAt, find, indexAt, isMotion, motion, rowText, rowWidth, sameSpan, span, step, toggleMode, } from "./logic.js";
const HINTS = [
    ['hjkl', 'move'],
    ['w b e  W B E', 'words'],
    ['{ }', 'paragraph'],
    ['0 $ g G', 'line/top/end'],
    ['PgUp PgDn ^b ^f ^u ^d', 'pages'],
    ['v Space', 'select'],
    ['V', 'lines'],
    ['y Enter', 'copy'],
    ['/ ? n N', 'search'],
    ['q', 'quit'],
];
const MODE_NAMES = {
    normal: '',
    char: '-- VISUAL --',
    line: '-- V-LINE --',
};
const cellText = (c) => `L${String(c.row + 1)}:C${String(c.col + 1)}`;
// Rows a read gives at most.
const READ_ROWS = 128;
// Rows either side of the cursor a word or paragraph motion looks at.
const MOTION_ROWS = 512;
// Rows `from` up to `to` of the terminal, history and screen, as text.
const readRows = (term, from, to) => {
    const out = [];
    for (let r = from; r < to; r += READ_ROWS) {
        const read = terminalRows(term, r, Math.min(READ_ROWS, to - r));
        if (!read || read.rows.length === 0) {
            break;
        }
        out.push(...read.rows.map((row) => rowText(row.cells)));
    }
    return out;
};
const rowCount = (term) => terminalRows(term, 0, 0)?.total ?? 0;
// How often copy mode looks for its terminal losing focus or closing.
const WATCH_MS = 100;
export class CopyMode {
    state;
    shown;
    // The task copy mode lives in: actions wait and redraw through it.
    cx;
    // Set once the terminal is gone: a command to it would raise an error toast.
    gone = false;
    ended = false;
    // Keys act in order: one after a `y` waits for the copy.
    chain;
    ready;
    query = '';
    dir = 1;
    typing;
    note = '';
    term;
    exit;
    constructor(term, exit) {
        this.term = term;
        this.exit = exit;
        this.chain = new Promise((resolve) => {
            this.ready = resolve;
        });
    }
    // Read live, so a resize is followed. The alternate screen has no scroll:
    // then the rows are the screen.
    grid() {
        const rows = rowCount(this.term);
        const last = terminalRows(this.term, Math.max(0, rows - 1), 1)?.rows[0];
        const scroll = panes().find((p) => p.terminal === this.term)?.scroll;
        return {
            rows,
            cols: rowWidth(last?.cells ?? []),
            page: scroll ? scroll.len : rows,
        };
    }
    // Once copy mode ends, its task is gone and the selection cleared.
    show() {
        if (!this.state || this.ended) {
            return;
        }
        const target = span(this.state, this.grid());
        if (!this.shown || !sameSpan(this.shown, target)) {
            this.shown = target;
            select(this.term, target);
        }
        this.cx?.notify();
    }
    act(action) {
        const previous = this.chain;
        this.chain = (async () => {
            await previous;
            try {
                if (!this.state) {
                    return;
                }
                this.state = await action(this.state);
                this.show();
            }
            catch (error) {
                console.log('tui copy:', error);
            }
        })();
    }
    halfPage() {
        return Math.max(1, Math.floor(this.grid().page / 2));
    }
    move(s, direction, times = 1) {
        return {
            ...s,
            cursor: step(s.cursor, direction, times, this.grid()),
        };
    }
    action(k) {
        switch (k) {
            case 'escape': {
                return (s) => {
                    if (s.mode === 'normal') {
                        this.leave();
                    }
                    return {
                        ...s,
                        mode: 'normal',
                    };
                };
            }
            case 'q': {
                return (s) => {
                    this.leave();
                    return s;
                };
            }
            case 'y':
            case 'enter': {
                return (s) => this.yank(s);
            }
            case 'v':
            case 'space': {
                return (s) => toggleMode(s, 'char');
            }
            case 'V': {
                return (s) => toggleMode(s, 'line');
            }
            case 'ctrl-u':
            case 'ctrl-d': {
                return (s) => this.move(s, k === 'ctrl-u' ? 'up' : 'down', this.halfPage());
            }
            case 'n':
            case 'N': {
                return (s) => this.search(s, k === 'n' ? this.dir : this.reverse());
            }
        }
        const direction = MOVES[k];
        if (direction) {
            return (s) => this.move(s, direction);
        }
        if (isMotion(k)) {
            return (s) => this.textMotion(s, k);
        }
        return undefined;
    }
    reverse() {
        return this.dir > 0 ? -1 : 1;
    }
    // Runs once however copy mode ends, a key or the popup closing; a `y` has
    // copied by then.
    end() {
        if (this.ended) {
            return;
        }
        this.ended = true;
        if (!this.gone) {
            run('terminal.clear_selection', { terminal: this.term });
        }
    }
    leave() {
        this.end();
        this.exit();
    }
    // Keys go to the popup, not to a terminal: once focus leaves this one, or it
    // closes, copy mode would act out of sight.
    async watch(cx) {
        while (!this.ended && focused()?.terminal === this.term) {
            await cx.sleep(WATCH_MS);
        }
        this.gone = panes().every((p) => p.terminal !== this.term);
        this.leave();
    }
    // Copies what the app shows, so wait for it to catch up with the keys.
    async yank(s) {
        if (s.mode !== 'normal') {
            if (this.cx && this.shown) {
                await shown(this.cx, this.term, this.shown);
            }
            run('terminal.copy');
            const { start, end } = span(s, this.grid());
            const lines = Math.abs(end.row - start.row) + 1;
            notify({
                title: 'Copied to clipboard',
                body: lines === 1 ? '1 line' : `${String(lines)} lines`,
                level: 'success',
            });
        }
        this.leave();
        return s;
    }
    textMotion(s, kind) {
        const { row } = s.cursor;
        const from = Math.max(0, row - MOTION_ROWS);
        const to = Math.min(rowCount(this.term), row + MOTION_ROWS + 1);
        return goTo(s, this.onText(s.cursor, from, to, (lines, at) => motion(lines, at, kind)));
    }
    search(s, dir) {
        const { query } = this;
        if (!query) {
            return s;
        }
        const hit = this.onText(s.cursor, 0, rowCount(this.term), (lines, at) => find(lines, at, query, dir));
        this.note = hit ? '' : `not found: ${query}`;
        return goTo(s, hit);
    }
    typeQuery(e, k, typing) {
        if (k === 'escape') {
            this.typing = undefined;
            return;
        }
        if (k === 'enter') {
            this.query = typing.text;
            this.dir = typing.dir;
            this.typing = undefined;
            this.act((s) => this.search(s, this.dir));
            return;
        }
        if (k === 'backspace') {
            typing.text = typing.text.slice(0, -1);
            return;
        }
        if (e.key_char && !e.modifiers.control && !e.modifiers.platform) {
            typing.text += e.key_char;
        }
    }
    // A motion or search over rows `from` up to `to`, from and to app cells.
    // A column counts code points in the text, not cells, so it is converted.
    onText(at, from, to, fn) {
        const rows = readRows(this.term, from, to);
        const here = rows[at.row - from];
        if (!here) {
            return undefined;
        }
        const hit = fn(rows.map((r) => r.text), {
            row: at.row - from,
            col: indexAt(here, at.col),
        });
        const there = hit && rows[hit.row];
        return (hit &&
            there && {
            row: hit.row + from,
            col: colAt(there, hit.col),
        });
    }
    statusLeft(t) {
        const { typing } = this;
        if (typing) {
            return h_flex()
                .child(div()
                .text_color(t.accent)
                .child(typing.dir > 0 ? '/' : '?'))
                .child(div().text_color(t.foreground).child(typing.text))
                .child(div().w(7).h(15).bg(t.accent));
        }
        if (this.note) {
            return div().text_color(t.blocked).child(this.note);
        }
        return div()
            .text_color(t.accent)
            .font_bold()
            .child(this.state ? MODE_NAMES[this.state.mode] : '');
    }
    // Vim's last line: the mode or the query being typed, and where the cursor is.
    status(t) {
        const at = this.state?.cursor;
        return h_flex()
            .h(20)
            .px(10)
            .gap(16)
            .items_center()
            .border_t_1()
            .border_color(t.border)
            .child(this.statusLeft(t))
            .child(div().flex_1())
            .when(Boolean(this.query) && !this.typing, (el) => el.child(div()
            .text_color(t.dim)
            .child(`${this.dir > 0 ? '/' : '?'}${this.query}`)))
            .when(Boolean(at), (el) => el.child(div()
            .text_color(t.muted)
            .child(at ? cellText(at) : '')));
    }
    start(cx) {
        cx.spawn(async (cx) => {
            const at = rowCount(this.term) > 0 ? await selectAtCursor(cx, this.term) : undefined;
            if (!at) {
                console.log('tui copy: no terminal view or cursor', this.term);
                this.leave();
                return;
            }
            this.cx = cx;
            this.shown = {
                start: at,
                end: at,
            };
            this.state = {
                mode: 'normal',
                anchor: at,
                cursor: at,
            };
            this.ready?.();
            cx.notify();
            await this.watch(cx);
        });
    }
    // The app closes a popup on Esc without asking the mod: leave no selection
    // behind.
    onClosed() {
        this.end();
    }
    key(e, k) {
        if (this.typing) {
            this.typeQuery(e, k, this.typing);
            return;
        }
        // Synchronous, so the query's first letters don't race the chain.
        if (k === '/' || k === '?') {
            this.typing = {
                dir: k === '/' ? 1 : -1,
                text: '',
            };
            return;
        }
        const action = this.action(k);
        if (!action) {
            return;
        }
        this.note = '';
        this.act(action);
    }
    body(t) {
        return v_flex().child(hintLine(t, HINTS)).child(this.status(t));
    }
}
const goTo = (s, to) => to
    ? {
        ...s,
        cursor: to,
    }
    : s;
