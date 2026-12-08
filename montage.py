#!/usr/bin/env python3
"""
montage.py - Montage automatique de reels verticaux (TikTok / Facebook / Instagram)

Entrée :
  - un fichier texte (le script de la voix off, avec une ligne "HOOK:" optionnelle)
  - un dossier d'images et/ou de vidéos
Sortie :
  - un MP4 1080x1920 avec voix off IA, sous-titres animés mot par mot,
    hook en haut de l'écran, zoom sur les images, musique de fond optionnelle.

Usage :
  python montage.py --texte histoire.txt --medias ./images --sortie reel.mp4
  python montage.py --texte histoires/ --medias ./images      (un reel par .txt)

Dépendances : ffmpeg dans le PATH, et  pip install edge-tts
"""

import argparse
import asyncio
import json
import random
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

W, H, FPS = 1080, 1920, 30
IMAGES = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
VIDEOS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}


# --------------------------------------------------------------------------- #
# Utilitaires
# --------------------------------------------------------------------------- #
def run(cmd):
    """Lance une commande ffmpeg et affiche l'erreur proprement si elle échoue."""
    res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if res.returncode != 0:
        sys.exit(f"\n[ERREUR ffmpeg]\n{' '.join(map(str, cmd))}\n\n{res.stderr[-2000:]}")
    return res


def duree(fichier):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "json", str(fichier)],
        stdout=subprocess.PIPE, text=True).stdout
    return float(json.loads(out)["format"]["duration"])


def lire_script(chemin):
    """Sépare la ligne HOOK: du reste du texte."""
    hook, lignes = None, []
    for ligne in Path(chemin).read_text(encoding="utf-8").splitlines():
        if ligne.strip().upper().startswith("HOOK:"):
            hook = ligne.split(":", 1)[1].strip()
        elif ligne.strip():
            lignes.append(ligne.strip())
    return hook, " ".join(lignes)


# --------------------------------------------------------------------------- #
# 1. Voix off + timing de chaque mot (edge-tts, gratuit)
# --------------------------------------------------------------------------- #
def synthese_voix(texte, voix, vitesse, sortie_mp3, pitch="+0Hz"):
    """Génère la voix off et renvoie [(mot, debut_s, fin_s), ...]."""
    import edge_tts

    async def _go():
        mots = []
        com = edge_tts.Communicate(texte, voix, rate=vitesse, pitch=pitch, boundary="WordBoundary")
        with open(sortie_mp3, "wb") as f:
            async for ch in com.stream():
                if ch["type"] == "audio":
                    f.write(ch["data"])
                elif ch["type"] == "WordBoundary":
                    debut = ch["offset"] / 1e7          # unités de 100 ns
                    fin = debut + ch["duration"] / 1e7
                    mots.append((ch["text"], debut, fin))
        return mots

    return asyncio.run(_go())


def recoller_ponctuation(mots, texte):
    """edge-tts renvoie les mots sans ponctuation : on la remet depuis le texte."""
    jetons = texte.split()
    res, j = [], 0
    for mot, d, f in mots:
        aff = mot
        for k in range(j, min(j + 4, len(jetons))):
            if re.sub(r"\W", "", jetons[k]).lower().startswith(re.sub(r"\W", "", mot).lower()[:3] or "§"):
                aff, j = jetons[k], k + 1
                break
        res.append((aff, d, f))
    return res


# --------------------------------------------------------------------------- #
# 2. Sous-titres animés (ASS) : 1 à 3 mots, mot courant surligné
# --------------------------------------------------------------------------- #
def ass_temps(t):
    t = max(t, 0)
    h, m = int(t // 3600), int(t % 3600 // 60)
    s, cs = int(t % 60), int(round((t - int(t)) * 100))
    if cs == 100:
        s, cs = s + 1, 0
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def ass_echap(txt):
    return txt.replace("\\", "").replace("{", "(").replace("}", ")")


def decouper_en_blocs(mots, max_mots=3, max_car=18):
    blocs, cur = [], []
    for m in mots:
        cur.append(m)
        long = sum(len(x[0]) for x in cur) + len(cur) - 1
        fin_phrase = m[0].rstrip("»\"'").endswith((".", "!", "?", ",", ":", ";", "…"))
        if len(cur) >= max_mots or long >= max_car or fin_phrase:
            blocs.append(cur)
            cur = []
    if cur:
        blocs.append(cur)
    return blocs


def ecrire_ass(mots, hook, duree_totale, police, couleur, chemin, duree_hook=3.0):
    # Couleurs ASS au format &HBBGGRR&
    r, g, b = couleur[1:3], couleur[3:5], couleur[5:7]
    surligne = f"&H00{b}{g}{r}&"
    entete = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Sous,{police},92,&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,7,3,2,70,70,560,1
Style: Hook,{police},74,&H00000000,&H00000000,&H00FFFFFF,&H00FFFFFF,-1,0,0,0,100,100,0,0,3,22,0,8,90,90,260,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lignes = []
    if hook:
        lignes.append(f"Dialogue: 1,{ass_temps(0)},{ass_temps(min(duree_hook, duree_totale))},Hook,,0,0,0,,"
                      f"{{\\fad(0,250)}}{ass_echap(hook.upper())}")

    blocs = decouper_en_blocs(mots)
    for ib, bloc in enumerate(blocs):
        fin_bloc = blocs[ib + 1][0][1] if ib + 1 < len(blocs) else duree_totale
        fin_bloc = min(fin_bloc, bloc[-1][2] + 0.6) if ib + 1 >= len(blocs) else fin_bloc
        for iw, (_, debut, _) in enumerate(bloc):
            fin = bloc[iw + 1][1] if iw + 1 < len(bloc) else fin_bloc
            if fin <= debut:
                continue
            morceaux = []
            for k, (txt, _, _) in enumerate(bloc):
                t = ass_echap(txt.upper())
                morceaux.append(f"{{\\c{surligne}}}{t}{{\\c&H00FFFFFF&}}" if k == iw else t)
            pop = "{\\fscx80\\fscy80\\t(0,90,\\fscx100\\fscy100)}" if iw == 0 else ""
            lignes.append(f"Dialogue: 0,{ass_temps(debut)},{ass_temps(fin)},Sous,,0,0,0,,{pop}{' '.join(morceaux)}")

    Path(chemin).write_text(entete + "\n".join(lignes) + "\n", encoding="utf-8")


# --------------------------------------------------------------------------- #
# 3. Visuels : chaque image/vidéo devient un plan de quelques secondes
# --------------------------------------------------------------------------- #
def lister_medias(dossier):
    fichiers = sorted(p for p in Path(dossier).iterdir()
                      if p.suffix.lower() in IMAGES | VIDEOS)
    if not fichiers:
        sys.exit(f"Aucune image/vidéo trouvée dans {dossier}")
    return fichiers


def plan_image(src, d, sortie, sens):
    n = max(int(d * FPS), 1)
    zoom = (f"'min(1+0.12*on/{n},1.12)'" if sens == 0
            else f"'max(1.12-0.12*on/{n},1.0)'")
    vf = (f"scale={W*2}:{H*2}:force_original_aspect_ratio=increase,crop={W*2}:{H*2},"
          f"zoompan=z={zoom}:d={n}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={W}x{H}:fps={FPS},"
          f"setsar=1,format=yuv420p")
    run(["ffmpeg", "-y", "-loop", "1", "-i", str(src), "-vf", vf, "-frames:v", str(n),
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-an", str(sortie)])


def plan_video(src, d, sortie):
    dv = duree(src)
    debut = random.uniform(0, max(dv - d, 0)) if dv > d else 0
    vf = (f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
          f"fps={FPS},setsar=1,format=yuv420p")
    run(["ffmpeg", "-y", "-stream_loop", "-1", "-ss", f"{debut:.2f}", "-i", str(src),
         "-t", f"{d:.3f}", "-vf", vf, "-c:v", "libx264", "-preset", "veryfast",
         "-crf", "20", "-an", str(sortie)])


def construire_visuel(medias, duree_totale, duree_plan, tmp):
    nb_plans = max(1, round(duree_totale / duree_plan))
    d = duree_totale / nb_plans
    liste = (medias * (nb_plans // len(medias) + 1))[:nb_plans]
    plans = []
    for i, src in enumerate(liste):
        out = tmp / f"plan_{i:03d}.mp4"
        print(f"  plan {i+1}/{nb_plans} : {src.name}")
        if src.suffix.lower() in IMAGES:
            plan_image(src, d, out, i % 2)
        else:
            plan_video(src, d, out)
        plans.append(out)
    concat = tmp / "concat.txt"
    concat.write_text("".join(f"file '{p.as_posix()}'\n" for p in plans), encoding="utf-8")
    visuel = tmp / "visuel.mp4"
    run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat), "-c", "copy", str(visuel)])
    return visuel


# --------------------------------------------------------------------------- #
# 4. Assemblage final
# --------------------------------------------------------------------------- #
def chemin_filtre(p):
    """Échappe un chemin pour les filtres ffmpeg (Windows compris)."""
    return Path(p).resolve().as_posix().replace(":", "\\:").replace("'", "\\'")


def assembler(visuel, voix, ass, musique, dossier_polices, sortie, vol_musique, d):
    sub = f"ass='{chemin_filtre(ass)}'"
    if dossier_polices:
        sub += f":fontsdir='{chemin_filtre(dossier_polices)}'"
    cmd = ["ffmpeg", "-y", "-i", str(visuel), "-i", str(voix)]
    if musique:
        cmd += ["-stream_loop", "-1", "-i", str(musique)]
        fc = (f"[0:v]{sub}[v];"
              f"[2:a]volume={vol_musique}[m];"
              f"[1:a]apad,atrim=0:{d:.3f}[vp];"
              f"[vp][m]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[a]")
    else:
        fc = f"[0:v]{sub}[v];[1:a]apad,atrim=0:{d:.3f}[a]"
    cmd += ["-filter_complex", fc, "-map", "[v]", "-map", "[a]",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-t", f"{d:.3f}", "-movflags", "+faststart", str(sortie)]
    run(cmd)


# --------------------------------------------------------------------------- #
def monter_reel(hook, texte, dossier_medias, sortie, voix="fr-FR-HenriNeural", vitesse="+8%",
                musique=None, volume_musique=0.10, police="Montserrat",
                dossier_polices="fonts", couleur="#FFE600", duree_plan=3.0):
    """Fait tout le montage. Utilisable depuis un autre script (auto_reel.py)."""
    if dossier_polices and not Path(dossier_polices).is_dir():
        dossier_polices = None
    tmp = Path(tempfile.mkdtemp(prefix="reel_"))
    try:
        print("  1/4 voix off…")
        fvoix = tmp / "voix.mp3"
        mots = recoller_ponctuation(synthese_voix(texte, voix, vitesse, fvoix), texte)
        d = duree(fvoix) + 0.4
        print(f"      {len(mots)} mots, {d:.1f} s")

        print("  2/4 sous-titres…")
        ass = tmp / "sous_titres.ass"
        ecrire_ass(mots, hook, d, police, couleur, ass)

        print("  3/4 visuels…")
        visuel = construire_visuel(lister_medias(dossier_medias), d, duree_plan, tmp)

        print("  4/4 assemblage…")
        assembler(visuel, fvoix, ass, musique, dossier_polices, sortie, volume_musique, d)
        print(f"✅ {sortie}")
        return Path(sortie)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def faire_un_reel(fichier_txt, args, sortie):
    hook, texte = lire_script(fichier_txt)
    if not texte:
        sys.exit(f"{fichier_txt} est vide")
    print(f"\n▶ {fichier_txt}")
    monter_reel(hook, texte, args.medias, sortie, voix=args.voix, vitesse=args.vitesse,
                musique=args.musique, volume_musique=args.volume_musique, police=args.police,
                dossier_polices=args.polices, couleur=args.couleur, duree_plan=args.duree_plan)


def main():
    p = argparse.ArgumentParser(description="Montage automatique de reels verticaux")
    p.add_argument("--texte", required=True, help="Fichier .txt, ou dossier de .txt (un reel par fichier)")
    p.add_argument("--medias", required=True, help="Dossier d'images/vidéos")
    p.add_argument("--sortie", default=None, help="MP4 de sortie (ou dossier si --texte est un dossier)")
    p.add_argument("--voix", default="fr-FR-HenriNeural",
                   help="Voix edge-tts (ex : fr-FR-HenriNeural, fr-FR-DeniseNeural, fr-FR-RemyMultilingualNeural)")
    p.add_argument("--vitesse", default="+8%", help="Débit de la voix, ex : +10%%")
    p.add_argument("--musique", default=None, help="MP3 de fond (optionnel)")
    p.add_argument("--volume-musique", type=float, default=0.10)
    p.add_argument("--police", default="Montserrat", help="Nom de la police des sous-titres")
    p.add_argument("--polices", default="fonts", help="Dossier contenant le .ttf de la police")
    p.add_argument("--couleur", default="#FFE600", help="Couleur du mot surligné")
    p.add_argument("--duree-plan", type=float, default=3.0, help="Durée moyenne d'un plan (s)")
    p.add_argument("--seed", type=int, default=None)
    args = p.parse_args()

    if shutil.which("ffmpeg") is None:
        sys.exit("ffmpeg introuvable : installe-le et ajoute-le au PATH.")
    random.seed(args.seed)

    src = Path(args.texte)
    if src.is_dir():
        dossier_sortie = Path(args.sortie or "reels")
        dossier_sortie.mkdir(parents=True, exist_ok=True)
        for f in sorted(src.glob("*.txt")):
            faire_un_reel(f, args, dossier_sortie / f"{f.stem}.mp4")
    else:
        faire_un_reel(src, args, Path(args.sortie or f"{src.stem}.mp4"))


if __name__ == "__main__":
    main()
