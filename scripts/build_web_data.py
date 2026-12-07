"""웹앱(docs/)이 읽는 JSON 데이터를 만든다. data/kospi_top30.parquet, data/kospi_index.csv, data/macro.csv → docs/data/"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from kospi import fundamentals as kfund  # noqa: E402
from kospi import index as kidx  # noqa: E402
from kospi import macro as kmacro  # noqa: E402
from kospi import marcap as mc  # noqa: E402

OUT = ROOT / "docs" / "data"
TOP = 20
LIVE_OPEN, LIVE_CLOSE = "0900", "1535"  # 정규장(한국 시간). 마감 직후 몇 분은 종가가 자리 잡는 시간


def dump(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def pack(df: pd.DataFrame) -> dict:
    """일자별 행을 {stocks:[[코드,이름]], days:{yyyymmdd:[종목번호,시총(억원),종가,등락률, ...]}} 로 줄인다."""
    stocks: dict[tuple[str, str], int] = {}
    days: dict[str, list] = {}
    for day, g in df.groupby("Date"):
        g = g.sort_values("Marcap", ascending=False)
        common = (~mc.is_preferred(g["Code"])).cumsum()
        g = g[(common <= TOP) | (g["Rank"] <= TOP)]  # 우선주를 빼도 TOP개가 남을 만큼만
        row: list = []
        for r in g.itertuples():
            i = stocks.setdefault((r.Code, r.Name), len(stocks))
            row += [i, round(r.Marcap / 1e8), int(r.Close), round(float(r.ChangesRatio), 2)]
        days[f"{day:%Y%m%d}"] = row
    return {"stocks": [list(k) for k in stocks], "days": days}


def r2(v, nd=2):
    return None if pd.isna(v) else round(float(v), nd)


def pack_fund(fund: pd.DataFrame) -> dict:
    """{date, sectors:[[업종,종목수,PER,PBR,EPS]], stocks:{코드:[업종번호,PER,PBR,EPS,주요제품]}}"""
    if fund.empty:
        return {"date": None, "sectors": [], "stocks": {}}
    avg = kfund.sector_averages(fund)
    pos = {s: i for i, s in enumerate(avg["Sector"])}
    return {
        "date": str(fund["Date"].iloc[0])[:10],
        "sectors": [[r.Sector, int(r.Count), r2(r.PER), r2(r.PBR), r2(r.EPS, 0)] for r in avg.itertuples()],
        "stocks": {r.Code: [pos.get(r.Sector, -1), r2(r.PER), r2(r.PBR), r2(r.EPS, 0), r.Products or ""]
                   for r in fund.itertuples()},
    }


def main() -> dict:
    """웹앱 데이터 파일을 만들고 meta 를 돌려준다."""
    now = pd.Timestamp.now(tz="Asia/Seoul")
    top = mc.load_top()
    top["Rank"] = top.groupby("Date")["Marcap"].rank(method="first", ascending=False).astype(int)
    dates = pd.DatetimeIndex(sorted(top["Date"].unique()))
    for year, g in top.groupby(top["Date"].dt.year):
        dump(OUT / "top" / f"{year}.json", pack(g))
    ends = mc.period_end_dates(dates, "M")
    dump(OUT / "top" / "monthend.json", pack(top[top["Date"].isin(ends)]))

    idx = kidx.load_index()
    idx["Date"] = pd.to_datetime(idx["Date"])
    if len(idx):
        idx = kidx.resample(idx, "D")
    dump(OUT / "index.json", {
        "d": [int(f"{d:%Y%m%d}") for d in idx["Date"]],
        **{k: [round(float(v), 2) for v in idx[c]] for k, c in zip("ohlc", ["Open", "High", "Low", "Close"])},
    })
    macro = kmacro.load_macro()
    packed = {}
    for key, info in kmacro.SERIES.items():  # 최근 20년 일별 값(웹앱이 10년·20년 평균을 계산한다)
        h = kmacro.history(macro, key, years=max(kmacro.PERIODS))
        packed[key] = {"name": info["name"], "unit": info["unit"],
                       "d": [int(f"{d:%Y%m%d}") for d in h.index], "v": [round(float(v), 2) for v in h.values]}
    dump(OUT / "macro.json", packed)
    fund = pack_fund(kfund.load_fundamentals())
    dump(OUT / "fund.json", fund)
    meta = {
        "fundDate": fund["date"],
        "topFirst": f"{dates.min():%Y%m%d}", "topLast": f"{dates.max():%Y%m%d}",
        "topOfficial": f"{mc.load_top(with_recent=False)['Date'].max():%Y%m%d}",  # 원본(marcap)의 마지막 날. 그 뒤는 일별 시세로 채운 임시 값
        "indexLast": f"{idx['Date'].max():%Y%m%d}" if len(idx) else None,
        "macroLast": f"{macro['Date'].max():%Y%m%d}" if len(macro) else None,
        "built": now.strftime("%Y-%m-%d %H:%M"),
    }
    # 정규장 시간에 만들었고 마지막 날이 오늘이면, 오늘 값은 종가가 아니라 만든 시점의 현재가다
    meta["live"] = bool(LIVE_OPEN <= now.strftime("%H%M") < LIVE_CLOSE and now.strftime("%Y%m%d") in (meta["topLast"], meta["indexLast"]))
    dump(OUT / "meta.json", meta)
    print("top", dates.min().date(), "~", dates.max().date(), "| index rows", len(idx))
    return meta


if __name__ == "__main__":
    main()
