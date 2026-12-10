"""Recap giornaliero e settimanale scritto dall'AI locale a partire dai FATTI (ai/recap_facts.py).

L'AI non vede le note grezze né decide cosa è successo: riceve l'elenco dei fatti già calcolati dai
dati e li riscrive in modo leggibile. Senza Ollama si ottiene comunque lo stesso elenco di fatti.
"""
from collections.abc import Iterator

from ai import llm
from ai.recap_facts import RecapFacts, facts_markdown, period_label

NO_AI_BANNER = "_Riepilogo senza elaborazione AI (Ollama non raggiungibile): sono i fatti registrati, così come sono._\n\n"

_RULES = """Regole:
- Usa SOLO i fatti qui sopra: non inventare persone, date, esiti o motivazioni.
- Mantieni i riferimenti [N12] accanto a ogni voce che li cita, così si può risalire alla nota.
- Sii breve e diretto: sintetizza, non ricopiare tutto. Usa elenchi puntati.
- Ometti le sezioni vuote. Se il periodo è stato poco movimentato, dillo in una riga."""

DAILY_PROMPT = """Sei l'assistente di un professionista IT. Qui sotto trovi i FATTI registrati il {period} (ricavati dalle sue note, task e meeting).

{facts}

Scrivi il recap della giornata in italiano con queste sezioni:
1. **✅ Completato** — cosa è stato chiuso
2. **🔄 Novità e aggiornamenti** — cosa si è mosso (aggiornamenti, nuove attività, appunti)
3. **📌 Decisioni** — decisioni prese nei meeting, con le azioni che ne derivano
4. **⚠️ Da seguire** — ritardi, task bloccati o in attesa, solleciti
5. **🗓 Per domani** — le 3–5 cose più urgenti, scelte tra solleciti, ritardi e scadenze imminenti presenti nei fatti

""" + _RULES

WEEKLY_PROMPT = """Sei l'assistente di un professionista IT. Qui sotto trovi i FATTI registrati nella settimana {period} (ricavati dalle sue note, task e meeting).

{facts}

Scrivi il recap settimanale in italiano con queste sezioni:
1. **🎯 Completato questa settimana** — raggruppa per cliente/progetto quando utile
2. **🔄 Novità e aggiornamenti** — cosa si è mosso
3. **📌 Decisioni** — decisioni prese nei meeting
4. **⚠️ Ancora aperto** — ritardi, task bloccati o in attesa, solleciti
5. **📅 Priorità per la prossima settimana** — le cose più urgenti, scelte tra solleciti, ritardi e scadenze presenti nei fatti

""" + _RULES


def build_prompt(facts: RecapFacts) -> str:
    template = DAILY_PROMPT if facts.kind == "daily" else WEEKLY_PROMPT
    return template.format(period=period_label(facts), facts=facts_markdown(facts))


def stream_recap(facts: RecapFacts) -> Iterator[str]:
    prompt = build_prompt(facts)
    budget = 1200 if facts.kind == "daily" else 1500
    yield from llm.stream(prompt, num_predict=budget, num_ctx=llm.ctx_for(prompt, budget))


def deterministic_recap(facts: RecapFacts) -> str:
    """Il recap senza AI: i fatti così come sono, con un avviso."""
    return NO_AI_BANNER + facts_markdown(facts)
