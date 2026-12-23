"""Shared transaction boundary and domain errors."""
from __future__ import annotations

from functools import wraps
from datetime import datetime
from typing import Any, Dict, Optional


class AppError(Exception):
    def __init__(self, status_code: int, message: str, detail: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.detail = detail or {}


def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def atomic(fn):
    @wraps(fn)
    def transaction(self, *args, **kwargs):
        if self.conn.in_transaction:
            return fn(self, *args, **kwargs)
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            return fn(self, *args, **kwargs)

    return transaction
