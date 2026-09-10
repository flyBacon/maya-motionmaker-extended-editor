# 第三方依赖与许可边界

仓库分发项目自有 Python、文档、项目 UI 截图及精简回归数值。审计未发现附带的 Autodesk Python 包、模型、icon、神经网络权重、插件二进制或参考网格。

运行时导入 Maya、PySide6、shiboken6 和本机 Autodesk MotionMaker Python 接口，依赖仍按各自许可由用户的 Maya 安装提供。MIT 只覆盖本项目代码，不授予 Autodesk 软件或资产的使用权。MotionMaker 私有接口可能随 Maya 版本改变。

四份 Jump CSV 是用于测试项目分析代码的精简诊断测量（时间、地面／躯干高度、helper 高度），不含骨架、模型、蒙皮、神经网络权重或可运行 Maya 场景。可在获许可的安装环境中用探针重现。

历史场景及含资产的原始输出不入库。不要提交生成的 .ma/.mb/.fbx、第三方源码转储、复制的 icon 或二进制。本说明是源码／依赖审计记录，不是第三方许可条款的法律认证。
