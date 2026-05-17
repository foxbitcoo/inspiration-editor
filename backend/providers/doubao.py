"""
豆包 (火山引擎) Provider 实现
"""

import json
import re
import httpx
from typing import List, Dict

from .base import AIProvider, AnalysisResult, SkillMatchResult, GenerateResult


# ============================================================
# Prompts（可以从外部配置，这里先写死）
# ============================================================

ANALYSIS_PROMPT = """请分析这张图片，严格按以下JSON格式输出，不要输出其他内容：
{
  "content_type": "图片主要内容类型（如：人像/风景/动物/建筑/食物/花卉/物品等）",
  "sub_type": "细分类型（如：单人半身照/城市夜景/猫特写等）",
  "style": ["风格标签1", "风格标签2"],
  "scene": ["场景标签1", "场景标签2"],
  "quality": {
    "清晰度": "高/中/低",
    "光线": "良好/一般/较差",
    "构图": "平衡/紧凑/松散"
  },
  "directions": [
    {"场景": "推荐使用场景1", "理由": "推荐理由1"},
    {"场景": "推荐使用场景2", "理由": "推荐理由2"},
    {"场景": "推荐使用场景3", "理由": "推荐理由3"}
  ]
}"""


class DoubaoProvider(AIProvider):
    """
    豆包 Provider (doubao-seed-2-0-pro)
    
    通过火山引擎 Responses API 调用
    """
    
    @property
    def name(self) -> str:
        return "doubao"
    
    def _build_vision_payload(self, image_base64: str, text_prompt: str) -> List[Dict]:
        """构建带图片的请求体"""
        return [{
            "role": "user",
            "content": [
                {"type": "input_image", "image_url": f"data:image/jpeg;base64,{image_base64}"},
                {"type": "input_text", "text": text_prompt}
            ]
        }]
    
    def _build_text_payload(self, text_prompt: str) -> List[Dict]:
        """构建纯文本请求体"""
        return [{
            "role": "user",
            "content": [
                {"type": "input_text", "text": text_prompt}
            ]
        }]
    
    async def _call_api(self, payload: List[Dict]) -> str:
        """底层 API 调用"""
        headers = {
            "Authorization": f"Bearer {self.config['api_key']}",
            "Content-Type": "application/json"
        }
        async with httpx.AsyncClient(trust_env=False) as client:
            resp = await client.post(
                self.config["api_url"],
                json={"model": self.config["model"], "input": payload},
                headers=headers,
                timeout=120.0
            )
            resp.raise_for_status()
            data = resp.json()
        
        for item in data.get("output", []):
            if item.get("type") == "message":
                for content_item in item.get("content", []):
                    if content_item.get("type") == "output_text":
                        return content_item["text"]
        return ""
    
    # ---------- 核心接口实现 ----------
    
    async def analyze_image(self, image_base64: str) -> AnalysisResult:
        trace_idx = self._start_trace("analyze", f"图片分析, prompt前50字: {ANALYSIS_PROMPT[:50]}...")
        
        try:
            raw = await self._call_api(
                self._build_vision_payload(image_base64, ANALYSIS_PROMPT)
            )
            
            # 解析 JSON
            json_match = re.search(r'\{[\s\S]*\}', raw)
            if json_match:
                result = json.loads(json_match.group())
            else:
                raise ValueError("无法从模型输出中提取JSON")
            
            analysis = AnalysisResult(
                content=[result.get("content_type", "未识别"), result.get("sub_type", "")],
                style=result.get("style", []),
                scene=result.get("scene", []),
                directions=result.get("directions", []),
                quality=result.get("quality", {}),
                raw_text=raw
            )
            
            self._end_trace(trace_idx, f"识别内容:{analysis.content}, 风格:{analysis.style}, 场景:{analysis.scene}")
            return analysis
            
        except Exception as e:
            self._end_trace(trace_idx, success=False, error=str(e))
            raise
    
    async def match_skills(self, analysis: AnalysisResult, skills: List[Dict], top_k: int = 5) -> List[SkillMatchResult]:
        skills_info = "\n".join([
            f"- {s['skill_id']}: {s['name']} - {s['description']} "
            f"(标签: {', '.join(s.get('style_tags', []))}, "
            f"场景: {', '.join(s.get('use_cases', []))})"
            for s in skills
        ])
        
        match_prompt = f"""你是一个 AI 图像风格匹配专家。根据图片分析结果，从 Skill 候选池中推荐最合适的 Top {top_k} 个 Skill。

图片分析结果：
- 内容类型：{', '.join(analysis.content)}
- 风格特征：{', '.join(analysis.style)}
- 场景标签：{', '.join(analysis.scene)}
- 可改造方向：{', '.join([d.get('场景', '') for d in analysis.directions])}

Skill 候选池（共{len(skills)}个）：
{skills_info}

请严格按以下 JSON 格式输出推荐结果，不要输出其他内容：
{{
  "recommendations": [
    {{
      "skill_id": "skill_xxx",
      "score": 95,
      "reason": "匹配理由（50字以内）",
      "difficulty": "简单/中等/困难"
    }}
  ]
}}

评分标准：
- 90-100: 高度匹配，素材与 Skill 风格完美契合
- 75-89: 推荐，素材适合该 Skill 风格
- 60-74: 可尝试，有一定适配度
- 60以下: 不推荐"""
        
        trace_idx = self._start_trace("match", f"匹配{len(skills)}个Skill到分析结果，返回Top{top_k}")
        
        try:
            raw = await self._call_api(self._build_text_payload(match_prompt))
            
            json_match = re.search(r'\{[\s\S]*\}', raw)
            if json_match:
                match_result = json.loads(json_match.group())
            else:
                raise ValueError("无法从模型输出中提取JSON")
            
            results = []
            for rec in match_result.get("recommendations", [])[:top_k]:
                skill = next((s for s in skills if s["skill_id"] == rec["skill_id"]), None)
                if skill:
                    results.append(SkillMatchResult(
                        skill_id=skill["skill_id"],
                        name=skill["name"],
                        score=rec.get("score", 75),
                        reason=rec.get("reason", f"{skill['name']}适合该素材"),
                        tags=skill.get("style_tags", []),
                        prompt_template=skill.get("prompt_template", ""),
                        difficulty=rec.get("difficulty", "中等")
                    ))
            
            self._end_trace(trace_idx, f"返回{len(results)}个推荐: {[r.name for r in results]}")
            return results
            
        except Exception as e:
            self._end_trace(trace_idx, success=False, error=str(e))
            raise
    
    async def generate_image(self, prompt: str, image_base64: str = "", size: str = "1024x1024") -> GenerateResult:
        trace_idx = self._start_trace("generate", f"Seedream prompt: {prompt[:120]}...")

        try:
            payload = {
                "model": self.config.get("image_model", "doubao-seedream-5-0-260128"),
                "prompt": prompt,
                "size": self._normalize_image_size(size),
                "n": 1,
                "response_format": self.config.get("image_response_format", "url"),
            }

            if image_base64:
                payload["image"] = self._to_image_input(image_base64)

            headers = {
                "Authorization": f"Bearer {self.config['api_key']}",
                "Content-Type": "application/json",
            }
            async with httpx.AsyncClient(trust_env=False) as client:
                resp = await client.post(
                    self.config.get("images_url", "https://ark.cn-beijing.volces.com/api/v3/images/generations"),
                    json=payload,
                    headers=headers,
                    timeout=240.0,
                )
                resp.raise_for_status()
                data = resp.json()

            first = (data.get("data") or [{}])[0]
            if first.get("url"):
                image_url = first["url"]
            elif first.get("b64_json"):
                image_url = f"data:image/png;base64,{first['b64_json']}"
            else:
                raise ValueError("Seedream API 没有返回图片 URL 或 base64")

            self._end_trace(trace_idx, f"Seedream generated via {payload['model']}")
            return GenerateResult(success=True, image_url=image_url, prompt_used=prompt)

        except Exception as e:
            self._end_trace(trace_idx, success=False, error=str(e))
            return GenerateResult(success=False, prompt_used=prompt, error=str(e))

    def _normalize_image_size(self, size: str) -> str:
        """Seedream accepts ratio keywords such as 1K/2K/3K/4K and some pixel sizes."""
        configured = self.config.get("image_size", "")
        if configured:
            return configured
        if not size or size == "1024x1024":
            return "2K"
        return size

    def _to_image_input(self, image_base64: str) -> str:
        """Return a Seedream image input as either an existing data URL or a PNG data URL."""
        if image_base64.startswith("data:image/"):
            return image_base64
        return f"data:image/png;base64,{image_base64}"
