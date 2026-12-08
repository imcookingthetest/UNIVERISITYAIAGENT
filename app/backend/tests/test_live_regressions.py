"""Regressioni dei difetti trovati nei test REALI con Cloudflare (2026-12-02), riprodotti qui con dati locali."""
from helpers import make_app, mock_only_cfg
from universityagent.transcript import overlap_merge


def test_word_cut_at_chunk_boundary_is_not_duplicated():
    # testi restituiti da Whisper turbo ai confini dei blocchi da 45 s nella prova reale
    prev = "Along x, Newton's second law gives m.".split()
    new = "Newton's second law gives ma equals mg sine theta".split()
    assert overlap_merge(prev, new) == (4, True)          # si toglie "m." e si tiene "ma"
    prev = "The block slides only if the tangent of theta is large.".split()
    new = "The tangent of theta is larger than the coefficient".split()
    assert overlap_merge(prev, new) == (5, True)
    # nessuna sovrapposizione: nulla da togliere
    assert overlap_merge("we stop here today.".split(), "Next time we add a pulley".split()) == (0, False)


def test_merge_rewrites_previous_row_and_keeps_full_word(tmp_path):
    app, _ = make_app(tmp_path, cfg=mock_only_cfg())
    cid = app.lessons.create_course("Physics")
    sid = app.db.execute("INSERT INTO sessions(id,course_id,title,state,language) VALUES('s1',?,'t','recording','en')", (cid,)) and "s1"
    import json
    for idx, (start, text) in enumerate([(0.0, "Along x, Newton's second law gives m."),
                                         (43.5, "Newton's second law gives ma equals mg sine theta.")]):
        app.db.execute("INSERT INTO audio_chunks(session_id,idx,start_s,end_s,path,status,result_json,provider,model,is_mock)"
                       " VALUES(?,?,?,?,?,?,?,?,?,0)", (sid, idx, start, start + 45, f"c{idx}.wav", "done",
                                                        json.dumps([{"start": 0, "end": 5, "text": text}]), "p", "m"))
    from universityagent.transcript import advance_transcript
    advance_transcript(app.db, sid)
    text = " ".join(r["text"] for r in app.db.query("SELECT text FROM transcript WHERE session_id=? ORDER BY id", (sid,)))
    assert text == "Along x, Newton's second law gives ma equals mg sine theta."


def test_latex_in_json_without_escaped_backslashes_is_repaired_not_corrupted():
    """Visto con gpt-oss-120b e Mistral (Cloudflare) sulla lezione lunga: JSON non valido o formule rovinate."""
    from universityagent.agents import extract_json
    raw = '{"ops": [{"op": "add", "heading": "Limits", "markdown": "$\\lim_{h \\to 0}$, $\\theta$, $\\frac{a}{b}$, ' \
          '$\\nabla f$, $p \\lor q$, $x \\neq y$\\nNext line, ok \\"quoted\\" and \\\\alpha"}]}'
    md = extract_json(raw)["ops"][0]["markdown"]
    assert "\\lim_{h \\to 0}" in md and "\\theta" in md and "\\frac{a}{b}" in md and "\\nabla f" in md
    assert "\\lor" in md and "\\neq" in md and "\nNext line" in md and '"quoted"' in md and "\\alpha" in md
    assert "\t" not in md and "\f" not in md                    # nessun TAB o salto pagina nascosto


def test_corrupted_latex_is_detected_before_reaching_the_notes():
    """Visto con gpt-oss-120b in una correzione reale: '30^\\nobreakdegree' -> a capo dentro la formula."""
    from universityagent.agents import markdown_corruption
    assert markdown_corruption("With $\\theta = 30^\nobreakdegree$, ok") is not None
    assert markdown_corruption("angle $\theta$") is not None                    # TAB da \t non raddoppiato
    assert markdown_corruption("$$a =\n b$$ and $x$\nwhere $y$") is None          # a capo leciti


def test_code_fences_inside_notes_do_not_break_json_extraction():
    """Visto con Gemini 4 Hydrogen sulla lezione lunga (programmazione): ``` dentro il markdown degli appunti."""
    from universityagent.agents import extract_json
    raw = '{"ops": [{"op": "add", "heading": "Recursion", "markdown": "```python\\ndef f(n):\\n    return 1\\n```"}]}'
    assert "def f(n)" in extract_json(raw)["ops"][0]["markdown"]
    fenced = "```json\n" + raw + "\n```"
    assert extract_json(fenced)["ops"][0]["heading"] == "Recursion"


def test_quality_stage_stops_earlier_to_leave_quota_for_notes(tmp_path):
    import pytest
    from universityagent.quota import Quota, QuotaExceeded
    app, _ = make_app(tmp_path, cfg=mock_only_cfg())
    q = Quota(app.db, {"cloudflare": {"neurons": 10000}}, clock=lambda: 1_800_000_000.0)
    q.spend("cloudflare", {"neurons": 6500})
    q.check("cloudflare", {"neurons": 100})                          # appunti: fino al 90%
    with pytest.raises(QuotaExceeded):
        q.check("cloudflare", {"neurons": 100}, ceiling=0.6)        # revisione: fino al 60%


def test_update_can_clear_uncertain_and_fix_heading(tmp_path):
    app, _ = make_app(tmp_path, cfg=mock_only_cfg())
    cid = app.lessons.create_course("Physics")
    app.db.execute("INSERT INTO sessions(id,course_id,title,state,language) VALUES('s1',?,'t','recording','en')", (cid,))
    app.notes.apply_ops("s1", [{"op": "add", "heading": "Newton's law (incomplete)", "markdown": "ma = ...", "uncertain": True}],
                        base_version=0)
    bid = app.notes.blocks("s1")[0]["id"]
    assert "marked uncertain/incomplete" in app.notes.outline("s1")
    app.notes.apply_ops("s1", [{"op": "update", "block_id": bid, "heading": "Newton's second law along the slope",
                                "markdown": "### Newton's law\n$ma = mg\\sin\\theta - \\mu mg\\cos\\theta$", "uncertain": False}],
                        base_version=1)
    b = app.notes.blocks("s1")[0]
    assert b["uncertain"] == 0 and b["heading"] == "Newton's second law along the slope"
    assert b["markdown"].startswith("$ma")                                      # titolo ripetuto tolto
