# -*- coding: utf-8 -*-

import http.server
import socketserver
from urllib.parse import urlparse, parse_qs, unquote
import json
import os
import sqlite3
import math
import hashlib

import datetime as dt
import matplotlib
matplotlib.use('Agg')                
import matplotlib.dates as pltd
import matplotlib.pyplot as plt
# numéro du port TCP 
port_serveur = 8080


base_travail = os.path.dirname(os.path.abspath(__file__))
BD_name = os.path.join(base_travail, "velov.db")
CLIENT_CHEMIN = os.path.join(base_travail, "client")

# Colonnes lues dans velov-histo 
COLONNES = "horodate, bikes, stands, electricalBikes, mechanicalBikes, capacity"

# Métriques disponibles : clé -> libellé affiché
METRIQUES = {
  'velos':       'Vélos disponibles',
  'bornettes':   'Bornettes libres',
  'electriques': 'Vélos électriques',
  'musculaires': 'Vélos musculaires',
  'remplissage': 'Taux de remplissage (%)',
}


COULEURS = {
  'velos': 'green', 'bornettes': 'royalblue', 'electriques': 'orange',
  'musculaires': 'purple', 'remplissage': 'crimson',
}


class RequestHandler(http.server.SimpleHTTPRequestHandler):
  

  direction = CLIENT_CHEMIN

  def __init__(self, *args, **kwargs):
    # surcharge du constructor pour imposer client comme répertoire racine
    super().__init__(*args, directory=self.direction, **kwargs)

  def do_GET(self):
    """Traiter les requêtes GET """
    self.init_params()

    if self.path_info[0] == "location":          # liste des stations 
      self.send_location()
    elif self.path_info[0] == "communes":        # liste des communes 
      self.send_communes()
    elif self.path_info[0] == "historique":      # 1 station, séries au choix 
      self.send_historique()
    elif self.path_info[0] == "comparaison":     # plusieurs stations superposées 
      self.send_comparaison()
    elif self.path_info[0] == "zone":            # moyenne d'une commune 
      self.send_zone()
    else:                                        # fichiers statiques du dossier client
      super().do_GET()

  # --- Routes "données" -------------------------------------------------------

  def send_location(self):
    c = conn.cursor()
    c.execute("SELECT idstation, nom, lat, lon, commune FROM 'velov-stations'")
    data = [{'id': i, 'name': nom, 'lat': lat, 'lon': lon, 'commune': com}
            for (i, nom, lat, lon, com) in c.fetchall()]
    self.send(json.dumps(data), [('Content-Type', 'application/json')])

  def send_communes(self):
    c = conn.cursor()
    c.execute("SELECT DISTINCT commune FROM 'velov-stations' "
              "WHERE commune IS NOT NULL AND commune != '' ORDER BY commune")
    self.send(json.dumps([r[0] for r in c.fetchall()]),
              [('Content-Type', 'application/json')])

  def send_historique(self):
    idstation = self.lire_id_station()
    if idstation is None:
      return
    c = conn.cursor()
    c.execute("SELECT nom FROM 'velov-stations' WHERE idstation=?", (idstation,))
    row = c.fetchone()
    if row is None:
      self.send_error(404, f"Station {idstation} inconnue")
      return
    nom_station = row[0]

    debut, fin, deb_raw, fin_raw = self.plage()

    
    demande = self.params.get('champs', ['velos,bornettes'])[0].split(',')
    cles = [k for k in demande if k in METRIQUES and k != 'remplissage']
    if not cles:
      cles = ['velos', 'bornettes']

    cle = f"hist|{idstation}|{deb_raw}|{fin_raw}|{','.join(sorted(cles))}"
    url, fichier = self.cache(cle)
    if not os.path.exists(fichier):
      x, series = self.lire_station(idstation, debut, fin, cles)
      if not x:
        self.send_error(404, "Aucune donnée pour cette station sur cette plage")
        return
      courbes = [{'x': x, 'y': series[k], 'label': METRIQUES[k], 'color': COULEURS[k]}
                 for k in cles]
      self.figure(courbes, f"Disponibilités — {nom_station} (n°{idstation})", "Nombre", fichier)

    self.send(json.dumps({'title': f"Station {nom_station} (n°{idstation})", 'img': url}),
              [('Content-Type', 'application/json')])

  def send_comparaison(self):
    ids = [int(s) for s in self.params.get('stations', [''])[0].split(',') if s.strip().isdigit()]
    if not ids:
      self.send_error(400, "Aucune station à comparer")
      return
    champ = self.metrique()
    debut, fin, deb_raw, fin_raw = self.plage()

    cle = f"comp|{'-'.join(map(str, sorted(set(ids))))}|{champ}|{deb_raw}|{fin_raw}"
    url, fichier = self.cache(cle)
    if not os.path.exists(fichier):
      c = conn.cursor()
      courbes = []
      for idstation in ids:
        c.execute("SELECT nom FROM 'velov-stations' WHERE idstation=?", (idstation,))
        row = c.fetchone()
        if row is None:
          continue
        x, series = self.lire_station(idstation, debut, fin, [champ])
        if x:
          courbes.append({'x': x, 'y': series[champ], 'label': f"{row[0]} (n°{idstation})"})
      if not courbes:
        self.send_error(404, "Aucune donnée pour les stations / la plage demandées")
        return
      self.figure(courbes, f"Comparaison — {METRIQUES[champ]}", METRIQUES[champ], fichier)

    self.send(json.dumps({'title': f"Comparaison de {len(ids)} stations — {METRIQUES[champ]}",
                          'img': url}), [('Content-Type', 'application/json')])

  def send_zone(self):
    
    commune = self.params.get('commune', [''])[0]
    if not commune:
      self.send_error(400, "Commune manquante")
      return
    c = conn.cursor()
    c.execute("SELECT COUNT(*) FROM 'velov-stations' WHERE commune=?", (commune,))
    nb = c.fetchone()[0]
    if nb == 0:
      self.send_error(404, f"Commune inconnue : {commune}")
      return
    champ = self.metrique()
    debut, fin, deb_raw, fin_raw = self.plage()

    cle = f"zone|{commune}|{champ}|{deb_raw}|{fin_raw}"
    url, fichier = self.cache(cle)
    if not os.path.exists(fichier):
      # toutes les valeurs des stations de la commune, regroupées par heure
      c.execute(f"SELECT {COLONNES} FROM 'velov-histo' WHERE number IN "
                f"(SELECT idstation FROM 'velov-stations' WHERE commune=?) ORDER BY horodate",
                (commune,))
      seaux = {}   # heure -> [somme, nombre]
      for (horodate, bikes, stands, elec, meca, capacity) in c.fetchall():
        if horodate is None:
          continue
        t = dt.datetime.fromisoformat(horodate).replace(tzinfo=None)
        if (debut and t < debut) or (fin and t > fin):
          continue
        v = self.valeur(champ, bikes, stands, elec, meca, capacity)
        if v is None or math.isnan(v):
          continue
        h = t.replace(minute=0, second=0, microsecond=0)
        s = seaux.setdefault(h, [0.0, 0])
        s[0] += v
        s[1] += 1
      if not seaux:
        self.send_error(404, "Aucune donnée pour cette zone / cette plage")
        return
      x = sorted(seaux)
      y = [seaux[h][0] / seaux[h][1] for h in x]
      self.figure([{'x': x, 'y': y, 'label': f"Moyenne ({nb} stations)", 'color': COULEURS[champ]}],
                  f"{commune} — moyenne : {METRIQUES[champ]}", METRIQUES[champ], fichier)

    self.send(json.dumps({'title': f"{commune} — moyenne {METRIQUES[champ]} ({nb} stations)",
                          'img': url}), [('Content-Type', 'application/json')])

  def lire_id_station(self):
    
    if len(self.path_info) <= 1 or self.path_info[1] == '':
      self.send_error(400, "Identifiant de station manquant")
      return None
    try:
      return int(self.path_info[1])
    except ValueError:
      self.send_error(400, "Identifiant de station invalide")
      return None

  def lire_station(self, idstation, debut, fin, cles):
    c = conn.cursor()
    c.execute(f"SELECT {COLONNES} FROM 'velov-histo' WHERE number=? ORDER BY horodate",
              (idstation,))
    x = []
    series = {k: [] for k in cles}
    for (horodate, bikes, stands, elec, meca, capacity) in c.fetchall():
      if horodate is None:
        continue
      t = dt.datetime.fromisoformat(horodate).replace(tzinfo=None)
      if (debut and t < debut) or (fin and t > fin):
        continue
      x.append(t)
      for k in cles:
        series[k].append(self.valeur(k, bikes, stands, elec, meca, capacity))
    return x, series

  @staticmethod
  def valeur(cle, bikes, stands, elec, meca, capacity):
    if cle == 'velos':       return bikes
    if cle == 'bornettes':   return stands
    if cle == 'electriques': return elec
    if cle == 'musculaires': return meca
    if cle == 'remplissage': return 100.0 * bikes / capacity if capacity else float('nan')
    return float('nan')

  def metrique(self):
    champ = self.params.get('champ', ['velos'])[0]
    return champ if champ in METRIQUES else 'velos'

  def plage(self):
    deb_raw = self.params.get('debut', [''])[0]
    fin_raw = self.params.get('fin', [''])[0]
    return self.parse_date(deb_raw), self.parse_date(fin_raw), deb_raw, fin_raw

  @staticmethod
  def parse_date(s):
    if not s:
      return None
    try:
      return dt.datetime.fromisoformat(s)
    except ValueError:
      return None

  def cache(self, cle_unique):
    nom = hashlib.md5(cle_unique.encode('utf-8')).hexdigest()[:16]
    url = f'/courbes/graphe_{nom}.png'
    return url, os.path.join(self.direction, url.lstrip('/'))

  def figure(self, courbes, titre, ylabel, nom_fichier):
    plt.figure(figsize=(12, 6))
    plt.grid(which='major', color='#cccccc', linestyle='-')
    ax = plt.subplot(111)
    ax.xaxis.set_major_locator(pltd.AutoDateLocator())
    ax.xaxis.set_major_formatter(pltd.DateFormatter('%d/%m %Hh'))
    for cb in courbes:
      plt.plot(cb['x'], cb['y'], linewidth=1.2, label=cb['label'], color=cb.get('color'))
    plt.legend(loc='upper right')
    plt.title(titre, fontsize=14)
    plt.ylabel(ylabel)
    plt.xlabel("Date et heure")
    plt.gcf().autofmt_xdate()
    os.makedirs(os.path.dirname(nom_fichier), exist_ok=True)
    plt.savefig(nom_fichier)
    plt.close()

  def send(self, body, headers=[]):
    encoded = bytes(body, 'UTF-8')
    self.send_response(200)
    [self.send_header(*t) for t in headers]
    self.send_header('Content-Length', int(len(encoded)))
    self.end_headers()
    self.wfile.write(encoded)

  def init_params(self):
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
