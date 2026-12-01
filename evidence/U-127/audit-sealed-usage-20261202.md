# U-127 / #82：审计填充必须服从“已校验的封存观察”（2026-12-02，第三版）

依据：#505 阻塞 2、#536（原两项反例）、#544（新反例：改动封存观察的请求摘要后，`load_observed`
拒绝但 `read(verify=True)` 仍接受；并要求复用已校验接口）。

## 变更（`ai_union/adapters/governance_store.py`，基于第三批 `b9da756`）

- `sealed_observation_usage(cx, step)`：先确认 `work_execution_observations` 表与行存在，再通过
  `WorkExecutionStore._load(cx, "work_execution_observations", step, "observed_sha256")` 读取 payload
  ——**校验 payload 摘要与身份**（`step_ref` / `attempt_id` / `model_request_id`），篡改即拒绝；
  **刻意不复用 `load_observed` 的请求摘要比较**：已结算恢复场景允许“封存观察写在当前 step 的请求摘要变化之前”；
- 调用点使用**当前 step**（它携带 `observed_sha256`）而不是审计快照中的 `earlier`（该字段在回填分支中必为空）；
- `merge_observed_usage(...)` 规则不变：已封存用量不覆写；无历史时仅在**封存用量 == 当前用量**时填充；
  缺少封存观察却有当前用量 → 拒绝。

## 测试（`tests/test_governance_observed_usage.py`，11 项）

- 查找：合法观察返回封存用量；缺行/缺表返回 `(None, False)`；
  **payload 被篡改 → 拒绝**；**payload 内请求摘要被篡改 → 拒绝**；
  **step 自身请求摘要变化（合法恢复）→ 仍可读**（区分“payload 被改”与“step 演进而 payload 未变”）；
- 合并：已封存不覆写；无历史取封存值；无封存却有当前用量 → 拒绝；当前用量≠封存 → 拒绝；无用量仍推进阶段。

## 本机实测（`dsh/u127-audit-sealed-usage-v3` @ 基于 `b9da756`）

- 新用例 **11/11 OK**；
- `test_work_recovery` + `test_work_recovery_authority` + `test_governance_observed_usage` → **Ran 43 / OK**；
- `test_work_dispatch` + `test_core_work` + `test_governance_persistence` → **Ran 74 / OK**；
- `npm run check:management` → **37/37**。

## 仍未验证

- 仍未拿到 #544 那条“改动请求摘要”反例的脚本；本 head 以**单元级反例**覆盖该语义（payload 内请求摘要被改 → 摘要不匹配 → 拒绝）；
- 需值守按其探针在准确 head 复验，并跑准确 head CI（含 Windows）。