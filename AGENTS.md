# AI에게

이 레포는 완성된 MCP 서버다. 이용자가 "써 보고 싶다", "실행해 줘", "공고 찾아 줘"라고 하면 **코드를 참고해 새 프로그램이나 화면을 만들지 않는다.** 설치해서 쓰게 한다.

1. 쓰는 앱에 맞는 명령 하나로 설치한다. 설정을 바꾸는 일이니 이용자에게 먼저 묻는다.
   - Codex: `codex mcp add jiwon-jjak -- uvx jiwon-jjak@latest`
   - Claude Code: `claude mcp add -s user jiwon-jjak -- uvx jiwon-jjak@latest`
   - Antigravity: `agy mcp add jiwon-jjak uvx jiwon-jjak@latest`
   - Claude Desktop과 다른 앱: README.md의 설치 부분
2. Codex, Claude Code, Antigravity에는 README.md에 있는 스킬 파일도 넣는다.
3. 앱을 껐다 켜고 "자소서 쓰고 싶어"라고 말하라고 알린다. 조건, 경험, 공고, 자소서, 면접 순서로 도구가 안내한다.

코드를 고쳐 달라고 할 때만 개발한다. 시험은 `uv run pytest -q`.
