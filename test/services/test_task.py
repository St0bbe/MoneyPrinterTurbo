import unittest
import os
import sys
from pathlib import Path
from unittest.mock import patch

# add project root to python path
sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from app.services import task as tm
from app.models.schema import MaterialInfo, VideoParams

resources_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "resources")

class TestTaskService(unittest.TestCase):
    def setUp(self):
        pass
    
    def tearDown(self):
        pass

    def test_generate_script_forwards_advanced_prompt_options(self):
        """
        任务生成入口和 WebUI/API 共用 VideoParams。这里验证自动生成文案时，
        高级提示词参数会继续传到 LLM 服务层，避免只在 /scripts 接口生效。
        """
        params = VideoParams(
            video_subject="咖啡",
            video_script="",
            video_language="zh-CN",
            paragraph_number=2,
            video_script_prompt="语气轻松",
            custom_system_prompt="Only write short narration.",
        )

        with patch.object(tm.llm, "generate_script", return_value="生成的文案") as generate:
            result = tm.generate_script("task-id", params)

        self.assertEqual(result, "生成的文案")
        generate.assert_called_once_with(
            video_subject="咖啡",
            language="zh-CN",
            paragraph_number=2,
            video_script_prompt="语气轻松",
            custom_system_prompt="Only write short narration.",
        )
    
    def test_task_local_materials(self):
        # Exercise the complete offline render with a synthetic image and silent WAV.
        import tempfile
        import wave
        from uuid import uuid4
        from PIL import Image
        from moviepy import VideoFileClip
        from app.models import const
        from app.models.schema import VideoAspect
        from app.utils import utils

        task_id = str(uuid4())
        with tempfile.TemporaryDirectory(dir=utils.storage_dir(create=True)) as root:
            image_path = os.path.join(root, "image.png")
            audio_path = os.path.join(root, "narration.wav")
            Image.new("RGB", (480, 480), (25, 90, 160)).save(image_path)
            with wave.open(audio_path, "wb") as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(16000)
                wav.writeframes(b"\0" * 16000 * 2)
            params = VideoParams(
                video_subject="Offline smoke test",
                video_script="Local test.",
                video_source="local",
                video_materials=[MaterialInfo(provider="local", url=image_path)],
                custom_audio_file=audio_path,
                video_clip_duration=2,
                video_count=1,
                subtitle_enabled=False,
                bgm_type="none",
                bgm_file="",
            )
            # Only use the temporary directory for local input paths. No external
            # providers, API credentials, music, or posting are required.
            original_storage_dir = utils.storage_dir
            def test_storage_dir(sub_dir="", create=False):
                if sub_dir in ("local_videos", "local_audio"):
                    return root
                return original_storage_dir(sub_dir, create)

            try:
                with patch.object(utils, "storage_dir", side_effect=test_storage_dir), \
                     patch.object(VideoAspect, "to_resolution", return_value=(480, 480)), \
                     patch.object(tm.upload_post.upload_post_service, "is_configured", return_value=False):
                    result = tm.start(task_id, params)
                self.assertIsNotNone(result)
                self.assertEqual(tm.sm.state.get_task(task_id)["state"], const.TASK_STATE_COMPLETE)
                with VideoFileClip(result["videos"][0]) as clip:
                    self.assertAlmostEqual(clip.duration, 1, delta=0.15)
                    self.assertEqual(tuple(clip.size), (480, 480))
            finally:
                import shutil
                tm.sm.state.delete_task(task_id)
                shutil.rmtree(utils.task_dir(task_id), ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
