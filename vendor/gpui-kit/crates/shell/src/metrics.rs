//! What the runtime is actually spending, in numbers a test can assert on.
//!
//! The central claim of this runtime is that script cost follows application
//! activity rather than frame rate (`snapshot.rs`). A claim that cannot be
//! observed cannot be regression-tested, so it is a counter rather than a
//! comment: `tests/snapshot.rs` renders a clean view repeatedly and asserts that
//! [`RuntimeMetrics::script_renders`] has not moved, and the shell story shows
//! both counters live while a feed drives the view.
//!
//! Two counters, and the gap between them is the whole point. The window root
//! caches a clean view's GPUI subtree, so neither counter follows frames that
//! have no dirty script view:
//!
//! ```text
//! script_renders    ── follows cx.notify(), reloads, theme changes
//! materializations  ── follows dirty script-view renders
//! ```
//!
//! # What a `VirtualList` does to the two
//!
//! A virtualized list is the one component that enters the VM from inside a
//! frame: GPUI decides which rows exist while it is laying the list out, so the
//! item renderer is called from layout rather than from a script render. That
//! changes how these counters read, and the change is deliberate rather than
//! incidental:
//!
//! * **`script_renders` does not move.** It counts entries into the script's
//!   `render` — snapshot builds — and an item renderer is not one. The claim it
//!   backs, that script cost follows application activity rather than frame
//!   rate, is still exactly what it measures.
//! * **`materialize_time` does move, and now includes VM time.** Describing a
//!   window of rows and turning it into elements are timed together and added
//!   here, because both are spent on the frame's budget, which is the question
//!   this total answers. `materializations` deliberately does not move with
//!   them: a frame with a list in it materializes one snapshot and renders two
//!   or more windows of rows.
//!
//! So on a view containing a virtual list, `mean_materialize` is no longer pure
//! Rust, and `script_render_time` is no longer all of the script's cost. Both
//! remain the right number for the question each asks.
//!
//! Timing uses `instant`, which is `std::time::Instant` everywhere except wasm,
//! where `std::time::Instant::now` panics outright.

use std::{cell::{Cell, RefCell}, sync::OnceLock, time::Duration};

/// Optional host sink for per-view wall time from the existing render timer.
/// The registration callback returns an ID only after its label was queued.
type ScriptRenderObserver = (fn(&str) -> Option<u64>, fn(u64, u64, Option<bool>, bool));
static SCRIPT_RENDER_OBSERVER: OnceLock<ScriptRenderObserver> = OnceLock::new();

pub fn set_script_render_observer(register: fn(&str) -> Option<u64>, record: fn(u64, u64, Option<bool>, bool)) {
    let _ = SCRIPT_RENDER_OBSERVER.set((register, record));
}

pub(crate) fn register_script_view(label: &str) -> Option<u64> {
    SCRIPT_RENDER_OBSERVER.get().and_then(|(register, _)| register(label))
}

/// The three separately timed portions of a host call. These are inclusive
/// wall times, not exclusive CPU: reentrant work can overlap, and flushing a
/// nested render's observations can still occur inside an outer timer.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum HostFunctionStage {
    Arguments,
    Native,
    Result,
}

type HostFunctionObserver = (
    fn(&str, &str) -> Option<u64>,
    fn(u64, u64, HostFunctionStage, u64, u64),
    fn(u64),
);
static HOST_FUNCTION_OBSERVER: OnceLock<HostFunctionObserver> = OnceLock::new();

/// Installs the opt-in sink. IDs must only be returned after their labels are
/// queued; the final callback accounts for observations that cannot be kept.
pub fn set_host_function_observer(
    register: fn(&str, &str) -> Option<u64>,
    record: fn(u64, u64, HostFunctionStage, u64, u64),
    dropped: fn(u64),
) {
    let _ = HOST_FUNCTION_OBSERVER.set((register, record, dropped));
}

pub(crate) fn host_profiling_enabled() -> bool {
    HOST_FUNCTION_OBSERVER.get().is_some()
}

#[derive(Clone, Copy, Default)]
struct HostStageTotal {
    nanos: u64,
    count: u64,
}

struct HostTotal {
    id: u64,
    stages: [HostStageTotal; 3],
}

struct HostRender {
    view_id: Option<u64>,
    generation: u64,
    totals: Vec<HostTotal>,
}

// This is per render, not per call. The writer has its own bounded queue and
// event budget; this bound also prevents a render from growing without limit.
const MAX_HOST_FUNCTIONS_PER_RENDER: usize = 512;

thread_local! {
    static HOST_RENDERS: RefCell<Vec<HostRender>> = const { RefCell::new(Vec::new()) };
}

pub(crate) struct HostRenderGuard(bool);

pub(crate) fn host_render_scope(view_id: Option<u64>, generation: u64) -> HostRenderGuard {
    let enabled = host_profiling_enabled();
    if enabled {
        // An unlabeled nested render still needs a stack entry so its calls
        // cannot be attributed to the enclosing view.
        HOST_RENDERS.with(|renders| renders.borrow_mut().push(HostRender {
            view_id,
            generation,
            totals: Vec::new(),
        }));
    }
    HostRenderGuard(enabled)
}

impl Drop for HostRenderGuard {
    fn drop(&mut self) {
        if !self.0 {
            return;
        }
        let render = HOST_RENDERS.with(|renders| renders.borrow_mut().pop());
        let Some(HostRender { view_id: Some(view_id), totals, .. }) = render else {
            return;
        };
        if let Some((_, record, _)) = HOST_FUNCTION_OBSERVER.get() {
            for total in totals {
                for (stage, sample) in [
                    HostFunctionStage::Arguments,
                    HostFunctionStage::Native,
                    HostFunctionStage::Result,
                ].into_iter().zip(total.stages) {
                    if sample.count != 0 {
                        record(view_id, total.id, stage, sample.nanos, sample.count);
                    }
                }
            }
        }
    }
}

pub(crate) fn host_render_active(generation: u64) -> bool {
    HOST_RENDERS.with(|renders| {
        renders.borrow().last().is_some_and(|render| {
            render.generation == generation && render.view_id.is_some()
        })
    })
}

#[derive(Clone, Copy)]
pub(crate) struct HostFunctionCall {
    id: u64,
    generation: u64,
}

pub(crate) fn host_function_call(generation: u64, module: &str, function: &str) -> Option<HostFunctionCall> {
    if !host_render_active(generation) {
        return None;
    }
    let (register, _, dropped) = HOST_FUNCTION_OBSERVER.get()?;
    match register(module, function) {
        Some(id) => Some(HostFunctionCall { id, generation }),
        None => {
            dropped(1);
            None
        }
    }
}

pub(crate) struct HostStageTimer {
    call: HostFunctionCall,
    stage: HostFunctionStage,
    started: instant::Instant,
}

impl HostFunctionCall {
    pub(crate) fn time(self, stage: HostFunctionStage) -> HostStageTimer {
        HostStageTimer { call: self, stage, started: instant::Instant::now() }
    }
}

impl Drop for HostStageTimer {
    fn drop(&mut self) {
        let nanos = elapsed_nanos(self.started);
        let kept = HOST_RENDERS.with(|renders| {
            let mut renders = renders.borrow_mut();
            let Some(render) = renders.iter_mut().rev().find(|render| render.generation == self.call.generation) else {
                return false;
            };
            let index = match render.totals.iter().position(|total| total.id == self.call.id) {
                Some(index) => index,
                None if render.totals.len() < MAX_HOST_FUNCTIONS_PER_RENDER => {
                    render.totals.push(HostTotal { id: self.call.id, stages: [HostStageTotal::default(); 3] });
                    render.totals.len() - 1
                }
                None => return false,
            };
            let stage = match self.stage {
                HostFunctionStage::Arguments => 0,
                HostFunctionStage::Native => 1,
                HostFunctionStage::Result => 2,
            };
            let total = &mut render.totals[index].stages[stage];
            total.nanos = total.nanos.saturating_add(nanos);
            total.count = total.count.saturating_add(1);
            true
        });
        if !kept {
            if let Some((_, _, dropped)) = HOST_FUNCTION_OBSERVER.get() {
                dropped(1);
            }
        }
    }
}

/// A reading of the runtime's counters.
///
/// Values are a snapshot taken at the moment
/// [`ShellRuntime::read_metrics`](crate::ShellRuntime::read_metrics) was called;
/// nothing here keeps updating behind the caller's back.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct RuntimeMetrics {
    script_renders: u64,
    script_render_time: Duration,
    slowest_script_render: Duration,
    native_time: Duration,
    frame_script_calls: u64,
    materializations: u64,
    materialize_time: Duration,
    structure_repeats: u64,
    structure_changes: u64,
}

impl RuntimeMetrics {
    /// How many times script `render` has been entered.
    pub fn script_renders(&self) -> u64 {
        self.script_renders
    }

    /// Total time spent inside script `render`.
    ///
    /// The whole pass, which is more than JavaScript: every builder call
    /// crossing into Rust, every `SpecOp` recorded, and every HostModule call
    /// the script makes while describing itself. [`native_time`] is how much of
    /// it was the last of those.
    ///
    /// [`native_time`]: Self::native_time
    pub fn script_render_time(&self) -> Duration {
        self.script_render_time
    }

    /// The slowest single script render in this reading.
    ///
    /// Reported next to the mean because the two disagree in a way worth
    /// seeing. A mean that drifts with system load is wall-clock contention —
    /// the render did not get slower, it got interrupted. A mean near the floor
    /// with a much larger maximum is a collection, or a first render paying for
    /// something the rest do not.
    pub fn slowest_script_render(&self) -> Duration {
        self.slowest_script_render
    }

    /// Of [`script_render_time`], how much was spent inside host functions the
    /// script called — a `quotes()` imported from a HostModule, and the like.
    ///
    /// Subtracting it leaves the part that is genuinely the script describing
    /// itself: JavaScript, the boundary crossings, and the arena.
    ///
    /// [`script_render_time`]: Self::script_render_time
    pub fn native_time(&self) -> Duration {
        self.native_time
    }

    /// Calls into JavaScript made from GPUI's frame path.
    pub fn frame_script_calls(&self) -> u64 {
        self.frame_script_calls
    }

    /// What one script render costs without the host calls inside it.
    pub fn mean_script_only(&self) -> Duration {
        mean(
            self.script_render_time.saturating_sub(self.native_time),
            self.script_renders,
        )
    }

    /// What one script render spends in host functions.
    pub fn mean_native(&self) -> Duration {
        mean(self.native_time, self.script_renders)
    }

    /// How many times a snapshot has been turned into GPUI elements. A cached,
    /// clean window frame does not move this counter.
    pub fn materializations(&self) -> u64 {
        self.materializations
    }

    /// Total time spent materializing, which is the part of the runtime that
    /// belongs to the frame budget.
    pub fn materialize_time(&self) -> Duration {
        self.materialize_time
    }

    pub fn mean_script_render(&self) -> Duration {
        mean(self.script_render_time, self.script_renders)
    }

    pub fn mean_materialize(&self) -> Duration {
        mean(self.materialize_time, self.materializations)
    }

    /// Rebuilds that produced the same *shape* as the description they
    /// replaced — the same components, the same builder methods, the same tree
    /// — differing only in the values inside it.
    ///
    /// This is the measurement a template cache rests on, and it is reported
    /// rather than acted on: nothing in the runtime skips work when a shape
    /// repeats. §20.7 of `docs/gpui-shell.md` explains why the number has to
    /// come first, and what it does and does not license.
    ///
    /// A view's first build has no predecessor and is counted in neither this
    /// nor [`structure_changes`], so the two sum to the rebuilds that had one
    /// rather than to [`script_renders`].
    ///
    /// [`structure_changes`]: Self::structure_changes
    /// [`script_renders`]: Self::script_renders
    pub fn structure_repeats(&self) -> u64 {
        self.structure_repeats
    }

    /// Rebuilds whose shape differed from the description they replaced: a
    /// branch taken differently, a row added, a style method that was not
    /// called last time.
    pub fn structure_changes(&self) -> u64 {
        self.structure_changes
    }

    /// What fraction of rebuilds with a predecessor repeated its shape, in the
    /// range `0.0..=1.0`, or `None` when no rebuild has had one yet.
    ///
    /// The ceiling on what a template cache could reach, not a prediction of
    /// what it would save: §20.7's third problem is that a repeated shape still
    /// has to mint this render's handlers.
    pub fn structure_repeat_rate(&self) -> Option<f64> {
        let compared = self.structure_repeats + self.structure_changes;
        (compared > 0).then(|| self.structure_repeats as f64 / compared as f64)
    }

    /// What this reading gained over an earlier one.
    ///
    /// Rates are what a live readout wants — "script renders in the last
    /// second" says something "script renders since start-up" does not — and a
    /// difference of two readings is the honest way to get one without the
    /// runtime having to know what a second is.
    pub fn since(&self, earlier: &Self) -> Self {
        Self {
            script_renders: self.script_renders.saturating_sub(earlier.script_renders),
            script_render_time: self
                .script_render_time
                .saturating_sub(earlier.script_render_time),
            // A maximum cannot be differenced. Reporting the run's worst is the
            // honest answer for a reading that covers part of it.
            slowest_script_render: self.slowest_script_render,
            native_time: self.native_time.saturating_sub(earlier.native_time),
            frame_script_calls: self
                .frame_script_calls
                .saturating_sub(earlier.frame_script_calls),
            materializations: self
                .materializations
                .saturating_sub(earlier.materializations),
            materialize_time: self
                .materialize_time
                .saturating_sub(earlier.materialize_time),
            structure_repeats: self
                .structure_repeats
                .saturating_sub(earlier.structure_repeats),
            structure_changes: self
                .structure_changes
                .saturating_sub(earlier.structure_changes),
        }
    }
}

fn mean(total: Duration, count: u64) -> Duration {
    match u32::try_from(count) {
        Ok(0) | Err(_) => Duration::ZERO,
        Ok(count) => total / count,
    }
}

/// The live counters, owned by the runtime.
///
/// `Cell` rather than an atomic because the VM and GPUI's `App` are both
/// main-thread only, and rather than a `RefCell` because a counter that could
/// panic on a re-entrant borrow would be a poor thing to put on the render path.
#[derive(Default)]
pub(crate) struct Metrics {
    script_renders: Cell<u64>,
    script_render_nanos: Cell<u64>,
    slowest_script_render_nanos: Cell<u64>,
    native_nanos: Cell<u64>,
    frame_script_calls: Cell<u64>,
    materializations: Cell<u64>,
    materialize_nanos: Cell<u64>,
    structure_repeats: Cell<u64>,
    structure_changes: Cell<u64>,
}

impl Metrics {
    /// Times `build`, which is one entry into script `render`.
    pub fn time_script_render<T, E>(&self, view_id: Option<u64>, window_active: Option<bool>, build: impl FnOnce() -> Result<T, E>) -> Result<T, E> {
        let started = instant::Instant::now();
        let result = build();
        let elapsed = elapsed_nanos(started);

        self.script_renders.set(self.script_renders.get() + 1);
        self.script_render_nanos
            .set(self.script_render_nanos.get() + elapsed);
        self.slowest_script_render_nanos
            .set(self.slowest_script_render_nanos.get().max(elapsed));
        if let Some(view_id) = view_id {
            if let Some((_, record)) = SCRIPT_RENDER_OBSERVER.get() {
                record(view_id, elapsed, window_active, result.is_ok());
            }
        }
        result
    }

    /// Times one host function called from script.
    ///
    /// Nested inside [`time_script_render`] when it happens during a render,
    /// which is the usual case: this is the part of a render that is the host
    /// answering rather than the script describing.
    ///
    /// [`time_script_render`]: Self::time_script_render
    pub fn time_native<R>(&self, call: impl FnOnce() -> R) -> R {
        let started = instant::Instant::now();
        let result = call();
        self.native_nanos
            .set(self.native_nanos.get() + elapsed_nanos(started));
        result
    }

    /// Times one script call GPUI makes from inside a frame: a window of a
    /// virtualized list's items, or one piece of a dock's chrome — the script
    /// call that describes it and the walk that turns it into elements.
    ///
    /// Added to the materialize total without moving the materialize count.
    /// The count is materializations *of a snapshot*, and these are not — they
    /// happen several times inside a single frame, from inside GPUI's layout
    /// pass rather than from `materialize`. The time belongs there all the
    /// same: it is spent on the frame's budget, which is the question that
    /// total answers. See [`Self::time_materialize`] and the note in this
    /// module's comment.
    pub fn time_frame_script<R>(&self, build: impl FnOnce() -> R) -> R {
        let started = instant::Instant::now();
        let result = build();
        self.frame_script_calls
            .set(self.frame_script_calls.get() + 1);
        self.materialize_nanos
            .set(self.materialize_nanos.get() + elapsed_nanos(started));
        result
    }

    /// Times `build`, which is one materialization of a snapshot.
    pub fn time_materialize<R>(&self, build: impl FnOnce() -> R) -> R {
        let started = instant::Instant::now();
        let result = build();
        self.materializations.set(self.materializations.get() + 1);
        self.materialize_nanos
            .set(self.materialize_nanos.get() + elapsed_nanos(started));
        result
    }

    /// Records that a rebuild either repeated the shape of the description it
    /// replaced or did not.
    ///
    /// Called only when there *was* a predecessor. A view's first build is not
    /// a data point about whether structure repeats.
    pub fn record_structure(&self, repeated: bool) {
        let counter = if repeated {
            &self.structure_repeats
        } else {
            &self.structure_changes
        };
        counter.set(counter.get() + 1);
    }

    pub fn read(&self) -> RuntimeMetrics {
        RuntimeMetrics {
            script_renders: self.script_renders.get(),
            script_render_time: Duration::from_nanos(self.script_render_nanos.get()),
            slowest_script_render: Duration::from_nanos(self.slowest_script_render_nanos.get()),
            native_time: Duration::from_nanos(self.native_nanos.get()),
            frame_script_calls: self.frame_script_calls.get(),
            materializations: self.materializations.get(),
            materialize_time: Duration::from_nanos(self.materialize_nanos.get()),
            structure_repeats: self.structure_repeats.get(),
            structure_changes: self.structure_changes.get(),
        }
    }
}

fn elapsed_nanos(started: instant::Instant) -> u64 {
    u64::try_from(started.elapsed().as_nanos()).unwrap_or(u64::MAX)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::cell::RefCell;

    #[derive(Debug, PartialEq, Eq)]
    enum Observed {
        Label(u64),
        Host(u64, u64, HostFunctionStage, u64),
        Render(u64, bool),
        Dropped(u64),
    }

    thread_local! {
        static OBSERVED: RefCell<Vec<Observed>> = const { RefCell::new(Vec::new()) };
    }

    fn view_label(_: &str) -> Option<u64> { Some(1) }
    fn view_render(view: u64, _: u64, _: Option<bool>, success: bool) {
        OBSERVED.with(|events| events.borrow_mut().push(Observed::Render(view, success)));
    }
    fn host_label(_: &str, function: &str) -> Option<u64> {
        let id = match function {
            "good" => 1,
            "bad" => 2,
            _ => function.parse().ok()?,
        };
        OBSERVED.with(|events| events.borrow_mut().push(Observed::Label(id)));
        Some(id)
    }
    fn host_sample(view: u64, id: u64, stage: HostFunctionStage, _: u64, count: u64) {
        OBSERVED.with(|events| events.borrow_mut().push(Observed::Host(view, id, stage, count)));
    }
    fn host_dropped(count: u64) {
        OBSERVED.with(|events| events.borrow_mut().push(Observed::Dropped(count)));
    }

    #[test]
    fn script_render_without_a_view_still_counts_once() {
        let metrics = Metrics::default();
        assert_eq!(metrics.time_script_render(None, None, || Ok::<_, ()>(42)), Ok(42));
        let reading = metrics.read();
        assert_eq!(reading.script_renders(), 1);
        assert_eq!(reading.script_render_time(), reading.slowest_script_render());
    }

    #[test]
    fn render_host_samples_keep_scope_outcomes_and_loss() {
        set_script_render_observer(view_label, view_render);
        set_host_function_observer(host_label, host_sample, host_dropped);
        OBSERVED.with(|events| events.borrow_mut().clear());

        let metrics = Metrics::default();
        let mut outer_scope = None;
        let result = metrics.time_script_render(Some(10), Some(true), || {
            outer_scope = Some(host_render_scope(Some(10), 100));
            let outer = host_function_call(100, "host", "1").unwrap();
            {
                let _arguments = outer.time(HostFunctionStage::Arguments);
                let _inner = host_render_scope(Some(20), 200);
                assert!(host_function_call(100, "host", "2").is_none());
                let inner = host_function_call(200, "host", "2").unwrap();
                // A failed argument conversion still counts, but has no native
                // or result stage. Timers hold no borrow across nested work.
                let failed = || -> Result<(), ()> {
                    let _timer = inner.time(HostFunctionStage::Arguments);
                    Err(())
                };
                assert!(failed().is_err());
            }
            drop(outer.time(HostFunctionStage::Arguments));
            drop(outer.time(HostFunctionStage::Native));
            drop(outer.time(HostFunctionStage::Result));
            {
                let _unlabeled = host_render_scope(None, 300);
                assert!(host_function_call(100, "host", "1").is_none());
                assert!(host_function_call(300, "host", "3").is_none());
            }
            assert!(host_function_call(100, "host", "unavailable").is_none());
            Err::<(), _>(())
        });
        drop(outer_scope);
        assert!(result.is_err());
        assert!(host_function_call(100, "host", "1").is_none());
        OBSERVED.with(|events| {
            let events = events.borrow();
            let label = events.iter().position(|event| *event == Observed::Label(1)).unwrap();
            let sample = events.iter().position(|event| *event == Observed::Host(10, 1, HostFunctionStage::Arguments, 2)).unwrap();
            assert!(label < sample);
            let render = events.iter().position(|event| *event == Observed::Render(10, false)).unwrap();
            assert!(render < sample, "aggregate emission must follow the render observer");
            assert!(events.contains(&Observed::Host(20, 2, HostFunctionStage::Arguments, 1)));
            assert!(!events.iter().any(|event| matches!(event, Observed::Host(20, 2, HostFunctionStage::Native | HostFunctionStage::Result, _))));
            assert!(events.contains(&Observed::Host(10, 1, HostFunctionStage::Native, 1)));
            assert!(events.contains(&Observed::Host(10, 1, HostFunctionStage::Result, 1)));
            assert!(events.contains(&Observed::Render(10, false)));
            assert!(events.contains(&Observed::Dropped(1)));
        });

        OBSERVED.with(|events| events.borrow_mut().clear());
        {
            let _bounded = host_render_scope(Some(25), 350);
            for id in 0..=MAX_HOST_FUNCTIONS_PER_RENDER {
                let call = host_function_call(350, "host", &id.to_string()).unwrap();
                drop(call.time(HostFunctionStage::Arguments));
            }
        }
        OBSERVED.with(|events| {
            let events = events.borrow();
            assert_eq!(events.iter().filter(|event| matches!(event, Observed::Host(25, _, _, _))).count(), MAX_HOST_FUNCTIONS_PER_RENDER);
            assert_eq!(events.iter().filter(|event| **event == Observed::Dropped(1)).count(), 1);
        });

        // Unwinding must remove the inner scope and restore the outer scope.
        let _outer = host_render_scope(Some(30), 400);
        let caught = std::panic::catch_unwind(|| {
            let inner_metrics = Metrics::default();
            let mut inner_scope = None;
            let _: Result<(), ()> = inner_metrics.time_script_render(Some(40), None, || {
                inner_scope = Some(host_render_scope(Some(40), 500));
                panic!("exercise unwind");
            });
            drop(inner_scope);
        });
        assert!(caught.is_err());
        assert!(host_render_active(400));
        assert!(!host_render_active(500));
    }

    #[gpui::test]
    fn render_host_samples_follow_real_conversions_and_failures(cx: &mut gpui::TestAppContext) {
        use crate::{HostModule, HostValue, engine::ShellRuntime, policy::Policy, scope::{self, ScopePhase}};
        use std::rc::Rc;

        set_script_render_observer(view_label, view_render);
        set_host_function_observer(host_label, host_sample, host_dropped);
        OBSERVED.with(|events| events.borrow_mut().clear());
        let policy = Rc::new(Policy::new().with_host_module(
            HostModule::new("fixture")
                .function("good", |_| Ok(HostValue::Array(vec![HostValue::Number(1.0)])))
                .function("bad", |_| Ok(HostValue::Null))
        ).unwrap());
        let runtime = ShellRuntime::new_isolated().unwrap();
        let window = cx.add_window(|_, _| gpui::Empty);
        window.update(cx, |_, window, cx| {
            let view_type = {
                let (_scope, _) = scope::enter_with_runtime(
                    &runtime, window, cx, ScopePhase::Event, None, policy.clone(),
                );
                runtime.load_source("metric-good.js", r#"
                    import { div, View } from "gpui-kit";
                    import { good } from "fixture";
                    good("outside render");
                    export default class Panel extends View {
                        render() { good({items: [1, 2]}); good(null); return div(); }
                    }
                "#).unwrap()
            };
            assert!(OBSERVED.with(|events| events.borrow().is_empty()));
            let mut view = runtime.instantiate(&view_type, window, cx).unwrap();
            view.set_profiling_id(Some(10));
            let snapshot = runtime.build_snapshot(&view, None, policy.clone(), window, cx).unwrap();
            drop(snapshot);

            let bad_type = {
                let (_scope, _) = scope::enter_with_runtime(
                    &runtime, window, cx, ScopePhase::Event, None, policy.clone(),
                );
                runtime.load_source("metric-bad.js", r#"
                    import { div, View } from "gpui-kit";
                    import { bad } from "fixture";
                    export default class Panel extends View {
                        render() { bad(() => {}); return div(); }
                    }
                "#).unwrap()
            };
            let mut bad = runtime.instantiate(&bad_type, window, cx).unwrap();
            bad.set_profiling_id(Some(20));
            assert!(runtime.build_snapshot(&bad, None, policy.clone(), window, cx).is_err());
        }).unwrap();
        OBSERVED.with(|events| {
            let events = events.borrow();
            let good_render = events.iter().position(|event| *event == Observed::Render(10, true)).unwrap();
            let bad_render = events.iter().position(|event| *event == Observed::Render(20, false)).unwrap();
            for stage in [HostFunctionStage::Arguments, HostFunctionStage::Native, HostFunctionStage::Result] {
                assert!(events.contains(&Observed::Host(10, 1, stage, 2)), "{events:?}");
                let sample = events.iter().position(|event| *event == Observed::Host(10, 1, stage, 2)).unwrap();
                assert!(good_render < sample, "host aggregate was emitted before the render timer ended");
            }
            assert!(events.contains(&Observed::Render(10, true)));
            assert!(events.contains(&Observed::Host(20, 2, HostFunctionStage::Arguments, 1)));
            let bad_sample = events.iter().position(|event| *event == Observed::Host(20, 2, HostFunctionStage::Arguments, 1)).unwrap();
            assert!(bad_render < bad_sample, "failed renders must also end before host aggregate emission");
            assert!(!events.iter().any(|event| matches!(event, Observed::Host(20, 2, HostFunctionStage::Native | HostFunctionStage::Result, _))));
            assert!(events.contains(&Observed::Render(20, false)));
        });
    }
}
