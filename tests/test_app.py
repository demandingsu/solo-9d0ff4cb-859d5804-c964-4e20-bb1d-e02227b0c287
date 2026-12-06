"""端到端测试：先分后合、补记后放行、冲突退回、输入校验。"""
import os
import sys
import tempfile

os.environ["DATABASE_PATH"] = os.path.join(tempfile.mkdtemp(prefix="seedcheck-"), "test.db")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

from app import create_app


@pytest.fixture()
def client():
    app = create_app()
    app.config.update(TESTING=True)
    with app.test_client() as c:
        yield c


def new_case(client, name="测试单"):
    r = client.post("/cases", data={"name": name})
    assert r.status_code == 302
    return int(r.headers["Location"].rstrip("/").split("/")[-1])


def set_bags(client, cid, bags):
    data = {}
    for i, (t, w) in enumerate(bags, start=1):
        data[f"total_{i}"] = t
        data[f"wrong_{i}"] = w
    return client.post(f"/case/{cid}/bags", data=data, follow_redirects=True)


def add_op(client, cid, src, dst, amount):
    return client.post(
        f"/case/{cid}/ops",
        data={"src": src, "dst": dst, "amount": amount},
        follow_redirects=True,
    )


def measure(client, cid, step, bag, wrong):
    return client.post(
        f"/case/{cid}/measure",
        data={"after_step": step, "bag": bag, "wrong": wrong},
        follow_redirects=True,
    )


def results(client, cid):
    r = client.get(f"/case/{cid}/results.json")
    assert r.status_code == 200
    return r.get_json()["results"]


def test_index_and_create_case(client):
    assert client.get("/").status_code == 200
    cid = new_case(client, "3号货架")
    r = client.get(f"/case/{cid}")
    assert r.status_code == 200
    assert "3号货架" in r.get_data(as_text=True)


def test_split_then_merge(client):
    """先分后合：1号分入2、3号，再全部合入4号，错种应全部确定在4号。"""
    cid = new_case(client, "先分后合")
    set_bags(client, cid, [(100, 10), (0, 0), (0, 0), (0, 0)])
    for src, dst, n in [(1, 2, 50), (1, 3, 50), (2, 4, 50), (3, 4, 50)]:
        r = add_op(client, cid, src, dst, n)
        assert "已登记" in r.get_data(as_text=True)
    rows = results(client, cid)
    by_bag = {r["bag"]: r for r in rows}
    assert (by_bag[4]["min_wrong"], by_bag[4]["max_wrong"]) == (10, 10)
    for b in (1, 2, 3):
        assert (by_bag[b]["min_wrong"], by_bag[b]["max_wrong"]) == (0, 0)
        assert by_bag[b]["releasable"]
    assert not by_bag[4]["releasable"]
    assert rows[0]["bag"] == 4 and rows[0]["priority"] == 1  # 4号嫌疑最大排第一
    html = client.get(f"/case/{cid}").get_data(as_text=True)
    assert "可放行" in html and "待复查" in html


def test_measure_then_release(client):
    """补记后放行：部分倒袋后两袋都有嫌疑，补记 1 号无误后 1 号放行。"""
    cid = new_case(client, "补记后放行")
    set_bags(client, cid, [(100, 10), (0, 0)])
    add_op(client, cid, 1, 2, 30)
    by_bag = {r["bag"]: r for r in results(client, cid)}
    assert not by_bag[1]["releasable"] and not by_bag[2]["releasable"]
    r = measure(client, cid, 1, 1, 0)
    assert "已补记" in r.get_data(as_text=True)
    by_bag = {r["bag"]: r for r in results(client, cid)}
    assert (by_bag[1]["min_wrong"], by_bag[1]["max_wrong"]) == (0, 0)
    assert by_bag[1]["releasable"]  # 上限为 0 → 放行
    assert (by_bag[2]["min_wrong"], by_bag[2]["max_wrong"]) == (10, 10)
    assert not by_bag[2]["releasable"]


def test_measure_on_one_bag_releases_another(client):
    """补记清点的是 2 号袋，却把 1 号袋的上限压到 0：别袋放行同样由整单核算决定。"""
    cid = new_case(client, "清点别袋放行")
    set_bags(client, cid, [(10, 5), (0, 0), (0, 0)])
    add_op(client, cid, 1, 2, 6)
    add_op(client, cid, 2, 3, 3)
    before = {r["bag"]: r for r in results(client, cid)}
    assert (before[1]["min_wrong"], before[1]["max_wrong"]) == (0, 4)
    assert not before[1]["releasable"]
    # 第1次倒袋后清点 2 号袋错种=5：第一次倒出全部 5 个错种。
    r = measure(client, cid, 1, 2, 5)
    assert "已补记" in r.get_data(as_text=True)
    after = {r["bag"]: r for r in results(client, cid)}
    assert (after[1]["min_wrong"], after[1]["max_wrong"]) == (0, 0)
    assert after[1]["releasable"]            # 被放行的是未被清点的 1 号袋
    assert (after[2]["min_wrong"], after[2]["max_wrong"]) == (2, 3)
    assert (after[3]["min_wrong"], after[3]["max_wrong"]) == (2, 3)
    assert [r["bag"] for r in results(client, cid)] == [2, 3, 1]


def test_conflicting_measure_rejected(client):
    """冲突退回：与初始数据或已接受补记矛盾的补记被退回，原结果不变。"""
    cid = new_case(client, "冲突退回")
    set_bags(client, cid, [(100, 10), (0, 0)])
    add_op(client, cid, 1, 2, 30)
    measure(client, cid, 1, 1, 0)  # 已接受：第1步后1号错种=0
    before = results(client, cid)
    # 与已接受补记冲突（2号必然是10）
    r = measure(client, cid, 1, 2, 3)
    assert "相抵触" in r.get_data(as_text=True)
    # 与初始数据冲突（初始1号就是10）
    r = measure(client, cid, 0, 1, 5)
    assert "相抵触" in r.get_data(as_text=True)
    # 超出该袋当时总粒数
    r = measure(client, cid, 1, 2, 31)
    assert "不可能是 31" in r.get_data(as_text=True)
    assert results(client, cid) == before  # 原结果保持不变
    # 一致的补记仍可接受
    r = measure(client, cid, 1, 2, 10)
    assert "已补记" in r.get_data(as_text=True)


def test_op_validation(client):
    cid = new_case(client, "倒袋校验")
    set_bags(client, cid, [(10, 2), (0, 0)])
    r = add_op(client, cid, 1, 2, 11)
    assert "倒不出" in r.get_data(as_text=True)  # 超过现有粒数
    r = add_op(client, cid, 1, 1, 5)
    assert "不能相同" in r.get_data(as_text=True)  # 自倒自
    r = add_op(client, cid, 1, 2, 0)
    assert "不能小于 1" in r.get_data(as_text=True)  # 倒 0 粒
    assert results(client, cid)  # 非法倒袋均未生效
    r = add_op(client, cid, 1, 2, 10)
    assert "已登记" in r.get_data(as_text=True)
    r = add_op(client, cid, 1, 2, 1)
    assert "倒不出" in r.get_data(as_text=True)  # 已倒空


def test_bag_validation_and_lock(client):
    cid = new_case(client, "袋子校验")
    r = set_bags(client, cid, [(10, 11)])  # 错种超过总数
    assert "不能超过总粒数" in r.get_data(as_text=True)
    # 袋号不连续（只填第1、3袋）
    r = client.post(
        f"/case/{cid}/bags",
        data={"total_1": 10, "wrong_1": 1, "total_3": 5, "wrong_3": 0},
        follow_redirects=True,
    )
    assert "连续填写" in r.get_data(as_text=True)
    set_bags(client, cid, [(10, 2), (5, 0)])
    add_op(client, cid, 1, 2, 3)
    r = set_bags(client, cid, [(10, 2), (5, 0)])  # 有倒袋记录后锁定
    assert "已锁定" in r.get_data(as_text=True)


def test_reset_case(client):
    cid = new_case(client, "重置")
    set_bags(client, cid, [(10, 2), (0, 0)])
    add_op(client, cid, 1, 2, 5)
    r = client.post(f"/case/{cid}/reset", follow_redirects=True)
    assert "已清空" in r.get_data(as_text=True)
    assert results(client, cid) == []
