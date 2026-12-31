"""Run with python -m unittest discover -s scripts -p test_bench.py."""

from contextlib import ExitStack
import io
import json
import os
import sys
import time
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import bench


class BenchmarkTest(unittest.TestCase):
    def test_windows_desktop_qualification_requires_active_unlocked_matching_user_desktop(self):
        cases = [
            ((1, 1, 0, 1, "WinSta0", "Default", "default"), "qualified"),
            ((0, 1, 0, 1, "WinSta0", "Default", "Default"), "unqualified"),
            ((2, 1, 0, 1, "WinSta0", "Default", "Default"), "unqualified"),
            ((1, 1, 4, 1, "WinSta0", "Default", "Default"), "unqualified"),
            ((1, 1, 0, 0, "WinSta0", "Default", None), "unqualified"),
            ((1, 1, 0, 1, "WinSta0", "Default", "Winlogon"), "unqualified"),
            ((1, 1, 0, 1, "WinSta0", "Winlogon", "Winlogon"), "unqualified"),
            ((1, 1, 0, 1, "Service-0", "Default", "Default"), "unqualified"),
            ((1, None, 0, 1, "WinSta0", "Default", "Default"), "unverified"),
            ((1, 1, None, 1, "WinSta0", "Default", "Default"), "unverified"),
            ((1, 1, 0, -1, "WinSta0", "Default", "Default"), "unverified"),
            ((1, 1, 0, 1, "WinSta0", "Default", None), "unverified"),
        ]
        for observed, expected in cases:
            with self.subTest(observed=observed):
                self.assertEqual(bench.classify_windows_desktop(*observed)["status"], expected)

    def test_elapsed_per_draw_uses_unrounded_draw_totals(self):
        with tempfile.TemporaryDirectory(prefix="herdr-bench-test-") as root:
            with open(os.path.join(root, "frames.jsonl"), "w") as f:
                f.write('{"window":100,"frame_ms":800}\n')
                f.write('{"window":1,"frame_ms":0.02}\n')
            with patch.object(bench, "ROOT", root):
                result = bench.frames_since(1)
        self.assertEqual(result["window"], 1)
        self.assertEqual(result["render_to_paint_ms"], 0.02)

    def test_aggregate_rows_ignore_native_events_and_metrics(self):
        with tempfile.TemporaryDirectory() as root:
            with open(os.path.join(root, "frames.jsonl"), "w") as f:
                f.write('{"window":2,"frame_ms":4}\n')
                f.write('{"type":"event","stage":"window_cpu_paint","duration_us":100}\n')
                f.write('{"type":"metric","stage":"js_render_interval_total","duration_us":7,"count":1}\n')
                f.write('{"type":"capability","stage":"gpu_presentation_not_measured","duration_us":0}\n')
                f.write('{"type":"clock","stage":"monotonic_wall_anchor","duration_us":0}\n')
                f.write('{"type":"fingerprint","stage":"window_render_configuration","duration_us":0}\n')
                f.write('{"type":"metadata","stage":"script_view_label","duration_us":0}\n')
                f.write('{"window":4,"frame_ms":8}\n')
            with patch.object(bench, "ROOT", root):
                result = bench.frames_since(0)
        self.assertEqual(result["window"], 3)
        self.assertEqual(result["render_to_paint_ms"], 2)

    def test_latency_distribution_counts_and_threshold(self):
        empty = bench.distribution([])
        self.assertEqual(empty["n"], 0)
        self.assertIsNone(empty["p99"])
        result = bench.distribution([100000, 100, 50000, 0])
        self.assertEqual(result["n"], 4)
        self.assertEqual(result["unit"], "us")
        self.assertEqual(result["p50"], 25050)
        self.assertEqual(result["p95"], 92500)
        self.assertEqual(result["p99"], 98500)
        self.assertEqual(result["max"], 100000)
        self.assertEqual(result["long_stall_count"], 2)

    def test_event_reader_skips_aggregates_and_incomplete_tail(self):
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "frames.jsonl")
            with open(path, "wb") as f:
                f.write(b'{"window":2}\n')
            offset = bench.complete_offset(path)
            with open(path, "ab") as f:
                f.write(b'{"type":"event","stage":"x","duration_us":42}\n')
                f.write(b'{"type":"event","stage":')
            self.assertEqual([r["stage"] for r in bench.read_events(path, offset)], ["x"])
            self.assertGreater(bench.complete_offset(path), offset)
            with open(path, "ab") as f:
                f.write(b'"y","duration_us":8}\n')
            self.assertEqual([r["stage"] for r in bench.read_events(path, offset)], ["x", "y"])

    def test_snapshot_excludes_later_events_but_keeps_prior_labels_and_capabilities(self):
        label = {"type": "metadata", "stage": "script_view_label", "window_id": 7, "view_id": 42,
                 "data": {"label": "rowan-spaces"}}
        terminal_label = {"type": "metadata", "stage": "terminal_label", "window_id": 7,
                          "terminal_view_id": 42, "data": {"label": "fixture"}}
        host_label = {"type": "metadata", "stage": "host_function_label", "window_id": 7,
                      "data": {"host_function_id": 3, "label": "core.list"}}
        capability = {"type": "capability", "stage": bench.FRESH_INPUT_PAINT_CAPABILITY, "window_id": 7}
        render = {"type": "event", "stage": "script_view_render", "window_id": 7, "view_id": 42,
                  "duration_us": 1234, "timestamp_us": 10}
        host = {"type": "event", "stage": "host_function_native", "window_id": 7, "view_id": 42,
                "duration_us": 33, "count": 1, "data": {"host_function_id": 3}}
        paint = {"type": "event", "stage": "terminal_cpu_paint_after_data", "window_id": 7,
                 "terminal_view_id": 42, "interaction_id": 1, "input_kind": "paste", "duration_us": 90}

        def write_rows(f, rows):
            for row in rows:
                f.write((json.dumps(row) + "\n").encode("utf-8"))

        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "frames.jsonl")
            self.assertEqual(bench.complete_offset(path), 0)
            self.assertEqual(bench.read_events(path, 0), [])
            with open(path, "wb") as f:
                write_rows(f, [label, terminal_label, host_label, capability, dict(render, duration_us=999999)])
            start = bench.complete_offset(path)
            with open(path, "ab") as f:
                write_rows(f, [render, host, paint, dict(paint, window_id=9)])
                f.write(b'{"type":"event","stage":"script_view_render","window_id":7,')
            end = bench.complete_offset(path)
            with open(path, "ab") as f:
                f.write(b'"view_id":42,"duration_us":90000}\n')
                write_rows(f, [dict(label, data={"label": "late-conflicting-label"}),
                               dict(capability, window_id=9)])
            summary = bench.summarize_events(bench.read_events(path, start, end))

        view = summary["script_views"][0]
        self.assertEqual((view["label"], view["n"], view["p50"]), ("rowan-spaces", 1, 1234))
        self.assertEqual((summary["host_functions"][0]["label"], summary["host_functions"][0]["view_label"]),
                         ("core.list", "rowan-spaces"))
        cohorts = {cohort["window_id"]: cohort for cohort in summary["input_cohorts"]}
        self.assertEqual(cohorts[7]["terminal_address"], "fixture")
        self.assertEqual(cohorts[7]["completed_focus_cohort"]["paint_freshness"], "fresh_vt_update_required")
        self.assertEqual(cohorts[9]["completed_focus_cohort"]["paint_freshness"], "unverified")

    def test_fresh_input_paint_capability_survives_phase_offset_without_old_samples(self):
        marker = {"type": "capability", "stage": "terminal_input_cpu_paint_requires_fresh_vt",
                  "window_id": 7, "duration_us": 0, "count": 0}
        common = {"type": "event", "window_id": 7, "terminal_view_id": 42, "interaction_id": 1,
                  "input_kind": "paste"}
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "frames.jsonl")
            with open(path, "w") as f:
                f.write(json.dumps(marker) + "\n")
                f.write(json.dumps(dict(marker, window_id=None)) + "\n")
                f.write(json.dumps({"type": "capability", "stage": "other_capability", "window_id": 7}) + "\n")
                f.write(json.dumps(dict(common, stage="terminal_cpu_paint_after_data",
                                        duration_us=999999, timestamp_us=1)) + "\n")
            offset = bench.complete_offset(path)
            with open(path, "a") as f:
                for window in (7, 9, None):
                    for event in [
                        dict(common, window_id=window, stage="terminal_paste_dispatch", duration_us=0, timestamp_us=10),
                        dict(common, window_id=window, stage="terminal_input_enqueue_attempted", duration_us=10, timestamp_us=20),
                        dict(common, window_id=window, stage="terminal_cpu_paint_after_data", duration_us=90, timestamp_us=100),
                    ]:
                        f.write(json.dumps(event) + "\n")
            events = bench.read_events(path, offset)
        guarded = bench.summarize_events(events)
        freshness = guarded["input_paint_freshness"]
        statuses = {item["window_id"]: item["status"] for item in freshness["by_window"]}
        self.assertEqual(statuses, {7: "fresh_vt_update_required", 9: "unverified", None: "unverified"})
        self.assertEqual(freshness["unattributed_capability_events"], 1)
        cohorts = {cohort["window_id"]: cohort for cohort in guarded["input_cohorts"]}
        self.assertEqual(cohorts[7]["completed_focus_cohort"]["paint_freshness"], "fresh_vt_update_required")
        self.assertEqual(cohorts[9]["completed_focus_cohort"]["paint_freshness"], "unverified")
        self.assertEqual(cohorts[None]["completed_focus_cohort"]["paint_freshness"], "unverified")
        paint = next(stage for stage in cohorts[7]["stages"] if stage["stage"] == "terminal_cpu_paint_after_data")
        self.assertEqual((paint["n"], paint["p50"]), (1, 90))
        self.assertFalse(any(stage["stage"] == marker["stage"] for stage in guarded["stages"]))
        self.assertTrue(any(event.get("stage") == "other_capability" for event in events))
        legacy = bench.summarize_events([event for event in events if event.get("type") != "capability"])
        self.assertEqual(legacy["input_paint_freshness"]["default"], "unverified")
        self.assertTrue(all(item["status"] == "unverified" for item in legacy["input_paint_freshness"]["by_window"]))
        self.assertTrue(all(cohort["completed_focus_cohort"]["paint_freshness"] == "unverified"
                            for cohort in legacy["input_cohorts"]))

    def test_paste_focus_end_without_observed_enqueue_is_retained_as_censored(self):
        common = {"type": "event", "window_id": 7, "terminal_view_id": 42,
                  "interaction_id": 1, "input_kind": "paste"}
        events = [dict(common, stage="terminal_paste_dispatch", timestamp_us=10, duration_us=0),
                  dict(common, stage="terminal_tracking_ended_focus_change", timestamp_us=80010, duration_us=80000)]
        cohort = bench.summarize_events(events)["input_cohorts"][0]
        self.assertEqual(cohort["coverage"]["enqueue_attempted"]["linked_interactions"], 0)
        self.assertEqual(cohort["coverage"]["focus_change_ended_without_enqueue_observed"], 1)
        self.assertEqual(cohort["completed_focus_cohort"]["interactions"], 0)
        ended = next(stage for stage in cohort["stages"] if stage["stage"] == "terminal_tracking_ended_focus_change")
        self.assertEqual((ended["outcome"], ended["long_stall_count"]), ("tracking_ended_focus_change", 1))

    def test_script_views_use_prefix_labels_and_never_merge_view_ids(self):
        def label(window, view, name):
            return {"type": "metadata", "stage": "script_view_label", "window_id": window,
                    "view_id": view, "duration_us": 0, "timestamp_us": 1, "data": {"label": name}}
        def render(window, view, duration):
            return {"type": "event", "stage": "script_view_render", "window_id": window,
                    "view_id": view, "interaction_id": None, "duration_us": duration, "timestamp_us": 20}
        def write_rows(f, rows):
            for row in rows:
                f.write((json.dumps(row) + "\n").encode())
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "frames.jsonl")
            with open(path, "wb") as f:
                write_rows(f, [label(7, 42, "rowan-spaces"), label(7, 43, "rowan-agents"),
                               label(9, 42, "other-window"), render(7, 42, 999999)])
            offset = bench.complete_offset(path)
            with open(path, "ab") as f:
                write_rows(f, [render(7, 42, 1000), render(7, 42, 80000), render(7, 43, 8000),
                               render(9, 42, 3000), label(7, 44, "late-label"), render(7, 44, 4000),
                               render(7, 45, 7000), label(None, 42, "not-attributed"),
                               render(None, 42, 9000),
                               {"type": "event", "stage": "script_view_render", "window_id": 7,
                                "duration_us": 2, "timestamp_us": 20}])
            events = bench.read_events(path, offset)
        summary = bench.summarize_events(events)
        views = {(view["window_id"], view["view_id"]): view for view in summary["script_views"]}
        spaces = views[(7, 42)]
        self.assertEqual(spaces["label"], "rowan-spaces")
        self.assertEqual(spaces["n"], 2)
        self.assertEqual((spaces["p50"], spaces["p95"], spaces["p99"], spaces["max"]),
                         (40500, 76050, 79210, 80000))
        self.assertEqual(spaces["long_stall_count"], 1)
        self.assertEqual(spaces["total_duration_us"], 81000)
        self.assertEqual(spaces["unit"], "us")
        self.assertIn("wall", spaces["time_basis"])
        self.assertEqual((views[(7, 43)]["label"], views[(7, 43)]["n"]), ("rowan-agents", 1))
        self.assertEqual(views[(9, 42)]["label"], "other-window")
        self.assertEqual(views[(7, 44)]["label"], "late-label")
        self.assertIsNone(views[(7, 45)]["label"])
        self.assertIsNone(views[(None, 42)]["label"])
        self.assertEqual(summary["script_views_unkeyed_samples"], 1)
        generic = [row for row in summary["stages"]
                   if row["stage"] == "script_view_render" and row["window_id"] == 7]
        self.assertEqual(generic[0]["n"], 6)
        self.assertFalse(any(row["stage"] == "script_view_label" for row in summary["stages"]))

    def test_view_activity_uses_only_direct_boolean_state(self):
        common = {"type": "event", "stage": "script_view_render", "window_id": 7, "view_id": 42}
        events = [dict(common, duration_us=10, window_active=True),
                  dict(common, duration_us=20, window_active=False),
                  dict(common, duration_us=30), dict(common, duration_us=40, window_active=1)]
        view = bench.summarize_events(events)["script_views"][0]
        self.assertEqual(view["n"], 4)
        self.assertEqual(view["by_activity"]["gpui_active"]["p50"], 10)
        self.assertEqual(view["by_activity"]["gpui_inactive"]["p50"], 20)
        self.assertEqual(view["by_activity"]["unknown"]["p50"], 35)
        self.assertEqual(set(view["by_activity"]), {"gpui_active", "gpui_inactive", "unknown"})

    def test_host_activity_uses_only_its_own_boolean_and_never_borrows_view_activity(self):
        view = {"type": "event", "stage": "script_view_render", "window_id": 7, "view_id": 42,
                "duration_us": 1, "window_active": True}
        common = {"type": "event", "stage": "host_function_native", "window_id": 7, "view_id": 42,
                  "data": {"host_function_id": 3}}
        events = [view, dict(common, duration_us=10, count=2, window_active=True),
                  dict(common, duration_us=20, count=3, window_active=False),
                  dict(common, duration_us=30, count=4),
                  dict(common, duration_us=40, window_active=1),
                  dict(common, duration_us=50, count=5, window_active="true")]
        summary = bench.summarize_events(events)
        stage = summary["host_functions"][0]["stages"][0]
        activity = stage["by_activity"]
        self.assertEqual(set(activity), {"gpui_active", "gpui_inactive", "unknown"})
        self.assertEqual((activity["gpui_active"]["n"], activity["gpui_active"]["p50"],
                          activity["gpui_active"]["calls_observed"]), (1, 10, 2))
        self.assertEqual((activity["gpui_inactive"]["n"], activity["gpui_inactive"]["p50"],
                          activity["gpui_inactive"]["calls_observed"]), (1, 20, 3))
        self.assertEqual((activity["unknown"]["n"], activity["unknown"]["p50"],
                          activity["unknown"]["calls_observed"], activity["unknown"]["samples_without_call_count"]),
                         (3, 40, 9, 1))
        self.assertEqual(stage["n"], 5)

    def test_script_view_render_result_distinguishes_success_error_and_legacy_unknown(self):
        common = {"type": "event", "stage": "script_view_render", "window_id": 7, "view_id": 42}
        events = [
            dict(common, timestamp_us=10, duration_us=100, data={"success": True}),
            dict(common, timestamp_us=20, duration_us=300, data={"success": True}),
            dict(common, timestamp_us=30, duration_us=80000, data={"success": False}),
            dict(common, timestamp_us=40, duration_us=45),
            dict(common, timestamp_us=50, duration_us=47, data={"success": "true"}),
        ]
        summary = bench.summarize_events(events)
        view = summary["script_views"][0]
        self.assertEqual(view["n"], 5)
        self.assertEqual(view["total_duration_us"], 80492)
        success, error, unknown = (view["by_outcome"][key] for key in ("success", "error", "unknown"))
        self.assertEqual((success["n"], success["p50"], success["p95"], success["p99"], success["max"]),
                         (2, 200, 290, 298, 300))
        self.assertEqual((success["native_timestamp_first_us"], success["native_timestamp_last_us"]), (10, 20))
        self.assertEqual((error["n"], error["p50"], error["long_stall_count"]), (1, 80000, 1))
        self.assertEqual(error["long_stalls"][0]["timestamp_us"], 30)
        self.assertEqual((unknown["n"], unknown["p50"]), (2, 46))
        self.assertIn("all outcomes", view["outcome_basis"])
        self.assertEqual(next(stage["n"] for stage in summary["stages"] if stage["stage"] == "script_view_render"), 5)

    def test_host_functions_use_prefix_labels_per_window_view_and_render_stage(self):
        def label(window, host_id, name):
            return {"type": "metadata", "stage": "host_function_label", "window_id": window,
                    "data": {"host_function_id": host_id, "label": name}}
        def sample(window, view, host_id, stage, duration, timestamp, count=None):
            row = {"type": "event", "stage": stage, "window_id": window, "view_id": view,
                   "duration_us": duration, "timestamp_us": timestamp, "data": {"host_function_id": host_id}}
            if count is not None:
                row["count"] = count
            return row
        def write_rows(f, rows):
            for row in rows:
                f.write((json.dumps(row) + "\n").encode())
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "frames.jsonl")
            with open(path, "wb") as f:
                write_rows(f, [
                    {"type": "metadata", "stage": "script_view_label", "window_id": 7,
                     "view_id": 42, "data": {"label": "rowan-agents"}},
                    label(7, 1, "core.list"), label(9, 1, "other.list"),
                    sample(7, 42, 1, "host_function_arguments", 999999, 1, 99),
                ])
            offset = bench.complete_offset(path)
            with open(path, "ab") as f:
                write_rows(f, [
                    sample(7, 42, 1, "host_function_arguments", 10, 20, 3),
                    sample(7, 42, 1, "host_function_arguments", 30, 21, 2),
                    sample(7, 42, 1, "host_function_native", 90000, 25, 2),
                    sample(7, 42, 1, "host_function_result", 11, 26, 1),
                    sample(7, 42, 1, "host_function_result", 15, 27),
                    sample(7, 43, 1, "host_function_native", 7, 28, 1),
                    sample(9, 42, 1, "host_function_native", 13, 29, 1),
                    label(7, 2, "late.label"),
                    sample(7, 42, 2, "host_function_native", 19, 30, 1),
                    label(7, 3, "first"), label(7, 3, "second"),
                    sample(7, 42, 3, "host_function_native", 17, 31, 1),
                    sample(7, 42, 4, "host_function_native", 23, 32, 1),
                    sample(None, 42, 1, "host_function_native", 29, 33, 1),
                    sample(7, 42, None, "host_function_native", 31, 34, 1),
                ])
            events = bench.read_events(path, offset)
        summary = bench.summarize_events(events)
        hosts = {(item["window_id"], item["view_id"], item["host_function_id"]): item
                 for item in summary["host_functions"]}
        host = hosts[(7, 42, 1)]
        self.assertEqual((host["label"], host["attribution"], host["view_label"]),
                         ("core.list", "resolved", "rowan-agents"))
        stages = {stage["stage"]: stage for stage in host["stages"]}
        arguments = stages["host_function_arguments"]
        self.assertEqual((arguments["n"], arguments["p50"], arguments["p95"], arguments["p99"], arguments["max"]),
                         (2, 20, 29, 29.8, 30))
        self.assertEqual((arguments["calls_observed"], arguments["total_duration_us"]), (5, 40))
        self.assertEqual((arguments["native_timestamp_first_us"], arguments["native_timestamp_last_us"]), (20, 21))
        native = stages["host_function_native"]
        self.assertEqual((native["n"], native["total_duration_us"], native["long_stall_count"]), (1, 90000, 1))
        self.assertEqual(native["long_stalls"][0]["count"], 2)
        result = stages["host_function_result"]
        self.assertEqual((result["n"], result["calls_observed"], result["samples_without_call_count"]), (2, 1, 1))
        self.assertIn("not per-call", host["time_basis"])
        self.assertIn("must not be added", host["time_basis"])
        self.assertEqual(hosts[(7, 43, 1)]["label"], "core.list")
        self.assertEqual(hosts[(9, 42, 1)]["label"], "other.list")
        self.assertEqual(hosts[(7, 42, 2)]["label"], "late.label")
        self.assertEqual((hosts[(7, 42, 3)]["label"], hosts[(7, 42, 3)]["attribution"]),
                         (None, "conflicting_labels"))
        self.assertEqual((hosts[(7, 42, 4)]["label"], hosts[(7, 42, 4)]["attribution"]),
                         (None, "label_unavailable"))
        self.assertEqual((hosts[(None, 42, 1)]["label"], hosts[(None, 42, 1)]["attribution"]),
                         (None, "unattributed_window"))
        self.assertEqual(summary["host_functions_unkeyed_samples"], 1)
        self.assertFalse(any(stage["stage"] == "host_function_label" for stage in summary["stages"]))

    def test_conflicting_view_labels_are_not_guessed(self):
        events = [
            {"type": "metadata", "stage": "script_view_label", "window_id": 1, "view_id": 9,
             "data": {"label": "first"}},
            {"type": "metadata", "stage": "script_view_label", "window_id": 1, "view_id": 9,
             "data": {"label": "second"}},
            {"type": "event", "stage": "script_view_render", "window_id": 1, "view_id": 9,
             "duration_us": 120, "timestamp_us": 10},
        ]
        view = bench.summarize_events(events)["script_views"][0]
        self.assertIsNone(view["label"])
        self.assertEqual(view["attribution"], "conflicting_labels")
        self.assertEqual(view["n"], 1)

    def test_aggregate_events_report_per_view_without_altering_legacy_rows(self):
        label = {"type": "metadata", "stage": "script_view_label", "window_id": 7, "view_id": 42,
                 "duration_us": 0, "timestamp_us": 1, "data": {"label": "rowan-spaces"}}
        event = {"type": "event", "stage": "script_view_render", "window_id": 7, "view_id": 42,
                 "interaction_id": None, "duration_us": 1234, "timestamp_us": 10}
        host_label = {"type": "metadata", "stage": "host_function_label", "window_id": 7,
                      "data": {"host_function_id": 3, "label": "core.list"}}
        host_event = {"type": "event", "stage": "host_function_native", "window_id": 7, "view_id": 42,
                      "duration_us": 100, "timestamp_us": 11, "count": 4, "data": {"host_function_id": 3}}
        sleeps = []
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "frames.jsonl")
            with open(path, "w") as f:
                f.write(json.dumps(label) + "\n")
                f.write(json.dumps(host_label) + "\n")
                f.write('{"window":9,"frame_ms":9}\n')
            def sleep(seconds):
                sleeps.append(seconds)
                if len(sleeps) == 2:
                    with open(path, "a") as f:
                        f.write(json.dumps(event) + "\n")
                        f.write(json.dumps(host_event) + "\n")
                        f.write('{"window":1,"frame_ms":2}\n')
            with patch.object(bench, "ROOT", root), patch.object(bench, "ONLY", None), \
                 patch.object(bench, "EVENTS", True), patch.object(bench, "core_pids", return_value=(None, [])), \
                 patch.object(bench, "cpu_seconds", side_effect=[1.0, 2.0]), \
                 patch.object(bench, "rusage", return_value=None), \
                 patch.object(bench, "rss_mb", return_value=9), \
                 patch.object(bench, "window_state", return_value={"visibility": "visible"}), \
                 patch.object(bench.sys, "platform", "linux"), \
                 patch.object(bench.time, "monotonic", side_effect=[100.0, 101.0]), \
                 patch.object(bench.time, "sleep", side_effect=sleep):
                row = bench.measure("spinners", 123, 1, False)
                self.assertEqual(row["event_end_offset"], os.path.getsize(path))
                self.assertGreater(row["event_end_offset"], row["event_offset"])
        self.assertEqual(row["window"], 1)
        self.assertEqual(row["render_to_paint_ms"], 2)
        view = row["native"]["script_views"][0]
        self.assertEqual((view["label"], view["n"], view["p50"]), ("rowan-spaces", 1, 1234))
        self.assertEqual(view["by_outcome"]["unknown"]["n"], 1)
        host = row["native"]["host_functions"][0]
        self.assertEqual((host["label"], host["view_label"]), ("core.list", "rowan-spaces"))
        self.assertEqual((host["stages"][0]["n"], host["stages"][0]["calls_observed"]), (1, 4))
        self.assertEqual(row["event_file"], "frames.jsonl")
        self.assertIn("preceding view labels", row["event_scope"])

    def test_event_summaries_keep_origins_and_missing_samples_separate(self):
        def event(stage, interaction, duration=0, window=1, **extra):
            return dict(type="event", stage=stage, interaction_id=interaction, window_id=window,
                        timestamp_us=100, duration_us=duration, **extra)
        events = [
            event("gpui_keystroke_intercept", 1),
            event("terminal_input_enqueue_attempted", 1, 10),
            event("terminal_first_data_ingested_after_input", 1, 30),
            event("terminal_cpu_paint_after_data", 1, 60000),
            event("terminal_key_dispatch_unlinked", 2),
            event("terminal_input_enqueue_attempted", 2, 20),
            event("event_samples_dropped", None, count=3),
            event("js_render_interval_total", None, duration=80, count=4),
            event("terminal_cpu_paint_after_data", None, 15, window=None),
            {"type": "capability", "stage": "gpu_presentation_not_measured", "duration_us": 0},
            {"type": "clock", "stage": "monotonic_wall_anchor", "duration_us": 0},
            {"type": "fingerprint", "stage": "window_render_configuration", "duration_us": 0},
        ]
        result = bench.summarize_events(events)
        self.assertEqual(result["dropped_events"], 3)
        self.assertEqual(result["interval_totals"]["js_render_interval_total"], {"count": 4, "duration_us": 80})
        self.assertEqual(result["input_coverage"]["attempted_enqueue_interactions_observed"], 2)
        self.assertEqual(result["input_coverage"]["attempts_without_first_data_in_scope"], 1)
        self.assertEqual(result["input_coverage"]["attempts_without_cpu_paint_in_scope"], 1)
        stages = {(s["stage"], s["window_id"], s["origin"]): s for s in result["stages"]}
        paint = stages[("terminal_cpu_paint_after_data", 1, "GPUI key ingress")]
        self.assertEqual(paint["p99"], 60000)
        self.assertEqual(paint["long_stall_count"], 1)
        self.assertEqual(paint["long_stalls"][0]["interaction_id"], 1)
        self.assertIn(("terminal_cpu_paint_after_data", None, "unattributed"), stages)
        self.assertIn(("terminal_input_enqueue_attempted", 1, "unlinked terminal key callback"), stages)
        self.assertNotIn(("gpu_presentation_not_measured", None, "unattributed"), stages)
        self.assertEqual(result["gpu_presentation"], "not measured")

    def test_input_cohorts_join_prefix_labels_and_separate_censored_outcomes(self):
        def label(window, view, address):
            return {"type": "metadata", "stage": "terminal_label", "window_id": window,
                    "terminal_view_id": view, "data": {"label": address}, "duration_us": 0}
        def event(stage, interaction, kind=None, view=None, duration=0, window=7):
            result = {"type": "event", "stage": stage, "window_id": window,
                      "interaction_id": interaction, "duration_us": duration, "timestamp_us": 500}
            if kind is not None:
                result["input_kind"] = kind
            if view is not None:
                result["terminal_view_id"] = view
            return result
        def write_rows(f, rows):
            for row in rows:
                f.write((json.dumps(row) + "\n").encode())
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "frames.jsonl")
            with open(path, "wb") as f:
                write_rows(f, [label(7, 101, "t1"), label(9, 101, "other/t1"),
                               event("terminal_input_enqueue_attempted", 999, "text", 101)])
            offset = bench.complete_offset(path)
            with open(path, "ab") as f:
                write_rows(f, [
                    event("gpui_keystroke_intercept", 1, "text"),
                    event("terminal_key_dispatch", 1, "text", 101, 100),
                    event("terminal_input_enqueue_attempted", 1, "text", 101, 200),
                    event("terminal_first_data_ingested_after_input", 1, "text", 101, 1000),
                    event("terminal_cpu_paint_after_data", 1, "text", 101, 2000),
                    event("gpui_keystroke_intercept", 2, "text"),
                    event("terminal_key_dispatch", 2, "text", 101, 100),
                    event("terminal_input_enqueue_attempted", 2, "text", 101, 200),
                    event("terminal_first_data_ingested_after_input", 2, "text", 101, 80000),
                    event("terminal_tracking_ended_focus_change", 2, "text", 101, 200000),
                    event("terminal_key_dispatch_unlinked", 3, "edit", 101, 10),
                    event("terminal_input_enqueue_attempted", 3, "edit", 101, 20),
                    event("terminal_tracking_ended_view_dropped", 3, "edit", 101, 120000),
                    event("terminal_key_dispatch_unlinked", 4, "submit", 101, 10),
                    event("terminal_input_enqueue_attempted", 4, "submit", 101, 20),
                    event("terminal_input_cancelled_on_disconnect", 4, "submit", 101, 60000),
                    event("terminal_input_enqueue_attempted", 5, "navigation", 101, 10),
                    event("terminal_input_enqueue_attempted", 6, "control", 101, 10),
                    event("terminal_input_sample_evicted", 6, "control", 101, 70000),
                    label(7, 102, "remote/t8"),
                    event("terminal_text_commit_dispatch", 7, "ime_commit", 102, 0),
                    event("terminal_input_enqueue_attempted", 7, "ime_commit", 102, 10),
                    event("terminal_paint_sample_evicted", 7, "ime_commit", 102, 90000),
                    event("gpui_keystroke_intercept", 8),
                    event("terminal_key_dispatch", 8, duration=10),
                    event("terminal_input_enqueue_attempted", 8, duration=20),
                    event("gpui_keystroke_intercept", 9, "text"),
                    event("terminal_input_enqueue_attempted", 10, "text", 101, 10, window=9),
                    event("terminal_input_enqueue_attempted", None, "text", 101, 10),
                    event("terminal_input_not_enqueued", 11, "text", 101, 300),
                ])
            events = bench.read_events(path, offset)
        summary = bench.summarize_events(events)
        cohorts = {(c["window_id"], c["terminal_view_id"], c["input_kind"]): c
                   for c in summary["input_cohorts"]}
        text = cohorts[(7, 101, "text")]
        self.assertEqual(text["terminal_address"], "t1")
        self.assertEqual(text["coverage"]["enqueue_attempted"]["events"], 3)
        self.assertEqual(text["coverage"]["enqueue_attempted"]["without_interaction_id"], 1)
        self.assertEqual(text["coverage"]["focus_change_tracking_ended"]["linked_interactions"], 1)
        self.assertEqual(text["coverage"]["not_enqueued"]["linked_interactions"], 1)
        self.assertEqual(text["coverage"]["attempts_with_next_data_observed"], 2)
        self.assertEqual(text["coverage"]["attempts_with_next_data_without_tracking_end"], 1)
        self.assertEqual(text["coverage"]["attempts_with_cpu_paint_without_tracking_end"], 1)
        self.assertEqual(text["coverage"]["unresolved_attempt_interactions"], 0)
        self.assertIn("coalesce", text["coverage"]["note"])
        self.assertEqual(text["all_observed_next_data"]["n"], 2)
        self.assertEqual(text["all_observed_next_data"]["long_stalls"][0]["interaction_id"], 2)
        completed = text["completed_focus_cohort"]
        self.assertEqual(completed["interactions"], 1)
        self.assertEqual((completed["next_data"]["n"], completed["next_data"]["p50"]), (1, 1000))
        self.assertEqual(completed["cpu_paint_by_origin"][0]["p50"], 2000)
        self.assertIn("coalesce", completed["condition"])
        self.assertIn("not guaranteed echo", completed["condition"])
        data = {(s["stage"], s["outcome"]): s for s in text["stages"]}
        self.assertEqual(data[("terminal_input_not_enqueued", "input_not_enqueued")]["n"], 1)
        self.assertEqual(data[("terminal_first_data_ingested_after_input", "cpu_paint_observed")]["p50"], 1000)
        self.assertEqual(data[("terminal_first_data_ingested_after_input", "tracking_ended_focus_change")]["p50"], 80000)
        self.assertEqual(data[("terminal_tracking_ended_focus_change", "tracking_ended_focus_change")]["long_stalls"][0]["interaction_id"], 2)
        self.assertEqual(data[("terminal_first_data_ingested_after_input", "tracking_ended_focus_change")]["origin"], "input_enqueue_attempted")
        self.assertIn("not guaranteed echo", data[("terminal_first_data_ingested_after_input", "tracking_ended_focus_change")]["meaning"])
        self.assertIn("not GPU presentation", data[("terminal_cpu_paint_after_data", "cpu_paint_observed")]["meaning"])
        self.assertIn("does not mean the pane is hidden", data[("terminal_tracking_ended_focus_change", "tracking_ended_focus_change")]["meaning"])
        self.assertEqual(cohorts[(7, 101, "edit")]["coverage"]["view_dropped_tracking_ended"]["events"], 1)
        self.assertEqual(cohorts[(7, 101, "submit")]["coverage"]["cancelled_on_disconnect"]["events"], 1)
        self.assertEqual(cohorts[(7, 101, "navigation")]["coverage"]["unresolved_attempt_interaction_ids"], [5])
        self.assertEqual(cohorts[(7, 101, "control")]["coverage"]["input_sample_evicted"]["events"], 1)
        self.assertEqual(cohorts[(7, 102, "ime_commit")]["terminal_address"], "remote/t8")
        self.assertEqual(cohorts[(7, 102, "ime_commit")]["coverage"]["paint_sample_evicted"]["events"], 1)
        self.assertIn((7, None, "unknown"), cohorts)
        self.assertEqual(cohorts[(9, 101, "text")]["terminal_address"], "other/t1")
        self.assertEqual(summary["input_cohort_unassigned_intercepts"]["events"], 1)
        self.assertNotIn(999, text["coverage"]["unresolved_attempt_interaction_ids"])
        self.assertIn("not necessarily terminal input", summary["input_cohort_unassigned_intercepts"]["note"])

    def test_gesture_state_paint_pairs_versions_and_preserves_censored_samples(self):
        def label(window, terminal):
            return {"type": "metadata", "stage": "terminal_label", "window_id": window,
                    "terminal_view_id": 101, "data": {"label": terminal}}
        def event(stage, interaction, timestamp, duration=0, data=None, window=7, view=101):
            return {"type": "event", "stage": stage, "window_id": window, "terminal_view_id": view,
                    "interaction_id": interaction, "input_kind": "scroll", "timestamp_us": timestamp,
                    "duration_us": duration, "data": data or {}}
        def update(interaction, timestamp, version):
            return event("terminal_gesture_state_updated", interaction, timestamp, data={"state_version": version})
        def paint(interaction, timestamp, version, captured, coalesced, duration):
            return event("terminal_gesture_cpu_paint", interaction, timestamp, duration,
                         {"state_version": version, "painted_state_version": captured, "coalesced": coalesced})
        def write_rows(f, rows):
            for row in rows:
                f.write((json.dumps(row) + "\n").encode())
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "frames.jsonl")
            with open(path, "wb") as f:
                write_rows(f, [label(7, "t1"), label(9, "other/t1"),
                               event("terminal_gesture_cpu_paint", 100, 5, 999999)])
            offset = bench.complete_offset(path)
            with open(path, "ab") as f:
                write_rows(f, [
                    event("terminal_scroll_dispatch", 1, 100), update(1, 110, 3), paint(1, 200, 3, 3, False, 100),
                    event("terminal_scroll_dispatch", 2, 290), update(2, 300, 4), paint(2, 80400, 4, 5, True, 80110),
                    event("terminal_scroll_dispatch", 3, 400), event("terminal_gesture_noop", 3, 410),
                    event("terminal_scroll_dispatch", 4, 500), event("terminal_gesture_state_unknown", 4, 510),
                    event("terminal_scroll_dispatch", 5, 600), update(5, 610, 6),
                    event("terminal_gesture_sample_evicted", 5, 620),
                    event("terminal_scroll_dispatch", 6, 700),
                    paint(7, 800, 7, 7, False, 70),
                    update(8, 810, 8), paint(8, 900, 9, 9, False, 90),
                    event("terminal_scroll_dispatch", 9, 910), update(9, 920, 10),
                    paint(9, 1000, 10, 10, False, 90), event("terminal_gesture_cancelled_on_disconnect", 9, 1010),
                    event("terminal_gesture_cpu_paint", 1, 1100, 80, window=9),
                ])
            events = bench.read_events(path, offset)
        summary = bench.summarize_events(events)
        cohorts = {(cohort["window_id"], cohort["terminal_view_id"], cohort["input_kind"]): cohort
                   for cohort in summary["gesture_cohorts"]}
        scroll = cohorts[(7, 101, "scroll")]
        self.assertEqual((scroll["terminal_address"], scroll["address_attribution"]), ("t1", "resolved"))
        self.assertEqual(cohorts[(9, 101, "scroll")]["terminal_address"], "other/t1")
        pairs = scroll["state_update_to_terminal_cpu_paint"]
        self.assertEqual((pairs["matching_tracked_state_version"]["n"], pairs["matching_tracked_state_version"]["p50"]), (1, 90))
        self.assertEqual((pairs["newer_tracked_state_coalesced"]["n"], pairs["newer_tracked_state_coalesced"]["p50"]), (1, 80100))
        self.assertEqual(pairs["newer_tracked_state_coalesced"]["long_stalls"][0]["painted_state_version"], 5)
        self.assertEqual(pairs["unpaired_or_invalid_cpu_paint_events"], 3)
        self.assertIn("does not prove the original state was painted", pairs["boundary"])
        self.assertIn("untracked VT changes may overwrite", pairs["boundary"])
        coverage = scroll["coverage"]
        self.assertEqual((coverage["dispatch_interactions"], coverage["dispatch_without_terminal_outcome"]), (7, 1))
        self.assertEqual((coverage["terminal_outcome_without_dispatch"], coverage["conflicting_terminal_outcomes"]), (2, 1))
        self.assertEqual(coverage["terminal_gesture_noop"]["events"], 1)
        self.assertEqual(coverage["terminal_gesture_state_unknown"]["events"], 1)
        self.assertEqual(coverage["terminal_gesture_sample_evicted"]["events"], 1)
        observed = bench.gesture_phase_observation(summary, 7, "t1", "scrollback-large")
        self.assertEqual((observed["status"], observed["local_state_cpu_paint_samples"]), ("observed", 5))
        self.assertEqual(bench.gesture_phase_observation(summary, 7, "t1", "selection-large")["status"], "unavailable")
        self.assertEqual(bench.gesture_phase_observation(summary, 7, "wrong", "scrollback-large")["status"], "unavailable")


    def test_selection_cancel_censors_pending_gesture_without_fabricated_paint(self):
        common = {"type": "event", "window_id": 7, "terminal_view_id": 42,
                  "interaction_id": 1, "input_kind": "selection_drag", "timestamp_us": 10, "duration_us": 0}
        events = [dict(common, stage="terminal_selection_dispatch"),
                  dict(common, stage="terminal_gesture_state_updated", data={"state_version": 1}),
                  dict(common, stage="terminal_gesture_cancelled_on_selection_cancel")]
        cohort = bench.summarize_events(events)["gesture_cohorts"][0]
        self.assertEqual(cohort["coverage"]["terminal_gesture_cancelled_on_selection_cancel"]["events"], 1)
        self.assertEqual(cohort["coverage"]["dispatch_without_terminal_outcome"], 0)
        self.assertEqual(cohort["state_update_to_terminal_cpu_paint"]["matching_tracked_state_version"]["n"], 0)

    def test_gesture_pairing_requires_identity_and_fixture_label_is_not_guessed(self):
        events = [
            {"type": "metadata", "stage": "terminal_label", "window_id": 7,
             "terminal_view_id": 42, "data": {"label": "first"}},
            {"type": "metadata", "stage": "terminal_label", "window_id": 7,
             "terminal_view_id": 42, "data": {"label": "second"}},
        ]
        common = {"type": "event", "window_id": 7, "interaction_id": 1,
                  "input_kind": "scroll", "duration_us": 0}
        events.extend([
            dict(common, terminal_view_id=42, stage="terminal_gesture_state_updated", timestamp_us=10,
                 data={"state_version": 1}),
            dict(common, terminal_view_id=42, stage="terminal_gesture_cpu_paint", timestamp_us=20,
                 data={"state_version": 1, "painted_state_version": 1, "coalesced": False}),
            dict(common, terminal_view_id=None, stage="terminal_gesture_state_updated", timestamp_us=10,
                 data={"state_version": 1}),
            dict(common, terminal_view_id=None, stage="terminal_gesture_cpu_paint", timestamp_us=20,
                 data={"state_version": 1, "painted_state_version": 1, "coalesced": False}),
        ])
        summary = bench.summarize_events(events)
        cohorts = {cohort["terminal_view_id"]: cohort for cohort in summary["gesture_cohorts"]}
        self.assertEqual((cohorts[42]["terminal_address"], cohorts[42]["address_attribution"]),
                         (None, "conflicting_labels"))
        self.assertEqual(cohorts[42]["state_update_to_terminal_cpu_paint"]["matching_tracked_state_version"]["n"], 1)
        self.assertEqual(cohorts[None]["state_update_to_terminal_cpu_paint"]["matching_tracked_state_version"]["n"], 0)
        self.assertEqual(cohorts[None]["state_update_to_terminal_cpu_paint"]["unpaired_or_invalid_cpu_paint_events"], 1)
        self.assertEqual(bench.gesture_phase_observation(summary, 7, "first", "scrollback-large")["status"], "unavailable")

    def test_paste_and_forwarded_scroll_keep_distinct_input_chains(self):
        def event(stage, interaction, kind, timestamp, duration=0):
            return {"type": "event", "stage": stage, "window_id": 7, "terminal_view_id": 42,
                    "interaction_id": interaction, "input_kind": kind, "timestamp_us": timestamp,
                    "duration_us": duration}
        events = [
            {"type": "metadata", "stage": "terminal_label", "window_id": 7,
             "terminal_view_id": 42, "data": {"label": "remote/t1"}},
            event("terminal_paste_dispatch", 11, "paste", 100),
            event("terminal_input_enqueue_attempted", 11, "paste", 120, 20),
            event("terminal_input_pipe_write_complete", 11, "paste", 150, 50),
            event("terminal_data_received_after_input", 11, "paste", 200, 100),
            event("terminal_first_data_ingested_after_input", 11, "paste", 220, 100),
            event("terminal_cpu_paint_after_data", 11, "paste", 250, 150),
            event("terminal_scroll_dispatch", 12, "scroll", 300),
            event("terminal_input_enqueue_attempted", 12, "scroll", 320, 20),
            event("terminal_input_pipe_write_complete", 12, "scroll", 350, 50),
            event("terminal_data_received_after_input", 12, "scroll", 400, 100),
            event("terminal_first_data_ingested_after_input", 12, "scroll", 420, 100),
            event("terminal_gesture_cpu_paint_after_data", 12, "scroll", 450, 150),
        ]
        summary = bench.summarize_events(events)
        inputs = {cohort["input_kind"]: cohort for cohort in summary["input_cohorts"]}
        paste, scroll = inputs["paste"], inputs["scroll"]
        self.assertEqual(paste["terminal_address"], "remote/t1")
        self.assertEqual(paste["next_data_receipt_qualified"]["n"], 1)
        self.assertEqual(paste["completed_focus_cohort"]["interactions"], 1)
        paste_dispatch = next(stage for stage in paste["stages"] if stage["stage"] == "terminal_paste_dispatch")
        self.assertEqual(paste_dispatch["origin"], "terminal_paste_dispatch")
        self.assertEqual(scroll["coverage"]["unresolved_attempt_interactions"], 0)
        self.assertEqual(scroll["coverage"]["attempts_with_forwarded_scroll_cpu_paint_without_tracking_end"], 1)
        scroll_paint = next(stage for stage in scroll["stages"] if stage["stage"] == "terminal_gesture_cpu_paint_after_data")
        self.assertEqual(scroll_paint["outcome"], "forwarded_scroll_cpu_paint_observed")
        self.assertIn("not proof of a response", scroll_paint["meaning"])
        self.assertEqual(scroll["completed_focus_cohort"]["interactions"], 0)
        self.assertEqual(scroll["completed_focus_cohort"]["paint_freshness"], "not_applicable")
        gesture = summary["gesture_cohorts"][0]
        self.assertEqual(gesture["coverage"]["terminal_gesture_cpu_paint_after_data"]["events"], 1)
        self.assertEqual(gesture["state_update_to_terminal_cpu_paint"]["matching_tracked_state_version"]["n"], 0)
        observed = bench.gesture_phase_observation(summary, 7, "remote/t1", "kitty-graphics-scroll")
        self.assertEqual((observed["status"], observed["forwarded_scroll_cpu_paint_after_data_samples"]), ("observed", 1))

    def test_input_boundaries_preserve_causality_and_completed_cohort(self):
        def event(stage, interaction, timestamp, duration):
            return {"type": "event", "stage": stage, "window_id": 7, "terminal_view_id": 42,
                    "interaction_id": interaction, "input_kind": "text",
                    "timestamp_us": timestamp, "duration_us": duration}
        events = [
            event("terminal_input_enqueue_attempted", 1, 100, 10),
            # A pre-enqueue frame must not qualify this input, even if malformed data claims it did.
            event("terminal_data_received_after_input", 1, 90, 0),
            event("terminal_first_data_ingested_after_input", 1, 130, 30),
            event("terminal_cpu_paint_after_data", 1, 200, 110),
            event("terminal_input_enqueue_attempted", 2, 300, 10),
            event("terminal_input_writer_queue_wait", 2, 320, 20),
            event("terminal_input_pipe_write", 2, 330, 10),
            event("terminal_input_pipe_write_failed", 2, 330, 40),
            event("terminal_data_received_after_input", 2, 350, 60),
            event("terminal_reader_to_ui", 2, 370, 20),
            event("terminal_first_data_ingested_after_input", 2, 370, 70),
            event("terminal_tracking_ended_focus_change", 2, 500, 210),
            # Legacy v2 UI data has no receipt observation, even when paint follows.
            event("terminal_input_enqueue_attempted", 3, 600, 10),
            event("terminal_first_data_ingested_after_input", 3, 630, 30),
            event("terminal_cpu_paint_after_data", 3, 700, 110),
        ]
        result = bench.summarize_events(events)
        cohort = result["input_cohorts"][0]
        self.assertEqual(cohort["all_observed_next_data"]["n"], 3)
        self.assertEqual(cohort["next_data_receipt_qualified"]["n"], 1)
        self.assertEqual(cohort["next_data_receipt_qualification_unavailable"]["n"], 2)
        self.assertEqual(cohort["completed_focus_cohort"]["interactions"], 2)
        self.assertEqual(cohort["completed_focus_cohort"]["next_data_receipt_qualified"]["n"], 0)
        boundaries = cohort["boundary_stages"]
        self.assertEqual(boundaries["terminal_reader_to_ui"]["all_observed"]["p50"], 20)
        self.assertEqual(boundaries["terminal_reader_to_ui"]["completed_focus"]["n"], 0)
        self.assertEqual(boundaries["terminal_input_pipe_write_failed"]["all_observed"]["n"], 1)
        self.assertIsNone(boundaries["terminal_input_pipe_write_complete"]["all_observed"]["p50"])
        paired = boundaries["terminal_ui_ingest_to_cpu_paint"]
        self.assertEqual((paired["all_observed"]["n"], paired["all_observed"]["p50"]), (2, 70))
        generic = next(row for row in result["stages"] if row["stage"] == "terminal_ui_ingest_to_cpu_paint")
        self.assertEqual(generic["p95"], 70)

    def test_ui_paint_pairing_rejects_ambiguous_or_reversed_endpoints(self):
        def event(stage, interaction, timestamp, window=1):
            return {"type": "event", "stage": stage, "window_id": window,
                    "interaction_id": interaction, "timestamp_us": timestamp, "duration_us": 1}
        events = [event("terminal_first_data_ingested_after_input", 1, 20),
                  event("terminal_cpu_paint_after_data", 1, 10),
                  event("terminal_first_data_ingested_after_input", 2, 10),
                  event("terminal_first_data_ingested_after_input", 2, 11),
                  event("terminal_cpu_paint_after_data", 2, 20),
                  event("terminal_first_data_ingested_after_input", 3, 10, 1),
                  event("terminal_cpu_paint_after_data", 3, 20, 2)]
        self.assertFalse(any(row["stage"] == "terminal_ui_ingest_to_cpu_paint"
                             for row in bench.summarize_events(events)["stages"]))

    def test_conflicting_input_kind_and_terminal_labels_stay_unknown(self):
        events = [
            {"type": "metadata", "stage": "terminal_label", "window_id": 1,
             "terminal_view_id": 5, "data": {"label": "t1"}},
            {"type": "metadata", "stage": "terminal_label", "window_id": 1,
             "terminal_view_id": 5, "data": {"label": "t2"}},
            {"type": "event", "stage": "gpui_keystroke_intercept", "window_id": 1,
             "interaction_id": 15, "input_kind": "text", "duration_us": 0},
            {"type": "event", "stage": "terminal_input_enqueue_attempted", "window_id": 1,
             "interaction_id": 15, "terminal_view_id": 5, "input_kind": "submit", "duration_us": 1},
        ]
        cohort = bench.summarize_events(events)["input_cohorts"][0]
        self.assertEqual(cohort["input_kind"], "unknown")
        self.assertIsNone(cohort["terminal_address"])
        self.assertEqual(cohort["address_attribution"], "conflicting_labels")

    def test_all_focus_ended_stalls_remain_visible(self):
        events = []
        for interaction in range(60):
            common = {"type": "event", "window_id": 1, "terminal_view_id": 5,
                      "interaction_id": interaction, "input_kind": "text", "timestamp_us": interaction}
            events.append(dict(common, stage="terminal_input_enqueue_attempted", duration_us=10))
            events.append(dict(common, stage="terminal_tracking_ended_focus_change", duration_us=50000 + interaction))
        summary = bench.summarize_events(events)
        cohort = summary["input_cohorts"][0]
        ended = next(stage for stage in cohort["stages"] if stage["stage"] == "terminal_tracking_ended_focus_change")
        self.assertEqual(ended["outcome"], "tracking_ended_focus_change")
        self.assertEqual(ended["n"], 60)
        self.assertEqual(ended["long_stall_count"], 60)
        self.assertEqual(len(ended["long_stalls"]), 60)
        self.assertEqual(cohort["coverage"]["focus_change_tracking_ended"]["linked_interactions"], 60)
        self.assertEqual(cohort["coverage"]["unresolved_attempt_interactions"], 0)
        self.assertEqual(cohort["completed_focus_cohort"]["interactions"], 0)

    def test_events_are_opt_in_and_targeted_command_uses_window_id(self):
        with patch.object(bench, "ROOT", "scratch"), patch.object(bench, "SESSION", "hbtest"), \
             patch.dict(os.environ, {"HERDR_APP_BENCH_EVENTS": "inherited", "HC_SOCKET": "live"}):
            with patch.object(bench, "EVENTS", False):
                self.assertNotIn("HERDR_APP_BENCH_EVENTS", bench.env())
                self.assertNotIn("HC_SOCKET", bench.env())
            with patch.object(bench, "EVENTS", True):
                self.assertEqual(bench.env()["HERDR_APP_BENCH_EVENTS"], "1")
        result = SimpleNamespace(returncode=0, stdout='{"ok":true}', stderr="")
        with patch.object(bench, "env", return_value={}), patch.object(bench.subprocess, "run", return_value=result) as run:
            self.assertEqual(bench.do("app", "space.select", {"id": "sp2"}, window=7), {"ok": True})
        self.assertEqual(run.call_args.args[0], ["app", "--window", "7", "do", "space.select", '{"id": "sp2"}'])
    def test_private_template_stages_only_allowed_inputs_and_hashes(self):
        with tempfile.TemporaryDirectory() as root:
            source, target = os.path.join(root, "source"), os.path.join(root, "target")
            os.makedirs(os.path.join(source, "mods", "example"))
            os.makedirs(os.path.join(source, "views"))
            os.makedirs(target)
            files = {
                "mods/example/main.js": b"export default 1",
                "mods/example/private.pem": b"do-not-copy-secret",
                "views/view.json": b"do-not-copy-view",
                "shared.json": b"do-not-copy-shared",
                "keys.json": b'{"global":{}}',
                "settings.json": b'{"font":"Example","font_size":12,"zoom":0.5,"core":"secret-core","token":"secret-token"}',
            }
            for relative, data in files.items():
                with open(os.path.join(source, *relative.split("/")), "wb") as f:
                    f.write(data)
            settings, manifest = bench.stage_app_template(source, target)
            self.assertEqual(settings, {"font": "Example", "font_size": 12})
            self.assertTrue(os.path.isfile(os.path.join(target, "mods", "example", "main.js")))
            self.assertTrue(os.path.isfile(os.path.join(target, "keys.json")))
            for relative in ("mods/example/private.pem", "views/view.json", "shared.json", "settings.json"):
                self.assertFalse(os.path.exists(os.path.join(target, *relative.split("/"))))
            self.assertNotIn("secret-token", json.dumps(manifest))
            self.assertTrue(all(len(item["sha256"]) == 64 for item in manifest))
            self.assertEqual(set(item["path"] for item in manifest),
                             {"mods/example/main.js", "keys.json", "settings.json"})
    def test_remote_cleanup_targets_only_generated_session(self):
        session = "hb" + "1" * 24
        responses = iter([
            SimpleNamespace(returncode=0, stdout='{"pid":123}'),
            SimpleNamespace(returncode=0, stdout='{"terminals":[{"address":"t1"},{"address":"t2"}]}'),
            SimpleNamespace(returncode=0, stdout=""),
            SimpleNamespace(returncode=0, stdout=""),
            SimpleNamespace(returncode=0, stdout=""),
        ])
        timeline = []
        watcher = SimpleNamespace(stdout=io.StringIO('{"ready":"watching"}\n'),
                                  communicate=Mock(return_value=('{"status":"exited"}\n', None)),
                                  poll=Mock(return_value=0), kill=Mock(), wait=Mock(), returncode=0)
        def run_command(command, **_kwargs):
            timeline.append(command[-1])
            return next(responses)
        def start_watcher(command, **_kwargs):
            timeline.append("watcher")
            return watcher
        with patch.object(bench, "env", return_value={}), \
             patch.object(bench.subprocess, "run", side_effect=run_command), \
             patch.object(bench.subprocess, "Popen", side_effect=start_watcher) as spawn:
            result = bench.cleanup_remote("ash", session, "/opt/remote python")
        self.assertEqual(result["session"], session)
        self.assertEqual(result["terminals"], 2)
        self.assertEqual(result["terminal_kill_failures"], 0)
        self.assertEqual(result["core_stop"], "accepted")
        self.assertTrue(result["core_stopped_confirmed"])
        self.assertEqual(result["core_pid_before_stop"], 123)
        self.assertEqual(result["confirmation_status"], "exited")
        stop = f"HC_SESSION={session} hc server stop --json"
        self.assertEqual(timeline[-1], stop)
        self.assertLess(timeline.index("watcher"), timeline.index(stop))
        self.assertIn(f"HC_SESSION={session} hc kill -- t1", timeline)
        command = spawn.call_args.args[0][-1]
        self.assertTrue(command.startswith("'/opt/remote python' -u -c "))
        self.assertTrue(command.endswith(" 123"))
        self.assertIn("os.pidfd_open", command)
        watcher.communicate.assert_called_once_with(input="\n", timeout=15)
        watcher.kill.assert_not_called()

    def test_remote_cleanup_reports_unreachable_without_fallback(self):
        session = "hb" + "2" * 24
        with patch.object(bench, "env", return_value={}), \
             patch.object(bench.subprocess, "run", side_effect=bench.subprocess.TimeoutExpired("ssh", 15)) as run, \
             patch.object(bench.subprocess, "Popen") as spawn:
            result = bench.cleanup_remote("ash", session, "python3")
        self.assertEqual(result["session"], session)
        self.assertIn("unverified", result["core_stop"])
        self.assertIsNone(result["core_stopped_confirmed"])
        self.assertEqual(run.call_count, 1)
        spawn.assert_not_called()

    def test_remote_cleanup_confirmation_is_unknown_without_pidfd_evidence(self):
        session = "hb" + "3" * 24
        for status in ("unsupported", "not_confirmed", "unavailable", "unexpected", "pid_absent_before_stop"):
            with self.subTest(status=status):
                responses = [
                    SimpleNamespace(returncode=0, stdout='{"pid":123}'),
                    SimpleNamespace(returncode=0, stdout='{"terminals":[]}'),
                    SimpleNamespace(returncode=0, stdout=""),
                ]
                ready = "watching" if status in ("not_confirmed", "unexpected") else status
                watcher = SimpleNamespace(stdout=io.StringIO(json.dumps({"ready": ready}) + "\n"),
                                          communicate=Mock(return_value=(json.dumps({"status": status}), None)),
                                          poll=Mock(return_value=0), kill=Mock(), wait=Mock(), returncode=0)
                with patch.object(bench, "env", return_value={}), \
                     patch.object(bench.subprocess, "run", side_effect=responses) as run, \
                     patch.object(bench.subprocess, "Popen", return_value=watcher):
                    result = bench.cleanup_remote("ash", session, "python3")
                self.assertIsNone(result["core_stopped_confirmed"])
                self.assertEqual(result["confirmation_status"], status if status != "unexpected" else "unavailable")
                commands = [call.args[0][-1] for call in run.call_args_list]
                self.assertEqual(commands[-1], f"HC_SESSION={session} hc server stop --json")
                self.assertEqual(len(commands), 3)

    def test_remote_cleanup_watcher_failure_still_stops_without_revival(self):
        session = "hb" + "5" * 24
        responses = [
            SimpleNamespace(returncode=0, stdout='{"pid":123}'),
            SimpleNamespace(returncode=0, stdout='{"terminals":[]}'),
            SimpleNamespace(returncode=0, stdout=""),
        ]
        with patch.object(bench, "env", return_value={}), \
             patch.object(bench.subprocess, "run", side_effect=responses) as run, \
             patch.object(bench.subprocess, "Popen", side_effect=OSError("missing python")):
            result = bench.cleanup_remote("ash", session, "python3")
        self.assertEqual(result["core_stop"], "accepted")
        self.assertEqual(result["confirmation_status"], "unavailable")
        self.assertIsNone(result["core_stopped_confirmed"])
        commands = [call.args[0][-1] for call in run.call_args_list]
        self.assertEqual(commands[-1], f"HC_SESSION={session} hc server stop --json")
        self.assertEqual(len(commands), 3)

    def test_remote_cleanup_does_not_accept_failed_or_timed_out_watcher(self):
        session = "hb" + "6" * 24
        for timeout in (False, True):
            with self.subTest(timeout=timeout):
                responses = [
                    SimpleNamespace(returncode=0, stdout='{"pid":123}'),
                    SimpleNamespace(returncode=0, stdout='{"terminals":[]}'),
                    SimpleNamespace(returncode=0, stdout=""),
                ]
                communicate = (Mock(side_effect=bench.subprocess.TimeoutExpired("ssh", 15)) if timeout
                               else Mock(return_value=('{"status":"exited"}', None)))
                watcher = SimpleNamespace(stdout=io.StringIO('{"ready":"watching"}\n'),
                                          communicate=communicate, poll=Mock(return_value=None if timeout else 1),
                                          kill=Mock(), wait=Mock(), returncode=1)
                with patch.object(bench, "env", return_value={}), \
                     patch.object(bench.subprocess, "run", side_effect=responses) as run, \
                     patch.object(bench.subprocess, "Popen", return_value=watcher):
                    result = bench.cleanup_remote("ash", session, "python3")
                self.assertIsNone(result["core_stopped_confirmed"])
                self.assertEqual(result["confirmation_status"], "unavailable")
                self.assertEqual(run.call_args_list[-1].args[0][-1], f"HC_SESSION={session} hc server stop --json")
                if timeout:
                    watcher.kill.assert_called_once()
                    watcher.wait.assert_called_once_with(timeout=5)
                else:
                    watcher.kill.assert_not_called()

    def test_remote_cleanup_stops_session_started_while_enumerating_holders(self):
        session = "hb" + "7" * 24
        responses = [
            SimpleNamespace(returncode=0, stdout='{"running":false,"pid":null}'),
            SimpleNamespace(returncode=0, stdout='{"terminals":[{"address":"t1"}]}'),
            SimpleNamespace(returncode=0, stdout=""),
            SimpleNamespace(returncode=0, stdout='{"pid":321}'),
            SimpleNamespace(returncode=0, stdout=""),
        ]
        watcher = SimpleNamespace(stdout=io.StringIO('{"ready":"watching"}\n'),
                                  communicate=Mock(return_value=('{"status":"exited"}\n', None)),
                                  poll=Mock(return_value=0), kill=Mock(), wait=Mock(), returncode=0)
        with patch.object(bench, "env", return_value={}), \
             patch.object(bench.subprocess, "run", side_effect=responses) as run, \
             patch.object(bench.subprocess, "Popen", return_value=watcher) as spawn:
            result = bench.cleanup_remote("ash", session, "python3")
        self.assertIn("may start", result["pre_stop_status"])
        self.assertEqual(result["core_pid_before_stop"], 321)
        self.assertEqual(result["terminals"], 1)
        self.assertTrue(result["core_stopped_confirmed"])
        commands = [call.args[0][-1] for call in run.call_args_list]
        self.assertEqual(commands[-1], f"HC_SESSION={session} hc server stop --json")
        self.assertEqual(commands.count(f"HC_SESSION={session} hc server status --json"), 2)
        self.assertTrue(spawn.call_args.args[0][-1].endswith(" 321"))

    def test_remote_cleanup_stops_even_when_revived_pid_is_unknown(self):
        session = "hb" + "8" * 24
        responses = [
            SimpleNamespace(returncode=0, stdout='{"running":false,"pid":null}'),
            SimpleNamespace(returncode=0, stdout='{"terminals":[]}'),
            SimpleNamespace(returncode=0, stdout='{"pid":null}'),
            SimpleNamespace(returncode=0, stdout=""),
        ]
        with patch.object(bench, "env", return_value={}), \
             patch.object(bench.subprocess, "run", side_effect=responses) as run, \
             patch.object(bench.subprocess, "Popen") as spawn:
            result = bench.cleanup_remote("ash", session, "python3")
        self.assertEqual(result["core_stop"], "accepted")
        self.assertEqual(result["confirmation_status"], "unavailable: no pre-stop PID")
        self.assertIsNone(result["core_stopped_confirmed"])
        self.assertEqual(run.call_args_list[-1].args[0][-1], f"HC_SESSION={session} hc server stop --json")
        self.assertEqual(run.call_count, 4)
        spawn.assert_not_called()

    def test_remote_cleanup_refuses_invalid_scope_or_pid(self):
        with patch.object(bench.subprocess, "run") as run:
            result = bench.cleanup_remote("ash", "default", "python3")
        self.assertIn("refused", result["core_stop"])
        self.assertIsNone(result["core_stopped_confirmed"])
        run.assert_not_called()
        session = "hb" + "4" * 24
        response = SimpleNamespace(returncode=0, stdout='{"pid":"123; hc server stop"}')
        with patch.object(bench, "env", return_value={}), \
             patch.object(bench.subprocess, "run", return_value=response) as run:
            result = bench.cleanup_remote("ash", session, "python3")
        self.assertIn("no valid core pid", result["core_stop"])
        self.assertIsNone(result["core_stopped_confirmed"])
        self.assertEqual(run.call_count, 1)

    def test_local_cleanup_does_not_kill_remote_addresses(self):
        replies = [
            SimpleNamespace(returncode=0, stdout='{"terminals":[{"address":"t1"},{"address":"bench-remote/t1"}]}'),
            SimpleNamespace(returncode=0),
        ]
        with patch.object(bench, "env", return_value={}), \
             patch.object(bench.subprocess, "run", side_effect=replies) as run:
            result = bench.end_terminals(local_only=True)
        self.assertEqual(result, {"listed": True, "terminals": 1, "kill_failures": 0})
        self.assertEqual(run.call_args_list[1].args[0], ["hc", "kill", "t1"])

    def test_failed_window_startup_reports_bounded_allowlisted_diagnostics(self):
        with tempfile.TemporaryDirectory() as root:
            first = os.path.join(root, "first.log")
            second = os.path.join(root, "second.log")
            with open(first, "w") as f:
                f.write("first running")
            with open(second, "w") as f:
                f.write("old cannot inspect window " + ("x" * 70000))
                f.write(" secret-token herdr-app: cannot claim a window slot: (os error 10050) secret-path")
            apps = [SimpleNamespace(pid=111, poll=Mock(return_value=None)),
                    SimpleNamespace(pid=222, poll=Mock(return_value=1))]
            logs = [SimpleNamespace(name=first), SimpleNamespace(name=second)]
            result = bench.failed_window_startup(apps, logs, private=True)
        self.assertEqual((result["window_index"], result["pid"], result["exit_code"]), (2, 222, 1))
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["diagnostics"], ["window_slot_claim_failed", "os_error_10050"])
        self.assertEqual(result["log_retention"], "private template log not retained")
        self.assertNotIn("secret", json.dumps(result))
        self.assertNotIn(root, json.dumps(result))



    @patch.object(bench, "desktop_state", return_value={"status": "qualified"})
    def test_driver_handshake_identifies_expected_and_focused_terminal(self, _desktop):
        world = {"spaces": [{"tabs": [{"terminals": [{"pane": "p1", "terminal": "t1"}]}]}]}
        responses = [
            SimpleNamespace(returncode=0, stdout=json.dumps(world)),
            SimpleNamespace(returncode=0, stdout='{"state":"live"}'),
            SimpleNamespace(returncode=0, stdout=json.dumps(world)),
        ]
        observation = {"start_ns": 100, "wall_start_ns": 200, "desktop_start": {"status": "qualified"}}
        completed = {"harness_monotonic_end_ns": 300, "wall_end_unix_ns": 400,
                     "desktop_end": {"status": "qualified"}}
        with tempfile.TemporaryDirectory() as root:
            with open(os.path.join(root, "phase-control.json"), "w") as f:
                json.dump({"scenario": "typing-local-idle", "action": "start"}, f)
            with patch.object(bench, "ROOT", root), \
                 patch.object(bench, "status", return_value={"space": "s1", "tab": "b1", "focused_pane": "p1"}), \
                 patch.object(bench, "env", return_value={}), \
                 patch.object(bench.subprocess, "run", side_effect=responses), \
                 patch.object(bench, "begin_observation", return_value=observation), \
                 patch.object(bench, "end_observation", return_value=completed), \
                 patch.object(bench.time, "sleep"):
                row = bench.manual_phase("typing-local-idle", "type fixture text", "app", 7, 12, 0,
                                         "t1", 30, 0, True, 2)
            with open(os.path.join(root, "phase.json")) as f:
                phase = json.load(f)
        self.assertEqual(row["scenario"], "typing-local-idle")
        self.assertEqual(phase["state"], "done")
        self.assertEqual(phase["expected_terminal"], "t1")
        self.assertEqual(phase["focused_terminal"], "t1")
        self.assertEqual(phase["focused_terminal_at_start"], "t1")
        self.assertEqual(phase["expected_terminal_state"], "live")
        self.assertEqual(phase["window_id"], 7)
        self.assertEqual(phase["start_monotonic_ns"], 100)
        self.assertEqual(phase["done_monotonic_ns"], 300)

    @patch.object(bench, "desktop_state", return_value={"status": "qualified"})
    def test_driver_phase_rejects_unconfirmed_fixture(self, _desktop):
        responses = [
            SimpleNamespace(returncode=0, stdout='{"spaces":[]}'),
            SimpleNamespace(returncode=0, stdout='{"state":"finished"}'),
        ]
        with tempfile.TemporaryDirectory() as root:
            with patch.object(bench, "ROOT", root), \
                 patch.object(bench, "status", return_value={"space": "s1", "tab": "b1", "focused_pane": "p1"}), \
                 patch.object(bench, "env", return_value={}), \
                 patch.object(bench.subprocess, "run", side_effect=responses), \
                 patch.object(bench, "begin_observation") as begin:
                result = bench.manual_phase("typing-local-idle", "type fixture text", "app", 7, 12, 0,
                                            "t1", 30, 0, False, 2)
            with open(os.path.join(root, "phase.json")) as f:
                phase = json.load(f)
        self.assertEqual(result["status"], "unsupported")
        self.assertEqual(phase["state"], "unavailable")
        begin.assert_not_called()

    @patch.object(bench, "desktop_state", return_value={"status": "qualified"})
    def test_manual_phase_requires_expected_focus_before_ready_and_at_start(self, _desktop):
        view = {"space": "s1", "tab": "b1", "focused_pane": "p1"}
        live = SimpleNamespace(returncode=0, stdout='{"state":"live"}')
        for mismatch in ("before", "start"):
            with self.subTest(mismatch=mismatch), tempfile.TemporaryDirectory() as root:
                before = (view, "other" if mismatch == "before" else "t1")
                after = (view, "other")
                with patch.object(bench, "ROOT", root), \
                     patch.object(bench, "focused_view", side_effect=[before, after]), \
                     patch.object(bench, "env", return_value={}), \
                     patch.object(bench.subprocess, "run", return_value=live), \
                     patch.object(bench, "begin_observation") as begin, \
                     patch.object(bench.time, "sleep"):
                    result = bench.manual_phase("typing-local-idle", "type", "app", 7, 12, 0,
                                                "t1", 30, 0, False, 2)
                with open(os.path.join(root, "phase.json")) as f:
                    phase = json.load(f)
                self.assertEqual(result["status"], "unsupported")
                self.assertEqual(phase["state"], "unavailable")
                self.assertIn("before ready" if mismatch == "before" else "at start", result["reason"])
                begin.assert_not_called()

    @patch.object(bench, "desktop_state", return_value={"status": "qualified"})
    def test_automatic_phase_waits_for_driver_before_sampling_or_command(self, _desktop):
        view = {"space": "s1", "tab": "b1", "focused_pane": "p1"}
        observation = {"start_ns": 100, "wall_start_ns": 200, "desktop_start": {"status": "qualified"}}
        completed = {"harness_monotonic_end_ns": 300, "wall_end_unix_ns": 400,
                     "desktop_end": {"status": "qualified"}}
        states = []
        with tempfile.TemporaryDirectory() as root:
            def driver(_):
                with open(os.path.join(root, "phase.json")) as f:
                    ready = json.load(f)
                states.append(ready["state"])
                self.assertEqual((ready["kind"], ready["app_pid"], ready["window_id"]), ("command", 12, 7))
                with open(os.path.join(root, "phase-control.json"), "w") as f:
                    json.dump({"scenario": "space-warm-switch", "action": "start"}, f)
            def start_observation(*_):
                self.assertEqual(states, ["ready"])
                return observation
            def command(*_args, **_kwargs):
                with open(os.path.join(root, "phase.json")) as f:
                    states.append(json.load(f)["state"])
                return {}
            with patch.object(bench, "ROOT", root), \
                 patch.object(bench, "focused_view", return_value=(view, "t1")), \
                 patch.object(bench, "begin_observation", side_effect=start_observation), \
                 patch.object(bench, "end_observation", return_value=completed), \
                 patch.object(bench, "do", side_effect=command), \
                 patch.object(bench.time, "sleep", side_effect=driver):
                result = bench.command_phase("space-warm-switch", "app", 7, 12, 0,
                                             [("space.select", {"id": "s1"}, None)], 0, True, 2)
            with open(os.path.join(root, "phase.json")) as f:
                phase = json.load(f)
        self.assertEqual(states, ["ready", "active"])
        self.assertEqual(result["command_ack"]["n"], 1)
        self.assertEqual(phase["state"], "done")

    @patch.object(bench, "desktop_state", return_value={"status": "qualified"})
    def test_automatic_phase_timeout_does_not_run_command_or_sample(self, _desktop):
        with tempfile.TemporaryDirectory() as root:
            with patch.object(bench, "ROOT", root), \
                 patch.object(bench, "focused_view", return_value=({}, None)), \
                 patch.object(bench, "begin_observation") as begin, \
                 patch.object(bench, "do") as command:
                result = bench.command_phase("pane-resize", "app", 7, 12, 0,
                                             [("pane.resize", {"direction": "left"}, None)], 0, True, 0)
            with open(os.path.join(root, "phase.json")) as f:
                phase = json.load(f)
        self.assertEqual(result["status"], "unsupported")
        self.assertEqual(phase["state"], "timeout")
        begin.assert_not_called()
        command.assert_not_called()

    @patch.object(bench, "desktop_state", return_value={"status": "qualified"})
    def test_background_creation_uses_driver_handshake(self, _desktop):
        view = {"space": "s1", "tab": "b1", "focused_pane": "p1"}
        options = SimpleNamespace(interaction_seconds=30, interaction_delay=0,
                                  wait_for_driver=True, driver_timeout=2, iterations=1)
        observation = {"start_ns": 100, "wall_start_ns": 200, "desktop_start": {"status": "qualified"}}
        completed = {"harness_monotonic_end_ns": 300, "wall_end_unix_ns": 400,
                     "desktop_end": {"status": "qualified"}}
        states, tabs, rows = [], [], []
        with tempfile.TemporaryDirectory() as root:
            with open(os.path.join(root, "phase-control.json"), "w") as f:
                json.dump({"scenario": "background-space-create", "action": "start"}, f)
            def command(_bin, name, args=None, window=None):
                if name == "space.new" and args["name"] == "typing-local":
                    return {"space": "s1", "tab": "b1", "terminal": "t1"}
                if name == "space.new" and args["name"] == "background-created":
                    with open(os.path.join(root, "phase.json")) as f:
                        states.append(json.load(f)["state"])
                    return {"space": "s2"}
                if name == "tab.new":
                    tabs.append(len(tabs))
                    return {"tab": f"b{len(tabs) + 1}", "terminal": f"t{len(tabs) + 1}"}
                return {}
            with patch.object(bench, "ROOT", root), patch.object(bench, "ONLY", "background-space-create"), \
                 patch.object(bench, "do", side_effect=command), \
                 patch.object(bench, "fixture_ready", return_value=True), \
                 patch.object(bench, "status", return_value=view), \
                 patch.object(bench, "focused_view", return_value=(view, "t1")), \
                 patch.object(bench, "begin_observation", return_value=observation) as begin, \
                 patch.object(bench, "end_observation", return_value=completed), \
                 patch.object(bench.time, "sleep"):
                bench.interaction_suite("app", [SimpleNamespace(pid=12)], [7], options, False, rows)
            with open(os.path.join(root, "phase.json")) as f:
                phase = json.load(f)
        self.assertEqual(states, ["active"])
        self.assertEqual(rows[0]["scenario"], "background-space-create")
        self.assertTrue(rows[0]["selection_preserved"])
        self.assertEqual(phase["state"], "done")
        begin.assert_called_once()

    def test_aggregate_refuses_unverified_requested_layout(self):
        with tempfile.TemporaryDirectory() as root:
            artifacts, private = os.path.join(root, "artifacts"), os.path.join(root, "private")
            os.mkdir(artifacts)
            os.mkdir(private)
            # A live child is a precondition for reaching the layout verification.
            app = SimpleNamespace(pid=123, poll=lambda: None, terminate=lambda: None, wait=lambda timeout=None: 0)

            def run(cmd, **_kwargs):
                if cmd[1:] == ["status"]:
                    return SimpleNamespace(returncode=0, stdout=json.dumps({
                        "window_id": 1, "pid": 123, "layout_name": "main",
                    }), stderr="")
                if cmd[:2] == ["hc", "ls"]:
                    return SimpleNamespace(returncode=0, stdout='{"terminals":[]}', stderr="")
                if cmd[:3] in (["hc", "server", "start"], ["hc", "server", "stop"]):
                    return SimpleNamespace(returncode=0, stdout="", stderr="")
                raise AssertionError(f"unexpected subprocess {cmd}")

            with ExitStack() as stack:
                for name in ("ROOT", "APP_HOME", "SESSION", "ONLY", "EVENTS"):
                    stack.enter_context(patch.object(bench, name, getattr(bench, name)))
                stack.enter_context(patch.object(bench, "desktop_state", return_value={"status": "qualified"}))
                stack.enter_context(patch.object(sys, "argv", [
                    "bench.py", "--bin", "fixture-app", "--app-template", "installed-profile",
                    "--layout", "rowan-terminal", "--set", "spinners",
                ]))
                stack.enter_context(patch.object(bench.tempfile, "mkdtemp", side_effect=[artifacts, private]))
                stack.enter_context(patch.object(bench.subprocess, "run", side_effect=run))
                stack.enter_context(patch.object(bench.subprocess, "Popen", return_value=app))
                stack.enter_context(patch.object(bench.shutil, "which", return_value=None))
                stack.enter_context(patch.object(bench, "stage_app_template", return_value=({}, [])))
                stack.enter_context(patch.object(bench, "do", return_value={"space": "s1"}))
                measure = stack.enter_context(patch.object(bench, "measure", return_value={"scenario": "unexpected"}))
                with self.assertRaises(SystemExit):
                    bench.main()
                measure.assert_not_called()
                with open(os.path.join(artifacts, "results.json")) as f:
                    self.assertEqual(json.load(f), [])

    def test_remote_and_two_windows_still_require_interactions(self):
        for options in (["--window-count", "2"], ["--remote-target", "ash"]):
            with self.subTest(options=options), patch.object(sys, "argv", ["bench.py", *options]), \
                 patch.object(bench.subprocess, "Popen") as launch:
                with self.assertRaises(SystemExit):
                    bench.main()
                launch.assert_not_called()

    def test_fixtures_are_valid_python(self):
        for source in (bench.ECHO, bench.TRANSCRIPT, bench.KITTY):
            compile(source, "<benchmark fixture>", "exec")


    @unittest.skipUnless(sys.platform == "win32", "native Windows process accounting")
    def test_native_cpu_and_memory_account_for_real_work(self):
        before, rss = bench.windows_process(os.getpid())
        until = time.monotonic() + 0.15
        while time.monotonic() < until:
            pass
        after, _ = bench.windows_process(os.getpid())
        self.assertGreater(after, before)
        self.assertGreater(rss, 0)
        self.assertEqual(bench.windows_process(0xFFFFFFFF), (None, None))


if __name__ == "__main__":
    unittest.main()
