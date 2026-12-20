"""Offline unit tests for khepri.core.text_cleaner (marker-pdf and network are mocked)."""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest

from khepri.core import text_cleaner as tc

MARKDOWN = "# Title\n\nIntro paragraph.\n\n## Methods\n\nWe did things.\n\n## References\n\n1. Ref one.\n2. Ref two.\n"


@pytest.fixture
def no_marker(monkeypatch):
    """Make `import marker` fail even if marker-pdf happens to be installed."""
    monkeypatch.setitem(sys.modules, "marker", None)


@pytest.fixture
def fake_marker(monkeypatch):
    """Pretend marker-pdf is installed and stub the conversion."""
    monkeypatch.setitem(sys.modules, "marker", type(sys)("marker"))
    calls: list[tuple[str, bool]] = []

    def fake_convert(filepath, disable_ocr=True):
        calls.append((str(filepath), disable_ocr))
        assert Path(filepath).is_file()
        return MARKDOWN

    monkeypatch.setattr(tc, "_convert", fake_convert)
    return calls


def test_module_imports_without_marker(no_marker):
    importlib.reload(tc)
    assert callable(tc.convert_pdf)


def test_split_refs_splits_on_reference_heading():
    out = tc._split_refs(MARKDOWN)
    assert out["full"] == MARKDOWN
    assert out["body"].endswith("We did things.")
    assert "Ref one" not in out["body"]
    assert out["references"].startswith("## References")
    assert "2. Ref two." in out["references"]


@pytest.mark.parametrize("heading", ["# Bibliography", "#### works cited", "### REFERENCES  "])
def test_split_refs_heading_variants(heading):
    out = tc._split_refs(f"Body text.\n\n{heading}\n\nA ref.")
    assert out["body"] == "Body text."
    assert out["references"].endswith("A ref.")


def test_split_refs_without_references_section():
    out = tc._split_refs("  Only body. References are mentioned inline.  \n")
    assert out == {
        "body": "Only body. References are mentioned inline.",
        "references": "",
        "full": "  Only body. References are mentioned inline.  \n",
    }


def test_convert_pdf_without_marker_raises_clear_error(no_marker, tmp_path):
    pdf = tmp_path / "a.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    with pytest.raises(tc.MarkerNotInstalledError) as exc:
        tc.convert_pdf(pdf)
    assert "uv sync --extra ocr" in str(exc.value)
    assert isinstance(exc.value, ImportError)


def test_convert_pdf_uses_marker_and_splits(fake_marker, tmp_path):
    pdf = tmp_path / "a.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    out = tc.convert_pdf(pdf)
    assert fake_marker == [(str(pdf), True)]
    assert out["references"].startswith("## References")
    tc.convert_pdf(pdf, disable_ocr=False)
    assert fake_marker[-1] == (str(pdf), False)


def test_convert_pmc_fetches_html_and_cleans_temp_file(fake_marker, monkeypatch):
    seen = {}

    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return b"<html><body>PMC article</body></html>"

    def fake_urlopen(url, timeout=30):
        seen["url"] = url
        return _Resp()

    monkeypatch.setattr(tc.urllib.request, "urlopen", fake_urlopen)
    out = tc.convert_pmc(" pmc9629420 ")
    assert seen["url"] == tc._PMC_URL.format(pmcid="PMC9629420")
    tmp_html, disable_ocr = fake_marker[0]
    assert tmp_html.endswith(".html")
    assert disable_ocr is False
    assert not Path(tmp_html).exists()
    assert "We did things." in out["body"]


def test_main_writes_outputs(fake_marker, tmp_path, capsys):
    pdf = tmp_path / "a.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    body_out = tmp_path / "body.md"
    refs_out = tmp_path / "refs.txt"
    rc = tc.main(["--input", str(pdf), "--output", str(body_out), "--refs-output", str(refs_out), "--body-only"])
    assert rc == 0
    assert body_out.read_text(encoding="utf-8").endswith("We did things.")
    assert refs_out.read_text(encoding="utf-8").startswith("## References")
    assert fake_marker[-1][1] is True  # OCR disabled by default

    assert tc.main(["--input", str(pdf), "--ocr"]) == 0
    assert fake_marker[-1][1] is False
    assert "## References" in capsys.readouterr().out


def test_main_without_marker_returns_1_with_install_hint(no_marker, tmp_path, capsys):
    pdf = tmp_path / "a.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    assert tc.main(["--input", str(pdf)]) == 1
    assert "uv sync --extra ocr" in capsys.readouterr().err


def test_main_requires_a_source():
    with pytest.raises(SystemExit):
        tc.main([])
