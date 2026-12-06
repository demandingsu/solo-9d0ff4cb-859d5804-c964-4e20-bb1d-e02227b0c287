"""求解器单元测试：手算可验证的场景。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from solver import Measurement, Model, Op, compute_results


def make(bags, ops=(), ms=()):
    return Model(
        bags,
        [Op(*o) for o in ops],
        [Measurement(*m) for m in ms],
    )


def test_split_then_merge_deterministic():
    # 先分后合：1号袋分两次各50粒入2、3号，再全部合入4号。
    # 全部倒空时错种随袋走，结果应完全确定。
    m = make(
        {1: (100, 10), 2: (0, 0), 3: (0, 0), 4: (0, 0)},
        [(1, 2, 50), (1, 3, 50), (2, 4, 50), (3, 4, 50)],
    )
    assert m.bag_range(1) == (0, 0)
    assert m.bag_range(2) == (0, 0)
    assert m.bag_range(3) == (0, 0)
    assert m.bag_range(4) == (10, 10)
    res = {r["bag"]: r for r in compute_results(m)}
    assert res[4]["priority"] == 1  # 嫌疑最大，优先复查
    assert res[1]["releasable"] and not res[4]["releasable"]


def test_partial_pour_ranges():
    # 1号袋 100 粒含 10 错种，倒 30 粒到 2 号：错种可全部过去也可一颗没去。
    m = make({1: (100, 10), 2: (0, 0)}, [(1, 2, 30)])
    assert m.bag_range(1) == (0, 10)
    assert m.bag_range(2) == (0, 10)


def test_chain_ranges():
    # 1号 10 粒含 5 错种；倒 6 粒到 2 号（至少带走 1 错种），再倒 3 粒到 3 号。
    m = make({1: (10, 5), 2: (0, 0), 3: (0, 0)}, [(1, 2, 6), (2, 3, 3)])
    assert m.bag_range(1) == (0, 4)
    assert m.bag_range(2) == (0, 3)
    assert m.bag_range(3) == (0, 3)


def test_measurement_narrows_to_exact():
    m = make({1: (100, 10), 2: (0, 0)}, [(1, 2, 30)], [(1, 1, 0)])
    assert m.bag_range(1) == (0, 0)  # 1 号确认无错种 → 可放行
    assert m.bag_range(2) == (10, 10)  # 错种全部在 2 号


def test_conflict_rejected():
    m = make({1: (100, 10), 2: (0, 0)}, [(1, 2, 30)], [(1, 1, 0)])
    # 与已接受的补记矛盾：2 号必然是 10，不可能是 3
    assert not m.is_feasible_with(Measurement(1, 2, 3))
    # 一致的补记可接受
    assert m.is_feasible_with(Measurement(1, 2, 10))


def test_conflict_with_initial_data():
    m = make({1: (100, 10), 2: (0, 0)}, [(1, 2, 30)])
    # 初始时点错种数必须等于登记值
    assert not m.is_feasible_with(Measurement(0, 1, 5))
    assert m.is_feasible_with(Measurement(0, 1, 10))


def test_impossible_value_rejected():
    m = make({1: (100, 10), 2: (0, 0)}, [(1, 2, 30)])
    assert not m.is_feasible_with(Measurement(1, 2, 31))  # 超过该袋当时总粒数
    assert not m.is_feasible_with(Measurement(1, 2, 11))  # 超过错种总量
    assert not m.is_feasible_with(Measurement(1, 2, -1))


def test_no_ops():
    m = make({1: (10, 3), 2: (5, 0)})
    assert m.bag_range(1) == (3, 3)
    assert m.bag_range(2) == (0, 0)
    assert not m.is_feasible_with(Measurement(0, 1, 2))
    assert m.is_feasible_with(Measurement(0, 1, 3))


def test_totals_tracking():
    m = make({1: (100, 10), 2: (0, 0), 3: (20, 1)}, [(1, 2, 30), (2, 3, 10)])
    assert m.total_at(1, 2) == 70
    assert m.total_at(2, 2) == 20
    assert m.total_at(3, 2) == 30


def test_priority_ordering():
    # 下限高者优先；下限相同比上限。
    m = make(
        {1: (50, 6), 2: (50, 4), 3: (0, 0)},
        [(1, 3, 20), (2, 3, 20)],
    )
    rows = compute_results(m)
    # 1 号下限 0、上限 6；2 号下限 0、上限 4；3 号上限 10
    by_bag = {r["bag"]: r for r in rows}
    assert by_bag[3]["priority"] == 1  # 上限最高（下限并列 0 时比上限）
    assert by_bag[1]["priority"] == 2
    assert by_bag[2]["priority"] == 3
