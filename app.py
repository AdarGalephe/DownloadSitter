"""DownloadSitter : tableau de bord des téléchargements Chrome."""
import logging
import os
import socket
import threading
import uuid
from datetime import datetime

from flask import Flask, abort, jsonify, render_template_string, request
from plyer import notification

app = Flask(__name__)
verrou = threading.Lock()
telechargements, selection, retires, commandes = {}, set(), set(), []
INSTANCE = uuid.uuid4().hex
ACTIONS = {"pause", "reprendre", "annuler", "supprimer", "ouvrir_dossier", "ouvrir_fichier"}
EXECUTABLES = {".exe", ".msi", ".bat", ".cmd", ".com", ".scr", ".ps1", ".vbs",
               ".js", ".jse", ".wsf", ".hta", ".jar", ".lnk", ".reg", ".msix"}


def ip_locale():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("8.8.8.8", 80))  # aucun paquet n'est envoyé
            return s.getsockname()[0]
        except OSError:
            return "127.0.0.1"


IP = ip_locale()


def depuis_ce_pc():
    return request.remote_addr in ("127.0.0.1", IP)


def notifier(nom):
    try:
        notification.notify(title="Téléchargement terminé", message=nom[:250],
                            app_name="DownloadSitter", timeout=8)
    except Exception as e:
        print("Notification impossible :", e)


@app.post("/api/download")
def recevoir():
    # Seule l'extension, sur ce PC, peut envoyer des données
    if request.remote_addr != "127.0.0.1" or not request.is_json:
        abort(403)
    data = request.get_json()
    with verrou:
        for d in data if isinstance(data, list) else [data]:
            i = int(d["id"])
            if d.get("efface"):
                telechargements.pop(i, None)
                selection.discard(i)
                continue
            if i in retires:
                continue
            avant = telechargements.get(i, {}).get("statut")
            d["maj"] = datetime.now().strftime("%H:%M:%S")
            telechargements[i] = d
            if avant == "en_cours" and d["statut"] == "termine":
                if not selection or i in selection:
                    threading.Thread(target=notifier, args=(d["nom"],), daemon=True).start()
    return jsonify(ok=True)


@app.get("/api/list")
def lister():
    with verrou:
        liste = [{**d, "selectionne": i in selection} for i, d in telechargements.items()]
    liste.sort(key=lambda d: d.get("date_debut", ""), reverse=True)
    return jsonify(liste)


def verifier_page():
    # Empêche un autre site web de déclencher des ordres à votre insu
    if request.headers.get("X-DownloadSitter") != "1":
        abort(403)


@app.post("/api/select/<int:i>")
def selectionner(i):
    verifier_page()
    with verrou:
        if i not in telechargements:
            abort(404)
        selection.symmetric_difference_update({i})
        return jsonify(selectionne=i in selection)


@app.post("/api/action/<int:i>/<action>")
def agir(i, action):
    verifier_page()
    if action not in ACTIONS:
        abort(400)
    with verrou:
        d = telechargements.get(i)
        if not d:
            abort(404)
        if action != "ouvrir_fichier":
            commandes.append({"id": i, "action": action})
            if action == "supprimer":
                retires.add(i)
                selection.discard(i)
                del telechargements[i]
            return jsonify(ok=True)
    chemin = d.get("chemin", "")
    if d["statut"] != "termine" or not os.path.isfile(chemin):
        return jsonify(erreur="Fichier introuvable."), 404
    if not depuis_ce_pc() and os.path.splitext(chemin)[1].lower() in EXECUTABLES:
        return jsonify(erreur="Un programme ne peut être lancé que depuis le PC."), 403
    if not hasattr(os, "startfile"):
        return jsonify(erreur="Ouverture disponible sous Windows uniquement."), 501
    os.startfile(chemin)
    return jsonify(ok=True)


@app.get("/api/commands")
def lire_commandes():
    if request.remote_addr != "127.0.0.1":
        abort(403)
    with verrou:
        en_attente = commandes.copy()
        commandes.clear()
    return jsonify(instance=INSTANCE, commandes=en_attente)


PAGE = """<!doctype html>
<html lang="fr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>DownloadSitter</title>
<style>
:root{color-scheme:dark;--fond:#101823;--carte:#19253a;--texte:#e8eef7;--doux:#93a4bd;--vert:#3ecf78;--jaune:#f5c542}
*{box-sizing:border-box}
body{margin:0 auto;max-width:760px;padding:20px;background:var(--fond);color:var(--texte);font:16px/1.5 "Segoe UI",system-ui,sans-serif}
h1{margin:0;font-size:2rem}
#etat,.doux{color:var(--doux);font-size:.9rem}
article{background:var(--carte);border:2px solid transparent;border-radius:10px;padding:14px 16px;margin-top:14px}
article.suivi{border-color:var(--jaune)}
.nom{font-weight:600;overflow-wrap:anywhere}
.url{font-size:.75rem;overflow-wrap:anywhere}
progress{width:100%;height:12px;appearance:none;border:0;background:#0b111b;border-radius:6px;overflow:hidden}
progress::-webkit-progress-bar{background:#0b111b}
progress::-webkit-progress-value{background:var(--vert)}
progress::-moz-progress-bar{background:var(--vert)}
button{font:inherit;color:var(--texte);background:#2b3b58;border:0;border-radius:6px;padding:7px 14px;margin:8px 8px 0 0;cursor:pointer}
button:hover{background:#3a4e73}
</style>
</head>
<body>
<h1>DownloadSitter</h1>
<div id="etat">Connexion…</div>
<main id="liste"></main>
<script>
const liste = document.getElementById("liste"), etat = document.getElementById("etat");
const cartes = new Map();
const STATUTS = {en_cours:"En cours", pause:"En pause", termine:"Terminé", erreur:"Erreur ou annulé"};
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => "&#" + c.charCodeAt(0) + ";");
function taille(n){
  if(!(n >= 0)) return "?";
  const u = ["o","Ko","Mo","Go"]; let i = 0;
  while(n >= 1024 && i < 3){ n /= 1024; i++; }
  return n.toLocaleString("fr-FR",{maximumFractionDigits:i?1:0}) + " " + u[i];
}
// Ne réécrit que ce qui change, pour que les boutons restent cliquables
function poser(el, html){ if(el._html !== html){ el.innerHTML = el._html = html; } }
const bouton = (a, t) => `<button data-action="${a}">${t}</button>`;
async function envoyer(url){
  try{
    const r = await fetch(url, {method:"POST", headers:{"X-DownloadSitter":"1"}});
    if(!r.ok) alert((await r.json().catch(() => ({}))).erreur || "Action refusée.");
  }catch(e){ alert("Serveur injoignable."); }
  rafraichir();
}
function creer(id){
  const c = document.createElement("article");
  c.innerHTML = '<label><input type="checkbox"> ⭐ Surveiller</label><div></div><div></div>';
  c.querySelector("input").onchange = () => envoyer(`/api/select/${id}`);
  c.onclick = e => {
    const a = e.target.dataset.action;
    if(!a) return;
    if(a === "supprimer" && c.dataset.actif && !confirm("Ce téléchargement sera annulé. Continuer ?")) return;
    envoyer(`/api/action/${id}/${a}`);
  };
  cartes.set(id, c);
  return c;
}
function afficher(d, position){
  const c = cartes.get(d.id) || creer(d.id);
  const [, info, actions] = c.children;
  const actif = d.statut === "en_cours" || d.statut === "pause";
  c.className = d.selectionne ? "suivi" : "";
  c.dataset.actif = actif ? "1" : "";
  c.querySelector("input").checked = d.selectionne;
  poser(info, `<div class="nom">${esc(d.nom)}</div>
    <div>${STATUTS[d.statut]}, ${d.progression} %</div>
    <progress max="100" value="${+d.progression}"></progress>
    <div class="doux">${taille(d.taille_recue)} / ${d.taille_totale > 0 ? taille(d.taille_totale) : "?"},
    ${taille(d.debit)}/s, mis à jour à ${esc(d.maj)}</div>
    <div class="doux url">${esc(d.url)}</div>`);
  poser(actions,
    (d.statut === "en_cours" ? bouton("pause","Pause") : "") +
    (d.statut === "pause" ? bouton("reprendre","Reprendre") : "") +
    (actif ? bouton("annuler","Annuler") : "") +
    (d.statut === "termine" ? bouton("ouvrir_fichier","Ouvrir le fichier") + bouton("ouvrir_dossier","Voir dans le dossier") : "") +
    bouton("supprimer","Retirer de la liste"));
  if(liste.children[position] !== c) liste.insertBefore(c, liste.children[position] || null);
}
async function rafraichir(){
  try{
    const data = await (await fetch("/api/list")).json();
    const ids = new Set(data.map(d => d.id));
    for(const [id, c] of cartes) if(!ids.has(id)){ c.remove(); cartes.delete(id); }
    data.forEach(afficher);
    etat.textContent = data.length ? data.length + " téléchargement(s)"
      : "Aucun téléchargement. Vérifiez que l'extension est chargée, puis lancez-en un.";
  }catch(e){ etat.textContent = "Serveur injoignable. Relancez app.py."; }
}
async function boucle(){ await rafraichir(); setTimeout(boucle, 1000); }
boucle();
</script>
</body>
</html>"""


@app.get("/")
def accueil():
    return render_template_string(PAGE)


if __name__ == "__main__":
    logging.getLogger("werkzeug").setLevel(logging.ERROR)  # évite 2 lignes par seconde
    print("DownloadSitter est lancé")
    print("  Sur ce PC      : http://127.0.0.1:5000")
    print(f"  Réseau local   : http://{IP}:5000")
    app.run(host="0.0.0.0", port=5000, threaded=True)
