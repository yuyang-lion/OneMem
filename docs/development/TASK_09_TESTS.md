# T09　双后端集成、验收与回退

依赖 T01–T08 · [测试计划](../MEMORY_BOOTSTRAP_TESTS.md) §3–5 · [规格](../MEMORY_BOOTSTRAP_SPEC.md) §8 · [产品评分](../MEMORY_BOOTSTRAP_PRD.md) §6。新增 test_connect_integration.py 和独立验收报告。不得直接把计划中的预期结果填成实测。

1. 跑 [基线命令](DEVELOPMENT_RULES.md) 和下列测试。实际启动临时服务、可信本机管理入口和两台合成客户端，使用临时 HOME、隔离目标与合成数据。确认默认关闭和旧客户端兼容，再启用测试入口。
2. 执行 I01–I13、I16、I17。A01–A09、A11、A13、A14 全测，A10 测 B1 部分。I14/I15、A12、A10 自动加载部分留 B2。U01–U20 作为原型对照，单独记录哪些已映射到生产路径。
3. SQLite 实库、模拟 WeKnora、真实隔离 WeKnora 分栏，覆盖 R12–R14。每个环境测同名异目标、A/B 授权隔离、旧入口、撤销竞态、凭据过期、服务恢复、配置冲突和更换库。独立检查响应、错误、审计、配置、备份与日志中的合成隐藏标记。
4. 区分服务返回与模型采用。按测试计划记录冷启动、预热、P50/P95、失败率、覆盖率、实际客户端和模型。SQLite 300 ms、远端 1.5 s 为 P95 试点目标。计入超时，不以快速空结果充数。
5. 演练撤销受限凭据、关闭受限路由、停止连接器、确认后恢复配置。重启和恢复旧状态后再次请求必须失败。核对 Python 安装包、桌面构建与容器实际导入，未测环境写明原因。

```bash
python3.12 -B -m unittest discover -s tests -p 'test_connect*.py' -v
python3.12 -B -m unittest discover -s tests -p 'test_console_connect.py' -v
```

报告每行填写构建号、环境、用例、实际观察、脱敏证据、结论、待复核项。模拟通过与实库通过分开。依据 [审查清单](REVIEW_CHECKLIST.md) 逐项判定，任何越权、写入、泄密、旧授权复活或虚报完整都阻断发布。此任务不含线上发布。
