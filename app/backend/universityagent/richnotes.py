"""Appunti ricchi: elementi tipizzati e validati (Fase 2, fase 2).

Un blocco (sezione) degli appunti può contenere una lista ordinata di *elementi* tipizzati. Il Writing Agent li propone come
JSON; qui ognuno viene validato SINGOLARMENTE (un elemento sbagliato viene scartato con il motivo, gli altri restano) prima
che il Note Applier — l'unico scrittore — li salvi. Nessun codice del modello viene mai eseguito:

- grafici: o punti già numerici, o un'espressione y(x) in un sottoinsieme *vincolato* di aritmetica (whitelist su AST, nessun
  attributo, indice o nome libero) valutata QUI in Python e salvata come punti campionati; l'interfaccia disegna solo punti;
- diagrammi: nodi e archi validati; la posizione è calcolata qui (layout a livelli), l'interfaccia disegna soltanto;
- formule: solo testo LaTeX filtrato (niente macro che definiscono comandi, includono file o creano link).

Il Markdown di ogni blocco resta la rappresentazione di riserva (esportazione, editor, Quality Agent): è derivato dagli elementi.
"""
from __future__ import annotations

import ast
import html
import math
import re
from typing import Annotated, Any, Callable, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError, field_validator, model_validator

ELEMENT_TYPES = ("paragraph", "heading", "definition", "equation", "derivation", "worked_example", "graph", "diagram",
                 "table", "emphasis", "quotation", "sources", "summary", "uncertainty")
MAX_ELEMENTS_PER_OP = 60
MAX_ELEMENTS_PER_BLOCK = 200

_TAG = re.compile(r"</?[A-Za-z][^<>]{0,200}>")
_SRC = re.compile(r"^(t:\d{1,2}(:\d{2}){1,2}|img:\d+|doc:\d+(/[^\s].{0,40})?)$")
_FORBIDDEN_TEX = re.compile(
    r"\\(input|include|write|openout|read|catcode|def|gdef|edef|xdef|let|newcommand|renewcommand|providecommand|"
    r"csname|href|url|includegraphics|html[A-Za-z]*|style|class|id|data|immediate|expandafter|newenvironment)(?![A-Za-z])")


def parse_time(v: Any) -> float | None:
    """Secondi da 12.5, "03:10", "1:02:03" o "t:03:10"."""
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v) if math.isfinite(v) and v >= 0 else None
    s = str(v).strip()
    if s.startswith("t:"):
        s = s[2:]
    parts = s.split(":")
    try:
        nums = [float(p) for p in parts]
    except ValueError:
        return None
    if not 1 <= len(nums) <= 3 or any(n < 0 or not math.isfinite(n) for n in nums):
        return None
    sec = 0.0
    for n in nums:
        sec = sec * 60 + n
    return sec


def clock(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60:02d}:{s % 60:02d}"


def safe_text(text: str, limit: int = 4000) -> str:
    """Testo (Markdown con $…$) senza tag HTML: i tag vengono neutralizzati; il resto non si tocca."""
    text = _TAG.sub(lambda m: m.group(0).replace("<", "&lt;").replace(">", "&gt;"), str(text))
    return text.replace("\x00", "").strip()[:limit]


def clean_latex(tex: str) -> str:
    """Toglie i delimitatori e rifiuta ciò che non è matematica pura. Solleva ValueError con il motivo."""
    t = str(tex).strip()
    for a, b in (("$$", "$$"), ("\\[", "\\]"), ("\\(", "\\)"), ("$", "$")):
        if t.startswith(a) and t.endswith(b) and len(t) >= len(a) + len(b):
            t = t[len(a):len(t) - len(b)].strip()
            break
    if not t:
        raise ValueError("empty LaTeX")
    if len(t) > 1500:
        raise ValueError("LaTeX too long")
    if "$" in t:
        raise ValueError("stray $ inside a formula")
    if _FORBIDDEN_TEX.search(t):
        raise ValueError("forbidden LaTeX command")
    depth = 0
    for ch in re.sub(r"\\[{}]", "", t):
        depth += ch == "{"
        depth -= ch == "}"
        if depth < 0:
            break
    if depth != 0:
        raise ValueError("unbalanced braces in LaTeX")
    return t


# ---------------------------------------------------------------- espressioni vincolate (grafici)
_FUNCS: dict[str, Callable[..., float]] = {
    "sin": math.sin, "cos": math.cos, "tan": math.tan, "exp": math.exp, "log": math.log, "ln": math.log, "sqrt": math.sqrt,
    "abs": abs, "sinh": math.sinh, "cosh": math.cosh, "tanh": math.tanh, "atan": math.atan, "asin": math.asin,
    "acos": math.acos, "log10": math.log10,
}
_CONSTS = {"pi": math.pi, "e": math.e}


class ExprError(ValueError):
    pass


def compile_expr(expr: str) -> Callable[[float], float]:
    """Compila y(x) in una funzione Python SENZA eval: solo i nodi dell'AST ammessi. Solleva ExprError."""
    src = str(expr).strip()
    src = re.sub(r"^\s*(y|f\s*\(\s*x\s*\))\s*=\s*", "", src).replace("^", "**").replace("×", "*").replace("−", "-")
    src = re.sub(r"(\d)\s*(x|pi|\()", r"\1*\2", src)         # 2x -> 2*x
    if not src or len(src) > 200:
        raise ExprError("empty or too long expression")
    try:
        tree = ast.parse(src, mode="eval")
    except SyntaxError as exc:
        raise ExprError(f"not a valid expression ({exc.msg})") from exc

    def check(node: ast.AST, depth: int = 0) -> None:
        if depth > 25:
            raise ExprError("expression too deeply nested")
        if isinstance(node, ast.Expression):
            check(node.body, depth + 1)
        elif isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow)):
            check(node.left, depth + 1)
            check(node.right, depth + 1)
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            check(node.operand, depth + 1)
        elif isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            pass
        elif isinstance(node, ast.Name) and (node.id == "x" or node.id in _CONSTS):
            pass
        elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCS
              and not node.keywords and 1 <= len(node.args) <= 1):
            check(node.args[0], depth + 1)
        else:
            raise ExprError(f"'{type(node).__name__}' is not allowed in a graph expression")

    check(tree)

    def ev(node: ast.AST, x: float) -> float:
        """Valutatore proprio sull'AST già validato: niente eval/exec, tutto in float (nessuna potenza tra interi enormi)."""
        if isinstance(node, ast.Expression):
            return ev(node.body, x)
        if isinstance(node, ast.Constant):
            return float(node.value)
        if isinstance(node, ast.Name):
            return x if node.id == "x" else _CONSTS[node.id]
        if isinstance(node, ast.UnaryOp):
            v = ev(node.operand, x)
            return -v if isinstance(node.op, ast.USub) else v
        if isinstance(node, ast.BinOp):
            a, b = ev(node.left, x), ev(node.right, x)
            if isinstance(node.op, ast.Add):
                return a + b
            if isinstance(node.op, ast.Sub):
                return a - b
            if isinstance(node.op, ast.Mult):
                return a * b
            if isinstance(node.op, ast.Div):
                return a / b
            return a ** b
        if isinstance(node, ast.Call):
            return _FUNCS[node.func.id](ev(node.args[0], x))      # type: ignore[attr-defined]
        raise ExprError("unsupported node")

    def fn(x: float) -> float:
        try:
            v = ev(tree, x)
            if isinstance(v, complex):
                return math.nan
        except (OverflowError, ZeroDivisionError, ValueError, TypeError):
            return math.nan
        return v if math.isfinite(v) and abs(v) < 1e12 else math.nan

    return fn


def sample(fn: Callable[[float], float], x_min: float, x_max: float, n: int = 241) -> list[list[float | None]]:
    out: list[list[float | None]] = []
    for i in range(n):
        x = x_min + (x_max - x_min) * i / (n - 1)
        y = fn(x)
        out.append([round(x, 6), None if math.isnan(y) else round(y, 6)])
    return out


# ---------------------------------------------------------------- modelli degli elementi
class _E(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)


class Paragraph(_E):
    type: Literal["paragraph"]
    text: str = Field(min_length=1)

    @field_validator("text")
    @classmethod
    def _t(cls, v):
        return safe_text(v) or _fail("empty paragraph")


class Heading(_E):
    type: Literal["heading"]
    text: str = Field(min_length=1, max_length=160)
    level: int = Field(default=3, ge=2, le=4)

    @field_validator("text")
    @classmethod
    def _t(cls, v):
        return safe_text(v, 160) or _fail("empty heading")


class Definition(_E):
    type: Literal["definition"]
    term: str = Field(min_length=1, max_length=120)
    text: str = Field(min_length=1)
    at: float | None = None

    @field_validator("text")
    @classmethod
    def _t(cls, v):
        return safe_text(v, 1500) or _fail("empty definition")

    @field_validator("term")
    @classmethod
    def _term(cls, v):
        return safe_text(v, 120) or _fail("empty term")

    @field_validator("at", mode="before")
    @classmethod
    def _at(cls, v):
        return parse_time(v)


class Equation(_E):
    type: Literal["equation"]
    latex: str
    label: str | None = Field(default=None, max_length=80)
    explanation: str | None = Field(default=None, max_length=600)

    @field_validator("latex")
    @classmethod
    def _l(cls, v):
        return clean_latex(v)

    @field_validator("label", "explanation")
    @classmethod
    def _s(cls, v):
        return safe_text(v, 600) if v else None


class DerivStep(_E):
    latex: str
    comment: str | None = Field(default=None, max_length=300)

    @field_validator("latex")
    @classmethod
    def _l(cls, v):
        return clean_latex(v)

    @field_validator("comment")
    @classmethod
    def _c(cls, v):
        return safe_text(v, 300) if v else None


class Derivation(_E):
    type: Literal["derivation"]
    title: str | None = Field(default=None, max_length=160)
    steps: list[DerivStep] = Field(min_length=1, max_length=30)

    @field_validator("title")
    @classmethod
    def _t(cls, v):
        return safe_text(v, 160) if v else None


class ExStep(_E):
    text: str = Field(min_length=1, max_length=800)
    latex: str | None = None

    @field_validator("text")
    @classmethod
    def _t(cls, v):
        return safe_text(v, 800) or _fail("empty step")

    @field_validator("latex")
    @classmethod
    def _l(cls, v):
        return clean_latex(v) if v else None


class WorkedExample(_E):
    type: Literal["worked_example"]
    title: str = Field(default="Worked example", max_length=160)
    problem: str = Field(min_length=1, max_length=1500)
    steps: list[ExStep] = Field(min_length=1, max_length=20)
    result: str | None = Field(default=None, max_length=600)

    @field_validator("title", "problem", "result")
    @classmethod
    def _s(cls, v):
        return safe_text(v, 1500) if v else v


class Series(_E):
    label: str = Field(default="", max_length=80)
    kind: Literal["expression", "points"] = "points"
    style: Literal["line", "scatter"] = "line"
    expr: str | None = None
    points: list[list[float | None]] = Field(default_factory=list, max_length=600)

    @field_validator("label")
    @classmethod
    def _l(cls, v):
        return safe_text(v, 80)


class Graph(_E):
    type: Literal["graph"]
    title: str = Field(default="", max_length=160)
    x_label: str = Field(default="", max_length=60)
    y_label: str = Field(default="", max_length=60)
    x_min: float | None = None
    x_max: float | None = None
    series: list[Series] = Field(min_length=1, max_length=6)
    basis: Literal["illustrative", "lecture_data", "lecture_formula"] = "illustrative"
    sources: list[str] = Field(default_factory=list, max_length=10)
    caption: str | None = Field(default=None, max_length=400)

    @field_validator("title", "x_label", "y_label", "caption")
    @classmethod
    def _s(cls, v):
        return safe_text(v, 400) if v else v

    @field_validator("sources", mode="before")
    @classmethod
    def _src(cls, v):
        return _clean_sources(v)

    @model_validator(mode="after")
    def _build(self):
        lo = -10.0 if self.x_min is None else float(self.x_min)
        hi = 10.0 if self.x_max is None else float(self.x_max)
        if not (math.isfinite(lo) and math.isfinite(hi)) or hi <= lo or hi - lo > 1e6:
            raise ValueError("x_min/x_max not a valid range")
        self.x_min, self.x_max = lo, hi
        for s in self.series:
            if s.kind == "expression":
                if not s.expr:
                    raise ValueError("expression series without expr")
                try:
                    pts = sample(compile_expr(s.expr), lo, hi)
                except ExprError as exc:
                    raise ValueError(f"series '{s.label}': {exc}") from exc
                s.expr = safe_text(s.expr, 200)
                s.points = pts
            else:
                pts = [p for p in s.points if len(p) == 2 and p[0] is not None and math.isfinite(p[0])]
                if len(pts) < 2:
                    raise ValueError(f"series '{s.label}': at least 2 points required")
                s.points = [[float(p[0]), None if p[1] is None or not math.isfinite(p[1]) else float(p[1])] for p in pts]
            ok = sum(1 for p in s.points if p[1] is not None)
            if ok < 2 or ok < 0.8 * len(s.points):
                raise ValueError(f"series '{s.label}': too many undefined values over the x range")
            s.points = [[x, y if y is None or abs(y) < 1e9 else None] for x, y in s.points]
        # un grafico "dalla lezione" senza fonte non può dichiararsi tale: resta illustrativo
        if self.basis != "illustrative" and not self.sources:
            self.basis = "illustrative"
        return self


class Node(_E):
    id: str = Field(min_length=1, max_length=40)
    label: str = Field(min_length=1, max_length=80)
    group: str | None = Field(default=None, max_length=40)

    @field_validator("id", mode="before")
    @classmethod
    def _id(cls, v):
        return re.sub(r"[^\w\-]+", "_", str(v).strip())[:40] or _fail("empty node id")

    @field_validator("label")
    @classmethod
    def _l(cls, v):
        return safe_text(v, 80) or _fail("empty node label")


class Edge(_E):
    source: str = Field(alias="from")
    target: str = Field(alias="to")
    label: str | None = Field(default=None, max_length=60)
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True, populate_by_name=True)

    @field_validator("source", "target", mode="before")
    @classmethod
    def _id(cls, v):
        return re.sub(r"[^\w\-]+", "_", str(v).strip())[:40]

    @field_validator("label")
    @classmethod
    def _l(cls, v):
        return safe_text(v, 60) if v else None


class Diagram(_E):
    type: Literal["diagram"]
    title: str = Field(default="", max_length=160)
    nodes: list[Node] = Field(min_length=1, max_length=40)
    edges: list[Edge] = Field(default_factory=list, max_length=80)
    direction: Literal["TB", "LR"] = "TB"
    basis: Literal["illustrative", "lecture"] = "illustrative"
    sources: list[str] = Field(default_factory=list, max_length=10)
    caption: str | None = Field(default=None, max_length=400)
    layout: dict | None = None

    @field_validator("title", "caption")
    @classmethod
    def _s(cls, v):
        return safe_text(v, 400) if v else v

    @field_validator("sources", mode="before")
    @classmethod
    def _src(cls, v):
        return _clean_sources(v)

    @model_validator(mode="after")
    def _build(self):
        ids = [n.id for n in self.nodes]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate node ids")
        for e in self.edges:
            if e.source not in ids or e.target not in ids:
                raise ValueError(f"edge {e.source}->{e.target} points to an unknown node")
        if self.basis != "illustrative" and not self.sources:
            self.basis = "illustrative"
        self.layout = layout_diagram(self)
        return self


class Table(_E):
    type: Literal["table"]
    caption: str | None = Field(default=None, max_length=300)
    columns: list[str] = Field(min_length=1, max_length=8)
    rows: list[list[Any]] = Field(min_length=1, max_length=40)

    @model_validator(mode="after")
    def _build(self):
        self.columns = [safe_text(c, 80) or " " for c in self.columns]
        n = len(self.columns)
        rows = []
        for r in self.rows:
            cells = [safe_text(str(c) if c is not None else "", 300).replace("|", "\\|").replace("\n", " ") for c in r][:n]
            rows.append(cells + [""] * (n - len(cells)))
        self.rows = rows
        self.caption = safe_text(self.caption, 300) if self.caption else None
        return self


class Emphasis(_E):
    """Enfasi. `attribution='professor'` è ammessa solo con un istante della lezione (`at`)."""
    type: Literal["emphasis"]
    text: str = Field(min_length=1)
    kind: Literal["important", "exam", "warning", "hint"] = "important"
    attribution: Literal["professor", "slide", "assistant"] = "assistant"
    at: float | None = None

    @field_validator("text")
    @classmethod
    def _t(cls, v):
        return safe_text(v, 600) or _fail("empty emphasis")

    @field_validator("at", mode="before")
    @classmethod
    def _at(cls, v):
        return parse_time(v)

    @model_validator(mode="after")
    def _rule(self):
        if self.attribution == "professor" and self.at is None:
            raise ValueError("emphasis attributed to the professor needs a timestamp (at)")
        return self


class Quotation(_E):
    """Citazione testuale: obbligatori istante e fonte; il testo deve comparire nella trascrizione vicino a quell'istante."""
    type: Literal["quotation"]
    text: str = Field(min_length=3)
    speaker: Literal["professor", "slide", "unknown"] = "professor"
    at: float

    @field_validator("text")
    @classmethod
    def _t(cls, v):
        return safe_text(v, 500) or _fail("empty quotation")

    @field_validator("at", mode="before")
    @classmethod
    def _at(cls, v):
        t = parse_time(v)
        if t is None:
            raise ValueError("a quotation needs a timestamp (at)")
        return t


class SourceRefs(_E):
    type: Literal["sources"]
    refs: list[str] = Field(min_length=1, max_length=20)

    @field_validator("refs", mode="before")
    @classmethod
    def _r(cls, v):
        out = _clean_sources(v)
        if not out:
            raise ValueError("no valid source id (t:MM:SS, img:N, doc:N/part)")
        return out


class Summary(_E):
    type: Literal["summary"]
    points: list[str] = Field(min_length=1, max_length=12)

    @field_validator("points")
    @classmethod
    def _p(cls, v):
        out = [safe_text(p, 400) for p in v if safe_text(p, 400)]
        if not out:
            raise ValueError("empty summary")
        return out


class Uncertainty(_E):
    type: Literal["uncertainty"]
    text: str = Field(min_length=1)
    reason: str | None = Field(default=None, max_length=300)
    at: float | None = None

    @field_validator("text")
    @classmethod
    def _t(cls, v):
        return safe_text(v, 600) or _fail("empty uncertainty")

    @field_validator("reason")
    @classmethod
    def _r(cls, v):
        return safe_text(v, 300) if v else None

    @field_validator("at", mode="before")
    @classmethod
    def _at(cls, v):
        return parse_time(v)


def _fail(msg: str):
    raise ValueError(msg)


def _clean_sources(v: Any) -> list[str]:
    if not isinstance(v, list):
        return []
    return [s for s in dict.fromkeys(str(x).strip()[:60] for x in v) if _SRC.match(s)][:20]


Element = Annotated[Union[Paragraph, Heading, Definition, Equation, Derivation, WorkedExample, Graph, Diagram, Table,
                          Emphasis, Quotation, SourceRefs, Summary, Uncertainty], Field(discriminator="type")]
_ADAPTER: TypeAdapter = TypeAdapter(Element)


# ---------------------------------------------------------------- validazione di una lista
def validate_elements(raw: Any, *, verify_quote: Callable[[str, float], bool | None] | None = None,
                      timeline_ok: Callable[[float], bool | None] | None = None) -> tuple[list[dict], list[dict]]:
    """(elementi validi come dict, scartati [{index,type,why}]). Mai solleva: un elemento non valido non blocca gli altri.

    verify_quote(text, at) -> True/False/None (None = non verificabile); timeline_ok(at) -> True/False/None."""
    if not isinstance(raw, list):
        return [], [{"index": -1, "type": None, "why": "elements is not a list"}]
    good, bad = [], []
    for i, item in enumerate(raw[:MAX_ELEMENTS_PER_OP]):
        kind = item.get("type") if isinstance(item, dict) else None
        if kind not in ELEMENT_TYPES:
            bad.append({"index": i, "type": kind if isinstance(kind, str) else None, "why": "unknown element type"})
            continue
        try:
            el = _ADAPTER.validate_python(item)
        except ValidationError as exc:
            e = exc.errors()[0]
            where = ".".join(str(p) for p in e.get("loc", ())[1:])      # [0] è il tag del tipo
            msg = str(e.get("msg", "invalid")).removeprefix("Value error, ")
            bad.append({"index": i, "type": kind, "why": (f"{where}: {msg}" if where else msg)[:200]})
            continue
        except ValueError as exc:
            bad.append({"index": i, "type": kind, "why": str(exc)[:200]})
            continue
        if isinstance(el, Quotation) and verify_quote is not None:
            ok = verify_quote(el.text, el.at)
            if ok is False:
                bad.append({"index": i, "type": kind, "why": "quotation not found in the transcript near its timestamp"})
                continue
        if isinstance(el, Emphasis) and el.attribution == "professor" and timeline_ok is not None and el.at is not None:
            if timeline_ok(el.at) is False:
                bad.append({"index": i, "type": kind, "why": "timestamp outside the transcribed lecture"})
                continue
        good.append(el.model_dump(by_alias=True, exclude_none=True))
    if len(raw) > MAX_ELEMENTS_PER_OP:
        bad.append({"index": MAX_ELEMENTS_PER_OP, "type": None, "why": f"more than {MAX_ELEMENTS_PER_OP} elements: the rest was ignored"})
    return good, bad


# ---------------------------------------------------------------- layout dei diagrammi (deterministico)
def layout_diagram(d: Diagram) -> dict:
    """Layout a livelli: rango = cammino più lungo (archi all'indietro ignorati), posizioni, estremi degli archi."""
    ids = [n.id for n in d.nodes]
    out_edges: dict[str, list[str]] = {i: [] for i in ids}
    for e in d.edges:
        if e.source != e.target:
            out_edges[e.source].append(e.target)
    back: set[tuple[str, str]] = set()
    state: dict[str, int] = {}

    def dfs(u: str) -> None:
        state[u] = 1
        for v in out_edges[u]:
            if state.get(v) == 1:
                back.add((u, v))
            elif v not in state:
                dfs(v)
        state[u] = 2

    indeg = {i: 0 for i in ids}
    for u in ids:
        for v in out_edges[u]:
            indeg[v] += 1
    for u in [i for i in ids if indeg[i] == 0] + ids:
        if u not in state:
            dfs(u)
    rank = {i: 0 for i in ids}
    for _ in range(len(ids)):
        moved = False
        for u in ids:
            for v in out_edges[u]:
                if (u, v) not in back and rank[v] < rank[u] + 1:
                    rank[v] = rank[u] + 1
                    moved = True
        if not moved:
            break
    labels = {n.id: n.label for n in d.nodes}

    def box(label: str) -> tuple[list[str], int, int]:
        words, lines, cur = label.split(), [], ""
        for w in words:
            if cur and len(cur) + 1 + len(w) > 22:
                lines.append(cur)
                cur = w
            else:
                cur = f"{cur} {w}".strip()
        lines.append(cur)
        lines = lines[:3]
        return lines, max(84, min(190, 7 * max(len(x) for x in lines) + 26)), 22 + 17 * len(lines)

    sizes = {i: box(labels[i]) for i in ids}
    levels: dict[int, list[str]] = {}
    for i in ids:
        levels.setdefault(rank[i], []).append(i)
    lr = d.direction == "LR"
    gap_main, gap_cross, pad = (104 if lr and any(e.label for e in d.edges) else 56), 28, 16     # spazio per le etichette degli archi
    pos: dict[str, tuple[float, float, int, int]] = {}
    cross_extent = {r: sum((sizes[i][2] if lr else sizes[i][1]) for i in lv) + gap_cross * (len(lv) - 1) for r, lv in levels.items()}
    widest = max(cross_extent.values())
    main_pos = float(pad)
    for r in sorted(levels):
        lv = levels[r]
        main_size = max((sizes[i][1] if lr else sizes[i][2]) for i in lv)
        cross = pad + (widest - cross_extent[r]) / 2
        for i in lv:
            _, w, h = sizes[i]
            x, y = (main_pos, cross) if lr else (cross, main_pos)
            pos[i] = (x, y, w, h)
            cross += (h if lr else w) + gap_cross
        main_pos += main_size + gap_main
    width = max(x + w for x, y, w, h in pos.values()) + pad
    height = max(y + h for x, y, w, h in pos.values()) + pad
    nodes = [{"id": i, "label": labels[i], "lines": sizes[i][0], "x": round(pos[i][0], 1), "y": round(pos[i][1], 1),
              "w": pos[i][2], "h": pos[i][3], "group": next((n.group for n in d.nodes if n.id == i), None)} for i in ids]
    edges = []
    pairs = {(e.source, e.target) for e in d.edges}
    for e in d.edges:
        if e.source == e.target:
            continue
        x1, y1 = _border(pos[e.source], pos[e.target])
        x2, y2 = _border(pos[e.target], pos[e.source])
        dx, dy = x2 - x1, y2 - y1
        ln = math.hypot(dx, dy) or 1.0
        px, py = -dy / ln, dx / ln                                   # perpendicolare alla direzione dell'arco
        both = (e.target, e.source) in pairs                         # arco di andata e ritorno: due linee parallele
        off = 9.0 if both else 0.0
        x1, y1, x2, y2 = x1 + px * off, y1 + py * off, x2 + px * off, y2 + py * off
        lx, ly = (x1 + x2) / 2 + px * (11 if both else 0), (y1 + y2) / 2 + py * (11 if both else 0) - (0 if both else 4)
        edges.append({"from": e.source, "to": e.target, "label": e.label, "x1": round(x1, 1), "y1": round(y1, 1),
                      "x2": round(x2, 1), "y2": round(y2, 1), "lx": round(lx, 1), "ly": round(ly, 1)})
    return {"width": round(width), "height": round(height), "nodes": nodes, "edges": edges}


def _border(a: tuple[float, float, int, int], b: tuple[float, float, int, int]) -> tuple[float, float]:
    ax, ay, aw, ah = a
    cx, cy = ax + aw / 2, ay + ah / 2
    dx, dy = b[0] + b[2] / 2 - cx, b[1] + b[3] / 2 - cy
    if dx == 0 and dy == 0:
        return cx, cy
    t = min((aw / 2) / abs(dx) if dx else math.inf, (ah / 2) / abs(dy) if dy else math.inf)
    return cx + dx * t, cy + dy * t


# ---------------------------------------------------------------- SVG statici (riserva per l'esportazione)
_PALETTE = ["#2563eb", "#dc2626", "#059669", "#d97706", "#7c3aed", "#0891b2"]


def _esc(s: Any) -> str:
    return html.escape(html.unescape(str(s)), quote=True)      # il testo salvato ha già i tag neutralizzati: niente doppio escape


def _nice_ticks(lo: float, hi: float, n: int = 5) -> list[float]:
    span = hi - lo
    if span <= 0:
        return [lo]
    raw = span / n
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    t, out = math.ceil(lo / step) * step, []
    while t <= hi + 1e-9 * span:
        out.append(round(t, 10))
        t += step
    return out


def _fmt(v: float) -> str:
    return f"{v:.4g}"


def graph_bounds(g: dict) -> tuple[float, float, float, float]:
    xs = [p[0] for s in g["series"] for p in s["points"]]
    ys = [p[1] for s in g["series"] for p in s["points"] if p[1] is not None]
    x0, x1 = min(xs), max(xs)
    y0, y1 = min(ys), max(ys)
    if y1 - y0 < 1e-9:
        y0, y1 = y0 - 1, y1 + 1
    pad = (y1 - y0) * 0.06
    return x0, x1, y0 - pad, y1 + pad


def svg_graph(g: dict) -> str:
    W, H, L, R, T, B = 640, 380, 58, 18, 40, 52
    x0, x1, y0, y1 = graph_bounds(g)
    px = lambda x: L + (x - x0) / (x1 - x0) * (W - L - R)
    py = lambda y: H - B - (y - y0) / (y1 - y0) * (H - T - B)
    o = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" role="img" '
         f'aria-label="{_esc(g.get("title") or "Graph")}" font-family="Segoe UI, Arial, sans-serif" font-size="12">',
         f'<rect width="{W}" height="{H}" fill="#ffffff"/>']
    for t in _nice_ticks(x0, x1):
        o.append(f'<line x1="{px(t):.1f}" y1="{T}" x2="{px(t):.1f}" y2="{H - B}" stroke="#e5e7eb"/>'
                 f'<text x="{px(t):.1f}" y="{H - B + 16}" text-anchor="middle" fill="#374151">{_fmt(t)}</text>')
    for t in _nice_ticks(y0, y1):
        o.append(f'<line x1="{L}" y1="{py(t):.1f}" x2="{W - R}" y2="{py(t):.1f}" stroke="#e5e7eb"/>'
                 f'<text x="{L - 6}" y="{py(t) + 4:.1f}" text-anchor="end" fill="#374151">{_fmt(t)}</text>')
    o.append(f'<rect x="{L}" y="{T}" width="{W - L - R}" height="{H - T - B}" fill="none" stroke="#9ca3af"/>')
    for k, s in enumerate(g["series"]):
        col = _PALETTE[k % len(_PALETTE)]
        if s.get("style") == "scatter":
            o += [f'<circle cx="{px(x):.1f}" cy="{py(y):.1f}" r="3" fill="{col}"/>' for x, y in s["points"] if y is not None]
            continue
        d, pen = [], False
        for x, y in s["points"]:
            if y is None:
                pen = False
                continue
            d.append(f'{"L" if pen else "M"}{px(x):.1f},{py(y):.1f}')
            pen = True
        o.append(f'<path d="{" ".join(d)}" fill="none" stroke="{col}" stroke-width="2"/>')
    if g.get("title"):
        o.append(f'<text x="{L}" y="22" font-size="14" font-weight="600" fill="#111827">{_esc(g["title"])}</text>')
    if g.get("x_label"):
        o.append(f'<text x="{(L + W - R) / 2:.0f}" y="{H - 10}" text-anchor="middle" fill="#374151">{_esc(g["x_label"])}</text>')
    if g.get("y_label"):
        o.append(f'<text transform="translate(14 {(T + H - B) / 2:.0f}) rotate(-90)" text-anchor="middle" fill="#374151">{_esc(g["y_label"])}</text>')
    lx = W - R - 4
    for k, s in enumerate(g["series"]):
        if s.get("label"):
            o.append(f'<text x="{lx}" y="{T + 16 + 16 * k}" text-anchor="end" fill="{_PALETTE[k % len(_PALETTE)]}">{_esc(s["label"])} ━</text>')
    if g.get("basis", "illustrative") == "illustrative":
        o.append(f'<text x="{W - R}" y="22" text-anchor="end" font-size="11" fill="#b45309">Illustrative – not lecture data</text>')
    o.append("</svg>")
    return "".join(o)


def svg_diagram(d: dict) -> str:
    lay = d["layout"]
    W, H = lay["width"], lay["height"]
    o = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" role="img" '
         f'aria-label="{_esc(d.get("title") or "Diagram")}" font-family="Segoe UI, Arial, sans-serif" font-size="12">',
         '<defs><marker id="a" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto">'
         '<path d="M0,0 L8,4 L0,8 z" fill="#4b5563"/></marker></defs>', f'<rect width="{W}" height="{H}" fill="#ffffff"/>']
    for e in lay["edges"]:
        o.append(f'<line x1="{e["x1"]}" y1="{e["y1"]}" x2="{e["x2"]}" y2="{e["y2"]}" stroke="#4b5563" stroke-width="1.5" marker-end="url(#a)"/>')
        if e.get("label"):
            o.append(f'<text x="{e["lx"]}" y="{e["ly"]}" text-anchor="middle" fill="#374151" font-size="11">{_esc(e["label"])}</text>')
    for n in lay["nodes"]:
        o.append(f'<rect x="{n["x"]}" y="{n["y"]}" width="{n["w"]}" height="{n["h"]}" rx="8" fill="#eff6ff" stroke="#2563eb"/>')
        for k, line in enumerate(n["lines"]):
            o.append(f'<text x="{n["x"] + n["w"] / 2:.1f}" y="{n["y"] + 22 + 17 * k:.1f}" text-anchor="middle" fill="#111827">{_esc(line)}</text>')
    o.append("</svg>")
    return "".join(o)


# ---------------------------------------------------------------- Markdown derivato
def _mm(seconds: float | None) -> str:
    return clock(seconds) if seconds is not None else ""


def _basis_note(el: dict) -> str:
    return "Illustrative – not lecture data" if el.get("basis", "illustrative") == "illustrative" else "From the lecture"


def source_line(refs: list[str], photo_links: dict[int, str] | None = None) -> str:
    """Riga delle fonti; con `photo_links` i riferimenti `img:N` diventano link alla foto esportata (percorso relativo)."""
    def one(r: str) -> str:
        if photo_links and r.startswith("img:") and r[4:].isdigit() and int(r[4:]) in photo_links:
            return f"[`{r}`]({photo_links[int(r[4:])]})"
        return f"`{r}`"
    return "_Sources: " + ", ".join(one(r) for r in refs) + "_"


def _raster(make, el: dict) -> bytes | None:
    try:
        return make(el)
    except Exception:          # un font o un'immagine che non si può disegnare non deve bloccare l'esportazione del resto
        return None


def to_markdown(elements: list[dict], *, assets: dict[str, str | bytes] | None = None, folder: str = "notes_assets",
                key: str = "", photo_links: dict[int, str] | None = None) -> str:
    """Markdown dagli elementi. Con `assets` (dict da riempire: percorso relativo -> SVG come testo o PNG come byte) grafici e
    diagrammi diventano file SVG referenziati, con un PNG di riserva; senza, hanno una descrizione testuale (e una tabella di
    campioni per i grafici): il blocco resta leggibile ovunque."""
    from .rasterize import png_diagram, png_graph
    out: list[str] = []
    for n, el in enumerate(elements):
        t = el.get("type")
        if t == "paragraph":
            out.append(el["text"])
        elif t == "heading":
            out.append("#" * int(el.get("level", 3)) + " " + el["text"])
        elif t == "definition":
            out.append(f"**{el['term']}.** {el['text']}" + (f" _(at {_mm(el.get('at'))})_" if el.get("at") is not None else ""))
        elif t == "equation":
            body = f"$$\n{el['latex']}\n$$"
            if el.get("label"):
                body = f"**{el['label']}**\n\n{body}"
            out.append(body + (f"\n\n{el['explanation']}" if el.get("explanation") else ""))
        elif t == "derivation":
            parts = [f"**{el['title']}**"] if el.get("title") else []
            for s in el["steps"]:
                parts.append(f"$$\n{s['latex']}\n$$" + (f"\n\n_{s['comment']}_" if s.get("comment") else ""))
            out.append("\n\n".join(parts))
        elif t == "worked_example":
            parts = [f"**{el.get('title') or 'Worked example'}**", f"_Problem:_ {el['problem']}"]
            for i, s in enumerate(el["steps"], 1):
                parts.append(f"{i}. {s['text']}" + (f"\n\n   $${s['latex']}$$" if s.get("latex") else ""))
            if el.get("result"):
                parts.append(f"**Result:** {el['result']}")
            out.append("\n\n".join(parts))
        elif t == "graph":
            cap = el.get("caption") or ""
            head = f"**{el['title']}**" if el.get("title") else "**Graph**"
            if assets is not None:
                name = f"{key}g{n}.svg"
                assets[f"{folder}/{name}"] = svg_graph(el)
                png = _raster(png_graph, el)
                if png:
                    assets[f"{folder}/{key}g{n}.png"] = png
                fallback = f" [PNG version]({folder}/{key}g{n}.png)" if png else ""
                out.append(f"{head}\n\n![{(el.get('title') or 'Graph').replace(']', '')}]({folder}/{name})\n\n"
                           f"_{_basis_note(el)}._ {cap}{fallback}".rstrip())
            else:
                rows = ["| x | " + " | ".join(s.get("label") or f"series {i + 1}" for i, s in enumerate(el["series"])) + " |",
                        "|---|" + "---|" * len(el["series"])]
                base = el["series"][0]["points"]
                idx = sorted({round(i * (len(base) - 1) / 8) for i in range(9)})
                for i in idx:
                    cells = []
                    for s in el["series"]:
                        pts = s["points"]
                        j = min(i, len(pts) - 1)
                        cells.append("" if pts[j][1] is None else f"{pts[j][1]:.4g}")
                    rows.append(f"| {base[i][0]:.4g} | " + " | ".join(cells) + " |")
                axes = f" (x: {el.get('x_label') or 'x'}, y: {el.get('y_label') or 'y'})"
                out.append(f"{head}{axes}\n\n" + "\n".join(rows) + f"\n\n_{_basis_note(el)}._ {cap}".rstrip())
        elif t == "diagram":
            head = f"**{el['title']}**" if el.get("title") else "**Diagram**"
            cap = el.get("caption") or ""
            if assets is not None:
                name = f"{key}d{n}.svg"
                assets[f"{folder}/{name}"] = svg_diagram(el)
                png = _raster(png_diagram, el)
                if png:
                    assets[f"{folder}/{key}d{n}.png"] = png
                fallback = f" [PNG version]({folder}/{key}d{n}.png)" if png else ""
                out.append(f"{head}\n\n![{(el.get('title') or 'Diagram').replace(']', '')}]({folder}/{name})\n\n"
                           f"_{'Illustrative diagram' if el.get('basis', 'illustrative') == 'illustrative' else 'From the lecture'}._ {cap}{fallback}".rstrip())
            else:
                labels = {nd["id"]: nd["label"] for nd in el["nodes"]}
                lines = [f"- {labels[e['from']]} → {labels[e['to']]}" + (f" ({e['label']})" if e.get("label") else "") for e in el["edges"]]
                lone = [nd["label"] for nd in el["nodes"] if not any(nd["id"] in (e["from"], e["to"]) for e in el["edges"])]
                lines += [f"- {x}" for x in lone]
                out.append(f"{head}\n\n" + "\n".join(lines) + f"\n\n_{cap}_".rstrip("_ \n"))
        elif t == "table":
            rows = ["| " + " | ".join(el["columns"]) + " |", "|" + "---|" * len(el["columns"])]
            rows += ["| " + " | ".join(r) + " |" for r in el["rows"]]
            out.append((f"**{el['caption']}**\n\n" if el.get("caption") else "") + "\n".join(rows))
        elif t == "emphasis":
            who = {"professor": f"Professor, {_mm(el.get('at'))}", "slide": "Slide", "assistant": ""}[el.get("attribution", "assistant")]
            label = {"important": "Important", "exam": "Exam relevant", "warning": "Warning", "hint": "Hint"}[el.get("kind", "important")]
            out.append(f"> **{label}{' (' + who + ')' if who else ''}:** {el['text']}")
        elif t == "quotation":
            who = {"professor": "professor", "slide": "slide", "unknown": "speaker unknown"}[el.get("speaker", "professor")]
            out.append(f"> “{el['text']}” — {who}, {_mm(el['at'])}")
        elif t == "sources":
            out.append(source_line(el["refs"], photo_links))
        elif t == "summary":
            out.append("**Summary**\n\n" + "\n".join(f"- {p}" for p in el["points"]))
        elif t == "uncertainty":
            out.append(f"> **Uncertain:** {el['text']}" + (f" _({el['reason']})_" if el.get("reason") else "")
                       + (f" _[{_mm(el['at'])}]_" if el.get("at") is not None else ""))
    return "\n\n".join(out).strip()
