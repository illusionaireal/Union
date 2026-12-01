# legacy/：已退役面的归档（2026-12-02）

U-127 整改（提交 `7cd7429` "U-127: unify Work UI and archive legacy runtime"）把 26 个既有
Python 测试文件从 `tests/` 迁到这里（`legacy/tests/`），原因是这些测试覆盖的
`company` / `corp` / `gateways` / `harness` / `model_*` / `activity` / `workspace` 等能力已按宪章
从 V1 产品面退役。**归档不等于失效**：

- 这些用例仍然可运行且全部通过 —— `python -X utf8 -m unittest discover -s legacy/tests -t legacy/tests -v`
  （实测 **Ran 250 / OK, skipped=3**）；
- 为避免“归档即净减覆盖”，`.github/workflows/tests.yml` 增加 `legacy-unittest` job
  （ubuntu-only，因为个别用例依赖 POSIX 软链行为）继续跑这套归档测试；
- V1 主门禁仍是 `tests/`（`discover -s tests -t .`），不因本归档而扩大或缩小其范围；
- 归档清单：`git show 7cd7429^:tests --name-only` 与 `git show 7cd7429:legacy/tests --name-only`
  的差集即为本次迁移集合（26 个文件）。

如需真正停跑该归档面，必须先在本文件写明退役依据与批准记录，再删除对应 job；在此之前保持运行。
