// What the sidebar shows of a space's git repository. Cloned from the shipped
// `spaces` mod, with the dirty count added.
import { exec } from 'herdr';
const place = (s, ps) => {
    const tabs = new Set(s.tabs.map((c) => c.id));
    return ps.find((p) => tabs.has(p.tab) && p.cwd)?.cwd ?? s.folder;
};
// Where a space's git is read: `[machine, folder]` as JSON.
export const where = (s, ps) => JSON.stringify([s.machine, place(s, ps)]);
export const parseWhere = (key) => JSON.parse(key);
const base = (path) => path.split('/').findLast(Boolean) ?? path;
const repoName = (common) => {
    if (common.endsWith('/.git')) {
        return base(common.slice(0, -5));
    }
    const own = base(common);
    return own === '.bare' ? base(common.slice(0, -own.length - 1)) : own.replace(/\.git$/, '');
};
// Every run of a batch is awaited before one failure is thrown, so none is
// left running unobserved.
const settle = async (...runs) => {
    const done = await Promise.allSettled(runs);
    const failed = done.find((d) => d.status === 'rejected');
    if (failed) {
        throw failed.reason;
    }
    return done.flatMap((d) => (d.status === 'fulfilled' ? [d.value] : []));
};
const NO_RESULT = {
    code: 1,
    stdout: '',
    stderr: '',
};
const counts = (r) => {
    if (r.code !== 0) {
        return [0, 0];
    }
    const [ahead = 0, behind = 0] = r.stdout.trim().split(/\s+/).map(Number);
    return [ahead, behind];
};
export const check = async (key) => {
    const [on, cwd] = parseWhere(key);
    const git = (...args) => exec('git', args, {
        cwd,
        on,
    });
    const [top = NO_RESULT, common = NO_RESULT] = await settle(git('rev-parse', '--path-format=absolute', '--show-toplevel'), git('rev-parse', '--path-format=absolute', '--git-common-dir'));
    if (top.code !== 0 || common.code !== 0) {
        const stderr = top.code === 0 ? common.stderr : top.stderr;
        return { git: /not a git repository/i.test(stderr) ? null : undefined };
    }
    const topDir = top.stdout.replace(/\n$/, '');
    const repo = common.stdout.replace(/\n$/, '');
    // --no-optional-locks: status must not rewrite the index, or the repo watch wakes itself.
    const [branch = NO_RESULT, ahead = NO_RESULT, status = NO_RESULT] = await settle(git('symbolic-ref', '-q', 'HEAD'), git('rev-list', '--left-right', '--count', 'HEAD...@{upstream}'), git('--no-optional-locks', 'status', '--porcelain'));
    const [aheadBy, behindBy] = counts(ahead);
    return {
        git: {
            name: repoName(repo),
            branch: branch.code === 0 ? branch.stdout.trim().replace(/^refs\/heads\//, '') : '(detached)',
            ahead: aheadBy,
            behind: behindBy,
            dirty: status.code === 0 ? status.stdout.split('\n').filter(Boolean).length : 0,
            repo: JSON.stringify([on, repo]),
            linked: repo !== `${topDir}/.git`,
        },
        ...(!on && { watch: repo }),
    };
};
