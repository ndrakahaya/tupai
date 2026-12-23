from shop import total_price
from shop.report import report

if __name__ == "__main__":
    lines = [(2.5, 4), (10, 1)]
    print(total_price(lines, discount=10))
    print(report("total", lines))
