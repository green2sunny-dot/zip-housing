"""
전체 수집 파이프라인 실행 스크립트
GitHub Actions에서 각 단계별로 호출하거나,
로컬에서 한 번에 테스트할 때 사용
"""

import sys
import logging
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)


def run_lh():
    logger.info("── LH 공고 수집 ──")
    from collectors.lh_api import run
    return run()


def run_welfare():
    logger.info("── 복지로 서비스 수집 ──")
    from collectors.welfare_scraper import run
    return run()


def run_news():
    logger.info("── 뉴스 모니터링 ──")
    from collectors.news_monitor import run
    return run()


def run_link_check():
    logger.info("── 링크 유효성 검사 ──")
    from collectors.link_checker import run
    return run()


def run_integrity():
    logger.info("── 데이터 무결성 검사 ──")
    from change_detector import run_integrity_check
    return run_integrity_check()


def run_notify(mode="immediate"):
    logger.info(f"── 알림 발송 ({mode}) ──")
    from notifier import run_immediate_notifications, run_daily_digest, run_weekly_report
    if mode == "daily":
        run_daily_digest()
    elif mode == "weekly":
        run_weekly_report()
    else:
        run_immediate_notifications()


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "all"
    logger.info(f"=== 집,ZIP 정책 수집 시작 (mode={mode}) ===")

    if mode in ("all", "lh"):
        lh_new = run_lh()
        logger.info(f"LH 신규: {len(lh_new)}건")

    if mode in ("all", "welfare"):
        wf_new = run_welfare()
        logger.info(f"복지로 신규: {len(wf_new)}건")

    if mode in ("all", "news"):
        news_new = run_news()
        logger.info(f"뉴스 신규: {len(news_new)}건")

    if mode in ("all", "links"):
        broken = run_link_check()
        logger.info(f"링크 오류: {len(broken)}건")

    if mode in ("all", "integrity"):
        issues = run_integrity()
        logger.info(f"무결성 이슈: {len(issues)}건")

    if mode in ("all", "notify"):
        run_notify("immediate")

    logger.info("=== 집,ZIP 정책 수집 완료 ===")
