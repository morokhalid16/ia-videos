#!/usr/bin/env python3
"""
drama.py - Série dramatique animée par IA (format "fruit drama"), 1 épisode par exécution.

  1. Claude crée la série (personnages, arc en N épisodes) puis écrit chaque épisode
     (scènes, dialogues, suspense, cliffhanger)
  2. fal.ai génère les personnages (images de référence), chaque scène (Nano Banana),
     puis anime chaque scène en vidéo (Kling)
  3. Voix différentes par personnage (edge-tts), sous-titres, montage
  4. Publication en Reel (même code que auto_reel.py)

L'état de la série est gardé dans serie.json + personnages/ (versionnés dans le dépôt).

Usage :
  python drama.py                  # génère et publie l'épisode suivant
  python drama.py --sans-publier   # génère sans publier
"""

import argparse
import base64
import datetime as dt
import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

import requests

import montage
from montage import W, H, FPS, run, duree
from auto_reel import (ICI, appel_llm, charger_config, cle, lire_json, publier_reel, slug)

FICHIER_SERIE = ICI / "serie.json"
DOSSIER_PERSOS = ICI / "personnages"

VOIX_DISPO = """fr-FR-HenriNeural (homme adulte, grave), fr-FR-RemyMultilingualNeural (homme jeune),
fr-FR-DeniseNeural (femme adulte), fr-FR-VivienneMultilingualNeural (femme jeune),
fr-FR-EloiseNeural (enfant/fille), fr-BE-GerardNeural (homme, accent belge),
fr-BE-CharlineNeural (femme, accent belge), fr-CA-AntoineNeural (homme, accent québécois),
fr-CA-SylvieNeural (femme, accent québécois), fr-CH-FabriceNeural (homme, suisse),
fr-CH-ArianeNeural (femme, suisse)"""


# --------------------------------------------------------------------------- #
# fal.ai (file d'attente HTTP)
# --------------------------------------------------------------------------- #
def fal(cfg, modele, entree, attente_max=900):
    entetes = {"Authorization": f"Key {cle(cfg, 'FAL_KEY')}", "Content-Type": "application/json"}
    r = requests.post(f"https://queue.fal.run/{modele}", headers=entetes, json=entree, timeout=60)
    if r.status_code >= 400:
        sys.exit(f"[fal.ai] {modele} : {r.status_code} {r.text[:400]}")
    soumis = r.json()
    return {"status_url": soumis["status_url"], "response_url": soumis["response_url"],
            "entetes": entetes, "modele": modele, "fin": time.time() + attente_max}


def fal_resultat(tache):
    """Attend la fin d'une tâche fal et renvoie sa sortie."""
    while True:
        st = requests.get(tache["status_url"], headers=tache["entetes"], timeout=30).json()
        if st.get("status") == "COMPLETED":
            if st.get("error"):
                raise RuntimeError(f"{tache['modele']} : {st.get('error')}")
            r = requests.get(tache["response_url"], headers=tache["entetes"], timeout=60)
            if r.status_code >= 400:
                raise RuntimeError(f"{tache['modele']} : {r.status_code} {r.text[:300]}")
            return r.json()
        if time.time() > tache["fin"]:
            raise TimeoutError(f"{tache['modele']} trop long")
        time.sleep(5)


def data_uri(chemin):
    return "data:image/png;base64," + base64.b64encode(Path(chemin).read_bytes()).decode()


def telecharger(url, dest):
    with requests.get(url, stream=True, timeout=180) as r:
        r.raise_for_status()
        with open(dest, "wb") as f:
            for b in r.iter_content(1 << 16):
                f.write(b)
    return dest


# --------------------------------------------------------------------------- #
# 1. Écriture (Claude)
# --------------------------------------------------------------------------- #
SCHEMA_SERIE = {
    "type": "object",
    "properties": {
        "titre_serie": {"type": "string"},
        "pitch": {"type": "string"},
        "style_visuel": {"type": "string"},
        "personnages": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "nom": {"type": "string"},
                "role": {"type": "string"},
                "apparence_en": {"type": "string"},
                "voix": {"type": "string"},
                "pitch": {"type": "string"},
            },
            "required": ["nom", "role", "apparence_en", "voix", "pitch"],
            "additionalProperties": False}},
        "arc_episodes": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["titre_serie", "pitch", "style_visuel", "personnages", "arc_episodes"],
    "additionalProperties": False,
}

SCHEMA_EPISODE = {
    "type": "object",
    "properties": {
        "titre": {"type": "string"},
        "hook": {"type": "string"},
        "scenes": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "personnages": {"type": "array", "items": {"type": "string"}},
                "image_en": {"type": "string"},
                "mouvement_en": {"type": "string"},
                "repliques": {"type": "array", "items": {
                    "type": "object",
                    "properties": {"qui": {"type": "string"}, "texte": {"type": "string"}},
                    "required": ["qui", "texte"], "additionalProperties": False}},
            },
            "required": ["personnages", "image_en", "mouvement_en", "repliques"],
            "additionalProperties": False}},
        "description": {"type": "string"},
        "resume": {"type": "string"},
    },
    "required": ["titre", "hook", "scenes", "description", "resume"],
    "additionalProperties": False,
}

CONSIGNE_SERIE = """Tu crées une mini-série virale de {nb} épisodes pour Reels/TikTok, en français,
au format "AI fruit drama" : des fruits/objets anthropomorphes en animation 3D style Pixar,
avec un vrai visage expressif, des bras, des jambes.

Idée de départ : {idee}

Il faut une histoire TRÈS captivante : injustice et humiliation au début, émotions fortes,
méchants qu'on adore détester, rebondissements, montée vers la revanche, et un cliffhanger
à la fin de chaque épisode. Public francophone, 15-35 ans. Pas de violence graphique.

Donne :
- titre_serie (court, accrocheur)
- pitch (2 phrases)
- style_visuel : une phrase EN ANGLAIS décrivant le style commun à toutes les images
- personnages (3 à 5) : nom français, rôle, apparence_en (description visuelle EN ANGLAIS
  très précise et stable : fruit, couleur, yeux, vêtements/accessoires distinctifs),
  voix (choisie dans : {voix}) — chaque personnage une voix différente, et pas fr-FR-HenriNeural
  (réservée au narrateur), pitch (ex "+0Hz", "+15Hz" pour une voix plus aiguë, "-10Hz" plus grave)
- arc_episodes : {nb} lignes, une par épisode, qui racontent toute la série"""

CONSIGNE_EPISODE = """Série : {titre} — {pitch}
Personnages : {persos}
Arc prévu : {arc}
Résumé de ce qui s'est passé jusqu'ici : {resume}

Écris l'ÉPISODE {n}/{total} : « {ligne_arc} »

Règles :
- {nb_scenes} scènes, environ 50 secondes au total.
- Chaque scène : 1 à 3 répliques, 25 mots MAXIMUM au total par scène. "qui" = nom exact d'un
  personnage, ou "Narrateur". Dialogues vivants, oraux, émotion forte, phrases courtes.
- Scène 1 : accroche immédiate (on doit comprendre l'enjeu en 3 secondes).
  {rappel}
- Dernière scène : cliffhanger qui donne envie de voir l'épisode suivant
  (sauf si c'est le dernier épisode : fin satisfaisante avec la revanche).
- "personnages" : noms des personnages VISIBLES dans la scène (0 à 3).
- "image_en" : description EN ANGLAIS de l'image de la scène (lieu, action, expressions,
  cadrage cinématographique vertical). Pas de texte écrit dans l'image.
- "mouvement_en" : EN ANGLAIS, le mouvement à animer (ex : "the apple slowly lowers its head
  and a tear rolls down, camera pushes in").
- "hook" : 3 à 7 mots en majuscules pour le haut de l'écran.
- "description" : 1 phrase + "Épisode {n}/{total}" + 5 hashtags.
- "resume" : résumé de TOUTE l'histoire jusqu'à la fin de cet épisode (5 phrases max)."""


def llm_json(cfg, prompt, schema):
    for essai in range(3):
        brut = appel_llm(cfg, prompt, schema=schema)
        try:
            return lire_json(brut)
        except Exception as e:
            print(f"  réponse IA illisible ({e}), essai {essai + 1}/3")
    sys.exit("L'IA n'a pas renvoyé un JSON valide.")


def creer_serie(cfg):
    d = cfg.get("drama", {})
    nb = d.get("nb_episodes", 7)
    print("① Création de la série…")
    serie = llm_json(cfg, CONSIGNE_SERIE.format(
        nb=nb, idee=d.get("idee", "une pomme née sans privilège dont tout le monde se moque, "
                                  "qui finit par prendre sa revanche"),
        voix=VOIX_DISPO), SCHEMA_SERIE)
    serie.update(episode=0, nb_episodes=nb, resume="(début de la série)",
                 creee_le=dt.date.today().isoformat())
    print(f"   « {serie['titre_serie']} » : {', '.join(p['nom'] for p in serie['personnages'])}")

    print("   Création des personnages (images de référence)…")
    DOSSIER_PERSOS.mkdir(exist_ok=True)
    taches = []
    for p in serie["personnages"]:
        prompt = (f"{serie['style_visuel']}. Character reference sheet: {p['apparence_en']}. "
                  "Full body, front view, neutral expression, standing, plain light grey "
                  "background, no text.")
        taches.append((p, fal(cfg, "fal-ai/nano-banana", {"prompt": prompt, "aspect_ratio": "1:1",
                                                         "output_format": "png"})))
    for p, t in taches:
        out = fal_resultat(t)
        dest = DOSSIER_PERSOS / f"{slug(p['nom'], 30)}.png"
        telecharger(out["images"][0]["url"], dest)
        p["image"] = str(dest.relative_to(ICI))
        print(f"   ✓ {p['nom']}")
    return serie


def ecrire_episode(cfg, serie, nb_scenes=None):
    n = serie["episode"] + 1
    persos = "; ".join(f"{p['nom']} ({p['role']})" for p in serie["personnages"])
    rappel = ("Commence par un rappel ultra-rapide de l'épisode précédent dans la première réplique."
              if n > 1 else "")
    return llm_json(cfg, CONSIGNE_EPISODE.format(
        titre=serie["titre_serie"], pitch=serie["pitch"], persos=persos,
        arc="\n".join(f"{i+1}. {l}" for i, l in enumerate(serie["arc_episodes"])),
        resume=serie["resume"], n=n, total=serie["nb_episodes"],
        ligne_arc=serie["arc_episodes"][min(n, len(serie["arc_episodes"])) - 1],
        nb_scenes=nb_scenes or cfg.get("drama", {}).get("nb_scenes", 8), rappel=rappel), SCHEMA_EPISODE)


# --------------------------------------------------------------------------- #
# 2. Voix : une piste audio + timings de mots par scène
# --------------------------------------------------------------------------- #
def voix_scene(serie, scene, dossier, i):
    par_nom = {p["nom"].lower(): p for p in serie["personnages"]}
    morceaux, mots, t = [], [], 0.15
    for k, rep in enumerate(scene["repliques"]):
        p = par_nom.get(rep["qui"].strip().lower())
        voix, pitch = (p["voix"], p.get("pitch", "+0Hz")) if p else ("fr-FR-HenriNeural", "+0Hz")
        mp3 = dossier / f"s{i:02d}_{k}.mp3"
        m = montage.synthese_voix(rep["texte"], voix, "+5%", mp3, pitch=pitch)
        m = montage.recoller_ponctuation(m, rep["texte"])
        mots += [(w, t + a, t + b) for w, a, b in m]
        morceaux.append((mp3, t))
        t += duree(mp3) + 0.25
    wav = dossier / f"s{i:02d}.wav"
    if morceaux:
        entrees, filtres = [], []
        for j, (mp3, debut) in enumerate(morceaux):
            entrees += ["-i", str(mp3)]
            filtres.append(f"[{j}:a]adelay={int(debut * 1000)}:all=1[a{j}]")
        mix = "".join(f"[a{j}]" for j in range(len(morceaux)))
        run(["ffmpeg", "-y", *entrees, "-filter_complex",
             ";".join(filtres) + f";{mix}amix=inputs={len(morceaux)}:normalize=0,apad",
             "-t", f"{t:.3f}", "-ar", "44100", "-ac", "2", str(wav)])
    else:
        run(["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo", "-t", "3", str(wav)])
        t = 3.0
    return wav, mots, t


# --------------------------------------------------------------------------- #
# 3. Images et vidéos des scènes (fal.ai)
# --------------------------------------------------------------------------- #
def lancer_images(cfg, serie, scenes):
    par_nom = {p["nom"].lower(): p for p in serie["personnages"]}
    taches = []
    for sc in scenes:
        refs = [par_nom[n.lower()] for n in sc["personnages"] if n.lower() in par_nom][:3]
        prompt = f"{serie['style_visuel']}. {sc['image_en']}. Vertical 9:16 cinematic frame, no text."
        if refs:
            prompt = ("Keep each character EXACTLY as in the reference images (same fruit, colors, "
                      "face, outfit). Characters: " +
                      "; ".join(f"{p['nom']} = {p['apparence_en']}" for p in refs) + ". " + prompt)
            taches.append(fal(cfg, "fal-ai/nano-banana/edit", {
                "prompt": prompt, "image_urls": [data_uri(ICI / p["image"]) for p in refs],
                "aspect_ratio": "9:16", "output_format": "png"}))
        else:
            taches.append(fal(cfg, "fal-ai/nano-banana", {
                "prompt": prompt, "aspect_ratio": "9:16", "output_format": "png"}))
    return [fal_resultat(t)["images"][0]["url"] for t in taches]


def lancer_videos(cfg, scenes, images, durees_audio):
    modele = cfg.get("drama", {}).get("modele_video", "fal-ai/kling-video/v2.5-turbo/pro/image-to-video")
    # Budget : seules les N scènes aux dialogues les plus longs ont droit à un clip de 10 s
    max_longs = cfg.get("drama", {}).get("max_scenes_10s", 2)
    longues = set(sorted((i for i, d in enumerate(durees_audio) if d > 5.6),
                         key=lambda i: -durees_audio[i])[:max_longs])
    taches = []
    for i, (sc, img, d) in enumerate(zip(scenes, images, durees_audio)):
        taches.append(fal(cfg, modele, {
            "prompt": sc["mouvement_en"] + ". Expressive facial animation, smooth cinematic motion.",
            "image_url": img, "duration": "10" if i in longues else "5",
            "negative_prompt": "blur, distort, low quality, text, watermark, extra limbs"}))
    return [fal_resultat(t)["video"]["url"] for t in taches]


# --------------------------------------------------------------------------- #
# 4. Montage
# --------------------------------------------------------------------------- #
def plan_scene(video, wav, d, sortie):
    """Vidéo recadrée 1080x1920, calée sur la durée de la voix (image figée si besoin)."""
    vf = (f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps={FPS},"
          f"setsar=1,format=yuv420p,tpad=stop_mode=clone:stop_duration=30")
    run(["ffmpeg", "-y", "-i", str(video), "-i", str(wav), "-filter_complex",
         f"[0:v]{vf}[v]", "-map", "[v]", "-map", "1:a", "-t", f"{d:.3f}",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
         "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2", str(sortie)])


def monter_episode(cfg, ep, plans, mots, d_totale, dossier):
    tmp = Path(tempfile.mkdtemp(prefix="ep_"))
    try:
        concat = tmp / "c.txt"
        concat.write_text("".join(f"file '{Path(p).resolve().as_posix()}'\n" for p in plans))
        brut = tmp / "brut.mp4"
        run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat), "-c", "copy", str(brut)])
        m = cfg.get("montage", {})
        ass = tmp / "st.ass"
        montage.ecrire_ass(mots, ep["hook"], d_totale, m.get("police", "Montserrat"),
                           m.get("couleur", "#FFE600"), ass)
        sub = f"ass='{montage.chemin_filtre(ass)}':fontsdir='{montage.chemin_filtre(ICI / 'fonts')}'"
        musique = m.get("musique")
        sortie = dossier / "reel.mp4"
        cmd = ["ffmpeg", "-y", "-i", str(brut)]
        if musique:
            cmd += ["-stream_loop", "-1", "-i", str(ICI / musique)]
            fc = (f"[0:v]{sub}[v];[1:a]volume={m.get('volume_musique', 0.10)}[mu];"
                  f"[0:a][mu]amix=inputs=2:duration=first:normalize=0[a]")
        else:
            fc = f"[0:v]{sub}[v];[0:a]anull[a]"
        run(cmd + ["-filter_complex", fc, "-map", "[v]", "-map", "[a]", "-t", f"{d_totale:.3f}",
                   "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
                   "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(sortie)])
        return sortie
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# --------------------------------------------------------------------------- #
def un_episode(cfg, publier, pilote=False):
    serie = json.loads(FICHIER_SERIE.read_text(encoding="utf-8")) if FICHIER_SERIE.exists() else None
    if serie and serie["episode"] >= serie["nb_episodes"]:
        if not cfg.get("drama", {}).get("nouvelle_serie_auto", False):
            print(f"Série « {serie['titre_serie']} » terminée ({serie['episode']} épisodes). "
                  "Supprime serie.json pour en lancer une nouvelle.")
            return
        serie = None
    if not serie:
        serie = creer_serie(cfg)
        FICHIER_SERIE.write_text(json.dumps(serie, ensure_ascii=False, indent=2), encoding="utf-8")

    n = serie["episode"] + 1
    print(f"② Écriture de l'épisode {n}/{serie['nb_episodes']}…")
    if pilote:
        publier = False
        print("   (PILOTE : 3 scènes seulement, rien n'est publié — environ 1,50 $)")
    ep = ecrire_episode(cfg, serie, nb_scenes=3 if pilote else None)
    print(f"   « {ep['titre']} » — {len(ep['scenes'])} scènes")
    dossier = ICI / "sorties" / f"{dt.datetime.now():%Y-%m-%d_%H%M}_ep{n:02d}_{slug(ep['titre'])}"
    dossier.mkdir(parents=True, exist_ok=True)
    (dossier / "episode.json").write_text(json.dumps(ep, ensure_ascii=False, indent=2), encoding="utf-8")

    print("③ Voix…")
    tmp = Path(tempfile.mkdtemp(prefix="voix_"))
    voix = [voix_scene(serie, sc, tmp, i) for i, sc in enumerate(ep["scenes"])]

    print("④ Images des scènes (fal.ai)…")
    images = lancer_images(cfg, serie, ep["scenes"])
    print("⑤ Animation des scènes (fal.ai)… (quelques minutes)")
    videos = lancer_videos(cfg, ep["scenes"], images, [v[2] for v in voix])

    print("⑥ Montage…")
    plans, mots, t = [], [], 0.0
    for i, (url, (wav, m, d_audio)) in enumerate(zip(videos, voix)):
        src = telecharger(url, tmp / f"k{i:02d}.mp4")
        d = max(d_audio + 0.2, 2.5)
        plan = tmp / f"plan{i:02d}.mp4"
        plan_scene(src, wav, d, plan)
        d = duree(plan)
        mots += [(w, t + a, t + b) for w, a, b in m]
        plans.append(plan)
        t += d
    video = monter_episode(cfg, ep, plans, mots, t, dossier)
    shutil.rmtree(tmp, ignore_errors=True)
    print(f"   ✅ {video} ({t:.0f} s)")

    description = ep["description"] + (f"\n\n{cfg['mention']}" if cfg.get("mention") else "")
    (dossier / "description.txt").write_text(description, encoding="utf-8")
    video_id = None
    if publier:
        print("⑦ Publication sur Facebook…")
        video_id = publier_reel(cfg, video, description)
        print(f"   ✅ Épisode publié (id {video_id})")
    else:
        print("⑦ Publication ignorée (--sans-publier)")

    if pilote:
        print("   (pilote : l'épisode n'est pas compté)")
        return
    if not publier:
        print(f"   Épisode {n} compté : s'il te plaît, publie la vidéo à la main ; "
              "sinon supprime serie.json et personnages/ pour recommencer.")
    serie["episode"] = n
    serie["resume"] = ep["resume"]
    serie.setdefault("episodes", []).append({"n": n, "titre": ep["titre"], "fb_video_id": video_id,
                                             "date": dt.datetime.now().isoformat(timespec="minutes")})
    FICHIER_SERIE.write_text(json.dumps(serie, ensure_ascii=False, indent=2), encoding="utf-8")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--config", default=str(ICI / "config.json"))
    p.add_argument("--sans-publier", action="store_true")
    p.add_argument("--pilote", action="store_true", help="3 scènes, sans publier (test pas cher)")
    a = p.parse_args()
    un_episode(charger_config(a.config), publier=not a.sans_publier, pilote=a.pilote)


if __name__ == "__main__":
    main()
