# T06　WeKnora 主知识库原文核验

依赖 [T04](TASK_04_BOOTSTRAP.md)，复用 [T05](TASK_05_SQLITE.md) 数据 · [规格](../MEMORY_BOOTSTRAP_SPEC.md) §0.4、§5 · [蓝色原型](../memory-bootstrap.html#weknora)。核对 [server.py](../../src/server.py) 中 WeKnoraBackend、ProjectMemoryRead 和 [隔离测试](../../tests/test_backend_isolation.py)。

1. weknora_source.py 只复用安装端配置的主知识库与凭据。近似召回、标题和索引块不能代替原始 Markdown。拒绝其他知识库、历史、归档、未知归属和错误范围。无需 sqlite3、SQLite 状态副本或新端 API Key。
2. 受同一截止时间约束，给最终回源预留预算。验证目录完整性、生命周期、清单对应原文及版本。记录核验时间，远端无跨请求事务保证。目录不稳定、缺少必要覆盖或超时无法核验时丢弃整组。禁止换库、缓存、自动放宽检索范围。
3. 审批前只有片段则不可选择。读取时 P1 仅存片段而 P2 独立可证，返回 partial 且只有 P2。整个主库超时返回 unavailable。恢复前先撤销再重试必须被拒。正常恢复可重新核验仍有效的授权。
4. 先用标准库模拟传输，包含分页、重复记录、读中更新与超时。真实验证仅使用获准的隔离测试库，记录版本与脱敏结果。没有该环境时继续交付模拟测试并明确实库未验。

**验收**　A04–A09、A14，I08/I12，U18/U19 对应服务断言。禁用 sqlite3 的子进程可运行。检查目录、详情次数及耗时，完整响应和日志无主库密钥、隐藏标题或项目内容。恢复时旧授权不复活。

```bash
python3.12 -B -m unittest discover -s tests -p 'test_connect_weknora.py' -v
python3.12 -B -m unittest discover -s tests -p 'test_backend_isolation.py' -q
```

[交接](HANDOFF.md) 分开填写模拟结果、真实库结果、目录稳定性假设与剩余风险。仅模拟通过时不得宣称真实 WeKnora 已完成适配。
