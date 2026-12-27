"""Тесты замера. Пакет `bench` лежит в корне репозитория, а не в `src/`, поэтому корень добавляется в путь."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

