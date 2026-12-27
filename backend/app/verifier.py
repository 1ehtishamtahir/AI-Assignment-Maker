"""
Mandatory Programmatic Verification Layer, Internal Consistency Auditor, and Proofreader.

Provides:
  1. Deterministic Python solvers for:
     - Weighted Graph Search (Dijkstra h*, Admissibility, Consistency, Greedy Best-First, A*,
       exact divergence node, and edge-weight mutation re-evaluation).
     - N-Queens / Grid Constraint problems (exact row & abs(r1-r2)==abs(c1-c2) diagonal checks,
       exact attacking pair count h, and single-queen move re-evaluation).
  2. Sandboxed Python verification runner (AST-checked, stdlib math/heapq/itertools only)
     for general algorithmic/numerical questions.
  3. Post-generation Internal Consistency Audit catching table/prose contradictions,
     swapped h(n)/h*(n) columns, boolean column disagreements, summary count mismatches,
     leaked prose in table cells, and placeholder/artifact text.
  4. Typography & Proofreading pass replacing ASCII arrows/math with crisp Unicode and
     stripping stuttering/duplicate-word artifacts (e.g. "process ocess").
"""
from __future__ import annotations

import ast
import heapq
import io
import itertools
import math
import re
from contextlib import redirect_stdout
from typing import Any

# ---------------------------------------------------------------------------
# 1. Typography Normalization & Proofreading Pass
# ---------------------------------------------------------------------------

_LATEX_REPLACEMENTS = [
    (r"\\text\{([^}]*)\}", r"\1"),
    (r"\\mathrm\{([^}]*)\}", r"\1"),
    (r"\\mathbf\{([^}]*)\}", r"\1"),
    (r"\\rightarrow|\\to\b", "→"),
    (r"\\leftarrow", "←"),
    (r"\\leftrightarrow", "↔"),
    (r"\\implies|\\Rightarrow", "⇒"),
    (r"\\iff|\\Leftrightarrow", "⇔"),
    (r"\\leq|\\le\b", "≤"),
    (r"\\geq|\\ge\b", "≥"),
    (r"\\neq|\\ne\b", "≠"),
    (r"\\approx", "≈"),
    (r"\\times", "×"),
    (r"\\cdot", "·"),
    (r"\\pm", "±"),
    (r"\\infty", "∞"),
    (r"\\sum", "∑"),
    (r"\\alpha", "α"),
    (r"\\beta", "β"),
    (r"\\gamma", "γ"),
    (r"\\delta", "δ"),
    (r"\\theta", "θ"),
    (r"\\lambda", "λ"),
    (r"\\mu", "μ"),
    (r"\\pi", "π"),
    (r"\\sigma", "σ"),
    (r"\\Omega", "Ω"),
    (r"\\sqrt\{([^}]*)\}", r"√(\1)"),
    (r"\\frac\{([^}]*)\}\{([^}]*)\}", r"(\1)/(\2)"),
]

_COMMON_SHORT_WORDS = {
    "the", "and", "for", "are", "but", "not", "you", "all", "can", "her", "was", "one",
    "our", "out", "day", "get", "has", "him", "his", "how", "man", "new", "now", "old",
    "see", "two", "way", "who", "boy", "did", "its", "let", "put", "say", "she", "too",
    "use", "end", "row", "col", "set", "run", "add", "sum", "min", "max", "map", "not",
    "yes", "via", "per", "bit", "low", "top", "big", "few", "own", "any", "may", "far",
    "age", "act", "ask", "bad", "bar", "box", "car", "cut", "eat", "eye", "fit", "gap",
    "got", "key", "law", "lay", "led", "log", "lot", "met", "net", "nor", "odd", "off",
    "pay", "ran", "raw", "red", "sat", "saw", "ten", "try", "war", "win", "won", "yet",
    "able", "also", "area", "back", "base", "been", "best", "both", "call", "came",
    "case", "city", "come", "cost", "data", "does", "done", "down", "each", "edge",
    "else", "even", "ever", "fact", "fast", "find", "form", "four", "from", "full",
    "gave", "give", "goal", "goes", "good", "grid", "hand", "hard", "have", "head",
    "help", "here", "high", "hold", "home", "hour", "idea", "into", "item", "just",
    "keep", "kept", "kind", "knew", "know", "last", "late", "lead", "left", "less",
    "life", "line", "link", "list", "live", "load", "long", "look", "loss", "lost",
    "made", "main", "make", "many", "mark", "math", "mean", "meet", "mind", "mode",
    "more", "most", "move", "much", "must", "name", "near", "need", "next", "node",
    "none", "note", "once", "only", "open", "over", "page", "pair", "part", "pass",
    "past", "path", "plan", "play", "plus", "poor", "pull", "pure", "push", "rate",
    "read", "real", "rest", "rich", "rise", "risk", "road", "role", "room", "root",
    "rule", "safe", "said", "same", "save", "seed", "seek", "seem", "seen", "self",
    "send", "sent", "ship", "show", "side", "sign", "site", "size", "slow", "soft",
    "some", "soon", "sort", "spot", "star", "stay", "step", "stop", "such", "sure",
    "take", "talk", "task", "team", "tell", "term", "test", "text", "than", "that",
    "them", "then", "they", "thin", "this", "thus", "ties", "time", "told", "tone",
    "took", "tool", "tree", "true", "turn", "type", "unit", "upon", "used", "user",
    "uses", "vary", "very", "view", "wait", "walk", "want", "warm", "weak", "well",
    "went", "were", "west", "what", "when", "wide", "will", "with", "word", "work",
    "zero", "zone", "cess", "tion", "ment",
} - {"cess", "tion", "ment"}


def proofread_text(text: str) -> str:
    """
    Publication-grade cleanup pass (PRESERVES fenced code blocks verbatim!):
      - Converts raw LaTeX ($...$, \\rightarrow, \\text{...}) to crisp Unicode outside code blocks.
      - Converts raw ASCII arrows/inequalities (->, <=, >=, !=, <=>, =>) to Unicode outside code blocks.
      - Strips stray horizontal rules (--- / *** / ___).
      - Fixes broken heading wraps ("### 1\\n. Title" -> "### 1. Title").
      - Fixes exact adjacent duplicate words ("the the") and suffix-stutter artifacts ("process ocess").
      - Cleans broken spaces before punctuation.
    """
    if not text:
        return ""
    s = text.replace("\r\n", "\n")
    # Fix stray newline between heading number and dot (e.g. "### 1\n. Project")
    s = re.sub(r"^(#{2,3}\s+\d+)\s*\n\s*(\.\s+)", r"\1\2", s, flags=re.M)
    # Defensively ensure opening/closing triple-backtick fences ALWAYS sit on their own lines
    s = re.sub(r"([^\n`])(```[a-zA-Z0-9_-]*)", r"\1\n\2", s)
    s = re.sub(r"(^```[a-zA-Z0-9_-]*)[ \t]*\n", r"\1\n", s, flags=re.M)

    # Split out fenced code blocks so SQL/Kotlin/XML/Python/Java code is NEVER altered!
    fence_parts = re.split(r"(```[^\n]*\n[\s\S]*?```)", s)
    processed_parts: list[str] = []

    def _clean_math(m: re.Match) -> str:
        inner = m.group(1)
        for pat, rep in _LATEX_REPLACEMENTS:
            inner = re.sub(pat, rep, inner)
        inner = inner.replace(r"\%", "%").replace(r"\_", "_").replace(r"\,", " ")
        return inner.strip()

    def _clean_inline_dollar(m: re.Match) -> str:
        inner = m.group(1)
        # Do NOT strip $ signs from currency spans ($50,000 ... $12,000) or MIPS registers ($t1 ... $t2)
        if re.match(r"^\d", inner.strip()):
            return m.group(0)
        if re.match(r"^(?:[tTsSaAvV][0-9]|[sS]p|[fF]p|[rR]a|[gG]p|zero)\b", inner) and len(inner.split()) > 2:
            return m.group(0)
        if not re.search(r"[\\=^_<>+]|^[A-Za-z](?:\([A-Za-z0-9,]+\))?$|^[A-Za-z][–—\-][A-Za-z](?::\s*\d+)?$", inner.strip()):
            if len(inner.split()) > 3:
                return m.group(0)
        return _clean_math(m)

    for idx, part in enumerate(fence_parts):
        if idx % 2 == 1:
            # Inside fenced code block — fix only obvious LLM mid-identifier newline splits (e.g. Restaurant_\nID)
            fixed_code = re.sub(r"([A-Za-z0-9]+_)\n([A-Za-z0-9]+)", r"\1\2", part)
            # Ensure blank-line separation around code block so it never glues onto headings or tables
            if processed_parts and processed_parts[-1] and not processed_parts[-1].endswith("\n"):
                processed_parts[-1] += "\n"
            processed_parts.append(fixed_code + "\n")
            continue

        lead_nl = "\n" if part.startswith("\n") else ""
        trail_nl = "\n" if part.endswith("\n") else ""
        chunk = re.sub(r"\$\$(.+?)\$\$", _clean_math, part, flags=re.S)
        chunk = re.sub(
            r"(?<!\\)(?<!\()\$(?!\d|\))([^$\n]+?)(?<!\()\$(?!\d|\))",
            _clean_inline_dollar,
            chunk,
        )
        for pat, rep in _LATEX_REPLACEMENTS:
            chunk = re.sub(pat, rep, chunk)

        out_lines: list[str] = []
        for ln in chunk.splitlines():
            if re.fullmatch(r"\s*(?:-{3,}|\*{3,}|_{3,})\s*", ln):
                continue
            is_sep = "|" in ln and all(
                re.fullmatch(r":?-{2,}:?", c.strip())
                for c in ln.strip().strip("|").split("|")
                if c.strip()
            )
            if not is_sep:
                # Protect inline `code` spans from arrow/inequality replacement
                inline_segs = re.split(r"(`[^`\n]+`)", ln)
                fixed_segs: list[str] = []
                for si, seg in enumerate(inline_segs):
                    if si % 2 == 1:
                        fixed_segs.append(seg)
                        continue
                    seg = re.sub(r"\s*<->\s*", " ↔ ", seg)
                    seg = re.sub(r"\s*<=>\s*", " ⇔ ", seg)
                    seg = re.sub(r"(?<!-)\s*->\s*", " → ", seg)
                    seg = re.sub(r"\s*=>\s*", " ⇒ ", seg)
                    seg = re.sub(r"\s*<=\s*", " ≤ ", seg)
                    seg = re.sub(r"\s*>=\s*", " ≥ ", seg)
                    seg = re.sub(r"\s*!=\s*", " ≠ ", seg)
                    seg = re.sub(r"\s*\+/-\s*", " ± ", seg)
                    # Strip genuine duplicate words ("the the", "The the") but preserve ALL-CAPS opcodes ("and AND")
                    seg = re.sub(
                        r"\b(the|a|an|of|to|in|is|are|was|were|and|or|for|that|this|with|by|as|on|at|from|be|it)\s+(\1)\b",
                        lambda m: m.group(0) if (m.group(2).isupper() and not m.group(1).isupper()) else m.group(1),
                        seg,
                        flags=re.I,
                    )

                    tokens = re.split(r"(\s+)", seg)
                    cleaned_toks: list[str] = []
                    ti = 0
                    while ti < len(tokens):
                        tok = tokens[ti]
                        if (
                            ti + 2 < len(tokens)
                            and tokens[ti + 1].strip() == ""
                            and re.fullmatch(r"[A-Za-z]{5,}", tok)
                            and re.fullmatch(r"[a-z]{3,}[.,;:!?]?", tokens[ti + 2])
                        ):
                            nxt_raw = tokens[ti + 2]
                            punct = nxt_raw[-1] if nxt_raw[-1] in ".,;:!?" else ""
                            w1l = tok.lower()
                            w2l = nxt_raw[:-1] if punct else nxt_raw
                            if (
                                len(w2l) >= 3
                                and len(w2l) < len(w1l)
                                and w1l.endswith(w2l)
                                and w2l not in _COMMON_SHORT_WORDS
                            ):
                                cleaned_toks.append(tok + punct)
                                ti += 3
                                continue
                        cleaned_toks.append(tok)
                        ti += 1
                    seg = "".join(cleaned_toks)
                    fixed_segs.append(seg)
                ln = "".join(fixed_segs)

                if "|" not in ln:
                    ln = re.sub(r"(?<=\S)[ \t]{2,}(?=\S)", " ", ln)
                    ln = re.sub(r"\s+([,.;:!?])", r"\1", ln)
            out_lines.append(ln)

        processed_parts.append(lead_nl + "\n".join(out_lines) + trail_nl)

    res = "".join(processed_parts)
    res = re.sub(r"\n{3,}", "\n\n", res)
    return res.strip()


# ---------------------------------------------------------------------------
# 2. Deterministic Graph Search Solver (Greedy, A*, Dijkstra h*, Admissibility, Consistency)
# ---------------------------------------------------------------------------

def _parse_graph_problem(text: str) -> dict[str, Any] | None:
    """Extract weighted edges, heuristics h(n), start/goal, and edge mutations from question text."""
    # Extract edges like "S–A: 2", "S-A: 2", "A-C = 2", "S -> A: 2"
    edge_pat = re.compile(
        r"\b([A-Z][A-Z0-9]?)\s*(?:[–—\-]|->|→)\s*([A-Z][A-Z0-9]?)\s*(?::|=|,|\s+cost\s*=?)\s*(\d+(?:\.\d+)?)\b"
    )
    edges: list[tuple[str, str, float]] = []
    seen_pairs: set[tuple[str, str]] = set()
    directed = bool(re.search(r"\bdirected\b|one-way", text, re.I)) and not bool(
        re.search(r"\bundirected\b|two-way|bidirectional", text, re.I)
    )

    for m in edge_pat.finditer(text):
        u, v, w_str = m.group(1), m.group(2), m.group(3)
        if u == v:
            continue
        # Skip non-edge patterns like "CS-301" or "Q-1"
        if u in ("CS", "SE", "IT", "AI", "BS", "MS", "Q"):
            continue
        w = float(w_str)
        if w.is_integer():
            w = int(w)
        key = (u, v) if directed else tuple(sorted((u, v)))
        if key not in seen_pairs:
            seen_pairs.add(key)
            edges.append((u, v, w))

    # Extract heuristic values like "h(S) = 5", "h(A)=4"
    h_pat = re.compile(r"\bh\s*\(\s*([A-Z][A-Z0-9]?)\s*\)\s*=\s*(\d+(?:\.\d+)?)\b")
    heuristics: dict[str, int | float] = {}
    for m in h_pat.finditer(text):
        val = float(m.group(2))
        heuristics[m.group(1)] = int(val) if val.is_integer() else val

    # Also parse Markdown table rows like "| S | 5 |" if h(n) wasn't inline
    if not heuristics and re.search(r"\bh\s*\(\s*n\s*\)|heuristic", text, re.I):
        for ln in text.splitlines():
            if "|" not in ln:
                continue
            cells = [c.strip() for c in ln.strip().strip("|").split("|")]
            if len(cells) >= 2 and re.fullmatch(r"[A-Z][A-Z0-9]?", cells[0]) and re.fullmatch(r"\d+(?:\.\d+)?", cells[1]):
                val = float(cells[1])
                heuristics[cells[0]] = int(val) if val.is_integer() else val

    if len(edges) < 2:
        return None

    nodes = sorted({u for u, _, _ in edges} | {v for _, v, _ in edges} | set(heuristics.keys()))

    # Identify goal FIRST, then start (NEVER allow start == goal!)
    goal_m = re.search(r"\b(?:goal\s*(?:node|state)?|to\s+(?:the\s+)?goal(?:\s+node)?)\s+([A-Z][A-Z0-9]?)\b", text, re.I)
    if not goal_m:
        goal_m = re.search(r"\bto\s+([A-Z][A-Z0-9]?)\b", text)
    goal = (
        goal_m.group(1)
        if (goal_m and goal_m.group(1) in nodes)
        else (
            "G"
            if "G" in nodes
            else next((n for n, hv in heuristics.items() if hv == 0), nodes[-1])
        )
    )

    non_goal_nodes = [n for n in nodes if n != goal]
    edge_order_nodes = []
    for eu, ev, _ in edges:
        for cand in (eu, ev):
            if cand != goal and cand not in edge_order_nodes:
                edge_order_nodes.append(cand)

    start_m = re.search(r"\b(?:start(?:ing)?\s*(?:node|state)?|from\s+(?:node\s+)?)\s*([A-Z][A-Z0-9]?)\b", text, re.I)
    if start_m and start_m.group(1) in non_goal_nodes:
        start = start_m.group(1)
    elif "S" in non_goal_nodes:
        start = "S"
    elif edge_order_nodes:
        start = edge_order_nodes[0]
    else:
        start = non_goal_nodes[0] if non_goal_nodes else nodes[0]

    asks_search_run = bool(re.search(r"\b(?:run\s+greedy|run\s+a\*|greedy\s+best-first|a\*\s+search\s+from|from\s+[A-Z]\s+to\s+[A-Z])\b", text, re.I))

    # Detect edge-weight mutation (e.g. "Increase edge S–B from 4 to 5" or "increase the cost of edge S-B by 1 (from 4 to 5)")
    mutations: list[dict[str, Any]] = []
    mut_pat = re.compile(
        r"(?:increase|change|set|decrease|update)[^.\n]*?\bedge\s+([A-Z][A-Z0-9]?)\s*[–—\-→]\s*([A-Z][A-Z0-9]?)[^.\n]*?(?:from\s+(\d+(?:\.\d+)?)\s+to\s+(\d+(?:\.\d+)?)|by\s+(\d+(?:\.\d+)?))",
        re.I,
    )
    for m in mut_pat.finditer(text):
        u, v = m.group(1), m.group(2)
        if m.group(4):
            nv = float(m.group(4))
            mutations.append({"u": u, "v": v, "new_weight": int(nv) if nv.is_integer() else nv})
        elif m.group(5):
            delta = float(m.group(5))
            old_w = next((w for eu, ev, w in edges if {eu, ev} == {u, v}), None)
            if old_w is not None:
                sign = -1 if "decrease" in m.group(0).lower() else 1
                nv = old_w + sign * delta
                mutations.append({"u": u, "v": v, "new_weight": int(nv) if float(nv).is_integer() else nv})

    return {
        "nodes": nodes,
        "edges": edges,
        "directed": directed,
        "heuristics": heuristics,
        "start": start,
        "goal": goal,
        "asks_search_run": asks_search_run,
        "mutations": mutations,
    }


def _build_adj(edges: list[tuple[str, str, int | float]], directed: bool) -> dict[str, list[tuple[str, int | float]]]:
    adj: dict[str, list[tuple[str, int | float]]] = {}
    for u, v, w in edges:
        adj.setdefault(u, []).append((v, w))
        if not directed:
            adj.setdefault(v, []).append((u, w))
        else:
            adj.setdefault(v, [])
    for k in adj:
        adj[k].sort(key=lambda x: x[0])
    return adj


def _dijkstra_to_goal(
    nodes: list[str], edges: list[tuple[str, str, int | float]], directed: bool, goal: str
) -> dict[str, int | float]:
    """Compute exact shortest-path distance h*(n) from every node n to goal."""
    rev_adj: dict[str, list[tuple[str, int | float]]] = {n: [] for n in nodes}
    for u, v, w in edges:
        rev_adj.setdefault(v, []).append((u, w))
        if not directed:
            rev_adj.setdefault(u, []).append((v, w))

    dist: dict[str, int | float] = {goal: 0}
    pq: list[tuple[int | float, str]] = [(0, goal)]
    while pq:
        d, cur = heapq.heappop(pq)
        if d > dist.get(cur, math.inf):
            continue
        for prev, w in rev_adj.get(cur, []):
            nd = d + w
            if nd < dist.get(prev, math.inf):
                dist[prev] = int(nd) if float(nd).is_integer() else nd
                heapq.heappush(pq, (dist[prev], prev))
    return dist


def _run_greedy(
    adj: dict[str, list[tuple[str, int | float]]],
    heuristics: dict[str, int | float],
    start: str,
    goal: str,
) -> dict[str, Any]:
    """Deterministic Greedy Best-First Search (lowest h(n), alphabetical tie-break)."""
    visited: set[str] = set()
    parent: dict[str, str | None] = {start: None}
    pq: list[tuple[int | float, str]] = [(heuristics.get(start, 0), start)]
    in_frontier: set[str] = {start}
    trace: list[dict[str, Any]] = []

    while pq:
        h_val, cur = heapq.heappop(pq)
        if cur in visited:
            continue
        visited.add(cur)
        if cur == goal:
            trace.append({"step": len(trace) + 1, "expanded": cur, "h": h_val, "frontier_after": "GOAL REACHED"})
            break
        for nb, _ in adj.get(cur, []):
            if nb not in visited and nb not in in_frontier:
                parent[nb] = cur
                in_frontier.add(nb)
                heapq.heappush(pq, (heuristics.get(nb, 0), nb))
        remaining = sorted({(hv, n) for hv, n in pq if n not in visited})
        trace.append({
            "step": len(trace) + 1,
            "expanded": cur,
            "h": h_val,
            "frontier_after": ", ".join(f"{n}(h={hv})" for hv, n in remaining) or "empty",
        })

    if goal not in visited:
        return {"found": False, "path": [], "cost": None, "trace": trace}

    path = []
    node: str | None = goal
    while node is not None:
        path.append(node)
        node = parent.get(node)
    path.reverse()

    edge_map = {(u, v): w for u, nbs in adj.items() for v, w in nbs}
    step_costs = [edge_map[(path[i], path[i + 1])] for i in range(len(path) - 1)]
    total = sum(step_costs)
    return {
        "found": True,
        "path": path,
        "path_str": " → ".join(path),
        "step_costs": step_costs,
        "cost": int(total) if float(total).is_integer() else total,
        "trace": trace,
    }


def _run_astar(
    adj: dict[str, list[tuple[str, int | float]]],
    heuristics: dict[str, int | float],
    start: str,
    goal: str,
) -> dict[str, Any]:
    """Deterministic A* Search (lowest f(n) = g(n) + h(n), alphabetical tie-break)."""
    g_score: dict[str, int | float] = {start: 0}
    parent: dict[str, str | None] = {start: None}
    closed: set[str] = set()
    open_nodes: dict[str, tuple[int | float, int | float, int | float]] = {
        start: (heuristics.get(start, 0), 0, heuristics.get(start, 0))
    }
    trace: list[dict[str, Any]] = []

    while open_nodes:
        # Pick lowest f, tie-break alphabetically by node name
        cur = min(open_nodes.keys(), key=lambda n: (open_nodes[n][0], n))
        f_cur, g_cur, h_cur = open_nodes.pop(cur)
        closed.add(cur)
        if cur == goal:
            trace.append({
                "step": len(trace) + 1,
                "expanded": cur,
                "g": g_cur,
                "h": h_cur,
                "f": f_cur,
                "frontier_after": "GOAL REACHED",
            })
            break
        for nb, w in adj.get(cur, []):
            if nb in closed:
                continue
            tentative_g = g_cur + w
            if tentative_g < g_score.get(nb, math.inf):
                tg = int(tentative_g) if float(tentative_g).is_integer() else tentative_g
                g_score[nb] = tg
                parent[nb] = cur
                hv = heuristics.get(nb, 0)
                fv = tg + hv
                open_nodes[nb] = (int(fv) if float(fv).is_integer() else fv, tg, hv)
        fr_items = sorted(open_nodes.items(), key=lambda kv: (kv[1][0], kv[0]))
        trace.append({
            "step": len(trace) + 1,
            "expanded": cur,
            "g": g_cur,
            "h": h_cur,
            "f": f_cur,
            "frontier_after": ", ".join(f"{n}(g={gv},h={hv},f={fv})" for n, (fv, gv, hv) in fr_items) or "empty",
        })

    if goal not in closed:
        return {"found": False, "path": [], "cost": None, "trace": trace}

    path = []
    node: str | None = goal
    while node is not None:
        path.append(node)
        node = parent.get(node)
    path.reverse()
    cost = g_score[goal]
    edge_map = {(u, v): w for u, nbs in adj.items() for v, w in nbs}
    step_costs = [edge_map[(path[i], path[i + 1])] for i in range(len(path) - 1)]
    return {
        "found": True,
        "path": path,
        "path_str": " → ".join(path),
        "step_costs": step_costs,
        "cost": int(cost) if float(cost).is_integer() else cost,
        "trace": trace,
    }


def solve_graph_problem(text: str) -> dict[str, Any] | None:
    prob = _parse_graph_problem(text)
    if not prob:
        return None
    adj = _build_adj(prob["edges"], prob["directed"])
    h = prob["heuristics"]
    h_star = _dijkstra_to_goal(prob["nodes"], prob["edges"], prob["directed"], prob["goal"])

    admissibility_rows = []
    inadmissible_nodes = []
    for n in prob["nodes"]:
        if n in h and n in h_star:
            ok = h[n] <= h_star[n]
            admissibility_rows.append({"node": n, "h": h[n], "h_star": h_star[n], "admissible": ok})
            if not ok:
                inadmissible_nodes.append(n)

    consistency_violations = []
    for u, v, w in prob["edges"]:
        pairs = [(u, v)] if prob["directed"] else [(u, v), (v, u)]
        for a, b in pairs:
            if a in h and b in h and h[a] > w + h[b]:
                consistency_violations.append({"from": a, "to": b, "h_from": h[a], "cost": w, "h_to": h[b]})

    greedy = _run_greedy(adj, h, prob["start"], prob["goal"]) if h else None
    astar = _run_astar(adj, h, prob["start"], prob["goal"]) if h else None

    divergence_node = None
    if greedy and astar and greedy["found"] and astar["found"]:
        gp, ap = greedy["path"], astar["path"]
        for i in range(min(len(gp), len(ap)) - 1):
            if gp[i] == ap[i] and gp[i + 1] != ap[i + 1]:
                divergence_node = gp[i]
                break

    mutation_results = []
    for mut in prob["mutations"]:
        new_edges = []
        for eu, ev, ew in prob["edges"]:
            if (prob["directed"] and eu == mut["u"] and ev == mut["v"]) or (
                not prob["directed"] and {eu, ev} == {mut["u"], mut["v"]}
            ):
                new_edges.append((eu, ev, mut["new_weight"]))
            else:
                new_edges.append((eu, ev, ew))
        m_adj = _build_adj(new_edges, prob["directed"])
        m_greedy = _run_greedy(m_adj, h, prob["start"], prob["goal"]) if h else None
        m_astar = _run_astar(m_adj, h, prob["start"], prob["goal"]) if h else None
        mutation_results.append({
            "edge": f"{mut['u']}–{mut['v']}",
            "new_weight": mut["new_weight"],
            "greedy": m_greedy,
            "astar": m_astar,
            "greedy_path_changed": bool(greedy and m_greedy and greedy["path"] != m_greedy["path"]),
            "greedy_cost_changed": bool(greedy and m_greedy and greedy["cost"] != m_greedy["cost"]),
        })

    return {
        "type": "graph_search",
        "start": prob["start"],
        "goal": prob["goal"],
        "directed": prob["directed"],
        "asks_search_run": prob["asks_search_run"],
        "heuristics": h,
        "h_star": h_star,
        "admissibility": {
            "is_admissible": len(inadmissible_nodes) == 0,
            "inadmissible_nodes": inadmissible_nodes,
            "rows": admissibility_rows,
        },
        "consistency": {
            "is_consistent": len(consistency_violations) == 0,
            "violations": consistency_violations,
        },
        "greedy": greedy,
        "astar": astar,
        "divergence_node": divergence_node,
        "mutations": mutation_results,
    }


# ---------------------------------------------------------------------------
# 3. Deterministic N-Queens / Grid Constraint Solver
# ---------------------------------------------------------------------------

def _eval_nqueens(board: list[int]) -> dict[str, Any]:
    """board[i] is 1-based row of queen in 1-based column (i+1)."""
    pairs = []
    attacking_pairs = []
    n = len(board)
    for i in range(n):
        for j in range(i + 1, n):
            c1, r1 = i + 1, board[i]
            c2, r2 = j + 1, board[j]
            same_row = r1 == r2
            row_diff = abs(r1 - r2)
            col_diff = abs(c1 - c2)
            same_diag = row_diff == col_diff
            attacking = same_row or same_diag
            rec = {
                "q1": f"Q{c1} ({c1},{r1})",
                "q2": f"Q{c2} ({c2},{r2})",
                "c1": c1, "r1": r1, "c2": c2, "r2": r2,
                "same_row": same_row,
                "row_diff": row_diff,
                "col_diff": col_diff,
                "same_diag": same_diag,
                "attacking": attacking,
            }
            pairs.append(rec)
            if attacking:
                attacking_pairs.append(rec)
    return {"board": board, "n": n, "h": len(attacking_pairs), "pairs": pairs, "attacking_pairs": attacking_pairs}


def solve_nqueens_problem(text: str) -> dict[str, Any] | None:
    if not re.search(r"\bqueen|n-queen|\d-queen", text, re.I):
        return None

    board: list[int] | None = None
    # Pattern 1: explicit bracketed/parenthesized list like [2, 4, 1, 3] or (2, 4, 6, 1, 3, 5)
    m = re.search(r"(?:board|state|configuration|rows?|positions?)\s*(?:is|=|:)?\s*[\[\(]\s*(\d+(?:\s*,\s*\d+){3,11})\s*[\]\)]", text, re.I)
    if m:
        board = [int(x.strip()) for x in m.group(1).split(",")]

    # Pattern 2: "column 1: row 2" or "col 1 -> 2" pairs
    if not board:
        col_rows: dict[int, int] = {}
        for cm in re.finditer(r"\b(?:col(?:umn)?|Q)\s*(\d+)\s*(?:[:=\-→]|is\s+in\s+row|in\s+row|row)\s*(?:row\s*)?(\d+)\b", text, re.I):
            col_rows[int(cm.group(1))] = int(cm.group(2))
        if len(col_rows) >= 4:
            n = max(col_rows.keys())
            if all(c in col_rows for c in range(1, n + 1)):
                board = [col_rows[c] for c in range(1, n + 1)]

    # Pattern 3: Markdown row table "| Column | 1 | 2 | 3 | 4 |" / "| Row | 2 | 4 | 1 | 3 |"
    if not board:
        for ln in text.splitlines():
            if "|" in ln and re.search(r"\brow\b", ln, re.I):
                nums = [int(c.strip()) for c in ln.strip().strip("|").split("|")[1:] if re.fullmatch(r"\d+", c.strip())]
                if len(nums) >= 4:
                    board = nums
                    break

    if not board:
        return None

    initial = _eval_nqueens(board)
    move_res = None
    mm = re.search(r"move\s+(?:the\s+)?queen\s+in\s+col(?:umn)?\s*(\d+)\s+to\s+row\s*(\d+)", text, re.I)
    if mm:
        mc, mr = int(mm.group(1)), int(mm.group(2))
        if 1 <= mc <= len(board):
            new_board = list(board)
            new_board[mc - 1] = mr
            after = _eval_nqueens(new_board)
            verdict = (
                "improved" if after["h"] < initial["h"]
                else "got worse" if after["h"] > initial["h"]
                else "stayed the same"
            )
            involved_pairs = [p for p in after["pairs"] if p["c1"] == mc or p["c2"] == mc]
            move_res = {
                "column": mc,
                "new_row": mr,
                "new_board": new_board,
                "new_h": after["h"],
                "verdict": verdict,
                "involved_pairs": involved_pairs,
                "attacking_pairs": after["attacking_pairs"],
            }

    return {"type": "nqueens", "initial": initial, "move": move_res}


# ---------------------------------------------------------------------------
# 3b. Deterministic SQL / Database Schema Verifier
# ---------------------------------------------------------------------------

def extract_schema_identifiers(context_text: str) -> dict[str, Any]:
    """Extract exact table names and column names from pipe tables, Table(col1, col2), or Table: X / Columns: ..."""
    tables: dict[str, set[str]] = {}
    skip_tables = {"table", "entity", "relation", "field", "column", "attribute", "step", "node", "algorithm", "scenario", "database"}
    skip_cols = {"field", "column", "attribute", "type", "rules", "description", "constraint", "constraints", "pk", "fk"}
    text = context_text or ""

    # Pattern 1: Pipe-delimited schema tables (| TABLE | FIELD | TYPE | RULES |)
    for ln in text.splitlines():
        if "|" not in ln:
            continue
        cells = [c.strip() for c in ln.strip().strip("|").split("|")]
        if len(cells) >= 3:
            tname, cname = cells[0], cells[1]
            if (
                re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{1,40}", tname)
                and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{1,40}", cname)
                and tname.lower() not in skip_tables
                and cname.lower() not in skip_cols
            ):
                tables.setdefault(tname, set()).add(cname)

    # Pattern 2: Relational notation "Table: RESTAURANT (Restaurant_ID, Restaurant_Name, City, Rating)"
    for m in re.finditer(
        r"(?:Table|Entity|Relation)\s*[:\-]?\s*`?([A-Za-z][A-Za-z0-9_]{1,40})`?\s*\(([^)\n]{3,400})\)",
        text,
        re.I,
    ):
        tname = m.group(1).strip()
        if tname.lower() in skip_tables:
            continue
        for raw_c in m.group(2).split(","):
            cname = re.split(r"[\s:(]", raw_c.strip().strip("`"))[0]
            if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{1,40}", cname) and cname.lower() not in skip_cols:
                tables.setdefault(tname, set()).add(cname)

    # Pattern 3: Two-line "Table: RESTAURANT\nColumns: Restaurant_ID, Restaurant_Name, City, Rating"
    for m in re.finditer(
        r"(?:Table|Entity|Relation)\s*[:\-]\s*`?([A-Za-z][A-Za-z0-9_]{1,40})`?\s*\n\s*(?:Columns?|Fields?|Attributes?)\s*[:\-]\s*([^\n]{3,400})",
        text,
        re.I,
    ):
        tname = m.group(1).strip()
        if tname.lower() in skip_tables:
            continue
        for raw_c in m.group(2).split(","):
            cname = re.split(r"[\s:(]", raw_c.strip().strip("`"))[0]
            if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{1,40}", cname) and cname.lower() not in skip_cols:
                tables.setdefault(tname, set()).add(cname)

    norm_tables = {k: sorted(v) for k, v in tables.items() if v}
    flat_cols = sorted({c for cols in norm_tables.values() for c in cols})
    return {"tables": norm_tables, "columns": flat_cols}


def audit_sql_against_schema(text: str, schema_info: dict[str, Any]) -> list[str]:
    """Catch hallucinated SQL column names or missing SQL code blocks when an assignment defines a DB schema."""
    errors: list[str] = []
    tables = schema_info.get("tables") or {}
    if not tables:
        return errors

    # Check if SQL statements were written as raw unfenced text instead of ```sql blocks
    prose_only = re.sub(r"```[^\n]*\n[\s\S]*?```", "", text)
    if re.search(r"^\s*(?:CREATE\s+TABLE|ALTER\s+TABLE|INSERT\s+INTO|SELECT\s+.+\s+FROM|UPDATE\s+\w+\s+SET|DELETE\s+FROM)\b", prose_only, re.I | re.M):
        errors.append("Contains raw unfenced SQL statements in prose — wrap every SQL query inside a ```sql code block.")

    # Check for commonly hallucinated column abbreviations (e.g. RestaurantID instead of Restaurant_ID)
    # Inspect fenced SQL blocks AND any raw unfenced SQL statements
    all_cols_lower = {c.lower() for cols in tables.values() for c in cols}
    sql_blocks = re.findall(r"```(?:sql)?\n([\s\S]*?)```", text, re.I)
    if not sql_blocks and re.search(r"\b(?:CREATE\s+TABLE|SELECT\s+|INSERT\s+INTO|ALTER\s+TABLE)\b", text, re.I):
        sql_blocks = [text]
    for blk in sql_blocks:
        for tname, cols in tables.items():
            if re.search(rf"\b{re.escape(tname)}\b", blk, re.I):
                for col in cols:
                    if "_" in col:
                        no_underscore = col.replace("_", "")
                        if (
                            no_underscore.lower() not in all_cols_lower
                            and re.search(rf"\b{re.escape(no_underscore)}\b", blk, re.I)
                        ):
                            errors.append(
                                f"SQL query used '{no_underscore}' instead of the exact schema column '{col}' from table {tname}."
                            )
    return errors


# ---------------------------------------------------------------------------
# 4. Safe Python Verification Sandbox (for general math/algorithmic questions)
# ---------------------------------------------------------------------------

_SAFE_MODULES = {"math", "heapq", "itertools", "fractions", "statistics", "collections"}
_SAFE_BUILTINS = {
    "abs": abs, "all": all, "any": any, "bool": bool, "dict": dict, "enumerate": enumerate,
    "float": float, "frozenset": frozenset, "int": int, "len": len, "list": list, "max": max,
    "min": min, "pow": pow, "print": print, "range": range, "reversed": reversed, "round": round,
    "set": set, "sorted": sorted, "str": str, "sum": sum, "tuple": tuple, "zip": zip,
}


def safe_exec_python(code: str) -> str:
    """Execute a pure-Python math/logic verification snippet safely (no IO, OS, or unsafe imports)."""
    tree = ast.parse(code, mode="exec")
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] not in _SAFE_MODULES:
                    raise ValueError(f"Disallowed import: {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            if not node.module or node.module.split(".")[0] not in _SAFE_MODULES:
                raise ValueError(f"Disallowed import from: {node.module}")
        elif isinstance(node, ast.Attribute) and node.attr.startswith("__"):
            raise ValueError(f"Disallowed dunder access: {node.attr}")
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id in ("open", "exec", "eval", "compile", "__import__", "input", "globals", "locals"):
                raise ValueError(f"Disallowed call: {node.func.id}")

    def _safe_import(name, globals=None, locals=None, fromlist=(), level=0):
        root = name.split(".")[0]
        if root not in _SAFE_MODULES:
            raise ImportError(f"Blocked module: {name}")
        return __import__(name, globals, locals, fromlist, level)

    env: dict[str, Any] = {"__builtins__": {**_SAFE_BUILTINS, "__import__": _safe_import}}
    buf = io.StringIO()
    with redirect_stdout(buf):
        exec(compile(tree, "<verifier>", "exec"), env, env)
    return buf.getvalue().strip()[:4000]


# ---------------------------------------------------------------------------
# 5. Unified Ground-Truth Computation & Prompt Formatting
# ---------------------------------------------------------------------------

def compute_verified_ground_truth(source_text: str, shared_context: str = "") -> dict[str, Any]:
    """Run all deterministic Python verifiers against a question's source text + shared scenario/schema."""
    combined = (shared_context + "\n\n" + source_text).strip() if shared_context else source_text
    results: dict[str, Any] = {"solvers": [], "summary_block": ""}
    blocks: list[str] = []

    schema_info = extract_schema_identifiers(combined)
    if schema_info["tables"]:
        results["sql_schema"] = schema_info
        results["solvers"].append("sql_schema")
        s_lines = [
            "=== VERIFIED DATABASE SCHEMA (USE THESE EXACT TABLE & COLUMN NAMES — DO NOT RENAME OR ABBREVIATE) ==="
        ]
        for tname, cols in schema_info["tables"].items():
            s_lines.append(f"  - Table `{tname}` exact columns: {', '.join(cols)}")
        blocks.append("\n".join(s_lines))

    g = solve_graph_problem(source_text)
    if g:
        results["graph"] = g
        results["solvers"].append("graph_search")
        lines = [
            "=== PROGRAMMATICALLY VERIFIED GRAPH SEARCH GROUND TRUTH (100% EXACT — DO NOT CONTRADICT) ===",
            f"Start: {g['start']}, Goal: {g['goal']}, Directed: {g['directed']}",
            "Exact shortest-path costs h*(n) via Dijkstra: "
            + ", ".join(f"h*({n}) = {c}" for n, c in sorted(g["h_star"].items())),
        ]
        if g["admissibility"]["rows"]:
            lines.append("Admissibility check (h(n) ≤ h*(n)):")
            for r in g["admissibility"]["rows"]:
                verdict = "Admissible (Yes)" if r["admissible"] else "NOT Admissible (No — violates h(n) ≤ h*(n))"
                lines.append(f"  - Node {r['node']}: h({r['node']}) = {r['h']}, h*({r['node']}) = {r['h_star']} → {verdict}")
            lines.append(
                f"Overall Admissibility Verdict: {'ADMISSIBLE' if g['admissibility']['is_admissible'] else 'NOT ADMISSIBLE (violated at: ' + ', '.join(g['admissibility']['inadmissible_nodes']) + ')'}"
            )
        if g["consistency"]["violations"]:
            lines.append("Consistency Violations (h(u) > c(u,v) + h(v)):")
            for v in g["consistency"]["violations"]:
                lines.append(f"  - Edge {v['from']} → {v['to']}: h({v['from']})={v['h_from']} > {v['cost']} + h({v['to']})={v['h_to']}")
        else:
            lines.append("Overall Consistency Verdict: CONSISTENT (all edges satisfy h(u) ≤ c(u,v) + h(v))")

        if g["greedy"] and g["greedy"]["found"]:
            gr = g["greedy"]
            lines.append(f"Greedy Best-First Search Final Path: {gr['path_str']} | True Cost: {' + '.join(map(str, gr['step_costs']))} = {gr['cost']}")
            for t in gr["trace"]:
                lines.append(f"  Greedy Step {t['step']}: Expand {t['expanded']} (h={t['h']}) | Frontier: {t['frontier_after']}")
        if g["astar"] and g["astar"]["found"]:
            as_ = g["astar"]
            lines.append(f"A* Search Optimal Path: {as_['path_str']} | Optimal Cost: {' + '.join(map(str, as_['step_costs']))} = {as_['cost']}")
            for t in as_["trace"]:
                lines.append(f"  A* Step {t['step']}: Expand {t['expanded']} (g={t['g']}, h={t['h']}, f={t['f']}) | Frontier: {t['frontier_after']}")
        if g["divergence_node"]:
            lines.append(f"EXACT DIVERGENCE NODE where Greedy went wrong: Node {g['divergence_node']} (NOT any later node).")
        for mut in g["mutations"]:
            mg = mut["greedy"]
            if mg and mg["found"]:
                lines.append(
                    f"After changing edge {mut['edge']} to {mut['new_weight']}: "
                    f"Greedy path = {mg['path_str']} (Path changed? {'Yes' if mut['greedy_path_changed'] else 'No'}), "
                    f"New Greedy True Cost = {' + '.join(map(str, mg['step_costs']))} = {mg['cost']} "
                    f"(Cost changed? {'Yes' if mut['greedy_cost_changed'] else 'No'})."
                )
        blocks.append("\n".join(lines))

    nq = solve_nqueens_problem(source_text)
    if nq:
        results["nqueens"] = nq
        results["solvers"].append("nqueens")
        ini = nq["initial"]
        lines = [
            "=== PROGRAMMATICALLY VERIFIED N-QUEENS GROUND TRUTH (100% EXACT — DO NOT CONTRADICT) ===",
            f"Initial Board (col 1..{ini['n']} -> row): {ini['board']}",
            f"EXACT Initial Attacking Pair Count h = {ini['h']}",
            "All pairs check (Same Row: r1 == r2; Same Diagonal: |r1 - r2| == |c1 - c2|; Attacking = Row OR Diagonal):",
        ]
        for p in ini["pairs"]:
            lines.append(
                f"  - {p['q1']} vs {p['q2']}: Same Row={'Yes' if p['same_row'] else 'No'}, "
                f"|Δr|={p['row_diff']} vs |Δc|={p['col_diff']} → Diagonal={'Yes' if p['same_diag'] else 'No'}, "
                f"Attacking={'Yes' if p['attacking'] else 'No'}"
            )
        if nq["move"]:
            mv = nq["move"]
            lines.append(f"After moving Queen in col {mv['column']} to row {mv['new_row']}: New Board = {mv['new_board']}")
            lines.append(f"EXACT New Attacking Pair Count h = {mv['new_h']} → Verdict: {mv['verdict']}")
            lines.append(f"Pairs involving col {mv['column']}:")
            for p in mv["involved_pairs"]:
                lines.append(
                    f"  - {p['q1']} vs {p['q2']}: Same Row={'Yes' if p['same_row'] else 'No'}, "
                    f"|Δr|={p['row_diff']} vs |Δc|={p['col_diff']} → Diagonal={'Yes' if p['same_diag'] else 'No'}, "
                    f"Attacking={'Yes' if p['attacking'] else 'No'}"
                )
        blocks.append("\n".join(lines))

    results["summary_block"] = "\n\n".join(blocks)
    return results


# ---------------------------------------------------------------------------
# 6. Post-Generation Internal Consistency & QA Audit
# ---------------------------------------------------------------------------

def _extract_markdown_tables(text: str) -> list[list[list[str]]]:
    lines = text.splitlines()
    tables: list[list[list[str]]] = []
    i = 0
    while i < len(lines):
        if "|" in lines[i] and lines[i].count("|") >= 2:
            rows: list[list[str]] = []
            while i < len(lines) and "|" in lines[i]:
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if not all(re.fullmatch(r":?-{2,}:?", c or "") for c in cells):
                    rows.append(cells)
                i += 1
            if len(rows) >= 2:
                tables.append(rows)
        else:
            i += 1
    return tables


def _yn(val: str) -> bool | None:
    v = re.sub(r"[\*`]", "", val).strip().lower()
    if v in ("yes", "true", "y", "1", "attack", "attacking", "admissible"):
        return True
    if v in ("no", "false", "n", "0", "none", "not attacking", "not admissible", "inadmissible"):
        return False
    if v.startswith("yes"):
        return True
    if v.startswith("no"):
        return False
    return None


def _first_num(val: str) -> float | None:
    m = re.search(r"-?\d+(?:\.\d+)?", val)
    return float(m.group(0)) if m else None


def audit_section_output(text: str, ground_truth: dict[str, Any] | None = None) -> list[str]:
    """
    Deterministic QA audit run after LLM generation and before DOCX/PDF export.
    Returns a list of blocking failure messages (empty list == 100% QA PASS).
    """
    errors: list[str] = []
    clean = (text or "").strip()
    if not clean:
        return ["Section content is empty."]

    # 1. Placeholder & leaked raw artifact checks (skip fenced code blocks & currency amounts like $36,363 + $41,322!)
    prose_only = re.sub(r"```[^\n]*\n[\s\S]*?```", "", clean)
    if re.search(r"right-click and select Update Field|\[Insert [^\]]+\]|\bTODO\b|\bTBD\b|_____", prose_only, re.I):
        errors.append("Contains unfilled placeholder text or raw field instructions.")
    if re.search(r"(?<!\\)(?<!\()\$(?!\d|\))(?!(?:[tTsSaAvV][0-9]|[sS]p|[fF]p|[rR]a|[gG]p)\b)[^$\n|]{1,80}(?<!\()\$(?!\d|\))|\\rightarrow|\\implies|\\text\{|\\frac\{", prose_only):
        errors.append("Contains raw LaTeX syntax instead of clean Unicode math.")
    if re.search(r"^\s*(?:SUBMITTED\s+TO|ASSIGNMENT\s+NO\.|UNIVERSITY\s+OF)\b", prose_only, re.I | re.M):
        errors.append("Leaked cover-page header inside section body.")

    # 2. Table structure & internal consistency audits
    tables = _extract_markdown_tables(clean)
    for t_idx, rows in enumerate(tables, start=1):
        headers = [h.replace("**", "").replace("`", "").strip().lower() for h in rows[0]]
        # Check for leaked narrative prose inside table cells
        for r_idx, row in enumerate(rows[1:], start=1):
            if len(row) == 1 and len(row[0]) > 80:
                errors.append(f"Table {t_idx} row {r_idx} appears to be a narrative paragraph leaked into a single table cell.")
            for cell in row:
                if len(cell) > 280 and cell.count(". ") >= 2:
                    errors.append(f"Table {t_idx} row {r_idx} contains a long narrative paragraph inside a cell.")

        # Boolean column agreement: Row Attack + Diagonal Attack => Attacking
        row_col = next((i for i, h in enumerate(headers) if "row" in h and ("same" in h or "attack" in h)), None)
        diag_col = next((i for i, h in enumerate(headers) if "diag" in h), None)
        atk_col = next((i for i, h in enumerate(headers) if h in ("attacking", "attack", "attacking?", "conflict", "conflict?") or ("attack" in h and i != row_col and i != diag_col)), None)

        if atk_col is not None and (row_col is not None or diag_col is not None):
            table_yes_count = 0
            for r_idx, row in enumerate(rows[1:], start=1):
                if atk_col >= len(row):
                    continue
                atk_v = _yn(row[atk_col])
                r_v = _yn(row[row_col]) if (row_col is not None and row_col < len(row)) else False
                d_v = _yn(row[diag_col]) if (diag_col is not None and diag_col < len(row)) else False
                if atk_v is not None and r_v is not None and d_v is not None:
                    expected = bool(r_v or d_v)
                    if atk_v != expected:
                        errors.append(
                            f"Table {t_idx} row {r_idx} boolean contradiction: Row={row[row_col] if row_col is not None else 'N/A'}, "
                            f"Diagonal={row[diag_col] if diag_col is not None else 'N/A'}, but Attacking={row[atk_col]}."
                        )
                if atk_v is True:
                    table_yes_count += 1

            # Cross-check summary count h = X against table attacking count (only when it's a full initial board table)
            if ground_truth and ground_truth.get("nqueens") and len(rows) - 1 == len(ground_truth["nqueens"]["initial"]["pairs"]):
                expected_h = ground_truth["nqueens"]["initial"]["h"]
                if table_yes_count != expected_h:
                    errors.append(
                        f"Table {t_idx} lists {table_yes_count} attacking pair(s), contradicting verified h = {expected_h}."
                    )

        # Heuristic inequality table audit: h(n) <= h*(n) => Admissible
        h_col = next((i for i, h in enumerate(headers) if re.fullmatch(r"h\s*\(\s*n\s*\)|heuristic(?:\s*h\(n\))?", h)), None)
        hstar_col = next((i for i, h in enumerate(headers) if "h*" in h or "true cost" in h or "actual" in h or "shortest" in h), None)
        adm_col = next((i for i, h in enumerate(headers) if "admiss" in h or "h(n) ≤ h*(n)" in h or "h(n) <= h*(n)" in h or "ok" in h), None)
        node_col = next((i for i, h in enumerate(headers) if "node" in h or "state" in h), 0)

        if h_col is not None and hstar_col is not None:
            g_truth = (ground_truth or {}).get("graph")
            for r_idx, row in enumerate(rows[1:], start=1):
                if max(h_col, hstar_col) >= len(row):
                    continue
                hv = _first_num(row[h_col])
                hsv = _first_num(row[hstar_col])
                if hv is not None and hsv is not None:
                    # Check against ground truth to catch swapped h(n) and h*(n) columns!
                    if g_truth and node_col < len(row):
                        node_id = re.sub(r"[^A-Z0-9]", "", row[node_col].upper())
                        if node_id in g_truth["heuristics"] and node_id in g_truth["h_star"]:
                            exp_h = g_truth["heuristics"][node_id]
                            exp_hs = g_truth["h_star"][node_id]
                            if hv == exp_hs and hsv == exp_h and exp_h != exp_hs:
                                errors.append(
                                    f"Table {t_idx} row {r_idx} (Node {node_id}) swapped h(n) and h*(n) columns: "
                                    f"expected h({node_id})={exp_h}, h*({node_id})={exp_hs}."
                                )
                            elif hv != exp_h or hsv != exp_hs:
                                errors.append(
                                    f"Table {t_idx} row {r_idx} (Node {node_id}) has wrong values h={hv}, h*={hsv} "
                                    f"(verified: h={exp_h}, h*={exp_hs})."
                                )
                    if adm_col is not None and adm_col < len(row):
                        av = _yn(row[adm_col])
                        if av is not None and av != (hv <= hsv):
                            errors.append(
                                f"Table {t_idx} row {r_idx} admissibility contradiction: h={hv}, h*={hsv}, "
                                f"so h(n) ≤ h*(n) is {hv <= hsv}, not '{row[adm_col]}'."
                            )

    # 3. Ground-truth prose & SQL schema verification
    if ground_truth:
        if ground_truth.get("sql_schema"):
            errors.extend(audit_sql_against_schema(clean, ground_truth["sql_schema"]))
        g = ground_truth.get("graph")
        if g:
            if g.get("asks_search_run") and g.get("start") != g.get("goal") and g.get("astar") and g["astar"]["found"]:
                opt_cost = g["astar"]["cost"]
                m_opt = re.search(r"optimal(?:\s+path)?[^.\n]{0,60}?\bcost\s*(?:of|=|is)?\s*(\d+(?:\.\d+)?)", prose_only, re.I)
                if m_opt and float(m_opt.group(1)) != float(opt_cost):
                    errors.append(
                        f"Prose states optimal cost {m_opt.group(1)}, contradicting verified A* optimal cost {opt_cost}."
                    )
            if g.get("divergence_node"):
                div = g["divergence_node"]
                m_div = re.search(r"greedy\s+went\s+wrong\s+at\s+(?:node\s+)?([A-Z][A-Z0-9]?)\b", prose_only, re.I)
                if m_div and m_div.group(1).upper() != div:
                    errors.append(
                        f"Prose claims Greedy went wrong at node {m_div.group(1)}, but verified divergence node is {div}."
                    )
        nq = ground_truth.get("nqueens")
        if nq:
            exp_h = nq["initial"]["h"]
            m_h = re.search(r"(?:initial|total)\s+h\s*=\s*(\d+)", clean, re.I)
            if m_h and int(m_h.group(1)) != exp_h:
                errors.append(f"Prose states initial h = {m_h.group(1)}, contradicting verified h = {exp_h}.")

    return errors
