#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
A股风向标 · 每日快照生成器
数据来源：新浪财经公开行情/日线、东方财富公开新闻搜索
只生成规则模型的观察数据，不构成投资建议。
"""
from __future__ import annotations

import json
import math
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
ARCHIVE_DIR = DATA_DIR / "archive"
CZ = timezone(timedelta(hours=8))

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Referer": "https://finance.sina.com.cn/",
}
SINA_LIST = "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center.getHQNodeData"
SINA_KLINE = "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData"
EM_QUOTE = "https://push2.eastmoney.com/api/qt/stock/get"
EM_NEWS = "https://search-api-web.eastmoney.com/search/jsonp"

POS_WORDS = [
    "上涨", "涨停", "大涨", "新高", "突破", "中标", "订单", "签约", "增持", "回购",
    "预增", "扭亏", "超预期", "利好", "获批", "投产", "扩张", "合作", "收购", "分红",
    "净流入", "资金流入", "放量", "研发成功", "专利", "政策支持", "国产替代", "景气",
    "特高压", "电网投资", "设备更新", "铁路", "储能", "算力", "人工智能", "机器人",
    "央企", "国企改革", "业绩增长", "同比增长", "毛利率提升", "在手订单",
]
NEG_WORDS = [
    "下跌", "跌停", "大跌", "新低", "跌破", "亏损", "预亏", "下滑", "减持", "违规",
    "处罚", "立案", "调查", "诉讼", "商誉减值", "退市", "终止", "失败", "解禁",
    "质押", "债务", "逾期", "停产", "召回", "净流出", "资金流出", "缩量", "降价",
    "竞争加剧", "低于预期", "风险提示", "利空", "被问询", "监管", "股东减持",
]
THEMES = [
    "特高压", "电网", "储能", "铁路", "高铁", "人工智能", "算力", "机器人", "卫星",
    "大飞机", "信创", "网络安全", "充电桩", "新能源", "核电", "风电", "光伏", "军工",
    "医药", "消费", "白酒", "银行", "券商", "房地产", "有色", "煤炭", "化工", "半导体",
    "超超临界", "抽水蓄能", "虚拟电厂", "电力设备", "轨道交通", "铁路基建",
]
FOCUS = [
    {"code": "600268", "name": "国电南自", "symbol": "sh600268", "secid": "1.600268"},
    {"code": "002296", "name": "辉煌科技", "symbol": "sz002296", "secid": "0.002296"},
]
INDEXES = [
    ("sh000001", "上证指数"),
    ("sz399001", "深证成指"),
    ("sz399006", "创业板指"),
]


def clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def num(v, default=0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def pct(a: float, b: float) -> float:
    if not b:
        return 0.0
    return (a / b - 1.0) * 100.0


def rnd(v: float, n: int = 2) -> float:
    return round(float(v), n)


def clean_text(s: str) -> str:
    s = re.sub(r"<[^>]+>", "", s or "")
    s = s.replace("&nbsp;", " ").replace("&amp;", "&").replace("&quot;", '"')
    s = re.sub(r"\s+", " ", s).strip()
    return s


def request_json(url: str, params: dict, encoding: str | None = None, timeout: int = 35, retries: int = 2):
    last = None
    for attempt in range(retries + 1):
        try:
            r = requests.get(url, params=params, headers=HEADERS, timeout=timeout)
            if r.status_code != 200:
                raise RuntimeError(f"HTTP {r.status_code}")
            if encoding:
                r.encoding = encoding
            return r.json()
        except Exception as e:
            last = e
            if attempt < retries:
                time.sleep(0.4 + attempt * 0.4)
    raise last


def load_universe(limit: int = 420) -> list[dict]:
    """按市值从大到小取一只可交易的沪深 A 股样本池。"""
    out: list[dict] = []
    seen = set()
    for page in range(1, 9):
        try:
            arr = request_json(
                SINA_LIST,
                {"page": page, "num": 100, "sort": "mktcap", "asc": 0, "node": "hs_a", "symbol": "", "_s_r_a": "page"},
                encoding="gbk",
            )
        except Exception as e:
            print(f"[warn] universe page {page}: {e}", file=sys.stderr)
            break
        if not arr:
            break
        for it in arr:
            sym = str(it.get("symbol", ""))
            if not (sym.startswith("sh") or sym.startswith("sz")):
                continue
            if sym in seen:
                continue
            code = str(it.get("code", ""))
            name = clean_text(str(it.get("name", "")))
            if not code or not name:
                continue
            price = num(it.get("trade")) or num(it.get("settlement"))
            if price <= 0:
                continue
            seen.add(sym)
            out.append({
                "symbol": sym,
                "code": code,
                "name": name,
                "price": price,
                "settlement": num(it.get("settlement")),
                "changePct": num(it.get("changepercent")),
                "mktcap": num(it.get("mktcap")) / 10000.0,  # 万元 -> 亿元
                "nmc": num(it.get("nmc")) / 10000.0,
                "pe": num(it.get("per")),
                "pb": num(it.get("pb")),
                "turnover": num(it.get("turnoverratio")),
                "volume": num(it.get("volume")),
                "amount": num(it.get("amount")),
            })
            if len(out) >= limit:
                return out
    return out


def load_kline(symbol: str, length: int = 160) -> list[dict]:
    try:
        arr = request_json(
            SINA_KLINE,
            {"symbol": symbol, "scale": 240, "ma": "no", "datalen": length},
            encoding="gbk",
        )
    except Exception:
        return []
    rows = []
    for x in arr or []:
        try:
            rows.append({
                "date": str(x["day"])[:10],
                "open": float(x["open"]),
                "high": float(x["high"]),
                "low": float(x["low"]),
                "close": float(x["close"]),
                "volume": float(x["volume"]),
            })
        except Exception:
            continue
    return rows


def em_quote(secid: str) -> dict:
    fields = "f43,f57,f58,f60,f170,f44,f45,f46,f47,f48,f116,f117,f127,f162,f167,f164,f168,f169"
    try:
        obj = request_json(EM_QUOTE, {"secid": secid, "fields": fields}, timeout=25, retries=1)
        return obj.get("data") or {}
    except Exception:
        return {}


def fetch_news(keyword: str, size: int = 10) -> list[dict]:
    param = {
        "uid": "",
        "keyword": keyword,
        "type": ["cmsArticleWebOld"],
        "client": "web",
        "clientType": "web",
        "clientVersion": "curr",
        "param": {
            "cmsArticleWebOld": {
                "searchScope": "default",
                "sort": "time",
                "pageIndex": 1,
                "pageSize": size,
                "preTag": "",
                "postTag": "",
            }
        },
    }
    try:
        r = requests.get(
            EM_NEWS,
            params={"cb": "jQuery", "param": json.dumps(param, ensure_ascii=False)},
            headers={**HEADERS, "Referer": "https://so.eastmoney.com/"},
            timeout=35,
        )
        text = r.text
        obj = json.loads(text[text.find("(") + 1:text.rfind(")")])
        items = ((obj.get("result") or {}).get("cmsArticleWebOld")) or []
    except Exception as e:
        print(f"[warn] news {keyword}: {e}", file=sys.stderr)
        return []
    out = []
    for it in items:
        title = clean_text(str(it.get("title", "")))
        content = clean_text(str(it.get("content", "")))
        if not title:
            continue
        out.append({
            "date": str(it.get("date", "")),
            "title": title,
            "summary": content[:150],
            "media": clean_text(str(it.get("mediaName", ""))),
            "url": str(it.get("url", "")),
        })
    return out


def sentiment_for(text: str) -> tuple[int, list[str]]:
    pos = [w for w in POS_WORDS if w in text]
    neg = [w for w in NEG_WORDS if w in text]
    score = len(pos) - len(neg)
    return score, pos + neg


def recency_weight(date_str: str, now: datetime) -> float:
    try:
        dt = datetime.strptime(date_str[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=CZ)
        days = max(0.0, (now - dt).total_seconds() / 86400.0)
    except Exception:
        days = 30.0
    if days <= 1:
        return 1.2
    if days <= 3:
        return 1.0
    if days <= 7:
        return 0.7
    return 0.35


def enrich_news(items: list[dict], now: datetime) -> dict:
    scored = []
    themes = {}
    pos_count = neg_count = 0
    weighted = 0.0
    for it in items:
        sc, hits = sentiment_for(it["title"] + "。" + it.get("summary", ""))
        weight = recency_weight(it["date"], now)
        weighted += sc * weight
        tone = "positive" if sc > 0 else ("negative" if sc < 0 else "neutral")
        if tone == "positive":
            pos_count += 1
        elif tone == "negative":
            neg_count += 1
        for w in hits:
            if w in THEMES:
                themes[w] = themes.get(w, 0) + 1
        scored.append({**it, "tone": tone, "toneScore": sc})
    top_themes = [k for k, _ in sorted(themes.items(), key=lambda x: -x[1])[:3]]
    if weighted >= 2.2:
        tone_label = "偏多"
    elif weighted <= -1.8:
        tone_label = "偏空"
    else:
        tone_label = "中性"
    return {
        "items": scored[:10],
        "tone": tone_label,
        "weighted": round(weighted, 2),
        "positive": pos_count,
        "negative": neg_count,
        "neutral": max(0, len(scored) - pos_count - neg_count),
        "themes": top_themes,
            "summary": (
            f"最近 {len(scored)} 条相关资讯中，正面 {pos_count} 条、负面 {neg_count} 条；"
            + (f"高频主题：{'、'.join(top_themes)}。" if top_themes else "暂未形成明显主题。")
        ),
    }


def ema(values: list[float], n: int) -> list[float]:
    if not values:
        return []
    k = 2 / (n + 1)
    out = [values[0]]
    for v in values[1:]:
        out.append(out[-1] + k * (v - out[-1]))
    return out


def rsi(closes: list[float], n: int = 14) -> float:
    if len(closes) < n + 1:
        return 50.0
    gains = []
    losses = []
    for i in range(-n, 0):
        ch = closes[i] - closes[i - 1]
        gains.append(max(0.0, ch))
        losses.append(max(0.0, -ch))
    ag = sum(gains) / n
    al = sum(losses) / n
    if al == 0:
        return 100.0 if ag > 0 else 50.0
    rs = ag / al
    return 100 - 100 / (1 + rs)


def atr(rows: list[dict], n: int = 14) -> float:
    if len(rows) < n + 1:
        return 0.0
    trs = []
    for i in range(-n, 0):
        h, l, pc = rows[i]["high"], rows[i]["low"], rows[i - 1]["close"]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    return sum(trs) / n


def sma(values: list[float], n: int) -> float:
    if len(values) < n:
        return values[-1] if values else 0.0
    return sum(values[-n:]) / n


def tech(rows: list[dict]) -> dict:
    closes = [r["close"] for r in rows]
    vols = [r["volume"] for r in rows]
    c = closes[-1]
    ma5, ma10, ma20, ma60 = sma(closes, 5), sma(closes, 10), sma(closes, 20), sma(closes, 60)
    dif = [a - b for a, b in zip(ema(closes, 12), ema(closes, 26))]
    dea = ema(dif, 9)
    hist = dif[-1] - dea[-1]
    a14 = atr(rows, 14)
    atr_pct = (a14 / c * 100) if c else 0.0
    vol_ratio = (vols[-1] / (sum(vols[-21:-1]) / 20)) if len(vols) >= 21 and sum(vols[-21:-1]) > 0 else 1.0
    amount20 = (sum(v * p for v, p in zip(vols[-21:-1], closes[-21:-1])) / 20 / 1e8) if len(closes) >= 21 else 0.0
    return {
        "close": c,
        "ma5": ma5, "ma10": ma10, "ma20": ma20, "ma60": ma60,
        "rsi14": rsi(closes, 14),
        "dif": dif[-1], "dea": dea[-1], "macdHist": hist,
        "atr14": a14, "atrPct": atr_pct,
        "volRatio": vol_ratio,
        "amount20": amount20,
        "r5": pct(c, closes[-6]) if len(closes) >= 6 else 0.0,
        "r20": pct(c, closes[-21]) if len(closes) >= 21 else 0.0,
        "r60": pct(c, closes[-61]) if len(closes) >= 61 else 0.0,
        "high20": max(r["high"] for r in rows[-20:]),
        "low20": min(r["low"] for r in rows[-20:]),
        "high60": max(r["high"] for r in rows[-60:]),
        "low60": min(r["low"] for r in rows[-60:]),
        "lastDate": rows[-1]["date"],
        "prevClose": closes[-2] if len(closes) >= 2 else c,
        "lastChangePct": pct(c, closes[-2]) if len(closes) >= 2 else 0.0,
    }


def score_focus(t: dict, news: dict, market_score: float, name: str = "") -> dict:
    s = 0.0
    reasons = []
    risks = []
    c = t["close"]
    if c > t["ma5"]:
        s += 5; reasons.append("收盘价站上5日均线，短线仍有承接")
    else:
        s -= 4; risks.append("收盘价跌破5日均线，短线动能减弱")
    if c > t["ma10"]:
        s += 5
    if c > t["ma20"]:
        s += 8; reasons.append("站上20日均线，中期结构未破")
    else:
        s -= 8; risks.append("处于20日均线下方，中期趋势偏弱")
    if c > t["ma60"]:
        s += 5
    if t["ma5"] > t["ma10"] > t["ma20"]:
        s += 8; reasons.append("5/10/20日均线多头排列")
    elif t["ma5"] < t["ma10"] < t["ma20"]:
        s -= 8; risks.append("均线空头排列，反弹需要确认")
    s += clamp(t["r5"] * 0.9, -9, 9)
    s += clamp(t["r20"] * 0.45, -9, 9)
    if t["r5"] > 3:
        reasons.append(f"5日动量 +{t['r5']:.1f}%")
    if t["r20"] > 5:
        reasons.append(f"20日动量 +{t['r20']:.1f}%")
    if t["rsi14"] > 75:
        s -= 7; risks.append(f"RSI {t['rsi14']:.0f}，短线偏热")
    elif t["rsi14"] < 30:
        s += 2; risks.append(f"RSI {t['rsi14']:.0f}，处于超卖区，反弹持续性待观察")
    elif 50 <= t["rsi14"] <= 68:
        s += 3; reasons.append(f"RSI {t['rsi14']:.0f}，动量健康")
    if t["macdHist"] > 0:
        s += 5; reasons.append("MACD 红柱，趋势指标偏多")
    else:
        s -= 4; risks.append("MACD 位于零轴下方/绿柱，趋势指标偏弱")
    if t["volRatio"] >= 1.5 and t["r5"] >= 0:
        s += 4; reasons.append(f"量比 {t['volRatio']:.2f}，放量向上")
    elif t["volRatio"] >= 1.8 and t["r5"] < 0:
        s -= 5; risks.append(f"量比 {t['volRatio']:.2f}，放量下跌需警惕")
    if t["atrPct"] > 6:
        s -= 4; risks.append(f"ATR 波动 {t['atrPct']:.1f}%，波动偏大")
    gap_to_high = pct(c, t["high20"])
    if gap_to_high > -2.5:
        s += 3; reasons.append("接近20日高点，突破结构待确认")
    if c < t["low20"] * 1.02:
        s -= 3; risks.append("接近20日低点，防守位不宜再破")
    s += clamp(news["weighted"] * 2.2, -18, 18)
    if news["tone"] == "偏多":
        reasons.append(f"新闻面偏多：{news['summary']}")
    elif news["tone"] == "偏空":
        risks.append(f"新闻面偏空：{news['summary']}")
    direct_news = sum(1 for x in news["items"] if name and name in x.get("title", ""))
    if news["items"] and direct_news < 2:
        risks.append("资讯多为行业/概念稿，直接公司信息不足")
    s += clamp(market_score * 0.6, -8, 8)
    if t["r20"] > 8:
        risks.append("20日涨幅已超8%，注意获利回吐")
    risks.append(f"若放量跌破20日均线（{t['ma20']:.2f}），模型倾向会转弱")
    prob = round(clamp(50 + 24 * math.tanh(s / 55), 15, 85), 1)
    bias = "偏多" if s >= 10 else ("偏空" if s <= -10 else "中性")
    strength = "较强" if abs(s) >= 20 else ("中等" if abs(s) >= 8 else "偏弱")
    center = c * (1 + clamp(s, -35, 35) / 100 * 0.025)
    band = clamp(t["atrPct"] * 1.5, 2.0, 9.0)
    low5 = center * (1 - band / 100)
    high5 = center * (1 + band / 100)
    below = [x for x in [t["ma5"], t["ma10"], t["ma20"], t["low20"]] if x < c]
    above = [x for x in [t["high20"], t["high60"], t["ma60"]] if x > c]
    support = max(below) if below else c - t["atr14"]
    resistance = min(above) if above else c + t["atr14"]
    return {
        "rawScore": round(s, 1),
        "prob": prob,
        "bias": bias,
        "strength": strength,
        "range5d": [rnd(low5), rnd(high5)],
        "support": rnd(support),
        "resistance": rnd(resistance),
        "reasons": reasons[:5],
        "risks": risks[:4],
    }


def pick_score(t: dict, meta: dict) -> tuple[float, list[str], list[str]]:
    s = 32.0
    reasons, risks = [], []
    c = t["close"]
    if c > t["ma20"]:
        s += 12; reasons.append("收盘价站上20日均线")
    else:
        s -= 10; risks.append("仍在20日均线下方")
    if t["ma5"] > t["ma20"]:
        s += 6; reasons.append("5日均线高于20日均线")
    if t["ma10"] > t["ma20"]:
        s += 4
    if 0 <= t["r20"] <= 12:
        s += 8; reasons.append(f"20日动量 +{t['r20']:.1f}%")
    elif 12 < t["r20"] <= 20:
        s += 4
    elif t["r20"] < 0:
        s -= 5
    if -4 <= t["r5"] <= 5:
        s += 4
    if 45 <= t["rsi14"] <= 65:
        s += 6; reasons.append(f"RSI {t['rsi14']:.0f}，未超买")
    elif 65 < t["rsi14"] <= 72:
        s += 3
    elif t["rsi14"] > 78:
        s -= 5; risks.append("RSI 过热")
    if t["macdHist"] > 0:
        s += 5; reasons.append("MACD 红柱")
    else:
        s -= 3
    if 1.05 <= t["volRatio"] <= 2.2:
        s += 5; reasons.append(f"量比 {t['volRatio']:.2f}")
    if t["amount20"] >= 3:
        s += 3; reasons.append(f"20日均额 {t['amount20']:.1f} 亿")
    if 50 <= meta.get("mktcap", 0) <= 500:
        s += 3
    if t["atrPct"] > 5.5:
        s -= 3; risks.append(f"ATR {t['atrPct']:.1f}%，波动偏大")
    if t["r20"] > 25:
        s -= 4; risks.append("20日涨幅过大，追高风险")
    if c < t["ma20"] * 0.97:
        s -= 6
    return clamp(s, 0, 92), reasons, risks


def industry_for(code: str) -> str:
    """优先用新浪公司资料里的申万行业，避免东方财富接口限流时整列变成“其他”。"""
    try:
        url = f"https://vip.stock.finance.sina.com.cn/corp/go.php/vCI_CorpOtherInfo/stockid/{code}/menu_num/2.phtml"
        r = requests.get(url, headers={"User-Agent": HEADERS["User-Agent"]}, timeout=12)
        r.encoding = "gbk"
        m = re.search(r'所属行业板块.{0,600}?<td class="ct" align="center">([^<]{1,30})</td>', r.text, re.S)
        if m:
            return m.group(1).strip()
    except Exception:
        pass
    return "待补"


def market_status(now: datetime) -> str:
    if now.weekday() >= 5:
        return "休市"
    hm = now.hour * 100 + now.minute
    if 915 <= hm < 930:
        return "集合竞价"
    if 930 <= hm <= 1130 or 1300 <= hm <= 1500:
        return "交易中"
    if hm < 915:
        return "盘前"
    return "已收盘"


def main():
    now = datetime.now(CZ)
    status = market_status(now)
    print(f"[info] {now:%Y-%m-%d %H:%M:%S %Z} {status}")

    universe = load_universe(420)
    print(f"[info] universe {len(universe)}")

    # 只对样本池里市值较大/成交活跃的股票取日线
    kline_cache: dict[str, list[dict]] = {}
    def fetch_one(meta):
        rows = load_kline(meta["symbol"], 160)
        return meta["symbol"], rows

    with ThreadPoolExecutor(max_workers=10) as pool:
        futures = {pool.submit(fetch_one, m): m for m in universe}
        for fut in as_completed(futures):
            try:
                sym, rows = fut.result()
                if len(rows) >= 70:
                    kline_cache[sym] = rows
            except Exception:
                pass
    print(f"[info] klines {len(kline_cache)}")

    # 指数
    indices = []
    for sym, label in INDEXES:
        rows = load_kline(sym, 90)
        if len(rows) >= 30:
            c = rows[-1]["close"]
            indices.append({
                "name": label,
                "price": rnd(c),
                "changePct": rnd(pct(c, rows[-2]["close"])),
                "ma20": rnd(sma([x["close"] for x in rows], 20)),
                "r20": rnd(pct(c, rows[-21]["close"])) if len(rows) >= 21 else 0.0,
            })
    market_score = 0.0
    if indices:
        market_score = sum((1.0 if x["price"] > x["ma20"] else -1.0) + (0.5 if x["r20"] > 0 else -0.5) for x in indices) / len(indices) * 4
    # 样本广度
    above = 0
    for sym, rows in kline_cache.items():
        t = tech(rows)
        if t["close"] > t["ma20"]:
            above += 1
    breadth = round(above / max(1, len(kline_cache)) * 100)

    # 两大重点
    focus_out = []
    for f in FOCUS:
        rows = kline_cache.get(f["symbol"]) or load_kline(f["symbol"], 160)
        if len(rows) < 70:
            print(f"[warn] focus no kline {f['code']}", file=sys.stderr)
            continue
        t = tech(rows)
        q = em_quote(f["secid"])
        live_price = num(q.get("f43")) / 100 if q.get("f43") is not None else 0
        prev_close = num(q.get("f60")) / 100 if q.get("f60") is not None else t["prevClose"]
        live_pct = num(q.get("f170")) / 100 if q.get("f170") is not None else t["lastChangePct"]
        if live_price <= 0:
            live_price = t["close"]
            live_pct = t["lastChangePct"]
        news = enrich_news(fetch_news(f["name"], 10), now)
        model = score_focus(t, news, market_score, f["name"])
        industry = str(q.get("f127", "") or "").strip()
        if not industry or industry == "-":
            industry = industry_for(f["code"])
        focus_out.append({
            "code": f["code"], "name": f["name"],
            "industry": industry,
            "quoteLive": bool(q),
            "price": rnd(live_price),
            "prevClose": rnd(prev_close),
            "changePct": rnd(live_pct),
            "lastClose": rnd(t["close"]),
            "lastDate": t["lastDate"],
            "model": model,
            "tech": {
                "ma5": rnd(t["ma5"]), "ma10": rnd(t["ma10"]), "ma20": rnd(t["ma20"]), "ma60": rnd(t["ma60"]),
                "rsi14": rnd(t["rsi14"], 1), "atrPct": rnd(t["atrPct"], 2), "volRatio": rnd(t["volRatio"], 2),
                "r5": rnd(t["r5"], 2), "r20": rnd(t["r20"], 2), "r60": rnd(t["r60"], 2),
                "macdHist": rnd(t["macdHist"], 3), "amount20": rnd(t["amount20"], 2),
                "high20": rnd(t["high20"]), "low20": rnd(t["low20"]),
            },
            "news": news,
        })

    # 每日 5 只候选
    candidates = []
    for m in universe:
        rows = kline_cache.get(m["symbol"])
        if not rows:
            continue
        if any(x in m["name"] for x in ["ST", "*ST", "退"]):
            continue
        if m["code"].startswith(("688", "689", "8", "4")):
            continue
        if m["mktcap"] < 35 or m["mktcap"] > 650:
            continue
        t = tech(rows)
        c = t["close"]
        if c < 2.0 or c > 120 or t["amount20"] < 1.0:
            continue
        if t["lastChangePct"] > 9.2 or t["lastChangePct"] < -7.0:
            continue
        score, reasons, risks = pick_score(t, m)
        if c > t["ma20"] and 40 <= t["rsi14"] <= 76 and t["r20"] > -3:
            candidates.append({
                "meta": m, "tech": t, "score": score, "reasons": reasons, "risks": risks,
            })
    candidates.sort(key=lambda x: -x["score"])
    print(f"[info] candidates {len(candidates)}")

    # 给排名靠前的候选补行业（只补可能入选的前 20 个，控制请求量）
    for cand in candidates[:20]:
        cand["industry"] = industry_for(cand["meta"]["code"])
    picks = candidates[:5]

    picks_out = []
    for rank, cand in enumerate(picks[:5], 1):
        m, t = cand["meta"], cand["tech"]
        c = t["close"]
        # 为候选补一条新闻面
        news = enrich_news(fetch_news(m["name"], 3), now)
        entry_low = c - 0.55 * t["atr14"]
        entry_high = c + 0.30 * t["atr14"]
        stop = c - 1.15 * t["atr14"]
        target = c + 1.55 * t["atr14"]
        reasons = list(cand["reasons"])
        if cand.get("industry"):
            reasons.append(f"行业：{cand['industry']}")
        if news["items"]:
            reasons.append(f"资讯面：{news['tone']}，{news['summary']}")
        risks = list(cand["risks"])
        if news["tone"] == "偏空":
            risks.append("近期资讯偏空，注意事件冲击")
        if not risks:
            risks.append("模型未捕捉到明显利空，但仍需设好风险位")
        picks_out.append({
            "rank": rank,
            "code": m["code"],
            "name": m["name"],
            "industry": cand.get("industry") or "其他",
            "price": rnd(c),
            "changePct": rnd(t["lastChangePct"]),
            "score": round(cand["score"]),
            "bias": "偏多" if cand["score"] >= 70 else "观察",
            "range5d": [rnd(c * (1 - clamp(t["atrPct"] * 1.2, 2, 8) / 100)), rnd(c * (1 + clamp(t["atrPct"] * 1.2, 2, 8) / 100))],
            "entryZone": [rnd(entry_low), rnd(entry_high)],
            "stop": rnd(stop),
            "target": rnd(target),
            "atrPct": rnd(t["atrPct"], 2),
            "rsi14": rnd(t["rsi14"], 1),
            "r20": rnd(t["r20"], 2),
            "amount20": rnd(t["amount20"], 2),
            "reasons": reasons[:4],
            "risks": risks[:3],
            "news": {"tone": news["tone"], "summary": news["summary"], "items": news["items"][:2]},
        })

    # 市场新闻
    market_news = enrich_news(fetch_news("A股", 8), now)

    # 日期：用重点股最后交易日；若已收盘且今天是交易日，用今天
    last_dates = [x["lastDate"] for x in focus_out if x.get("lastDate")]
    trade_date = max(last_dates) if last_dates else now.strftime("%Y-%m-%d")
    if status == "已收盘" and now.weekday() < 5:
        trade_date = now.strftime("%Y-%m-%d")

    payload = {
        "app": "A股风向标",
        "version": "1.0",
        "generatedAt": now.isoformat(timespec="seconds"),
        "generatedLabel": now.strftime("%Y-%m-%d %H:%M"),
        "tradeDate": trade_date,
        "marketStatus": status,
        "source": {
            "quote": "新浪财经公开行情 / 东方财富公开行情",
            "news": "东方财富公开新闻搜索",
            "universe": f"沪深A股市值前 {len(universe)} 样本（实际取到 {len(kline_cache)} 只日线）",
        },
        "market": {
            "indices": indices,
            "score": round(market_score, 1),
            "breadth": breadth,
            "breadthLabel": f"样本中 {breadth}% 站上20日均线",
            "news": market_news,
            "summary": (
                "指数结构"
                + ("偏强" if market_score > 1 else ("偏弱" if market_score < -1 else "中性"))
                + f"，样本广度 {breadth}%；"
                + ("新闻面" + market_news["tone"] + "。" if market_news["items"] else "暂无足够市场新闻。")
            ),
        },
        "focus": focus_out,
        "picks": picks_out,
        "disclaimer": "本页为公开数据 + 规则模型的观察工具，不是投资建议，不承诺收益，也不保证涨跌判断准确。股市有风险，决策请自行独立判断。",
        "modelNote": "技术面截至上一交易日收盘；新闻取最近公开资讯；涨跌倾向为模型评分折算，不是统计概率。",
    }

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    (DATA_DIR / "latest.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    (ARCHIVE_DIR / f"{trade_date}.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[ok] wrote latest + archive {trade_date}; focus={len(focus_out)} picks={len(picks_out)}")


if __name__ == "__main__":
    main()
