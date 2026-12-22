"""The built-in reader: English → a draft with no model, for a fixed set of phrasings.

It is exact or it asks. Each phrase it understands is taken out of the sentence; if anything that
carries meaning is left over, nothing is drafted and the leftover is quoted back. So "the first
Monday of every month" is a question, never a guess at "every Monday".

The first line is the instruction. Later lines answer the questions it asked.
"""
from __future__ import annotations

import re

from countersign import grammar

NUM = r"(\d[\d,]*(?:\.\d+)?k?)(?![\w%]|\.\d|,\d)"
USD = rf"(?:\$\s?{NUM}|{NUM}\s+(?:dollars|bucks))"
PCT = r"(\d+(?:\.\d+)?)\s*(?:%|percent\b)"
# Lowercase words that are never read as a ticker. A ticker typed in lowercase is, with a note saying so
_WORDS = ("a|about|above|account|add|alert|all|also|am|an|and|any|as|ask|at|back|below|bid|buy|buys|by|call|calls|cash|close|cost|cover|day|"
          "days|down|drop|drops|each|else|ends|every|fall|falls|first|for|from|gain|gains|get|go|goes|gold|gtc|half|hits|hold|i|if|in|"
          "into|is|it|its|just|last|less|limit|lose|loses|me|money|month|more|most|my|no|not|now|of|off|oil|on|once|one|only|open|or|order|"
          "other|out|over|own|per|pm|price|put|puts|rest|rises|rise|say|sell|share|short|some|spend|stay|stock|stop|take|tell|than|that|the|"
          "them|then|they|third|this|time|to|today|trade|trim|two|under|until|up|want|week|what|when|while|with|worth|year|you")
SYM = rf"((?-i:[A-Z]{{1,5}}(?:[./][A-Z]{{1,2}})?)|(?!(?:{_WORDS})\b)(?-i:[a-z]{{1,5}}))\b(?!['%])"
HELD = (r"(?:any(?:thing)?(?:\s+(?:stock|position|holding))?|a\s+(?:stock|position|holding)|something)\s+(?:that\s+)?i\s+(?:own|hold|have)|"
        r"any\s+of\s+my\s+(?:stocks|positions|holdings)|any\s+(?:position|holding)")
WHO = rf"(?:\b(?P<held>{HELD})|\b(?P<it>(?-i:it|It))|\b(?P<sym>{SYM}))[\s|]+(?:has\s+|is\s+|goes\s+|trades\s+|ever\s+)?"
CLOSES = r"(?P<close>(?:closes?|ends?|finishes)\s+)?"
UP, DOWN = r"rises?|gains?|climbs?|jumps?|goes\s+up|up", r"drops?|falls?|dips?|loses?|declines?|goes\s+down|down"
OVER, UNDER = r"above|over", r"below|under"
COST = r"(?:(?:my|its|their|the)\s+)?(?:average\s+)?(?:cost(?:\s+basis)?|purchase\s+price|entry(?:\s+price)?)|what\s+i\s+paid(?:\s+for\s+it)?"
PRIOR = r"yesterday(?:'?s\s+close)?|(?:the|its)\s+(?:prior|previous|last)\s+close|today|(?:on|for|in)\s+(?:the|a)\s+day"
DAY = r"(?:mon|tue|wed|thu|fri)(?:day|sday|nesday|rsday)?s?"
ORDINAL = {"first": 1, "second": 2, "third": 3, "fifth": 5, "tenth": 10, "fifteenth": 15, "twentieth": 20}
PART = {"all": 100, "half": 50, "a half": 50, "a third": 100 / 3, "one third": 100 / 3, "1/3": 100 / 3, "two thirds": 200 / 3, "2/3": 200 / 3,
        "a quarter": 25, "one quarter": 25, "1/4": 25, "1/2": 50, "three quarters": 75, "3/4": 75}
SIDES = {"buy": "buy", "purchase": "buy", "invest": "buy", "put": "buy", "sell": "sell", "trim": "sell", "short": "sell_short",
         "sell short": "sell_short", "cover": "buy_to_cover", "buy to cover": "buy_to_cover"}
SIDE = r"\b(?P<side>buy\s+to\s+cover|sell\s+short|buy|purchase|invest|put|sell|trim|short|cover)\s+"
OBJ = rf"(?:\s+(?:worth\s+)?(?:(?:of|in|into|on)\s+)?(?:(?:my|the)\s+)?(?:(?P<it>(?-i:it|them))|(?P<sym>{SYM}))(?:\s+(?:stock|shares|position))?)?"
SIZES = (("notional", USD), ("percent_of_account", rf"{PCT}\s+of\s+(?:the|my)\s+account(?:'s\s+value)?"),
         ("percent_of_position", rf"{PCT}"), ("part", rf"({'|'.join(sorted(PART, key=len, reverse=True))})(?![\w/])"),
         ("shares", rf"{NUM}(?![- ]?days?\b)(?:\s+(?:more\s+)?(?:shares?|sh)\b)?"))
FILLER = set("if when whenever then please and but also i i'd i'll like to want can could you the a an my its of in into on at from for me it that "
             "them is be account once just so worth shares stock".split())
CONDITION = r"\b(if|when|whenever|once|every|each|until|unless|after|before|as soon as)\b"


def number(s: str) -> float:
    s = s.lower().replace(",", "")
    return float(s[:-1]) * 1000 if s.endswith("k") else float(s)


class _Text:
    """The sentence, less what has been understood so far."""

    def __init__(self, text: str):
        self.left = text

    def take(self, pattern: str, put: str = " | ") -> re.Match | None:
        m = re.search(pattern, self.left, re.I)
        if m:
            self.left = self.left[:m.start()] + put + self.left[m.end():]
        return m

    def unread(self) -> list[str]:
        out = []
        for part in re.split(r"[|;]|,(?!\d)|\.(?!\d)|[!?]", self.left):
            words = part.split()
            while words and words[0].lower().strip("'\"()-:") in FILLER | {""}:
                words.pop(0)
            while words and words[-1].lower().strip("'\"()-:") in FILLER | {""}:
                words.pop()
            if words:
                out.append(" ".join(words))
        return out


def _account(t: _Text, accounts: list[dict]) -> list[str]:
    """Accounts named in the text, by any word of the label that tells them apart ("the IRA", the last four digits)."""
    words = {a["id"]: {w.lower() for w in re.findall(r"\w{2,}", a["label"])} for a in accounts}
    every = sorted(set().union(*words.values()) if words else [], key=len, reverse=True)
    if not every:
        return []
    found: list[str] = []
    word = rf"\b(?:{'|'.join(map(re.escape, every))})\b"
    for m in reversed(list(re.finditer(rf"(?:\b(of|in|into|from|for|using|with|inside)\s+)?(?:(?:the|my)\s+)?(?<![$.\d])({word}(?:\W{{1,6}}{word})*)(?:\s+account\b)?", t.left, re.I))):
        said = {w.lower() for w in re.findall(r"\w{2,}", m.group(2))}
        fits = [i for i, w in words.items() if said <= w]
        if len(fits) == 1:
            found.append(fits[0])
            t.left = t.left[:m.start()] + (" of the account " if (m.group(1) or "").lower() == "of" else " | ") + t.left[m.end():]
    return sorted(set(found))


def read(text: str, accounts: list[dict]) -> dict:
    """The same document a model would return: {kind, spec, order, assumptions, questions}."""
    said = text.strip()
    plain = re.sub(r"\s*\n\s*", " | ", said.replace("’", "'").replace("—", " | ").replace("–", "-"))
    t = _Text(plain.lower() if plain.isupper() and " " in plain else plain)
    notes: list[str] = []
    ask: list[str] = []
    names = ", ".join(a["label"] for a in accounts)

    def ticker(m: re.Match) -> str | None:
        s = m.group("sym")
        if s and s != s.upper() and (note := f"“{s}” read as the ticker {s.upper()}") not in notes:
            notes.append(note)
        return s.upper() if s else None

    named = _account(t, accounts)
    if len(named) > 1:
        ask.append("That names more than one account. Which one?")
    no_trade = t.take(r"\b(?:don't|do\s+not|dont|never|without)\s+(?:sell|buy|trade|selling|buying|trading)(?:\s+(?:it|anything|them))?\b")
    alert = t.take(r"\b(?:alert|tell|notify|warn|ping)\s+me\b(?:\s+(?:if|when))?|\blet\s+me\s+know\b|^\s*alert\b") or no_trade
    cap = t.take(rf"\b(?:(?:at|for|spend)\s+(?:at\s+)?most|no\s+more\s+than|up\s+to|max(?:imum)?(?:\s+of)?|cap(?:ped)?(?:\s+(?:at|of|it\s+at))?)\s+{USD}(?!\s+(?:of|worth|in)\b)"
                 r"(?:\s+(?:each\s+time|every\s+time|per\s+fire|a\s+time|each|per\s+order))?")
    often = t.take(r"\b(?:at\s+most\s+|no\s+more\s+than\s+)?(?:(once)|(\d+)\s+times)\s+(?:a|per)\s+day\b")
    just_once = t.take(r"\b(?:just|only)\s+once\b|\bone\s+time\s+only\b")
    conditional = re.search(CONDITION, t.left, re.I)
    each = re.search(r"\bwhenever\b", t.left, re.I) or t.take(r"\b(?:every|each)\s+time\b")

    trigger, subject = _trigger(t, ticker, notes, ask)
    if trigger and trigger["type"] == "schedule":
        each = True
    standing = bool(trigger or conditional or alert)

    side, size, target = None, None, None
    sized = False
    for kind, pattern in SIZES:
        if m := t.take(SIDE + pattern + OBJ):
            side, size, target, sized = SIDES[" ".join(m.group("side").lower().split())], _size(kind, m), m, True
            break
    if not sized and (m := t.take(SIDE.rstrip("+").rstrip(r"\s") + OBJ)):
        side, target = SIDES[" ".join(m.group("side").lower().split())], m
        # "buy NVDA with 5% of my account", or the size given as an answer on its own line
        for kind, pattern in SIZES:
            if m := t.take(rf"(?:\bwith\s+|\busing\s+|\|\s*){pattern}(?=\s*(?:\||$))"):
                size = _size(kind, m)
                break
    symbol = ticker(target) if target else None
    if side and not symbol and subject and subject != "*":
        symbol = subject
        if not target.group("it"):
            notes.append(f"No symbol on the order: {subject}, the one the trigger watches")
    order = _terms(t, side, standing)
    if side and size and side == "buy" and standing and not cap and size["kind"] != "notional":
        cap = t.take(rf"\|\s*{USD}(?=\s*(?:\||$))")

    # ---- anything not understood stops here
    if left := t.unread():
        quoted = ", ".join(f"“{x}”" for x in left)
        return _out(standing, None, notes, [f"I couldn't read {quoted}, so nothing is drafted. The built-in reader knows a fixed set of phrasings: "
                                            f"reword it, or add a model key for free-form English. Your accounts: {names}."])
    if no_trade and side:
        ask.append("It says both to trade and not to. Which?")
    if standing and not trigger and not ask:
        ask.append("What should set it off? For example “if SPY closes below its 50-day”, “if NVDA rises above 140” or “every Monday at 10am”.")
    if not side and not alert:
        ask.append("What should it do: alert you, buy or sell?" if standing else "Buy or sell, how much, of what?")
    if trigger and not trigger.get("symbol") and trigger["type"] != "schedule":
        trigger["symbol"] = symbol
        if not symbol:
            ask.append("Which symbol should it watch?")
    if side:
        if not symbol:
            ask.append("Which symbol should it trade?")
        if size is None:
            ask.append(f"How much? For example “10 shares” or “{'half' if side == 'sell' else '$500'}”.")
        elif size["kind"] == "shares" and size["value"] != int(size["value"]):
            ask.append("Whole shares only: how many?")
        elif size["kind"] == "percent_of_position" and side in ("buy", "sell_short"):
            ask.append(f"{size['value']:.4g}% of what? For a part of the account, say “{size['value']:.4g}% of my account”.")
        elif size["kind"] == "percent_of_account" and side != "buy":
            ask.append("A sale is sized in shares, dollars or a part of what you hold, like “half”. How much?")
    account = named[0] if named else accounts[0]["id"] if len(accounts) == 1 else None
    if side and not account:
        ask.append(f"Which account: {names}?")

    if not standing:
        if cap or often or just_once:
            ask.append("Limits on spending or on how often belong to a standing instruction. How much is this one order?")
        if ask or not side or not size:
            return _out(False, None, notes, ask)
        field = {"shares": "qty"}.get(size["kind"], size["kind"])
        return _out(False, {"account": account, "symbol": symbol, "side": side,
                            field: int(size["value"]) if field == "qty" else size["value"]} | order, notes, ask)

    action: dict = {"alert_only": True}
    caps: dict = {"max_fires_per_day": int(often.group(2) or 1) if often else 1}
    if trigger and trigger.get("symbol") == "*":
        if side:
            ask.append("A trigger on everything you hold can only alert you. Name one symbol to trade it.")
        if not often:
            caps["max_fires_per_day"] = 20
        if named:
            trigger["account"] = account
    if trigger and trigger.get("basis") == "cost_basis":
        if named:
            trigger["account"] = account
        elif len(accounts) > 1:
            notes.append("Your cost is averaged over every account that holds it")
    if side:
        if side not in ("buy", "sell"):
            ask.append("An agent can only buy, or sell what you hold. Shorting isn't supported.")
        if bad := [k for k in ("stop", "bracket_stop", "bracket_target") if k in order]:
            ask.append(f"An agent's order can't carry a {bad[0].split('_')[-1]} yet. Leave it out, or place this one from the ticket.")
        if side == "buy":
            if cap:
                caps["max_notional_per_fire"] = number(cap.group(1) or cap.group(2))
            elif size and size["kind"] == "notional":
                caps["max_notional_per_fire"] = size["value"]
            elif size:
                ask.append("What's the most it may spend each time? For example “at most $5,000”.")
        elif cap:
            ask.append("A dollar cap applies to buys. A sell is already limited to what the account holds. Leave the cap out?")
        if size and size["kind"] == "percent_of_account":
            notes.append("The percentage is the size of this one buy, worked out when it fires. Shares you already hold don't count toward it")
        if order.get("type") != "limit":
            notes.append("A market order" + (". A daily close is known after the bell, so it waits for the next open"
                                             if trigger and (trigger.get("on_close") or trigger["type"] == "ma_close") else ""))
        if size and not ask:
            action = {"alert_only": False, "ticket": {"account": account, "symbol": symbol, "side": side, "quantity": size,
                                                      "order_type": order.get("type", "market"), "tif": order.get("tif", "day")}
                      | ({"limit": order["limit"]} if "limit" in order else {})}
    if just_once and trigger and trigger["type"] == "schedule":
        each = False
    if ask or not trigger:
        return _out(True, None, notes, ask)
    first = said.splitlines()[0]
    return _out(True, {"id": grammar.slug(first), "name": " ".join(first.split()[:5])[:60], "prompt": said, "trigger": trigger,
                       "mode": "whenever" if each else "once", "action": action, "caps": caps, "state": "paused"}, notes, ask)


def _out(standing: bool, draft: dict | None, notes: list[str], ask: list[str]) -> dict:
    return {"kind": "agent" if standing else "order", "spec": draft if standing else None, "order": None if standing else draft,
            "assumptions": notes, "questions": ask}


def _size(kind: str, m: re.Match) -> dict:
    raw = next(g for g in (m.groups()[1:] if "side" in m.groupdict() else m.groups()) if g)
    if kind == "part":
        return {"kind": "percent_of_position", "value": PART[" ".join(raw.lower().split())]}
    return {"kind": kind, "value": number(raw)}


def _trigger(t: _Text, ticker, notes: list[str], ask: list[str]) -> tuple[dict | None, str | None]:
    """(the trigger, the symbol it watches: None when the sentence only says "it")."""
    def who(m: re.Match) -> str | None:
        return "*" if m.group("held") else ticker(m)

    if m := t.take(WHO + rf"(?:closes?|ends?|finishes)\s+(?P<op>{OVER}|{UNDER})\s+(?:(?:its|the|their|a)\s+)?(?P<n>\d+)[- ]?(?:days?|sessions?)\b"
                   r"(?:\s+(?P<ma>simple|exponential|sma|ema)\b)?(?:\s+(?:moving\s+average|average|ma)\b)?"):
        kind = "ema" if (m.group("ma") or "").lower().startswith("e") else "sma"
        n = int(m.group("n"))
        if not 2 <= n <= 400:
            ask.append("A moving average can be 2 to 400 days. Which length?")
        if not m.group("ma"):
            notes.append(f"“{n}-day” read as the simple moving average of the last {n} daily closes")
        return {"type": "ma_close", "symbol": who(m), "ma": kind, "length": n,
                "op": "closes_above" if re.fullmatch(OVER, m.group("op"), re.I) else "closes_below"}, who(m)

    if m := t.take(WHO + rf"{CLOSES}(?:(?P<up>{UP})|(?P<down>{DOWN}))?\s*(?:by\s+|more\s+than\s+|at\s+least\s+)?{PCT.replace('(', '(?P<pct>', 1)}(?:\s+or\s+more)?"
                   rf"(?:\s+(?:(?P<over>{OVER})|(?P<under>{UNDER})|from|on|vs|against|of))?(?:\s*(?:(?P<cost>{COST})|(?P<prior>{PRIOR}))(?!\w))?"):
        up, down = m.group("up") or m.group("over"), m.group("down") or m.group("under")
        if bool(up) == bool(down):
            ask.append("Is that a rise or a fall?")
        if not m.group("cost") and not m.group("prior"):
            if m.group("over") or m.group("under"):
                ask.append("Above or below what: your cost, or the prior close?")
            notes.append("The move is measured from the prior close")
        pct = float(m.group("pct"))
        return {"type": "pct_move", "symbol": who(m), "basis": "cost_basis" if m.group("cost") else "prev_close",
                "op": "drops_below" if down else "rises_above", "pct": -pct if down else pct, "on_close": bool(m.group("close"))}, who(m)

    if m := t.take(WHO + rf"{CLOSES}(?:(?:{UP}|{DOWN}|crosses|breaks|moves|gets)\s+)?(?:(?P<over>{OVER})|(?P<under>{UNDER})|(?P<hit>hits|reaches|touches|crosses|to))\s+\$?{NUM.replace('(', '(?P<px>', 1)}"
                   r"(?![- ]?days?\b|\s+(?:shares|percent)\b)"):
        op = "rises_above" if m.group("over") else "drops_below" if m.group("under") else "crosses"
        if op == "crosses":
            notes.append("It goes off when the price crosses that level from either side")
        return {"type": "price", "symbol": who(m), "op": op, "value": number(m.group("px")), "on_close": bool(m.group("close"))}, who(m)

    trigger: dict | None = None
    if m := t.take(r"\b(?:on\s+)?(?:the\s+)?(?:(?P<word>" + "|".join(ORDINAL) + r")|(?P<n>\d{1,2})(?:st|nd|rd|th))(?:\s+day)?\s+of\s+(?:every|each|the)\s+month\b"):
        day = ORDINAL[m.group("word").lower()] if m.group("word") else int(m.group("n"))
        if not 1 <= day <= 28:
            ask.append("Not every month has that day. Which day, from the 1st to the 28th?")
        trigger = {"type": "schedule", "month_day": day}
        notes.append(f"If day {day} is on a weekend, it goes on the Monday")
    elif m := t.take(rf"\b(?:every|each)\s+(?:week\s+on\s+)?(?:(?P<all>(?:week|trading\s+)?day)|(?P<days>{DAY}(?:\s*(?:,\s*and|,|and|&)\s*{DAY})*))\b"):
        trigger = {"type": "schedule", "days": list(grammar.DAYS) if m.group("all") else
                   [d for d in grammar.DAYS if re.search(rf"\b{d}", m.group("days"), re.I)]}
    if trigger is None:
        return None, None
    if t.take(r"\bat\s+(?:the\s+)?open\b"):
        time = "09:30"
    elif t.take(r"\bat\s+noon\b"):
        time = "12:00"
    elif m := t.take(r"\bat\s+(\d{1,2})(?::([0-5]\d))?\s*(am|pm|a\.m\.|p\.m\.)?(?!\w)(?:\s*(?:et|eastern|new\s+york)(?:\s+time)?\b)?"):
        h, half = int(m.group(1)), (m.group(3) or "").lower()[:1]
        if h > 23 or half and not 1 <= h <= 12 or not half and h < 8:
            ask.append("What time? For example “at 10am” or “at 3:30pm”, New York time.")
        h = h % 12 + (12 if half == "p" else 0) if half else h
        time = f"{h:02d}:{m.group(2) or '00'}"
    else:
        time = "10:00"
        notes.append("No time given: 10:00, New York time")
    return trigger | {"time": time}, None


def _terms(t: _Text, side: str | None, standing: bool) -> dict:
    """Limit, stop, target and how long the order stays good."""
    o: dict = {}
    if m := t.take(rf"(?:\b(?:with|at)\s+)?(?:\ba\s+)?\b(?:limit|lmt)(?:\s+(?:price|order))?(?:\s+(?:of|at))?\s+\$?{NUM}|\bat\s+\$?{NUM}\s+(?:or\s+better|limit)\b"):
        o.update(type="limit", limit=number(m.group(1) or m.group(2)))
    if m := t.take(rf"(?:\bwith\s+)?(?:\ba\s+)?\bstop(?:\s+loss)?(?:\s+(?:at|of))?\s+\$?{NUM}"):
        # On a buy or a short it protects the new position; on a sell or a cover it is the order itself
        if side in ("buy", "sell_short"):
            o["bracket_stop"] = number(m.group(1))
        else:
            o.update(type="stop_limit" if "limit" in o else "stop", stop=number(m.group(1)))
    if side in ("buy", "sell_short") and (m := t.take(rf"(?:\bwith\s+)?(?:\ba\s+)?\btarget(?:\s+(?:at|of))?\s+\$?{NUM}")):
        o["bracket_target"] = number(m.group(1))
    if t.take(r"\b(?:gtc|good\s+(?:till?|until)\s+cancell?ed|until\s+(?:i\s+)?cancel(?:l?ed)?)\b"):
        o["tif"] = "gtc"
    else:
        t.take(r"\b(?:good\s+for\s+(?:the|today|a)\s*(?:day)?|day\s+order)\b")
    t.take(r"\b(?:at\s+(?:the\s+)?market(?:\s+price)?|(?:as\s+)?(?:a\s+)?market\s+order)\b")
    return o
