"""Flask 核对页：豆种混装后各袋错种数范围核对。"""
import os
import time

from flask import (
    Flask,
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)

import db as dbmod
from solver import (
    MAX_BAGS,
    MAX_OPS,
    SOLVER_ID,
    Measurement,
    Model,
    Op,
    compute_results,
)


def create_app():
    app = Flask(__name__)
    app.secret_key = os.environ.get("SECRET_KEY", "seedcheck-dev-key")
    dbmod.init_db()
    app.teardown_appcontext(dbmod.close_db)

    def parse_int(raw, field, errors, lo=None, hi=None):
        try:
            v = int(str(raw).strip())
        except (TypeError, ValueError):
            errors.append(f"{field}必须是整数。")
            return None
        if lo is not None and v < lo:
            errors.append(f"{field}不能小于 {lo}。")
            return None
        if hi is not None and v > hi:
            errors.append(f"{field}不能大于 {hi}。")
            return None
        return v

    def load_case_or_404(cid):
        db = dbmod.get_db()
        case = db.execute("SELECT * FROM cases WHERE id=?", (cid,)).fetchone()
        if case is None:
            abort(404)
        bags = {
            r["bag_no"]: (r["init_total"], r["init_wrong"])
            for r in db.execute(
                "SELECT * FROM bags WHERE case_id=? ORDER BY bag_no", (cid,)
            )
        }
        ops = [
            Op(r["src"], r["dst"], r["amount"])
            for r in db.execute(
                "SELECT * FROM ops WHERE case_id=? ORDER BY seq", (cid,)
            )
        ]
        ms_rows = db.execute(
            "SELECT * FROM measurements WHERE case_id=? ORDER BY id", (cid,)
        ).fetchall()
        ms = [Measurement(r["after_step"], r["bag_no"], r["wrong"]) for r in ms_rows]
        return case, bags, ops, ms, ms_rows

    @app.get("/")
    def index():
        db = dbmod.get_db()
        cases = db.execute(
            """
            SELECT c.*,
              (SELECT COUNT(*) FROM bags  b WHERE b.case_id = c.id) AS bag_count,
              (SELECT COUNT(*) FROM ops   o WHERE o.case_id = c.id) AS op_count,
              (SELECT COUNT(*) FROM measurements m WHERE m.case_id = c.id) AS ms_count
            FROM cases c ORDER BY c.id DESC
            """
        ).fetchall()
        return render_template("index.html", cases=cases)

    @app.post("/cases")
    def create_case():
        name = (request.form.get("name") or "").strip() or "未命名核对单"
        db = dbmod.get_db()
        cur = db.execute("INSERT INTO cases(name) VALUES (?)", (name,))
        db.commit()
        return redirect(url_for("case_page", cid=cur.lastrowid))

    @app.get("/case/<int:cid>")
    def case_page(cid):
        case, bags, ops, ms, ms_rows = load_case_or_404(cid)
        model = Model(bags, ops, ms) if bags else None
        results = None
        calc_ms = None
        calc_error = None
        if model is not None:
            # 一次核算：整单约束在 Model 内只整理一遍，各袋上下限共用同一可行流。
            t0 = time.perf_counter()
            try:
                results = compute_results(model)
            except RuntimeError as exc:  # 正常写入路径已保证记录自洽，这里做兜底
                calc_error = str(exc)
            calc_ms = (time.perf_counter() - t0) * 1000
        locked = bool(ops) or bool(ms)
        prefill = {
            i: {"total": bags[i][0], "wrong": bags[i][1]} if i in bags else None
            for i in range(1, MAX_BAGS + 1)
        }
        bag_rows = [
            {"no": i, "total": bags[i][0], "wrong": bags[i][1]} for i in sorted(bags)
        ]
        ms_view = [
            {
                "step": r["after_step"],
                "bag": r["bag_no"],
                "wrong": r["wrong"],
                "created_at": r["created_at"],
            }
            for r in ms_rows
        ]
        return render_template(
            "case.html",
            case=case,
            bags=bags,
            bag_rows=bag_rows,
            prefill=prefill,
            ops=ops,
            ms_view=ms_view,
            results=results,
            calc_ms=calc_ms,
            calc_error=calc_error,
            solver_id=SOLVER_ID,
            locked=locked,
            max_bags=MAX_BAGS,
            max_ops=MAX_OPS,
        )

    @app.post("/case/<int:cid>/bags")
    def save_bags(cid):
        case, bags, ops, ms, _ = load_case_or_404(cid)
        if ops or ms:
            flash("已有倒袋或补记记录，初始数据已锁定；如需重来请点“清空重填”。", "error")
            return redirect(url_for("case_page", cid=cid))
        errors = []
        parsed = {}
        for i in range(1, MAX_BAGS + 1):
            raw_t = (request.form.get(f"total_{i}") or "").strip()
            raw_w = (request.form.get(f"wrong_{i}") or "").strip()
            if not raw_t and not raw_w:
                continue
            t = parse_int(raw_t, f"第{i}袋总粒数", errors, lo=0)
            w = parse_int(raw_w, f"第{i}袋错种数", errors, lo=0)
            if t is not None and w is not None:
                if w > t:
                    errors.append(f"第{i}袋错种数不能超过总粒数。")
                else:
                    parsed[i] = (t, w)
        if parsed and sorted(parsed) != list(range(1, len(parsed) + 1)):
            errors.append("袋号必须从第 1 袋开始连续填写，中间不能留空行。")
        if not parsed:
            errors.append("至少填写一只袋。")
        if errors:
            for e in errors:
                flash(e, "error")
            return redirect(url_for("case_page", cid=cid))
        db = dbmod.get_db()
        db.execute("DELETE FROM bags WHERE case_id=?", (cid,))
        db.executemany(
            "INSERT INTO bags(case_id, bag_no, init_total, init_wrong) VALUES (?,?,?,?)",
            [(cid, i, t, w) for i, (t, w) in sorted(parsed.items())],
        )
        db.commit()
        flash(f"已保存 {len(parsed)} 只袋的初始数据。", "ok")
        return redirect(url_for("case_page", cid=cid))

    @app.post("/case/<int:cid>/ops")
    def add_op(cid):
        case, bags, ops, ms, _ = load_case_or_404(cid)
        if not bags:
            flash("请先保存袋子初始数据。", "error")
            return redirect(url_for("case_page", cid=cid))
        if len(ops) >= MAX_OPS:
            flash(f"最多登记 {MAX_OPS} 次倒袋。", "error")
            return redirect(url_for("case_page", cid=cid))
        errors = []
        src = parse_int(request.form.get("src"), "来源袋号", errors)
        dst = parse_int(request.form.get("dst"), "目标袋号", errors)
        amount = parse_int(request.form.get("amount"), "倒粒数", errors, lo=1)
        if not errors:
            if src not in bags or dst not in bags:
                errors.append("来源袋和目标袋必须是已登记的袋号。")
            elif src == dst:
                errors.append("来源袋和目标袋不能相同。")
            else:
                avail = Model(bags, ops, ms).total_at(src, len(ops))
                if amount > avail:
                    errors.append(
                        f"第{src}袋当前只有 {avail} 粒，倒不出 {amount} 粒。"
                    )
        if errors:
            for e in errors:
                flash(e, "error")
        else:
            db = dbmod.get_db()
            db.execute(
                "INSERT INTO ops(case_id, seq, src, dst, amount) VALUES (?,?,?,?,?)",
                (cid, len(ops) + 1, src, dst, amount),
            )
            db.commit()
            flash(
                f"已登记第 {len(ops) + 1} 次倒袋：第{src}袋 → 第{dst}袋，{amount} 粒。",
                "ok",
            )
        return redirect(url_for("case_page", cid=cid))

    @app.post("/case/<int:cid>/measure")
    def add_measurement(cid):
        case, bags, ops, ms, _ = load_case_or_404(cid)
        if not bags:
            flash("请先保存袋子初始数据。", "error")
            return redirect(url_for("case_page", cid=cid))
        errors = []
        step = parse_int(request.form.get("after_step"), "时点", errors, lo=0, hi=len(ops))
        bag = parse_int(request.form.get("bag"), "袋号", errors)
        wrong = parse_int(request.form.get("wrong"), "错种数", errors, lo=0)
        if not errors and bag not in bags:
            errors.append("该袋号不存在。")
        if not errors:
            model = Model(bags, ops, ms)
            m = Measurement(after_step=step, bag=bag, wrong=wrong)
            limit = model.total_at(bag, step)
            if wrong > limit:
                errors.append(
                    f"第{step}步后第{bag}袋总共只有 {limit} 粒，错种数不可能是 {wrong}。"
                )
            elif not model.is_feasible_with(m):
                errors.append(
                    f"补记与已有记录相抵触（第{step}步后第{bag}袋错种数={wrong} 不成立），"
                    "已退回，原结果保持不变。"
                )
        if errors:
            for e in errors:
                flash(e, "error")
        else:
            db = dbmod.get_db()
            db.execute(
                "INSERT INTO measurements(case_id, after_step, bag_no, wrong) VALUES (?,?,?,?)",
                (cid, step, bag, wrong),
            )
            db.commit()
            flash(
                f"已补记：第{step}步后第{bag}袋错种数 = {wrong}，各袋范围已重算。", "ok"
            )
        return redirect(url_for("case_page", cid=cid))

    @app.post("/case/<int:cid>/reset")
    def reset_case(cid):
        db = dbmod.get_db()
        for table in ("measurements", "ops", "bags"):
            db.execute(f"DELETE FROM {table} WHERE case_id=?", (cid,))
        db.commit()
        flash("已清空该核对单的全部记录，可以重新填写。", "ok")
        return redirect(url_for("case_page", cid=cid))

    @app.get("/case/<int:cid>/results.json")
    def results_json(cid):
        case, bags, ops, ms, _ = load_case_or_404(cid)
        if not bags:
            return jsonify(
                {"case": cid, "solver": SOLVER_ID, "feasible": True, "results": []}
            )
        model = Model(bags, ops, ms)
        t0 = time.perf_counter()
        try:
            results = compute_results(model)
        except RuntimeError as exc:
            # 记录互相矛盾时（正常补记入口已拦截）显式报告，而不是 500。
            return jsonify(
                {
                    "case": cid,
                    "solver": SOLVER_ID,
                    "feasible": False,
                    "error": str(exc),
                    "results": [],
                }
            )
        calc_ms = (time.perf_counter() - t0) * 1000
        return jsonify(
            {
                "case": cid,
                "solver": SOLVER_ID,
                "feasible": True,
                "compute_ms": round(calc_ms, 3),
                "results": results,
            }
        )

    return app


app = create_app()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
