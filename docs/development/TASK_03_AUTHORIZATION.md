# T03　应用授权、所有者管理与受限入口

依赖 [T02](TASK_02_PAIRING.md) · [规格](../MEMORY_BOOTSTRAP_SPEC.md) §0.2、§2.3、§3–4 · [测试](../MEMORY_BOOTSTRAP_TESTS.md) I02、I06–I07、I10–I13、I16。分两次小改动，先策略与命令，再接 [server.py](../../src/server.py) 和 [本机 API](../../src/onemem_console/__init__.py)。

1. grants.py 仅受理有效设备对单个 app_instance_id 申请 bootstrap.read。实现 POST /grants 与 /grants/exchange，校验设备与专属 claim_code。管理员决定绑定目标、主体、非空条目、清单版本、预览版本和 1/24 小时期限。清单提供者先注入替身，正式不可用时拒绝批准。
2. owner.py 在可信本机提供查询短码、预览、批准/拒绝、列设备与应用、撤销及最小事件查询。无图形环境也可完成。只读、本机无所有者权限或项目锁定时拒绝越权管理。devices.list 每页最多 30，离线登记仍在。仅返回管理范围内的摘要。
3. 批准起算，授权不得超过设备截止。续期拒绝保留原有效授权，批准原子替换。按应用和设备撤销必须在一个事务中处理版本、未完成请求与受影响项数。重复 request_id 返回原结果，过时预览 409。响应前检查版本。
4. policy.py 分开旧 MCP、受限 MCP、设备控制、所有者权限。新路径默认关闭，公开入口不能暴露匿名旧服务。MCPHTTPHandler 建立请求级身份，handle_rpc 与 _handle_rpc 的发现和调用使用同一白名单。只授权 memory_bootstrap，缺 T04 时不得调用旧画像代替。拒绝未知、批量、跨用途凭据及客户端自报身份。

**验收**　A01–A03、A13。设备不能访问 MCP，应用不能批准自己，旧凭据不换新权限。A、B 同名不同实例不得互领。D1 离线撤销仍生效，D2 不受影响。暂停在响应发送前撤销，恢复处理时不得交付。运行旧入口兼容性用例。

```bash
python3.12 -B -m unittest discover -s tests -p 'test_connect_auth*.py' -v
```

[交接](HANDOFF.md) 列出认证矩阵、未接通的清单来源和真实管理会话状态。下一批使用合成清单，不开放生产接入。
