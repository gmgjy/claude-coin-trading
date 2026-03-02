#!/usr/bin/env python3
"""
오늘 cron 실행 결과를 Supabase DB에 삽입하는 일회성 스크립트
"""

import os
import json
import requests
from datetime import datetime
from dotenv import load_dotenv

load_dotenv()

SUPABASE_URL = os.environ["SUPABASE_URL"]
SUPABASE_KEY = os.environ["SUPABASE_SERVICE_ROLE_KEY"]

HEADERS = {
    "apikey": SUPABASE_KEY,
    "Authorization": f"Bearer {SUPABASE_KEY}",
    "Content-Type": "application/json",
    "Prefer": "return=representation",
}


def insert(table: str, data: dict) -> dict:
    res = requests.post(f"{SUPABASE_URL}/rest/v1/{table}", headers=HEADERS, json=data)
    res.raise_for_status()
    result = res.json()
    return result[0] if result else {}


executions = [
    {
        "timestamp": "2026-03-03T01:08:42+09:00",
        "log_file": "20260303_010831",
        "started_at": "2026-03-03T01:08:31+09:00",
        "completed_at": "2026-03-03T01:09:58+09:00",
        "duration_ms": (
            datetime.fromisoformat("2026-03-03T01:09:58+09:00")
            - datetime.fromisoformat("2026-03-03T01:08:31+09:00")
        ).seconds * 1000,
        "decision": "관망",
        "confidence": 0.88,
        "reason": "매수 핵심 조건 미충족: 현재가(101,619,000)가 SMA(20)(98,855,350) 대비 +2.79% 상회로 매수 조건(-5% 이하) 불충족. RSI 48.22로 과매도 조건(≤30) 미충족. FGI 10으로 극도 공포는 충족하나 나머지 조건 미달 시 매수 금지. 24시간 +5.96% 급등 직후 스토캐스틱 92 과매수 신호. 이란 갈등 지정학적 리스크 상존.",
        "price": 101619000,
        "sma_20": 98855350,
        "rsi_14": 48.22,
        "fear_greed_value": 10,
        "fear_greed_class": "Extreme Fear",
        "change_rate_24h": 5.96,
        "portfolio": {
            "krw_balance": 17352906,
            "btc_balance": 0,
            "eth_balance": 0.18244,
            "xrp_balance": 483.33,
            "total_eval": 18898849,
            "total_profit_pct": 1.33,
        },
    },
    {
        "timestamp": "2026-03-03T01:11:16+09:00",
        "log_file": "20260303_011106",
        "started_at": "2026-03-03T01:11:06+09:00",
        "completed_at": "2026-03-03T01:12:39+09:00",
        "duration_ms": (
            datetime.fromisoformat("2026-03-03T01:12:39+09:00")
            - datetime.fromisoformat("2026-03-03T01:11:06+09:00")
        ).seconds * 1000,
        "decision": "관망",
        "confidence": 0.92,
        "reason": "매수 3개 조건 미충족 및 급등 후 관망 규칙 적용. FGI=10 충족, RSI=48.59(조건≤30 미충족), 현재가 SMA20 대비 +3.04%(조건 -5% 이하 미충족), 뉴스 부정적(이란 갈등, ETF 유출 90억 달러), 24시간 +6.22% 급등으로 필수 관망 구간.",
        "price": 101874000,
        "sma_20": 98868800,
        "rsi_14": 48.59,
        "fear_greed_value": 10,
        "fear_greed_class": "Extreme Fear",
        "change_rate_24h": 6.22,
        "portfolio": {
            "krw_balance": 17352906,
            "btc_balance": None,
            "eth_balance": 0.18244005,
            "eth_profit_pct": 4.98,
            "xrp_balance": 483.32527791,
            "xrp_profit_pct": 0.1,
            "total_eval": 18905754,
            "total_profit_pct": 1.78,
        },
    },
    {
        "timestamp": "2026-03-03T01:13:50+09:00",
        "log_file": "20260303_011339",
        "started_at": "2026-03-03T01:13:39+09:00",
        "completed_at": "2026-03-03T01:15:12+09:00",
        "duration_ms": (
            datetime.fromisoformat("2026-03-03T01:15:12+09:00")
            - datetime.fromisoformat("2026-03-03T01:13:39+09:00")
        ).seconds * 1000,
        "decision": "관망",
        "confidence": 0.88,
        "reason": "매수 조건 4개 중 1개만 충족(FGI=10). RSI=48.24(조건≤30 미충족), 현재가 SMA20 대비 +2.87%(조건 -5% 이하 미충족). BTC 미보유로 매도 대상 없음. 당일 +6% 급등으로 추가 관망 조건 발동.",
        "price": 101694000,
        "sma_20": 98855950,
        "rsi_14": 48.24,
        "fear_greed_value": 10,
        "fear_greed_class": "Extreme Fear",
        "change_rate_24h": 6.04,
        "portfolio": {
            "krw_balance": 17352906,
            "eth_profit_pct": 4.84,
            "xrp_profit_pct": 0.0,
            "total_profit_pct": 1.67,
        },
    },
]

for ex in executions:
    print(f"\n[{ex['log_file']}] 삽입 중...")

    # 1. decisions
    decision_row = {
        "market": "KRW-BTC",
        "decision": ex["decision"],
        "confidence": ex["confidence"],
        "reason": ex["reason"],
        "fear_greed_value": ex["fear_greed_value"],
        "rsi_value": ex["rsi_14"],
        "current_price": ex["price"],
        "sma20_price": ex["sma_20"],
        "executed": False,
        "created_at": ex["timestamp"],
    }
    d = insert("decisions", decision_row)
    decision_id = d.get("id")
    print(f"  decisions: {decision_id}")

    # 2. market_data
    market_row = {
        "market": "KRW-BTC",
        "price": ex["price"],
        "change_rate_24h": ex["change_rate_24h"],
        "fear_greed_value": ex["fear_greed_value"],
        "fear_greed_class": ex["fear_greed_class"],
        "rsi_14": ex["rsi_14"],
        "sma_20": ex["sma_20"],
        "created_at": ex["timestamp"],
    }
    m = insert("market_data", market_row)
    print(f"  market_data: {m.get('id')}")

    # 3. portfolio_snapshots
    p = ex["portfolio"]
    portfolio_row = {
        "total_krw": p["krw_balance"],
        "total_crypto_value": p.get("total_eval", p["krw_balance"]) - p["krw_balance"],
        "total_value": p.get("total_eval", p["krw_balance"]),
        "holdings": json.dumps(p),
        "cumulative_return": p.get("total_profit_pct"),
        "created_at": ex["timestamp"],
    }
    ps = insert("portfolio_snapshots", portfolio_row)
    print(f"  portfolio_snapshots: {ps.get('id')}")

    # 4. execution_logs
    started = datetime.fromisoformat(ex["started_at"])
    completed = datetime.fromisoformat(ex["completed_at"])
    log_row = {
        "execution_mode": "dry_run",
        "decision_id": decision_id,
        "duration_ms": ex["duration_ms"],
        "data_sources": json.dumps(["upbit", "fear_greed", "tavily", "playwright"]),
        "raw_output": f"logs/claude_responses/{ex['log_file']}.txt",
        "created_at": ex["started_at"],
    }
    el = insert("execution_logs", log_row)
    print(f"  execution_logs: {el.get('id')}")

print("\n완료!")
