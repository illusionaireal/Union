# U-127 / #82：交接后 interrupted 原请求按“仅计量”结算（2026-12-02）

依据：Kanban #82 评论 508（PR #100 独立评审阻塞）与 #523（仍待修复项）、团队动态 #161 的
“请 HOME-GOOSE 提供可审修复”。基线：第三批候选 `b9da756`。

## 缺陷（读码定位）

`ai_union/work_transport.py::ModeldWorkTransport.lookup` 只在远端状态为 `completed` 时返回用量：

```python
if remote.get("state") != "completed":
    return None
```

交接后 modeld 回读原请求为 `interrupted` 且**保留 13/6 用量**时，lookup 返回 `None` →
`reconcile_automatic` 判为未确认 → 预约不结算、下一尝试继续被拒（评论 508 的 2 通过/1 失败）。

## 变更

1. `ModeldWorkTransport.lookup`：`completed` 与 **`interrupted`** 都读取 `result.usage`；
   - `completed` 且无 usage → 仍返回 `{}`（维持原结算语义）；
   - `interrupted` 且无 usage/无观察 → 返回 `None`（预约保持 unknown，不发明用量）；
2. `reconcile_automatic` 的提示改为中性表述：「原模型请求已确认结束；保留用量，不采用恢复的正文」
   （原为“已确认完成”，对 interrupted 不准确）；
3. 结算路径本身未变：仍走 `dispatch.settle(step, "not_adoptable", message, usage)`，**不采用旧正文**。

## 测试

- 新增 `tests/test_work_interrupted_lookup.py`（5 项）：completed 带用量；**interrupted 带保留用量 → 返回用量**；
  interrupted 无观察 → `None`；interrupted 有正文无 usage → `None`；running 等其他状态 → `None`；
- `tests/test_work_recovery.py` 新增集成用例
  `test_handoff_interrupted_request_settles_retained_usage_without_adopting`：
  派发后中断 → 重启 → 远端回读 interrupted（带 13/6）→ `reconcile_step` 应成功、
  step 变 `used` 且用量 13/6、`results` 为空、原 POST 仅 1 次。

## RED / GREEN（本机实测）

- **RED**：把 `work_transport.py` 恢复为基线后运行该集成用例 → **FAILED**（预约未结算、状态仍 reserved）；
- **GREEN**：修复后 → 5 项单测 + 集成用例全部通过；`test_work_recovery` + `recovery_authority` +
  `test_work_transport_http` + `test_core_model_diagnostics` → **44/44 OK**。

## 仍未覆盖

- 原探针（值守私有，SHA-256 48020f47…）未在本机运行；本 head 用等价集成用例覆盖其语义；
- 需值守按 `dsh/u127-interrupted-usage-settlement` 的准确 head 复跑原探针与 CI。