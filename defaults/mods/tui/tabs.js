// The tab bar: the shown space's tabs as rounded chips. A click shows a tab,
// a double-click renames it, a drag onto another moves it there, and the ×
// that replaces its status dot on hover closes it.
import { h_flex } from 'gpui-base';
import { div } from 'gpui-kit';
import { fonts, layout, run, settings, spaces, window } from 'herdr';
import { colors } from "./colors.js";
import { barLead, nerdFont, tabTitle } from "./logic.js";
const CHIP = 32;
const named = (v) => (typeof v === 'string' ? v : undefined);
export class Tabs {
    pressed;
    over;
    hovered;
    // Without a Nerd Font an icon would draw as a box: it is left out.
    iconFont;
    // The status dot, or × while the pointer is on the tab. The slot keeps its
    // width either way, so the chip doesn't jump.
    corner(tab, t) {
        const slot = div()
            .id(`tui-tab-x-${tab.id}`)
            .flex_none()
            .w(16)
            .h(16)
            .flex()
            .items_center()
            .justify_center();
        if (this.hovered === tab.id) {
            return slot
                .rounded(4)
                .text_size(14)
                .text_color(t.dim)
                .hover((s) => s.bg(t.selected).text_color(t.foreground))
                .on_mouse_down('left', (_e, cx) => {
                cx.stop_propagation();
            })
                .on_click((_e, cx) => {
                cx.stop_propagation();
                run('tab.close', { id: tab.id });
            })
                .child('×');
        }
        const mark = tab.status && tab.status !== 'idle' ? tab.status : undefined;
        return slot.when(mark !== undefined, (el) => el.child(div()
            .w(7)
            .h(7)
            .rounded_full()
            .bg(t[mark ?? 'idle'])));
    }
    tab(tab, t) {
        const target = this.pressed !== undefined && this.pressed !== tab.id && this.over === tab.id;
        const title = tabTitle(tab);
        return h_flex()
            .id(`tui-tab-${tab.id}`)
            .relative()
            .flex_none()
            .max_w(280)
            .h(CHIP)
            .pl(14)
            .pr(8)
            .gap(8)
            .items_center()
            .rounded(8)
            .border_1()
            .when(tab.active, (el) => el.bg(t.raised).border_color(t.border).text_color(t.foreground))
            .when(!tab.active, (el) => el
            .border_color(t.chrome)
            .text_color(t.muted)
            .hover((s) => s.bg(t.raised).text_color(t.foreground)))
            .when(target, (el) => el.border_color(t.accent))
            .on_hover((hovered, cx) => {
            if (hovered) {
                this.hovered = tab.id;
            }
            else if (this.hovered === tab.id) {
                this.hovered = undefined;
            }
            cx.notify();
        })
            .on_mouse_down('left', () => {
            this.pressed = tab.id;
        })
            .on_mouse_move((_e, cx) => {
            if (this.pressed === undefined || this.over === tab.id) {
                return;
            }
            this.over = tab.id;
            cx.notify();
        })
            .on_mouse_up('left', (_e, cx) => {
            const from = this.pressed;
            this.pressed = undefined;
            this.over = undefined;
            if (from !== undefined && from !== tab.id) {
                run('tab.move', {
                    id: from,
                    index: tab.index,
                });
            }
            cx.notify();
        })
            .on_click((e) => {
            if (e.click_count === 2) {
                run('tab.rename', { id: tab.id });
            }
            else {
                run('tab.select', { id: tab.id });
            }
        })
            .child(div()
            .flex_none()
            .text_size(12.5)
            .font_bold()
            .text_color(tab.active ? t.accent : t.dim)
            .child(String(tab.index)))
            .when(title.icon !== undefined && this.iconFont !== undefined, (el) => el.child(div()
            .flex_none()
            .font_family(this.iconFont ?? '')
            .text_color(tab.active ? t.accent : t.dim)
            .child(title.icon ?? '')))
            .when(title.name !== undefined, (el) => el.child(div()
            .min_w(0)
            .truncate()
            .when(tab.active, (d) => d.font_bold())
            .child(title.name ?? '')))
            .when(tab.zoomed, (el) => el.child(div()
            .flex_none()
            .px(4)
            .rounded(3)
            .text_size(11)
            .bg(t.selected)
            .text_color(t.muted)
            .child('zoom')))
            .child(this.corner(tab, t));
    }
    init() {
        const s = settings();
        this.iconFont = nerdFont([named(s.ui_font), named(s.font)], fonts());
    }
    render(_cx) {
        const t = colors();
        const w = window();
        const lights = w?.platform === 'macos' && w.titlebar === 'none' && !w.fullscreen;
        const lead = barLead(layout(), lights);
        const space = spaces().find((s) => s.active);
        // A settled tab is put away: it shows again once it's selected.
        const tabs = (space?.tabs ?? []).filter((tab) => tab.active || !tab.settled);
        return h_flex()
            .id('tui-tabs')
            .size_full()
            .items_center()
            .bg(t.chrome)
            .border_b_1()
            .border_color(t.border)
            .text_size(14)
            .on_mouse_up('left', (_e, cx) => {
            this.pressed = undefined;
            this.over = undefined;
            cx.notify();
        })
            .child(div().flex_none().w(lead).h_full().border_r_1().border_color(t.border))
            .child(h_flex()
            .flex_1()
            .min_w(0)
            .px(10)
            .gap(6)
            .items_center()
            .overflow_x_hidden()
            .children(tabs.map((tab) => this.tab(tab, t)))
            .child(div()
            .id('tui-tab-new')
            .flex_none()
            .w(CHIP)
            .h(CHIP)
            .flex()
            .items_center()
            .justify_center()
            .rounded(8)
            .text_size(18)
            .text_color(t.dim)
            .hover((s) => s.bg(t.raised).text_color(t.accent))
            .on_click(() => {
            run('tab.new');
        })
            .child('+')));
    }
}
