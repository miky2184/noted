"""
noted tray — menu bar app macOS con hotkey globale ⌃⌥N.

Dipendenze opzionali:
    pip install -e '.[tray]'   # rumps + pynput + PyObjC/Cocoa
"""
import json
import ssl
from datetime import datetime
import sys
import threading
import traceback
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

try:
    import rumps
except ImportError as _e:
    raise ImportError("rumps non installato. Esegui: pip install -e '.[tray]'") from _e

try:
    import AppKit  # noqa: F401
except ImportError as _e:
    raise ImportError("PyObjC/Cocoa non installato. Esegui: pip install -e '.[tray]'") from _e

try:
    from pynput import keyboard as _kb
    _PYNPUT = True
except ImportError:
    _PYNPUT = False

_ICON = Path(__file__).parent.parent / "web" / "static" / "logo.png"
_HOTKEY = "<ctrl>+<alt>+n"
_NOTIFY_CHECK_SECONDS = 30
_NOTIFY_NOW_POLLS = 14          # il file-richiesta di "noted notify-test" si controlla ogni ~2 s (14 × 0,15 s)


from cli.notify import send_notification as _notify           # noqa: E402 — rumps.notification non funziona con pipx (v. cli/notify.py)
from cli.tray_flag import notify_trigger_path          # noqa: E402 — stesso file-segnale usato da `noted notify-test`


def _show_input_panel(ctx: str) -> str | None:
    """NSAlert nativo con logo noted, text field e tasto Invio per confermare."""
    from AppKit import (
        NSAlert, NSTextField, NSImage, NSMakeRect, NSApp,
        NSAlertFirstButtonReturn, NSColor, NSFont,
    )

    alert = NSAlert.alloc().init()
    alert.setMessageText_("Nuova nota")
    alert.setInformativeText_(f"Contesto: {ctx}")
    alert.addButtonWithTitle_("Aggiungi")
    alert.addButtonWithTitle_("Annulla")

    if _ICON.exists():
        img = NSImage.alloc().initWithContentsOfFile_(str(_ICON))
        alert.setIcon_(img)

    # Text field come accessory view
    field = NSTextField.alloc().initWithFrame_(NSMakeRect(0, 0, 340, 24))
    field.setPlaceholderString_("Scrivi la nota…")
    field.setFont_(NSFont.systemFontOfSize_(14))
    alert.setAccessoryView_(field)
    alert.window().setInitialFirstResponder_(field)

    # Porta la finestra in primo piano anche da un'altra app
    NSApp.activateIgnoringOtherApps_(True)
    response = alert.runModal()

    if response == NSAlertFirstButtonReturn:
        text = field.stringValue().strip()
        return text if text else None
    return None


def _is_https(port: int) -> bool:
    from db.paths import cert_path, key_path
    return cert_path().exists() and key_path().exists()


def _base_url(port: int) -> str:
    scheme = "https" if _is_https(port) else "http"
    return f"{scheme}://127.0.0.1:{port}"


def _ssl_ctx() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def _load_contexts() -> list[str]:
    """Legge i contesti disponibili direttamente dal DB (senza server)."""
    try:
        from db.engine import get_session, init_db
        from db import crud
        init_db()
        with get_session() as session:
            return [c.name for c in crud.get_contexts(session)]
    except Exception:
        return ["default"]


def _load_favorite_ctx() -> str:
    """Legge il contesto preferito dal config locale."""
    try:
        from db.config import get_favorite_ctx
        return get_favorite_ctx()
    except Exception:
        return "default"


class NotedTrayApp(rumps.App):
    def __init__(self, ctx: str | None = None, port: int = 7979):
        super().__init__("noted", title="📝", quit_button=None)

        # Rimuovi dal Dock — rumps ha già chiamato NSApplication.sharedApplication()
        # in super().__init__, quindi la referenza è valida subito (senza timer)
        try:
            from AppKit import NSApplication
            NSApplication.sharedApplication().setActivationPolicy_(1)
        except Exception:
            pass

        if _ICON.exists():
            self.template = False
            self.icon = str(_ICON)
            self.title = ""

        # Usa il contesto preferito se non specificato esplicitamente
        self._ctx = ctx or _load_favorite_ctx()
        self._port = port
        self._triggered = False
        self._hotkey_error: str | None = None
        self._poll_count = 0

        self._build_menu()

        # Check update in background
        threading.Thread(target=self._check_update, daemon=True).start()

        self._poll_timer = rumps.Timer(self._poll, 0.15)
        self._poll_timer.start()

        # Riepilogo mattutino: controllo ogni 30 s (se il Mac era in stop all'orario, parte al risveglio)
        self._notify_timer = rumps.Timer(self._notify_tick, _NOTIFY_CHECK_SECONDS)
        self._notify_timer.start()

        if _PYNPUT:
            threading.Thread(target=self._listen_hotkey, daemon=True).start()
        else:
            _notify(
                title="noted",
                subtitle="Hotkey non disponibile",
                message="Installa pynput: pip install pynput",
            )

    def _build_menu(self):
        contexts = _load_contexts()

        # Dizionario name→MenuItem per poter aggiornare le spunte senza
        # dover navigare l'albero rumps (che non espone i submenu facilmente)
        self._ctx_items: dict[str, rumps.MenuItem] = {}
        for name in contexts:
            item = rumps.MenuItem(name.upper(), callback=self._switch_ctx)
            item.state = 1 if name == self._ctx else 0   # 1 = ✓
            self._ctx_items[name] = item

        self._notify_item = rumps.MenuItem("Notifiche mattutine", callback=self._toggle_notifications)
        try:
            from db.config import get_notify_config
            self._notify_item.state = 1 if get_notify_config()["enabled"] else 0
        except Exception:
            self._notify_item.state = 1

        self.menu = [
            rumps.MenuItem("Apri dashboard", callback=self._open_dashboard),
            rumps.MenuItem("Aggiungi nota…", callback=self._open_input),
            None,
            rumps.MenuItem("Contesto", list(self._ctx_items.values())),
            None,
            self._notify_item,
            rumps.MenuItem("Invia riepilogo ora", callback=self._send_digest_now),
            None,
            rumps.MenuItem("Esci", callback=rumps.quit_application),
        ]

    def _switch_ctx(self, sender):
        new_ctx = sender.title.lower()
        self._ctx = new_ctx
        for name, item in self._ctx_items.items():
            item.state = 1 if name == new_ctx else 0
        # Persisti il contesto scelto come preferito
        try:
            from db.config import set_favorite_ctx
            set_favorite_ctx(new_ctx)
        except Exception:
            pass

    def _check_update(self):
        try:
            from web.routers.version import check_for_update
            result = check_for_update()
            if result.get("has_update"):
                _notify(
                    title="noted — aggiornamento disponibile",
                    subtitle=f"Versione {result['latest']} disponibile",
                    message=f"Versione attuale: {result['current']} · aggiorna con: pip install -e . --upgrade",
                )
        except Exception:
            pass

    # ── hotkey ──────────────────────────────────────────────────────────────

    def _listen_hotkey(self):
        def _on_activate():
            self._triggered = True

        try:
            with _kb.GlobalHotKeys({_HOTKEY: _on_activate}) as h:
                h.join()
        except Exception as exc:
            self._hotkey_error = str(exc) or "Permessi Accessibilità mancanti"

    def _poll(self, _):
        self._poll_count += 1
        if self._poll_count % _NOTIFY_NOW_POLLS == 0:
            try:
                trigger = notify_trigger_path()
                if trigger.exists():
                    trigger.unlink()
                    self._send_digest(announce_empty=True)
            except Exception:
                traceback.print_exc()
        if self._hotkey_error:
            message = self._hotkey_error
            self._hotkey_error = None
            _notify(
                title="noted",
                subtitle="Hotkey non attiva",
                message=f"Concedi Accessibilità a Terminale/Python. Dettaglio: {message}",
            )
        if self._triggered:
            self._triggered = False
            self._open_input(None)

    # ── riepilogo mattutino ─────────────────────────────────────────────────

    def _notify_tick(self, _):
        """Manda il riepilogo di oggi se è il momento (v. db.notifications.should_notify)."""
        try:
            from db.config import claim_notify_day, get_notify_config, get_notify_last
            from db.notifications import should_notify
            now = datetime.now()
            if should_notify(now, get_notify_config(), get_notify_last()) and claim_notify_day(now.date().isoformat()):
                self._send_digest(announce_empty=False)      # claim atomico: mai due volte nello stesso giorno
        except Exception:
            traceback.print_exc()                            # il tray non deve mai fermarsi per questo (l'errore va in tray.log)

    def _send_digest(self, announce_empty: bool):
        from db.engine import get_session
        from db.notifications import build_digest
        with get_session() as session:
            digest = build_digest(session)
        if digest:
            _notify(title=digest["title"], subtitle=digest["subtitle"], message=digest["message"])
        elif announce_empty:
            _notify(title="noted", subtitle="Niente da segnalare",
                               message="Nessun sollecito, scadenza di oggi o task scaduto.")

    def _send_digest_now(self, _):
        try:
            self._send_digest(announce_empty=True)
        except Exception as exc:
            _notify(title="noted", subtitle="Riepilogo non disponibile", message=str(exc))

    def _toggle_notifications(self, sender):
        from db.config import get_notify_config, set_notify_config
        enabled = not get_notify_config()["enabled"]
        set_notify_config(enabled=enabled)
        sender.state = 1 if enabled else 0

    # ── callbacks ───────────────────────────────────────────────────────────

    def _open_dashboard(self, _):
        import subprocess
        subprocess.Popen(["open", _base_url(self._port)])

    def _open_input(self, _):
        text = _show_input_panel(self._ctx)
        if text:
            self._post_note(text)

    # ── network ─────────────────────────────────────────────────────────────

    def _post_note(self, content: str):
        from db.config import get_api_token

        query = urllib.parse.urlencode({"ctx": self._ctx})
        url = f"{_base_url(self._port)}/api/notes?{query}"
        payload = json.dumps({"content": content}).encode()
        req = urllib.request.Request(
            url,
            data=payload,
            headers={"Content-Type": "application/json", "X-Noted-Token": get_api_token()},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=5, context=_ssl_ctx()):
                pass
            _notify(
                title="noted",
                subtitle="Nota salvata ✓",
                message=content[:100],
            )
        except urllib.error.URLError as exc:
            _notify(
                title="noted",
                subtitle="Server non raggiungibile",
                message=f"Avvia prima: noted web  ({exc.reason})",
            )
        except Exception as exc:
            _notify(title="noted", subtitle="Errore", message=str(exc))


def run_tray(ctx: str | None = None, port: int = 7979) -> None:
    NotedTrayApp(ctx=ctx, port=port).run()
