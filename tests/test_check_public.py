import importlib.util
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("check_public", ROOT / "scripts" / "check_public.py")
assert _spec and _spec.loader
check_public = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_public)

# Built at runtime so this file itself never contains a literal address.
AT = "@"
EMAIL = "someone" + AT + "example.org"


def ip(*octets: int) -> str:
    return ".".join(str(o) for o in octets)


def test_scan_text_finds_email_private_ip_and_words():
    text = "\n".join(
        [
            f"contact {EMAIL}",
            f"box at {ip(10, 1, 2, 3)} and {ip(192, 168, 0, 10)} and {ip(100, 100, 1, 1)}",
            "public 8.8.8.8, loopback 127.0.0.1, version 1.2.3.4.5, bad 300.1.1.1",
            "the Secretword appears here",
        ]
    )
    found = check_public.scan_text(text, ["Secretword"])
    kinds = [(n, f.split(" ")[0]) for n, f in found]
    assert kinds == [(1, "email"), (2, "private"), (2, "private"), (2, "private"), (4, "private")]
    assert "Secretword" in found[-1][1]


def test_words_are_case_sensitive_and_comments_skipped(tmp_path):
    words_file = tmp_path / "w"
    words_file.write_text("# comment\n\nAlpha\n", encoding="utf-8")
    words = check_public.load_words(words_file)
    assert words == ["Alpha"]
    assert check_public.scan_text("alpha", words) == []
    assert check_public.scan_text("Alpha", words)


@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
def test_scan_git_repo(tmp_path):
    def git(*args):
        subprocess.run(["git", "-C", str(tmp_path), *args], check=True, capture_output=True)

    git("init", "-q")
    (tmp_path / ".gitignore").write_text("ignored.txt\n.private-words\n", encoding="utf-8")
    (tmp_path / ".private-words").write_text("Hushhush\n", encoding="utf-8")
    (tmp_path / "clean.py").write_text("print('hello')\n", encoding="utf-8")
    (tmp_path / "tracked.md").write_text("Hushhush was here\n", encoding="utf-8")
    git("add", "tracked.md")
    (tmp_path / "new_untracked.txt").write_text(f"mail {EMAIL}\n", encoding="utf-8")
    (tmp_path / "ignored.txt").write_text(ip(10, 0, 0, 1) + "\n", encoding="utf-8")
    (tmp_path / "blob.bin").write_bytes(b"\0\x01 " + ip(10, 0, 0, 1).encode())
    (tmp_path / "Hushhush-notes.txt").write_text("fine\n", encoding="utf-8")

    words = check_public.load_words(tmp_path / ".private-words")
    problems = check_public.scan(tmp_path, words)
    joined = "\n".join(problems)
    assert "tracked.md:1: private word" in joined
    assert "new_untracked.txt:1: email" in joined
    assert "Hushhush-notes.txt: in file name" in joined
    assert "ignored.txt" not in joined and "blob.bin" not in joined and "clean.py" not in joined
    assert check_public.main(["--root", str(tmp_path)]) == 1

    for f in ("tracked.md", "new_untracked.txt", "Hushhush-notes.txt"):
        (tmp_path / f).unlink()
    git("rm", "-q", "--cached", "tracked.md")
    assert check_public.main(["--root", str(tmp_path)]) == 0


@pytest.mark.skipif(not (ROOT / ".git").exists(), reason="not a git checkout")
def test_this_repo_is_clean():
    words = check_public.load_words(ROOT / check_public.WORDS_FILE)
    assert check_public.scan(ROOT, words) == []
