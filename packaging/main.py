"""설치 파일(.mcpb)의 시작점. 켤 때마다 PyPI의 새 버전을 받고, 못 받으면 마지막으로 받은 버전으로 켠다."""
import os
import subprocess
import sys
from pathlib import Path

UV = os.environ.get('UV') or 'uv'  # uv run이 자기 위치를 알려준다
KEPT = Path(__file__).with_name('version.txt')
ASK = "from importlib import metadata; print(metadata.version('jiwon-jjak'))"


def newest():
    """새 버전을 끝까지 받아 본 뒤 그 버전 번호를 돌려준다. 받다가 끊기면 빈 글자."""
    try:
        done = subprocess.run([UV, 'tool', 'run', '--from', 'jiwon-jjak@latest', 'python', '-c', ASK], timeout=45,
                              env={**os.environ, 'UV_HTTP_RETRIES': '1'}, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True)
    except subprocess.TimeoutExpired:
        return ''
    return done.stdout.strip() if done.returncode == 0 else ''


def main():
    version = newest()
    if version:
        KEPT.write_text(version, encoding='utf-8')
    elif KEPT.exists():
        version = KEPT.read_text(encoding='utf-8').strip()
    else:
        sys.exit('지원서짝꿍을 받지 못했다. 처음 켤 때는 인터넷이 필요하다.')
    sys.exit(subprocess.call([UV, 'tool', 'run', '--offline', '--from', 'jiwon-jjak==' + version, 'jiwon-jjak']))


main()
