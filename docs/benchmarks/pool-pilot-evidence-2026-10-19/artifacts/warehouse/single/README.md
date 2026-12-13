# warehouse — SQLite 库存与订单系统

Python 3.12 **标准库**实现的跨模块 SQLite 库存/订单系统。入口：

```python
from warehouse import Inventory
```

## 模块结构

| 文件 | 职责 |
|---|---|
| `warehouse/__init__.py` | 包入口，仅导出 `Inventory`；导入无副作用、不创建文件 |
| `warehouse/db.py` | 持久层：连接工厂、WAL/忙超时配置、表结构（`stock` / `orders` / `order_items` / `restock_ops`） |
| `warehouse/store.py` | 业务层：`Inventory` 全部 API、参数校验、事务与幂等语义 |
| `warehouse/cli.py` | 命令行接口（参数解析、JSON 输出、退出码） |
| `warehouse/__main__.py` | `python -m warehouse` 入口 |
| `test_warehouse.py` | 离线 unittest 测试套件（数据库全部建在系统临时目录） |

## API

`Inventory(db_path)` — 显式传入数据库文件路径（父目录需存在）。构造时创建文件与表；
导入模块不创建任何文件。每次操作真实落盘，多个实例/线程/进程可同时操作同一个库；
单个实例的方法按串行使用设计（内部每次操作独立开短连接，天然跨线程安全）。

| 方法 | 说明 |
|---|---|
| `restock(sku, qty, op_id)` | 增加可用库存。相同 `op_id` 且 sku/qty 相同 → 幂等不再加；内容不同 → `ValueError` |
| `place(order_id, items)` | 一个事务内原子扣减全部 SKU 并创建 `open` 订单；任一不足则整体不变；未见 SKU 视库存 0。同 `order_id` 同 `items`（字典顺序无关）幂等且不再次扣减；不同 `items` → `ValueError` |
| `cancel(order_id)` | 仅 `open → cancelled` 并全量归还；重复 cancel 幂等；对 fulfilled 订单 → `ValueError` |
| `fulfill(order_id)` | 仅 `open → fulfilled`（不归还库存）；重复 fulfill 幂等；对 cancelled 订单 → `ValueError` |
| `get_order(order_id)` | 返回 `{"state": "open\|cancelled\|fulfilled", "items": {sku: qty}}` |
| `snapshot()` | 仅返回 `{"stock": {sku: 可用整数}, "orders": {order_id: get_order 结果}}`；保留曾补货 SKU 的 0 库存 |

校验规则：`sku`/`op_id`/`order_id` 必须为非空 `str`（不做裁剪）；`qty` 必须为正整数且
拒绝 `bool`；`items` 必须为非空 `dict`（键为 sku、值为 qty）。类型不符 → `TypeError`；
空值 / 非正数量 / 重复 ID 内容冲突 / 非法状态流转 / 库存不足 → `ValueError`；
`get_order`/`cancel`/`fulfill` 订单不存在 → `KeyError`。所有校验发生在开库之前；
所有失败操作整单回滚；返回对象均为新建副本，修改不影响存储。

## 并发与持久化

- 每个写操作在 `BEGIN IMMEDIATE` 事务内完成“读取—判断—写入”，写锁前置获取；
  配合 30s `busy_timeout` 与 WAL 模式，竞争写方排队等待而非报锁错误。
- 因此并发 `place` 绝不超卖；库存不足的竞争方收到业务 `ValueError`，
  不会泄漏 `sqlite3.OperationalError`。
- 连接按操作短开短关：调用间隙不占用文件句柄（Windows 下可正常删除数据库文件），
  进程崩溃前已提交的数据持久，重建 `Inventory` 后历史仍在。

## 命令行

```
python -m warehouse DB_PATH snapshot
```

成功时向 stdout 输出一行 JSON（与 `snapshot()` 结果等值，ASCII 转义形式），退出码 0；
任何错误（参数错误、库文件不存在、损坏等）输出到 stderr 且退出码非 0。

## 运行验证

```
python smoke.py              # 冒烟（不改动的既有脚本）
python -m unittest test_warehouse -v   # 本仓库测试套件（27 个用例）
```

测试覆盖：参数校验、幂等（restock/place/cancel/fulfill）、原子回滚、状态机非法流转、
KeyError、快照形状与 0 库存保留、返回副本隔离、跨实例历史、导入不建文件、
并发 place 不超卖、并发 place+cancel 库存守恒、CLI 成功与错误路径。
