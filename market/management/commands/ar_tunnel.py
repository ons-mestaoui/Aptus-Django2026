"""Public HTTPS address for the phone AR page, so the "Mode AR" QR code on /marche/ works from a phone.

    python manage.py ar_tunnel --port 8000      (next to `runserver 8000`; Ctrl+C to stop)

A phone cannot open 127.0.0.1 (that is the phone itself), and AR needs HTTPS. This opens an SSH tunnel to
Pinggy (free, no account; a free tunnel lasts 60 min, then it reconnects with a new address) and keeps
market.views.AR_TUNNEL_FILE fresh while it runs: the QR code then uses the tunnel address.
Anyone with the address can open the site while the tunnel runs.
"""
import queue
import re
import subprocess
import threading
import time

from django.core.management.base import BaseCommand, CommandError

from market.views import AR_TUNNEL_FILE

URL_RE = re.compile(r'https://[A-Za-z0-9.-]+\.pinggy(?:-free)?\.link')


def find_url(text):
    m = URL_RE.search(text)
    return m.group(0) if m else None


def _pump(stream, q):
    for line in stream:
        q.put(line)


class Command(BaseCommand):
    help = "Tunnel HTTPS public (Pinggy) pour ouvrir le Mode AR depuis un téléphone (QR code de /marche/)."

    def add_arguments(self, parser):
        parser.add_argument('--port', type=int, default=8000, help='port du runserver (8000 par défaut)')

    def handle(self, *args, port, **opts):
        try:
            while self.run_once(port):
                self.stdout.write('Tunnel fermé (60 min max en gratuit) : reconnexion avec une nouvelle adresse...')
        except KeyboardInterrupt:
            pass
        finally:
            AR_TUNNEL_FILE.unlink(missing_ok=True)
        self.stdout.write('Tunnel arrêté.')

    def run_once(self, port):
        """One tunnel. Returns True when it was up and then closed, i.e. when reconnecting makes sense."""
        cmd = ['ssh', '-T', '-p', '443', '-R', f'0:127.0.0.1:{port}',
               '-o', 'StrictHostKeyChecking=accept-new', '-o', 'ServerAliveInterval=30', '-o', 'ExitOnForwardFailure=yes',
               'a.pinggy.io']
        try:
            proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    text=True, encoding='utf-8', errors='replace')
        except FileNotFoundError:
            raise CommandError("ssh introuvable : installez le client OpenSSH (Paramètres Windows > Fonctionnalités facultatives).")
        lines = queue.Queue()
        threading.Thread(target=_pump, args=(proc.stdout, lines), daemon=True).start()
        try:
            url, log, deadline = None, [], time.time() + 30
            while url is None and time.time() < deadline and proc.poll() is None:
                try:
                    line = lines.get(timeout=1)
                except queue.Empty:
                    continue
                log.append(line)
                url = find_url(line)
            if url is None:
                raise CommandError("Pinggy n'a pas donné d'adresse en 30 s. Sortie de ssh :\n" + ''.join(log[-10:]))
            self.stdout.write(self.style.SUCCESS(f'Tunnel actif : {url}'))
            self.stdout.write(f'Ouvrez http://127.0.0.1:{port}/marche/ et cliquez sur « Mode AR » : '
                              'le QR code utilise cette adresse. Gardez cette fenêtre ouverte ; Ctrl+C pour arrêter.')
            while proc.poll() is None:
                AR_TUNNEL_FILE.write_text(url, encoding='utf-8')  # heartbeat: the site ignores it after 60 s
                time.sleep(20)
            return True
        finally:
            if proc.poll() is None:
                proc.terminate()
            AR_TUNNEL_FILE.unlink(missing_ok=True)
