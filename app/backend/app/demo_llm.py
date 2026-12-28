"""The public demo's stand-in for a language model.

A demo that anyone on the internet can open cannot carry a provider key: the
key would be spent by strangers, and whatever they typed would go to a third
party. So the demo points BLPL's own LLM client at this instead. It speaks
enough of the OpenAI chat-completions protocol for the two callers the demo
leaves switched on, and there is no model behind it:

* **Stage 1** sends the parts it read from the design and wants rows back in a
  JSON Schema. The design names nearly every part in full, so the answer is
  read out of the question, and what is missing comes from a small table of
  common parts. A part it does not know is returned as unknown, with a low
  confidence and a note, which is what a real model is asked to do.
* **The chat panel** sends a conversation and a list of tools. A handful of
  requests are scripted, and each one really calls BLPL's tools: the file it
  reads, the edit it proposes and the check it runs are the app's, not a
  recording. Anything else gets an answer saying so.

Run with:  uvicorn app.demo_llm:app --port 8100

It holds no state, no key and no route to anything, and it treats what it is
sent as text to match against, never as something to run.
"""

from __future__ import annotations

import ast
import asyncio
import json
import os
import re
import time
import uuid
from collections.abc import Iterator

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

MODEL = "scripted-demo"

#: The document every scripted request about the design works from, and the net
#: a power LED hangs on. Settings, because the demo project is a folder that
#: can be swapped for another (see app/demo/README.md), and these two are all
#: the script knows about the one that is there.
DESIGN = os.environ.get("BLPL_DEMO_DOCUMENT", "room-sensor.md")
RAIL = os.environ.get("BLPL_DEMO_RAIL", "+3V3")

#: A request larger than this is not one of the two this answers. The backend
#: is the only client, but its requests carry what a visitor typed.
_MAX_BODY = 4 * 1024 * 1024

app = FastAPI(title="BLPL demo model", docs_url=None, redoc_url=None, openapi_url=None)


# --------------------------------------------------------------------------
# Stage 1: parts in, BOM rows out
# --------------------------------------------------------------------------

_HINTS = ("part_hint", "package_hint", "manufacturer_hint", "role", "pin_count_hint")
_COMPONENT = re.compile(r"^  local_id=(\S+) desc=(.*)$")
_NEXT_HINT = re.compile(r"(?:^| )(" + "|".join(_HINTS) + r")=")

#: What a reference's leading letters say about a part nobody described
#: further: (KiCad symbol, footprint pattern, pins). The footprint is filled
#: with the size when the design gives one.
_BY_PREFIX: dict[str, tuple[str, str, int]] = {
    "R": ("Device:R", "Resistor_SMD:R_{size}", 2),
    "C": ("Device:C", "Capacitor_SMD:C_{size}", 2),
    "L": ("Device:L", "Inductor_SMD:L_{size}", 2),
    "D": ("Device:LED", "LED_SMD:LED_{size}", 2),
    "FB": ("Device:FerriteBead", "Inductor_SMD:L_{size}", 2),
}
_SIZES = {
    "0402": "0402_1005Metric",
    "0603": "0603_1608Metric",
    "0805": "0805_2012Metric",
    "1206": "1206_3216Metric",
}


def parse_components(prompt: str) -> list[dict]:
    """The components in Stage 1's prompt (``_build_user_prompt``)."""
    out = []
    for line in prompt.splitlines():
        m = _COMPONENT.match(line)
        if m is None:
            continue
        local_id, rest = m.groups()
        # Values are free text and may hold spaces, so a value runs to the
        # next known key rather than to the next space.
        found = list(_NEXT_HINT.finditer(rest))
        desc = rest[: found[0].start()] if found else rest
        try:
            said = ast.literal_eval(desc.strip())
        except (ValueError, SyntaxError):
            said = desc.strip()
        part: dict = {"local_id": local_id, "description": str(said)}
        for i, hit in enumerate(found):
            end = found[i + 1].start() if i + 1 < len(found) else len(rest)
            part[hit.group(1)] = rest[hit.end() : end].strip()
        out.append(part)
    return out


def resolve_part(part: dict) -> dict:
    """One BOM row, from what the design said and the table above."""
    ref = part["local_id"]
    package = part.get("package_hint", "")
    mpn = part.get("part_hint", "")
    prefix = re.match(r"[A-Za-z]*", ref).group(0).upper()
    symbol, pattern, pins = _BY_PREFIX.get(prefix, (None, "", None))
    footprint = package if ":" in package else None
    size = next((full for short, full in _SIZES.items() if short in package), None)
    if footprint is None and pattern and size:
        footprint = pattern.format(size=size)
    if part.get("pin_count_hint", "").isdigit():
        pins = int(part["pin_count_hint"])
    known = bool(footprint) and bool(mpn)
    return {
        "local_id": ref,
        "mpn": mpn or ref,
        "manufacturer": part.get("manufacturer_hint"),
        "package": package or "unknown",
        "pin_count": pins,
        "datasheet_url": None,
        "description": part.get("role") or part["description"],
        "role": part.get("role"),
        "symbol_hint": symbol,
        "footprint_hint": footprint,
        "confidence": 1.0 if known else 0.4,
        "notes": None if known else (
            "The demo's scripted model only reads what the design states. Give this part "
            "an MPN and a full footprint name (Library:Footprint)."
        ),
        "value": None,
        "tolerance": None,
        "voltage_v": None,
        "power_w": None,
        "dielectric": None,
        "safety_class": None,
    }


# --------------------------------------------------------------------------
# Chat: a few requests, scripted
# --------------------------------------------------------------------------

#: What a turn answers with: text, and the tools to call after saying it.
Reply = tuple[str, list[tuple[str, dict]]]

CAN_DO = """I'm a scripted stand-in: this demo has no AI model behind it, so I only know a few requests. Try one of these:

- **Add a power LED**
- **Round the board's corners**
- **What's on this board?**
- **Check my design**
- **Break it and show me what catches it**
- **Is it ready to order?**

What I do for those is real: BLPL's own tools read your files, propose the edit and run the checks. In your own install, this panel talks to the model you choose and you can ask it anything."""


def _text_of(content: object) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(p.get("text", "")) for p in content if isinstance(p, dict))
    return ""


def _turn(messages: list[dict]) -> tuple[str, list[tuple[str, str]]]:
    """The person's last message, and what tools have answered since.

    Results are paired with the names of the calls they answer, in order, so a
    script knows how far through it is without keeping anything between
    requests.
    """
    last = max((i for i, m in enumerate(messages) if m.get("role") == "user"), default=-1)
    if last < 0:
        return "", []
    names: dict[str, str] = {}
    results = []
    for m in messages[last + 1 :]:
        for call in m.get("tool_calls") or []:
            names[str(call.get("id"))] = str((call.get("function") or {}).get("name", ""))
        if m.get("role") == "tool":
            results.append((names.get(str(m.get("tool_call_id")), ""), _text_of(m.get("content"))))
    return _text_of(messages[last].get("content")), results


def table_rows(markdown: str, heading: str) -> list[list[str]]:
    """The body rows of the first table under a ``##`` heading."""
    rows: list[list[str]] = []
    inside = False
    for line in markdown.splitlines():
        if line.startswith("#"):
            if rows:
                break
            inside = line.lstrip("#").strip().lower() == heading.lower()
        elif inside and line.lstrip().startswith("|"):
            rows.append([c.strip() for c in line.strip().strip("|").split("|")])
        elif rows:
            break
    return rows[2:]  # past the header and the rule under it


def _next_ref(markdown: str, prefix: str) -> str:
    used = [int(n) for n in re.findall(rf"^\|\s*{prefix}(\d+)\s*\|", markdown, re.M)]
    return f"{prefix}{max(used, default=0) + 1}"


def add_after(markdown: str, heading: str, rows: list[str]) -> str | None:
    """``markdown`` with rows added to the end of the table under a heading.

    None when there is no such table, which a visitor who rewrote the document
    can bring about; the script then says so rather than guessing.
    """
    lines = markdown.split("\n")
    inside, last = False, None
    for i, line in enumerate(lines):
        if line.startswith("#"):
            if last is not None:
                break
            inside = line.lstrip("#").strip().lower() == heading.lower()
        elif inside and line.lstrip().startswith("|"):
            last = i
        elif last is not None:
            break
    if last is None:
        return None
    return "\n".join([*lines[: last + 1], *rows, *lines[last + 1 :]])


def with_power_led(markdown: str) -> tuple[str, str, str] | None:
    """The design with a power LED and its resistor: (text, LED ref, resistor ref)."""
    led, res = _next_ref(markdown, "D"), _next_ref(markdown, "R")
    parts = add_after(markdown, "Verified parts", [
        f"| {led} | LTST-C191KGKT | Lite-On | LED_SMD:LED_0603_1608Metric | Device:LED | 2 "
        "| Power LED, green | |",
        f"| {res} | RC0603FR-071KL | Yageo | Resistor_SMD:R_0603_1608Metric | Device:R | 2 "
        "| Power LED series resistor | 1k 1% |",
    ])
    if parts is None:
        return None
    whole = add_after(parts, "Connections", [
        f"| {res} | {RAIL} | LED_POWER_A | Limits the current through {led} |",
        f"| {led} | GND | LED_POWER_A | Lit whenever {RAIL} is up |",
    ])
    return None if whole is None else (whole, led, res)


def _outcome(result: str, good: str) -> str:
    """The closing line for a proposal, or what the tool said was wrong."""
    if result.startswith("Proposed"):
        return good
    return f"That didn't go through. BLPL's answer was:\n\n> {result.strip()[:600]}"


def _power_led(done: list[tuple[str, str]]) -> Reply:
    if not done:
        return ("I'll read the design first, so the edit is built on what the file says now.",
                [("read_project_file", {"path": DESIGN})])
    if len(done) == 1:
        text = done[0][1]
        if re.search(r"^\|[^|\n]*\|.*\bpower led\b", text, re.I | re.M):
            return ("The design already has a power LED. Run the pipeline to see it on the board.", [])
        built = with_power_led(text)
        if built is None:
            return (f"I couldn't find the *Verified parts* and *Connections* tables in `{DESIGN}`, "
                    "and those are the two places a new part goes. **Reset** brings the original "
                    "back.", [])
        new, led, res = built
        return (f"A power LED needs two parts: the LED ({led}) and a resistor in series with it "
                f"({res}). Both go in the parts table, and *Connections* says how they are wired. "
                "With 3.3 V in and about 2 V across the LED, 1 kΩ gives roughly 1.3 mA, which is "
                "plenty for a green indicator.",
                [("propose_file_edit", {
                    "path": DESIGN, "new_content": new,
                    "rationale": f"Add a power LED ({led}) with its series resistor ({res})"})])
    return (_outcome(done[1][1],
                     "The edit is waiting for you as a diff. Nothing is written until you accept "
                     "it. After that, run the pipeline from Stage 0 and the two new parts will be "
                     "resolved, placed and routed."), [])


def _corners(done: list[tuple[str, str]]) -> Reply:
    if not done:
        return ("The board's shape is in `project.yaml`, so I'll look there.",
                [("read_project_file", {"path": "project.yaml"})])
    if len(done) == 1:
        text = done[0][1]
        size = re.search(r"^\s+size:\s*\[\s*([\d.]+)\s*,\s*([\d.]+)\s*\]", text, re.M)
        radius = re.search(r"^\s+corner_radius:\s*([\d.]+)", text, re.M)
        if size is None or not re.search(r"^\s+shape:\s*rect\b", text, re.M):
            return ("I only know how to round a rectangular outline, and this board's is not "
                    "one any more.", [])
        now = float(radius.group(1)) if radius else 0.0
        new = 2.0 if now >= 4 else 4.0
        return (f"The corners have a {now:g} mm radius now. I'll propose {new:g} mm.",
                [("propose_board_shape", {
                    "path": "project.yaml",
                    "outline": {"shape": "rect",
                                "size": [float(size.group(1)), float(size.group(2))],
                                "corner_radius": new},
                    "rationale": f"Corner radius {now:g} mm to {new:g} mm"})])
    return (_outcome(done[1][1],
                     "Proposed. Accept it, then run the pipeline from Stage 5: the outline is "
                     "applied there, and everything before it is unchanged."), [])


def _explain(done: list[tuple[str, str]]) -> Reply:
    if not done:
        return "Let me read the design.", [("read_project_file", {"path": DESIGN})]
    text = done[0][1]
    parts = table_rows(text, "Verified parts")
    if not parts:
        return f"I couldn't find a *Verified parts* table in `{DESIGN}`.", []
    main = [p for p in parts if p[0][:1] in ("U", "J")]
    lines = [f"- **{p[0]}** {p[1]}: {p[6] if len(p) > 6 else ''}" for p in main]
    return (f"It has {len(parts)} parts. These are the ones that matter most:\n\n"
            + "\n".join(lines)
            + f"\n\nThe other {len(parts) - len(main)} are resistors, capacitors, buttons and "
              f"LEDs. All of it is in `{DESIGN}`, and the board is built from those tables.", [])


def _loads(text: str) -> dict:
    try:
        found = json.loads(text)
    except json.JSONDecodeError:
        return {}
    return found if isinstance(found, dict) else {}


def _check(done: list[tuple[str, str]]) -> Reply:
    if not done:
        return ("I'll run the same check the pipeline starts with, and ask Stage 0 what it reads.",
                [("run_doctor", {}), ("check_stage0", {})])
    results = dict(done)
    doctor, stage0 = _loads(results.get("run_doctor", "")), _loads(results.get("check_stage0", ""))
    counts = doctor.get("counts")
    if not isinstance(counts, dict):
        return f"The check didn't finish:\n\n> {done[0][1].strip()[:600]}", []
    said = [f"**{counts.get('errors', 0)} errors, {counts.get('warnings', 0)} warnings.** Stage 0 "
            f"reads {stage0.get('components', '?')} parts and {stage0.get('total_pins', '?')} "
            "pins from the tables."]
    for f in (doctor.get("errors") or [])[:5]:
        said.append(f"- `{f.get('code', '')}` {f.get('summary', '')}")
    if counts.get("errors"):
        said.append("Fix the errors before running the pipeline: each one is something Stage 0 "
                    "would drop.")
    elif counts.get("warnings"):
        said.append("The first warnings, each one something to look at rather than something "
                    "that stops a run:")
        said += [f"- `{f.get('code', '')}` {f.get('summary', '')}"
                 for f in (doctor.get("warnings") or [])[:3]]
    return "\n\n".join(said), []


def _break(done: list[tuple[str, str]]) -> Reply:
    """A mistake made on purpose, on a copy, so the check that catches it can
    be seen catching it. Nothing in the project changes."""
    if not done:
        return ("I'll take a copy of the design, break it the way people really do, and run the "
                "check on the copy. Your file stays as it is.",
                [("read_project_file", {"path": DESIGN})])
    if len(done) == 1:
        text = done[0][1]
        heading = re.search(r"^##\s+([UJ]\w*)\b.*pinout.*$", text, re.I | re.M)
        if heading is None:
            return f"I couldn't find a pinout heading to break in `{DESIGN}`.", []
        ref = heading.group(1)
        broken = text[: heading.start()] + "## Pinout" + text[heading.end() :]
        return (f"In the copy, the heading `{heading.group(0)}` now says only `## Pinout`. It "
                f"still reads fine to a person, but nothing says the table belongs to {ref}.",
                [("run_doctor", {"path": DESIGN, "content": broken})])
    errors = _loads(done[1][1]).get("errors") or []
    if not errors:
        return f"The check came back without an error, which I didn't expect:\n\n> {done[1][1][:400]}", []
    caught = "\n".join(f"- `{f.get('code', '')}` {f.get('summary', '')}" for f in errors[:4])
    return (f"Caught, before any stage ran:\n\n{caught}\n\nWithout that check the table would be "
            "dropped in silence, and you would find out from a board with unconnected pins. To "
            "try it yourself, edit the heading in the design and run **doctor**.", [])


def _order(done: list[tuple[str, str]]) -> Reply:
    if not done:
        return ("Two things decide that: whether the board passes the fabrication gate, and "
                "whether every part can be bought.",
                [("check_fab_readiness", {}), ("check_sourcing_gaps", {})])
    results = dict(done)
    gate = _loads(results.get("check_fab_readiness", ""))
    checks = gate.get("checks")
    if not isinstance(checks, list) or not checks:
        # Also what a gate that could not run looks like, which is not a pass.
        return ("I couldn't check. Run the pipeline to the end first, then ask again. BLPL's "
                f"answer was:\n\n> {done[0][1].strip()[:400]}"), []

    def said(status: str) -> str:
        return "\n".join(f"- {c.get('message', '')}" for c in checks
                         if isinstance(c, dict) and c.get("status") == status)

    failed, warned = said("fail"), said("warn")
    if failed:
        return f"Not yet. The fabrication gate fails on:\n\n{failed}", []
    parts = [f"Nothing fails the fabrication gate: {len(checks)} checks."]
    if warned:
        parts.append(f"It has these to say, none of which stops an order:\n\n{warned}")
    stats = _loads(results.get("check_sourcing_gaps", "")).get("stats") or {}
    if stats.get("with_mpn") and not stats.get("without_mpn"):
        parts.append("Every part has a manufacturer's part number to order by. Whether they are in "
                     "stock is a lookup this demo can't do: it has no way out to the internet.")
    elif stats.get("without_mpn"):
        parts.append(f"{stats['without_mpn']} BOM lines have no part number to order by.")
    parts.append("Go to **Ship** and build the package: gerbers, drill files, placement and a BOM, "
                 "in one zip you can download. This is a demo board, so treat it as an example and "
                 "not as a tested product.")
    return "\n\n".join(parts), []


#: First match wins, so the edits come before the questions.
_SCRIPTS = (
    (re.compile(r"\b(break|broken|mistake|catch|caught)\b", re.I), _break),
    (re.compile(r"\bled\b|\bpower (light|indicator)\b", re.I), _power_led),
    (re.compile(r"\bcorners?\b|\bround(ed|er)?\b", re.I), _corners),
    (re.compile(r"\border\b|\bfab\w*|\bmanufactur\w*|\bgerbers?\b|\brelease\b", re.I), _order),
    (re.compile(r"\bcheck\b|\breview\b|\bdoctor\b|\berrors?\b|\bwrong\b|\bvalidate\b", re.I), _check),
    (re.compile(r"\bexplain\b|\bdescribe\b|\boverview\b|\bon (this|the) board\b"
                r"|\bwhat (is|does|parts)\b|\bwhat's\b|\bhow does\b", re.I), _explain),
)


def chat_reply(messages: list[dict], tools: set[str]) -> Reply:
    """What the panel says next, and which tools it calls."""
    asked, done = _turn(messages)
    for pattern, script in _SCRIPTS:
        if pattern.search(asked):
            text, calls = script(done)
            if all(name in tools for name, _ in calls):
                return text, calls
            break
    return CAN_DO, []


# --------------------------------------------------------------------------
# The wire
# --------------------------------------------------------------------------


def _word_delay() -> float:
    """Seconds between words, so a scripted answer reads as it would live."""
    try:
        return max(0.0, float(os.environ.get("BLPL_DEMO_WORD_DELAY", "0.02")))
    except ValueError:
        return 0.02


def _chunks(text: str, calls: list[tuple[str, dict]], asked: int) -> Iterator[dict]:
    base = {"id": f"chatcmpl-{uuid.uuid4().hex[:12]}", "object": "chat.completion.chunk",
            "created": int(time.time()), "model": MODEL}

    def one(delta: dict, finish: str | None = None) -> dict:
        return {**base, "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}

    yield one({"role": "assistant", "content": ""})
    for piece in re.findall(r"\S+\s*|\s+", text):
        yield one({"content": piece})
    for i, (name, args) in enumerate(calls):
        yield one({"tool_calls": [{"index": i, "id": f"call_{uuid.uuid4().hex[:12]}",
                                   "type": "function",
                                   "function": {"name": name, "arguments": json.dumps(args)}}]})
    yield one({}, "tool_calls" if calls else "stop")
    written = len(text) // 4 + 1
    yield {**base, "choices": [], "usage": {
        "prompt_tokens": asked, "completion_tokens": written, "total_tokens": asked + written}}


def answer(body: dict) -> Reply:
    messages = [m for m in body.get("messages") or [] if isinstance(m, dict)]
    if (body.get("response_format") or {}).get("type") in ("json_schema", "json_object"):
        prompt = "\n".join(_text_of(m.get("content")) for m in messages if m.get("role") == "user")
        return json.dumps({"rows": [resolve_part(p) for p in parse_components(prompt)]}), []
    tools = {str((t.get("function") or {}).get("name")) for t in body.get("tools") or []}
    if not tools:
        # The chat panel always offers tools. What comes without them is the
        # "accept this finding" dialog asking for an engineer's assessment,
        # which goes on record in the project as a model's judgement. This is
        # not one, so it says nothing, and the dialog asks the person instead.
        return "", []
    return chat_reply(messages, tools)


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/v1/models")
def models() -> dict:
    return {"object": "list", "data": [{"id": MODEL, "object": "model", "owned_by": "blpl-demo"}]}


@app.post("/v1/chat/completions")
async def completions(request: Request):
    raw = await request.body()
    if len(raw) > _MAX_BODY:
        raise HTTPException(status_code=413, detail="request too large")
    try:
        body = json.loads(raw)
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="not JSON")
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="not an object")
    text, calls = answer(body)
    asked = len(raw) // 4
    if not body.get("stream"):
        message: dict = {"role": "assistant", "content": text}
        if calls:
            message["tool_calls"] = [
                {"id": f"call_{uuid.uuid4().hex[:12]}", "type": "function",
                 "function": {"name": n, "arguments": json.dumps(a)}} for n, a in calls]
        return JSONResponse({
            "id": f"chatcmpl-{uuid.uuid4().hex[:12]}", "object": "chat.completion",
            "created": int(time.time()), "model": MODEL,
            "choices": [{"index": 0, "message": message,
                         "finish_reason": "tool_calls" if calls else "stop"}],
            "usage": {"prompt_tokens": asked, "completion_tokens": len(text) // 4 + 1,
                      "total_tokens": asked + len(text) // 4 + 1}})

    # Paced for a person reading the chat panel. Stage 1 is a program waiting.
    delay = 0.0 if body.get("response_format") else _word_delay()

    async def events():
        for chunk in _chunks(text, calls, asked):
            yield f"data: {json.dumps(chunk)}\n\n"
            if delay:
                await asyncio.sleep(delay)
        yield "data: [DONE]\n\n"

    return StreamingResponse(events(), media_type="text/event-stream")
