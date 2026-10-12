from typing import Any, Dict

import httpx

from fastapi import APIRouter
from pydantic import BaseModel, Field

from api.logging_config import apply_access_log_setting, apply_log_level_setting
from config import Config

router = APIRouter(tags=["Configuration"])


class ConfigUpdateRequest(BaseModel):
    values: Dict[str, Any] = Field(default_factory=dict)


@router.get("/api/config")
async def get_config():
    return {
        "config": Config.as_public_dict(),
        "path": "backend/config.yaml",
    }


@router.put("/api/config")
async def update_config(req: ConfigUpdateRequest):
    Config.update_config(req.values)
    apply_log_level_setting()
    apply_access_log_setting()
    return {
        "config": Config.as_public_dict(),
        "path": "backend/config.yaml",
    }


@router.get("/api/config/aihubmix/check")
async def check_aihubmix_connection():
    """Check the saved key and selected model access without generating content."""
    provider = Config.CONFIG.get("api_providers", {}).get("aihubmix", {})
    key = provider.get("api_key", "")
    if not key:
        return {"ok": False, "message": "请先填写 AIHubMix 密钥并保存配置。"}
    base = str(provider.get("base_url") or "https://aihubmix.com/v1").rstrip("/")
    if not base.endswith("/v1"):
        base += "/v1"
    try:
        async with httpx.AsyncClient(timeout=20, trust_env=False, proxy=Config.provider_proxy("aihubmix") or None) as client:
            response = await client.get(f"{base}/models", headers={"Authorization": f"Bearer {key}"})
        if response.status_code in (401, 403):
            return {"ok": False, "message": "AIHubMix 拒绝访问，请检查密钥、状态和模型权限。"}
        if not response.is_success:
            return {"ok": False, "message": f"AIHubMix 连接失败（HTTP {response.status_code}）。"}
        body = response.json()
        if not isinstance(body, dict) or not isinstance(body.get("data"), list):
            return {"ok": False, "message": "接口返回格式不符合预期，请检查接口地址。"}
        available = {item.get("id") for item in body["data"] if isinstance(item, dict)}
        selected = Config.CONFIG.get("models", {})
        main_roles = ("llm", "vlm", "image_t2i", "image_it2i", "video_first_frame", "video_start_end", "video_reference")
        other_routes = [role for role in main_roles if not str(selected.get(role, "")).startswith("aihubmix/")]
        if other_routes:
            return {"ok": False, "authentication_ok": True,
                    "message": "AIHubMix 密钥认证成功，但部分默认模型仍使用其他服务商。若要统一接入，请点击“统一使用 AIHubMix 模型”并保存。",
                    "other_provider_roles": other_routes, "media_access_verified": False}
        text_models = {str(selected.get(role, "")).split("aihubmix/", 1)[1]
                       for role in ("llm", "vlm") if str(selected.get(role, "")).startswith("aihubmix/")}
        missing_text = sorted(text_models - available)
        if missing_text:
            return {"ok": False, "message": "密钥连接成功，但当前密钥未列出所选文本模型：" + "、".join(missing_text)}
        # The legacy /v1/models list does not prove access to native /ai/v1 media.
        # A successful credential check must not claim image/video permissions.
        return {"ok": True, "message": "密钥认证成功，所选文本模型已在可用列表中。图片、视频权限及异步任务开通状态仍需确认。",
                "media_access_verified": False}
    except (httpx.HTTPError, ValueError):
        return {"ok": False, "message": "无法连接 AIHubMix，请检查网络、接口地址或代理设置。"}
