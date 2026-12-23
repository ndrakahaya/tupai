import unittest

from pages import page, page_count


class PagesTest(unittest.TestCase):
    def test_page_count(self):
        self.assertEqual(page_count(range(10), 3), 4)

    def test_second_page(self):
        self.assertEqual(page(list("abcdefg"), 2, 3), ["d", "e", "f"])
