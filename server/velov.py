# -*- coding: utf-8 -*-
"""
velov.py — Projet C : disponibilité des stations Vélo'v

Étape 1 : carte des stations (route /location)
Étape 2 : au clic sur une station -> courbe d'historique (route /historique)
Étape 3 : choix d'une plage temporelle début/fin (paramètres debut & fin)

Modèle : corrigé TD4 (regularite-TER).
"""

import http.server
import socketserver
from urllib.parse import urlparse, parse_qs, unquote
import json
import os
import sqlite3

import datetime as dt
import matplotlib
matplotlib.use('Agg')                 # rendu sans interface graphique (côté serveur)
import matplotlib.pyplot as plt
import matplotlib.dates as pltd

# numéro du port TCP utilisé par le serveur
port_serveur = 8080

# chemins ABSOLUS calculés à partir de l'emplacement de ce script :
# -> l'application fonctionne quel que soit le "working directory" (PyCharm, terminal...)
base_dir = os.path.dirname(os.path.abspath(__file__))
BD_name = os.path.join(base_dir, "velov.db")
CLIENT_DIR = os.path.join(base_dir, "client")


class RequestHandler(http.server.SimpleHTTPRequestHandler):
  """"Classe dérivée pour traiter les requêtes entrantes du serveur"""

  # racine des documents statiques (chemin absolu)
  static_dir = CLIENT_DIR

  def __init__(self, *args, **kwargs):
    """Surcharge du constructeur pour imposer 'client' comme racine"""
    super().__init__(*args, directory=self.static_dir, **kwargs)

  def do_GET(self):
    """Traiter les requêtes GET (surcharge la méthode héritée)"""
    self.init_params()

    # /location : liste des stations et leurs coordonnées (étape 1)
    if self.path_info[0] == "location":
      self.send_location()

    # /historique/<idstation> : courbe d'historique d'une station (étapes 2 & 3)
    elif self.path_info[0] == "historique":
      self.send_historique()

    # sinon : fichiers statiques du dossier client
    else:
      super().do_GET()

  def send_location(self):
    """Réponse JSON : liste de toutes les stations Vélo'v et leurs coordonnées"""
    c = conn.cursor()
    c.execute("SELECT idstation, nom, lat, lon FROM 'velov-stations'")
    r = c.fetchall()
    data = [{'id': idstation, 'name': nom, 'lat': lat, 'lon': lon}
            for (idstation, nom, lat, lon) in r]
    body = json.dumps(data)
    self.send(body, [('Content-Type', 'application/json')])

  def send_historique(self):
    """Réponse JSON donnant le titre et l'URL de la courbe d'historique
       des disponibilités d'une station, sur une plage de dates optionnelle."""

    c = conn.cursor()

    # 1) Récupération et validation de l'identifiant de station
    if len(self.path_info) <= 1 or self.path_info[1] == '':
      self.send_error(400, "Identifiant de station manquant")
      return
    try:
      idstation = int(self.path_info[1])
    except ValueError:
      self.send_error(400, "Identifiant de station invalide")
      return

    c.execute("SELECT nom FROM 'velov-stations' WHERE idstation=?", (idstation,))
    row = c.fetchone()
    if row is None:
      self.send_error(404, f"Station {idstation} inconnue")
      return
    nom_station = row[0]

    # 2) Récupération de la plage temporelle (point 3) : paramètres optionnels
    debut = self.parse_date(self.params.get('debut', [''])[0])
    fin   = self.parse_date(self.params.get('fin',   [''])[0])

    # 3) Gestion du cache : un fichier PNG par (station, début, fin)
    deb_txt = debut.strftime('%Y%m%d%H%M') if debut else 'min'
    fin_txt = fin.strftime('%Y%m%d%H%M')   if fin   else 'max'
    URL_graphique = f'/courbes/historique_{idstation}_{deb_txt}_{fin_txt}.png'
    fichier = os.path.join(self.static_dir, URL_graphique.lstrip('/'))

    if not os.path.exists(fichier):     # pas en cache -> on génère la courbe
      nb = self.creer_graphique(idstation, nom_station, debut, fin, fichier)
      if nb == 0:                       # aucune donnée dans la plage demandée
        self.send_error(404, "Aucune donnée pour cette station sur cette plage")
        return

    # 4) Réponse JSON (même format que /ponctualite du TD4)
    body = json.dumps({'title': f"Station {nom_station} (n°{idstation})",
                       'img': URL_graphique})
    self.send(body, [('Content-Type', 'application/json')])

  def creer_graphique(self, idstation, nom_station, debut, fin, nom_fichier):
    """Génère la courbe vélos/bornettes disponibles et l'enregistre (cache).
       Retourne le nombre de points tracés (0 si aucune donnée)."""

    c = conn.cursor()
    c.execute("SELECT horodate, bikes, stands FROM 'velov-histo' "
              "WHERE number=? ORDER BY horodate", (idstation,))
    r = c.fetchall()

    # Construction des séries temporelles, avec filtrage sur la plage [debut, fin]
    x, y_velos, y_bornettes = [], [], []
    for (horodate, bikes, stands) in r:
      if horodate is None:
        continue
      t = dt.datetime.fromisoformat(horodate).replace(tzinfo=None)  # ISO 8601 -> datetime
      if debut and t < debut:
        continue
      if fin and t > fin:
        continue
      x.append(t)
      y_velos.append(bikes)
      y_bornettes.append(stands)

    if len(x) == 0:
      return 0

    # Tracé
    plt.figure(figsize=(12, 6))
    plt.grid(which='major', color='#cccccc', linestyle='-')
    ax = plt.subplot(111)
    ax.xaxis.set_major_locator(pltd.AutoDateLocator())
    ax.xaxis.set_major_formatter(pltd.DateFormatter('%d/%m %Hh'))

    plt.plot(x, y_velos,     linewidth=1.2, color='green',     label='Vélos disponibles')
    plt.plot(x, y_bornettes, linewidth=1.2, color='royalblue', label='Bornettes libres')

    plt.legend(loc='upper right')
    plt.title(f"Disponibilités — {nom_station} (n°{idstation})", fontsize=14)
    plt.ylabel("Nombre")
    plt.xlabel("Date et heure")
    plt.gcf().autofmt_xdate()           # rotation automatique des dates

    # Enregistrement dans le cache (création du dossier courbes/ si besoin)
    os.makedirs(os.path.dirname(nom_fichier), exist_ok=True)
    plt.savefig(nom_fichier)
    plt.close()
    return len(x)

  @staticmethod
  def parse_date(s):
    """Convertit une chaîne 'datetime-local' (ex: 2025-11-19T08:00) en datetime.
       Retourne None si la chaîne est vide ou invalide."""
    if not s:
      return None
    try:
      return dt.datetime.fromisoformat(s)
    except ValueError:
      return None

  def send(self, body, headers=[]):
    """Envoyer la réponse au client avec le corps et les en-têtes fournis"""
    encoded = bytes(body, 'UTF-8')
    self.send_response(200)
    [self.send_header(*t) for t in headers]
    self.send_header('Content-Length', int(len(encoded)))
    self.end_headers()
    self.wfile.write(encoded)

  def init_params(self):
    """Analyse la requête pour initialiser nos paramètres (inchangé / TD3-TD4)"""
    info = urlparse(self.path)
    self.path_info = [unquote(v) for v in info.path.split('/')[1:]]
    self.query_string = info.query
    self.params = parse_qs(info.query)

    length = self.headers.get('Content-Length')
    ctype = self.headers.get('Content-Type')
    if length:
      self.body = str(self.rfile.read(int(length)), 'utf-8')
      if ctype == 'application/x-www-form-urlencoded':
        self.params = parse_qs(self.body)
      elif ctype == 'application/json':
        self.params = json.loads(self.body)
    else:
      self.body = ''

    print('info_path =', self.path_info)
    print('params    =', self.params)


# Programme principal
if __name__ == '__main__':
    if not os.path.exists(BD_name):
        raise FileNotFoundError(f"BD {BD_name} non trouvée !")
    conn = sqlite3.connect(BD_name, check_same_thread=False)

    httpd = socketserver.TCPServer(("", port_serveur), RequestHandler)
    print("Serveur lancé sur le port :", port_serveur)
    httpd.serve_forever()
