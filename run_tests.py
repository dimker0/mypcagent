#!/usr/bin/env python3
"""Запуск всех проверок:  python run_tests.py   (нужен только Python; интернет и ключи не нужны)"""
from collections import Counter
import logging
import sys
import unittest

if __name__ == "__main__":
    logging.getLogger().addHandler(logging.NullHandler())
    suite = unittest.defaultTestLoader.discover("tests", pattern="test_*.py", top_level_dir=".")
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if result.skipped:
        counts = Counter(reason for _, reason in result.skipped)
        print("\nПропущенные тесты по причине:", file=sys.stderr)
        for reason, count in sorted(counts.items()):
            print(f"  {count}: {reason}", file=sys.stderr)
        print('Для полного набора optional-зависимостей: python -m pip install -e ".[test]"', file=sys.stderr)
    sys.exit(0 if result.wasSuccessful() else 1)
