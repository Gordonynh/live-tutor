"""``tutor-prep`` end to end (§9.4): ReplayModel, silent TTS, whatever toolchain is installed."""

from contracts import Lesson

from tutor.prep.cli import main


def test_p01_is_prepared_from_the_problem_file(root, tmp_path, capsys):
    code = main([str(root / "fixtures/problems/p01_pyramid_dihedral.md"), "--tts", "silent", "--data", str(tmp_path)])
    out = capsys.readouterr().out
    assert code == 0, out
    assert out.splitlines()[:5] == [f"status   {s}" for s in ("ocr", "model", "script", "tts", "ready")]
    assert "fact     F.phi = 2*pi/3（120°）" in out and "proof    F.c1 proved" in out
    folder = tmp_path / "lessons" / "p01"
    lesson = Lesson.model_validate_json((folder / "lesson.json").read_text(encoding="utf-8"))
    assert lesson.id == "p01" and len([qa for qa in lesson.qas if not qa.id.startswith("_")]) >= 4
    assert any(qa.id == "_fallback" and qa.utts for qa in lesson.qas)
    assert "一百二十度" in lesson.stanzas[-1].utts[-1].say
    assert (folder / "script.bs").read_text(encoding="utf-8") == (root / "fixtures/scripts/p01.bs").read_text(encoding="utf-8")


def test_fixture_id_and_custom_lesson_id(tmp_path, capsys):
    assert main(["p02", "--id", "demo", "--tts", "silent", "--data", str(tmp_path)]) == 0
    assert "fact     F.sintheta = sqrt(6)/3" in capsys.readouterr().out
    assert (tmp_path / "lessons" / "demo" / "lesson.json").is_file()


def test_unknown_problem_is_model_not_configured(root, tmp_path, capsys):
    assert main([str(root / "fixtures/problems/p05_bio_pedigree.md"), "--tts", "silent", "--data", str(tmp_path)]) == 1
    assert "model_not_configured" in capsys.readouterr().err
    mine = tmp_path / "mine.txt"
    mine.write_text("已知数列 {an} 满足 a1=1，an+1=2an+1，求通项公式。", encoding="utf-8")
    assert main([str(mine), "--tts", "silent", "--data", str(tmp_path)]) == 1
    assert "model_not_configured" in capsys.readouterr().err
    assert not (tmp_path / "lessons" / "mine" / "lesson.json").exists()


def test_bad_usage(tmp_path, capsys):
    assert main(["no-such-problem", "--data", str(tmp_path)]) == 2
    assert "no such problem" in capsys.readouterr().err
