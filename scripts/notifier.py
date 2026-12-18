"""
관리자 알림 시스템
채널: 이메일(Gmail SMTP) + 텔레그램 봇 (무료)

환경변수:
  ADMIN_EMAIL: 알림 수신 이메일 (예: green2sunny@gmail.com)
  GMAIL_APP_PASSWORD: Gmail 앱 비밀번호 (2단계 인증 후 발급)
  TELEGRAM_BOT_TOKEN: 텔레그램 봇 토큰 (@BotFather에서 발급)
  TELEGRAM_CHAT_ID: 수신할 채팅 ID
"""

import os
import json
import logging
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from datetime import datetime, timezone, timedelta
from pathlib import Path

import requests

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

KST = timezone(timedelta(hours=9))
BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
PENDING_FILE = DATA_DIR / "pending_changes.json"
NOTIFIED_FILE = DATA_DIR / "notified_ids.json"

ADMIN_EMAIL = os.environ.get("ADMIN_EMAIL", "green2sunny@gmail.com")
GMAIL_USER = os.environ.get("GMAIL_USER", ADMIN_EMAIL)
GMAIL_APP_PASSWORD = os.environ.get("GMAIL_APP_PASSWORD", "")
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")

ADMIN_BASE_URL = os.environ.get("ADMIN_BASE_URL", "https://green2sunny-dot.github.io/zip-housing")


def load_notified_ids() -> set:
    if NOTIFIED_FILE.exists():
        with open(NOTIFIED_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return set(data.get("ids", []))
    return set()


def save_notified_id(change_id: str):
    if NOTIFIED_FILE.exists():
        with open(NOTIFIED_FILE, encoding="utf-8") as f:
            data = json.load(f)
    else:
        data = {"ids": []}
    if change_id not in data["ids"]:
        data["ids"].append(change_id)
    with open(NOTIFIED_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def format_change_email(change: dict) -> tuple[str, str]:
    """이메일 제목과 본문 생성"""
    now = datetime.now(KST).strftime("%Y-%m-%d %H:%M")
    ctype = change.get("type", "")
    data = change.get("data", {})
    severity = change.get("severity", "")

    type_labels = {
        "new_announcement": "신규 모집공고",
        "new_welfare_service": "신규 복지서비스",
        "policy_update": "기존 정책 변경",
        "broken_link": "링크 오류",
        "news_alert": "관련 뉴스 발견",
        "stale_policy": "정보 확인 필요",
    }
    type_label = type_labels.get(ctype, ctype)
    severity_label = {"critical": "🔴 긴급", "important": "🟡 중요", "minor": "🟢 일반"}.get(severity, "")

    subject = f"[집,ZIP 정책알림] {severity_label} {type_label}"

    body = f"""
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
주거트리 집, ZIP — 정책 변경 알림
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

구분: {type_label} {severity_label}
발견일: {now} (KST)
현재 상태: 관리자 승인 대기
"""

    if ctype == "new_announcement":
        body += f"""
정책명: {data.get('title', '')}
발표기관: {data.get('source', '')}
지역: {data.get('region', '')}
신청기간: {data.get('apply_start', '?')} ~ {data.get('apply_end', '?')}
대상: {', '.join(data.get('target_type', []))}

[원문 확인]: {data.get('apply_url', '')}
"""

    elif ctype == "policy_update":
        prog_name = data.get("program_name", "")
        field_changes = data.get("field_changes", [])
        body += f"""
정책명: {prog_name}

변경 내용 ({len(field_changes)}개 필드):
"""
        for fc in field_changes:
            critical_mark = " ⚠️ 자격진단 영향" if fc.get("is_critical") else ""
            body += f"""
  [{fc['field']}]{critical_mark}
  이전: {fc['old']}
  이후: {fc['new']}
"""

    elif ctype == "broken_link":
        body += f"""
오류 URL: {data.get('url', '')}
관련 정책: {data.get('policy', '')}
오류 내용: {data.get('error', '')}
"""

    elif ctype == "news_alert":
        body += f"""
기사 제목: {data.get('title', '')}
언론사: {data.get('press', '')}
관련도: {data.get('relevance_score', 0)}/10
링크: {data.get('link', '')}

요약: {data.get('summary', '')}

⚠️ 뉴스 기사는 보조 모니터링 용도입니다.
   공식 발표 확인 후에만 정책에 반영하세요.
"""

    body += f"""

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
[관리자 페이지 바로가기]
{ADMIN_BASE_URL}/admin/

이 알림은 집, ZIP 자동 정책 모니터링 시스템이 발송합니다.
"""
    return subject, body


def send_email(subject: str, body: str) -> bool:
    if not GMAIL_APP_PASSWORD:
        logger.warning("GMAIL_APP_PASSWORD 없음 — 이메일 발송 스킵")
        return False
    try:
        msg = MIMEMultipart()
        msg["From"] = GMAIL_USER
        msg["To"] = ADMIN_EMAIL
        msg["Subject"] = subject
        msg.attach(MIMEText(body, "plain", "utf-8"))

        with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
            server.login(GMAIL_USER, GMAIL_APP_PASSWORD)
            server.send_message(msg)
        logger.info(f"이메일 발송 완료: {subject}")
        return True
    except Exception as e:
        logger.error(f"이메일 발송 실패: {e}")
        return False


def send_telegram(text: str) -> bool:
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        logger.warning("텔레그램 설정 없음 — 발송 스킵")
        return False
    try:
        url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
        resp = requests.post(url, json={
            "chat_id": TELEGRAM_CHAT_ID,
            "text": text[:4000],
            "parse_mode": "HTML",
        }, timeout=10)
        resp.raise_for_status()
        logger.info("텔레그램 발송 완료")
        return True
    except Exception as e:
        logger.error(f"텔레그램 발송 실패: {e}")
        return False


def format_telegram_message(change: dict) -> str:
    ctype = change.get("type", "")
    data = change.get("data", {})
    severity = change.get("severity", "")
    now = datetime.now(KST).strftime("%Y-%m-%d %H:%M")

    severity_emoji = {"critical": "🔴", "important": "🟡", "minor": "🟢"}.get(severity, "📋")
    type_labels = {
        "new_announcement": "신규 모집공고",
        "policy_update": "정책 변경",
        "broken_link": "링크 오류",
        "news_alert": "관련 뉴스",
        "new_welfare_service": "신규 복지서비스",
    }
    type_label = type_labels.get(ctype, ctype)

    text = f"{severity_emoji} <b>[집,ZIP] {type_label}</b>\n\n"

    if ctype == "new_announcement":
        text += f"📌 {data.get('title', '')}\n"
        text += f"🏢 {data.get('source', '')}\n"
        text += f"📅 {data.get('apply_start', '?')} ~ {data.get('apply_end', '?')}\n"
        text += f"🗺 {data.get('region', '')}\n\n"
        text += f"🔗 <a href='{data.get('apply_url', '')}'>공고 원문 보기</a>"

    elif ctype == "policy_update":
        field_changes = data.get("field_changes", [])
        text += f"📌 {data.get('program_name', '')}\n"
        text += f"⚠️ 변경 필드 {len(field_changes)}개\n\n"
        for fc in field_changes[:3]:
            critical = "⚠️" if fc.get("is_critical") else ""
            text += f"{critical} <b>{fc['field']}</b>\n이전: {str(fc['old'])[:50]}\n이후: {str(fc['new'])[:50]}\n\n"

    elif ctype == "news_alert":
        text += f"📰 {data.get('title', '')}\n"
        text += f"🏢 {data.get('press', '')}\n"
        text += f"⭐ 관련도 {data.get('relevance_score', 0)}/10\n\n"
        text += f"🔗 <a href='{data.get('link', '')}'>기사 보기</a>\n\n"
        text += "⚠️ 공식 발표 확인 후 반영하세요."

    text += f"\n\n🕐 {now} KST"
    return text


def run_immediate_notifications():
    """긴급/중요 변경 → 즉시 알림"""
    if not PENDING_FILE.exists():
        return

    with open(PENDING_FILE, encoding="utf-8") as f:
        pending = json.load(f)

    notified = load_notified_ids()
    immediate_types = {"policy_update", "broken_link", "new_announcement"}
    immediate_severities = {"critical", "important"}

    count = 0
    for change in pending.get("changes", []):
        change_id = change.get("id", "")
        if not change_id or change_id in notified:
            continue
        is_immediate = (
            change.get("type") in immediate_types and
            change.get("severity") in immediate_severities
        ) or change.get("type") == "broken_link"

        if not is_immediate:
            continue

        subject, body = format_change_email(change)
        tg_text = format_telegram_message(change)

        email_sent = send_email(subject, body)
        tg_sent = send_telegram(tg_text)

        if email_sent or tg_sent:
            save_notified_id(change_id)
            count += 1

    logger.info(f"즉시 알림 발송: {count}건")


def run_daily_digest():
    """일일 뉴스 모아보기 (매일 오전 9시)"""
    if not PENDING_FILE.exists():
        return

    with open(PENDING_FILE, encoding="utf-8") as f:
        pending = json.load(f)

    notified = load_notified_ids()
    news_items = [
        c for c in pending.get("changes", [])
        if c.get("type") == "news_alert" and c.get("id", "") not in notified
    ]

    if not news_items:
        logger.info("새 뉴스 없음 — 일일 다이제스트 스킵")
        return

    now = datetime.now(KST).strftime("%Y-%m-%d")
    subject = f"[집,ZIP] 일일 뉴스 모아보기 — {now}"
    body = f"집, ZIP 관련 뉴스 {len(news_items)}건 ({now})\n\n"

    for item in news_items:
        data = item.get("data", {})
        body += f"━━━━━━━━━━━━━━━━\n"
        body += f"제목: {data.get('title', '')}\n"
        body += f"언론사: {data.get('press', '')}\n"
        body += f"관련도: {data.get('relevance_score', 0)}/10\n"
        body += f"링크: {data.get('link', '')}\n"
        body += f"요약: {data.get('summary', '')[:100]}...\n\n"
        body += "⚠️ 공식 발표 확인 후에만 정책 반영\n\n"

    body += f"\n[관리자 페이지]: {ADMIN_BASE_URL}/admin/"

    send_email(subject, body)

    for item in news_items:
        save_notified_id(item.get("id", ""))


def run_weekly_report():
    """주간 보고서 (매주 월요일 오전 9시)"""
    history_file = DATA_DIR / "change_history.json"
    if not history_file.exists():
        return

    with open(history_file, encoding="utf-8") as f:
        history = json.load(f)

    now = datetime.now(KST)
    week_ago = now - timedelta(days=7)
    recent = [
        h for h in history.get("history", [])
        if datetime.fromisoformat(h.get("approved_at", h.get("rejected_at", "2000-01-01"))
                                  .replace("Z", "+00:00")) > week_ago
    ]

    policies_file = DATA_DIR / "policies.json"
    if policies_file.exists():
        with open(policies_file, encoding="utf-8") as f:
            policies = json.load(f)
        total_policies = len(policies.get("programs", {}))
        active_policies = sum(
            1 for p in policies["programs"].values()
            if p.get("status") == "active"
        )
    else:
        total_policies = active_policies = 0

    subject = f"[집,ZIP] 주간 정책 업데이트 보고서 — {now.strftime('%Y년 %m월 %d일')}"
    body = f"""
주거트리 집, ZIP — 주간 정책 보고서
기간: {(now - timedelta(days=7)).strftime('%Y-%m-%d')} ~ {now.strftime('%Y-%m-%d')}

━━━ 현황 ━━━
등록된 전체 정책: {total_policies}건
활성 정책: {active_policies}건
이번 주 처리된 변경: {len(recent)}건

━━━ 처리 내역 ━━━
"""
    for h in recent[-20:]:
        body += f"\n• [{h.get('type', '')}] {h.get('program', '')} "
        body += f"({h.get('approved_at', h.get('rejected_at', ''))[:10]})\n"

    if not recent:
        body += "\n이번 주 처리된 변경 사항이 없습니다.\n"

    body += f"\n\n[관리자 페이지]: {ADMIN_BASE_URL}/admin/"
    send_email(subject, body)
    logger.info("주간 보고서 발송 완료")


if __name__ == "__main__":
    import sys
    mode = sys.argv[1] if len(sys.argv) > 1 else "immediate"
    if mode == "daily":
        run_daily_digest()
    elif mode == "weekly":
        run_weekly_report()
    else:
        run_immediate_notifications()
