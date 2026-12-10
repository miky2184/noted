import importlib
from datetime import date, datetime, timedelta

import pytest

from db.notifications import build_digest, should_notify

CFG = {"enabled": True, "time": "09:15", "days": [0, 1, 2, 3, 4]}


def _d(n):
    return (date.today() + timedelta(days=n)).isoformat()


def _mk(client, **kw):
    assert client.post("/api/notes?ctx=work", json={"content": "x", **kw}).status_code == 201


def _digest():
    engine = importlib.import_module("db.engine")
    with engine.get_session() as s:
        return build_digest(s)


def test_digest_is_none_when_nothing_to_report(client):
    _mk(client, content="task futuro", status="todo", due_date=_d(5))
    _mk(client, content="appunto", )
    _mk(client, content="già fatto, scaduto", status="done", due_date=_d(-3))
    _mk(client, content="sollecito futuro", status="waiting", followup_date=_d(2))
    assert _digest() is None


def test_digest_counts_categories_once_in_priority_order(client):
    _mk(client, content="attendo accessi Rossi", status="waiting", followup_date=_d(0), due_date=_d(-2))   # sollecito (non anche scaduto)
    _mk(client, content="risposta budget", status="waiting", followup_date=_d(-3))
    _mk(client, content="consegna scaduta", status="todo", due_date=_d(-1))
    _mk(client, content="report di oggi", status="wip", due_date=_d(0))
    _mk(client, content="chiuso", status="done", due_date=_d(0))
    _mk(client, content="meeting", tags="meeting", due_date=_d(0))                                         # non è un task
    d = _digest()
    assert d["counts"] == {"followups": 2, "overdue": 1, "due_today": 1}
    assert d["subtitle"] == "2 solleciti · 1 scaduta · 1 in scadenza oggi"
    assert d["message"].splitlines() == ["🔔 risposta budget", "🔔 attendo accessi Rossi", "⚠️ consegna scaduta"] + ["…e altri 1"]
    assert d["title"] == "noted — da fare oggi"


def test_digest_singular_forms_and_truncation(client):
    _mk(client, content="a" * 200, status="todo", due_date=_d(0))
    d = _digest()
    assert d["subtitle"] == "1 in scadenza oggi"
    line = d["message"]
    assert len(line) <= 70 + 3 and line.endswith("…")


def test_digest_covers_all_contexts(client):
    client.post("/api/notes?ctx=home", json={"content": "casa", "status": "todo", "due_date": _d(0)})
    _mk(client, content="lavoro", status="todo", due_date=_d(-1))
    assert _digest()["counts"] == {"followups": 0, "overdue": 1, "due_today": 1}


@pytest.mark.parametrize("when,expected", [
    ("2026-11-12 09:14", False),      # giovedì, un minuto prima
    ("2026-11-12 09:15", True),
    ("2026-11-12 11:40", True),       # Mac in stop alle 9:15: parte al risveglio
    ("2026-11-12 18:14", True),
    ("2026-11-12 18:15", False),      # oltre la finestra di recupero: meglio nessuna notifica a sera
    ("2026-11-14 09:30", False),      # sabato
    ("2026-11-15 09:30", False),      # domenica
    ("2026-11-16 09:15", True),       # lunedì
])
def test_should_notify_schedule(when, expected):
    now = datetime.strptime(when, "%Y-%m-%d %H:%M")
    assert should_notify(now, CFG, None) is expected


def test_should_notify_only_once_per_day_and_respects_switch():
    now = datetime(2026, 11, 12, 10, 0)
    assert should_notify(now, CFG, "2026-11-11") is True
    assert should_notify(now, CFG, "2026-11-12") is False                        # già mandato oggi
    assert should_notify(now, {**CFG, "enabled": False}, None) is False
    assert should_notify(now, {**CFG, "time": "10:30"}, None) is False
    assert should_notify(now, {**CFG, "days": [4]}, None) is False              # solo venerdì, oggi è giovedì


def test_config_defaults_validation_and_persistence(client):
    from db import config
    assert config.get_notify_config() == {"enabled": True, "time": "09:15", "days": [0, 1, 2, 3, 4]}
    assert config.set_notify_config(time="08:45", days=[0, 2, 4]) == {"enabled": True, "time": "08:45", "days": [0, 2, 4]}
    assert config.get_notify_config()["time"] == "08:45"
    assert config.set_notify_config(enabled=False)["enabled"] is False
    assert config.get_notify_config()["time"] == "08:45"                        # il resto resta
    for bad in ("25:00", "9:15", "ab", ""):
        with pytest.raises(ValueError):
            config.set_notify_config(time=bad)
    with pytest.raises(ValueError):
        config.set_notify_config(days=[7])
    with pytest.raises(ValueError):
        config.set_notify_config(days=[])
    config.set_notify_last("2026-11-12")
    assert config.get_notify_last() == "2026-11-12"


def test_config_writes_do_not_clobber_each_other(client):
    """Due scrittori (es. backup orario + tray) che leggono prima e salvano dopo non devono
    cancellarsi a vicenda i cambiamenti su chiavi diverse."""
    from db import config
    a = config._load()          # processo A legge
    b = config._load()          # processo B legge (stessa versione)
    a["test_key_a"] = {"ok": True}
    b["test_key_b"] = "2026-11-12"
    config._save(a)
    config._save(b)             # prima avrebbe cancellato test_key_a
    now = config._load()
    assert now["test_key_a"] == {"ok": True} and now["test_key_b"] == "2026-11-12"
    # cancellazione di una chiave e file integro
    c = config._load()
    c.pop("test_key_b")
    config._save(c)
    assert "test_key_b" not in config._load() and config._load()["test_key_a"] == {"ok": True}
    assert not list(config._config_path().parent.glob("*.tmp"))


def test_config_concurrent_threads_keep_every_key(client):
    from concurrent.futures import ThreadPoolExecutor
    from db import config

    def write(i):
        d = config._load()
        d[f"k{i}"] = i
        config._save(d)
    with ThreadPoolExecutor(8) as ex:
        list(ex.map(write, range(40)))
    final = config._load()
    assert all(final.get(f"k{i}") == i for i in range(40))


# ── Comandi da terminale ───────────────────────────────────────────────────────

@pytest.fixture()
def cli_env(tmp_path, monkeypatch):
    import db.paths
    monkeypatch.setattr(db.paths, "config_path", lambda: tmp_path / "config.json")
    monkeypatch.setattr(db.paths, "data_dir", lambda: tmp_path)
    return tmp_path


def _run(*args):
    from typer.testing import CliRunner
    from cli.main import app
    return CliRunner().invoke(app, list(args))


def test_cli_parse_days():
    from cli.main import _parse_days
    assert _parse_days("0-4") == [0, 1, 2, 3, 4] and _parse_days("0,2,4") == [0, 2, 4]
    assert _parse_days("0-1,4") == [0, 1, 4] and _parse_days("4,4,0") == [0, 4]


def test_cli_notifications_show_and_change(cli_env):
    r = _run("notifications")
    assert r.exit_code == 0 and "attive" in r.output and "09:15" in r.output and "lun, mar, mer, gio, ven" in r.output
    r = _run("notifications", "--time", "08:30", "--days", "0,2,4")
    assert r.exit_code == 0 and "08:30" in r.output and "lun, mer, ven" in r.output
    r = _run("notifications", "--disable")
    assert "disattivate" in r.output and "08:30" in r.output                       # l'orario resta
    assert "attive" in _run("notifications", "--enable").output
    bad = _run("notifications", "--time", "25:99")
    assert bad.exit_code == 1 and "Orario non valido" in bad.output


def test_cli_notify_test_creates_trigger_file_for_the_tray(cli_env):
    assert not (cli_env / "notify_now").exists()
    r = _run("notify-test")
    assert r.exit_code == 0 and (cli_env / "notify_now").exists()


# ── Invio della notifica (senza mandarne di vere) ──────────────────────────────

def test_notification_script_escapes_quotes_backslashes_and_newlines():
    from cli.notify import build_script
    s = build_script('noted — "oggi"', "2 solleciti · 1 scaduta", 'riga uno\nrisposta a "Rossi" \\ ok')
    assert s == ('display notification "riga uno" & linefeed & "risposta a \\"Rossi\\" \\\\ ok" '
                 'with title "noted — \\"oggi\\"" subtitle "2 solleciti · 1 scaduta"')
    assert "subtitle" not in build_script("t", "", "m")           # sottotitolo vuoto: omesso


def test_send_notification_reports_failure_instead_of_hiding_it(monkeypatch, capsys):
    import subprocess
    from types import SimpleNamespace
    from cli import notify
    calls = []
    monkeypatch.setattr(notify.subprocess, "run", lambda cmd, **kw: calls.append(cmd) or SimpleNamespace(returncode=0, stderr=""))
    assert notify.send_notification("t", "s", "m") is True
    assert calls[0][:2] == ["osascript", "-e"] and "display notification" in calls[0][2]

    monkeypatch.setattr(notify.subprocess, "run", lambda cmd, **kw: SimpleNamespace(returncode=1, stderr="non consentito"))
    assert notify.send_notification("t", "s", "m") is False
    assert "non consentito" in capsys.readouterr().err

    def boom(*a, **kw):
        raise subprocess.TimeoutExpired("osascript", 10)
    monkeypatch.setattr(notify.subprocess, "run", boom)
    assert notify.send_notification("t") is False


def test_claim_notify_day_is_atomic_across_threads(client):
    from concurrent.futures import ThreadPoolExecutor
    from db import config
    with ThreadPoolExecutor(8) as ex:
        results = list(ex.map(lambda _: config.claim_notify_day("2026-11-13"), range(16)))
    assert results.count(True) == 1                      # uno solo "vince" il riepilogo di quel giorno
    assert config.get_notify_last() == "2026-11-13"
    assert config.claim_notify_day("2026-11-13") is False
    assert config.claim_notify_day("2026-11-16") is True
    assert config.get_notify_config()["time"] == "09:15"    # il resto della configurazione non viene toccato
