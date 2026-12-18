"""
복지로 / 공공데이터포털 복지서비스 수집기
대상: 보건복지부, 복지로(www.bokjiro.go.kr) 복지서비스 정보

API 1: 공공데이터포털 사회보장정보원 복지서비스 목록
  https://www.data.go.kr/data/15000581/openapi.do
  → 환경변수: WELFARE_API_KEY

허용 범위:
  robots.txt 및 이용약관 준수
  복지로 오픈 API 활용 (회원가입 후 키 발급)
"""

import os
import json
import hashlib
import logging
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path

import requests

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

KST = timezone(timedelta(hours=9))
BASE_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = BASE_DIR / "data"
WELFARE_FILE = DATA_DIR / "welfare_services.json"
PENDING_FILE = DATA_DIR / "pending_changes.json"

WELFARE_API_ENDPOINT = "https://apis.data.go.kr/B554817/NationalWelfareInformationsV001/NationalWelfarelistV001"

TARGET_CATEGORIES = [
    "주거", "임대", "전세", "월세", "주거급여",
]
TARGET_LIFE_STAGES = [
    "청소년", "청년", "아동",
]
TARGET_CHARACTERISTICS = [
    "가정폭력피해자", "한부모가족", "저소득", "위기가구", "자립준비",
]


def get_api_key():
    return os.environ.get("WELFARE_API_KEY", "")


def fetch_welfare_services(api_key: str) -> list:
    if not api_key:
        logger.warning("WELFARE_API_KEY 없음 — 더미 데이터 반환")
        return _dummy_welfare_services()

    results = []
    page = 1
    per_page = 100

    while True:
        params = {
            "serviceKey": api_key,
            "pageNo": page,
            "numOfRows": per_page,
            "srchKeyCode": "003",  # 주거 카테고리
            "type": "json",
        }
        try:
            resp = requests.get(WELFARE_API_ENDPOINT, params=params, timeout=15)
            resp.raise_for_status()
            data = resp.json()
            items = _extract_welfare_items(data)
            if not items:
                break
            results.extend(items)
            logger.info(f"복지서비스 p{page}: {len(items)}건")
            if len(items) < per_page:
                break
            page += 1
            time.sleep(0.3)
        except requests.RequestException as e:
            logger.error(f"복지로 API 오류: {e}")
            break
        except (KeyError, ValueError) as e:
            logger.error(f"복지로 응답 파싱 오류: {e}")
            break

    return results


def _extract_welfare_items(data: dict) -> list:
    try:
        body = data.get("WelfareList", [])
        return body if isinstance(body, list) else []
    except (AttributeError, TypeError):
        return []


def filter_youth_housing(services: list) -> list:
    """가정 밖 청소년 / 자립준비청년 주거 관련 서비스만 필터링"""
    relevant = []
    for svc in services:
        name = str(svc.get("servNm", ""))
        summary = str(svc.get("servDgst", ""))
        target = str(svc.get("trgterIndvdlNm", ""))
        condition = str(svc.get("alwServCnd", ""))
        text = f"{name} {summary} {target} {condition}"

        is_housing = any(kw in text for kw in TARGET_CATEGORIES)
        is_youth = any(kw in text for kw in TARGET_LIFE_STAGES + ["가정밖", "가정 밖", "쉼터", "보호종료"])
        if is_housing and is_youth:
            relevant.append(svc)

    return relevant


def normalize_welfare_service(raw: dict) -> dict:
    now_kst = datetime.now(KST).isoformat()
    text = json.dumps(raw, ensure_ascii=False)
    content_hash = hashlib.sha256(text.encode()).hexdigest()[:16]

    return {
        "id": f"welfare_{content_hash}",
        "source": "보건복지부 · 복지로",
        "source_url": "https://www.bokjiro.go.kr",
        "source_type": "welfare_api",
        "title": raw.get("servNm", ""),
        "summary": raw.get("servDgst", ""),
        "target": raw.get("trgterIndvdlNm", ""),
        "region": raw.get("areaNm", "전국"),
        "apply_url": raw.get("servUrlAddr", "https://www.bokjiro.go.kr"),
        "support_type": raw.get("sprtCn", ""),
        "apply_method": raw.get("aplyMthdNm", ""),
        "contact": raw.get("inqplCtadrNm", ""),
        "collected_at": now_kst,
        "raw_hash": content_hash,
        "status": "new",
        "approval_status": "pending_review",
    }


def run():
    api_key = get_api_key()
    logger.info("=== 복지로 서비스 수집 시작 ===")

    raw = fetch_welfare_services(api_key)
    logger.info(f"전체: {len(raw)}건")

    filtered = filter_youth_housing(raw)
    logger.info(f"청소년 주거 관련: {len(filtered)}건")

    normalized = [normalize_welfare_service(svc) for svc in filtered]

    # 기존 데이터 로드
    if WELFARE_FILE.exists():
        with open(WELFARE_FILE, encoding="utf-8") as f:
            existing = json.load(f)
    else:
        existing = {"services": []}

    existing_hashes = {s["raw_hash"] for s in existing.get("services", [])}
    new_items = [s for s in normalized if s["raw_hash"] not in existing_hashes]

    if new_items:
        existing["services"].extend(new_items)
        existing["last_updated"] = datetime.now(KST).isoformat()
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        with open(WELFARE_FILE, "w", encoding="utf-8") as f:
            json.dump(existing, f, ensure_ascii=False, indent=2)
        logger.info(f"신규 서비스 {len(new_items)}건 저장")

        # 관리자 검토 필요 → pending에 추가
        if PENDING_FILE.exists():
            with open(PENDING_FILE, encoding="utf-8") as f:
                pending = json.load(f)
        else:
            pending = {"changes": []}

        for item in new_items:
            pending["changes"].append({
                "type": "new_welfare_service",
                "data": item,
                "detected_at": datetime.now(KST).isoformat(),
                "approval_status": "pending",
                "auto_approvable": False,
                "review_note": "복지로 서비스 — 자격진단 반영 전 관리자 검토 필요",
            })

        with open(PENDING_FILE, "w", encoding="utf-8") as f:
            json.dump(pending, f, ensure_ascii=False, indent=2)

    logger.info("=== 복지로 수집 완료 ===")
    return new_items


def _dummy_welfare_services() -> list:
    return [
        {
            "servNm": "[테스트] 가정 밖 청소년 주거지원 서비스",
            "servDgst": "청소년 쉼터 퇴소 후 자립을 위한 주거 지원",
            "trgterIndvdlNm": "가정 밖 청소년 (만 9~24세)",
            "areaNm": "전국",
            "servUrlAddr": "https://www.bokjiro.go.kr",
            "sprtCn": "주거비 지원",
            "aplyMthdNm": "주민센터 방문 신청",
        },
    ]


if __name__ == "__main__":
    new = run()
    print(f"\n신규 복지서비스 {len(new)}건 발견")
    for item in new:
        print(f"  - {item['title']} ({item['region']})")
