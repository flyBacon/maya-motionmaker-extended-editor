# MotionMaker補完計劃

**MoMa Extended Editor** 是一个以 
>“如何高效方便地利用 Maya MotionMaker 批量制作动画片段，进而搭建 Motion Matching 动画数据库”

为目标出发，慢慢长出来的奇怪顺手小工具。

在不修改 Autodesk 原版 MotionMaker 的前提下，对原版 MoMa Editor 中已经存在于底层、但没有完整暴露到GUI的功能进行了扩展。

同时补上了一套围绕实际动画生产需要建立的工具：

**Animation Clips 创建及管理、时间轴整理、智能姿态剪贴板、Root Motion 提取与编辑、导出骨架准备，以及 Game Exporter 同步**等。

补全从 MotionMaker “生成一段动画”，到 “生成并管理几十上百段可用于游戏动画系统的动画资产” 之间缺掉的那一截工作流。

## 能做什么

- **创建和管理 Animation Clips**  

  在同一个 Character 上管理多个 Generator，并为不同 Generator 灵活分配和切换 Path Locator、Action Style 与对应的 momaVisualization。Clip 记录自己的生成范围，可快速创建、删除、重新生成或清理对应动画片段。
  
- **管理多 Character / Multi-Generator 工作流**  

  Extended Editor 补全了原版界面没有完整呈现的多 Generator 层级，可以在一个场景中管理多个 Character，以及各自的 Generators、Paths、Action Styles 和生成结果，同时保持它们之间明确的 ownership 和隔离关系。
  
- **自动提取 和 可编辑的 Root Motion**  

  从 MotionMaker 的生成结果中提取干净的根骨骼运动，汇总到可直接编辑的 **Root Motion Guide**；手工调整后，再烘焙到独立的用于游戏引擎导出骨架中，而不会破坏原始 moma skeleton。对于 moma:canine 犬类角色，还包含经过实际验证的 Jump tags 腾空部分的 Root Motion 处理流程。
  
- **游戏引擎导出准备**  

  自动维护独立的 canonical export skeleton 和 reference mesh，整理 Animation / Skeletal Mesh Export Sets，并将 Clip 名称与 Start / End 范围同步到 Game Exporter。
  
- **姿态与动画片段辅助工具**  

  提供面向当前 Clip context 的 Pose Copy / Paste、Smart Copy、Paste Initial Pose、Clear Clip Keys 等操作，用于补生成前后的姿态历史、修整片段以及快速实验。
  
- **更顺手的动画工作区**  

  自动维护 Path / Root Motion Trail，提供 **ANIMATION / ROOT MOTION** 两种工作模式，根据当前任务切换时间范围、选择对象、可见性和 viewport 显示，让 Path authoring、Root Motion 编辑和动画检查之间的切换少一点手工操作。
  
- **Timeline Manager**（Experimental）  

  用类似磁盘分区管理器 / 简化版剪辑时间线的方式查看所有 Clips。可以直接拖动、吸附、排序、紧凑排列，也能新建、删除和重命名 Clip。所有修改先在预览中完成，确认 Apply 后才统一搬移相关动画数据，并支持单步 Undo / Redo。


## 安装、工具架按钮、卸载

需要已安装并可用的 Autodesk Maya，无需编译或额外安装 Python 依赖。

1. 下载或 clone 本仓库，放在一个准备长期保留的位置。
2. 在终端进入仓库目录。macOS 可直接运行：

   ```sh
   python3 tools/install_module.py --modules-dir "~/Library/Preferences/Autodesk/maya/modules/"
   ```

   这会在 Maya 的用户 modules 目录注册工具。其他系统请把路径换成自己的 Maya modules 目录；[更多安装说明](ARCHITECTURE.md#maya-module-与安装)。
3. 重启 Maya，在 Script Editor 的 **Python** 页运行下面两行，也可以将它们保存成 Shelf 按钮：

   ```python
   import motionmaker_extended
   motionmaker_extended.show()
   ```

安装后不要移动仓库；如果换了位置，先移除旧注册文件，再重新安装。

**卸载**：关闭工具，删除 modules 目录里的 `MotionMakerExtendedEditor.mod`，移除 Shelf 按钮后重启 Maya。若还保留了旧窗口状态，按[卸载清理步骤](ARCHITECTURE.md#卸载清理)移除。卸载不会删除场景里的动画。

## 目前的范围

目前只在 **macOS、Maya 2027 和 MotionMaker canine Character** 上测试过，其他平台、版本和角色还需要验证。Jump 只覆盖已验证的单次腾空动作。

Timeline Manager 属于实验性功能，未经完全验证。搬移严格保护受管理的关键帧；Maya 自动切线可能让帧间插值略有变化，工具会报告提醒。时间轴上目标位置存在的游离的关键帧需要你确认后才会清除。

**记得打开 AutoSave** 并习惯性 ⌘/⌃+S。

更多资料在[架构](ARCHITECTURE.md)、[验证记录](VERIFICATION.md)和[研究笔记](docs/research/README.md)。

## 许可

项目代码采用 [MIT License](LICENSE)。[第三方说明](THIRD_PARTY.md)。

这是独立的非官方项目，与 Autodesk 无隶属关系，也未获其背书。Maya 和 MotionMaker 是 Autodesk 产品，需另行安装并取得相应许可；本仓库不分发 Autodesk 源码或资产。
