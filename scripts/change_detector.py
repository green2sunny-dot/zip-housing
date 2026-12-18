"""
정책 변경 감지기
기존 policies.json과 새로 수집된 데이터를 비교하여 변경 사항을 감지
"""

import json
import hashlib
import logging
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Optional

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

KST = timezone(timedelta(hours=9))
BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
POLICIES_FILE = DATA_DIR / "policies.json"
HISTORY_FILE = DATA_DIR / "change_history.json"
PENDING_FILE = DATA_DIR / "pending_changes.json"

# 자격진단에 직접 영향 → 반드시 관리자 승인 필요
CRITICAL_FIELDS = {
    "age_min", "age_max", "deposit_amount", "region", "target_type",
    "fin", "status", "conditions",
}

# 자동 반영 가능 (공식 출처 확인 완료된 경우)
AUTO_APPROVABLE_FIELDS = {
    "apply_url", "source_url", "verified", "verified_date",
}

# 의미 없는 변경 무시 패턴 (공백, 줄바꿈 차이 등)
def normalize_for_compare(value) -> str:
    if isinstance(value, str):
        return " ".join(value.split()).strip()
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def compute_policy_hash(policy: dict) -> str:
    """정책 핵심 필드의 해시 (공백/포맷 차이 무시)"""
    key_fields = {
        k: normalize_for_compare(v)
        for k, v in policy.items()
        if k not in {"verified", "verified_date", "approval_status", "policy_version",
                     "change_history", "collected_at"}
    }
    return hashlib.sha256(json.dumps(key_fields, sort_keys=True).encode()).hexdigest()[:20]


def diff_policy(old: dict, new: dict) -> list:
    """두 정책 버전 간 변경된 필드 목록 반환"""
    changes = []
    all_keys = set(old.keys()) | set(new.keys())
    for key in all_keys:
        if key in {"verified", "verified_date", "approval_status", "policy_version",
                   "change_history", "collected_at", "id"}:
            continue
        old_val = normalize_for_compare(old.get(key))
        new_val = normalize_for_compare(new.get(key))
        if old_val != new_val:
            changes.append({
                "field": key,
                "old": old.get(key),
                "new": new.get(key),
                "is_critical": key in CRITICAL_FIELDS,
                "auto_approvable": key in AUTO_APPROVABLE_FIELDS,
            })
    return changes


def classify_change_severity(changes: list) -> str:
    """critical / important / minor"""
    if any(c["is_critical"] for c in changes):
        return "critical"
    if any(not c["auto_approvable"] for c in changes):
        return "important"
    return "minor"


def load_policies() -> dict:
    if not POLICIES_FILE.exists():
        return {}
    with open(POLICIES_FILE, encoding="utf-8") as f:
        return json.load(f)


def save_policies(policies: dict):
    with open(POLICIES_FILE, "w", encoding="utf-8") as f:
        json.dump(policies, f, ensure_ascii=False, indent=2)


def load_pending() -> dict:
    if PENDING_FILE.exists():
        with open(PENDING_FILE, encoding="utf-8") as f:
            return json.load(f)
    return {"changes": []}


def save_pending(pending: dict):
    with open(PENDING_FILE, "w", encoding="utf-8") as f:
        json.dump(pending, f, ensure_ascii=False, indent=2)


def load_history() -> dict:
    if HISTORY_FILE.exists():
        with open(HISTORY_FILE, encoding="utf-8") as f:
            return json.load(f)
    return {"history": []}


def save_history(history: dict):
    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(history, f, ensure_ascii=False, indent=2)


def approve_change(change_id: str, approved_by: str = "admin") -> Optional[dict]:
    """관리자가 변경을 승인하면 policies.json에 반영"""
    pending = load_pending()
    policies = load_policies()
    history = load_history()
    now_kst = datetime.now(KST).isoformat()

    change = next((c for c in pending["changes"] if c.get("id") == change_id), None)
    if not change:
        logger.error(f"변경 ID {change_id}를 찾을 수 없음")
        return None

    if change["type"] == "policy_update":
        prog_name = change["data"]["program_name"]
        old_data = change["data"]["old"]
        new_data = change["data"]["new"]

        if prog_name in policies.get("programs", {}):
            old_policy = policies["programs"][prog_name].copy()
            policies["programs"][prog_name].update(new_data)
            policies["programs"][prog_name]["policy_version"] = \
                old_policy.get("policy_version", 1) + 1
            policies["programs"][prog_name]["verified_date"] = now_kst[:10]

            if "change_history" not in policies["programs"][prog_name]:
                policies["programs"][prog_name]["change_history"] = []
            policies["programs"][prog_name]["change_history"].append({
                "version": policies["programs"][prog_name]["policy_version"],
                "changed_at": now_kst,
                "changed_by": approved_by,
                "changes": change["data"]["field_changes"],
            })

            save_policies(policies)

            history["history"].append({
                "change_id": change_id,
                "type": "policy_update",
                "program": prog_name,
                "approved_at": now_kst,
                "approved_by": approved_by,
                "changes": change["data"]["field_changes"],
            })
            save_history(history)

    # pending에서 제거
    pending["changes"] = [c for c in pending["changes"] if c.get("id") != change_id]
    save_pending(pending)

    logger.info(f"변경 {change_id} 승인 완료 by {approved_by}")
    return change


def reject_change(change_id: str, reason: str = "", rejected_by: str = "admin") -> bool:
    pending = load_pending()
    history = load_history()
    now_kst = datetime.now(KST).isoformat()

    change = next((c for c in pending["changes"] if c.get("id") == change_id), None)
    if not change:
        return False

    history["history"].append({
        "change_id": change_id,
        "type": "rejected",
        "program": change["data"].get("program_name", ""),
        "rejected_at": now_kst,
        "rejected_by": rejected_by,
        "reason": reason,
    })
    save_history(history)

    pending["changes"] = [c for c in pending["changes"] if c.get("id") != change_id]
    save_pending(pending)

    logger.info(f"변경 {change_id} 반려: {reason}")
    return True


def register_policy_update(prog_name: str, old_data: dict, new_data: dict):
    """외부에서 정책 업데이트를 감지했을 때 pending에 등록"""
    field_changes = diff_policy(old_data, new_data)
    if not field_changes:
        return None

    severity = classify_change_severity(field_changes)
    now_kst = datetime.now(KST).isoformat()
    change_hash = hashlib.sha256(f"{prog_name}{now_kst}".encode()).hexdigest()[:12]

    pending = load_pending()

    # 같은 정책 중복 등록 방지
    existing = next(
        (c for c in pending["changes"]
         if c["type"] == "policy_update" and c["data"].get("program_name") == prog_name),
        None
    )
    if existing:
        logger.info(f"{prog_name} — 이미 대기 중인 변경 있음, 스킵")
        return None

    entry = {
        "id": f"chg_{change_hash}",
        "type": "policy_update",
        "severity": severity,
        "data": {
            "program_name": prog_name,
            "old": old_data,
            "new": new_data,
            "field_changes": field_changes,
        },
        "detected_at": now_kst,
        "approval_status": "pending",
        "auto_approvable": severity == "minor",
        "review_note": f"심각도: {severity} / 변경 필드: {', '.join(c['field'] for c in field_changes)}",
    }

    pending["changes"].append(entry)
    save_pending(pending)
    logger.info(f"정책 변경 등록: {prog_name} ({severity}) — 변경 필드: {len(field_changes)}개")
    return entry


def run_integrity_check():
    """정기 데이터 무결성 검사"""
    policies = load_policies()
    now_kst = datetime.now(KST)
    issues = []

    for prog_name, prog in policies.get("programs", {}).items():
        # 90일 이상 미확인 정책
        verified_str = prog.get("verified_date", "")
        if verified_str:
            try:
                verified_dt = datetime.fromisoformat(verified_str).replace(tzinfo=KST)
                days_since = (now_kst - verified_dt).days
                if days_since > 90:
                    issues.append({
                        "type": "stale_policy",
                        "program": prog_name,
                        "days_since_verified": days_since,
                        "severity": "warning",
                    })
            except ValueError:
                pass

        # 필수 필드 누락
        for required in ["id", "source", "source_url", "verified_date"]:
            if not prog.get(required):
                issues.append({
                    "type": "missing_field",
                    "program": prog_name,
                    "field": required,
                    "severity": "error",
                })

    if issues:
        logger.warning(f"무결성 검사 이슈 {len(issues)}건:")
        for issue in issues:
            logger.warning(f"  [{issue['severity']}] {issue['program']}: {issue['type']}")

    return issues


if __name__ == "__main__":
    issues = run_integrity_check()
    print(f"\n무결성 검사 완료: 이슈 {len(issues)}건")
    for i in issues:
        print(f"  [{i['severity']}] {i['program']}: {i['type']}")
