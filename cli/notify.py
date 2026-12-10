"""Notifiche di sistema su macOS senza dipendenze dall'installazione.

`rumps.notification` richiede un Info.plist con CFBundleIdentifier accanto all'interprete Python, che
con un'installazione pipx non c'è (solleva RuntimeError): per questo si usa `osascript`, presente su
ogni Mac. La notifica compare a nome di "Editor di script": la prima volta macOS può chiedere/richiedere
di consentire le notifiche in Impostazioni di Sistema › Notifiche.
"""
import subprocess
import sys


def _as_string(text: str) -> str:
    """Stringa AppleScript (anche su più righe) con escape corretto di virgolette e backslash."""
    lines = (text or "").split("\n")
    quoted = ['"' + l.replace("\\", "\\\\").replace('"', '\\"') + '"' for l in lines]
    return " & linefeed & ".join(quoted)


def build_script(title: str, subtitle: str, message: str) -> str:
    parts = [f"display notification {_as_string(message)} with title {_as_string(title)}"]
    if subtitle:
        parts.append(f"subtitle {_as_string(subtitle)}")
    return " ".join(parts)


def send_notification(title: str, subtitle: str = "", message: str = "") -> bool:
    """True se macOS ha accettato la richiesta. Gli errori finiscono su stderr (tray.log)."""
    try:
        result = subprocess.run(["osascript", "-e", build_script(title, subtitle, message)],
                                capture_output=True, text=True, timeout=10)
    except Exception as exc:
        print(f"[notify] invio non riuscito: {exc}", file=sys.stderr)
        return False
    if result.returncode != 0:
        print(f"[notify] osascript: {result.stderr.strip()}", file=sys.stderr)
        return False
    return True
