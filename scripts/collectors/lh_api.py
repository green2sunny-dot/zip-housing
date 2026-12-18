"""
LH 한국토지주택공사 임대공고 조회 서비스
API: 공공데이터포털 (data.go.kr) - B552555/lhLeaseNoticeInfo1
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

LH_API = "https://apis.data.go.kr/B552555/lhLeaseNoticeInfo1/lhLeaseNoticeInfo1"

TARGET_KEYWORDS = [
    "가정 밖 청소년", "가정밖청소년", "유스타트", "청소년쉼터", "쉼터",
    "자립준비청년", "보호종료", "자립지원관",
    "청년전세임대", "청년매입임대", "소년소녀가정",
    "주거취약계층", "행복주택", "매입임대", "전세임대",
    "국민임대", "영구임대", "공공임대",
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
    per_page = 100
    while True:
        items = _fetch_page(api_key, page, per_page)
        if not items:
            break
        all_items.extend(items)
        if len(items) < per_page:
            break
        page += 1
        time.sleep(0.3)

    logger.info(f"LH 임대공고 전체 수집: {len(all_items)}건")
    return all_items


def _fetch_page(api_key: str, page: int = 1, per_page: int = 100) -> list:
    url = f"{LH_API}?serviceKey={api_key}&pageNo={page}&numOfRows={per_page}&type=json&PAN_SS=1"
    try:
        resp = requests.get(url, timeout=15)
        resp.raise_for_status()
        data = resp.json()

        # 리스트 형식으로 바로 반환하는 경우
        if isinstance(data, list):
            first_keys = list(data[0].keys()) if data else []
            logger.info(f"리스트 응답: {len(data)}건, 첫 항목 키: {first_keys}")

            # [{"dsSch": {...}}, ...] 구조 처리
            if data and "dsSch" in data[0]:
                announcements = []
                for i, wrapper in enumerate(data):
                    ds = wrapper.get("dsSch", {})
                    logger.info(f"dsSch[{i}] 타입: {type(ds).__name__}, 키: {list(ds.keys()) if isinstance(ds, dict) else '(리스트)' if isinstance(ds, list) else ds}")
                    if isinstance(ds, list):
                        logger.info(f"  → 리스트 {len(ds)}건")
                        announcements.extend(ds)
                    elif isinstance(ds, dict):
                        # dsList 또는 dsDetail 키 탐색
                        for list_key in ["dsList", "dsDetail", "dsSchList"]:
                            if list_key in ds:
                                ds_list = ds[list_key]
                                logger.info(f"  → {list_key} {len(ds_list) if isinstance(ds_list, list) else '단건'}건")
                                if isinstance(ds_list, list):
                                    announcements.extend(ds_list)
                                elif isinstance(ds_list, dict):
                                    announcements.append(ds_list)
                                break
                        else:
                            # 리스트 키 없으면 이 dict 자체가 단건 공고일 수 있음
                            keys = list(ds.keys())
                            if any(k in keys for k in ["PAN_NM", "HTY_NM", "CCR_CNNT_SYS_DS_CD"]):
                                announcements.append(ds)
                logger.info(f"dsSch 언래핑 후: {len(announcements)}건, 샘플 키: {list(announcements[0].keys())[:8] if announcements else '없음'}")
                return announcements

            return data

        # 딕셔너리 형식
        if isinstance(data, dict):
            if "OpenAPI_ServiceResponse" in data:
                err = data["OpenAPI_ServiceResponse"].get("cmmMsgHeader", {})
                logger.error(f"API 오류: {err.get('errMsg')} / {err.get('returnAuthMsg')}")
                return []

            # 표준 data.go.kr 형식
            if "response" in data:
                body = data["response"].get("body", {})
                items = body.get("items", {})
                if not items:
                    logger.info(f"items 없음. totalCount={body.get('totalCount', 0)}")
                    return []
                item_list = items.get("item", [])
                if isinstance(item_list, dict):
                    item_list = [item_list]
                return item_list if isinstance(item_list, list) else []

            # LH 자체 형식
            if "dsSch" in data:
                return data["dsSch"].get("dsList", [])

            logger.error(f"알 수 없는 형식. 키: {list(data.keys())}")
            for k, v in list(data.items())[:2]:
                logger.info(f"  [{k}]: {str(v)[:300]}")

        return []
    except requests.RequestException as e:
        logger.error(f"LH API 오류: {e}")
        return []
    except (ValueError, KeyError) as e:
        logger.error(f"LH API 응답 파싱 오류: {e}")
        return []


def filter_relevant(announcements: list) -> list:
    relevant = []
    for item in announcements:
        text = " ".join(str(v) for v in item.values())
        if any(kw in text for kw in TARGET_KEYWORDS):
            relevant.append(item)
        elif _is_rental_housing(item):
            relevant.append(item)
    return relevant


def _is_rental_housing(item: dict) -> bool:
    # LH API 필드명 모두 체크
    fields = [
        item.get("HTY_NM", ""),        # 주택유형명
        item.get("CCR_CNNT_SYS_DS_CD", ""),
        item.get("splTypeNm", ""),
        item.get("PAN_NM", ""),
    ]
    text = " ".join(str(f) for f in fields)
    rental_types = ["임대", "행복주택", "국민", "영구"]
    return any(t in text for t in rental_types)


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

    # LH API 필드명 (표준형 + LH자체형 모두 처리)
    title = (
        raw.get("PAN_NM")               # LH: 공고명
        or raw.get("panmNm")
        or raw.get("SBD_LGO_NM")
        or "공고명 없음"
    )
    region = (
        raw.get("SUBSCRPT_AREA_CODE_NM") # LH: 청약지역명
        or raw.get("CNT_AREA_NM")
        or raw.get("sidoCdNm")
        or "전국"
    )
    apply_start = (
        raw.get("RCRIT_PBLANC_DE")       # LH: 모집공고일
        or raw.get("rcritPblancDe")
        or ""
    )
    apply_end = (
        raw.get("CLSG_DE")               # LH: 접수마감일
        or raw.get("przwnerPresnatnDe")
        or raw.get("endDe")
        or ""
    )
    supply_type = (
        raw.get("HTY_NM")                # LH: 주택유형명
        or raw.get("splTypeNm")
        or ""
    )
    pan_id = raw.get("PAN_ID") or raw.get("pblancNo") or ""
    detail_url = (
        raw.get("LH_URL")
        or raw.get("pblancUrl")
        or f"https://apply.lh.or.kr/lhapply/apply/wt/wrtanc/selectWtanc.do?panId={pan_id}"
        if pan_id else "https://apply.lh.or.kr"
    )

    return {
        "id": f"lh_{content_hash}",
        "source": "LH 한국토지주택공사",
        "source_url": "https://apply.lh.or.kr",
        "source_type": "lh_api",
        "title": title,
        "announcement_no": pan_id,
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
    logger.info("=== LH 임대공고 수집 시작 ===")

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

    logger.info("=== LH 임대공고 수집 완료 ===")
    return new_items


def _dummy_announcements() -> list:
    return [
        {
            "PAN_ID": "TEST-001",
            "PAN_NM": "[테스트] 가정 밖 청소년 유스타트 매입임대 입주자 모집공고",
            "HTY_NM": "매입임대",
            "RCRIT_PBLANC_DE": "2025-01-01",
            "CLSG_DE": "2025-01-31",
            "SUBSCRPT_AREA_CODE_NM": "서울특별시",
        },
        {
            "PAN_ID": "TEST-002",
            "PAN_NM": "[테스트] 행복주택 입주자 모집공고 - 청년 우선공급",
            "HTY_NM": "행복주택",
            "RCRIT_PBLANC_DE": "2025-02-01",
            "CLSG_DE": "2025-02-28",
            "SUBSCRPT_AREA_CODE_NM": "경기도",
        },
    ]


if __name__ == "__main__":
    new = run()
    print(f"\n신규 공고 {len(new)}건")
    for item in new:
        print(f"  [{item['region']}] {item['title']}")
