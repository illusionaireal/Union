# U-127 / #82：审计填充必须服从“封存观察”，而不是当前记录（2026-12-02，第二版）

依据：Kanban #82 评论 505 阻塞 2，以及评论 536 的复验（我的第一版只防止覆写已采用用量，
仍接受“未采用用量与封存观察不一致”和“封存观察缺失”两种反例）。

## 变更（`ai_union/adapters/governance_store.py`）

- 新增 `sealed_observation_usage(cx, step)`：从 `work_execution_observations`（`save_observed`
  写入、`observed_sha256` 绑定）读回**封存观察**的用量，返回 `(usage, present)`；
- `merge_observed_usage(earlier, step, sealed_usage, observation_present)`：
  1. 采用时**已有用量** → 保留，绝不覆写；
  2. 采用时无用量且**有封存观察** → `require(sealed_usage == step.usage)` 后以封存用量填充；
  3. 采用时无用量且**无封存观察** → `require(step.usage is None)`，有当前用量即拒绝
     （“缺少原始观察记录，不能凭当前用量推进审计”）。

## 测试

新增 `tests/test_governance_observed_usage.py`（8 项）：
- 查找：存在观察返回 `(usage, True)`；缺失返回 `(None, False)`；无表返回 `(None, False)`；
- 合并：已封存不被覆写；无历史取封存值；**无封存却有当前用量 → 拒绝**；
  **当前用量与封存不一致 → 拒绝**；观察无用量时仍推进阶段。

## 本机实测（`dsh/u127-audit-sealed-usage-b3`，基于 `b56f7c6`）

- 新用例 **8/8 OK**；
- `test_work_dispatch` + `test_work_recovery` + `test_work_recovery_authority` + `test_core_work`
  + `test_governance_persistence` → **Ran 106 / OK**。

## 仍未验证

- 我仍未拿到值守那条“完整审计接受”的探针脚本，因此无法在本机端到端复现；本 head 按评论 536
  列出的两种反例（未采用用量与封存不一致、封存观察缺失）**在规则层面**收紧为拒绝；
- 需值守按其探针在本 head 上复验，并跑准确 head CI（含 Windows）。