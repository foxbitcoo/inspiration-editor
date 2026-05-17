# C 端素材上传后的 Skill 匹配规则

## 目标

这份文档描述用户在前端上传素材后，系统如何从正式 Skill 池中匹配推荐 Skill。

当前初始版完全按现有代码执行：前端不做本地规则打分，后端读取正式准入池后，先用视觉模型理解上传素材，再由当前配置的 AI Provider 基于素材理解结果和 Skill 元数据判断 Top Skill。

## 当前链路

1. 用户在 `demo.html` 上传 JPG、PNG 或 WebP 图片。
2. 前端先调用 `POST /api/analyze`，展示素材理解结果。
3. 前端再调用 `POST /api/match?top_k=5`，请求后端返回 Top 5 Skill 推荐。
4. 后端实时读取 `data/skill_admission_pool.json`。
5. 后端只保留正式可用 Skill。
6. 后端把上传图片转成 base64，调用当前 Provider 的 `analyze_image`。
7. 后端把图片理解结果和正式 Skill 池交给当前 Provider 的 `match_skills`。
8. Provider 返回推荐列表，后端只接受能在正式 Skill 池中找到的 `skill_id`。
9. 前端展示推荐卡片；用户点击某个 Skill 后，再调用 `POST /api/generate` 生成预览。

## 正式可用 Skill 的过滤规则

C 端生产链路只读正式准入池：

```text
data/skill_admission_pool.json
```

只有同时满足以下条件的 Skill 才能进入匹配：

```text
available == 1
status == "accepted"
manual_decision == "accepted"
```

如果准入池中的 `skill_id` 为空，后端会用 `candidate_id` 作为运行时 `skill_id`，保证后续匹配和生成可以引用到唯一对象。

候选池 `data/skill_candidates.json` 不参与 C 端匹配；拒绝池 `data/skill_rejected_pool.json` 也不参与匹配。

## 素材理解结果

当前 Provider 需要把上传图片理解成统一结构：

```json
{
  "content": ["内容类型", "细分类型"],
  "style": ["风格标签"],
  "scene": ["场景标签"],
  "directions": [{ "场景": "可改造方向" }],
  "quality": {}
}
```

这些字段不是前端硬编码规则，而是模型视觉理解的结果。它们会作为下一步 Skill 路由的主要输入。

## Skill 路由输入字段

匹配时，系统会把每个正式 Skill 的以下字段交给模型判断：

```text
skill_id
name
description
applicable_materials
style_tags
use_cases
```

其中 OpenAI Provider 会显式传入 `applicable_materials`、`style_tags`、`use_cases`；Doubao Provider 当前主要传入 `description`、`style_tags`、`use_cases`。

## 当前匹配规则

当前版本没有一套确定性的本地加权公式，例如“人像命中 +30、风格命中 +20”。实际规则是：

1. 模型根据图片理解结果判断素材内容、风格、场景和可改造方向。
2. 模型根据正式 Skill 的描述、适用素材、风格标签和使用场景判断适配度。
3. 模型只输出推荐的 Skill，不应该输出低于 60 分的 Skill。
4. 后端按模型输出顺序截取 `top_k` 条，默认 `top_k=5`。
5. 后端会二次校验 `skill_id` 是否存在于正式 Skill 池；不存在则丢弃。

评分口径：

| 分数 | 含义 |
| --- | --- |
| 90-100 | 高度匹配，素材与 Skill 输入条件和预期效果非常契合 |
| 75-89 | 推荐，素材适合该 Skill |
| 60-74 | 可尝试，存在部分适配 |
| 60 以下 | 不推荐，不应输出 |

## 返回给前端的推荐字段

后端返回给前端的每条推荐包含：

```json
{
  "skill_id": "skill_xxx",
  "name": "Skill 名称",
  "score": 95,
  "reason": "50字以内的匹配理由",
  "tags": ["风格标签"],
  "preview_url": "预览图地址",
  "scenarios": ["使用场景"],
  "difficulty": "简单/中等/困难"
}
```

前端只负责展示这些结果，不重新排序、不重新打分。

## 异常与降级

如果 `/api/analyze` 或 `/api/match` 请求失败，前端会进入本地演示模式，展示 `demo.html` 内置的 `demoAnalysis` 和 `demoRecommendations`。

本地演示结果只用于页面可用性展示，不代表真实匹配规则，也不应作为生产推荐结果。

## 执行约束

后续实现或修改匹配逻辑时，以本文档为初始执行口径：

1. C 端只能从正式准入池读取可用 Skill。
2. 候选、拒绝、复核状态的 Skill 不能进入用户侧匹配。
3. 匹配结果必须由后端接口返回，前端不做业务口径分叉。
4. 如果继续让大模型判断，Prompt 必须保留素材理解结果、Skill 元数据、TopK、JSON 输出格式和评分口径。
5. 如果未来加入确定性规则，需要在本文档新增“本地预筛/加权规则”章节，并明确它在模型判断之前还是之后执行。

## 当前代码对应位置

- 前端调用链：`demo.html` 的 `runMatching()`
- 正式 Skill 读取：`backend/main.py` 的 `load_skills()`
- 匹配接口：`backend/main.py` 的 `POST /api/match`
- Provider 抽象：`backend/providers/base.py`
- OpenAI 匹配 Prompt：`backend/providers/openai_provider.py`
- Doubao 匹配 Prompt：`backend/providers/doubao.py`
