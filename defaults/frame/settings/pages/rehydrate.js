import { v_flex, h_flex } from "gpui-base";
import { appHome, exec, run, shared, setShared } from "herdr";

const AUTO_KEY = "rehydrate.autoInstall";
const autoInstall = () => shared(AUTO_KEY) === true;
const needsHooks = (doctor) => Boolean(doctor) && (
  Object.entries(doctor).some(([key, value]) => !["engine", "shell", "executionPolicy"].includes(key) && value === false)
  || (doctor.shell && typeof doctor.shell === "object" && Object.values(doctor.shell).some((value) => value === true))
);

const INTEGRATIONS = [
  ["claude", "Claude Code"], ["codex", "Codex"], ["pi", "pi"], ["omp", "OMP"],
  ["aurora", "Aurora"], ["agy", "Antigravity CLI"], ["crush", "Crush"], ["opencode", "OpenCode"],
  ["droid", "Droid"], ["cursor", "Cursor"], ["copilot", "Copilot CLI"],
  ["grok", "Grok"], ["muse", "Muse"],
];

const engine = () => `${appHome()}/mods/revive/revive.mjs`;

function parseDoctor(result) {
  if (!result || result.code !== 0) return { error: String(result?.stderr || result?.stdout || "revive.mjs doctor failed").trim() };
  try {
    const doctor = JSON.parse(result.stdout);
    return { doctor };
  } catch {
    return { error: "revive.mjs doctor returned invalid JSON" };
  }
}

export const rehydratePage = {
  initRehydrate() {
    if (this.rehydrateState) return;
    this.rehydrateState = { doctor: null, error: null, message: null, loading: false, busy: null, autoTried: false };
  },

  loadRehydrate(cx) {
    this.initRehydrate();
    if (this.rehydrateState.loading) return;
    this.rehydrateState.loading = true;
    this.rehydrateState.error = null;
    cx?.spawn?.(async (cx) => {
      let next;
      try {
        next = parseDoctor(await exec("node", [engine(), "doctor"]));
      } catch (error) {
        next = { error: String((error?.message ?? error) || "Could not run revive.mjs") };
      }
      this.rehydrateState.loading = false;
      if (next.doctor) this.rehydrateState.doctor = next.doctor;
      if (next.error) this.rehydrateState.error = next.error;
      if (next.doctor && autoInstall() && !this.rehydrateState.autoTried && needsHooks(next.doctor)) {
        this.rehydrateState.autoTried = true;
        this.runRehydrate("install", cx);
      }
      cx?.notify?.();
    });
  },

  runRehydrate(action, cx) {
    this.initRehydrate();
    if (this.rehydrateState.busy) return;
    this.rehydrateState.busy = action;
    this.rehydrateState.message = null;
    this.rehydrateState.error = null;
    cx?.notify?.();
    cx?.spawn?.(async (cx) => {
      try {
        const args = action === "install"
          ? [engine(), "install", "--no-shell", "--remove-shell"]
          : [engine(), action];
        const r = await exec("node", args);
        const raw = (r?.stdout ?? "").trim();
        const text = `${raw}${r?.stderr ? `\n${r.stderr.trim()}` : ""}`.trim();
        if (r?.code !== 0) this.rehydrateState.error = text || `revive.mjs ${action} exited ${r?.code}`;
        else if (action === "recover") {
          try {
            const out = JSON.parse(raw);
            const ok = Array.isArray(out.recovered) ? out.recovered.length : 0;
            const bad = Array.isArray(out.failed) ? out.failed.length : 0;
            this.rehydrateState.message = ok || bad
              ? `Resumed ${ok} session${ok === 1 ? "" : "s"}${bad ? `; ${bad} failed` : ""}.`
              : "No remembered sessions need recovery.";
            if (bad) this.rehydrateState.error = out.failed.map((f) => `${f.address}: ${f.error}`).join("; ");
          } catch {
            this.rehydrateState.message = text || "Recovery finished.";
          }
        } else this.rehydrateState.message = text || (action === "install" ? "Recording hooks installed; shell auto-resume is off." : "Running sessions remembered.");
      } catch (error) {
        this.rehydrateState.error = String((error?.message ?? error) || `Could not run revive.mjs ${action}`);
      }
      this.rehydrateState.busy = null;
      cx?.notify?.();
      this.rehydrateState.loading = false;
      this.loadRehydrate(cx);
    });
  },

  setAutoInstall(cx) {
    this.initRehydrate();
    if (this.rehydrateState.busy) return;
    const enabled = !autoInstall();
    setShared(AUTO_KEY, enabled);
    this.rehydrateState.autoTried = enabled;
    this.rehydrateState.error = null;
    this.rehydrateState.message = null;
    if (enabled) this.runRehydrate("install", cx);
    else {
      this.rehydrateState.message = "Automatic hook setup is off. Existing hooks stay installed.";
      cx?.notify?.();
    }
  },

  rehydrate(t, cx) {
    this.initRehydrate();
    const state = this.rehydrateState;
    const doctor = state.doctor;
    const integrations = doctor
      ? INTEGRATIONS.map(([key, name]) => {
          const value = key === "aurora" ? (doctor.aurora ?? doctor.omp) : doctor[key];
          return {
            key, name,
            state: value === true ? "ready" : value === false ? "missing" : "not detected",
          };
        })
      : [];
    const agents = integrations.filter((i) => i.state !== "not detected");
    const ready = agents.filter((i) => i.state === "ready").length;
    const shells = doctor?.shell ? Object.entries(doctor.shell).filter(([, on]) => on).map(([name]) => name) : [];
    const status = state.loading ? "Checking setup…"
      : state.error ? "Setup check failed."
        : doctor ? (agents.length && ready === agents.length && shells.length ? `${ready} integration${ready === 1 ? "" : "s"} ready · ${shells.join(", ")} shell` : `${ready} of ${agents.length} integration${agents.length === 1 ? "" : "s"} ready`) : "Setup has not been checked yet.";
    const actionButton = (id, label, action, primary = false) =>
      this.button(t, id, state.busy === action ? "Working…" : label,
        (_e, cx) => this.runRehydrate(action, cx), primary ? "primary" : "secondary");
    return v_flex().w_full().gap(20)
      .child(this.group(t, "Session recovery", [
        this.row(t, "Recover sessions", "After a reboot or core restart, resume remembered sessions one at a time. Skips duplicate labels, already-running sessions, failed records, and stale or missing transcripts; it never turns on Continue.", actionButton("st-rehydrate-recover", "Recover sessions", "recover", true)),
        this.row(t, "Revive sessions", "Resume or fork coding-agent sessions remembered on this computer. Sessions come back in their own folder; terminal panes and files stay intact.", this.button(t, "st-rehydrate-open", "Open Revive", () => run("mod.open", { name: "revive" }))),
        this.row(t, "Automatic hook setup", "Keep Revive's recording hooks installed for detected agents. Sprig updates them at startup or when this page opens; the shell auto-resume hook stays off.", this.toggle(t, "st-rehydrate-auto", autoInstall(), (_e, cx) => this.setAutoInstall(cx))),
        this.row(t, "Remember running sessions", "Record sessions that started before the hooks were installed (Claude Code, Codex, Grok, OMP and Aurora).", actionButton("st-rehydrate-adopt", "Remember running", "adopt")),
      ], "Safe recovery resumes one session at a time and leaves approval and sandbox bypass flags off. Automatic shell resume is disabled for new installations."))
      .child(this.group(t, "Setup", [
        this.row(t, "Status", status, this.button(t, "st-rehydrate-refresh", "Check again", () => { this.rehydrateState.autoTried = false; this.loadRehydrate(cx); })),
        ...integrations.map((item) => this.row(t, item.name,
          item.state === "ready" ? "Hooks or extension installed." : item.state === "missing" ? "Installed, but Revive's hooks are missing." : "Not detected on this computer.",
          this.pill(t, item.state, item.state === "ready" ? "accent" : item.state === "missing" ? "warn" : "muted"))),
      ])
        .when(Boolean(state.message), (el) => el.child(this.caption(t, state.message)))
        .when(Boolean(state.error), (el) => el.child(this.notice(t, state.error))))
  },
};
