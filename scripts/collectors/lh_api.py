"""
국토교통부 마이홈포털 공공주택 모집공고 조회 서비스
API: 공공데이터포털 (data.go.kr)
환경변수: LH_API_KEY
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
ANNOUNCEMENTS_FILE = DATA_DIR / "announcements.json"
PENDING_FILE = DATA_DIR / "pending_changes.json"

# 마이홈포털 API 엔드포인트
MYHOME_API = "https://apis.data.go.kr/1613000/MYHOMESEARCHService2/getMoveCurRecruitDetail2"

# 가정 밖 청소년 / 자립준비청년 관련 키워드
TARGET_KEYWORDS = [
    "가정 밖 청소년", "가정밖청소년", "유스타트", "청소년쉼터", "쉼터",
    "자립준비청년", "보호종료", "자립지원관",
    "청년전세임대", "청년매입임대", "소년소녀가정",
    "주거취약계층", "행복주택", "매입임대", "전세임대",
    "국민임대", "영구임대", "공공임대",
]

# 공급유형 코드 (임대주택만)
SUPPLY_TYPE_CODES = [
    "01",  # 국민임대
    "02",  # 영구임대
    "03",  # 행복주택
    "04",  # 전세임대
    "05",  # 매입임대
    "06",  # 장기전세
]


def get_api_key():
    key = os.environ.get("LH_API_KEY", "")
    if not key:
        logger.warning("LH_API_KEY 없음 - 테스트 데이터로 실행")
    return key


def fetch_announcements(api_key: str) -> list:
    if not api_key:
        return _dummy_announcements()

    all_items = []
    page = 1
    while True:
        items, total = _fetch_page(api_key, page)
        all_items.extend(items)
        if not items or len(all_items) >= total:
            break
        page += 1
        time.sleep(0.3)

    logger.info(f"마이홈포털 전체 수집: {len(all_items)}건 (총 {total}건)")
    return all_items


def _fetch_page(api_key: str, page: int = 1, per_page: int = 100) -> tuple:
    params = {
        "serviceKey": api_key,
        "pageNo": page,
        "numOfRows": per_page,
        "type": "json",
    }
    try:
        resp = requests.get(MYHOME_API, params=params, timeout=15)
        resp.raise_for_status()
        data = resp.json()
        logger.debug(f"API 응답 키: {list(data.keys()) if isinstance(data, dict) else type(data)}")
        items, total = _extract_items(data)
        return items, total
    except requests.RequestException as e:
        logger.error(f"마이홈포털 API 오류: {e}")
        return [], 0
    except (ValueError, KeyError) as e:
        logger.error(f"마이홈포털 응답 파싱 오류: {e}")
        return [], 0


def _extract_items(data: dict) -> tuple:
    try:
        # XML 오류 응답 감지
        if isinstance(data, str) or "OpenAPI_ServiceResponse" in str(data):
            logger.error(f"API 오류 응답: {str(data)[:200]}")
            return [], 0

        body = data.get("response", {}).get("body", {})
        total = int(body.get("totalCount", 0))
        items = body.get("items", {})
        if not items:
            logger.info(f"items 비어있음. body 키: {list(body.keys())}")
            return [], total
        item_list = items.get("item", [])
        if isinstance(item_list, dict):
            item_list = [item_list]
        return (item_list if isinstance(item_list, list) else []), total
    except (AttributeError, TypeError) as e:
        logger.error(f"_extract_items 오류: {e}, data 타입: {type(data)}")
        return [], 0


def filter_relevant(announcements: list) -> list:
    """청소년/청년 주거 관련 공고만 필터링"""
    relevant = []
    for item in announcements:
        text = " ".join(str(v) for v in item.values())
        if any(kw in text for kw in TARGET_KEYWORDS):
            relevant.append(item)
        # 키워드 없어도 임대주택 공고는 모두 포함 (가정 밖 청소년 신청 가능)
        elif _is_rental_housing(item):
            relevant.append(item)
    return relevant


def _is_rental_housing(item: dict) -> bool:
    supply_type = str(item.get("splTypeNm", item.get("CNT_NM", ""))).lower()
    rental_types = ["임대", "행복주택", "국민", "영구"]
    return any(t in supply_type for t in rental_types)


def _detect_target_type(item: dict) -> list:
    text = " ".join(str(v) for v in item.values())
    types = []
    if any(kw in text for kw in ["가정 밖 청소년", "가정밖청소년", "유스타트", "쉼터", "자립지원관"]):
        types.append("homeless_youth")
    if any(kw in text for kw in ["자립준비청년", "보호종료", "자립수당"]):
        types.append("independent_youth")
    if any(kw in text for kw in ["주거취약계층", "고시원", "쪽방"]):
        types.append("housing_vulnerable")
    if not types:
        types.append("general_youth")
    return types


def normalize_announcement(raw: dict) -> dict:
    now_kst = datetime.now(KST).isoformat()
    content_hash = hashlib.sha256(
        json.dumps(raw, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()[:16]

    # 마이홈포털 API 필드명 매핑
    title = (
        raw.get("panmNm")           # 공고명
        or raw.get("houseNm")       # 주택명
        or raw.get("ANN_NM")
        or "공고명 없음"
    )
    region = (
        raw.get("sidoCdNm")         # 시도명
        or raw.get("lgdCdNm")       # 시군구명
        or raw.get("CTRT_AREA_NM")
        or "전국"
    )
    apply_start = (
        raw.get("rcritPblancDe")    # 모집공고일
        or raw.get("RCRIT_DE", "")
    )
    apply_end = (
        raw.get("przwnerPresnatnDe") # 당첨자 발표일 (마감 기준)
        or raw.get("endDe")
        or raw.get("ENDDE", "")
    )
    supply_type = (
        raw.get("splTypeNm")        # 공급유형명
        or raw.get("CNT_NM", "")
    )
    detail_url = raw.get("pblancUrl") or "https://www.myhome.go.kr"

    return {
        "id": f"myhome_{content_hash}",
        "source": "국토교통부 마이홈포털",
        "source_url": "https://www.myhome.go.kr",
        "source_type": "myhome_api",
        "title": title,
        "announcement_no": raw.get("pblancNo", raw.get("ANN_NO", "")),
        "region": region,
        "supply_type": supply_type,
        "apply_start": apply_start,
        "apply_end": apply_end,
        "apply_url": detail_url,
        "collected_at": now_kst,
        "raw_hash": content_hash,
        "status": "new",
        "approval_status": "auto_approved",
        "target_type": _detect_target_type(raw),
    }


def load_existing() -> dict:
    if ANNOUNCEMENTS_FILE.exists():
        with open(ANNOUNCEMENTS_FILE, encoding="utf-8") as f:
            return json.load(f)
    return {"announcements": [], "last_updated": ""}


def save_announcements(data: dict):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with open(ANNOUNCEMENTS_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    logger.info(f"공고 저장: {len(data['announcements'])}건")


def load_pending() -> dict:
    if PENDING_FILE.exists():
        with open(PENDING_FILE, encoding="utf-8") as f:
            return json.load(f)
    return {"changes": []}


def save_pending(data: dict):
    with open(PENDING_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def run():
    api_key = get_api_key()
    logger.info("=== 마이홈포털 공고 수집 시작 ===")

    raw_items = fetch_announcements(api_key)
    relevant = filter_relevant(raw_items)
    logger.info(f"관련 공고: {len(relevant)}건")

    normalized = [normalize_announcement(item) for item in relevant]

    existing = load_existing()
    existing_hashes = {a["raw_hash"] for a in existing.get("announcements", [])}
    new_items = [a for a in normalized if a["raw_hash"] not in existing_hashes]
    logger.info(f"신규 공고: {len(new_items)}건")

    if new_items:
        existing["announcements"].extend(new_items)
        existing["last_updated"] = datetime.now(KST).isoformat()
        save_announcements(existing)

        pending = load_pending()
        for item in new_items:
            pending["changes"].append({
                "id": f"chg_{item['raw_hash']}",
                "type": "new_announcement",
                "severity": "minor",
                "data": item,
                "detected_at": datetime.now(KST).isoformat(),
                "approval_status": "pending",
                "auto_approvable": True,
            })
        save_pending(pending)

    logger.info("=== 마이홈포털 공고 수집 완료 ===")
    return new_items


def _dummy_announcements() -> list:
    return [
        {
            "pblancNo": "TEST-001",
            "panmNm": "[테스트] 가정 밖 청소년 유스타트 매입임대 입주자 모집공고",
            "splTypeNm": "매입임대",
            "rcritPblancDe": "2025-01-01",
            "przwnerPresnatnDe": "2025-01-31",
            "sidoCdNm": "서울특별시",
            "pblancUrl": "https://www.myhome.go.kr",
        },
        {
            "pblancNo": "TEST-002",
            "panmNm": "[테스트] 행복주택 입주자 모집공고 - 청년 우선공급",
            "splTypeNm": "행복주택",
            "rcritPblancDe": "2025-02-01",
            "przwnerPresnatnDe": "2025-02-28",
            "sidoCdNm": "경기도",
            "pblancUrl": "https://www.myhome.go.kr",
        },
        {
            "pblancNo": "TEST-003",
            "panmNm": "[테스트] 국민임대주택 입주자 모집공고",
            "splTypeNm": "국민임대",
            "rcritPblancDe": "2025-02-01",
            "przwnerPresnatnDe": "2025-03-15",
            "sidoCdNm": "부산광역시",
            "pblancUrl": "https://www.myhome.go.kr",
        },
    ]


if __name__ == "__main__":
    new = run()
    print(f"\n신규 공고 {len(new)}건")
    for item in new:
        print(f"  [{item['region']}] {item['title']}")
