// The which-key look shared by the overlay's modes.
import { h_flex, v_flex } from 'gpui-base';
import { div } from 'gpui-kit';
import {} from "./colors.js";
// The header's height; its middle is the frame's top line.
const HEAD = 18;
// Key and what it does, side by side, wrapping.
export const hintLine = (t, pairs) => h_flex()
    .px(10)
    .py(6)
    .gap_x(16)
    .gap_y(4)
    .flex_wrap()
    .children(pairs.map(([k, label]) => h_flex()
    .gap(6)
    .child(div().text_color(t.accent).font_bold().child(k))
    .child(div().text_color(t.muted).child(label))));
// A box-drawing frame, ┌─ MODE ─── help ─┐, around `body`. The mode is
// inverted, as tmux shows the current window, with its detail beside it.
export const card = (t, { mode, detail, help }, body) => {
    // A piece of the top line: the lower half of the header, its top border drawn.
    const edge = () => div()
        .h(HEAD / 2)
        .self_end()
        .border_t_1()
        .border_color(t.accent);
    const modeChip = div().px(4).bg(t.accent).text_color(t.accent_foreground).font_bold().child(mode);
    const detailText = detail ? div().text_color(t.accent).font_bold().child(detail) : undefined;
    const title = h_flex().px(4).gap(6).child(modeChip);
    const helpText = div().px(4).text_color(t.dim).child(help);
    return v_flex()
        .w_full()
        .flex_none()
        .text_size(12)
        .text_color(t.foreground)
        .child(
    // Opaque like the TUI's frame row: the terminal must not show around the line.
    h_flex()
        .h(HEAD)
        .items_center()
        .bg(t.chrome)
        .child(edge().w(10).border_l_1())
        .child(detailText ? title.child(detailText) : title)
        .child(edge().flex_1())
        .child(helpText)
        .child(edge().w(10).border_r_1()))
        .child(v_flex()
        .bg(t.chrome)
        .border_l_1()
        .border_r_1()
        .border_b_1()
        .border_color(t.accent)
        .child(body));
};
