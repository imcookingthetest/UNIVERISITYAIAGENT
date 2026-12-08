"""Appunti ricchi (Fase 2, fase 2): validazione, espressioni sicure, Note Applier, esportazione. Nessun provider, nessuna rete."""
import json
import math
import re

import pytest
from fastapi.testclient import TestClient

from helpers import add_session, make_app, mock_only_cfg
from universityagent.api import create_app
from universityagent.notes import StructuredBlock
from universityagent.richnotes import (ExprError, clean_latex, compile_expr, parse_time, svg_diagram, svg_graph, to_markdown,
                                       validate_elements)


# ---------------- espressioni vincolate ----------------
def test_expression_whitelist_evaluates_and_rejects_code():
    f = compile_expr("y = 2x^2 - 3*sin(pi*x)")
    assert f(2.0) == pytest.approx(8.0 - 3 * math.sin(2 * math.pi))
    assert compile_expr("exp(-x)")(0.0) == 1.0
    for bad in ("__import__('os').system('dir')", "x.__class__", "open('f')", "[1,2][0]", "lambda: 1", "x if x else 1",
                "sin(x, 2)", "foo(x)", "a+1", "x; y", "(1).real", "'abc'", "sin(x)(x)", "x**2 if 1 else 2"):
        with pytest.raises(ExprError):
            compile_expr(bad)


def test_expression_numeric_hazards_become_gaps_not_hangs():
    f = compile_expr("9^9^9")                         # tutto in float: overflow -> vuoto, nessun calcolo su interi enormi
    assert math.isnan(f(1.0))
    assert math.isnan(compile_expr("1/x")(0.0))
    assert math.isnan(compile_expr("(-8)^0.5")(0.0))   # complesso -> vuoto
    assert math.isnan(compile_expr("log(x)")(-1.0))
    with pytest.raises(ExprError):
        compile_expr("x" * 300)
    with pytest.raises(ExprError):
        compile_expr("-" * 40 + "x")                          # troppo annidata


# ---------------- LaTeX ----------------
def test_latex_filter():
    assert clean_latex("$$E = mc^2$$") == "E = mc^2"
    assert clean_latex("\\[\\frac{a}{b}\\]") == "\\frac{a}{b}"
    for bad in ("\\input{secret}", "\\def\\x{1}", "\\href{http://x}{y}", "a $ b", "\\frac{a}{b", "", "\\includegraphics{a}",
                "x" * 2000, "\\newcommand{\\a}{b}", "\\htmlClass{x}{y}"):
        with pytest.raises(ValueError):
            clean_latex(bad)
    assert clean_latex("\\left( x \\right) + \\det A + \\deg p") == "\\left( x \\right) + \\det A + \\deg p"   # non confonde i prefissi


def test_parse_time():
    assert parse_time("03:10") == 190 and parse_time("1:02:03") == 3723 and parse_time("t:00:40") == 40
    assert parse_time(12) == 12.0 and parse_time("abc") is None and parse_time(-1) is None and parse_time(None) is None


# ---------------- validazione elemento per elemento ----------------
GOOD_GRAPH = {"type": "graph", "title": "Oscillation", "x_label": "t", "y_label": "x", "x_min": 0, "x_max": 6.28,
              "series": [{"label": "x(t)", "kind": "expression", "expr": "sin(x)"}]}


def test_each_element_is_validated_alone_and_reasons_are_reported():
    raw = [{"type": "paragraph", "text": "ok <script>alert(1)</script> text"},
           {"type": "equation", "latex": "\\input{x}"},                       # scartata
           {"type": "magic", "x": 1},                                          # tipo sconosciuto
           {"type": "definition", "term": "Work", "text": "Force times distance", "at": "03:10"},
           {"type": "table", "columns": ["a", "b"], "rows": [["1", "2", "3"], ["x"]]},
           {"type": "graph", "series": [{"kind": "expression", "expr": "__import__('os')"}]},
           "not a dict"]
    good, bad = validate_elements(raw)
    assert [g["type"] for g in good] == ["paragraph", "definition", "table"]
    assert "<script>" not in good[0]["text"] and "&lt;script&gt;" in good[0]["text"]
    assert good[1]["at"] == 190
    assert good[2]["rows"] == [["1", "2"], ["x", ""]]                          # righe riallineate alle colonne
    assert [b["index"] for b in bad] == [1, 2, 5, 6]
    assert "forbidden LaTeX" in bad[0]["why"] and bad[1]["why"] == "unknown element type"
    assert "not allowed" in bad[2]["why"] or "not a valid" in bad[2]["why"]
    assert validate_elements("nope")[0] == []


def test_graph_expression_is_sampled_in_python_and_illustrative_by_default():
    (g,), bad = validate_elements([GOOD_GRAPH])
    assert not bad and g["basis"] == "illustrative"
    pts = g["series"][0]["points"]
    assert len(pts) == 241 and pts[0] == [0.0, 0.0] and abs(pts[-1][0] - 6.28) < 1e-6
    assert max(p[1] for p in pts) == pytest.approx(1.0, abs=1e-3)
    # una dichiarazione "dalla lezione" senza fonti non regge: resta illustrativo
    (g2,), _ = validate_elements([{**GOOD_GRAPH, "basis": "lecture_formula"}])
    assert g2["basis"] == "illustrative"
    (g3,), _ = validate_elements([{**GOOD_GRAPH, "basis": "lecture_formula", "sources": ["t:12:30", "nonsense"]}])
    assert g3["basis"] == "lecture_formula" and g3["sources"] == ["t:12:30"]


def test_graph_rejects_bad_ranges_few_points_and_undefined_series():
    assert validate_elements([{**GOOD_GRAPH, "x_min": 5, "x_max": 1}])[1]
    assert validate_elements([{**GOOD_GRAPH, "x_min": 0, "x_max": 1e9}])[1]
    assert validate_elements([{"type": "graph", "series": [{"kind": "points", "points": [[0, 1]]}]}])[1]
    assert validate_elements([{"type": "graph", "x_min": -1, "x_max": 1,
                               "series": [{"kind": "expression", "expr": "log(x)"}]}])[1]     # metà dominio non definita
    assert validate_elements([{"type": "graph", "series": [{"kind": "expression"}]}])[1]


def test_diagram_validation_and_layout():
    d = {"type": "diagram", "title": "Pipeline", "nodes": [{"id": "a", "label": "Audio"}, {"id": "b", "label": "Transcript"},
                                                           {"id": "c", "label": "Notes written by the Writing Agent"}],
         "edges": [{"from": "a", "to": "b", "label": "text"}, {"from": "b", "to": "c"}, {"from": "c", "to": "a"}]}
    (el,), bad = validate_elements([d])
    assert not bad
    lay = el["layout"]
    ys = {n["id"]: n["y"] for n in lay["nodes"]}
    assert ys["a"] < ys["b"] < ys["c"]                                          # ciclo: l'arco all'indietro non rompe i livelli
    assert all(0 <= n["x"] and n["x"] + n["w"] <= lay["width"] and n["y"] + n["h"] <= lay["height"] for n in lay["nodes"])
    assert len(lay["edges"]) == 3
    assert validate_elements([{**d, "edges": [{"from": "a", "to": "zzz"}]}])[1]          # arco verso nodo inesistente
    assert validate_elements([{**d, "nodes": d["nodes"] + [{"id": "a", "label": "dup"}]}])[1]
    (lr,), _ = validate_elements([{**d, "direction": "LR"}])
    xs = {n["id"]: n["x"] for n in lr["layout"]["nodes"]}
    assert xs["a"] < xs["b"] < xs["c"]


def test_professor_attribution_rules():
    ok, bad = validate_elements([{"type": "emphasis", "text": "Exam topic", "kind": "exam", "attribution": "professor", "at": "10:00"},
                                 {"type": "emphasis", "text": "Without time", "attribution": "professor"},
                                 {"type": "emphasis", "text": "Assistant note"},
                                 {"type": "quotation", "text": "the entropy never decreases"}])      # senza istante
    assert [e["type"] for e in ok] == ["emphasis", "emphasis"] and ok[0]["at"] == 600 and ok[1]["attribution"] == "assistant"
    assert [b["index"] for b in bad] == [1, 3]
    assert "timestamp" in bad[0]["why"]


def test_sources_and_summary_and_uncertainty():
    ok, bad = validate_elements([{"type": "sources", "refs": ["t:03:10", "img:5", "doc:2/slide 12", "junk"]},
                                 {"type": "sources", "refs": ["junk"]},
                                 {"type": "summary", "points": ["a", "  ", "b"]},
                                 {"type": "uncertainty", "text": "unclear", "reason": "noise", "at": 75}])
    assert ok[0]["refs"] == ["t:03:10", "img:5", "doc:2/slide 12"] and ok[1]["points"] == ["a", "b"] and len(bad) == 1


# ---------------- Markdown e SVG derivati ----------------
def _all_types():
    g, _ = validate_elements([GOOD_GRAPH, {"type": "diagram", "title": "D", "nodes": [{"id": "a", "label": "A"}, {"id": "b", "label": "B"}],
                                           "edges": [{"from": "a", "to": "b", "label": "x"}]}])
    return [{"type": "heading", "text": "Energy", "level": 3}, {"type": "paragraph", "text": "Kinetic $T=\\tfrac12 mv^2$."},
            {"type": "definition", "term": "Work", "text": "Force along a path.", "at": 190},
            {"type": "equation", "latex": "W=\\int F\\,dx", "label": "Work"},
            {"type": "derivation", "title": "From Newton", "steps": [{"latex": "F=ma", "comment": "start"}, {"latex": "W=\\Delta T"}]},
            {"type": "worked_example", "title": "Spring", "problem": "k=2, x=1", "steps": [{"text": "Use", "latex": "U=kx^2/2"}], "result": "1 J"},
            *g, {"type": "table", "caption": "Units", "columns": ["q", "unit"], "rows": [["W", "J"]]},
            {"type": "emphasis", "text": "Know this", "kind": "exam", "attribution": "professor", "at": 600},
            {"type": "quotation", "text": "energy is conserved", "speaker": "professor", "at": 610},
            {"type": "sources", "refs": ["t:03:10"]}, {"type": "summary", "points": ["one"]},
            {"type": "uncertainty", "text": "sign unclear", "at": 75}]


def test_markdown_without_assets_is_self_contained_and_with_assets_uses_local_svg():
    els, bad = validate_elements(_all_types())
    assert not bad and len(els) == 14
    text = to_markdown(els)
    assert "![" not in text and "<svg" not in text
    for needle in ("$$\nW=\\int F\\,dx\n$$", "**Work.** Force along a path.", "| x | x(t) |", "Illustrative – not lecture data",
                   "- A → B (x)", "> **Exam relevant (Professor, 10:00):** Know this", "“energy is conserved” — professor, 10:10",
                   "_Sources: `t:03:10`_", "> **Uncertain:** sign unclear", "| W | J |"):
        assert needle in text, needle
    assets: dict[str, str | bytes] = {}
    md = to_markdown(els, assets=assets, key="b1_")
    assert sorted(assets) == ["notes_assets/b1_d7.png", "notes_assets/b1_d7.svg", "notes_assets/b1_g6.png", "notes_assets/b1_g6.svg"]
    assert "![Oscillation](notes_assets/b1_g6.svg)" in md and "![D](notes_assets/b1_d7.svg)" in md
    assert "[PNG version](notes_assets/b1_g6.png)" in md and "[PNG version](notes_assets/b1_d7.png)" in md
    for rel, data in assets.items():
        if rel.endswith(".svg"):
            assert data.startswith("<svg") and data.endswith("</svg>") and "<script" not in data and "javascript" not in data
        else:
            assert data[:8] == b"\x89PNG\r\n\x1a\n"


def test_svg_escapes_labels():
    (g,), _ = validate_elements([{**GOOD_GRAPH, "title": 'A"<b>&', "series": [{"label": "<i>x</i>", "kind": "points", "points": [[0, 0], [1, 1]]}]}])
    s = svg_graph(g)
    assert "<b>" not in s and "<i>" not in s and "&lt;" in s
    (d,), _ = validate_elements([{"type": "diagram", "nodes": [{"id": "a", "label": "<img onerror=1>"}], "edges": []}])
    assert "<img" not in svg_diagram(d)


# ---------------- Note Applier ----------------
def _app(tmp_path):
    app, _ = make_app(tmp_path, cfg=mock_only_cfg())
    add_session(app.db)
    return app


def test_applier_adds_rich_block_with_derived_markdown_and_reports_dropped(tmp_path):
    app = _app(tmp_path)
    n = app.notes
    out = n.apply_ops("s", [{"op": "add", "heading": "Oscillator", "elements": [
        {"type": "paragraph", "text": "Restoring force."}, {"type": "equation", "latex": "F=-kx"},
        {"type": "equation", "latex": "\\write18{x}"}, GOOD_GRAPH]}], base_version=0)
    assert out["applied"] == 1 and len(out["dropped_elements"]) == 1 and out["dropped_elements"][0]["type"] == "equation"
    (b,) = n.blocks("s")
    els = json.loads(b["elements_json"])
    assert [e["type"] for e in els] == ["paragraph", "equation", "graph"]
    assert "$$\nF=-kx\n$$" in b["markdown"] and "Restoring force." in b["markdown"]
    log = app.db.query("SELECT result FROM notes_log WHERE session_id='s'")[-1]["result"]
    assert log.startswith("applied (dropped 1 invalid element(s)")


def test_applier_rejects_op_with_no_valid_element(tmp_path):
    n = _app(tmp_path).notes
    out = n.apply_ops("s", [{"op": "add", "heading": "X", "elements": [{"type": "equation", "latex": "\\def\\a{b}"}]}], base_version=0)
    assert out["applied"] == 0 and "nessun elemento valido" in out["rejected"][0]["why"] and not n.blocks("s")


def test_applier_append_update_and_legacy_blocks(tmp_path):
    n = _app(tmp_path).notes
    n.apply_ops("s", [{"op": "add", "heading": "Plain", "markdown": "Legacy text."}], base_version=0)
    (b,) = n.blocks("s")
    assert b["elements_json"] is None                                              # compatibilità: blocco di solo testo
    n.apply_ops("s", [{"op": "append", "block_id": b["id"], "elements": [{"type": "equation", "latex": "a=b"}]}], base_version=1)
    (b,) = n.blocks("s")
    els = json.loads(b["elements_json"])
    assert els[0] == {"type": "paragraph", "text": "Legacy text."} and els[1]["type"] == "equation"   # il testo vecchio non si perde
    n.apply_ops("s", [{"op": "append", "block_id": b["id"], "markdown": "More text."}], base_version=2)
    assert json.loads(n.blocks("s")[0]["elements_json"])[-1] == {"type": "paragraph", "text": "More text."}
    n.apply_ops("s", [{"op": "update", "block_id": b["id"], "markdown": "Plain again."}], base_version=3)
    (b,) = n.blocks("s")
    assert b["elements_json"] is None and b["markdown"] == "Plain again."


def test_user_edit_makes_block_text_only_and_protected(tmp_path):
    n = _app(tmp_path).notes
    n.apply_ops("s", [{"op": "add", "heading": "H", "elements": [{"type": "paragraph", "text": "p"}]}], base_version=0)
    (b,) = n.blocks("s")
    with pytest.raises(StructuredBlock):                       # niente appiattimento silenzioso
        n.user_edit("s", b["id"], "my text")
    assert n.blocks("s")[0]["elements_json"] is not None
    n.user_edit("s", b["id"], "my text", flatten=True)          # solo con scelta esplicita
    (b,) = n.blocks("s")
    assert b["elements_json"] is None and b["origin"] == "user" and b["locked"]
    out = n.apply_ops("s", [{"op": "append", "block_id": b["id"], "elements": [{"type": "paragraph", "text": "x"}]}], base_version=n.version("s"))
    assert out["applied"] == 0 and out["rejected"]


def test_quotation_must_appear_in_the_transcript(tmp_path):
    app = _app(tmp_path)
    n = app.notes
    app.db.execute("INSERT INTO transcript(session_id,chunk_idx,start_s,end_s,text) VALUES('s',0,600,615,"
                   "'so remember that the entropy of an isolated system never decreases')")
    els = [{"type": "quotation", "text": "entropy of an isolated system never decreases", "at": "10:05"},
           {"type": "quotation", "text": "the moon is made of cheese and nothing else", "at": "10:05"},
           {"type": "quotation", "text": "entropy of an isolated system never decreases", "at": "50:00"},     # lontano dall'istante
           {"type": "emphasis", "text": "x", "attribution": "professor", "at": "99:00"}]                       # oltre la lezione
    out = n.apply_ops("s", [{"op": "add", "heading": "Q", "elements": els}], base_version=0)
    assert out["applied"] == 1
    assert [d["index"] for d in out["dropped_elements"]] == [1, 2, 3]
    assert [e["type"] for e in json.loads(n.blocks("s")[0]["elements_json"])] == ["quotation"]


def test_without_transcript_quotes_cannot_be_checked_and_are_kept(tmp_path):
    n = _app(tmp_path).notes
    out = n.apply_ops("s", [{"op": "add", "heading": "Q", "elements": [{"type": "quotation", "text": "anything said", "at": 5}]}], base_version=0)
    assert out["applied"] == 1 and not out["dropped_elements"]


# ---------------- esportazione e API ----------------
def test_export_bundle_and_file_write_local_svg_assets(tmp_path):
    app = _app(tmp_path)
    app.notes.apply_ops("s", [{"op": "add", "heading": "G", "elements": [{"type": "paragraph", "text": "see"}, GOOD_GRAPH]}], base_version=0)
    api = create_app(app, run_worker=False)
    with TestClient(api) as c:
        sid = "s"
        nb = c.get(f"/sessions/{sid}/notes").json()["blocks"][0]
        assert nb["elements"][1]["type"] == "graph" and "elements_json" not in nb
        text = c.get(f"/sessions/{sid}/export").text
        assert "![" not in text and "| x | x(t) |" in text                       # copia negli appunti: autosufficiente
        bundle = c.get(f"/sessions/{sid}/export-bundle").json()
        (rel,) = bundle["assets"]
        assert re.fullmatch(r"notes_assets/[0-9a-f]{8}_g1\.svg", rel) and f"]({rel})" in bundle["markdown"]
        (png,) = bundle["binary_assets"]
        assert png == rel[:-4] + ".png" and f"]({png})" in bundle["markdown"]
        res = c.post(f"/sessions/{sid}/export-file").json()
        out = app.lessons.session_dir(sid)
        assert (out / "notes.md").read_text(encoding="utf-8") == bundle["markdown"]
        assert (out / rel).read_text(encoding="utf-8").startswith("<svg") and res["assets"] == [png, rel]
        assert (out / png).read_bytes()[:4] == b"\x89PNG"


def test_mock_writing_agent_output_with_elements_flows_through_the_contract():
    from universityagent.contracts import NotesPatch
    p = NotesPatch.model_validate({"ops": [{"op": "add", "heading": "H", "elements": [{"type": "paragraph", "text": "a"}]}]}).validated()
    assert p.ops[0].elements and p.ops[0].markdown == ""
    with pytest.raises(ValueError):
        NotesPatch.model_validate({"ops": [{"op": "add", "heading": "H"}]}).validated()
