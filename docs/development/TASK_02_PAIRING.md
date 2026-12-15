# T02　短码配对与单次兑换

依赖 [T01](TASK_01_DEVICE.md) · [规格](../MEMORY_BOOTSTRAP_SPEC.md) §2.1–2.3 · [测试](../MEMORY_BOOTSTRAP_TESTS.md) I01–I05。建议新增 pairing.py、control.py 与 test_connect_pairing.py。复用 T01 的变更边界。

1. 在独立控制模块实现 `/memory-connect/v1` 下的 GET /host、POST /pairings、POST /pairings/exchange、POST /requests/cancel。先以内存传输或本机测试适配器验证。主机发现不出库信息。标签最多 64 字符，目标不匹配时终止。
2. 生成 8 位无歧义短码分两组、独立私有兑换码至少 32 个随机字节。服务端保存短码的密钥摘要与兑换码摘要。短码仅供已认证所有者核对，不能兑换或自批。以接口注入可信所有者，默认拒绝，T03 再接真实本机入口。
3. 请求 pending → approved → consumed，pending 可拒绝，未兑现可取消或过期。有效期 600 秒、建议间隔 5 秒，按来源和请求限流。重发先取消旧请求。轮询中 202，超频 429 并带 Retry-After，错误按 §2.3。响应禁止缓存。
4. 消费在锁内复查目标、状态、期限并原子创建零权限设备。处理重启、响应丢失与取消竞态。已消费不重发明文，孤立设备可撤销。只输出安全错误码和请求标识。

**验收**　受控时钟分别测第 599 和 600 秒，后者 410。两个进程并发兑换只有一次成功。短码独用、错误发起方、拒绝、过期、重发和重复消费均不得产生新登记。设备身份读不到工具或正文。客户端证书和地址变更由 T08 复测。

```bash
python3.12 -B -m unittest discover -s tests -p 'test_connect_pairing.py' -v
```

[交接](HANDOFF.md) 只留脱敏状态转换与响应断言，列出 T03 所需的所有者与撤销接口。新路径继续默认关闭。
