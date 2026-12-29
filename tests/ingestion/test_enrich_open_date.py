"""enrich_open_date 解析層測試。

固定來源:tests/ingestion/fixtures/live_tender_detail.html
(web.pcc.gov.tw tpam 明細頁實況快照,標案 113TFDA-A-513)。
"""
from datetime import datetime
from pathlib import Path

import pytest

pytest.importorskip("httpx")

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

from enrich_open_date import extract_open_fields, parse_detail_fields

_FIXTURE = Path(__file__).parent / "fixtures" / "live_tender_detail.html"


@pytest.fixture
def html() -> str:
    return _FIXTURE.read_text(encoding="utf-8")


def test_parse_detail_fields_reads_td_label_value_pairs(html: str):
    fields = parse_detail_fields(html)
    assert fields["標案案號"] == "113TFDA-A-513"
    assert fields["招標方式"] == "公開招標"


def test_extract_open_date_parses_roc_datetime(html: str):
    fields = extract_open_fields(html)
    # 開標時間 114/05/08 10:00 → 西元 2025-05-08 10:00
    assert fields["open_date"] == datetime(2025, 5, 8, 10, 0)
    # 截止投標 114/05/07 17:00
    assert fields["bid_deadline"] == datetime(2025, 5, 7, 17, 0)
    # 預算金額 1,437,749,369 元
    assert fields["budget"] == 1_437_749_369


def test_extract_returns_none_open_date_when_absent():
    fields = extract_open_fields("<table><tr><td>機關名稱</td><td>X署</td></tr></table>")
    assert fields["open_date"] is None


# ── Security regressions: the script's own HTTP path (CWE-918 / CWE-400) ─────
#
# src/g0vmcp/ingestion/{cf_http,fetcher}.py were hardened against host-swapping
# hrefs and unbounded response reads; scripts/enrich_open_date.py performs the
# same urllib fetches and was left behind. These tests pin the script to the
# same guarantees so the two cannot drift apart again.

import enrich_open_date as eod


class TestScriptUrlPinning:
    """`_BASE + path` must not be steerable off web.pcc.gov.tw."""

    @pytest.mark.parametrize(
        "path",
        [
            "@evil.example/x",       # userinfo -> host becomes evil.example
            "//evil.example/x",      # protocol-relative
            "/a//evil.example",      # embedded "//"
            "tpam?x=1",              # no leading slash -> glued onto the host
            "\tevil",                # stripped by urllib, glued onto the host
        ],
    )
    def test_unsafe_gate_path_is_not_followed(self, path, monkeypatch):
        """_pass_gate must refuse a remote-supplied URL that changes the host."""
        calls: list[str] = []
        monkeypatch.setattr(eod, "_raw_get", lambda url: calls.append(url) or "")
        monkeypatch.setattr(eod.time, "sleep", lambda _s: None)

        html = f'<input id="url" value="{path}"/>'
        assert eod._pass_gate(html) is False
        assert calls == [], f"followed an unsafe gate URL: {calls}"

    def test_safe_gate_path_is_followed(self, monkeypatch):
        """A plain absolute path still works — the guard must not break the flow."""
        calls: list[str] = []
        monkeypatch.setattr(eod, "_raw_get", lambda url: calls.append(url) or "")
        monkeypatch.setattr(eod.time, "sleep", lambda _s: None)

        assert eod._pass_gate('<input id="url" value="/tps/validate/check?t=abc"/>') is True
        assert calls == ["https://web.pcc.gov.tw/tps/validate/check?t=abc"]

    def test_unsafe_detail_href_is_skipped(self, monkeypatch):
        """A host-swapping tpam href must be skipped, not fetched."""
        fetched: list[str] = []
        monkeypatch.setattr(
            eod,
            "_http_post",
            lambda url, data: (
                "<table><tr>"
                "<td>JOB-1</td><td>公開招標</td>"
                '<td><a href="@evil.example/tpam/detail">link</a></td>'
                "</tr></table>"
            ),
        )
        monkeypatch.setattr(eod, "_http_get", lambda url: fetched.append(url) or "")

        assert eod.fetch_open_date("JOB-1") is None
        assert fetched == [], f"fetched an off-host detail page: {fetched}"


class TestScriptResponseCap:
    """Responses must be read with a size cap (CWE-400)."""

    class _HugeResponse:
        """Pretends to be an arbitrarily large upstream response."""

        def __init__(self) -> None:
            self.closed = False

        def read(self, amt=None):
            size = eod._read_capped_bytes.__globals__["MAX_RESPONSE_BYTES"] + 1
            return b"A" * (amt if amt is not None and 0 <= amt < size else size)

        def close(self):
            self.closed = True

    def test_oversized_response_is_aborted(self):
        resp = self._HugeResponse()
        with pytest.raises(eod._RateLimitedError, match="exceeds"):
            eod._read_capped(resp, "https://web.pcc.gov.tw/x")
        assert resp.closed, "oversized response was not closed"

    def test_normal_response_is_returned(self):
        class _Small:
            def read(self, amt=None):
                return "機關名稱".encode("utf-8")

            def close(self):
                pass

        assert eod._read_capped(_Small(), "https://web.pcc.gov.tw/x") == "機關名稱"

    def test_opener_bounds_redirect_bodies(self):
        from g0vmcp.ingestion.cf_http import _BoundedRedirectHandler

        assert any(
            isinstance(h, _BoundedRedirectHandler) for h in eod._OPENER.handlers
        ), "shared opener does not cap bodies drained while following redirects"
