import json
import multiprocessing as mp
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch, MagicMock
import sys
import native
import input_worker
from leases import Leases, Busy
from engine import Computer


def contender(root, queue):
    try:
        Leases(root).acquire('w-42','other',{'pid':42},30)
        queue.put('acquired')
    except Busy:
        queue.put('busy')


class LeaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.leases = Leases(self.tmp.name)
        self.lease = self.leases.acquire('w-42','one',{'pid':42},30)

    def test_two_processes_same_window_busy_other_window_available(self):
        q = mp.Queue()
        process = mp.Process(target=contender,args=(self.tmp.name,q))
        process.start()
        process.join(10)
        self.assertEqual(process.exitcode,0)
        self.assertEqual(q.get(timeout=2),'busy')
        self.assertEqual(self.leases.acquire('w-43','two',{},30)['owner'],'two')

    def test_wrong_owner_and_token_cannot_release(self):
        for owner,token in [('two',self.lease['token']),('one','wrong')]:
            with self.assertRaises(Busy):
                self.leases.release('w-42',owner,token)

    def test_identity_change_rejected(self):
        with self.assertRaisesRegex(Busy,'WINDOW_CHANGED'):
            self.leases.require('w-42','one',self.lease['token'],{'pid':43})

    def test_expired_inflight_operation_cannot_be_stolen(self):
        with self.leases.operation('w-42','one',self.lease['token']):
            with self.leases.db() as db:
                db.execute('UPDATE leases SET deadline=0')
            with self.assertRaises(Busy):
                self.leases.acquire('w-42','two',{},30)
        newer = self.leases.acquire('w-42','two',{},30)
        with self.assertRaises(Busy):
            self.leases.release('w-42','one',self.lease['token'])
        self.leases.release('w-42','two',newer['token'])

    def test_expired_owner_can_cleanup_but_not_renew(self):
        with self.leases.db() as db:
            db.execute('UPDATE leases SET deadline=0')
        with self.assertRaises(Busy):
            self.leases.renew('w-42','one',self.lease['token'])
        self.leases.release('w-42','one',self.lease['token'])


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.c = Computer(self.tmp.name)
        self.lease = self.c.leases.acquire('w-42','one',{'pid':42},30)
        self.args = ('one','w-42',self.lease['token'])

    @patch('engine.native.identity',return_value={'pid':42})
    @patch('engine.native.presence',return_value={'foreground':'w-42','idle_seconds':0})
    def test_active_user_blocks_semantic_write(self,*mocks):
        with self.assertRaisesRegex(RuntimeError,'USER_ACTIVE'), patch.object(self.c,'run') as run:
            self.c.action(*self.args,'click','@s123:e1')
        run.assert_not_called()

    @patch('engine.native.identity',return_value={'pid':42})
    def test_foreground_semantic_idle_boundary(self,*mocks):
        with patch('engine.native.presence',return_value={'foreground':'w-42','idle_seconds':4.999}), \
             patch.object(self.c,'run') as run:
            with self.assertRaisesRegex(RuntimeError,'USER_ACTIVE'):
                self.c.action(*self.args,'click','@s123:e1')
            run.assert_not_called()
        with patch('engine.native.presence',return_value={'foreground':'w-42','idle_seconds':5.0}), \
             patch.object(self.c,'run',return_value={'ok':True}) as run:
            self.assertTrue(self.c.action(*self.args,'click','@s123:e1')['ok'])
            self.assertNotIn('--headed',run.call_args.args[0])

    @patch('engine.native.identity',return_value={'pid':42})
    @patch('engine.native.presence',return_value={'foreground':'w-99','idle_seconds':0})
    def test_background_action_stdin_and_no_headed(self,*mocks):
        with patch.object(self.c,'run',return_value={'ok':True}) as run:
            self.c.action(*self.args,'set-value','@s123:e1','private text')
            args,kwargs = run.call_args
            self.assertEqual(args[0],['set-value','@s123:e1','--stdin'])
            self.assertEqual(kwargs['text'],'private text')

    def test_arbitrary_commands_refs_and_oversized_text_rejected(self):
        for action,ref,text in [('close-app','@s123:e1',None),('click','--headed',None),('set-value','@s123:e1','x'*131073)]:
            with self.assertRaises(ValueError):
                self.c.action(*self.args,action,ref,text)

    @patch('engine.native.identity',return_value={'pid':42})
    @patch('engine.native.guard_input',side_effect=RuntimeError('USER_ACTIVE'))
    def test_input_refused_releases_desktop_lock(self,*mocks):
        with self.assertRaisesRegex(RuntimeError,'USER_ACTIVE'), patch('engine.subprocess.run') as run:
            self.c.physical(*self.args,'key',value='enter')
        run.assert_not_called()
        self.assertNotIn('desktop-input',[r['resource'] for r in self.c.leases.status()])

    def test_input_macros_and_large_text_rejected(self):
        for action,value in [('key','{ctrl}a{enter}'),('text','a'*33)]:
            with self.assertRaises(ValueError):
                self.c.physical(*self.args,action,value=value)


class NativeGuardTests(unittest.TestCase):
    def test_foreground_and_recent_input_guard(self):
        for state, error in [({'idle_seconds':0,'foreground':'w-42'},'USER_ACTIVE'),
                             ({'idle_seconds':20,'foreground':'w-43'},'FOCUS_CHANGED')]:
            with patch('native.presence',return_value=state), self.assertRaisesRegex(RuntimeError,error):
                native.guard_input('w-42')

    def test_covered_point_never_clicks(self):
        service = MagicMock()
        user32 = MagicMock()
        user32.GetAncestor.return_value = 43
        payload = dict(window_id='w-42',identity={'pid':42},action='click',x=10,y=20)
        with patch.dict(sys.modules, {'windows_mcp.desktop.service':service}), \
             patch('input_worker.native.identity',return_value={'pid':42}), \
             patch('input_worker.native.guard_input'), \
             patch('input_worker.C.WinDLL',return_value=user32):
            with self.assertRaisesRegex(RuntimeError,'POINT_NOT_IN_TARGET'):
                input_worker.execute(payload)
        service.Desktop.click.assert_not_called()


class ReplayAndQueryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.c = Computer(root=self.tmp.name, backend='fake')
        with patch('engine.native.identity', return_value={'pid': 42}):
            self.token = self.c.acquire('codex:a', 'w-42')['token']
        self.args = ('codex:a', 'w-42', self.token)

    def tearDown(self):
        self.tmp.cleanup()

    @patch('engine.native.identity', return_value={'pid': 42})
    @patch('engine.native.presence', return_value={'foreground': 'w-99', 'idle_seconds': 10})
    def test_observe_scoped_flags_cache_hit_and_invalidation(self, *mocks):
        with patch.object(self.c, 'run', return_value={'ok': True, 'tree': []}) as run:
            r1 = self.c.observe(*self.args, depth=6, interactive_only=True, skeleton=True, surface='menu', root_ref='@s1:e2')
            self.assertFalse(r1.get('cache_hit', False))
            cmd = run.call_args.args[0]
            self.assertIn('--interactive-only', cmd)
            self.assertIn('--skeleton', cmd)
            self.assertIn('--surface', cmd)
            self.assertIn('menu', cmd)
            self.assertIn('--root', cmd)
            self.assertIn('@s1:e2', cmd)
            self.assertEqual(run.call_count, 1)

            r2 = self.c.observe(*self.args, depth=6, interactive_only=True, skeleton=True, surface='menu', root_ref='@s1:e2')
            self.assertTrue(r2.get('cache_hit'))
            self.assertEqual(run.call_count, 1)

            # Mutation invalidates the lease cache
            self.c.action(*self.args, 'click', '@s1:e2')
            r3 = self.c.observe(*self.args, depth=6, interactive_only=True, skeleton=True, surface='menu', root_ref='@s1:e2')
            self.assertFalse(r3.get('cache_hit', False))
            self.assertEqual(run.call_count, 3)

    @patch('engine.native.identity', return_value={'pid': 42})
    def test_query_find_get_is_wait_and_validation(self, *mocks):
        with patch.object(self.c, 'run', return_value={'ok': True}) as run:
            self.c.query(*self.args, mode='find', role='button', name='Save', native_id='btnSave', exact=True, limit=5)
            cmd = run.call_args.args[0]
            self.assertEqual(cmd[0], 'find')
            self.assertIn('--native-id', cmd)
            self.assertIn('--exact', cmd)
            self.assertNotIn('--headed', cmd)

            self.c.query(*self.args, mode='get', ref='@s1:e3', prop='value')
            self.assertEqual(run.call_args.args[0], ['get', '@s1:e3', '--property', 'value'])

            self.c.query(*self.args, mode='is', ref='@s1:e3', prop='enabled')
            self.assertEqual(run.call_args.args[0], ['is', '@s1:e3', '--property', 'enabled'])

            self.c.query(*self.args, mode='wait', ref='@s1:e3', predicate='actionable', timeout_ms=2000)
            self.assertEqual(run.call_args.args[0], ['wait', '--element', '@s1:e3', '--predicate', 'actionable', '--timeout', '2000'])

        with self.assertRaises(ValueError):
            self.c.query(*self.args, mode='find')
        with self.assertRaises(ValueError):
            self.c.query(*self.args, mode='get', ref='bad-ref', prop='text')

    @patch('engine.native.identity', return_value={'pid': 42})
    def test_replay_forbids_literal_text_and_path_traversal(self, *mocks):
        with self.assertRaises(ValueError):
            self.c.replay('codex:a', operation='save', recipe_id='../escape',
                          steps=[{'action': 'click', 'locator': {'role': 'button', 'name': 'OK'}}])
        with self.assertRaises(ValueError):
            self.c.replay('codex:a', operation='save', recipe_id='bad-secret',
                          steps=[{'action': 'set-value', 'text': 'secret123', 'locator': {'role': 'textfield', 'name': 'Pass'}}])
        with self.assertRaises(ValueError):
            self.c.replay('codex:a', operation='save', recipe_id='missing-param',
                          steps=[{'action': 'set-value', 'locator': {'role': 'textfield', 'name': 'Query'}}])

    @patch('engine.native.identity', return_value={'pid': 42})
    @patch('engine.native.presence', return_value={'foreground': 'w-99', 'idle_seconds': 10})
    def test_replay_exact_dry_run_and_run(self, *mocks):
        steps = [
            {'action': 'set-value', 'param': 'q', 'locator': {'role': 'textfield', 'name': 'Search', 'exact': True}},
            {'action': 'click', 'locator': {'role': 'button', 'name': 'Go', 'exact': True}},
        ]
        saved = self.c.replay('codex:a', operation='save', recipe_id='search-flow', steps=steps, description='Search')
        self.assertTrue(saved['ok'])
        self.assertEqual(len(self.c.replay('codex:a', operation='list')['recipes']), 1)

        def fake_query(owner, wid, tok, mode='find', **kw):
            if mode == 'find':
                if kw.get('name') == 'Search':
                    return {'ok': True, 'data': {'matches': [{'ref_id': '@s9:e1'}]}}
                if kw.get('name') == 'Go':
                    return {'ok': True, 'matches': [{'ref': '@s9:e2'}]}
            return {'ok': True}

        with patch.object(self.c, 'query', side_effect=fake_query), \
             patch.object(self.c, 'action', return_value={'ok': True}) as act:
            dr = self.c.replay(*self.args, operation='dry_run', recipe_id='search-flow', params={'q': 'hello'}, settle_ms=0)
            self.assertTrue(dr['ok'])
            self.assertEqual(dr['steps_completed'], 2)
            act.assert_not_called()

            res = self.c.replay(*self.args, operation='run', recipe_id='search-flow', params={'q': 'hello'}, settle_ms=0)
            self.assertTrue(res['ok'])
            self.assertEqual(res['steps_completed'], 2)
            self.assertEqual(act.call_count, 2)
            self.assertEqual(act.call_args_list[0].kwargs['text'], 'hello')

    @patch('engine.native.identity', return_value={'pid': 42})
    @patch('engine.native.presence', return_value={'foreground': 'w-42', 'idle_seconds': 0})
    def test_replay_aborts_immediately_on_user_active_without_retry(self, *mocks):
        steps = [{'action': 'click', 'locator': {'role': 'button', 'name': 'Go', 'exact': True}}]
        self.c.replay('codex:a', operation='save', recipe_id='click-go', steps=steps)
        with patch.object(self.c, 'query', return_value={'ok': True, 'matches': [{'ref': '@s9:e2'}]}) as q:
            res = self.c.replay(*self.args, operation='run', recipe_id='click-go', max_retries=3, settle_ms=0)
        self.assertFalse(res['ok'])
        self.assertIn('USER_ACTIVE', res['error'])
        self.assertEqual(res['replay_meta']['retries'], 0)
        self.assertEqual(q.call_count, 1)

    @patch('engine.native.identity', return_value={'pid': 42})
    @patch('engine.native.presence', return_value={'foreground': 'w-99', 'idle_seconds': 10})
    def test_replay_aborts_on_backend_timeout_and_structured_query_refusal(self, *mocks):
        steps = [{'action': 'click', 'locator': {'role': 'button', 'name': 'Submit', 'native_id': 'btnSub', 'exact': True}}]
        self.c.replay('codex:a', operation='save', recipe_id='submit-btn', steps=steps)

        # 1. BACKEND_TIMEOUT during action has unknown delivery -> must abort immediately (1 action call, 0 retries)
        with patch.object(self.c, 'query', return_value={'ok': True, 'matches': [{'ref': '@s9:e5'}]}), \
             patch.object(self.c, 'action', side_effect=RuntimeError('BACKEND_TIMEOUT: child stopped')) as act:
            res = self.c.replay(*self.args, operation='run', recipe_id='submit-btn', max_retries=3, settle_ms=0)
        self.assertFalse(res['ok'])
        self.assertIn('BACKEND_TIMEOUT', res['error'])
        self.assertEqual(res['replay_meta']['retries'], 0)
        self.assertEqual(act.call_count, 1)

        # 2. Structured refusal in find ({ok: False, error: "USER_ACTIVE: ..."}) must NOT fall back or execute action
        with patch.object(self.c, 'query', side_effect=[
                {'ok': False, 'error': 'USER_ACTIVE: target is being used'},
                {'ok': True, 'matches': [{'ref': '@s9:e5'}]},
             ]) as q, \
             patch.object(self.c, 'action', return_value={'ok': True}) as act2:
            res2 = self.c.replay(*self.args, operation='run', recipe_id='submit-btn', max_retries=3, settle_ms=0)
        self.assertFalse(res2['ok'])
        self.assertIn('USER_ACTIVE', res2['error'])
        self.assertEqual(q.call_count, 1)
        act2.assert_not_called()


    def test_ambiguous_or_incomplete_find_never_writes(self):
        steps = [{'action': 'click', 'locator': {'name': 'Save'}}]
        self.c.replay('a', operation='save', recipe_id='save', steps=steps)
        match = {'ref_id': '@s7:e1'}
        for data in ({'matches': [match, match]}, {'matches': [match], 'truncated': True},
                     {'matches': [match], 'total_matches': 3}):
            with patch.object(self.c, 'query', return_value={'ok': True, 'data': data}), \
                    patch.object(self.c, 'action') as act:
                result = self.c.replay(*self.args, operation='run', recipe_id='save')
                self.assertEqual(result['error'], 'AMBIGUOUS_LOCATOR')
                act.assert_not_called()

    def test_retry_empty_lookup_only_and_report_partial_progress(self):
        step = {'action': 'click', 'locator': {'name': 'Next'}}
        self.c.replay('a', operation='save', recipe_id='next', steps=[step, step])
        target = {'ok': True, 'matches': [{'ref': '@s2:e3'}]}
        with patch.object(self.c, 'query', side_effect=[{'ok': True, 'matches': []}, target, target]), \
                patch.object(self.c, 'action', side_effect=[{'ok': True}, {'ok': False}]) as act:
            result = self.c.replay(*self.args, operation='run', recipe_id='next', settle_ms=0)
            self.assertFalse(result['ok'])
            self.assertEqual(result['steps_completed'], 1)
            self.assertEqual(result['replay_meta']['retries'], 1)
            self.assertEqual(act.call_count, 2)

    def test_params_checked_before_any_action_and_kept_out_of_recipe(self):
        steps = [{'action': 'click', 'locator': {'name': 'Start'}},
                 {'action': 'set-value', 'param': 'sample', 'locator': {'native_id': 'sampleField'}}]
        self.c.replay('a', operation='save', recipe_id='form', steps=steps)
        with patch.object(self.c, 'query') as query:
            with self.assertRaises(ValueError):
                self.c.replay(*self.args, operation='run', recipe_id='form')
            query.assert_not_called()
            query.return_value = {'ok': True, 'matches': [{'ref_id': '@s1:e1'}]}
            with patch.object(self.c, 'action', return_value={'ok': True}):
                result = self.c.replay(*self.args, operation='run', recipe_id='form',
                                       params={'sample': 'local-only-test'})
            self.assertTrue(result['ok'])
            doc = self.c.replay('a', operation='inspect', recipe_id='form')
            self.assertNotIn('local-only-test', json.dumps([doc, result]))


class RoutingTests(unittest.TestCase):
    def test_aliases_catalog_and_exact_id(self):
        from routing import PROFILES, route
        self.assertEqual(len(route()['profiles']), len(PROFILES))
        for profile in PROFILES:
            for name in [profile['app'], *profile['aliases']]:
                result = route(name, profile['candidates'])
                self.assertEqual(result['matched'], profile['candidates'])
                self.assertTrue(result['verify'])
        self.assertEqual(route('XLSX', ['excel-mcp'])['matched'], ['excel-mcp'])
        self.assertEqual(route('private-plugin', ['private-plugin'])['matched'], ['private-plugin'])

    def test_refusals_and_absent_server(self):
        from routing import route
        for server in ['windows_mcp', 'yandex-browser']:
            self.assertFalse(route(server, [server])['ok'])
        self.assertFalse(route('Photoshop')['inventory_supplied'])
        self.assertEqual(route('Photoshop', ['photoshop-beta'])['matched'], [])
        self.assertEqual(route('unknown', [])['next_step'], 'check_native_capabilities')
        with self.assertRaises(ValueError):
            route('test', ['http://example.invalid'])


if __name__ == '__main__':
    unittest.main()
