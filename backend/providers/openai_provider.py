"""
OpenAI Provider implementation.

Uses Responses API for image understanding and Skill matching, and Images API
for GPT Image generation.
"""

import json
import re
from typing import Any, Dict, List

import httpx

from .base import AIProvider, AnalysisResult, GenerateResult, SkillMatchResult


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


class OpenAIProvider(AIProvider):
    @property
    def name(self) -> str:
        return "openai"

    def _headers(self) -> Dict[str, str]:
        api_key = self.config.get("api_key", "")
        if not api_key:
            raise ValueError("OPENAI_API_KEY 未配置，请在 backend/.env 中填写后重启后端")
        return {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

    def _build_text_payload(self, text_prompt: str) -> List[Dict[str, Any]]:
        return [
            {
                "role": "user",
                "content": [{"type": "input_text", "text": text_prompt}],
            }
        ]

    def _build_vision_payload(self, image_base64: str, text_prompt: str) -> List[Dict[str, Any]]:
        return [
            {
                "role": "user",
                "content": [
                    {
                        "type": "input_image",
                        "image_url": self._to_data_url(image_base64),
                    },
                    {"type": "input_text", "text": text_prompt},
                ],
            }
        ]

    def _to_data_url(self, image_base64: str) -> str:
        if image_base64.startswith("data:image/"):
            return image_base64
        return f"data:image/jpeg;base64,{image_base64}"

    async def _call_api(self, payload: List[Dict[str, Any]]) -> str:
        async with httpx.AsyncClient(trust_env=False) as client:
            resp = await client.post(
                self.config["responses_url"],
                json={"model": self.config["vision_model"], "input": payload},
                headers=self._headers(),
                timeout=120.0,
            )
            resp.raise_for_status()
            data = resp.json()
        return self._extract_text(data)

    def _extract_text(self, data: Dict[str, Any]) -> str:
        if data.get("output_text"):
            return data["output_text"]
        chunks: List[str] = []
        for item in data.get("output", []):
            if item.get("type") == "message":
                for content_item in item.get("content", []):
                    if content_item.get("type") in {"output_text", "text"}:
                        chunks.append(content_item.get("text", ""))
        return "\n".join(chunk for chunk in chunks if chunk)

    def _extract_json(self, raw: str) -> Dict[str, Any]:
        json_match = re.search(r"\{[\s\S]*\}", raw)
        if not json_match:
            raise ValueError("无法从模型输出中提取JSON")
        return json.loads(json_match.group())

    async def analyze_image(self, image_base64: str) -> AnalysisResult:
        trace_idx = self._start_trace("analyze", "OpenAI vision image analysis")
        try:
            raw = await self._call_api(self._build_vision_payload(image_base64, ANALYSIS_PROMPT))
            result = self._extract_json(raw)
            analysis = AnalysisResult(
                content=[result.get("content_type", "未识别"), result.get("sub_type", "")],
                style=result.get("style", []),
                scene=result.get("scene", []),
                directions=result.get("directions", []),
                quality=result.get("quality", {}),
                raw_text=raw,
            )
            self._end_trace(trace_idx, f"内容:{analysis.content}, 风格:{analysis.style}, 场景:{analysis.scene}")
            return analysis
        except Exception as e:
            self._end_trace(trace_idx, success=False, error=str(e))
            raise

    async def match_skills(
        self, analysis: AnalysisResult, skills: List[Dict[str, Any]], top_k: int = 5
    ) -> List[SkillMatchResult]:
        skills_info = "\n".join(
            [
                f"- {s['skill_id']}: {s['name']} | 描述: {s.get('description', '')} | "
                f"适用素材: {s.get('applicable_materials', '')} | "
                f"风格: {', '.join(s.get('style_tags', []))} | "
                f"场景: {', '.join(s.get('use_cases', []))}"
                for s in skills
            ]
        )
        directions = ", ".join([d.get("场景", "") for d in analysis.directions])
        match_prompt = f"""你是一个 AI Skill 路由专家。请根据图片理解结果，从 Skill 候选池中推荐最合适的 Top {top_k} 个 Skill。

图片理解结果：
- 内容类型：{', '.join([x for x in analysis.content if x])}
- 风格特征：{', '.join(analysis.style)}
- 场景标签：{', '.join(analysis.scene)}
- 可改造方向：{directions}
- 质量信息：{json.dumps(analysis.quality, ensure_ascii=False)}

Skill 候选池：
{skills_info}

请严格按以下 JSON 格式输出，不要输出其他内容：
{{
  "recommendations": [
    {{
      "skill_id": "skill_xxx",
      "score": 95,
      "reason": "50字以内，说明素材特征为什么适配该Skill",
      "difficulty": "简单/中等/困难"
    }}
  ]
}}

评分标准：
- 90-100: 高度匹配，素材与 Skill 输入条件和预期效果非常契合
- 75-89: 推荐，素材适合该 Skill
- 60-74: 可尝试，存在部分适配
- 60以下: 不推荐，不要输出"""
        trace_idx = self._start_trace("match", f"OpenAI matching {len(skills)} skills, top {top_k}")
        try:
            raw = await self._call_api(self._build_text_payload(match_prompt))
            match_result = self._extract_json(raw)
            results: List[SkillMatchResult] = []
            for rec in match_result.get("recommendations", [])[:top_k]:
                skill = next((s for s in skills if s["skill_id"] == rec.get("skill_id")), None)
                if not skill:
                    continue
                results.append(
                    SkillMatchResult(
                        skill_id=skill["skill_id"],
                        name=skill["name"],
                        score=int(rec.get("score", 75)),
                        reason=rec.get("reason", f"{skill['name']}适合该素材"),
                        tags=skill.get("style_tags", []),
                        prompt_template=skill.get("prompt_template", ""),
                        difficulty=rec.get("difficulty", "中等"),
                    )
                )
            self._end_trace(trace_idx, f"返回{len(results)}个推荐")
            return results
        except Exception as e:
            self._end_trace(trace_idx, success=False, error=str(e))
            raise

    async def generate_image(self, prompt: str, image_base64: str = "", size: str = "1024x1024") -> GenerateResult:
        trace_idx = self._start_trace("generate", f"GPT image prompt: {prompt[:120]}...")
        try:
            payload: Dict[str, Any] = {
                "model": self.config["image_model"],
                "prompt": prompt,
                "size": size,
                "n": 1,
            }
            quality = self.config.get("image_quality", "medium")
            if quality:
                payload["quality"] = quality

            async with httpx.AsyncClient(trust_env=False) as client:
                resp = await client.post(
                    self.config["images_url"],
                    json=payload,
                    headers=self._headers(),
                    timeout=180.0,
                )
                resp.raise_for_status()
                data = resp.json()

            first = (data.get("data") or [{}])[0]
            if first.get("url"):
                image_url = first["url"]
            elif first.get("b64_json"):
                image_url = f"data:image/png;base64,{first['b64_json']}"
            else:
                raise ValueError("OpenAI Images API 没有返回图片 URL 或 base64")

            self._end_trace(trace_idx, "GPT image generated")
            return GenerateResult(success=True, image_url=image_url, prompt_used=prompt)
        except Exception as e:
            self._end_trace(trace_idx, success=False, error=str(e))
            return GenerateResult(success=False, prompt_used=prompt, error=str(e))
