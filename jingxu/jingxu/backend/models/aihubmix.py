"""AIHubMix chat and native media protocols, with model-schema validation.

Media creation is submitted exactly once. If a response or polling is interrupted,
the account task list can recover it; retrying creation may incur another charge.
"""

import base64
import logging
import mimetypes
import os
import re
import time
import uuid
from pathlib import Path
from urllib.parse import quote, unquote, urljoin, urlsplit

import httpx

from config import Config

logger = logging.getLogger(__name__)


class AIHubMixTaskError(RuntimeError):
    """A failed/uncertain task carries enough state to resume without resubmitting."""

    def __init__(self, message, *, task_id=None, error_code=None, model=None, recoverable=False):
        super().__init__(message)
        self.task_id = task_id
        self.error_code = error_code
        self.model = model
        self.recoverable = recoverable


class AIHubMixClient:
    IMAGE_ENDPOINT = "/ai/v1/images/generations"
    VIDEO_ENDPOINT = "/ai/v1/videos"

    def __init__(self, api_key=None, base_url=None, timeout=300, poll_interval=15,
                 task_timeout=1800, http_client=None):
        provider = Config.CONFIG.get("api_providers", {}).get("aihubmix", {})
        self.api_key = api_key if api_key is not None else provider.get("api_key", "")
        self.base_url = (base_url or provider.get("base_url") or "https://aihubmix.com/v1").rstrip("/")
        parsed = urlsplit(self.base_url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.query or parsed.fragment or parsed.username:
            raise ValueError("AIHubMix 接口地址必须是有效的 HTTP(S) Base URL")
        # Native media and public schemas live beside /v1, not below /v1.
        self.origin = self.base_url[:-3] if self.base_url.endswith("/v1") else self.base_url
        self.chat_url = self.base_url + ("/chat/completions" if self.base_url.endswith("/v1") else "/v1/chat/completions")
        self.timeout = timeout
        self.poll_interval = poll_interval
        self.task_timeout = task_timeout
        self._schemas = {}
        proxy = Config.provider_proxy("aihubmix")
        self._owns_http = http_client is None
        self.http = http_client or httpx.Client(proxy=proxy or None, trust_env=False, follow_redirects=True)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        if self._owns_http:
            self.http.close()

    @staticmethod
    def _model(model):
        model = str(model or "").removeprefix("api/").removeprefix("aihubmix/")
        if not model:
            raise ValueError("请选择 AIHubMix 模型")
        return model

    def _safe(self, value):
        text = str(value)
        return text.replace(self.api_key, "[redacted]") if self.api_key else text

    def _request(self, method, url, *, authenticated=True, timeout=None, **kwargs):
        if authenticated and not self.api_key:
            raise RuntimeError("请先在设置中填写 AIHubMix API 密钥")
        headers = {"Authorization": f"Bearer {self.api_key}"} if authenticated else {}
        try:
            response = self.http.request(method, url, headers=headers, timeout=timeout or self.timeout, **kwargs)
        except httpx.RequestError:
            creating_media = method == "POST" and urlsplit(url).path in {self.IMAGE_ENDPOINT, self.VIDEO_ENDPOINT}
            if creating_media:
                raise AIHubMixTaskError("AIHubMix 提交响应中断，无法确认是否已创建任务；已停止重发，请先在平台任务列表核查。",
                                       error_code="submission_unknown") from None
            raise AIHubMixTaskError("AIHubMix 请求中断，请检查网络和代理。", error_code="request_interrupted") from None
        if response.is_error:
            error = {}
            try:
                error = response.json().get("error", {})
                if isinstance(error, dict):
                    detail = ": ".join(str(error.get(k)) for k in ("code", "message", "tid") if error.get(k))
                else:
                    detail = str(error)
            except (ValueError, AttributeError):
                detail = "接口未返回有效错误详情"
            code = error.get("code") if isinstance(error, dict) else None
            raise AIHubMixTaskError(self._safe(f"AIHubMix HTTP {response.status_code}: {detail}"),
                                   error_code=code or f"http_{response.status_code}")
        return response

    def _json(self, method, path, **kwargs):
        response = self._request(method, self.origin + path, **kwargs)
        try:
            data = response.json()
        except ValueError:
            raise AIHubMixTaskError("AIHubMix 返回了无效 JSON；请检查平台任务记录，不要自动重复生成",
                                   error_code="submission_unknown" if method == "POST" else "invalid_response") from None
        if not isinstance(data, dict):
            raise AIHubMixTaskError("AIHubMix 返回了无效响应结构",
                                   error_code="submission_unknown" if method == "POST" else "invalid_response")
        return data

    @staticmethod
    def _media_url(value):
        value = str(value)
        if value.startswith(("https://", "http://", "data:", "asset://")):
            return value
        parsed = urlsplit(value)
        if parsed.scheme == "file":
            if parsed.netloc not in {"", "localhost"}:
                raise ValueError("不支持远程 file:// 媒体")
            path = Path(unquote(parsed.path))
        elif parsed.scheme:
            raise ValueError("媒体必须为本地路径、HTTP(S)、data URI 或 asset:// 引用")
        else:
            path = Path(value)
        if not path.is_file():
            raise FileNotFoundError(f"媒体文件不存在: {path}")
        mime = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        return f"data:{mime};base64,{base64.b64encode(path.read_bytes()).decode('ascii')}"

    def query(self, prompt, image_urls=None, model=None, web_search=False):
        model = self._model(model)
        # Official AIHubMix :surfing suffix supplies search for any chat model.
        if web_search and not model.endswith(":surfing"):
            model += ":surfing"
        content = [{"type": "text", "text": prompt}]
        content.extend({"type": "image_url", "image_url": {"url": self._media_url(p)}} for p in (image_urls or []))
        response = self._request("POST", self.chat_url, json={
            "model": model, "messages": [{"role": "user", "content": content}], "stream": False,
        })
        try:
            text = response.json()["choices"][0]["message"]["content"]
            if isinstance(text, list):
                text = "".join(part.get("text", "") for part in text if isinstance(part, dict))
            if not isinstance(text, str) or not text.strip():
                raise ValueError()
            return text
        except (ValueError, KeyError, IndexError, TypeError):
            raise RuntimeError("AIHubMix 未返回有效文本内容") from None

    def _schema(self, model, endpoint):
        cache_key = (model, endpoint)
        if cache_key not in self._schemas:
            data = self._json("GET", f"/call/schema/models/{quote(model, safe='')}/endpoints", authenticated=False)
            native = next((item for item in data.get("endpoints", []) if item.get("path") == endpoint), None)
            schema = native.get("request", {}).get("schema") if native else None
            if not isinstance(schema, dict) or not schema.get("properties"):
                raise ValueError(f"模型 {model} 没有可用的 AIHubMix 原生媒体接口 Schema，请选择其他模型")
            self._schemas[cache_key] = schema
        return self._schemas[cache_key]

    @classmethod
    def _validate(cls, value, schema, location="请求"):
        """Validate the actual media schema without adding a dependency."""
        if not isinstance(schema, dict):
            return
        for branch in schema.get("allOf", []):
            cls._validate(value, branch, location)
        if "not" in schema:
            try:
                cls._validate(value, schema["not"], location)
            except ValueError:
                pass
            else:
                raise ValueError(f"{location} 的素材组合不受该模型支持")
        if "if" in schema:
            try:
                cls._validate(value, schema["if"], location)
            except ValueError:
                cls._validate(value, schema.get("else", {}), location)
            else:
                cls._validate(value, schema.get("then", {}), location)
        for keyword in ("anyOf", "oneOf"):
            if keyword in schema:
                valid = 0
                for branch in schema[keyword]:
                    try:
                        cls._validate(value, branch, location)
                        valid += 1
                    except ValueError:
                        pass
                if not valid or (keyword == "oneOf" and valid != 1):
                    raise ValueError(f"{location} 不符合该模型的支持范围")
        if "const" in schema and value != schema["const"]:
            raise ValueError(f"{location} 不符合模型要求")
        if "enum" in schema and value not in schema["enum"]:
            raise ValueError(f"{location} 不支持 {value!r}，可选值: {schema['enum']}")
        types = schema.get("type", [])
        types = [types] if isinstance(types, str) else types
        predicates = {
            "null": value is None, "string": isinstance(value, str), "object": isinstance(value, dict),
            "array": isinstance(value, list), "boolean": isinstance(value, bool),
            "integer": isinstance(value, int) and not isinstance(value, bool),
            "number": isinstance(value, (int, float)) and not isinstance(value, bool),
        }
        if types and not any(predicates.get(t, True) for t in types):
            raise ValueError(f"{location} 参数类型不正确")
        if isinstance(value, dict):
            properties = schema.get("properties", {})
            for required in schema.get("required", []):
                if required not in value:
                    raise ValueError(f"{location} 缺少 {required}")
            for key, item in value.items():
                if key not in properties and schema.get("additionalProperties") is False:
                    raise ValueError(f"该模型不支持 {location}.{key}")
                cls._validate(item, properties.get(key, {}), f"{location}.{key}")
        if isinstance(value, list):
            if len(value) < schema.get("minItems", 0) or len(value) > schema.get("maxItems", float("inf")):
                raise ValueError(f"{location} 素材数量超出模型支持范围")
            for i, item in enumerate(value):
                cls._validate(item, schema.get("items", {}), f"{location}[{i}]")
            if "contains" in schema:
                matches = 0
                for item in value:
                    try:
                        cls._validate(item, schema["contains"], location)
                        matches += 1
                    except ValueError:
                        pass
                if matches < schema.get("minContains", 1) or matches > schema.get("maxContains", float("inf")):
                    raise ValueError(f"{location} 的素材类型数量或首尾帧组合不受模型支持")
        if isinstance(value, str):
            if len(value) < schema.get("minLength", 0) or len(value) > schema.get("maxLength", float("inf")):
                raise ValueError(f"{location} 长度超出模型支持范围")
            if "pattern" in schema and not re.search(schema["pattern"], value):
                raise ValueError(f"{location} 格式不符合模型要求")
            sizing = schema.get("x-sizing", {}).get("constraints", {})
            if sizing and re.fullmatch(r"\d+x\d+", value):
                width, height = map(int, value.split("x"))
                for name, amount in (("pixels", width * height), ("width", width), ("height", height)):
                    bounds = sizing.get(name, {})
                    if amount < bounds.get("minimum", 0) or amount > bounds.get("maximum", float("inf")):
                        raise ValueError(f"{location} 尺寸超出模型支持范围")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if value < schema.get("minimum", float("-inf")) or value > schema.get("maximum", float("inf")):
                raise ValueError(f"{location} 数值超出模型支持范围")

    def _finish_task(self, task, media, task_callback=None):
        task_id = task.get("id")
        if not task_id:
            raise AIHubMixTaskError("AIHubMix 未返回任务 ID，请检查平台任务列表，不要自动重复生成", error_code="submission_unknown")
        model = task.get("model")
        if task_callback:
            task_callback({"id": task_id, "model": model, "status": task.get("status")})
        logger.info("AIHubMix %s task created: %s", media, self._safe(task_id))
        deadline = time.monotonic() + (min(self.task_timeout, 600) if media == "images" else self.task_timeout)
        while task.get("status") in {"pending", "in_progress"}:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AIHubMixTaskError(f"AIHubMix 任务 {task_id} 等待超时；可查询已有任务，请勿重复提交", task_id=task_id,
                                       error_code="poll_timeout", model=model, recoverable=True)
            time.sleep(min(self.poll_interval, remaining))
            if time.monotonic() >= deadline:
                raise AIHubMixTaskError(f"AIHubMix 任务 {task_id} 等待超时；可查询已有任务，请勿重复提交", task_id=task_id,
                                       error_code="poll_timeout", model=model, recoverable=True)
            try:
                task = self._json("GET", f"/ai/v1/{media}/{quote(str(task_id), safe='')}", timeout=min(60, max(1, deadline - time.monotonic())))
            except RuntimeError as exc:
                expired = getattr(exc, "error_code", "") in {"http_404", "http_410", "task_not_found", "task_expired"}
                raise AIHubMixTaskError(self._safe(f"AIHubMix 任务 {task_id} 查询失败: {exc}；可查询已有任务，不要重复提交"),
                                       task_id=task_id, error_code="result_expired" if expired else "query_failed", model=model, recoverable=not expired) from None
            if task_callback:
                task_callback({"id": task_id, "model": model, "status": task.get("status")})
        if task.get("status") != "completed":
            error = task.get("error") or {}
            detail = ": ".join(str(error.get(k)) for k in ("code", "message") if error.get(k)) if isinstance(error, dict) else str(error)
            code = error.get("code") if isinstance(error, dict) else None
            message = "内容审核未通过；已停止自动重试。" if code in {"output_policy_violation", "input_policy_violation"} else detail
            raise AIHubMixTaskError(self._safe(f"AIHubMix 任务 {task_id}: {task.get('status')} {message}"),
                                   task_id=task_id, error_code=code or "task_failed", model=model)
        if task.get("output_error"):
            raise AIHubMixTaskError(f"AIHubMix 任务 {task_id} 结果读取失败，可查询已有任务。", task_id=task_id,
                                   error_code="output_read_failed", model=model, recoverable=True)
        return task

    def _save_output(self, output, path):
        if output.get("b64_json"):
            encoded = output["b64_json"]
            encoded = encoded.split(",", 1)[1] if encoded.startswith("data:") else encoded
            try:
                data = base64.b64decode(encoded, validate=True)
            except (ValueError, TypeError):
                raise RuntimeError("AIHubMix 图片结果 Base64 无效") from None
        elif output.get("content_url"):
            url = urljoin(self.origin + "/", output["content_url"])
            if url.startswith("data:"):
                return self._save_output({"b64_json": url}, path)
            if urlsplit(url).scheme not in {"http", "https"}:
                raise RuntimeError("AIHubMix 返回了无效的结果下载地址")
            # Never send the API key to another origin (e.g. an upstream CDN).
            authenticated = urlsplit(url).netloc == urlsplit(self.origin).netloc and urlsplit(url).scheme == urlsplit(self.origin).scheme
            data = self._request("GET", url, authenticated=authenticated, timeout=120).content
        else:
            raise RuntimeError("AIHubMix 已完成任务没有返回可下载结果，请检查平台记录")
        if not data:
            raise RuntimeError("AIHubMix 下载结果为空，请检查平台已有结果")
        path = Path(path).absolute()
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + f".{uuid.uuid4().hex}.part")
        try:
            temporary.write_bytes(data)
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
        return str(path)

    def generate_image(self, prompt, size="1024x1024", model=None, save_dir=None,
                       image_urls=None, quality=None, task_id=None, task_callback=None):
        model = self._model(model)
        if task_id:
            try:
                task = self._json("GET", f"/ai/v1/images/{quote(str(task_id), safe='')}")
            except RuntimeError as exc:
                expired = getattr(exc, "error_code", "") in {"http_404", "http_410", "task_not_found", "task_expired"}
                raise AIHubMixTaskError(self._safe(f"已有任务 {task_id} 查询失败: {exc}"), task_id=task_id,
                                       error_code="result_expired" if expired else "query_failed", model=model, recoverable=not expired) from None
            if task.get("model") and task["model"] != model:
                raise AIHubMixTaskError("已有任务的模型与当前选择不一致，请使用该任务原模型查询。", task_id=task_id,
                                       error_code="task_model_mismatch", model=task["model"], recoverable=True)
        else:
            schema = self._schema(model, self.IMAGE_ENDPOINT)
            payload = {"model": model, "prompt": prompt, "n": 1, "size": size.replace("*", "x"), "async": True}
            if image_urls:
                payload["images"] = [self._media_url(p) for p in image_urls]
            extra = {"watermark": False} if model.startswith("doubao-seedream-") else {}
            if quality is not None:
                extra["quality"] = quality
            if extra:
                payload["extra"] = extra
            self._validate(payload, schema)
            task = self._json("POST", self.IMAGE_ENDPOINT, json=payload)
        task.setdefault("model", model)
        task = self._finish_task(task, "images", task_callback=task_callback)
        directory = Path(save_dir or Path(Config.RESULT_DIR) / "aihubmix" / "images")
        output = task.get("output") or []
        if not output:
            raise AIHubMixTaskError(f"AIHubMix 任务 {task['id']} 已完成但没有图片结果，可查询已有任务。",
                                   task_id=task["id"], error_code="output_read_failed", model=model, recoverable=True)
        try:
            return [self._save_output(item, directory / f"{uuid.uuid4().hex}.png") for item in output]
        except (RuntimeError, OSError) as exc:
            expired = getattr(exc, "error_code", "") in {"http_410", "result_expired", "task_expired"}
            next_step = "平台结果已过期。" if expired else "可查询已有任务重新下载。"
            raise AIHubMixTaskError(self._safe(f"图片已生成，保存结果失败: {exc}；{next_step}"),
                                   task_id=task["id"], error_code="result_expired" if expired else "download_failed", model=model, recoverable=not expired) from None

    def generate_video(self, prompt, image_path, save_path, model, duration=5, **kwargs):
        model = self._model(model)
        schema = self._schema(model, self.VIDEO_ENDPOINT)
        properties = schema.get("properties", {})
        extra_properties = properties.get("extra", {}).get("properties", {})
        payload = {"model": model, "prompt": prompt, "duration": duration}
        frames = []
        if image_path:
            frames.append({"frame_type": "first_frame", "image_url": {"url": self._media_url(image_path)}})
        last = kwargs.pop("last_image_path", None)
        if last:
            frames.append({"frame_type": "last_frame", "image_url": {"url": self._media_url(last)}})
        if frames:
            payload["frame_images"] = frames
        references = []
        for key, media_type in (("reference_image_paths", "image_url"), ("reference_video_paths", "video_url")):
            references.extend({"type": media_type, "url": self._media_url(p)} for p in (kwargs.pop(key, None) or []))
        single_ref = kwargs.pop("reference_image_path", None)
        if single_ref:
            references.append({"type": "image_url", "url": self._media_url(single_ref)})
        for key, media_type in (("reference_audio_path", "audio_url"),):
            value = kwargs.pop(key, None)
            if value:
                references.append({"type": media_type, "url": self._media_url(value)})
        if references:
            payload["input_references"] = references
        if kwargs.pop("first_clip_path", None):
            raise ValueError(f"模型 {model} 的原生协议不支持视频续写 first_clip_path；参考视频请使用 reference_video_paths")
        audio_path = kwargs.pop("audio_path", None)
        if audio_path:
            if "input.audio_url" not in extra_properties:
                raise ValueError(f"模型 {model} 不支持指定音频驱动视频")
            payload.setdefault("extra", {})["input.audio_url"] = self._media_url(audio_path)
        ratio = kwargs.pop("video_ratio", "16:9")
        resolution = kwargs.pop("resolution", None)
        if "size" in properties and "resolution" not in properties:
            sizes = {"480p": (854, 480), "720p": (1280, 720), "1080p": (1920, 1080)}
            w, h = sizes.get(str(resolution or "720p").lower(), (None, None))
            if not w or ratio not in {"16:9", "9:16", "1:1"}:
                raise ValueError("该模型不支持请求的分辨率或视频比例")
            if ratio == "9:16":
                w, h = h, w
            elif ratio == "1:1":
                w = h
            payload["size"] = f"{w}x{h}"
        else:
            if resolution:
                payload["resolution"] = str(resolution).upper() if str(resolution).lower().endswith("k") else str(resolution).lower()
            if ratio and "aspect_ratio" in properties:
                payload["aspect_ratio"] = ratio
            elif ratio not in {None, "", "16:9"}:
                raise ValueError(f"模型 {model} 不支持指定视频比例 {ratio}；首帧模式可通过素材比例控制")
        audio = kwargs.pop("audio", None)
        generated_audio = kwargs.pop("generate_audio", None)
        if audio is not None and generated_audio is not None and audio != generated_audio:
            raise ValueError("audio 与 generate_audio 参数冲突")
        if generated_audio is not None or audio is not None:
            payload["generate_audio"] = generated_audio if generated_audio is not None else audio
        sound = kwargs.pop("sound", "")
        if sound:
            if "generate_audio" not in properties or sound not in {"on", "off"}:
                raise ValueError(f"模型 {model} 不支持 sound={sound!r}")
            sound_audio = sound == "on"
            if "generate_audio" in payload and payload["generate_audio"] != sound_audio:
                raise ValueError("声音生成参数冲突")
            payload["generate_audio"] = sound_audio
        for key, value in kwargs.items():
            if value is None or value == "":
                continue
            # Neutral legacy wrapper defaults carry no provider-specific request.
            if (key, value) in (("mode", "pro"), ("cfg_scale", 0.5)):
                continue
            if key in properties:
                payload[key] = value
                continue
            extra_key = "input.negative_prompt" if key == "negative_prompt" and "input.negative_prompt" in extra_properties else key
            if extra_key not in extra_properties:
                raise ValueError(f"模型 {model} 不支持控制参数 {key}")
            payload.setdefault("extra", {})[extra_key] = value
        self._validate(payload, schema)
        task = self._finish_task(self._json("POST", self.VIDEO_ENDPOINT, json=payload), "videos")
        output = task.get("output") or []
        if not output:
            raise RuntimeError(f"AIHubMix 任务 {task['id']} 已完成但没有视频结果")
        result = output[0]
        self._save_output(result, save_path)
        return result.get("content_url") or str(Path(save_path).absolute())
