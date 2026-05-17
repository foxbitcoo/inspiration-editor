"""
AI Skill 智能匹配平台 - FastAPI后端
Provider 架构：豆包/CodeX/Image2 可切换
"""

from fastapi import FastAPI, File, UploadFile, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
import base64
from datetime import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.parse
import urllib.request
from pathlib import Path
from typing import List, Dict, Any, Optional
from pydantic import BaseModel
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageOps

# Provider 抽象层
sys.path.insert(0, str(Path(__file__).resolve().parent))
from providers import get_provider, init_provider, load_config
from providers.doubao import DoubaoProvider

app = FastAPI(title="AI Skill Matcher API", version="3.0.0")
ROOT_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT_DIR / "data"
PRIVATE_DIR = ROOT_DIR / "private"
TEST_IMAGES_DIR = PRIVATE_DIR / "test_images"
RUNS_DIR = PRIVATE_DIR / "skill_test_runs"
CANDIDATES_FILE = DATA_DIR / "skill_candidates.json"
ADMISSION_POOL_FILE = DATA_DIR / "skill_admission_pool.json"
REJECTED_POOL_FILE = DATA_DIR / "skill_rejected_pool.json"
ANNOTATIONS_FILE = TEST_IMAGES_DIR / "test_annotations.json"
ANALYTICS_EVENTS_FILE = DATA_DIR / "usage_events.jsonl"

# CORS配置
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 启动时初始化 Provider（从 .env / 环境变量读取配置）
@app.on_event("startup")
async def startup():
    init_provider()

# ============================================================
# Skill 数据加载
# ============================================================

def load_skills() -> List[Dict]:
    """加载正式可用 Skill。C 端生产链路只读准入池，不从候选池推断可用状态。"""
    skills = read_json_file(ADMISSION_POOL_FILE, [])
    available_skills = []
    for skill in skills:
        if not (
            skill.get("available") == 1
            and skill.get("status") == "accepted"
            and skill.get("manual_decision") == "accepted"
        ):
            continue
        item = dict(skill)
        if not item.get("skill_id"):
            item["original_skill_id"] = ""
            item["skill_id"] = item.get("candidate_id", "")
        available_skills.append(item)
    return available_skills

def parse_skills_from_md() -> List[Dict]:
    """从skills.md解析Skill数据"""
    skills_md_path = os.path.join(os.path.dirname(__file__), "..", "data", "skills.md")
    skills = []
    if not os.path.exists(skills_md_path):
        return skills
    with open(skills_md_path, 'r', encoding='utf-8') as f:
        content = f.read()
    skill_blocks = re.split(r'(?m)^## skill_', content)[1:]
    for block in skill_blocks:
        header, _, body = block.partition("\n")
        id_match = re.match(r'(\d+)\s*—\s*(.+)', header.strip())
        if not id_match:
            continue
        skill_id = f"skill_{int(id_match.group(1)):03d}"
        name_match = re.search(r'^\d+\s*—\s*(.+)$', header, re.MULTILINE)
        name = name_match.group(1).strip() if name_match else id_match.group(2).strip()
        desc_match = re.search(r'\*\*描述\*\*：(.+)', body)
        description = desc_match.group(1).strip() if desc_match else ""
        fenced_prompt = re.search(r'\*\*提示词\*\*：\s*```([\s\S]*?)```', body)
        inline_prompt = re.search(r'\*\*提示词\*\*：`(.+?)`', body)
        if fenced_prompt:
            prompt_template = fenced_prompt.group(1).strip()
        elif inline_prompt:
            prompt_template = inline_prompt.group(1).strip()
        else:
            prompt_template = ""
        material_match = re.search(r'\*\*适用素材\*\*：(.+)', body)
        applicable_materials = material_match.group(1).strip() if material_match else "任意"
        tags_match = re.search(r'\*\*风格标签\*\*：(.+)', body)
        style_tags = tags_match.group(1).strip().split('、') if tags_match else []
        scene_match = re.search(r'\*\*使用场景\*\*：(.+)', body)
        use_cases = scene_match.group(1).strip().split('、') if scene_match else []
        skills.append({
            "skill_id": skill_id,
            "name": name,
            "description": description,
            "prompt_template": prompt_template,
            "applicable_materials": applicable_materials,
            "style_tags": style_tags,
            "use_cases": use_cases,
            "preview_url": f"/images/{skill_id}.jpg"
        })
    return skills

# ============================================================
# Admin workflow helpers
# ============================================================

MATERIAL_KEYWORDS = [
    ("portrait", ["人像", "人物", "肖像", "角色", "IP形象", "半身", "全身", "portrait", "person"]),
    ("architecture", ["建筑", "地标", "城市风景", "城市类", "文旅", "效果图", "城市天际线", "architecture", "building", "city"]),
    ("landscape", ["风景", "户外", "街景", "自然", "山水", "landscape", "nature", "outdoor"]),
    ("product", ["产品", "物品", "品牌", "文字", "数字", "营销", "product", "object", "marketing"]),
    ("pet", ["宠物", "动物", "猫", "狗", "pet", "animal", "cat", "dog"]),
]


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def read_json_file(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    with open(path, "r", encoding="utf-8-sig") as f:
        return json.load(f)


def write_json_file(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def load_candidates() -> List[Dict[str, Any]]:
    return read_json_file(CANDIDATES_FILE, [])


def save_candidates(candidates: List[Dict[str, Any]]) -> None:
    write_json_file(CANDIDATES_FILE, candidates)


# ============================================================
# Usage analytics helpers
# ============================================================

ANALYTICS_EVENT_NAMES = {
    "page_view",
    "upload",
    "skill_selected",
    "image_generated",
    "image_exported",
    "generate_failed",
}


def analytics_client_id(request: Optional[Request], payload: Optional[Dict[str, Any]] = None) -> str:
    payload = payload or {}
    if payload.get("client_id"):
        return str(payload["client_id"])[:120]
    if request:
        header_id = request.headers.get("x-analytics-client-id")
        if header_id:
            return header_id[:120]
    return "anonymous"


def analytics_event(event_name: str, request: Optional[Request] = None, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    payload = payload or {}
    clean_name = event_name if event_name in ANALYTICS_EVENT_NAMES else "custom"
    event = {
        "event": clean_name,
        "client_id": analytics_client_id(request, payload),
        "journey_id": str(payload.get("journey_id", ""))[:120],
        "skill_id": str(payload.get("skill_id", ""))[:120],
        "skill_name": str(payload.get("skill_name", ""))[:160],
        "source": str(payload.get("source", "demo"))[:60],
        "success": payload.get("success", None),
        "meta": payload.get("meta", {}),
        "created_at": now_iso(),
    }
    ANALYTICS_EVENTS_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(ANALYTICS_EVENTS_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(event, ensure_ascii=False) + "\n")
    return event


def read_analytics_events() -> List[Dict[str, Any]]:
    if not ANALYTICS_EVENTS_FILE.exists():
        return []
    events: List[Dict[str, Any]] = []
    with open(ANALYTICS_EVENTS_FILE, "r", encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return events


def parse_event_time(value: str) -> datetime:
    try:
        return datetime.fromisoformat(value)
    except Exception:
        return datetime.now()


def ratio(numerator: int, denominator: int) -> float:
    return round(numerator * 100 / denominator, 1) if denominator else 0.0


def build_analytics_summary() -> Dict[str, Any]:
    events = read_analytics_events()
    by_name: Dict[str, List[Dict[str, Any]]] = {}
    for event in events:
        by_name.setdefault(event.get("event", ""), []).append(event)

    page_views = len(by_name.get("page_view", []))
    uploads = len(by_name.get("upload", []))
    selected = len(by_name.get("skill_selected", []))
    generated = len(by_name.get("image_generated", []))
    exported = len(by_name.get("image_exported", []))
    failed = len(by_name.get("generate_failed", []))
    uv_clients = {
        event.get("client_id")
        for event in events
        if event.get("client_id") and event.get("client_id") != "anonymous"
    }
    active_clients = {
        event.get("client_id")
        for event in events
        if event.get("event") in {"upload", "skill_selected", "image_generated", "image_exported"}
        and event.get("client_id")
        and event.get("client_id") != "anonymous"
    }

    journeys: Dict[str, set] = {}
    for event in events:
        journey_id = event.get("journey_id")
        if not journey_id:
            continue
        journeys.setdefault(journey_id, set()).add(event.get("event"))
    journey_uploads = sum(1 for names in journeys.values() if "upload" in names)
    journey_selected = sum(1 for names in journeys.values() if "upload" in names and "skill_selected" in names)
    journey_generated = sum(1 for names in journeys.values() if "skill_selected" in names and "image_generated" in names)
    journey_exported = sum(1 for names in journeys.values() if "skill_selected" in names and "image_exported" in names)

    buckets: Dict[str, Dict[str, Any]] = {}
    for event in events:
        dt = parse_event_time(event.get("created_at", ""))
        key = dt.strftime("%m-%d %H:00")
        bucket = buckets.setdefault(
            key,
            {"label": key, "pv": 0, "uv_set": set(), "uploads": 0, "exports": 0, "selected": 0, "generated": 0},
        )
        name = event.get("event")
        client_id = event.get("client_id")
        if name == "page_view":
            bucket["pv"] += 1
        if client_id and client_id != "anonymous":
            bucket["uv_set"].add(client_id)
        if name == "upload":
            bucket["uploads"] += 1
        if name == "skill_selected":
            bucket["selected"] += 1
        if name == "image_generated":
            bucket["generated"] += 1
        if name == "image_exported":
            bucket["exports"] += 1

    trend = []
    for key in sorted(buckets.keys())[-24:]:
        bucket = buckets[key]
        trend.append(
            {
                "label": bucket["label"],
                "pv": bucket["pv"],
                "uv": len(bucket["uv_set"]),
                "uploads": bucket["uploads"],
                "selected": bucket["selected"],
                "generated": bucket["generated"],
                "exports": bucket["exports"],
                "adoption_rate": ratio(bucket["exports"], bucket["uploads"]),
            }
        )

    top_skills: Dict[str, Dict[str, Any]] = {}
    for event in events:
        if event.get("event") not in {"skill_selected", "image_generated", "image_exported"}:
            continue
        skill_id = event.get("skill_id") or "unknown"
        item = top_skills.setdefault(
            skill_id,
            {"skill_id": skill_id, "skill_name": event.get("skill_name") or skill_id, "selected": 0, "generated": 0, "exports": 0},
        )
        if event.get("event") == "skill_selected":
            item["selected"] += 1
        if event.get("event") == "image_generated":
            item["generated"] += 1
        if event.get("event") == "image_exported":
            item["exports"] += 1

    return {
        "updated_at": now_iso(),
        "event_count": len(events),
        "metrics": {
            "uv": len(uv_clients),
            "active_uv": len(active_clients),
            "pv": page_views,
            "uploads": uploads,
            "skill_selected": selected,
            "image_generated": generated,
            "image_exported": exported,
            "generate_failed": failed,
            "adoption_rate": ratio(exported, uploads),
            "select_rate": ratio(journey_selected, journey_uploads),
            "generate_rate": ratio(journey_generated, journey_selected),
            "export_rate": ratio(journey_exported, journey_selected),
        },
        "funnel": [
            {"key": "upload", "label": "上传素材", "count": journey_uploads, "rate": 100.0 if journey_uploads else 0.0},
            {"key": "skill_selected", "label": "选择 Skill", "count": journey_selected, "rate": ratio(journey_selected, journey_uploads)},
            {"key": "image_generated", "label": "完成生图", "count": journey_generated, "rate": ratio(journey_generated, journey_selected)},
            {"key": "image_exported", "label": "导出图片", "count": journey_exported, "rate": ratio(journey_exported, journey_selected)},
        ],
        "trend": trend,
        "top_skills": sorted(top_skills.values(), key=lambda item: (item["exports"], item["generated"], item["selected"]), reverse=True)[:10],
        "source": str(ANALYTICS_EVENTS_FILE.relative_to(ROOT_DIR)),
    }


def candidate_id_for(source: str, name: str, prompt: str) -> str:
    raw = f"{source}:{name}:{prompt[:120]}"
    import hashlib

    return "cand_" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def infer_material_types(skill: Dict[str, Any]) -> List[str]:
    text = " ".join(
        str(skill.get(key, ""))
        for key in ["name", "description", "prompt_template", "applicable_materials"]
    ).lower()
    materials = [material for material, keys in MATERIAL_KEYWORDS if any(key.lower() in text for key in keys)]
    return materials or ["portrait", "landscape", "product", "architecture", "pet"]


def normalize_candidate(skill: Dict[str, Any], source: str, source_url: str = "", preview_url: str = "") -> Dict[str, Any]:
    prompt = skill.get("prompt_template") or skill.get("prompt") or ""
    name = skill.get("name") or "Untitled Skill"
    material_types = skill.get("material_types") or infer_material_types(skill)
    return {
        "candidate_id": skill.get("candidate_id") or candidate_id_for(source, name, prompt),
        "skill_id": skill.get("skill_id", ""),
        "name": name,
        "description": skill.get("description", ""),
        "prompt_template": prompt,
        "applicable_materials": skill.get("applicable_materials", "、".join(material_types)),
        "material_types": material_types,
        "style_tags": skill.get("style_tags", []),
        "use_cases": skill.get("use_cases", []),
        "source": source,
        "source_url": source_url or skill.get("source_url", ""),
        "preview_url": preview_url or skill.get("preview_url", ""),
        "available": int(skill.get("available", 0)),
        "status": skill.get("status", "new"),
        "material_status": skill.get("material_status", "pending"),
        "material_image_path": skill.get("material_image_path", ""),
        "generated_image_path": skill.get("generated_image_path", ""),
        "pair_image_path": skill.get("pair_image_path", ""),
        "judge": skill.get("judge", None),
        "manual_decision": skill.get("manual_decision", ""),
        "created_at": skill.get("created_at", now_iso()),
        "updated_at": now_iso(),
    }


def merge_candidates(new_items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    candidates = load_candidates()
    by_id = {item["candidate_id"]: item for item in candidates}
    for item in new_items:
        existing = by_id.get(item["candidate_id"], {})
        merged = {**item, **{k: v for k, v in existing.items() if k in {"judge", "manual_decision", "generated_image_path", "pair_image_path", "material_image_path", "status", "material_status"}}}
        merged["updated_at"] = now_iso()
        by_id[item["candidate_id"]] = merged
    save_candidates(list(by_id.values()))
    return list(by_id.values())


def parse_manual_skills(content: str, source: str = "xiaohongshu") -> List[Dict[str, Any]]:
    """Accept either JSON array/object or Markdown in the local skills.md shape."""
    content = content.strip()
    if not content:
        return []
    try:
        parsed = json.loads(content)
        items = parsed if isinstance(parsed, list) else [parsed]
        return [normalize_candidate(item, source) for item in items]
    except json.JSONDecodeError:
        pass

    temp = DATA_DIR / "_manual_import_tmp.md"
    temp.write_text(content, encoding="utf-8")
    try:
        blocks = re.split(r"(?m)^##\s+(?:skill_)?", content)[1:]
        items: List[Dict[str, Any]] = []
        for idx, block in enumerate(blocks, start=1):
            header, _, body = block.partition("\n")
            name_match = re.match(r"(?:\d+\s*—\s*)?(.+)", header.strip())
            name = name_match.group(1).strip() if name_match else f"Imported Skill {idx}"

            def field(label: str) -> str:
                match = re.search(rf"\*\*{re.escape(label)}\*\*：(.+)", body)
                return match.group(1).strip() if match else ""

            fenced = re.search(r"\*\*提示词\*\*：\s*```([\s\S]*?)```", body)
            inline = re.search(r"\*\*提示词\*\*：`(.+?)`", body)
            prompt = fenced.group(1).strip() if fenced else (inline.group(1).strip() if inline else "")
            items.append(
                normalize_candidate(
                    {
                        "skill_id": f"import_{idx:03d}",
                        "name": name,
                        "description": field("描述"),
                        "prompt_template": prompt,
                        "applicable_materials": field("适用素材"),
                        "style_tags": [x.strip() for x in field("风格标签").split("、") if x.strip()],
                        "use_cases": [x.strip() for x in field("使用场景").split("、") if x.strip()],
                    },
                    source,
                )
            )
        return items
    finally:
        if temp.exists():
            temp.unlink()


def github_raw_url(repo_url: str, path: str = "README.md") -> str:
    match = re.search(r"github\.com/([^/\s]+)/([^/\s#?]+)", repo_url)
    if not match:
        return repo_url
    owner, repo = match.group(1), match.group(2).removesuffix(".git")
    return f"https://raw.githubusercontent.com/{owner}/{repo}/main/{path}"


def fetch_url_text(url: str, timeout: int = 12) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "skill-admission-debugger/1.0"})
    # The desktop shell may inherit a dead local proxy such as 127.0.0.1:9.
    # GitHub crawling should use direct network access so a broken proxy does not
    # force every crawl into the local fallback path.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def extract_github_readme_skill(repo_url: str) -> List[Dict[str, Any]]:
    raw_url = github_raw_url(repo_url)
    try:
        content = fetch_url_text(raw_url)
    except Exception:
        if "/main/" in raw_url:
            content = fetch_url_text(raw_url.replace("/main/", "/master/"))
        else:
            raise
    title = re.search(r"(?m)^#\s+(.+)", content)
    images = re.findall(r"!\[[^\]]*\]\(([^)]+)\)", content)
    code_blocks = re.findall(r"```(?:text|prompt|md|markdown)?\s*([\s\S]*?)```", content, re.IGNORECASE)
    prompt = max(code_blocks, key=len).strip() if code_blocks else content[:1200]
    description = " ".join(line.strip("# -*") for line in content.splitlines()[1:8] if line.strip())[:500]
    return [
        normalize_candidate(
            {
                "skill_id": "",
                "name": title.group(1).strip() if title else repo_url.rstrip("/").split("/")[-1],
                "description": description,
                "prompt_template": prompt,
                "applicable_materials": "",
                "style_tags": [],
                "use_cases": [],
            },
            "github",
            source_url=repo_url,
            preview_url=images[0] if images else "",
        )
    ]


def search_github_skill_repos(query: str, limit: int = 6) -> List[Dict[str, Any]]:
    terms = expand_github_skill_query(query)
    skill_terms = f"{terms} image prompt skill OR prompt gallery OR gpt image skill"
    search_query = urllib.parse.urlencode(
        {
            "q": f"{skill_terms} in:name,description,readme",
            "sort": "stars",
            "order": "desc",
            "per_page": str(max(1, min(limit, 10))),
        }
    )
    url = f"https://api.github.com/search/repositories?{search_query}"
    data = json.loads(fetch_url_text(url, timeout=18))
    items = data.get("items", [])[:limit]
    results: List[Dict[str, Any]] = []
    for repo in items:
        html_url = repo.get("html_url", "")
        if not html_url:
            continue
        searchable = " ".join([repo.get("name", ""), repo.get("description") or "", html_url]).lower()
        if not any(key in searchable for key in ["skill", "prompt", "image", "gpt", "gallery", "style"]):
            continue
        try:
            results.extend(extract_github_readme_skill(html_url))
        except Exception:
            results.append(
                normalize_candidate(
                    {
                        "skill_id": "",
                        "name": repo.get("name", "GitHub Skill"),
                        "description": repo.get("description", "") or "",
                        "prompt_template": repo.get("description", "") or query,
                        "applicable_materials": "",
                    },
                    "github",
                    source_url=html_url,
                    preview_url=repo.get("owner", {}).get("avatar_url", ""),
                )
            )
    return results


def expand_github_skill_query(query: str) -> str:
    """Expand short Chinese style words into practical GitHub English search terms."""
    raw = query.strip()
    if not raw:
        return "AI image prompt skill"
    expansions = {
        "下雨": "rain rainy day rainfall wet street cinematic rain mood",
        "雨": "rain rainy weather rainfall wet street",
        "雨天": "rainy day rain weather wet street",
        "波西米亚": "bohemian boho style textile pattern warm earthy",
        "克莱因蓝": "klein blue ultramarine blue minimal poster style",
        "像素": "pixel art 8-bit retro game style",
        "梵高": "van gogh oil painting swirling brushstrokes",
        "水彩": "watercolor painting soft transparent wash",
        "赛博朋克": "cyberpunk neon futuristic city",
        "蒸汽波": "vaporwave retro futuristic pastel glitch",
        "极简": "minimal minimalist clean geometric style",
        "宠物": "pet portrait dog cat illustration style",
        "建筑": "architecture building city skyline style",
        "人像": "portrait photo style transformation",
    }
    lowered = raw.lower()
    matched = [value for key, value in expansions.items() if key in lowered]
    if matched:
        return f"{raw} {' '.join(matched)}"
    return raw


def fallback_github_candidates() -> List[Dict[str, Any]]:
    return [
        normalize_candidate(skill, "github", source_url="data/skills.md")
        for skill in parse_skills_from_md()
        if int(skill.get("skill_id", "skill_000").split("_")[-1]) <= 10
    ]


def load_annotations() -> List[Dict[str, Any]]:
    data = read_json_file(ANNOTATIONS_FILE, {"annotations": []})
    return data.get("annotations", [])


def find_material_image(candidate: Dict[str, Any]) -> Optional[str]:
    annotations = load_annotations()
    for material in candidate.get("material_types", []):
        for item in annotations:
            if item.get("category") == material:
                path = TEST_IMAGES_DIR / Path(item["path"]).relative_to("test_images")
                if path.exists():
                    return str(path.relative_to(ROOT_DIR))
    return None


def ensure_material_images(material: str) -> None:
    """Offline-safe placeholder: create a folder marker when web fetch is unavailable."""
    target_dir = TEST_IMAGES_DIR / material
    target_dir.mkdir(parents=True, exist_ok=True)
    marker = target_dir / "NEEDS_WEBSEARCH.md"
    existing = list(target_dir.glob("*.jpg")) + list(target_dir.glob("*.png")) + list(target_dir.glob("*.webp"))
    if not existing and not marker.exists():
        marker.write_text(
            f"# {material} material gap\n\nNo local sample image exists. Run WebSearch/public image collection for up to 5 images.\n",
            encoding="utf-8",
        )


def fit_image(image: Image.Image, size: tuple[int, int]) -> Image.Image:
    image = ImageOps.exif_transpose(image).convert("RGB")
    image.thumbnail(size, Image.Resampling.LANCZOS)
    canvas = Image.new("RGB", size, "white")
    canvas.paste(image, ((size[0] - image.width) // 2, (size[1] - image.height) // 2))
    return canvas


def generate_local_preview(candidate: Dict[str, Any], input_path: Path, output_path: Path) -> None:
    image = Image.open(input_path).convert("RGB")
    text = f"{candidate.get('name','')} {candidate.get('description','')} {candidate.get('prompt_template','')}"
    if any(k in text for k in ["营销", "赛博朋克", "霓虹", "产品"]):
        image = ImageEnhance.Color(image).enhance(1.7)
        image = ImageEnhance.Contrast(image).enhance(1.25)
        overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        w, h = image.size
        draw.rectangle((0, 0, w, h), outline=(255, 35, 146, 150), width=max(4, w // 80))
        draw.line((0, h * 0.82, w, h * 0.18), fill=(0, 210, 255, 130), width=max(3, w // 120))
        image = Image.alpha_composite(image.convert("RGBA"), overlay).convert("RGB")
    elif any(k in text for k in ["角色", "简介", "海报"]):
        image = ImageEnhance.Color(image).enhance(1.15)
        image = image.filter(ImageFilter.SMOOTH_MORE)
    elif any(k in text for k in ["建筑", "真实", "高清"]):
        image = ImageEnhance.Sharpness(image).enhance(1.8)
        image = ImageEnhance.Contrast(image).enhance(1.18)
    elif any(k in text for k in ["电影", "光影", "超写实"]):
        image = ImageEnhance.Contrast(image).enhance(1.35)
        image = ImageEnhance.Color(image).enhance(1.25)
    else:
        image = ImageEnhance.Color(image).enhance(1.2)
        image = ImageEnhance.Contrast(image).enhance(1.12)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    image.save(output_path, quality=92)


def run_openai_image_cli(candidate: Dict[str, Any], input_path: Path, output_path: Path) -> bool:
    api_key = os.environ.get("OPENAI_API_KEY")
    cli = Path(os.environ.get("CODEX_HOME", str(Path.home() / ".codex"))) / "skills/.system/imagegen/scripts/image_gen.py"
    if not api_key or not cli.exists():
        return False
    prompt = (
        f"Edit the input image according to this Skill.\n"
        f"Skill name: {candidate.get('name')}\n"
        f"Description: {candidate.get('description')}\n"
        f"Prompt: {candidate.get('prompt_template')}\n"
        "Preserve the core subject identity and composition unless the Skill explicitly says otherwise. No watermark, no logo."
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable,
        str(cli),
        "edit",
        "--image",
        str(input_path),
        "--prompt",
        prompt,
        "--quality",
        "low",
        "--out",
        str(output_path),
        "--force",
    ]
    try:
        subprocess.run(cmd, check=True, cwd=str(ROOT_DIR), timeout=240)
        return output_path.exists()
    except Exception:
        return False


def build_doubao_image_provider() -> DoubaoProvider:
    config = load_config()
    return DoubaoProvider(
        {
            "api_key": config.get("DOUBAO_API_KEY", ""),
            "model": config.get("DOUBAO_MODEL", "doubao-seed-2-0-pro-260215"),
            "api_url": config.get("DOUBAO_API_URL", "https://ark.cn-beijing.volces.com/api/v3/responses"),
            "image_model": config.get("DOUBAO_IMAGE_MODEL", "doubao-seedream-5-0-260128"),
            "images_url": config.get("DOUBAO_IMAGES_URL", "https://ark.cn-beijing.volces.com/api/v3/images/generations"),
            "image_size": config.get("DOUBAO_IMAGE_SIZE", "2K"),
            "image_response_format": config.get("DOUBAO_IMAGE_RESPONSE_FORMAT", "url"),
        }
    )


async def run_provider_image_generation(candidate: Dict[str, Any], input_path: Path, output_path: Path, provider: Any) -> Optional[str]:
    prompt = (
        f"请基于参考图生成一张 Skill 效果评测样张。\n"
        f"Skill 名称：{candidate.get('name')}\n"
        f"描述：{candidate.get('description')}\n"
        f"完整提示词：{candidate.get('prompt_template')}\n"
        "要求：保留原图主体的核心身份、主体数量和主要构图；强化 Skill 指定的风格与使用场景；不要添加水印、logo 或解释文字。"
    )
    image_base64 = base64.b64encode(input_path.read_bytes()).decode("utf-8")
    result = await provider.generate_image(prompt=prompt, image_base64=image_base64)
    if not result.success or not result.image_url:
        return None

    output_path.parent.mkdir(parents=True, exist_ok=True)
    if result.image_url.startswith("data:image/"):
        _, _, encoded = result.image_url.partition(",")
        output_path.write_bytes(base64.b64decode(encoded))
    else:
        req = urllib.request.Request(result.image_url, headers={"User-Agent": "skill-admission-debugger/1.0"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            output_path.write_bytes(resp.read())
    return provider.name


def make_pair_image(candidate: Dict[str, Any], original: Path, generated: Path, pair_path: Path) -> None:
    panel = (720, 720)
    header_h = 58
    gutter = 16
    left = fit_image(Image.open(original), panel)
    right = fit_image(Image.open(generated), panel)
    width = panel[0] * 2 + gutter
    height = panel[1] + header_h
    canvas = Image.new("RGB", (width, height), (238, 241, 245))
    draw = ImageDraw.Draw(canvas)
    draw.rectangle((0, 0, width, header_h), fill=(24, 28, 36))
    draw.text((18, 18), f"{candidate.get('name', '')[:80]}", fill="white")
    draw.text((panel[0] - 94, 18), "Original", fill=(210, 216, 226))
    draw.text((panel[0] + gutter + 18, 18), "Generated", fill=(210, 216, 226))
    canvas.paste(left, (0, header_h))
    draw.rectangle((panel[0], header_h, panel[0] + gutter - 1, height), fill=(18, 20, 25))
    canvas.paste(right, (panel[0] + gutter, header_h))
    pair_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(pair_path, quality=92)


async def judge_pair_with_doubao(candidate: Dict[str, Any], pair_path: Path) -> Dict[str, Any]:
    provider = build_doubao_image_provider()
    image_base64 = base64.b64encode(pair_path.read_bytes()).decode("utf-8")
    prompt = f"""你是 AI 图像 Skill 准入评审专家。请评估这张左右对照图：
- 左边是原图，中间是分隔线，右边是生成图
- Skill: {candidate.get('name')}
- Description: {candidate.get('description')}
- 完整提示词: {candidate.get('prompt_template')}

请按 0-100 分评分。硬规则：total_score < 75 时 approved 必须为 false，decision 只能是 REVIEW 或 REJECT；total_score >= 75 时才允许 APPROVE。
只输出 JSON：
{{
  "scores": {{
    "素材匹配": 0,
    "Prompt质量": 0,
    "视觉效果": 0,
    "效果可控性": 0,
    "实用性": 0,
    "创意独特性": 0
  }},
  "total_score": 0,
  "approved": false,
  "decision": "APPROVE/REVIEW/REJECT",
  "comment": "一句话结论"
}}"""
    raw = await provider._call_api(provider._build_vision_payload(image_base64, prompt))
    json_match = re.search(r"\{[\s\S]*\}", raw)
    if not json_match:
        raise ValueError("豆包输出不是JSON")
    result = json.loads(json_match.group())
    total = int(result.get("total_score", 0))
    if total < 75 and result.get("decision") == "APPROVE":
        result["approved"] = False
        result["decision"] = "REVIEW" if total >= 60 else "REJECT"
        result["comment"] = f"硬规则修正：总分 {total} 低于 75，不能准入。{result.get('comment', '')}"
    return result


def write_run_report(run_dir: Path, candidates: List[Dict[str, Any]]) -> Path:
    lines = [
        "# Skill 准入调试报告",
        "",
        f"- 生成时间：`{now_iso()}`",
        f"- 候选数量：`{len(candidates)}`",
        "",
    ]
    for item in candidates:
        lines.extend(
            [
                f"## {item.get('name', 'Untitled')}",
                "",
                f"- Candidate ID：`{item.get('candidate_id')}`",
                f"- 来源：`{item.get('source')}`",
                f"- 素材类型：`{', '.join(item.get('material_types', []))}`",
                f"- 人工状态：`{item.get('manual_decision') or item.get('status')}`",
                f"- 模型结论：`{(item.get('judge') or {}).get('decision', '未评分')}`",
                f"- 模型总分：`{(item.get('judge') or {}).get('total_score', 'N/A')}`",
                "",
                "### Description",
                "",
                item.get("description") or "无",
                "",
                "### Prompt",
                "",
                "```text",
                item.get("prompt_template") or "无",
                "```",
                "",
            ]
        )
        if item.get("pair_image_path"):
            pair_rel = os.path.relpath(ROOT_DIR / item["pair_image_path"], run_dir).replace(os.sep, "/")
            lines.extend(["### 对照图", "", f"![pair]({pair_rel})", ""])
        judge = item.get("judge") or {}
        if judge.get("scores"):
            lines.extend(["### 豆包评分", "", "| 维度 | 分数 |", "|---|---:|"])
            for key, value in judge.get("scores", {}).items():
                lines.append(f"| {key} | {value} |")
            lines.extend(["", f"结论：**{judge.get('decision')}**，{judge.get('comment', '')}", ""])
    report_path = run_dir / "report.md"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text("\n".join(lines), encoding="utf-8")
    return report_path


# ============================================================
# Pydantic Models
# ============================================================

class AnalysisResponse(BaseModel):
    content: List[str]
    style: List[str]
    scene: List[str]
    directions: List[Dict[str, str]]
    quality: Dict[str, Any]

class SkillRecommendation(BaseModel):
    skill_id: str
    name: str
    score: int
    reason: str
    tags: List[str]
    preview_url: str
    scenarios: List[str]
    difficulty: str

class MatchResponse(BaseModel):
    recommendations: List[SkillRecommendation]

class GenerateRequest(BaseModel):
    skill_id: str
    skill_name: str
    prompt_template: str
    image_description: str
    image_base64: str = ""
    analytics_client_id: str = ""
    analytics_journey_id: str = ""

class GenerateResponse(BaseModel):
    success: bool
    image_url: str = ""
    prompt_used: str = ""
    skill_name: str = ""
    error: str = ""

class CrawlSkillsRequest(BaseModel):
    source: str = "github"
    query: str = ""
    repo_url: str = ""
    content: str = ""

class CandidateActionRequest(BaseModel):
    candidate_id: str
    generator: str = "doubao"

class AdmitRequest(BaseModel):
    candidate_id: str
    decision: str
    note: str = ""

class AnalyticsEventRequest(BaseModel):
    event: str
    client_id: str = ""
    journey_id: str = ""
    skill_id: str = ""
    skill_name: str = ""
    source: str = "demo"
    success: Optional[bool] = None
    meta: Dict[str, Any] = {}

# ============================================================
# API 路由
# ============================================================

@app.get("/")
async def root():
    """返回前端页面"""
    frontend_path = os.path.join(os.path.dirname(__file__), "..", "demo.html")
    return FileResponse(frontend_path)

@app.get("/admin")
async def admin_page():
    """返回后台准入调试台"""
    admin_path = ROOT_DIR / "admin.html"
    if not admin_path.exists():
        raise HTTPException(status_code=404, detail="admin.html not found")
    return FileResponse(admin_path)

@app.get("/analytics")
async def analytics_page():
    """返回 C 端使用量化看板"""
    analytics_path = ROOT_DIR / "analytics.html"
    if not analytics_path.exists():
        raise HTTPException(status_code=404, detail="analytics.html not found")
    return FileResponse(analytics_path)

@app.get("/api/skills")
async def get_skills():
    """获取正式可用 Skill 列表：实时读取 data/skill_admission_pool.json。"""
    skills = load_skills()
    return {
        "skills": skills,
        "count": len(skills),
        "source": "data/skill_admission_pool.json",
    }

@app.get("/api/health")
async def health_check():
    """健康检查 + Provider连通性测试"""
    try:
        provider = get_provider()
        # 简单文本调用测试连通性
        test_result = await provider._call_api(provider._build_text_payload("回复OK"))
        return {
            "status": "ok",
            "provider": provider.name,
            "model": provider.config.get("model", "N/A"),
            "image_model": provider.config.get("image_model", "N/A"),
            "api": "connected"
        }
    except Exception as e:
        return {
            "status": "error",
            "provider": get_provider().name,
            "api": "disconnected",
            "error": str(e)
        }

@app.get("/api/traces")
async def get_traces():
    """获取最近的 API 调用 trace 记录"""
    provider = get_provider()
    return {"provider": provider.name, "traces": provider.get_traces()}


@app.post("/api/analytics/event")
async def record_analytics_event(event: AnalyticsEventRequest, request: Request):
    """记录 C 端匿名使用事件。刷新看板即可看到最新聚合。"""
    item = analytics_event(event.event, request, event.dict())
    return {"ok": True, "event": item}


@app.get("/api/analytics/summary")
async def analytics_summary():
    """返回 UV/PV、上传次数、漏斗和趋势聚合。"""
    return build_analytics_summary()


# -------------------------------------------------------
# 核心：图片分析（Provider 抽象调用）
# -------------------------------------------------------

@app.post("/api/analyze", response_model=AnalysisResponse)
async def analyze_image(file: UploadFile = File(...)):
    """分析图片素材特征"""
    try:
        contents = await file.read()
        image_base64 = base64.b64encode(contents).decode('utf-8')
        provider = get_provider()
        result = await provider.analyze_image(image_base64)
        
        return AnalysisResponse(
            content=result.content,
            style=result.style,
            scene=result.scene,
            directions=result.directions,
            quality=result.quality
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"分析失败: {str(e)}")


# -------------------------------------------------------
# 核心：Skill匹配（Provider 抽象调用）
# -------------------------------------------------------

@app.post("/api/match", response_model=MatchResponse)
async def match_skills(file: UploadFile = File(...), top_k: int = 5):
    """匹配推荐 Skill：先分析图片 → 再匹配 Skill 池"""
    try:
        skills = load_skills()
        if not skills:
            return MatchResponse(recommendations=[])

        contents = await file.read()
        image_base64 = base64.b64encode(contents).decode('utf-8')
        provider = get_provider()
        
        # Step 1: 分析图片
        analysis = await provider.analyze_image(image_base64)
        
        # Step 2: 基于分析结果匹配 Skill
        results = await provider.match_skills(analysis, skills, top_k)
        
        recommendations = []
        for r in results:
            skill = next((s for s in skills if s["skill_id"] == r.skill_id), None)
            if skill:
                recommendations.append(SkillRecommendation(
                    skill_id=r.skill_id,
                    name=r.name,
                    score=r.score,
                    reason=r.reason,
                    tags=r.tags,
                    preview_url=skill.get("preview_url", ""),
                    scenarios=skill.get("use_cases", [])[:3],
                    difficulty=r.difficulty
                ))
        
        return MatchResponse(recommendations=recommendations)
    
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"匹配失败: {str(e)}")


# -------------------------------------------------------
# 生图接口（Provider 抽象调用）
# -------------------------------------------------------

@app.post("/api/generate", response_model=GenerateResponse)
async def generate_image(request: GenerateRequest, http_request: Request):
    """调用 AI Provider 生图"""
    try:
        provider = get_provider()
        final_prompt = f"{request.prompt_template}, {request.image_description}"
        
        result = await provider.generate_image(
            prompt=final_prompt,
            image_base64=request.image_base64
        )
        
        analytics_payload = {
            "client_id": request.analytics_client_id,
            "journey_id": request.analytics_journey_id,
            "skill_id": request.skill_id,
            "skill_name": request.skill_name,
            "success": result.success,
            "meta": {"has_image_url": bool(result.image_url)},
        }
        analytics_event("image_generated" if result.success else "generate_failed", http_request, analytics_payload)

        return GenerateResponse(
            success=result.success,
            image_url=result.image_url,
            prompt_used=result.prompt_used,
            skill_name=request.skill_name,
            error=result.error
        )
    except Exception as e:
        analytics_event(
            "generate_failed",
            http_request,
            {
                "client_id": request.analytics_client_id,
                "journey_id": request.analytics_journey_id,
                "skill_id": request.skill_id,
                "skill_name": request.skill_name,
                "success": False,
                "meta": {"error": str(e)[:300]},
            },
        )
        return GenerateResponse(
            success=False,
            error=str(e),
            skill_name=request.skill_name
        )


# -------------------------------------------------------
# Skill评估接口（Provider 抽象调用）
# -------------------------------------------------------

@app.post("/api/evaluate-skill")
async def evaluate_skill(skill_data: Dict[str, Any]):
    """评估新Skill质量（准入机制）"""
    try:
        provider = get_provider()
        eval_prompt = f"""你是一位专业的AI图像生成评估专家。请对以下Skill进行评分。

Skill信息：
- 名称：{skill_data.get('name', '')}
- 描述：{skill_data.get('description', '')}
- Prompt模板：{skill_data.get('prompt_template', '')}
- 适用素材：{skill_data.get('applicable_materials', '')}
- 风格标签：{', '.join(skill_data.get('style_tags', []))}

请从6个维度评分（每个0-100分）：创意独特性(20%)、Prompt质量(20%)、适用性广度(15%)、效果可控性(15%)、实用性(20%)、描述清晰度(10%)

严格按JSON输出：
{{"创意独特性":{{"分数":85,"理由":"..."}}, "Prompt质量":{{"分数":78,"理由":"..."}}, "适用性广度":{{"分数":72,"理由":"..."}}, "效果可控性":{{"分数":80,"理由":"..."}}, "实用性":{{"分数":88,"理由":"..."}}, "描述清晰度":{{"分数":90,"理由":"..."}}, "总分":82, "是否推荐准入":true, "总体评价":"..."}}"""
        
        raw = await provider._call_api(provider._build_text_payload(eval_prompt))
        
        json_match = re.search(r'\{[\s\S]*\}', raw)
        if json_match:
            eval_result = json.loads(json_match.group())
        else:
            eval_result = {"总分": 0, "总体评价": "评估失败"}
        
        return {
            "skill_id": skill_data.get("skill_id"),
            "evaluation": eval_result,
            "decision": "准入" if eval_result.get("总分", 0) >= 75 else "拒绝"
        }
    
    except Exception as e:
        return {
            "skill_id": skill_data.get("skill_id"),
            "evaluation": {"error": str(e)},
            "decision": "评估失败"
        }


# -------------------------------------------------------
# Admin: Skill 准入后台调试工作流
# -------------------------------------------------------

@app.get("/api/admin/artifact")
async def get_admin_artifact(path: str):
    """读取项目内图片/报告产物。仅允许访问 private/data 目录。"""
    decoded = Path(urllib.parse.unquote(path))
    target = (ROOT_DIR / decoded).resolve()
    allowed_roots = [PRIVATE_DIR.resolve(), DATA_DIR.resolve()]
    if not any(str(target).startswith(str(root)) for root in allowed_roots):
        raise HTTPException(status_code=403, detail="artifact path not allowed")
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="artifact not found")
    return FileResponse(target)


@app.post("/api/admin/crawl-skills")
async def admin_crawl_skills(request: CrawlSkillsRequest):
    """抓取或导入候选 Skill。GitHub 网络失败时回退本地 GitHub 来源池。"""
    source = request.source.lower()
    items: List[Dict[str, Any]] = []
    warning = ""
    try:
        if source == "github":
            if request.repo_url:
                items = extract_github_readme_skill(request.repo_url)
            elif request.query:
                items = search_github_skill_repos(request.query)
            else:
                items = fallback_github_candidates()
                warning = "未提供 repo_url，已导入本地 skills.md 中的 GitHub 来源候选。"
        elif source in {"xiaohongshu", "manual"}:
            items = parse_manual_skills(request.content, "xiaohongshu")
        else:
            raise HTTPException(status_code=400, detail=f"unsupported source: {request.source}")
    except Exception as exc:
        if source == "github":
            items = fallback_github_candidates()
            warning = f"GitHub 抓取失败，已回退本地候选：{str(exc)[:160]}"
        else:
            raise HTTPException(status_code=500, detail=f"导入失败: {exc}")
    merged = merge_candidates(items)
    return {"count": len(items), "warning": warning, "candidates": merged}


@app.get("/api/admin/candidates")
async def admin_candidates():
    return {
        "candidates": load_candidates(),
        "admission_pool": read_json_file(ADMISSION_POOL_FILE, []),
        "rejected_pool": read_json_file(REJECTED_POOL_FILE, []),
    }


@app.get("/api/admin/model-status")
async def admin_model_status():
    config = load_config()
    status = {
        "doubao_key": bool(config.get("DOUBAO_API_KEY")),
        "doubao_model": config.get("DOUBAO_MODEL", ""),
        "doubao_image_model": config.get("DOUBAO_IMAGE_MODEL", ""),
        "doubao_images_url": config.get("DOUBAO_IMAGES_URL", ""),
        "doubao_image_config_ready": bool(config.get("DOUBAO_API_KEY") and config.get("DOUBAO_IMAGE_MODEL")),
        "openai_key": bool(config.get("OPENAI_API_KEY")),
        "judge_ready": False,
        "judge_error": "",
    }
    if status["doubao_key"]:
        try:
            provider = build_doubao_image_provider()
            raw = await provider._call_api(provider._build_text_payload("只回复 OK"))
            status["judge_ready"] = bool(raw.strip())
        except Exception as exc:
            status["judge_error"] = str(exc)[:240]
    else:
        status["judge_error"] = "DOUBAO_API_KEY 未配置"
    return status


@app.post("/api/admin/align-materials")
async def admin_align_materials(request: Optional[CandidateActionRequest] = None):
    candidates = load_candidates()
    target_ids = {request.candidate_id} if request and request.candidate_id else None
    changed = []
    for item in candidates:
        if target_ids and item["candidate_id"] not in target_ids:
            continue
        item["material_types"] = item.get("material_types") or infer_material_types(item)
        image_path = find_material_image(item)
        if image_path:
            item["material_image_path"] = image_path
            item["material_status"] = "matched"
            if item.get("status") == "new":
                item["status"] = "material_matched"
        else:
            for material in item.get("material_types", []):
                ensure_material_images(material)
            item["material_status"] = "missing"
            item["status"] = "material_missing"
        item["updated_at"] = now_iso()
        changed.append(item)
    save_candidates(candidates)
    return {"updated": len(changed), "candidates": candidates}


@app.post("/api/admin/run-visual-test")
async def admin_run_visual_test(request: CandidateActionRequest):
    candidates = load_candidates()
    item = next((c for c in candidates if c["candidate_id"] == request.candidate_id), None)
    if not item:
        raise HTTPException(status_code=404, detail="candidate not found")
    if not item.get("material_image_path"):
        image_path = find_material_image(item)
        if not image_path:
            raise HTTPException(status_code=400, detail="素材未匹配，请先执行素材对齐")
        item["material_image_path"] = image_path
    run_id = datetime.now().strftime("%Y%m%d-%H%M%S")
    run_dir = RUNS_DIR / run_id / item["candidate_id"]
    input_path = ROOT_DIR / item["material_image_path"]
    generated_path = run_dir / "generated.png"
    pair_path = run_dir / "pair.jpg"
    requested_generator = (request.generator or "doubao").lower()
    generator = ""
    if requested_generator == "doubao":
        generator = await run_provider_image_generation(item, input_path, generated_path, build_doubao_image_provider()) or ""
        if not generator:
            raise HTTPException(status_code=502, detail="豆包 Seedream 生图失败，请检查 DOUBAO_API_KEY、DOUBAO_IMAGE_MODEL 和模型开通状态")
        generator = "doubao_seedream"
    elif requested_generator == "openai":
        if not run_openai_image_cli(item, input_path, generated_path):
            raise HTTPException(status_code=502, detail="OpenAI 生图失败，请检查 OPENAI_API_KEY 或 imagegen CLI 配置")
        generator = "openai_gpt_image"
    elif requested_generator == "local":
        generate_local_preview(item, input_path, generated_path)
        generator = "local_preview"
    elif requested_generator == "auto":
        generator = await run_provider_image_generation(item, input_path, generated_path, build_doubao_image_provider()) or ""
        if generator:
            generator = "doubao_seedream"
        elif run_openai_image_cli(item, input_path, generated_path):
            generator = "openai_gpt_image"
        else:
            generate_local_preview(item, input_path, generated_path)
            generator = "local_preview"
    else:
        raise HTTPException(status_code=400, detail="generator must be doubao, openai, local, or auto")
    make_pair_image(item, input_path, generated_path, pair_path)
    item["generated_image_path"] = str(generated_path.relative_to(ROOT_DIR))
    item["pair_image_path"] = str(pair_path.relative_to(ROOT_DIR))
    item["generator"] = generator
    item["status"] = "generated"
    item["updated_at"] = now_iso()
    save_candidates(candidates)
    return {"candidate": item, "generator": generator}


@app.post("/api/admin/judge")
async def admin_judge(request: CandidateActionRequest):
    candidates = load_candidates()
    item = next((c for c in candidates if c["candidate_id"] == request.candidate_id), None)
    if not item:
        raise HTTPException(status_code=404, detail="candidate not found")
    if not item.get("pair_image_path"):
        raise HTTPException(status_code=400, detail="请先生成对照图")
    pair_path = ROOT_DIR / item["pair_image_path"]
    try:
        item["judge"] = await judge_pair_with_doubao(item, pair_path)
        item["status"] = "model_approved" if item["judge"].get("approved") else "review"
    except Exception as exc:
        item["judge"] = {
            "scores": {},
            "total_score": 0,
            "approved": False,
            "decision": "JUDGE_ERROR",
            "comment": str(exc)[:240],
        }
        item["status"] = "judge_error"
    item["updated_at"] = now_iso()
    save_candidates(candidates)
    return {"candidate": item}


@app.post("/api/admin/admit")
async def admin_admit(request: AdmitRequest):
    decision = request.decision.lower()
    if decision not in {"accepted", "rejected", "review"}:
        raise HTTPException(status_code=400, detail="decision must be accepted/rejected/review")
    candidates = load_candidates()
    item = next((c for c in candidates if c["candidate_id"] == request.candidate_id), None)
    if not item:
        raise HTTPException(status_code=404, detail="candidate not found")
    item["manual_decision"] = decision
    item["manual_note"] = request.note
    item["status"] = decision
    item["available"] = 1 if decision == "accepted" else 0
    item["updated_at"] = now_iso()
    pool = read_json_file(ADMISSION_POOL_FILE, [])
    pool_by_id = {p["candidate_id"]: p for p in pool}
    rejected_pool = read_json_file(REJECTED_POOL_FILE, [])
    rejected_by_id = {p["candidate_id"]: p for p in rejected_pool}
    if decision == "accepted":
        pool_by_id[item["candidate_id"]] = item
        rejected_by_id.pop(item["candidate_id"], None)
    elif decision == "rejected":
        pool_by_id.pop(item["candidate_id"], None)
        rejected_by_id[item["candidate_id"]] = item
    elif decision == "review":
        pool_by_id.pop(item["candidate_id"], None)
        rejected_by_id.pop(item["candidate_id"], None)
    write_json_file(ADMISSION_POOL_FILE, list(pool_by_id.values()))
    write_json_file(REJECTED_POOL_FILE, list(rejected_by_id.values()))
    save_candidates(candidates)
    return {
        "candidate": item,
        "admission_pool": read_json_file(ADMISSION_POOL_FILE, []),
        "rejected_pool": read_json_file(REJECTED_POOL_FILE, []),
    }


@app.post("/api/admin/report")
async def admin_report():
    candidates = load_candidates()
    run_dir = RUNS_DIR / datetime.now().strftime("%Y%m%d-%H%M%S-report")
    report_path = write_run_report(run_dir, candidates)
    relative_path = str(report_path.relative_to(ROOT_DIR))
    return {
        "report_path": relative_path,
        "artifact_url": f"/api/admin/artifact?path={urllib.parse.quote(relative_path)}",
        "count": len(candidates),
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
