import contextlib
import errno
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


SOURCE = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('sprig_install', SOURCE / 'install.py')
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


def snapshot(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob('*') if p.is_file()} if root.exists() else {}


class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / 'source'
        shutil.copytree(SOURCE / 'extensions', self.source / 'extensions')
        shutil.copy2(SOURCE / 'rowan-keys.json', self.source / 'rowan-keys.json')
        shutil.copy2(SOURCE / 'legacy_plugins.py', self.source / 'legacy_plugins.py')
        shutil.copy2(SOURCE / 'legacy_worktrees.py', self.source / 'legacy_worktrees.py')
        shutil.copytree(SOURCE / 'plugin_runtimes', self.source / 'plugin_runtimes')
        self.config = self.root / 'legacy.toml'
        self.config.write_text('[keys]\nprefix = "ctrl+space"\n')
        shutil.copytree(SOURCE.parent / 'defaults', self.root / 'defaults')
        self.app = self.root / 'alternate-app'
        self.agent = self.root / 'alternate-agent'
        self.patcher = patch.object(installer, 'ROOT', self.source)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        self.counter = 0

    def install(self, skills_dir=None):
        self.counter += 1
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            installer.install(self.app, self.agent, self.root / f'backup-{self.counter}', self.config, skills_dir=skills_dir)
        return json.loads(out.getvalue())

    def put(self, path, content):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)

    def test_preserves_configuration_and_unowned_files(self):
        original = {'global': {'ctrl-x': 'personal'}, 'layout:rowan-terminal': {'custom': 'mine'}}
        self.put(self.app / 'keys.json', json.dumps(original).encode())
        preserved = ['settings.json', 'shared.json', 'data/foo', 'window.json', 'profiles/a.json', 'mods/my-spaces/personal.js', 'mods/other/main.js']
        for name in preserved:
            self.put(self.app / name, b'personal bytes')
        self.put(self.agent / 'extensions/personal.ts', b'personal extension')
        self.install()
        keys = json.loads((self.app / 'keys.json').read_bytes())
        self.assertEqual(keys['global'], {})
        self.assertNotIn('custom', keys['layout:rowan-terminal'])
        self.assertEqual(keys['layout:rowan-terminal']['ctrl-space escape'], 'legacy.prefix_cancel')
        self.assertEqual(keys['terminal'], {})
        backups = json.loads((self.root / 'backup-1/manifest.json').read_text())
        key_backup = next(entry['backup'] for entry in backups if entry['path'] == str(self.app / 'keys.json'))
        self.assertEqual(json.loads(Path(key_backup).read_text()), original)
        for name in preserved:
            self.assertEqual((self.app / name).read_bytes(), b'personal bytes')
        self.assertEqual((self.agent / 'extensions/personal.ts').read_bytes(), b'personal extension')
        self.assertTrue((self.agent / 'extensions/rowan-omp-display.ts').is_file())
        self.assertTrue((self.app / 'legacy_worktrees.py').is_file())
        self.assertTrue((self.app / 'plugin_runtimes/workthreads/LICENSE').is_file())
        self.assertTrue((self.app / 'plugin_runtimes/workthreads/herdr_workthreads/__main__.py').is_file())
        self.assertTrue(os.access(self.app / 'plugin_runtimes/workthreads/herdr_workthreads_cli.py', os.X_OK))
        self.assertFalse((self.app / 'mods/rowan-agents').exists())
        self.assertFalse((self.app / 'layouts').exists())
        self.assertFalse((self.app / 'themes').exists())

    def test_invalid_inputs_do_not_mutate_destinations(self):
        self.put(self.app / 'settings.json', b'unchanged')
        self.put(self.agent / 'extensions/mine.ts', b'unchanged')
        overlay = self.source / 'rowan-keys.json'
        original_overlay = overlay.read_bytes()
        for target, invalid in ((overlay, b'{'), (overlay, b'{"global": {}}'), (self.app / 'keys.json', b'[]')):
            with self.subTest(target=target, invalid=invalid):
                self.put(target, invalid)
                before = snapshot(self.app), snapshot(self.agent)
                with self.assertRaises((ValueError, OSError)):
                    self.install()
                self.assertEqual((snapshot(self.app), snapshot(self.agent)), before)
                overlay.write_bytes(original_overlay)
                (self.app / 'keys.json').unlink(missing_ok=True)
        (self.source / 'extensions/rowan-omp-display.ts').unlink()
        before = snapshot(self.app), snapshot(self.agent)
        with self.assertRaises(FileNotFoundError):
            self.install()
        self.assertEqual((snapshot(self.app), snapshot(self.agent)), before)

    def test_machine_profiles_compose_local_keys_or_use_server_keys(self):
        self.config.write_text('[keys]\nprefix = "ctrl+space"\nremote_image_paste = "alt+v"\n')
        rowan = self.root / 'rowan.toml'
        rowan.write_text('[keys]\nremote_image_paste = "ctrl+v"\n[[keys.command]]\nkey = "prefix+a"\ntype = "plugin_action"\ncommand = "workthreads.menu"\n')
        ash = self.root / 'ash.toml'
        ash.write_text('[keys]\nfocus_pane_left = "ctrl+alt+left"\n')
        profiles = [f'Rowan={rowan}', f'Ash={ash}']
        installer.install(self.app, self.agent, self.root / 'machine-backup-1', self.config, profiles)
        metadata = json.loads((self.app / 'legacy-keys.json').read_text())
        rowan_keys = metadata['machines']['Rowan']['bindings']['layout:rowan-terminal']
        ash_keys = metadata['machines']['Ash']['bindings']['layout:rowan-terminal']
        fallback = metadata['remote_default']['bindings']['layout:rowan-terminal']
        self.assertEqual(rowan_keys['alt-v'], 'terminal.paste_image')
        self.assertNotIn('ctrl-v', rowan_keys)
        self.assertEqual(rowan_keys['ctrl-space a'], 'legacy.plugin:workthreads.menu')
        self.assertNotIn('ctrl-space a', ash_keys)
        self.assertNotIn('ctrl-space a', fallback)
        installer.install(self.app, self.agent, self.root / 'machine-backup-2', self.config, profiles, 'server')
        metadata = json.loads((self.app / 'legacy-keys.json').read_text())
        ash_keys = metadata['machines']['Ash']['bindings']['layout:rowan-terminal']
        self.assertEqual(ash_keys['ctrl-alt-left'], 'rowan-spaces.active:pane.go:left')
        self.assertEqual(metadata['machines']['Ash']['prefix'], ['ctrl-b'])

    def test_invalid_legacy_config_leaves_existing_install_unchanged(self):
        self.install()
        before = snapshot(self.app), snapshot(self.agent)
        self.config.write_text('[keys]\nnew_tab = "not-a-key"\n')
        with self.assertRaises(ValueError):
            self.install()
        self.assertEqual((snapshot(self.app), snapshot(self.agent)), before)

    def test_failure_restores_bytes_without_further_allocation(self):
        self.install()
        before = snapshot(self.app), snapshot(self.agent)
        (self.source / 'legacy_worktrees.py').write_bytes(b'updated')
        real_replace = os.replace
        real_temporary = tempfile.NamedTemporaryFile
        replacements = 0
        exhausted = False

        def replace(source, destination):
            nonlocal replacements, exhausted
            if Path(source).name.startswith('.sprig-new-'):
                replacements += 1
                if replacements == 4:
                    exhausted = True
                    raise OSError(errno.ENOSPC, 'disk full')
            return real_replace(source, destination)

        def allocate(*args, **kwargs):
            if exhausted:
                raise OSError(errno.ENOSPC, 'disk remains full')
            return real_temporary(*args, **kwargs)

        with patch.object(os, 'replace', side_effect=replace), patch.object(tempfile, 'NamedTemporaryFile', side_effect=allocate):
            with self.assertRaises(OSError):
                self.install()
        self.assertEqual((snapshot(self.app), snapshot(self.agent)), before)

    def test_fresh_install_replaces_platform_shortcuts(self):
        self.install()
        installed = json.loads((self.app / 'keys.json').read_text())
        self.assertEqual(installed['global'], {})
        self.assertEqual(installed['terminal'], {})
        self.assertNotIn('ctrl-1', installed['layout:rowan-terminal'])

    def test_symlink_ancestor_cannot_overwrite_external_files(self):
        outside = self.root / 'outside'
        self.put(outside / 'main.js', b'outside data')
        (self.app / 'plugin_runtimes').mkdir(parents=True)
        (self.app / 'plugin_runtimes/workthreads').symlink_to(outside, target_is_directory=True)
        before = snapshot(self.app), snapshot(self.agent), snapshot(outside)
        with self.assertRaises(ValueError):
            self.install()
        self.assertEqual((snapshot(self.app), snapshot(self.agent), snapshot(outside)), before)

    def test_symlink_ancestor_cannot_delete_stale_external_files(self):
        asset = self.source / 'plugin_runtimes/workthreads/herdr_workthreads/old.py'
        asset.write_bytes(b'owned')
        self.install()
        outside = self.root / 'outside'
        shutil.move(self.app / 'plugin_runtimes/workthreads', outside)
        (self.app / 'plugin_runtimes/workthreads').symlink_to(outside, target_is_directory=True)
        asset.unlink()
        before = snapshot(self.app), snapshot(self.agent), snapshot(outside)
        with self.assertRaises(ValueError):
            self.install()
        self.assertEqual((snapshot(self.app), snapshot(self.agent), snapshot(outside)), before)

    def test_update_replaces_legacy_section_without_retaining_modern_keys(self):
        self.install()
        keys_path = self.app / 'keys.json'
        keys = json.loads(keys_path.read_text())
        keys['layout:rowan-terminal']['ctrl-1'] = 'tab.select:1'
        keys_path.write_text(json.dumps(keys))
        self.install()
        installed = json.loads(keys_path.read_text())['layout:rowan-terminal']
        self.assertNotIn('ctrl-1', installed)

    def test_update_removes_only_manifest_owned_stale_files(self):
        asset = self.source / 'plugin_runtimes/workthreads/herdr_workthreads/old.py'
        asset.write_bytes(b'old module')
        self.install()
        self.put(self.app / 'plugin_runtimes/workthreads/herdr_workthreads/user.py', b'user module')
        self.put(self.app / 'mods/my-mods/main.js', b'personal mod')
        self.put(self.app / 'layouts/my-layout.json', b'{"type": "row"}')
        asset.unlink()
        self.install()
        self.assertFalse((self.app / 'plugin_runtimes/workthreads/herdr_workthreads/old.py').exists())
        self.assertEqual((self.app / 'plugin_runtimes/workthreads/herdr_workthreads/user.py').read_bytes(), b'user module')
        self.assertEqual((self.app / 'mods/my-mods/main.js').read_bytes(), b'personal mod')
        self.assertEqual((self.app / 'layouts/my-layout.json').read_bytes(), b'{"type": "row"}')

    def test_stale_manifest_entries_the_app_ships_are_left_to_the_app(self):
        legacy = {'version': 1, 'agent_home': str(self.agent), 'bindings': {},
                  'files': [{'root': 'app', 'path': 'mods/rowan-agents/main.js'},
                            {'root': 'app', 'path': 'mods/square-dracula-tabs/main.js'},
                            {'root': 'app', 'path': 'themes/rowan-terminal.json'}]}
        self.put(self.app / 'mods/rowan-agents/main.js', b'app default')
        self.put(self.app / 'mods/square-dracula-tabs/main.js', b'clone')
        self.put(self.app / 'themes/rowan-terminal.json', b'{}')
        self.put(self.app / '.rowan-install-manifest.json', json.dumps(legacy).encode())
        receipt = self.install()
        self.assertEqual((self.app / 'mods/rowan-agents/main.js').read_bytes(), b'app default')
        self.assertEqual((self.app / 'themes/rowan-terminal.json').read_bytes(), b'{}')
        self.assertFalse((self.app / 'mods/square-dracula-tabs/main.js').exists())
        self.assertEqual(receipt['retired_mod_dirs'], 1)
        self.assertTrue((self.app / 'keys.json').is_file())

    def test_retired_namespace_is_removed_without_manifest_entries(self):
        # Installers before the ownership manifest wrote the bundle without
        # recording it, so the names it used retire with it — except the names
        # the binary ships, which are the app's: retiring those churns, and
        # deleting them under a running window makes that window reload files
        # that are gone. Personal names stay, and every retirement is
        # restorable from the backup.
        self.put(self.app / 'mods/rowan-spaces/main.js', b'app default')
        self.put(self.app / 'mods/rowan-legacy-sidebar/main.js', b'unshipped clone')
        self.put(self.app / 'mods/rowan-legacy-sidebar/gpui-kit.d.ts', b'app type stub')
        self.put(self.app / 'mods/square-dracula-tabs/main.js', b'old payload')
        self.put(self.app / 'mods/my-spaces/main.js', b'personal mod')
        self.put(self.app / 'layouts/rowan-terminal.json', b'{"type": "row"}')
        self.put(self.app / 'layouts/rowan-terminal.png', b'png')
        self.put(self.app / 'layouts/my-layout.json', b'{"type": "row"}')
        self.put(self.app / 'themes/rowan-terminal.json', b'{}')
        self.put(self.app / 'themes/my-theme.json', b'{}')
        receipt = self.install()
        self.assertEqual((self.app / 'mods/rowan-spaces/main.js').read_bytes(), b'app default')
        self.assertEqual((self.app / 'layouts/rowan-terminal.json').read_bytes(), b'{"type": "row"}')
        self.assertEqual((self.app / 'themes/rowan-terminal.json').read_bytes(), b'{}')
        self.assertFalse((self.app / 'mods/rowan-legacy-sidebar').exists())
        self.assertFalse((self.app / 'mods/square-dracula-tabs').exists())
        self.assertFalse((self.app / 'layouts/rowan-terminal.png').exists())
        self.assertEqual((self.app / 'mods/my-spaces/main.js').read_bytes(), b'personal mod')
        self.assertEqual((self.app / 'layouts/my-layout.json').read_bytes(), b'{"type": "row"}')
        self.assertEqual((self.app / 'themes/my-theme.json').read_bytes(), b'{}')
        self.assertEqual(receipt['protected_defaults'], 3)
        saved = {entry['path'] for entry in json.loads((self.root / 'backup-1/manifest.json').read_text())}
        self.assertIn(str(self.app / 'mods/square-dracula-tabs/main.js'), saved)
        self.assertIn(str(self.app / 'mods/rowan-legacy-sidebar/gpui-kit.d.ts'), saved)
        self.assertNotIn(str(self.app / 'mods/rowan-spaces/main.js'), saved)

    def test_cli_explicit_roots_and_environment_defaults(self):
        app, agent, skills = self.root / 'cli-app', self.root / 'cli-agent', self.root / 'cli-skills'
        env = dict(os.environ, HERDR_APP_HOME=str(self.root / 'env-app'), PI_CODING_AGENT_DIR=str(self.root / 'env-agent'), SPRIG_SKILLS_DIR=str(skills))
        subprocess.run([sys.executable, str(SOURCE / 'install.py'), '--legacy-config', str(self.config), '--app-home', str(app), '--agent-home', str(agent), '--backup-home', str(self.root / 'cli-backup')], env=env, check=True, capture_output=True)
        self.assertEqual(json.loads((app / 'keys.json').read_text())['global'], {})
        self.assertTrue((skills / 'sprig').is_symlink())
        self.assertEqual((skills / 'sprig').resolve(), (app / 'skills/sprig').resolve())
        self.assertFalse((self.root / 'env-app').exists())
        subprocess.run([sys.executable, str(SOURCE / 'install.py'), '--legacy-config', str(self.config), '--no-skill-links', '--backup-home', str(self.root / 'env-backup')], env=env, check=True, capture_output=True)
        self.assertEqual(json.loads((self.root / 'env-app/keys.json').read_text())['global'], {})
        self.assertTrue((self.root / 'env-app/skills/sprig/SKILL.md').is_file())
        self.assertTrue((self.root / 'env-app/skills/sprig/references/mcps.md').is_file())
        # --no-skill-links leaves the earlier link untouched
        self.assertEqual((skills / 'sprig').resolve(), (app / 'skills/sprig').resolve())

    def test_skills_router_standalone_links_foreign_skip_and_stale_cleanup(self):
        shutil.copytree(SOURCE / 'skills', self.source / 'skills')
        self.put(self.source / 'skills/sprig/subskills/nested/SKILL.md', b'---\nname: nested\n---\n')
        self.put(self.source / 'skills/artifact-server/SKILL.md', b'---\nname: artifact-server\n---\n')
        self.put(self.source / 'skills/not-a-skill/README.md', b'notes')
        skills_dir = self.root / 'shared-skills'
        foreign_target = self.root / 'foreign-skill'
        self.put(foreign_target / 'SKILL.md', b'foreign')
        skills_dir.mkdir()
        (skills_dir / 'artifact-server').symlink_to(foreign_target, target_is_directory=True)

        receipt = self.install(skills_dir=skills_dir)
        by_name = {Path(item['link']).name: item['action'] for item in receipt['skill_links']}
        self.assertEqual(by_name, {'artifact-server': 'skipped', 'sprig': 'created'})
        self.assertTrue((self.app / 'skills/sprig/SKILL.md').is_file())
        self.assertTrue((self.app / 'skills/sprig/references/mcps.md').is_file())
        self.assertTrue((self.app / 'skills/sprig/subskills/nested/SKILL.md').is_file())
        self.assertTrue((skills_dir / 'sprig').is_symlink())
        self.assertEqual((skills_dir / 'sprig').resolve(), (self.app / 'skills/sprig').resolve())
        self.assertFalse((skills_dir / 'nested').exists())
        self.assertFalse((skills_dir / 'not-a-skill').exists())
        self.assertEqual((skills_dir / 'artifact-server').resolve(), foreign_target.resolve())

        manifest = json.loads((self.app / '.rowan-install-manifest.json').read_text())
        self.assertEqual([Path(entry['link']).name for entry in manifest['skill_links']], ['sprig'])

        # Remove the sprig router skill from source; stale owned link is removed, foreign link stays.
        shutil.rmtree(self.source / 'skills/sprig')
        receipt2 = self.install(skills_dir=skills_dir)
        by_name2 = {Path(item['link']).name: item['action'] for item in receipt2['skill_links']}
        self.assertEqual(by_name2, {'artifact-server': 'skipped', 'sprig': 'removed'})
        self.assertFalse((skills_dir / 'sprig').exists() or (skills_dir / 'sprig').is_symlink())
        self.assertEqual((skills_dir / 'artifact-server').resolve(), foreign_target.resolve())

    def test_windows_uses_junctions_for_skill_links(self):
        fake_winapi = type('FakeWinApi', (), {})()
        calls = []
        fake_winapi.CreateJunction = lambda target, link: calls.append(('create', target, link))
        removed = []
        target = self.app / 'skills/sprig'
        link = self.root / 'win-skills/sprig'
        with patch.object(installer.os, 'name', 'nt'), \
             patch.dict(sys.modules, {'_winapi': fake_winapi}), \
             patch.object(installer.os, 'rmdir', side_effect=lambda p: removed.append(str(p))):
            installer.create_dir_link(link, target)
            installer.remove_dir_link(link)
        self.assertEqual(calls, [('create', str(target), str(link))])
        self.assertEqual(removed, [str(link)])

    def test_without_legacy_config_preserves_existing_keys_and_seeds_defaults(self):
        # Fresh install without legacy config seeds defaults/keys.json verbatim (no ctrl+b overlay).
        out = io.StringIO()
        with contextlib.redirect_stdout(out), \
             patch.object(installer.legacy_keys, 'discover_config', return_value=None):
            installer.install(self.app, self.agent, self.root / 'fresh-backup', None)
        receipt = json.loads(out.getvalue())
        self.assertFalse(receipt['keys_preserved'])
        self.assertEqual((self.app / 'keys.json').read_bytes(), (SOURCE.parent / 'defaults/keys.json').read_bytes())
        self.assertFalse((self.app / 'legacy-keys.json').exists())

        # Existing keys.json and legacy-keys.json are left untouched on subsequent runs without --legacy-config.
        custom_keys = b'{\n  "global": {"alt-1": "tab.select:1"},\n  "terminal": {"ctrl-shift-c": "terminal.copy"}\n}\n'
        custom_meta = b'{"prefix": ["ctrl-space"]}\n'
        self.put(self.app / 'keys.json', custom_keys)
        self.put(self.app / 'legacy-keys.json', custom_meta)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), \
             patch.object(installer.legacy_keys, 'discover_config', return_value=None):
            installer.install(self.app, self.agent, self.root / 'preserve-backup', None)
        receipt2 = json.loads(out.getvalue())
        self.assertTrue(receipt2['keys_preserved'])
        self.assertEqual((self.app / 'keys.json').read_bytes(), custom_keys)
        self.assertEqual((self.app / 'legacy-keys.json').read_bytes(), custom_meta)


if __name__ == '__main__':
    unittest.main()
