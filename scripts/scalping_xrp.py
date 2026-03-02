#!/usr/bin/env python3
"""
XRP/KRW 스켈핑 봇

전략: RSI(14) + 가격 하락 복합 전략
  - 1차 매수: RSI ≤ 45 AND 최근 20봉 고점 대비 -1% 이상 하락
  - 2차/3차 분할매수: 직전 매수가 대비 -1% 추가 하락 시
  - 익절: 평균매수가 대비 +1.5%
  - RSI 청산: RSI ≥ 65 AND 수익 상태
  - 손절: 평균매수가 대비 -2.5%

한도: 최대 100만원 (3회 균등 분할, 1회당 약 33만원)
주기: 3분 간격
알림: 매매 발생 시마다 텔레그램 전송
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode

import jwt
import requests

UPBIT_API = "https://api.upbit.com/v1"
MARKET = "KRW-XRP"
KST = timezone(timedelta(hours=9))

# 스켈핑 파라미터
MAX_BUDGET = 1_000_000
MAX_SPLITS = 3
SPLIT_AMOUNT = MAX_BUDGET // MAX_SPLITS  # ~333,333 KRW
MONITOR_INTERVAL = 180  # 3분 (초)

# 진입 조건
RSI_ENTRY = 45
PRICE_DROP_PCT = 1.0      # 최근 고점 대비 하락률 (%)
NEXT_BUY_DROP_PCT = 1.0   # 이전 매수가 대비 추가 하락률 (%)

# 청산 조건
TAKE_PROFIT_PCT = 1.5   # 익절 (%)
STOP_LOSS_PCT = -2.5    # 손절 (%)
RSI_EXIT = 65           # RSI 과매수 청산

STATE_FILE = Path("data/scalping_state.json")


# ── Upbit API ────────────────────────────────────────────
def api_get(path: str, params: dict | None = None) -> dict | list:
    url = f"{UPBIT_API}{path}"
    if params:
        url += "?" + "&".join(f"{k}={v}" for k, v in params.items())
    r = requests.get(url, timeout=10)
    r.raise_for_status()
    return r.json()


def place_order(side: str, amount: str) -> dict:
    """시장가 주문. DRY_RUN=true면 실제 주문 미실행."""
    if os.environ.get("EMERGENCY_STOP", "false").lower() == "true":
        return {"success": False, "dry_run": False, "error": "EMERGENCY_STOP 활성화"}

    if os.environ.get("DRY_RUN", "true").lower() == "true":
        return {"success": True, "dry_run": True, "side": side, "amount": amount}

    body = {"market": MARKET, "side": side}
    if side == "bid":
        body["ord_type"] = "price"   # 시장가 매수: price(KRW) 지정
        body["price"] = amount
    else:
        body["ord_type"] = "market"  # 시장가 매도: volume(수량) 지정
        body["volume"] = amount

    qs = urlencode(body)
    payload = {
        "access_key": os.environ["UPBIT_ACCESS_KEY"],
        "nonce": str(uuid.uuid4()),
        "timestamp": int(time.time() * 1000),
        "query_hash": hashlib.sha512(qs.encode()).hexdigest(),
        "query_hash_alg": "SHA512",
    }
    token = jwt.encode(payload, os.environ["UPBIT_SECRET_KEY"], algorithm="HS256")
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    r = requests.post(f"{UPBIT_API}/orders", json=body, headers=headers, timeout=10)
    return {"success": r.ok, "dry_run": False, "response": r.json(),
            "error": None if r.ok else r.text}


# ── 기술 지표 ────────────────────────────────────────────
def calc_rsi(prices: list, period: int = 14) -> float:
    if len(prices) < period + 1:
        return 50.0
    gains = losses = 0.0
    for i in range(1, period + 1):
        d = prices[i] - prices[i - 1]
        if d >= 0:
            gains += d
        else:
            losses -= d
    ag, al = gains / period, losses / period
    for i in range(period + 1, len(prices)):
        d = prices[i] - prices[i - 1]
        if d >= 0:
            ag = (ag * (period - 1) + d) / period
            al = al * (period - 1) / period
        else:
            ag = ag * (period - 1) / period
            al = (al * (period - 1) - d) / period
    return round(100.0 if al == 0 else 100 - 100 / (1 + ag / al), 2)


# ── 상태 관리 ────────────────────────────────────────────
def load_state() -> dict:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text())
    return {
        "active": False,
        "buy_count": 0,
        "total_qty": 0.0,
        "invested": 0.0,
        "avg_price": 0.0,
        "last_buy_price": 0.0,
    }


def save_state(state: dict):
    STATE_FILE.write_text(json.dumps(state, indent=2, ensure_ascii=False))


def reset_state() -> dict:
    state = {"active": False, "buy_count": 0, "total_qty": 0.0,
             "invested": 0.0, "avg_price": 0.0, "last_buy_price": 0.0}
    save_state(state)
    return state


# ── 텔레그램 ────────────────────────────────────────────
def escape_md(text: str) -> str:
    return re.sub(r"([_*\[\]()~`>#+\-=|{}.!\\])", r"\\\1", text)


def notify(msg_type: str, title: str, body: str):
    bot_token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    user_id = os.environ.get("TELEGRAM_USER_ID", "")
    if not bot_token or not user_id:
        print(f"  [텔레그램 미설정] {title}")
        return
    emoji = {"buy": "🛒", "sell": "💰", "stoploss": "🛑", "info": "📊"}.get(msg_type, "📌")
    ts = datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S KST")
    text = f"{emoji} *{escape_md(title)}*\n\n{escape_md(body)}\n\n_{escape_md(ts)}_"
    try:
        requests.post(
            f"https://api.telegram.org/bot{bot_token}/sendMessage",
            json={"chat_id": user_id, "text": text, "parse_mode": "MarkdownV2"},
            timeout=10,
        )
    except Exception as e:
        print(f"  [텔레그램 전송 실패] {e}")


# ── 메인 루프 ────────────────────────────────────────────
def run():
    dry_run = os.environ.get("DRY_RUN", "true").lower() == "true"
    mode = "[DRY_RUN]" if dry_run else "[LIVE]"

    print(f"\n{'='*55}")
    print(f"  XRP/KRW 스켈핑 봇 {mode}")
    print(f"  예산 {MAX_BUDGET:,}원 | {MAX_SPLITS}회 분할 | {MONITOR_INTERVAL//60}분 간격")
    print(f"  진입: RSI≤{RSI_ENTRY} + 고점대비 -{PRICE_DROP_PCT}%")
    print(f"  익절: +{TAKE_PROFIT_PCT}%  손절: {STOP_LOSS_PCT}%  RSI청산: ≥{RSI_EXIT}")
    print(f"{'='*55}\n")

    notify("info", f"XRP 스켈핑 봇 시작 {mode}",
           f"예산 {MAX_BUDGET:,}원 / {MAX_SPLITS}회 분할\n"
           f"진입: RSI≤{RSI_ENTRY} + 고점대비 -{PRICE_DROP_PCT}%\n"
           f"익절: +{TAKE_PROFIT_PCT}%  /  손절: {STOP_LOSS_PCT}%")

    while True:
        loop_start = time.time()
        now = datetime.now(KST).strftime("%H:%M:%S")

        try:
            # 데이터 수집 (5분봉 21개 → RSI 14 계산)
            ticker = api_get("/ticker", {"markets": MARKET})[0]
            candles = api_get("/candles/minutes/5", {"market": MARKET, "count": "21"})
            candles.reverse()

            closes = [c["trade_price"] for c in candles]
            highs = [c["high_price"] for c in candles]
            current_price = float(ticker["trade_price"])
            current_rsi = calc_rsi(closes, 14)
            recent_high = max(highs[-20:])
            drop_from_high = (current_price - recent_high) / recent_high * 100

            state = load_state()
            prefix = f"[{now}] {current_price:,.1f}원  RSI {current_rsi:.1f}  고점대비 {drop_from_high:+.2f}%"

            # ── 포지션 없음: 신규 진입 확인 ──────────────────
            if not state["active"]:
                if current_rsi <= RSI_ENTRY and drop_from_high <= -PRICE_DROP_PCT:
                    order = place_order("bid", str(SPLIT_AMOUNT))
                    if order["success"]:
                        qty = SPLIT_AMOUNT / current_price
                        state = {
                            "active": True,
                            "buy_count": 1,
                            "total_qty": qty,
                            "invested": float(SPLIT_AMOUNT),
                            "avg_price": current_price,
                            "last_buy_price": current_price,
                        }
                        save_state(state)
                        dry_label = " (DRY_RUN)" if order.get("dry_run") else ""
                        print(f"{prefix}  →  1차 매수 {SPLIT_AMOUNT:,}원{dry_label}")
                        notify("buy", f"XRP 1차 분할매수 (1/{MAX_SPLITS}){dry_label}",
                               f"가격: {current_price:,.1f}원\n"
                               f"금액: {SPLIT_AMOUNT:,}원\n"
                               f"수량: {qty:.2f} XRP\n"
                               f"RSI: {current_rsi:.1f}  /  고점대비: {drop_from_high:+.2f}%")
                    else:
                        print(f"{prefix}  →  매수 실패: {order.get('error', '')}")
                else:
                    cond_rsi = "✅" if current_rsi <= RSI_ENTRY else "❌"
                    cond_drop = "✅" if drop_from_high <= -PRICE_DROP_PCT else "❌"
                    print(f"{prefix}  |  대기 (RSI{cond_rsi} 낙폭{cond_drop})")

            # ── 포지션 보유: 추가매수 or 청산 확인 ──────────
            else:
                profit_pct = (current_price - state["avg_price"]) / state["avg_price"] * 100
                print(f"{prefix}  |  {state['buy_count']}차 보유  손익 {profit_pct:+.2f}%", end="")

                # 추가 분할매수
                if (state["buy_count"] < MAX_SPLITS
                        and current_price <= state["last_buy_price"] * (1 - NEXT_BUY_DROP_PCT / 100)):
                    order = place_order("bid", str(SPLIT_AMOUNT))
                    if order["success"]:
                        new_qty = SPLIT_AMOUNT / current_price
                        new_total_qty = state["total_qty"] + new_qty
                        new_invested = state["invested"] + SPLIT_AMOUNT
                        new_avg = new_invested / new_total_qty
                        state["buy_count"] += 1
                        state["total_qty"] = new_total_qty
                        state["invested"] = new_invested
                        state["avg_price"] = new_avg
                        state["last_buy_price"] = current_price
                        save_state(state)
                        dry_label = " (DRY_RUN)" if order.get("dry_run") else ""
                        print(f"  →  {state['buy_count']}차 매수{dry_label}")
                        notify("buy", f"XRP {state['buy_count']}차 분할매수 ({state['buy_count']}/{MAX_SPLITS}){dry_label}",
                               f"가격: {current_price:,.1f}원\n"
                               f"금액: {SPLIT_AMOUNT:,}원\n"
                               f"평균단가: {new_avg:,.1f}원\n"
                               f"총 투자금: {new_invested:,}원")
                    else:
                        print(f"  →  추가매수 실패: {order.get('error', '')}")

                # 익절 또는 RSI 청산
                elif profit_pct >= TAKE_PROFIT_PCT or (current_rsi >= RSI_EXIT and profit_pct > 0):
                    reason = "익절" if profit_pct >= TAKE_PROFIT_PCT else f"RSI({current_rsi:.0f}) 청산"
                    order = place_order("ask", f"{state['total_qty']:.8f}")
                    if order["success"]:
                        profit_amt = int(state["invested"] * profit_pct / 100)
                        dry_label = " (DRY_RUN)" if order.get("dry_run") else ""
                        print(f"  →  {reason} +{profit_pct:.2f}%{dry_label}")
                        notify("sell", f"XRP 청산 ({reason}){dry_label}",
                               f"가격: {current_price:,.1f}원\n"
                               f"수량: {state['total_qty']:.2f} XRP\n"
                               f"손익: {profit_pct:+.2f}%  (+{profit_amt:,}원)\n"
                               f"투자금: {state['invested']:,}원 → 회수")
                        state = reset_state()
                    else:
                        print(f"  →  청산 실패: {order.get('error', '')}")

                # 손절
                elif profit_pct <= STOP_LOSS_PCT:
                    order = place_order("ask", f"{state['total_qty']:.8f}")
                    if order["success"]:
                        loss_amt = int(abs(state["invested"] * profit_pct / 100))
                        dry_label = " (DRY_RUN)" if order.get("dry_run") else ""
                        print(f"  →  손절 {profit_pct:.2f}%{dry_label}")
                        notify("stoploss", f"XRP 손절 실행{dry_label}",
                               f"가격: {current_price:,.1f}원\n"
                               f"수량: {state['total_qty']:.2f} XRP\n"
                               f"손익: {profit_pct:+.2f}%  (-{loss_amt:,}원)\n"
                               f"분할 횟수: {state['buy_count']}회")
                        state = reset_state()
                    else:
                        print(f"  →  손절 실패: {order.get('error', '')}")

                else:
                    print(f"  |  홀딩")

        except KeyboardInterrupt:
            print("\n\n봇 종료 중...")
            state = load_state()
            if state["active"]:
                print(f"⚠️  미청산 포지션: {state['total_qty']:.2f} XRP @ 평균 {state['avg_price']:,.1f}원")
                notify("info", "⚠️ XRP 스켈핑 봇 종료 (미청산 포지션)",
                       f"XRP {state['total_qty']:.2f}개 @ {state['avg_price']:,.1f}원\n"
                       f"수동 처리 필요")
            else:
                notify("info", "XRP 스켈핑 봇 종료", "포지션 없이 정상 종료")
            sys.exit(0)

        except Exception as e:
            print(f"\n[{now}] 오류: {e}")
            notify("info", "⚠️ 스켈핑 봇 오류", str(e))

        # 다음 루프까지 대기
        elapsed = time.time() - loop_start
        sleep_time = max(0, MONITOR_INTERVAL - elapsed)
        if sleep_time > 0:
            print(f"  다음 점검: {sleep_time:.0f}초 후")
            time.sleep(sleep_time)


if __name__ == "__main__":
    for key in ("UPBIT_ACCESS_KEY", "UPBIT_SECRET_KEY"):
        if not os.environ.get(key):
            print(f"오류: {key} 환경변수 미설정", file=sys.stderr)
            sys.exit(1)
    run()
