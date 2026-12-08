#!/usr/bin/env python3
"""
obtenir_token.py - Récupère un token de Page Facebook qui n'expire pas,
et l'écrit directement dans config.json.

Il te faut :
  - l'App ID et l'App Secret de ton app Meta (developers.facebook.com → ton app → Paramètres → Général)
  - un token utilisateur "court" généré dans l'Explorateur de l'API Graph
    avec les permissions : pages_show_list, pages_read_engagement, pages_manage_posts

Usage : python obtenir_token.py
"""

import json
from pathlib import Path

import requests

GRAPH = "https://graph.facebook.com/v26.0"
ICI = Path(__file__).resolve().parent


def main():
    app_id = input("App ID : ").strip()
    app_secret = input("App Secret : ").strip()
    court = input("Token utilisateur (Explorateur API Graph) : ").strip()

    # 1. token utilisateur court -> long (60 jours)
    r = requests.get(f"{GRAPH}/oauth/access_token", params={
        "grant_type": "fb_exchange_token", "client_id": app_id,
        "client_secret": app_secret, "fb_exchange_token": court}, timeout=30).json()
    if "access_token" not in r:
        raise SystemExit(f"Échec de l'échange : {r}")
    long_user = r["access_token"]

    # 2. tokens de Page (obtenus depuis un token long, ils n'expirent pas)
    pages = requests.get(f"{GRAPH}/me/accounts",
                         params={"access_token": long_user}, timeout=30).json().get("data", [])
    if not pages:
        raise SystemExit("Aucune Page trouvée : vérifie les permissions et que tu es admin de la Page.")
    for i, p in enumerate(pages):
        print(f"  [{i}] {p['name']}  (id {p['id']})")
    choix = pages[int(input("Numéro de la Page : ") or 0)]

    fcfg = ICI / "config.json"
    if not fcfg.exists():
        fcfg.write_text((ICI / "config.exemple.json").read_text(encoding="utf-8"), encoding="utf-8")
    cfg = json.loads(fcfg.read_text(encoding="utf-8"))
    cfg.setdefault("cles", {})
    cfg["cles"]["FB_PAGE_ID"] = choix["id"]
    cfg["cles"]["FB_PAGE_TOKEN"] = choix["access_token"]
    fcfg.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"✅ Token de « {choix['name']} » enregistré dans config.json")


if __name__ == "__main__":
    main()
