import unittest
from unittest.mock import AsyncMock, patch

import httpx
from config import DEFAULT_CONFIG, SECRET_MASK, merge_config_update, redact_config, Config
from models.config_model import AIHUBMIX_DEFAULT_MODELS, get_models_by_type, list_api_models, parse_api_model
from models.llm_client import LLM
from models.vlm_client import VLM
from models.image_client import ImageClient
from models.video_client import VideoClient
from api.routers.configuration import check_aihubmix_connection


class IntegrationTests(unittest.TestCase):
    def test_new_secret_is_masked_and_survives_settings_save(self):
        saved = merge_config_update(DEFAULT_CONFIG, {'api_providers': {'aihubmix': {'api_key': 'private-aihubmix-key'}}})
        public = redact_config(saved)
        self.assertEqual(public['api_providers']['aihubmix']['api_key'], SECRET_MASK)
        self.assertNotIn('private-aihubmix-key', str(public))
        self.assertEqual(merge_config_update(saved, public)['api_providers']['aihubmix']['api_key'], 'private-aihubmix-key')

    def test_presets_in_all_model_selectors_and_pipeline_modes(self):
        for role, category in [('llm','llm'), ('vlm','vlm'), ('image_t2i','t2i'), ('image_it2i','i2i')]:
            self.assertIn(AIHUBMIX_DEFAULT_MODELS[role], [m['id'] for m in get_models_by_type(category)])
        for ability in ['first_frame_i2v', 'start_end_frame_i2v', 'reference_to_video']:
            choices = list_api_models('video', [ability], verified_only=True)
            self.assertTrue(any(m['provider'] == 'aihubmix' for m in choices))
        key = 'api/aihubmix/' + AIHUBMIX_DEFAULT_MODELS['video']
        self.assertEqual(parse_api_model(key, 'video'), ('aihubmix', AIHUBMIX_DEFAULT_MODELS['video']))

    @patch('models.aihubmix.AIHubMixClient')
    def test_namespaced_qwen_uses_gateway_for_text_and_vision(self, gateway):
        gateway.return_value.__enter__.return_value = gateway.return_value
        gateway.return_value.query.return_value = 'ok'
        self.assertEqual(LLM().query('hello', model=AIHUBMIX_DEFAULT_MODELS['llm']), 'ok')
        self.assertEqual(VLM().query('hello', ['ref.png'], model=AIHUBMIX_DEFAULT_MODELS['vlm']), 'ok')
        self.assertEqual(gateway.return_value.query.call_args.kwargs['image_urls'], ['ref.png'])

    @patch('models.aihubmix.AIHubMixClient')
    def test_image_recovery_handle_and_checkpoint_reach_native_adapter(self, gateway):
        import tempfile
        gateway.return_value.__enter__.return_value = gateway.return_value
        callback = lambda task: None
        with tempfile.TemporaryDirectory() as tmp:
            gateway.return_value.generate_image.return_value = []
            ImageClient().generate_image('scene', model=AIHUBMIX_DEFAULT_MODELS['image_it2i'],
                                         save_dir=tmp, task_id='existing-task', task_callback=callback)
        args = gateway.return_value.generate_image.call_args.kwargs
        self.assertEqual(args['task_id'], 'existing-task')
        self.assertIs(args['task_callback'], callback)

    @patch('models.aihubmix.AIHubMixClient')
    def test_media_never_falls_into_native_provider_and_keeps_refs(self, gateway):
        import tempfile
        gateway.return_value.__enter__.return_value = gateway.return_value
        with tempfile.TemporaryDirectory() as tmp:
            gateway.return_value.generate_image.return_value = [tmp + '/image.png']
            paths = ImageClient().generate_image('scene', ['actor.png'], AIHUBMIX_DEFAULT_MODELS['image_it2i'], save_dir=tmp)
            self.assertEqual(paths, [tmp + '/image.png'])
            self.assertEqual(gateway.return_value.generate_image.call_args.kwargs['image_urls'], ['actor.png'])
            VideoClient().generate_video('scene', None, tmp + '/video.mp4', AIHUBMIX_DEFAULT_MODELS['video'], reference_image_paths=['actor.png'])
            args = gateway.return_value.generate_video.call_args.kwargs
            self.assertEqual(args['reference_image_paths'], ['actor.png'])
            self.assertIsNone(args['image_path'])


class ConnectionTests(unittest.IsolatedAsyncioTestCase):
    async def test_missing_key_makes_no_network_request(self):
        with patch.object(Config, 'CONFIG', DEFAULT_CONFIG), patch('httpx.AsyncClient') as client:
            self.assertFalse((await check_aihubmix_connection())['ok'])
            client.assert_not_called()

    async def test_read_only_key_check_reports_model_access(self):
        cfg = merge_config_update(DEFAULT_CONFIG, {'api_providers': {'aihubmix': {'api_key': 'test-key'}}, 'models': AIHUBMIX_DEFAULT_MODELS})
        ids = {m.removeprefix('aihubmix/') for m in AIHUBMIX_DEFAULT_MODELS.values()}
        response = httpx.Response(200, json={'data': [{'id': m} for m in ids]})
        client = AsyncMock()
        client.__aenter__.return_value = client
        client.get.return_value = response
        with patch.object(Config, 'CONFIG', cfg), patch('httpx.AsyncClient', return_value=client):
            self.assertTrue((await check_aihubmix_connection())['ok'])
            self.assertEqual(client.get.call_count, 1)
            self.assertTrue(client.get.call_args.args[0].endswith('/v1/models'))
            client.post.assert_not_called()

    async def test_legacy_model_list_does_not_imply_native_media_access(self):
        cfg = merge_config_update(DEFAULT_CONFIG, {'api_providers': {'aihubmix': {'api_key': 'test-key'}}, 'models': AIHUBMIX_DEFAULT_MODELS})
        client = AsyncMock()
        client.__aenter__.return_value = client
        client.get.return_value = httpx.Response(200, json={'data': [{'id': 'qwen3.5-plus'}]})
        with patch.object(Config, 'CONFIG', cfg), patch('httpx.AsyncClient', return_value=client):
            result = await check_aihubmix_connection()
        self.assertTrue(result['ok'])
        self.assertFalse(result['media_access_verified'])
        client.post.assert_not_called()

    async def test_valid_key_with_native_defaults_reports_routing_mismatch(self):
        cfg = merge_config_update(DEFAULT_CONFIG, {'api_providers': {'aihubmix': {'api_key': 'test-key'}}})
        client = AsyncMock()
        client.__aenter__.return_value = client
        client.get.return_value = httpx.Response(200, json={'data': [{'id': 'qwen3.5-plus'}]})
        with patch.object(Config, 'CONFIG', cfg), patch('httpx.AsyncClient', return_value=client):
            result = await check_aihubmix_connection()
        self.assertFalse(result['ok'])
        self.assertTrue(result['authentication_ok'])
        self.assertIn('默认模型', result['message'])
        client.post.assert_not_called()

    async def test_bad_key_response_does_not_echo_secrets(self):
        cfg = merge_config_update(DEFAULT_CONFIG, {'api_providers': {'aihubmix': {'api_key': 'test-key'}}})
        client = AsyncMock()
        client.__aenter__.return_value = client
        client.get.return_value = httpx.Response(401, json={'error': {'message': 'test-key'}})
        with patch.object(Config, 'CONFIG', cfg), patch('httpx.AsyncClient', return_value=client):
            result = await check_aihubmix_connection()
        self.assertFalse(result['ok'])
        self.assertNotIn('test-key', str(result))
