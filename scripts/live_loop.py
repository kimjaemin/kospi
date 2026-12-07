"""장중에 1분쯤마다 현재가를 받아 웹앱의 일별 데이터에 반영한다. GitHub Actions(live.yml)가 실행한다.

오늘 값이 들어가는 파일(올해 시가총액, 월말 시가총액, 지수)만 다시 만들어 저장소의 live 가지에 올린다.
live 가지는 커밋 하나짜리로 매번 덮어쓰므로 main 의 기록이 늘지 않고 사이트를 다시 빌드하지도 않는다.
웹앱은 사이트의 데이터와 live 가지 중 나중에 만든 쪽을 쓴다.

끝날 때 표준 출력의 마지막 줄로 "again"(아직 장중, 이어서 실행) 또는 "stop" 을 알린다.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import traceback
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from kospi import index as kidx  # noqa: E402
from kospi import marcap as mc  # noqa: E402
from scripts import build_web_data  # noqa: E402

OUT = build_web_data.OUT
START, END = "0855", "1545"  # 한국 시간. 마감 뒤 한 번 더 받아 정규장 종가로 마무리한다
HOLIDAY_CHECK = "0920"  # 이 시각이 지나도 오늘 지수가 없으면 휴장일로 본다
INTERVAL = 60  # 초
RUN_MINUTES = 50  # 한 번 실행에서 도는 시간. 그 뒤에는 새 실행으로 이어 간다
BRANCH = "live"


def now() -> pd.Timestamp:
    return pd.Timestamp.now(tz="Asia/Seoul")


def git(*args: str, env: dict | None = None, text_in: str | None = None) -> str:
    r = subprocess.run(["git", *args], cwd=ROOT, env={**os.environ, **(env or {})}, input=text_in,
                       capture_output=True, text=True, check=True)
    return r.stdout.strip()


def publish(meta: dict) -> None:
    """오늘 값이 들어간 파일들만 담은 커밋 하나를 live 가지에 덮어쓴다."""
    files = ["index.json", f"top/{meta['topLast'][:4]}.json", "top/monthend.json"]
    if write_intraday(meta["topLast"]):
        files.append("intraday.json")
    meta = {**meta, "files": files}
    blobs = {f: git("hash-object", "-w", str(OUT / f)) for f in files}
    blobs["meta.json"] = git("hash-object", "-w", "--stdin", text_in=json.dumps(meta, ensure_ascii=False, separators=(",", ":")))
    env = {"GIT_INDEX_FILE": str(ROOT / ".git" / "live-index")}
    git("read-tree", "--empty", env=env)
    for f, sha in blobs.items():
        git("update-index", "--add", "--cacheinfo", f"100644,{sha},{f}", env=env)
    who = {"GIT_AUTHOR_NAME": "github-actions[bot]", "GIT_AUTHOR_EMAIL": "41898282+github-actions[bot]@users.noreply.github.com"}
    who.update({k.replace("AUTHOR", "COMMITTER"): v for k, v in who.items()})
    commit = git("commit-tree", git("write-tree", env=env), "-m", f"장중 데이터 {meta['built']}", env=who)
    git("push", "--force", "origin", f"{commit}:refs/heads/{BRANCH}")


def write_intraday(day: str) -> bool:
    """상위 종목의 오늘 분 단위 흐름. {day, t:[HHMM], s:{종목코드:[가격 또는 null]}} (방금 update_recent 가 받은 것을 쓴다)"""
    series = {}
    for code in list(mc._MINUTES):
        s = mc.intraday(code, pd.Timestamp(day), fetch=False)
        if len(s):
            series[code] = s
    if not series:
        return False
    df = pd.DataFrame(series).sort_index()
    build_web_data.dump(OUT / "intraday.json", {
        "day": day, "t": list(df.index),
        "s": {c: [None if pd.isna(v) else int(v) for v in df[c]] for c in df.columns}})
    return True


def once() -> dict:
    for name, fn in [("최근 거래일 시세", mc.update_recent), ("코스피 지수", kidx.update_index)]:
        try:
            fn()
        except Exception:  # 한쪽을 못 받아도 받은 것까지는 올린다
            print(f"{name} 실패", flush=True)
            traceback.print_exc()
    meta = build_web_data.main()
    publish(meta)
    print(f"{meta['built']} 올림 · 시가총액 {meta['topLast']} · 지수 {meta['indexLast']} · 장중 {meta['live']}", flush=True)
    return meta


def main() -> str:
    t = now()
    if t.weekday() >= 5 or t.strftime("%H%M") >= END:
        return "stop"
    if t.strftime("%H%M") < START:  # 일찍 시작했으면 장 시작 직전까지 기다린다
        wait = (t.normalize() + pd.Timedelta(hours=int(START[:2]), minutes=int(START[2:])) - t).total_seconds()
        if wait > RUN_MINUTES * 60:
            time.sleep(RUN_MINUTES * 60)
            return "again"
        time.sleep(wait)
    deadline = time.monotonic() + RUN_MINUTES * 60
    today = now().strftime("%Y%m%d")
    while True:
        began = time.monotonic()
        hhmm = now().strftime("%H%M")
        try:
            meta = once()
        except Exception:
            traceback.print_exc()
            meta = None
        if hhmm >= END:  # 방금 올린 것이 정규장 종가다
            return "stop"
        if meta and hhmm >= HOLIDAY_CHECK and meta["indexLast"] != today:
            print("오늘 지수가 없습니다. 휴장일로 보고 멈춥니다.", flush=True)
            return "stop"
        if time.monotonic() > deadline:
            return "again"
        time.sleep(max(5, INTERVAL - (time.monotonic() - began)))


if __name__ == "__main__":
    print(main(), flush=True)
