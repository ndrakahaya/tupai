import re
import subprocess
import sys
from pathlib import Path

import shop
from shop import prices

assert shop.total_price([(1, 2)]) == 2
assert prices.recalculate([(1, 2)]) == 2, "recalculate is a different function"
assert not hasattr(prices, "calc")
assert not hasattr(shop, "calc")
for path in Path().rglob("*.py"):
    assert not re.search(r"\bcalc\b", path.read_text()), f"{path} still says calc"
output = subprocess.run([sys.executable, "main.py"], capture_output=True, text=True, check=True)
assert output.stdout == "18.0\ntotal: 20.00\n"
