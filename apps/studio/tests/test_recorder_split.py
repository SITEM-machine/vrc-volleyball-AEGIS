"""利用者の AEGIS は録画係（aegis.recorder）を読み込まない（ADR 0242）。

録画係は別の配布物「AEGIS 録画係」に入れ、利用者の配布物（PyInstaller は run_studio.py から辿ったものだけ入れる）
には入れない。利用者側のどこかが aegis.recorder を import すると、録画係の部品が利用者の配布物に混ざる。
"""
import ast
import subprocess
import sys
from pathlib import Path

STUDIO = Path(__file__).resolve().parents[1]
AEGIS = STUDIO / "aegis"
# 録画係そのものと、前の入口（-m aegis.remote を録画係へ渡すだけ。アプリからは読み込まない）
ALLOWED = {AEGIS / "remote" / "__main__.py"}


def _imports_recorder(path: Path) -> bool:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    rel = path.relative_to(STUDIO).with_suffix("").parts  # ("aegis", "remote", "session")
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            if any(a.name == "aegis.recorder" or a.name.startswith("aegis.recorder.") for a in node.names):
                return True
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0:
                mod = node.module or ""
            else:
                base = list(rel[:-1])[: len(rel) - node.level]
                mod = ".".join(base + ([node.module] if node.module else []))
            names = [mod] + [f"{mod}.{a.name}" for a in node.names]
            if any(n == "aegis.recorder" or n.startswith("aegis.recorder.") for n in names):
                return True
    return False


def test_利用者側のコードは_aegis_recorderをimportしない():
    bad = [str(p.relative_to(STUDIO)) for p in AEGIS.rglob("*.py")
           if (AEGIS / "recorder") not in p.parents and p not in ALLOWED and _imports_recorder(p)]
    assert bad == []


def test_アプリの画面を読み込んでも_録画係は読み込まれない():
    code = ("import sys\n"
            "import aegis.ui.app, aegis.ui.capture, aegis.ui.tutorial\n"
            "print(sorted(m for m in sys.modules if m.startswith('aegis.recorder')))")
    out = subprocess.run([sys.executable, "-c", code], cwd=STUDIO, capture_output=True, text=True,
                         env={**__import__("os").environ, "QT_QPA_PLATFORM": "offscreen"})
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "[]"


def test_録画係の部品は_録画係の配布物にだけ入る():
    user = (STUDIO / "packaging" / "aegis.spec").read_text(encoding="utf-8")
    rec = (STUDIO / "packaging" / "recorder.spec").read_text(encoding="utf-8")
    assert '"aegis.recorder"' in user  # excludes に入れて、もし辿られても入れない
    assert '/ "recorder"' not in user and '/ "recorder"' in rec  # VRChat の画面の見本と OAuth クライアント
    assert "run_recorder.py" in rec
