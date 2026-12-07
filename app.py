"""랑랑 코스피 분석기: 시가총액 상위 종목, 코스피 지수, 시장 지표(공포지수·미 10년물 금리)를 본다.

화면은 정해진 주기로 스스로 다시 그려지고, 실시간 시세가 있으면 최신 값에 반영한다.

실행: streamlit run app.py
"""
from __future__ import annotations

import datetime as dt

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from kospi import analysis as kana
from kospi import earnings as kearn
from kospi import fundamentals as kfund
from kospi import index as kidx
from kospi import live as klive
from kospi import macro as kmacro
from kospi import marcap as mc

UP, DOWN, LINE = "#d6453d", "#2f6fd0", "#2f6fd0"  # 국내 관례: 상승 빨강, 하락 파랑
JO = 1e12  # 1조원
LIVE_TTL = 10  # 실시간 시세를 다시 받는 최소 간격(초)

st.set_page_config(page_title="랑랑 코스피 분석기", page_icon="📈", layout="wide")


# ---------- 데이터 ----------
def last_weekday(now: dt.datetime) -> pd.Timestamp:
    """지금 시점에 데이터가 있을 법한 가장 최근 평일(장 마감 전이면 전날)."""
    d = now.date() if now.hour >= 18 else now.date() - dt.timedelta(days=1)
    while d.weekday() >= 5:
        d -= dt.timedelta(days=1)
    return pd.Timestamp(d)


@st.cache_data(ttl=3600, show_spinner="시가총액 데이터를 확인하는 중…")
def get_top() -> tuple[pd.DataFrame, str | None]:
    df = mc.load_top()
    if len(df) and df["Date"].max() >= last_weekday(dt.datetime.now()):
        return df, None
    try:
        mc.update_top()
        if mc.load_top(with_recent=False)["Date"].max() < last_weekday(dt.datetime.now()):
            mc.update_recent()  # 원본이 아직이면 최근 거래일을 일별 시세로 채운다
        return mc.load_top(), None
    except Exception as e:  # 오프라인이어도 저장된 데이터로 계속 쓴다
        return df, f"시가총액 데이터를 새로 받지 못해 저장된 데이터를 보여줍니다. ({type(e).__name__})"


@st.cache_data(ttl=600, show_spinner="코스피 지수를 확인하는 중…")
def get_index() -> tuple[pd.DataFrame, str | None]:
    df = kidx.load_index()
    if len(df) and df["Date"].max() >= last_weekday(dt.datetime.now()):
        return df, None
    try:
        return kidx.update_index()[0], None
    except Exception as e:
        return df, f"코스피 지수를 새로 받지 못해 저장된 데이터를 보여줍니다. ({type(e).__name__})"


@st.cache_data(ttl=3 * 3600, show_spinner="종목 지표(PER·PBR·EPS)를 확인하는 중…")
def get_fund() -> tuple[pd.DataFrame, str | None]:
    df = kfund.load_fundamentals()
    if len(df) and pd.Timestamp(str(df["Date"].iloc[0])) >= last_weekday(dt.datetime.now()):
        return df, None
    try:
        return kfund.update_fundamentals()[0], None
    except Exception as e:
        return df, f"종목 지표를 새로 받지 못했습니다. ({type(e).__name__})"


@st.cache_data(ttl=24 * 3600, show_spinner="실적·전망치를 확인하는 중…")
def get_analysis() -> tuple[dict, str | None]:
    """종목별 분석 문장과 실적 기준일. 종목 지표를 먼저 최신으로 맞춘 뒤 만든다."""
    fund, _ = get_fund()
    earn = kearn.load_earnings()
    if not earn.get("date") or pd.Timestamp(earn["date"]) < last_weekday(dt.datetime.now()):
        try:
            earn = kearn.update_earnings()[0]
        except Exception:
            pass  # 새로 받지 못하면 저장된 것으로 만든다
    return kana.build_all(fund, earn), earn.get("date")


def refresh_macro() -> tuple[pd.DataFrame, int]:
    """공포지수·국채금리 일별 값을 새로 받는다. FRED가 안 되면 실시간 시세 모듈의 일별 이력으로 대신한다."""
    try:
        return kmacro.update_macro()
    except Exception:
        hist = klive.macro_history()
        if hist is None or not len(hist):
            raise
        return kmacro.merge_save(hist, fill_only=True)  # FRED에서 받아 둔 값은 덮어쓰지 않는다


@st.cache_data(ttl=3600, show_spinner="공포지수·국채금리를 확인하는 중…")
def get_macro() -> tuple[pd.DataFrame, str | None]:
    df = kmacro.load_macro()
    # FRED에는 1~2 영업일 늦게 올라오므로 저장본이 이틀 안쪽이면 다시 받지 않는다
    if len(df) and df["Date"].max() >= last_weekday(dt.datetime.now()) - pd.Timedelta(days=2):
        return df, None
    try:
        return refresh_macro()[0], None
    except Exception as e:
        return df, f"공포지수·국채금리를 새로 받지 못해 저장된 데이터를 보여줍니다. ({type(e).__name__})"


@st.cache_data(ttl=LIVE_TTL, show_spinner=False)
def live_indices() -> dict:
    """VIX·미 10년물·코스피 지수의 실시간 시세. 받지 못하면 빈 dict."""
    try:
        return klive.index_quotes()
    except Exception:
        return {}


@st.cache_data(ttl=LIVE_TTL, show_spinner=False)
def live_stocks(codes: tuple[str, ...]) -> dict:
    try:
        return klive.stock_quotes(codes)
    except Exception:
        return {}


@st.cache_data(ttl=60, show_spinner=False)
def intraday_flows(codes: tuple[str, ...], day: str) -> dict:
    """종목별 오늘 장중 흐름(5분 간격 가격 목록). 못 받은 종목은 빠진다."""
    out = {}
    for code in codes:
        try:
            s = mc.intraday(code, pd.Timestamp(day))
            if len(s) > 1:
                out[code] = [float(v) for v in s.values]
        except Exception:
            pass
    return out


def price_moves(codes, prices) -> list[str]:
    """직전 갱신 때의 현재가와 견준 변동(▲ 500 같은 글자). 처음이거나 그대로면 빈칸."""
    seen = st.session_state.setdefault("tick_px", {})
    shown = st.session_state.setdefault("tick_move", {})  # 종목별 (가격, 표시 글자): 같은 가격으로 다시 그릴 때 유지
    out = []
    for code, px in zip(codes, prices):
        was = seen.get(code)
        if was is not None and was != px:
            d = px - was
            shown[code] = (px, f"{'▲' if d > 0 else '▼'} {abs(d):,.0f}")
        elif code in shown and shown[code][0] != px:
            shown.pop(code)
        seen[code] = px
        out.append(shown[code][1] if code in shown else "")
    return out


def with_live_top(raw: pd.DataFrame) -> tuple[pd.DataFrame, pd.Timestamp | None]:
    """가장 최근 거래일의 상위 종목에 실시간 현재가를 반영한 하루치를 덧붙인다(또는 그날을 바꾼다).

    시가총액은 그날의 시가총액 × 현재가 ÷ 그날 종가로 환산한다(상장주식수는 그대로라고 본다).
    (데이터, 실시간 시세 시각)을 돌려주고, 실시간 시세가 없으면 시각은 None.
    """
    if raw.empty:
        return raw, None
    last = raw["Date"].max()
    base = raw[raw["Date"] == last].copy()
    q = live_stocks(tuple(sorted(base["Code"])))
    base = base[base["Code"].isin(q)]
    if len(base) < 0.8 * (raw["Date"] == last).sum():
        return raw, None
    at = max(q[c]["time"] for c in base["Code"])
    if at.normalize() < last:
        return raw, None
    price = base["Code"].map(lambda c: q[c]["price"])
    prev = base["Code"].map(lambda c: q[c].get("prev"))
    base["Marcap"] = base["Marcap"] * price / base["Close"]
    base["ChangesRatio"] = ((price / prev - 1) * 100).where(prev.notna(), base["ChangesRatio"])
    base["Close"] = price
    base["Date"] = at.normalize()
    out = pd.concat([raw[raw["Date"] != at.normalize()], base], ignore_index=True)
    return out, at


def with_live_index(raw: pd.DataFrame) -> tuple[pd.DataFrame, pd.Timestamp | None]:
    """코스피 지수에 실시간 현재가를 오늘 치로 덧붙인다(또는 그날을 바꾼다)."""
    q = live_indices().get("KOSPI")
    if not q or raw.empty or q["time"].normalize() < raw["Date"].max():
        return raw, None
    day, p = q["time"].normalize(), q["price"]
    row = {"Date": day, "Open": q.get("open") or p, "High": max(q.get("high") or p, p),
           "Low": min(q.get("low") or p, p), "Close": p}
    out = pd.concat([raw[raw["Date"] != day], pd.DataFrame([row])], ignore_index=True)
    return out, q["time"]


VERDICT_ICON = {"저평가 구간": "🔵", "고평가 구간": "🔴", "중립": "⚪", "판단 보류": "➖"}


def analysis_section(d: pd.DataFrame) -> None:
    """표에 나온 종목별로 실적 대 전망치, 가이던스, 펀더멘털 판단을 펼쳐 보여준다."""
    notes, asof = get_analysis()
    rows = [(r.Rank, r.Name, notes[r.Code]) for r in d.itertuples() if r.Code in notes]
    if not rows:
        return
    st.subheader("종목별 분석")
    st.caption(f"{asof} 기준 최신 자료로 자동 작성했습니다. 출처: 네이버 금융·WiseReport(실적, 증권사 전망치, 목표주가)와 거래소 공시. "
               + kana.DISCLAIMER)
    for rank, name, n in rows:
        with st.expander(f"{rank}. {name} · {VERDICT_ICON.get(n['verdict'], '')} {n['verdict']}"):
            st.markdown(f"**분기 실적과 시장 전망치** · {n['results']}")
            st.markdown(f"**가이던스와 전망** · {n['guidance']}")
            st.markdown(f"**펀더멘털** · {n['fundamental']}")
            st.markdown(f"**판단: {n['verdict']}** · " + ("근거: " + "; ".join(n["signals"]) if n["signals"] else "뚜렷한 신호가 없습니다."))
    st.caption(kana.CRITERIA)


# ---------- 차트 공통: 확대·축소 ----------
ZOOM_HELP = "그래프 확대·축소: 마우스 휠(트랙패드는 두 손가락 위아래)로 확대·축소, 끌어서 구간 확대, 두 번 클릭하면 처음 크기로 돌아갑니다."
CHART_CONFIG = {"scrollZoom": True, "displaylogo": False, "doubleClick": "reset",
                "modeBarButtonsToRemove": ["select2d", "lasso2d"]}
RANGE_BUTTONS = [dict(count=1, label="1개월", step="month", stepmode="backward"),
                 dict(count=6, label="6개월", step="month", stepmode="backward"),
                 dict(count=1, label="1년", step="year", stepmode="backward"),
                 dict(count=3, label="3년", step="year", stepmode="backward"),
                 dict(count=5, label="5년", step="year", stepmode="backward"),
                 dict(count=10, label="10년", step="year", stepmode="backward"),
                 dict(step="all", label="전체")]


def show_chart(fig: go.Figure, key: str, timeline: bool = False) -> None:
    """확대·축소가 되는 차트를 그린다. 자동 갱신으로 다시 그려져도 보던 확대 상태를 유지한다.

    timeline: 가로축이 날짜이면 기간 단추와 아래쪽 범위 막대를 붙인다.
    """
    fig.update_layout(uirevision=key, dragmode="zoom")
    if timeline:
        xs = [x for t in fig.data for x in (t.x[0], t.x[-1])]  # 기간 단추가 마지막 날짜부터 거꾸로 세도록 가로 범위를 자료에 맞춘다
        lo, hi = pd.Timestamp(min(xs)), pd.Timestamp(max(xs))
        fig.update_xaxes(range=[lo, hi + (hi - lo) * 0.003],
                         tickformatstops=[dict(dtickrange=[None, 86400000 * 20], value="%m-%d"),
                                          dict(dtickrange=[86400000 * 20, "M11"], value="%Y-%m"),
                                          dict(dtickrange=["M11", None], value="%Y")])
        fig.update_xaxes(rangeslider=dict(visible=True, thickness=0.07),
                         rangeselector=dict(buttons=RANGE_BUTTONS, x=0, y=1.02, yanchor="bottom"))
        fig.update_yaxes(fixedrange=False)
        fig.update_layout(margin=dict(t=40))
    st.plotly_chart(fig, width="stretch", key=key, config=CHART_CONFIG)


# ---------- 시가총액 상위 종목 ----------
def fund_table(codes: pd.Series) -> tuple[pd.DataFrame, str | None]:
    """종목코드 순서대로 사업분야·PER·PBR·EPS와 업종 평균을 붙인 표와 지표 기준일."""
    fund, _ = get_fund()
    out = pd.DataFrame({"Code": codes.values})
    if fund.empty:
        return out, None
    avg = kfund.sector_averages(fund).rename(columns={"PER": "S_PER", "PBR": "S_PBR", "EPS": "S_EPS"})
    f = fund[["Code", "Sector", "Products", "PER", "PBR", "EPS"]].merge(avg, on="Sector", how="left")
    f["S_EPS"] = f["S_EPS"].round()
    return out.merge(f, on="Code", how="left"), str(fund["Date"].iloc[0])[:10]


def detail(top: pd.DataFrame, day: pd.Timestamp, title: str, live_at: pd.Timestamp | None = None) -> None:
    """live_at: 이 날짜의 값이 실시간 시세이면 그 시각."""
    live = live_at is not None and live_at.normalize() == day
    px = "현재가(원)" if live else "종가(원)"
    d = top[top["Date"] == day].copy()
    d["조원"] = d["Marcap"] / JO
    n = len(d)
    st.subheader(title)
    if live:
        st.caption(f"🟢 실시간 시세 {live_at:%Y-%m-%d %H:%M:%S} 기준 · 상위 {n}개 합계 {d['조원'].sum():,.1f}조원 · "
                   "시가총액은 직전 거래일 시가총액에 현재가를 반영해 환산한 값입니다.")
    else:
        st.caption(f"기준일 {day:%Y-%m-%d} 종가 · 상위 {n}개 합계 {d['조원'].sum():,.1f}조원")
    f, fund_day = fund_table(d["Code"])
    table = pd.DataFrame({
        "순위": d["Rank"].values, "종목명": d["Name"].values, "종목코드": d["Code"].values,
        "시가총액(조원)": d["조원"].values, px: d["Close"].values, "등락률(%)": d["ChangesRatio"].values,
    })
    if live:  # 실시간으로 바뀌는 모습: 직전 갱신 대비 변동과 오늘 장중 흐름
        flows = intraday_flows(tuple(d["Code"]), f"{day:%Y-%m-%d}")
        table["직전 대비(원)"] = price_moves(d["Code"].values, d["Close"].values)
        if flows:
            table["오늘 흐름"] = [flows.get(c, []) + [float(p)] if c in flows else None for c, p in zip(d["Code"], d["Close"])]
    if fund_day:
        table.insert(3, "사업분야(업종)", f["Sector"].values)
        for src, col in [("PER", "PER"), ("S_PER", "업종 PER"), ("PBR", "PBR"), ("S_PBR", "업종 PBR"),
                         ("EPS", "EPS(원)"), ("S_EPS", "업종 평균 EPS(원)"), ("Products", "주요 제품·사업")]:
            table[col] = f[src].values
    two = st.column_config.NumberColumn(format="%.2f")
    won = st.column_config.NumberColumn(format="localized")
    st.dataframe(
        table, hide_index=True, width="stretch", height=38 + 35 * n,
        column_config={
            px: won, "등락률(%)": two, "시가총액(조원)": st.column_config.NumberColumn(format="%.1f"),
            "오늘 흐름": st.column_config.LineChartColumn("오늘 흐름", help="오늘 09:00부터 지금까지의 가격 흐름(5분 간격)입니다.", width="small"),
            "직전 대비(원)": st.column_config.TextColumn("직전 대비(원)", help="바로 앞 갱신 때의 현재가에서 얼마나 움직였는지입니다. 다음 변동이 있을 때까지 남아 있습니다."),
            "PER": two, "업종 PER": two, "PBR": two, "업종 PBR": two, "EPS(원)": won, "업종 평균 EPS(원)": won,
        },
    )
    if fund_day:
        note = (f"사업분야와 PER·PBR·EPS는 {fund_day} 기준 최신 값입니다(네이버 금융). "
                "업종은 네이버 금융 업종 분류이고, 업종 평균은 같은 업종의 코스피 보통주로 계산합니다: "
                "업종 PER = 시가총액 합 ÷ 순이익 합, 업종 PBR = 시가총액 합 ÷ 순자산 합, 업종 평균 EPS = 단순평균. "
                "적자 종목은 PER이 비어 있고, 업종 순이익 합이 적자이면 업종 PER도 비어 있습니다. 주요 제품은 KIND 상장법인목록 기준입니다.")
        if abs((pd.Timestamp(fund_day) - day).days) > 7:
            note = f"**선택한 날짜({day:%Y-%m-%d}) 당시 값이 아닙니다.** " + note
        st.caption(note)
    else:
        st.caption("사업분야와 PER·PBR·EPS 데이터를 아직 받지 못했습니다. '데이터 새로 받기'를 눌러 주세요.")
    st.download_button("CSV 내려받기", table.drop(columns=["오늘 흐름"], errors="ignore").to_csv(index=False).encode("utf-8-sig"),
                       f"kospi_top{n}_{day:%Y%m%d}.csv", "text/csv")
    if fund_day and abs((pd.Timestamp(fund_day) - day).days) <= 7:  # 분석은 최신 자료 기준이라 최근 날짜에서만 보여준다
        analysis_section(d)
    else:
        st.caption("종목별 분석(실적·전망·고평가 판단)은 최신 자료 기준이라 최근 거래일 화면에서만 표시합니다.")
    fig = go.Figure(go.Bar(
        x=d["조원"], y=d["Name"], orientation="h", marker_color=LINE,
        text=d["조원"].map("{:,.1f}".format), textposition="outside", cliponaxis=False,
        hovertemplate="%{y}<br>%{x:,.1f}조원<extra></extra>",
    ))
    fig.update_layout(height=80 + 30 * n, margin=dict(l=0, r=50, t=10, b=0), xaxis_title="시가총액(조원)",
                      yaxis=dict(autorange="reversed"))
    show_chart(fig, "top_bar")


def matrix(top: pd.DataFrame, days: pd.DatetimeIndex, fmt: str, caption: str) -> None:
    m = top[top["Date"].isin(days)].pivot(index="Rank", columns="Date", values="Name")
    m.columns = [c.strftime(fmt) for c in m.columns]
    m.index.name = "순위"
    st.caption(caption)
    st.dataframe(m, width="stretch", height=38 + 35 * len(m))


def page_top(basis: str, exclude_pref: bool, n: int) -> None:
    raw, warn = get_top()
    if warn:
        st.warning(warn)
    if raw.empty:
        st.error("시가총액 데이터가 없습니다. 인터넷 연결을 확인한 뒤 '데이터 새로 받기'를 눌러 주세요.")
        return
    stored_last = raw["Date"].max()
    raw, live_at = with_live_top(raw)
    top = mc.top_n(raw, n, exclude_pref)
    days = pd.DatetimeIndex(sorted(top["Date"].unique()))
    first, last = days.min(), days.max()
    st.title(f"코스피 시가총액 상위 {n}")
    st.caption(f"데이터 기간 {first:%Y-%m-%d} ~ {stored_last:%Y-%m-%d} · 출처 한국거래소 전종목 시세(marcap 데이터셋)"
               + (" · 우선주 제외" if exclude_pref else " · 우선주 포함")
               + (f" · 실시간 시세 반영({live_at:%m-%d %H:%M})" if live_at is not None else ""))

    if basis == "일별":
        latest = st.toggle("항상 최신 날짜 보기", True, help="켜 두면 새 거래일이나 실시간 시세가 들어올 때 자동으로 따라갑니다.")
        pick = last.date() if latest else st.date_input("날짜", last.date(), min_value=first.date(), max_value=last.date())
        day = mc.trading_day_on_or_before(days, pick)
        if day.date() != pick:
            st.info(f"{pick:%Y-%m-%d}은 휴장일이라 직전 거래일({day:%Y-%m-%d}) 기준으로 보여줍니다.")
        detail(top, day, f"{day:%Y년 %m월 %d일} 시가총액 상위 {n}", live_at)

    elif basis == "월별":
        ends = mc.period_end_dates(days, "M")
        years = sorted(ends.year.unique(), reverse=True)
        c1, c2 = st.columns(2)
        year = c1.selectbox("연도", years)
        in_year = ends[ends.year == year]
        month = c2.selectbox("월", list(in_year.month), index=len(in_year) - 1, format_func=lambda m: f"{m}월")
        day = in_year[in_year.month == month][0]
        detail(top, day, f"{year}년 {month}월 말 시가총액 상위 {n}" if day != last else f"{year}년 {month}월 시가총액 상위 {n} (최근 거래일)", live_at)
        st.subheader(f"{year}년 월별 순위 변화")
        matrix(top, in_year, "%m월", "각 월의 마지막 거래일 기준입니다.")

    else:
        ends = mc.period_end_dates(days, "Y")
        years = list(ends.year)
        lo, hi = st.select_slider("연도 범위", years, value=(max(years[0], years[-1] - 9), years[-1]))
        year = st.selectbox("자세히 볼 연도", [y for y in reversed(years) if lo <= y <= hi])
        day = ends[ends.year == year][0]
        detail(top, day, f"{year}년 말 시가총액 상위 {n}" if day != last else f"{year}년 시가총액 상위 {n} (최근 거래일)", live_at)
        st.subheader(f"{lo}~{hi}년 연도별 순위 변화")
        matrix(top, ends[(ends.year >= lo) & (ends.year <= hi)], "%Y",
               f"각 연도의 마지막 거래일 기준입니다. {last.year}년은 {last:%m월 %d일} 기준입니다.")


# ---------- 코스피 지수 ----------
def index_charts(d: pd.DataFrame, basis: str, label_fmt: str) -> None:
    fig = go.Figure(go.Scatter(
        x=d["Date"], y=d["Close"], mode="lines", line=dict(color=LINE, width=2), name="종가",
        customdata=d[["Open", "High", "Low", "ChangePct"]],
        hovertemplate=("%{x|" + label_fmt + "}<br>종가 %{y:,.2f}<br>시가 %{customdata[0]:,.2f} · 고가 %{customdata[1]:,.2f}"
                       " · 저가 %{customdata[2]:,.2f}<br>등락률 %{customdata[3]:+.2f}%<extra></extra>"),
    ))
    fig.update_layout(height=420, margin=dict(l=0, r=10, t=10, b=0), yaxis_title="코스피 지수(종가)",
                      hovermode="x")
    st.caption(ZOOM_HELP)
    show_chart(fig, f"index_line_{basis}", timeline=True)
    if basis != "일별":
        b = d.dropna(subset=["ChangePct"])
        fig2 = go.Figure(go.Bar(
            x=b["Date"].dt.strftime(label_fmt), y=b["ChangePct"],
            marker_color=[UP if v >= 0 else DOWN for v in b["ChangePct"]],
            hovertemplate="%{x}<br>등락률 %{y:+.2f}%<extra></extra>",
        ))
        fig2.update_layout(height=300, margin=dict(l=0, r=10, t=10, b=0), yaxis_title=f"{basis[:-1]}간 등락률(%)",
                           xaxis=dict(type="category", nticks=20))
        st.caption("등락률은 직전 기간 종가 대비입니다. 빨강은 상승, 파랑은 하락입니다.")
        show_chart(fig2, f"index_bar_{basis}")


def page_index(basis: str) -> None:
    raw, warn = get_index()
    if warn:
        st.warning(warn)
    if raw.empty:
        st.error("코스피 지수 데이터가 없습니다. 인터넷 연결을 확인한 뒤 '데이터 새로 받기'를 눌러 주세요.")
        return
    raw, live_at = with_live_index(raw)
    raw = raw.sort_values("Date").reset_index(drop=True)
    first, last = raw["Date"].min(), raw["Date"].max()
    st.title("코스피 지수")
    st.caption(f"데이터 기간 {first:%Y-%m-%d} ~ {last:%Y-%m-%d} · 출처 네이버 금융·FinanceDataReader"
               + (f" · 🟢 실시간 시세 {live_at:%Y-%m-%d %H:%M:%S} 반영" if live_at is not None else ""))

    if basis == "일별":
        d = kidx.resample(raw, "D")
        span = st.radio("기간", ["1개월", "3개월", "1년", "5년", "전체", "직접 선택"], index=2, horizontal=True)
        months = {"1개월": 1, "3개월": 3, "1년": 12, "5년": 60}
        if span == "직접 선택":
            c1, c2 = st.columns(2)
            start = c1.date_input("시작일", (last - pd.DateOffset(years=1)).date(), min_value=first.date(), max_value=last.date())
            end = c2.date_input("종료일", last.date(), min_value=first.date(), max_value=last.date())
        else:
            start = first.date() if span == "전체" else (last - pd.DateOffset(months=months[span])).date()
            end = last.date()
        fmt, col = "%Y-%m-%d", "날짜"
    elif basis == "월별":
        d = kidx.resample(raw, "M")
        years = list(range(first.year, last.year + 1))
        lo, hi = st.select_slider("연도 범위", years, value=(max(years[0], years[-1] - 4), years[-1]))
        start, end = dt.date(lo, 1, 1), dt.date(hi, 12, 31)
        fmt, col = "%Y-%m", "월"
    else:
        d = kidx.resample(raw, "Y")
        years = list(range(first.year, last.year + 1))
        lo, hi = st.select_slider("연도 범위", years, value=(years[0], years[-1]))
        start, end = dt.date(lo, 1, 1), dt.date(hi, 12, 31)
        fmt, col = "%Y", "연도"

    d = d[(d["Date"] >= pd.Timestamp(start)) & (d["Date"] <= pd.Timestamp(end))]
    if d.empty:
        st.info("선택한 기간에 데이터가 없습니다.")
        return

    # 기준은 선택한 기간이 시작되기 직전 종가(월별·연도별의 d["Date"]는 각 기간의 마지막 거래일이라 기준으로 쓸 수 없다)
    base = raw.loc[raw["Date"] < pd.Timestamp(start), "Close"]
    base = base.iloc[-1] if len(base) else d["Open"].iloc[0]
    hi_row, lo_row = d.loc[d["High"].idxmax()], d.loc[d["Low"].idxmin()]
    c = st.columns(4)
    is_live = live_at is not None and d["Date"].iloc[-1] == last
    day_chg = raw["Close"].pct_change().iloc[-1] * 100 if d["Date"].iloc[-1] == last and len(raw) > 1 else None
    c[0].metric(f"현재가 (실시간 {live_at:%m-%d %H:%M})" if is_live else f"종가 ({d['Date'].iloc[-1]:%Y-%m-%d})",
                f"{d['Close'].iloc[-1]:,.2f}", None if day_chg is None else f"{day_chg:+.2f}% (전일 대비)", delta_color="inverse")
    c[1].metric("기간 등락률", f"{(d['Close'].iloc[-1] / base - 1) * 100:+.2f}%")
    c[2].metric(f"기간 최고 ({hi_row['Date']:{fmt}})", f"{hi_row['High']:,.2f}")
    c[3].metric(f"기간 최저 ({lo_row['Date']:{fmt}})", f"{lo_row['Low']:,.2f}")

    index_charts(d, basis, fmt)

    table = pd.DataFrame({
        col: d["Date"].dt.strftime(fmt), "시가": d["Open"], "고가": d["High"], "저가": d["Low"],
        "종가": d["Close"], "전기 대비": d["Change"], "등락률(%)": d["ChangePct"],
    }).iloc[::-1]
    num = st.column_config.NumberColumn(format="%.2f")
    st.dataframe(table, hide_index=True, width="stretch",
                 column_config={k: num for k in table.columns[1:]})
    st.download_button("CSV 내려받기", table.to_csv(index=False).encode("utf-8-sig"),
                       f"kospi_index_{basis}.csv", "text/csv")


# ---------- 시장 지표: 공포지수·미 10년물 금리 ----------
def _position(pctile: float) -> str:
    return f"상위 {max(round(100 - pctile), 1)}%" if pctile >= 50 else f"하위 {max(round(pctile), 1)}%"


def macro_block(df: pd.DataFrame, key: str, quote: dict | None) -> pd.Series:
    info = kmacro.SERIES[key]
    unit = info["unit"]
    qday = (quote.get("day") or quote["time"].normalize()) if quote else None  # 미국 지표는 현지 날짜로 맞춘다
    cur = quote["price"] if quote else None
    hist = {y: kmacro.history(df, key, cur, qday, years=y) for y in kmacro.PERIODS}
    stats = {y: kmacro.summary(h) for y, h in hist.items()}
    s = hist[max(kmacro.PERIODS)]
    m = stats[min(kmacro.PERIODS)]
    st.subheader(info["name"])
    if not m:
        st.info("데이터가 아직 없습니다. '데이터 새로 받기'를 눌러 주세요.")
        return s
    live = bool(quote) and qday == m["date"]
    prev = quote.get("prev") if live and quote.get("prev") else m["prev"]
    gap = "p" if unit == "%" else ""  # 금리 차이는 %포인트
    st.metric(f"현재 (실시간 {quote['time']:%m-%d %H:%M})" if live else f"최근 값 ({m['date']:%Y-%m-%d} 종가)",
              f"{m['current']:.2f}{unit}", f"{m['current'] - prev:+.2f}{unit}{gap} (전일 대비)", delta_color="inverse")
    lines = []
    for y, t in stats.items():
        # 자료가 그 기간을 다 채우지 못하면 실제 시작 시점을 밝힌다
        label = f"{y}년" if kmacro.covers(t, y) else f"{y}년(자료 {t['first']:%Y-%m}~)"
        c = st.columns(4)
        c[0].metric(f"최근 {label} 평균", f"{t['mean']:.2f}{unit}")
        c[1].metric(f"{y}년 평균 대비", f"{t['diff']:+.2f}{unit}{gap}", f"{t['diff_pct']:+.1f}%", delta_color="inverse")
        c[2].metric(f"{y}년 중 위치", _position(t["pctile"]),
                    help="그 기간의 일별 값 가운데 지금 값이 놓인 자리입니다. '상위 10%'는 지금보다 높았던 날이 10%뿐이라는 뜻입니다. 1% 안쪽은 1%로 표시합니다.")
        c[3].metric(f"{y}년 범위", f"{t['min']:.2f} ~ {t['max']:.2f}{unit}")
        word = "높습니다" if t["diff"] > 0 else "낮습니다"
        lines.append(f"- 최근 {label} 평균 **{t['mean']:.2f}{unit}** 보다 **{abs(t['diff']):.2f}{unit}{gap}({abs(t['diff_pct']):.1f}%) {word}**. "
                     f"범위는 {t['min']:.2f}{unit}({t['min_date']:%Y-%m-%d}) ~ {t['max']:.2f}{unit}({t['max_date']:%Y-%m-%d}), "
                     f"중앙값 {t['median']:.2f}{unit}.")
    text = f"현재 **{m['current']:.2f}{unit}**" + (f" · 지금 수준은 통상 **{kmacro.vix_level(m['current'])}** 구간으로 봅니다." if key == "VIX" else "")
    st.markdown(text + "\n" + "\n".join(lines))
    fig = go.Figure(go.Scatter(x=s.index, y=s.values, mode="lines", line=dict(color=LINE, width=1.5), name=info["name"],
                               hovertemplate="%{x|%Y-%m-%d}<br>%{y:.2f}" + unit + "<extra></extra>"))
    for (y, t), dash_style, color in zip(stats.items(), ["dash", "dot"], ["#666", "#b26a00"]):
        fig.add_trace(go.Scatter(x=[t["first"], t["date"]], y=[t["mean"]] * 2, mode="lines",
                                 line=dict(color=color, width=1.5, dash=dash_style), name=f"{y}년 평균 {t['mean']:.2f}{unit}",
                                 hovertemplate=f"{y}년 평균 {t['mean']:.2f}{unit}<extra></extra>"))
    fig.add_trace(go.Scatter(x=[m["date"]], y=[m["current"]], mode="markers", marker=dict(color=UP, size=9),
                             name=f"현재 {m['current']:.2f}{unit}", hovertemplate="현재 %{y:.2f}" + unit + "<extra></extra>"))
    fig.update_layout(height=400, margin=dict(l=0, r=10, t=10, b=0), hovermode="x",
                      legend=dict(orientation="h", yanchor="bottom", y=1.12, x=0),
                      yaxis_title=info["name"] + (f"({unit})" if unit else ""))
    show_chart(fig, f"macro_{key}", timeline=True)
    return s


def page_macro() -> None:
    df, warn = get_macro()
    if warn:
        st.warning(warn)
    q = live_indices()
    st.title("시장 지표: 공포지수와 미국 10년물 국채금리")
    stored = f"{df['Date'].max():%Y-%m-%d}" if len(df) else "없음"
    st.caption(f"최근 10년·20년 일별 종가의 평균과 지금 값을 비교합니다. 저장된 마지막 날짜 {stored}. " + ZOOM_HELP
               + (f" 🟢 현재 값은 실시간 시세({(q.get('VIX') or q.get('US10Y')).get('source', '')}, 거래소 사정에 따라 15분 안팎 지연될 수 있음)입니다." if q.get("VIX") or q.get("US10Y")
                  else " 실시간 시세를 받지 못해 저장된 최근 종가를 보여줍니다."))
    series = {key: macro_block(df, key, q.get(key)) for key in kmacro.SERIES}
    st.caption("VIX는 미국 S&P 500 옵션에 반영된 향후 30일 예상 변동성으로, 흔히 '공포지수'라고 부릅니다. "
               "통상 15 미만은 안정, 20 이상은 불안, 30 이상은 공포 구간으로 봅니다. "
               "미국 10년물 국채금리는 10년 만기 미 국채의 시장 수익률입니다. 평균은 단순 산술평균이며 투자 권유가 아닙니다. "
               "일별 값은 미국 세인트루이스 연준 FRED에서 받고, 받지 못하면 VIX는 네이버 금융, 미 10년물은 미국 재무부 고시 값(없는 날은 네이버 금융)을 씁니다.")
    if not any(len(s) for s in series.values()):  # 저장본도 실시간 값도 없으면 표를 만들지 않는다
        return
    table = pd.concat(series, axis=1, sort=True).rename(columns={k: v["name"] for k, v in kmacro.SERIES.items()})
    table.index.name = "날짜"
    table = table.sort_index(ascending=False).reset_index()
    table["날짜"] = table["날짜"].dt.strftime("%Y-%m-%d")
    with st.expander("최근 20년 일별 값 보기"):
        st.dataframe(table, hide_index=True, width="stretch",
                     column_config={c: st.column_config.NumberColumn(format="%.2f") for c in table.columns[1:]})
    st.download_button("CSV 내려받기", table.to_csv(index=False).encode("utf-8-sig"), "macro_20y.csv", "text/csv")


# ---------- 화면 ----------
PAGES = ["시가총액 상위 종목", "코스피 지수", "시장 지표(공포지수·금리)"]
with st.sidebar:
    st.header("랑랑 코스피 분석기")
    page = st.radio("보기", PAGES)
    basis = "일별"
    if page != PAGES[2]:
        basis = st.radio("기준", ["일별", "월별", "연도별"], horizontal=True)
    exclude_pref, top_count = False, 20
    if page == PAGES[0]:
        top_count = st.radio("순위 범위", [10, 20], index=1, horizontal=True, format_func=lambda v: f"상위 {v}")
        exclude_pref = st.checkbox("우선주 제외", help="삼성전자우 같은 우선주를 순위에서 뺍니다.")
    st.divider()
    auto = st.toggle("실시간 자동 갱신", True, help="정해진 주기마다 화면을 다시 그리고 최신 시세와 새 데이터를 반영합니다.")
    every = st.select_slider("갱신 주기", [10, 30, 60, 300], value=30, disabled=not auto,
                             format_func=lambda v: f"{v}초" if v < 60 else f"{v // 60}분")
    if not klive.AVAILABLE:
        st.caption("이 설치본에는 실시간 시세 기능이 없어 저장된 일별 데이터만 자동으로 갱신합니다.")
    if st.button("데이터 새로 받기"):
        st.cache_data.clear()
        for name, fn, unit in [("시가총액", mc.update_top, "거래일 추가"), ("최근 거래일 시세", mc.update_recent, "거래일 채움"), ("코스피 지수", kidx.update_index, "거래일 추가"),
                             ("공포지수·국채금리", refresh_macro, "일 추가"),
                             ("종목 지표", kfund.update_fundamentals, "종목"), ("실적·전망치", kearn.update_earnings, "종목")]:
            try:
                with st.spinner(f"{name} 받는 중…"):
                    st.success(f"{name}: {fn()[1]}{unit}")
            except Exception as e:
                st.error(f"{name} 실패: {e}")


@st.fragment(run_every=every if auto else None)
def body() -> None:
    """화면 본문. 자동 갱신이 켜져 있으면 주기마다 이 부분만 다시 그린다."""
    if page == PAGES[0]:
        page_top(basis, exclude_pref, top_count)
    elif page == PAGES[1]:
        page_index(basis)
    else:
        page_macro()
    now = dt.datetime.now()
    st.caption(f"화면 갱신 {now:%Y-%m-%d %H:%M:%S}" + (f" · {every if every < 60 else every // 60}{'초' if every < 60 else '분'}마다 자동 갱신" if auto else " · 자동 갱신 꺼짐"))


body()
