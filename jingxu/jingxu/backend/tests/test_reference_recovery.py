import asyncio
import os
import tempfile
import unittest
from unittest.mock import Mock, patch

from core.agents.reference_agent import ReferenceGeneratorAgent


class ReferenceRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.agent = ReferenceGeneratorAgent()
        self.segment = {'segment_id': 'seg_1', 'shots': [{'content': 'a quiet scene'}]}
        self.paths = []
        self.agent._list_versions = Mock(side_effect=lambda *args: list(self.paths))
        self.agent._next_version_path = Mock(side_effect=lambda *args: os.path.join(self.tmp.name, f'seg_1_v{len(self.paths)+1}.jpg'))
        self.client = Mock()
        self.agent._select_best_with_vlm = Mock(return_value=(None, None))

    def tearDown(self):
        self.tmp.cleanup()

    def generate(self):
        path = os.path.join(self.tmp.name, f'seg_1_v{len(self.paths)+1}.jpg')
        open(path, 'wb').close()
        self.paths.append(path)
        return [path]

    def run_one(self, **kwargs):
        return self.agent._generate_one(self.client, 'session', self.segment, 'original', [], 'anime', 'aihubmix/image', 'aihubmix/image', **kwargs)

    def test_cancel_after_checkpoint_keeps_id_in_failure_result(self):
        cancelled = False
        events = []
        self.agent.set_cancellation_check(lambda: cancelled)
        self.agent.set_progress_callback(lambda phase, desc, pct, data: events.append(data))
        def generate(**kwargs):
            nonlocal cancelled
            cancelled = True
            kwargs['task_callback']({'id': 'in-flight-task'})
            return self.generate()
        self.client.generate_image.side_effect = generate
        _, path, result = self.run_one()
        self.assertEqual(result['task_id'], 'in-flight-task')
        self.assertEqual(result['task_model'], 'aihubmix/image')
        self.assertTrue(result['recoverable'])
        self.assertEqual(self.client.generate_image.call_count, 1)

    def test_local_save_failure_preserves_registered_task_for_download_recovery(self):
        def generate(**kwargs):
            kwargs['task_callback']({'id': 'completed-task', 'status': 'completed'})
            return [os.path.join(self.tmp.name, 'download.png')]
        self.client.generate_image.side_effect = generate
        with patch('core.agents.reference_agent.os.rename', side_effect=OSError('disk unavailable')):
            _, path, result = self.run_one()
        self.assertIsNone(path)
        self.assertEqual(result['task_id'], 'completed-task')
        self.assertEqual(result['task_model'], 'aihubmix/image')
        self.assertTrue(result['recoverable'])
        self.assertEqual(self.client.generate_image.call_count, 1)

    def test_baseexception_cancellation_keeps_checkpoint_and_propagates(self):
        events = []
        self.agent.set_progress_callback(lambda phase, desc, pct, data: events.append(data))
        self.agent._check_cancel = Mock(side_effect=[None, asyncio.CancelledError()])
        def generate(**kwargs):
            kwargs['task_callback']({'id': 'persisted-before-cancel'})
        self.client.generate_image.side_effect = generate
        with self.assertRaises(asyncio.CancelledError):
            self.run_one()
        registered = [e['asset_complete'] for e in events if e and e.get('asset_complete', {}).get('task_id') == 'persisted-before-cancel']
        self.assertTrue(registered)
        self.assertTrue(registered[0]['recoverable'])

    def test_terminal_rejection_never_resubmits(self):
        error = RuntimeError('平台审核拒绝')
        error.error_code = 'content_rejected'
        error.recoverable = False
        self.client.generate_image.side_effect = error
        _, path, result = self.run_one()
        self.assertEqual(self.client.generate_image.call_count, 1)
        self.assertEqual(result['error_code'], 'content_rejected')
        self.assertFalse(result['recoverable'])

    def test_submission_timeout_stops_after_one_call_and_preserves_reason(self):
        error = RuntimeError('connection lost after submission')
        error.task_id = 'task-123'
        error.error_code = 'task_poll_interrupted'
        error.recoverable = True
        self.client.generate_image.side_effect = error
        _, path, result = self.run_one()
        self.assertEqual(self.client.generate_image.call_count, 1)
        self.assertIsNone(path)
        self.assertEqual(result['task_id'], 'task-123')
        self.assertEqual(result['error_code'], 'task_poll_interrupted')
        self.assertIn('connection lost', result['error'])

    def test_evaluation_service_failure_does_not_buy_more_images(self):
        self.client.generate_image.side_effect = lambda **kw: self.generate()
        self.agent._evaluate_with_vlm = Mock(return_value={'score': 0, 'is_acceptable': False, 'evaluation_failed': True, 'error': 'vision unavailable'})
        _, path, result = self.run_one()
        self.assertEqual(self.client.generate_image.call_count, 1)
        self.assertIsNone(path)
        self.assertEqual(result['error'], 'vision unavailable')

    def test_rejected_versions_cannot_be_rescued_by_select_best_or_payload(self):
        self.client.generate_image.side_effect = lambda **kw: self.generate()
        self.agent._evaluate_with_vlm = Mock(return_value={'score': 2, 'is_acceptable': False, 'hard_failures': ['人物错误']})
        self.agent._select_best_with_vlm = Mock(return_value=('bad.jpg', {'score': 10, 'is_acceptable': True}))
        _, path, result = self.run_one()
        self.assertIsNone(path)
        self.agent._select_best_with_vlm.assert_not_called()
        payload = self.agent._build_payload('session', [self.segment], scene_results={'seg_1': result})
        scene = payload['payload']['scenes'][0]
        self.assertEqual(scene['selected'], '')
        self.assertEqual(scene['status'], 'failed')
        self.assertEqual(len(scene['versions']), 3)
        self.assertIn('人物错误', scene['error'])
        self.assertFalse(payload['stage_completed'])

    def test_history_is_previewable_but_not_implicitly_selected(self):
        self.paths.append('unapproved.jpg')
        preview = self.agent._build_preview('session', [self.segment])[0]
        self.assertEqual(preview['versions'], self.paths)
        self.assertEqual(preview['selected'], '')
        self.assertEqual(preview['status'], 'pending')
        payload = self.agent._build_payload('session', [self.segment])['payload']['scenes'][0]
        self.assertEqual(payload['status'], 'failed')
        self.assertEqual(payload['selected'], '')

    def test_regeneration_failure_preserves_explicit_user_selection(self):
        self.paths.extend(['approved.jpg', 'rejected.jpg'])
        session = {'artifacts': {'reference_generation': {'scenes': [{'id': 'seg_1', 'selected': 'approved.jpg', 'status': 'done'}]}}}
        payload = self.agent._build_payload('session', [self.segment], session, selected_images={'seg_1': ''}, scene_results={'seg_1': {'error': '审核拒绝', 'error_code': 'content_rejected'}})
        scene = payload['payload']['scenes'][0]
        self.assertEqual(scene['selected'], 'approved.jpg')
        self.assertEqual(scene['status'], 'failed')
        self.assertEqual(scene['error'], '审核拒绝')

    def test_invalid_evaluation_response_is_service_failure_not_quality_failure(self):
        with patch('models.vlm_client.VLM') as vlm:
            vlm.return_value.query.return_value = '{"message": "gateway unavailable"}'
            result = self.agent._evaluate_with_vlm('unused.png', self.segment, 'scene', 'prompt')
        self.assertTrue(result['evaluation_failed'])
        self.assertEqual(result['error_code'], 'evaluation_failed')

    def test_resume_native_task_model_keeps_aihubmix_routing(self):
        self.client.generate_image.side_effect = lambda **kwargs: self.generate()
        self.agent._evaluate_with_vlm = Mock(return_value={'score': 9, 'is_acceptable': True})
        _, path, result = self.run_one(task_id='saved-task', task_model='doubao-seedream-4-5')
        self.assertEqual(self.client.generate_image.call_args.kwargs['model'], 'aihubmix/doubao-seedream-4-5')
        self.assertEqual(result['task_id'], 'saved-task')
        self.assertFalse(result['recoverable'])

    def test_query_existing_task_never_buys_new_quality_version(self):
        self.client.generate_image.side_effect = lambda **kwargs: self.generate()
        self.agent._evaluate_with_vlm = Mock(return_value={'score': 3, 'is_acceptable': False, 'hard_failures': ['人物不一致']})
        _, path, result = self.run_one(task_id='existing-paid-task')
        self.assertIsNone(path)
        self.assertEqual(self.client.generate_image.call_count, 1)
        self.assertEqual(self.client.generate_image.call_args.kwargs['task_id'], 'existing-paid-task')
        self.assertEqual(result['error_code'], 'quality_rejected')
        self.assertEqual(result['task_id'], 'existing-paid-task')
        self.assertFalse(result['recoverable'])

    def test_new_generation_registers_each_quality_version_and_clears_old_task(self):
        events = []
        self.agent.set_progress_callback(lambda phase, desc, pct, data: events.append(data))
        def generate(**kwargs):
            kwargs['task_callback']({'id': 'registered-task', 'status': 'pending'})
            return self.generate()
        self.client.generate_image.side_effect = generate
        self.agent._evaluate_with_vlm = Mock(side_effect=[{'score': 4, 'is_acceptable': False, 'issues': ['朝向错误']}, {'score': 9, 'is_acceptable': True}])
        self.run_one()
        self.assertIsNone(self.client.generate_image.call_args_list[0].kwargs['task_id'])
        self.assertIsNone(self.client.generate_image.call_args_list[1].kwargs['task_id'])
        registered = [e['asset_complete'] for e in events if e and 'asset_complete' in e and e['asset_complete'].get('task_id') == 'registered-task']
        self.assertTrue(registered)
        self.assertEqual(registered[0]['task_id'], 'registered-task')
        self.assertEqual(registered[0]['task_model'], 'aihubmix/image')


class ReferenceProcessTests(unittest.IsolatedAsyncioTestCase):
    async def test_failed_history_is_regenerated_and_reason_reaches_event_and_payload(self):
        agent = ReferenceGeneratorAgent()
        agent._list_versions = Mock(return_value=['historical-rejected.jpg'])
        agent._generate_one = Mock(return_value=('seg_1', None, {'error': '人物与描述不一致', 'error_code': 'quality_rejected', 'recoverable': False}))
        events = []
        agent.set_progress_callback(lambda phase, desc, pct, data: events.append(data))
        data = {
            'session_id': 'test', 'style': 'anime', 'llm_model': 'aihubmix/qwen3.5-plus',
            'vlm_model': 'aihubmix/qwen3.5-plus', 'image_t2i_model': 'aihubmix/doubao-seedream-4-5',
            'image_it2i_model': 'aihubmix/doubao-seedream-4-5',
            '_session_artifacts': {
                'storyboard': {'episodes': [{'segments': [{'segment_id': 'seg_1', 'shots': [{'content': 'scene'}]}]}]},
                'reference_generation': {'scenes': [{'id': 'seg_1', 'selected': '', 'status': 'failed', 'visual_prompt': 'keep prompt'}]},
            },
        }
        with patch('models.image_client.ImageClient'), patch('models.llm_client.LLM'):
            result = await agent.process(data)
        agent._generate_one.assert_called_once()
        scene = result['payload']['scenes'][0]
        self.assertEqual(scene['selected'], '')
        self.assertEqual(scene['versions'], ['historical-rejected.jpg'])
        self.assertEqual(scene['error'], '人物与描述不一致')
        self.assertFalse(result['stage_completed'])
        failed = [e['asset_complete'] for e in events if e and e.get('asset_complete', {}).get('status') == 'failed']
        self.assertEqual(failed[0]['error_code'], 'quality_rejected')
        self.assertEqual(failed[0]['versions'], ['historical-rejected.jpg'])

    async def test_recoverable_task_is_resumed_with_original_task_model(self):
        agent = ReferenceGeneratorAgent()
        agent._list_versions = Mock(return_value=[])
        agent._generate_one = Mock(return_value=('seg_1', None, {'error': 'still pending', 'task_id': 'unfinished', 'task_model': 'aihubmix/original-model', 'recoverable': True}))
        data = {
            'session_id': 'test', 'llm_model': 'aihubmix/qwen3.5-plus', 'vlm_model': 'aihubmix/qwen3.5-plus',
            'image_t2i_model': 'aihubmix/doubao-seedream-4-5', 'image_it2i_model': 'aihubmix/doubao-seedream-4-5',
            '_session_artifacts': {
                'storyboard': {'episodes': [{'segments': [{'segment_id': 'seg_1', 'shots': [{'content': 'scene'}]}]}]},
                'reference_generation': {'scenes': [{'id': 'seg_1', 'status': 'failed', 'task_id': 'unfinished', 'task_model': 'aihubmix/original-model', 'recoverable': True, 'visual_prompt': 'keep'}]},
            },
        }
        with patch('models.image_client.ImageClient'), patch('models.llm_client.LLM'):
            result = await agent.process(data)
        self.assertEqual(agent._generate_one.call_args.kwargs['task_id'], 'unfinished')
        self.assertEqual(agent._generate_one.call_args.kwargs['task_model'], 'aihubmix/original-model')
        self.assertTrue(result['payload']['scenes'][0]['recoverable'])

if __name__ == '__main__':
    unittest.main()
