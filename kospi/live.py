"""실시간 시세 읽기. 수집 코드는 개인용(Mac)으로만 쓰고 공개 저장소에는 넣지 않는다.

이 파일은 껍데기라서 항상 빈 값을 돌려주고, 앱은 저장된 일별 데이터만 보여준다.
"""
from __future__ import annotations

AVAILABLE = False


def index_quotes() -> dict:
    return {}


def stock_quotes(codes) -> dict:
    return {}


def macro_history():
    """최근 10년 이상의 VIX·미 10년물 일별 값(Date, VIX, US10Y). 껍데기라서 None."""
    return None
