#!/usr/bin/env python3
"""
auto_reel.py - Pipeline 100 % automatique :
  1. une IA écrit l'histoire (hook, texte, mots-clés visuels, description)
  2. images et vidéos libres de droits (Pixabay, ou Pexels)
  3. montage (montage.py)
  4. publication en Reel sur ta Page Facebook

Usage :
  python auto_reel.py                  # 1 reel, publié
  python auto_reel.py --sans-publier   # 1 reel, juste généré (pour vérifier)
  python auto_reel.py --nb 3           # 3 reels d'affilée

Clés à mettre dans config.json (ou en variables d'environnement) :
  ANTHROPIC_API_KEY ou OPENAI_API_KEY, PIXABAY_API_KEY, FB_PAGE_ID, FB_PAGE_TOKEN
"""

import argparse
import datetime as dt
import json
import os
import re
import sys
import time
import unicodedata
from pathlib import Path

import requests

import montage

ICI = Path(__file__).resolve().parent
GRAPH = "v26.0"


# --------------------------------------------------------------------------- #
# Config
# --------------------------------------------------------------------------- #
def charger_config(chemin):
    if not Path(chemin).exists():
        sys.exit(f"{chemin} introuvable : copie config.exemple.json en config.json et remplis-le.")
    cfg = json.loads(Path(chemin).read_text(encoding="utf-8"))
    for cle in ["ANTHROPIC_API_KEY", "OPENAI_API_KEY", "PIXABAY_API_KEY", "PEXELS_API_KEY", "FAL_KEY", "FB_PAGE_ID", "FB_PAGE_TOKEN"]:
        if os.environ.get(cle):
            cfg.setdefault("cles", {})[cle] = os.environ[cle]
    return cfg


def cle(cfg, nom, obligatoire=True):
    v = cfg.get("cles", {}).get(nom, "")
    if obligatoire and (not v or v.startswith("METS_")):
        sys.exit(f"Clé manquante : {nom} (dans config.json → \"cles\")")
    return v


def slug(txt, n=40):
    txt = unicodedata.normalize("NFKD", txt).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-zA-Z0-9]+", "-", txt).strip("-").lower()[:n] or "reel"


# --------------------------------------------------------------------------- #
# 1. L'IA écrit l'histoire
# --------------------------------------------------------------------------- #
CONSIGNE = """Tu écris le script d'un reel vertical en français pour une page Facebook.

Thème de la page : {theme}
Ton : {ton}

Règles :
- 120 à 150 mots pour le texte lu en voix off (environ 50 secondes).
- Le hook fait 4 à 8 mots en majuscules, il doit donner envie de rester sans mentir sur le contenu.
- Première phrase très forte, phrases courtes, suspense, fin qui pousse à commenter ou s'abonner.
- Si tu racontes un fait réel, ne prends que des histoires connues et documentées, et n'invente
  aucun détail précis (nom, date, chiffre) dont tu n'es pas sûr. Si c'est une fiction ou une
  légende, présente-la comme telle dans le texte.
- Jamais de personne privée identifiable, rien de diffamatoire.
- "mots_cles_visuels" : {nb_visuels} recherches en ANGLAIS pour une banque d'images
  (2 à 4 mots, concrets et filmables : "dark parking garage", "man walking at night"),
  dans l'ordre de l'histoire.
- "description" : 1 à 2 phrases d'accroche + 5 hashtags français.

Sujets déjà traités (à ne pas refaire) :
{historique}

Réponds avec un objet JSON :
{{"titre": "...", "hook": "...", "texte": "...", "mots_cles_visuels": ["...", "..."], "description": "..."}}"""


SCHEMA = {
    "type": "object",
    "properties": {
        "titre": {"type": "string"},
        "hook": {"type": "string"},
        "texte": {"type": "string"},
        "mots_cles_visuels": {"type": "array", "items": {"type": "string"}},
        "description": {"type": "string"},
    },
    "required": ["titre", "hook", "texte", "mots_cles_visuels", "description"],
    "additionalProperties": False,
}


def appel_llm(cfg, prompt, schema=None):
    """Renvoie directement un dict (sortie structurée), ou du texte à parser."""
    fournisseur = cfg.get("llm", {}).get("fournisseur", "anthropic")
    modele = cfg.get("llm", {}).get("modele")
    if fournisseur == "anthropic":
        # Sortie structurée : la réponse respecte forcément le schéma JSON.
        r = requests.post(
            "https://api.anthropic.com/v1/messages",
            headers={"x-api-key": cle(cfg, "ANTHROPIC_API_KEY"),
                     "anthropic-version": "2023-06-01", "content-type": "application/json"},
            json={"model": modele or "claude-sonnet-5-5", "max_tokens": 8000,
                  "output_config": {"format": {"type": "json_schema", "schema": schema or SCHEMA}},
                  "messages": [{"role": "user", "content": prompt}]},
            timeout=180)
        if r.status_code >= 400:
            sys.exit(f"[Anthropic] {r.status_code} : {r.text[:500]}")
        rep = r.json()
        if rep.get("stop_reason") in ("max_tokens", "refusal"):
            print(f"  (stop_reason = {rep['stop_reason']})")
        return "".join(b.get("text", "") for b in rep.get("content", []) if b.get("type") == "text")
    if fournisseur == "openai":
        r = requests.post(
            "https://api.openai.com/v1/chat/completions",
            headers={"Authorization": f"Bearer {cle(cfg, 'OPENAI_API_KEY')}"},
            json={"model": modele or "gpt-4o-mini",
                  "response_format": {"type": "json_object"},
                  "messages": [{"role": "user", "content": prompt}]},
            timeout=180)
        if r.status_code >= 400:
            sys.exit(f"[OpenAI] {r.status_code} : {r.text[:500]}")
        return r.json()["choices"][0]["message"]["content"]
    sys.exit(f"Fournisseur LLM inconnu : {fournisseur}")


def lire_json(brut):
    """Parse tolérant : blocs ```json, retours à la ligne dans les chaînes, etc."""
    if isinstance(brut, dict):
        return brut
    txt = re.sub(r"```(?:json)?", "", brut)
    m = re.search(r"\{.*\}", txt, re.S)
    if not m:
        raise ValueError("aucun objet JSON")
    return json.loads(m.group(0), strict=False)


def ecrire_histoire(cfg, historique):
    prompt = CONSIGNE.format(
        theme=cfg["theme"], ton=cfg.get("ton", "captivant, oral, comme un conteur"),
        nb_visuels=cfg.get("nb_visuels", 10),
        historique="\n".join(f"- {t}" for t in historique[-60:]) or "(aucun)")
    brut = None
    for essai in range(3):
        brut = appel_llm(cfg, prompt)
        try:
            h = lire_json(brut)
            if isinstance(h.get("mots_cles_visuels"), str):
                h["mots_cles_visuels"] = [x.strip() for x in h["mots_cles_visuels"].split(",") if x.strip()]
            assert h["hook"] and h["texte"] and h["mots_cles_visuels"]
            return h
        except Exception as e:
            print(f"  réponse IA illisible ({e}), nouvel essai ({essai + 1}/3)")
    print("Dernière réponse reçue :\n", str(brut)[:1500])
    sys.exit("L'IA n'a pas renvoyé un JSON valide.")


# --------------------------------------------------------------------------- #
# 2. Visuels libres de droits : Pixabay (par défaut) ou Pexels
# --------------------------------------------------------------------------- #
def pexels(cfg, chemin, **params):
    r = requests.get(f"https://api.pexels.com/v1/{chemin}",
                     headers={"Authorization": cle(cfg, "PEXELS_API_KEY")},
                     params=params, timeout=30)
    r.raise_for_status()
    return r.json()


def meilleur_fichier_video(video):
    fichiers = [f for f in video.get("video_files", [])
                if f.get("height") and f.get("width") and f["height"] >= f["width"]]
    if not fichiers:
        return None
    # le plus proche de 1920 de haut, sans télécharger de la 4K inutile
    return min(fichiers, key=lambda f: abs(f["height"] - 1920))["link"]


def telecharger(url, dest):
    with requests.get(url, stream=True, timeout=120) as r:
        r.raise_for_status()
        with open(dest, "wb") as f:
            for bloc in r.iter_content(1 << 16):
                f.write(bloc)


def recuperer_visuels_pexels(cfg, mots_cles, dossier):
    dossier.mkdir(parents=True, exist_ok=True)
    deja, credits = set(), []
    for i, mc in enumerate(mots_cles, 1):
        try:
            if cfg.get("preferer_videos", True):
                res = pexels(cfg, "videos/search", query=mc, orientation="portrait", per_page=8)
                for v in res.get("videos", []):
                    lien = meilleur_fichier_video(v)
                    if lien and v["id"] not in deja and 4 <= v.get("duration", 0) <= 90:
                        telecharger(lien, dossier / f"{i:02d}_{slug(mc, 20)}.mp4")
                        deja.add(v["id"]); credits.append(v.get("user", {}).get("name", ""))
                        break
                else:
                    raise LookupError
            else:
                raise LookupError
        except LookupError:
            res = pexels(cfg, "search", query=mc, orientation="portrait", per_page=8)
            for p in res.get("photos", []):
                if p["id"] not in deja:
                    telecharger(p["src"]["large2x"], dossier / f"{i:02d}_{slug(mc, 20)}.jpg")
                    deja.add(p["id"]); credits.append(p.get("photographer", ""))
                    break
            else:
                print(f"  rien trouvé pour « {mc} »")
        print(f"  visuel {i}/{len(mots_cles)} : {mc}")
    if not any(dossier.iterdir()):
        sys.exit("Aucun visuel trouvé sur Pexels.")
    return credits


# ---- Pixabay (clé gratuite : pixabay.com/api/docs, connecté) ---------------- #
def pixabay(cfg, chemin, **params):
    params.update(key=cle(cfg, "PIXABAY_API_KEY"), safesearch="true", per_page=20)
    r = requests.get(f"https://pixabay.com/api/{chemin}", params=params, timeout=30)
    r.raise_for_status()
    return r.json()


def choisir_video_pixabay(hits, deja):
    """Vidéos verticales d'abord, puis horizontales (recadrées au montage)."""
    bonnes = [h for h in hits if h["id"] not in deja and 4 <= h.get("duration", 0) <= 90]
    def verticale(h):
        m = h["videos"].get("medium", {})
        return m.get("height", 0) > m.get("width", 1)
    for h in sorted(bonnes, key=lambda h: not verticale(h)):
        for taille in ("medium", "small", "large"):
            f = h["videos"].get(taille, {})
            if f.get("url"):
                return h, f["url"]
    return None, None


def recuperer_visuels_pixabay(cfg, mots_cles, dossier):
    dossier.mkdir(parents=True, exist_ok=True)
    deja, credits = set(), []
    for i, mc in enumerate(mots_cles, 1):
        nom = dossier / f"{i:02d}_{slug(mc, 20)}"
        trouve = False
        if cfg.get("preferer_videos", True):
            h, url = choisir_video_pixabay(pixabay(cfg, "videos/", q=mc).get("hits", []), deja)
            if url:
                telecharger(url, nom.with_suffix(".mp4"))
                deja.add(h["id"]); credits.append(h.get("user", "")); trouve = True
        if not trouve:
            for h in pixabay(cfg, "", q=mc, image_type="photo", orientation="vertical").get("hits", []):
                if h["id"] not in deja:
                    telecharger(h["largeImageURL"], nom.with_suffix(".jpg"))
                    deja.add(h["id"]); credits.append(h.get("user", "")); trouve = True
                    break
        print(f"  visuel {i}/{len(mots_cles)} : {mc}" + ("" if trouve else "  (rien trouvé)"))
    if not any(dossier.iterdir()):
        sys.exit("Aucun visuel trouvé sur Pixabay.")
    return credits


def recuperer_visuels(cfg, mots_cles, dossier):
    if cfg.get("banque_images", "pixabay") == "pexels":
        return recuperer_visuels_pexels(cfg, mots_cles, dossier)
    return recuperer_visuels_pixabay(cfg, mots_cles, dossier)


# --------------------------------------------------------------------------- #
# 4. Publication Reel sur la Page Facebook (API Reels, 3 étapes)
# --------------------------------------------------------------------------- #
def verifier(r):
    if r.status_code >= 400:
        sys.exit(f"[Facebook] {r.status_code} : {r.text}")
    return r.json()


def publier_reel(cfg, video, description):
    page, token = cle(cfg, "FB_PAGE_ID"), cle(cfg, "FB_PAGE_TOKEN")
    base = f"https://graph.facebook.com/{GRAPH}/{page}/video_reels"

    # 1. ouverture de la session d'upload
    rep = verifier(requests.post(base, json={"upload_phase": "start", "access_token": token}, timeout=60))
    video_id = rep["video_id"]

    # 2. envoi du fichier
    taille = Path(video).stat().st_size
    with open(video, "rb") as f:
        verifier(requests.post(
            f"https://rupload.facebook.com/video-upload/{GRAPH}/{video_id}",
            headers={"Authorization": f"OAuth {token}", "offset": "0", "file_size": str(taille)},
            data=f, timeout=600))

    # 3. publication
    verifier(requests.post(base, params={
        "access_token": token, "video_id": video_id, "upload_phase": "finish",
        "video_state": "PUBLISHED", "description": description}, timeout=60))

    # suivi du traitement (quelques minutes max)
    for _ in range(30):
        time.sleep(10)
        st = requests.get(f"https://graph.facebook.com/{GRAPH}/{video_id}",
                          params={"fields": "status", "access_token": token}, timeout=30).json()
        statut = st.get("status", {}).get("video_status")
        if statut in ("ready", "published") or st.get("status", {}).get(
                "publishing_phase", {}).get("status") == "complete":
            break
        if statut == "error":
            sys.exit(f"[Facebook] erreur de traitement : {st}")
    return video_id


# --------------------------------------------------------------------------- #
def un_reel(cfg, publier):
    fhist = ICI / "historique.json"
    historique = json.loads(fhist.read_text(encoding="utf-8")) if fhist.exists() else []

    print("\n① L'IA écrit l'histoire…")
    h = ecrire_histoire(cfg, [x["titre"] for x in historique])
    print(f"   « {h['titre']} »  —  hook : {h['hook']}")

    dossier = ICI / "sorties" / f"{dt.datetime.now():%Y-%m-%d_%H%M}_{slug(h['titre'])}"
    dossier.mkdir(parents=True, exist_ok=True)
    (dossier / "histoire.json").write_text(json.dumps(h, ensure_ascii=False, indent=2), encoding="utf-8")

    print("② Visuels libres de droits…")
    credits = recuperer_visuels(cfg, h["mots_cles_visuels"], dossier / "medias")

    print("③ Montage…")
    m = cfg.get("montage", {})
    video = montage.monter_reel(
        h["hook"], h["texte"], dossier / "medias", dossier / "reel.mp4",
        voix=m.get("voix", "fr-FR-HenriNeural"), vitesse=m.get("vitesse", "+8%"),
        musique=(str(ICI / m["musique"]) if m.get("musique") else None),
        volume_musique=m.get("volume_musique", 0.10), police=m.get("police", "Montserrat"),
        dossier_polices=str(ICI / "fonts"), couleur=m.get("couleur", "#FFE600"),
        duree_plan=m.get("duree_plan", 3.0))

    description = h.get("description", "")
    if cfg.get("mention"):
        description += f"\n\n{cfg['mention']}"
    (dossier / "description.txt").write_text(description, encoding="utf-8")

    video_id = None
    if publier:
        print("④ Publication sur Facebook…")
        video_id = publier_reel(cfg, video, description)
        print(f"   ✅ Reel publié (id {video_id})")
    else:
        print(f"④ Publication ignorée (--sans-publier). Vidéo : {video}")

    historique.append({"date": dt.datetime.now().isoformat(timespec="minutes"),
                       "titre": h["titre"], "dossier": dossier.name, "fb_video_id": video_id})
    fhist.write_text(json.dumps(historique, ensure_ascii=False, indent=2), encoding="utf-8")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--config", default=str(ICI / "config.json"))
    p.add_argument("--nb", type=int, default=1, help="Nombre de reels à produire")
    p.add_argument("--sans-publier", action="store_true", help="Génère sans publier")
    p.add_argument("--pilote", action="store_true", help="Mode drama : épisode de 3 scènes, sans publier")
    a = p.parse_args()
    cfg = charger_config(a.config)
    if cfg.get("format") == "drama":          # série animée IA (drama.py)
        import drama
        for i in range(a.nb):
            drama.un_episode(cfg, publier=not a.sans_publier, pilote=a.pilote)
        return
    for i in range(a.nb):
        un_reel(cfg, publier=not a.sans_publier)


if __name__ == "__main__":
    main()
