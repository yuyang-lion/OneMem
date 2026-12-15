# T07　接入与采集、设备与访问

依赖 T03–T06 · [控制台方案](../CONSOLE_PLAN.md) · [规格](../MEMORY_BOOTSTRAP_SPEC.md) §0 · [交互手册](../MEMORY_BOOTSTRAP_GUIDE.md)。从 [页面](../../src/onemem_console/index.html)、[采集](../../src/onemem_console/capture.js)、[样式](../../src/onemem_console/style.css)、[管理 API](../../src/onemem_console/__init__.py) 进入。

1. 沿用「接入与采集」。绿色 SQLite 与蓝色 WeKnora 共用组件，随真实安装切换变量、标题与文字来源。未认证的远端不能从 /host 获知后端。禁止复制原型的角色切换、方案开关、虚构审批或模拟故障按钮。
2. 可信端提供手动核对短码、决定、逐句预览、选择期限、拒绝与撤销。先鉴权再查询。管理页只读和项目锁定继续生效。设备登记与在线状态分开，离线设备可撤销。分页、授权数、绝对到期时间、试读和最近应用请求分别呈现。
3. 新端只提供 HTTPS 直连与应用申请。连接已有服务不新建库、不切换本机配置、不启动采集。展示试读与配置影响，待 T08 接通。失效时清空旧预览，丢弃晚到响应。未获授权时响应中不能预载候选。用户文本按纯文本展示。
4. 对照两套原型验证 1280、768、390、360 宽度、键盘焦点与确认按钮。B2 邀请、手机审批和 B3 中继均留在离线原型。新增资源要同步桌面清单及安装包。

**验收**　I07、I10、I16、I17，U01–U10、U15、U17–U19 的 B1 行为。只读或错误身份直接调用管理动作也失败。设备离线、知识库故障和应用过期显示不同处理入口。已有采集与项目操作不回归。

```bash
python3.12 -B -m unittest discover -s tests -p 'test_console*.py' -q
python3.12 -B -m unittest discover -s tests -p 'test_desktop.py' -q
```

新增 test_console_connect.py。使用隔离临时配置验证真实控制台，勿以 [原型脚本](../../tests/bootstrap_prototype.js) 代替。按主题和视口交付 [脱敏证据](HANDOFF.md)，标明仍使用替身的按钮。
