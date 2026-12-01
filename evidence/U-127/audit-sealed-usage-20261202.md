# U-127 / #82：审计填充必须服从“已校验的封存观察”（2026-12-02，第四版／采纳值守诊断）

依据：#505 阻塞 2、#536（原两项反例）、#544（新绑定反例）、#548（值守诊断：`verify_integrity`
传入的是历史采用快照的 `earlier`，而待采用观察的 `observed_sha256` 只在当前 step 里；应**用当前
step** 调既有 `load_observed`，再把已校验用量用于历史快照重建）。

## 变更（`ai_union/adapters/governance_store.py`，基于第三批 `b9da756`）

- `sealed_observation_usage(cx, step)`：确认表与行存在后，调用
  **`WorkExecutionStore.load_observed(cx, step)`**（严格校验 payload 摘要、请求摘要与身份）取用量；
- 调用点使用**当前 step**：`merge_observed_usage(earlier, step, *sealed_observation_usage(cx, step))`；
- `merge_observed_usage` 规则不变：已封存用量不覆写；无历史时仅在封存用量 == 当前用量时填充；
  无封存却有当前用量 → 拒绝。

## 测试（`tests/test_governance_observed_usage.py`，11 项）

合法观察返回封存用量；缺行/缺表返回 `(None, False)`；**payload 被篡改 → 拒绝**；
**payload 内请求摘要被篡改 → 拒绝**；**step 请求摘要与 payload 不一致 → 拒绝**；
合并侧：已封存不覆写、无历史取封存值、无封存却有当前用量拒绝、当前用量≠封存拒绝、无用量仍推进阶段。

## 本机实测（本 head，基于 `b9da756`）

- 新用例 **11/11 OK**；
- `test_work_recovery` + `test_work_recovery_authority` + `test_governance_observed_usage` → **43/43**；
- `test_work_dispatch` + `test_core_work` + `test_governance_persistence` → **74/74**；
- `npm run check:management` → **37/37**。

## 说明

- 本版**采用值守 #548 的诊断**（当前 step + 既有 `load_observed`），比我上一版（跳过请求摘要比较）
  更严格；三项合法恢复流程与迟到观察后的已结算用量在本机全部保持通过；
- 仍待值守按准确 head 复跑其原两项 + 新绑定反例与 Windows CI。