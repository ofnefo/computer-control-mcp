"""Replay durable UIA locators. Retry only reads that found no target."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import time
import tempfile

RECIPE_ID_RE = re.compile(r'^[a-z0-9][a-z0-9_-]{0,63}$')
PARAM_RE = re.compile(r'^[a-zA-Z_][a-zA-Z0-9_]{0,63}$')
ALLOWED_REPLAY_ACTIONS = {
    'click', 'set-value', 'clear', 'select', 'toggle',
    'check', 'uncheck', 'expand', 'collapse', 'scroll-to', 'wait',
}
LOCATOR_KEYS = ('role', 'name', 'native_id', 'description')


def validate_recipe_id(recipe_id: str) -> str:
    if not isinstance(recipe_id, str) or not RECIPE_ID_RE.fullmatch(recipe_id) or os.path.isreserved(recipe_id):
        raise ValueError('recipe_id must match ^[a-z0-9][a-z0-9_-]{0,63}$')
    return recipe_id


def validate_step(step: dict, idx: int) -> dict:
    if not isinstance(step, dict):
        raise ValueError(f'step[{idx}] must be an object')
    action = step.get('action')
    if action not in ALLOWED_REPLAY_ACTIONS:
        raise ValueError(f'step[{idx}] unsupported action: {action!r}')
    if 'text' in step and step['text'] is not None:
        raise ValueError(
            f'step[{idx}] must not store literal text in recipe; use "param" placeholder instead'
        )
    if action == 'set-value':
        param = step.get('param')
        if not isinstance(param, str) or not PARAM_RE.fullmatch(param):
            raise ValueError(f'step[{idx}] set-value requires valid "param" name (never literal text)')
    loc = step.get('locator')
    if not isinstance(loc, dict) or not any(loc.get(k) for k in ('native_id', 'name')):
        raise ValueError(f'step[{idx}] requires native_id or name')
    if set(loc) - set(LOCATOR_KEYS) - {'exact'} or loc.get('exact', True) is not True:
        raise ValueError('Only exact role, name, native_id and description are supported')
    clean_loc = {k: loc[k] for k in LOCATOR_KEYS if k in loc}
    for value in clean_loc.values():
        if not isinstance(value, str) or not value.strip() or len(value) > 512 or re.search(r'@s\w+:e\d+', value):
            raise ValueError('Expected a stable, nonempty UI label')
    cleaned: dict = {'action': action, 'locator': clean_loc}
    if action == 'set-value':
        cleaned['param'] = step['param']
    if action == 'wait':
        pred = step.get('predicate', 'exists')
        if pred not in {'exists', 'enabled', 'visible', 'actionable'}:
            raise ValueError(f'step[{idx}] invalid wait predicate: {pred!r}')
        cleaned['predicate'] = pred
        timeout_ms = step.get('timeout_ms', 5000)
        if type(timeout_ms) is not int or not 100 <= timeout_ms <= 15000:
            raise ValueError(f'step[{idx}] wait timeout_ms must be 100..15000')
        cleaned['timeout_ms'] = timeout_ms
    return cleaned


class RecipeStore:
    def __init__(self, root: Path):
        self.root = Path(root)

    def _path(self, recipe_id: str) -> Path:
        rid = validate_recipe_id(recipe_id)
        return self.root / f'{rid}.json'

    def list_recipes(self) -> list[dict]:
        if not self.root.is_dir():
            return []
        items = []
        for p in sorted(self.root.glob('*.json')):
            try:
                data = self.load(p.stem)
            except (OSError, ValueError, TypeError, AttributeError):
                continue
            items.append({
                'id': data.get('id', p.stem),
                'description': data.get('description', ''),
                'app_hint': data.get('app_hint', ''),
                'step_count': len(data.get('steps') or []),
                'updated_at': data.get('updated_at'),
            })
        return items

    def load(self, recipe_id: str) -> dict:
        path = self._path(recipe_id)
        if not path.is_file():
            raise FileNotFoundError(f'RECIPE_NOT_FOUND: {recipe_id}')
        doc = json.loads(path.read_text(encoding='utf-8'))
        steps = doc.get('steps')
        if (doc.get('version') != 1 or doc.get('id') != recipe_id or
                not isinstance(steps, list) or not 1 <= len(steps) <= 30):
            raise ValueError('Invalid recipe')
        doc['steps'] = [validate_step(s, i) for i, s in enumerate(steps)]
        return doc

    def save(self, recipe_id: str, steps: list[dict], description: str = '', app_hint: str = '') -> dict:
        rid = validate_recipe_id(recipe_id)
        if not isinstance(steps, list) or not steps or len(steps) > 30:
            raise ValueError('steps must be a non-empty list of 1..30 steps')
        clean_steps = [validate_step(s, i) for i, s in enumerate(steps)]
        self.root.mkdir(parents=True, exist_ok=True)
        doc = {
            'version': 1,
            'id': rid,
            'description': str(description or '')[:240],
            'app_hint': str(app_hint or '')[:120],
            'updated_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
            'steps': clean_steps,
        }
        with tempfile.NamedTemporaryFile(dir=self.root, mode='w', encoding='utf8',
                                         delete=False) as tmp:
            json.dump(doc, tmp, ensure_ascii=False, indent=2)
            tmp.write('\n')
        Path(tmp.name).replace(self._path(rid))
        return {'ok': True, 'recipe': doc}

    def delete(self, recipe_id: str) -> dict:
        path = self._path(recipe_id)
        if not path.is_file():
            return {'ok': False, 'error': f'RECIPE_NOT_FOUND: {recipe_id}'}
        path.unlink()
        return {'ok': True, 'deleted': recipe_id}


def resolve(computer, args, locator):
    response = computer.query(*args, mode='find', exact=True, limit=2, **locator)
    if not response.get('ok'):
        raise RuntimeError(response.get('error', 'QUERY_FAILED'))
    data = response.get('data', response)
    matches = data['matches']
    if data.get('truncated') or data.get('total_matches', len(matches)) > 1 or len(matches) > 1:
        raise RuntimeError('AMBIGUOUS_LOCATOR')
    if not matches:
        return None
    ref = matches[0].get('ref_id') or matches[0].get('ref')
    if not isinstance(ref, str) or not re.fullmatch(r'@s[A-Za-z0-9]+:e[0-9]+', ref):
        raise RuntimeError('INVALID_REF')
    return ref


def run_recipe(computer, store, owner, window_id, token, recipe_id, params=None,
               max_retries=2, settle_ms=150, dry_run=False):
    if not 0 <= max_retries <= 3 or not 0 <= settle_ms <= 1000:
        raise ValueError('max_retries 0..3, settle_ms 0..1000')
    steps = store.load(recipe_id)['steps']
    params = params or {}
    for step in steps:
        if step['action'] == 'set-value' and not dry_run:
            value = params.get(step['param'])
            if not isinstance(value, str) or len(value.encode('utf8')) > 131072:
                raise ValueError('Missing or oversized runtime parameter')
    args = (owner, window_id, token)
    report = dict(ok=True, recipe_id=recipe_id, dry_run=dry_run, steps=[],
                  steps_total=len(steps), steps_completed=0, replay_meta={'retries': 0})
    for i, step in enumerate(steps):
        action = step['action']
        item = dict(index=i, action=action, ok=False)
        report['steps'].append(item)
        try:
            for attempt in range(max_retries + 1):
                if attempt:
                    report['replay_meta']['retries'] += 1
                    time.sleep(settle_ms / 1000)
                ref = resolve(computer, args, step['locator'])
                if ref:
                    break
            if not ref:
                raise RuntimeError('LOCATOR_NOT_FOUND')
            if not dry_run:
                if action == 'wait':
                    result = computer.query(*args, mode='wait', ref=ref,
                                            predicate=step['predicate'], timeout_ms=step['timeout_ms'])
                else:
                    value = params[step['param']] if action == 'set-value' else None
                    result = computer.action(*args, action, ref, text=value)
                if not result.get('ok'):
                    raise RuntimeError(result.get('error', 'ACTION_FAILED'))
            item['ok'] = True
            report['steps_completed'] += 1
        except Exception as exc:
            # Never include backend payloads or runtime parameter values in this report.
            code = str(exc).split(':', 1)[0]
            if not re.fullmatch('[A-Z_]{2,48}', code):
                code = 'STEP_FAILED'
            report.update(ok=False, error=code)
            break
    return report
