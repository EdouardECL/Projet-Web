# -- coding: utf-8 --

import http.server
import socketserver
from urllib.parse import urlparse, parse_qs, unquote
import json
import os                       
import sqlite3                 

# numéro du port TCP utilisé par le serveur
port_serveur = 8080
# nom de la base de données                         
base_dir = os.path.dirname(os.path.abspath(__file__))
BD_name = os.path.join(base_dir, "velov.db")


class RequestHandler(http.server.SimpleHTTPRequestHandler):
  """Classe dérivée pour traiter les requêtes entrantes du serveur"""

  # sous-répertoire racine des documents statiques
  static_dir = 'client'

  def __init__(self, *args, **kwargs):
    """Surcharge du constructeur pour imposer 'client' comme racine"""
    super().__init__(*args, directory=self.static_dir, **kwargs)

  def do_GET(self):
    """Traiter les requêtes GET (surcharge la méthode héritée)"""
    self.init_params()

    if self.path_info[0] == "location":
      self.send_location()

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
    headers = [('Content-Type', 'application/json')]
    self.send(body, headers)

  def send(self, body, headers=[]):
    """Envoyer la réponse au client avec le corps et les en-têtes fournis"""
    encoded = bytes(body, 'UTF-8')
    self.send_response(200)
    [self.send_header(*t) for t in headers]
    self.send_header('Content-Length', int(len(encoded)))
    self.end_headers()
    self.wfile.write(encoded)

  def init_params(self):
    """Analyse la requête pour initialiser nos paramètres (inchangé / TD3)"""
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