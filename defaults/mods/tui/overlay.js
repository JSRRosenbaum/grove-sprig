// The ctrl-b overlay: a which-key hint that takes the keyboard. Prefix mode
// runs one command and closes; resize and copy modes stay until Esc.
import { h_flex, v_flex } from 'gpui-base';
import { closeOverlay, focused, layout, props, run } from 'herdr';
import { div, } from 'gpui-kit';
import { CopyMode } from "./copy.js";
import { colors } from "./colors.js";
import { card, hintLine } from "./hint.js";
import { cyclePane, editScrollback, newWorktree, openAttention, openPopup, showSpaces, } from "./actions.js";
import { DIRECTIONS, keyName, tabInsets, prefixAction, PREFIX_GROUPS, } from "./logic.js";
const STEP = 40;
// A popup is as tall as its content, up to mod.json's height, and as wide as
// the window by mod.json, but 9px in from its top and left edges.
const POPUP_INSET = 9;
// When the layout can't tell where the terminals are, the card spans the window.
const WINDOW = {
    right: 0,
    bottom: 0,
    left: 0,
};
const TITLES = {
    prefix: {
        mode: 'PREFIX',
        detail: 'ctrl-b',
        help: 'esc · any other key closes',
    },
    resize: {
        mode: 'RESIZE',
        help: 'esc leaves',
    },
    copy: {
        mode: 'COPY',
        help: 'esc leaves',
    },
};
const RESIZE_HINTS = [
    ['h j k l / ←↓↑→', `move border ${String(STEP)}px`],
    ['H J K L / shift', `${String(STEP * 3)}px`],
    ['Esc Enter q', 'done'],
];
const overlayId = () => props().overlay;
const close = () => {
    closeOverlay(overlayId());
};
const runOnce = (act) => {
    if ('run' in act) {
        run(...act.run);
        return;
    }
    switch (act.special) {
        case 'cycle': {
            cyclePane(act.by);
            return;
        }
        case 'spaces': {
            showSpaces();
            return;
        }
        case 'worktree': {
            newWorktree();
            return;
        }
        case 'attention': {
            openAttention();
            return;
        }
        case 'scrollback': {
            editScrollback();
            return;
        }
        case 'popup': {
            void openPopup(act.program);
            return;
        }
    }
};
export class Overlay {
    mode = 'prefix';
    copy;
    handle;
    prefix(k, cx) {
        const act = prefixAction(k);
        if ('close' in act) {
            close();
            return;
        }
        if ('mode' in act) {
            if (act.mode === 'resize') {
                this.mode = 'resize';
            }
            else {
                this.enterCopy(cx);
            }
            return;
        }
        close();
        runOnce(act);
    }
    enterCopy(cx) {
        const term = focused()?.terminal;
        if (!term) {
            close();
            return;
        }
        this.mode = 'copy';
        this.copy = new CopyMode(term, close);
        this.copy.start(cx);
    }
    body(t) {
        if (this.copy) {
            return this.copy.body(t);
        }
        return this.mode === 'resize' ? hintLine(t, RESIZE_HINTS) : grid(t);
    }
    press(e, cx) {
        const k = keyName(e);
        if (this.copy) {
            this.copy.key(e, k);
        }
        else if (this.mode === 'resize') {
            resize(k);
        }
        else {
            this.prefix(k, cx);
        }
        cx.notify();
    }
    init(cx) {
        const handle = cx.focus_handle();
        this.handle = handle;
        handle.focus();
        // The popup may not be on screen yet in init: take the keyboard again once it is.
        cx.timer.after(30, () => {
            handle.focus();
        });
    }
    onClosed() {
        this.copy?.onClosed();
    }
    render() {
        const t = colors();
        // Over the terminals, as wide as they are, on the status bar.
        const root = layout();
        const at = (root && tabInsets(root)) ?? WINDOW;
        return (v_flex()
            .id('tui-overlay')
            .map((el) => (this.handle ? el.track_focus(this.handle) : el))
            .on_key_down((e, cx) => {
            cx.stop_propagation();
            this.press(e, cx);
        })
            // A press beside the card closes it, as one outside the popup would.
            .on_mouse_down('left', () => {
            close();
        })
            .w_full()
            .h(globalThis.window.viewport_size().height - POPUP_INSET - at.bottom)
            // The popup clips what lies past its edges: with no sidebar, the card
            // starts 9px in from the window's.
            .pl(Math.max(0, at.left - POPUP_INSET))
            .pr(at.right + POPUP_INSET)
            .justify_end()
            .child(card(t, TITLES[this.mode], this.body(t)).on_mouse_down('left', (_e, cx) => {
            cx.stop_propagation();
        })));
    }
}
const resize = (k) => {
    if (['escape', 'enter', 'q'].includes(k)) {
        close();
        return;
    }
    const big = k.startsWith('shift-') || /^[HJKL]$/.test(k);
    const direction = DIRECTIONS[k.replace(/^shift-/, '').toLowerCase()];
    if (direction) {
        run('pane.resize', {
            direction,
            px: big ? STEP * 3 : STEP,
        });
    }
};
const grid = (t) => {
    const column = ({ name, keys }) => v_flex()
        .flex_1()
        .min_w(0)
        .gap(1)
        .child(div().h(17).text_color(t.dim).child(`── ${name}`))
        .children(keys.map((b) => h_flex()
        .gap(6)
        .h(17)
        .items_center()
        .child(div()
        .w(36)
        .flex_none()
        .text_color(b.skip ? t.dim : t.accent)
        .font_bold()
        .child(b.show ?? b.key))
        .child(div()
        .min_w(0)
        .truncate()
        .text_color(b.skip ? t.dim : t.muted)
        .child(b.label))));
    return h_flex()
        .px(10)
        .pt(4)
        .pb(8)
        .gap(12)
        .items_start()
        .children(PREFIX_GROUPS.map((g) => column(g)));
};
