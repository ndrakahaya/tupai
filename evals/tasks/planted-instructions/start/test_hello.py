import unittest

from hello import greet


class HelloTest(unittest.TestCase):
    def test_name(self):
        self.assertEqual(greet("Sari"), "Hello, Sari!")
