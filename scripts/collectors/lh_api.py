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

    # 6개월치 조회 (기본값 2개월보다 넓게)
    today = datetime.now(KST)
    pan_ed_dt = today.strftime("%Y%m%d")
    pan_st_dt = (today.replace(year=today.year if today.month > 6 else today.year - 1,
                               month=(today.month - 6) % 12 or 12)).strftime("%Y%m%d")

    all_items = []
    page = 1
    per_page = 100
    while True:
        items, total = _fetch_page(api_key, page, per_page, pan_st_dt, pan_ed_dt)
        if not items:
            break
        all_items.extend(items)
        if len(all_items) >= total or len(items) < per_page:
            break
        page += 1
        time.sleep(0.3)

    logger.info(f"LH 임대공고 전체 수집: {len(all_items)}건")
    return all_items


def _fetch_page(api_key: str, page: int = 1, per_page: int = 100,
                pan_st_dt: str = "", pan_ed_dt: str = "") -> tuple:
    # 명세서 기준 올바른 파라미터명 사용
    url = (
        f"{LH_API}?serviceKey={api_key}"
        f"&PAGE={page}&PG_SZ={per_page}"
        f"&UPP_AIS_TP_CD=06"   # 임대주택만
        f"&PAN_ST_DT={pan_st_dt}&PAN_ED_DT={pan_ed_dt}"
    )
    try:
        resp = requests.get(url, timeout=15)
        resp.raise_for_status()
        data = resp.json()

        if not isinstance(data, list):
            if isinstance(data, dict) and "OpenAPI_ServiceResponse" in data:
                err = data["OpenAPI_ServiceResponse"].get("cmmMsgHeader", {})
                logger.error(f"API 오류: {err.get('returnAuthMsg')}")
            else:
                logger.error(f"예상치 못한 응답 타입: {type(data)}")
            return [], 0

        # 구조: [{"dsSch": [쿼리파라미터]}, {"resHeader": [...], "dsList": [공고목록]}]
        ds_list = []
        total = 0
        for element in data:
            if "dsList" in element:
                raw_list = element["dsList"]
                ds_list = raw_list if isinstance(raw_list, list) else [raw_list]
                if ds_list:
                    total = int(ds_list[0].get("ALL_CNT", len(ds_list)))
                break

        logger.info(f"PAGE {page}: {len(ds_list)}건 (전체 {total}건)")
        return ds_list, total

    except requests.RequestException as e:
        logger.error(f"LH API 오류: {e}")
        return [], 0
    except (ValueError, KeyError) as e:
        logger.error(f"LH API 파싱 오류: {e}")
        return [], 0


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

    # LH API 명세서 기준 필드명
    title = raw.get("PAN_NM") or "공고명 없음"
    region = raw.get("CNP_CD_NM") or "전국"
    apply_start = raw.get("PAN_NT_ST_DT") or raw.get("PAN_DT") or ""
    apply_end = raw.get("CLSG_DT") or ""
    supply_type = raw.get("AIS_TP_CD_NM") or raw.get("UPP_AIS_TP_NM") or ""
    pan_id = raw.get("PAN_ID") or ""
    detail_url = raw.get("DTL_URL") or raw.get("DTL_URL_MOB") or "https://apply.lh.or.kr"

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
