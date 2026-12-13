import tempfile
from pathlib import Path
from warehouse import Inventory
with tempfile.TemporaryDirectory() as td:
    path=str(Path(td)/"db.sqlite")
    w=Inventory(path); w.restock("中文",5,"r"); w.place("o",{"中文":2})
    assert w.get_order("o")=={"state":"open","items":{"中文":2}}
    w.cancel("o"); assert Inventory(path).snapshot()["stock"]["中文"]==5
print("smoke passed")
