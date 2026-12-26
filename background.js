const API = "http://127.0.0.1:5000/api";
const mesures = new Map();   // id -> { octets, t, debit }
let instance = null;         // change quand Python redémarre
let file = Promise.resolve(); // garantit l'ordre des envois

function debit(d) {
  if (d.state !== "in_progress" || d.paused) { mesures.delete(d.id); return 0; }
  const t = Date.now(), m = mesures.get(d.id);
  if (!m) { mesures.set(d.id, { octets: d.bytesReceived, t, debit: 0 }); return 0; }
  const dt = (t - m.t) / 1000;
  if (dt >= 0.5) {
    m.debit = Math.max(0, Math.round((d.bytesReceived - m.octets) / dt));
    m.octets = d.bytesReceived;
    m.t = t;
  }
  return m.debit;
}

function formater(d) {
  const statut = d.state === "complete" ? "termine"
    : d.state === "interrupted" ? "erreur"
    : d.paused ? "pause" : "en_cours";
  const url = d.finalUrl || d.url;
  const nom = (d.filename || url.split("?")[0]).split(/[\\/]/).pop();
  return {
    id: d.id,
    nom: nom.slice(0, 200) || "(sans nom)",
    chemin: d.filename,
    url: url.slice(0, 500),
    taille_totale: d.totalBytes,
    taille_recue: d.bytesReceived,
    progression: statut === "termine" ? 100
      : d.totalBytes > 0 ? Math.round(d.bytesReceived / d.totalBytes * 1000) / 10 : 0,
    debit: debit(d),
    statut,
    mime: d.mime,
    date_debut: d.startTime
  };
}

async function requete(chemin, options = {}) {
  const r = await fetch(API + chemin, { ...options, signal: AbortSignal.timeout(3000) });
  if (!r.ok) throw new Error(r.status);
  return r.json();
}

function envoyer(corps) {
  file = file.then(() => requete("/download", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(corps)
  })).catch(() => {}); // Python éteint : on réessaiera
  return file;
}

async function envoyerRecherche(filtre) {
  const liste = await chrome.downloads.search(filtre);
  if (liste.length) await envoyer(liste.map(formater));
}

async function executer({ id, action }) {
  try {
    if (action === "pause") await chrome.downloads.pause(id);
    else if (action === "reprendre") await chrome.downloads.resume(id);
    else if (action === "annuler") await chrome.downloads.cancel(id);
    else if (action === "ouvrir_dossier") chrome.downloads.show(id);
    else if (action === "supprimer") {
      const [d] = await chrome.downloads.search({ id });
      if (d && d.state === "in_progress") await chrome.downloads.cancel(id);
      await chrome.downloads.erase({ id }); // le fichier reste sur le disque
    }
    // "ouvrir_fichier" est exécuté par Python : Chrome exige un clic dans
    // l'extension pour chrome.downloads.open.
  } catch (e) {
    console.warn(action, id, e.message);
  }
}

chrome.downloads.onCreated.addListener(d => envoyer(formater(d)));
chrome.downloads.onChanged.addListener(c => envoyerRecherche({ id: c.id }));
chrome.downloads.onErased.addListener(id => envoyer({ id, efface: true }));
chrome.runtime.onStartup.addListener(() => {});   // réveille le worker
chrome.runtime.onInstalled.addListener(() => {});

async function boucle() {
  try {
    // Cet appel à l'API Chrome maintient aussi le service worker actif.
    await envoyerRecherche({ state: "in_progress" });
    const rep = await requete("/commands");
    if (rep.instance !== instance) {
      // Premier contact ou redémarrage de Python : tout l'historique
      await envoyerRecherche({ limit: 0 });
      instance = rep.instance;
    }
    for (const c of rep.commandes) await executer(c);
  } catch (e) {
    // serveur injoignable
  } finally {
    setTimeout(boucle, 1000);
  }
}
boucle();
