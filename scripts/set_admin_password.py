"""
관리자 비밀번호 해시 생성 도구
실행: py -3 scripts/set_admin_password.py

생성된 해시를 admin/index.html의 ADMIN_PW_HASH 변수에 붙여넣으세요.
"""
import hashlib
import getpass

pw = getpass.getpass("새 관리자 비밀번호 입력: ")
pw2 = getpass.getpass("비밀번호 확인: ")
if pw != pw2:
    print("비밀번호가 일치하지 않습니다.")
else:
    h = hashlib.sha256(pw.encode()).hexdigest()
    print(f"\n해시: {h}")
    print("\n위 해시를 admin/index.html의 ADMIN_PW_HASH 값으로 교체하세요.")
    print("예시:")
    print(f'  const ADMIN_PW_HASH = "{h}";')
