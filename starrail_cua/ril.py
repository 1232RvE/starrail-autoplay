"""FlashCUA Real-Time Interaction Language (RIL) streaming parser and validator.

Ported and extended from Pranjal2041/FlashCUA (`live/ril.py` and `live/session.py`),
preserving its ultra-compact `«event!args»` syntax, streaming token parser,
tolerant bracket recovery, and adding 3D-game extensions for Honkai: Star Rail:
  - `hold!key1,...,ms`   : Hold key(s) for a bounded duration (ms) then release safely.
  - `turn!dx,dy`         : Relative mouse delta for 3D camera rotation.
  - `wait!ms`            : Explicit bounded wait (ms) to save VLM tokens during animations/auto-battle.
  - `ask!"question"`     : Pause and ask the player for a decision on the Skydive HUD.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Literal

MODIFIERS: dict[str, str] = {
    "ctrl": "ctrl",
    "control": "ctrl",
    "control_l": "ctrl",
    "shift": "shift",
    "shift_l": "shift",
    "lshift": "shift",
    "alt": "alt",
    "alt_l": "alt",
    "lalt": "alt",
    "option": "alt",
    "win": "win",
    "cmd": "win",
    "command": "win",
    "super": "win",
    "meta": "win",
}

SPECIAL_KEYS: set[str] = {
    "return",
    "enter",
    "kp_enter",
    "tab",
    "space",
    "backspace",
    "delete",
    "del",
    "escape",
    "esc",
    "left",
    "right",
    "down",
    "up",
    "home",
    "end",
    "page_up",
    "pageup",
    "page_down",
    "pagedown",
    "insert",
    "capslock",
    *{f"f{i}" for i in range(1, 20)},
}

KEY_ALIASES: dict[str, str] = {
    "minus": "-",
    "hyphen": "-",
    "plus": "+",
    "equal": "=",
    "equals": "=",
    "underscore": "_",
    "period": ".",
    "dot": ".",
    "comma": ",",
    "slash": "/",
    "backslash": "\\",
    "semicolon": ";",
    "colon": ":",
    "apostrophe": "'",
    "quote": "'",
    "quotedbl": '"',
    "grave": "`",
    "backtick": "`",
    "tilde": "~",
    "bracketleft": "[",
    "bracketright": "]",
}

OPEN_BRACKETS = "「『《〈"
CLOSE_BRACKETS = "」』》〉"

EVENTS: tuple[str, ...] = (
    # Standard FlashCUA mouse/keyboard
    "click",
    "right",
    "middle",
    "double",
    "triple",
    "move",
    "drag",
    "scroll",
    "key",
    "keydown",
    "keyup",
    "mousedown",
    "mouseup",
    "type",
    # Game / Star Rail extensions
    "hold",
    "turn",
    "wait",
    # Control / lifecycle
    "noop",
    "pause",
    "answer",
    "ask",
    "done",
    "fail",
    # FlashCUA visual overlay annotations
    "point",
    "note",
    "mark",
    "arrow",
    "clear",
)

DRAW_EVENTS: frozenset[str] = frozenset({"point", "note", "mark", "arrow", "clear"})
TERMINAL_EVENTS: frozenset[str] = frozenset({"done", "fail", "ask"})
WAIT_EVENTS: frozenset[str] = frozenset({"noop", "pause", "wait"})


@dataclass
class RilStep:
    """A single parsed RIL step emitted by the streaming reader."""

    kind: Literal["event", "text", "bad"]
    name: str = ""
    args: list[str] = field(default_factory=list)
    held: list[str] = field(default_factory=list)
    text: str = ""

    def format_short(self) -> str:
        if self.kind == "text":
            return f'type!"{self.text}"'
        if self.kind == "bad":
            return f"BAD({self.text})"
        arg_s = ",".join(self.args)
        held_s = f",({','.join(self.held)},)" if self.held else ""
        return f"«{self.name}!{arg_s}{held_s}»"


def character(key: str) -> str | None:
    """Return the single character represented by a key name, or None."""
    s = KEY_ALIASES.get(key.lower(), key)
    return s if len(s) == 1 else None


def is_key(key: str) -> bool:
    """Return True if `key` is a recognized modifier, special key, or single char."""
    k = key.strip().strip('"').lower()
    if not k:
        return False
    return k in MODIFIERS or k in SPECIAL_KEYS or character(k) is not None


class RilReader:
    """Streaming RIL parser (FlashCUA `live/ril.py` architecture).

    Emits each complete event as soon as `>` or `»` arrives, and emits typed
    string chunks incrementally while `type!"..."` is still streaming.
    """

    def __init__(self) -> None:
        self.at: str = "outside"
        self.name: str = ""
        self.args: list[str] = []
        self.word: str = ""
        self.keys: list[str] = []
        self.in_keys: bool = False
        self.escape: str = ""
        self.out: list[RilStep] = []
        self.run: str = ""

    def feed(self, chunk: str) -> list[RilStep]:
        self.out = []
        for ch in chunk:
            self._take(ch)
        if self.run:
            self.out.append(RilStep(kind="text", text=self.run))
            self.run = ""
        return self.out

    def _end_word(self) -> None:
        w = self.word.strip(" \t")
        self.word = ""
        if w:
            (self.keys if self.in_keys else self.args).append(w)

    def _end_event(self) -> None:
        self._end_word()
        n = self.name.strip().lower()
        if self.at != "after" and n:
            self.out.append(
                RilStep(kind="event", name=n, args=list(self.args), held=list(self.keys))
            )
        self.name = ""
        self.args = []
        self.keys = []
        self.in_keys = False

    def _in_string(self, ch: str) -> tuple[str | None, bool]:
        if not self.escape:
            if ch == "\\":
                self.escape = "\\"
                return None, False
            return (None, True) if ch == '"' else (ch, False)
        self.escape += ch
        if len(self.escape) == 2:
            if ch in "ntr":
                self.escape = ""
                return {"n": "\n", "t": "\t", "r": "\r"}[ch], False
            if ch == "u":
                return None, False
            self.escape = ""
            return ch, False
        if len(self.escape) == 6:
            try:
                val = chr(int(self.escape[2:], 16))
            except ValueError:
                val = ""
            self.escape = ""
            return val, False
        return None, False

    def _take(self, ch: str) -> None:
        at = self.at
        if at == "outside":
            if ch == "«":
                self.at = "name"
        elif at == "name":
            if ch == "!":
                self.at = "args"
                self.name = self.name.strip()
            elif ch == "»":
                if self.name.strip():
                    self.out.append(RilStep(kind="bad", text=self.name))
                self.name = ""
                self.at = "outside"
            elif ch.isalpha() or ch == "_" or ch.isspace():
                self.name += ch
            else:
                self._fail(ch)
        elif at == "args":
            if ch == '"':
                if self.name.strip().lower() == "type":
                    self.at = "typed"
                else:
                    self.at = "quoted"
                    self.word = ""
            elif ch == ",":
                self._end_word()
            elif ch == "(":
                self._end_word()
                self.in_keys = True
            elif ch == ")":
                self._end_word()
                self.in_keys = False
            elif ch == ">":
                self._end_event()
                self.at = "name"
            elif ch == "»":
                self._end_event()
                self.at = "outside"
            else:
                self.word += ch
        elif at == "quoted":
            s, done = self._in_string(ch)
            if s:
                self.word += s
            if done:
                (self.keys if self.in_keys else self.args).append(self.word)
                self.word = ""
                self.at = "args"
        elif at == "typed":
            s, done = self._in_string(ch)
            if s:
                self.run += s
            if done:
                if self.run:
                    self.out.append(RilStep(kind="text", text=self.run))
                    self.run = ""
                self.at = "after"
        elif at == "after":
            if ch == ">":
                self._end_event()
                self.at = "name"
            elif ch == "»":
                self._end_event()
                self.at = "outside"
            elif not ch.isspace():
                self._fail(ch)
        elif at == "broken":
            if ch == "»":
                self.at = "outside"

    def _fail(self, ch: str) -> None:
        self.out.append(RilStep(kind="bad", text=self.name + ch))
        self.name = ""
        self.args = []
        self.keys = []
        self.word = ""
        self.in_keys = False
        self.at = "outside" if ch == "»" else "broken"


def extract_program(answer: str, over: bool, one: bool = True) -> tuple[str, bool]:
    """Extract and normalize the first RIL program into canonical `«...»` form.

    Directly inspired by FlashCUA's `live/session.py:program()`:
    - Tolerates alternate brackets (`<...>`, `「...」`, `《...》`, bare line `click!10,20`)
    - Tolerates unclosed quotes before `»` or `>`
    - Tolerates stray trailing `!` after arguments
    - Strips `<think>...</think>` blocks automatically before scanning
    - Returns `(normalized_text_with_program, program_ended)`
    """
    # Strip thinking tags if present in model output
    cleaned = answer
    if "</think>" in cleaned:
        cleaned = cleaned.split("</think>", 1)[1]
    elif "<think>" in cleaned and not over:
        return "", False

    # Strip accidental markdown code fences around RIL
    cleaned = re.sub(r"```[a-zA-Z]*\s*", "", cleaned).replace("```", "")

    def is_event_start(rest: str) -> bool | None:
        m = re.match(r"[ \t]*([a-zA-Z_]*)(!?)", rest)
        if not m:
            return False
        name = m[1].lower()
        if m[2]:
            return name in EVENTS
        if not over and m.end() == len(rest) and any(e.startswith(name) for e in EVENTS):
            return None
        return False

    out: list[str] = []
    inside = ""
    quoted = False
    line = True
    k = 0
    forgot = False
    slashed = False
    marks = 0
    begins = first = last = False

    while k < len(cleaned):
        ch = cleaned[k]
        if inside and not quoted and begins:
            m = re.match(r"\s*([A-Za-z_]*)(!?)", cleaned[k:])
            whole = bool(m[2]) or k + m.end() < len(cleaned)
            if not whole and not over:
                break
            begins = False
            ev_name = m[1].lower()
            if inside == "<" and not first and not (m[2] and ev_name in EVENTS):
                out.append("»")
                return _extract_only_program("".join(out)), True
            if ev_name == "noop" and whole:
                out.append("noop!»" if first else "»")
                return _extract_only_program("".join(out)), True
            if not first:
                out.append(">")
            first = False
            last = bool(ev_name) and whole and not (m[2] and ev_name in EVENTS)
            out.append(cleaned[k : k + m.end()])
            k += m.end()
            continue

        if not inside:
            if ch == "«":
                inside = "«"
                begins = first = True
            elif ch in OPEN_BRACKETS or ch in "<[" or (line and not ch.isspace()):
                if line:
                    mark_match = re.match(r"(?:[^\w\s\"«]{1,3}[ \t]*)?", cleaned[k:])
                    mark = mark_match[0] if mark_match else ch
                else:
                    mark = ch
                ev = is_event_start(cleaned[k + len(mark) :])
                if ev is None:
                    break
                if ev:
                    inside = "«" if ch in OPEN_BRACKETS else "<" if mark else "-"
                    begins = first = True
                    out.append("«")
                    k += len(mark)
                    continue
            line = ch == "\n" or (line and ch.isspace())
        elif quoted:
            if ch == "\\":
                if k + 1 == len(cleaned) and not over:
                    break
                if slashed and cleaned[k + 1 : k + 2] == '"':
                    out.append('"')
                    quoted = slashed = False
                    k += 2
                    continue
                out.append(cleaned[k : k + 2])
                k += 2
                continue
            if ch == "«":
                marks += 1
                out.append("\\u00ab")
                k += 1
                continue
            if ch == "»":
                if not marks and k + 1 == len(cleaned) and not over:
                    break
                if marks or cleaned[k + 1 : k + 2] not in ("", ">", "\n", "«", "<"):
                    marks = max(0, marks - 1)
                    out.append("\\u00bb")
                    k += 1
                    continue
                out.append('"»')
                return _extract_only_program("".join(out)), True
            if ch == ">":
                ev = is_event_start(cleaned[k + 1 :])
                if ev is None:
                    break
                if ev:
                    out.append('"')
                    quoted = False
                    forgot = True
                    continue
            quoted = ch != '"'
        elif ch == "\\" and (k + 1 == len(cleaned) or cleaned[k + 1] == '"'):
            if k + 1 == len(cleaned):
                if not over:
                    break
                k += 1
                continue
            out.append('"')
            quoted = slashed = True
            marks = 0
            k += 2
            continue
        elif ch == '"':
            if forgot and k > 0 and cleaned[k - 1] not in "!,":
                k += 1
                continue
            quoted = True
            marks = 0
        elif ch == "!" and k > 0 and (cleaned[k - 1].isdigit() or cleaned[k - 1] in '")'):
            k += 1
            continue
        elif ch == ">":
            if last or one:
                out.append("»")
                return _extract_only_program("".join(out)), True
            begins = True
            k += 1
            continue
        elif ch == "»" or ch in CLOSE_BRACKETS:
            out.append("»")
            return _extract_only_program("".join(out)), True
        elif (inside in ("-", "<") and ch == "\n") or (inside == "<" and ch in "<]}`›"):
            out.append("»")
            return _extract_only_program("".join(out)), True

        out.append(ch)
        k += 1

    suffix = (('"' if quoted else "") + "»") if (over and inside and not first) else ""
    full = "".join(out) + suffix
    if "«" not in full:
        return "", False
    prog = "«" + full.split("«", 1)[1]
    return prog, bool(suffix) or prog.endswith("»")


def _extract_only_program(full: str) -> str:
    if "«" not in full:
        return ""
    return "«" + full.split("«", 1)[1]


def extract_thought(raw_text: str) -> str:
    """Extract concise human-readable reasoning before the RIL program."""
    text = raw_text.strip()
    if "<think>" in text:
        m = re.search(r"<think>(.*?)(?:</think>|$)", text, re.S)
        if m:
            inner = m.group(1).strip()
            if inner:
                return inner[:300]
    # Remove any fenced code blocks and cut before the first RIL marker or event line
    cleaned = re.sub(r"```[a-zA-Z]*\s*", "", text).replace("```", "")
    cleaned = re.sub(r"</?think>", "", cleaned).strip()
    event_pat = r"(?:[«「『《〈<\[]\s*)?\b(?:" + "|".join(EVENTS) + r")!"
    m = re.search(event_pat, cleaned, re.IGNORECASE)
    before = cleaned[: m.start()].strip() if m else cleaned
    return before[:300]


def validate_step(step: RilStep) -> str | None:
    """Validate a RIL step. Returns error description for the model, or None if valid."""
    if step.kind == "bad":
        return f"'{step.text}' is not a valid RIL event"
    if step.kind != "event":
        return None

    name = step.name.lower()
    args = step.args
    held = step.held

    def to_num(x: str) -> float | None:
        try:
            v = float(x)
            return v if math.isfinite(v) and abs(v) < 1e5 else None
        except ValueError:
            return None

    def check_numbers(lo: int, hi: int, desc: str) -> str | None:
        if lo <= len(args) <= hi and all(to_num(x) is not None for x in args):
            return None
        bad = next((x for x in args if to_num(x) is None), None)
        if bad is not None:
            return f'{name}!{",".join(args)} invalid: "{bad}" is not a number; expected {desc}'
        return f"{name} takes {desc}, got {len(args)} args"

    bad_mod = next((k for k in held if k.lower() not in MODIFIERS), None)
    if bad_mod is not None:
        return f"modifier '{bad_mod}' cannot be held"

    def check_keys(key_list: list[str]) -> str | None:
        return next((f"unknown key '{k}'" for k in key_list if not is_key(k)), None)

    if name in ("click", "right", "mousedown", "mouseup"):
        return None if not args else check_numbers(2, 2, "X,Y")
    if name in ("middle", "double", "triple", "move", "point"):
        return check_numbers(2, 2, "X,Y")
    if name in ("drag", "mark", "arrow"):
        return check_numbers(4, 4, "X1,Y1,X2,Y2")
    if name == "turn":
        return check_numbers(2, 2, "DX,DY (relative camera delta pixels)")
    if name == "scroll":
        if len(args) in (1, 3):
            return check_numbers(1, 3, "N or N,X,Y")
        return "scroll takes N or N,X,Y"
    if name in ("key", "keydown"):
        if not args:
            return f"{name} requires at least one key name"
        return check_keys(args)
    if name == "keyup":
        return check_keys(args)
    if name == "hold":
        # hold!w,1200  or  hold!shift,w,1500
        if len(args) < 2:
            return "hold takes KEY[,KEY2],MS (e.g. hold!w,1200)"
        ms = to_num(args[-1])
        if ms is None or ms <= 0 or ms > 10000:
            return f"hold duration '{args[-1]}' must be 1..10000 ms"
        return check_keys(args[:-1])
    if name in ("wait", "pause"):
        if not args:
            return None
        ms = to_num(args[0])
        if ms is None or ms < 0 or ms > 30000:
            return f"{name} duration '{args[0]}' must be 0..30000 ms"
        return None
    if name == "note":
        if len(args) == 3 and to_num(args[0]) is not None and to_num(args[1]) is not None:
            return None
        return 'note takes X,Y,"text"'
    if name in ("type", "answer", "ask", "noop", "done", "fail", "clear"):
        return None
    return f"unknown RIL event '{name}'"


def parse_full_program(ril_program: str) -> list[RilStep]:
    """Parse a complete canonical `«...»` string into validated RilStep list."""
    reader = RilReader()
    return reader.feed(ril_program)
