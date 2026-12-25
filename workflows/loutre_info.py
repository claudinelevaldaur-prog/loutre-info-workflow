"""Loutre-info: daily newsletter workflow.

The recipient is never hard-coded: it comes from the workflow input
(passed by the schedule) or the LOUTRE_INFO_RECIPIENT environment variable.
"""

import json
import os
import random
import re
import xml.etree.ElementTree as ET
from datetime import timedelta
from urllib.parse import quote_plus

import httpx

import mistralai.workflows as workflows
from mistralai.workflows import Depends
from mistralai.workflows.client import get_mistral_client
from mistralai.workflows.core.auth import RunAs
from mistralai.workflows.plugins.mistralai.connectors import ConnectorClient, connector

gmail_connector = connector("gmail")

NEWS_QUERIES = {
    "bonne_nouvelle": "bonne nouvelle France",
    "science": "découverte scientifique",
    "ia_tech": "intelligence artificielle actualité",
}

JOKE_URL = "https://blague-humour.com/blague-courtes-droles/"


@workflows.activity(name="collect-history", start_to_close_timeout=timedelta(seconds=60))
async def collect_history(gmail_client: ConnectorClient = Depends(gmail_connector)) -> str:
    """Read subjects of previously sent Loutre-info emails to avoid duplicates."""
    try:
        result = await gmail_client.call_tool(
            tool_name="search_threads",
            arguments={"query": "subject:Loutre-info in:sent", "max_results": 20},
        )
        return json.dumps(result, default=str)
    except Exception as exc:  # noqa: BLE001
        return json.dumps({"error": str(exc)})


@workflows.activity(name="fetch-feeds", start_to_close_timeout=timedelta(seconds=120))
async def fetch_feeds() -> str:
    """Fetch Google News RSS for the three news topics plus a jokes page."""
    async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
        feeds = {}
        for key, query in NEWS_QUERIES.items():
            try:
                url = (
                    "https://news.google.com/rss/search?q="
                    + quote_plus(query)
                    + "&hl=fr&gl=FR&ceid=FR:fr"
                )
                resp = await client.get(url)
                root = ET.fromstring(resp.text)
                items = []
                for item in root.iter("item"):
                    title = (item.findtext("title") or "").strip()
                    link = (item.findtext("link") or "").strip()
                    if title and link:
                        items.append({"titre": title, "lien": link})
                    if len(items) >= 12:
                        break
                feeds[key] = items
            except Exception as exc:  # noqa: BLE001
                feeds[key] = [{"erreur": str(exc)}]

        jokes = []
        try:
            resp = await client.get(JOKE_URL)
            text = resp.text
            blocks = re.split(r"\n### ", text)
            for block in blocks[1:]:
                lines = [l.strip() for l in block.splitlines() if l.strip()]
                if not lines:
                    continue
                title = lines[0].strip()
                body_lines = []
                for line in lines[1:]:
                    if line.startswith("[") or line.startswith("Lire"):
                        break
                    body_lines.append(line.lstrip("\\-").strip())
                body = "\n".join(body_lines)
                if title and body:
                    jokes.append({"titre": title, "texte": body})
                if len(jokes) >= 40:
                    break
            random.shuffle(jokes)
        except Exception as exc:  # noqa: BLE001
            jokes = [{"erreur": str(exc)}]

    return json.dumps({"feeds": feeds, "blagues": jokes[:20], "source_blagues": JOKE_URL}, ensure_ascii=False)


@workflows.activity(name="compose-edition", start_to_close_timeout=timedelta(seconds=180))
async def compose_edition(raw: str, history: str) -> str:
    """Let a Mistral model pick the four items and write the edition as JSON."""
    client = get_mistral_client(run_as=RunAs.DEPLOYMENT)
    prompt = f"""Tu prépares l'édition du jour de la newsletter quotidienne « Loutre-info » pour Claudine, formatrice et coach française.

Données brutes (flux RSS Google News et blagues) :
{raw}

Historique des éditions déjà envoyées (à éviter absolument, ne réutilise AUCUN sujet déjà traité, même sous un autre angle) :
{history}

Choisis :
1. Une bonne nouvelle (actualité positive, France ou monde).
2. Une actualité scientifique (biologie, astrophysique, archéologie, histoire, chimie, IA... variée au maximum).
3. Une actualité IA et tech.
4. Une petite blague courte parmi celles fournies.

Rédige en français, ton chaleureux et professionnel. Pour chaque actualité : 2 à 3 phrases claires et précises, sans inventer de faits au-delà du titre RSS (rester prudent si le titre est ambigu).

Réponds UNIQUEMENT en JSON avec ces clés exactes :
{{
  "subject": "objet du mail",
  "bonne_nouvelle": {{"titre": "", "resume": "", "lien": ""}},
  "science": {{"titre": "", "resume": "", "lien": ""}},
  "ia_tech": {{"titre": "", "resume": "", "lien": ""}},
  "blague": {{"texte": "", "lien": ""}}
}}"""
    response = await client.chat.complete_async(
        model="mistral-small-latest",
        messages=[{"role": "user", "content": prompt}],
        response_format={"type": "json_object"},
        temperature=0.4,
    )
    content = response.choices[0].message.content
    content = re.sub(r"^```(json)?\s*|\s*```$", "", content.strip(), flags=re.S)
    return content


def _section(title: str, emoji: str, item: dict) -> str:
    resume = item.get("resume", item.get("texte", ""))
    lien = item.get("lien", "")
    return (
        f"<h3>{emoji} {title}</h3>"
        f"<p>{resume}</p>"
        f'<p><a href="{lien}">Lire la source</a></p><hr>'
    )


@workflows.activity(name="send-edition", start_to_close_timeout=timedelta(seconds=60))
async def send_edition(edition_json: str, recipient: str, gmail_client: ConnectorClient = Depends(gmail_connector)) -> dict:
    if not recipient:
        raise RuntimeError("Destinataire manquant: passer 'recipient' dans l'entree du workflow ou definir LOUTRE_INFO_RECIPIENT.")
    data = json.loads(edition_json)
    subject = data.get("subject", "Loutre-info du jour")
    html = (
        '<div style="font-family:Georgia,serif;max-width:620px">'
        "<h2>🌊 Loutre-info du jour</h2><hr>"
        + _section("Une bonne nouvelle", "😄", data.get("bonne_nouvelle", {}))
        + _section("Une actualité scientifique", "🔬", data.get("science", {}))
        + _section("Une actualité IA &amp; tech", "🤖", data.get("ia_tech", {}))
        + "<h3>🎭 Une petite blagounette</h3>"
        + f"<p>{data.get('blague', {}).get('texte', '')}</p>"
        + f"<p><a href=\"{data.get('blague', {}).get('lien', '')}\">Source</a></p><hr>"
        + '<p style="font-size:11px;color:#888">Généré à partir de l\'IA Mistral</p>'
        + "</div>"
    )
    body = "\n\n".join(
        [
            f"Bonne nouvelle : {data.get('bonne_nouvelle', {}).get('resume', '')} ({data.get('bonne_nouvelle', {}).get('lien', '')})",
            f"Sciences : {data.get('science', {}).get('resume', '')} ({data.get('science', {}).get('lien', '')})",
            f"IA/tech : {data.get('ia_tech', {}).get('resume', '')} ({data.get('ia_tech', {}).get('lien', '')})",
            f"Blague : {data.get('blague', {}).get('texte', '')}",
            "Généré à partir de l'IA Mistral",
        ]
    )
    last_error = None
    for tool_name in ("send_email", "gmail.send_email"):
        try:
            await gmail_client.call_tool(
                tool_name=tool_name,
                arguments={
                    "to": [recipient],
                    "subject": subject,
                    "body": body,
                    "htmlBody": html,
                },
            )
            return {"sent": True, "tool": tool_name, "subject": subject}
        except Exception as exc:  # noqa: BLE001
            last_error = str(exc)
    raise RuntimeError(f"Impossible d'envoyer l'email via le connecteur Gmail: {last_error}")


@workflows.workflow.define(name="loutre-info-daily")
class LoutreInfoDaily:
    @workflows.workflow.entrypoint
    async def run(self, recipient: str = os.environ.get("LOUTRE_INFO_RECIPIENT", "")) -> dict:
        history = await collect_history()
        raw = await fetch_feeds()
        edition = await compose_edition(raw=raw, history=history)
        return await send_edition(edition_json=edition, recipient=recipient)
