# Maya 启动 workspace 恢复崩溃调查

## 验证结果

**2026-09-11：用户已在真实 Maya 中手工确认问题解决，Maya 可以正常启动。** 此前修复后的完整 mayapy 回归为 51/51 通过。真实启动反馈与自动化结果分开记录，不代表下方每一种布局组合都已逐项验收。

## 证据与判断边界

真实 A/B 测试将问题定位到保存的 workspace 恢复：保留 Module、移除 Extended control/state 后 Maya 可正常启动；手动 import/show 也正常。恢复启用时先出现空白 control，随后崩溃。

同次调查的三份本地 Maya crash report 一致显示主线程 EXC_BAD_ACCESS，访问无效地址 0x8。关键原生调用路径为：

```text
PySide::getWrapperForQObject
QObjectWrapper::eventFilter
QCoreApplicationPrivate::sendThroughApplicationEventFilters
QObject::doSetProperty / QObjectPrivate::setParent_helper
QWebEngineUrlRequestJob
QtWebEngineCore::URLRequestCustomJobProxy::initialize
QtWebEngine message dispatch / QDialog::exec
```

仓库不保存原始报告、用户／机器标识或内存转储。

工具构造函数曾为 Alt+G 向 QApplication 安装 Python event filter。它会接收工具之外的原生 QObject 事件；PySide 必须在 Python 事件类型判断**之前**包装 watched object。保存的工具在启动时自动构建，使 WebEngine 对象进入该桥接路径，而较晚手动打开避开了这个时间窗口。

这是证据最充分的触发原因推断，也是一处已移除的具体风险。堆栈证明 application-filter/PySide/WebEngine 路径，但不能单独识别具体 Python filter 或证明唯一因果。修复后的真实启动反馈支持该方向；目前没有证据指向 animCurve、Module 路径或 workspaceControlState 数据本身损坏。

## 最小修复

- 用 `focusChanged` 将过滤器限定到当前焦点 QWidget，保留 Alt+G 的编辑／模态／路由保护。关闭时解绑过滤器和信号，非 QWidget 的原生 WebEngine 对象不再进入本工具过滤器。
- control 使用 `requiredPlugin="motionMaker"`、`checksPlugins=True`、`loadImmediately=False`，等待插件自动加载后按显示状态构建。这不保证所有启动子系统都已就绪；移除全局过滤器才是对已观察路径的直接修复。
- 新 uiScript 调用 `restore(from_ui_script=True)`，创建嵌套 MotionMaker UI 前先获取 `MQtUtil.getCurrentParent()`；显式调用使用具名 host。不跨延迟回调保留裸指针。
- 加入重入保护；restore 不创建、重新停靠或改写正在恢复的 host，不为缺失／关闭 control 构建内容。
- 显式 Shelf/show 更新旧回调和调度参数，兼容旧的无参数 `restore()`。不自动删除偏好或重置布局。
- 未添加 executeDeferred/evalDeferred 或任意等待。插件时序交给 workspaceControl 参数，而非猜测延迟。

## Autodesk 参考

[workspaceControl 文档](https://help.autodesk.com/cloudhelp/2026/ENU/Maya-Tech-Docs/CommandsPython/workspaceControl.html)说明 checksPlugins、requiredPlugin、loadImmediately 和 uiScript。本机 Autodesk Render Setup 的恢复实现也会先获取 getCurrentParent，再构建并附加 widget。仅就地阅读 Autodesk 源码，未复制入项目。

## 后续版本的真实 Maya 验收

1. 使用新 Maya 进程，确保旧模块／过滤器已退出。保留 Module，用新代码打开工具一次以注册回调／参数，并保存 workspace。
2. 保持打开、正常退出并至少重启三次，包含此前出现的启动／WebEngine 欢迎窗口；应恢复一个完整工具及布局，无崩溃。
3. 关闭工具后退出，再重启两次，应不自动打开，Shelf 可重开。非活动标签页不等于关闭。
4. 分别检查停靠、浮动、非活动标签页保存状态；重复 show/restore 不应复制 control 或改变已有布局。
5. 若有旧状态本地备份，测试旧无参数 uiScript，无需全局重置偏好；show 一次并保存即可迁移调度参数。
6. 快速关闭／重开，检查工具和创作视口 Alt+G、文本编辑／Graph Editor，以及 Generate、Guide/Bake、Timeline Apply 和 Undo。
7. 若复发，保留新的本地原生报告，记录上次开关状态、内容是否构建，以及是否仍为 filter/WebEngine 路径；不要公开含隐私的原始报告。

`workspace_restore_test.py` 使用模拟 host；`startup_key_filter_test.py` 使用真实 Qt 按键／属性事件，但不复现 Maya 私有 WebEngine 启动实现。这两者不能替代上述真实 UI 验收。
