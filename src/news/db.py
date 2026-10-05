from __future__ import annotations

import os

import psycopg
from psycopg.rows import dict_row

DEFAULT_URL = "postgresql://news:news@localhost:5432/news"


def connect() -> psycopg.Connection:
    return psycopg.connect(os.environ.get("DATABASE_URL", DEFAULT_URL),
                           row_factory=dict_row, autocommit=True)
