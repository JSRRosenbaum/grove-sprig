import { v_flex, h_flex } from "gpui-base";
import { shared, setShared } from "herdr";

export const sprigPage = {
  sprig(t, cx) {
    const saved = shared("rowan.sidebar.fontRatio");
    const ratio = typeof saved === "number" && Number.isFinite(saved) && saved >= 0.6 && saved <= 1.2 ? saved : 0.8;
    const setRatio = (percent) => {
      const value = Math.max(60, Math.min(120, Math.round(percent / 5) * 5)) / 100;
      setShared("rowan.sidebar.fontRatio", value);
      cx.notify();
    };
    const footer = shared("rowan.sidebar.footer") !== false;
    const dimOffline = shared("rowan.sidebar.offlineDim") !== false;
    const agentDetails = shared("rowan.agents.details") !== false;
    const agentSort = shared("agents.sort") === "priority" ? "priority" : "grouped";
    const agentsExpanded = shared("rowan.agents.collapsed") === false;
    return v_flex().w_full().gap(26)
      .child(this.group(t, "Sidebar", [
        this.row(
          t,
          "Sidebar text size",
          "Sidebar text relative to terminal text.",
          h_flex().gap(8).items_center()
            .child(this.stepper(t, "st-sprig-ratio", `${Math.round(ratio * 100)}%`,
              () => setRatio(ratio * 100 - 5), () => setRatio(ratio * 100 + 5)))
            .child(this.button(t, "st-sprig-ratio-reset", "Reset", () => setRatio(80))),
        ),
        this.row(t, "Show sidebar footer", "Show the Keys button at the bottom of the sidebar.", this.toggle(t, "st-sprig-footer", footer, () => {
          setShared("rowan.sidebar.footer", !footer);
          cx.notify();
        })),
        this.row(t, "Dim offline machines", "Draw offline machine headings with a dark tone instead of red.", this.toggle(t, "st-sprig-offline", dimOffline, () => {
          setShared("rowan.sidebar.offlineDim", !dimOffline);
          cx.notify();
        })),
      ], "Sprig sidebar display options."))
      .child(this.group(t, "Agents", [
        this.row(t, "Agent view", "Group agents by workspace, or list the most urgent and recently active first.", this.segmented(t, "st-sprig-agent-sort", [["grouped", "Grouped by space"], ["priority", "Priority"]], agentSort, (value, cx) => {
          setShared("agents.sort", value);
          cx.notify();
        })),
        this.row(t, "Open Agents panel expanded", "Expand the Agents list by default instead of starting with its header only.", this.toggle(t, "st-sprig-agents-expanded", agentsExpanded, () => {
          setShared("rowan.agents.collapsed", agentsExpanded);
          cx.notify();
        })),
        this.row(t, "Show agent details", "Show model, context and cache details beneath rows for spaces with more than one agent.", this.toggle(t, "st-sprig-agent-details", agentDetails, () => {
          setShared("rowan.agents.details", !agentDetails);
          cx.notify();
        })),
      ], "The grouped and priority agent lists."));
  },
};
