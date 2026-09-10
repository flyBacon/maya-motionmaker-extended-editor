# 研究笔记

这里只保留仍能解释当前实现的结论，替代逐日调查日志；不是另一套安装说明或产品规范。

- [启动恢复崩溃](startup-restore.md)：原生崩溃证据、事件过滤范围修复与真实 Maya 验证。
- [Root Motion 与参考空间](root-motion.md)：为何用 Generator Visualization 提取地面 root，以及 canonical 动画与静态参考网格为何分开。
- [Jump 证据](jump.md)：原生垂直信号的限制，以及受支持的腾空阶段分析。
- [Timeline 保真与 Undo](timeline.md)：为何严格验证 keys，而将自动插值变化作为警告。

源码探针在 `experiments/`，按用途命名。使用本机 mayapy 和一次性场景运行。除特意精简并入库的四份 Jump fixture 外，探针输出不是 production 依赖。
