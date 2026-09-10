# 验证记录

测试环境：macOS、Maya 2027、Python 3.13、PySide6 offscreen，使用本机真实 MotionMaker 与 Game Exporter 插件。测试运行于独立进程／一次性场景，不修改 Autodesk 安装文件。

## 已完成验证

- 整理后的历史 private baseline：**50/50** 独立测试脚本通过（保留的 48 项加 2 项安装／生命周期测试）；当时的 **98 个 Python 文件**通过 AST 检查，Markdown 本地链接有效。
- 2026-09-10 启动恢复修复：完整 mayapy 回归 **51/51 通过**，包含 `workspace_restore_test` 和 `startup_key_filter_test`。
- **2026-09-11 用户真实 Maya 手工验证：启动崩溃已解决，Maya 可以正常启动。** 这是实际使用反馈，不是模拟 host 测试的结论；不据此宣称下方所有布局／开关组合都已逐项验收。

本轮文档中文化未修改运行代码，沿用上述回归结果，不重复计作新一轮测试。

## 如何运行

```sh
python3 tools/run_tests.py --mayapy "<本机 mayapy 可执行文件>"
python3 tools/run_tests.py --mayapy "<本机 mayapy 可执行文件>" --match 'timeline*test.py'
python3 tools/check_repository.py
```

也可在本地设置 `MAYAPY`，不要提交机器路径。runner 将日志和 `results.json` 写入被忽略的 `artifacts/verification/`，同时检查退出码与 Python 失败标记，因为部分 mayapy 断言失败仍返回零。

repository checker 检查暂存内容，应在 git add 后、commit 前运行。测试会创建一次性场景，不要在有价值的工作场景中直接运行。

## 覆盖与边界

- 保留的 48 项回归：Generate/Selection、剪贴板、Root Guide、Bake/Jump、参考网格、exporter 归属、trails、workspace/display/dock、原生查询 Undo、Timeline 布局／搬移／Force、表格排序、zoom 限制。
- `module_install_test.py`：真实 Maya 引擎中的 Module 发现与导入；新 mayapy 子进程、空包 PYTHONPATH、不同工作目录、不插入 sys.path，并检查安装脚本可移植性和重复注册。
- `workspace_restore_test.py`：真实 Qt widget，**模拟 Maya workspace host**。覆盖插件调度参数、旧回调迁移、uiScript 不修改 host、parent 附加、关闭／缺失 control、单实例、重开不重停靠、同步回调清理、延迟销毁和幂等 restore。
- `startup_key_filter_test.py`：真实 Qt 焦点 widget 上的 Alt+G、编辑抑制、无关 QObject 属性事件及解绑；不复现 Maya 私有 WebEngine 启动过程。
- 语法／导入检查涵盖 production、tools 和 tests；Module 路径与 README 安装步骤对应。
- Jump 使用四份精简数值 fixture，不依赖旧的完整取证输出。

Maya standalone 无可用的原生 workspaceControl 指针，因此 offscreen suite 不能证明完整的主窗口停靠和重启恢复。详见[启动恢复调查](docs/research/startup-restore.md)。

## 后续版本的真实 Maya 验收清单

1. 安装 Module，重启后核对 moduleInfo 和包的 `__file__`，不改 sys.path，直接运行 README 的 Shelf 命令。
2. show 两次仍只有一个工具；停靠／浮动／移动后关闭重开，检查位置、回调和无重复窗口。
3. 保持工具打开，保存 workspace 后退出并重启，检查无需 Shelf 即恢复完整 UI；也测试非活动标签页。
4. 关闭工具后退出，重启不应自行打开，Shelf 仍可正常重开。
5. 在已有场景选择／生成 Clip，执行 Guide/Bake/Timeline Apply 与 Undo/Redo，检查表格选择和 exporter 状态。
6. 按[卸载清理](ARCHITECTURE.md#卸载清理)移除注册及保存状态，重启不应出现缺失 import 的恢复错误。

这些步骤依赖真实 Maya UI 和用户 workspace 设置；自动化通过不能替代手工验收。
