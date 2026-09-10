# 项目整理审计

## 范围与备份

整理开始时目录尚不是 Git 仓库。删除前已在 checkout 外创建完整归档，并用 SHA-256 核对全部 **502 个文件内容**。备份仅供本地恢复，不进入 Git 历史。

## 保留与清理决定

| 内容 | 处理与原因 |
|---|---|
| Production Python 包 | 保留原目录和服务边界，不重写业务逻辑 |
| 48 个回归脚本与共享 fixture | 全部保留，新增 Module 和 workspace 恢复契约测试 |
| Root／Jump／reference-space／Undo／native probes | 源码集中到 experiments，便于未来 Maya 版本变化时调查 |
| Timeline boundary probe | 从 tests 移到 experiments，保留未采用切线方案的证据 |
| 191 份旧日志、5 份 results.json、169 个编译缓存 | 从源码目录移除；可重现且常含本地诊断，完整原件在备份中 |
| 26 个生成的取证输出文件 | 移除原始报告和重复输出，保留 Jump 回归所需的四份精简 CSV |
| work/ 探针与生成的 .ma | 删除已备份重复内容；Generator／selection／overlap 已由维护中的测试和笔记覆盖 |
| outputs/ 初期调查 | 用当前架构和研究结论替代 |
| 冗长的历史 README／ARCHITECTURE／VERIFICATION 与原型报告 | 合并为当前可移植说明，避免过时指令冲突；旧原件可从备份恢复 |
| 项目 Timeline 截图 | 保留；没有附带分发 Autodesk icon 或模型 |

## 高层结构

```text
MotionMakerExtendedEditor.mod
README.md / ARCHITECTURE.md / VERIFICATION.md / AGENTS.md
LICENSE / THIRD_PARTY.md / .gitignore
motionmaker_extended/
  motionmaker_extended/     production Python 包
  tests/                   回归与精简 fixture
experiments/               手动运行的研究源码
docs/
  research/                长期有效的研究结论
  PROJECT_AUDIT.md
  clip_timeline_manager.png
tools/                     安装、测试、暂存内容检查
artifacts/                 本地生成的验证输出，不入库
```

没有为了目录形式迁移到 src 布局。Module 的 scripts 配置暴露现有包；本地注册脚本让 Maya 找到 checkout，无需 production sys.path 修改。

## 隐私与许可

旧文档和 work 探针中的个人 checkout／安装路径随已备份材料清除。保留源码、配置和文档使用相对路径、调用者选择的路径或环境变量。暂存检查器不输出凭据值；生成日志、缓存、场景不暂存入库。

审计未发现随仓库分发的 Autodesk 源码包、模型、网格、icon 集、神经网络权重或二进制依赖。运行时依赖用户已授权的 Maya 环境。MIT 仅适用于项目自有内容，见 [THIRD_PARTY.md](../THIRD_PARTY.md)。Jump 数值 fixture 不包含 rig 或资产。

## 行为变更范围

整理时正式工程名为 MotionMaker Extended Editor；历史 workspace 对象 ID 保持不变。retained control 使用 uiScript/closeCommand 重建内容，重开保留布局而不强制重新停靠。场景／动画归属与事务语义不变。后续启动恢复修复见[调查记录](research/startup-restore.md)。
