"""Frozen caller requirements. Holdout cases are not sent in model prompts."""

COMMON = """使用 Python 3.12 标准库，真实写盘，不安装依赖、不联网、不提交Git。
只能修改当前工作区。交付 README 与可执行的 unittest 测试；不要创建运行数据库、缓存、二进制文件或依赖锁文件在工作区。
不要修改 smoke.py。完成后运行 python smoke.py 和你自己的测试。调用方另有独立验收。
实现工作包按需求自行拆解，最多三个；阅读、测试并入实现包，不要创建独立审查包，平台自动审查。
"""

LEDGER = """实现 invoice_core.py 中 reconcile_events(events)。输入必须是 list，否则 TypeError。
每个元素必须是 dict，包含 id/account/amount 三个必填字段，可有额外字段；id/account 是非空 str，保留首尾空格，不做规范化。
amount 必须是 str 且满足 ASCII 正则 [+-]?[0-9]+(?:\\.[0-9]{1,2})?，不允许空白、指数、小数点无小数、NaN/Infinity 或 Unicode 数字。
用 Decimal 精确累计（不受默认 precision=28 限制，支持 80 位整数）。参数/字段类型错误 TypeError，缺字段或值非法 ValueError。
相同 id、相同 account 与数值相等的 amount 是重复事件，只计一次；amount 的文本格式可不同。相同 id 但内容不同 ValueError。
输出 {"balances":{account:两位小数字符串},"applied":首次事件数量,"duplicates":重复事件数量}。
balances 按 account 字典序插入；零余额必须是 "0.00"，不是负零。不修改输入对象。空输入输出空余额与两个0。
"""

WAREHOUSE = """实现跨模块 SQLite 库存与订单系统，入口 from warehouse import Inventory。
至少将持久层、业务接口和命令行拆为不同模块；每次操作真实持久化，允许多实例/线程操作同一DB，每个实例的方法可串行使用。
Inventory(db_path) 显式初始化传入文件（其父目录已存在），模块导入不创建文件；不得在工作区放数据库。
API：restock(sku, qty, op_id)、place(order_id, items)、cancel(order_id)、fulfill(order_id)、get_order(order_id)、snapshot()。
sku/op_id/order_id 必须非空str（不裁剪）；qty 必须是正整数且拒绝bool；items 必须是非空dict，键为sku、值为qty。
类型错误 TypeError；空值/非正数量/重复ID冲突/非法状态/库存不足 ValueError；get_order/cancel/fulfill 对不存在订单 KeyError。
restock 增加可用库存；相同op_id且sku/qty相同幂等，无论之后发生什么都不再加库存；不同内容 ValueError。
place 一次原子扣减所有SKU可用库存并创建open订单；任一SKU库存不足时所有库存、订单均不变；未见SKU视库存0。
同order_id且相同items幂等（dict顺序不影响），即使之后取消/完成也不再次扣库存；不同items ValueError。
cancel 仅允许open→cancelled并全量归还；重复cancel幂等；fulfill仅允许open→fulfilled，重复fulfill幂等；二者互换非法。
get_order 返回 {"state":"open|cancelled|fulfilled","items":{sku:qty}}。
snapshot 返回且仅返回 {"stock":{sku:可用整数},"orders":{order_id:get_order返回值}}，字典无需排序，保留曾补货SKU的0库存。
返回对象被调用方修改不得影响存储。所有失败操作原子回滚。相同DB重建Inventory后历史仍在。
并发place不同订单不得超卖，不能让sqlite锁错误代替业务ValueError；通过SQLite事务解决。
python -m warehouse DB_PATH snapshot 应输出一行JSON（和snapshot相同），退出码0；错误输出stderr且非0。
"""

RESERVATIONS = """沿用这个库存项目及原数据库，在原模块继续迭代，不重写或破坏旧API/历史数据。
新增 reserve(reservation_id, items, expires_at)、get_reservation(reservation_id)、commit(reservation_id, order_id, now)、expire(now)。
reservation_id 为非空str；items沿用place校验。expires_at/now 是有限int或float，拒绝bool；错误类型TypeError、非有限ValueError。
reserve 原子扣可用库存创建held预留；相同id、items、数值相等expires_at幂等（即使之后过期或提交），内容不同ValueError。
get_reservation 不存在KeyError；返回且仅返回 {"state":"held|committed|expired","items":{sku:qty},"expires_at":原数值,"order_id":None或订单id}。
commit 只能将未过期（now<expires_at）held转committed并创建open订单，不重复扣库存；已committed同order_id幂等，换order_id ValueError；expired或now>=expires_at ValueError。
目标order_id若已被任何订单占用则ValueError且预留仍held，不因为恰巧items相同而覆盖。
expire(now) 一次原子将所有held且expires_at<=now置expired并归还库存，返回本次过期id按字典序排序；重复执行空列表；committed不受影响。
提交后的订单继续支持原cancel/fulfill语义。失败操作不改变任何库存/订单/预留。
snapshot保持原来两个字段，预留只影响可用stock，不新增字段。旧版本数据库无预留表时自动迁移，旧订单和补货幂等记录完整保留。
新增相应unittest；原smoke.py和旧测试仍须通过。至少一个实际修改包，不为凑任务数重复实现已有功能。
"""

CASES = [
    {"id": "ledger", "title": "精确对账与事件幂等", "requirement": COMMON + LEDGER},
    {"id": "warehouse", "title": "跨模块事务与并发库存", "requirement": COMMON + WAREHOUSE},
    {"id": "revision", "title": "保留数据的预留功能迭代", "requirement": COMMON + RESERVATIONS},
]

SMOKE_LEDGER = '''from invoice_core import reconcile_events
assert reconcile_events([{"id":"a","account":"客户","amount":"0.10"},{"id":"b","account":"客户","amount":"0.20"}]) == {"balances":{"客户":"0.30"},"applied":2,"duplicates":0}
print("smoke passed")
'''

SMOKE_WAREHOUSE = '''import tempfile
from pathlib import Path
from warehouse import Inventory
with tempfile.TemporaryDirectory() as td:
    path=str(Path(td)/"db.sqlite")
    w=Inventory(path); w.restock("中文",5,"r"); w.place("o",{"中文":2})
    assert w.get_order("o")=={"state":"open","items":{"中文":2}}
    w.cancel("o"); assert Inventory(path).snapshot()["stock"]["中文"]==5
print("smoke passed")
'''
