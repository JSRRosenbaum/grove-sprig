#!/usr/bin/env python3
"""Install the legacy Rowan key profile and helper modules without replacing personal configuration.

The front-end (mods, layouts, themes) ships inside the app binary as app-owned
defaults; this installer only writes the key bindings, the agent-home extension,
the legacy helper modules and the worktree plugin runtime.
"""
import argparse
import importlib.util
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import stat
import tempfile
import tomllib
import sys


ROOT = Path(__file__).resolve().parent
_compiler_spec = importlib.util.spec_from_file_location('legacy_keys', ROOT / 'legacy_keys.py')
legacy_keys = importlib.util.module_from_spec(_compiler_spec)
_compiler_spec.loader.exec_module(legacy_keys)
MANIFEST = '.rowan-install-manifest.json'
SKILL_EXTENSIONS = ('.md', '.json', '.yml', '.yaml', '.txt')

# Names the retired customization bundle owned, so a pre-manifest app home can
# be cleaned without a complete manifest: `mods/rowan-*` and
# `mods/square-dracula-*` directories, and `rowan-terminal.*` under layouts/ and
# themes/. The folded front-end kept some of these names for the defaults the
# binary ships, so `shipped_defaults()` keeps the app's own files out of it.
RETIRED_MOD_PREFIXES = ('rowan-', 'square-dracula-')
RETIRED_ASSET_STEM = 'rowan-terminal'


def shipped_defaults():
    """Names the app binary ships, which it writes into the app home at launch.

    Retiring one of these is churn: the next launch writes the file back, and
    deleting it under a running window makes that window reload a file that is
    gone (`mod rowan-spaces … does not exist`, `theme "rowan-terminal" is not
    one of …`). The app owns these names, so the installer leaves them alone.
    """
    defaults = ROOT.parent / 'defaults'
    mods = defaults / 'mods'
    names = {path.name for path in mods.iterdir()} if mods.is_dir() else set()
    assets = set()
    for folder in ('layouts', 'themes'):
        directory = defaults / folder
        if directory.is_dir():
            assets = assets | {path.name for path in directory.iterdir() if path.is_file()}
    return names, assets


def json_object(data, description):
    try:
        value = json.loads(data)
    except (ValueError, UnicodeDecodeError) as error:
        raise ValueError(f'Invalid {description}: {error}') from error
    if not isinstance(value, dict):
        raise ValueError(f'{description} must be an object')
    return value


def payload(root):
    """Read and validate the whole payload before touching either destination."""
    files = {}
    extension = root / 'extensions' / 'rowan-omp-display.ts'
    files[('agent', 'extensions/rowan-omp-display.ts')] = extension.read_bytes()
    for helper in ('legacy_plugins.py', 'legacy_worktrees.py'):
        files[('app', helper)] = (root / helper).read_bytes()
    runtime = root / 'plugin_runtimes/workthreads'
    for required in ('LICENSE', 'herdr_workthreads_cli.py', 'herdr_workthreads/__main__.py', 'herdr_workthreads/__init__.py'):
        if not (runtime / required).is_file():
            raise FileNotFoundError(f'Missing source: {runtime / required}')
    for source in sorted(runtime.rglob('*')):
        if source.is_file() and (source.suffix == '.py' or source.name == 'LICENSE'
                                 or source.relative_to(runtime).as_posix() == 'skills/herdr-workthreads/SKILL.md'):
            files[('app', source.relative_to(root).as_posix())] = source.read_bytes()
    skills_root = root / 'skills'
    if skills_root.is_dir():
        for source in sorted(skills_root.rglob('*')):
            if not source.is_file():
                continue
            rel = source.relative_to(skills_root)
            if any(part.startswith('.') or part in ('tests', '__tests__') for part in rel.parts):
                continue
            if source.suffix not in SKILL_EXTENSIONS:
                continue
            data = source.read_bytes()
            if source.suffix == '.json':
                json_object(data, str(source))
            files[('app', source.relative_to(root).as_posix())] = data
    defaults = json_object((root / 'rowan-keys.json').read_bytes(), 'legacy key defaults')
    return files, defaults


def top_level_skill_names(files):
    """Direct child directories under skills/ that contain a SKILL.md."""
    names = set()
    for kind, relative in files:
        if kind != 'app':
            continue
        parts = Path(relative).parts
        if len(parts) == 3 and parts[0] == 'skills' and parts[2] == 'SKILL.md' and not parts[1].startswith('.'):
            names.add(parts[1])
    return sorted(names)


def is_dir_link(path):
    """True for POSIX symlinks and Windows junctions/reparse points."""
    if path.is_symlink():
        return True
    isjunction = getattr(os.path, 'isjunction', None)
    if isjunction is not None and isjunction(path):
        return True
    if os.name == 'nt':
        try:
            attrs = getattr(os.lstat(path), 'st_file_attributes', 0)
            return bool(attrs & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0))
        except OSError:
            return False
    return False


def dir_link_points_to(link, target):
    try:
        resolved_link = os.path.normcase(os.path.realpath(link))
        resolved_target = os.path.normcase(os.path.realpath(target))
        return resolved_link == resolved_target
    except OSError:
        return False


def create_dir_link(link, target):
    """Create a directory symlink on POSIX or a directory junction on Windows."""
    if os.name == 'nt':
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


def remove_dir_link(link):
    """Remove a directory symlink or Windows junction without touching its target."""
    if os.name == 'nt':
        os.rmdir(link)
    else:
        link.unlink()


def sync_skill_links(app_home, skills_dir, names, previous_links):
    """Link each top-level app_home/skills/<name> into skills_dir; leave foreign entries alone."""
    skills_dir = Path(skills_dir).expanduser().resolve()
    skills_dir.mkdir(parents=True, exist_ok=True)
    skills_root = (app_home / 'skills').resolve()
    desired = {
        str(skills_dir / name): str(app_home / 'skills' / name)
        for name in names
    }
    results = []
    owned = []
    for link_str, target_str in desired.items():
        link = Path(link_str)
        target = Path(target_str)
        if is_dir_link(link):
            if dir_link_points_to(link, target):
                results.append({'link': link_str, 'target': target_str, 'action': 'unchanged'})
                owned.append({'link': link_str, 'target': target_str})
            else:
                results.append({'link': link_str, 'target': target_str, 'action': 'skipped'})
            continue
        if link.exists():
            results.append({'link': link_str, 'target': target_str, 'action': 'skipped'})
            continue
        create_dir_link(link, target)
        results.append({'link': link_str, 'target': target_str, 'action': 'created'})
        owned.append({'link': link_str, 'target': target_str})
    for entry in previous_links:
        link_str, target_str = entry['link'], entry['target']
        if link_str in desired:
            continue
        link = Path(link_str)
        target = Path(target_str)
        if not target.resolve().is_relative_to(skills_root):
            continue
        if is_dir_link(link) and dir_link_points_to(link, target):
            remove_dir_link(link)
            results.append({'link': link_str, 'target': target_str, 'action': 'removed'})
    return owned, results


def stage_file(destination, data, prefix, mode=None):
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=prefix, delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(data)
        if mode is not None:
            temporary.chmod(mode)
        return temporary
    except Exception:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
        raise


def destination_path(root, relative):
    destination = root / relative
    current = root
    for part in destination.relative_to(root).parts:
        current /= part
        if current.is_symlink():
            raise ValueError(f'Refusing symlink below installation root: {current}')
    if not destination.resolve().is_relative_to(root):
        raise ValueError(f'Destination escapes installation root: {destination}')
    return destination


def owned_path(kind, relative):
    if not isinstance(relative, str):
        raise ValueError('Invalid ownership manifest path')
    path = Path(relative)
    if path.is_absolute() or '..' in path.parts or path.as_posix() != relative:
        raise ValueError('Invalid ownership manifest path')
    if kind == 'app':
        allowed = (relative in ('legacy_plugins.py', 'legacy_worktrees.py')
                   or len(path.parts) >= 3 and path.parts[:2] == ('plugin_runtimes', 'workthreads')
                   and (path.suffix == '.py' or path.name == 'LICENSE'
                        or relative == 'plugin_runtimes/workthreads/skills/herdr-workthreads/SKILL.md')
                   or len(path.parts) >= 3 and path.parts[0] == 'skills'
                   and not any(part.startswith('.') or part in ('tests', '__tests__') for part in path.parts[1:])
                   and path.suffix in SKILL_EXTENSIONS)
    else:
        allowed = kind == 'agent' and relative == 'extensions/rowan-omp-display.ts'
    if not allowed:
        raise ValueError('Invalid ownership manifest path')
    return path


def owned_for_removal(kind, relative):
    """Manifest entries are validated to be removed, not to be written.

    Earlier installers owned the front-end (mods, layouts, themes); it now ships
    inside the app binary, so those paths stay removable as stale files while
    the installer no longer writes them.
    """
    if kind == 'app' and isinstance(relative, str):
        path = Path(relative)
        if not path.is_absolute() and '..' not in path.parts and path.as_posix() == relative \
                and len(path.parts) >= 2 and path.parts[0] in ('mods', 'layouts', 'themes'):
            return path
    return owned_path(kind, relative)


def install(app_home, agent_home, backup_home, legacy_config=None, legacy_machine_configs=(), legacy_key_source='local',
            skills_dir=None):
    app_home, agent_home, backup_home = (
        Path(p).expanduser().resolve() for p in (app_home, agent_home, backup_home)
    )
    files, defaults = payload(ROOT)
    keys_path = destination_path(app_home, 'keys.json')
    explicit_legacy = (legacy_config is not None) or bool(legacy_machine_configs)
    config_path = legacy_keys.discover_config(legacy_config) if explicit_legacy or not keys_path.exists() else None
    apply_legacy = explicit_legacy or (config_path is not None and not keys_path.exists())
    if apply_legacy:
        overlay, metadata = legacy_keys.compile_profile(defaults, config_path)
        if legacy_key_source not in ('local', 'server'):
            raise ValueError('legacy key source must be local or server')
        remote_bindings, remote_default = legacy_keys.compile_profile(
            defaults, config_path, commands_override=[])
        remote_default['bindings'] = remote_bindings
        metadata['remote_default'] = remote_default
        metadata['key_source'] = legacy_key_source
        metadata['bindings'] = overlay
        metadata['machines'] = {}
        for item in legacy_machine_configs:
            name, separator, source = item.partition('=')
            if not separator or not name.strip() or name != name.strip() or not source or name.lower() == 'local':
                raise ValueError('Expected --legacy-machine-config NAME=PATH (NAME must not be local)')
            if name in metadata['machines']:
                raise ValueError(f'Duplicate legacy machine profile: {name}')
            path = legacy_keys.discover_config(source)
            if legacy_key_source == 'local':
                with path.open('rb') as stream:
                    endpoint = tomllib.load(stream)
                endpoint_keys = endpoint.get('keys', {})
                if not isinstance(endpoint_keys, dict):
                    raise ValueError(f'Legacy keys for {name} must be a TOML table')
                bindings, machine = legacy_keys.compile_profile(
                    defaults, config_path, validate_local_dependencies=False,
                    commands_override=endpoint_keys.get('command', []))
            else:
                bindings, machine = legacy_keys.compile_profile(defaults, path, validate_local_dependencies=False)
            machine['bindings'] = bindings
            metadata['machines'][name] = machine
        metadata['machines'] = dict(sorted(metadata['machines'].items()))
    else:
        overlay, metadata = None, None
    manifest_path = destination_path(app_home, MANIFEST)
    previous, previous_bindings, previous_skill_links = set(), {}, []
    if manifest_path.exists():
        manifest = json_object(manifest_path.read_bytes(), 'ownership manifest')
        if manifest.get('version') != 1 or not isinstance(manifest.get('files'), list) or not isinstance(manifest.get('agent_home'), str):
            raise ValueError('Invalid ownership manifest')
        previous_bindings = manifest.get('bindings', {})
        if not isinstance(previous_bindings, dict) or not all(
                isinstance(k, str) and isinstance(v, str) for k, v in previous_bindings.items()):
            raise ValueError('Invalid ownership manifest bindings')
        raw_links = manifest.get('skill_links', [])
        if not isinstance(raw_links, list) or not all(
                isinstance(item, dict) and set(item) == {'link', 'target'}
                and isinstance(item['link'], str) and isinstance(item['target'], str)
                for item in raw_links):
            raise ValueError('Invalid ownership manifest skill_links')
        previous_skill_links = raw_links
        for entry in manifest['files']:
            if not isinstance(entry, dict) or set(entry) != {'root', 'path'}:
                raise ValueError('Invalid ownership manifest entry')
            kind, relative = entry['root'], entry['path']
            owned_for_removal(kind, relative)
            if kind != 'agent' or manifest['agent_home'] == str(agent_home):
                previous.add((kind, relative))
    keys_preserved = False
    default_keys_bytes = None
    if apply_legacy:
        if keys_path.exists():
            keys = json_object(keys_path.read_bytes(), 'existing keys.json')
        else:
            defaults_name = 'keys.macos.json' if sys.platform == 'darwin' else 'keys.json'
            keys = json_object((ROOT.parent / 'defaults' / defaults_name).read_bytes(), 'platform key defaults')
        # The explicit legacy profile owns these scopes. Keeping newer global or
        # terminal shortcuts would intercept keys the old terminal passed to its
        # program. The transaction backs up the complete original keys.json.
        keys['global'] = {}
        keys['terminal'] = {}
        keys.update(overlay)
        current_bindings = overlay['layout:rowan-terminal']
    elif keys_path.exists():
        json_object(keys_path.read_bytes(), 'existing keys.json')
        keys = None
        current_bindings = previous_bindings
        keys_preserved = True
    else:
        defaults_name = 'keys.macos.json' if sys.platform == 'darwin' else 'keys.json'
        default_keys_bytes = (ROOT.parent / 'defaults' / defaults_name).read_bytes()
        json_object(default_keys_bytes, 'platform key defaults')
        keys = None
        current_bindings = {}
    roots = {'app': app_home, 'agent': agent_home}
    for kind, relative in files:
        owned_path(kind, relative)
    shipped_mods, shipped_assets = shipped_defaults()
    protected = 0

    def shipped(relative):
        """True for an app-home front-end path the binary ships and rewrites."""
        path = Path(relative)
        if len(path.parts) >= 2 and path.parts[0] == 'mods':
            return path.parts[1] in shipped_mods
        return path.parts[0] in ('layouts', 'themes') and path.name in shipped_assets

    stale = previous - files.keys()
    contents = {
        destination_path(roots[kind], relative): data
        for (kind, relative), data in files.items()
    }
    if apply_legacy:
        contents[keys_path] = (json.dumps(keys, indent=2, ensure_ascii=False) + '\n').encode()
        contents[destination_path(app_home, 'legacy-keys.json')] = (
            json.dumps(metadata, indent=2, ensure_ascii=False) + '\n').encode()
    elif default_keys_bytes is not None:
        contents[keys_path] = default_keys_bytes
    skill_names = top_level_skill_names(files)
    planned_skill_links = (
        [{'link': str(Path(skills_dir).expanduser().resolve() / name),
          'target': str(app_home / 'skills' / name)} for name in skill_names]
        if skills_dir is not None else previous_skill_links
    )
    new_manifest = {
        'version': 1, 'agent_home': str(agent_home), 'bindings': current_bindings,
        'files': [{'root': kind, 'path': relative} for kind, relative in sorted(files)],
    }
    if planned_skill_links:
        new_manifest['skill_links'] = planned_skill_links
    contents[manifest_path] = (json.dumps(new_manifest, indent=2) + '\n').encode()
    # The retired bundle owned whole directories, and installers before the
    # ownership manifest wrote some of them without recording them, so the
    # manifest alone leaves phantom mods behind. The namespaces above name the
    # bundle; names the binary ships belong to the app and are left in place.
    # Anything else in those folders is personal and stays; every retirement is
    # backed up like any other change.
    deletions = {destination_path(roots[kind], relative) for kind, relative in stale
                 if not (kind == 'app' and shipped(relative))}
    retired_dirs, pruned = [], []
    mods_root = destination_path(app_home, 'mods')
    if mods_root.is_dir():
        for directory in sorted(mods_root.iterdir()):
            if directory.is_symlink():
                raise ValueError(f'Refusing symlink below installation root: {directory}')
            if not directory.is_dir() or not directory.name.startswith(RETIRED_MOD_PREFIXES):
                continue
            if directory.name in shipped_mods:
                protected += 1
                continue
            retired_dirs.append(directory)
            for path in sorted(directory.rglob('*')):
                if path.is_symlink():
                    raise ValueError(f'Refusing symlink below installation root: {path}')
                if path.is_file():
                    deletions.add(path)
    for folder in ('layouts', 'themes'):
        folder_root = destination_path(app_home, folder)
        if folder_root.is_dir():
            for path in sorted(folder_root.glob(RETIRED_ASSET_STEM + '.*')):
                if path.name in shipped_assets:
                    protected += 1
                    continue
                if path.is_file():
                    deletions.add(path)
    destinations = list(contents) + sorted(deletions)
    originals = {
        destination: destination.read_bytes() if destination.exists() else None
        for destination in destinations
    }
    original_modes = {destination: destination.stat().st_mode & 0o777
                      for destination, data in originals.items() if data is not None}
    backup_home.mkdir(mode=0o700, parents=True, exist_ok=False)
    backup_manifest = []
    for index, (destination, data) in enumerate(originals.items()):
        backup = str(index) if data is not None else None
        if backup is not None:
            (backup_home / backup).write_bytes(data)
            (backup_home / backup).chmod(original_modes[destination])
        backup_manifest.append({'path': str(destination), 'backup': str(backup_home / backup) if backup else None})
    (backup_home / 'manifest.json').write_text(json.dumps(backup_manifest, indent=2) + '\n')
    staged, restores, changed, failed_restores = {}, {}, [], set()
    try:
        # Allocate every new file and rollback copy before replacing live data.
        # Rollback itself needs only rename/unlink, including after ENOSPC.
        for destination, data in originals.items():
            if data is not None:
                restores[destination] = stage_file(destination, data, '.sprig-restore-', original_modes[destination])
        for destination, data in contents.items():
            wrapper = destination == destination_path(app_home, 'plugin_runtimes/workthreads/herdr_workthreads_cli.py')
            mode = 0o755 if wrapper else original_modes.get(destination)
            staged[destination] = stage_file(destination, data, '.sprig-new-', mode)
        for destination, temporary in staged.items():
            os.replace(temporary, destination)
            changed.append(destination)
        for destination in sorted(deletions):
            if destination.exists():
                destination.unlink()
                changed.append(destination)
    except Exception as error:
        restore_errors = []
        for destination in reversed(changed):
            try:
                if originals[destination] is None:
                    destination.unlink(missing_ok=True)
                else:
                    os.replace(restores[destination], destination)
            except OSError as restore_error:
                failed_restores.add(restores.get(destination))
                restore_errors.append(f'{destination}: {restore_error}')
        if restore_errors:
            raise RuntimeError(
                f'Installation failed ({error}); restore from {backup_home}: '
                + '; '.join(restore_errors)
            ) from error
        raise
    finally:
        for temporary in (*staged.values(), *restores.values()):
            if temporary not in failed_restores:
                temporary.unlink(missing_ok=True)
    # Retired mod directories go last of all: the transaction's rollback copies
    # live inside them until the block above ends, so only now is a retired
    # directory empty exactly when it should be. Nothing is restored into one
    # after this point, so removing it cannot break a rollback.
    for directory in retired_dirs:
        if directory.is_dir() and not any(directory.iterdir()):
            directory.rmdir()
            pruned.append(directory)
    skill_link_results = []
    if skills_dir is not None:
        owned_skill_links, skill_link_results = sync_skill_links(
            app_home, skills_dir, skill_names, previous_skill_links)
        if owned_skill_links != planned_skill_links:
            if owned_skill_links:
                new_manifest['skill_links'] = owned_skill_links
            else:
                new_manifest.pop('skill_links', None)
            manifest_bytes = (json.dumps(new_manifest, indent=2) + '\n').encode()
            tmp_manifest = stage_file(manifest_path, manifest_bytes, '.sprig-new-', original_modes.get(manifest_path))
            os.replace(tmp_manifest, manifest_path)
    print(json.dumps({'app_home': str(app_home), 'agent_home': str(agent_home),
                      'backup': str(backup_home), 'installed_files': len(files),
                      'retired_files': len(deletions), 'retired_mod_dirs': len(pruned),
                      'protected_defaults': protected,
                      'skill_links': skill_link_results,
                      'keys_preserved': keys_preserved,
                      'settings_preserved': True}, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app-home', type=Path, default=Path(os.environ.get('HERDR_APP_HOME', Path.home() / '.config/herdr-app')))
    parser.add_argument('--agent-home', type=Path, default=Path(os.environ.get('PI_CODING_AGENT_DIR', Path.home() / '.omp/agent')))
    parser.add_argument('--skills-dir', type=Path, default=Path(os.environ.get('SPRIG_SKILLS_DIR', Path.home() / '.agents/skills')),
                        help='Canonical shared skills directory to link top-level Sprig skills into (symlinks on POSIX, junctions on Windows)')
    parser.add_argument('--no-skill-links', action='store_true',
                        help='Copy skills into app_home/skills without creating or removing links in --skills-dir')
    parser.add_argument('--backup-home', type=Path)
    parser.add_argument('--legacy-config', type=Path, help='Original Herdr config.toml (otherwise discover an unambiguous local config)')
    parser.add_argument('--legacy-machine-config', action='append', default=[], metavar='NAME=PATH',
                        help='Original config.toml for a named source machine; repeat for each machine')
    parser.add_argument('--legacy-key-source', choices=('local', 'server'), default='local',
                        help='Use local normal keys plus source commands (default), or full source-machine keys')
    args = parser.parse_args()
    backup = args.backup_home or Path.home() / '.local/state/herdr-app' / ('rowan-sidebar-backup-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))
    skills_target = None if args.no_skill_links else args.skills_dir
    install(args.app_home, args.agent_home, backup, args.legacy_config, args.legacy_machine_config, args.legacy_key_source, skills_dir=skills_target)
