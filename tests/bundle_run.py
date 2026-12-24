"""설치 파일(.mcpb)을 풀어 앱이 띄우는 방식 그대로 실행하고 처음부터 끝까지 가 본다.
실행: uv run python tests/bundle_run.py dist/jiwon-jjak.mcpb [빈 폴더]   (uv 저장소를 비워 처음 설치하는 상태로 잰다. 인터넷 필요)
PyPI에 올리기 전에는 UV_INDEX에 시험용 저장소 주소를 넣는다.
"""
import asyncio
import json
import os
import sys
import tempfile
import time
import zipfile
from pathlib import Path

from mcp import Client
from mcp.client.stdio import StdioServerParameters

sys.path.insert(0, str(Path(__file__).parent))
import test_flow  # noqa: E402

base = Path(sys.argv[2] if len(sys.argv) > 2 else tempfile.mkdtemp()) / '홍길동 폴더'  # 한글 사용자 이름과 띄어쓰기
box = base / '확장'
zipfile.ZipFile(sys.argv[1]).extractall(box)
config = json.loads((box / 'manifest.json').read_text(encoding='utf-8'))['server']['mcp_config']
START = 0.0


def server(home):
    env = {**config['env'], 'JIWONJJAK_HOME': str(home), 'JIWONJJAK_NO_OPEN': '1', 'UV_CACHE_DIR': str(base / 'uv 저장소'), 'UV_PYTHON_INSTALL_DIR': str(base / '파이썬')}
    env.update({k: os.environ[k] for k in ('UV_INDEX', 'UV_OFFLINE') if k in os.environ})
    # 앱은 기본 환경변수만 넘긴다. 개발용 변수가 새어 들어가면 시험이 거짓으로 통과한다
    return StdioServerParameters(command=config['command'], args=[a.replace('${__dirname}', str(box)) for a in config['args']],
                                 env=env, encoding='utf-8')


async def live(home):
    began = time.time()
    async with Client(server(home)) as c:
        print('처음 켜기 {:.1f}초'.format(time.time() - began))
        shown = {t.name for t in (await c.list_tools()).tools}
        assert shown == {t['name'] for t in json.loads((box / 'manifest.json').read_text(encoding='utf-8'))['tools']}
        await test_flow.call(c, 'set_conditions', conditions={'kind': '경력', 'role': '회계', 'total_years': 5, 'role_years': 5, 'regions': ['서울', '경기']})
        began = time.time()
        text = await test_flow.call(c, 'search_jobs', keywords=['회계', '결산'])
        print('실제 공고 찾기 {:.1f}초\n{}'.format(time.time() - began, '\n'.join(text.splitlines()[1:6])))
    began = time.time()
    async with Client(server(home)) as c:
        await test_flow.call(c, 'start')
        print('다시 켜기 {:.1f}초'.format(time.time() - began))


asyncio.run(live(base / '지원서짝꿍'))
test_flow.server = server
flow = base / '흐름'
flow.mkdir()
test_flow.test_whole_flow(flow)
print('설치 파일 시험 통과', sys.platform)
