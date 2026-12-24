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

## 3. 기존 office-view 로그인 버튼 연결

서버를 HTTPS 도메인(예: `https://invest.yourdomain.com/`)에 배포한 뒤,
공개 저장소 `Daniel-hide/office-view`의 `index.html` 42번째 줄을 아래와 같이 수정합니다.

```html
<!-- 변경 전 -->
<a id="login-dashboard" href="https://github.com/Daniel-hide/dan-agent-office/blob/main/DASHBOARD.md" rel="noopener noreferrer">로그인 · 대시보드</a>

<!-- 변경 후 -->
<a id="login-dashboard" href="https://invest.yourdomain.com/" rel="noopener noreferrer">로그인 · 대시보드</a>
```
