# U-127 / #82：审计回填不得用当前记录改写已封存用量（2026-12-02）

依据：Kanban #82 评论 505 阻塞 2（显式审计用当前 `step['usage']` 回填封存快照，13→14 可被接受）。

## 变更

`ai_union/adapters/governance_store.py`：把回填逻辑抽为 `merge_observed_usage(earlier, step)`：

- **采用时已封存用量**（`earlier['usage']` 非空）→ **只推进 `dispatch_phase` 与 `adoption_pending`，不改写 `usage`**；
  当前记录的差异会保留到 `verify_integrity` 末尾的 `adopted == state` 校验，从而被拒绝；
- 采用时尚无用量 → 取观察到的用量（原行为）；
- 用量为 `None` 且观察也无用量 → 保持 `None`，不发明数值。

## RED（先观察，未改实现）

新增 `tests/test_governance_observed_usage.py`，先把回填抽成同语义的 helper，运行：

```text
test_a_sealed_usage_is_not_overwritten_by_the_current_step ... FAIL
AssertionError: {'input_tokens': 14, 'output_tokens': 6} != {'input_tokens': 13, 'output_tokens': 6}
```

## GREEN 与回归（本机实测）

- `tests.test_governance_observed_usage` → **3/3 OK**；
- `test_work_dispatch` + `test_work_recovery` + `test_work_recovery_authority` + `test_core_work` + `test_governance_persistence` → **Ran 103 / OK**（含晚到观察、重启恢复、预约保留等既有行为）；
- 未改工作状态机、未新增派发、未采用旧正文。

## 仍未验证

- 值守所述探针走的确切入口/字段未能在此复现（我在 `read_in(verify=True)` 路径上即使不篡改也得到“不一致”，见 #82 评论）；
- 因此本 head 是**收紧型修复**：它保证“已封存用量不会被当前记录改写”，但仍需值守按其探针在本 head 上复验，并跑准确 head CI。