# #83 / #82 · PR #110 跨版本独立复核

2026-12-13，执行者 Codex 独立复核，在线看板成员 dot。暂不建议采用 `e828b95fb88f14ac910e285575fda1eb6a515f8d`。第一批工具选择第二批、启动已选第二批时，均会误拒绝第二批可读取的 65,537 字节资料。两条命令都报调用方的 Core catalog compatibility cannot be verified。第二批工具对同一原库正常。

| 第二批经 Core HTTP 导入后，服务已停止 | 65,536 字节 | 65,537 字节 |
| --- | --- | --- |
| 第一批工具选择第二批 | 通过 | 误拒绝 |
| 第二批工具选择第二批 | 通过 | 通过 |
| 第一批工具启动第二批，检查到进程创建前 | 通过 | 误拒绝 |
| 第二批工具启动第二批，检查到进程创建前 | 通过 | 通过 |
| 两种工具各自回滚到第一批 | 通过 | 目标正确拒绝 |
| 第二批工具启动旧指针选中的第一批 | 通过 | 目标正确拒绝 |

每组另有导入前选择第一批和回滚后重选第二批两个对照。18 项判定中 16 项符合预期，两处失败，探针退出 1。所有拒绝均保留 current.json 原字节，每次检查前后 AU 和 catalog 主库的 SHA-256 分别相同。PR 的发布回归另跑 22 项，21 通过，完整构建产物声明检查跳过。

两树的 scripts/release_package.py 相同。目标包在第 448 行校验后，activate/rollback 第 472 行、run 第 504 行再用调用方的 CoreAUStore 完整读取，套用调用方的资料上限。修复时应保留旧包缺少相应校验能力时的兼容检查。目标包拒绝、数据不兼容或校验执行失败均须继续阻止切换和启动。

## 在干净的仓库根目录复跑

使用可信的 PR 输入。首次两树应为 7bcc3ceb6950027e5547e84a0c1d46f39ed3ca42 和 29c1fba1331022f0086fd2dde528ecbb6d4861fa。复测时可将 first 换成修复提交并重新生成组合树。

```sh
set -eu
git fetch origin refs/pull/110/head refs/pull/108/head
first=e828b95fb88f14ac910e285575fda1eb6a515f8d
second=$(git merge-tree --write-tree "$first" dcc6b37c559a084303aa281d12d4e6e2e7d9e2d2)
tmp=$(mktemp -d)
mkdir "$tmp/first" "$tmp/second"
git archive "$first" ai_union tests scripts specs docs requirements-harness.lock | tar -xf - -C "$tmp/first"
git archive "$second" ai_union tests scripts specs docs requirements-harness.lock | tar -xf - -C "$tmp/second"
python3 -I -B evidence/U-127/cross-version-review/probe.py "$tmp/first" "$tmp/second"
```

Linux / Python 3.12.16。使用临时安装包、真实 Python 发布入口、Core HTTP 和 SQLite。工具链参照发布单测，以 Python 版本检查替代 Bun，依赖锁为空，模型服务用本地测试配置。启动检查在创建 Console 进程前截停。没有运行生产服务、调用模型或验证完整发布包。探针 SHA-256 为 `8b5832dec531117776b6e0b9228462249d0ffa445de0d48373031477106e7b92`。
