#!/usr/bin/env python3
"""基準価額予報のデータを取得して data.js を作る。

使い方:  python3 update_data.py
  - 基準価額: 投資信託協会「投信総合検索ライブラリー」の公開CSV
  - 指数・為替・先物: Yahoo Finance の公開チャートデータ
Python 標準ライブラリだけで動きます（追加インストール不要）。
"""
import csv
import datetime as dt
import io
import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONFIG = HERE / "funds.json"
OUTPUT = HERE / "index.html"  # データは index.html に直接埋め込む
UA = {"User-Agent": "Mozilla/5.0"}
MAX_FUNDS = 5


def http_get(url, retries=3):
    for i in range(retries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
                return r.read()
        except Exception:
            if i == retries - 1:
                raise
            time.sleep(2)


# ---------- 指数・為替（Yahoo Finance） ----------
_chart_cache = {}


def chart(ticker):
    """{'price': 最新値, 'bars': [(date, close), ...]}（日付は取引所の現地日付）"""
    if ticker in _chart_cache:
        return _chart_cache[ticker]
    url = ("https://query1.finance.yahoo.com/v8/finance/chart/"
           + urllib.parse.quote(ticker) + "?range=1mo&interval=1d")
    res = json.loads(http_get(url))["chart"]["result"][0]
    meta = res["meta"]
    off = meta.get("gmtoffset", 0)
    closes = res["indicators"]["quote"][0]["close"]
    bars = {}
    for ts, c in zip(res.get("timestamp", []), closes):
        if c is None:
            continue
        d = (dt.datetime.fromtimestamp(ts, dt.timezone.utc) + dt.timedelta(seconds=off)).date()
        bars[d] = c  # 同じ日付が複数あれば後のもの（最新）を採用
    data = {"price": meta["regularMarketPrice"], "bars": sorted(bars.items())}
    _chart_cache[ticker] = data
    return data


def close_before(bars, day):
    """day より前（当日を含まない）の最後の終値"""
    xs = [(d, c) for d, c in bars if d < day]
    if not xs:
        raise ValueError(f"{day} より前の終値がありません")
    return xs[-1]


def close_on_or_before(bars, day):
    xs = [(d, c) for d, c in bars if d <= day]
    if not xs:
        raise ValueError(f"{day} 以前の終値がありません")
    return xs[-1]


# ---------- 基準価額（投資信託協会） ----------
def nav_history(isin, code):
    url = ("https://toushin-lib.fwg.ne.jp/FdsWeb/FDST030000/csv-file-download?"
           + urllib.parse.urlencode({"isinCd": isin, "associFundCd": code}))
    raw = http_get(url)
    for enc in ("utf-8-sig", "cp932"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    rows = []
    for r in csv.reader(io.StringIO(text)):
        if len(r) < 2 or not r[0].endswith("日"):
            continue
        try:
            d = dt.datetime.strptime(r[0], "%Y年%m月%d日").date()
            rows.append((d, int(r[1]), int(r[2]) if len(r) > 2 and r[2] else None))
        except ValueError:
            continue
    if not rows:
        raise ValueError("基準価額CSVが取得できませんでした（コードを確認してください）")
    return rows


def _dd_period(hist, weekly):
    """hist の期間内の最高値を基準にしたドローダウン推移と最大ドローダウン。
    series: [[1970-01-01からの日数, 基準価額, DD%], ...]（weekly=True なら週ごとに最も深い点）"""
    epoch = dt.date(1970, 1, 1)
    peak, peak_day = 0, None
    buckets = {}
    worst = None  # (dd, 底の日, 高値の日, 高値)
    for d, v, _ in hist:
        if v >= peak:
            peak, peak_day = v, d
        dd = (v / peak - 1) * 100
        key = d.isocalendar()[:2] if weekly else d
        if key not in buckets or dd < buckets[key][2]:
            buckets[key] = [(d - epoch).days, v, round(dd, 1)]
        if worst is None or dd < worst[0]:
            worst = (dd, d, peak_day, peak)
    last = hist[-1]
    cur = round((last[1] / peak - 1) * 100, 2)
    series = list(buckets.values())
    series[-1] = [(last[0] - epoch).days, last[1], cur]

    dd, bottom, pk_day, pk = worst
    recovered = next((d for d, v, _ in hist if d > bottom and v >= pk), None)
    ymd = lambda x: x.strftime("%Y/%m/%d") if x else None
    return {
        "series": series,
        "since": ymd(hist[0][0]),
        "current": round(cur, 1),
        "high": peak, "highDate": ymd(peak_day),
        "max": {"dd": round(dd, 1), "bottom": ymd(bottom), "peak": ymd(pk_day),
                "recovered": ymd(recovered),
                "days": ((recovered or last[0]) - pk_day).days},
    }


def _years_ago(d, n):
    try:
        return d.replace(year=d.year - n)
    except ValueError:  # 2/29
        return d.replace(year=d.year - n, day=28)


def drawdown_info(hist):
    """設定来・5年・3年・1年のドローダウン。設定日より前に遡る期間は省略。"""
    last_day = hist[-1][0]
    out = {"all": _dd_period(hist, weekly=True)}
    for key, years, weekly in (("5y", 5, True), ("3y", 3, True), ("1y", 1, False)):
        start = _years_ago(last_day, years)
        if hist[0][0] > start:
            continue
        out[key] = _dd_period([h for h in hist if h[0] >= start], weekly)
    return out


def next_business_day(d):
    d += dt.timedelta(days=1)
    while d.weekday() >= 5:  # 土日をスキップ（祝日は未考慮）
        d += dt.timedelta(days=1)
    return d


def pct(a, b):
    return (b / a - 1) * 100


def md(d):
    return f"{d.month:02d}/{d.day:02d}"


# ---------- 予想の計算 ----------
def forecast_fund(f, cfg):
    hist = nav_history(f["isin"], f["code"])
    nav_date, nav, aum = hist[-1]
    hi_date, hi = max(((d, v) for d, v, _ in hist), key=lambda x: (x[1], x[0]))

    idx = cfg["indices"][f["idx"]]
    ch = chart(idx["ticker"])
    note = None

    if idx["market"] == "us":
        # 基準価額(D)は米国の前日終値を反映 → 次回は最新値を反映
        _, frm = close_before(ch["bars"], nav_date)
        to = ch["price"]
    else:
        # 国内：基準価額(D)は当日終値を反映
        last_day, frm = close_on_or_before(ch["bars"], nav_date)
        if ch["bars"][-1][0] > nav_date:
            to = ch["price"]  # 翌営業日の取引が始まっている（場中なら現在値）
        else:
            # まだ翌営業日の取引前 → 日経225先物の動きから推定
            fut = chart(cfg["jpFutures"]["ticker"])["price"]
            _, n225 = close_on_or_before(chart(cfg["indices"]["n225"]["ticker"])["bars"], nav_date)
            to = frm * fut / n225
            note = "日経225先物から推定"

    ratio = to / frm
    fx = None
    if idx["usd"]:
        fxc = chart(cfg["fx"]["ticker"])
        _, fx_from = close_on_or_before(fxc["bars"], nav_date)
        fx_to = fxc["price"]
        ratio *= fx_to / fx_from
        fx = {"name": cfg["fx"]["name"], "from": round(fx_from, 2), "to": round(fx_to, 2),
              "pct": round(pct(fx_from, fx_to), 2)}

    pred = round(nav * ratio)
    return {
        "name": f["name"],
        "navDate": md(nav_date),
        "nav": nav,
        "predDate": md(next_business_day(nav_date)),
        "pred": pred,
        "pct": round((ratio - 1) * 100, 2),
        "high": hi,
        "highDate": f"{hi_date.year % 100}/{hi_date.month}/{hi_date.day}",
        "dd": round(pct(hi, nav), 1),
        "aum": aum,
        "index": {"name": idx["name"], "from": round(frm, 2), "to": round(to, 2),
                  "pct": round(pct(frm, to), 2), "note": note},
        "fx": fx,
        "drawdown": drawdown_info(hist),
    }


def main():
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    out_cats, errors = [], []
    for cat in cfg["categories"]:
        funds = []
        for f in cat["funds"]:
            try:
                funds.append(forecast_fund(f, cfg))
                print(f"  OK  {f['name']}")
            except Exception as e:
                errors.append(f"{f['name']}: {e}")
                print(f"  NG  {f['name']}: {e}", file=sys.stderr)
            time.sleep(0.3)
        funds.sort(key=lambda x: x["aum"] or 0, reverse=True)  # 純資産総額の大きい順
        out_cats.append({"id": cat["id"], "label": cat["label"], "funds": funds[:MAX_FUNDS]})

    now = dt.datetime.now(dt.timezone(dt.timedelta(hours=9)))
    data = {"generatedAt": now.strftime("%Y/%m/%d %H:%M"), "categories": out_cats, "errors": errors}
    # index.html の DATA:BEGIN〜DATA:END の間にデータを書き込む
    js = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    html = OUTPUT.read_text(encoding="utf-8")
    b = html.index("<!-- DATA:BEGIN")
    b = html.index("-->", b) + 3
    e = html.index("<!-- DATA:END -->")
    html = html[:b] + f"\n<script>window.FORECAST = {js};</script>\n" + html[e:]
    OUTPUT.write_text(html, encoding="utf-8")
    print(f"\n{OUTPUT.name} を更新しました（{data['generatedAt']}、失敗 {len(errors)} 件）")
    return 1 if errors and not any(c["funds"] for c in out_cats) else 0


if __name__ == "__main__":
    sys.exit(main())
