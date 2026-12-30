import { v_flex } from "gpui-base";
import { run } from "herdr";

export const keybindsPage = {
  keybinds(t) {
    return v_flex().w_full().child(this.group(t, "Keybinds", [
      this.row(
        t,
        "Searchable key guide",
        "Every effective shortcut for the current layout and machine profile.",
        this.primaryButton(t, "st-keybinds-open", "Open key guide", () => run("app.help")),
      ),
    ], "Opens the new keybind guide overlay. Press Esc to close it."));
  },
};
