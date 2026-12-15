"""python -m pytest .github/release"""
import auto_release as ar


def _pr(labels=(), body="", title="feat(x): 何か (#3)"):
    return {"title": title, "body": body, "labels": [{"name": n} for n in labels]}


def test_bump_levels():
    assert ar.bump("0.1.10", "patch") == "0.1.11"
    assert ar.bump("0.1.10", "minor") == "0.2.0"
    assert ar.bump("0.1.10", "major") == "1.0.0"


def test_shipped_paths():
    assert ar.shipped("apps/studio/aegis/ui/app.py")
    assert ar.shipped("apps/studio/aegis/assets/tutorial/a.png")
    assert ar.shipped("obs/profile.ini") and ar.shipped("vrchat/a.json")
    assert not ar.shipped("apps/studio/tests/test_x.py")
    # 録画係だけの変更は、利用者の AEGIS を出し直さない（ADR 0242）
    assert not ar.shipped("apps/studio/aegis/recorder/agent.py")
    assert not ar.shipped("apps/studio/packaging/installer-recorder.iss")
    assert ar.shipped("apps/studio/aegis/remote/relay.py")  # 利用者と共通の部分は出す
    assert not ar.shipped("apps/studio/README.md")
    assert not ar.shipped(".github/workflows/ci.yml")
    assert not ar.shipped("docs/adr/0001.md")


def test_decide_patch_by_default():
    out = ar.decide(_pr(), ["apps/studio/aegis/x.py"], "0.1.10", False, True)
    assert out["release"] == "true" and out["bump"] == "true" and out["version"] == "0.1.11"


def test_decide_skips_ci_and_docs_only():
    out = ar.decide(_pr(), [".github/workflows/ci.yml", "docs/a.md", "apps/studio/tests/t.py"], "0.1.10", False, True)
    assert out["release"] == "false"


def test_decide_label_forces_and_chooses_level():
    out = ar.decide(_pr(["release:minor"]), ["docs/a.md"], "0.1.10", False, True)
    assert out["release"] == "true" and out["version"] == "0.2.0"
    out = ar.decide(_pr(["release:major", "release:minor"]), ["apps/studio/a.py"], "0.1.10", False, True)
    assert out["version"] == "1.0.0"


def test_decide_skip_label_and_version_pr():
    assert ar.decide(_pr(["release:skip"]), ["apps/studio/a.py"], "0.1.10", False, True)["release"] == "false"
    assert ar.decide(_pr(), ["apps/studio/aegis/__init__.py"], "0.1.11", True, False)["release"] == "false"


def test_decide_releases_unreleased_version_without_bump():
    out = ar.decide(_pr(), ["apps/studio/a.py"], "0.1.11", False, False)
    assert out["release"] == "true" and out["bump"] == "false" and out["version"] == "0.1.11"


def test_notes_from_body():
    body = "## 概要\n技術的な話\n\n## 更新の案内\n<!-- 利用者向けに 1 行 -->\n\n撮影がまとめてできるようになりました\n\n## テスト\n- ok"
    assert ar.notes_from_body(body) == "撮影がまとめてできるようになりました"
    assert ar.notes_from_body("## 更新の案内\n<!-- 書かなければ自動 -->\n\n## テスト") == ""
    assert ar.notes_from_body(None) == ""


def test_pick_notes_falls_back_and_cleans():
    assert ar.pick_notes(["", "none", "feat(tutorial): チュートリアルを作り直す (#26)"]) == "チュートリアルを作り直す"
    assert ar.pick_notes(["本文の案内", "タイトル"]) == "本文の案内"
    assert len(ar.pick_notes(["あ" * 300])) == ar.MAX_NOTES


def test_main_bump(tmp_path):
    f = tmp_path / "__init__.py"
    f.write_text('"""x"""\n\n__version__ = "0.1.10"\n', encoding="utf-8")
    assert ar.main(["bump", str(f), "0.1.11"]) == 0
    assert '__version__ = "0.1.11"' in f.read_text(encoding="utf-8")
