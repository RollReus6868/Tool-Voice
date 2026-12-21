"""What is really sent to the voice (3.4): pronunciation dictionary, [pause] / speed tags, pieces to read.
No Qt here, so everything can be unit tested.

Dictionary entry (pronunciation.json, a list):
    {"term": "Nebuchadnezzar", "say": "neb-uh-kuhd-NEZ-er", "lang": "en"|""(every language),
     "voice": <provider voice id>|""(every voice), "before": "have, has", "after": "pipe", "on": true}
"before"/"after" = the word(s) standing right before / right after the term (homographs: "have read").

Tags written in the text:
    [pause] [pause 1.5s] [pause 500ms] [nghỉ 2s]    silence, every provider
    [slow]…[/slow]  [fast]…[/fast]  [chậm]… [nhanh]…   reading speed of a passage
    [[say this]]                                    read the inside as written, the dictionary leaves it alone
Any other [tag] ([laughter], [B EY1 S]) is passed on to the model untouched.
"""
from __future__ import annotations

import difflib
import re
import threading
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_PAUSE = 0.35            # [pause] without a length
MAX_PAUSE = 10.0
SPEED_TAGS = {"slow": 0.85, "chậm": 0.85, "cham": 0.85, "fast": 1.15, "nhanh": 1.15}

_BRACKET = re.compile(r"\[\[.*?\]\]|\[[^\[\]\n]{1,60}\]", re.S)
_INLINE = re.compile(r"\[\[(.*?)\]\]", re.S)
_PAUSE = re.compile(r"\[\s*(?:pause|nghỉ|nghi)\s*(?:(\d+(?:[.,]\d+)?|[.,]\d+)\s*(ms|s|giây|giay)?)?\s*\]", re.I)
_SPEED = re.compile(r"\[\s*(/?)\s*(slow|fast|chậm|cham|nhanh)\s*\]", re.I)
_MARK = re.compile(f"(?:{_PAUSE.pattern})|(?:{_SPEED.pattern})", re.I)
# scripts written without spaces: a term may stand inside a run of letters
NO_SPACE = re.compile(r"[\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff]")


# ---------------------------------------------------------------- dictionary
def language_key(value: str | None) -> str:
    """'en-US' / 'EN_US' -> 'en'; '' (auto) stays ''."""
    return re.split(r"[-_]", (value or "").strip().lower())[0]


def _phrases(value) -> list[str]:
    return [" ".join(p.split()).casefold() for p in re.split(r"[,|;\n]", str(value or "")) if p.strip()]


def clean_entry(e) -> dict | None:
    """One entry with every field present and typed, or None when it has no term."""
    if not isinstance(e, dict):
        return None
    term = " ".join(unicodedata.normalize("NFC", str(e.get("term") or "")).split())
    if not term:
        return None
    say = " ".join(unicodedata.normalize("NFC", str(e.get("say") if e.get("say") is not None else "")).split())
    lang = str(e.get("lang") or "").strip().lower()
    return {"term": term[:200], "say": say[:400], "lang": "" if lang in ("*", "auto") else language_key(lang),
            "voice": str(e.get("voice") or "").strip(), "before": str(e.get("before") or "").strip()[:300],
            "after": str(e.get("after") or "").strip()[:300], "on": bool(e.get("on", True))}


def clean_entries(items) -> list[dict]:
    return [c for c in (clean_entry(e) for e in (items if isinstance(items, list) else [])) if c]


def _term_pattern(term: str) -> re.Pattern:
    def edge(ch: str, look: str) -> str:
        return look if (ch.isalnum() or ch == "_") and not NO_SPACE.match(ch) else ""
    body = r"\s+".join(re.escape(p) for p in term.split(" "))
    return re.compile(edge(term[0], r"(?<!\w)") + body + edge(term[-1], r"(?!\w)"), re.I)


def _context_ok(rule: dict, text: str, start: int, end: int) -> bool:
    if rule["_before"]:
        left = " ".join(text[max(0, start - 120):start].split()).casefold()
        if not any(re.search(r"(?<!\w)" + re.escape(p) + r"$", left) for p in rule["_before"]):
            return False
    if rule["_after"]:
        right = " ".join(text[end:end + 120].split()).casefold()
        if not any(re.match(re.escape(p) + r"(?!\w)", right) for p in rule["_after"]):
            return False
    return True


class Lexicon:
    """The entries that apply to one voice, ready to run. Most specific entry wins:
    with context > this voice + language > this voice > this language > everywhere; later entry on a tie."""

    def __init__(self, entries, language: str = "", voice: str = "") -> None:
        lang = language_key(language)
        rules, self.skipped = [], []
        for order, e in enumerate(clean_entries(entries)):
            if not e["on"] or (e["voice"] and e["voice"] != voice):
                continue
            if e["lang"] and e["lang"] != lang:
                if not lang:
                    self.skipped.append(_term_pattern(e["term"]))
                continue
            before, after = _phrases(e["before"]), _phrases(e["after"])
            rank = (bool(before) + bool(after), 2 * bool(e["voice"]) + bool(e["lang"]), order)
            rules.append({**e, "_before": before, "_after": after, "_rank": rank, "_pat": _term_pattern(e["term"])})
        rules.sort(key=lambda r: (-len(r["term"]), tuple(-x for x in r["_rank"])))
        self.rules = rules
        self._any = re.compile("|".join(f"(?:{p})" for p in dict.fromkeys(r["_pat"].pattern for r in rules)),
                               re.I) if rules else None

    def replace(self, text: str) -> list[tuple[str, str | None]]:
        """-> [(original, spoken or None when unchanged)] covering the whole text."""
        out: list[tuple[str, str | None]] = []
        pos = scan = 0
        while self._any:
            m = self._any.search(text, scan)
            if not m:
                break
            hit = None
            for rule in self.rules:                      # longest term first, then most specific
                mm = rule["_pat"].match(text, m.start())
                if mm and _context_ok(rule, text, m.start(), mm.end()):
                    hit = (rule, mm.end())
                    break
            if not hit:
                scan = m.start() + 1
                continue
            if m.start() > pos:
                out.append((text[pos:m.start()], None))
            out.append((text[m.start():hit[1]], hit[0]["say"]))
            pos = scan = hit[1]
        if pos < len(text):
            out.append((text[pos:], None))
        return out

    def skipped_in(self, text: str) -> bool:
        """True when an entry of one language matches but the voice's language is 'auto'."""
        return any(p.search(text) for p in self.skipped)


_LEXICONS: dict = {}
_LEXICONS_LOCK = threading.Lock()


def lexicon_for(entries, language: str = "", voice: str = "") -> Lexicon:
    """A Lexicon, compiled once per entries list + language + voice: a batch asks for it on every row."""
    entries = entries if isinstance(entries, list) else []
    key = (id(entries), len(entries), language, voice)
    with _LEXICONS_LOCK:
        hit = _LEXICONS.get(key)
        if hit is None or hit[0] is not entries:
            if len(_LEXICONS) >= 64:
                _LEXICONS.clear()
            hit = _LEXICONS[key] = (entries, Lexicon(entries, language, voice))      # keeps `entries` alive: id stays valid
        return hit[1]


@dataclass
class Prepared:
    original: str
    spoken: str
    changes: list = field(default_factory=list)      # [(original words, spoken words, index of first spoken word)]


def prepare(text: str, lexicon: Lexicon | None = None) -> Prepared:
    """Apply [[inline]] overrides and the dictionary. Text inside any [tag] is never touched."""
    text = unicodedata.normalize("NFC", text or "")
    parts: list[tuple[str, str | None]] = []
    pos = 0
    for m in _BRACKET.finditer(text):
        parts += lexicon.replace(text[pos:m.start()]) if lexicon else [(text[pos:m.start()], None)]
        inline = _INLINE.fullmatch(m.group(0))
        parts.append((m.group(0), None) if not inline else (inline.group(1), inline.group(1)))
        pos = m.end()
    parts += lexicon.replace(text[pos:]) if lexicon else [(text[pos:], None)]
    spoken, spans, opos = "", [], 0
    written = "".join(o for o, _s in parts)
    for original, say in parts:
        said = original if say is None else say
        if said != original:
            spans.append([opos, opos + len(original), len(spoken), len(spoken) + len(said)])
        opos += len(original)
        spoken += said
    # grow every change to whole words ("Elijah's", a term inside a word) and join the ones that touch
    changes: list = []
    for o0, o1, s0, s1 in spans:
        while o0 > 0 and s0 > 0 and not written[o0 - 1].isspace():
            o0, s0 = o0 - 1, s0 - 1
            if changes and s0 < changes[-1][3]:
                break
        while o1 < len(written) and s1 < len(spoken) and not written[o1].isspace():
            o1, s1 = o1 + 1, s1 + 1
        if changes and s0 < changes[-1][3]:
            changes[-1][1], changes[-1][3] = max(o1, changes[-1][1]), max(s1, changes[-1][3])
        else:
            changes.append([o0, o1, s0, s1])
    out, done, count = [], 0, 0
    for o0, o1, s0, s1 in changes:
        count += len(words_of(spoken[done:s0]))          # words before this change
        done = s0
        out.append((written[o0:o1].split(), spoken[s0:s1].split(), count))
    return Prepared(text, spoken, out)


# ---------------------------------------------------------------- words, comparing what was read
def _norm_word(w: str) -> str:
    w = unicodedata.normalize("NFKC", w).casefold().replace("’", "'")
    return "".join(ch for ch in w if ch.isalnum() or unicodedata.category(ch).startswith("M"))


def strip_tags(text: str) -> str:
    """The text without any [tag] ([[inline]] keeps its inside)."""
    return re.sub(r"[ \t]{2,}", " ", _BRACKET.sub(lambda m: _INLINE.sub(r"\1", m.group(0))
                                                  if m.group(0).startswith("[[") else " ", text))


def words_of(text: str) -> list[str]:
    return [w for w in strip_tags(text).split() if _norm_word(w)]


def restore_words(words: list, prepared: Prepared) -> list:
    """Word timings of the SPOKEN text -> the words the user wrote (CapCut Draft Studio matches the script).
    Whisper may already have written the usual spelling: then nothing needs changing. Never raises."""
    if not words or not prepared.changes:
        return words
    try:
        return _restore(words, prepared)
    except Exception:  # noqa: BLE001 - timings are a bonus, never a failure
        return words


def _restore(words: list, prepared: Prepared) -> list:
    spoken = [_norm_word(w) for w in words_of(prepared.spoken)]
    heard = [_norm_word(w[0]) for w in words]
    ops = difflib.SequenceMatcher(None, spoken, heard, autojunk=False).get_opcodes()

    def place(i: int, end: bool) -> int:
        for tag, i1, i2, j1, j2 in ops:
            if i1 <= i < i2 or (end and i == i2 and i > i1):
                if tag == "equal":
                    return j1 + (i - i1)
                if tag == "delete":
                    return j1
                k = (i - i1) * (j2 - j1) / (i2 - i1)
                return j1 + (int(-(-k // 1)) if end else int(k))
        return len(heard)

    out = list(words)
    for original, said, at in reversed(prepared.changes):
        original = [w for w in original if _norm_word(w)]
        n = len([w for w in said if _norm_word(w)])
        if not n or not original:
            continue
        a, b = place(at, False), place(at + n, True)
        if b <= a or [_norm_word(w) for w in original] == heard[a:b]:
            continue
        start, end = float(words[a][1]), float(words[b - 1][2])
        total = sum(len(w) for w in original) or 1
        t, new = start, []
        for w in original:
            e = t + (end - start) * len(w) / total
            new.append([w, round(t, 3), round(e, 3)])
            t = e
        out[a:b] = new
    return out


def compare(texts, heard: list[str]) -> list[str]:
    """Warnings about words the voice added or left out. `texts` = acceptable versions of the text (as written,
    as sent to the voice); the best fitting one is used. Small differences are normal (names, numbers) and ignored."""
    best: list[str] | None = None
    for text in dict.fromkeys(texts):
        found = _compare(words_of(text), heard)
        if best is None or len(found) < len(best):
            best = found
    return best or []


def _compare(want_raw: list[str], heard_raw: list[str]) -> list[str]:
    heard_raw = [w for w in heard_raw if _norm_word(str(w))]
    if not want_raw or any(NO_SPACE.search(w) for w in want_raw):
        return []                                        # no words to compare (scripts without spaces)
    if not heard_raw:
        return ["không nghe thấy lời nào"]
    want, heard = [_norm_word(w) for w in want_raw], [_norm_word(w) for w in heard_raw]
    out, same = [], 0
    ops = difflib.SequenceMatcher(None, want, heard, autojunk=False).get_opcodes()
    quote = lambda ws: "“" + " ".join(ws[:8]) + ("…" if len(ws) > 8 else "") + "”"  # noqa: E731
    for tag, i1, i2, j1, j2 in ops:
        a, b = "".join(want[i1:i2]), "".join(heard[j1:j2])
        if tag == "equal":
            same += i2 - i1
        elif tag == "insert":
            edge = j1 == 0 or j2 == len(heard)
            if (edge and len(b) >= 3) or j2 - j1 >= 2:
                where = "ở đầu" if j1 == 0 else ("ở cuối" if j2 == len(heard) else f"sau “{want_raw[i1 - 1]}”")
                out.append(f"đọc thêm {quote(heard_raw[j1:j2])} {where}")
        elif tag == "delete":
            if i2 - i1 >= 2 or len(a) >= 9:
                out.append(f"thiếu {quote(want_raw[i1:i2])}")
        else:                                            # other spelling, a number read out, or really wrong?
            if any(ch.isdigit() for ch in a + b):
                same += i2 - i1
            elif difflib.SequenceMatcher(None, a, b).ratio() >= 0.5:
                same += (i2 - i1) * 0.8
            elif len(b) > 2.2 * len(a) and len(b) - len(a) >= 8:
                out.append(f"đọc thêm chữ quanh {quote(want_raw[i1:i2])}: nghe thành {quote(heard_raw[j1:j2])}")
            elif len(a) > 2.2 * len(b) and len(a) - len(b) >= 8:
                out.append(f"thiếu chữ ở {quote(want_raw[i1:i2])}")
    if len(want) >= 6 and same / len(want) < 0.6:
        out.append(f"chỉ khớp khoảng {same / len(want):.0%} lời văn bản")
    return out[:4]


# ---------------------------------------------------------------- pieces to read
@dataclass
class Piece:
    text: str                   # "" = only silence (a [pause] at the very start)
    pause: float = 0.0          # seconds of silence after it
    speed: float = 1.0          # multiplies the chosen speed


def pause_seconds(m: re.Match) -> float:
    if not m.group(1):
        return DEFAULT_PAUSE
    value = float(m.group(1).replace(",", "."))
    unit = (m.group(2) or "").lower()
    if unit == "ms" or (not unit and value > 20):        # "[pause 500]" means milliseconds
        value /= 1000
    return min(MAX_PAUSE, max(0.0, value))


def has_marks(text: str) -> bool:
    return bool(_MARK.search(text))


def drop_marks(text: str) -> str:
    """Without [pause] and speed tags; other tags stay."""
    return re.sub(r"[ \t]{2,}", " ", _MARK.sub(" ", text)).strip()


def plan(text: str, split=None) -> list[Piece]:
    """Cut the text at [pause] and speed tags. `split(run, last)` -> [(piece, silence after)] may cut a run
    further (pauses at punctuation); `last` = nothing follows this run in the text."""
    runs: list[tuple[str, float, float | None]] = []     # text, speed, explicit pause after (None = none)
    stack: list[tuple[str, float]] = []
    pos = 0
    for m in _MARK.finditer(text):
        speed = stack[-1][1] if stack else 1.0
        chunk = text[pos:m.start()]
        pos = m.end()
        if m.group(4):                                   # [slow] / [/slow]
            name = m.group(4).lower()
            runs.append((chunk, speed, None))
            if not m.group(3):
                stack.append((name, SPEED_TAGS[name]))
            else:
                for k in range(len(stack) - 1, -1, -1):
                    if SPEED_TAGS[stack[k][0]] == SPEED_TAGS[name]:
                        del stack[k:]
                        break
        else:
            runs.append((chunk, speed, pause_seconds(m)))
    runs.append((text[pos:], stack[-1][1] if stack else 1.0, None))

    tail = [any(ch.isalnum() for ch in strip_tags(t) or t) for t, _s, _p in runs]
    out: list[Piece] = []
    for i, (chunk, speed, explicit) in enumerate(runs):
        chunk = chunk.strip()
        if out and out[-1].text and i and runs[i - 1][2] is not None:      # "Yes [pause]. No": the mark goes back
            lead = re.match(r"[.,;:!?…]+(?=\s|$)", chunk)
            if lead:
                out[-1].text += lead.group(0)
                chunk = chunk[lead.end():].strip()
        if any(ch.isalnum() for ch in chunk):
            last = not any(tail[i + 1:])
            for piece, pause in (split(chunk, last) if split else [(chunk, 0.0)]):
                out.append(Piece(piece, pause, speed))
            if explicit is not None:
                out[-1].pause = explicit                 # the tag replaces the pause of the punctuation before it
        elif explicit:
            if out:
                out[-1].pause = min(MAX_PAUSE, out[-1].pause + explicit)
            else:
                out.append(Piece("", explicit, speed))
    # neighbours without a pause and with the same speed are one request
    merged: list[Piece] = []
    for p in out:
        prev = merged[-1] if merged else None
        if prev and prev.text and p.text and not prev.pause and abs(prev.speed - p.speed) < 1e-6 and not split:
            prev.text, prev.pause = f"{prev.text} {p.text}", p.pause
        else:
            merged.append(p)
    return merged


# ---------------------------------------------------------------- dictionary in / out of a file
COLUMNS = [("term", "Từ gốc"), ("say", "Đọc là"), ("lang", "Ngôn ngữ"), ("before", "Đứng sau từ"),
           ("after", "Đứng trước từ")]


def export_file(path: str, entries: list[dict]) -> None:
    rows = [[t for _k, t in COLUMNS]] + [[e[k] for k, _t in COLUMNS] for e in clean_entries(entries)]
    if Path(path).suffix.lower() == ".csv":
        import csv
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            csv.writer(f).writerows(rows)
        return
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "Phat am"
    for r in rows:
        ws.append(r)
        for cell in ws[ws.max_row]:                      # "=..." must stay text, never become a formula
            cell.data_type = "s" if cell.value not in (None, "") else cell.data_type
    for col, width in zip("ABCDE", (28, 34, 12, 22, 22)):
        ws.column_dimensions[col].width = width
    wb.save(path)


def import_file(path: str) -> list[dict]:
    """Excel / CSV: column 1 = term, 2 = how to say it, then optionally language, before, after."""
    if Path(path).suffix.lower() == ".csv":
        import csv
        raw = Path(path).read_bytes()
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("cp1258", "replace")
        dialect = ";" if text.split("\n", 1)[0].count(";") > text.split("\n", 1)[0].count(",") else ","
        rows = list(csv.reader(text.splitlines(), delimiter=dialect))
    else:
        from openpyxl import load_workbook
        wb = load_workbook(path, read_only=True, data_only=True)
        try:
            rows = [list(r) for r in wb.worksheets[0].iter_rows(values_only=True)]
        finally:
            wb.close()
    if rows and str(rows[0][0] if rows[0] else "").strip().casefold() in ("từ gốc", "tu goc", "term", "word", "từ"):
        rows = rows[1:]
    keys = [k for k, _t in COLUMNS]
    return clean_entries([dict(zip(keys, ["" if v is None else str(v) for v in r])) for r in rows])


def merge_entries(old: list[dict], new: list[dict]) -> tuple[list[dict], int, int]:
    """(result, added, replaced); same term + language + voice + context = replaced."""
    key = lambda e: (e["term"].casefold(), e["lang"], e["voice"], e["before"].casefold(), e["after"].casefold())  # noqa: E731
    out, index = clean_entries(old), {}
    for i, e in enumerate(out):
        index[key(e)] = i
    added = replaced = 0
    for e in clean_entries(new):
        if key(e) in index:
            out[index[key(e)]] = e
            replaced += 1
        else:
            index[key(e)] = len(out)
            out.append(e)
            added += 1
    return out, added, replaced
