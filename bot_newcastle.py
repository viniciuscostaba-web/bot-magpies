"""
Bot de notícias do Newcastle United -> Telegram

Monitora a mídia inglesa e manda: título + fonte + link.
Nunca repete notícia (guarda o histórico em seen.json).

Instalação:  pip install feedparser requests
Variáveis:   TELEGRAM_TOKEN e TELEGRAM_CHAT_ID
Rodar:       python bot_newcastle.py          (fica rodando, checa a cada 20 min)
             python bot_newcastle.py --once   (checa uma vez e sai)
"""

import json
import os
import re
import sys
import time
from urllib.parse import quote_plus

import feedparser
import requests

TOKEN = os.environ.get("TELEGRAM_TOKEN", "")
CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")
INTERVALO_MIN = 20
ARQUIVO_VISTOS = "seen.json"

# Buscas no Google News (Inglaterra, em inglês). Pega TODA a mídia inglesa de uma vez.
BUSCAS = [
    '"Newcastle United"',
    '"Newcastle United" transfer',
    '"Newcastle United" injury OR team news',
    '"Newcastle United" match report OR preview',
    '"Newcastle" Jaissle',
    '"Newcastle United" press conference OR interview',
    # Imprensa esportiva
    'site:bbc.co.uk Newcastle United',
    'site:skysports.com Newcastle United',
    'site:nytimes.com/athletic Newcastle United',
    # Imprensa local
    'site:chroniclelive.co.uk Newcastle United',
    'site:newcastleworld.com Newcastle United',
    # Mercado (matérias que citam os jornalistas)
    '"Fabrizio Romano" Newcastle',
    '"David Ornstein" Newcastle',
    # Oficiais
    'site:nufc.co.uk',
    'site:premierleague.com Newcastle United',
    'site:uefa.com Newcastle United',
]


def url_google_news(busca):
    q = quote_plus(busca + " when:2d")
    return f"https://news.google.com/rss/search?q={q}&hl=en-GB&gl=GB&ceid=GB:en"


# Feeds diretos de veículos (se algum sair do ar, o bot só ignora e segue).
FEEDS_DIRETOS = [
    ("BBC Sport", "https://feeds.bbci.co.uk/sport/football/teams/newcastle-united/rss.xml"),
    ("The Guardian", "https://www.theguardian.com/football/newcastleunited/rss"),
]


# Canais do YouTube (vídeo novo = aviso no Telegram, com link).
# Formato: (nome que aparece na mensagem, ID do canal que começa com UC...)
CANAIS_YOUTUBE = [
    ("Newcastle United (YouTube oficial)", "UCywGl_BPp9QhD0uAcP2HsJw"),
    # Para adicionar outro canal, ponha uma linha nova aqui, ex.:
    # ("NUFC Press Box", "UCxxxxxxxxxxxxxxxxxxxxxx"),
]
DIAS_MAX_VIDEO = 3  # só avisa de vídeos publicados nos últimos 3 dias


def carregar_vistos():
    if os.path.exists(ARQUIVO_VISTOS):
        with open(ARQUIVO_VISTOS, encoding="utf-8") as f:
            return set(json.load(f))
    return None  # None = primeira execução


def salvar_vistos(vistos):
    with open(ARQUIVO_VISTOS, "w", encoding="utf-8") as f:
        json.dump(sorted(vistos), f)


def normalizar(titulo):
    """Tira o ' - Fonte' do fim e pontuação, pra detectar título repetido."""
    t = re.sub(r"\s+-\s+[^-]+$", "", titulo)
    return re.sub(r"[^a-z0-9 ]", "", t.lower()).strip()


DIAS = r"(monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
MESES = (r"(january|february|march|april|may|june|july|august|september|"
         r"october|november|december)")


def e_ruido(titulo):
    """Descarta páginas de calendário/grade de programação, não são notícia.
    Ex.: 'Tuesday 22 December 2026 - BBC' ou '30 November - 6 December 2026 - BBC'."""
    t = titulo.lower().strip()
    if re.match(r"^(" + DIAS + r"\s+)?\d{1,2}\s+" + MESES + r"\b", t):
        return True
    return "scores & fixtures" in t or "scores and fixtures" in t


# Só passa notícia que cita uma dessas palavras no título (ou no resumo do feed).
# Dá pra acrescentar nomes, ex.: "jaissle", "dan burn", "st james".
PALAVRAS_OBRIGATORIAS = ["newcastle", "nufc", "jaissle", "st james park", "newcastle united"]
# Descarta outros "Newcastle" que não são o clube.
PALAVRAS_EXCLUIDAS = ["newcastle knights", "newcastle jets", "newcastle falcons",
                      "newcastle-under-lyme", "newcastle under lyme",
                      "radio newcastle", "newcastle emlyn"]


def cita_newcastle(titulo, resumo=""):
    texto = (titulo + " " + re.sub(r"<[^>]+>", " ", resumo)).lower()
    if any(x in texto for x in PALAVRAS_EXCLUIDAS):
        return False
    return any(p in texto for p in PALAVRAS_OBRIGATORIAS)


def coletar():
    itens = []
    for busca in BUSCAS:
        feed = feedparser.parse(url_google_news(busca))
        for e in feed.entries:
            fonte = e.get("source", {}).get("title", "Google News")
            if not cita_newcastle(e.title, e.get("summary", "")):
                continue
            itens.append((e.title, fonte, e.link))
    for nome, url in FEEDS_DIRETOS:
        try:
            feed = feedparser.parse(url)
            for e in feed.entries:
                itens.append((e.title, nome, e.link))
        except Exception as ex:
            print(f"Feed {nome} falhou: {ex}")
    for nome, canal_id in CANAIS_YOUTUBE:
        try:
            feed = feedparser.parse(
                f"https://www.youtube.com/feeds/videos.xml?channel_id={canal_id}")
            for e in feed.entries:
                pub = e.get("published_parsed")
                if pub and time.time() - time.mktime(pub) > DIAS_MAX_VIDEO * 86400:
                    continue
                itens.append(("🎥 " + e.title, nome, e.link))
        except Exception as ex:
            print(f"Canal {nome} falhou: {ex}")
    return itens


def enviar(titulo, fonte, link):
    icone = "" if titulo.startswith("🎥") else "📰 "
    texto = f"{icone}{titulo}\n\nFonte: {fonte}\n{link}"
    r = requests.post(
        f"https://api.telegram.org/bot{TOKEN}/sendMessage",
        data={"chat_id": CHAT_ID, "text": texto, "disable_web_page_preview": False},
        timeout=20,
    )
    if not r.ok:
        print("Erro Telegram:", r.text)
    time.sleep(1)  # evita limite de envio


def checar():
    vistos = carregar_vistos()
    primeira = vistos is None
    vistos = vistos or set()
    novos = 0

    for titulo, fonte, link in coletar():
        if e_ruido(titulo):
            continue
        chave = normalizar(titulo)
        if chave in vistos or link in vistos:
            continue
        vistos.add(chave)
        vistos.add(link)
        if not primeira:  # na 1ª rodada só memoriza, pra não te inundar
            enviar(titulo, fonte, link)
            novos += 1

    salvar_vistos(vistos)
    print(f"{time.strftime('%H:%M')} - {novos} notícia(s) nova(s)"
          + (" (primeira rodada: histórico salvo)" if primeira else ""))


if __name__ == "__main__":
    if not TOKEN or not CHAT_ID:
        sys.exit("Defina TELEGRAM_TOKEN e TELEGRAM_CHAT_ID.")
    if "--once" in sys.argv:
        checar()
    else:
        while True:
            try:
                checar()
            except Exception as ex:
                print("Erro:", ex)
            time.sleep(INTERVALO_MIN * 60)

