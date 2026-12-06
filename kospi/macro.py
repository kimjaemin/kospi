"""시장 지표: 공포지수(VIX)와 미국 10년물 국채금리의 일별 값. data/macro.csv 에 보관한다.

먼저 미국 세인트루이스 연준 FRED의 공개 CSV(VIXCLS, DGS10)를 받고, 받지 못하면 네이버 금융 이력을 쓴다.
네이버 이력: VIX는 일별 종가(12년), 미 10년물은 일별 종가(최근 약 3년)와 그 이전의 주별 종가(10년)를
거래일에 채운 값이다. FRED 값이 저장돼 있으면 네이버 이력은 빈 칸만 채운다.
네이버 VIX 이력은 2011-01-03부터라, 그 이전(2004-12 ~ 2010-12)은 FRED VIXCLS에서 한 번 받아 둔 data/macro_seed.csv 로 채운다.
미 10년물은 미국 재무부가 고시하는 일별 수익률(10 Yr)을 받을 수 있으면 그 값으로 덮어쓴다(FRED DGS10 과 같은 자료).
"""
from __future__ import annotations

import io
import time
from pathlib import Path

import pandas as pd
import requests

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
MACRO_FILE = DATA_DIR / "macro.csv"
SEED_FILE = DATA_DIR / "macro_seed.csv"  # 네이버에 없는 옛 구간(VIX 2004-12 ~ 2010-12, FRED VIXCLS에서 한 번 받아 둔 값)
FRED_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv"
SERIES = {
    "VIX": {"fred": "VIXCLS", "name": "공포지수 (VIX)", "unit": "", "digits": 2},
    "US10Y": {"fred": "DGS10", "name": "미국 10년물 국채금리", "unit": "%", "digits": 2},
}
COLS = ["Date", *SERIES]
NAVER_API = "https://api.stock.naver.com"
NAVER_FRONT = "https://m.stock.naver.com/front-api"
NAVER_HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://m.stock.naver.com/"}
VIX_CODE, US10Y_CODE = ".VIX", "US10YT=RR"
TREASURY_URL = ("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"
                "daily-treasury-rates.csv/{year}/all")
KEEP_YEARS = 22  # 20년 평균을 내고도 여유가 있게 보관
YEARS = 10
PERIODS = (10, 20)  # 평균을 비교하는 기간(년)


def fetch_fred(series_id: str, start: str, timeout: int = 10, retries: int = 1) -> pd.Series:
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


def _num(v) -> float | None:
    try:
        return float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _naver_get(url: str, timeout: int = 15, **params):
    r = requests.get(url, params=params or None, headers=NAVER_HEADERS, timeout=timeout)
    r.raise_for_status()
    return r.json()


def _close_series(rows) -> pd.Series:
    """[{localDate: 'YYYYMMDD', closePrice: 값}, …] → 날짜순 종가"""
    s = pd.Series({pd.Timestamp(str(r["localDate"])[:8]): _num(r.get("closePrice")) for r in rows or []}, dtype=float)
    return s.dropna().sort_index()


def naver_vix_history(start: pd.Timestamp, end: pd.Timestamp) -> pd.Series:
    rows = _naver_get(f"{NAVER_API}/chart/foreign/index/{VIX_CODE}/day",
                      startDateTime=f"{start:%Y%m%d}0000", endDateTime=f"{end:%Y%m%d}0000")
    return _close_series(rows)


def naver_us10y_daily(start: pd.Timestamp, max_pages: int = 60) -> pd.Series:
    """일별 종가 표(한 쪽에 60일). 네이버는 최근 약 3년치만 준다."""
    out = {}
    for page in range(1, max_pages + 1):
        rows = _naver_get(f"{NAVER_API}/marketindex/bond/{US10Y_CODE}/prices", page=page, pageSize=60)
        for r in rows:
            v = _num(r.get("closePrice"))
            if v is not None and r.get("localTradedAt"):
                out[pd.Timestamp(r["localTradedAt"][:10])] = v
        if len(rows) < 60 or min(out, default=start) <= start:
            break
        time.sleep(0.2)
    s = pd.Series(out, dtype=float).sort_index()
    return s[s.index >= start]


def naver_us10y_weekly() -> pd.Series:
    """최근 10년 주별 종가(네이버 10년 차트)."""
    res = _naver_get(f"{NAVER_FRONT}/chart/pricesByPeriod", reutersCode=US10Y_CODE, category="bond",
                     chartInfoType="governmentBond", scriptChartType="areaYearTen").get("result") or {}
    return _close_series(res.get("priceInfos"))


def naver_us10y_history(start: pd.Timestamp, calendar: pd.DatetimeIndex | None = None) -> pd.Series:
    """일별 종가가 있는 구간은 그대로, 그 이전은 주별 종가를 다음 주별 값 전까지의 거래일에 채운다."""
    daily = naver_us10y_daily(start)
    try:
        weekly = naver_us10y_weekly()
    except Exception:
        weekly = pd.Series(dtype=float)
    if len(daily):
        weekly = weekly[weekly.index < daily.index.min()]
    weekly = weekly[weekly.index >= start]
    if not len(weekly):
        return daily
    last = daily.index.min() if len(daily) else weekly.index.max() + pd.Timedelta(days=1)
    days = calendar if calendar is not None and len(calendar) else pd.bdate_range(weekly.index.min(), last)
    days = days[(days >= weekly.index.min()) & (days < last)].union(weekly.index)
    return pd.concat([weekly.reindex(days).ffill(), daily]).sort_index()


def fetch_naver_history(today: pd.Timestamp | None = None) -> pd.DataFrame | None:
    """네이버 금융의 최근 KEEP_YEARS년 일별 VIX·미 10년물. 열: Date, VIX, US10Y. 둘 다 못 받으면 None."""
    end = (today or pd.Timestamp.today().normalize()) + pd.Timedelta(days=1)
    start = end - pd.DateOffset(years=KEEP_YEARS)
    try:
        vix = naver_vix_history(start, end)
    except Exception:
        vix = pd.Series(dtype=float)
    try:
        us10y = naver_us10y_history(start, vix.index if len(vix) else None)
    except Exception:
        us10y = pd.Series(dtype=float)
    if not len(vix) and not len(us10y):
        return None
    out = pd.concat({"VIX": vix, "US10Y": us10y}, axis=1).sort_index()
    out.index.name = "Date"
    return out.reset_index()


def fetch_treasury_10y(year: int, timeout: int = 20) -> pd.Series:
    """미국 재무부 일별 국채 수익률 곡선에서 10년물(%) 한 해 치."""
    r = requests.get(TREASURY_URL.format(year=year), timeout=timeout, headers={"User-Agent": "kospi-analyzer"},
                     params={"type": "daily_treasury_yield_curve", "field_tdr_date_value": year, "page": "", "_format": "csv"})
    r.raise_for_status()
    df = pd.read_csv(io.StringIO(r.text))
    if "Date" not in df or "10 Yr" not in df:
        raise ValueError(f"재무부 응답에 {year}년 10년물 데이터가 없습니다.")
    s = pd.Series(pd.to_numeric(df["10 Yr"], errors="coerce").values, index=pd.to_datetime(df["Date"], format="%m/%d/%Y"))
    return s.dropna().sort_index()


def treasury_history(first_year: int, last_year: int) -> pd.DataFrame | None:
    """여러 해의 재무부 10년물 수익률. 열: Date, US10Y. 한 해도 못 받으면 None."""
    parts = []
    for year in range(first_year, last_year + 1):
        try:
            parts.append(fetch_treasury_10y(year))
        except Exception:
            pass  # 못 받은 해는 저장본·네이버 값이 남는다
        time.sleep(0.2)
    if not parts:
        return None
    s = pd.concat(parts).sort_index()
    return pd.DataFrame({"Date": s.index, "US10Y": s.values})


def load_macro() -> pd.DataFrame:
    """저장된 일별 값. 받아 둔 옛 구간(SEED_FILE)이 있으면 저장본의 빈 칸을 그것으로 채워 돌려준다."""
    df = pd.read_csv(MACRO_FILE, parse_dates=["Date"]) if MACRO_FILE.exists() else pd.DataFrame(columns=COLS)
    if not SEED_FILE.exists():
        return df
    seed = pd.read_csv(SEED_FILE, parse_dates=["Date"]).set_index("Date").reindex(columns=list(SERIES)).astype(float)
    out = df.set_index("Date").reindex(columns=list(SERIES)).astype(float).combine_first(seed)
    return out.rename_axis("Date").sort_index().reset_index()[COLS]


def merge_save(new: pd.DataFrame, today: pd.Timestamp | None = None, fill_only: bool = False) -> tuple[pd.DataFrame, int]:
    """새로 받은 일별 값(Date, VIX, US10Y)을 저장본과 합쳐 저장한다.

    같은 날짜·같은 칸에 값이 둘 다 있으면 새 값이 이긴다. fill_only=True 이면 저장본이 이기고 빈 칸만 채운다.
    """
    today = today or pd.Timestamp.today().normalize()
    start = today - pd.DateOffset(years=KEEP_YEARS)
    cur = load_macro()
    new = new.copy()
    new["Date"] = pd.to_datetime(new["Date"]).dt.normalize()
    new = new.drop_duplicates("Date", keep="last").set_index("Date").reindex(columns=list(SERIES)).astype(float)
    old = cur.set_index("Date").reindex(columns=list(SERIES)).astype(float)
    out = old.combine_first(new) if fill_only else new.combine_first(old)
    out = out.rename_axis("Date").sort_index().reset_index()
    out = out[out["Date"] >= start].dropna(how="all", subset=list(SERIES)).reset_index(drop=True)[COLS]
    DATA_DIR.mkdir(exist_ok=True)
    out.to_csv(MACRO_FILE, index=False)
    return out, max(len(out) - len(cur), 0)


def update_macro(today: pd.Timestamp | None = None, full: bool | None = None) -> tuple[pd.DataFrame, int]:
    """최근 KEEP_YEARS년 값을 받아 저장본과 합친다. (전체 데이터, 추가된 날짜 수)를 돌려준다.

    FRED를 먼저 받는다. 안 되면 네이버 금융 이력으로 저장본의 빈 칸만 채우고,
    미 10년물은 재무부 고시 값으로 덮어쓴다(평소에는 올해 치만, full 이거나 저장본이 20년에 못 미치면 전체).
    """
    today = today or pd.Timestamp.today().normalize()
    start = today - pd.DateOffset(years=KEEP_YEARS)
    before = len(load_macro())
    try:
        new = pd.concat([fetch_fred(v["fred"], f"{start:%Y-%m-%d}").rename(k) for k, v in SERIES.items()], axis=1)
        new.index.name = "Date"
        return merge_save(new.reset_index(), today)
    except Exception:
        pass
    hist = fetch_naver_history(today)
    out = merge_save(hist, today, fill_only=True)[0] if hist is not None else load_macro()
    have = out.dropna(subset=["US10Y"])["Date"] if len(out) else []
    if full is None:  # 저장된 금리 이력이 20년에 못 미치면 처음부터 받는다
        full = not len(have) or have.min() > today - pd.DateOffset(years=max(PERIODS)) + pd.Timedelta(days=30)
    first_year = start.year if full else today.year - (1 if today.month == 1 else 0)
    tre = treasury_history(first_year, today.year)
    if tre is not None:
        out = merge_save(tre, today)[0]
    if hist is None and tre is None:
        raise ConnectionError("FRED, 네이버 금융, 미 재무부 어디에서도 값을 받지 못했습니다.")
    return out, len(out) - before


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
    """history()의 결과에서 현재 값과 그 기간의 평균·범위·위치를 계산한다."""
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


def covers(m: dict, years: int) -> bool:
    """summary 결과의 자료 시작일이 years년 전에서 두 달 안쪽이면 그 기간을 다 채운 것으로 본다."""
    return m["first"] <= m["date"] - pd.DateOffset(years=years) + pd.Timedelta(days=60)
