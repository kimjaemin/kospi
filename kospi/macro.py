"""시장 지표: 공포지수(VIX)와 미국 10년물 국채금리의 일별 값. data/macro.csv 에 보관한다.

원본은 미국 세인트루이스 연준 FRED의 공개 CSV(로그인·키 불필요)다.
- VIXCLS: Cboe 변동성지수(VIX) 종가
- DGS10: 미국 국채 10년 만기 수익률(%, 미 재무부 고시)
FRED에는 보통 1~2 영업일 늦게 올라온다. 그 사이의 값은 실시간 시세(kospi/live.py)가 메운다.
"""
from __future__ import annotations

import io
import time
from pathlib import Path

import pandas as pd
import requests

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
MACRO_FILE = DATA_DIR / "macro.csv"
FRED_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv"
SERIES = {
    "VIX": {"fred": "VIXCLS", "name": "공포지수 (VIX)", "unit": "", "digits": 2},
    "US10Y": {"fred": "DGS10", "name": "미국 10년물 국채금리", "unit": "%", "digits": 2},
}
COLS = ["Date", *SERIES]
KEEP_YEARS = 12  # 10년 평균을 내고도 여유가 있게 보관
YEARS = 10


def fetch_fred(series_id: str, start: str, timeout: int = 15, retries: int = 2) -> pd.Series:
    """FRED 일별 값. 휴일은 비어 있어 뺀다."""
    for i in range(retries):
        try:
            r = requests.get(FRED_URL, params={"id": series_id, "cosd": start},
                             headers={"User-Agent": "kospi-analyzer"}, timeout=timeout)
            r.raise_for_status()
            df = pd.read_csv(io.StringIO(r.text))
            if df.shape[1] < 2 or df.empty:
                raise ValueError(f"FRED 응답에 {series_id} 데이터가 없습니다.")
            s = pd.Series(pd.to_numeric(df.iloc[:, 1], errors="coerce").values,
                          index=pd.to_datetime(df.iloc[:, 0]), name=series_id)
            return s.dropna()
        except (requests.RequestException, ValueError):
            if i == retries - 1:
                raise
            time.sleep(2 * (i + 1))


def load_macro() -> pd.DataFrame:
    if not MACRO_FILE.exists():
        return pd.DataFrame(columns=COLS)
    return pd.read_csv(MACRO_FILE, parse_dates=["Date"])


def merge_save(new: pd.DataFrame, today: pd.Timestamp | None = None) -> tuple[pd.DataFrame, int]:
    """새로 받은 일별 값(Date, VIX, US10Y)을 저장본과 합쳐 저장한다. 같은 날짜는 새 값이 이긴다."""
    today = today or pd.Timestamp.today().normalize()
    start = today - pd.DateOffset(years=KEEP_YEARS)
    cur = load_macro()
    new = new.copy()
    new["Date"] = pd.to_datetime(new["Date"]).dt.normalize()
    for k in SERIES:
        if k not in new:
            new[k] = float("nan")
    out = new[COLS]
    if len(cur):
        both = cur.set_index("Date").reindex(cur["Date"].tolist() + [d for d in out["Date"] if d not in set(cur["Date"])])
        both.update(out.set_index("Date"))  # 새 값이 비어 있는 칸은 저장본을 그대로 둔다
        out = both.rename_axis("Date").reset_index()
    out = out[out["Date"] >= start].dropna(how="all", subset=list(SERIES))
    out = out.drop_duplicates("Date", keep="last").sort_values("Date").reset_index(drop=True)[COLS]
    DATA_DIR.mkdir(exist_ok=True)
    out.to_csv(MACRO_FILE, index=False)
    return out, len(out) - len(cur)


def update_macro(today: pd.Timestamp | None = None) -> tuple[pd.DataFrame, int]:
    """FRED에서 최근 KEEP_YEARS년 값을 받아 저장본과 합친다. (전체 데이터, 추가된 날짜 수)를 돌려준다."""
    today = today or pd.Timestamp.today().normalize()
    start = f"{today - pd.DateOffset(years=KEEP_YEARS):%Y-%m-%d}"
    new = pd.concat([fetch_fred(v["fred"], start).rename(k) for k, v in SERIES.items()], axis=1)
    new.index.name = "Date"
    return merge_save(new.reset_index(), today)


def history(df: pd.DataFrame, key: str, current: float | None = None,
            asof: pd.Timestamp | None = None, years: int = YEARS) -> pd.Series:
    """최근 years년 일별 값. current(실시간 값)가 있으면 asof 날짜의 값으로 덧붙이거나 바꾼다."""
    s = df.set_index("Date")[key].dropna() if len(df) else pd.Series(dtype=float)
    if current is not None and asof is not None:
        day = pd.Timestamp(asof).normalize()
        if not len(s) or day >= s.index.max():
            s.loc[day] = float(current)
    if not len(s):
        return s
    s = s.sort_index()
    return s[s.index > s.index.max() - pd.DateOffset(years=years)]


def summary(s: pd.Series) -> dict | None:
    """history()의 결과에서 현재 값과 10년 평균·범위·위치를 계산한다."""
    if len(s) < 2:
        return None
    cur, mean = float(s.iloc[-1]), float(s.mean())
    return {
        "date": s.index[-1], "current": cur, "prev": float(s.iloc[-2]),
        "mean": mean, "median": float(s.median()),
        "diff": cur - mean, "diff_pct": (cur / mean - 1) * 100 if mean else float("nan"),
        "min": float(s.min()), "min_date": s.idxmin(), "max": float(s.max()), "max_date": s.idxmax(),
        "pctile": float((s < cur).mean() * 100),  # 최근 10년 중 지금보다 낮았던 날의 비율
        "first": s.index[0], "days": int(len(s)),
    }


def vix_level(v: float) -> str:
    """VIX 수준의 통상적 해석."""
    if v < 15:
        return "안정(15 미만)"
    if v < 20:
        return "보통(15~20)"
    if v < 30:
        return "불안(20~30)"
    return "공포(30 이상)"
