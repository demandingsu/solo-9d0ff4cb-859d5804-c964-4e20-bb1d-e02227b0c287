"""错种数范围求解：按“袋 / 倒袋 / 清点记录”建立时间展开的网络流模型。

为什么不再用通用整数规划
------------------------
旧实现把每次倒袋的错种数 x_k 当成通用 MILP 的整数变量，每只袋求上下限都要
重新拼装一遍约束、调用两次 scipy/HiGHS（12 袋 × 2 次 = 24 次求解），补记后
整页重算还要再来一轮。本模块把整单约束**只整理一次**，换成与业务结构同构的
时间展开网络，用纯 Python 的整数最大流（Dinic）求精确边界，不依赖 scipy，
也绝不逐粒枚举。

网络模型（只跟踪“错种”这一种商品）
----------------------------------
对每只袋 i、每个时点 t（t=0 初始，t=k 为第 k 次倒袋之后）建两个节点
``I(i,t) -> O(i,t)``，中间的**状态边**流量就是该袋在该时点的错种数 W_i^t，
容量上界为该袋当时的确定总粒数 T_i^t。

第 k 次倒袋 (a -> b, n_k 粒) 对应第 k 层的两类边：

* 倒袋边 ``P_k: O(a,k-1) -> I(b,k)``，流量 x_k = 倒出的错种数，
  容量 [0, n_k]；
* 留存边 ``H(i,k): O(i,k-1) -> I(i,k)``，表示第 k 步中仍留在袋 i 的粒，
  容量 q(i,k) = T_i^{k-1} - (n_k 若 i 是来源袋，否则 0)，
  流量为其中的错种数。

旧 MILP 里的两条局部可倒约束由此自动成立：

* x_k <= W_a^{k-1}            —— 来源袋状态边守恒 + 留存边流量非负；
* n_k - x_k <= T_a^{k-1} - W_a^{k-1}
                              —— 留存边流量 W_a^{k-1} - x_k <= q(a,k)。

初始错种数 W_i^0 用固定流边 ``S -> I(i,0)``（下界=上界=W_i^0）表示；
清点补记 ``(t, i, m)`` 把状态边 ``E(i,t)`` 固定为流量 m（下界=上界=m），
于是“早先一步的清点约束后来分袋/合袋”正是同一张网上的固定流约束。
最后 ``O(i,T) -> K`` 的终点边与 ``K -> S`` 闭合边把整张网变成环流。

所有容量、下界都是整数，网络矩阵全幺模，Dinic 得到的整数流即精确整数解。

一次核算求全部袋的上下限
------------------------
固定流边（初始值、清点值）先吸收成节点收支，剩下的是普通容量网络。先用
超级源/汇做一次最大流得到一个可行整数流 g*；所有其它可行流与 g* 之差都是
残量网络中的环流。对目标状态边 e=(u,v)、当前流量 y0：

* 上限 = y0 + min(cap-y0, maxflow(v -> u, 残量网去掉 e 的两条弧))；
* 下限 = y0 - min(y0,      maxflow(u -> v, 残量网去掉 e 的两条弧))。

每只袋两次小最大流，共用同一份整单网络与同一个可行流，因此一页只整理一遍
约束。补记能否入账也用同一套网络：把候选清点作为新的固定状态边跑一次可行性
最大流即可，与页面核算完全同构。
"""
from __future__ import annotations

import sys
from dataclasses import dataclass

sys.setrecursionlimit(10000)

MAX_BAGS = 12
MAX_OPS = 20

# 求解器标识，写入 results.json，便于核对走的是哪套核算。
SOLVER_ID = "time-expanded-flow-v1"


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


class _Dinic:
    """整数容量 Dinic 最大流。弧表示为可变列表 [to, rev_index, cap]。

    图规模很小（最多约 500 节点 / 1000 条原始边），这里用紧凑的
    列表邻接 + 累积式阻塞流 DFS，纯标准库即可做到亚毫秒~毫秒级。
    """

    __slots__ = ("n", "graph")

    def __init__(self, n: int):
        self.n = n
        self.graph: list[list[list[int]]] = [[] for _ in range(n)]

    def add_edge(self, u: int, v: int, cap: int) -> list[int]:
        forward = [v, len(self.graph[v]), cap]
        backward = [u, len(self.graph[u]), 0]
        self.graph[u].append(forward)
        self.graph[v].append(backward)
        return forward

    def max_flow(self, s: int, t: int, limit: int | None = None) -> int:
        if s == t:
            return 0
        n = self.n
        graph = self.graph
        total = 0
        big = 10**30
        while True:
            if limit is not None and total >= limit:
                return total
            level = [-1] * n
            level[s] = 0
            queue = [s]
            head = 0
            while head < len(queue):
                u = queue[head]
                head += 1
                next_level = level[u] + 1
                for arc in graph[u]:
                    if arc[2] > 0 and level[arc[0]] == -1:
                        level[arc[0]] = next_level
                        queue.append(arc[0])
            if level[t] == -1:
                return total
            ptr = [0] * n

            def dfs(u: int, pushed: int) -> int:
                if u == t:
                    return pushed
                sent_total = 0
                while ptr[u] < len(graph[u]) and sent_total < pushed:
                    arc = graph[u][ptr[u]]
                    v = arc[0]
                    if arc[2] > 0 and level[v] == level[u] + 1:
                        want = pushed - sent_total
                        if arc[2] < want:
                            want = arc[2]
                        sent = dfs(v, want)
                        if sent:
                            arc[2] -= sent
                            graph[v][arc[1]][2] += sent
                            sent_total += sent
                            if arc[2] > 0:
                                continue  # 该弧仍有容量，继续用
                    ptr[u] += 1
                return sent_total

            while True:
                if limit is not None:
                    remaining = limit - total
                    if remaining <= 0:
                        return total
                    pushed = dfs(s, min(big, remaining))
                else:
                    pushed = dfs(s, big)
                if not pushed:
                    break
                total += pushed
        return total


@dataclass
class _VarEdge:
    u: int
    v: int
    cap: int
    tag: tuple


class _Network:
    """一只核对单的时间展开网络（固定边已吸收为节点收支）。"""

    def __init__(self, init_total: dict, init_wrong: dict, bags: list[int],
                 totals: dict, ops: list[Op], measurements: list[Measurement]):
        self.bags = list(bags)
        self.T = len(ops)
        self.ops = list(ops)
        self.totals = totals
        self.invalid: str | None = None

        # 节点编号：S/K 两个汇总点 + 每袋每时点的 I/O 状态节点。
        keys: list[tuple] = [("S",), ("K",)]
        for i in self.bags:
            for t in range(self.T + 1):
                keys.append(("I", i, t))
                keys.append(("O", i, t))
        self.node_id = {key: idx for idx, key in enumerate(keys)}
        self.n_nodes = len(keys)
        self.s = self.node_id[("S",)]
        self.k = self.node_id[("K",)]

        # balance[x] = 固定流流入 - 固定流流出；
        # 可变边流量 g 必须满足 g_out - g_in = balance[x]。
        self.balance = [0] * self.n_nodes
        self.var_edges: list[_VarEdge] = []
        # 被清点固定的状态边 tag -> 固定错种数。
        self.fixed_state: dict[tuple, int] = {}

        measured: dict[tuple[int, int], int] = {}
        for m in measurements:
            if m.bag not in init_total:
                self.invalid = f"清点袋号 {m.bag} 未登记"
                return
            if not (0 <= m.after_step <= self.T):
                self.invalid = "清点时点超出倒袋步数"
                return
            if m.wrong < 0:
                self.invalid = "错种数为负"
                return
            total_here = totals[m.bag][m.after_step]
            if m.wrong > total_here:
                self.invalid = "清点错种数超过该袋当时总粒数"
                return
            key = (m.after_step, m.bag)
            if key in measured and measured[key] != m.wrong:
                self.invalid = "同一时点同一袋存在互相矛盾的清点值"
                return
            measured[key] = m.wrong

        total_wrong = sum(init_wrong[i] for i in self.bags)

        # 1) 初始错种固定供应：S -> I(i,0)，流量恒为初始错种数。
        for i in self.bags:
            self._add_fixed(self.s, self.node_id[("I", i, 0)], init_wrong[i])

        # 2) 状态边 E(i,t)：默认 [0, T_i^t]；被清点则固定为 m。
        for i in self.bags:
            for t in range(self.T + 1):
                u = self.node_id[("I", i, t)]
                v = self.node_id[("O", i, t)]
                tag = ("E", i, t)
                m = measured.get((t, i))
                if m is not None:
                    self.fixed_state[tag] = m
                    self._add_fixed(u, v, m)
                else:
                    self._add_var(u, v, totals[i][t], tag)

        # 3) 每一步的留存边与倒袋边。
        for k, op in enumerate(self.ops, start=1):
            if op.src not in init_total or op.dst not in init_total:
                self.invalid = "倒袋涉及未登记袋号"
                return
            if op.amount < 1:
                self.invalid = "倒袋粒数必须为正"
                return
            for i in self.bags:
                stay = totals[i][k - 1] - (op.amount if i == op.src else 0)
                if stay < 0:
                    self.invalid = f"第{k}次倒袋超过第{op.src}袋存量"
                    return
                self._add_var(
                    self.node_id[("O", i, k - 1)],
                    self.node_id[("I", i, k)],
                    stay,
                    ("H", k, i),
                )
            self._add_var(
                self.node_id[("O", op.src, k - 1)],
                self.node_id[("I", op.dst, k)],
                op.amount,
                ("P", k),
            )

        # 4) 终点边 O(i,T) -> K（流量即该袋最终错种数）与闭合边 K -> S。
        for i in self.bags:
            self._add_var(
                self.node_id[("O", i, self.T)],
                self.k,
                totals[i][self.T],
                ("F", i),
            )
        # 环流闭合：初始固定供应合计 total_wrong，闭合边流量必等于它，
        # 上界取 total_wrong 即可（total_wrong=0 时整张网只能全为 0）。
        self._add_var(self.k, self.s, total_wrong, ("C",))

    def _add_fixed(self, u: int, v: int, q: int) -> None:
        if q:
            self.balance[u] -= q
            self.balance[v] += q

    def _add_var(self, u: int, v: int, cap: int, tag: tuple) -> None:
        if cap < 0:
            self.invalid = "网络容量为负"
            return
        self.var_edges.append(_VarEdge(u, v, cap, tag))

    def feasible_solution(self):
        """求一个满足全部固定收支的整数可行流；不可行返回 None。"""
        if self.invalid is not None:
            return None
        dinic = _Dinic(self.n_nodes + 2)
        ss = self.n_nodes
        tt = self.n_nodes + 1
        arc_refs: list[list[int]] = []
        for e in self.var_edges:
            arc_refs.append(dinic.add_edge(e.u, e.v, e.cap))
        required = 0
        for x, b in enumerate(self.balance):
            if b > 0:
                dinic.add_edge(ss, x, b)
                required += b
            elif b < 0:
                dinic.add_edge(x, tt, -b)
        pushed = dinic.max_flow(ss, tt)
        if pushed != required:
            return None
        flows = [e.cap - arc[2] for e, arc in zip(self.var_edges, arc_refs)]
        return _Solution(self, flows)

    def feasible(self) -> bool:
        return self.feasible_solution() is not None


class _Solution:
    """一份可行流及其残量网络上的目标边极值查询。"""

    __slots__ = ("net", "flows", "_index")

    def __init__(self, net: _Network, flows: list[int]):
        self.net = net
        self.flows = flows
        self._index = {e.tag: idx for idx, e in enumerate(net.var_edges)}

    def range_of_state(self, bag: int, step: int) -> tuple[int, int]:
        """状态边 E(bag, step) 流量的精确 (下限, 上限)。"""
        tag = ("E", bag, step)
        fixed = self.net.fixed_state.get(tag)
        if fixed is not None:
            return fixed, fixed
        idx = self._index[tag]
        e = self.net.var_edges[idx]
        y0 = self.flows[idx]
        cap = e.cap
        if cap == 0:
            return 0, 0

        u, v = e.u, e.v

        # 上限：沿目标边正向增流，需在“去掉目标两条残量弧”的残量网中
        # 找一条 v -> u 的回流路径。只需知道回流是否达到正向余量。
        slack_up = cap - y0
        if slack_up == 0:
            hi = y0
        else:
            back = self._residual_maxflow(v, u, exclude=idx, limit=slack_up)
            hi = y0 + min(slack_up, back)

        # 下限：沿目标边反向减流，需找一条 u -> v 的回流路径。
        slack_dn = y0
        if slack_dn == 0:
            lo = 0
        else:
            forward = self._residual_maxflow(u, v, exclude=idx, limit=slack_dn)
            lo = y0 - min(slack_dn, forward)

        return int(lo), int(hi)

    def _residual_maxflow(self, src: int, dst: int, exclude: int,
                          limit: int | None = None) -> int:
        """在当前可行流的残量网上（排除第 exclude 条可变边的两个方向）求最大流。

        给出 limit 时求到该流量即提前返回（结果为 min(真实最大流, limit)）。
        """
        net = self.net
        dinic = _Dinic(net.n_nodes)
        for j, e in enumerate(net.var_edges):
            if j == exclude:
                continue
            g = self.flows[j]
            if e.cap - g > 0:  # 正向残量（可增）
                dinic.add_edge(e.u, e.v, e.cap - g)
            if g > 0:          # 反向残量（可减）
                dinic.add_edge(e.v, e.u, g)
        return dinic.max_flow(src, dst, limit=limit)


class Model:
    """一只核对单（bags + ops + measurements）对应的核算模型。"""

    def __init__(self, init_total_wrong: dict, ops, measurements):
        # init_total_wrong: {袋号: (初始总粒数, 初始错种数)}
        self.bags = sorted(init_total_wrong)
        self.init_total = {i: init_total_wrong[i][0] for i in self.bags}
        self.init_wrong = {i: init_total_wrong[i][1] for i in self.bags}
        self.ops = list(ops)
        self.measurements = list(measurements)
        self.T = len(self.ops)

        # totals[袋号][t] = 第 t 步之后该袋总粒数（完全确定，与错种分布无关）。
        self.totals = {i: [0] * (self.T + 1) for i in self.bags}
        for i in self.bags:
            self.totals[i][0] = self.init_total[i]
        for k, op in enumerate(self.ops, start=1):
            for i in self.bags:
                self.totals[i][k] = self.totals[i][k - 1]
            self.totals[op.src][k] -= op.amount
            self.totals[op.dst][k] += op.amount

        # 整单约束只在此整理一次；所有袋的上下限共用同一个可行流解。
        self._net = _Network(
            self.init_total, self.init_wrong, self.bags,
            self.totals, self.ops, self.measurements,
        )
        self._solution: _Solution | None = None
        self._solve_failed = False

    def total_at(self, bag: int, step: int) -> int:
        return self.totals[bag][step]

    def solution(self) -> _Solution | None:
        if self._solution is None and not self._solve_failed:
            sol = self._net.feasible_solution()
            if sol is None:
                self._solve_failed = True
            else:
                self._solution = sol
        return self._solution

    def is_feasible(self) -> bool:
        return self.solution() is not None

    def is_feasible_with(self, measurement: Measurement) -> bool:
        """在现有记录基础上追加一条补记，用同一套网络核算判断是否自洽。"""
        m = measurement
        if m.wrong < 0:
            return False
        if m.bag not in self.init_total:
            return False
        if not (0 <= m.after_step <= self.T):
            return False
        if m.wrong > self.total_at(m.bag, m.after_step):
            return False
        # 与已接受的同点清点值直接冲突（网络也会判，这里先快速拒绝）。
        for old in self.measurements:
            if (old.after_step == m.after_step and old.bag == m.bag
                    and old.wrong != m.wrong):
                return False
        candidate_net = _Network(
            self.init_total, self.init_wrong, self.bags,
            self.totals, self.ops, self.measurements + [m],
        )
        return candidate_net.feasible()

    def bag_range(self, bag: int) -> tuple[int, int]:
        """最后一步之后该袋错种数的精确 (下限, 上限)。"""
        sol = self.solution()
        if sol is None:
            raise RuntimeError("已有记录互相矛盾，模型不可行")
        return sol.range_of_state(bag, self.T)


def compute_results(model: Model) -> list[dict]:
    """各袋当前总粒数与错种数范围，按复查优先级排序。

    排序规则：错种下限降序；下限相同则上限降序；再相同按袋号升序，
    保证顺序稳定。只有错种上限为 0 的袋可放行。
    """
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
