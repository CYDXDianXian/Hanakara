"""繁简转换：基于 OpenCC 的纯 Python 实现（Apache-2.0，词典随包内置）。

延迟初始化：没点「繁简」就不加载词典，不影响启动。
"""
from __future__ import annotations

from functools import lru_cache


@lru_cache(maxsize=1)
def _s2t():
    from opencc import OpenCC
    return OpenCC("s2t")


@lru_cache(maxsize=1)
def _t2s():
    from opencc import OpenCC
    return OpenCC("t2s")


def to_traditional(text: str) -> str:
    return _s2t().convert(text)


def to_simplified(text: str) -> str:
    return _t2s().convert(text)
