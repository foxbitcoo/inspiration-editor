# Skill 准入数据契约

后台页面只负责评测、人工打标和落盘，不直接改 `data/skills.md`。

## 文件职责

- `data/skill_candidates.json`
  - 全量候选池和审计日志。
  - 所有抓取、手动导入、评测、评分、人工状态都会保留在这里。
  - 其他生产流程不要把它当作可用 Skill 清单。

- `data/skill_admission_pool.json`
  - 唯一的正式准入池。
  - 只包含人工点击 `准入` 后的 Skill。
  - 下游页面或另一个进程如果只想读取可用 Skill，必须读取这个文件。

- `data/skill_rejected_pool.json`
  - 明确拒绝池。
  - 包含人工点击 `拒绝` 后的 Skill。
  - 下游如果做合并、缓存或搜索，应把这里的 `candidate_id` 作为排除列表。

## 状态规则

- 新抓取或导入：
  - 写入 `data/skill_candidates.json`
  - `available=0`
  - `status=new`

- 模型评分通过：
  - 只更新候选池
  - `status=model_approved`
  - 不自动进入准入池

- 人工准入：
  - `status=accepted`
  - `manual_decision=accepted`
  - `available=1`
  - 写入 `data/skill_admission_pool.json`
  - 如果之前在拒绝池，自动从 `data/skill_rejected_pool.json` 移除

- 人工拒绝：
  - `status=rejected`
  - `manual_decision=rejected`
  - `available=0`
  - 写入 `data/skill_rejected_pool.json`
  - 如果之前在准入池，自动从 `data/skill_admission_pool.json` 移除

- 人工复核：
  - `status=review`
  - `manual_decision=review`
  - `available=0`
  - 不在准入池，也不在拒绝池

## 下游读取建议

生产可用列表只读：

```text
data/skill_admission_pool.json
```

排除列表只读：

```text
data/skill_rejected_pool.json
```

调试和审计才读：

```text
data/skill_candidates.json
```
