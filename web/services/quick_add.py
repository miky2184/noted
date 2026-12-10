"""Inserimento rapido: ricava cliente, progetto, scadenza, priorità, stato e
assegnatari da una sola riga di testo. Solo regole, nessun modello AI: è
istantaneo, prevedibile e funziona offline.

Sintassi (tutto opzionale, in qualsiasi posizione):
    #progetto            progetto (anche parziale: #monitoring → MONITORING TOOL)
    #cliente/progetto    cliente e progetto espliciti
    @persona             assegnatario (convenzione già usata da noted)
    !alta  !bassa  !!    priorità
    /wip /attesa /bloccato /fatto /nota    stato (/nota = appunto senza stato)
    sollecito venerdì · sollecita il 20/11 · ricordami tra 3 giorni
                         data di sollecito (il task passa "in attesa")
    ogni lunedì · ogni giorno · ogni giorno feriale · ogni settimana · ogni 2 settimane
    ogni mese · ogni fine mese · ogni 3 mesi · ogni anno       ricorrenza
    domani, venerdì, 15/11, 3 dicembre, tra 2 settimane, fine mese,
    entro il …, dal 10/11 al 20/11          date
Nomi con spazi: #"data platform" oppure #data_platform.
"""
import calendar
import re
from datetime import date, timedelta
from typing import Optional

_MONTHS = {
    "gennaio": 1, "febbraio": 2, "marzo": 3, "aprile": 4, "maggio": 5, "giugno": 6,
    "luglio": 7, "agosto": 8, "settembre": 9, "ottobre": 10, "novembre": 11, "dicembre": 12,
}
_WEEKDAYS = {
    "lunedì": 0, "lunedi": 0, "martedì": 1, "martedi": 1, "mercoledì": 2, "mercoledi": 2,
    "giovedì": 3, "giovedi": 3, "venerdì": 4, "venerdi": 4, "sabato": 5, "domenica": 6,
}
_MONTH_ALT = "|".join(sorted(_MONTHS, key=len, reverse=True))
_WEEKDAY_ALT = "|".join(sorted(_WEEKDAYS, key=len, reverse=True))

_DATE = (
    r"(?:\d{4}-\d{2}-\d{2}"
    r"|\d{1,2}/\d{1,2}(?:/\d{2,4})?"
    rf"|\d{{1,2}}\s+(?:{_MONTH_ALT})(?:\s+\d{{4}})?"
    r"|oggi|dopodomani|domani"
    rf"|{_WEEKDAY_ALT}"
    r"|tra\s+\d+\s+(?:giorn\w+|settiman\w+|mes\w+)"
    r"|(?:a\s+)?fine\s+mese"
    r"|prossima\s+settimana|settimana\s+prossima|prossimo\s+mese)"
)
_RANGE_RE = re.compile(rf"(?<!\w)dal\s+({_DATE})\s+al\s+({_DATE})(?!\w)", re.IGNORECASE)
_SINGLE_RE = re.compile(rf"(?<!\w)(?:entro(?:\s+il)?\s+|scadenza\s+)?({_DATE})(?!\w)", re.IGNORECASE)

_NUM_WORDS = {"un": 1, "una": 1, "due": 2, "tre": 3, "quattro": 4, "sei": 6, "dodici": 12}
_NUM = r"(\d{1,3}|un|una|due|tre|quattro|sei|dodici)"
_RECUR_RE = re.compile(
    r"(?<!\w)(?:"
    r"(?P<feriali>(?:ogni|tutti\s+i)\s+giorn[oi]\s+feria(?:li|le)|nei\s+giorni\s+feria(?:li|le))"
    rf"|(?P<wd>ogni\s+(?:{_WEEKDAY_ALT}))"
    rf"|ogni\s+(?P<n>{_NUM})\s+(?P<unit>giorn[oi]|settiman[ae]|mes[ei])"
    r"|(?P<fm>ogni\s+fine\s+mese)"
    r"|(?P<trim>ogni\s+trimestre)"
    r"|(?P<daily>ogni\s+giorno|tutti\s+i\s+giorni)"
    r"|(?P<weekly>ogni\s+settimana)"
    r"|(?P<monthly>ogni\s+mese)"
    r"|(?P<yearly>ogni\s+anno)"
    r")(?!\w)", re.IGNORECASE)
_FOLLOWUP_RE = re.compile(
    rf"(?<!\w)(?:sollecit[ao]|follow-?up|ricordami|ricorda)\s+(?:il\s+|entro\s+)?({_DATE})(?!\w)", re.IGNORECASE)
_PRIORITY_RE = re.compile(r"(?<!\S)(?:!(alta|high|media|medium|bassa|low)|(!{2,3}))(?!\S)", re.IGNORECASE)
_STATUS_WORDS = {
    "wip": "wip", "corso": "wip", "attesa": "waiting", "waiting": "waiting",
    "bloccato": "blocked", "blocked": "blocked", "fatto": "done", "done": "done",
    "todo": "todo", "nota": None,
}
_STATUS_RE = re.compile(rf"(?<!\S)/({'|'.join(_STATUS_WORDS)})(?!\S)", re.IGNORECASE)
_TOKEN = r'(?:"[^"]+"|[\w][\w\-\.]*(?:/[\w][\w\-\.]*)?)'
_HASH_RE = re.compile(rf"(?<!\S)#({_TOKEN})")
_AT_RE = re.compile(r"(?<!\S)@([\w][\w\.\-àèìòùáéíóú]*)")
_DANGLING = re.compile(r"(?:\s+(?:per|entro|il|di|a|da|e|con))+\s*$", re.IGNORECASE)


def _month_end(d: date) -> date:
    return date(d.year, d.month, calendar.monthrange(d.year, d.month)[1])


def parse_date(s: str, today: date) -> Optional[date]:
    """Interpreta una singola espressione di data; None se non valida."""
    s = " ".join(s.lower().split())
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
            return date.fromisoformat(s)
        m = re.fullmatch(r"(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?", s)
        if m:
            day, month, year = int(m[1]), int(m[2]), m[3]
            if year:
                y = int(year)
                return date(y + 2000 if y < 100 else y, month, day)
            d = date(today.year, month, day)
            return date(today.year + 1, month, day) if (today - d).days > 180 else d
        m = re.fullmatch(rf"(\d{{1,2}})\s+({_MONTH_ALT})(?:\s+(\d{{4}}))?", s)
        if m:
            day, month = int(m[1]), _MONTHS[m[2]]
            if m[3]:
                return date(int(m[3]), month, day)
            d = date(today.year, month, day)
            return date(today.year + 1, month, day) if (today - d).days > 180 else d
    except ValueError:
        return None
    if s == "oggi":
        return today
    if s == "domani":
        return today + timedelta(days=1)
    if s == "dopodomani":
        return today + timedelta(days=2)
    if s in _WEEKDAYS:
        # il prossimo giorno con quel nome (mai oggi: per oggi si scrive "oggi")
        ahead = (_WEEKDAYS[s] - today.weekday()) % 7 or 7
        return today + timedelta(days=ahead)
    m = re.fullmatch(r"tra (\d+) (giorn\w+|settiman\w+|mes\w+)", s)
    if m:
        n, unit = int(m[1]), m[2]
        if unit.startswith("giorn"):
            return today + timedelta(days=n)
        if unit.startswith("settiman"):
            return today + timedelta(weeks=n)
        month = today.month - 1 + n
        year, month = today.year + month // 12, month % 12 + 1
        return date(year, month, min(today.day, calendar.monthrange(year, month)[1]))
    if s.endswith("fine mese"):
        return _month_end(today)
    if s in ("prossima settimana", "settimana prossima"):
        return today + timedelta(days=7 - today.weekday())
    if s == "prossimo mese":
        first = _month_end(today) + timedelta(days=1)
        return first
    return None


def _resolve(token: str, known: list[str], fuzzy: bool = True) -> tuple[str, bool]:
    """Nome canonico dal testo digitato: esatto > unico prefisso > unica
    sottostringa tra i nomi già noti; altrimenti nuovo (MAIUSCOLO). Ritorna (nome, è_nuovo)."""
    t = token.strip('"').replace("_", " ").strip().lower()
    by_lower = {k.lower(): k for k in known}
    if t in by_lower:
        return by_lower[t], False
    for test in ((lambda k: k.startswith(t), lambda k: t in k) if fuzzy else ()):
        hits = [k for k in by_lower if test(k)]
        if len(hits) == 1:
            return by_lower[hits[0]], False
    return t.upper(), True


def _resolve_person(token: str, people: list[str]) -> str:
    """@mar → mario se nel Team c'è una sola persona che inizia così (o la contiene); altrimenti il testo digitato."""
    t = token.lower()
    by_lower = {p.lower(): p.lower() for p in people}
    if t in by_lower:
        return by_lower[t]
    for test in (lambda k: k.startswith(t), lambda k: t in k):
        hits = [k for k in by_lower if test(k)]
        if len(hits) == 1:
            return hits[0]
    return t


def parse_quick(text: str, today: date, clients: list[str],
                projects: list[tuple[str, Optional[str]]], people: Optional[list[str]] = None) -> dict:
    """`projects` = coppie (progetto, cliente più frequente) già note; `people` = nomi del Team
    (per completare gli @assegnatari digitati a metà)."""
    work = text
    out: dict = {"cliente": None, "project": None, "assignee": None, "priority": None,
                 "status": None, "start_date": None, "due_date": None, "followup_date": None, "recurrence": None,
                 "new_cliente": False, "new_project": False, "recognized": False}

    def cut(regex, handler):
        nonlocal work
        found = []
        def repl(m):
            found.append(handler(m))
            return " "
        work = regex.sub(repl, work)
        return found

    # stato
    st = cut(_STATUS_RE, lambda m: m.group(1).lower())
    if st:
        out["status"] = _STATUS_WORDS[st[0]]
        out["status_explicit"] = True
        out["recognized"] = True
    # priorità
    pr = cut(_PRIORITY_RE, lambda m: (m.group(1) or "!!").lower())
    if pr:
        p = pr[0]
        out["priority"] = "high" if p in ("alta", "high", "!!", "!!!") else "low" if p in ("bassa", "low") else "medium"
        out["recognized"] = True
    # assegnatari
    mentioned = cut(_AT_RE, lambda m: _resolve_person(m.group(1), people or []))
    if mentioned:
        out["assignee"] = ",".join(dict.fromkeys(mentioned))
        out["recognized"] = True
    # #cliente/progetto, #progetto, #cliente
    tags = cut(_HASH_RE, lambda m: m.group(1))
    proj_names = [p for p, _ in projects]
    if tags:
        raw = tags[0]
        if "/" in raw and not raw.startswith('"'):
            c_raw, p_raw = raw.split("/", 1)
            out["cliente"], out["new_cliente"] = _resolve(c_raw, clients)
            out["project"], out["new_project"] = _resolve(p_raw, proj_names)
        else:
            # esatto prima (progetto, poi cliente), poi corrispondenza parziale: così
            # #DB è il cliente DB anche se esiste un progetto "BSN DB"
            for fuzzy in (False, True):
                p_name, p_new = _resolve(raw, proj_names, fuzzy)
                c_name, c_new = _resolve(raw, clients, fuzzy)
                if not p_new:
                    out["project"] = p_name
                    break
                if not c_new:
                    out["cliente"] = c_name
                    break
            else:
                out["project"], out["new_project"] = p_name, True
        out["recognized"] = True
    # cliente dedotto dal progetto già esistente
    if out["project"] and not out["cliente"]:
        for p, c in projects:
            if p == out["project"] and c:
                out["cliente"] = c
                break

    # ricorrenza: prima delle date ("ogni lunedì", "ogni fine mese" contengono parole-data)
    m = _RECUR_RE.search(work)
    if m:
        g = m.groupdict()
        rule = None
        if g["feriali"]:
            rule = "weekdays"
        elif g["wd"]:
            rule = f"weekly:{_WEEKDAYS[g['wd'].split()[-1].lower()]}"
        elif g["n"]:
            n = int(g["n"]) if g["n"].isdigit() else _NUM_WORDS[g["n"].lower()]
            unit = {"g": "days", "s": "weeks", "m": "months"}[g["unit"][0].lower()]
            rule = {"days": "daily", "weeks": "weekly", "months": "monthly"}[unit] if n == 1 \
                else f"every:{n}:{unit}"
        elif g["fm"]:
            rule = "monthend"
        elif g["trim"]:
            rule = "every:3:months"
        elif g["daily"]:
            rule = "daily"
        elif g["weekly"]:
            rule = "weekly"
        elif g["monthly"]:
            rule = "monthly"
        elif g["yearly"]:
            rule = "yearly"
        if rule:
            out["recurrence"] = rule
            work = work[:m.start()] + " " + work[m.end():]
            out["recognized"] = True

    # sollecito: prima di tutto, perché la sua data non diventi la scadenza
    m = _FOLLOWUP_RE.search(work)
    if m:
        d = parse_date(m.group(1), today)
        if d:
            out["followup_date"] = d.isoformat()
            work = work[:m.start()] + " " + work[m.end():]
            out["recognized"] = True

    # date: prima l'intervallo "dal … al …", poi una data singola (= scadenza)
    m = _RANGE_RE.search(work)
    if m:
        d1, d2 = parse_date(m.group(1), today), parse_date(m.group(2), today)
        if d1 and d2:
            out["start_date"], out["due_date"] = d1.isoformat(), d2.isoformat()
            work = work[:m.start()] + " " + work[m.end():]
            out["recognized"] = True
    if not out["due_date"]:
        for m in _SINGLE_RE.finditer(work):
            d = parse_date(m.group(1), today)
            if d:
                out["due_date"] = d.isoformat()
                work = work[:m.start()] + " " + work[m.end():]
                out["recognized"] = True
                break

    # ricorrenza senza data: la scadenza è la prima occorrenza (es. "ogni lunedì" → il prossimo lunedì)
    if out["recurrence"] and not out["due_date"]:
        from db.recurrence import first_occurrence
        out["due_date"] = first_occurrence(out["recurrence"], today).isoformat()

    content = " ".join(work.split())
    content = _DANGLING.sub("", content).strip(" ,;:-")
    out["content"] = content or text.strip()
    # Una scadenza o una priorità fanno di una riga un'attività; senza segnali
    # resta un appunto (nessuno stato), come prima.
    if out["status"] is None and not out.get("status_explicit"):
        if out["followup_date"]:
            out["status"] = "waiting"          # un sollecito presuppone che si stia aspettando
        elif out["due_date"] or out["priority"] or out["recurrence"]:
            out["status"] = "todo"
    out.pop("status_explicit", None)
    return out


_UPDATE_STATUS_LABEL = {"todo": "da fare", "wip": "in corso", "waiting": "in attesa", "blocked": "bloccato",
                        "done": "fatto"}


def parse_update(text: str, today: date) -> dict:
    """Interpreta il testo di un AGGIORNAMENTO a un task. Solo comandi espliciti:
        /wip /attesa /bloccato /fatto …   → cambia lo stato del task
        sollecito 18/11 · sollecita venerdì → imposta la data di sollecito
    Le date "nude" (es. "risponde domani") restano testo: in un aggiornamento descrivono
    cosa è successo, non devono spostare scadenze. Ritorna content (testo senza i comandi,
    o una descrizione dei cambiamenti se resta vuoto), status, followup_date, changes."""
    work = text
    out: dict = {"status": None, "followup_date": None, "changes": []}

    m = _STATUS_RE.search(work)
    if m and _STATUS_WORDS[m.group(1).lower()] is not None:       # /nota non ha senso qui
        out["status"] = _STATUS_WORDS[m.group(1).lower()]
        work = work[:m.start()] + " " + work[m.end():]
        out["changes"].append(f"stato: {_UPDATE_STATUS_LABEL.get(out['status'], out['status'])}")
    m = _FOLLOWUP_RE.search(work)
    if m:
        d = parse_date(m.group(1), today)
        if d:
            out["followup_date"] = d.isoformat()
            work = work[:m.start()] + " " + work[m.end():]
            out["changes"].append(f"sollecito: {d.strftime('%d/%m/%Y')}")

    content = " ".join(work.split()).strip(" ,;:-")
    out["content"] = content or " · ".join(out["changes"]).capitalize()
    return out
