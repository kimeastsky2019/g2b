# 아삭농원 콩나물·숙주

가정용·업소용 콩나물·숙주를 주문하고, 나라장터 입찰공고를 모아 보는 웹 서비스입니다. 화면 문구는 한국어입니다.

이 저장소는 원래 `README` 제목만 있는 빈 저장소였습니다. 다른 애플리케이션 코드는 없어서, 이 서비스가 저장소의 전부입니다.

서버에는 Node가 없습니다. 프론트는 빌드 없이 `static/`의 HTML·JS를 그대로 제공합니다. 백엔드는 Python 3.12, FastAPI, SQLite입니다.

## 로컬 실행

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
export KSS_DB_PATH=data/kss.db
export ADMIN_PASSWORD='관리자-비밀번호'
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8870
```

`KSS_DB_PATH`를 비우면 작업 디렉터리의 `data/kss.db`를 씁니다. 운영에서는 `/var/lib/kss/kss.db`로 둡니다.

헬스체크:

```bash
curl -s http://127.0.0.1:8870/healthz
# {"ok":true}
```

테스트:

```bash
.venv/bin/python -m pytest
```

입찰 수집(인증키가 있을 때):

```bash
.venv/bin/python -m app.collect
```

키가 없으면 로그에 `G2B_SERVICE_KEY`가 필요하다는 문장을 남기고 종료 코드 1로 끝납니다. 키 값은 로그에 찍지 않습니다.

## 환경 변수

비밀은 코드에 넣지 않습니다. 운영에서는 `/etc/kss.env`에 두고 systemd `EnvironmentFile`로 읽습니다. 예시는 `kss.env.example`입니다.

| 변수 | 필수 | 설명 |
| --- | --- | --- |
| `KSS_DB_PATH` | 운영에서 필수 | SQLite 파일. 운영 값 `/var/lib/kss/kss.db`. 비우면 `data/kss.db`. |
| `ADMIN_PASSWORD` | 관리 기능에 필수 | 관리자·입찰 화면 비밀번호. 비어 있으면 해당 API가 503입니다. |
| `G2B_SERVICE_KEY` | 수집에 필수 | 공공데이터포털 인증키. **조달청_나라장터 입찰공고정보서비스** 활용신청이 되어 있어야 합니다. Decoding 키를 권장합니다. `%`가 들어 있으면 이미 인코딩된 키로 보고 다시 인코딩하지 않습니다. |
| `G2B_EXTRA_KEYWORDS` | 아니오 | 기본 검색어(콩나물, 숙주, 나물)에 더할 단어. 쉼표 구분. 예: `식자재,농산물,학교급식,군납`. 관리자 화면에서 저장한 추가 검색어와 합칩니다. |
| `G2B_LOOKBACK_DAYS` | 아니오 | 오늘을 포함한 조회 일수. 기본 7, 범위 1–31. |
| `G2B_API_BASE` | 아니오 | 기본 `https://apis.data.go.kr/1230000/ad/BidPublicInfoService02` |
| `G2B_CATEGORIES` | 아니오 | 기본 `thng,servc` (물품, 용역). `etc`는 기타 공고. |
| `G2B_TIMEOUT_SEC` | 아니오 | HTTP 제한 시간(초). 기본 20. |
| `AI_API_KEY` | 아니오 | 아래 AI 절. 비우면 AI를 호출하지 않습니다. |
| `AI_BASE_URL` | 아니오 | 기본 `https://api.openai.com/v1` |
| `AI_MODEL` | 아니오 | 기본 `gpt-4o-mini` |

## AI (선택)

제공자는 **OpenAI Chat Completions 호환 API**입니다. 기본은 OpenAI의 `gpt-4o-mini`이고, 같은 규격이면 `AI_BASE_URL`과 `AI_MODEL`만 바꾸면 됩니다. `AI_BASE_URL`은 `/chat/completions`를 붙이기 전의 루트(`/v1`)입니다.

`AI_API_KEY`가 있으면:

- 상담원 아삭이가 상품 안내, 장바구니 담기, 이 브라우저의 주문 조회, 문의 접수를 합니다.
- 입찰 화면에 공고문을 붙여 넣으면 JSON으로 항목을 뽑아 저장합니다.
- 관리자의 "AI로 오늘 문의·주문 정리"가 동작합니다. 이 버튼은 주문 이름·품목·금액·상태와 문의 내용·연락처를 해당 API로 보냅니다. 비밀번호와 나라장터 키는 보내지 않습니다.

키가 없으면:

- 상담 메시지는 관리자 문의로 저장되고, 접수번호를 보여 줍니다.
- 입찰은 공고명·기관·마감 등을 적는 직접 입력 폼만 사용합니다. 붙여넣기 AI 버튼은 숨깁니다.

직접 입력 폼은 키가 있을 때도 남아 있습니다.

## 입찰 자동 수집

`python -m app.collect`가 공공데이터포털의 **조달청_나라장터 입찰공고정보서비스**(2026-11-10 개정, 조회 기간 최대 7일)를 호출합니다.

- 물품: `getBidPblancListInfoThngPPSSrch02`
- 용역: `getBidPblancListInfoServcPPSSrch02`
- 파라미터: `serviceKey`, `pageNo`, `numOfRows`, `type=json`, `inqryDiv=1`(공고게시일시), `inqryBgnDt`/`inqryEndDt`(`YYYYMMDDHHMM`), `bidNtceNm`(검색어)
- 7일을 넘는 기간은 7일 이하 구간으로 나눠 호출합니다.
- 응답의 `bidNtceNo`로 중복을 제거합니다. 차수가 더 높은 쪽을 남깁니다.
- 저장 항목: 공고명, 수요기관, 공고기관, 마감일, 추정가격(없으면 배정예산), 지역(`prtcptLmtRgnNm`), 공고 링크, 품목·수량·납품, 업무구분, 검색어, 적합도 1–5, 상태.
- 새 공고 상태는 `검토`입니다. 이미 있는 공고는 내용만 갱신하고 상태(검토·참여·포기·낙찰·유찰)는 유지합니다. 더 낮은 차수는 건너뜁니다.
- 적합도는 제목·품목·기관에 콩나물·숙주가 있으면 높게, 학교·군·급식·식자재만 있으면 낮게 매깁니다.
- 인증 오류(키 없음, 미등록, 코드 20·30·31·32)면 그 자리에서 중단하고 종료 코드 1입니다.
- 마지막 수집 시각과 결과는 입찰 화면에 표시됩니다.

기본 검색어는 `콩나물`, `숙주`, `나물`입니다. 학교·군 식자재처럼 더 넓은 말은 `G2B_EXTRA_KEYWORDS` 또는 관리자 화면의 추가 검색어로 넣습니다. 제목·품목·기관에 그 단어가 있는 공고만 남깁니다.

## 화면

- 상품, 장바구니, 주문. 3만 원 이상 무료배송, 미만 3,000원. 가격은 서버가 다시 계산합니다.
- 내 주문: 이 브라우저에서 넣은 주문, 또는 연락처 조회.
- 관리자 `#admin`: 주문 상태, 문의.
- 입찰 `#bids`: 검색·상태 필터, 마지막 수집 시각, 직접 입력, (키가 있으면) 공고문 붙여넣기.
- 오른쪽 아래 상담 아삭이.

관리자와 입찰 API는 `ADMIN_PASSWORD`로 발급한 토큰이 있어야 합니다.

## 운영 배치

설치 위치 `/opt/kss`, 데이터 `/var/lib/kss`, 환경 파일 `/etc/kss.env`, 바인드 `127.0.0.1:8870`. nginx가 `kss.brikoai.com`에서 이 포트로 프록시합니다. 서버 시각대는 `Asia/Seoul`을 권장합니다.

```bash
sudo useradd --system --home /opt/kss --shell /usr/sbin/nologin kss || true
sudo mkdir -p /opt/kss /var/lib/kss
sudo rsync -a --exclude .venv ./ /opt/kss/
sudo python3.12 -m venv /opt/kss/.venv
sudo /opt/kss/.venv/bin/pip install -r /opt/kss/requirements.txt
sudo cp kss.env.example /etc/kss.env
sudo chown -R kss:kss /opt/kss /var/lib/kss
sudo chmod 600 /etc/kss.env
# /etc/kss.env 에 ADMIN_PASSWORD, G2B_SERVICE_KEY, KSS_DB_PATH=/var/lib/kss/kss.db 를 채웁니다.
sudo cp deploy/kss.service deploy/kss-collect.service deploy/kss-collect.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now kss.service kss-collect.timer
```

nginx 예:

```nginx
server {
    server_name kss.brikoai.com;
    location / {
        proxy_pass http://127.0.0.1:8870;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

### kss.service

```ini
[Unit]
Description=아삭농원 콩나물·숙주 (kss)
After=network.target

[Service]
Type=simple
User=kss
Group=kss
WorkingDirectory=/opt/kss
EnvironmentFile=/etc/kss.env
Environment=PYTHONUNBUFFERED=1
ExecStart=/opt/kss/.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8870
Restart=on-failure
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
```

### kss-collect.service

```ini
[Unit]
Description=아삭농원 나라장터 입찰 수집
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
User=kss
Group=kss
WorkingDirectory=/opt/kss
EnvironmentFile=/etc/kss.env
Environment=PYTHONUNBUFFERED=1
ExecStart=/opt/kss/.venv/bin/python -m app.collect
NoNewPrivileges=true
PrivateTmp=true
```

### kss-collect.timer

```ini
[Unit]
Description=아삭농원 나라장터 입찰 수집 타이머

[Timer]
OnCalendar=*-*-* 06,12,18:00:00
Persistent=true
Unit=kss-collect.service

[Install]
WantedBy=timers.target
```

같은 내용이 `deploy/`에도 있습니다. 수집만 바로 돌리려면 `systemctl start kss-collect.service`입니다.
