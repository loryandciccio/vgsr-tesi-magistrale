"""Run unittest with socket connections denied, including inherited Python children."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

GUARD = '''import socket

def forbidden(*args, **kwargs):
    raise RuntimeError("Offline test suite: network connections forbidden")
socket.socket.connect = forbidden
socket.socket.connect_ex = forbidden
socket.create_connection = forbidden
'''


def main():
    with tempfile.TemporaryDirectory(prefix='alp-offline-tests-') as directory:
        Path(directory, 'sitecustomize.py').write_text(GUARD)
        environment = dict(os.environ)
        environment['PYTHONPATH'] = directory + (os.pathsep + environment['PYTHONPATH'] if environment.get('PYTHONPATH') else '')
        return subprocess.run([sys.executable, '-m', 'unittest', 'discover', '-s', 'tests', '-v'],
                              cwd=Path(__file__).resolve().parents[1], env=environment).returncode


if __name__ == '__main__':
    raise SystemExit(main())
