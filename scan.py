"""저가 레이더 — 매일 장 마감 후 감시 종목을 점검해 data.json을 만든다.

GitHub Actions(.github/workflows/scan.yml)가 하루 두 번 실행한다.
  · 한국장 마감 후 16:10 KST  · 미국장 마감 후 06:40 KST
점수는 '규칙 기반 참고 지표'이며 매수·매도 권유가 아니다.
"""
import json, math, os, sys, datetime as dt

# ── 감시 종목 ───────────────────────────────────────────────
# group: big=지수 대표 우량주, ai=AI·반도체 성장주, ipo=최근 상장
UNIVERSE = [
    # 미국 — 지수 대표 우량주 (S&P500·나스닥)
    ("AAPL", "애플", "US", "big"), ("MSFT", "마이크로소프트", "US", "big"),
    ("GOOGL", "알파벳(구글)", "US", "big"), ("AMZN", "아마존", "US", "big"),
    ("META", "메타", "US", "big"), ("TSLA", "테슬라", "US", "big"),
    ("JPM", "JP모건", "US", "big"), ("LLY", "일라이릴리", "US", "big"),
    ("COST", "코스트코", "US", "big"), ("NFLX", "넷플릭스", "US", "big"),
    # 미국 — AI·반도체
    ("NVDA", "엔비디아", "US", "ai"), ("AVGO", "브로드컴", "US", "ai"),
    ("AMD", "AMD", "US", "ai"), ("MU", "마이크론", "US", "ai"),
    ("TSM", "TSMC", "US", "ai"), ("PLTR", "팔란티어", "US", "ai"),
    # 미국 — 최근 상장
    ("ANT", "앤트로픽", "US", "ipo"), ("CBRS", "세레브라스", "US", "ipo"),
    ("CRWV", "코어위브", "US", "ipo"), ("CRCL", "서클", "US", "ipo"),
    ("FIG", "피그마", "US", "ipo"),
    # 한국 — 코스피 대표 우량주
    ("005930.KS", "삼성전자", "KR", "ai"), ("000660.KS", "SK하이닉스", "KR", "ai"),
    ("042700.KS", "한미반도체", "KR", "ai"),
    ("373220.KS", "LG에너지솔루션", "KR", "big"), ("207940.KS", "삼성바이오로직스", "KR", "big"),
    ("005380.KS", "현대차", "KR", "big"), ("105560.KS", "KB금융", "KR", "big"),
    ("035420.KS", "NAVER", "KR", "big"), ("012450.KS", "한화에어로스페이스", "KR", "big"),
    ("329180.KS", "HD현대중공업", "KR", "big"), ("034020.KS", "두산에너빌리티", "KR", "big"),
    # 한국 — 코스닥 대표주
    ("196170.KQ", "알테오젠", "KR", "big"), ("247540.KQ", "에코프로비엠", "KR", "big"),
    ("086520.KQ", "에코프로", "KR", "big"), ("028300.KQ", "HLB", "KR", "big"),
    ("277810.KQ", "레인보우로보틱스", "KR", "ai"),
    # 한국 — 최근 상장
    ("439960.KQ", "코스모로보틱스", "KR", "ipo"), ("477850.KQ", "마키나락스", "KR", "ipo"),
]
INDICES = [
    ("^GSPC", "S&P 500", "US"), ("^IXIC", "나스닥", "US"),
    ("^KS11", "코스피", "KR"), ("^KQ11", "코스닥", "KR"),
]
# 사용자가 정한 코스피 기준 (5단계 분할매수 전략)
KOSPI_ATH = 9385.59
STAGES = [-0.15, -0.25, -0.35, -0.45]

OVERHEAT_STRONG = 70   # 이 점수 이상만 '강한 과열'
OVERHEAT_MAX = 3       # 화면에 최대 3개


def clamp(x, lo=0.0, hi=1.0):
    return max(lo, min(hi, x))


def rsi14(closes):
    """Wilder 방식 RSI(14)."""
    if len(closes) < 15:
        return None
    gains, losses = [], []
    for a, b in zip(closes[:-1], closes[1:]):
        d = b - a
        gains.append(max(d, 0)); losses.append(max(-d, 0))
    ag = sum(gains[:14]) / 14; al = sum(losses[:14]) / 14
    for g, l in zip(gains[14:], losses[14:]):
        ag = (ag * 13 + g) / 14; al = (al * 13 + l) / 14
    if al == 0:
        return 100.0
    return 100 - 100 / (1 + ag / al)


def num(v):
    try:
        v = float(v)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def quality(pm, roe):
    if pm is None:
        return "자료없음"
    if pm <= 0:
        return "적자"
    if pm >= 0.05 and (roe is None or roe >= 0.08):
        return "우량"
    return "보통"


def analyze(closes, info, group):
    """closes: 최근 약 1년 종가 목록(오래된 것 → 최신). info: fpe, tgt, pm, roe."""
    c = closes[-1]
    hi = max(closes); lo = min(closes)
    dd = c / hi - 1
    n_ma = min(200, len(closes))
    ma = sum(closes[-n_ma:]) / n_ma
    gap = c / ma - 1
    r = rsi14(closes)
    r20 = c / closes[-21] - 1 if len(closes) > 21 else None
    r1 = c / closes[-2] - 1 if len(closes) > 1 else None

    fpe = num(info.get("fpe")); tgt = num(info.get("tgt"))
    pm = num(info.get("pm")); roe = num(info.get("roe"))
    up = tgt / c - 1 if tgt else None

    # ── 저가 점수 (0~100) ──
    p_dd = clamp((-dd - 0.10) / 0.40) * 40                        # 고점 대비 −10%→0, −50%→40
    p_rsi = clamp((50 - r) / 20) * 20 if r is not None else 0      # RSI 50→0, 30→20
    p_ma = clamp(-gap / 0.20) * 10                                 # 200일선 아래 20%→10
    p_up = clamp(up / 0.50) * 15 if up is not None else 0          # 목표가까지 +50%→15
    p_pe = clamp((40 - fpe) / 30) * 15 if fpe and fpe > 0 else 0   # 예상PER 10이하→15, 40이상→0
    low = round(p_dd + p_rsi + p_ma + p_up + p_pe)

    # ── 과열 점수 (0~100) ──
    h_hi = clamp((dd + 0.10) / 0.10) * 30                          # 고점 −10%→0, 고점→30
    h_rsi = clamp((r - 60) / 20) * 30 if r is not None else 0      # RSI 60→0, 80→30
    h_ma = clamp((gap - 0.15) / 0.35) * 25                         # 200일선 위 15%→0, 50%→25
    h_r20 = clamp((r20 - 0.10) / 0.30) * 15 if r20 is not None else 0  # 한 달 +10%→0, +40%→15
    heat = round(h_hi + h_rsi + h_ma + h_r20)

    q = quality(pm, roe)
    notes = []
    if len(closes) < 200:
        notes.append(f"상장 {len(closes)}거래일 — 자료가 짧아 신뢰도 낮음")
    if q == "적자":
        notes.append("아직 적자 기업 — 값이 싸 보여도 위험이 큼")
    if r20 is not None and r20 < -0.15:
        notes.append("최근 한 달 급락 중 — 한 번에 사지 말고 나눠서")
    if fpe and 0 < fpe < 5 and group == "ai":
        notes.append("예상 PER이 매우 낮음 — 반도체 이익이 정점일 수 있음")

    return dict(
        price=c, high=hi, low52=lo, dd=dd, rsi=r, ma200=ma, gap=gap, r20=r20, r1=r1,
        fpe=fpe, tgt=tgt, up=up, pm=pm, roe=roe, quality=q,
        low_score=low, low_parts=dict(dd=round(p_dd), rsi=round(p_rsi), ma=round(p_ma),
                                      up=round(p_up), pe=round(p_pe)),
        heat_score=heat, heat_parts=dict(hi=round(h_hi), rsi=round(h_rsi), ma=round(h_ma),
                                         r20=round(h_r20)),
        notes=notes, days=len(closes),
        spark=[round(x, 4) for x in closes[-60:]],
    )


def index_row(sym, name, mkt, closes, dates):
    c = closes[-1]; hi = max(closes)
    row = dict(sym=sym, name=name, mkt=mkt, price=c, high=hi, dd=c / hi - 1,
               r1=c / closes[-2] - 1, date=dates[-1], spark=[round(x, 2) for x in closes[-120:]],
               high_label="최근 1년 고점")
    if sym == "^KS11":
        row["ath"] = KOSPI_ATH; row["dd_ath"] = c / KOSPI_ATH - 1
        row["stage_lines"] = [dict(pct=s, level=round(KOSPI_ATH * (1 + s), 2)) for s in STAGES]
        row["stage"] = sum(1 for s in STAGES if row["dd_ath"] <= s)  # 도달한 단계 수
    return row


WEEK_DAYS = 5  # 주간 탭: 최근 5거래일


def is_pick(a):
    """'오늘의 저가 후보'와 같은 기준: 흑자(우량·보통) + 상장 200거래일 이상 + 저가 점수 50 이상."""
    return a["quality"] in ("우량", "보통") and a["days"] >= 200 and a["low_score"] >= 50


def weekly(stock_data, index_data, n=WEEK_DAYS):
    """최근 n거래일 각각의 날까지의 가격으로 저가 점수를 다시 계산한다.
    목표가·예상 PER·이익률은 오늘 값을 그대로 쓴다(과거 값은 구할 수 없음)."""
    import bisect
    out = {}
    for mkt, ref in (("US", "^GSPC"), ("KR", "^KS11")):
        if ref in index_data:
            days = index_data[ref][1][-n:]
        else:  # 지수가 없으면 종목 날짜에서 고른다
            ds = sorted({d for s, nm, m, g in UNIVERSE if m == mkt and s in stock_data
                         for d in stock_data[s][1][-n:]})
            days = ds[-n:]
        rows = []
        for sym, name, m, group in UNIVERSE:
            if m != mkt or sym not in stock_data:
                continue
            closes, dates, info = stock_data[sym]
            scores, picks = [], []
            for d in days:
                i = bisect.bisect_right(dates, d)  # d일까지의 종가 개수
                if i < 15:
                    scores.append(None); picks.append(False); continue
                a = analyze(closes[:i], info, group)
                scores.append(a["low_score"]); picks.append(is_pick(a))
            got = [s for s in scores if s is not None]
            rows.append(dict(sym=sym, name=name, mkt=mkt, group=group,
                             scores=scores, picks=picks, hits=sum(picks),
                             avg=round(sum(got) / len(got)) if got else None))
        rows.sort(key=lambda r: (-r["hits"], -(r["avg"] or 0)))
        out[mkt] = dict(days=days, rows=rows)
    return out


def build(stock_data, index_data, prev=None, generated_at=None):
    """stock_data: {sym: (closes, dates, info)}  index_data: {sym: (closes, dates)}"""
    stocks, errors = [], []
    for sym, name, mkt, group in UNIVERSE:
        if sym not in stock_data:
            errors.append(sym); continue
        closes, dates, info = stock_data[sym]
        if len(closes) < 15:
            errors.append(sym); continue
        a = analyze(closes, info, group)
        a.update(sym=sym, name=name, mkt=mkt, group=group, date=dates[-1])
        stocks.append(a)

    prev_heat = set((prev or {}).get("overheat_syms", []))
    hot = sorted([s for s in stocks if s["heat_score"] >= OVERHEAT_STRONG],
                 key=lambda s: -s["heat_score"])
    for s in stocks:
        s["is_hot"] = s in hot
        s["hot_new"] = s["is_hot"] and s["sym"] not in prev_heat

    idx = [index_row(sym, name, mkt, *index_data[sym]) for sym, name, mkt in INDICES
           if sym in index_data]
    return dict(
        generated_at=generated_at or dt.datetime.now(dt.timezone.utc).isoformat(timespec="minutes"),
        indices=idx,
        stocks=sorted(stocks, key=lambda s: -s["low_score"]),
        overheat=[s["sym"] for s in hot[:OVERHEAT_MAX]],
        overheat_syms=[s["sym"] for s in hot],
        overheat_new=[s["sym"] for s in hot if s["hot_new"]],
        errors=errors,
        weekly=weekly(stock_data, index_data),
        rules=dict(overheat_strong=OVERHEAT_STRONG, kospi_ath=KOSPI_ATH),
    )


# ── GitHub Actions에서 실행: yfinance로 데이터 수집 ──
def fetch_yf():
    import yfinance as yf
    stock_data, index_data = {}, {}

    def hist(sym):
        h = yf.Ticker(sym).history(period="1y", interval="1d", auto_adjust=True)
        h = h.dropna(subset=["Close"])
        return [float(x) for x in h["Close"]], [d.strftime("%Y-%m-%d") for d in h.index]

    for sym, *_ in INDICES:
        try:
            index_data[sym] = hist(sym)
        except Exception as e:
            print("index fail", sym, e, file=sys.stderr)
    for sym, *_ in UNIVERSE:
        try:
            closes, dates = hist(sym)
            inf = yf.Ticker(sym).info or {}
            n = inf.get("numberOfAnalystOpinions") or 0
            info = dict(fpe=inf.get("forwardPE"),
                        tgt=inf.get("targetMeanPrice") if n >= 3 else None,
                        pm=inf.get("profitMargins"), roe=inf.get("returnOnEquity"))
            stock_data[sym] = (closes, dates, info)
        except Exception as e:
            print("stock fail", sym, e, file=sys.stderr)
    return stock_data, index_data


if __name__ == "__main__":
    out = os.environ.get("OUT", "data.json")
    prev = None
    if os.path.exists(out):
        try:
            prev = json.load(open(out, encoding="utf-8"))
        except Exception:
            prev = None
    sd, idd = fetch_yf()
    data = build(sd, idd, prev)
    if len(data["stocks"]) < len(UNIVERSE) // 2:
        sys.exit("수집 실패가 많아 data.json을 덮어쓰지 않음")
    json.dump(data, open(out, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    print(f"ok: {len(data['stocks'])} stocks, overheat={data['overheat']}, errors={data['errors']}")
