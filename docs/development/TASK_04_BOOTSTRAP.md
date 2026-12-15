# T04　授权清单与 memory_bootstrap

依赖 [T03](TASK_03_AUTHORIZATION.md) · [规格](../MEMORY_BOOTSTRAP_SPEC.md) §3–5 · [测试](../MEMORY_BOOTSTRAP_TESTS.md) I07/I08/I12、A04–A09、A14。先写同一套合成来源契约，T05、T06 各自复用。建议新增 bootstrap.py 与 test_connect_bootstrap.py。

1. 仅在可信端从精确范围的 profile、preference、habit 取候选。预览和批准分别核验来源、正文版本、生命周期与 has_secret。偏移按解析后 body 的 Unicode 码点左闭右开，保存引用、版本、摘录摘要、键和优先级。整段保留否定和条件，拒绝敏感项，正文不执行为指令。
2. 工具仅接受可选整数 max_chars，256–1200，默认 1200。布尔、未知字段、scope 和目标参数返回 -32602，读取计数为零。持有有效授权者只可见本次授权、现行允许、版本一致且未过期的交集。
3. 对照 [规格示例](../MEMORY_BOOTSTRAP_SPEC.md) §4 输出 schema_version、status、context_revision、items 和 coverage。ref 为授权内引用。同文去重、冲突停发，优先级与 item_id 稳定排序。每条 ≤200 字，总数 ≤8，整条加入，跳过超预算项。完整工具内容序列化后 ≤8192 UTF-8 字节，缩减后重算覆盖与版本。
4. ready 要求非空且完整。合法空集为 empty。独立条目失效、冲突或超预算为 partial，可能零条。必要范围不可靠为 unavailable，零条且版本 null。认证错误独立拒绝。试读与正式调用共用处理，分开记事件，交付前复核 T03 授权。

**验收**　P1/P2 仅给 A，P3 仅给 B，P4 及隐藏标记均不出现在正文、错误、工具元数据和日志。未选 L0 段落改变也使该文档已选项暂停。测 emoji、组合字符、长转义、同键冲突、旧版替代、清单缩紧、过期与读中撤销。试读不写业务库。

```bash
python3.12 -B -m unittest discover -s tests -p 'test_connect_bootstrap.py' -v
```

[交接](HANDOFF.md) 给出两后端共用的来源契约、预览版本算法、测试数据生成器和每个状态的无敏感样例。
