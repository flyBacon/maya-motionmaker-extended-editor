# 验证记录

测试环境：macOS、Maya 2027、Python 3.13、PySide6 offscreen，使用本机真实 MotionMaker 与 Game Exporter 插件。测试运行于独立进程／一次性场景，不修改 Autodesk 安装文件。

## 已完成验证

- 整理后的历史 private baseline：**50/50** 独立测试脚本通过（保留的 48 项加 2 项安装／生命周期测试）；当时的 **98 个 Python 文件**通过 AST 检查，Markdown 本地链接有效。
- 2026-09-10 启动恢复修复：完整 mayapy 回归 **51/51 通过**，包含 `workspace_restore_test` 和 `startup_key_filter_test`。
- **2026-09-11 用户真实 Maya 手工验证：启动崩溃已解决，Maya 可以正常启动。** 这是实际使用反馈，不是模拟 host 测试的结论；不据此宣称下方所有布局／开关组合都已逐项验收。
- 2026-09-14 使用只读 `Test.ma`、独立 mayapy、`executeScriptNodes=False` 完成 Batch Root Motion 内存 forensic。旧实现 5 Clips 两轮 Bake 的 RSS 为约 `991 → 2579 → 5708 MB`，耗时 `12.67 / 15.62 s`；range-local commit、transient shadow 排除 Undo 和 verified Ready no-op 后为约 `991 → 1223 → 1224 MB`，耗时 `10.47 / 1.73 s`。33 条有效 production Clips 的完整 `Extract → Bake → Extract → Bake` 为 `988 → 1032 → 2548 → 2596 → 2598 MB`，耗时 `2.82 / 70.59 / 3.38 / 11.79 s`；第二轮 animCurve、node、canonical key 与 orphan 数量不变。
- 上述 Root Motion memory 修复完成后，63 项测试脚本均以直接、隔离的 mayapy 进程运行，结果 **63/63 通过**。其中 Root Motion service 与 authoring batch focused 回归覆盖 Ready no-op、live canonical corruption repair、single/batch Undo/Redo 和中途失败 rollback。
- 2026-09-15 使用只读 `Test.ma` 定位 Prep false Stale：六条 production Clips 的 prepared signature 均等于 extracted signature；Re-extract 前后只有 `1.694e-21` 的 Guide key value 尾差，以及最多 `1.794e-13°` 的 derived tangent angle 尾差，key/time/type 与 canonical UUID/metadata/curve identity 不变。独立`.ma` round-trip进一步捕获到首key朝Clip外侧的`inWeight 8.0 → 0.0`；该side不影响Start–End内Bake sample，semantic signature现明确排除首incoming／末outgoing。`prep_signature_stability_test.py`覆盖versioned signature、Fixed/Auto/weighted/Step/lock持久化、outward-side重建、内部weight/angle真实编辑、ULP尾差、legacy canonical keyed-frame fallback和canonical root corruption。
- 本轮 64 项测试脚本以宿主直接启动的独立 mayapy 逐项运行，结果 **64/64 通过**；其中 `startup_key_filter_test.py` 使用非交互 `QT_QPA_PLATFORM=offscreen`。`Test.ma` 验证前后 SHA-256 均为 `9aceee1bc1fadada679b725314974b081b7449dd001b2a5b07a40b944d4e82c6`，未保存或修改原场景。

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

## Clip 高亮与 Duplicate

2026-09-11：Time Slider highlight / Duplicate 初版完整 mayapy 回归 **53/53 通过**（原有 51 项加 2 项）。随后加入 weighted boundary ownership 修复与专项测试，完整回归 **54/54 通过**。新增 splitter 状态测试及 Duplicate 双语建议后，完整回归 **55/55 通过**。Smart Copy Start inclusive 边界与 Path Mirror 完成后，完整回归 **56/56 通过**。2026-09-12 semantic button styling 加入后再次运行完整回归，仍为 **56/56 通过**；Authoring 多选与 batch transaction 加入后为 **58/58 通过**。batch context 修复加入 generation-range 诊断专项后为 **59/59 通过**。Duplicate Pre–Start pose history、condition-aware Delete cleanup 与 table viewport stability 加入后为 **62/62 通过**。Duplicate destination managed-boundary Auto→Fixed preservation 加入后，完整回归 **63/63 通过**。

相关独立回归脚本：

- `clip_highlight_test.py`：真实 MTimeSliderDrawPrimitive 的 Start/End、真实 Maya selection/playback 状态、UI Clip 切换及 ANIMATION/ROOT MOTION 模式切换、Generate Selection 参数、无 Undo 污染、无选择／场景切换／关闭清理。批处理不允许注册原生 custom draw，所以仅绘图 host 使用模拟对象；不宣称自动验证了真实 Time Slider 像素或 Shift 鼠标交互。
- `clip_duplicate_test.py`：使用带 A/B/C、Guide、canonical 和 exporter 的真实 Maya fixture；覆盖 first-fit、独立 ID／名称、transform/shape 非 keyable 通道、稀疏和 auto／weighted fixed keys、空区段、范围外 keys、生成数据隔离、冲突拒绝、跨 Character 共用 Path、注入失败回滚、服务 Undo/Redo、实际 Duplicate 按钮及一次 UI Undo。
- `clip_duplicate_boundary_fidelity_test.py`：production-like weighted Path 在 source 两侧有邻接 keys，原生 paste 确实重算 first.inWeight／last.outWeight，旧全字段比较失败而 ownership-aware 比较通过；覆盖 stepped Post、single-key span、区间外 keys、Undo/Redo，并逐项注入内部 weight、value、time、count、tangent/lock/breakdown/curve metadata 损坏，确认仍为 hard failure。
- `clip_duplicate_boundary_preservation_test.py`：用 native paste 真实制造 destination previous managed key 的 incoming Auto 重算，覆盖 weighted/unweighted、outgoing Step + tangent lock、local-extremum 无变化、已有 Fixed 不变化，以及 next managed key outgoing Auto 的对称保护；密集采样确认既有 managed 曲线形状不变，并覆盖 single/batch 一次 Undo/Redo。
- `clip_duplicate_pose_history_test.py`：30 fps 下核对 source Pre–Start 为 31 poses，Duplicate 与显式 source/destination anchor 的同一 Smart Copy／Smart Paste service 结果一致；目标位于远处，batch 调用顺序为每条 source 紧邻 copy/paste，覆盖 single/batch Undo/Redo 与第二条 paste 后失败的整批回滚。
- `clip_delete_test.py`：在 A/B/C shared curves 与 holistic Guide/canonical fixture 中覆盖 condition-aware Delete。未 Extract／未 Bake Clip 只调用现有 Clear Clip Keys 与 Path cleanup，instrumentation 保证不进入 Guide、canonical 或 Timeline relocation preflight；weighted、非 Step 邻接 Path 只核对范围外 time/value，不因 outward tangent 重算拒绝。已 Extract／Bake Clip 才清其 Guide segment 与 canonical prepared range。测试同时确认 Visualization／歧义 Action 数据按策略保留、节点层级不删除，以及 single/batch Undo、Redo 和失败 rollback。
- `clip_table_viewport_test.py`：48 行真实 Qt table 使用 top `record_id` + pixel offset，覆盖普通 refresh、Name sort、真实 Duplicate UI 增行、删除 viewport anchor 后使用下一 surviving row，并同时验证 Authoring selection／primary identity 不变。
- `splitter_persistence_test.py`：真实 Qt splitter 与 QSettings，覆盖缺失设置默认布局、拖动后保存、关闭重开恢复、损坏状态回退及 Maya Undo 队列不变；测试会恢复运行前的本机 setting。workspaceControl host 及真实 Maya restart 仍由既有模拟测试和下方手工验收分别覆盖。
- `path_mirror_test.py`：真实 MotionMaker A/B/C fixture，Path Pre/Post 外有邻接 keys，目标 translation 与 shape orientation 包含 weighted/Step；覆盖 Z/X 原点镜像、方向 offset 几何、key time/count、范围外完整 tangent snapshot、无关 Path attrs、source/Visualization/Guide/canonical/metadata 隔离、当前选择/时间及一次 Undo/Redo。

`pose_keys_service_test.py` 另覆盖 30 fps 的 `Pre=2386 / Start=2416`：Start−1 保持 `2386–2415`，Start 精确帧经真实 copy service 得到 `2386–2416 / 31 poses`，Start+1 保持 `2416–2417`；24/60 fps 的 Start 精确帧均为 C+1 poses。

`ui_lifecycle_test.py` 同时核对全部 semantic button role、集中 stylesheet、统一 disabled selector、primary 明度关系、各色相方向，以及 Simplify/Export 等 neutral 控件无样式覆盖。测试检查 Delete/Clear 前的 expanding spacer，原有测试继续通过按钮 click/controller 路径验证 signal、enable/disable、selection 和 Undo 行为。2026-09-12 局部配色与右对齐调整后 focused UI 测试通过；颜色和 resize 后的最终观感不由 offscreen 测试宣称，仍需真实 Maya dark UI 手工验收。

`authoring_multiselect_test.py` 使用 `561–660 / 3001–3135 / 3751–3845` 的远距离 records 和同 Character 的不同 Generators，覆盖 record_id 驱动的单选、toggle、连续范围、跨 Character 清空、primary、排序/refresh 保持、Export checkbox 独立；同时记录每轮 operation 收到的 Generator/range，检查进度文本，并确认多选时 Clipboard 全部禁用、回到单选后恢复。Rebase checkbox 专项覆盖 all-off／all-on／mixed 原生 tri-state、mixed→all-on、checked→all-off、单选回归、一次 batch Undo/Redo 和第二条写入失败后的整批 rollback。`authoring_batch_service_test.py` 在真实 Maya curves/metadata 上覆盖预规划双 Duplicate、双 Mirror、双 Clear/Delete、双 Extract/Bake、单一 Undo/Redo，并用第二个 Duplicate 的真实 destination conflict 和第二个 Mirror 的真实 missing-Path failure 验证前一项完整回滚。`generation_range_diagnostic_test.py` 模拟 Generator 报告另一条远距离 Clip 的 generation range；具体 per-frame Visualization keys 完整时只警告，删除其中一帧 key 后仍 hard fail。

`root_motion_service_test.py` 另覆盖重复 Ready Bake：先验证 live canonical 后不得创建 shadow、curve/node 或 Undo；再直接破坏一个 canonical keyed value，确认 Ready metadata 不能掩盖损坏，服务会回到 range-local rebuild，并由一次 Undo/Redo 在损坏值和修复值之间完整切换。`authoring_batch_service_test.py` 会先显式制造 stale Guide，再检查实际双 Clip Bake 仍为一个 batch Undo，并注入第二项失败验证整批 rollback。

最短真实 Maya 验收：

1. ANIMATION MODE 依次选择 A/B，检查青色范围恰为 Start–End，playback 仍为 Pre–Post；窗口缩放后标记仍对齐。
2. 在标记内外 Shift-select 另一段，执行 Generate Selection，确认采用用户选区；无用户选区时按钮不能因标记而启用。
3. 切换 ROOT MOTION MODE、清空 Clip、换场景、关闭重开，确认没有残留标记，用户书签／其他高亮不受影响。
4. 选有 Path keys 的 Clip 点 Duplicate，检查新位置、时长、Path keys，确认未自动 Generate/Extract/Bake；若目标边界紧邻已有 managed Path 且 inward Auto/outward Step，确认旧 Clip 曲线不变且只把需要保护的一侧变为 Fixed；一次 Undo/Redo 恢复／重建 record、复制 keys 与原 tangent type/state。
5. 拖高 Clips table 区域，关闭重开工具，并在保持工具打开时重启 Maya；检查内部 splitter 比例在 docked 和 floating 状态都能恢复。
6. 在 CLIPS 行选择 Z/X 分别镜像一条可辨认的 Path，检查轨迹与 facing 同步翻转、范围外 Path 不变；各做一次 Undo/Redo。切换轴 dropdown 时确认场景不会立即变化。
7. 在 30 fps scene Duplicate 一条有明确 Pre–Start pose history 的 Clip，核对新 Clip Pre–Start 为 31 poses，Path 仍复制而 output／Guide／Bake 不复制；多选两条不同 pose 的 Clips 再确认各自 history 不串线，并测试一次 Undo/Redo。
8. 对同时具备 Generate、Path、Guide、Bake 的 Clip 执行 Delete，确认 source、Path、Guide segment 与 canonical prepared range 被清理，而 Path／Character／canonical hierarchy 仍在；Undo 后 record 与这些动画恢复。再在长表格底部执行 Duplicate、Mirror、Extract、Bake、Delete，确认 viewport 不跳回顶部。
