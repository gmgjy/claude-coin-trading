#!/usr/bin/env python3
"""
그리드 스켈핑 봇 (1-shot, launchd/cron 주기 실행)

사용법:
  python3 scripts/scalping_eth.py <종목> <그리드%>

예시:
  python3 scripts/scalping_eth.py KRW-ETH 1.0
  python3 scripts/scalping_eth.py KRW-BTC 0.5
  python3 scripts/scalping_eth.py KRW-XRP 2.0

전략:
  매수: 포지션 없으면 즉시 10만원 시장가 매수
        직전 매수가 대비 -<그리드%>마다 10만원 추가매수 (일 최대 20회)
  매도: 평균매수가 대비 +<그리드%>마다 10만원씩 분할매도
        잔여 평가액 ≤ 10만원 시 전량매도
  손절: 없음
  알림: 매 실행마다 텔레그램 전송 (매매 여부 무관)
"""

from __future__ import annotations

import argparse
import fcntl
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
from dotenv import load_dotenv

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_DIR = SCRIPT_DIR.parent
load_dotenv(PROJECT_DIR / ".env")

UPBIT_API = "https://api.upbit.com/v1"
KST = timezone(timedelta(hours=9))

# 아래 변수들은 __main__에서 argparse로 주입됨
MARKET              = "KRW-ETH"
ADDITIONAL_BUY_DROP = 1.0
TAKE_PROFIT_STEP    = 1.0
STATE_FILE: Path    = PROJECT_DIR / "data" / "scalping_KRW-ETH_state.json"
LOCK_FILE: Path     = PROJECT_DIR / "data" / "scalping_KRW-ETH.lock"

# 고정 파라미터
BUY_AMOUNT     = 100_000   # 1회 매수/매도 금액 (KRW)
MAX_DAILY_BUYS = 20        # 일 최대 매수 횟수


# ── 락 파일 (중복 실행 방지) ──────────────────────────────
def acquire_lock():
    LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
    lock_fd = open(LOCK_FILE, "w")
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        lock_fd.write(str(os.getpid()))
        lock_fd.flush()
        return lock_fd
    except IOError:
        print("다른 인스턴스가 실행 중입니다. 종료합니다.")
        sys.exit(0)


def release_lock(fd):
    fcntl.flock(fd, fcntl.LOCK_UN)
    fd.close()
    LOCK_FILE.unlink(missing_ok=True)


# ── Upbit API ────────────────────────────────────────────
def api_get(path: str, params: dict | None = None):
    url = f"{UPBIT_API}{path}"
    if params:
        url += "?" + "&".join(f"{k}={v}" for k, v in params.items())
    r = requests.get(url, timeout=10)
    r.raise_for_status()
    return r.json()


def place_order(side: str, amount_or_qty: str) -> dict:
    if os.environ.get("EMERGENCY_STOP", "false").lower() == "true":
        return {"success": False, "dry_run": False, "error": "EMERGENCY_STOP 활성화"}

    if os.environ.get("DRY_RUN", "true").lower() == "true":
        return {"success": True, "dry_run": True, "side": side, "value": amount_or_qty}

    body = {"market": MARKET, "side": side}
    if side == "bid":
        body["ord_type"] = "price"   # 시장가 매수: KRW 금액 지정
        body["price"] = amount_or_qty
    else:
        body["ord_type"] = "market"  # 시장가 매도: 수량 지정
        body["volume"] = amount_or_qty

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


# ── 상태 관리 ────────────────────────────────────────────
def load_state() -> dict:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text())
    return {
        "active": False,
        "buy_count_today": 0,
        "last_buy_date": "",
        "total_qty": 0.0,
        "invested": 0.0,
        "avg_price": 0.0,
        "last_buy_price": 0.0,
        "next_sell_pct": TAKE_PROFIT_STEP,
    }


def save_state(state: dict):
    STATE_FILE.write_text(json.dumps(state, indent=2, ensure_ascii=False))


def reset_state(state: dict) -> dict:
    """포지션 청산 후 상태 초기화 (일별 매수 횟수는 유지)"""
    new_state = {
        "active": False,
        "buy_count_today": state["buy_count_today"],
        "last_buy_date": state["last_buy_date"],
        "total_qty": 0.0,
        "invested": 0.0,
        "avg_price": 0.0,
        "last_buy_price": 0.0,
        "next_sell_pct": TAKE_PROFIT_STEP,  # 그리드% 기준으로 초기화
    }
    save_state(new_state)
    return new_state


# ── 텔레그램 ─────────────────────────────────────────────
def escape_md(text: str) -> str:
    return re.sub(r"([_*\[\]()~`>#+\-=|{}.!\\])", r"\\\1", str(text))


def notify(msg_type: str, title: str, body: str):
    bot_token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    user_id   = os.environ.get("TELEGRAM_USER_ID", "")
    if not bot_token or not user_id:
        print(f"  [텔레그램 미설정] {title}")
        return
    emoji = {"buy": "🛒", "sell": "💰", "hold": "📊", "info": "📌"}.get(msg_type, "📌")
    ts    = datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S KST")
    text  = f"{emoji} *{escape_md(title)}*\n\n{escape_md(body)}\n\n_{escape_md(ts)}_"
    try:
        requests.post(
            f"https://api.telegram.org/bot{bot_token}/sendMessage",
            json={"chat_id": user_id, "text": text, "parse_mode": "MarkdownV2"},
            timeout=10,
        )
    except Exception as e:
        print(f"  [텔레그램 전송 실패] {e}")


# ── 메인 ────────────────────────────────────────────────
def run():
    coin     = MARKET.split("-")[1]   # KRW-ETH → ETH
    dry_run  = os.environ.get("DRY_RUN", "true").lower() == "true"
    mode     = "[DRY_RUN]" if dry_run else "[LIVE]"
    now_str  = datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S")
    today    = datetime.now(KST).strftime("%Y-%m-%d")

    # 시장 데이터
    ticker        = api_get("/ticker", {"markets": MARKET})[0]
    current_price = float(ticker["trade_price"])
    change_rate   = float(ticker.get("signed_change_rate", 0)) * 100

    state = load_state()

    # 일별 카운트 리셋
    if state["last_buy_date"] != today:
        state["buy_count_today"] = 0
        state["last_buy_date"]   = today
        save_state(state)

    remaining_value = state["total_qty"] * current_price if state["active"] else 0.0
    profit_pct = (
        (current_price - state["avg_price"]) / state["avg_price"] * 100
        if state["active"] and state["avg_price"] > 0 else 0.0
    )

    print(f"\n{'='*55}")
    print(f"  {coin}/KRW 그리드 스켈핑 {mode}  그리드: {ADDITIONAL_BUY_DROP:.1f}%")
    print(f"  [{now_str}]  현재가: {current_price:,.0f}원  ({change_rate:+.2f}%)")
    if state["active"]:
        sell_thresh = state["avg_price"] * (1 + state["next_sell_pct"] / 100)
        next_buy    = state["last_buy_price"] * (1 - ADDITIONAL_BUY_DROP / 100)
        print(f"  보유: {state['total_qty']:.6f} {coin}  평가액: {remaining_value:,.0f}원  손익: {profit_pct:+.2f}%")
        print(f"  평균단가: {state['avg_price']:,.0f}원  |  다음매도: {sell_thresh:,.0f}원 (+{state['next_sell_pct']:.1f}%)")
        print(f"  다음추가매수: {next_buy:,.0f}원 이하  |  오늘매수: {state['buy_count_today']}/{MAX_DAILY_BUYS}회")
    else:
        print(f"  포지션 없음  |  오늘 매수: {state['buy_count_today']}/{MAX_DAILY_BUYS}회")
    print(f"{'='*55}")

    # ── 포지션 보유 중 ────────────────────────────────────
    if state["active"]:
        sell_threshold = state["avg_price"] * (1 + state["next_sell_pct"] / 100)

        # [우선순위 1] 평균단가 대비 +next_sell_pct% 도달 → 분할매도
        if current_price >= sell_threshold:
            sell_qty = min(BUY_AMOUNT / current_price, state["total_qty"])
            order = place_order("ask", f"{sell_qty:.8f}")
            if order["success"]:
                dry_label     = " (DRY_RUN)" if order.get("dry_run") else ""
                sold_value    = sell_qty * current_price
                done_pct      = state["next_sell_pct"]
                state["total_qty"]     -= sell_qty
                state["next_sell_pct"] += TAKE_PROFIT_STEP
                new_remaining = state["total_qty"] * current_price

                save_state(state)
                next_sell_price = state["avg_price"] * (1 + state["next_sell_pct"] / 100)
                print(f"  → 분할매도 +{done_pct:.1f}%{dry_label}"
                      f"  {sell_qty:.6f} {coin} (~{sold_value:,.0f}원)"
                      f"  잔여: {new_remaining:,.0f}원  다음목표: +{state['next_sell_pct']:.1f}%")
                notify("sell", f"{coin} 분할매도 +{done_pct:.1f}%{dry_label}",
                       f"종목: {MARKET}  그리드: {ADDITIONAL_BUY_DROP:.1f}%\n"
                       f"가격: {current_price:,.0f}원\n"
                       f"매도수량: {sell_qty:.6f} {coin}\n"
                       f"매도금액: ~{sold_value:,.0f}원\n"
                       f"평균단가: {state['avg_price']:,.0f}원\n"
                       f"잔여 평가액: {new_remaining:,.0f}원\n"
                       f"다음 매도목표: +{state['next_sell_pct']:.1f}% ({next_sell_price:,.0f}원)\n"
                       f"오늘 매수: {state['buy_count_today']}/{MAX_DAILY_BUYS}회")
            else:
                print(f"  → 분할매도 실패: {order.get('error')}")

        # [우선순위 3] 직전 매수가 대비 -그리드% 하락 → 추가매수
        elif (state["buy_count_today"] < MAX_DAILY_BUYS
              and current_price <= state["last_buy_price"] * (1 - ADDITIONAL_BUY_DROP / 100)):
            old_last_buy = state["last_buy_price"]
            order = place_order("bid", str(BUY_AMOUNT))
            if order["success"]:
                dry_label    = " (DRY_RUN)" if order.get("dry_run") else ""
                new_qty      = BUY_AMOUNT / current_price
                new_total    = state["total_qty"] + new_qty
                new_invested = state["invested"] + BUY_AMOUNT
                drop_pct     = (current_price - old_last_buy) / old_last_buy * 100
                state["total_qty"]       = new_total
                state["invested"]        = new_invested
                state["avg_price"]       = new_invested / new_total
                state["last_buy_price"]  = current_price
                state["buy_count_today"] += 1
                save_state(state)
                sell_next = state["avg_price"] * (1 + state["next_sell_pct"] / 100)
                print(f"  → 추가매수 {state['buy_count_today']}회{dry_label}"
                      f"  ({drop_pct:+.2f}%)  평균단가: {state['avg_price']:,.0f}원")
                notify("buy", f"{coin} 추가매수 {state['buy_count_today']}회차{dry_label}",
                       f"종목: {MARKET}  그리드: {ADDITIONAL_BUY_DROP:.1f}%\n"
                       f"가격: {current_price:,.0f}원  ({drop_pct:+.2f}%)\n"
                       f"금액: {BUY_AMOUNT:,}원\n"
                       f"수량: {new_qty:.6f} {coin}\n"
                       f"평균단가: {state['avg_price']:,.0f}원\n"
                       f"총 수량: {new_total:.6f} {coin}\n"
                       f"총 투자금: {new_invested:,.0f}원\n"
                       f"다음 매도목표: +{state['next_sell_pct']:.1f}% ({sell_next:,.0f}원)\n"
                       f"오늘 매수: {state['buy_count_today']}/{MAX_DAILY_BUYS}회")
            else:
                print(f"  → 추가매수 실패: {order.get('error')}")

        # 홀딩
        else:
            sell_thresh = state["avg_price"] * (1 + state["next_sell_pct"] / 100)
            next_buy    = state["last_buy_price"] * (1 - ADDITIONAL_BUY_DROP / 100)
            reason_no_buy = (f"일 최대 도달 ({state['buy_count_today']}/{MAX_DAILY_BUYS}회)"
                             if state["buy_count_today"] >= MAX_DAILY_BUYS
                             else f"추가매수 대기 ({next_buy:,.0f}원 이하)")
            print(f"  → 홀딩  |  {reason_no_buy}  /  매도대기 ({sell_thresh:,.0f}원 이상)")
            notify("hold", f"{coin} 홀딩 중  [{mode}]",
                   f"종목: {MARKET}  그리드: {ADDITIONAL_BUY_DROP:.1f}%\n"
                   f"현재가: {current_price:,.0f}원  ({change_rate:+.2f}%)\n"
                   f"평균단가: {state['avg_price']:,.0f}원\n"
                   f"평가액: {remaining_value:,.0f}원  ({profit_pct:+.2f}%)\n"
                   f"보유수량: {state['total_qty']:.6f} {coin}\n"
                   f"다음 추가매수: {next_buy:,.0f}원 이하\n"
                   f"다음 매도목표: +{state['next_sell_pct']:.1f}% ({sell_thresh:,.0f}원)\n"
                   f"오늘 매수: {state['buy_count_today']}/{MAX_DAILY_BUYS}회")

    # ── 포지션 없음: 즉시 매수 ────────────────────────────
    else:
        if state["buy_count_today"] >= MAX_DAILY_BUYS:
            print(f"  → 일 최대 매수({MAX_DAILY_BUYS}회) 도달, 대기")
            notify("hold", f"{coin} 대기 중 (일 한도)  [{mode}]",
                   f"종목: {MARKET}  그리드: {ADDITIONAL_BUY_DROP:.1f}%\n"
                   f"현재가: {current_price:,.0f}원  ({change_rate:+.2f}%)\n"
                   f"오늘 매수: {state['buy_count_today']}/{MAX_DAILY_BUYS}회 (한도 도달)\n"
                   f"내일 자정 이후 재개")
        else:
            order = place_order("bid", str(BUY_AMOUNT))
            if order["success"]:
                dry_label = " (DRY_RUN)" if order.get("dry_run") else ""
                qty = BUY_AMOUNT / current_price
                state["active"]          = True
                state["total_qty"]       = qty
                state["invested"]        = float(BUY_AMOUNT)
                state["avg_price"]       = current_price
                state["last_buy_price"]  = current_price
                state["buy_count_today"] += 1
                state["next_sell_pct"]   = TAKE_PROFIT_STEP
                save_state(state)
                sell_target = current_price * (1 + TAKE_PROFIT_STEP / 100)
                print(f"  → 신규매수{dry_label}  {qty:.6f} {coin} @ {current_price:,.0f}원")
                notify("buy", f"{coin} 신규매수 1회차{dry_label}",
                       f"종목: {MARKET}  그리드: {ADDITIONAL_BUY_DROP:.1f}%\n"
                       f"가격: {current_price:,.0f}원\n"
                       f"금액: {BUY_AMOUNT:,}원\n"
                       f"수량: {qty:.6f} {coin}\n"
                       f"매도목표: {sell_target:,.0f}원 (+{TAKE_PROFIT_STEP:.1f}%)\n"
                       f"오늘 매수: {state['buy_count_today']}/{MAX_DAILY_BUYS}회")
            else:
                print(f"  → 신규매수 실패: {order.get('error')}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="그리드 스켈핑 봇",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
예시:
  python3 scripts/scalping_eth.py KRW-ETH 1.0
  python3 scripts/scalping_eth.py KRW-BTC 0.5
  python3 scripts/scalping_eth.py KRW-XRP 2.0
        """,
    )
    parser.add_argument("market",   help="거래 종목 (예: KRW-ETH, KRW-BTC, KRW-XRP)")
    parser.add_argument("grid_pct", type=float, help="그리드 간격 %% (예: 1.0, 0.5, 2.0)")
    args = parser.parse_args()

    if args.grid_pct <= 0:
        parser.error("grid_pct는 0보다 커야 합니다.")

    # 글로벌 파라미터 주입
    MARKET              = args.market.upper()
    ADDITIONAL_BUY_DROP = args.grid_pct
    TAKE_PROFIT_STEP    = args.grid_pct
    STATE_FILE          = PROJECT_DIR / "data" / f"scalping_{MARKET}_state.json"
    LOCK_FILE           = PROJECT_DIR / "data" / f"scalping_{MARKET}.lock"

    for key in ("UPBIT_ACCESS_KEY", "UPBIT_SECRET_KEY"):
        if not os.environ.get(key):
            print(f"오류: {key} 환경변수 미설정", file=sys.stderr)
            sys.exit(1)

    lock_fd = acquire_lock()
    try:
        run()
    except Exception as e:
        print(f"치명적 오류: {e}")
        notify("info", f"⚠️ {args.market} 스켈핑 봇 오류", str(e))
    finally:
        release_lock(lock_fd)
