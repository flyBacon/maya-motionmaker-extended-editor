# 一次性场景研究探针

这些项目自有脚本用于调查本机 MotionMaker 行为，不由 production 导入，也不自动参加回归。运行前先阅读源码，使用已安装的 mayapy 与独立进程／一次性场景。

- Root／空间／导出：root_motion_probe、root_motion_comparison_probe、reference_root_offset_probe、reference_space_unification_probe、fbx_axis_probe、initial_pose_probe。
- Jump：jump_root_forensic_probe、jump_root_analysis、jump_tag_minimal_probe、contact_helper_probe。
- UI／原生行为：character_resolution_probe、generate_orientation_probe、pose_clipboard_probe、time_slider_selection_probe、undo_blank_entry_probe。
- 历史策略证据：timeline_boundary_probe，未应用于 production。

生成输出放在被忽略的 `output/`、临时目录或 stdout。长期 Jump fixture 在 `motionmaker_extended/tests/fixtures/jump/`。纯分析脚本显式接收取证输出目录。
