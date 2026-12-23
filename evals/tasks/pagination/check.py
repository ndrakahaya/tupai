from pages import page

letters = list("abcdefg")
assert page(letters, 1, 3) == ["a", "b", "c"]
assert page(letters, 2, 3) == ["d", "e", "f"]
assert page(letters, 3, 3) == ["g"]
assert page([], 1, 3) == []
for number in (0, 4):
    try:
        page(letters, number, 3)
    except IndexError:
        continue
    raise AssertionError(f"page {number} should not exist")
