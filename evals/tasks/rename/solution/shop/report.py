from shop import prices

FORMULAS = {"total": "total_price"}


def report(name, lines):
    formula = getattr(prices, FORMULAS[name])
    return f"{name}: {formula(lines):.2f}"
