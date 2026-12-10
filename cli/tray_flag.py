"""Richiesta "manda il riepilogo ora" dal terminale al tray (file-segnale, senza importare rumps)."""
from db.paths import data_dir


def notify_trigger_path():
    return data_dir() / "notify_now"


def request_digest() -> None:
    notify_trigger_path().write_text("1")
