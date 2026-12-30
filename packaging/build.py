"""더블클릭 설치 파일(.mcpb)을 만든다: uv run python packaging/build.py  (Node.js의 npx 필요)

설치 파일에는 시작점만 넣는다. 프로그램은 켤 때 PyPI에서 받으므로 새 버전이 저절로 적용된다.
"""
import asyncio
import json
import shutil
import subprocess
import tempfile
import tomllib
from pathlib import Path

from jiwonjjak.server import mcp

ROOT = Path(__file__).parent.parent
REPO = 'https://github.com/kims6305-bjk/jiwon-jjak'
KEYS = {
    'OPENDART_API_KEY': ('OpenDART 키(선택)', '회사 실적과 공시를 볼 때 씁니다. opendart.fss.or.kr에서 무료로 받습니다.'),
    'DATA_GO_KR_API_KEY': ('공공데이터포털 키(선택)', '공공기관과 나라일터 공고를 볼 때 씁니다. data.go.kr에서 무료로 받습니다.'),
    'SARAMIN_ACCESS_KEY': ('사람인 키(선택)', '중견·중소기업 공고를 볼 때 씁니다. oapi.saramin.co.kr에서 승인을 받아야 합니다.'),
}


def manifest(version):
    tools = asyncio.run(mcp.list_tools())
    return {
        'manifest_version': '0.4', 'name': 'jiwon-jjak', 'display_name': '지원서짝꿍', 'version': version,
        'description': '내 경험만으로 자소서를 쓰고 검사하는 취업 도우미',
        'long_description': '**설치한 뒤 한 번만:** 허용 창이 뜨면 지원서짝꿍 도구는 "항상 허용"을 누르세요. "삭제"만 "한 번 허용"으로 두는 것을 권합니다.\n\n'
                            '채팅에 "자소서 쓰고 싶어"라고 말하면 시작합니다. 이력서와 결과는 이 컴퓨터의 "지원서짝꿍" 폴더에 저장합니다. '
                            '자소서를 쓰는 데 필요한 내용은 Claude로 전송됩니다. 키는 비워 두어도 됩니다.\n\n'
                            '이 화면의 버전은 설치 파일의 버전입니다. 프로그램은 앱을 켤 때 저절로 새 버전으로 바뀌고, 실행 중인 버전은 채팅에서 시작할 때 알려 줍니다.',
        'author': {'name': 'kims6305-bjk', 'url': REPO}, 'repository': {'type': 'git', 'url': REPO}, 'license': 'MIT', 'icon': 'icon.png',
        'server': {'type': 'uv', 'entry_point': 'main.py', 'mcp_config': {
            'command': 'uv', 'args': ['run', '--directory', '${__dirname}', 'main.py'],
            'env': {k: '${user_config.%s}' % k.lower() for k in KEYS}}},
        'tools': [{'name': t.name, 'description': (t.title or t.name) + ': ' + (t.description or '').split('. ')[0].rstrip('.')} for t in tools],
        'compatibility': {'platforms': ['darwin', 'win32'], 'runtimes': {'python': '>=3.11'}},
        'user_config': {k.lower(): {'type': 'string', 'title': title, 'description': text, 'sensitive': True, 'required': False, 'default': ''}
                        for k, (title, text) in KEYS.items()},
    }


def main():
    version = tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))['project']['version']
    out = ROOT / 'dist' / 'jiwon-jjak.mcpb'
    out.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        box = Path(tmp) / 'box'
        box.mkdir()
        for name in ('LICENSE', 'packaging/icon.png', 'packaging/main.py'):
            shutil.copy(ROOT / name, box)
        (box / 'pyproject.toml').write_text('[project]\nname = "jiwon-jjak-launcher"\nversion = "{}"\nrequires-python = ">=3.11"\n'.format(version), encoding='utf-8')
        (box / 'manifest.json').write_text(json.dumps(manifest(version), ensure_ascii=False, indent=2), encoding='utf-8')
        for args in (['validate', str(box / 'manifest.json')], ['pack', str(box), str(out)]):
            subprocess.run([shutil.which('npx') or 'npx', '--yes', '@anthropic-ai/mcpb@2.1.2', *args], check=True)
    print(out)


if __name__ == '__main__':
    main()
