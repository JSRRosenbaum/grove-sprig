// The herdr TUI, in the app: one mod, two roles chosen by props.
//   props().overlay       → the ctrl-b keyboard overlay (prefix, resize, copy modes)
//   props().view "spaces" → the TUI-style spaces sidebar
//   props().view "tabs"   → the tab bar
import { props } from 'herdr';
import { div, View } from 'gpui-kit';
import { Tabs } from "./tabs.js";
import { Overlay } from "./overlay.js";
import { Sidebar } from "./sidebar.js";
const pick = (p) => {
    if (p.overlay) {
        return new Overlay();
    }
    if (p.view === 'spaces') {
        return new Sidebar();
    }
    if (p.view === 'tabs') {
        return new Tabs();
    }
    return undefined;
};
export default class Tui extends View {
    role;
    init(p, cx) {
        this.role = pick(p ?? props() ?? {});
        this.role?.init(cx);
    }
    render(cx) {
        return this.role
            ? this.role.render(cx)
            : div().child('tui: give props { view: "spaces" | "tabs" } or open it with mod.open');
    }
    close() {
        this.role?.onClosed?.();
    }
}
