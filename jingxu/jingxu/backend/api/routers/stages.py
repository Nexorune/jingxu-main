from fastapi import APIRouter

router = APIRouter(tags=["Stages"])


@router.get("/api/stages")
async def list_stages():
    return {
        "stages": [
            {"id": "script_generation", "name": "故事方案", "order": 1, "description": "将创意整理为故事、剧本、角色与场景"},
            {"id": "character_design", "name": "角色/场景设计", "order": 2, "description": "生成角色设计图和场景背景"},
            {"id": "storyboard", "name": "镜头方案", "order": 3, "description": "拆解镜头、画面描述和时长"},
            {"id": "reference_generation", "name": "参考图生成", "order": 4, "description": "生成高精度参考图"},
            {"id": "video_generation", "name": "视频片段", "order": 5, "description": "按镜头生成视频片段并选择版本"},
            {"id": "post_production", "name": "成片合成", "order": 6, "description": "按剧集顺序拼接已选视频片段"},
        ]
    }
