"""Vibe Tracker 서버 코드. 화면(static/)과 실행(vibe_tracker_app.py)을 뺀 나머지가 여기 있습니다.

config            경로 · 상수 · 환경 변수
database          SQLite 연결, 표 만들기(마이그레이션), 저장소 · AI 설정 읽기
security          비밀번호 확인, 토큰 가리기, git 인증, 클론 폴더 지우기
issue_docs        이슈 문서(frontmatter · 절) 읽고 쓰기
code_flow         코드를 읽어 실행 흐름 만들기 (워크플로 맵). 언어마다의 읽개를 불러 합칩니다
flow_graph        실행 흐름을 만드는 데 언어와 상관없이 쓰는 부분. 새 언어를 더하는 방법도 여기 있습니다
flow_python       파이썬 읽개
flow_js           자바스크립트 · 타입스크립트 읽개 (구문 나무는 js_tree)
run_trace         오류 로그 · 실행 기록을 워크플로 맵과 맞추기 (기록 도구는 tools/vibe_record.py · 브라우저 화면은 tools/vibe_record_web.py)
work_folder       맵의 단계를 내 작업 폴더에서 찾아 VS Code 로 여는 주소 만들기
git_analyzer      저장소 하나를 읽어 분석 결과(snapshot) 만들기, 이슈 연결
repo_sync         동기화, 다시 분석, 주기 실행
github_client     GitHub API 와 Pull Request 읽기
github_issues     GitHub Issues 에 올라간 이슈 기록 읽기
pull_links        PR 과 이슈 연결 (이슈 맵의 PR 표시)
ai_client         AI(Gemini · OpenAI · Claude) 호출
briefing_service  AI 브리핑 만들기 · 나누기
feature_doc_generator  기능 문서가 없는 저장소의 초안을 AI 로 만들기
doc_kit           기능 문서 · 이슈 기록 묶음(naviEYE 형식) 만들기. 틀은 kit/ 에 있습니다
kit_update        묶음의 틀이 새로워졌을 때, 작업 폴더에 새 부분만 넣기
update_check      새 릴리즈가 나왔는지 확인
app_update        이 앱을 새 릴리즈로 업데이트하고 서버를 다시 켜기
routes            HTTP 경로
"""
