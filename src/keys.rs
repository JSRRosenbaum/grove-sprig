//! ~/.config/herdr-app/keys.json: string or object actions, reloaded live.
//!
//! ```json
//! {
//!   "global":   { "ctrl-shift-t": "tab.new", "ctrl-1": "space.select:1" },
//!   "terminal": { "ctrl-left": "send:\u001bb", "ctrl-shift-t": "terminal" },
//!   "layout:terminals": { "ctrl-]": "space.next" },
//!   "mod:editor": { "ctrl-s": "editor.save" }
//! }
//! ```
//!
//! An action is a command (`pane.split:right`: the value fills its first
//! argument), an object (`{"command":"layout.resize","args":{"id":"sidebar","px":240}}`),
//! `send:<text>` (types into the focused terminal),
//! `<mod>.<command>` (delivered to that mod's `nextCommand()`), or `terminal`
//! (the program gets the key: the binding is switched off where this section
//! applies).

use gpui::{App, KeyBinding, KeyBindingContextPredicate, NoAction};
use std::rc::Rc;
use herdr_shell::action::ShellAction;
use std::collections::BTreeMap;
use std::cell::RefCell;
use serde::Deserialize;

/// Legacy profile bindings are plain `key -> action` strings; the active
/// keys.json uses typed bindings, so the two shapes stay separate.
type LegacySections = BTreeMap<String, BTreeMap<String, String>>;

#[derive(Clone, Default, Deserialize)]
struct LegacyProfile {
    #[serde(default)]
    bindings: LegacySections,
    #[serde(default)]
    ui: BTreeMap<String, bool>,
}

#[derive(Default, Deserialize)]
struct LegacyProfiles {
    #[serde(flatten)]
    local: LegacyProfile,
    #[serde(default)]
    remote_default: LegacyProfile,
    #[serde(default)]
    machines: BTreeMap<String, LegacyProfile>,
}

thread_local! {
    static LEGACY: RefCell<Option<LegacyProfiles>> = const { RefCell::new(None) };
}

fn profile<'a>(profiles: &'a LegacyProfiles, machine: Option<&str>) -> Option<&'a LegacyProfile> {
    match machine.filter(|m| !m.is_empty()) {
        None => Some(&profiles.local),
        Some(machine) => Some(profiles.machines.get(machine).unwrap_or(&profiles.remote_default)),
    }
}

/// Stable predicate identifiers contain no user-controlled context syntax.
pub(crate) fn legacy_profile(machine: Option<&str>) -> String {
    LEGACY.with_borrow(|profiles| {
        let Some(machine) = machine.filter(|m| !m.is_empty()) else { return "local".into(); };
        profiles.as_ref().and_then(|profiles| profiles.machines.keys().position(|name| name == machine))
            .map(|index| format!("machine{index}")).unwrap_or_else(|| "remote".into())
    })
}

/// Effective key list for the help and key guide. Legacy profiles are stored
/// separately from keys.json so the normal bindings stay typed and editable.
pub fn listing_for(machine: Option<&str>, legacy: bool) -> Vec<(String, String, String)> {
    if !legacy { return listing(); }
    LEGACY.with_borrow(|profiles| {
        let Some(profiles) = profiles else {
            return listing().into_iter().filter(|(s, _, _)| matches!(s.as_str(), "layout:rowan-terminal" | "mod:rowan-navigate")).collect();
        };
        profile(profiles, machine).map(|profile| profile.bindings.iter()
            .flat_map(|(section, bindings)| bindings.iter().map(move |(key, action)| (section.clone(), key.clone(), current(action))))
            .collect()).unwrap_or_default()
    })
}

/// The reserved shortcut that restores the default layout and keys.
pub const ESCAPE_HATCH: &str = "ctrl-alt-shift-escape";

/// The shipped keys: Rowan's current default key profile
/// (defaults/keys.json), with a prefix-free macOS profile.
#[cfg(not(target_os = "macos"))]
pub const DEFAULTS: &str = include_str!("../defaults/keys.json");
#[cfg(target_os = "macos")]
pub const DEFAULTS: &str = include_str!("../defaults/keys.macos.json");

// Exact originals from release tags, deduplicated across v0.1.4–v0.1.15.
// Keep these when defaults change: only untouched shipped files may migrate.
#[cfg(any(not(target_os = "macos"), test))]
const SHIPPED_KEYS: &[&str] = &[
    include_str!("keys/shipped/v0.1.4-keys.json"),
    include_str!("keys/shipped/v0.1.5-keys.json"),
    include_str!("keys/shipped/v0.1.12-keys.json"),
    include_str!("keys/shipped/v0.1.21-keys.json"),
    include_str!("keys/shipped/sprig-4f0febe-keys.json"),
    include_str!("keys/shipped/sprig-d84fdaf-keys.json"),
];
#[cfg(any(target_os = "macos", test))]
const SHIPPED_MACOS_KEYS: &[&str] = &[
    include_str!("keys/shipped/v0.1.4-keys.macos.json"),
    include_str!("keys/shipped/v0.1.5-keys.macos.json"),
    include_str!("keys/shipped/v0.1.15-keys.macos.json"),
];

#[derive(serde::Deserialize, serde::Serialize)]
#[serde(untagged)]
enum Binding {
    String(String),
    Object(serde_json::Map<String, serde_json::Value>),
}

type Sections = BTreeMap<String, BTreeMap<String, Binding>>;

/// Kept separate from string actions so colon payloads always stay literal.
#[derive(Clone, PartialEq, gpui::Action, serde::Deserialize)]
#[action(no_json)]
pub struct CommandBinding {
    pub value: serde_json::Map<String, serde_json::Value>,
}

impl CommandBinding {
    pub fn command(&self) -> Result<(String, serde_json::Value), String> {
        use serde_json::{Value, json};
        if let Some(key) = self.value.keys().find(|k| !matches!(k.as_str(), "command" | "args")) {
            return Err(format!("unknown key binding field {key:?}; use command and args"));
        }
        let name = self.value.get("command").and_then(Value::as_str)
            .ok_or("key binding command must be a string")?;
        let name = current(name);
        let command = crate::commands::find(&name).ok_or_else(|| format!("unknown key binding command {name:?}"))?;
        let args = self.value.get("args").cloned().unwrap_or_else(|| json!({}));
        if !args.is_object() {
            return Err(format!("{name}: key binding args must be an object"));
        }
        crate::commands::validate_args(command, &args)?;
        Ok((name, args))
    }
}

fn defaults() -> Sections {
    serde_json::from_str(DEFAULTS).expect("defaults/keys.json is valid")
}

/// Every binding as `(section, keys, action)`, for the keybind help.
pub fn listing() -> Vec<(String, String, String)> {
    let text = std::fs::read_to_string(path()).unwrap_or_default();
    let sections: Sections = serde_json::from_str(&text).unwrap_or_else(|_| defaults());
    let mut out = Vec::new();
    for (s, keys) in sections {
        for (k, a) in keys {
            match a {
                Binding::String(a) => {
                    let a = current(&a);
                    if !gone_mod(&a) {
                        out.push((s.clone(), k, a));
                    }
                }
                Binding::Object(a) => out.push((s.clone(), k, serde_json::Value::Object(a).to_string())),
            }
        }
    }
    out.push(("global".into(), ESCAPE_HATCH.into(), "app.reset".into()));
    out
}

/// Display a binding using the native platform's modifier labels.
pub fn shortcut_label(binding: &str) -> String {
    let mac = cfg!(target_os = "macos");
    let os = if mac {
        gpui::OperatingSystem::Mac
    } else if cfg!(target_os = "windows") {
        gpui::OperatingSystem::Windows
    } else {
        gpui::OperatingSystem::Linux
    };
    let separator = if mac { "" } else { " " };
    let [ctrl, alt, shift, platform, function] = if mac {
        ["⌃", "⌥", "⇧", "⌘", "Fn"]
    } else {
        ["Ctrl", "Alt", "⇧", "Super", "Fn"]
    };
    binding.split_whitespace().map(|stroke| {
        let Ok(gpui::Keystroke { modifiers, key, .. }) = gpui::Keystroke::parse_with_os(stroke, os) else {
            return stroke.to_owned();
        };
        let label: String = match key.as_str() {
            "control" => ctrl.into(),
            "alt" => alt.into(),
            "shift" => shift.into(),
            "platform" => platform.into(),
            "function" => function.into(),
            "escape" => "Esc".into(),
            "pageup" => "Page Up".into(),
            "pagedown" => "Page Down".into(),
            _ => {
                let mut chars = key.chars();
                chars.next().into_iter().flat_map(char::to_uppercase).chain(chars).collect()
            }
        };
        [
            modifiers.control.then_some(ctrl),
            modifiers.alt.then_some(alt),
            modifiers.shift.then_some(shift),
            modifiers.platform.then_some(platform),
            modifiers.function.then_some(function),
            Some(label.as_str()),
        ].into_iter().flatten().collect::<Vec<_>>().join(separator)
    }).collect::<Vec<_>>().join(", ")
}

pub fn path() -> std::path::PathBuf {
    crate::mods::app_dir().join("keys.json")
}

/// Effective legacy UI option, with the original default if metadata is absent.
pub(crate) fn legacy_ui(machine: Option<&str>, name: &str, default: bool) -> bool {
    LEGACY.with_borrow(|profiles| profiles.as_ref().and_then(|p| profile(p, machine))
        .and_then(|p| p.ui.get(name)).copied().unwrap_or(default))
}

/// The GPUI key context a section applies in. `global` is the window itself,
/// not "no tab": GPUI ranks a binding without one above every other, so
/// it would beat `layout:` (same depth, added earlier) and only lose to
/// `terminal` and `mod:` by order.
fn tab(section: &str) -> Result<KeyBindingContextPredicate, String> {
    use KeyBindingContextPredicate::{Equal, Identifier};
    match section {
        "global" => Ok(Identifier("Herdr".into())),
        "terminal" => Ok(Identifier("Terminal".into())),
        s => match (s.strip_prefix("mod:"), s.strip_prefix("layout:")) {
            (Some(p), _) if !p.is_empty() => Ok(Equal("mod".into(), p.to_owned().into())),
            // While layouts/<name>.json is shown (the window's tab says which).
            (_, Some(l)) if !l.is_empty() => Ok(Equal("layout".into(), l.to_owned().into())),
            _ => Err(format!("unknown section {s:?}: use \"global\", \"terminal\", \"layout:<name>\" or \"mod:<name>\"")),
        },
    }
}

fn scoped_predicate(scope: Option<&KeyBindingContextPredicate>, section: &str, base: KeyBindingContextPredicate) -> KeyBindingContextPredicate {
    let Some(scope) = scope else { return base };
    let scope = Box::new(scope.clone());
    if section == "terminal" || section.starts_with("mod:") {
        KeyBindingContextPredicate::Descendant(scope, Box::new(base))
    } else {
        KeyBindingContextPredicate::And(scope, Box::new(base))
    }
}

/// 0.1.0's words in a keys.json from then (installed once, so still theirs):
/// projects became spaces, contexts tabs, the start popup the new tab.
pub(crate) fn current(action: &str) -> String {
    if action == "mod.open:start" {
        return "tab.new".into();
    }
    let command = |a: &str| crate::commands::find(a.split_once(':').map_or(a, |(n, _)| n)).is_some();
    for (old, new) in [("project.", "space."), ("context.", "tab.")] {
        if let Some(rest) = action.strip_prefix(old) {
            let renamed = format!("{new}{rest}");
            // Only a command that was renamed: a mod named `project` keeps its own.
            if command(&renamed) && !command(action) {
                return renamed;
            }
        }
    }
    action.to_owned()
}

/// A mod's command whose mod is gone (0.1.x's `ribbon.next`): bound to nothing.
fn gone_mod(action: &str) -> bool {
    let name = action.split_once(':').map_or(action, |(n, _)| n);
    crate::commands::find(name).is_none()
        && name.split_once('.').is_some_and(|(m, _)| !m.starts_with("frame-") && !crate::mods::mods_dir().join(m).is_dir())
}

fn valid_action(action: &str) -> bool {
    let name = action.split_once(':').map_or(action, |(n, _)| n);
    crate::commands::find(name).is_some()
        || action == "terminal"
        || action.starts_with("send:")
        || name.split_once('.').is_some_and(|(m, c)| !m.is_empty() && !c.is_empty())
}

/// Reads keys.json, installing or updating untouched defaults, or says what's wrong.
pub fn load(cx: &App) -> Result<Vec<KeyBinding>, String> {
    #[cfg(not(target_os = "macos"))]
    let originals = SHIPPED_KEYS;
    #[cfg(target_os = "macos")]
    let originals = SHIPPED_MACOS_KEYS;
    let keys_path = path();
    let mut text = load_text(&keys_path, DEFAULTS, originals)?;
    let tui_marker = keys_path.parent().unwrap_or_else(|| std::path::Path::new(".")).join(TUI_KEYS_MARKER);
    if !tui_marker.exists() {
        if let Some(merged) = merge_missing_section(&text, DEFAULTS, "layout:tui")? {
            std::fs::write(&keys_path, &merged).map_err(|e| e.to_string())?;
            text = merged;
        }
        let _ = std::fs::write(&tui_marker, "tui-layout-keys\n");
    }
    let terminal_marker = keys_path.parent().unwrap_or_else(|| std::path::Path::new(".")).join(TERMINAL_KEYS_MARKER);
    if !terminal_marker.exists() {
        if let Some(merged) = merge_missing_section(&text, DEFAULTS, "terminal")? {
            std::fs::write(&keys_path, &merged).map_err(|e| e.to_string())?;
            text = merged;
        }
        let _ = std::fs::write(&terminal_marker, "terminal-clipboard-keys\n");
    }
    let metadata = crate::mods::app_dir().join("legacy-keys.json");
    if !metadata.exists() {
        let bindings = parse_scoped(&text, None, cx)?;
        LEGACY.with_borrow_mut(|profiles| *profiles = None);
        return Ok(bindings);
    }
    let profiles: LegacyProfiles = serde_json::from_str(&std::fs::read_to_string(metadata).map_err(|e| e.to_string())?)
        .map_err(|e| format!("legacy-keys.json: {e}"))?;
    let mut ordinary: Sections = serde_json::from_str(&text).map_err(|e| e.to_string())?;
    ordinary.remove("layout:rowan-terminal");
    ordinary.remove("mod:rowan-navigate");
    let mut bindings = parse_scoped(&serde_json::to_string(&ordinary).map_err(|e| e.to_string())?, Some("Herdr && !HerdrLegacy"), cx)?;
    for (id, profile) in std::iter::once(("local".to_owned(), &profiles.local))
        .chain(std::iter::once(("remote".to_owned(), &profiles.remote_default)))
        .chain(profiles.machines.values().enumerate().map(|(index, profile)| (format!("machine{index}"), profile))) {
        bindings.extend(parse_legacy_scoped(&profile.bindings, &format!("HerdrLegacy && legacy_profile == {id}"), cx)?);
    }
    LEGACY.with_borrow_mut(|stored| *stored = Some(profiles));
    Ok(bindings)
}

const TUI_KEYS_MARKER: &str = ".tui-layout-keys-20261230";
const TERMINAL_KEYS_MARKER: &str = ".terminal-clipboard-keys-20261231";

/// Merge bindings from one shipped section into a personal key file without
/// replacing any binding the person already has.
fn merge_missing_section(text: &str, defaults: &str, section: &str) -> Result<Option<String>, String> {
    let mut current: serde_json::Value = serde_json::from_str(text).map_err(|e| e.to_string())?;
    let source: serde_json::Value = serde_json::from_str(defaults).map_err(|e| e.to_string())?;
    let Some(source) = source.get(section).and_then(serde_json::Value::as_object) else {
        return Ok(None);
    };
    let root = current.as_object_mut().ok_or_else(|| "keys.json must contain a JSON object".to_owned())?;
    let target = root.entry(section).or_insert_with(|| serde_json::Value::Object(serde_json::Map::new()));
    let target = target.as_object_mut().ok_or_else(|| format!("keys.json section {section:?} must be an object"))?;
    let mut changed = false;
    for (key, value) in source {
        if !target.contains_key(key) {
            target.insert(key.clone(), value.clone());
            changed = true;
        }
    }
    if !changed {
        return Ok(None);
    }
    let mut merged = serde_json::to_string_pretty(&current).map_err(|e| e.to_string())?;
    merged.push('\n');
    Ok(Some(merged))
}

fn load_text(path: &std::path::Path, defaults: &str, originals: &[&str]) -> Result<String, String> {
    let text = match std::fs::read_to_string(path) {
        Ok(text) => text,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => {
            std::fs::write(path, defaults).map_err(|e| e.to_string())?;
            return Ok(defaults.to_owned());
        }
        Err(e) => return Err(e.to_string()),
    };
    if text != defaults && originals.contains(&text.as_str()) {
        std::fs::write(path, defaults).map_err(|e| e.to_string())?;
        return Ok(defaults.to_owned());
    }
    Ok(text)
}

/// Restores the shipped keybindings, setting aside personal keys and any
/// legacy profile that would otherwise shadow them.
pub fn reset_defaults() -> Result<(), String> {
    let keys_path = path();
    let dir = keys_path.parent().ok_or_else(|| "keys.json has no parent folder".to_owned())?;
    reset_defaults_in(dir)
}

fn reset_defaults_in(dir: &std::path::Path) -> Result<(), String> {
    std::fs::create_dir_all(dir).map_err(|e| format!("cannot create {}: {e}", dir.display()))?;
    for name in ["keys.json", "legacy-keys.json"] {
        let existing = dir.join(name);
        if existing.exists() {
            let backup = crate::window::aside(&existing, "before-reset");
            std::fs::rename(&existing, &backup)
                .map_err(|e| format!("cannot set aside {}: {e}", existing.display()))?;
        }
    }
    let keys_path = dir.join("keys.json");
    crate::persist::write_atomic(&keys_path, DEFAULTS)
        .map_err(|e| format!("cannot write {}: {e}", keys_path.display()))
}

pub fn parse(text: &str, cx: &App) -> Result<Vec<KeyBinding>, String> {
    parse_scoped(text, None, cx)
}

fn parse_scoped(text: &str, scope: Option<&str>, cx: &App) -> Result<Vec<KeyBinding>, String> {
    let sections: Sections = serde_json::from_str(text).map_err(|e| e.to_string())?;
    let scope = match scope {
        None => None,
        Some(scope) => match KeyBindingContextPredicate::parse(scope) {
            Ok(scope) => Some(scope),
            Err(e) => return Err(e.to_string()),
        },
    };
    let fields = Some(Rc::new(KeyBindingContextPredicate::parse("Herdr && !Terminal").unwrap()));
    let mut aliases = Vec::new();
    let mut out = Vec::new();
    let mut problems = Vec::new();
    for (section, keys) in &sections {
        let base = match tab(section) {
            Ok(c) => c,
            Err(e) => {
                problems.push(e);
                continue;
            }
        };
        let predicate = Some(Rc::new(scoped_predicate(scope.as_ref(), section, base)));
        for (keys, action) in keys {
            let mut string = match action {
                Binding::String(action) => Some(current(action)),
                Binding::Object(_) => None,
            };
            if let Some(action) = &string {
                if gone_mod(action) {
                    continue;
                }
                if !valid_action(action) {
                    problems.push(format!("{section}.{keys}: unknown action {action:?}"));
                    continue;
                }
            }
            if keys == ESCAPE_HATCH {
                problems.push(format!("{ESCAPE_HATCH} is reserved for resetting Herdr"));
                continue;
            }
            let action: Box<dyn gpui::Action> = if let Binding::Object(value) = action {
                let command = CommandBinding { value: value.clone() };
                string = command.command().ok().map(|(name, _)| name);
                Box::new(command)
            } else if string.as_deref() == Some("terminal") {
                if section == "global" {
                    continue;
                }
                Box::new(NoAction)
            } else {
                let action = string.as_ref().expect("string binding");
                #[cfg(target_os = "macos")]
                let native = crate::macos::action(action);
                #[cfg(not(target_os = "macos"))]
                let native: Option<Box<dyn gpui::Action>> = None;
                native.unwrap_or_else(|| Box::new(ShellAction::new(action.clone())))
            };
            let load = |action, context| KeyBinding::load_with_dummy_mapper(keys, action, context, false, None, cx.platform_info().os);
            match load(action, predicate.clone()) {
                Ok(b) => out.push(b),
                Err(e) => {
                    problems.push(format!("{section}.{keys}: {e}"));
                    continue;
                }
            }

            // Terminal aliases yield to explicit bindings. Elsewhere, try editing
            // the focused field or selection before falling back to the terminal.
            let (target, context) = match section.as_str() {
                "terminal" => (&mut aliases, &fields),
                _ => (&mut out, &predicate),
            };
            let mut bind = |action| target.push(load(action, context.clone()).expect("same validated keystrokes"));
            match string.as_deref() {
                Some("terminal.copy") => {
                    bind(Box::new(herdr_shell::root::Copy));
                    bind(Box::new(gpui_base::input::Copy));
                }
                Some("terminal.paste") => bind(Box::new(gpui_base::input::Paste)),
                _ => {}
            }
        }
    }
    aliases.extend(out);
    if problems.is_empty() { Ok(aliases) } else { Err(problems.join("; ")) }
}

/// The legacy profile's plain string bindings, scoped to its compiled predicate.
fn parse_legacy_scoped(sections: &LegacySections, scope: &str, cx: &App) -> Result<Vec<KeyBinding>, String> {
    let scope = KeyBindingContextPredicate::parse(scope).map_err(|e| e.to_string())?;
    let mut out = Vec::new();
    let mut problems = Vec::new();
    for (section, keys) in sections {
        let base = match tab(section) {
            Ok(c) => c,
            Err(e) => {
                problems.push(e);
                continue;
            }
        };
        let predicate = Some(Rc::new(scoped_predicate(Some(&scope), section, base)));
        for (keys, action) in keys {
            if gone_mod(action) {
                continue;
            }
            if !valid_action(action) {
                problems.push(format!("{section}.{keys}: unknown action {action:?}"));
                continue;
            }
            #[cfg(target_os = "macos")]
            let native = crate::macos::action(action);
            #[cfg(not(target_os = "macos"))]
            let native: Option<Box<dyn gpui::Action>> = None;
            let action: Box<dyn gpui::Action> = if action == "terminal" {
                if section == "global" {
                    continue;
                }
                Box::new(NoAction)
            } else {
                native.unwrap_or_else(|| Box::new(ShellAction::new(action.clone())))
            };
            match KeyBinding::load_with_dummy_mapper(keys, action, predicate.clone(), false, None, cx.platform_info().os) {
                Ok(b) => out.push(b),
                Err(e) => problems.push(format!("{section}.{keys}: {e}")),
            }
        }
    }
    if problems.is_empty() { Ok(out) } else { Err(problems.join("; ")) }
}

/// The UI kit's own keys (text editing in inputs, lists): bound at its init,
/// kept across every reload of keys.json.
struct KitKeys(Vec<KeyBinding>);
impl gpui::Global for KitKeys {}

/// Restores kit bindings, installs user bindings, then adds reserved bindings.
pub fn install(bindings: Vec<KeyBinding>, cx: &mut App) {
    if !cx.has_global::<KitKeys>() {
        let kit = cx.key_bindings().borrow().bindings().cloned().collect();
        cx.set_global(KitKeys(kit));
    }
    let kit = cx.global::<KitKeys>().0.clone();
    cx.clear_key_bindings();
    cx.bind_keys(kit);
    cx.bind_keys(bindings);
    cx.bind_keys([
        KeyBinding::new(ESCAPE_HATCH, ShellAction::new("app.reset"), Some("Herdr && !HerdrLegacy")),
        KeyBinding::new("escape", ShellAction::new("overlay.close"), Some("Overlay")),
    ]);
    // The menu bar shows the keys it finds when it's built.
    #[cfg(target_os = "macos")]
    crate::macos::refresh_menus(cx);
}

fn platform_os() -> gpui::OperatingSystem {
    if cfg!(target_os = "macos") { gpui::OperatingSystem::Mac }
    else if cfg!(windows) { gpui::OperatingSystem::Windows }
    else { gpui::OperatingSystem::Linux }
}

/// Keep a configured, currently dispatchable app chord alive only when Escape
/// actually completes it. GPUI remains the source of truth for both the
/// pending sequence and the effective bindings in the focused context.
pub(crate) fn hold_cancelable_prefix<T: 'static>(window: &mut gpui::Window, owner: &gpui::Entity<T>, cx: &mut App) {
    let hold = window.pending_input_keystrokes().is_some_and(|pending| {
        window.possible_bindings_for_input(pending).iter().any(|binding| {
            let strokes = binding.keystrokes();
            strokes.len() == pending.len() + 1
                && strokes.last().is_some_and(|key| key.unparse(platform_os()) == "escape")
                && herdr_shell::action::script_id(binding.action().as_any()).is_some()
        })
    });
    window.set_pending_input_timeout_paused(owner, hold, cx);
}

/// Consume an unknown legacy continuation before GPUI can replay the prefix.
pub(crate) fn consume_unknown_legacy(window: &mut gpui::Window, key: &gpui::Keystroke, cx: &mut App) -> bool {
    let Some(pending) = window.pending_input_keystrokes() else { return false };
    let possible = window.possible_bindings_for_input(pending);
    let legacy = possible.iter().any(|binding|
        herdr_shell::action::script_id(binding.action().as_any()) == Some("legacy.prefix_cancel"));
    let mut candidate = pending.to_vec();
    candidate.push(key.clone());
    if legacy && !possible.iter().any(|binding| binding.match_keystrokes(&candidate).is_some()) {
        window.clear_pending_keystrokes(cx);
        return true;
    }
    false
}

pub(crate) fn pending_keys(window: &gpui::Window) -> Vec<String> {
    window.pending_input_keystrokes().unwrap_or_default().iter().map(|key| key.unparse(platform_os())).collect()
}

/// Only advertise continuations that the native focused-context keymap can run.
pub(crate) fn prefix_hints(window: &gpui::Window) -> Vec<(String, &'static str)> {
    let Some(pending) = window.pending_input_keystrokes() else { return Vec::new() };
    let mut cancel = Vec::new();
    let mut help = Vec::new();
    for binding in window.possible_bindings_for_input(pending) {
        let Some(action) = herdr_shell::action::script_id(binding.action().as_any()) else { continue };
        let keys = &binding.keystrokes()[pending.len()..];
        if action == "app.help" {
            help.push(keys.iter().map(|key| key.unparse(platform_os())).collect::<Vec<_>>().join(" "));
        } else if action.ends_with(".prefix-cancel") && keys.len() == 1 && keys[0].unparse(platform_os()) == "escape" {
            cancel.push("esc".to_owned());
        }
    }
    let mut hints = Vec::new();
    for (mut keys, label) in [(cancel, "cancel"), (help, "keybinds")] {
        keys.sort();
        keys.dedup();
        if !keys.is_empty() { hints.push((keys.join(" / "), label)); }
    }
    hints
}

#[cfg(test)]
mod tests {
    #[test]
    fn shortcut_labels_follow_the_key_grammar() {
        use super::shortcut_label;
        for (keys, linux, mac) in [
            ("ctrl-shift-t", "Ctrl ⇧ T", "⌃⇧T"),
            ("sHiFt-cTrL->", "Ctrl ⇧ >", "⌃⇧>"),
            ("ctrl->", "Ctrl >", "⌃>"),
            ("ctrl-a->ä", "Ctrl A", "⌃A"),
            ("ctrl--", "Ctrl -", "⌃-"),
            ("-", "-", "-"),
            ("f2", "F2", "F2"),
            ("ctrl-shift", "Ctrl ⇧", "⌃⇧"),
            ("shift-ctrl", "Ctrl ⇧", "⌃⇧"),
            ("cmd-alt-shift-ctrl-fn", "Ctrl Alt Super Fn ⇧", "⌃⌥⌘Fn⇧"),
            ("secondary-T f2 ctrl--", "Ctrl ⇧ T, F2, Ctrl -", "⇧⌘T, F2, ⌃-"),
            ("ctrl-a", "Ctrl A", "⌃A"),
            ("ctrl a", "Ctrl, A", "⌃, A"),
            ("shift-a", "⇧ A", "⇧A"),
            ("shift a", "⇧, A", "⇧, A"),
            ("shift-pageup win-]", "⇧ Page Up, Super ]", "⇧Page Up, ⌘]"),
            ("   ", "", ""),
        ] {
            assert_eq!(shortcut_label(keys), if cfg!(target_os = "macos") { mac } else { linux }, "{keys}");
        }
    }

    #[test]
    fn only_byte_identical_shipped_keys_are_upgraded() {
        let dir = std::env::temp_dir().join(format!("herdr-keys-migration-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let path = dir.join("keys.json");
        for (defaults, originals) in [
            (include_str!("../defaults/keys.json"), super::SHIPPED_KEYS),
            (include_str!("../defaults/keys.macos.json"), super::SHIPPED_MACOS_KEYS),
        ] {
            for original in originals {
                std::fs::write(&path, original).unwrap();
                assert_eq!(super::load_text(&path, defaults, originals).unwrap(), defaults);
                assert_eq!(std::fs::read_to_string(&path).unwrap(), defaults);

                // Even a whitespace-only edit is personal, not an untouched original.
                for edited in [format!("{original}\n"), original.replace("tab.new", "pane.zoom")] {
                    std::fs::write(&path, &edited).unwrap();
                    assert_eq!(super::load_text(&path, defaults, originals).unwrap(), edited);
                    assert_eq!(std::fs::read_to_string(&path).unwrap(), edited);
                }
            }
            std::fs::write(&path, defaults).unwrap();
            assert_eq!(super::load_text(&path, defaults, originals).unwrap(), defaults);
            std::fs::remove_file(&path).unwrap();
            assert_eq!(super::load_text(&path, defaults, originals).unwrap(), defaults);
            assert_eq!(std::fs::read_to_string(&path).unwrap(), defaults);
        }
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn reset_defaults_sets_personal_keys_aside() {
        let dir = std::env::temp_dir().join(format!(
            "herdr-keys-reset-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        std::fs::create_dir_all(&dir).unwrap();
        let keys = dir.join("keys.json");
        let legacy = dir.join("legacy-keys.json");
        std::fs::write(&keys, r#"{"global":{"f6":"app.help"}}"#).unwrap();
        std::fs::write(&legacy, r#"{"bindings":{}}"#).unwrap();

        super::reset_defaults_in(&dir).unwrap();

        assert_eq!(std::fs::read_to_string(&keys).unwrap(), super::DEFAULTS);
        assert!(!legacy.exists(), "legacy profile would shadow the restored defaults");
        let mut names: Vec<String> = std::fs::read_dir(&dir).unwrap()
            .filter_map(|entry| entry.ok())
            .map(|entry| entry.file_name().to_string_lossy().into_owned())
            .collect();
        names.sort();
        assert!(names.iter().any(|name| name.starts_with("keys.json.before-reset-")), "{names:?}");
        assert!(names.iter().any(|name| name.starts_with("legacy-keys.json.before-reset-")), "{names:?}");
        let key_backup = names.iter().find(|name| name.starts_with("keys.json.before-reset-")).unwrap();
        assert_eq!(std::fs::read_to_string(dir.join(key_backup)).unwrap(), r#"{"global":{"f6":"app.help"}}"#);
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn tui_layout_keys_merge_without_overwriting_personal_bindings() {
        let defaults = r#"{"layout:tui":{"ctrl-b":"mod.open:tui","f6":"app.settings"},"global":{"f6":"app.help"}}"#;
        assert_eq!(super::merge_missing_section(r#"{"global":{"ctrl-x":"app.help"}}"#, defaults, "layout:tui").unwrap().unwrap(), "{\n  \"global\": {\n    \"ctrl-x\": \"app.help\"\n  },\n  \"layout:tui\": {\n    \"ctrl-b\": \"mod.open:tui\",\n    \"f6\": \"app.settings\"\n  }\n}\n");
        let personal = r#"{"layout:tui":{"ctrl-b":"app.help"},"global":{"f6":"app.settings"}}"#;
        let merged = super::merge_missing_section(personal, defaults, "layout:tui").unwrap().unwrap();
        let value: serde_json::Value = serde_json::from_str(&merged).unwrap();
        assert_eq!(value["layout:tui"]["ctrl-b"], "app.help");
        assert_eq!(value["layout:tui"]["f6"], "app.settings");
        assert_eq!(value["global"]["f6"], "app.settings");
        assert_eq!(super::merge_missing_section(defaults, defaults, "layout:tui").unwrap(), None);
        let terminal_defaults = r#"{"terminal":{"ctrl-shift-c":"terminal.copy","ctrl-shift-v":"terminal.paste"}}"#;
        let terminal = super::merge_missing_section(r#"{"terminal":{"ctrl-shift-c":"app.help"}}"#, terminal_defaults, "terminal").unwrap().unwrap();
        let value: serde_json::Value = serde_json::from_str(&terminal).unwrap();
        assert_eq!(value["terminal"]["ctrl-shift-c"], "app.help");
        assert_eq!(value["terminal"]["ctrl-shift-v"], "terminal.paste");
    }

    #[test]
    fn keys_from_0_1_0_mean_the_same_now() {
        assert_eq!(super::current("project.select:2"), "space.select:2");
        assert_eq!(super::current("context.new"), "tab.new");
        assert_eq!(super::current("mod.open:start"), "tab.new");
        assert_eq!(super::current("pane.zoom"), "pane.zoom");
    }

    #[cfg(target_os = "macos")]
    #[gpui::test]
    fn mac_shifted_punctuation_matches_existing_keys_files(cx: &mut gpui::TestAppContext) {
        use gpui::{KeybindingKeystroke, Keystroke, OperatingSystem};
        let bindings = cx.read(|cx| super::parse(include_str!("../defaults/keys.macos.json"), cx)).unwrap();
        for (base, shifted) in [("]", "}"), ("[", "{")] {
            let event = Keystroke {
                unshifted_key: Some(base.into()),
                ..Keystroke::parse_with_os(&format!("cmd-{shifted}"), OperatingSystem::Mac).unwrap()
            };
            assert!(bindings.iter().any(|binding| binding.match_keystrokes(&[event.clone()]) == Some(false)));
        }
        // Layout-derived aliases, not a US punctuation lookup table.
        for (base, shifted) in [("=", "+"), ("-", "_"), ("ö", "Ö"), ("č", "Č"), ("7", "/")] {
            let event = Keystroke {
                unshifted_key: Some(base.into()),
                ..Keystroke::parse_with_os(&format!("cmd-{shifted}"), OperatingSystem::Mac).unwrap()
            };
            for keys in [format!("cmd-shift-{base}"), format!("cmd-{shifted}")] {
                let target = KeybindingKeystroke::from_keystroke(Keystroke::parse_with_os(&keys, OperatingSystem::Mac).unwrap());
                assert!(event.should_match(&target), "{keys}");
            }
        }
        assert!(Keystroke::parse("cmd-shift-]").unwrap().unshifted_key.is_none());
        assert!(Keystroke::default().unshifted_key.is_none());
    }

    #[cfg(target_os = "linux")]
    #[gpui::test]
    fn linux_help_binding_matches_shifted_slash(cx: &mut gpui::TestAppContext) {
        // Linux reports Ctrl+Shift+/ as Ctrl+? without the Shift modifier.
        let event = gpui::Keystroke::parse("ctrl-?").unwrap();
        let bindings = cx.read(|cx| super::parse(
            r#"{"global":{"ctrl-?":"app.help","ctrl-shift-/":"app.help"}}"#, cx,
        )).unwrap();
        assert!(bindings.iter().any(|binding| binding.match_keystrokes(&[event.clone()]) == Some(false)));
    }

    #[gpui::test]
    fn object_bindings_pass_named_typed_arguments(cx: &mut gpui::TestAppContext) {
        use serde_json::json;
        for (name, args) in [
            ("layout.resize", json!({"id":"sidebar", "px":240})),
            ("tab.new", json!({"mod":"editor", "props":{"enabled":true, "items":[1,null,"a:b"]}})),
            ("app.help", json!({})),
        ] {
            let bindings = cx.read(|cx| super::parse(&json!({"global":{"f6":{"command":name,"args":args}}}).to_string(), cx)).unwrap();
            assert_eq!(bindings.len(), 1);
            let action = bindings[0].action().as_any().downcast_ref::<super::CommandBinding>().unwrap();
            assert_eq!(action.command().unwrap(), (name.into(), args));
        }
        let bindings = cx.read(|cx| super::parse(r#"{"global":{"f6":{"command":"app.help"}}}"#, cx)).unwrap();
        let action = bindings[0].action().as_any().downcast_ref::<super::CommandBinding>().unwrap();
        assert_eq!(action.command().unwrap(), ("app.help".into(), json!({})));
    }

    #[cfg(target_os = "macos")]
    #[gpui::test]
    fn object_bindings_resolve_native_app_actions_after_validation(cx: &mut gpui::TestAppContext) {
        use serde_json::json;
        for name in ["app.quit", "app.hide", "app.hide_others", "app.show_all", "app.settings"] {
            let bindings = cx.read(|cx| super::parse(&json!({"global":{"f6":{"command":name}}}).to_string(), cx)).unwrap();
            let action = bindings[0].action().as_any().downcast_ref::<super::CommandBinding>().unwrap();
            let (command, args) = action.command().unwrap();
            assert_eq!(args, json!({}));
            let native = crate::macos::action(&command).unwrap();
            let expected = crate::macos::action(name).unwrap();
            assert!(native.partial_eq(expected.as_ref()));
            let bad = super::CommandBinding { value: json!({"command":name,"args":{"typo":true}}).as_object().unwrap().clone() };
            assert!(bad.command().is_err());
        }
    }

    #[gpui::test]
    fn bad_object_bindings_stay_bound_for_error_toasts(cx: &mut gpui::TestAppContext) {
        use serde_json::json;
        for value in [
            json!({}), json!({"command":3}), json!({"command":"unknown"}),
            json!({"command":"space.new:{work}"}),
            json!({"command":"app.help","extra":true}),
            json!({"command":"app.help","args":null}),
            json!({"command":"app.help","args":[]}),
            json!({"command":"app.help","args":"{}"}),
            json!({"command":"layout.resize","args":{"typo":240}}),
            json!({"command":"layout.resize","args":{"id":123,"px":240}}),
        ] {
            let bindings = cx.read(|cx| super::parse(&json!({"terminal":{"f6":value}}).to_string(), cx)).unwrap();
            assert_eq!(bindings.len(), 1, "{value}");
            assert_eq!(bindings[0].match_keystrokes(&[gpui::Keystroke::parse("f6").unwrap()]), Some(false));
            let action = bindings[0].action().as_any().downcast_ref::<super::CommandBinding>().unwrap();
            assert!(action.command().is_err(), "{value}");
        }
    }

    #[gpui::test]
    fn colon_payloads_stay_literal_including_valid_and_invalid_json(cx: &mut gpui::TestAppContext) {
        use serde_json::json;
        for value in ["{work}", "{}", "{", "  {bad}", r#"{"name":"work"}"#,
            r#"{"name":"work",}"#, r#"{"name":"work"} trailing"#,
            "hello:world", "", "3", "-1", "true", "null", "[]", "[broken", r#""name""#] {
            let action = format!("space.new:{value}");
            let bindings = cx.read(|cx| super::parse(&json!({"global":{"f6":action}}).to_string(), cx)).unwrap();
            let bound = bindings[0].action().as_any().downcast_ref::<herdr_shell::action::ShellAction>().unwrap();
            assert_eq!(bound.id(), action);
            let (name, payload) = bound.id().split_once(':').unwrap();
            assert_eq!(crate::commands::shorthand(crate::commands::find(name).unwrap(), payload), json!({"name":value}));
        }
        assert_eq!(crate::commands::shorthand(crate::commands::find("tab.select").unwrap(), "3"), json!({"index":3}));
    }

    #[gpui::test]
    fn shipped_keys_load(cx: &mut gpui::TestAppContext) {
        for keys in [include_str!("../defaults/keys.json"), include_str!("../defaults/keys.macos.json")] {
            assert_eq!(cx.read(|cx| super::parse(keys, cx)).err(), None);
        }
        let defaults = include_str!("../defaults/keys.json");
        assert!(defaults.contains("\"alt-1\": \"tab.select:1\""));
        assert!(defaults.contains("\"ctrl-1\": \"space.select:1\""));
        assert!(defaults.contains("\"layout:rowan-terminal\""));
        assert!(defaults.contains("\"ctrl-space /\": \"mod.open:rowan-archive\""));
        assert!(defaults.contains("\"layout:tui\""));
        assert!(defaults.contains("\"ctrl-b\": \"mod.open:tui\""));
        assert!(defaults.contains("\"ctrl-shift-c\": \"terminal.copy\""));
        assert!(defaults.contains("\"ctrl-shift-v\": \"terminal.paste\""));
        assert!(!defaults.contains("\"ctrl-shift-a\""));
        assert!(!defaults.contains("\"ctrl-shift-i\""));
    }

    #[gpui::test]
    fn keys_parse_uses_dummy_mapper_even_when_platform_mapper_rewrites_shifted_keys(
        cx: &mut gpui::TestAppContext,
    ) {
        // Simulates WindowsKeyboardMapper rewriting `ctrl-shift-/` -> `ctrl-?`.
        let bindings = cx.update(|cx| {
            cx.set_key_equivalent_mapper(|mut keystroke, _use_key_equivalents| {
                if keystroke.modifiers.shift && keystroke.key == "/" {
                    keystroke.modifiers.shift = false;
                    keystroke.key = "?".into();
                }
                gpui::KeybindingKeystroke::from_keystroke(keystroke)
            });
            // Sanity check: KeyBinding::load WOULD rewrite ctrl-shift-/ under this mapper.
            let mapped = gpui::KeyBinding::load(
                "ctrl-shift-/",
                Box::new(gpui::NoAction),
                None,
                false,
                None,
                cx,
            )
            .unwrap();
            assert_eq!(mapped.keystrokes()[0].inner().key, "?");
            assert!(!mapped.keystrokes()[0].inner().modifiers.shift);

            // Real caller under test: keys::parse must bypass the rewriting mapper.
            super::parse(r#"{"global":{"ctrl-shift-/":"app.help"}}"#, cx).unwrap()
        });
        assert_eq!(bindings.len(), 1);
        let stroke = bindings[0].keystrokes()[0].inner();
        assert_eq!(stroke.key, "/");
        assert!(stroke.modifiers.control);
        assert!(stroke.modifiers.shift);
    }
}
