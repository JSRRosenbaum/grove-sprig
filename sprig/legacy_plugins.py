#!/usr/bin/env python3
"""Bridge legacy custom commands and worktree actions to Sprig."""
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path


def custom_env(request):
    env = os.environ.copy()
    for key, field in (('HERDR_ACTIVE_WORKSPACE_ID', 'space'),
                       ('HERDR_ACTIVE_TAB_ID', 'tab'),
                       ('HERDR_ACTIVE_PANE_ID', 'pane'),
                       ('HERDR_ACTIVE_PANE_CWD', 'cwd')):
        if isinstance(request.get(field), str):
            env[key] = request[field]
    return env


def shell_argv(command):
    if os.name == 'nt':
        return [os.environ.get('ComSpec', 'cmd.exe'), '/d', '/c', command]
    return ['/bin/sh', '-lc', command]


def custom_shell_run(request):
    cwd, command = request.get('cwd'), request.get('command')
    if not isinstance(cwd, str) or not os.path.isdir(cwd):
        raise RuntimeError('Source pane folder is unavailable')
    if not isinstance(command, str) or not command.strip():
        raise RuntimeError('Custom command is empty')
    # An explicitly named absolute program should not silently disappear.
    try:
        words = shlex.split(command, posix=os.name != 'nt')
    except ValueError:
        words = []
    if words and os.path.isabs(words[0]) and not os.path.isfile(words[0]):
        raise RuntimeError(f'Custom command executable does not exist: {words[0]}')
    subprocess.Popen(shell_argv(command), cwd=cwd, env=custom_env(request),
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)
    return {'ok': True}


def custom_command(request):
    command, kind, pane = request.get('command'), request.get('type'), request.get('pane')
    if not isinstance(command, str) or not command.strip():
        raise RuntimeError('Custom command is empty')
    if kind not in ('shell', 'pane', 'popup'):
        raise RuntimeError(f'Unknown custom command type: {kind!r}')
    fields = {key: request.get(key) for key in ('command', 'space', 'tab', 'pane', 'cwd')}
    if kind == 'shell':
        if request['local']:
            return custom_shell_run(fields)
        machine, core = request.get('machine'), request.get('core')
        if not isinstance(machine, str) or not machine or not isinstance(core, str) or not core:
            raise RuntimeError('Remote custom command requires a machine and core executable')
        source = Path(__file__).read_text(encoding='utf-8')
        result = subprocess.run([core, 'exec', '--on', machine, 'python3', '-c', source,
                                 '--custom-shell', json.dumps(fields, ensure_ascii=False)],
                                text=True, capture_output=True)
        if result.returncode:
            raise RuntimeError(result.stderr.strip() or result.stdout.strip() or 'Remote custom command failed')
        try:
            response = json.loads(result.stdout)
        except json.JSONDecodeError as error:
            raise RuntimeError('Remote custom command returned invalid JSON') from error
        if not response.get('ok'):
            raise RuntimeError(response.get('error', 'Remote custom command failed'))
        return response
    if not isinstance(pane, str) or not pane:
        raise RuntimeError('Custom command requires a source pane')
    source = Path(__file__).read_text(encoding='utf-8')
    python = sys.executable if request['local'] else 'python3'
    argv = [python, '-c', source, '--custom-ui', json.dumps(fields, ensure_ascii=False)]
    launch = {'pane': pane, 'placement': kind, 'argv': argv}
    if kind == 'pane':
        launch.update({'direction': 'right', 'zoom': True})
    else:
        for key in ('width', 'height'):
            if request.get(key) is not None:
                launch[key] = request[key]
    return {'ok': True, 'launch': launch}


def dispatch(request):
    action = request.get('action')
    if not isinstance(request.get('local'), bool):
        raise RuntimeError('Missing source machine ownership')
    if request['local'] != (request.get('machine') is None):
        raise RuntimeError('Source machine ownership is inconsistent')
    if action == 'shell':
        return custom_command(request)
    if action in ('worktrunk.open', 'worktrunk.open-current', 'workthreads.menu'):
        import legacy_worktrees
        return legacy_worktrees.dispatch(request)
    raise RuntimeError(f'Legacy action {action!r} was dropped; it was not run')


def main():
    if len(sys.argv) == 3 and sys.argv[1] == '--custom-shell':
        try:
            response = custom_shell_run(json.loads(sys.argv[2]))
        except (OSError, ValueError, RuntimeError) as error:
            response = {'ok': False, 'error': str(error)}
        print(json.dumps(response, ensure_ascii=False))
        return
    if len(sys.argv) == 3 and sys.argv[1] == '--custom-ui':
        request = json.loads(sys.argv[2])
        cwd = request.get('cwd')
        if not isinstance(cwd, str) or not os.path.isdir(cwd):
            raise RuntimeError('Source pane folder is unavailable')
        os.chdir(cwd)
        argv = shell_argv(request['command'])
        os.execvpe(argv[0], argv, custom_env(request))
    try:
        request = json.load(sys.stdin)
        if not isinstance(request, dict):
            raise ValueError('Expected a JSON object')
        response = dispatch(request)
    except (OSError, ValueError, RuntimeError, ImportError) as error:
        response = {'ok': False, 'error': str(error)}
    print(json.dumps(response, ensure_ascii=False))


if __name__ == '__main__':
    main()
