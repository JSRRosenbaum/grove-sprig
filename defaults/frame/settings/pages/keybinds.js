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
      this.row(
        t,
        "Reset defaults",
        "Restore the shipped default keybindings. Your current keys.json and legacy profile are kept as backups.",
        this.button(t, "st-keybinds-reset", "Reset defaults", () => run("app.reset_keys")),
      ),
    ], "Opens the keybind guide. Reset defaults restores the shipped shortcuts; backups stay beside the files."));
  },
};
