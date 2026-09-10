# Root Motion 与参考空间的设计依据

早期原生探针对比了 source pelvis 世界运动、手工 Path 通道、closest-path 信号与 Generator Visualization。

- Visualization X/Z 比直接复制手工 Path 更准确地跟随生成的移动；rotateY 可作为身体朝向 yaw。
- Visualization Y 是 Path／地面高度，不是 pelvis 步态起伏，也不是完整的动作腾空轨迹，不能凭它推导 Jump 高度。
- 每个 Character 的一条 holistic 可编辑 Guide 可容纳多个 Clip segment，由区间元数据和签名区分归属。
- 同一 canonical 导出 rig 在各 prepared Clip 间保留 production 拓扑和 UUID。搬移只移动已有 keys，不复制、烘焙或重建 rig。
- 参考网格 bind space 不应跟随当前动画帧。静态参考准备与每 Clip 烘焙分离，不再每次 Bake 重建 mesh/skin。
- Rebase 要对 root 和子节点姿势一致地进行 root 坐标变换，并验证世界姿势。只修 root 可能掩盖子节点运动错误。

有用的探针：root_motion_probe、root_motion_comparison_probe、reference_root_offset_probe、reference_space_unification_probe、fbx_axis_probe、initial_pose_probe。当前实现与回归优先于历史数值原型。
