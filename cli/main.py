#!/usr/bin/env python3
"""
noted — CLI per appunti giornalieri con recap AI

Uso rapido:
  noted add "standup: allineamento finops con Global ACN"
  noted add "problema DAG scheduler" --tag airflow --project deutsche-bank
  noted list
  noted list --today
  noted recap
  noted recap --save
  noted web
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))

from dotenv import load_dotenv
load_dotenv(Path(__file__).parent.parent / ".env")

import typer
from datetime import date, datetime
from typing import Optional
from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich.text import Text
from rich import print as rprint

from db.engine import init_db, get_session
from db import crud
from db.models import PRIORITIES, STATUSES

app = typer.Typer(
    name="noted",
    help="📝 Appunti giornalieri con recap AI",
    no_args_is_help=True,
)
console = Console()


def _init():
    init_db()


# ── ADD ────────────────────────────────────────────────────────────────────────

PRIORITY_COLORS = {"high": "red", "medium": "yellow", "low": "green"}
STATUS_ICONS = {"todo": "⬜", "wip": "🔄", "waiting": "⏳", "blocked": "🚫", "done": "✅"}
STATUS_COLORS = {"todo": "blue", "wip": "yellow", "waiting": "magenta", "blocked": "red", "done": "green"}

_PRIORITY_HELP = " | ".join(PRIORITIES)
_STATUS_HELP = " | ".join(STATUSES)


def _validate_priority(priority: Optional[str]) -> None:
    if priority and priority not in PRIORITIES:
        console.print(f"[red]Priorità non valida. Usa: {' | '.join(PRIORITIES)}[/red]")
        raise typer.Exit(1)


def _validate_status(status: Optional[str]) -> None:
    if status and status not in STATUSES:
        console.print(f"[red]Stato non valido. Usa: {' | '.join(STATUSES)}[/red]")
        raise typer.Exit(1)

@app.command()
def add(
    content: str = typer.Argument(..., help="Testo della nota"),
    tag: str = typer.Option("", "--tag", "-t", help="Tag (comma-separated): 'airflow,bigquery'"),
    cliente: Optional[str] = typer.Option(None, "--cliente", help="Cliente: 'credem', 'deutsche-bank'"),
    project: Optional[str] = typer.Option(None, "--project", "-p", help="Progetto: 'finops', 'deutsche-bank'"),
    priority: str = typer.Option("medium", "--priority", "-P", help=f"Priorità: {_PRIORITY_HELP}"),
    start: Optional[str] = typer.Option(None, "--start", help="Data inizio: YYYY-MM-DD"),
    due: Optional[str] = typer.Option(None, "--due", "-d", help="Scadenza: YYYY-MM-DD"),
    status: Optional[str] = typer.Option(None, "--status", "-s", help=f"Stato: {_STATUS_HELP}"),
    assignee: Optional[str] = typer.Option(None, "--assignee", "-a", help="Assegna a: 'mario' o '@mario'"),
    ctx: str = typer.Option("default", "--ctx", "-c", help="Contesto (default: default)"),
):
    """Aggiungi una nota."""
    _init()
    start_date = None
    if start:
        try:
            start_date = date.fromisoformat(start)
        except ValueError:
            console.print("[red]Formato data non valido. Usa YYYY-MM-DD[/red]")
            raise typer.Exit(1)
    due_date = None
    if due:
        try:
            due_date = date.fromisoformat(due)
        except ValueError:
            console.print("[red]Formato data non valido. Usa YYYY-MM-DD[/red]")
            raise typer.Exit(1)
    _validate_priority(priority)
    _validate_status(status)
    if assignee:
        assignee = assignee.lstrip("@")
    with get_session() as session:
        note = crud.add_note(session, content=content, tags=tag, cliente=cliente, project=project,
                              priority=priority, start_date=start_date, due_date=due_date,
                              status=status, assignee=assignee, ctx=ctx)
    color = PRIORITY_COLORS[note.priority]
    cliente_str = f" 🏢{note.cliente}" if note.cliente else ""
    proj_str = f" [{note.project}]" if note.project else ""
    tag_str = f" #{note.tags}" if note.tags else ""
    due_str = f" 📅 {note.due_date}" if note.due_date else ""
    status_str = f" {STATUS_ICONS.get(note.status, '')} {note.status}" if note.status else ""
    assignee_str = f" @{note.assignee}" if note.assignee else ""
    console.print(f"✅ [green]Nota #{note.id} salvata[/green]{cliente_str}{proj_str}{tag_str} [{color}]{note.priority}[/{color}]{due_str}{status_str}{assignee_str}")


# ── LIST ───────────────────────────────────────────────────────────────────────

@app.command(name="list")
def list_notes(
    today: bool = typer.Option(False, "--today", help="Solo note di oggi"),
    tag: Optional[str] = typer.Option(None, "--tag", "-t", help="Filtra per tag"),
    project: Optional[str] = typer.Option(None, "--project", "-p", help="Filtra per progetto"),
    assignee: Optional[str] = typer.Option(None, "--assignee", "-a", help="Filtra per assegnatario"),
    status: Optional[str] = typer.Option(None, "--status", "-s", help=f"Filtra per stato: {_STATUS_HELP}"),
    limit: int = typer.Option(20, "--limit", "-n", help="Numero massimo di note"),
    date_str: Optional[str] = typer.Option(None, "--date", "-d", help="Data specifica: YYYY-MM-DD"),
    ctx: str = typer.Option("default", "--ctx", "-c", help="Contesto (default: default)"),
):
    """Elenca le note."""
    _init()

    target_date = None
    if today:
        target_date = date.today()
    elif date_str:
        try:
            target_date = date.fromisoformat(date_str)
        except ValueError:
            console.print("[red]Formato data non valido. Usa YYYY-MM-DD[/red]")
            raise typer.Exit(1)

    _validate_status(status)

    with get_session() as session:
        notes = crud.get_notes(session, day=target_date, tag=tag, project=project, assignee=assignee, status=status, ctx=ctx, limit=limit)

    if not notes:
        console.print("[yellow]Nessuna nota trovata.[/yellow]")
        return

    table = Table(show_header=True, header_style="bold cyan", box=None, padding=(0, 1))
    table.add_column("#", style="dim", width=5)
    table.add_column("Data", width=11)
    table.add_column("Ora", width=6)
    table.add_column("Stato", width=8)
    table.add_column("P", width=3)
    table.add_column("Scadenza", width=11)
    table.add_column("Progetto", width=14)
    table.add_column("Nota")

    for n in notes:
        p_color = PRIORITY_COLORS.get(n.priority, "white")
        p_icon = {"high": "▲", "medium": "●", "low": "▼"}.get(n.priority, "●")
        due_str = str(n.due_date) if n.due_date else ""
        if n.due_date and n.due_date < date.today():
            due_str = f"[red]{due_str}[/red]"
        s_icon = STATUS_ICONS.get(n.status, "")
        s_color = STATUS_COLORS.get(n.status, "white")
        status_str = f"[{s_color}]{s_icon} {n.status}[/{s_color}]" if n.status else ""
        table.add_row(
            str(n.id),
            n.created_at.strftime("%d/%m/%Y"),
            n.created_at.strftime("%H:%M"),
            status_str,
            f"[{p_color}]{p_icon}[/{p_color}]",
            due_str,
            n.project or "",
            n.content,
        )

    date_label = target_date.strftime("%d/%m/%Y") if target_date else "tutte"
    console.print(f"\n📝 Note ({date_label}) — {len(notes)} risultati\n")
    console.print(table)


# ── DELETE ─────────────────────────────────────────────────────────────────────

@app.command()
def delete(
    note_id: int = typer.Argument(..., help="ID della nota da eliminare"),
):
    """Elimina una nota per ID."""
    _init()
    with get_session() as session:
        ok = crud.delete_note(session, note_id)
    if ok:
        console.print(f"🗑️  [green]Nota #{note_id} eliminata.[/green]")
    else:
        console.print(f"[red]Nota #{note_id} non trovata.[/red]")


# ── EDIT ───────────────────────────────────────────────────────────────────────

@app.command()
def edit(
    note_id: int = typer.Argument(..., help="ID della nota da modificare"),
    content: Optional[str] = typer.Argument(None, help="Nuovo testo della nota"),
    priority: Optional[str] = typer.Option(None, "--priority", "-P", help=f"Nuova priorità: {_PRIORITY_HELP}"),
    due: Optional[str] = typer.Option(None, "--due", "-d", help="Nuova scadenza: YYYY-MM-DD"),
    clear_due: bool = typer.Option(False, "--clear-due", help="Rimuovi la scadenza"),
    status: Optional[str] = typer.Option(None, "--status", "-s", help=f"Stato: {_STATUS_HELP}"),
    clear_status: bool = typer.Option(False, "--clear-status", help="Rimuovi lo stato"),
    assignee: Optional[str] = typer.Option(None, "--assignee", "-a", help="Assegna a: 'mario' o '@mario'"),
):
    """Modifica una nota esistente."""
    _init()
    _validate_priority(priority)
    _validate_status(status)
    due_date = None
    if due:
        try:
            due_date = date.fromisoformat(due)
        except ValueError:
            console.print("[red]Formato data non valido. Usa YYYY-MM-DD[/red]")
            raise typer.Exit(1)
    if assignee:
        assignee = assignee.lstrip("@")
    with get_session() as session:
        note = crud.edit_note(session, note_id, content=content, priority=priority, due_date=due_date, clear_due=clear_due, status=status, clear_status=clear_status, assignee=assignee)
    if note:
        console.print(f"✏️  [green]Nota #{note_id} aggiornata.[/green]")
    else:
        console.print(f"[red]Nota #{note_id} non trovata.[/red]")


# ── SEARCH ──────────────────────────────────────────────────────────────────────

@app.command()
def search(
    query: str = typer.Argument(..., help="Testo da cercare nelle note"),
    limit: int = typer.Option(20, "--limit", "-n", help="Numero massimo di risultati"),
    ctx: str = typer.Option("default", "--ctx", "-c", help="Contesto (default: default)"),
):
    """Cerca nelle note per testo."""
    _init()
    with get_session() as session:
        notes = crud.search_notes(session, query=query, ctx=ctx, limit=limit)

    if not notes:
        console.print(f"[yellow]Nessuna nota trovata per \"{query}\".[/yellow]")
        return

    table = Table(show_header=True, header_style="bold cyan", box=None, padding=(0, 1))
    table.add_column("#", style="dim", width=5)
    table.add_column("Data", width=12)
    table.add_column("Ora", width=6)
    table.add_column("Progetto", width=14)
    table.add_column("Nota")

    for n in notes:
        # evidenzia la query nel testo
        highlighted = n.content.replace(query, f"[bold yellow]{query}[/bold yellow]")
        table.add_row(
            str(n.id),
            n.created_at.strftime("%d/%m/%Y"),
            n.created_at.strftime("%H:%M"),
            n.project or "",
            highlighted,
        )

    console.print(f"\n🔍 [bold]{len(notes)}[/bold] risultati per [yellow]\"{query}\"[/yellow]\n")
    console.print(table)


# ── RECAP ──────────────────────────────────────────────────────────────────────

@app.command()
def recap(
    save: bool = typer.Option(False, "--save", "-s", help="Salva il recap nel DB"),
    date_str: Optional[str] = typer.Option(None, "--date", "-d", help="Data: YYYY-MM-DD (default: oggi)"),
    weekly: bool = typer.Option(False, "--weekly", "-w", help="Recap settimanale (7 giorni fino alla data)"),
    ctx: str = typer.Option("default", "--ctx", "-c", help="Contesto (default: default)"),
):
    """Recap del giorno (o della settimana): task chiusi, aggiornamenti, decisioni, cose da seguire.
    Scritto dall'AI locale a partire dai fatti registrati; senza Ollama mostra i fatti così come sono."""
    _init()

    from ai import llm
    from ai.recap import deterministic_recap, stream_recap
    from ai.recap_facts import build_facts

    target_date = date.today()
    if date_str:
        try:
            target_date = date.fromisoformat(date_str)
        except ValueError:
            console.print("[red]Formato data non valido. Usa YYYY-MM-DD[/red]")
            raise typer.Exit(1)

    with get_session() as session:
        facts = build_facts(session, ctx, "weekly" if weekly else "daily", target_date)
        if facts.is_empty():
            console.print(f"[yellow]Nessuna attività registrata per {target_date.strftime('%d/%m/%Y')} (ctx: {ctx}).[/yellow]")
            return

        try:
            llm.check_available()
            use_ai = True
        except llm.LLMError as exc:
            use_ai = False
            console.print(f"[yellow]{exc} — mostro i fatti senza elaborazione AI.[/yellow]")

        console.print(f"[dim]{'🤖' if use_ai else '📋'} Recap di {facts.count()} elementi (ctx: {ctx})...[/dim]\n")
        if use_ai:
            chunks = []
            for chunk in stream_recap(facts):
                print(chunk, end="", flush=True)
                chunks.append(chunk)
            print()
            summary = "".join(chunks)
        else:
            summary = deterministic_recap(facts)
            print(summary)

        if save:
            crud.save_recap(session, summary=summary, notes_count=facts.count(), recap_date=facts.end, ctx=ctx)
            console.print("\n💾 [green]Recap salvato nel DB.[/green]")
        else:
            console.print("\n[dim]Suggerimento: usa --save per salvare il recap[/dim]")


# ── DELETE-RECAP ───────────────────────────────────────────────────────────────

@app.command(name="delete-recap")
def delete_recap(
    recap_id: int = typer.Argument(..., help="ID del recap da eliminare"),
):
    """Elimina un recap per ID."""
    _init()
    with get_session() as session:
        ok = crud.delete_recap(session, recap_id)
    if ok:
        console.print(f"🗑️  [green]Recap #{recap_id} eliminato.[/green]")
    else:
        console.print(f"[red]Recap #{recap_id} non trovato.[/red]")


# ── WEB ────────────────────────────────────────────────────────────────────────

@app.command()
def web(
    host: str = typer.Option("0.0.0.0", help="Host"),
    port: Optional[int] = typer.Option(None, help="Porta (default: dalla config, 7979)"),
):
    """Avvia la dashboard web."""
    _init()
    from db.config import get_api_token, get_port
    from db.paths import cert_path, key_path
    if port is None:
        port = get_port()
    console.print(f"🔑 Token API (richiesto da un nuovo dispositivo): [cyan]{get_api_token()}[/cyan]")
    try:
        import uvicorn
        from web.app import app as web_app
        ssl_cert = cert_path()
        ssl_key = key_path()
        if ssl_cert.exists() and ssl_key.exists():
            console.print(f"🔒 Dashboard su [link]https://noted.local:{port}[/link]")
            uvicorn.run(web_app, host=host, port=port,
                        ssl_certfile=str(ssl_cert), ssl_keyfile=str(ssl_key))
        else:
            console.print(f"🌐 Dashboard su http://{host}:{port}")
            console.print("[dim]💡 Per abilitare HTTPS (richiesto dal microfono) esegui: noted setup-https[/dim]")
            uvicorn.run(web_app, host=host, port=port)
    except ImportError:
        console.print("[red]fastapi/uvicorn non installati. Esegui: pip install fastapi uvicorn jinja2[/red]")
        raise typer.Exit(1)


# ── SETUP-HTTPS ────────────────────────────────────────────────────────────────

@app.command(name="setup-https")
def setup_https():
    """Configura HTTPS locale con mkcert (abilita microfono su noted.local)."""
    import shutil, subprocess
    from db.paths import cert_path, key_path, config_dir

    mkcert = shutil.which("mkcert")
    if not mkcert:
        console.print("[red]mkcert non trovato.[/red]")
        console.print("[dim]Installalo con:  brew install mkcert[/dim]")
        console.print("[dim]Poi riesegui:    noted setup-https[/dim]")
        raise typer.Exit(1)

    # 1. Installa CA nel keychain di sistema (chiede password sudo una volta sola)
    console.print("[cyan]Installo la CA locale nel keychain di sistema…[/cyan]")
    r = subprocess.run([mkcert, "-install"], capture_output=True, text=True)
    if r.returncode != 0:
        console.print(f"[red]mkcert -install fallito:[/red]\n{r.stderr.strip()}")
        raise typer.Exit(1)

    # 2. Rileva IP locale
    import socket
    try:
        local_ip = socket.gethostbyname(socket.gethostname())
        # fallback più affidabile
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            local_ip = s.getsockname()[0]
    except Exception:
        local_ip = "127.0.0.1"

    # 3. Genera il certificato per noted.local + IP locale
    cert_file = cert_path()
    key_file = key_path()
    console.print(f"[cyan]Genero il certificato per noted.local e {local_ip}…[/cyan]")
    r = subprocess.run(
        [mkcert,
         "-cert-file", str(cert_file),
         "-key-file",  str(key_file),
         "noted.local", "127.0.0.1", "localhost", local_ip],
        capture_output=True, text=True,
    )
    if r.returncode != 0:
        console.print(f"[red]Generazione certificato fallita:[/red]\n{r.stderr.strip()}")
        raise typer.Exit(1)

    # 4. Mostra CA per installazione su smartphone
    ca_result = subprocess.run([mkcert, "-CAROOT"], capture_output=True, text=True)
    ca_root = ca_result.stdout.strip()

    console.print("✅ [green]Certificato creato e fidato dal browser.[/green]")
    console.print(f"[dim]  {cert_file}[/dim]")
    console.print(f"[dim]  {key_file}[/dim]")
    console.print("\n[bold]Accesso da Mac:[/bold]")
    console.print(f"  https://noted.local:7979")
    console.print(f"\n[bold]Accesso da smartphone (stessa WiFi):[/bold]")
    console.print(f"  https://{local_ip}:7979")
    console.print(f"\n[bold yellow]Per fidarsi del certificato su iOS:[/bold yellow]")
    console.print(f"  1. Apri [link]https://{local_ip}:7979/static/mkcert-ca.crt[/link] dal telefono")
    console.print(f"  2. Installa il profilo (Impostazioni → Generale → VPN e Gestione Dispositivo)")
    console.print(f"  3. Abilita la fiducia (Impostazioni → Generali → Info → Impostazioni Fiducia Certificato)")

    # Copia la CA root negli static per renderla scaricabile dal telefono
    import shutil as _shutil
    ca_file = Path(ca_root) / "rootCA.pem"
    if ca_file.exists():
        dest = Path(__file__).parent.parent / "web" / "static" / "mkcert-ca.crt"
        _shutil.copy(ca_file, dest)
        console.print(f"\n[dim]CA copiata in {dest}[/dim]")

    console.print(f"\n[bold]Prossimi passi:[/bold]")
    console.print("  noted restart")


# ── BACKUP ─────────────────────────────────────────────────────────────────────

@app.command(name="backup-now")
def backup_now():
    """Crea subito una copia di sicurezza del database (verificata)."""
    _init()
    from web.services.auto_backup import backup_dir, run_auto_backup
    result = run_auto_backup(force=True)
    if result["status"] != "created":
        console.print(f"[red]Backup non riuscito: {result.get('error', result['status'])}[/red]")
        raise typer.Exit(1)
    console.print(f"✅ Backup creato: [cyan]{backup_dir() / result['file']}[/cyan] ({result['size'] // 1024} KB)")


@app.command(name="backups")
def list_backups_cmd():
    """Elenca le copie di sicurezza disponibili."""
    _init()
    from web.services.auto_backup import backup_overview
    info = backup_overview()
    console.print(f"📁 {info['directory']}  [dim](automatico: {'attivo' if info['enabled'] else 'disattivato'}, ne tengo {info['keep']})[/dim]")
    for b in info["backups"]:
        console.print(f"  {b['created']}  {b['size'] // 1024:>7} KB  {b['name']}  [dim]{b['kind']}[/dim]")
    if not info["backups"]:
        console.print("[yellow]Nessuna copia ancora.[/yellow]")


# ── NOTIFICHE ──────────────────────────────────────────────────────────────────

_DAY_NAMES = ["lun", "mar", "mer", "gio", "ven", "sab", "dom"]


def _parse_days(text: str) -> list[int]:
    """"0-4" → [0,1,2,3,4]; "0,2,4" → [0,2,4] (0 = lunedì)."""
    days: set[int] = set()
    for part in text.split(","):
        part = part.strip()
        if "-" in part:
            a, b = part.split("-", 1)
            days.update(range(int(a), int(b) + 1))
        elif part:
            days.add(int(part))
    return sorted(days)


@app.command(name="notifications")
def notifications_cmd(
    enable: Optional[bool] = typer.Option(None, "--enable/--disable", help="Attiva o disattiva il riepilogo mattutino"),
    time: Optional[str] = typer.Option(None, "--time", help="Orario HH:MM (default 09:15)"),
    days: Optional[str] = typer.Option(None, "--days", help="Giorni: 0-4 (lun–ven, default) o 0,2,4 — 0 = lunedì"),
):
    """Mostra o cambia le notifiche del riepilogo mattutino (solleciti, scadenze di oggi, task scaduti)."""
    from db.config import get_notify_config, set_notify_config
    try:
        cfg = set_notify_config(enabled=enable, time=time, days=_parse_days(days) if days else None) \
            if (enable is not None or time or days) else get_notify_config()
    except ValueError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1)
    state = "[green]attive[/green]" if cfg["enabled"] else "[yellow]disattivate[/yellow]"
    console.print(f"🔔 Notifiche {state}: alle [cyan]{cfg['time']}[/cyan] nei giorni "
                  f"[cyan]{', '.join(_DAY_NAMES[d] for d in cfg['days'])}[/cyan]")
    console.print("[dim]Le modifiche valgono subito (il tray controlla la configurazione ogni 30 secondi).[/dim]")


@app.command(name="notify-test")
def notify_test():
    """Chiede al tray di mandare subito il riepilogo (per provare le notifiche)."""
    from cli.tray_flag import request_digest
    request_digest()
    console.print("🔔 Richiesta inviata al tray: la notifica arriva entro pochi secondi.")
    console.print("[dim]Se non arriva: il tray è attivo? (noted tray-install) e le notifiche di sistema sono consentite?[/dim]")


# ── MODEL ──────────────────────────────────────────────────────────────────────

@app.command(name="set-model")
def set_model(
    model: str = typer.Argument(..., help="Nome del modello Ollama (es. llama3.2)"),
):
    """Imposta il modello Ollama locale usato per le funzioni AI."""
    from db.config import set_ollama_model
    set_ollama_model(model.strip())
    console.print(f"✅ Modello impostato: [cyan]{model}[/cyan]")


@app.command(name="model")
def show_model():
    """Mostra il modello Ollama attualmente selezionato."""
    from db.config import get_ollama_model, get_ollama_url
    console.print(f"🤖 Modello attivo: [cyan]{get_ollama_model()}[/cyan] ({get_ollama_url()})")


@app.command()
def token(
    regenerate: bool = typer.Option(False, "--regenerate", help="Genera un nuovo token (invalida i dispositivi già configurati)"),
):
    """Mostra (o rigenera) il token richiesto dalle chiamate API della dashboard."""
    from db.config import get_api_token, regenerate_api_token
    if regenerate:
        t = regenerate_api_token()
        console.print("🔄 Token rigenerato — i dispositivi già configurati dovranno reinserirlo.")
    else:
        t = get_api_token()
    console.print(f"🔑 Token API: [cyan]{t}[/cyan]")
    console.print("[dim]Incollalo quando la dashboard te lo chiede al primo accesso da un nuovo dispositivo.[/dim]")


# ── INSTALL / UNINSTALL ────────────────────────────────────────────────────────

@app.command()
def install(
    port: Optional[int] = typer.Option(None, help="Porta del server (default: 7979)"),
    no_hosts: bool = typer.Option(False, "--no-hosts", help="Non modificare /etc/hosts"),
):
    """Installa noted come servizio di sistema (avvio automatico al boot)."""
    from db.config import get_port, set_port
    from cli.installer import (
        install_mac, install_linux, install_windows,
        add_hosts_entry, HOST, PORT,
    )
    import platform

    if port is None:
        port = get_port()
    else:
        set_port(port)

    system = sys.platform
    console.print(f"[cyan]Installazione noted su {platform.system()} (porta {port})...[/cyan]")

    try:
        if system == "darwin":
            install_mac(port)
            console.print("✅ [green]LaunchAgent installato — noted si avvierà ad ogni login.[/green]")
        elif system.startswith("linux"):
            install_linux(port)
            console.print("✅ [green]Servizio systemd installato — noted si avvierà ad ogni login.[/green]")
        elif system == "win32":
            install_windows(port)
            console.print("✅ [green]Task di Windows Task Scheduler installato — noted si avvierà ad ogni login.[/green]")
        else:
            console.print(f"[red]Piattaforma non supportata: {system}[/red]")
            raise typer.Exit(1)
    except Exception as e:
        console.print(f"[red]Errore durante l'installazione del servizio: {e}[/red]")
        raise typer.Exit(1)

    if not no_hosts:
        console.print(f"[dim]Aggiunta di {HOST} a /etc/hosts (potrebbe chiedere la password sudo)...[/dim]")
        ok = add_hosts_entry()
        if ok:
            console.print(f"✅ [green]Puoi raggiungere noted su http://{HOST}:{port}[/green]")
        else:
            console.print(f"[yellow]Non riuscito ad aggiungere {HOST} a /etc/hosts. Puoi farlo manualmente:[/yellow]")
            console.print(f"[dim]  echo '127.0.0.1 {HOST}' | sudo tee -a /etc/hosts[/dim]")
            console.print(f"[dim]  noted sarà comunque raggiungibile su http://127.0.0.1:{port}[/dim]")


@app.command()
def uninstall(
    keep_hosts: bool = typer.Option(False, "--keep-hosts", help="Non rimuovere la voce da /etc/hosts"),
):
    """Rimuove noted dal sistema (disabilita l'avvio automatico)."""
    from cli.installer import (
        uninstall_mac, uninstall_linux, uninstall_windows,
        remove_hosts_entry,
    )

    system = sys.platform
    try:
        if system == "darwin":
            uninstall_mac()
            console.print("✅ [green]LaunchAgent rimosso.[/green]")
        elif system.startswith("linux"):
            uninstall_linux()
            console.print("✅ [green]Servizio systemd rimosso.[/green]")
        elif system == "win32":
            uninstall_windows()
            console.print("✅ [green]Task di Windows Task Scheduler rimosso.[/green]")
        else:
            console.print(f"[red]Piattaforma non supportata: {system}[/red]")
            raise typer.Exit(1)
    except Exception as e:
        console.print(f"[red]Errore durante la rimozione: {e}[/red]")
        raise typer.Exit(1)

    if not keep_hosts:
        remove_hosts_entry()
        console.print("✅ [green]Voce rimossa da /etc/hosts.[/green]")

    console.print("[dim]I tuoi dati (note, DB, configurazione) non sono stati toccati.[/dim]")


# ── RESTART ────────────────────────────────────────────────────────────────────

def _restart_service() -> None:
    """Riavvia il servizio noted sulla piattaforma corrente."""
    import subprocess
    from cli.installer import LAUNCHD_PLIST, LAUNCHD_LABEL, SYSTEMD_UNIT, TASK_NAME

    system = sys.platform
    if system == "darwin":
        subprocess.run(["launchctl", "unload", str(LAUNCHD_PLIST)], capture_output=True)
        subprocess.run(["launchctl", "load", str(LAUNCHD_PLIST)], check=True)
        # riavvia anche il tray se installato
        from cli.installer import restart_mac_tray
        restart_mac_tray()
    elif system.startswith("linux"):
        subprocess.run(["systemctl", "--user", "restart", "noted"], check=True)
    elif system == "win32":
        subprocess.run(["schtasks", "/End", "/TN", TASK_NAME], capture_output=True)
        subprocess.run(["schtasks", "/Run", "/TN", TASK_NAME], check=True)
    else:
        raise RuntimeError(f"Piattaforma non supportata: {system}")


@app.command()
def restart():
    """Riavvia il servizio noted (dopo modifiche al codice o alla configurazione)."""
    try:
        _restart_service()
        console.print("✅ [green]noted riavviato.[/green]")
    except Exception as e:
        console.print(f"[red]Errore durante il riavvio: {e}[/red]")
        console.print("[dim]Hai eseguito 'noted install'?[/dim]")
        raise typer.Exit(1)


# ── UPGRADE ────────────────────────────────────────────────────────────────────

@app.command()
def upgrade(
    no_restart: bool = typer.Option(False, "--no-restart", help="Non riavviare il servizio dopo l'aggiornamento"),
):
    """Aggiorna noted: git pull + pip install + restart."""
    import subprocess

    project_root = Path(__file__).parent.parent.resolve()

    if not (project_root / ".git").exists():
        console.print("[red]La cartella del progetto non è un repository git.[/red]")
        console.print(f"[dim]Cartella rilevata: {project_root}[/dim]")
        raise typer.Exit(1)

    # 1. git pull
    console.print("[cyan]Scarico gli aggiornamenti...[/cyan]")
    result = subprocess.run(
        ["git", "pull", "--ff-only"],
        cwd=project_root,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        console.print(f"[red]git pull fallito:[/red]\n{result.stderr.strip()}")
        console.print("[dim]Controlla che non ci siano modifiche locali non committate (git status).[/dim]")
        raise typer.Exit(1)

    if "Already up to date" in result.stdout:
        console.print("[green]Già aggiornato — nessuna modifica da applicare.[/green]")
        return

    console.print(result.stdout.strip())

    # 2. reinstalla dipendenze se pyproject.toml è cambiato
    changed_files = result.stdout
    if "pyproject.toml" in changed_files:
        console.print("[cyan]pyproject.toml modificato — reinstallo le dipendenze...[/cyan]")
        pip_result = subprocess.run(
            [sys.executable, "-m", "pip", "install", "-e", ".", "-q"],
            cwd=project_root,
        )
        if pip_result.returncode != 0:
            console.print("[red]pip install fallito. Esegui manualmente: pip install -e .[/red]")
            raise typer.Exit(1)
        console.print("✅ [green]Dipendenze aggiornate.[/green]")

    # 3. restart
    if no_restart:
        console.print("[dim]Restart saltato (--no-restart). Riavvia manualmente con: noted restart[/dim]")
        return

    console.print("[cyan]Riavvio il servizio...[/cyan]")
    try:
        _restart_service()
        console.print("✅ [green]noted aggiornato e riavviato.[/green]")
    except Exception as e:
        console.print(f"[yellow]Aggiornamento applicato ma restart fallito: {e}[/yellow]")
        console.print("[dim]Riavvia manualmente con: noted restart[/dim]")


# ── TRAY ───────────────────────────────────────────────────────────────────────

@app.command(name="tray-install")
def tray_install(
    ctx: str = typer.Option("default", "--ctx", "-c", help="Contesto attivo"),
    port: Optional[int] = typer.Option(None, help="Porta del server noted (default: dalla config)"),
):
    """Installa noted tray come LaunchAgent (avvio automatico al login). macOS only."""
    if sys.platform != "darwin":
        console.print("[red]tray-install è disponibile solo su macOS.[/red]")
        raise typer.Exit(1)
    from cli.installer import install_mac_tray, LAUNCHD_TRAY_PLIST
    from db.config import get_port
    if port is None:
        port = get_port()
    install_mac_tray(ctx=ctx, port=port)
    console.print(f"✅ [green]noted tray installato come LaunchAgent — si avvierà ad ogni login.[/green]")
    console.print(f"[dim]Plist: {LAUNCHD_TRAY_PLIST}[/dim]")
    console.print("[dim]Hotkey globale: ⌃⌥N — richiede permessi Accessibilità in Impostazioni di Sistema[/dim]")


@app.command(name="tray-uninstall")
def tray_uninstall():
    """Rimuove il LaunchAgent di noted tray. macOS only."""
    if sys.platform != "darwin":
        console.print("[red]tray-uninstall è disponibile solo su macOS.[/red]")
        raise typer.Exit(1)
    from cli.installer import uninstall_mac_tray
    uninstall_mac_tray()
    console.print("✅ [green]noted tray rimosso.[/green]")


@app.command()
def tray(
    ctx: Optional[str] = typer.Option(None, "--ctx", "-c", help="Contesto attivo (default: contesto preferito)"),
    port: Optional[int] = typer.Option(None, help="Porta del server noted (default: dalla config)"),
):
    """Avvia il menu bar app con hotkey globale ⌃⌥N per aggiungere note. (macOS only)"""
    if sys.platform != "darwin":
        console.print("[red]noted tray è disponibile solo su macOS.[/red]")
        raise typer.Exit(1)

    try:
        from cli.tray import run_tray
    except ImportError as exc:
        from rich.markup import escape
        console.print(f"[red]{escape(str(exc))}[/red]")
        console.print("[dim]Installa con: pip install 'noted\\[tray]'[/dim]")
        raise typer.Exit(1)

    from db.config import get_port
    if port is None:
        port = get_port()

    console.print(f"[cyan]📝 noted tray avviato (contesto: {ctx}, porta: {port})[/cyan]")
    console.print("[dim]Hotkey globale: ⌃⌥N (Ctrl+Option+N) — richiede permessi Accessibilità in Impostazioni di Sistema[/dim]")
    run_tray(ctx=ctx, port=port)


# ── INSTALL-CRON ───────────────────────────────────────────────────────────────

@app.command(name="install-cron")
def install_cron(
    time: str = typer.Option("17:30", help="Orario recap giornaliero (HH:MM)"),
):
    """Installa il cron job per il recap automatico."""
    import subprocess, shutil
    hour, minute = time.split(":")

    noted_cmd = shutil.which("noted")
    if not noted_cmd:
        console.print("[red]Comando 'noted' non trovato nel PATH. Assicurati di aver fatto 'pip install -e .'[/red]")
        raise typer.Exit(1)

    log_dir = Path("~/.noted").expanduser()
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / "recap.log"

    cron_line = f"{minute} {hour} * * 1-5 {noted_cmd} recap >> {log_path} 2>&1"

    result = subprocess.run(["crontab", "-l"], capture_output=True, text=True)
    existing = result.stdout if result.returncode == 0 else ""

    if any("noted recap" in line for line in existing.splitlines()):
        console.print("[yellow]Cron job per noted già presente. Rimuovilo prima con: crontab -e[/yellow]")
        return

    new_crontab = existing.rstrip() + f"\n{cron_line}\n"
    subprocess.run(["crontab", "-"], input=new_crontab, text=True)
    console.print(f"⏰ [green]Cron installato: recap automatico ogni giorno lun-ven alle {time}[/green]")
    console.print(f"[dim]Log: {log_path}[/dim]")


if __name__ == "__main__":
    app()
