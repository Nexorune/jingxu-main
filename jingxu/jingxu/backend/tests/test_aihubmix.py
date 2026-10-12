"""Offline protocol tests: never contact a paid model endpoint."""

import base64
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from models.aihubmix import AIHubMixClient


IMAGE_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["model", "prompt"],
    "properties": {
        "model": {"type": "string"}, "prompt": {"type": "string", "minLength": 1},
        "n": {"type": "integer", "minimum": 1},
        "async": {"type": "boolean"}, "extra": {"type": "object", "additionalProperties": True},
        "size": {"anyOf": [{"type": "string", "pattern": r"^\d+x\d+$", "x-sizing": {
            "constraints": {"pixels": {"minimum": 262144, "maximum": 4194304}}}}, {"type": "null"}]},
        "images": {"type": "array", "maxItems": 3, "items": {"type": "string"}},
    },
}
VIDEO_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["model", "prompt"],
    "allOf": [{"not": {"required": ["frame_images", "input_references"]}},
              {"if": {"required": ["frame_images"], "properties": {"frame_images": {
                  "contains": {"properties": {"frame_type": {"const": "last_frame"}}}}}},
               "then": {"properties": {"frame_images": {"contains": {
                   "properties": {"frame_type": {"const": "first_frame"}}}}}}}],
    "properties": {
        "model": {"type": "string"}, "prompt": {"type": "string"},
        "duration": {"type": "integer", "minimum": 4, "maximum": 15},
        "aspect_ratio": {"enum": ["16:9", "9:16"]},
        "resolution": {"enum": ["480p", "720p", "1080p", "4K"]},
        "generate_audio": {"type": "boolean"},
        "frame_images": {"type": "array", "maxItems": 2},
        "input_references": {"type": "array", "items": {"type": "object", "additionalProperties": False,
            "required": ["type", "url"], "properties": {"type": {"enum": ["image_url", "video_url", "audio_url"]}, "url": {"type": "string"}}}},
        "extra": {"type": "object", "additionalProperties": False, "properties": {"watermark": {"type": "boolean"}}},
    },
}


class AIHubMixProtocolTests(unittest.TestCase):
    def make_client(self, handler, **kwargs):
        self.requests = []

        def wrapped(request):
            self.requests.append(request)
            return handler(request)

        transport = httpx.MockTransport(wrapped)
        http = httpx.Client(transport=transport)
        self.addCleanup(http.close)
        return AIHubMixClient(api_key="test-secret", http_client=http, poll_interval=0, **kwargs)

    @staticmethod
    def schema_response(request):
        video = "/video/" in request.url.path
        endpoint = AIHubMixClient.VIDEO_ENDPOINT if video else AIHubMixClient.IMAGE_ENDPOINT
        schema = VIDEO_SCHEMA if video else IMAGE_SCHEMA
        # Native endpoint is deliberately second: selecting array[0] would fail.
        return httpx.Response(200, json={"endpoints": [
            {"path": "/v1/legacy", "request": {"schema": {}}},
            {"path": endpoint, "request": {"schema": schema}},
        ]})

    def test_chat_strips_pipeline_prefix_and_encodes_local_vision(self):
        client = self.make_client(lambda request: httpx.Response(200, json={"choices": [{"message": {"content": "done"}}]}))
        with tempfile.TemporaryDirectory() as directory:
            image = Path(directory) / "with space.png"
            image.write_bytes(b"image")
            self.assertEqual(client.query("describe", [image.as_uri()], "api/aihubmix/qwen", True), "done")
        request = self.requests[0]
        self.assertEqual(str(request.url), "https://aihubmix.com/v1/chat/completions")
        payload = json.loads(request.content)
        self.assertEqual(payload["model"], "qwen:surfing")
        self.assertEqual(payload["messages"][0]["content"][1]["image_url"]["url"], "data:image/png;base64,aW1hZ2U=")

    def test_image_sync_and_inline_results_saved(self):
        def handler(request):
            if request.method == "GET":
                self.assertNotIn("authorization", request.headers)
                return self.schema_response(request)
            payload = json.loads(request.content)
            self.assertEqual(payload["size"], "1024x1024")
            self.assertEqual(payload["model"], "image")
            self.assertTrue(payload["async"])
            self.assertEqual(request.url.path, "/ai/v1/images/generations")
            return httpx.Response(200, json={"id": "image-task", "status": "completed", "output": [{"b64_json": base64.b64encode(b"png bytes").decode()}]})
        client = self.make_client(handler)
        with tempfile.TemporaryDirectory() as directory:
            paths = client.generate_image("picture", "1024*1024", "aihubmix/image", directory)
            self.assertEqual(Path(paths[0]).read_bytes(), b"png bytes")
            self.assertEqual(len(paths), 1)

    def test_video_created_once_then_polled_and_downloaded(self):
        def handler(request):
            if "/call/schema/" in request.url.path:
                return self.schema_response(request)
            self.assertEqual(request.headers["authorization"], "Bearer test-secret")
            if request.method == "POST":
                payload = json.loads(request.content)
                self.assertEqual(payload["resolution"], "4K")
                self.assertEqual(payload["frame_images"][0]["frame_type"], "first_frame")
                self.assertEqual(payload["frame_images"][1]["frame_type"], "last_frame")
                self.assertEqual(payload["extra"], {"watermark": False})
                return httpx.Response(200, json={"id": "video-task", "status": "pending"})
            if request.url.path.endswith("/content"):
                return httpx.Response(200, content=b"mp4 bytes")
            return httpx.Response(200, json={"id": "video-task", "status": "completed", "output": [{"content_url": "https://aihubmix.com/ai/v1/videos/video-task/content"}]})
        client = self.make_client(handler)
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "result.mp4"
            client.generate_video("scene", "data:image/png;base64,aQ==", target, "aihubmix/video", last_image_path="https://example.com/last.png", resolution="4K", watermark=False)
            self.assertEqual(target.read_bytes(), b"mp4 bytes")
        self.assertEqual(sum(request.method == "POST" for request in self.requests), 1)

    def test_reference_media_mapping(self):
        def handler(request):
            if request.method == "GET":
                return self.schema_response(request)
            payload = json.loads(request.content)
            self.assertEqual([item["type"] for item in payload["input_references"]], ["image_url", "video_url", "audio_url"])
            self.assertNotIn("frame_images", payload)
            return httpx.Response(200, json={"id": "ref-task", "status": "completed", "output": [{"content_url": "data:video/mp4;base64,bXA0"}]})
        client = self.make_client(handler)
        with tempfile.TemporaryDirectory() as directory:
            client.generate_video("scene", None, Path(directory) / "out.mp4", "video", reference_image_paths=["https://example.com/a.png"], reference_video_paths=["https://example.com/b.mp4"], reference_audio_path="https://example.com/c.mp3")

    def test_unsupported_controls_and_combinations_fail_before_creation(self):
        client = self.make_client(self.schema_response)
        cases = [
            {"negative_prompt": "rain"}, {"duration": 2}, {"seed": 12},
            {"last_image_path": "https://example.com/last.png"},
            {"image_path": "https://example.com/first.png", "reference_image_paths": ["https://example.com/ref.png"]},
        ]
        for options in cases:
            with self.subTest(options=options), self.assertRaises(ValueError):
                client.generate_video("scene", options.pop("image_path", None), "/tmp/unused.mp4", "video", **options)
        with self.assertRaises(ValueError):
            client.generate_image("scene", "4096x4096", "image")
        self.assertFalse(any(request.method == "POST" for request in self.requests))

    def test_task_failure_and_timeout_never_repeat_creation(self):
        for status in ("failed", "cancelled", "pending"):
            def handler(request, status=status):
                if "/call/schema/" in request.url.path:
                    return self.schema_response(request)
                return httpx.Response(200, json={"id": "retained-task", "status": status,
                    "error": {"code": "task_status_unavailable", "message": "test-secret"}})
            client = self.make_client(handler, task_timeout=0)
            with self.subTest(status=status), self.assertRaises((RuntimeError, TimeoutError)) as context:
                client.generate_video("scene", None, "/tmp/unused.mp4", "video")
            self.assertIn("retained-task", str(context.exception))
            self.assertNotIn("test-secret", str(context.exception))
            self.assertEqual(sum(request.method == "POST" for request in self.requests), 1)

    def test_image_task_is_checkpointed_before_poll_error(self):
        checkpoints = []
        def handler(request):
            if '/call/schema/' in request.url.path:
                return self.schema_response(request)
            if request.method == 'POST':
                payload = json.loads(request.content)
                self.assertTrue(payload['async'])
                self.assertEqual(payload['extra']['watermark'], False)
                return httpx.Response(200, json={'id': 'keep-image', 'model': 'doubao-seedream-4-5', 'status': 'pending'})
            raise httpx.ReadTimeout('disconnect', request=request)
        client = self.make_client(handler)
        with self.assertRaises(RuntimeError) as caught:
            client.generate_image('scene', model='doubao-seedream-4-5', task_callback=checkpoints.append)
        self.assertEqual(checkpoints[0]['id'], 'keep-image')
        self.assertEqual(caught.exception.task_id, 'keep-image')
        self.assertTrue(caught.exception.recoverable)
        self.assertEqual(sum(r.method == 'POST' for r in self.requests), 1)

    def test_image_recovery_downloads_existing_task_without_post(self):
        def handler(request):
            self.assertEqual(request.method, 'GET')
            return httpx.Response(200, json={'id': 'saved-image', 'model': 'doubao-seedream-4-5', 'status': 'completed',
                'output': [{'b64_json': base64.b64encode(b'png bytes').decode()}]})
        client = self.make_client(handler)
        with tempfile.TemporaryDirectory() as directory:
            paths = client.generate_image('scene', model='doubao-seedream-4-5', save_dir=directory, task_id='saved-image')
            self.assertEqual(Path(paths[0]).read_bytes(), b'png bytes')
        self.assertEqual(len(self.requests), 1)

    def test_terminal_image_rejection_keeps_id_and_is_not_recoverable(self):
        client = self.make_client(lambda request: httpx.Response(200, json={
            'id': 'rejected-image', 'status': 'failed', 'model': 'doubao-seedream-4-5',
            'error': {'code': 'output_policy_violation', 'message': 'Rejected'}}))
        with self.assertRaises(RuntimeError) as caught:
            client.generate_image('scene', model='doubao-seedream-4-5', task_id='rejected-image')
        self.assertEqual(caught.exception.error_code, 'output_policy_violation')
        self.assertFalse(caught.exception.recoverable)
        self.assertEqual(len(self.requests), 1)

    def test_ambiguous_submission_never_claims_it_can_be_recovered(self):
        def handler(request):
            if '/call/schema/' in request.url.path:
                return self.schema_response(request)
            raise httpx.ReadTimeout('disconnect', request=request)
        client = self.make_client(handler)
        with self.assertRaises(RuntimeError) as caught:
            client.generate_image('scene', model='image')
        self.assertEqual(caught.exception.error_code, 'submission_unknown')
        self.assertIsNone(caught.exception.task_id)
        self.assertFalse(caught.exception.recoverable)
        self.assertEqual(sum(r.method == 'POST' for r in self.requests), 1)

    def test_completed_task_without_output_keeps_recovery_id(self):
        client = self.make_client(lambda request: httpx.Response(200, json={
            'id': 'no-output', 'status': 'completed', 'model': 'image', 'output': []}))
        with self.assertRaises(RuntimeError) as caught:
            client.generate_image('scene', model='image', task_id='no-output')
        self.assertEqual(caught.exception.task_id, 'no-output')
        self.assertTrue(caught.exception.recoverable)

    def test_expired_task_during_polling_stops_recovery(self):
        count = 0
        def handler(request):
            nonlocal count
            count += 1
            if count == 1:
                return httpx.Response(200, json={'id': 'expired', 'status': 'pending', 'model': 'image'})
            return httpx.Response(410, json={'error': {'code': 'task_expired'}})
        client = self.make_client(handler)
        with self.assertRaises(RuntimeError) as caught:
            client.generate_image('scene', model='image', task_id='expired')
        self.assertEqual(caught.exception.error_code, 'result_expired')
        self.assertFalse(caught.exception.recoverable)

    def test_download_external_url_receives_no_api_key(self):
        client = self.make_client(lambda request: httpx.Response(200, content=b"external media"))
        with tempfile.TemporaryDirectory() as directory:
            client._save_output({"content_url": "https://cdn.example.com/media.png"}, Path(directory) / "media.png")
        self.assertNotIn("authorization", self.requests[0].headers)

    def test_invalid_key_error_is_redacted_and_no_retry(self):
        client = self.make_client(lambda request: httpx.Response(401, json={"error": {
            "code": "authentication_failed", "message": "invalid test-secret"}}))
        with self.assertRaises(RuntimeError) as context:
            client.query("hello", model="aihubmix/qwen")
        self.assertNotIn("test-secret", str(context.exception))
        self.assertEqual(len(self.requests), 1)


if __name__ == "__main__":
    unittest.main()
