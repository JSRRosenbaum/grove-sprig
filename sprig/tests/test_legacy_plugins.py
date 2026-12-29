import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location('legacy_plugins', Path(__file__).parents[1] / 'legacy_plugins.py')
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)


class LegacyPluginTests(unittest.TestCase):
    def test_inconsistent_ownership_fails(self):
        with self.assertRaisesRegex(RuntimeError, 'inconsistent'):
            bridge.dispatch({'local': True, 'machine': 'nix', 'action': 'shell',
                             'type': 'shell', 'command': 'echo hi', 'cwd': '/tmp'})

    def test_custom_shell_runs_on_source_cwd(self):
        with tempfile.TemporaryDirectory() as cwd, patch.object(bridge.subprocess, 'Popen') as popen:
            result = bridge.dispatch({'local': True, 'action': 'shell', 'type': 'shell',
                                      'command': 'echo hi', 'cwd': cwd})
        self.assertTrue(result['ok'])
        self.assertEqual(popen.call_args.kwargs['cwd'], cwd)
        self.assertTrue(popen.call_args.kwargs['start_new_session'])

    def test_popup_and_pane_preserve_placement(self):
        base = {'local': True, 'action': 'shell', 'command': 'echo hi', 'pane': 'p1', 'cwd': '/tmp'}
        popup = bridge.dispatch({**base, 'type': 'popup', 'width': '80%', 'height': 24})['launch']
        pane = bridge.dispatch({**base, 'type': 'pane'})['launch']
        self.assertEqual((popup['placement'], popup['width'], popup['height']), ('popup', '80%', 24))
        self.assertEqual((pane['placement'], pane['zoom']), ('pane', True))

    def test_missing_absolute_custom_command_is_visible(self):
        with tempfile.TemporaryDirectory() as cwd:
            with self.assertRaisesRegex(RuntimeError, 'does not exist'):
                bridge.dispatch({'local': True, 'action': 'shell', 'type': 'shell',
                                 'command': str(Path(cwd) / 'missing'), 'cwd': cwd})

    def test_dropped_actions_never_report_success(self):
        for action in ('annotate.capture', 'annotate.open', 'scifi-grid'):
            with self.subTest(action=action), self.assertRaisesRegex(RuntimeError, 'was dropped'):
                bridge.dispatch({'local': True, 'action': action})
