"""코스피 시가총액 상위 종목 데이터.

원본: FinanceData/marcap 데이터셋(한국거래소 전종목 시세, 1995-05-02~, 매일 갱신).
연도별 원본 파일(약 20MB)에서 코스피 일자별 상위 30종목만 추려 data/kospi_top30.parquet 에 보관한다.
"""
from __future__ import annotations

import datetime as dt
import io
import re
import time
from pathlib import Path

import pandas as pd
import requests

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
TOP_FILE = DATA_DIR / "kospi_top30.parquet"
RECENT_FILE = DATA_DIR / "kospi_top30_recent.csv"  # 원본이 아직 올라오지 않은 최근 거래일의 임시 값
PRICE_URL = "https://fchart.stock.naver.com/sise.nhn"
MINUTE_URL = "https://api.stock.naver.com/chart/domestic/item/{code}/minute"
REGULAR_END = "1530"  # 정규장 마감(HHMM)
REGULAR_DAYS = 4  # 정규장 종가로 바로잡는 최근 거래일 수
RAW_URL = "https://raw.githubusercontent.com/FinanceData/marcap/master/data/marcap-{year}.parquet"
KEEP = 30
COLS = ["Date", "Rank", "Code", "Name", "Close", "ChangesRatio", "Marcap", "Stocks"]


def extract_top(raw: pd.DataFrame, keep: int = KEEP) -> pd.DataFrame:
    """전종목 원본에서 코스피 일자별 시총 상위 keep개를 뽑는다."""
    df = raw[raw["Market"] == "KOSPI"].copy()
    df["Date"] = pd.to_datetime(df["Date"]).dt.normalize()
    df["Code"] = df["Code"].astype(str).str.zfill(6)
    df = df[df["Marcap"] > 0]
    df["Rank"] = df.groupby("Date")["Marcap"].rank(method="first", ascending=False).astype(int)
    df = df[df["Rank"] <= keep].sort_values(["Date", "Rank"])
    return df[COLS].reset_index(drop=True)


def load_top(with_recent: bool = True) -> pd.DataFrame:
    """저장된 상위 종목. with_recent 이면 원본보다 최근인 임시 거래일(update_recent)도 붙인다."""
    if not TOP_FILE.exists():
        return pd.DataFrame(columns=COLS)
    df = pd.read_parquet(TOP_FILE)
    if with_recent and RECENT_FILE.exists() and len(df):
        try:
            rec = pd.read_csv(RECENT_FILE, dtype={"Code": str}, parse_dates=["Date"])
            rec = rec[rec["Date"] > df["Date"].max()]
            if len(rec):
                df = pd.concat([df, rec[COLS].astype(df.dtypes.to_dict())], ignore_index=True)
        except Exception:
            pass  # 임시 값이 깨졌으면 원본만 쓴다
    return df


def fetch_regular_close(code: str, start: pd.Timestamp, end: pd.Timestamp, timeout: int = 15) -> pd.Series:
    """분 단위 시세에서 날짜별 한국거래소 정규장(15:30까지) 마지막 체결가. 최근 며칠만 받을 수 있다."""
    r = requests.get(MINUTE_URL.format(code=code), timeout=timeout,
                     params={"startDateTime": f"{start:%Y%m%d}0900", "endDateTime": f"{end:%Y%m%d}{REGULAR_END}"},
                     headers={"User-Agent": "Mozilla/5.0", "Referer": "https://m.stock.naver.com/"})
    r.raise_for_status()
    out, ticks = {}, {}
    for x in r.json() or []:  # 시간순. 15:30 뒤는 시간외·대체거래소 체결이라 버린다
        t = str(x["localDateTime"])
        if t[8:12] <= REGULAR_END and x.get("currentPrice"):
            out[pd.Timestamp(t[:8])] = float(x["currentPrice"])
            ticks[t[:12]] = float(x["currentPrice"])
    _MINUTES[code] = ticks
    return pd.Series(out, dtype=float)


_MINUTES: dict[str, dict[str, float]] = {}  # 종목별로 마지막에 받은 분 단위 시세 {yyyymmddHHMM: 가격}


def intraday(code: str, day: pd.Timestamp, step: int = 5, fetch: bool = True) -> pd.Series:
    """그날 정규장의 분 단위 흐름(색인 "HHMM", step 분 간격의 마지막 체결가와 가장 최근 값).

    fetch 가 False 면 방금 fetch_regular_close·fetch_daily_close 가 받아 둔 것만 쓴다.
    """
    day = pd.Timestamp(day)
    if fetch or code not in _MINUTES:
        fetch_regular_close(code, day, day)
    key = f"{day:%Y%m%d}"
    ticks = {k[8:]: v for k, v in _MINUTES.get(code, {}).items() if k.startswith(key)}
    if not ticks:
        return pd.Series(dtype=float)
    s = pd.Series(ticks).sort_index()
    slot = [f"{(int(k[:2]) * 60 + int(k[2:])) // step * step:04d}" for k in s.index]  # 같은 칸에서는 마지막 값
    out = s.groupby(slot).last()
    out.index = [f"{int(k) // 60:02d}{int(k) % 60:02d}" for k in out.index]
    out.index = list(out.index[:-1]) + [s.index[-1]]  # 마지막 점은 실제 체결 시각
    return out


def fetch_daily_close(code: str, count: int = 15, timeout: int = 15) -> pd.Series:
    """종목의 최근 일별 종가. 장중에는 오늘 값이 현재가다.

    네이버 일별 시세는 장 마감 뒤 대체거래소 시간외 가격으로 덮이므로,
    최근 REGULAR_DAYS 거래일은 분 단위 시세의 한국거래소 정규장 종가로 바로잡는다.
    """
    r = requests.get(PRICE_URL, params={"symbol": code, "timeframe": "day", "count": count, "requestType": 0},
                     headers={"User-Agent": "Mozilla/5.0"}, timeout=timeout)
    r.raise_for_status()
    rows = [x.split("|") for x in re.findall(r'<item data="(.*?)"', r.text)]
    s = pd.Series({pd.Timestamp(x[0]): float(x[4]) for x in rows if len(x) >= 5 and float(x[4]) > 0})
    s = s.sort_index()
    if len(s):
        try:
            reg = fetch_regular_close(code, s.index[-REGULAR_DAYS:][0], s.index[-1], timeout)
            s.update(reg[reg.index.isin(s.index)])
        except Exception:
            pass  # 분 단위 시세를 못 받으면 일별 시세 그대로
    return s


def build_recent(base: pd.DataFrame, closes: dict[str, pd.Series]) -> pd.DataFrame:
    """원본의 마지막 거래일(base)과 종목별 일별 종가로 그 뒤 거래일들의 상위 종목 표를 만든다.

    시가총액은 상장주식수(원본 마지막 날 기준) × 종가로 구한다. 종목의 90% 이상 값이 있는 날만 쓴다.
    """
    last = base["Date"].max()
    px = pd.DataFrame(closes).sort_index()
    px = px[[c for c in base["Code"] if c in px.columns]]
    out = []
    for day in px.index[px.index > last]:
        prev = px[px.index < day].ffill().iloc[-1] if (px.index < day).any() else None
        d = base[base["Code"].isin(px.columns)].copy()
        d["Close"] = d["Code"].map(px.loc[day])
        d = d.dropna(subset=["Close"])
        if len(d) < 0.9 * len(base):
            continue
        if prev is not None:
            d["ChangesRatio"] = ((d["Close"] / d["Code"].map(prev) - 1) * 100).round(2)
        d["Marcap"] = d["Stocks"] * d["Close"]
        d["Date"] = day
        d["Rank"] = d["Marcap"].rank(method="first", ascending=False).astype(int)
        out.append(d.sort_values("Rank"))
    return pd.concat(out, ignore_index=True)[COLS] if out else pd.DataFrame(columns=COLS)


def update_recent() -> tuple[pd.DataFrame, int]:
    """원본(marcap)이 하루 이틀 늦게 올라오는 동안, 그 사이 거래일을 일별 시세로 채워 둔다.

    (임시 값, 채운 거래일 수)를 돌려준다. 원본이 올라오면 load_top 이 임시 값을 쓰지 않는다.
    """
    cur = load_top(with_recent=False)
    if cur.empty:
        return pd.DataFrame(columns=COLS), 0
    base = cur[cur["Date"] == cur["Date"].max()]
    closes = {}
    for code in base["Code"]:
        try:
            closes[code] = fetch_daily_close(code)
        except Exception:
            pass  # 일부 종목을 못 받아도 나머지로 만든다
        time.sleep(0.1)
    rec = build_recent(base, closes) if closes else pd.DataFrame(columns=COLS)
    DATA_DIR.mkdir(exist_ok=True)
    rec.to_csv(RECENT_FILE, index=False)
    return rec, rec["Date"].nunique()


def fetch_year(year: int, timeout: int = 120) -> pd.DataFrame:
    r = requests.get(RAW_URL.format(year=year), timeout=timeout)
    r.raise_for_status()
    return pd.read_parquet(io.BytesIO(r.content))


def update_top(today: dt.date | None = None) -> tuple[pd.DataFrame, int]:
    """저장된 마지막 날짜 이후의 데이터를 내려받아 덧붙인다. (전체 데이터, 추가된 거래일 수)를 돌려준다."""
    today = today or dt.date.today()
    cur = load_top(with_recent=False)
    last = cur["Date"].max() if len(cur) else pd.Timestamp("1995-01-01")
    parts = [cur]
    for year in range(max(last.year, 1995), today.year + 1):
        try:
            new = extract_top(fetch_year(year))
        except requests.HTTPError as e:  # 새해 첫 며칠은 해당 연도 파일이 아직 없을 수 있다
            if e.response is not None and e.response.status_code == 404:
                continue
            raise
        parts.append(new[new["Date"] > last])
    out = pd.concat([p for p in parts if len(p)], ignore_index=True)
    out = out.drop_duplicates(["Date", "Code"]).sort_values(["Date", "Rank"]).reset_index(drop=True)
    added = out["Date"].nunique() - cur["Date"].nunique()
    if added > 0:
        DATA_DIR.mkdir(exist_ok=True)
        out.to_parquet(TOP_FILE, index=False)
    return out, added


def is_preferred(code: pd.Series) -> pd.Series:
    """우선주 여부: 종목코드 끝자리가 0이 아니면 우선주."""
    return code.str[-1] != "0"


def top_n(df: pd.DataFrame, n: int = 10, exclude_preferred: bool = False) -> pd.DataFrame:
    """일자별 상위 n개로 다시 순위를 매긴다."""
    if exclude_preferred:
        df = df[~is_preferred(df["Code"])]
    df = df.copy()
    df["Rank"] = df.groupby("Date")["Marcap"].rank(method="first", ascending=False).astype(int)
    return df[df["Rank"] <= n].sort_values(["Date", "Rank"]).reset_index(drop=True)


def period_end_dates(dates: pd.DatetimeIndex, freq: str) -> pd.DatetimeIndex:
    """각 월('M')/연('Y')의 마지막 거래일."""
    s = pd.Series(dates, index=dates)
    return pd.DatetimeIndex(s.groupby(dates.to_period(freq)).max().values)


def trading_day_on_or_before(dates: pd.DatetimeIndex, day) -> pd.Timestamp | None:
    d = dates[dates <= pd.Timestamp(day)]
    return d.max() if len(d) else None
