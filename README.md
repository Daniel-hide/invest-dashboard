# 개인 투자관리 대시보드 (비공개 서버용)

국내·미국 주식 개인 투자자를 위한 기준가격 기반 분할매수·분할매도 조건 확인 대시보드입니다.
**주의:** `.env` 파일과 `*.db` 파일은 절대 공개 저장소에 올리지 마세요.

## 1. 로컬 실행 방법

```bash
python -m venv .venv
# macOS / Linux:
source .venv/bin/activate
# Windows (Git Bash):
# source .venv/Scripts/activate

pip install -r requirements.txt

# 1) 비밀번호 해시 생성
python -c "from app.security import hash_password; print(hash_password('사용할_비밀번호'))"

# 2) .env.example을 복사해 .env 생성 후 ADMIN_USERNAME, ADMIN_PASSWORD_HASH 입력
cp .env.example .env

# 3) 서버 실행
uvicorn app.main:app --reload --port 8000
```

브라우저에서 `http://127.0.0.1:8000` 으로 접속합니다.

## 2. 테스트 실행

```bash
pytest -v
```

## 3. 사무실 로그인에서 투자 관리 열기

Railway에서는 이 서비스를 내부망에 두고 별도 볼륨을 `/data`에 연결합니다.
사무실의 `/invest/`가 현재 사무실 세션을 확인하고 기존 투자 화면을 엽니다.
사무실 서버는 쓰기 요청의 출처와 CSRF 토큰을 검사한 뒤 내부망 요청을 보냅니다.

`INVEST_INTERNAL_TOKEN`은 집계 전용이며, `INVEST_OFFICE_TOKEN`은 사무실이
투자 관리 API를 호출할 때 사용합니다. 두 값은 Railway 변수에 서로 다른 무작위
문자열로 저장하고 사무실 서비스에서 변수 참조로 연결합니다.
