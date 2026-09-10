# 架构 — MotionMaker Extended Editor

## 运行边界

`motionmaker_extended/motionmaker_extended/` 是 production Python 包，使用本机安装的 Maya、PySide6 和 MotionMaker，不随项目分发这些依赖。集成采用组合与实例级适配，不做全局 monkey patch，也不修改 Autodesk 文件。

保留现有包目录，避免无必要的源码和测试迁移。实现版本 0.16.1 用于记录开发沿革，不代表已发布正式 Release。

## Maya Module 与安装

仓库根目录的 `MotionMakerExtendedEditor.mod` 通过相对路径指向包的父目录，并用 `scripts: .` 暴露 Python 包。这是 Maya Module，不是 pip 包，不需要启动时修改 `sys.path`。

推荐在仓库根目录运行 `tools/install_module.py --modules-dir "<Maya 用户 modules 目录>"`。脚本生成指回 checkout 的注册文件，尽可能使用相对路径；遇到不同的已有注册会拒绝覆盖。macOS 常用目录为 `~/Library/Preferences/Autodesk/maya/modules/`。

开发 checkout 也可以直接加入 `MAYA_MODULE_PATH`，保留变量中已有目录，重启后由 Maya 读取仓库自带 `.mod`。两种安装方法选一种即可。不要只把仓库自带 `.mod` 复制到别处，它的相对路径依赖所在位置。仓库搬迁后应移除旧注册并重新运行安装脚本。

在 Maya 的 Python Script Editor 中检查搜索路径和实际加载位置：

```python
import os
import maya.cmds as cmds
import motionmaker_extended
print(os.environ.get("MAYA_MODULE_PATH", "").split(os.pathsep))
print(cmds.moduleInfo(moduleName="MotionMakerExtendedEditor", path=True))
print(motionmaker_extended.__file__)
```

## UI 与 workspace 恢复

`launcher.py` 管理单实例，保留历史 ID `MoMaEditorCompletionProjectWorkspaceControl`。`show()` 创建 retained workspaceControl，或重用已有窗口。首次打开停靠在右侧，之后优先保留已保存位置；没有已有实例时，`show(dockable=False)` 可打开独立窗口。关闭按钮和 `motionmaker_extended.close()` 均可关闭工具。

保存的 `uiScript` 调用 `restore(from_ui_script=True)`。`requiredPlugin="motionMaker"` 和显式加载检查确保插件可用；`checksPlugins=True` 等待插件自动加载完成，`loadImmediately=False` 在显示时构建内容。restore 在创建嵌套 UI 前取得 `MQtUtil.getCurrentParent()`，再将 Qt widget 附加到现有 host，不新建或重新停靠第二个 control。

restore 有重入保护，不改写正在恢复的 host，不为缺失或已关闭的 control 构建内容。显式 show 会更新旧回调和调度参数；旧的无参数 `restore()` 仍兼容。不通过延迟回调传递裸指针，也不添加猜测性的延迟。Alt+G 仅在当前焦点 QWidget 上安装事件过滤器，通过 `focusChanged` 切换目标，不使用 QApplication 全局 Python event filter。

closeCommand 同步停掉定时器、场景回调和事件过滤器，释放 widget，保留 control 交给 Maya 管理。延迟到达的 destroyed 信号只清除属于该 widget 的单实例引用。Module 必须在 Maya 启动时可导入；布局保存由 Maya 的 workspace 设置决定。旧状态可通过新版 show 打开一次后保存来迁移，无需清空全部偏好设置。

2026-09-11，用户已在真实 Maya 中确认启动崩溃解决、能够正常启动。自动化 workspace host 仍是模拟实现，不能代替所有真实重启场景。见[启动恢复调查](docs/research/startup-restore.md)。

`editor.py` 嵌入已安装 MotionMaker Editor 的子类及 `clip_ui.ClipManagerWidget`。`multigenerator.py` 只适配本实例的 tree/model/delegate；独立打开的原版 Editor 不归本工具管理。

## 服务划分

| 模块 | 职责 |
|---|---|
| `clip_manager`, `introspection` | Clip 记录、UUID 解析、含端点时间范围、场景元数据、原生 Generate/Selection |
| `clip_ui` | 表格、控件、按 record 绑定的显示和场景回调 |
| `generator_management`, `path_management`, `path_authoring` | 安全创建／删除 Generator 和 Path，原生创作通道 |
| `pose_keys` | 限定范围的姿势复制粘贴、放置、初始姿势恢复 |
| `root_guide`, `root_motion`, `jump_root` | 整合式可编辑 Guide、canonical 烘焙、验证与有限 Jump 分析 |
| `character_export`, `reference_mesh`, `export_organization` | 引用实例身份、production 拓扑、静态参考网格和导出组织 |
| `game_exporter` | 严格的托管条目归属、指纹、选择、删除标记与同步 |
| `motion_trails`, `workspace_mode`, `viewport_display`, `viewport_focus` | 托管可视化、显示／workspace 状态和键盘焦点 |
| `timeline_layout`, `timeline_relocation`, `timeline_ui` | 纯内存方案、事务搬移、CPU Qt 画布 |
| `undo_safety` | 原生查询／初始化 Undo 行为的局部同步保护 |
| `take_manager`, `take_ui` | 旧导入路径兼容层 |

## 身份与时间

Clip 身份由 `record_id` 决定，名字只用于显示。Generator/Action 关联使用 UUID；Character 身份包含引用实例信息，因为不同实例可能共享资产 UUID。

场景 FPS 为 C 时，Output 为 `[Start, End]`，Pre 为 `[Start-C, Start-1]`，Post 为 `[End+1, End+C]`，Reserved 为 `[Start-C, End+C]`，均包含端点。同 Character 的 reserved range 不可重叠；first-fit 从 reserved frame 1 开始。不同 Character 可以时间重叠，但若共用动画 Path 且归属区间重叠，仍会因归属不明确而拒绝。

## Timeline 交互与事务

画布使用 CPU `QAbstractScrollArea/QPainter`，仅编辑内存方案，包括新建、删除、改名，不包含搬 key 逻辑。`timeline_layout` 不依赖 Maya/Qt。支持 Ctrl/Cmd 多选、拖动、reserved 边缘吸附和 Compact，保持时长不变。Shift 拖动临时跳过边缘吸附，Ctrl/Cmd 配合滚轮／触控板缩放，F 框选当前选择。Zoom、Fit All 和 F 共用 0.4–4.0 px/frame 限制，到边界后继续缩放不再调整视图；长布局仍可水平滚动。

所有 Clip 常驻显示 Pre/Post；选中为青色强调，改动为金色／斜线纹理，拖回原位会恢复。双击进入改名；Duration 只控制之后新增片段的默认时长。Cancel 不修改场景，Apply 才提交。

Apply 阶段：

1. 重新读取并验证 records、FPS、元数据、托管归属、连接与目标范围。拒绝过期方案、归属不明、元数据损坏、锁定／引用／复杂驱动／动画层数据。
2. 快照受影响曲线和元数据。目标游离 keys 只有经用户明确确认才可清理；Force 不会把 managed 数据变成可丢弃数据。
3. 清除获准覆盖的 keys，将所有待搬源区间移入同一原生 animCurve 上互不相交的临时时间段。先腾空所有源，再放到最终位置，支持任意交换；不复制 rig、不重新提取或烘焙、不导出 FBX。
4. 严格检查 key 数量、时间、值、切线类型、固定角度、权重／锁定、breakdown、infinity 和 UUID。自动计算的切线角度不作为存储不变量。在实际 prepared key 时间检查 canonical 世界姿势，以及 root/joint UUID 和父子拓扑。
5. 只在同一 Clip/curve 的实际 owned keys 之间采样。帧间插值变化仅警告；空 Pre/Post 尾段、gap 和外推不采样。不插 guard keys、不把 auto 转 fixed、不放宽容差。
6. 提交 Clip/Guide/prepared/Action 元数据，尽量保留有意义的 Ready/Modified/Stale 状态。保留旧 exporter 指纹，使改动条目成为 Out of Sync，之后由用户同步；非托管行不变。再次验证最终记录和元数据。
7. 关闭一个命名 Undo chunk。失败时只撤销本事务并验证恢复；Undo 基础设施缺失或损坏是硬错误。

| 数据 | 搬移归属区间 |
|---|---|
| Source generated joints、Generator Visualization TR | Reserved Pre–Post |
| Path transform/shape 直接动画通道，含已有非 keyable 动画 | Reserved Pre–Post |
| Holistic Guide tx/ty/tz/ry segment | Output Start–End |
| Canonical export root、已验证 production joint TRS | Prepared Start–End |
| Active Windows／完整 Jump tag runs | 仅能唯一归属的区间；歧义数据保留并警告 |

Source/Path 的 key 归属由节点身份和 Clip 时间范围判断，不能追溯每个 key 的作者。删除沿用既有策略：移除 record/Guide segment，保留 source/canonical keys 和 exporter 删除标记，旧 canonical prepared 归属仍受保护。手工 trails、mesh/skin/bind 数据及无关节点不参与搬移。

## 表格与 Undo 生命周期

表格排序状态只属于窗口：`timeline / name_asc / name_desc`。默认 Start 升序；点击 Name 依次为名字升序、降序、时间顺序。同名始终以 Start 升序为次级排序。整行及绑定控件一起移动；按 record 保留选择和状态，排序保护避免触发 Maya selection 或 workspace 写入，刷新保留排序模式。

可能污染 Undo 的原生只读查询使用局部保护；visibility 相同则不重复写入。不可跨 UI 事件循环、用户创作或事务关闭 Undo。关闭工具时同步解绑场景回调和定时器。

## 卸载清理

关闭工具，删除注册脚本生成的 `.mod`，或从 `MAYA_MODULE_PATH` 移除 checkout；可同时删除 Shelf 按钮。若保存的 control 还会调用旧 uiScript，在卸载重启前执行：

```python
import maya.cmds as cmds
name = "MoMaEditorCompletionProjectWorkspaceControl"
if cmds.workspaceControl(name, exists=True):
    cmds.deleteUI(name)
if cmds.workspaceControlState(name, exists=True):
    cmds.workspaceControlState(name, remove=True)
```

之后重启 Maya。卸载不删除场景动画和 Extended 元数据。

## 研究与依赖

`experiments/` 保存需主动运行的一次性场景探针，不在启动时导入。四份精简 CSV 保留 Jump 阶段回归数据，其余可重现输出忽略入库。参见[研究笔记](docs/research/README.md)、[整理审计](docs/PROJECT_AUDIT.md)、[第三方边界](THIRD_PARTY.md)。
