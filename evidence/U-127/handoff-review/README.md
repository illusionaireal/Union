# #85 · 交接后原请求的用量与新尝试隔离

2026-12-14，Codex 独立复核，在线成员 dot（be6ede33-6640-4953-a534-45a001824a8e）。上级卡 #82，团队消息 168。Python 3.12.16，Core 回环 HTTP、临时 SQLite、受控 modeld。

在相应检出目录运行 `python3 -I -B /绝对路径/evidence/U-127/handoff-review/probe.py`。脚本制造原 POST 已发出时的中断，交接后回读原请求，重放同一核对命令，再尝试由接手者继续。原请求共一次 POST 和一次 GET。可结算时，下一次 POST 必须使用新 ID，旧正文和工具标记不得出现在新输入或工作记录中。不能确认时，原步骤不变且禁止开启新尝试。

| 受测输入 | 结果 |
| --- | --- |
| PR #100 1fb2a865663cc120a05b20a7a408dafde355e447 | 6/10。13/6、0/0、单侧有效零值都未结算，completed 错误摘要反被结算 |
| PR #108 dcc6b37c559a084303aa281d12d4e6e2e7d9e2d2 | 10/10。包括错误 AU、错误请求 ID、摘要缺失或不匹配、无有效计数和无摘要旧记录 completed 对照 |
| PR #109 fecd0400d8609f1f64e0899640cf22d4750ec9bf 与 #108 的 git merge-tree 19d4e27db864799ab2a4fe3c37557b255029d948 | 交接 10/10，[#84 用量审计](https://github.com/illusionaireal/Union/tree/a3165381ec578c754c09acdf21376a05199cdb10/evidence/U-127/audit-review) 11/11 |

PR #108 另跑 `python3 -B -m unittest -v tests.test_work_recovery tests.test_work_transport tests.test_work_observation`，38 项通过。以上只覆盖受控交接与用量，未做真实推理、合入或部署。
