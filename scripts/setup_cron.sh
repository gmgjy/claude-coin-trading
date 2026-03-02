#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────
# 자동매매 스케줄러 등록/해제 도우미
#   - macOS: launchd (~/Library/LaunchAgents/)
#   - Linux: crontab
#
# 사용법:
#   bash scripts/setup_cron.sh install    # 스케줄 등록
#   bash scripts/setup_cron.sh remove     # 스케줄 해제
#   bash scripts/setup_cron.sh status     # 등록 상태 확인
# ──────────────────────────────────────────────────────────

set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
CRON_SCRIPT="${PROJECT_DIR}/scripts/cron_run.sh"

# 색상
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
BOLD='\033[1m'
NC='\033[0m'

IS_MACOS=false
[[ "$(uname)" == "Darwin" ]] && IS_MACOS=true

# ── macOS launchd ──────────────────────────────────────────
PLIST_LABEL="com.claude-coin-trading"
PLIST_PATH="${HOME}/Library/LaunchAgents/${PLIST_LABEL}.plist"

macos_show_status() {
  if [[ -f "$PLIST_PATH" ]]; then
    echo -e "${GREEN}[활성]${NC} launchd 자동매매가 등록되어 있습니다."
    echo "  plist: ${PLIST_PATH}"
    local interval
    interval=$(grep -A1 'StartInterval' "$PLIST_PATH" | grep integer | grep -o '[0-9]*')
    if (( interval < 3600 )); then
      echo "  간격: $(( interval / 60 ))분"
    else
      echo "  간격: $(( interval / 3600 ))시간"
    fi
  else
    echo -e "${YELLOW}[미등록]${NC} launchd 자동매매가 등록되어 있지 않습니다."
  fi
}

macos_install() {
  if [[ -f "$PLIST_PATH" ]]; then
    echo -e "${YELLOW}이미 등록되어 있습니다. 먼저 remove 후 다시 install 하세요.${NC}"
    macos_show_status
    return 1
  fi

  echo -e "${BOLD}자동 실행 간격을 선택하세요:${NC}"
  echo ""
  echo "  1) 1분   [테스트 전용]"
  echo "  2) 1시간"
  echo "  3) 4시간"
  echo "  4) 8시간 [권장]"
  echo "  5) 12시간"
  echo "  6) 24시간"
  echo ""
  echo -ne "${BOLD}선택 (1-6, 기본: 4): ${NC}"
  read -r CHOICE
  CHOICE="${CHOICE:-4}"

  case "$CHOICE" in
    1) INTERVAL=60     ; DESC="1분 간격 (테스트 전용)" ;;
    2) INTERVAL=3600   ; DESC="1시간 간격" ;;
    3) INTERVAL=14400  ; DESC="4시간 간격" ;;
    4) INTERVAL=28800  ; DESC="8시간 간격" ;;
    5) INTERVAL=43200  ; DESC="12시간 간격" ;;
    6) INTERVAL=86400  ; DESC="24시간 간격" ;;
    *) echo -e "${RED}잘못된 선택입니다.${NC}"; return 1 ;;
  esac

  if [[ "$CHOICE" == "1" ]]; then
    echo -e "${RED}[경고] 1분 간격은 테스트 전용입니다. DRY_RUN=true 상태인지 반드시 확인하세요.${NC}"
  fi

  mkdir -p "${HOME}/Library/LaunchAgents"

  cat > "$PLIST_PATH" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>${PLIST_LABEL}</string>
    <key>ProgramArguments</key>
    <array>
        <string>/bin/bash</string>
        <string>${CRON_SCRIPT}</string>
    </array>
    <key>StartInterval</key>
    <integer>${INTERVAL}</integer>
    <key>RunAtLoad</key>
    <false/>
    <key>StandardOutPath</key>
    <string>${PROJECT_DIR}/logs/launchd_stdout.log</string>
    <key>StandardErrorPath</key>
    <string>${PROJECT_DIR}/logs/launchd_stderr.log</string>
</dict>
</plist>
EOF

  mkdir -p "${PROJECT_DIR}/logs"
  launchctl load "$PLIST_PATH"

  echo ""
  echo -e "${GREEN}launchd 등록 완료!${NC}"
  echo -e "  간격: ${BOLD}${DESC}${NC}"
  echo -e "  스크립트: ${CRON_SCRIPT}"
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
  echo -e "${GREEN}launchd 자동매매가 해제되었습니다.${NC}"
}

# ── Linux crontab ──────────────────────────────────────────
CRON_TAG="# claude-coin-trading"

linux_show_status() {
  if crontab -l 2>/dev/null | grep -q "claude-coin-trading"; then
    echo -e "${GREEN}[활성]${NC} cron 자동매매가 등록되어 있습니다."
    echo ""
    crontab -l 2>/dev/null | grep "claude-coin-trading"
  else
    echo -e "${YELLOW}[미등록]${NC} cron 자동매매가 등록되어 있지 않습니다."
  fi
}

linux_install() {
  if crontab -l 2>/dev/null | grep -q "claude-coin-trading"; then
    echo -e "${YELLOW}이미 등록되어 있습니다. 먼저 remove 후 다시 install 하세요.${NC}"
    linux_show_status
    return 1
  fi

  echo -e "${BOLD}자동 실행 간격을 선택하세요:${NC}"
  echo ""
  echo "  1) 1분    (매분) [테스트 전용]"
  echo "  2) 1시간  (매시 정각)"
  echo "  3) 4시간  (0, 4, 8, 12, 16, 20시)"
  echo "  4) 8시간  (0, 8, 16시) [권장]"
  echo "  5) 12시간 (0, 12시)"
  echo "  6) 24시간 (매일 자정)"
  echo ""
  echo -ne "${BOLD}선택 (1-6, 기본: 4): ${NC}"
  read -r CHOICE
  CHOICE="${CHOICE:-4}"

  case "$CHOICE" in
    1) SCHEDULE="* * * * *"               ; DESC="1분 간격 (테스트 전용)" ;;
    2) SCHEDULE="0 * * * *"               ; DESC="1시간 간격" ;;
    3) SCHEDULE="0 0,4,8,12,16,20 * * *" ; DESC="4시간 간격" ;;
    4) SCHEDULE="0 0,8,16 * * *"          ; DESC="8시간 간격" ;;
    5) SCHEDULE="0 0,12 * * *"            ; DESC="12시간 간격" ;;
    6) SCHEDULE="0 0 * * *"               ; DESC="24시간 (매일 자정)" ;;
    *) echo -e "${RED}잘못된 선택입니다.${NC}"; return 1 ;;
  esac

  if [[ "$CHOICE" == "1" ]]; then
    echo -e "${RED}[경고] 1분 간격은 테스트 전용입니다. DRY_RUN=true 상태인지 반드시 확인하세요.${NC}"
  fi

  CRON_LINE="${SCHEDULE} ${CRON_SCRIPT} ${CRON_TAG}"
  TMPFILE=$(mktemp)
  { crontab -l 2>/dev/null || true; echo "$CRON_LINE"; } > "$TMPFILE"
  crontab "$TMPFILE"
  rm -f "$TMPFILE"

  echo ""
  echo -e "${GREEN}cron 등록 완료!${NC}"
  echo -e "  간격: ${BOLD}${DESC}${NC}"
  echo -e "  스크립트: ${CRON_SCRIPT}"
  echo ""
  echo -e "${YELLOW}주의: DRY_RUN=true 상태에서 충분히 테스트한 후 실전 전환하세요.${NC}"
}

linux_remove() {
  if ! crontab -l 2>/dev/null | grep -q "claude-coin-trading"; then
    echo -e "${YELLOW}등록된 cron이 없습니다.${NC}"
    return 0
  fi

  TMPFILE=$(mktemp)
  { crontab -l 2>/dev/null || true; } | grep -v "claude-coin-trading" > "$TMPFILE"
  crontab "$TMPFILE"
  rm -f "$TMPFILE"
  echo -e "${GREEN}cron 자동매매가 해제되었습니다.${NC}"
}

# ── 진입점 ────────────────────────────────────────────────
CMD="${1:-status}"

if $IS_MACOS; then
  case "$CMD" in
    install) macos_install ;;
    remove)  macos_remove ;;
    status)  macos_show_status ;;
    *) echo "사용법: bash scripts/setup_cron.sh [install|remove|status]"; exit 1 ;;
  esac
else
  case "$CMD" in
    install) linux_install ;;
    remove)  linux_remove ;;
    status)  linux_show_status ;;
    *) echo "사용법: bash scripts/setup_cron.sh [install|remove|status]"; exit 1 ;;
  esac
fi
