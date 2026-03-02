#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────
# 그리드 스켈핑 봇 스케줄러 등록/해제 도우미
#   - macOS: launchd (~/Library/LaunchAgents/)
#   - Linux: crontab
#   - 지원 간격: 1분 ~ 24시간
#
# 사용법:
#   bash scripts/setup_eth_cron.sh install    # 스케줄 등록
#   bash scripts/setup_eth_cron.sh remove     # 스케줄 해제
#   bash scripts/setup_eth_cron.sh status     # 등록 상태 확인
# ──────────────────────────────────────────────────────────

set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
SCRIPT_PY="${PROJECT_DIR}/scripts/scalping_eth.py"
VENV_PYTHON="${PROJECT_DIR}/.venv/bin/python3"

# 색상
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
BOLD='\033[1m'
NC='\033[0m'

IS_MACOS=false
[[ "$(uname)" == "Darwin" ]] && IS_MACOS=true

# ── 공통: 종목 / 그리드% 입력 ─────────────────────────────
ask_market_and_grid() {
  echo -e "${BOLD}거래 종목을 선택하세요:${NC}"
  echo ""
  echo "  1) KRW-ETH  (이더리움)"
  echo "  2) KRW-BTC  (비트코인)"
  echo "  3) KRW-XRP  (리플)"
  echo "  4) KRW-SOL  (솔라나)"
  echo "  5) 직접 입력"
  echo ""
  echo -ne "${BOLD}선택 (1-5, 기본: 1): ${NC}"
  read -r MCHOICE
  MCHOICE="${MCHOICE:-1}"

  case "$MCHOICE" in
    1) MARKET="KRW-ETH" ;;
    2) MARKET="KRW-BTC" ;;
    3) MARKET="KRW-XRP" ;;
    4) MARKET="KRW-SOL" ;;
    5)
      echo -ne "${BOLD}종목 입력 (예: KRW-DOGE): ${NC}"
      read -r MARKET
      MARKET="${MARKET^^}"  # 대문자 변환
      ;;
    *) echo -e "${RED}잘못된 선택입니다.${NC}"; return 1 ;;
  esac

  echo ""
  echo -ne "${BOLD}그리드 간격 % 입력 (기본: 1.0): ${NC}"
  read -r GRID_PCT
  GRID_PCT="${GRID_PCT:-1.0}"

  # 숫자 유효성 검사
  if ! echo "$GRID_PCT" | grep -qE '^[0-9]+(\.[0-9]+)?$'; then
    echo -e "${RED}오류: 숫자만 입력하세요 (예: 1.0, 0.5, 2.0)${NC}"
    return 1
  fi

  LOG_FILE="${PROJECT_DIR}/logs/scalping_${MARKET}_${GRID_PCT}.log"
  echo ""
  echo -e "  종목: ${BOLD}${MARKET}${NC}  그리드: ${BOLD}${GRID_PCT}%${NC}"
  echo ""
}

# ── 공통: 실행 간격 입력 ──────────────────────────────────
ask_interval_schedule() {
  echo -e "${BOLD}실행 간격을 선택하세요:${NC}"
  echo ""
  echo "  1) 1분   (테스트용 최단 간격)"
  echo "  2) 3분"
  echo "  3) 5분   [권장 - 테스트]"
  echo "  4) 15분"
  echo "  5) 30분"
  echo "  6) 1시간"
  echo "  7) 4시간"
  echo "  8) 8시간"
  echo "  9) 12시간"
  echo " 10) 24시간"
  echo ""
  echo -ne "${BOLD}선택 (1-10, 기본: 3): ${NC}"
  read -r CHOICE
  CHOICE="${CHOICE:-3}"

  case "$CHOICE" in
    1)  INTERVAL=60    ; SCHEDULE="* * * * *"      ; DESC="1분 간격"    ;;
    2)  INTERVAL=180   ; SCHEDULE="*/3 * * * *"    ; DESC="3분 간격"    ;;
    3)  INTERVAL=300   ; SCHEDULE="*/5 * * * *"    ; DESC="5분 간격"    ;;
    4)  INTERVAL=900   ; SCHEDULE="*/15 * * * *"   ; DESC="15분 간격"   ;;
    5)  INTERVAL=1800  ; SCHEDULE="*/30 * * * *"   ; DESC="30분 간격"   ;;
    6)  INTERVAL=3600  ; SCHEDULE="0 * * * *"      ; DESC="1시간 간격"  ;;
    7)  INTERVAL=14400 ; SCHEDULE="0 */4 * * *"    ; DESC="4시간 간격"  ;;
    8)  INTERVAL=28800 ; SCHEDULE="0 0,8,16 * * *" ; DESC="8시간 간격"  ;;
    9)  INTERVAL=43200 ; SCHEDULE="0 0,12 * * *"   ; DESC="12시간 간격" ;;
    10) INTERVAL=86400 ; SCHEDULE="0 0 * * *"      ; DESC="24시간 간격" ;;
    *)  echo -e "${RED}잘못된 선택입니다.${NC}"; return 1 ;;
  esac
}

# ── macOS launchd ──────────────────────────────────────────
PLIST_LABEL="com.claude-coin-trading.eth-scalping"
PLIST_PATH="${HOME}/Library/LaunchAgents/${PLIST_LABEL}.plist"

macos_show_status() {
  if [[ -f "$PLIST_PATH" ]]; then
    echo -e "${GREEN}[활성]${NC} 그리드 스켈핑 launchd가 등록되어 있습니다."
    echo "  plist: ${PLIST_PATH}"

    # plist에서 종목/그리드/간격 읽기
    local market grid interval
    market=$(grep -oE 'KRW-[A-Z]+' "$PLIST_PATH" | head -1 || echo "알 수 없음")
    grid=$(grep -E '^\s+<string>[0-9]' "$PLIST_PATH" | grep -oE '[0-9]+(\.[0-9]+)?' | head -1 || echo "알 수 없음")
    interval=$(grep -A1 'StartInterval' "$PLIST_PATH" | grep integer | grep -o '[0-9]*')

    echo "  종목: ${market}  그리드: ${grid}%"
    if (( interval < 3600 )); then
      echo "  간격: $((interval / 60))분"
    elif (( interval < 86400 )); then
      echo "  간격: $((interval / 3600))시간"
    else
      echo "  간격: 24시간"
    fi
  else
    echo -e "${YELLOW}[미등록]${NC} 그리드 스켈핑 launchd가 등록되어 있지 않습니다."
  fi
}

macos_install() {
  if [[ -f "$PLIST_PATH" ]]; then
    echo -e "${YELLOW}이미 등록되어 있습니다. 먼저 remove 후 다시 install 하세요.${NC}"
    macos_show_status
    return 1
  fi

  if [[ ! -f "$VENV_PYTHON" ]]; then
    echo -e "${RED}오류: 가상환경을 찾을 수 없습니다: ${VENV_PYTHON}${NC}"
    echo "  python -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt"
    return 1
  fi

  ask_market_and_grid
  ask_interval_schedule

  mkdir -p "${HOME}/Library/LaunchAgents"
  mkdir -p "${PROJECT_DIR}/logs"

  cat > "$PLIST_PATH" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>${PLIST_LABEL}</string>
    <key>ProgramArguments</key>
    <array>
        <string>${VENV_PYTHON}</string>
        <string>${SCRIPT_PY}</string>
        <string>${MARKET}</string>
        <string>${GRID_PCT}</string>
    </array>
    <key>EnvironmentVariables</key>
    <dict>
        <key>PATH</key>
        <string>/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
    </dict>
    <key>WorkingDirectory</key>
    <string>${PROJECT_DIR}</string>
    <key>StartInterval</key>
    <integer>${INTERVAL}</integer>
    <key>RunAtLoad</key>
    <false/>
    <key>StandardOutPath</key>
    <string>${LOG_FILE}</string>
    <key>StandardErrorPath</key>
    <string>${LOG_FILE}</string>
</dict>
</plist>
EOF

  launchctl load "$PLIST_PATH"

  echo -e "${GREEN}launchd 등록 완료!${NC}"
  echo -e "  종목: ${BOLD}${MARKET}${NC}  그리드: ${BOLD}${GRID_PCT}%${NC}  간격: ${BOLD}${DESC}${NC}"
  echo -e "  로그: ${LOG_FILE}"
  echo -e "  plist: ${PLIST_PATH}"
  echo ""
  echo -e "${YELLOW}주의: DRY_RUN=true 상태에서 충분히 테스트한 후 실전 전환하세요.${NC}"
}

macos_remove() {
  if [[ ! -f "$PLIST_PATH" ]]; then
    echo -e "${YELLOW}등록된 launchd 작업이 없습니다.${NC}"
    return 0
  fi
  launchctl unload "$PLIST_PATH" 2>/dev/null || true
  rm -f "$PLIST_PATH"
  echo -e "${GREEN}그리드 스켈핑 launchd가 해제되었습니다.${NC}"
}

# ── Linux crontab ──────────────────────────────────────────
CRON_TAG="# claude-coin-trading-eth-scalping"

linux_show_status() {
  if crontab -l 2>/dev/null | grep -q "scalping_eth"; then
    echo -e "${GREEN}[활성]${NC} 그리드 스켈핑 cron이 등록되어 있습니다."
    echo ""
    crontab -l 2>/dev/null | grep "scalping_eth"
  else
    echo -e "${YELLOW}[미등록]${NC} 그리드 스켈핑 cron이 등록되어 있지 않습니다."
  fi
}

linux_install() {
  if crontab -l 2>/dev/null | grep -q "scalping_eth"; then
    echo -e "${YELLOW}이미 등록되어 있습니다. 먼저 remove 후 다시 install 하세요.${NC}"
    linux_show_status
    return 1
  fi

  if [[ ! -f "$VENV_PYTHON" ]]; then
    echo -e "${RED}오류: 가상환경을 찾을 수 없습니다: ${VENV_PYTHON}${NC}"
    return 1
  fi

  ask_market_and_grid
  ask_interval_schedule

  mkdir -p "${PROJECT_DIR}/logs"
  CRON_LINE="${SCHEDULE} ${VENV_PYTHON} ${SCRIPT_PY} ${MARKET} ${GRID_PCT} >> ${LOG_FILE} 2>&1 ${CRON_TAG}"
  TMPFILE=$(mktemp)
  { crontab -l 2>/dev/null || true; echo "$CRON_LINE"; } > "$TMPFILE"
  crontab "$TMPFILE"
  rm -f "$TMPFILE"

  echo -e "${GREEN}cron 등록 완료!${NC}"
  echo -e "  종목: ${BOLD}${MARKET}${NC}  그리드: ${BOLD}${GRID_PCT}%${NC}  간격: ${BOLD}${DESC}${NC}"
  echo -e "  로그: ${LOG_FILE}"
  echo ""
  echo -e "${YELLOW}주의: DRY_RUN=true 상태에서 충분히 테스트한 후 실전 전환하세요.${NC}"
}

linux_remove() {
  if ! crontab -l 2>/dev/null | grep -q "scalping_eth"; then
    echo -e "${YELLOW}등록된 cron이 없습니다.${NC}"
    return 0
  fi
  TMPFILE=$(mktemp)
  { crontab -l 2>/dev/null || true; } | grep -v "scalping_eth" > "$TMPFILE"
  crontab "$TMPFILE"
  rm -f "$TMPFILE"
  echo -e "${GREEN}그리드 스켈핑 cron이 해제되었습니다.${NC}"
}

# ── 진입점 ────────────────────────────────────────────────
CMD="${1:-status}"

if $IS_MACOS; then
  case "$CMD" in
    install) macos_install ;;
    remove)  macos_remove  ;;
    status)  macos_show_status ;;
    *) echo "사용법: bash scripts/setup_eth_cron.sh [install|remove|status]"; exit 1 ;;
  esac
else
  case "$CMD" in
    install) linux_install ;;
    remove)  linux_remove  ;;
    status)  linux_show_status ;;
    *) echo "사용법: bash scripts/setup_eth_cron.sh [install|remove|status]"; exit 1 ;;
  esac
fi
