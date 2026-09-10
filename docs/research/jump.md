# Jump 证据与适用范围

标准 canine Jump 的位移可在生成骨架姿势中看到，而 Visualization/Path Y 仍以地面为基准。已调查的原生公开信号不能稳定直接提供游戏用 COM 轨迹或明确的起跳／落地阶段。

pelvis Y 减去 Visualization Y 仍包含身体高度、步态起伏、预备下蹲和落地压缩，并非干净的腾空曲线。足部 contact-helper 几何与肩／髋躯干代理可提供阶段证据，但不是真正按质量加权的 COM。

Production 只接受 Jump intent 内严格验证的单次腾空阶段；减去端点连线，分离垂直偏移并使两端归零。不猜测缺失、歧义或多次腾空；Jump 语义不可用时，地面提取仍可能有效。

四份精简数值 fixture 分别覆盖平地正常 Jump、过短 tag 拒绝、长 tag 多次腾空、高地 Jump。正常样本的有效腾空区间为 80–91，偏移约 11.4176549；另一个 94–97 候选不构成有效正向腾空偏移。这些是回归测量，不是通用生物力学模型。

可用 jump_root_forensic_probe.py、jump_root_analysis.py、jump_tag_minimal_probe.py 和 contact_helper_probe.py 重现或扩展。不要随诊断结果分发生成的 rig／资产。
