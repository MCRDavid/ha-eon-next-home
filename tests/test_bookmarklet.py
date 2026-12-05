"""The phone and tablet bookmarklet must match the console snippet."""
import importlib.util
from pathlib import Path
from urllib.parse import unquote

SCRIPTS = Path(__file__).parent.parent / "scripts"


def _builder():
    spec = importlib.util.spec_from_file_location("make_bookmarklet", SCRIPTS / "make_bookmarklet.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_bookmarklet_is_up_to_date() -> None:
    """Fails if get_api_key.js changed without rerunning make_bookmarklet.py."""
    builder = _builder()
    expected = builder.build(builder.SOURCE.read_text(encoding="utf-8"))
    assert builder.TARGET.read_text(encoding="utf-8").strip() == expected


def test_bookmarklet_is_one_line_javascript_url() -> None:
    """A bookmark address must be a single line starting javascript:."""
    text = (SCRIPTS / "get_api_key.bookmarklet.txt").read_text(encoding="utf-8").strip()
    assert text.startswith("javascript:")
    assert "\n" not in text and " " not in text and "#" not in text
    assert "regenerateSecretKey" in unquote(text)
