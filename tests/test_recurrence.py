from datetime import date

import pytest

from db.recurrence import first_occurrence, is_valid, label, next_date, step

T = date(2026, 11, 12)      # giovedì


def test_validation_and_labels():
    for ok in ("daily", "weekdays", "weekly", "weekly:0", "weekly:6", "monthly", "monthend", "yearly", "every:2:weeks", "every:15:days"):
        assert is_valid(ok), ok
    for bad in (None, "", "weekly:7", "every:0:days", "every:2:years", "ogni giorno", "monthly:3", "DAILY"):
        assert not is_valid(bad), bad
    assert label("weekly:0") == "ogni lunedì" and label("every:1:weeks") == "ogni 1 settimana"
    assert label("every:3:months") == "ogni 3 mesi" and label("monthend") == "ogni fine mese" and label("boh") == ""


def test_steps():
    assert step("daily", T) == date(2026, 11, 13)
    assert step("weekdays", date(2026, 11, 13)) == date(2026, 11, 16)          # venerdì → lunedì
    assert step("weekly", T) == date(2026, 11, 19)
    assert step("weekly:0", T) == date(2026, 11, 16) and step("weekly:3", T) == date(2026, 11, 19)   # stesso giorno → +7
    assert step("monthly", date(2026, 1, 31)) == date(2026, 2, 28)             # clamp fine mese
    assert step("monthend", date(2026, 11, 12)) == date(2026, 11, 30)
    assert step("monthend", date(2026, 11, 30)) == date(2026, 12, 31)
    assert step("monthend", date(2026, 12, 31)) == date(2027, 1, 31)
    assert step("yearly", date(2028, 2, 29)) == date(2029, 2, 28)
    assert step("every:2:weeks", T) == date(2026, 11, 26) and step("every:10:days", T) == date(2026, 11, 22)
    assert step("every:3:months", date(2026, 11, 30)) == date(2027, 2, 28)


def test_next_date_follows_calendar_not_completion_day():
    assert next_date("weekly", date(2026, 11, 19), T) == date(2026, 11, 26)          # chiuso in anticipo
    assert next_date("weekly", T, T) == date(2026, 11, 19)                           # chiuso il giorno stesso
    assert next_date("weekly", date(2026, 10, 22), T) == date(2026, 11, 19)          # 3 settimane in ritardo: niente scadenze passate
    assert next_date("daily", date(2026, 11, 1), T) == date(2026, 11, 13)
    assert next_date("monthly", date(2026, 9, 15), T) == date(2026, 11, 15)        # prima data di calendario futura
    assert next_date("weekly:0", None, T) == date(2026, 11, 16)                      # senza scadenza: da oggi


def test_first_occurrence():
    assert first_occurrence("daily", T) == T
    assert first_occurrence("weekdays", date(2026, 11, 14)) == date(2026, 11, 16)    # sabato → lunedì
    assert first_occurrence("weekly:3", T) == date(2026, 11, 19)
    assert first_occurrence("monthend", T) == date(2026, 11, 30)
    assert first_occurrence("monthly", T) == T


def test_future_dates_for_gantt():
    from datetime import date
    from db import recurrence
    out = recurrence.future_dates("monthend", date(2026, 12, 31), date(2026, 12, 10), horizon_days=120)
    assert out == [date(2027, 1, 31), date(2027, 2, 28), date(2027, 3, 31)]
    # un'ancora vecchia non produce date nel passato; regola assente/non valida = nessuna occorrenza
    assert all(d > date(2026, 12, 10) for d in recurrence.future_dates("weekly", date(2026, 1, 5), date(2026, 12, 10)))
    assert recurrence.future_dates(None, date(2026, 12, 31), date(2026, 12, 10)) == []
