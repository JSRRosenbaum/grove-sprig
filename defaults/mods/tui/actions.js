// Prefix keys that are more than one app command.
import { agents, focused, hc, layout, notify, openOverlay, panes, run, spaces, } from 'herdr';
// tab / shift-tab: the shown tab's panes in order, wrapping.
export const cyclePane = (by) => {
    const f = focused();
    const list = panes().filter((p) => p.tab === f?.tab);
    if (list.length < 2) {
        return;
    }
    const i = Math.max(0, list.findIndex((p) => p.pane === f?.pane));
    const next = list[(i + by + list.length) % list.length];
    if (next) {
        run('pane.focus', { pane: next.pane });
    }
};
const hasSpacesView = (node) => {
    if (node?.content?.mod === 'tui' && node.content.props?.view === 'spaces') {
        return true;
    }
    return (node?.children ?? []).some((child) => hasSpacesView(child));
};
// prefix+w: the tui sidebar takes the keyboard through its nextCommand(); a
// layout without one gets the picker.
export const showSpaces = () => {
    if (!hasSpacesView(layout())) {
        run('mod.open', { name: 'picker' });
        return;
    }
    run('layout.show', { id: 'sidebar' });
    run('tui.navigate');
};
export const newWorktree = () => {
    const f = focused();
    if (!f?.space) {
        return;
    }
    openOverlay({
        mod: 'worktree',
        kind: 'dialog',
        width: 440,
        height: 260,
        props: {
            space: f.space,
            folder: f.cwd,
            action: 'new',
        },
    });
};
// prefix+o: the latest agent that's blocked or done.
export const openAttention = () => {
    const [best] = agents()
        .filter((a) => a.status === 'blocked' || a.status === 'done')
        .toSorted((a, b) => b.seq - a.seq);
    if (best) {
        run('agent.focus', { terminal: best.address });
    }
};
// The editor's tab makes the temp file and removes it however the editor
// ends: closing the tab hangs the shell up rather than exiting it.
const EDIT = 'f="$(mktemp "${TMPDIR:-/tmp}/herdr-scrollback.XXXXXX")" || exit 1; trap \'rm -f "$f"\' EXIT; trap exit HUP TERM INT; hc read "$1" --lines 100000 > "$f" && ${EDITOR:-vi} "$f"';
// prefix+e: the focused terminal's scrollback in $EDITOR, in a new tab.
export const editScrollback = () => {
    const term = focused()?.terminal;
    if (term) {
        run('tab.new', { argv: ['sh', '-c', EDIT, 'sh', term] });
    }
};
// A program in a terminal of its own, on the focused space's machine and in
// its folder, over the window. --rm and the dialog both end with the program.
export const openPopup = async (program) => {
    const f = focused();
    const machine = spaces().find((s) => s.id === f?.space)?.machine;
    const failed = (body) => {
        notify({
            title: `${program} did not start`,
            body,
            level: 'error',
        });
    };
    let r;
    try {
        r = await hc([
            'run',
            '--bg',
            '--json',
            '--no-parent',
            '--rm',
            ...(machine ? ['--on', machine] : []),
            ...(f?.cwd ? ['--cwd', f.cwd] : []),
            '--',
            program,
        ]);
    }
    catch (error) {
        failed(String(error));
        return;
    }
    let started = {};
    try {
        started = JSON.parse(r.stdout);
    }
    catch {
        // Not JSON: reported below with stderr.
    }
    if (!started.address) {
        failed(started.error?.message ?? r.stderr.trim());
        return;
    }
    openOverlay({
        kind: 'dialog',
        width: 0.8,
        height: 0.8,
        layout: {
            type: 'block',
            content: { terminal: started.address },
        },
    });
};
