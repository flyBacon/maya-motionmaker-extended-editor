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
| `generator_management`, `path_management`, `path_authoring` | 安全创建／删除 Generator 和 Path，原生创作及区间镜像 |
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

表格排序状态只属于窗口：`timeline / name_asc / name_desc`。默认 Start 升序；点击 Name 依次为名字升序、降序、时间顺序。同名始终以 Start 升序为次级排序。整行及绑定控件一起移动；按 record 保留选择和状态，排序保护避免触发 Maya selection 或 workspace 写入，刷新保留排序模式。刷新前另外记录 viewport 顶部的 `record_id` 与其相对顶部的像素偏移，rebuild 后按同一逻辑 record 恢复；若该 record 已删除，则优先使用原可见顺序中的下一条 surviving record。这样排序、Duplicate、Delete 与普通状态刷新不会把长表格跳回顶部，也不会用 `scrollTo(primary)` 改变用户正在看的区域。

表格的 Authoring selection 与 Export checkbox 是两套独立状态。Export checkbox 继续保存到 scene metadata 并只供 Game Exporter 使用；Authoring selection 仅保存在 `ClipManagerWidget` 的 `record_id` 集合中，关闭或换 scene 即丢弃。普通点击、Cmd/Ctrl toggle、Shift 连选沿用 Qt ExtendedSelection；跨 Character 点击会先清空旧集合。最后明确点击且仍被选中的 record 是 primary，继续驱动 Path、playback、Time Slider、Clipboard 与 Generate；其它选中 record 只参与明确支持的批操作。delegate 用强蓝显示 primary、较弱蓝显示 secondary，排序和 refresh 只重新投影这些 record identities。

`Rebase Root at Clip Start` 也投影 Authoring selection：单选保持普通二态；多选使用 Qt 原生 tri-state，全开／全关／mixed 分别显示 Checked／Unchecked／PartiallyChecked。PartiallyChecked 只表示 records 不一致；点击 mixed 或 unchecked 会通过现有 `ClipManager.set_rebase_start_root()` 将整组选为 On，点击 checked 则整组 Off。多条写入由 `authoring_batch` 包成一个 Undo，Export checkbox 不参与。

Duplicate、Mirror Path、Delete、Clear Clip Keys、Extract 与 Bake 支持同 Character 原子批处理。Duplicate 先用只读的临时 records 模型规划全部 first-fit ranges，再开始复制；其它操作先检查全组选项的基本前置条件。`authoring_batch.run_records()` 只保存稳定的可见顺序 `record_id`，每轮重新从 manager 取 record，再调用与单条按钮相同的 service；Generator、Path、Guide、canonical 与时间范围全部由该 service 按当前 record 自行解析。协调层只提供进度显示及一个外层命名 Undo chunk，任一项异常会撤销整个 chunk 并 reload metadata，不做 partial success。多选时整个 Clipboard 行禁用；回到单选后恢复原有动态规则。Generate Clip、Generate Selection、Simplify 与 rebase checkbox 仍只使用 primary/current Clip。

Root Motion Bake 的 canonical joint/curve 身份保持稳定。已有 canonical rig 时，完整 shadow 只负责构建与数值验证，不再复制其它 Clips 的历史 animation；最终提交只清除当前 record 的现／旧 prepared range，再把这一段 keys 合并到原 canonical curves。shadow 的创建、逐帧 keys 和删除处于一个同步、无 UI 事件穿越的 `stateWithoutFlush` scope，不进入 Maya Undo；canonical range、bind metadata 与 prepared entries 的提交仍在原命名 Undo chunk 中，因此 single/batch 的真实修改仍是一次 Undo，失败仍由内外事务完整恢复。这样避免为 batch 中每条 Clip 在 Undo stack 保留一套 57-node shadow 和整条累计 canonical animation。

重复点击 Bake 时，只有 `preparation_state == Ready` 还不够跳过。服务会重新按 production DAG ancestry 解析 canonical joints，并在当前 Clip 每个 keyed frame 对 source/canonical 世界姿势、Guide root、拓扑、visibility 与 Animation Export Set 成员做原有严格验证；全部通过才作为无写入 no-op 返回。source 或 canonical 被手工改坏、Guide/range/fingerprint 变旧、set 或 topology 损坏都会进入普通 shadow rebuild。验证 no-op 不制造 Undo item；有实际 canonical 写入的 Bake 仍保留一个 logical Undo/Redo。

Guide/Prep fingerprint 使用版本化的语义 signature。schema 2 记录 key time/value、Clip范围内有效的 tangent side type/angle/weight、curve weighted/infinity；数值正规化只消除 Maya native/.ma round-trip 的 double 尾差。首 key incoming与末 key outgoing指向Clip范围之外，不影响任何Bake sample，且Maya实测会在`.ma` reopen把这类outward weighted handle从`8.0`重建为`0.0`，因此range-scoped signature明确忽略这两侧。内部Auto派生tangent、Fixed authored tangent、weighted handle与Step仍参与，有意义的范围内曲线形状修改仍会Stale。旧scene的exact-float hash仍直接兼容；若旧hash只因不可逆的ULP尾差失配，Prep会只读核对canonical root在全部keyed frame的矩阵、key coverage与rebase结果，严格通过才保留Ready，且查询不改变currentTime。canonical live数据在Bake Ready fast path中继续执行完整world-pose验证。

MotionMaker 的 `generation_range` 是 Generator 最近一次生成状态的诊断值，不是 per-Clip ownership ledger，也可能指向另一条较晚生成的 Clip。Root Motion Extract 仍严格要求当前 Clip output 每一帧都有 Visualization tx/ty/tz/ry key 且世界矩阵有限；这些具体 keys 通过后，`generation_range` 不覆盖当前 Clip只产生 warning，不能覆盖或否定具体动画证据。

Stock MotionMaker 与 Extended controls 之间的垂直 splitter 使用 `QSplitter.saveState()` 保存到 `QSettings("MotionMakerExtended", "EditorLayout")` 的 `mainVerticalSplitterState`。构造窗口时在连接拖动信号前恢复，`splitterMoved` 时立即写入；缺失、空白或无法由 Qt 恢复的旧值会退回原有 `[560, 260]` 默认布局。该设置只属于本机 UI，不写场景，也不调用 Maya 命令或进入 Undo。

`ui_style.py` 集中维护 action button 的低饱和 semantic colors 与 normal／hover／pressed／disabled 状态。CLIPS 使用 muted blue，Add 为稍亮的 primary；Generate 使用 teal 主次；Clipboard 的 Copy/Paste 分别使用暗 ochre／muted green，并为 Smart 操作提供更高明度；Extract/Bake 使用 muted blue-violet；删除／清 key 共用 grey-red。样式不设置 padding、字体、尺寸或布局。Simplify、Export、Timeline、Duration、dropdown、trail checkbox、Maintenance 与 MODE 保持 Maya neutral/default 外观。CLIPS 与 GENERATE 行各自在 destructive button 前使用 expanding stretch，使 Delete／Clear 随窗口宽度贴右。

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

## 当前 Clip 的 Time Slider 标记

`clip_highlight.py` 使用 Maya API 2.0 的 `MTimeSliderCustomDrawManager` 在原生 Time Slider 上绘制青色半透明范围及边界。仅 ANIMATION MODE 的当前 Clip 显示 Start–End，playback 仍由原有 focus 逻辑设为 Pre–Post。切换／清空选择、进入 ROOT MOTION MODE、场景切换与关闭时更新或注销本工具的 draw context，不改 Maya 的原有颜色或其他工具的绘图。

这是纯 presentation API，不设置 `playbackOptions(selectionVisible/selectionStartTime/selectionEndTime)`，不创建 bookmark 节点，不注册绘图编辑回调，也不进入 Undo。Generate Selection 继续只读取用户原生显式 inclusive selection。不存在绘图 API 时只提示不可用，不退回伪造 selection 的方案。批处理 Maya 拒绝注册 custom draw，因此 offscreen 测试使用真实 primitive 和模拟绘图 host，实际外观及 Shift 拖动需在 Maya UI 验收。

参考：[Maya 2027 Python 绘图 API](https://help.autodesk.com/cloudhelp/2027/ENU/MAYA-API-REF/py_ref/class_open_maya_u_i_1_1_m_time_slider_custom_draw_manager.html)。本机 shipped MotionMaker 与 Extended 的选区读取均使用 playbackOptions 的 inclusive selection；原生 bookmark 实现则创建场景节点，不适合这里的临时显示需求。

## Duplicate Clip

主表格按钮为 `Add Clip / Duration / Duplicate Clip / Mirror Path / Delete Clip`。`clip_duplicate.py` 复制当前 record 的 Generator、Action、duration，调用与 Add 相同的 Character reserved first-fit 分配器；通常接在后方，有足够空隙时也会复用空隙。新 record 使用独立 UUID 和唯一 `_Copy` 名称，不改变 Duration 默认值。

只读取当前连接 Path transform/shape 上直接相连的时间 animCurve，包含已有动画的 non-keyable 通道；沿用既有通道与复杂连接检查。只复制源 Pre–Post 中的实际 keys；目标范围有任何 Path keys，或共用 Path 的 managed 归属重叠时，明确拒绝，不提供 Force。空源区段不制造 keys。

Path 复制使用原生 copyKey/pasteKey 的 API clipboard，不占用普通动画 clipboard。粘贴按请求区间起点对齐；原生 paste 若把复制端点切线变 fixed，只恢复其原始类型，不使用 guard keys、重采样或 rebake。检查复制 key 数据，失败时回滚并核对快照。

weighted animCurve 会按新区间之外的邻接关系重算首个实际 copied key 的 `inWeight` 与末个实际 copied key 的 `outWeight`。这两个 tangent side 朝向 Duplicate 不拥有的区间外侧，不作为 hard invariant；若只有一个 copied key，则两侧 weight 都在 ownership 外。首 key 的 `outWeight`、末 key 的 `inWeight`、所有 interior weights，以及 key count/time/value、切线类型、fixed angles、locks、breakdown、全曲线 weighted/infinity/UUID、原区间外 keys 仍严格验证。此规则只属于 Duplicate verifier，不放宽 Timeline relocation 或通用曲线比较。

Duplicate 在最终 paste 前会先用一次可撤销的 native paste 探测真实 neighbour topology。只有目标范围外最近的 key 落在同一 Path 的现有 managed reserved range、保护侧属于 `auto/clamped/plateau`，并且探测确认该侧会变化时，才冻结这一侧的当前几何：左侧 previous key 保护 incoming，右侧 next key 保护 outgoing。实现临时解除 tangent lock，将该单侧以当前 angle（weighted curve 还包括 weight）写成 Fixed，再恢复原 lock；另一侧 type/angle/weight 和 `weightLock` 必须保持。若 Maya 无法只冻结这一侧，操作 hard fail。未变化的 Auto、已有 Fixed、unmanaged neighbour 都不修改。

探测 paste 会立刻只删除预检为空的目标区间 keys，并要求曲线完整恢复，之后才 materialize 和执行最终 native paste。最终仍运行原来的严格 key/curve verifier；除上一段已经定义的 copied-endpoint outward weight 外，允许的持久差异只有上述明确的 managed-side Auto→Fixed。旧版“把目标前一个 key 设成 Step”的通用提示已移除，因为 outgoing Step 并不能隔离同一 key 的 incoming Auto。无法安全保护时错误会直接指出 curve、frame 与 incoming/outgoing side。

Path 验证成功后，Duplicate 还会通过 `pose_keys.copy_poses(..., current_time=source.start)` 与 `smart_paste(..., current_time=duplicate.start)` 复用 Clipboard 行的 authoritative Smart Copy／Smart Paste 服务。复制范围恰为 source Pre–Start inclusive，并以 Back anchor 放到 duplicate Pre–Start；30 fps 为 31 poses。MotionMaker 原生 paste 不采用显式 `sf/ef` target，只按 Maya currentTime 对齐，所以共享 paste service 在其命名 Undo chunk 内临时设置 destination Start，并在返回前恢复用户 currentTime。Batch 每轮严格按 source_i copy 后立刻 paste 到 duplicate_i，不跨 iteration 暂存 mutable native clipboard。

除上述 Pre–Start pose history 外，Clip output 的 source joints、Visualization、Guide、canonical、Jump、Prep、exporter mapping、trails 都不复制。成功后刷新并选中新 record；普通选择逻辑对时间／视图／现有 trail 的调整也包含在同一个命名 Undo chunk。Undo/Redo 覆盖新 record、Path keys 与 pose history；新的 Clip 等待用户自行 Generate/Extract/Bake。

## Delete Clip 轻量清理

主表格的 Delete Clip 由 `clip_delete.delete_clip()` 作为单条 authoritative service 执行。它是 condition-aware 的 orchestration，不复刻各 subsystem 的业务逻辑：始终调用现有 `pose_keys.delete_clip_keys()` 清理 source Character reserved Pre–Post keys，再清理当前 Path transform／shape 上同一范围的 direct animCurve keys；随后删除 Clip record。

Extract 状态以 holistic Guide metadata 中是否存在该 `record_id` 的 segment 为持久化依据。没有 segment 时，Delete 完全不进入 Guide 或 canonical 路径；存在 segment 时调用既有 `root_guide.delete_for_record()`。Bake 状态以 canonical root 的 prepared-range metadata entry 为持久化依据；只有命中该 entry 时才枚举这一套 canonical hierarchy，并调用 canonical range helper 清除 Start–End baked keys 与 entry。未 Extract／未 Bake 的日常 Delete 因此不会扫描 Guide curves、56-joint canonical rig 或运行 Bake/Timeline 的 topology、world-pose、curve-fidelity validators。

Path cleanup 只检查 reserved range 外 key 的 time/value 保持不变，并确认目标范围已为空；Maya 因删除 weighted／非 Step 邻接区段而自然重算的 outward tangent metadata 不属于 hard invariant。服务不删除 Character、Generator、Path Locator、holistic Guide、canonical rig／joint hierarchy。Visualization 没有可靠 per-Clip persisted state 与独立的便宜 cleanup service；Action Window／tag ownership 可能歧义，因此这两类不在 Delete 中进行 scene-wide inference。Exporter mapping 延续既有 tombstone policy，之后由 Sync Selected 清理。

single Delete 将上述调用和 metadata 删除包在一个命名 Undo 中；任一步失败都撤回同一 chunk。batch 逐条调用同一个 single service，由外层 batch transaction 提供一个 Undo 与整批 rollback。Timeline Manager preview Delete 仍沿用自身 Apply policy。

## Path Mirror

AUTHORING 控件分为 `CLIPS` 与 `GENERATE` 两行。Mirror Path 位于 Duplicate Clip 后，轴选择只保存当前 UI 选择；按钮才执行场景操作。Z 镜像以 world Z 轴为基准，对当前 Clip Pre–Post 内已有 `translateX` keys 乘 `-1`；X 镜像同理处理 `translateZ`。MotionMaker shape 的 `orientation` 是相对 Path direction 的有符号 offset，反射会翻转手性，因此两种轴都对区间内已有 orientation keys 乘 `-1`。`alignment`、`speedRamp` 和其它无方向 scalar attrs 不变，缺少的 key 不创建。

实现使用 Maya 原生 `scaleKey(valueScale=-1, valuePivot=0)`，只接受直接、唯一、可写且由 Maya time 驱动的 animCurve。执行前检查同一 Path 没有其它 managed Clip 的 reserved ownership 重叠；执行后验证全曲线 key count/time、目标 values、tangent type/weight/lock、weighted/infinity/UUID，以及范围外完整 key snapshot。Fixed tangent angle 随 value reflection 反号。所有目标 channel 位于一个命名 Undo chunk；失败时 Undo 并核对快照。该操作不修改 Clip、Guide、canonical、Prep 或 exporter metadata，也不切换当前 Clip。
