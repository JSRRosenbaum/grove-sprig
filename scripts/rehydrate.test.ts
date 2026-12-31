import { test, expect } from "bun:test";
import { agentKey, command, carriedFlags, readRecord, recoveryCandidates } from "../defaults/mods/revive/lib/core.js";
import { withCrushHooks, hasCrushHooks, withShellBlock } from "../defaults/mods/revive/revive.mjs";

test("Aurora stays distinct from plain OMP and resumes through its launcher", () => {
  const aurora = "/home/josephr/ai/services/auri-omp/candidates/bundle/omp/packages/coding-agent/dist/omp";
  expect(agentKey("omp", [aurora, "--config", "x"])).toBe("aurora");
  expect(agentKey(null, ["aurora", "--config", "x"])).toBe("aurora");
  expect(agentKey("omp", ["/home/josephr/.local/bin/omp", "--allow-home"])).toBe("omp");
  expect(command({
    agent: "aurora",
    session: "01a0fcb5-06dd-7574-b6e3-86a49029a6d4",
    flags: [],
    transcript: "/home/josephr/ai/services/auri-omp/staged/sessions/run.jsonl",
  })).toEqual(["aurora-revive", "/home/josephr/ai/services/auri-omp/staged/sessions/run.jsonl"]);
  const rec = readRecord({
    "revive.agent": "aurora",
    "revive.session": "01a0fcb5-06dd-7574-b6e3-86a49029a6d4",
    "revive.transcript": "/tmp/run.jsonl",
    "revive.cwd": "/tmp",
  });
  expect(rec).toMatchObject({ agent: "aurora", session: "01a0fcb5-06dd-7574-b6e3-86a49029a6d4", needs: [] });
});

test("Crush resumes by session and carries only safe switches", () => {
  expect(agentKey("crush", ["crush"])).toBe("crush");
  expect(command({ agent: "crush", session: "abc123", flags: ["--normal", "--yolo", "--data-dir", "/x"] }, "resume"))
    .toEqual(["crush", "--normal", "--yolo", "--session", "abc123"]);
  expect(carriedFlags("crush", ["crush", "--yolo", "--normal", "--data-dir", "/x", "--session", "old"]))
    .toEqual(["--yolo", "--normal"]);
  expect(command({ agent: "crush", session: "abc123", flags: ["--yolo", "--normal"] }, "resume", { unattended: true }))
    .toEqual(["crush", "--normal", "--session", "abc123"]);
});

test("Crush hooks merge without disturbing other hooks", () => {
  const before = { hooks: { PreToolUse: [{ matcher: "^bash$", command: "echo no" }] }, model: "x" };
  const after = withCrushHooks(before);
  expect(after.model).toBe("x");
  expect(after.hooks.PreToolUse).toEqual(before.hooks.PreToolUse);
  expect(hasCrushHooks(after)).toBe(true);
  expect(after.hooks.SessionStart).toHaveLength(1);
  expect(after.hooks.SessionEnd).toHaveLength(1);
  expect(after.hooks.SessionStart[0].command).toContain("revive.mjs hook --agent crush");
  expect(withCrushHooks(after)).toEqual(after);
  expect(hasCrushHooks(withCrushHooks(after, { remove: true }))).toBe(false);
});

test("safe recovery picks the newest duplicate record and skips running or manual rows", () => {
  const rec = (session: string, at: number, started: number) => ({
    agent: "omp", session, at, started, resumed: 0,
  });
  const rows = [
    { address: "t1", key: "k1", group: "recoverable", action: "resume", state: "lost", rec: rec("aaa", 100, 100) },
    { address: "t2", key: "k2", group: "recoverable", action: "resume", state: "lost", rec: rec("aaa", 200, 250) },
    { address: "t3", key: "k3", group: "recoverable", action: "resume", state: "interrupted", rec: rec("bbb", 300, 300) },
    { address: "t4", key: "k4", group: "running", action: "resume", state: "running", rec: rec("bbb", 400, 400) },
    { address: "t5", key: "k5", group: "failed", action: "resume", state: "failed", rec: rec("ccc", 500, 500) },
    { address: "t6", key: "k6", group: "missing", action: "forget", state: "lost", rec: rec("ddd", 600, 600) },
    { address: "t7", key: "k7", group: "recoverable", action: "resume", state: "lost", rec: rec("eee", 700, 700) },
  ];
  expect(recoveryCandidates(rows).map((row) => row.address)).toEqual(["t2", "t7"]);
});

test("install shell removal strips only Revive's block", () => {
  const before = "# keep\n# >>> herdr-revive >>>\nold hook\n# <<< herdr-revive <<<\n# after\n";
  const after = withShellBlock(before, { remove: true });
  expect(after).toContain("# keep");
  expect(after).toContain("# after");
  expect(after).not.toContain("herdr-revive");
});
