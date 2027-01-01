"""Strona próbna okna: sprawdza w prawdziwym oknie to, czego wymaga krok 1.

Ramka uruchamia ten plik jako stronę lokalną:
`ramka.py -- <python> strona_probna.py -- strona-lokalna --wyniki PLIK`, czyli tak jak
prawdziwą stronę: podpolecenie, potem opcje. Proces wypisuje linię
JSON z adresem, obsługuje stronę w oknie, zapisuje wyniki do PLIK i kończy się.
Koniec procesu zamyka okno. Zamknięte wejście też kończy proces. Tylko biblioteka
standardowa.
"""

from __future__ import annotations

import argparse
import base64
import email.policy
import json
import sys
import threading
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

HTMX = Path(__file__).resolve().parents[2] / "eliczydlo" / "web" / "static" / "htmx.min.js"
JS = Path(__file__).resolve().parent / "probna.js"

CSP = (
    "default-src 'self'; base-uri 'none'; form-action 'self'; "
    "frame-ancestors 'none'; object-src 'none'"
)

# Bajty z plików wypisanych w teście. Dane są fikcyjne.
PLIKI: dict[str, bytes] = {
    "pdf": b"%PDF-1.4\n% fikcyjny plik probny\n%%EOF\n",
    "xml": b'<?xml version="1.0" encoding="UTF-8"?>\n<probka>fikcyjna</probka>\n',
    "txt": b"tekst probny bez danych\n",
    "png": base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
    ),
}

HTML = """<!doctype html>
<html lang="pl">
<head>
<meta charset="utf-8">
<title>Strona próbna</title>
</head>
<body>
<p id="tekst">Zaznaczalny tekst</p>
<button id="hx" type="button" hx-post="/fragment" hx-target="#wynik">Podmień</button>
<div id="wynik"></div>
<form id="wyslij" method="post" action="/wyslij" enctype="multipart/form-data">
<input id="plik" type="file" name="plik">
</form>
<script>document.body.dataset.inline = "1";</script>
<script defer src="/statyczne/htmx.min.js"></script>
<script defer src="/statyczne/probna.js"></script>
</body>
</html>
"""


class _Serwer(ThreadingHTTPServer):
    wyniki_plik: Path
    wyniki: dict[str, Any]
    pobrano: dict[str, int]


class _Obsluga(BaseHTTPRequestHandler):
    server: _Serwer

    def log_message(self, format: str, *args: Any) -> None:
        # Wyjście strony czyta ramka, więc nie zapisujemy tu zapisów logu HTTP.
        return

    def _odpowiedz(
        self, status: int, typ: str, cialo: bytes, naglowki: tuple[tuple[str, str], ...] = ()
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", typ)
        self.send_header("Content-Length", str(len(cialo)))
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        for nazwa, wartosc in naglowki:
            self.send_header(nazwa, wartosc)
        self.end_headers()
        self.wfile.write(cialo)

    def do_GET(self) -> None:
        if self.path == "/":
            self._odpowiedz(
                200,
                "text/html; charset=utf-8",
                HTML.encode("utf-8"),
                # Ciasteczko bez Secure, bo strona działa na http://127.0.0.1.
                (("Set-Cookie", "sonda=1; Path=/; HttpOnly; SameSite=Strict"),),
            )
        elif self.path == "/statyczne/htmx.min.js":
            self._odpowiedz(200, "application/javascript; charset=utf-8", HTMX.read_bytes())
        elif self.path == "/statyczne/probna.js":
            self._odpowiedz(200, "application/javascript; charset=utf-8", JS.read_bytes())
        elif self.path.startswith("/pobranie/"):
            nazwa = self.path.removeprefix("/pobranie/")
            ext = nazwa.rsplit(".", 1)[-1]
            if ext not in PLIKI:
                self._odpowiedz(404, "text/plain; charset=utf-8", b"brak")
                return
            self.server.pobrano[ext] = self.server.pobrano.get(ext, 0) + len(PLIKI[ext])
            self._odpowiedz(
                200,
                "application/octet-stream",
                PLIKI[ext],
                (("Content-Disposition", f'attachment; filename="{nazwa}"'),),
            )
        else:
            self._odpowiedz(404, "text/plain; charset=utf-8", b"brak")

    def do_POST(self) -> None:
        dlugosc = int(self.headers.get("Content-Length", "0"))
        cialo = self.rfile.read(dlugosc)
        if self.path == "/fragment":
            self.server.wyniki["ciasteczko_wrocilo"] = "sonda=1" in self.headers.get("Cookie", "")
            self._odpowiedz(200, "text/html; charset=utf-8", b'<span id="podmieniono">tak</span>')
        elif self.path == "/wyslij":
            self.server.wyniki["wgrano_bajtow"] = _rozmiar_pliku(
                self.headers.get("Content-Type", ""), cialo
            )
            self._odpowiedz(200, "text/plain; charset=utf-8", b"ok")
        elif self.path == "/koniec":
            self.server.wyniki.update(json.loads(cialo.decode("utf-8")))
            self.server.wyniki["pobrano"] = dict(self.server.pobrano)
            self.server.wyniki["csp"] = CSP
            self.server.wyniki_plik.write_text(
                json.dumps(self.server.wyniki, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            self._odpowiedz(204, "text/plain; charset=utf-8", b"")
            threading.Thread(target=self.server.shutdown, daemon=True).start()
        else:
            self._odpowiedz(404, "text/plain; charset=utf-8", b"brak")


def _rozmiar_pliku(typ: str, cialo: bytes) -> int:
    wiadomosc = BytesParser(policy=email.policy.HTTP).parsebytes(
        b"Content-Type: " + typ.encode("latin-1") + b"\r\n\r\n" + cialo
    )
    for czesc in wiadomosc.iter_parts():
        if czesc.get_param("name", header="content-disposition") == "plik":
            bajty = czesc.get_payload(decode=True)
            if isinstance(bajty, bytes):
                return len(bajty)
    return -1


def _czekaj_na_zamkniecie(serwer: _Serwer) -> None:
    # Koniec wejścia znaczy, że ramka zamknęła okno albo zginęła. Strona też wtedy
    # kończy pracę.
    sys.stdin.read()
    serwer.shutdown()


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("polecenie", choices=["strona-lokalna"])
    parser.add_argument("--wyniki", type=Path, required=True)
    args = parser.parse_args(argv)

    serwer = _Serwer(("127.0.0.1", 0), _Obsluga)
    serwer.wyniki_plik = args.wyniki
    serwer.wyniki = {"wersja_probki": 1}
    serwer.pobrano = {}
    port = serwer.server_address[1]
    print(json.dumps({"wersja": 1, "adres": f"http://127.0.0.1:{port}", "wejscie": "/"}), flush=True)
    threading.Thread(target=_czekaj_na_zamkniecie, args=(serwer,), daemon=True).start()
    serwer.serve_forever()
    serwer.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
