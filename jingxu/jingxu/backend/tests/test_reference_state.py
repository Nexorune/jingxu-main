import asyncio
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.orchestrator import WorkflowEngine, WorkflowStage, WorkflowState


STAGE = WorkflowStage.REFERENCE_GENERATION


class FakeAgent:
    def __init__(self, process):
        self.process_impl = process
        self.callback = None

    def set_progress_callback(self, callback):
        self.callback = callback

    def set_cancellation_check(self, callback):
        pass

    async def process(self, data, intervention=None):
        return await self.process_impl(self, data, intervention)

    def report(self, item):
        self.callback('参考图', '更新', 50, {'asset_complete': {'type': 'scenes', **item}})


class ReferenceStateTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        with patch.object(WorkflowEngine, '_load_sessions_from_disk'):
            self.engine = WorkflowEngine()
        self.engine._session_dir = self.temp.name
        self.state = WorkflowState('reference-state-test')
        self.state.current_stage = STAGE
        self.state.status[STAGE.value] = 'waiting'
        self.state.artifacts[STAGE.value] = {'scenes': [
            {'id': 'a', 'selected': '', 'versions': [], 'status': 'failed'},
            {'id': 'b', 'selected': '', 'versions': [], 'status': 'failed'},
        ]}
        self.engine.sessions[self.state.session_id] = self.state

    def tearDown(self):
        self.temp.cleanup()

    def disk(self):
        return json.loads(Path(self.temp.name, self.state.session_id + '.json').read_text())

    def item(self, item_id, persisted=False):
        artifact = self.disk()['artifacts'][STAGE.value] if persisted else self.state.artifacts[STAGE.value]
        return next(item for item in artifact['scenes'] if item['id'] == item_id)

    async def execute(self, targets):
        return await self.engine.execute_stage(
            self.state, STAGE, {}, progress_callback=lambda *args: None,
            intervention={'regenerate_scenes': targets},
        )

    async def test_task_handle_persisted_before_completion_and_error_retained(self):
        async def process(agent, data, intervention):
            agent.report({'id': 'a', 'status': 'running', 'task_id': 'task-a',
                          'task_model': 'aihubmix/seedream', 'recoverable': True})
            self.assertEqual(self.item('a', persisted=True)['task_id'], 'task-a')
            agent.report({'id': 'a', 'status': 'failed', 'error': '下载中断',
                          'error_code': 'download_interrupted', 'task_id': 'task-a',
                          'task_model': 'aihubmix/seedream', 'recoverable': True})
            self.assertEqual(self.item('a', persisted=True)['error'], '下载中断')
            return {'payload': copy.deepcopy(self.state.artifacts[STAGE.value]), 'stage_completed': True}

        self.engine.agent_factories[STAGE] = lambda: FakeAgent(process)
        await self.execute(['a'])
        item = self.item('a', persisted=True)
        self.assertEqual(item['error_code'], 'download_interrupted')
        self.assertTrue(item['recoverable'])

    async def test_one_finished_request_does_not_hide_another_running_card(self):
        started = asyncio.Event()
        release = asyncio.Event()

        async def process(agent, data, intervention):
            item_id = intervention['regenerate_scenes'][0]
            agent.report({'id': item_id, 'status': 'running'})
            if item_id == 'b':
                started.set()
                await release.wait()
            agent.report({'id': item_id, 'status': 'done', 'selected': item_id + '.jpg',
                          'versions': [item_id + '.jpg']})
            return {'payload': copy.deepcopy(self.state.artifacts[STAGE.value]), 'stage_completed': True}

        self.engine.agent_factories[STAGE] = lambda: FakeAgent(process)
        task_b = asyncio.create_task(self.execute(['b']))
        await started.wait()
        try:
            await self.execute(['a'])
            self.assertEqual(self.item('b')['status'], 'running')
            progress = self.state.stage_progress[STAGE.value]
            self.assertLess(progress['percent'], 100)
            self.assertIn('1', progress['message'])
            self.assertNotIn('等待确认', progress['message'])
            self.assertNotEqual(self.state.status[STAGE.value], 'running')
        finally:
            release.set()
            await task_b
        self.assertEqual(self.state.stage_progress[STAGE.value]['percent'], 100)

    async def test_item_execution_exception_clears_running_and_preserves_other_task(self):
        self.state.artifacts[STAGE.value]['scenes'][1]['status'] = 'running'

        async def process(agent, data, intervention):
            agent.report({'id': 'a', 'status': 'running', 'task_id': 'task-a',
                          'task_model': 'aihubmix/seedream', 'recoverable': True})
            raise RuntimeError('schema unavailable')

        self.engine.agent_factories[STAGE] = lambda: FakeAgent(process)
        with self.assertRaisesRegex(RuntimeError, 'schema unavailable'):
            await self.execute(['a'])
        item = self.item('a', persisted=True)
        self.assertEqual(item['status'], 'failed')
        self.assertEqual(item['error'], 'schema unavailable')
        self.assertFalse(item['recoverable'])
        self.assertEqual(self.item('b')['status'], 'running')
        self.assertLess(self.state.stage_progress[STAGE.value]['percent'], 100)

    async def test_failed_regeneration_keeps_old_usable_image_and_error(self):
        self.state.artifacts[STAGE.value]['scenes'][0].update(
            selected='old.jpg', versions=['old.jpg'], status='done')

        async def process(agent, data, intervention):
            agent.report({'id': 'a', 'status': 'failed', 'selected': '', 'versions': [],
                          'error': '质量检查未通过', 'error_code': 'quality_rejected', 'recoverable': False})
            self.assertEqual(self.item('a')['status'], 'failed')
            return {'payload': copy.deepcopy(self.state.artifacts[STAGE.value]), 'stage_completed': True}

        self.engine.agent_factories[STAGE] = lambda: FakeAgent(process)
        await self.execute(['a'])
        item = self.item('a', persisted=True)
        self.assertEqual(item['selected'], 'old.jpg')
        self.assertEqual(item['status'], 'failed')
        self.assertEqual(item['error_code'], 'quality_rejected')

    async def test_success_clears_error_but_keeps_task_handle_without_sse(self):
        self.state.artifacts[STAGE.value]['scenes'][0].update(
            error='old timeout', error_code='download_interrupted', task_id='task-a',
            task_model='aihubmix/seedream', recoverable=True)

        async def process(agent, data, intervention):
            agent.report({'id': 'a', 'status': 'done', 'selected': 'a.jpg', 'versions': ['a.jpg']})
            self.assertEqual(self.item('a', persisted=True)['error'], '')
            return {'payload': copy.deepcopy(self.state.artifacts[STAGE.value]), 'stage_completed': True}

        self.engine.agent_factories[STAGE] = lambda: FakeAgent(process)
        await self.engine.execute_stage(self.state, STAGE, {}, intervention={'regenerate_scenes': ['a']})
        item = self.item('a', persisted=True)
        self.assertEqual(item['task_id'], 'task-a')
        self.assertEqual(item['task_model'], 'aihubmix/seedream')
        self.assertEqual(item['error_code'], '')
        self.assertFalse(item['recoverable'])

    async def test_full_stage_missing_usable_images_remains_waiting(self):
        async def process(agent, data, intervention):
            return {'payload': copy.deepcopy(self.state.artifacts[STAGE.value]), 'stage_completed': True}

        self.engine.agent_factories[STAGE] = lambda: FakeAgent(process)
        await self.engine.execute_stage(self.state, STAGE, {})
        self.assertEqual(self.state.status[STAGE.value], 'waiting')

    async def test_cancelled_card_clears_running_without_stopping_other_card(self):
        self.state.artifacts[STAGE.value]['scenes'][1]['status'] = 'running'

        async def process(agent, data, intervention):
            agent.report({'id': 'a', 'status': 'running'})
            raise asyncio.CancelledError()

        self.engine.agent_factories[STAGE] = lambda: FakeAgent(process)
        with self.assertRaises(asyncio.CancelledError):
            await self.execute(['a'])
        self.assertEqual(self.item('a', persisted=True)['status'], 'failed')
        self.assertEqual(self.item('a')['error_code'], 'cancelled')
        self.assertEqual(self.item('b')['status'], 'running')
        self.assertLess(self.state.stage_progress[STAGE.value]['percent'], 100)

    async def test_typed_task_exception_preserves_resume_metadata(self):
        from models.aihubmix import AIHubMixTaskError

        async def process(agent, data, intervention):
            raise AIHubMixTaskError('poll interrupted', task_id='retained-task',
                                    model='aihubmix/seedream', error_code='task_poll_interrupted', recoverable=True)

        self.engine.agent_factories[STAGE] = lambda: FakeAgent(process)
        with self.assertRaises(AIHubMixTaskError):
            await self.execute(['a'])
        item = self.item('a', persisted=True)
        self.assertEqual(item['task_id'], 'retained-task')
        self.assertEqual(item['task_model'], 'aihubmix/seedream')
        self.assertTrue(item['recoverable'])

    async def test_cancelled_submitted_task_keeps_checkpoint_recoverable(self):
        async def process(agent, data, intervention):
            agent.report({'id': 'a', 'status': 'running', 'task_id': 'pending-task',
                          'task_model': 'aihubmix/seedream', 'recoverable': True})
            raise asyncio.CancelledError()

        self.engine.agent_factories[STAGE] = lambda: FakeAgent(process)
        with self.assertRaises(asyncio.CancelledError):
            await self.execute(['a'])
        item = self.item('a', persisted=True)
        self.assertEqual(item['status'], 'failed')
        self.assertEqual(item['error_code'], 'cancelled')
        self.assertEqual(item['task_id'], 'pending-task')
        self.assertEqual(item['task_model'], 'aihubmix/seedream')
        self.assertTrue(item['recoverable'])


if __name__ == '__main__':
    unittest.main()
