"""Adapter HTTP provati contro un SERVER FINTO locale (127.0.0.1): verificano parsing, errori e riservatezza della chiave.
Non provano i provider reali."""
import pytest

from helpers import FakeServer, make_app, mock_only_cfg, tone
from universityagent.providers.base import NetworkBlocked, ProviderError, QuotaExhausted
from universityagent.providers.http import OpenAICompatChat, OpenAICompatStt

VERBOSE = {"text": "hello world", "language": "en", "duration": 5.0,
           "segments": [{"start": 0.0, "end": 2.0, "text": " hello"}, {"start": 2.0, "end": 5.0, "text": " world"}]}


def test_stt_parses_verbose_json_and_sends_expected_fields(tmp_path):
    srv = FakeServer(200, VERBOSE)
    try:
        res = OpenAICompatStt(srv.url, "whisper-large-v3").transcribe(str(tone(tmp_path / "a.wav", 5)), language="en")
        assert [s.text for s in res.segments] == ["hello", "world"] and res.duration_s == 5.0
        req = srv.requests[0]
        assert req["path"].endswith("/audio/transcriptions") and req["auth"] is None       # accesso anonimo: nessuna chiave
        assert b"verbose_json" in req["body"] and b"whisper-large-v3" in req["body"]
    finally:
        srv.close()


def test_block_page_is_recognised_and_never_retried():
    page = "<html><title>Tenaris Secure Web Gateway</title>URLBlocked</html>"
    srv = FakeServer(403, page, "text/html")
    try:
        with pytest.raises(NetworkBlocked):
            OpenAICompatChat(srv.url, "m", lambda: "k").chat([{"role": "user", "content": "x"}])
    finally:
        srv.close()


def test_rate_limit_quota_payment_and_server_errors():
    for status, body, exc, retryable in [(429, "slow down", ProviderError, True), (402, "pay", ProviderError, False),
                                         (500, "boom", ProviderError, True),
                                         (400, "error 4006: daily free allocation exceeded", QuotaExhausted, False)]:
        srv = FakeServer(status, body, "text/plain", {"retry-after": "7"} if status == 429 else None)
        try:
            with pytest.raises(exc) as e:
                OpenAICompatChat(srv.url, "m", lambda: "k").chat([{"role": "user", "content": "x"}])
            assert e.value.retryable is retryable
            if status == 429:
                assert e.value.retry_after == 7.0
        finally:
            srv.close()


def test_chat_response_and_vision_guard():
    srv = FakeServer(200, {"choices": [{"message": {"content": "{\"ok\": 1}"}}], "usage": {"prompt_tokens": 11, "completion_tokens": 3}})
    try:
        r = OpenAICompatChat(srv.url, "m", lambda: "k").chat([{"role": "user", "content": "x"}])
        assert r.text == '{"ok": 1}' and (r.in_tokens, r.out_tokens) == (11, 3)
        with pytest.raises(ProviderError):                                        # immagini a un modello senza visione
            OpenAICompatChat(srv.url, "m", lambda: "k").chat([{"role": "user", "content": "x"}], images=[b"\xff"])
    finally:
        srv.close()


def test_http_200_without_text_is_invalid_output_not_a_network_error():
    """Risposta 200 con testo vuoto (il ragionamento ha esaurito max_tokens): classe 'invalid_output', mai 'network'/'quota'."""
    srv = FakeServer(200, {"choices": [{"message": {"content": "", "reasoning_content": "thinking " * 50}, "finish_reason": "length"}],
                           "usage": {"prompt_tokens": 40, "completion_tokens": 3000}})
    try:
        chat = OpenAICompatChat(srv.url, "m", lambda: "k")
        with pytest.raises(ProviderError) as e:
            chat.chat([{"role": "user", "content": "x"}])
        assert e.value.error_class == "invalid_output" and e.value.http_status == 200
        assert "finish_reason=length" in str(e.value) and chat.last["usage"]["completion_tokens"] == 3000    # i token restano misurati
    finally:
        srv.close()


def test_api_key_never_reaches_logs_or_database(tmp_path):
    secret = "SUPER-SECRET-KEY-123"
    srv = FakeServer(401, f"invalid key {secret}", "text/plain")
    try:
        cfg = mock_only_cfg()
        cfg["providers"]["mock"]["credential"] = "x"
        app, _ = make_app(tmp_path, cfg=cfg, secrets=lambda n: secret,
                          overrides={("mock", "mock-chat"): OpenAICompatChat(srv.url, "m", lambda: secret)})
        app.settings.allow_mock = True
        with pytest.raises(ProviderError):
            app.gateway.chat("notes", [{"role": "user", "content": "x"}], session_id=None)
        dump = " ".join(str(dict(r)) for t in ("provider_calls", "events", "tasks") for r in app.db.query(f"SELECT * FROM {t}"))
        assert secret not in dump
    finally:
        srv.close()


def test_key_echoed_by_provider_is_redacted_everywhere(tmp_path, monkeypatch):
    """Un provider che ripete la chiave nel messaggio d'errore (400) non deve farla arrivare a DB, eventi o task."""
    from universityagent import secrets_store
    account, token = "0123456789abcdef0123456789abcdef", "cfut_FAKE_TOKEN_abcdefghijklmnop"
    monkeypatch.setenv("UA_SECRET_CLOUDFLARE", f"{account}:{token}")
    secrets_store._cache["at"] = 0.0
    srv = FakeServer(400, f"bad request for account {account} with token {token}", "text/plain")
    try:
        cfg = mock_only_cfg()
        cfg["providers"]["mock"]["credential"] = "cloudflare"
        app, _ = make_app(tmp_path, cfg=cfg, secrets=secrets_store.get_secret,
                          overrides={("mock", "mock-chat"): OpenAICompatChat(srv.url, "m", lambda: token)})
        app.settings.allow_mock = True
        with pytest.raises(ProviderError) as e:
            app.gateway.chat("notes", [{"role": "user", "content": "x"}], session_id=None)
        assert token not in str(e.value) and account not in str(e.value) and "***" in str(e.value)
        tid = app.queue.enqueue("notes", None, {})
        app.queue.fail(tid, str(e.value) + " " + token)
        app.db.event(None, "warn", f"echo {token}")
        raw = b"".join(p.read_bytes() for p in tmp_path.rglob("*") if p.is_file())
        assert token.encode() not in raw and account.encode() not in raw
    finally:
        srv.close()
        secrets_store._cache["at"] = 0.0


def test_gemini_word_timestamps_become_ordered_segments():
    from universityagent.providers.http import words_to_segments
    words = [{"word": w, "startOffset": f"{i * 0.4:.1f}s", "endOffset": f"{i * 0.4 + 0.3:.1f}s"}
             for i, w in enumerate("Good afternoon. Today we look at a block.".split())]
    words.append({"word": "Next", "startOffset": "9.0s", "endOffset": "9.3s"})       # pausa > 1 s: nuovo segmento
    segs = words_to_segments(words)
    assert [s.text for s in segs] == ["Good afternoon.", "Today we look at a block.", "Next"]
    assert segs[0].start == 0.0 and segs[1].start == 0.8 and segs[2].start == 9.0
    assert all(segs[i].start <= segs[i + 1].start for i in range(len(segs) - 1))


def test_model_markdown_is_normalised_for_katex_and_duplicate_heading_removed():
    """Casi visti nei test reali: gpt-oss-20b usa \\( \\) e \\[ \\]; Gemma e Llama ripetono il titolo nel blocco."""
    from universityagent.notes import clean_markdown
    md = "# Inclined Plane\nMass \\(m\\) and\n\\[a = g(\\sin\\theta - \\mu\\cos\\theta)\\]"
    out = clean_markdown(md, "Inclined plane")
    assert out == "Mass $m$ and\n$$a = g(\\sin\\theta - \\mu\\cos\\theta)$$"
    assert clean_markdown("## Other title\ntext", "Inclined plane").startswith("## Other title")


def test_credential_format_validation_never_echoes_value():
    from universityagent.secrets_store import validate
    assert validate("cloudflare", "cfut_only_the_token_without_account_id") is not None
    assert "cfut_only" not in validate("cloudflare", "cfut_only_the_token_without_account_id")
    assert validate("cloudflare", "0123456789abcdef0123456789abcdef:cfut_abcdefghijklmnopqrstuv") is None
    assert validate("gemini", "short") is not None and validate("gemini", "AQ.abcdefghijklmnopqrstuvwxyz") is None


def test_inline_think_blocks_are_removed_from_the_answer_but_counted_as_reasoning():
    """Visto dal vivo (MiniMax M2.7 su BlazeAPI, 2026-12-05): il ragionamento arriva dentro il contenuto, tra <think> e </think>."""
    body = {"choices": [{"message": {"content": "<think>We need to answer briefly.</think>\n\nOK"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 20, "completion_tokens": 11}}
    srv = FakeServer(200, body)
    try:
        a = OpenAICompatChat(srv.url, "m", lambda: "k")
        r = a.chat([{"role": "user", "content": "x"}])
        assert r.text == "OK" and (r.in_tokens, r.out_tokens) == (20, 11) and a.last["reasoning_chars"] > 20
    finally:
        srv.close()


def test_a_think_block_left_open_by_truncation_is_an_empty_answer_not_notes():
    body = {"choices": [{"message": {"content": "<think>First I consider the lecture and then"}, "finish_reason": "length"}],
            "usage": {"prompt_tokens": 20, "completion_tokens": 400}}
    srv = FakeServer(200, body)
    try:
        with pytest.raises(ProviderError) as e:
            OpenAICompatChat(srv.url, "m", lambda: "k").chat([{"role": "user", "content": "x"}])
        assert e.value.error_class == "invalid_output"
    finally:
        srv.close()


def test_plain_answers_without_think_tags_are_returned_untouched():
    from universityagent.providers.http import strip_think
    assert strip_think("  keep my spaces\n") == ("  keep my spaces\n", 0)
    assert strip_think('{"a": "<thinking is fine>"}')[0] == '{"a": "<thinking is fine>"}'
