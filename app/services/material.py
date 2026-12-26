import os
import random
import threading
import tempfile
from typing import List
from urllib.parse import urlencode

import requests
from loguru import logger
from moviepy.video.io.VideoFileClip import VideoFileClip

from app.config import config
from app.models.schema import MaterialInfo, VideoAspect, VideoConcatMode
from app.utils import utils

# Thread-safe counter for API key rotation
_api_key_counter = 0
_api_key_lock = threading.Lock()


def _get_tls_verify() -> bool:
    # 默认开启 TLS 证书校验，防止素材搜索和下载过程被中间人篡改。
    # 仅在企业代理、自签证书等明确需要的场景下，允许用户通过
    # `config.toml` 显式设置 `tls_verify = false` 临时关闭。
    tls_verify = config.app.get("tls_verify", True)
    if isinstance(tls_verify, str):
        tls_verify = tls_verify.strip().lower() not in ("0", "false", "no", "off")

    if not tls_verify:
        logger.warning(
            "TLS certificate verification is disabled by config.app.tls_verify=false. "
            "Only use this in trusted proxy environments."
        )

    return bool(tls_verify)


def get_api_key(cfg_key: str):
    api_keys = config.app.get(cfg_key)
    if not api_keys:
        raise ValueError(
            f"{cfg_key} is not set. Please configure it in config.toml."
        )

    # if only one key is provided, return it
    if isinstance(api_keys, str):
        return api_keys

    global _api_key_counter
    with _api_key_lock:
        key = api_keys[_api_key_counter % len(api_keys)]
        _api_key_counter += 1
        return key


def search_videos_pexels(
    search_term: str,
    minimum_duration: int,
    video_aspect: VideoAspect = VideoAspect.portrait,
) -> List[MaterialInfo]:
    aspect = VideoAspect(video_aspect)
    video_orientation = aspect.name
    video_width, video_height = aspect.to_resolution()
    api_key = get_api_key("pexels_api_keys")
    headers = {
        "Authorization": api_key,
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/115.0.0.0 Safari/537.36",
    }
    # Build URL
    params = {"query": search_term, "per_page": 20, "orientation": video_orientation}
    query_url = f"https://api.pexels.com/videos/search?{urlencode(params)}"
    logger.info(f"searching videos for: {search_term}")

    try:
        r = requests.get(
            query_url,
            headers=headers,
            proxies=config.proxy,
            verify=_get_tls_verify(),
            timeout=(30, 60),
        )
        response = r.json()
        video_items = []
        if "videos" not in response:
            logger.error("search videos failed: unexpected provider response")
            return video_items
        videos = response["videos"]
        # loop through each video in the result
        for v in videos:
            duration = v["duration"]
            # check if video has desired minimum duration
            if duration < minimum_duration:
                continue
            video_files = v["video_files"]
            # Prefer the requested resolution, but keep compatible HD/SD
            # material when a provider does not have that exact encoding.
            candidates = [
                video for video in video_files
                if video.get("link") and min(int(video.get("width") or 0), int(video.get("height") or 0)) >= 480
            ]
            if candidates:
                target_ratio = video_width / video_height
                selected = min(candidates, key=lambda v: (
                    abs(int(v["width"]) / int(v["height"]) - target_ratio),
                    abs(int(v["width"]) * int(v["height"]) - video_width * video_height),
                ))
                video_items.append(MaterialInfo(provider="pexels", url=selected["link"], duration=duration))
        return video_items
    except Exception as e:
        logger.error(f"search videos failed: {type(e).__name__}")

    return []


def search_videos_pixabay(
    search_term: str,
    minimum_duration: int,
    video_aspect: VideoAspect = VideoAspect.portrait,
) -> List[MaterialInfo]:
    aspect = VideoAspect(video_aspect)

    video_width, video_height = aspect.to_resolution()

    api_key = get_api_key("pixabay_api_keys")
    # Build URL
    params = {
        "q": search_term,
        "video_type": "all",  # Accepted values: "all", "film", "animation"
        "per_page": 50,
        "key": api_key,
    }
    query_url = f"https://pixabay.com/api/videos/?{urlencode(params)}"
    logger.info(f"searching videos for: {search_term}")

    try:
        r = requests.get(
            query_url, proxies=config.proxy, verify=_get_tls_verify(), timeout=(30, 60)
        )
        response = r.json()
        video_items = []
        if "hits" not in response:
            logger.error("search videos failed: unexpected provider response")
            return video_items
        videos = response["hits"]
        target_ratio = video_width / video_height
        ranked = []
        for v in videos:
            duration = v["duration"]
            if duration < minimum_duration:
                continue
            candidates = [
                item for item in v["videos"].values()
                if item.get("url") and min(int(item.get("width") or 0), int(item.get("height") or 0)) >= 360
            ]
            if not candidates:
                continue
            selected = min(candidates, key=lambda item: (
                abs(int(item["width"]) / int(item["height"]) - target_ratio),
                abs(int(item["width"]) * int(item["height"]) - video_width * video_height),
            ))
            ratio = int(selected["width"]) / int(selected["height"])
            ranked.append((abs(ratio - target_ratio), MaterialInfo(
                provider="pixabay", url=selected["url"], duration=duration
            )))
        # Prefer vertical footage among the provider's most relevant search results.
        # Keep relevance order within each orientation class.
        ranked = sorted(enumerate(ranked), key=lambda entry: (entry[0] // 8, entry[1][0] > 0.15))
        video_items = [item for _, (_, item) in ranked]
        return video_items
    except Exception as e:
        logger.error(f"search videos failed: {type(e).__name__}")

    return []


def save_video(video_url: str, save_dir: str = "") -> str:
    if not save_dir:
        save_dir = utils.storage_dir("cache_videos")

    os.makedirs(save_dir, exist_ok=True)

    url_without_query = video_url.split("?")[0]
    url_hash = utils.md5(url_without_query)
    video_id = f"vid-{url_hash}"
    video_path = f"{save_dir}/{video_id}.mp4"

    # if video already exists, return the path
    if os.path.exists(video_path) and os.path.getsize(video_path) > 0:
        logger.info(f"video already exists: {video_path}")
        return video_path

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/115.0.0.0 Safari/537.36"
    }

    # Download to a unique temporary file; another worker must never see a partial
    # or invalid response as a cache hit.
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(dir=save_dir, suffix=".mp4", delete=False) as f:
            temp_path = f.name
            with requests.get(
                video_url,
                headers=headers,
                proxies=config.proxy,
                verify=_get_tls_verify(),
                timeout=(60, 240),
                stream=True,
            ) as response:
                response.raise_for_status()
                for chunk in response.iter_content(chunk_size=1024 * 1024):
                    if chunk:
                        f.write(chunk)

        with VideoFileClip(temp_path) as clip:
            if not clip.duration or clip.duration <= 0 or not clip.fps or clip.fps <= 0:
                return ""
        os.replace(temp_path, video_path)
        return video_path
    except Exception as exc:
        logger.warning(f"video download/validation failed: {type(exc).__name__}")
        return ""
    finally:
        if temp_path and os.path.exists(temp_path):
            os.remove(temp_path)


def download_videos(
    task_id: str,
    search_terms: List[str],
    source: str = "pexels",
    video_aspect: VideoAspect = VideoAspect.portrait,
    video_contact_mode: VideoConcatMode = VideoConcatMode.random,
    audio_duration: float = 0.0,
    max_clip_duration: int = 5,
) -> List[str]:
    valid_video_items = []
    valid_video_urls = []
    found_duration = 0.0
    search_videos = search_videos_pexels
    if source == "pixabay":
        search_videos = search_videos_pixabay

    for search_term in search_terms:
        video_items = search_videos(
            search_term=search_term,
            minimum_duration=max_clip_duration,
            video_aspect=video_aspect,
        )
        logger.info(f"found {len(video_items)} videos for '{search_term}'")

        for item in video_items:
            if item.url not in valid_video_urls:
                valid_video_items.append(item)
                valid_video_urls.append(item.url)
                found_duration += item.duration

    logger.info(
        f"found total videos: {len(valid_video_items)}, required duration: {audio_duration} seconds, found duration: {found_duration} seconds"
    )
    video_paths = []

    material_directory = config.app.get("material_directory", "").strip()
    if material_directory == "task":
        material_directory = utils.task_dir(task_id)
    elif material_directory and not os.path.isdir(material_directory):
        material_directory = ""

    concat_mode_value = getattr(video_contact_mode, "value", video_contact_mode)
    if concat_mode_value == VideoConcatMode.random.value:
        random.shuffle(valid_video_items)

    total_duration = 0.0
    for item in valid_video_items:
        try:
            logger.info("downloading video material")
            saved_video_path = save_video(
                video_url=item.url, save_dir=material_directory
            )
            if saved_video_path:
                logger.info(f"video saved: {saved_video_path}")
                video_paths.append(saved_video_path)
                seconds = min(max_clip_duration, item.duration)
                total_duration += seconds
                if total_duration >= audio_duration:
                    logger.info(
                        f"total duration of downloaded videos: {total_duration} seconds, skip downloading more"
                    )
                    break
        except Exception as e:
            logger.error(f"failed to download video: {type(e).__name__}")
    logger.success(f"downloaded {len(video_paths)} videos")
    return video_paths


def download_scene_videos(task_id, scene_queries, source, video_aspect):
    """Select exactly one related clip per scene, preserving narration order."""
    search = search_videos_pixabay if source == "pixabay" else search_videos_pexels
    directory = config.app.get("material_directory", "").strip()
    if directory == "task":
        directory = utils.task_dir(task_id)
    elif directory and not os.path.isdir(directory):
        directory = ""
    existing = {}
    paths = []
    used = set()
    for index, queries in enumerate(scene_queries, 1):
        selected = None
        for query in queries:
            if query not in existing:
                existing[query] = search(query, 1, video_aspect)
            candidates = sorted(existing[query], key=lambda item: item.url in used)
            for candidate in candidates[:5]:
                try:
                    selected = save_video(candidate.url, save_dir=directory)
                except Exception as exc:
                    logger.warning(f"Scene {index}: material download failed: {type(exc).__name__}")
                    continue
                if selected:
                    used.add(candidate.url)
                    break
            if selected:
                break
        if not selected:
            raise ValueError(f"No stock footage for scene {index}: {queries}. Try different search terms or local footage.")
        paths.append(selected)
        logger.info(f"Scene {index} / {len(scene_queries)}: {query}")
    return paths


if __name__ == "__main__":
    download_videos(
        "test123", ["Money Exchange Medium"], audio_duration=100, source="pixabay"
    )
