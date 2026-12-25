"""Prepares the libraries on the first run, then starts the app. Uses only the standard library.

They live in the home folder because Qt cannot be loaded from very long paths.
"""
import subprocess
import sys
import venv
from pathlib import Path

HERE = Path(__file__).resolve().parent
VENV = Path.home() / ".heliumdive" / "venv"
WANTED = (HERE / "requirements.txt").read_text(encoding="utf-8")
DONE = VENV / "installed.txt"


def main() -> int:
    if sys.version_info < (3, 12):
        print("Python 3.12 이상이 필요합니다: https://www.python.org/downloads/")
        return 1
    python = VENV / "Scripts" / "python.exe"
    if not DONE.exists() or DONE.read_text(encoding="utf-8") != WANTED:
        print("필요한 라이브러리를 설치합니다. 처음 한 번만 몇 분 걸립니다.")
        if not (VENV / "Lib" / "site-packages" / "pip" / "__main__.py").exists():
            venv.create(VENV, with_pip=True, clear=True)  # also repairs an interrupted setup
        command = [python, "-m", "pip", "install", "--disable-pip-version-check", "-r"]
        if subprocess.run([*command, HERE / "requirements.txt"]).returncode:
            print("설치하지 못했습니다. 위의 오류를 확인해 주세요.")
            return 1
        DONE.write_text(WANTED, encoding="utf-8")
    if "--console" in sys.argv:
        return subprocess.run([python, "-m", "heliumdive.app"], cwd=HERE).returncode
    subprocess.Popen([VENV / "Scripts" / "pythonw.exe", "-m", "heliumdive.app"], cwd=HERE)
    return 0


if __name__ == "__main__":
    sys.exit(main())
