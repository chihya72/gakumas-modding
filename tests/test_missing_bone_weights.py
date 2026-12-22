"""Missing bones are reported without rewriting the author's weights."""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("gmi_core", ROOT / "gakumas_mi" / "core.py")
core = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(core)


def test_missing_critical_bones_lists_only_real_gaps():
    target = list(core.CRITICAL_TARGET_BONES)
    remap = {name: name for name in target if name != "LeftShoulder"}
    assert core.missing_critical_bones(list(remap), remap, target) == ["LeftShoulder"]
    # 骨很少的局部骨架不误报（与目标骨架取交集）
    assert core.missing_critical_bones(["Hips"], {"Hips": "Hips"}, ["Hips"]) == []


def test_error_text_gives_both_exits():
    """「去表单指定」和「从相邻骨劈」是两种情形的两条出路，只给前一条会让作者卡死。"""
    target = list(core.CRITICAL_TARGET_BONES)
    remap = {name: name for name in target if name != "Neck"}
    message = core.critical_coverage_error(list(remap), remap, target)
    assert "Neck" in message
    assert "骨骼映射表" in message and "手动分配权重" in message


def test_weight_state_summary_is_measurable_not_a_guess():
    mass = {"Hip": 40.0, "Spine01": 20.0, "Spine02": 10.0, "Ribbon_A": 20.0, "Mystery": 10.0}
    remap = {"Hip": "Hips", "Spine01": "Spine", "Spine02": "Spine", "Ribbon_A": "Hips"}
    summary = core.weight_state_summary(
        mass, remap, new_bones=["Ribbon_A"], unmapped=["Mystery"])
    assert summary["direct"] == 40.0                    # Hip 独占 Hips
    assert summary["merge"] == 30.0                     # 两节脊椎挤 Spine
    assert summary["helper"] == 20.0                    # 新建辅助骨
    assert summary["undecided"] == 10.0                 # 连目标都没有


def test_weight_sum_errors_flags_zero_and_unnormalised():
    bad = core.weight_sum_errors([1.0, 0.999999, 0.5, 0.0, 1.4])
    assert [index for index, _value in bad] == [3, 2, 4]   # 最偏的排前面（1.0 / 0.5 / 0.4）
    assert core.weight_sum_errors([1.0, 1.0]) == []
