# 开发指南

修改工作流前先阅读 README.md 和 ARCHITECTURE.md。工程名为 MotionMaker Extended Editor，README 标题采用“MotionMaker補完計劃”；历史 workspace 对象 ID 有意保持稳定。

- Production：motionmaker_extended/motionmaker_extended/；测试：motionmaker_extended/tests/。
- 使用 Maya Module；production 不保留个人绝对路径，不通过启动 sys.path 补丁安装。
- tools/run_tests.py 使用独立 mayapy 进程。在本地设置 MAYAPY 或传入 --mayapy，不提交机器专用值。
- 源码、测试与参考笔记入库；artifacts/、日志、缓存和生成的 Maya 资产仅留本地。
- Qt 测试为 offscreen；workspace host 模拟不能证明真实 Maya 重启安全，报告中须说明此限制。
- 保持 record／UUID／引用实例归属和含端点 reserved 时间语义。
- Timeline 预览不得修改场景。搬移严格验证 keys，连续插值变化只警告。不重新生成／烘焙，不做全局补丁、guard-key 框架或宽泛 Undo 抑制。
- 场景事务必须可安全回滚，避免 idle Undo 污染，关闭时解绑回调和定时器。
- 不修改 Autodesk 安装文件，不随仓库分发 Autodesk 资产或源码。
- commit 前对暂存文件运行 tools/check_repository.py、检查 git status，并运行相关回归。Release／baseline 或广泛生命周期改动需完整回归。

## Maya UI 自动化安全

- 禁止对 Maya 使用 Computer Use、synthetic mouse 或 synthetic keyboard，尤其禁止自动点击 MotionMaker hierarchy；这些操作可能触发 Maya 2027.2 native crash。
- 调查优先使用源码审计、独立 mayapy／disposable scene、cmds／OpenMaya probe 与 isolated Qt/offscreen tests。读取磁盘场景时使用独立 mayapy、`executeScriptNodes=False`、不保存，必要时事务后 Undo。
- 无法自动可靠验证的真实 UI 行为只列出 manual acceptance steps，不为追求自动验收承担 native crash 风险。
