# Inspiration Editor

一个本地可运行的 AI 图片灵感分发与 Skill 匹配 Demo。用户上传图片后，系统先调用“实图/理解模型”分析素材，再从准入 Skill 池中推荐 Top Skill，最后调用“深图/生图模型”生成预览，并在数据看板中记录匿名使用漏斗。

## 功能

- C 端页面：上传图片、素材理解、Skill 推荐、生成预览、导出图片
- Skill 后台：候选池、准入池、拒绝池管理
- 数据看板：PV、UV、上传、选择 Skill、生图、导出漏斗
- Provider：支持 Doubao/火山引擎和 OpenAI 配置
- Skill 数据规范：正式可用 Skill 只读取 `data/skill_admission_pool.json`

## 安全说明

本仓库不包含任何真实 API Key。请不要提交以下文件：

- `backend/.env`
- `火山key.txt`
- `private/`
- `.uploads/`
- `data/usage_events.jsonl`
- 测试题、测试图片、测试标注
- 任何本地生成图片、测试报告、运行日志

`.gitignore` 已经默认排除这些文件。发布前仍建议执行一次敏感信息扫描。

## 安装

需要 Python 3.10+。

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

macOS/Linux:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## 配置模型 Key

复制环境变量模板：

```bash
copy backend\.env.example backend\.env
```

macOS/Linux:

```bash
cp backend/.env.example backend/.env
```

然后编辑 `backend/.env`，填入你自己的模型服务 Key。至少需要配置两类能力：

- 实图/理解模型 Key：用于上传图片后的素材理解和 Skill 匹配。
- 深图/生图模型 Key：用于用户选择 Skill 后生成预览图。

### 使用 Doubao/火山引擎

```env
PROVIDER=doubao
DOUBAO_API_KEY=your_doubao_api_key_here
DOUBAO_MODEL=doubao-seed-2-0-pro-260215
DOUBAO_API_URL=https://ark.cn-beijing.volces.com/api/v3/responses
DOUBAO_IMAGE_MODEL=doubao-seedream-5-0-260128
DOUBAO_IMAGES_URL=https://ark.cn-beijing.volces.com/api/v3/images/generations
DOUBAO_IMAGE_SIZE=2K
DOUBAO_IMAGE_RESPONSE_FORMAT=b64_json
```

### 使用 OpenAI

```env
PROVIDER=openai
OPENAI_API_KEY=your_openai_api_key_here
OPENAI_VISION_MODEL=gpt-5
OPENAI_IMAGE_MODEL=gpt-image-1.5
OPENAI_RESPONSES_URL=https://api.openai.com/v1/responses
OPENAI_IMAGES_URL=https://api.openai.com/v1/images/generations
OPENAI_IMAGE_QUALITY=medium
```

## 启动

```bash
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

打开：

- 前台 Demo: http://127.0.0.1:8000/
- Skill 后台: http://127.0.0.1:8000/admin
- 数据看板: http://127.0.0.1:8000/analytics
- 健康检查: http://127.0.0.1:8000/api/health

## 数据文件规范

- 正式可用 Skill：`data/skill_admission_pool.json`
- 明确拒绝/准出 Skill：`data/skill_rejected_pool.json`
- 调试、审计、模型评分记录：`data/skill_candidates.json`

下游页面和匹配流程只把 `skill_admission_pool.json` 当作生产可用 Skill 来源，不从候选池推断可用状态。

## 目录

```text
backend/                 FastAPI 后端与 Provider
data/                    Skill 池数据；不包含测试题和测试图片
docs/                    产品和数据规范文档
demo.html                C 端页面
admin.html               Skill 准入后台
analytics.html           使用量化看板
```

## 发布前检查

```bash
python -B -c "from pathlib import Path; [compile(p.read_text(encoding='utf-8'), str(p), 'exec') for p in list(Path('backend').rglob('*.py'))]"
```

也可以搜索敏感信息：

```bash
grep -R "API_KEY\\|SECRET\\|TOKEN\\|Bearer\\|sk-" .
```

出现 `.env.example` 中的占位符是正常的；真实 key 不应出现在仓库中。
