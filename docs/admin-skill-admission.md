# Skill 准入后台调试台

## 入口

启动 FastAPI 后访问：

```text
http://localhost:8000/admin
```

## 工作流

1. 点击「抓取 GitHub Skill」导入候选 Skill。未填写仓库 URL 时，首版会导入本地 `data/skills.md` 中的 GitHub 来源候选，保证调试流程可跑通。
2. 点击「手动导入小红书 Skill」可粘贴 Markdown 或 JSON。
3. 点击「对齐素材」后，系统按 Skill 的描述、Prompt 和适用素材匹配 `private/test_images`。
4. 点击「生成对照图」后，系统生成统一样张：左原图 / 中间深色分隔线 / 右生成图。
5. 点击「豆包评分」后，系统按准入维度返回总分和结论。
6. 人工点击「准入」「复核」「拒绝」。准入项会写入独立池文件。
7. 点击「生成 MD 报告」生成 `private/skill_test_runs/<run_id>/report.md`。

## 数据文件

| 文件 | 用途 |
|------|------|
| `data/skill_candidates.json` | 新抓取或导入的候选 Skill，默认 `available=0` |
| `data/skill_admission_pool.json` | 人工准入后的正式候选池 |
| `private/test_images/` | 测试素材库 |
| `private/skill_test_runs/<run_id>/` | 评测样张、生成图、Markdown 报告 |

## 状态含义

| 状态 | 含义 |
|------|------|
| `new` | 新候选，尚未测试 |
| `material_matched` | 已匹配到素材 |
| `material_missing` | 素材库缺少对应类型 |
| `generated` | 已生成左右对照图 |
| `model_approved` | 豆包评分达到准入线 |
| `review` | 需要人工复核 |
| `accepted` | 人工准入 |
| `rejected` | 人工拒绝 |

## 模型说明

- 生图：优先使用 OpenAI GPT Image CLI/API，需要本机配置 `OPENAI_API_KEY`。
- 生图降级：未配置 OpenAI key 时，系统使用本地预览生成，报告中会标记 `local_preview`。
- 评分：使用火山豆包视觉模型。
- 硬规则：总分低于 75 时，后端会禁止 `APPROVE`，自动修正为 `REVIEW` 或 `REJECT`。
