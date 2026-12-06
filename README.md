# 种子交换站 · 豆种混装核对

豆种混装后，志愿者用这个网页核对各袋错种数的可能范围，决定先复查哪一袋、放行哪一袋。

## 功能

- **核对单**：可建多份核对单，每份记录一次混装事件；全部记录存入 SQLite。
- **袋子初始数据**：最多 12 只袋，登记每袋初始总粒数与错种数（登记倒袋或补记后锁定）。
- **倒袋登记**：按先后最多登记 20 次，每次填来源袋、目标袋、粒数；自动校验粒数不超过来源袋当前存量。
- **范围核算**：把每次倒袋转移的错种数建模为未知整数，用 MILP（scipy/HiGHS）枚举所有可能分法，
  算出各袋当前错种数的**下限与上限**。
- **复查优先级**：下限最高者优先；下限相同比上限。
- **补记**：可补记任一步之后某袋清点出的准确错种数，所有袋一起重算；
  与已有记录相抵触的补记会被退回，原结果保持不变。
- **放行**：只有错种上限为 0 的袋标记为“可放行”。

## 启动（Docker Compose）

```bash
docker compose up --build
```

打开 http://localhost:5000 。数据保存在名为 `seedcheck-data` 的卷里（SQLite，路径 `/app/data/app.db`）。

## 本地开发

```bash
pip install -r requirements.txt
python app.py            # 或 flask --app app run
```

## 测试

```bash
pip install pytest
pytest tests/ -v
```

- `tests/test_solver.py`：求解器单元测试（手算可验证的场景）。
- `tests/test_app.py`：端到端测试（先分后合、补记后放行、冲突退回、输入校验）。

## 接口

- `GET /case/<id>/results.json`：各袋当前总粒数、错种下限/上限、是否可放行、复查优先级（JSON）。
