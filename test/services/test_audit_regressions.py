"""Offline regression tests for queue, API, rendering, and file safety."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
from uuid import uuid4

from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.asgi import app
from app.config import config
from app.controllers.manager.base_manager import TaskQueueFullError
from app.controllers.manager.memory_manager import InMemoryTaskManager
from app.controllers.manager.redis_manager import RedisTaskManager
from app.models import const
from app.models.schema import AudioRequest, SubtitleRequest, VideoParams
from app.services import material, state as sm, task, upload_post, video
from app.utils import utils


class AuditRegressions(unittest.TestCase):
    def test_worker_slots_are_reserved_synchronously(self):
        manager = InMemoryTaskManager(1, 1)
        # A delayed worker previously allowed extra threads to start.
        with patch("app.controllers.manager.base_manager.threading.Thread") as thread:
            manager.add_task(lambda: None)
            manager.add_task(lambda: None)
            self.assertEqual(manager.current_tasks, 1)
            self.assertEqual(manager.queue_size(), 1)
            with self.assertRaises(TaskQueueFullError):
                manager.add_task(lambda: None)
            thread.return_value.start.assert_called_once()

    def test_failed_task_is_terminal(self):
        task_id = str(uuid4())
        try:
            with patch.object(task, "generate_script", side_effect=RuntimeError("test")):
                self.assertIsNone(task.start(task_id, VideoParams(video_subject="test")))
            self.assertEqual(sm.state.get_task(task_id)["state"], const.TASK_STATE_FAILED)
        finally:
            sm.state.delete_task(task_id)

    def test_redis_queue_roundtrips_audio_and_subtitle_models(self):
        manager = RedisTaskManager.__new__(RedisTaskManager)
        manager.queue = "task_queue"
        manager.redis_client = MagicMock()
        for kind, model in (("audio", AudioRequest), ("subtitle", SubtitleRequest)):
            with self.subTest(kind=kind):
                params = model(video_script="Teste")
                manager.enqueue({"func": task.start, "args": (), "kwargs": {"params": params, "stop_at": kind}})
                payload = manager.redis_client.rpush.call_args.args[1]
                manager.redis_client.lpop.return_value = payload
                self.assertIsInstance(manager.dequeue()["kwargs"]["params"], model)
                self.assertEqual(params.video_script, "Teste")

    def test_invalid_render_params(self):
        for values in ({"video_count": 0}, {"video_clip_duration": 0}, {"video_clip_duration": None},
                       {"video_terms": [1]}, {"n_threads": 0}, {"voice_rate": 0}):
            with self.subTest(values=values), self.assertRaises(ValidationError):
                VideoParams(video_subject="test", **values)
        self.assertFalse(SubtitleRequest(video_script="teste", subtitle_enabled=False).subtitle_enabled)
        with self.assertRaises(ValueError):
            video.combine_videos("out.mp4", [], "audio.wav", max_clip_duration=0)

    def test_api_auth_validation_and_range(self):
        task_id = str(uuid4())
        directory = Path(utils.task_dir(task_id))
        path = directory / "sample.mp4"
        path.write_bytes(b"0123456789")
        self.addCleanup(path.unlink)
        self.addCleanup(lambda: sm.state.delete_task(task_id))
        with patch.dict(config.app, {"api_key": "test-only"}):
            client = TestClient(app)
            uri = f"/api/v1/stream/{task_id}/sample.mp4"
            self.assertEqual(client.get(uri).status_code, 401)
            self.assertEqual(client.get(f"/tasks/{task_id}/sample.mp4").status_code, 401)
            headers = {"x-api-key": "test-only"}
            self.assertEqual(client.get(uri, headers=headers).status_code, 200)
            partial = client.get(uri, headers={**headers, "Range": "bytes=2-4"})
            self.assertEqual(partial.status_code, 206)
            self.assertEqual(partial.content, b"234")
            self.assertEqual(client.get(uri, headers={**headers, "Range": "bytes=100-"}).status_code, 416)
            invalid = client.post("/api/v1/videos", json={"video_subject": "test", "video_clip_duration": 0}, headers=headers)
            self.assertEqual(invalid.status_code, 400)
            sm.state.update_task(task_id, state=const.TASK_STATE_PROCESSING)
            self.assertEqual(client.delete(f"/api/v1/tasks/{task_id}", headers=headers).status_code, 409)

    def test_upload_extension_and_limit(self):
        with tempfile.TemporaryDirectory() as temp_dir, patch.object(utils, "song_dir", return_value=temp_dir), patch.dict(config.app, {"api_key": "", "max_upload_size_mb": 1}):
            client = TestClient(app)
            uri = "/api/v1/musics"
            self.assertEqual(client.post(uri, files={"file": ("notmp3", b"test")}).status_code, 400)
            self.assertEqual(client.post(uri, files={"file": ("large.mp3", b"x" * (1024 * 1024 + 1))}).status_code, 413)
            self.assertEqual(os.listdir(temp_dir), [])
            self.assertEqual(client.post(uri, files={"file": ("empty.mp3", b"")}).status_code, 400)
            self.assertEqual(client.post(uri, files={"file": ("safe.MP3", b"test")}).status_code, 200)
            self.assertEqual((Path(temp_dir) / "safe.MP3").read_bytes(), b"test")

    def test_custom_audio_cannot_read_outside_storage(self):
        with tempfile.NamedTemporaryFile(suffix=".wav") as wav:
            params = VideoParams(video_subject="test", custom_audio_file=wav.name)
            with self.assertRaisesRegex(ValueError, "custom audio file must exist"):
                task.generate_audio(str(uuid4()), params, "test")

    def test_portuguese_default_voice(self):
        params = VideoParams(video_subject="Teste", video_language="pt-BR")
        task_id = str(uuid4())
        try:
            with patch.object(task.voice, "tts", return_value=None) as tts:
                task.generate_audio(task_id, params, "Teste")
            self.assertEqual(tts.call_args.kwargs["voice_name"], "pt-BR-FranciscaNeural")
        finally:
            sm.state.delete_task(task_id)

    def test_failed_download_leaves_no_cache_file(self):
        response = MagicMock()
        response.__enter__.return_value = response
        response.raise_for_status.side_effect = RuntimeError("HTTP failure")
        with tempfile.TemporaryDirectory() as temp_dir, patch.object(material.requests, "get", return_value=response):
            self.assertEqual(material.save_video("https://example.com/video.mp4", temp_dir), "")
            self.assertEqual(os.listdir(temp_dir), [])

    def test_upload_post_reads_legacy_settings(self):
        with patch.dict(config.app, {}, clear=True), patch.dict(config.ui, {
            "upload_post_enabled": True, "upload_post_api_key": "fake", "upload_post_username": "test",
        }, clear=True):
            self.assertTrue(upload_post.UploadPostService().is_configured())
            self.assertFalse(upload_post.UploadPostService().auto_upload)


if __name__ == "__main__":
    unittest.main()
