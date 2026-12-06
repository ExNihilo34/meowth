"""The home folder template must point the .bat scripts at the code folder of this version (F1)."""

from pathlib import Path

import meowth

ROOT = Path(__file__).resolve().parents[2]


def test_home_template_current_names_this_versions_code_folder():
    text = (ROOT / "home_template" / "CURRENT").read_text(encoding="utf-8")
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    assert lines == [f"Meowth_v{meowth.__version__}"]


def test_readme_documents_the_same_code_folder_name():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert f"Meowth_v{meowth.__version__}" in readme
