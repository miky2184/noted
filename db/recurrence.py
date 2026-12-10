"""Ricorrenze dei task: regola testuale compatta → prossima data.

Regole valide (stringa canonica salvata su Note.recurrence):
    daily · weekdays · weekly · weekly:N (N=0 lun … 6 dom)
    monthly · monthend · yearly · every:N:days|weeks|months

Il modello è "alla Todoist": quando un task ricorrente viene completato ne nasce
il successivo. La data successiva segue il calendario (non il giorno in cui lo
chiudi): un task settimanale in ritardo di tre settimane, chiuso oggi, genera il
prossimo giorno utile futuro — non tre scadenze arretrate.
"""
import calendar
import re
from datetime import date, timedelta
from typing import Optional

_RULE_RE = re.compile(r"^(daily|weekdays|weekly|weekly:[0-6]|monthly|monthend|yearly|every:[1-9]\d{0,2}:(days|weeks|months))$")
_WEEKDAYS_IT = ["lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica"]


def is_valid(rule: Optional[str]) -> bool:
    return bool(rule) and bool(_RULE_RE.match(rule))


def _add_months(d: date, n: int) -> date:
    m = d.month - 1 + n
    y, m = d.year + m // 12, m % 12 + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def _month_end(d: date) -> date:
    return date(d.year, d.month, calendar.monthrange(d.year, d.month)[1])


def step(rule: str, d: date) -> date:
    """La data successiva a `d` secondo la regola (strettamente dopo)."""
    if rule == "daily":
        return d + timedelta(days=1)
    if rule == "weekdays":
        n = d + timedelta(days=1)
        while n.weekday() >= 5:
            n += timedelta(days=1)
        return n
    if rule == "weekly":
        return d + timedelta(days=7)
    if rule.startswith("weekly:"):
        target = int(rule.split(":")[1])
        return d + timedelta(days=(target - d.weekday()) % 7 or 7)
    if rule == "monthly":
        return _add_months(d, 1)
    if rule == "monthend":
        end = _month_end(d)
        return end if end > d else _month_end(d + timedelta(days=1))
    if rule == "yearly":
        return _add_months(d, 12)
    _, n, unit = rule.split(":")
    n = int(n)
    return d + timedelta(days=n) if unit == "days" else d + timedelta(weeks=n) if unit == "weeks" else _add_months(d, n)


def next_date(rule: str, base: Optional[date], today: date) -> date:
    """Prossima scadenza dopo `base` (se manca, da oggi), sempre nel futuro rispetto a oggi."""
    base = base or today
    nxt = step(rule, base)
    while nxt <= today:                      # chiuso in ritardo: salta le date già passate
        nxt = step(rule, nxt)
    return nxt


def first_occurrence(rule: str, today: date) -> date:
    """Prima scadenza di un task appena creato con questa regola e senza data."""
    if rule == "daily":
        return today
    if rule == "weekdays":
        return today if today.weekday() < 5 else step(rule, today)
    if rule == "monthend":
        return _month_end(today)
    if rule.startswith("weekly:"):
        return step(rule, today)             # "ogni lunedì" detto di lunedì = lunedì prossimo
    return today


def label(rule: Optional[str]) -> str:
    if not is_valid(rule):
        return ""
    fixed = {"daily": "ogni giorno", "weekdays": "ogni giorno feriale", "weekly": "ogni settimana",
             "monthly": "ogni mese", "monthend": "ogni fine mese", "yearly": "ogni anno"}
    if rule in fixed:
        return fixed[rule]
    if rule.startswith("weekly:"):
        return f"ogni {_WEEKDAYS_IT[int(rule.split(':')[1])]}"
    _, n, unit = rule.split(":")
    n = int(n)
    word = {"days": ("giorno", "giorni"), "weeks": ("settimana", "settimane"), "months": ("mese", "mesi")}[unit]
    return f"ogni {n} {word[0] if n == 1 else word[1]}"


def future_dates(rule: Optional[str], anchor: Optional[date], today: date,
                 horizon_days: int = 366, limit: int = 24) -> list[date]:
    """Prossime occorrenze dopo `anchor` (e dopo oggi) entro l'orizzonte: servono al Gantt per mostrare,
    sbiadite, il ritmo della serie. Non sono task veri: nascono solo quando completi l'attuale."""
    if not is_valid(rule) or anchor is None:
        return []
    out, d = [], anchor
    for _ in range(800):
        d = step(rule, d)
        if d > today + timedelta(days=horizon_days) or len(out) >= limit:
            break
        if d > today:
            out.append(d)
    return out
