//! Counts for `scripts/bench.py`. `HERDR_APP_BENCH=<file>` writes the
//! compatible per-second totals; `HERDR_APP_BENCH_EVENTS=1` also writes
//! bounded, process-monotonic samples. Paint is CPU work, not presentation.
//! A `script_view_label` record supplies the validated mod name (or `<unknown>`)
//! before `script_view_render` samples sharing its numeric window and view IDs.
//! These render durations are wall time, not CPU or GPU time.
//! Terminal input records carry a coarse kind and, once dispatched, a view ID;
//! `terminal_label` metadata maps that ID to its core address. Keys and text
//! are never recorded. Focus-out is observed at frame boundaries and may coalesce.
//!
//! Terminal event `timestamp_us` marks the actual process-monotonic boundary.
//! Trace origin is GPUI interception for linked keys and terminal dispatch for
//! unlinked key/action dispatches and IME commits.
//! `terminal_input_enqueue_attempted` is trace origin to the start of the local
//! writer send attempt, immediately before `mpsc::send` (not confirmed insertion).
//! `terminal_input_writer_queue_wait` ends at writer start; `terminal_input_pipe_write`
//! is the wall time in `write_all`; `terminal_input_pipe_write_complete` or
//! `terminal_input_pipe_write_failed` is trace origin to its return. Pipe
//! acceptance is not a core or remote acknowledgement.
//!
//! `terminal_data_received_after_input` is trace origin to a complete same-channel
//! DATA frame read by hc-reader. Only nonempty frames received no earlier than
//! that input's enqueue-attempt start qualify. They may be unrelated output:
//! this local timestamp does not prove an echo, remote ordering or network arrival.
//! `terminal_reader_to_ui` spans that receipt to UI ingest, including routing,
//! channel and scheduling; `terminal_first_data_ingested_after_input` spans the
//! enqueue attempt to the same UI ingest. Later inputs remain pending.
//! `terminal_vt_apply` is per-frame wall time inside the existing VT write,
//! with a terminal view ID but no implied attribution to an input.
//! `script_view_render` carries the measured engine result and optionally the
//! view's actual GPUI window activation state. Host-function stages are
//! profiling-only, per-render aggregates; their counts are calls, not latency
//! samples, and reentrant stage times can overlap.
//! Gesture paint ends at the CPU paint callback, only after the changed terminal
//! state was incorporated; it does not imply GPU presentation or a remote echo.
//! `terminal_cpu_paint_after_data` requires current focus and a fresh VT update
//! for typing and paste. Forwarded-scroll paint requires freshness but not
//! focus. A paste that loses focus before enqueue is censored; bytes still send.

use std::cell::Cell;
use std::collections::{HashMap, VecDeque};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering::Relaxed};
use std::sync::{Arc, LazyLock, Mutex, OnceLock, mpsc};
use std::time::{Duration, Instant};

pub static WINDOW: AtomicU64 = AtomicU64::new(0);
pub static TERMINAL: AtomicU64 = AtomicU64::new(0);
pub static GRID: AtomicU64 = AtomicU64::new(0);
/// Terminal rows whose drawing was built again (the rest were kept).
pub static ROWS: AtomicU64 = AtomicU64::new(0);
pub static WINDOW_US: AtomicU64 = AtomicU64::new(0);
pub static FRAME_US: AtomicU64 = AtomicU64::new(0);
static SCRIPT_RENDERS: AtomicU64 = AtomicU64::new(0);
static SCRIPT_US: AtomicU64 = AtomicU64::new(0);
static MATERIALIZE: AtomicU64 = AtomicU64::new(0);
static MATERIALIZE_US: AtomicU64 = AtomicU64::new(0);
static ENABLED: AtomicBool = AtomicBool::new(false);
static EVENTS: AtomicBool = AtomicBool::new(false);
static NEXT_INTERACTION: AtomicU64 = AtomicU64::new(1);
static NEXT_VIEW: AtomicU64 = AtomicU64::new(1);
static NEXT_HOST_FUNCTION: AtomicU64 = AtomicU64::new(1);
static ROW_SAMPLE: AtomicU64 = AtomicU64::new(0);
static DROPPED: AtomicU64 = AtomicU64::new(0);
static EVENT_BUDGET: AtomicU64 = AtomicU64::new(4096);
static ORIGIN: OnceLock<Instant> = OnceLock::new();
static SENDER: OnceLock<mpsc::SyncSender<Event>> = OnceLock::new();
#[derive(Default)]
struct HostFunctionLabels {
    modules: HashMap<String, HashMap<String, u64>>,
    count: usize,
}
static HOST_FUNCTION_LABELS: LazyLock<Mutex<HostFunctionLabels>> =
    LazyLock::new(|| Mutex::new(HostFunctionLabels::default()));
const HOST_FUNCTION_LABEL_LIMIT: usize = 4096;
const PENDING_LIMIT: usize = 64;

#[derive(Clone, Copy)]
pub struct Trace {
    id: u64,
    start: Instant,
    input_kind: Option<&'static str>,
    terminal_view_id: Option<u64>,
}

#[derive(Clone, Copy)]
pub struct InputTrace {
    trace: Trace,
    /// Start of the local writer-queue send attempt, not confirmed insertion.
    enqueued: Instant,
}

#[derive(Clone, Copy)]
pub struct GestureTrace {
    trace: Trace,
    version: u64,
}

#[derive(Clone, Copy)]
struct ActiveCommand {
    trace: Trace,
    synced: bool,
}

pub struct Command {
    previous: Option<ActiveCommand>,
}

thread_local! {
    // Only the synchronous dispatch of the intercepted key may claim it.
    static KEY: Cell<Option<Trace>> = const { Cell::new(None) };
    static COMMAND: Cell<Option<ActiveCommand>> = const { Cell::new(None) };
}

struct Event {
    kind: &'static str,
    stage: &'static str,
    window_id: u32,
    interaction_id: Option<u64>,
    duration_us: u64,
    timestamp_us: u64,
    count: u64,
    view_id: Option<u64>,
    terminal_view_id: Option<u64>,
    input_kind: Option<&'static str>,
    window_active: Option<bool>,
    data: Option<Arc<serde_json::Value>>,
}

fn micros(d: Duration) -> u64 {
    d.as_micros().min(u64::MAX as u128) as u64
}

fn emit(kind: &'static str, stage: &'static str, trace: Option<Trace>, duration_us: u64, count: u64) {
    emit_data(kind, stage, trace, duration_us, count, None);
}

fn emit_data(kind: &'static str, stage: &'static str, trace: Option<Trace>, duration_us: u64, count: u64, data: Option<serde_json::Value>) {
    emit_record(kind, stage, trace, duration_us, count, None, None, data.map(Arc::new));
}

fn emit_record(kind: &'static str, stage: &'static str, trace: Option<Trace>, duration_us: u64, count: u64, view_id: Option<u64>, terminal_view_id: Option<u64>, data: Option<Arc<serde_json::Value>>) -> bool {
    emit_record_at(kind, stage, trace, duration_us, count, view_id, terminal_view_id, data, None, None)
}

fn emit_record_at(kind: &'static str, stage: &'static str, trace: Option<Trace>, duration_us: u64, count: u64, view_id: Option<u64>, terminal_view_id: Option<u64>, data: Option<Arc<serde_json::Value>>, at: Option<Instant>, window_active: Option<bool>) -> bool {
    if !EVENTS.load(Relaxed) { return false; }
    // Limit file growth as well as channel memory; report every rejected sample.
    if EVENT_BUDGET.fetch_update(Relaxed, Relaxed, |n| n.checked_sub(1)).is_err() {
        DROPPED.fetch_add(1, Relaxed);
        return false;
    }
    let event = Event {
        kind,
        stage,
        // One app window per leased process; this is the ID from `windows`/`status`.
        window_id: crate::instances::id(),
        interaction_id: trace.map(|t| t.id),
        duration_us,
        timestamp_us: micros(at.unwrap_or_else(Instant::now).duration_since(*ORIGIN.get().unwrap())),
        count,
        view_id,
        terminal_view_id: terminal_view_id.or_else(|| trace.and_then(|t| t.terminal_view_id)),
        input_kind: trace.and_then(|t| t.input_kind),
        window_active,
        data,
    };
    if SENDER.get().unwrap().try_send(event).is_err() {
        DROPPED.fetch_add(1, Relaxed);
        false
    } else {
        true
    }
}

fn register_script_view(label: &str) -> Option<u64> {
    let id = NEXT_VIEW.fetch_add(1, Relaxed);
    if emit_record("metadata", "script_view_label", None, 0, 0, Some(id), None, Some(Arc::new(serde_json::json!({ "label": label })))) {
        Some(id)
    } else {
        // The current render sample is also lost when its label cannot be queued.
        DROPPED.fetch_add(1, Relaxed);
        None
    }
}

fn record_script_view(id: u64, elapsed_nanos: u64, window_active: Option<bool>, success: bool) {
    emit_record_at("event", "script_view_render", None, elapsed_nanos / 1_000, 1, Some(id), None,
        Some(Arc::new(serde_json::json!({ "success": success }))), None, window_active);
}

fn register_host_function(module: &str, function: &str) -> Option<u64> {
    let mut labels = HOST_FUNCTION_LABELS.lock().unwrap_or_else(|error| error.into_inner());
    if let Some(id) = labels.modules.get(module).and_then(|functions| functions.get(function)) {
        return Some(*id);
    }
    if labels.count >= HOST_FUNCTION_LABEL_LIMIT {
        return None;
    }
    let id = NEXT_HOST_FUNCTION.fetch_add(1, Relaxed);
    let label = format!("{module}.{function}");
    if !emit_record("metadata", "host_function_label", None, 0, 0, None, None,
        Some(Arc::new(serde_json::json!({ "host_function_id": id, "label": label })))) {
        return None;
    }
    labels.modules.entry(module.to_owned()).or_default().insert(function.to_owned(), id);
    labels.count += 1;
    Some(id)
}

fn record_host_function(view_id: u64, id: u64, stage: gpui_shell::metrics::HostFunctionStage, nanos: u64, count: u64) {
    use gpui_shell::metrics::HostFunctionStage;
    let stage = match stage {
        HostFunctionStage::Arguments => "host_function_arguments",
        HostFunctionStage::Native => "host_function_native",
        HostFunctionStage::Result => "host_function_result",
    };
    emit_record("event", stage, None, nanos / 1_000, count, Some(view_id), None,
        Some(Arc::new(serde_json::json!({ "host_function_id": id }))));
}

fn host_function_samples_dropped(count: u64) {
    DROPPED.fetch_add(count, Relaxed);
}

pub fn events_enabled() -> bool {
    EVENTS.load(Relaxed)
}

/// Retry the same prebuilt label after channel/budget pressure; terminal events
/// are not sampled until this metadata can be joined by the reader.
pub fn terminal_label(id: u64, label: Arc<serde_json::Value>) -> bool {
    emit_record("metadata", "terminal_label", None, 0, 0, None, Some(id), Some(label))
}

pub fn unlabeled_terminal_sample_dropped() {
    DROPPED.fetch_add(1, Relaxed);
}

/// Wall time applying one DATA payload; the payload itself is never recorded.
pub fn terminal_vt_apply(id: u64, started: Instant, ended: Instant) {
    emit_record_at("event", "terminal_vt_apply", None, micros(ended.duration_since(started)), 1, None, Some(id), None, Some(ended), None);
}

/// Snapshot the renderer actually attached to this window, not a new device.
pub fn fingerprint(window: &gpui::Window, layout: &str) {
    if !EVENTS.load(Relaxed) { return; }
    let gpu = window.gpu_specs();
    let settings = crate::settings::get();
    emit_data("fingerprint", "window_render_configuration", None, 0, 0, Some(serde_json::json!({
        "gpu_device_name": gpu.as_ref().map(|g| &g.device_name),
        "gpu_software_emulated": gpu.as_ref().map(|g| g.is_software_emulated),
        "layout": layout,
        "configured_terminal_font": &settings.font_family,
        "terminal_font_family": crate::settings::terminal_font(),
        "ui_font_family": &settings.ui_font_family,
        "zoom": settings.zoom,
        "terminal_font_size": crate::settings::font_size(),
        "ui_font_size": crate::settings::ui_font_size()
    })));
}

fn new_trace() -> Option<Trace> {
    EVENTS.load(Relaxed).then(|| Trace {
        id: NEXT_INTERACTION.fetch_add(1, Relaxed), start: Instant::now(),
        input_kind: None, terminal_view_id: None,
    })
}

fn mark(trace: Trace, stage: &'static str) {
    emit("event", stage, Some(trace), micros(trace.start.elapsed()), 1);
}

/// Classify only the GPUI key and its real modifiers; never retain the key.
fn input_kind(key: &gpui::Keystroke) -> &'static str {
    let m = key.modifiers;
    if m.control || m.platform || m.alt || m.function { return "control"; }
    match key.key.as_str() {
        "space" => "text",
        "backspace" | "delete" | "insert" => "edit",
        "enter" => "submit",
        "up" | "down" | "left" | "right" | "home" | "end" | "pageup" | "pagedown" => "navigation",
        "tab" | "escape" => "control",
        name if name.strip_prefix('f').and_then(|n| n.parse::<u8>().ok()).is_some_and(|n| (1..=24).contains(&n)) => "control",
        name => {
            let mut chars = name.chars();
            match (chars.next(), chars.next()) {
                (Some(ch), None) if !ch.is_control() && (!ch.is_whitespace() || ch == ' ') => "text",
                _ => "unknown",
            }
        }
    }
}

/// Called at GPUI's earliest application keystroke interceptor. Pending
/// chords can replay older keys, so they are never linked to this one.
pub fn key_intercept(pending: bool, key: &gpui::Keystroke) -> Option<Trace> {
    let mut trace = new_trace()?;
    trace.input_kind = Some(input_kind(key));
    mark(trace, "gpui_keystroke_intercept");
    KEY.with(|slot| slot.set((!pending).then_some(trace)));
    Some(trace)
}

pub fn clear_key(trace: Trace) {
    KEY.with(|key| {
        if key.get().is_some_and(|current| current.id == trace.id) { key.set(None); }
    });
}

fn take_key() -> Option<Trace> {
    KEY.with(|key| key.take())
}

pub fn terminal_key_dispatch(terminal_view_id: Option<u64>, key: &gpui::Keystroke) -> Option<Trace> {
    if !EVENTS.load(Relaxed) { return None; }
    let intercepted = take_key();
    let terminal_view_id = terminal_view_id?;
    let mut trace = intercepted.or_else(new_trace)?;
    trace.terminal_view_id = Some(terminal_view_id);
    trace.input_kind = Some(input_kind(key));
    mark(trace, if intercepted.is_some() { "terminal_key_dispatch" } else { "terminal_key_dispatch_unlinked" });
    Some(trace)
}

pub fn terminal_action_dispatch(terminal_view_id: Option<u64>) -> Option<Trace> {
    if !EVENTS.load(Relaxed) { return None; }
    let intercepted = take_key();
    let terminal_view_id = terminal_view_id?;
    let mut trace = intercepted.or_else(new_trace)?;
    trace.terminal_view_id = Some(terminal_view_id);
    if trace.input_kind.is_none() { trace.input_kind = Some("unknown"); }
    mark(trace, if intercepted.is_some() { "terminal_key_action_dispatch" } else { "terminal_action_dispatch_unlinked" });
    Some(trace)
}

/// Native text commits need not have a corresponding GPUI keystroke callback.
pub fn text_commit_dispatch(terminal_view_id: Option<u64>) -> Option<Trace> {
    let terminal_view_id = terminal_view_id?;
    let mut trace = new_trace()?;
    trace.terminal_view_id = Some(terminal_view_id);
    trace.input_kind = Some("ime_commit");
    mark(trace, "terminal_text_commit_dispatch");
    Some(trace)
}

/// An asynchronous paste that outlived focus must not later appear completed.
pub fn paste_trace_after_focus(trace: Option<Trace>, focus_changed: bool) -> Option<Trace> {
    if focus_changed {
        if let Some(trace) = trace { mark(trace, "terminal_tracking_ended_focus_change"); }
        None
    } else {
        trace
    }
}

/// Local gestures have their own origins and never claim an intercepted key.
pub fn terminal_gesture_dispatch(terminal_view_id: Option<u64>, kind: &'static str) -> Option<Trace> {
    let terminal_view_id = terminal_view_id?;
    let stage = match kind {
        "scroll" => "terminal_scroll_dispatch",
        "selection_start" | "selection_drag" | "selection_end" => "terminal_selection_dispatch",
        _ => return None,
    };
    let mut trace = new_trace()?;
    trace.terminal_view_id = Some(terminal_view_id);
    trace.input_kind = Some(kind);
    mark(trace, stage);
    Some(trace)
}

/// Paste is a fresh input origin, including when no keyboard event is available.
pub fn terminal_paste_dispatch(terminal_view_id: Option<u64>) -> Option<Trace> {
    let terminal_view_id = terminal_view_id?;
    let mut trace = new_trace()?;
    trace.terminal_view_id = Some(terminal_view_id);
    trace.input_kind = Some("paste");
    mark(trace, "terminal_paste_dispatch");
    Some(trace)
}

fn gesture_event(stage: &'static str, gesture: GestureTrace, at: Instant, painted_version: Option<u64>) {
    let data = match painted_version {
        Some(painted) => serde_json::json!({
            "state_version": gesture.version,
            "painted_state_version": painted,
            "coalesced": gesture.version < painted,
        }),
        None => serde_json::json!({ "state_version": gesture.version }),
    };
    emit_record_at("event", stage, Some(gesture.trace), micros(at.duration_since(gesture.trace.start)), 1,
        None, None, Some(Arc::new(data)), Some(at), None);
}

pub fn gesture_state_updated(queue: &mut VecDeque<GestureTrace>, trace: Option<Trace>, version: u64) {
    let Some(trace) = trace else { return };
    let gesture = GestureTrace { trace, version };
    let now = Instant::now();
    gesture_event("terminal_gesture_state_updated", gesture, now, None);
    if let Some(old) = push_bounded(queue, gesture) {
        gesture_event("terminal_gesture_sample_evicted", old, now, None);
    }
}

pub fn gesture_painted(queue: &mut VecDeque<GestureTrace>, painted_version: u64) {
    if !queue.front().is_some_and(|gesture| gesture.version <= painted_version) { return; }
    let now = Instant::now();
    while queue.front().is_some_and(|gesture| gesture.version <= painted_version) {
        gesture_event("terminal_gesture_cpu_paint", queue.pop_front().unwrap(), now, Some(painted_version));
    }
}

pub fn gesture_noop(trace: Option<Trace>) {
    if let Some(trace) = trace { mark(trace, "terminal_gesture_noop"); }
}

pub fn gesture_state_unknown(trace: Option<Trace>) {
    if let Some(trace) = trace { mark(trace, "terminal_gesture_state_unknown"); }
}

fn end_gestures(queue: &mut VecDeque<GestureTrace>, stage: &'static str) {
    if queue.is_empty() { return; }
    let now = Instant::now();
    for gesture in queue.drain(..) {
        gesture_event(stage, gesture, now, None);
    }
}

pub fn end_gestures_on_view_drop(queue: &mut VecDeque<GestureTrace>) {
    end_gestures(queue, "terminal_gesture_tracking_ended_view_dropped");
}

pub fn cancel_gestures(queue: &mut VecDeque<GestureTrace>) {
    end_gestures(queue, "terminal_gesture_cancelled_on_disconnect");
}

pub fn end_gestures_on_selection_cancel(queue: &mut VecDeque<GestureTrace>) {
    if queue.is_empty() { return; }
    let now = Instant::now();
    queue.retain(|gesture| {
        if matches!(gesture.trace.input_kind, Some("selection_start" | "selection_drag" | "selection_end")) {
            gesture_event("terminal_gesture_cancelled_on_selection_cancel", *gesture, now, None);
            false
        } else {
            true
        }
    });
}

/// Captures which forwarded inputs were present before this paint began.
pub fn gesture_input_paint_boundary(queue: &VecDeque<InputTrace>) -> Option<u64> {
    queue.back().map(|input| input.trace.id)
}

/// Excludes inputs queued by reentrant work after the paint boundary.
pub fn gesture_input_painted(queue: &mut VecDeque<InputTrace>, boundary: Option<u64>) {
    let Some(boundary) = boundary else { return };
    if !queue.front().is_some_and(|input| input.trace.id <= boundary) { return; }
    let now = Instant::now();
    while queue.front().is_some_and(|input| input.trace.id <= boundary) {
        let input = queue.pop_front().unwrap();
        input_event_at("terminal_gesture_cpu_paint_after_data", input, now, input.trace.start);
    }
}

fn push_bounded<T>(queue: &mut VecDeque<T>, item: T) -> Option<T> {
    let evicted = if queue.len() == PENDING_LIMIT { queue.pop_front() } else { None };
    queue.push_back(item);
    evicted
}

/// Capture this immediately before mpsc::Sender::send, after encoding.
pub fn input_enqueue_attempt(trace: Trace) -> InputTrace {
    InputTrace { trace, enqueued: Instant::now() }
}

fn input_event_at(stage: &'static str, input: InputTrace, at: Instant, since: Instant) {
    emit_record_at("event", stage, Some(input.trace), micros(at.duration_since(since)), 1, None, None, None, Some(at), None);
}

pub fn input_enqueued(queue: &mut VecDeque<InputTrace>, input: InputTrace) {
    input_event_at("terminal_input_enqueue_attempted", input, input.enqueued, input.trace.start);
    if let Some(old) = push_bounded(queue, input) {
        mark(old.trace, "terminal_input_sample_evicted");
    }
}

/// The writer measures its own local pipe; completion is not a core acknowledgement.
pub fn input_pipe_written(input: InputTrace, started: Instant, ended: Instant, succeeded: bool) {
    input_event_at("terminal_input_writer_queue_wait", input, started, input.enqueued);
    input_event_at("terminal_input_pipe_write", input, ended, started);
    input_event_at(if succeeded { "terminal_input_pipe_write_complete" } else { "terminal_input_pipe_write_failed" },
        input, ended, input.trace.start);
}

pub fn input_not_enqueued(trace: Option<Trace>) {
    if let Some(trace) = trace { mark(trace, "terminal_input_not_enqueued"); }
}

/// A frame must have been fully read no earlier than the local send attempt.
/// This excludes older queued output, but does not imply the frame is an echo.
pub fn input_data(waiting: &mut VecDeque<InputTrace>, paint: &mut VecDeque<InputTrace>, received_at: Option<Instant>) {
    let Some(received_at) = received_at else { return };
    if !waiting.front().is_some_and(|input| input.enqueued <= received_at) { return; }
    let ingested_at = Instant::now();
    while waiting.front().is_some_and(|input| input.enqueued <= received_at) {
        let input = waiting.pop_front().unwrap();
        input_event_at("terminal_data_received_after_input", input, received_at, input.trace.start);
        input_event_at("terminal_reader_to_ui", input, ingested_at, received_at);
        input_event_at("terminal_first_data_ingested_after_input", input, ingested_at, input.enqueued);
        if let Some(old) = push_bounded(paint, input) {
            mark(old.trace, "terminal_paint_sample_evicted");
        }
    }
}

pub fn input_painted(waiting: &mut VecDeque<InputTrace>) {
    while let Some(input) = waiting.pop_front() {
        mark(input.trace, "terminal_cpu_paint_after_data");
    }
}

fn end_inputs(waiting: &mut VecDeque<InputTrace>, paint: &mut VecDeque<InputTrace>, stage: &'static str) {
    for input in waiting.drain(..).chain(paint.drain(..)) {
        mark(input.trace, stage);
    }
}

pub fn cancel_inputs(waiting: &mut VecDeque<InputTrace>, paint: &mut VecDeque<InputTrace>) {
    end_inputs(waiting, paint, "terminal_input_cancelled_on_disconnect");
}

pub fn end_inputs_on_focus_change(waiting: &mut VecDeque<InputTrace>, paint: &mut VecDeque<InputTrace>) {
    end_inputs(waiting, paint, "terminal_tracking_ended_focus_change");
}

pub fn end_inputs_on_view_drop(waiting: &mut VecDeque<InputTrace>, paint: &mut VecDeque<InputTrace>) {
    end_inputs(waiting, paint, "terminal_tracking_ended_view_dropped");
}

pub fn command_start(person: bool) -> Option<Command> {
    if !EVENTS.load(Relaxed) { return None; }
    let trace = if person { take_key() } else { None }.or_else(new_trace)?;
    mark(trace, "command_dispatch_start");
    let previous = COMMAND.with(|current| current.replace(Some(ActiveCommand { trace, synced: false })));
    Some(Command { previous })
}

pub fn command_sync() {
    if !EVENTS.load(Relaxed) { return; }
    COMMAND.with(|current| {
        if let Some(mut active) = current.get() {
            active.synced = true;
            current.set(Some(active));
            mark(active.trace, "command_state_sync_complete");
        }
    });
}

pub fn command_end(command: Command) -> Option<Trace> {
    let active = COMMAND.with(|current| current.replace(command.previous))?;
    mark(active.trace, "command_dispatch_complete");
    active.synced.then_some(active.trace)
}

pub fn queue_command(queue: &mut VecDeque<Trace>, trace: Trace) {
    if let Some(old) = push_bounded(queue, trace) { mark(old, "command_paint_sample_evicted"); }
}

pub fn rendering_commands(queue: &mut VecDeque<Trace>) -> Vec<Trace> {
    if queue.is_empty() { return Vec::new(); }
    let commands: Vec<_> = queue.drain(..).collect();
    for trace in &commands { mark(*trace, "command_window_render_after_sync"); }
    commands
}

/// The token belongs to this render, rather than a process-global frame clock.
pub fn frame_start() -> Option<Instant> {
    ENABLED.load(Relaxed).then(Instant::now)
}

/// Put last in the window: this ends CPU paint, before GPU presentation.
pub fn frame_end(start: Option<Instant>, commands: Vec<Trace>) -> impl gpui::IntoElement {
    gpui::canvas(|_, _, _| {}, move |_, _, _, _| {
        if let Some(start) = start {
            let duration = micros(start.elapsed());
            FRAME_US.fetch_add(duration, Relaxed);
            emit("event", "window_cpu_paint", None, duration, 1);
        }
        for trace in commands { mark(trace, "command_window_cpu_paint_after_sync"); }
    })
}

/// Snapshot deltas belong to the ShellRuntime of this window, not a global
/// runtime. Aggregate counters remain process totals even with multiple roots.
pub fn note_mods(m: &gpui_shell::metrics::RuntimeMetrics, last: &mut [u64; 4]) {
    if !ENABLED.load(Relaxed) { return; }
    let now = [m.script_renders(), micros(m.script_render_time()), m.materializations(), micros(m.materialize_time())];
    let delta = std::array::from_fn::<_, 4, _>(|i| now[i].saturating_sub(last[i]));
    *last = now;
    SCRIPT_RENDERS.fetch_add(delta[0], Relaxed);
    SCRIPT_US.fetch_add(delta[1], Relaxed);
    MATERIALIZE.fetch_add(delta[2], Relaxed);
    MATERIALIZE_US.fetch_add(delta[3], Relaxed);
    if delta[0] > 0 { emit("metric", "js_render_interval_total", None, delta[1], delta[0]); }
    if delta[2] > 0 { emit("metric", "materialize_interval_total", None, delta[3], delta[2]); }
}

/// Adds time to a legacy counter and, when requested, a per-window sample.
pub struct Timed {
    counter: Option<&'static AtomicU64>,
    start: Option<Instant>,
    stage: &'static str,
}

pub fn timed(counter: &'static AtomicU64, stage: &'static str) -> Timed {
    let enabled = ENABLED.load(Relaxed);
    Timed { counter: enabled.then_some(counter), start: enabled.then(Instant::now), stage }
}

/// One row in 16 is sampled; every grid paint is sampled. No timer, allocation
/// or lock is used when events are disabled.
pub fn sample(stage: &'static str, rows: bool) -> Timed {
    let enabled = EVENTS.load(Relaxed) && (!rows || ROW_SAMPLE.fetch_add(1, Relaxed).is_multiple_of(16));
    Timed { counter: None, start: enabled.then(Instant::now), stage }
}

impl Drop for Timed {
    fn drop(&mut self) {
        if let Some(start) = self.start {
            let duration = micros(start.elapsed());
            if let Some(counter) = self.counter { counter.fetch_add(duration, Relaxed); }
            emit("event", self.stage, None, duration, 1);
        }
    }
}

pub fn count(counter: &AtomicU64) {
    if ENABLED.load(Relaxed) { counter.fetch_add(1, Relaxed); }
}

fn write_event(f: &mut impl std::io::Write, event: Event) {
    let interaction: &dyn std::fmt::Display = match &event.interaction_id {
        Some(id) => id,
        None => &"null",
    };
    use std::fmt::Write as _;
    let mut line = format!("{{\"type\":\"{}\",\"window_id\":{},\"interaction_id\":{},\"stage\":\"{}\",\"duration_us\":{},\"timestamp_us\":{},\"count\":{}",
        event.kind, event.window_id, interaction, event.stage, event.duration_us, event.timestamp_us, event.count);
    if let Some(id) = event.view_id { let _ = write!(line, ",\"view_id\":{id}"); }
    if let Some(id) = event.terminal_view_id { let _ = write!(line, ",\"terminal_view_id\":{id}"); }
    if let Some(kind) = event.input_kind { let _ = write!(line, ",\"input_kind\":\"{kind}\""); }
    if let Some(active) = event.window_active { let _ = write!(line, ",\"window_active\":{active}"); }
    if let Some(data) = event.data { let _ = write!(line, ",\"data\":{data}"); }
    line.push_str("}\n");
    let _ = f.write_all(line.as_bytes());
}

pub fn start() {
    let Some(path) = std::env::var_os("HERDR_APP_BENCH") else { return };
    let events = std::env::var_os("HERDR_APP_BENCH_EVENTS").is_some_and(|v| v == "1");
    let (tx, rx) = mpsc::sync_channel(4096);
    if events {
        let origin = Instant::now();
        let wall = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).ok().map(micros);
        let after = micros(origin.elapsed());
        let _ = ORIGIN.set(origin);
        let _ = SENDER.set(tx);
        EVENTS.store(true, Relaxed);
        gpui_shell::metrics::set_script_render_observer(register_script_view, record_script_view);
        gpui_shell::metrics::set_host_function_observer(
            register_host_function, record_host_function, host_function_samples_dropped,
        );
        emit_data("clock", "monotonic_wall_anchor", None, 0, 0, Some(serde_json::json!({
            "wall_time_unix_us": wall,
            "monotonic_before_us": 0,
            "monotonic_after_us": after,
            "clock_source": "std::time::Instant"
        })));
        emit("capability", "gpu_presentation_not_measured", None, 0, 0);
        emit("capability", "os_key_ingress_timestamp_not_measured", None, 0, 0);
        emit("capability", "mod_text_mutation_not_instrumented", None, 0, 0);
        emit("capability", "terminal_input_cpu_paint_requires_fresh_vt", None, 0, 0);
    } else {
        drop(tx);
    }
    ENABLED.store(true, Relaxed);
    std::thread::spawn(move || {
        use std::io::Write;
        let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open(&path) else { return };
        let mut last = [0u64; 4];
        let mut tick = Instant::now() + Duration::from_secs(1);
        loop {
            let until_tick = tick.saturating_duration_since(Instant::now());
            if events {
                if let Ok(event) = rx.recv_timeout(until_tick) { write_event(&mut f, event); }
            } else {
                std::thread::sleep(until_tick);
            }
            if Instant::now() < tick { continue; }
            tick = Instant::now() + Duration::from_secs(1);
            if events {
                EVENT_BUDGET.store(4096, Relaxed);
                let dropped = DROPPED.swap(0, Relaxed);
                if dropped > 0 {
                    write_event(&mut f, Event { kind: "event", stage: "event_samples_dropped", window_id: crate::instances::id(),
                        interaction_id: None, duration_us: 0, timestamp_us: micros(ORIGIN.get().unwrap().elapsed()), count: dropped,
                        view_id: None, terminal_view_id: None, input_kind: None, window_active: None, data: None });
                }
            }
            let t = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0);
            let now = [SCRIPT_RENDERS.load(Relaxed), SCRIPT_US.load(Relaxed), MATERIALIZE.load(Relaxed), MATERIALIZE_US.load(Relaxed)];
            let d = std::array::from_fn::<_, 4, _>(|i| now[i].saturating_sub(last[i]));
            last = now;
            let line = format!(
                "{{\"t\":{t},\"scripts\":{},\"script_ms\":{},\"materialize\":{},\"materialize_ms\":{},\"window\":{},\"terminal\":{},\"grid\":{},\"rows\":{},\"window_ms\":{},\"frame_ms\":{}}}\n",
                d[0], d[1] as f64 / 1000.0, d[2], d[3] as f64 / 1000.0,
                WINDOW.swap(0, Relaxed), TERMINAL.swap(0, Relaxed), GRID.swap(0, Relaxed), ROWS.swap(0, Relaxed),
                WINDOW_US.swap(0, Relaxed) as f64 / 1000.0, FRAME_US.swap(0, Relaxed) as f64 / 1000.0);
            let _ = f.write_all(line.as_bytes());
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn pending_samples_are_bounded_and_evict_oldest() {
        let mut samples = VecDeque::new();
        for n in 0..PENDING_LIMIT { assert_eq!(push_bounded(&mut samples, n), None); }
        assert_eq!(push_bounded(&mut samples, PENDING_LIMIT), Some(0));
        assert_eq!(samples.len(), PENDING_LIMIT);
        assert_eq!(samples.front(), Some(&1));
    }

    #[test]
    fn data_received_before_an_enqueue_attempt_does_not_complete_that_input() {
        let base = Instant::now() - Duration::from_secs(1);
        let sample = |id, offset| InputTrace {
            trace: Trace { id, start: base, input_kind: Some("text"), terminal_view_id: Some(7) },
            enqueued: base + Duration::from_millis(offset),
        };
        let mut data = VecDeque::from([sample(1, 10), sample(2, 30)]);
        let mut paint = VecDeque::new();
        input_data(&mut data, &mut paint, Some(base + Duration::from_millis(5)));
        assert_eq!(data.len(), 2);
        assert!(paint.is_empty());
        input_data(&mut data, &mut paint, Some(base + Duration::from_millis(20)));
        assert_eq!(paint.front().unwrap().trace.id, 1);
        assert_eq!(data.front().unwrap().trace.id, 2);
        input_data(&mut data, &mut paint, Some(base + Duration::from_millis(30)));
        assert!(data.is_empty());
        assert_eq!(paint.back().unwrap().trace.id, 2);
    }

    #[test]
    fn gesture_paint_waits_for_the_matching_state_and_bounds_pending_work() {
        let trace = Trace { id: 1, start: Instant::now(), input_kind: Some("scroll"), terminal_view_id: Some(7) };
        let mut pending = VecDeque::new();
        gesture_state_updated(&mut pending, None, 1);
        assert!(pending.is_empty());
        gesture_state_updated(&mut pending, Some(trace), 1);
        gesture_state_updated(&mut pending, Some(trace), 3);
        gesture_painted(&mut pending, 0);
        assert_eq!(pending.len(), 2);
        gesture_painted(&mut pending, 2);
        assert_eq!(pending.len(), 1);
        assert_eq!(pending.front().unwrap().version, 3);
        gesture_painted(&mut pending, 3);
        assert!(pending.is_empty());
        for version in 0..=PENDING_LIMIT {
            gesture_state_updated(&mut pending, Some(trace), version as u64);
        }
        assert_eq!(pending.len(), PENDING_LIMIT);
        assert_eq!(pending.front().unwrap().version, 1);
        cancel_gestures(&mut pending);
        assert!(pending.is_empty());
        gesture_state_updated(&mut pending, Some(trace), 100);
        end_gestures_on_view_drop(&mut pending);
        assert!(pending.is_empty());
        gesture_state_updated(&mut pending, Some(Trace { input_kind: Some("selection_drag"), ..trace }), 101);
        end_gestures_on_selection_cancel(&mut pending);
        assert!(pending.is_empty());
    }

    #[test]
    fn selection_cancellation_preserves_pending_scroll_fifo() {
        let started = Instant::now();
        let sample = |id, kind| GestureTrace {
            trace: Trace { id, start: started, input_kind: Some(kind), terminal_view_id: Some(7) },
            version: id,
        };
        let mut pending = VecDeque::from([
            sample(1, "scroll"), sample(2, "selection_start"), sample(3, "scroll"),
            sample(4, "selection_drag"), sample(5, "selection_end"),
        ]);
        end_gestures_on_selection_cancel(&mut pending);
        assert_eq!(pending.iter().map(|gesture| (gesture.trace.id, gesture.version)).collect::<Vec<_>>(), vec![(1, 1), (3, 3)]);
        gesture_painted(&mut pending, 3);
        assert!(pending.is_empty());
    }

    #[test]
    fn paste_after_focus_change_is_censored() {
        let trace = Trace { id: 1, start: Instant::now(), input_kind: Some("paste"), terminal_view_id: Some(7) };
        assert_eq!(paste_trace_after_focus(Some(trace), false).map(|trace| trace.id), Some(1));
        assert!(paste_trace_after_focus(Some(trace), true).is_none());
        assert!(paste_trace_after_focus(None, false).is_none());
        assert!(paste_trace_after_focus(None, true).is_none());
    }

    #[test]
    fn forwarded_gesture_paint_excludes_reentrant_input_after_eviction() {
        let trace = Trace { id: 1, start: Instant::now(), input_kind: Some("scroll"), terminal_view_id: Some(7) };
        let input = |id| InputTrace { trace: Trace { id, ..trace }, enqueued: trace.start };
        let mut pending: VecDeque<_> = (1..=PENDING_LIMIT as u64).map(input).collect();
        let boundary = gesture_input_paint_boundary(&pending);
        assert_eq!(boundary, Some(PENDING_LIMIT as u64));
        assert!(push_bounded(&mut pending, input(PENDING_LIMIT as u64 + 1)).is_some());
        gesture_input_painted(&mut pending, boundary);
        assert_eq!(pending.len(), 1);
        assert_eq!(pending.front().unwrap().trace.id, PENDING_LIMIT as u64 + 1);
        gesture_input_painted(&mut pending, None);
        assert_eq!(pending.len(), 1);
        let boundary = gesture_input_paint_boundary(&pending);
        gesture_input_painted(&mut pending, boundary);
        assert!(pending.is_empty());
    }

    #[test]
    fn key_categories_do_not_treat_modified_chords_as_text() {
        for (key, expected) in [
            ("a", "text"), ("shift-a", "text"), ("space", "text"),
            ("ctrl-a", "control"), ("alt-a", "control"), ("ctrl-space", "control"),
            ("backspace", "edit"), ("enter", "submit"), ("left", "navigation"),
            ("escape", "control"), ("f1", "control"),
        ] {
            assert_eq!(input_kind(&gpui::Keystroke::parse(key).unwrap()), expected);
        }
        let mut key = gpui::Keystroke::parse("a").unwrap();
        key.key = "unidentified".into();
        assert_eq!(input_kind(&key), "unknown");
    }

    #[test]
    fn focus_and_view_termination_clear_both_queues() {
        let trace = Trace { id: 1, start: Instant::now(), input_kind: Some("text"), terminal_view_id: Some(7) };
        let sample = InputTrace { trace, enqueued: Instant::now() };
        for end in [end_inputs_on_focus_change as fn(&mut VecDeque<InputTrace>, &mut VecDeque<InputTrace>), end_inputs_on_view_drop] {
            let mut data = VecDeque::from([sample]);
            let mut paint = VecDeque::from([sample]);
            end(&mut data, &mut paint);
            assert!(data.is_empty());
            assert!(paint.is_empty());
            assert!(push_bounded(&mut data, sample).is_none());
            assert_eq!(data.len(), 1);
        }
    }

    #[test]
    fn terminal_records_serialize_id_label_and_input_kind() {
        let mut output = Vec::new();
        write_event(&mut output, Event {
            kind: "metadata", stage: "terminal_label", window_id: 7,
            interaction_id: None, duration_us: 0, timestamp_us: 123, count: 0,
            view_id: None, terminal_view_id: Some(87), input_kind: None, window_active: None,
            data: Some(Arc::new(serde_json::json!({ "label": "host/terminal-1" }))),
        });
        let row: serde_json::Value = serde_json::from_slice(&output).unwrap();
        assert_eq!(row["type"], "metadata");
        assert_eq!(row["stage"], "terminal_label");
        assert_eq!(row["window_id"], 7);
        assert_eq!(row["terminal_view_id"], 87);
        assert_eq!(row["data"]["label"], "host/terminal-1");
        assert!(row.get("input_kind").is_none());
        assert!(row.get("view_id").is_none());

        output.clear();
        write_event(&mut output, Event {
            kind: "event", stage: "terminal_input_enqueue_attempted", window_id: 7,
            interaction_id: Some(12), duration_us: 456, timestamp_us: 789, count: 1,
            view_id: None, terminal_view_id: Some(87), input_kind: Some("text"), window_active: None, data: None,
        });
        let row: serde_json::Value = serde_json::from_slice(&output).unwrap();
        assert_eq!(row["interaction_id"], 12);
        assert_eq!(row["terminal_view_id"], 87);
        assert_eq!(row["input_kind"], "text");
        assert_eq!(row["count"], 1);
        assert!(row.get("data").is_none());
    }

    #[test]
    fn script_view_records_keep_ids_and_safe_labels_in_existing_schema() {
        let mut output = Vec::new();
        write_event(&mut output, Event {
            kind: "metadata", stage: "script_view_label", window_id: 7,
            interaction_id: None, duration_us: 0, timestamp_us: 123, count: 0,
            view_id: Some(42), terminal_view_id: None, input_kind: None, window_active: None,
            data: Some(Arc::new(serde_json::json!({ "label": "rowan-spaces" }))),
        });
        let row: serde_json::Value = serde_json::from_slice(&output).unwrap();
        assert_eq!(row["type"], "metadata");
        assert_eq!(row["stage"], "script_view_label");
        assert_eq!(row["window_id"], 7);
        assert_eq!(row["view_id"], 42);
        assert_eq!(row["data"]["label"], "rowan-spaces");
        assert!(row["interaction_id"].is_null());

        output.clear();
        write_event(&mut output, Event {
            kind: "event", stage: "script_view_render", window_id: 7,
            interaction_id: None, duration_us: 456, timestamp_us: 789, count: 1,
            view_id: Some(42), terminal_view_id: None, input_kind: None, window_active: None,
            data: Some(Arc::new(serde_json::json!({ "success": false }))),
        });
        let row: serde_json::Value = serde_json::from_slice(&output).unwrap();
        assert_eq!(row["type"], "event");
        assert_eq!(row["stage"], "script_view_render");
        assert_eq!(row["window_id"], 7);
        assert_eq!(row["view_id"], 42);
        assert_eq!(row["duration_us"], 456);
        assert_eq!(row["count"], 1);
        assert_eq!(row["data"]["success"], false);

        output.clear();
        write_event(&mut output, Event {
            kind: "event", stage: "existing_stage", window_id: 7,
            interaction_id: None, duration_us: 1, timestamp_us: 2, count: 1,
            view_id: None, terminal_view_id: None, input_kind: None, window_active: None, data: None,
        });
        let row: serde_json::Value = serde_json::from_slice(&output).unwrap();
        assert!(row.get("view_id").is_none());
        assert!(row.get("terminal_view_id").is_none());
        assert!(row.get("input_kind").is_none());
    }

    #[test]
    fn host_function_aggregate_records_keep_join_keys_and_counts() {
        let mut output = Vec::new();
        write_event(&mut output, Event {
            kind: "metadata", stage: "host_function_label", window_id: 7,
            interaction_id: None, duration_us: 0, timestamp_us: 1, count: 0,
            view_id: None, terminal_view_id: None, input_kind: None, window_active: None,
            data: Some(Arc::new(serde_json::json!({ "host_function_id": 3, "label": "herdr.spaces" }))),
        });
        let label: serde_json::Value = serde_json::from_slice(&output).unwrap();
        output.clear();
        write_event(&mut output, Event {
            kind: "event", stage: "host_function_result", window_id: 7,
            interaction_id: None, duration_us: 567, timestamp_us: 2, count: 4,
            view_id: Some(42), terminal_view_id: None, input_kind: None, window_active: None,
            data: Some(Arc::new(serde_json::json!({ "host_function_id": 3 }))),
        });
        let sample: serde_json::Value = serde_json::from_slice(&output).unwrap();
        assert_eq!(label["window_id"], sample["window_id"]);
        assert_eq!(label["data"]["host_function_id"], sample["data"]["host_function_id"]);
        assert_eq!(label["data"]["label"], "herdr.spaces");
        assert_eq!(sample["view_id"], 42);
        assert_eq!(sample["duration_us"], 567);
        assert_eq!(sample["count"], 4);
    }
}
