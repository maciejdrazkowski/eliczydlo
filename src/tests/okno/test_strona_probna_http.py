"""Strona próbna od strony HTTP: nagłówki, ciasteczko, wgrywanie i pobieranie bajtów."""

from __future__ import annotations

import json
import subprocess
import sys
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

PROBA = Path(__file__).resolve().parent / "strona_probna.py"
HTMX = Path(__file__).resolve().parents[2] / "eliczydlo" / "web" / "static" / "htmx.min.js"
CSP = (
    "default-src 'self'; base-uri 'none'; form-action 'self'; "
    "frame-ancestors 'none'; object-src 'none'"
)


@pytest.fixture
def probna(tmp_path: Path) -> Iterator[tuple[str, Path, subprocess.Popen[str]]]:
    wyniki = tmp_path / "wyniki.json"
    proces = subprocess.Popen(
        [sys.executable, str(PROBA), "strona-lokalna", "--wyniki", str(wyniki)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    assert proces.stdout is not None
    linia = json.loads(proces.stdout.readline())
    assert linia["wersja"] == 1
    yield linia["adres"], wyniki, proces
    if proces.stdin is not None and not proces.stdin.closed:
        proces.stdin.close()
    proces.wait(timeout=30)


def _zadanie(adres: str, sciezka: str, cialo: bytes, naglowki: dict[str, str]) -> Any:
    zadanie = urllib.request.Request(adres + sciezka, data=cialo, method="POST", headers=naglowki)
    return urllib.request.urlopen(zadanie)


def _koniec(adres: str, wyniki: Path, proces: subprocess.Popen[str], dane: dict[str, Any]) -> dict[str, Any]:
    _zadanie(adres, "/koniec", json.dumps(dane).encode("utf-8"), {"Content-Type": "application/json"})
    assert proces.wait(timeout=30) == 0
    return json.loads(wyniki.read_text(encoding="utf-8"))


# Punkt: każda odpowiedź ma CSP, a skrypt wpisany w HTML jest w stronie tylko jako przynęta.
def test_strona_ma_csp_i_skrypty_z_pliku(probna: tuple[str, Path, subprocess.Popen[str]]) -> None:
    adres, _, _ = probna
    with urllib.request.urlopen(adres + "/") as odpowiedz:
        assert odpowiedz.headers["Content-Security-Policy"] == CSP
        html = odpowiedz.read().decode("utf-8")
    assert '<script defer src="/statyczne/htmx.min.js"></script>' in html
    assert '<script defer src="/statyczne/probna.js"></script>' in html
    assert '<script>document.body.dataset.inline = "1";</script>' in html


def test_htmx_jest_plikiem_z_repozytorium(probna: tuple[str, Path, subprocess.Popen[str]]) -> None:
    adres, wyniki, proces = probna
    with urllib.request.urlopen(adres + "/statyczne/htmx.min.js") as odpowiedz:
        assert odpowiedz.read() == HTMX.read_bytes()
    _koniec(adres, wyniki, proces, {})


# Punkt: ciasteczko bez Secure wraca w drugim żądaniu.
def test_ciasteczko_bez_secure_wraca_w_drugim_zadaniu(
    probna: tuple[str, Path, subprocess.Popen[str]],
) -> None:
    adres, wyniki, proces = probna
    with urllib.request.urlopen(adres + "/") as odpowiedz:
        ciasteczko = odpowiedz.headers["Set-Cookie"]
    assert "Secure" not in ciasteczko
    nazwa, _, _ = ciasteczko.partition(";")
    assert nazwa == "sonda=1"
    with _zadanie(adres, "/fragment", b"", {"Cookie": nazwa}) as fragment:
        assert b'id="podmieniono"' in fragment.read()
    dane = _koniec(adres, wyniki, proces, {})
    assert dane["ciasteczko_wrocilo"] is True


def test_fragment_bez_ciasteczka_nie_liczy_sie_jako_wrocilo(
    probna: tuple[str, Path, subprocess.Popen[str]],
) -> None:
    adres, wyniki, proces = probna
    with _zadanie(adres, "/fragment", b"", {}):
        pass
    dane = _koniec(adres, wyniki, proces, {})
    assert dane["ciasteczko_wrocilo"] is False


# Punkt: wgrane `abc` dochodzi jako 3 bajty.
def test_wgrany_plik_abc_dochodzi_jako_3_bajty(
    probna: tuple[str, Path, subprocess.Popen[str]],
) -> None:
    adres, wyniki, proces = probna
    granica = "GRANICA"
    cialo = (
        f"--{granica}\r\n"
        'Content-Disposition: form-data; name="plik"; filename="abc.txt"\r\n'
        "Content-Type: text/plain\r\n\r\n"
        "abc\r\n"
        f"--{granica}--\r\n"
    ).encode("utf-8")
    with _zadanie(
        adres, "/wyslij", cialo, {"Content-Type": f"multipart/form-data; boundary={granica}"}
    ):
        pass
    dane = _koniec(adres, wyniki, proces, {})
    assert dane["wgrano_bajtow"] == 3


# Punkt: pobrania idą przez most okna, a natywnego endpointu próba już nie ma.
def test_pobranie_bez_endpointu_natywnego(probna: tuple[str, Path, subprocess.Popen[str]]) -> None:
    adres, wyniki, proces = probna
    with pytest.raises(urllib.error.HTTPError) as blad:
        urllib.request.urlopen(f"{adres}/pobranie/probka.pdf")
    assert blad.value.code == 404
    dane = _koniec(adres, wyniki, proces, {})
    assert "pobrano" not in dane


# Punkt: po każdym kroku stan trafia do pliku, więc przekroczenie czasu pokazuje, na którym kroku próba stanęła.
def test_postep_zapisuje_krok_do_pliku(probna: tuple[str, Path, subprocess.Popen[str]]) -> None:
    adres, wyniki, proces = probna
    with _zadanie(
        adres, "/postep", json.dumps({"krok": "most"}).encode("utf-8"), {"Content-Type": "application/json"}
    ):
        pass
    stan = json.loads(wyniki.read_text(encoding="utf-8"))
    assert stan["krok"] == "most"
    _koniec(adres, wyniki, proces, {})


def test_zamkniete_wejscie_konczy_strone(probna: tuple[str, Path, subprocess.Popen[str]]) -> None:
    _, _, proces = probna
    assert proces.stdin is not None
    proces.stdin.close()
    assert proces.wait(timeout=30) == 0
