// The pieces of a space's row in the sidebar that hold no list state.
import { h_flex } from 'gpui-base';
import { div } from 'gpui-kit';
const SPIN = ['⠋', '⠙', '⠹', '⠸', '⠼', '⠴', '⠦', '⠧', '⠇', '⠏'];
const ICON = {
    blocked: '!',
    done: '●',
    idle: '○',
};
// Blank without an agent, so only spaces with one draw the eye.
export const stateIcon = (status, t, z) => {
    const cell = div().w(z.cell).flex_none();
    if (status === undefined) {
        return cell;
    }
    const icon = cell.text_color(t[status]);
    return status === 'working' ? icon.frames(SPIN, 90) : icon.child(ICON[status]);
};
// The space's place in the list, as tmux numbers windows; the shown one in accent.
const number = (n, active, t, z) => div()
    .w(z.cell)
    .flex_none()
    .text_size(z.small)
    .text_center()
    .text_color(active ? t.accent : t.dim)
    .when(active, (el) => el.font_bold())
    .child(String(n));
// Number, state and a worktree's tree glyph, centred on the name's line; the
// rows under the name start where it does.
export const gutter = (n, active, status, tree, t, z) => h_flex()
    .flex_none()
    .h(z.line)
    .gap(6)
    .items_center()
    .child(number(n, active, t, z))
    .child(stateIcon(status, t, z))
    .when(tree, (el) => el.child(div()
    .text_color(t.dim)
    .child(tree ?? '')));
// Ahead, behind and dirty, the ones that aren't zero, in brackets.
const gitStatus = (g, t) => {
    const counts = [
        [g.ahead, '↑', t.done],
        [g.behind, '↓', t.blocked],
        [g.dirty, '●', t.working],
    ];
    const shown = counts.filter(([n]) => n > 0);
    return h_flex()
        .flex_none()
        .when(shown.length > 0, (el) => el
        .child(div().text_color(t.dim).child('['))
        .children(shown.map(([n, sign, color], k) => div()
        .when(k > 0, (c) => c.ml(4))
        .text_color(color)
        .child(`${sign}${String(n)}`)))
        .child(div().text_color(t.dim).child(']')));
};
// Under the name, so a long name keeps the whole width.
export const branchRow = (g, t, z) => h_flex()
    .h(z.metaLine)
    .gap(6)
    .items_center()
    .text_size(z.meta)
    .child(div().flex_initial().min_w(0).truncate().text_color(t.muted).child(g.branch))
    .child(gitStatus(g, t));
export const topicRow = (topic, t, z) => div()
    .h(z.topicLine)
    .truncate()
    .text_size(z.topic)
    .font_bold()
    .text_color(t.foreground)
    .child(topic);
