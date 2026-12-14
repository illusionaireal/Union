# legacy/：已退役面的归档（2026-12-02）

U-127 整改（提交 `7cd7429` "U-127: unify Work UI and archive legacy runtime"）把 26 个既有
Python 测试文件从 `tests/` 迁到这里（`legacy/tests/`），原因是这些测试覆盖的
`company` / `corp` / `gateways` / `harness` / `model_*` / `activity` / `workspace` 等能力已按宪章
从 V1 产品面退役。**归档不等于失效**：这些用例仍然可运行且全部通过。

## 迁移清单（26 个文件）

```text
git diff --name-status -M --diff-filter=R 7cd7429^ 7cd7429 -- tests legacy/tests
```

实测输出 26 条 `R`（rename）记录；直接比较两个目录名列表会得到 120 或 0，**不可**用差集列举。

## 计数口径（避免把两套数字混在一起）

| 套件 | 命令 | 计数 |
| --- | --- | --- |
| V1 主门禁（默认） | `python -X utf8 -m unittest discover -s tests -t . -v` | `8ec4bab`：Windows 756 / 6 skip；`b56f7c6`：759 / 6 skip（后者含三个附加用例） |
| 归档旧版套件 | `python -X utf8 -m unittest discover -s legacy/tests -t legacy/tests -v` | **250 / 3 skip / 0 失败**（2026-12-02 实测） |

## 已有入口（不是“完全不跑”）

- `docs/DEVELOPMENT.md` 已记录旧版套件与显式模拟 CLI：`python scripts/validate.py --legacy --output .union/legacy-validation`（其内部即 `discover -s legacy/tests`）；
- 旧前端套件：`npm run test:legacy --workspace @union/console`。

## 本次增量的目的

默认 CI 只发现 `tests/`，上述入口需手动触发，所以合并前覆盖会“静默下降”。`.github/workflows/tests.yml`
新增 `legacy-unittest` job（ubuntu-only，因为个别旧用例依赖 POSIX 软链行为），让归档套件在 CI 中持续运行：

- V1 主门禁范围不变（仍是 `tests/`），本 job 不扩大也不缩小它；
- 如要真正停跑该归档面，必须先在本文件写明退役依据与批准记录，再删除对应 job；在此之前保持运行。
