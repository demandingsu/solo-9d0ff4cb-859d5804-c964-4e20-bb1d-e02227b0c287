"""新网络流求解器的专项测试：早先清点约束后来分袋/合袋、补记改变别袋放行。

这些场景都可以手算，并且与旧 MILP 求解器在随机对拍中完全一致
（对拍脚本在仓库外的验证目录，不进入 pytest 依赖）。
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from solver import Measurement, Model, Op, compute_results


def make(bags, ops=(), ms=()):
    return Model(
        bags,
        [Op(*o) for o in ops],
        [Measurement(*m) for m in ms],
    )


def ranges(model):
    return {r["bag"]: (r["min_wrong"], r["max_wrong"]) for r in compute_results(model)}


def test_early_count_constrains_later_split_and_merge():
    # 1号袋 100 粒含 10 错种；第一次倒 40 粒到原本空的 2 号袋。
    # 补记“第1次倒袋后 1 号袋错种=6” => 第一次倒出的错种恰好 4，
    # 即 2 号袋此时恰有 4 错种。随后 2 号分 20 到 3 号，3 号再全部合入 4 号，
    # 后来分袋/合袋的可能范围因此被早先清点收紧。
    bags = {1: (100, 10), 2: (0, 0), 3: (0, 0), 4: (0, 0)}
    ops = [(1, 2, 40), (2, 3, 20), (3, 4, 20)]

    without_count = ranges(make(bags, ops))
    # 没有清点时：第一次可带走 0..10 错种；1 号最终错种 = 10 - x1 ∈ [0,10]，
    # 2 号经第二次分袋后剩 x1 - x2 ∈ [0,10]，4 号（3 号全合）可达 0..10。
    assert without_count[1] == (0, 10)
    assert without_count[2] == (0, 10)
    assert without_count[4] == (0, 10)
    assert without_count[3] == (0, 0)     # 3 号把 20 粒全部合入 4 号，最终为空

    counted = ranges(make(bags, ops, [(1, 1, 6)]))
    assert counted[1] == (6, 6)           # 早先清点直接钉死 1 号
    assert counted[2] == (0, 4)           # 2 号被后来分走的错种最多 4
    assert counted[3] == (0, 0)           # 3 号最终倒空
    assert counted[4] == (0, 4)           # 4 号（合袋终点）范围被收紧到 0..4
    rows = compute_results(make(bags, ops, [(1, 1, 6)]))
    by_bag = {r["bag"]: r for r in rows}
    assert by_bag[1]["releasable"] is False
    assert by_bag[3]["releasable"] is True
    # 排序：下限高者优先；1 号下限 6 排第一。
    assert rows[0]["bag"] == 1 and rows[0]["priority"] == 1


def test_count_on_one_bag_releases_another_bag():
    # 经典链：1号 10 粒含 5 错种，倒 6 到 2 号（至少带走 1 错种），
    # 2 号再倒 3 到 3 号。无清点时 1 号范围 (0,4)，不能放行。
    bags = {1: (10, 5), 2: (0, 0), 3: (0, 0)}
    ops = [(1, 2, 6), (2, 3, 3)]
    assert ranges(make(bags, ops))[1] == (0, 4)

    # 补记“第1次倒袋后 2 号袋错种=5”（清点的是 2 号）：
    # 这迫使第一次倒出全部 5 个错种，1 号剩余错种恰为 0 -> 1 号放行；
    # 第二次倒 3 粒时 2 号只有 1 粒好种，故倒出的错种 x2∈[2,3]，
    # 2、3 号范围都是 (2,3)，继续待复查。
    m = make(bags, ops, [(1, 2, 5)])
    res = {r["bag"]: r for r in compute_results(m)}
    assert (res[1]["min_wrong"], res[1]["max_wrong"]) == (0, 0)
    assert res[1]["releasable"] is True          # 被放行的是“另一只袋”1 号
    assert (res[2]["min_wrong"], res[2]["max_wrong"]) == (2, 3)
    assert (res[3]["min_wrong"], res[3]["max_wrong"]) == (2, 3)
    assert res[2]["releasable"] is False
    assert res[3]["releasable"] is False
    # 复查顺序：2、3 号同为 (2,3)，袋号小的 2 号优先；1 号末位但可放行。
    assert [r["bag"] for r in compute_results(m)] == [2, 3, 1]


def test_supplement_uses_same_network_and_duplicate_ok():
    m = make({1: (100, 10), 2: (0, 0)}, [(1, 2, 30)], [(1, 1, 0)])
    # 与已接受补记相同的清点值允许重复入账；不同值冲突退回。
    assert m.is_feasible_with(Measurement(1, 1, 0))
    assert not m.is_feasible_with(Measurement(1, 1, 1))
    # 与整单总量矛盾的候选被拒。
    assert not m.is_feasible_with(Measurement(1, 2, 11))
    assert m.is_feasible_with(Measurement(1, 2, 10))


def test_constraints_built_once_and_max_case_stable():
    # 12 袋 × 20 倒袋 + 若干清点：同一 Model 的可行流只求解一次，
    # 各袋上下限共用这份整单约束；结果满足基本不变量且排序稳定。
    bags = {i: (1000 + 7 * i, 100 + 3 * i) for i in range(1, 13)}
    ops = []
    totals = {i: bags[i][0] for i in bags}
    seq = [
        (1, 2, 120), (2, 3, 80), (3, 4, 60), (4, 5, 40),
        (5, 6, 30), (6, 7, 25), (7, 8, 20), (8, 9, 15),
        (9, 10, 10), (10, 11, 8), (11, 12, 5), (1, 3, 90),
        (2, 4, 70), (3, 5, 50), (4, 6, 35), (5, 7, 28),
        (6, 8, 22), (7, 9, 18), (8, 10, 12), (9, 11, 9),
    ]
    for src, dst, amt in seq:
        assert amt <= totals[src]
        ops.append((src, dst, amt))
        totals[src] -= amt
        totals[dst] += amt
    # 只使用初始时点清点（必然与登记初始值一致），规模与排序不变量才是本测试重点；
    # 带中间清点的大规模对拍在仓库外的随机对拍脚本中覆盖。
    ms = [(0, 1, bags[1][1]), (0, 12, bags[12][1])]
    m = make(bags, ops, ms)

    t0 = time.perf_counter()
    rows = compute_results(m)
    elapsed = time.perf_counter() - t0
    assert elapsed < 2.0  # 宽松上限，避免共享 CI 抖动；本机 QEMU 下也远低于此

    sol1 = m.solution()
    sol2 = m.solution()
    assert sol1 is sol2  # 整单可行流只算一次

    assert len(rows) == 12
    for r in rows:
        lo, hi = r["min_wrong"], r["max_wrong"]
        assert 0 <= lo <= hi <= r["total"]
        assert r["releasable"] == (hi == 0)
    keys = [(-r["min_wrong"], -r["max_wrong"], r["bag"]) for r in rows]
    assert keys == sorted(keys)
    assert [r["priority"] for r in rows] == list(range(1, 13))
    # 再算一次结果完全一致（确定性）。
    assert compute_results(m) == rows


def test_empty_case_bags_all_releasable():
    m = make({1: (5, 0), 2: (0, 0)})
    rows = compute_results(m)
    assert all(r["releasable"] for r in rows)
    assert [(r["bag"], r["min_wrong"], r["max_wrong"]) for r in rows] == [
        (1, 0, 0), (2, 0, 0)
    ]
