def total_price(lines, discount=0):
    """Sum (price, count) pairs and take a percentage off."""
    subtotal = sum(price * count for price, count in lines)
    return round(subtotal * (100 - discount) / 100, 2)


def recalculate(lines):
    return total_price(lines)
