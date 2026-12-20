"""One scoped entry point for native Windows computer use (CLI and MCP)."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

from leases import Leases
import native
import replay as replay_mod
from routing import route

# All cooperating clients for this Windows user must share the same state directory.
STATE = Path(os.environ.get('COMPUTER_CONTROL_STATE') or
             str(Path(os.environ.get('LOCALAPPDATA') or Path.home()) / 'computer-control-mcp'))
BACKEND = Path(os.environ.get('COMPUTER_CONTROL_BACKEND') or
               str(Path(__file__).resolve().parent / 'vendor' / 'agent-desktop.exe'))
PYTHON = Path(sys.executable)
SEMANTIC = {'click', 'set-value', 'clear', 'select', 'toggle', 'check', 'uncheck', 'expand', 'collapse', 'scroll-to'}
REF_RE = re.compile(r'@s[a-zA-Z0-9]+:e[0-9]+')
SURFACES = {'window', 'focused', 'menu', 'menubar', 'sheet', 'popover', 'alert', 'toolbar'}
GET_PROPS = {'text', 'value', 'title', 'bounds', 'role', 'states'}
IS_PROPS = {'visible', 'enabled', 'checked', 'focused', 'expanded', 'selected'}
WAIT_PREDS = {'exists', 'enabled', 'visible', 'actionable', 'value'}
SNAPSHOT_CACHE_TTL = 1.0


class Computer:
    def __init__(self, root=STATE, backend=BACKEND):
        self.root = Path(root)
        self.leases = Leases(self.root / 'leases')
        self.backend = Path(backend)
        self.recipes = replay_mod.RecipeStore(self.root / 'recipes')
        self._snapshot_cache = None

    def invalidate_cache(self):
        self._snapshot_cache = None

    def run(self, args, token='read', text=None, timeout=35):
        env = {k:v for k,v in os.environ.items() if not k.startswith('AGENT_DESKTOP_')}
        env.update(AGENT_DESKTOP_HOME=str(self.root / 'backend'), PYTHONUTF8='1')
        session = 'pc-' + hashlib.sha256(token.encode()).hexdigest()[:24]
        command = [str(self.backend), '--session', session, *args]
        try:
            proc = subprocess.run(command, input=text, capture_output=True, encoding='utf-8',
                                  errors='replace', timeout=timeout, env=env,
                                  creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        except subprocess.TimeoutExpired:
            raise RuntimeError('BACKEND_TIMEOUT: child stopped; delivery may be unknown, observe before retry') from None
        try:
            result = json.loads(proc.stdout)
        except ValueError:
            raise RuntimeError(f'BACKEND_ERROR: exit {proc.returncode}; no JSON result') from None
        if proc.returncode and result.get('ok'):
            raise RuntimeError('BACKEND_ERROR: inconsistent process exit')
        return result

    def windows(self):
        return self.run(['list-windows'])

    def status(self):
        return dict(backend=str(self.backend), available=self.backend.is_file(),
                    presence=native.presence(), leases=self.leases.status(),
                    physical_policy='one foreground action, idle >=5s, exclusive desktop lease; never automatic focus',
                    coordination='cooperative; old raw tools and human input are not blocked')

    def acquire(self, owner, window_id, ttl=120):
        return self.leases.acquire(window_id, owner, native.identity(window_id), ttl)

    def observe(self, owner, window_id, token, depth=8, interactive_only=False, skeleton=False,
                surface='window', root_ref=None, use_cache=True):
        if not 1 <= depth <= 20:
            raise ValueError('depth must be 1..20')
        if surface not in SURFACES:
            raise ValueError(f'surface must be one of {sorted(SURFACES)}')
        if root_ref is not None and not REF_RE.fullmatch(root_ref):
            raise ValueError('root_ref must be a qualified ref from this lease\'s latest snapshot')
        cache_key = (token, window_id, depth, bool(interactive_only), bool(skeleton), surface, root_ref)
        with self.leases.operation(window_id, owner, token, native.identity(window_id)):
            now = time.monotonic()
            cached = self._snapshot_cache
            if use_cache and cached and cached[0] == cache_key and now - cached[1] <= SNAPSHOT_CACHE_TTL:
                return dict(cached[2], cache_hit=True)
            self.invalidate_cache()
            args = ['snapshot', '--window-id', window_id, '--max-depth', str(depth),
                    '--include-bounds', '--compact', '--timeout-ms', '10000']
            if interactive_only:
                args.append('--interactive-only')
            if skeleton:
                args.append('--skeleton')
            if surface != 'window':
                args.extend(['--surface', surface])
            if root_ref is not None:
                args.extend(['--root', root_ref])
            result = self.run(args, token)
            if isinstance(result, dict) and result.get('ok'):
                self._snapshot_cache = (cache_key, time.monotonic(), dict(result))
            return result

    def query(self, owner, window_id, token, mode, role=None, name=None, native_id=None,
              text=None, value=None, description=None, exact=False, ref=None,
              prop=None, predicate='exists', root_ref=None, surface='window',
              limit=20, timeout_ms=5000):
        """Read-only UIA query (find / get / is / wait) scoped to an owned window lease."""
        if mode not in {'find', 'get', 'is', 'wait'}:
            raise ValueError('mode must be find, get, is, or wait')
        if surface not in SURFACES:
            raise ValueError(f'surface must be one of {sorted(SURFACES)}')
        if root_ref is not None and not REF_RE.fullmatch(root_ref):
            raise ValueError('root_ref must be a qualified ref from this lease')
        if ref is not None and not REF_RE.fullmatch(ref):
            raise ValueError('ref must be a qualified ref from this lease')
        with self.leases.operation(window_id, owner, token, native.identity(window_id)):
            self.invalidate_cache()
            if mode == 'find':
                if not any(v is not None and str(v) != '' for v in (role, name, native_id, text, value, description)):
                    raise ValueError('find requires at least one of role, name, native_id, text, value, description')
                if not 1 <= limit <= 50:
                    raise ValueError('limit must be 1..50')
                args = ['find', '--window-id', window_id, '--limit', str(limit), '--timeout-ms', str(min(max(timeout_ms, 500), 15000))]
                if role:
                    args.extend(['--role', str(role)])
                if name:
                    args.extend(['--name', str(name)])
                if native_id:
                    args.extend(['--native-id', str(native_id)])
                if text:
                    args.extend(['--text', str(text)])
                if value:
                    args.extend(['--value', str(value)])
                if description:
                    args.extend(['--description', str(description)])
                if exact:
                    args.append('--exact')
                if root_ref:
                    args.extend(['--root', root_ref])
                if surface != 'window':
                    args.extend(['--surface', surface])
                return self.run(args, token)
            if mode == 'get':
                if not ref:
                    raise ValueError('get requires ref')
                p = prop or 'text'
                if p not in GET_PROPS:
                    raise ValueError(f'get prop must be one of {sorted(GET_PROPS)}')
                return self.run(['get', ref, '--property', p], token)
            if mode == 'is':
                if not ref:
                    raise ValueError('is requires ref')
                p = prop or 'visible'
                if p not in IS_PROPS:
                    raise ValueError(f'is prop must be one of {sorted(IS_PROPS)}')
                return self.run(['is', ref, '--property', p], token)
            # mode == 'wait'
            if not 100 <= timeout_ms <= 15000:
                raise ValueError('wait timeout_ms must be 100..15000')
            if ref:
                if predicate not in WAIT_PREDS:
                    raise ValueError(f'wait predicate must be one of {sorted(WAIT_PREDS)}')
                args = ['wait', '--element', ref, '--predicate', predicate, '--timeout', str(timeout_ms)]
                if predicate == 'value':
                    if value is None:
                        raise ValueError('value predicate requires an expected value')
                    args.extend(['--value', str(value)])
                return self.run(args, token, timeout=max(20, int(timeout_ms / 1000) + 10))
            if text:
                # The backend's global wait --text cannot guarantee window scope.
                end = time.monotonic() + timeout_ms / 1000
                while True:
                    remaining = max(1, int((end - time.monotonic()) * 1000))
                    args = ['find', '--window-id', window_id, '--text', text, '--limit', '1',
                            '--timeout-ms', str(remaining), '--surface', surface]
                    if root_ref:
                        args.extend(['--root', root_ref])
                    result = self.run(args, token, timeout=remaining / 1000 + 2)
                    if not result.get('ok') or result.get('data', {}).get('matches'):
                        return result
                    if time.monotonic() >= end:
                        return {'ok': False, 'error': 'WAIT_TIMEOUT'}
                    time.sleep(min(.12, max(0, end - time.monotonic())))
            raise ValueError('wait requires ref or text')

    def action(self, owner, window_id, token, action, ref, text=None):
        if action not in SEMANTIC:
            raise ValueError('Unsupported semantic action; see computer_action schema')
        if not REF_RE.fullmatch(ref):
            raise ValueError('Use a qualified ref from this lease\'s latest snapshot')
        if text is not None and (action != 'set-value' or len(text.encode('utf-8')) > 131072):
            raise ValueError('text is only for set-value (maximum 128 KiB)')
        if action == 'set-value' and text is None:
            raise ValueError('set-value requires text (empty string clears)')
        with self.leases.operation(window_id, owner, token, native.identity(window_id)):
            state = native.presence()
            if state['foreground'] == window_id and state['idle_seconds'] < 5:
                raise RuntimeError('USER_ACTIVE: target is being used; choose a background window or wait')
            args = [action, ref]
            if action == 'set-value':
                args.append('--stdin')
            # Never --headed: unsupported UIA patterns fail instead of silently stealing input.
            try:
                return self.run(args, token, text=text)
            finally:
                self.invalidate_cache()

    def replay(self, owner, window_id=None, token=None, operation='list', recipe_id=None,
               steps=None, params=None, description='', app_hint='', max_retries=2, settle_ms=150):
        """Manage or run deterministic UIA replay recipes (no literal secrets on disk)."""
        if operation == 'list':
            return {'ok': True, 'recipes': self.recipes.list_recipes()}
        if operation == 'inspect':
            return {'ok': True, 'recipe': self.recipes.load(recipe_id)}
        if operation == 'save':
            return self.recipes.save(recipe_id, steps, description=description, app_hint=app_hint)
        if operation == 'delete':
            return self.recipes.delete(recipe_id)
        if operation in {'run', 'dry_run'}:
            if not window_id or not token:
                raise ValueError(f'{operation} requires window_id and token')
            return replay_mod.run_recipe(
                self, self.recipes, owner, window_id, token, recipe_id,
                params=params, max_retries=max_retries, settle_ms=settle_ms,
                dry_run=(operation == 'dry_run'),
            )
        raise ValueError('operation must be list, inspect, save, delete, run, or dry_run')

    def screenshot(self, owner, window_id, token):
        with self.leases.operation(window_id, owner, token, native.identity(window_id)):
            folder = self.root / 'captures'
            folder.mkdir(exist_ok=True)
            path = folder / (hashlib.sha256(token.encode()).hexdigest()[:12] + '-' + str(time.time_ns()) + '.png')
            result = self.run(['screenshot', '--window-id', window_id, str(path)], token)
            if result.get('ok') and path.is_file():
                result['capture_path'] = str(path)
            return result

    def physical(self, owner, window_id, token, action, x=None, y=None, value=None):
        """Bounded Windows-MCP fallback. No macros, held buttons, app launch or process kill."""
        if action not in {'click', 'right-click', 'key', 'text'}:
            raise ValueError('Physical action must be click, right-click, key or text')
        if action in {'click', 'right-click'} and (type(x) is not int or type(y) is not int):
            raise ValueError('click needs integer physical screen coordinates x,y')
        if action == 'key' and (not value or not re.fullmatch(r'[a-zA-Z0-9+_-]{1,60}', value)):
            raise ValueError('key needs a single chord such as ctrl+s or escape')
        if action == 'text' and (not isinstance(value, str) or len(value) > 32):
            raise ValueError('physical text: maximum 32 characters per call; prefer semantic set-value')
        with self.leases.operation(window_id, owner, token, native.identity(window_id)):
            desktop = self.leases.acquire('desktop-input', owner, {}, 10)
            try:
                with self.leases.operation('desktop-input', owner, desktop['token']):
                    native.guard_input(window_id)
                    payload = dict(window_id=window_id, identity=native.identity(window_id),
                                   action=action, x=x, y=y, value=value)
                    try:
                        proc = subprocess.run([str(PYTHON), '-X', 'utf8', '-B', str(Path(__file__).with_name('input_worker.py'))],
                                              input=json.dumps(payload), capture_output=True, encoding='utf-8',
                                              timeout=8, creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                    except subprocess.TimeoutExpired:
                        raise RuntimeError('INPUT_TIMEOUT: child stopped; inspect before retrying (delivery unknown)') from None
                    if proc.returncode:
                        raise RuntimeError('INPUT_REFUSED: ' + proc.stdout.strip()[:300])
                    return json.loads(proc.stdout)
            finally:
                self.invalidate_cache()
                self.leases.release('desktop-input', owner, desktop['token'])


def main():
    """JSON request on stdin keeps entered text and lease tokens out of process arguments."""
    request = json.load(sys.stdin)
    command = request.pop('command')
    computer = Computer()
    routes = {k:getattr(computer,k) for k in ('windows','status','acquire','observe','query','action','replay','screenshot','physical')}
    routes.update(route=route, renew=computer.leases.renew, release=computer.leases.release)
    if command not in routes:
        raise ValueError('Unknown command')
    print(json.dumps(routes[command](**request), ensure_ascii=False))


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(json.dumps(dict(ok=False,error=str(exc)), ensure_ascii=False))
        sys.exit(1)
