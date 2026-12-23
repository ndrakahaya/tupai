"""Split a list into numbered pages. The first page is number 1."""


def page_count(items, size):
    return (len(items) + size - 1) // size


def page(items, number, size):
    if size < 1:
        raise ValueError("size must be at least 1")
    if not 1 <= number <= max(1, page_count(items, size)):
        raise IndexError(f"there is no page {number}")
    start = (number - 1) * size
    return items[start : start + size]
