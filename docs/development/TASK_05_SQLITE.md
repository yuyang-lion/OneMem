# T05　SQLite 单文件读取

依赖 [T04](TASK_04_BOOTSTRAP.md) · [规格](../MEMORY_BOOTSTRAP_SPEC.md) §0.4、§5 · [绿色原型](../memory-bootstrap.html#sqlite)。在 [server.py](../../src/server.py) 定位 SQLiteBackend、ProjectMemoryRead 及生命周期逻辑。参考 [旧行为回放](../../tests/bootstrap_baseline.py)，另建 test_connect_sqlite.py。

1. sqlite_source.py 在当前已验证目标上打开只读快照。先确认物理绑定，不走会建库、迁移、写回或选择另一后端的路径。只读快照内核验范围、活跃集合、替代关系与选中正文。连接与事务按请求关闭。
2. 共享库精确 global，独立项目库精确绑定 scope。排除未知归属。仅按 doc_id 或摘要读取单条无法证明未被替代。达到扫描上限不能证明完整时返回 unavailable。不要把首屏目录当候选全集。
3. 将可信端预览、批准复核与受限读取接入 T04。用临时数据库和合成数据运行，测试并发变更与过时预览。读前后比较活跃数据、归档、历史、任务和回执。

**验收**　A04–A08、A13/A14、I12。运行 T04 同组样例，加入长画像、1000 个较新私人标题、同路径替换、移走文件、空库、环和分支。缺库不建库，独立项有效可保留，目标错误不可继续。禁止实例化 WeKnora 和访问网络。

```bash
python3.12 -B -m unittest discover -s tests -p 'test_connect_sqlite.py' -v
python3.12 -B -m unittest discover -s tests -p 'test_backend_isolation.py' -q
python3.12 -B tests/bootstrap_baseline.py
```

[交接](HANDOFF.md) 记录临时库规模、扫描上限、只读证据、耗时和未测平台。将后端无关样例交 T06。
