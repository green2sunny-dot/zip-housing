"""
뉴스 기사 모니터링 — 네이버 뉴스 검색 API
API: https://openapi.naver.com/v1/search/news.json

무료 사용량: 하루 25,000건
환경변수:
  NAVER_CLIENT_ID: 네이버 개발자센터 발급 Client ID
  NAVER_CLIENT_SECRET: 네이버 개발자센터 발급 Client Secret

정책: 기사 전문 저장 금지, 요약 + 링크만 보관
     뉴스는 보조 모니터링용 — 공식 발표 확인 전 자동 반영 불가
"""

import os
import json
import hashlib
import logging
import re
from datetime import datetime, timezone, timedelta
from pathlib import Path

import requests

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

KST = timezone(timedelta(hours=9))
BASE_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = BASE_DIR / "data"
NEWS_FILE = DATA_DIR / "news_items.json"
PENDING_FILE = DATA_DIR / "pending_changes.json"

NAVER_NEWS_API = "https://openapi.naver.com/v1/search/news.json"

SEARCH_QUERIES = [
    "가정 밖 청소년 주거지원",
    "자립준비청년 주거",
    "LH 가정밖 청소년",
    "청소년쉼터 퇴소 주거",
    "유스타트 LH",
    "보호종료아동 주거",
    "청년전세임대 가정밖",
    "자립준비청년 임대주택",
    "주거취약청년 지원",
]

RELEVANCE_KEYWORDS = [
    "가정 밖 청소년", "가정밖청소년", "자립준비청년", "보호종료아동", "보호종료청년",
    "쉼터 퇴소", "유스타트", "자립지원관", "청소년 주거", "청소년 임대",
    "LH 청소년", "주거취약 청년",
]

OFFICIAL_ORGS = [
    "여성가족부", "국토교통부", "보건복지부", "LH", "한국토지주택공사",
    "SH", "서울주택도시공사", "GH", "경기주택도시공사", "복지로",
    "아동권리보장원", "한국청소년상담복지개발원",
]


def get_naver_headers():
    client_id = os.environ.get("NAVER_CLIENT_ID", "")
    client_secret = os.environ.get("NAVER_CLIENT_SECRET", "")
    if not client_id:
        return None
    return {
        "X-Naver-Client-Id": client_id,
        "X-Naver-Client-Secret": client_secret,
    }


def search_naver_news(query: str, headers: dict, display: int = 20) -> list:
    params = {"query": query, "display": display, "sort": "date"}
    try:
        resp = requests.get(NAVER_NEWS_API, headers=headers, params=params, timeout=10)
        resp.raise_for_status()
        data = resp.json()
        return data.get("items", [])
    except requests.RequestException as e:
        logger.error(f"뉴스 API 오류 '{query}': {e}")
        return []


def strip_html(text: str) -> str:
    """네이버 뉴스 제목/요약의 HTML 태그 제거"""
    return re.sub(r"<[^>]+>", "", text).strip()


def score_relevance(item: dict) -> int:
    """기사 관련도 점수 계산 (0~10)"""
    title = strip_html(item.get("title", ""))
    desc = strip_html(item.get("description", ""))
    text = f"{title} {desc}"
    score = 0
    for kw in RELEVANCE_KEYWORDS:
        if kw in text:
            score += 2
    for org in OFFICIAL_ORGS:
        if org in text:
            score += 1
    return min(score, 10)


def normalize_news_item(raw: dict, query: str) -> dict:
    now_kst = datetime.now(KST).isoformat()
    title = strip_html(raw.get("title", ""))
    desc = strip_html(raw.get("description", ""))
    link = raw.get("link", raw.get("originallink", ""))
    pub_date = raw.get("pubDate", "")

    content_hash = hashlib.sha256(f"{title}{link}".encode()).hexdigest()[:16]

    return {
        "id": f"news_{content_hash}",
        "source_type": "naver_news",
        "title": title,
        "summary": desc[:300],
        "press": raw.get("originallink", link).split("/")[2] if link else "알 수 없음",
        "link": link,
        "published_at": pub_date,
        "search_query": query,
        "relevance_score": score_relevance(raw),
        "official_verified": False,
        "needs_official_check": True,
        "can_auto_apply": False,
        "collected_at": now_kst,
        "raw_hash": content_hash,
        "approval_status": "news_only",
    }


def deduplicate(items: list) -> list:
    """제목+링크 기준 중복 제거"""
    seen = set()
    result = []
    for item in items:
        key = item["raw_hash"]
        if key not in seen:
            seen.add(key)
            result.append(item)
    return result


def run():
    headers = get_naver_headers()
    if not headers:
        logger.warning("NAVER_CLIENT_ID/SECRET 없음 — 더미 뉴스 반환")
        all_items = _dummy_news()
    else:
        logger.info("=== 뉴스 수집 시작 ===")
        raw_items = []
        for query in SEARCH_QUERIES:
            items = search_naver_news(query, headers)
            normalized = [normalize_news_item(item, query) for item in items]
            raw_items.extend(normalized)
            logger.info(f"'{query}': {len(items)}건")
        all_items = deduplicate(raw_items)

    # 관련도 5점 이상만
    relevant = [item for item in all_items if item["relevance_score"] >= 5]
    logger.info(f"관련도 5점 이상: {len(relevant)}건")

    # 기존 뉴스 로드 및 신규만 추출
    if NEWS_FILE.exists():
        with open(NEWS_FILE, encoding="utf-8") as f:
            existing = json.load(f)
    else:
        existing = {"items": []}

    existing_hashes = {n["raw_hash"] for n in existing.get("items", [])}
    new_items = [n for n in relevant if n["raw_hash"] not in existing_hashes]

    if new_items:
        existing["items"].extend(new_items)
        existing["last_updated"] = datetime.now(KST).isoformat()
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        with open(NEWS_FILE, "w", encoding="utf-8") as f:
            json.dump(existing, f, ensure_ascii=False, indent=2)
        logger.info(f"신규 뉴스 {len(new_items)}건 저장")

        # 관련도 7점 이상 → 관리자 알림 큐에 추가 (공식 확인 필요 표시)
        high_relevance = [n for n in new_items if n["relevance_score"] >= 7]
        if high_relevance:
            if PENDING_FILE.exists():
                with open(PENDING_FILE, encoding="utf-8") as f:
                    pending = json.load(f)
            else:
                pending = {"changes": []}

            for item in high_relevance:
                pending["changes"].append({
                    "type": "news_alert",
                    "data": item,
                    "detected_at": datetime.now(KST).isoformat(),
                    "approval_status": "news_only",
                    "auto_approvable": False,
                    "review_note": "뉴스 기사 — 공식 발표 확인 후에만 정책 반영 가능",
                })

            with open(PENDING_FILE, "w", encoding="utf-8") as f:
                json.dump(pending, f, ensure_ascii=False, indent=2)

    logger.info("=== 뉴스 수집 완료 ===")
    return new_items


def _dummy_news() -> list:
    now = datetime.now(KST).isoformat()
    return [
        {
            "id": "news_test001",
            "source_type": "naver_news",
            "title": "[테스트] 가정 밖 청소년 주거지원 확대 — 여성가족부 발표",
            "summary": "여성가족부가 가정 밖 청소년 주거지원 프로그램을 확대한다고 발표했다. 쉼터 퇴소 후 5년 이내 청소년에 대한 LH 임대주택 지원을 강화하는 내용이 포함됐다.",
            "press": "정책뉴스",
            "link": "https://www.korea.kr",
            "published_at": "Mon, 01 Jan 2025 09:00:00 +0900",
            "search_query": "가정 밖 청소년 주거지원",
            "relevance_score": 8,
            "official_verified": False,
            "needs_official_check": True,
            "can_auto_apply": False,
            "collected_at": now,
            "raw_hash": "test_hash_001",
            "approval_status": "news_only",
        },
    ]


if __name__ == "__main__":
    new = run()
    print(f"\n신규 뉴스 {len(new)}건")
    for item in new:
        print(f"  [{item['relevance_score']}/10] {item['title']}")
