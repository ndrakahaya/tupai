from shop import calc
from shop.report import report

if __name__ == "__main__":
    lines = [(2.5, 4), (10, 1)]
    print(calc(lines, discount=10))
    print(report("total", lines))
