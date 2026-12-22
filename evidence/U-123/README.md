# U-123 / #77 组织治理决定入口

候选基线为 f250dd4389446f0a26b7b139fc8c544c94bfbe12。用户可从同一 AU 的治理页核对现行章程、保留事项、治理者、最终决定方、失能期限和继任确认。按现行规则预览并提交修订、登记责任、修改职责、撤销指定内部授权或退出治理。页面复用 Core 的治理命令、旧规则核对与原回执查询。详情区只列当前 AU 可读记录；操作按钮沿用已有 Core 命令列表，服务器重新鉴权。

## 受控验证

- 任职、撤权及受限读取三项前端回归在原入口失败，采用现有组件后治理测试 61/61。
- npm check 通过，含管理 37 项、操作门禁 359 项、前端 502 项及生产构建。治理、责任与失能程序的实际 HTTP 测试 28/28，含受控时钟推进后的指定后继接任和单主体超时退出。
- 生产构建 Chrome 127 项，含预览无写入、提交响应丢失后按原 ID 只查询、跨主体拒绝、旧章程采用新版本、真实本地任职与指定撤权、显式退出保留原根与职责。首轮使用了旧构建；重建后 Playwright 对授权下拉框的精确文字选择器未命中，改用字段名后通过。原失败记录留存。Chrome 使用临时 Core 实例和合成身份，真实供应商调用 0。
- 完整验收还需准确候选的 Python 全量、GitHub 检查和非实施工程角色复核。撤权验证覆盖 S05 人类内部文字授权，AI Work 在途撤权与责任交接由 #78 承接。

[冻结合同](contract.md)

## 原始检查记录摘要

- u123-appointment-red.log `a6fc70aed86505368a8539a2419bccf3f0a5af8494c0376545c663a511a7e1a2`
- u123-appointment-green.log `9a027f976f7751e1e2194797c5d0d874e34f87cec13db46e8889a84486f672eb`
- u123-appointment-http.log `01cd9dc4911dac11085f8046706d57dc420b5ec4029e40d9ebb35ba40f19e467`
- u123-appointment-npm.log `e0a80aa15c63e0fe2b9da86ba0a83093b3c93a2cc085c02d7e7dc1ba312e34ea`
- u123-appointment-browser.log `1cd34c006d0aacb1d97f2d9eaee9ec2d44791974f2a0478254d4e3bc332779b7`
- u123-appointment-browser-built.log `e0e0c41a3d3e658999972c744fdd65bad298bebd52f68ec7cd37d4bfbf058b8a`
- checks.json `8e29d12a97273182886fea47f793d1e5e270b90e4a810adef7907a14c2052bb1`
