"""
신청 URL 유효성 검사기
매일 1회 모든 정책의 신청 링크가 정상 작동하는지 확인
"""

import json
import logging
from datetime import datetime, timezone, timedelta
from pathlib import Path

import requests

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

KST = timezone(timedelta(hours=9))
BASE_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = BASE_DIR / "data"
POLICIES_FILE = DATA_DIR / "policies.json"
LINK_STATUS_FILE = DATA_DIR / "link_status.json"
PENDING_FILE = DATA_DIR / "pending_changes.json"

TIMEOUT = 10
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; ZipHousingBot/1.0; +https://github.com/ziphousing)"}

# 항상 접근 가능한 것으로 간주하는 도메인 (인증 필요 사이트)
TRUSTED_DOMAINS = [
    "apply.lh.or.kr",
    "www.gov.kr",
    "efamily.scourt.go.kr",
    "www.hometax.go.kr",
    "www.nhis.or.kr",
]


def collect_all_urls(policies: dict) -> list:
    """정책 데이터에서 모든 URL 추출"""
    urls = []
    for prog_name, prog in policies.get("programs", {}).items():
        for step in prog.get("apply", []):
            if step.get("link") and step["link"].get("url"):
                urls.append({
                    "url": step["link"]["url"],
                    "policy": prog_name,
                    "type": "apply_link",
                })
        for doc in prog.get("docs", []):
            if doc.get("link"):
                urls.append({
                    "url": doc["link"],
                    "policy": prog_name,
                    "type": "doc_link",
                })

    for item in policies.get("extra_programs", []):
        if item.get("link"):
            urls.append({
                "url": item["link"],
                "policy": item.get("name", ""),
                "type": "apply_link",
            })

    # 중복 제거
    seen = set()
    unique = []
    for u in urls:
        if u["url"] not in seen:
            seen.add(u["url"])
            unique.append(u)
    return unique


def check_url(url: str) -> dict:
    domain = url.split("/")[2] if len(url.split("/")) > 2 else ""
    if domain in TRUSTED_DOMAINS:
        return {"status": "trusted", "code": 200, "accessible": True, "error": None}

    try:
        resp = requests.head(url, headers=HEADERS, timeout=TIMEOUT, allow_redirects=True)
        is_ok = resp.status_code < 400
        return {
            "status": "ok" if is_ok else "error",
            "code": resp.status_code,
            "accessible": is_ok,
            "error": None if is_ok else f"HTTP {resp.status_code}",
        }
    except requests.exceptions.ConnectionError:
        return {"status": "connection_error", "code": None, "accessible": False, "error": "연결 불가"}
    except requests.exceptions.Timeout:
        return {"status": "timeout", "code": None, "accessible": False, "error": "응답 시간 초과"}
    except requests.exceptions.RequestException as e:
        return {"status": "error", "code": None, "accessible": False, "error": str(e)[:100]}


def run():
    if not POLICIES_FILE.exists():
        logger.error("policies.json 없음")
        return []

    with open(POLICIES_FILE, encoding="utf-8") as f:
        policies = json.load(f)

    urls = collect_all_urls(policies)
    logger.info(f"=== 링크 검사 시작: {len(urls)}건 ===")

    results = []
    broken = []
    now_kst = datetime.now(KST).isoformat()

    for item in urls:
        result = check_url(item["url"])
        entry = {
            "url": item["url"],
            "policy": item["policy"],
            "type": item["type"],
            "checked_at": now_kst,
            **result,
        }
        results.append(entry)
        status = "✓" if result["accessible"] else "✗"
        logger.info(f"  {status} [{entry['status']}] {item['url'][:60]}")
        if not result["accessible"]:
            broken.append(entry)

    # 결과 저장
    link_status = {
        "last_checked": now_kst,
        "total": len(results),
        "accessible": len([r for r in results if r["accessible"]]),
        "broken": len(broken),
        "results": results,
    }
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with open(LINK_STATUS_FILE, "w", encoding="utf-8") as f:
        json.dump(link_status, f, ensure_ascii=False, indent=2)

    if broken:
        logger.warning(f"링크 오류 {len(broken)}건 발견 → pending에 등록")
        if PENDING_FILE.exists():
            with open(PENDING_FILE, encoding="utf-8") as f:
                pending = json.load(f)
        else:
            pending = {"changes": []}

        for entry in broken:
            # 동일 URL 중복 등록 방지
            already = any(
                c.get("type") == "broken_link" and c["data"].get("url") == entry["url"]
                for c in pending.get("changes", [])
            )
            if not already:
                pending["changes"].append({
                    "type": "broken_link",
                    "data": entry,
                    "detected_at": now_kst,
                    "approval_status": "pending",
                    "auto_approvable": False,
                    "review_note": f"링크 접근 불가: {entry['error']}",
                })

        with open(PENDING_FILE, "w", encoding="utf-8") as f:
            json.dump(pending, f, ensure_ascii=False, indent=2)

    logger.info(f"=== 링크 검사 완료: 정상 {len(results)-len(broken)}/{len(results)} ===")
    return broken


if __name__ == "__main__":
    broken = run()
    if broken:
        print(f"\n링크 오류 {len(broken)}건:")
        for b in broken:
            print(f"  [{b['policy']}] {b['url']} → {b['error']}")
    else:
        print("모든 링크 정상")
