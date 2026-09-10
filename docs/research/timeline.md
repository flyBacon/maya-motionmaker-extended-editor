# Timeline 保真与 Undo 的设计依据

已放弃三种过度宽泛的插值假设：

1. 将两个无归属端点之间视为静止的 owned span，错误保护了 Clip 间 gap。
2. 把 reserved 端点加入采样，错误要求首个实际 key 之前的外推保持不变。
3. 即使相邻实际 keys 不变，Maya auto tangents 也可能随外部邻居变化重算；重新排序后不一定具有相同的帧间插值。

当前严格验证 key 数量／时间／值／必要元数据、managed 归属、节点身份、prepared keyed-frame 世界姿势和事务一致性。实际 keys 内部的采样差异仅警告，不阻止 Apply。空 context 尾段、gap 和外推不采样。Force 只用于明确可丢弃的非托管目标 keys，不能跳过 managed 数据损坏。

Boundary probe 表明 Maya 不支持 incoming Step，只改变朝外切线也不能可靠隔离 auto tangents。原生 guard key／固定端点虽能保持简单非加权探针的形状，却改变 keys 或切线元数据，两种方案均未用于 production。保留探针源码作为证据，不建立额外策略框架。

任意交换会先把所有源移入互不相交的空时间段，再放到最终位置。使用原生 keyframe 移动保留存储数据。一个命名 Undo chunk 包含搬移、获准清理和元数据；失败时回滚并检查恢复。

Idle 表格／workspace 刷新不可重复写入相同 visibility。会改变 Undo 记录状态的原生查询／初始化只做局部同步保护，不全局抑制 Undo。关闭时解绑回调和定时器。
