"""
LH 한국토지주택공사 공공데이터포털 API 수집기
API: https://www.data.go.kr/data/15058530/openapi.do (분양임대공고문 조회 서비스)
API: https://www.data.go.kr/data/15044114/openapi.do (임대주택 입주자모집공고 조회)

환경변수:
  LH_API_KEY: 공공데이터포털에서 발급받은 서비스키 (URL 인코딩 전)
"""

import os
import json
import hashlib
import logging
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path

import requests
import xmltodict

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

KST = timezone(timedelta(hours=9))
BASE_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = BASE_DIR / "data"
ANNOUNCEMENTS_FILE = DATA_DIR / "announcements.json"
PENDING_FILE = DATA_DIR / "pending_changes.json"

TARGET_KEYWORDS = [
    "가정 밖 청소년", "가정밖청소년", "유스타트", "청소년쉼터", "쉼터 퇴소",
    "자립준비청년", "보호종료아동", "보호종료청년", "자립지원관",
    "청년전세임대", "청년매입임대", "소년소녀가정",
    "주거취약계층", "주거급여", "행복주택",
]

IRRELEVANT_KEYWORDS = ["분양", "일반공급", "청약저축", "민영주택"]

LH_JEONSE_API = "https://apis.data.go.kr/B552555/lhLeaseNoticeInfo1/lhLeaseNoticeInfo1"
LH_RENTAL_API = "https://apis.data.go.kr/B552555/lhRentHouseInfo1/lhRentHouseInfo1"


def get_api_key():
    key = os.environ.get("LH_API_KEY", "")
    if not key:
        logger.warning("LH_API_KEY 환경변수가 없습니다. 테스트 모드로 실행합니다.")
    return key


def fetch_lh_announcements(api_key: str, page_no: int = 1, num_rows: int = 100) -> list:
    """LH 임대주택 입주자모집공고 조회 API 호출"""
    if not api_key:
        logger.warning("API 키 없음 - 더미 데이터 반환")
        return _dummy_announcements()

    params = {
        "serviceKey": api_key,
        "pageNo": page_no,
        "numOfRows": num_rows,
        "type": "json",
    }

    results = []
    for endpoint in [LH_JEONSE_API, LH_RENTAL_API]:
        try:
            resp = requests.get(endpoint, params=params, timeout=15)
            resp.raise_for_status()
            data = resp.json()
            items = _extract_items(data)
            results.extend(items)
            logger.info(f"API {endpoint} → {len(items)}건 수집")
        except requests.RequestException as e:
            logger.error(f"API 호출 실패 {endpoint}: {e}")
        except (KeyError, ValueError) as e:
            logger.error(f"응답 파싱 실패 {endpoint}: {e}")
        time.sleep(0.5)

    return results


def _extract_items(data: dict) -> list:
    try:
        body = data.get("response", {}).get("body", {})
        items = body.get("items", {})
        if isinstance(items, dict):
            item_list = items.get("item", [])
        elif isinstance(items, list):
            item_list = items
        else:
            return []
        if isinstance(item_list, dict):
            item_list = [item_list]
        return item_list if isinstance(item_list, list) else []
    except (AttributeError, TypeError):
        return []


def filter_relevant(announcements: list) -> list:
    """대상 키워드 기반 필터링 — 가정 밖 청소년 / 자립준비청년 관련 공고만 추출"""
    relevant = []
    for item in announcements:
        text = " ".join(str(v) for v in item.values()).lower()
        has_target = any(kw.lower() in text for kw in TARGET_KEYWORDS)
        has_irrelevant = any(kw.lower() in text for kw in IRRELEVANT_KEYWORDS)
        if has_target and not has_irrelevant:
            relevant.append(item)
        elif has_target:
            # 대상 키워드와 무관 키워드 모두 포함 시 가중치 계산
            target_count = sum(1 for kw in TARGET_KEYWORDS if kw.lower() in text)
            irr_count = sum(1 for kw in IRRELEVANT_KEYWORDS if kw.lower() in text)
            if target_count > irr_count:
                relevant.append(item)
    return relevant


def normalize_announcement(raw: dict) -> dict:
    """LH API 응답을 내부 표준 포맷으로 변환"""
    now_kst = datetime.now(KST).isoformat()
    content_text = " ".join(str(v) for v in raw.values())
    content_hash = hashlib.sha256(content_text.encode()).hexdigest()[:16]

    return {
        "id": f"lh_{content_hash}",
        "source": "LH 한국토지주택공사",
        "source_url": "https://apply.lh.or.kr",
        "source_type": "api",
        "title": raw.get("CLSG_NM", raw.get("ANN_NM", raw.get("lhAnnnmNm", "공고명 없음"))),
        "announcement_no": raw.get("ANN_NO", raw.get("lhAnnnmNo", "")),
        "region": raw.get("CTRT_AREA_NM", raw.get("lhLcalNm", "전국")),
        "supply_type": raw.get("HOUSE_TY_NM", raw.get("lhHsTypNm", "")),
        "apply_start": raw.get("RCRIT_DE", raw.get("lhRcritDe", "")),
        "apply_end": raw.get("ENDDE", raw.get("lhEndDe", "")),
        "apply_url": raw.get("DETAIL_URL", "https://apply.lh.or.kr"),
        "collected_at": now_kst,
        "raw_hash": content_hash,
        "status": "new",
        "approval_status": "auto_approved",
        "target_type": _detect_target_type(raw),
    }


def _detect_target_type(raw: dict) -> list:
    text = " ".join(str(v) for v in raw.values())
    types = []
    if any(kw in text for kw in ["가정 밖 청소년", "가정밖청소년", "유스타트", "쉼터", "자립지원관"]):
        types.append("homeless_youth")
    if any(kw in text for kw in ["자립준비청년", "보호종료", "자립수당"]):
        types.append("independent_youth")
    if any(kw in text for kw in ["주거취약계층", "고시원", "쪽방", "비주택"]):
        types.append("housing_vulnerable")
    return types or ["general"]


def load_existing_announcements() -> dict:
    if ANNOUNCEMENTS_FILE.exists():
        with open(ANNOUNCEMENTS_FILE, encoding="utf-8") as f:
            return json.load(f)
    return {"announcements": [], "last_updated": ""}


def save_announcements(data: dict):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with open(ANNOUNCEMENTS_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    logger.info(f"공고 데이터 저장: {len(data['announcements'])}건")


def load_pending_changes() -> dict:
    if PENDING_FILE.exists():
        with open(PENDING_FILE, encoding="utf-8") as f:
            return json.load(f)
    return {"changes": []}


def save_pending_changes(data: dict):
    with open(PENDING_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def detect_new_announcements(existing: dict, fresh: list) -> list:
    """기존 공고 해시와 비교해 신규만 추출 (중복 방지)"""
    existing_hashes = {a["raw_hash"] for a in existing.get("announcements", [])}
    return [a for a in fresh if a["raw_hash"] not in existing_hashes]


def run():
    api_key = get_api_key()
    logger.info("=== LH 공고 수집 시작 ===")

    raw_items = fetch_lh_announcements(api_key)
    logger.info(f"전체 수집: {len(raw_items)}건")

    relevant = filter_relevant(raw_items)
    logger.info(f"관련 공고 필터링: {len(relevant)}건")

    normalized = [normalize_announcement(item) for item in relevant]

    existing = load_existing_announcements()
    new_items = detect_new_announcements(existing, normalized)
    logger.info(f"신규 공고: {len(new_items)}건")

    if new_items:
        existing["announcements"].extend(new_items)
        existing["last_updated"] = datetime.now(KST).isoformat()
        save_announcements(existing)

        # 자동 반영 대상 공고는 pending 큐에 추가
        pending = load_pending_changes()
        for item in new_items:
            pending["changes"].append({
                "type": "new_announcement",
                "data": item,
                "detected_at": datetime.now(KST).isoformat(),
                "approval_status": "pending",
                "auto_approvable": True,
            })
        save_pending_changes(pending)
        logger.info(f"신규 공고 {len(new_items)}건 → pending_changes 등록")

    logger.info("=== LH 공고 수집 완료 ===")
    return new_items


def _dummy_announcements() -> list:
    """API 키 없을 때 테스트용 더미 데이터"""
    return [
        {
            "ANN_NO": "TEST-001",
            "ANN_NM": "[테스트] 가정 밖 청소년 유스타트 매입임대 입주자 모집공고",
            "HOUSE_TY_NM": "매입임대",
            "RCRIT_DE": "2025-01-01",
            "ENDDE": "2025-01-31",
            "CTRT_AREA_NM": "서울특별시",
            "DETAIL_URL": "https://apply.lh.or.kr",
        },
        {
            "ANN_NO": "TEST-002",
            "ANN_NM": "[테스트] 청년전세임대(단독형) 입주자 모집공고 — 쉼터 퇴소 청소년 우선",
            "HOUSE_TY_NM": "전세임대",
            "RCRIT_DE": "2025-02-01",
            "ENDDE": "2025-02-28",
            "CTRT_AREA_NM": "경기도",
            "DETAIL_URL": "https://apply.lh.or.kr",
        },
        {
            "ANN_NO": "TEST-003",
            "ANN_NM": "[테스트] 일반 분양 아파트 입주자 모집공고 (관련 없는 공고)",
            "HOUSE_TY_NM": "분양",
            "RCRIT_DE": "2025-02-01",
            "ENDDE": "2025-02-28",
            "CTRT_AREA_NM": "부산광역시",
            "DETAIL_URL": "https://apply.lh.or.kr",
        },
    ]


if __name__ == "__main__":
    new = run()
    print(f"\n신규 공고 {len(new)}건 수집 완료")
    for item in new:
        print(f"  - [{item['region']}] {item['title']} ({item['apply_start']} ~ {item['apply_end']})")
