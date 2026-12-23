from shop import prices

FORMULAS = {"total": "calc"}


def report(name, lines):
    formula = getattr(prices, FORMULAS[name])
    return f"{name}: {formula(lines):.2f}"
