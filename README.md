<img src="assets/token-tracker.png" width="72" align="left">

# token-tracker

<br clear="left">

Claude Code, Codex, Gemini CLI의 토큰 사용량과 남은 한도를 내 PC에서 바로 보는 도구예요.
DeepSeek처럼 다른 AI를 쓴 기록이 로그에 나오면 그 AI도 자동으로 목록에 추가해 따로 집계해요.
화면 구석에 떠 있는 **한도 위젯**과 브라우저로 여는 **사용량 대시보드** 두 가지로 되어 있어요.

- 설치할 패키지 없음 (Python 표준 라이브러리만 사용)
- 사용량 기록은 내 PC에 저장돼요. 랭킹에 참가하면 닉네임, 요금제 이름, 기간별 금액과 토큰 합계만 공유 서버로 보냅니다.
- Windows와 macOS에서 돌아가요. Mac은 [Releases](https://github.com/hihikkul/token-tracker/releases/latest)의 DMG로 설치해요.

## 설치

1. **Python 3.10 이상**이 필요해요. 없으면 [python.org](https://www.python.org/downloads/)에서 설치하고, 설치 화면에서 *Add python.exe to PATH*를 체크하세요. (Anaconda도 됩니다)
2. 이 페이지 위쪽 초록색 **Code → Download ZIP**으로 받아서 원하는 폴더에 압축을 풀어요.
   git을 쓴다면 `git clone https://github.com/hihikkul/token-tracker.git`
3. 폴더 안의 **`install.bat`** 을 한 번 더블클릭해요. 바탕화면과 시작 메뉴에 **token-tracker** 아이콘이 생겨요.
4. 이제부터는 바탕화면의 **token-tracker** 아이콘을 누르면 실행돼요.
   - 화면 구석에 한도 위젯이 뜨고, 이미 켜져 있을 때 누르면 대시보드가 열려요.
   - 처음 켤 때는 기존 로그를 한 번 쭉 읽느라 몇 초에서 1분쯤 걸려요.
5. (선택) PC를 켤 때마다 자동으로 띄우고 싶으면 `install.bat` 대신 **`install_startup.bat`** 을 실행해요. 아이콘을 전부 지우려면 `uninstall.bat`.

`TokenTracker.exe`는 같은 폴더의 Python 앱을 켜 주기만 하는 작은 실행 파일이에요. 작업 표시줄에 고정하거나 더블클릭해도 항상 최신 버전이 켜져요 (소스: `launcher/`).

압축을 푼 폴더는 지우거나 옮기지 마세요. 아이콘이 그 폴더를 가리켜요. 옮겼다면 `install.bat`을 다시 실행하면 돼요.

**업데이트는 자동이에요.** 위젯이 켜져 있으면 시작 직후와 1시간마다 GitHub에 새 버전이 있는지 보고, 있으면 받아서 스스로 다시 켜져요. 수동 확인은 대시보드의 **업데이트 확인** 또는 위젯 우클릭의 **Check for Updates**를 누르세요. 모은 기록과 설정은 `%LOCALAPPDATA%\TokenTracker`에 따로 있어서 그대로 남아요. 끄려면 설정에 `"auto_update": false` (git clone으로 받았다면 자동 업데이트 대신 `git pull`).

## macOS

1. [Releases](https://github.com/hihikkul/token-tracker/releases/latest)에서 내 Mac에 맞는 DMG를 받아요 (M1 이후 = `arm64`, Intel = `x86_64`).
2. 열어서 **Token Tracker**를 Applications로 끌어다 놓고 실행해요.
3. 서명하지 않은 앱이라 처음엔 "확인되지 않은 개발자" 경고가 떠요. **시스템 설정 → 개인정보 보호 및 보안 → 그래도 열기**를 누르면 돼요.
4. Claude Code 로그인 정보는 키체인에 있어서, 처음에 키체인 접근을 물어보면 **허용**을 눌러 주세요 (한도 조회용이고, 로그인이 만료되면 Claude Code처럼 갱신해서 같은 자리에 저장해요).

기존 사용자는 자동 업데이트 기능이 들어간 버전까지 **DMG를 한 번 직접 설치**해야 해요. 그다음부터는 앱과 설치 폴더에 쓰기 권한이 있으면(예: 관리자 계정의 `/Applications`) 위젯이 새 버전을 받아 설치하고 다시 열어요. 자동 업데이트를 꺼 두면 **Check for Updates**로 직접 시작할 수 있어요.

앱이 직접 받는 DMG에는 브라우저의 다운로드 표시가 붙지 않아 "확인되지 않은 개발자" 경고는 다시 뜨지 않을 것으로 예상해요. 다만 macOS 13 이상에서는 **앱 관리(App Management)** 권한을 요청할 수 있고, 모든 버전에서 확인한 것은 아니에요.

업데이트는 GitHub 릴리스만 신뢰해요. 받은 파일의 SHA-256 값을 같은 릴리스에 올라온 `SHA256SUMS`와 비교하므로 별도의 서명 검증은 아니에요. 앱의 번들 ID와 버전까지 확인한 뒤에만 교체해요. 쓰기 권한이 없거나 확인에 실패하면 기존 앱을 유지하고 위젯 우클릭 메뉴에 **Download vX**를 표시해요. 기록과 설정은 앱 밖의 `~/Library/Application Support/TokenTracker`에 그대로 남아요.

### 메뉴 바

Mac에서는 화면 위 메뉴 바에 앱별 링과 남은 %가 떠요. 10% 이하로 남으면 빨간색이 돼요. 누르면 5시간·주간 한도와 초기화까지 남은 시간이 나오고, 대시보드·새로고침·설정·종료도 여기에 있어요. 떠 있는 위젯은 기본으로 숨겨요. 대시보드 **설정 → Mac에서 표시할 곳**에서 메뉴 바, 떠 있는 위젯, 둘 다 중에 고를 수 있고 바로 바뀌어요.

메뉴 바가 꽉 차거나 노치에 가려 안 보이면 Dock의 Token Tracker 아이콘을 눌러 대시보드를 여세요. 소스로 직접 실행할 때는 `pip install pyobjc-framework-Cocoa`가 필요하고, 없으면 떠 있는 위젯이 떠요.

## 위젯 (Usage Limits)

- 화면 구석에 납작한 막대로 떠요. 각 도구에서 **가장 많이 소진된 한도**의 남은 양을 표시해요. 주간 한도가 소진되면 5시간 한도가 남아 있어도 0%로 보여요.
- 게이지 색: 넉넉할 땐 도구 색(Claude 주황, Codex 파랑), 절반 넘게 쓰면 노랑 → 주황(75%) → 빨강(90%)
- 마우스를 올리면 5h / Weekly 등 모든 한도와 리셋까지 남은 시간이 보여요
- Antigravity·Gemini CLI의 모델별 한도는 설명창에서 가장 적게 남은 한도 한 줄로 요약해요. 전체 모델 목록은 설명창의 대시보드 링크로 확인하세요.
- 드래그로 이동 · 더블클릭으로 대시보드 · 우클릭 메뉴 (Open Dashboard, Refresh Now, Minimize to Taskbar, Always on Top, Quit)
- **작업 표시줄에도 떠요.** 각 AI의 가장 빠듯한 한도를 반영한 뒤, 남은 비율이 가장 높은 AI를 아이콘에 표시해요. 모두 소진되면 0%로 표시합니다. 업데이트하면 기존 바탕화면·시작 메뉴 아이콘도 갱신해요.
- 막대에는 Claude, Codex, Antigravity처럼 짧은 앱 이름만 표시합니다. 주간·모델별 상세 한도는 설명창에서 확인하세요.
- 기존 글꼴 설정을 유지해요 (Calibri를 지정했다면 Calibri). 위젯·우클릭 메뉴·설명창은 영어, 대시보드는 한국어예요.
- 연결되지 않은 앱은 위젯·한도 카드에서 숨겨요. 설명창은 위·아래 공간에 맞춰 뜨고, 너무 긴 내용은 스크롤할 수 있어요.
- Claude 한도는 5분마다 Anthropic에 직접 조회하고, Codex 한도는 Codex가 마지막 응답 때 로그에 남긴 값이에요 (Codex를 쓰지 않는 동안은 갱신되지 않음).

## 대시보드

위젯의 ▤ 버튼, 또는 `python app.py --dashboard`. 주소는 http://127.0.0.1:8765/ 이고 내 PC에서만 열려요.

- 맨 위에 위젯과 같은 남은 한도 카드
- 총 사용 토큰, 최근 30일 토큰, 최근 30일 API 환산 비용
- 요일과 시간대별 사용량, 일별 모델별 토큰
- 입력·출력·캐시 비율, 캐시 적중률, 캐시로 아낀 비용
- 누적 비용(직전 같은 기간과 비교), 월별, 프로젝트, 모델
- **최근 세션**에서 세션별 토큰, API 환산 비용, 캐시율과 초당 출력 토큰(Tok/s)을 봐요. 필터는 표시할 세션만 고르고 수치는 세션 전체를 집계해요.
- Codex 속도에는 명령 실행과 대기 시간도 들어가요. Claude Code는 요청별 추정치라서 둘을 직접 비교할 수 없어요.
- **수집할 앱 선택**에서 Claude Code, Codex, ChatGPT, Gemini CLI, Antigravity, Gemini 웹, 그리고 자동으로 감지된 AI를 따로 선택해요. 선택은 위젯·대시보드·쌀먹 비율·랭킹에 함께 적용돼요. 기록 수집은 계속되므로 다시 켜면 그동안의 기록도 보여요.
- **새 AI 자동 감지**: 로그에 처음 보는 AI 모델이 나오면 그 제공사(DeepSeek, Qwen, Kimi, GLM, Grok, Mistral 등)를 목록에 자동으로 추가하고, 7일 동안 "새로 감지됨"으로 표시해요. 이름으로 제공사를 알 수 없으면 `org/모델` 형식의 org나 모델 이름의 첫 단어를 쓰고, 그것도 없으면 **Other models**로 모아요.
- 가격표에 없는 모델은 비용에서 빠지는 대신 "가격 미확인 모델"로 토큰 양을 따로 알려 줘요.
- 기간(7/30/90일/전체), 도구, 단위(토큰/$) 전환. 모델이나 프로젝트를 누르면 그것만 걸러 봐요.

## Codex와 ChatGPT Work 사용량

대시보드 카드에서 이 PC의 Codex·ChatGPT Work 데스크톱 토큰을 최근 7일·30일로 나눠 볼 수 있어요. Work 데스크톱 대화는 이미 Codex에 집계되고 있었어요. 이 카드는 기존 합계·비용·랭킹을 바꾸지 않아요. 일반 ChatGPT 웹챗은 토큰 수를 알 수 없어요.

설정에서 **OpenAI가 집계한 계정 전체 사용량 보기**를 켜면 설치된 Codex가 로그인한 계정으로 6시간에 한 번 OpenAI에 물어봐요. 트래커는 로그인 정보를 읽거나 저장하지 않아요. 계정 전체에는 다른 기기나 웹에서 쓴 Work도 들어 있을 수 있어요. 날짜 기준이 달라 이 PC 기록과 더하거나 뺄 수 없고, 비용이나 랭킹에도 넣지 않아요.

## Ollama 사용량 기록

Ollama는 토큰 사용량을 로그로 남기지 않아요. 그래서 트래커가 Ollama 앞에 **중계 주소**(`http://127.0.0.1:11435`)를 열고, 이 주소로 들어온 요청을 그대로 Ollama(`11434`)에 넘기면서 응답에 담긴 토큰 수를 기록해요. 모델 답변은 바뀌지 않아요.

```
앱 ──▶ 127.0.0.1:11435 (트래커, 토큰 기록) ──▶ 127.0.0.1:11434 (Ollama)
```

### 1. 트래커에서 켜기

대시보드 **설정 → Ollama → 사용량 기록**을 체크하고 **설정 저장**을 눌러요. 상태가 **켜짐**이 되면 준비 끝이에요. 기본으로는 꺼져 있어요.

### 2. 앱의 Ollama 주소 바꾸기

Claude Code와 Codex는 각 앱의 로그에서 이미 사용량을 읽으므로 중계 주소를 쓸 필요가 없어요. 아래 앱은 Ollama 주소의 포트만 `11434` → `11435`로 바꾸면 돼요.

| 앱 | 바꾸는 곳 | 넣을 값 |
|---|---|---|
| Open WebUI | 관리자 설정 → 연결 → Ollama API | `http://127.0.0.1:11435` |
| Continue (VS Code) | `config.yaml`의 Ollama 모델 항목에 `apiBase` 추가 | `http://127.0.0.1:11435` |
| Ollama 명령어 (`ollama run`) | 실행하는 창에서만 `OLLAMA_HOST` 지정 | 아래 예시 참고 |
| Python `ollama` 패키지 | `Client(host=...)` | `http://127.0.0.1:11435` |
| OpenAI SDK·호환 앱 | `base_url` (끝에 `/v1`) | `http://127.0.0.1:11435/v1` |

예시:

```powershell
# Ollama 명령어 (PowerShell, 이 창에서만 적용)
$env:OLLAMA_HOST = "127.0.0.1:11435"; ollama run qwen2.5:3b
```

```bash
# Ollama 명령어 (macOS 터미널, 이 줄에만 적용)
OLLAMA_HOST=127.0.0.1:11435 ollama run qwen2.5:3b
```

```python
# Python
from ollama import Client
client = Client(host="http://127.0.0.1:11435")

from openai import OpenAI
client = OpenAI(base_url="http://127.0.0.1:11435/v1", api_key="ollama")
```

> `OLLAMA_HOST`는 시스템 환경 변수로 영구 설정하지 마세요. Ollama 서버도 이 값을 읽어서 `11435`에서 뜨려고 하다가 트래커와 부딪혀요. 위 예시처럼 실행하는 창에서만 지정하세요.

### 3. 기록 확인

요청을 한 번 보낸 뒤 대시보드를 보면 **Ollama** 항목에 `ollama/모델이름`으로 토큰이 쌓여요. 로컬 실행이라 비용은 **$0**으로 표시하고, 랭킹에는 넣지 않아요.

### 기록되지 않는 경우

- `11434`로 바로 보낸 요청. Ollama 데스크톱 앱 자체의 대화창도 `11434`를 직접 써서 기록되지 않아요.
- 다른 PC나 Docker 컨테이너에서 보낸 요청. 중계는 보안을 위해 이 PC의 `127.0.0.1`·`localhost` 주소로 온 요청만 받아요. 그래서 Docker의 Open WebUI처럼 `host.docker.internal`로 접속하는 앱은 연결이 거부돼요.
- 트래커가 꺼져 있을 때. 이때 `11435`로 보낸 요청은 실패하니, 트래커를 켜거나 앱 주소를 `11434`로 되돌리세요.

### 고급 설정

Ollama 서버가 다른 주소에서 실행 중이면 트래커를 시작할 때 `OLLAMA_HOST`를 설정하거나, `config.json`의 `ollama.upstream`(예: `http://127.0.0.1:11434`)을 지정하세요. 대시보드에서는 이 PC의 주소만 지정할 수 있어요. 다른 PC의 Ollama에 연결하려면 `config.json`을 직접 고치세요. `11435` 포트를 다른 프로그램이 쓰고 있으면 `config.json`의 `ollama.port`를 바꾸고 트래커를 다시 실행하세요.

## 쌀먹 비율

대시보드 위쪽 카드. 같은 토큰을 API 정가로 썼다면 냈을 금액 ÷ 그 기간만큼의 구독료예요 (오늘 / 이번 주 / 이번 달).

- 구독료는 선택한 요금제의 정가로 정해요. 자동 감지는 한도 조회에서 읽은 요금제 가격을 사용합니다. Claude Pro $20 · Max 5x $100 · Max 20x $200, ChatGPT Plus $20 · Pro 100/200/500, Google AI Pro $19.99 · Ultra 5x $99.99 · Ultra 20x $249.99를 지원합니다.
- **요금제 선택**에서 사용 중인 요금제를 드롭다운으로 고르세요. 선택이 자동 감지보다 우선하며, USD 정가로 계산합니다. 연간 옵션은 월 환산액을 사용하고 세금·할인은 반영하지 않습니다. 무료·가격 미확인 요금제는 총 비율에서 제외하고 별도로 표시해요.
- 이번 달은 달력상 이번 달 사용량 ÷ **월 구독료 전액**으로 계산해요. 오늘은 월 구독료의 1/30, 이번 주는 7/30을 사용해요. 최근 30일 차트와 별개예요.
- Gemini CLI와 Antigravity를 함께 선택해도 Gemini 구독료는 한 번만 계산해요. ChatGPT와 Codex도 웹 항목 때문에 구독료가 추가되지 않아요.
- 이전 계산 방식으로 보낸 랭킹 점수는 새 점수와 섞지 않고 업데이트 필요로 표시해요.
- DeepSeek처럼 API 키로 쓰는 종량제 AI는 구독이 아니라서 배율에 넣지 않아요. 카드 아래에 **종량제 API(API 정가 환산액, 청구액 아님)** 로 따로 보여 주고, 랭킹에도 보내지 않아요.
- 여러 Codex 계정은 계정별 사용량·구독료·배율을 각각 표시합니다. 설정에서 계정별 요금제를 선택할 수 있으며, 같은 요금제의 서로 다른 계정도 합치지 않습니다. 계정 ID가 없는 로그나 확인된 세션 중 계정 전환 기록은 **계정 미확인**으로 표시하고 합계 배율에서 제외합니다. 전체 사용량 차트에는 그대로 포함합니다.

## 쌀숭이 랭킹

대시보드 오른쪽 위 **랭킹** 버튼. 친구들과 그룹을 만들어 일일 / 주간 / 월간 쌀먹 비율을 겨뤄요. 그룹 1등이 되면 처음 들어갈 때 축하해 줘요.

- *새 그룹 만들기*로 초대 코드를 받고, 친구는 *초대 코드로 참가*.
- 서버로 가는 건 닉네임, 요금제 이름, 기간별 API 환산 금액·구독료 몫·토큰 합계(선택한 구독 앱만)뿐이에요. 대화 내용, 프로젝트, 모델별 기록, 종량제 AI 사용량은 보내지 않아요. 15분마다 갱신돼요.
- 전체 랭킹은 30일 넘게 갱신이 없으면 빠져요. 다시 참가하면 돼요.
- 공유 서버는 Cloudflare Pages + D1 (`server/`)에서 운영 중이에요. 별도 서버 설치 없이 그룹을 만들거나 초대 코드로 참가하면 됩니다.
- 서버 주소: https://token-tracker-rank.pages.dev
- 친구에게는 **초대 링크 복사**로 복사한 공개 안내 링크를 보내세요. 친구도 트래커를 설치하고 본인 PC의 **랭킹 → 초대 코드로 참가**에서 참가해요. `127.0.0.1` 대시보드 주소는 친구에게 공유할 수 없어요.
- 오래된 설정의 localhost 랭킹 주소는 공개 서버로 교정해요. 개발 목적으로 로컬 서버를 쓸 때만 `ranking.allow_local_server: true`를 지정하세요.
- 별도 서버를 직접 운영하려면 `deploy_server.bat` (Mac은 `deploy_server.command`)로 본인 Cloudflare 계정에 배포할 수 있어요. Node.js와 Cloudflare 로그인이 필요합니다. 서버 코드가 바뀐 버전으로 올릴 때는 `server` 폴더에서 `npx wrangler d1 migrations apply token-tracker-rank --remote`로 데이터베이스를 먼저 갱신한 뒤 배포하세요.

## 어디서 읽나요

| 도구 | 사용량 | 한도 |
|---|---|---|
| Claude Code | `~/.claude/projects/**/*.jsonl` | `api.anthropic.com/api/oauth/usage` (Claude Code 로그인 토큰 사용, 만료되면 갱신. Mac은 키체인 로그인을 갱신) |
| Codex | `~/.codex/sessions`, `archived_sessions` | 같은 로그의 `rate_limits` (네트워크 사용 안 함, 요금제별로 표시) |
| Gemini CLI | `~/.gemini/tmp/*/chats/*.json` | Gemini CLI 로그인 정보로 Google 모델별 잔여 한도 조회 |
| Antigravity | `~/.gemini/antigravity*`에서 토큰 수가 있는 기록만 | 실행 중인 앱의 로컬 서버에서 모델별 잔여 한도 조회 |
| ChatGPT / Gemini 웹 | 공개 토큰 기록 인터페이스 없음 | 공개 조회 인터페이스 없음: 조회 불가 안내 |
| DeepSeek | Claude Code·Codex 로그에 남은 DeepSeek 모델 기록 | 환경변수 `DEEPSEEK_API_KEY`가 있으면 `api.deepseek.com/user/balance`로 잔액 조회 (키는 이 주소에만 보내고 저장하지 않음) |
| 그 밖의 AI | Claude Code·Codex 로그에 남은 모델 이름으로 자동 감지 | 없음 (한도 카드에 표시하지 않음) |

- ClaudeRipple 같은 프록시로 Claude Code 안에서 GPT·Gemini·DeepSeek 등이 답한 대화는 로그에 남은 실제 모델 이름을 보고 나눠 세요. GPT(ChatGPT 구독)는 **Codex**, Gemini는 **Gemini**, 그 밖의 AI는 각자 이름(예: **DeepSeek**)으로 집계되고 Claude 사용량에는 들어가지 않아요. `openai/…`, `google/…`처럼 라우터·API 키로 쓴 이름은 구독이 아니라 종량제로 따로 세요.
- Claude Code를 DeepSeek 주소(`ANTHROPIC_BASE_URL`)에 연결해 `claude-…` 모델 이름 그대로 쓰면 로그에 Claude 이름이 남아요. 이때는 설정된 주소와 응답 모양을 보고 DeepSeek로 분류하고, DeepSeek 규칙대로 opus는 `deepseek-v4-pro`, 나머지는 `deepseek-flash` 가격으로 계산해요.
- Codex가 오래된 대화를 압축한 파일(`.jsonl.zst`)도 읽어요. 처음에는 양이 많아서 1분마다 조금씩, 최근 것부터 채워요. Mac 앱과 Python 3.14 이상은 바로 되고, 그보다 낮은 Python으로 실행하면 `pip install zstandard`가 필요해요.
- Codex CLI를 DeepSeek·Ollama 같은 다른 제공사에 연결해 쓴 기록도 Codex 구독이 아니라 그 AI로 집계해요.
- claude.ai 웹·앱 대화는 PC에 토큰 기록이 남지 않아서 집계되지 않아요.
- 웹 항목은 선택할 수 있지만 Codex/Gemini CLI 기록을 웹 사용량으로 대신 표시하지 않아요. Antigravity가 토큰 기록을 제공하지 않는 버전이면 한도만 표시돼요. Gemini CLI는 먼저 CLI에서 로그인하고, Antigravity는 앱을 실행해주세요.
- Claude Code는 기본 30일이 지나면 로그를 지우지만, 트래커가 한 번 읽은 기록은 `usage.db`에 계속 남아요. 켜 둘수록 기록이 길어집니다.
- 비용은 **API 정가로 환산한 추정치**예요. 구독 실제 청구액이 아닙니다 (일부 모델은 공식이 아닌 가격표 기준이라 확인을 권해요).
- 기본 가격표는 하루에 한 번 GitHub에서 갱신해요. 가격표에 없는 모델의 단가는 LiteLLM에서 찾고, 거기에도 없으면 OpenRouter에서 찾아 자동으로 적용해요. 이렇게 찾은 단가는 모델을 만든 회사의 정가가 아니라 재판매 업체나 API 중계 서비스의 가격일 수 있어요. 직접 정한 단가를 쓰려면 기록 폴더(`%LOCALAPPDATA%\TokenTracker`, Mac은 `~/Library/Application Support/TokenTracker`)의 `prices.json`에 같은 형식으로 추가하세요. 같은 모델 패턴에 직접 정한 단가가 있으면 자동으로 받은 값보다 우선하고, 앱을 업데이트해도 그대로 남아요.
- DeepSeek는 피크 시간(평일 UTC 01–04시, 06–10시, 한국 시간 10–13시, 15–19시)에 두 배 가격이라 기록 시각에 맞는 단가로 계산해요. 중국 공휴일 할인은 반영하지 않아요.

## 설정

위젯 우클릭 **Settings** 또는 대시보드의 **설정**에서 앱 선택, 요금제, 글꼴, 불투명도, 항상 위 표시, 작업 표시줄 표시, 자동 업데이트를 변경하세요. 앱 선택·요금제·글꼴·불투명도·항상 위 표시는 바로 적용되며, 작업 표시줄·자동 업데이트 변경은 앱을 다시 실행하면 적용됩니다.

고급 설정 파일은 `%LOCALAPPDATA%\TokenTracker\config.json`입니다 (처음 실행할 때 생겨요).

- `sources`: 앱별 수집·표시 선택 (대시보드에서 변경, 기본 모두 선택)
- `widget.font`, `widget.number_font`: 글꼴 (비워 두면 Segoe UI Variable)
- `widget.taskbar`: 작업 표시줄 버튼과 % 아이콘 (기본 `true`)
- Windows에서 작업 표시줄에 고정할 때는 Token Tracker 기본 아이콘과 앱 실행 명령을 사용합니다. 이전 버전에서 고정한 Python 아이콘은 고정을 해제한 뒤 다시 고정하세요.
- 고정용 바로가기는 기본 아이콘을 사용하고, 실행 중 창은 실시간 사용량 아이콘을 사용합니다.
- `extra_paths`: 기본 위치 밖의 로그 폴더 추가. 예: `"claude": ["D:/backup/.claude/projects"]`
- `port` (8765, 이미 쓰이고 있으면 다음 빈 포트. 다시 실행하면 이미 켜진 트래커의 대시보드를 열어요), `scan_interval_sec` (60), `limits_interval_sec` (300)
- 환경변수 `CLAUDE_CONFIG_DIR`, `CODEX_HOME`, `GEMINI_HOME`, `TOKENTRACKER_HOME`도 따라가요. `DEEPSEEK_API_KEY`가 있으면 DeepSeek 잔액을 보여 줘요.
- 설정 파일은 한 번에 통째로 바꿔 써서 중간에 깨지지 않아요. 손으로 고치다 형식이 깨지면 `config.json.bak`의 마지막 정상 설정을 쓰고, 깨진 파일은 `config.json.broken`으로 남겨 둬요.

## 문제가 생기면

`doctor.bat`을 실행하면 어떤 로그를 찾았는지, 몇 건 읽었는지, 한도 조회가 되는지 보여줘요.

- Claude 한도 엔드포인트는 비공식이라 바뀌면 한도 표시가 멈출 수 있어요 (사용량 집계는 계속 됨).
- Claude 한도는 Claude Code 로그인을 빌려 조회해요. 로그인은 몇 시간마다 갱신되고, 갱신 열쇠(refresh token)는 약 30일 동안 안 쓰면 끝나요. 트래커가 켜져 있는 동안 Claude Code와 같은 방식으로 계속 갱신해 두기 때문에, Claude Code CLI를 오래 안 써도 로그인이 유지돼요 (남은 기간이 7일 아래로 내려가면 미리 갱신). 갱신할 때는 Claude Code가 그사이 바꾼 내용을 지우지 않도록 파일을 다시 읽어 로그인 부분만 고쳐 써요.
- Mac은 로그인 정보가 키체인에 있어요. 트래커가 만료된 로그인을 갱신해 같은 항목에 저장하고, 다른 곳에는 따로 저장하지 않아요. `security` 도구로 안전하게 저장할 수 없을 만큼 항목이 크면 갱신하지 않으니, 그때는 Claude Code를 한 번 열어 주세요.
- PC를 30일 넘게 꺼 뒀거나 다른 곳에서 로그아웃해서 로그인이 끝나면, 위젯에 **Claude · Sign in**이 떠요. 누르면 터미널에서 `claude auth login`이 열리고, 로그인을 마치면 몇 분 안에 한도가 다시 보여요. 이 동작을 끄려면 설정에 `"refresh_claude_token": false`.

## 라이선스

MIT. 포함된 D3는 ISC 라이선스입니다.
