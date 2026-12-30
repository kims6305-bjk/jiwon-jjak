# 지원서짝꿍 (jiwon-jjak)

![jiwon-jjak: Korean cover letters written only from your confirmed experience](docs/images/cover.png)

[한국어](README.md) | **English**

A free, local MCP server for Korean job applications. Say "자소서 쓰고 싶어" (I want to write a cover letter) and it asks for your criteria, finds matching openings, researches the company, then drafts and checks a cover letter **using only experience you confirmed**. It runs in Claude Desktop, Claude Code and Codex. Your files stay on your computer; there is no project-run server.

The interface and the output are in Korean.

> **If you only give an AI this link, it may build its own version instead.** Say: "This repo is a finished MCP server. Don't build anything; install it with the command in the README." Then restart the app and say "자소서 쓰고 싶어" (I want to write a cover letter).

## How it works at a glance

<img src="docs/tour-en/tour.gif" alt="Cover letters from your own experience — Asks, confirms, checks, then saves a Word file" width="960">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/tour-en/map-dark.png">
  <img src="docs/tour-en/map-light.png" alt="Cover letters from your own experience — Asks, confirms, checks, then saves a Word file">
</picture>

## Why

Left alone, an AI adds things you never did and pads the rest with stock phrases. So the order is reversed here.

1. **Ask first.** Did you do it alone or with others? What got stuck, and why did you handle it that way? Can you put the result in numbers?
2. **Use confirmed facts only.** Only experience cards you approved become material.
3. **Check with code.** It flags numbers, companies, certificates and claims such as "alone", "led" or "first" that your cards do not support.
4. **Answer first.** The opening sentence carries the answer and the result.

## When it's useful

| When | What it does | Status |
|---|---|---|
| You don't know what to write | Turns your résumé into experience cards and asks for the missing scenes | ✅ |
| Searching openings one by one is tiring | Filters 143 company career sites by role, years, region and contract type. Openings that don't state these are listed separately | ✅ |
| You're not sure how many years you have | Enter start and end months per company. Overlaps are counted once | ✅ |
| You are stuck on "why this company" | Uses only facts checked against the original page, and tests whether the fact is really a reason to apply | ✅ |
| The form has a box per employer | Creates one box per company, written as short result-first lines | ✅ |
| You already have a draft | Checks it without rewriting | ✅ |
| The posting says you must write it yourself | You choose a draft or an outline only. If the posting bans AI, it gives an outline and questions only | ✅ |
| You are applying to a small or mid-size company | Paste the posting and questions you found. Writing and checking work the same way | ✅ |
| You want it to find small and mid-size openings for you | Needs a Saramin API key. Without one, results are mostly large groups and their affiliates | ⚠️ not yet tested with a real key |

It does not submit applications or predict your chances.

A card appears in the chat at each step: criteria, experience, openings, answers and interview. You click instead of typing long replies. Apps that cannot show cards get plain text. The companies shown are fictional.

![Criteria card](docs/images/conditions.png)

![Experience review card](docs/images/experience.png)

![Job openings card](docs/images/jobs.png)

![Answer card with character counts](docs/images/answers.png)

![Interview practice card](docs/images/interview.png)

## Install

### Claude Desktop (macOS, Windows)

1. [**Download jiwon-jjak.mcpb**](https://github.com/kims6305-bjk/jiwon-jjak/releases/latest/download/jiwon-jjak.mcpb)
2. Open Settings → Desktop app → Extensions → Manage.
3. Drag the file onto that screen, or choose it under Advanced settings → Install extension.
4. Click Install, and Install again in the second dialog. API keys are optional.
5. In a new chat, say **"자소서 쓰고 싶어"**.
6. Choose **Always allow** for the tools, but keep **delete** on "Allow once".

You don't need to install Python. Claude warns that the developer is unverified, as it does for any extension outside its directory. Read the code first if you are unsure.

**Updates are automatic.** Each start checks for a new version. If you are offline or a download breaks, it starts the last version that worked. The first start needs internet. The version on the settings screen is that of the installer you first downloaded, so it does not change. The chat tells you the running version when you start, and asks you to restart the app if a newer one came out while it was open. If your installer is old, it also gives you the link to the new one, once per version. Reinstalling only updates the number on that screen; the program itself is already current.

**Windows 11:** Smart App Control blocks it. PCs with that feature on are not supported yet; please don't turn it off just for this.

### Claude Code, Codex, Antigravity, Hermes, OpenClaw

Install [uv](https://docs.astral.sh/uv/) first.

```
claude mcp add -s user jiwon-jjak -- uvx jiwon-jjak@latest
codex mcp add jiwon-jjak -- uvx jiwon-jjak@latest
agy mcp add jiwon-jjak uvx jiwon-jjak@latest
hermes mcp add jiwon-jjak -- uvx jiwon-jjak@latest
openclaw mcp add jiwon-jjak --command uvx --arg jiwon-jjak@latest
```

Use the one line for your app. Press Enter when Hermes asks whether to enable all tools. In a terminal, a messenger or the Codex desktop app it asks in text instead of showing cards. Apps on the same computer share the same saved data.

The **Antigravity app** shows the cards. Without the `agy` command, open **Plugins → Installed → MCP Servers**, click **Copy Config File Path**, and merge this into that file (`~/.gemini/config/mcp_config.json`). Then restart the app.

```json
{"mcpServers": {"jiwon-jjak": {"command": "uvx", "args": ["jiwon-jjak@latest"]}}}
```

This also checks for a new version at every start. To run offline, use `uvx --offline jiwon-jjak` instead.

To see fewer permission prompts, merge this into `~/.claude/settings.json`:

```json
{"permissions": {"allow": ["mcp__jiwon-jjak"], "ask": ["mcp__jiwon-jjak__delete"]}}
```

For Codex, add this under `[mcp_servers.jiwon-jjak]` in `~/.codex/config.toml`:

```toml
default_tools_approval_mode = "approve"

[mcp_servers.jiwon-jjak.tools.delete]
approval_mode = "prompt"
```

To start it from plain conversation, add the skill file too. Codex needs it to respond reliably.

```
mkdir -p ~/.claude/skills/jiwon-jjak ~/.agents/skills/jiwon-jjak
curl -fsSL https://raw.githubusercontent.com/kims6305-bjk/jiwon-jjak/main/src/jiwonjjak/skill/SKILL.md | tee ~/.claude/skills/jiwon-jjak/SKILL.md > ~/.agents/skills/jiwon-jjak/SKILL.md
```

Antigravity and OpenClaw read `~/.agents/skills` too. For Hermes, also put the file at `~/.hermes/skills/jiwon-jjak/SKILL.md`.

## Steps

1. **Criteria:** entry-level or experienced, role, years, region, contract type, company size, listed or not.
2. **Files (optional):** put a résumé in the `지원서짝꿍/내 파일` folder. Word, Excel, PDF and Hangul (HWP, HWPX) work.
3. **Experience cards:** say what was yours, what got stuck, what you decided, and the result in numbers if you have them. Specific answers make better letters. Then review each card and mark it right, fix it, or leave it out. Only cards you confirm are used.
4. **Pick an opening** from the list, or give the link or text of one you found.
   It compares the requirements with your experience and asks about the gaps one at a time.
5. **Paste the questions.** Copy them from the application site exactly as shown, including the length limits. Each question gets its own box with a live character count, an edit field and a copy button. It first looks up the company's core values, vision and ideal-candidate profile, and asks you to paste them if it can't find them. Each answer then ties one of them to something you did, and answers of 300 characters or more open with a one-line `[subtitle]` (say "소제목 빼줘" to remove it). After drafting, checking and scoring, a Word file is saved (see [Where files go](#where-files-go)). You submit it yourself.
6. **Career history (when needed):** say "경력기술서 써줘". It groups confirmed experience by employer and saves a Word file. Name and contact lines are left blank for you.
7. **Interview practice (when needed):** say "면접 준비 도와줘". It asks likely follow-up questions about your letter and flags numbers or roles in your answers that differ from it. It does not write answers for you.
8. **Note wins as they happen:** say "오늘 결산 하루 줄였어, 경험으로 적어줘" and it is saved as a card to confirm later.

Every step tells you where you are and what comes next, so you can ask about something else or close the app and pick up where you left off.

Say **"사용법 알려줘"** any time to see the steps and the folder your files are saved in.

## Where files go

| App | Letters, career history and interview notes |
|---|---|
| Claude Code | **The folder you started Claude Code in** |
| Claude Desktop, Codex, Antigravity, Hermes, OpenClaw | `지원서짝꿍/완성본` in your home folder |

- To save somewhere else, name an existing folder in any app, for example "D:\jobs 폴더에 저장해줘".
- You get the full path after each save. Existing files are never overwritten.
- The extra `_확인표` file lists evidence and scores. Do not submit it.
- Criteria, experience, openings and drafts stay in the `지원서짝꿍` folder, so you can continue from any folder.
- If the folder is a Git repository, take care not to commit your letters.

## Keys (optional)

| Key | Adds | Where |
|---|---|---|
| OpenDART | Financials and filings | opendart.fss.or.kr |
| Korea public data portal | Public-sector openings | data.go.kr |
| Saramin | Automatic search for small and mid-size companies (without it, paste the posting) | oapi.saramin.co.kr (approval needed) |

Get your own keys and keep them on your computer: in the Claude Desktop extension settings, or in a `키.env` file inside the `지원서짝꿍` folder. **Never type a key into the chat.**

```
OPENDART_API_KEY=
DATA_GO_KR_API_KEY=
SARAMIN_ACCESS_KEY=
```

## How openings are collected

- Only when you search, and only from your computer. Nothing collected is uploaded or shown to others.
- It stops when `robots.txt` disallows access or a site refuses. It never bypasses logins or blocks.
- Sites whose terms ban crawling (companies on Ninehire) are not read; you get the address only.
- Where a site limits AI use to references (`Content-Signal: use=reference`) or its terms restrict copying, only **the listing and link** are used. You paste the full posting yourself.
- Naver Cafe, LinkedIn, Blind, JobPlanet, Remember, and job boards such as JobKorea and Saramin are never read, so openings posted only there won't be listed. Searches for experienced roles also give you a link to Remember. If you give such a link, it asks you to paste the posting.

Terms change. Site operators who want to be removed can open an [issue](https://github.com/kims6305-bjk/jiwon-jjak/issues).

## Results so far

- **Openings:** 2,874 from 143 sites without any key, with no failed site (one run, 2026-12-25). Most are large or well-known companies.
- **Exaggeration check:** caught all 12 exaggerated test sentences and left 8 honest ones alone. The sentences were written for the test, so real letters may slip through.
- **Letters:** two fictional applicants finished six questions, and all six opened with the answer.

## Limits

- What is needed to organize files and write goes **to the AI provider you use.** ID numbers, birth dates, phone numbers, emails and account numbers are masked, but some may be missed. Home addresses and birth years are masked only when read from a file, so don't type yours into the chat or a card. Leave out confidential company figures and client names.
- The AI can add a plausible reason you never gave. **Read the result yourself.**
- Scores show what to fix. They are not your chance of passing.
- This is a personal project, not affiliated with any employer, career site, Anthropic or OpenAI.

## Remove

Say "내 정보 전부 지워줘" to delete criteria, experience, openings, drafts and the `완성본` folder. Files saved in the folder you started Claude Code in, or in a folder you named, stay until you delete them. To remove one opening, say "이 공고 지워줘". Delete the originals in `내 파일` and `키.env` yourself, then remove the extension in Claude's settings.

## Feedback

When you finish, it asks once whether anything was inconvenient. You can also say "피드백 남길래" any time. It shows you the text first, then opens a pre-filled [GitHub issue](https://github.com/kims6305-bjk/jiwon-jjak/issues) page. **Nothing is sent automatically.** You press the button yourself, and you need a GitHub account. Issues are public, so contact details and saved company names are masked. The version, app name and operating system are included.

## Development

```
uv run pytest                                             # tests (offline)
uv run python packaging/build.py                          # build the installer (needs Node.js)
uv run python tests/bundle_run.py dist/jiwon-jjak.mcpb    # test as a first install
uv run python tests/ai_run.py <new folder>                # full run with a real AI (Claude CLI, uses tokens)
```

To release, raise the version in `pyproject.toml` and publish a GitHub release. It reaches PyPI once the tests pass.

## License

[MIT](LICENSE). This product was developed with reference to Hancom's public documentation of the Hangul document file format (.hwp). The list of group affiliates comes from the Korea Fair Trade Commission's 2026 data.
