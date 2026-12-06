"""错种数范围求解：把倒袋过程建模为整数线性规划（MILP）。

模型
----
- 每袋的初始总粒数、初始错种数为已知精确值。
- 第 k 次倒袋从 a_k 倒 n_k 粒到 b_k，其中错种数 x_k 为未知整数，满足：
    0 <= x_k <= n_k                        （倒出的错种不超过倒出的总数）
    x_k <= 倒前 a_k 袋的错种数              （错种不够倒不出）
    n_k - x_k <= 倒前 a_k 袋的好种数        （好种不够也倒不出）
- 各袋各时刻的总粒数完全确定；错种数 = 初始值 + 历次 x_k 的线性组合。
- 补记 = “某步之后某袋错种数 = m” 的等式约束。

对每只袋求最后一步错种数的最小值与最大值（整数解，精确）。
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp

MAX_BAGS = 12
MAX_OPS = 20


@dataclass
class Op:
    src: int
    dst: int
    amount: int


@dataclass
class Measurement:
    after_step: int  # 0 表示初始状态（任何倒袋之前），k 表示第 k 次倒袋之后
    bag: int
    wrong: int


class Model:
    """一只核对单（bags + ops + measurements）对应的约束模型。"""

    def __init__(self, init_total_wrong, ops, measurements):
        # init_total_wrong: {袋号: (初始总粒数, 初始错种数)}
        self.bags = sorted(init_total_wrong)
        self.init_total = {i: v[0] for i, v in init_total_wrong.items()}
        self.init_wrong = {i: v[1] for i, v in init_total_wrong.items()}
        self.ops = list(ops)
        self.measurements = list(measurements)
        self.T = len(self.ops)
        # totals[袋号][t] = 第 t 步之后该袋总粒数（确定值）
        self.totals = {i: [0] * (self.T + 1) for i in self.bags}
        for i in self.bags:
            self.totals[i][0] = self.init_total[i]
        for k, op in enumerate(self.ops, start=1):
            for i in self.bags:
                self.totals[i][k] = self.totals[i][k - 1]
            self.totals[op.src][k] -= op.amount
            self.totals[op.dst][k] += op.amount

    def total_at(self, bag, step):
        return self.totals[bag][step]

    def _w_coeffs(self, bag, t):
        """w_bag^t = init_wrong[bag] + coeffs · x，返回 coeffs（长度 T）。"""
        c = np.zeros(self.T)
        for k in range(1, t + 1):
            op = self.ops[k - 1]
            if op.dst == bag:
                c[k - 1] += 1.0
            if op.src == bag:
                c[k - 1] -= 1.0
        return c

    def _build_constraints(self, extra_measurements=()):
        rows, lb, ub = [], [], []
        for k in range(1, self.T + 1):
            op = self.ops[k - 1]
            a = op.src
            e = np.zeros(self.T)
            e[k - 1] = 1.0
            c = self._w_coeffs(a, k - 1)
            # x_k <= w_a^{k-1}  =>  (e_k - c)·x <= init_wrong[a]
            rows.append(e - c)
            lb.append(-np.inf)
            ub.append(self.init_wrong[a])
            # n_k - x_k <= total_a^{k-1} - w_a^{k-1}
            # => (c - e_k)·x <= total_a^{k-1} - n_k - init_wrong[a]
            rows.append(c - e)
            lb.append(-np.inf)
            ub.append(self.totals[a][k - 1] - op.amount - self.init_wrong[a])
        for m in list(self.measurements) + list(extra_measurements):
            if m.after_step == 0:
                continue  # 初始时点的等式在 _solve 中直接核对
            rows.append(self._w_coeffs(m.bag, m.after_step))
            rhs = float(m.wrong - self.init_wrong[m.bag])
            lb.append(rhs)
            ub.append(rhs)
        if not rows:
            return []
        return [LinearConstraint(np.array(rows), np.array(lb), np.array(ub))]

    def _bounds(self):
        lb = np.zeros(self.T)
        ub = np.array([op.amount for op in self.ops], dtype=float)
        return Bounds(lb, ub)

    def _check_step0_measurements(self, extra_measurements=()):
        for m in list(self.measurements) + list(extra_measurements):
            if m.after_step == 0 and m.wrong != self.init_wrong[m.bag]:
                return False
        return True

    def _solve(self, objective, extra_measurements=()):
        """求解 min objective·x。返回 (是否可行, 最优值)。objective 为 None 时仅判可行。"""
        if not self._check_step0_measurements(extra_measurements):
            return False, None
        if self.T == 0:
            return True, 0.0
        c = np.zeros(self.T) if objective is None else objective
        res = milp(
            c=c,
            constraints=self._build_constraints(extra_measurements),
            integrality=np.ones(self.T),
            bounds=self._bounds(),
        )
        if res.status != 0:  # 0=最优；2=不可行；其余按失败处理
            return False, None
        return True, float(res.fun)

    def is_feasible_with(self, measurement):
        """在现有记录基础上追加一条补记，检查是否仍然自洽。"""
        if measurement.wrong < 0:
            return False
        if measurement.wrong > self.total_at(measurement.bag, measurement.after_step):
            return False
        ok, _ = self._solve(None, [measurement])
        return ok

    def bag_range(self, bag):
        """最后一步之后该袋错种数的 (下限, 上限)。"""
        c = self._w_coeffs(bag, self.T)
        ok_lo, v_lo = self._solve(c)
        ok_hi, v_hi = self._solve(-c)
        if not (ok_lo and ok_hi):
            raise RuntimeError("已有记录互相矛盾，模型不可行")
        lo = self.init_wrong[bag] + v_lo
        hi = self.init_wrong[bag] - v_hi
        return int(round(lo)), int(round(hi))


def compute_results(model):
    """各袋当前总粒数与错种数范围，按复查优先级排序（下限高者优先，其次上限高者）。"""
    rows = []
    for bag in model.bags:
        lo, hi = model.bag_range(bag)
        rows.append(
            {
                "bag": bag,
                "total": model.total_at(bag, model.T),
                "min_wrong": lo,
                "max_wrong": hi,
                "releasable": hi == 0,
            }
        )
    rows.sort(key=lambda r: (-r["min_wrong"], -r["max_wrong"], r["bag"]))
    for idx, r in enumerate(rows, start=1):
        r["priority"] = idx
    return rows
