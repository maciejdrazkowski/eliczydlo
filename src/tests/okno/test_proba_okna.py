"""Krok 1 w automacie: prawdziwe okno pokazuje stronę próbną i kończy oba procesy.

Test wymaga ekranu i pywebview, więc biegnie tylko z `okno.yml` (zmienna
`ELICZYDLO_OKNO_AUTOMAT=1`). Okno zamyka się samo, gdy strona próbna skończy pracę,
i wtedy ramka wychodzi z kodem 0. Zamknięcie okna przez użytkownika tu nie jest
sprawdzane: to ręczne przyjęcie.

Ramka działa przez `ramka_z_atrapa_zapisu.py`, który podmienia tylko okno zapisu pywebview
na ścieżkę w katalogu tymczasowym. Pobranie idzie prawdziwym mostem okna. Skutek sprawdzamy
po stronie Pythona: dziennik wywołań okna zapisu i bajty pliku na dysku. Odpowiedź do strony
może nie wrócić (WebKitGTK przy CSP bez `unsafe-eval`), więc jej brak nie jest błędem.
Przekroczenie czasu nie kończy się samym `TimeoutExpired`: raport podaje krok, na którym próba stanęła.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SKRYPT_RAMKI = Path(__file__).resolve().parent / "ramka_z_atrapa_zapisu.py"
PROBA = Path(__file__).resolve().parent / "strona_probna.py"
LIMIT_S = 240
# Ten sam tekst co w `probna.js` (TEKST_PROBNY). Dane są fikcyjne.
PLIK_PROBNY = b"tekst probny bez danych\n"


@pytest.mark.skipif(
    os.environ.get("ELICZYDLO_OKNO_AUTOMAT") != "1",
    reason="okno wymaga ekranu i pywebview; biegnie w okno.yml",
)
def test_okno_pokazuje_strone_probna_i_konczy_oba_procesy(tmp_path: Path) -> None:
    wyniki = tmp_path / "wyniki.json"
    cel = tmp_path / "probka.txt"
    polecenie = [
        sys.executable,
        str(SKRYPT_RAMKI),
        str(cel),
        "--",
        sys.executable,
        str(PROBA),
        "--",
        "strona-lokalna",
        "--wyniki",
        str(wyniki),
    ]
    try:
        wynik = subprocess.run(polecenie, timeout=LIMIT_S, check=False)
    except subprocess.TimeoutExpired:
        pytest.fail(f"okno nie skończyło w {LIMIT_S} s; {_ostatni_krok(wyniki)}")
    assert wynik.returncode == 0, f"ramka zakończyła się kodem {wynik.returncode}; {_ostatni_krok(wyniki)}"
    dane = json.loads(wyniki.read_text(encoding="utf-8"))

    assert "blad" not in dane, f"strona rzuciła błąd: {dane.get('blad')}"
    assert not dane.get("limit_czasu"), f"strona nie skończyła w 60 s; {_ostatni_krok(wyniki)}"
    assert dane["wczytano"] is True
    assert dane["inline_uruchomiony"] is False
    assert dane["podmieniono"] is True
    assert dane["ciasteczko_wrocilo"] is True
    assert dane["zaznaczono"] is True
    assert dane["powiekszanie_nieblokowane"] is True
    assert dane["wgrano_bajtow"] == 3
    assert dane["strona_zostaje"] is True

    # Skutek po stronie Pythona: jedno pytanie o miejsce zapisu (od prawidłowego base64), plik z bajtami.
    zapisy = [wpis for wpis in _dziennik(tmp_path) if wpis["okno"] == "zapis"]
    assert len(zapisy) == 1, f"okno zapisu otwarte {len(zapisy)} razy, oczekiwano 1; {_ostatni_krok(wyniki)}"
    assert zapisy[0]["nazwa"] == "probka.txt"
    assert cel.read_bytes() == PLIK_PROBNY
    # Uszkodzone dane: użytkownik dowiaduje się od programu, bo strona nie dostaje odpowiedzi.
    komunikaty = [wpis["tresc"] for wpis in _dziennik(tmp_path) if wpis["okno"] == "komunikat"]
    assert len(komunikaty) == 1 and "uszkodzone dane" in str(komunikaty[0]), komunikaty

    # Odpowiedź do strony: na WebView2 wraca, na WebKitGTK nie wraca. Jeśli wróciła, musi być zgodna.
    assert dane["zapis_odpowiedz"] in (None, True), f"most zapisu: {dane['zapis_odpowiedz']!r}"
    assert dane["nieprawidlowe_odpowiedz"] in (None, False), f"most nieprawidłowy: {dane['nieprawidlowe_odpowiedz']!r}"
    if sys.platform == "win32":
        assert "Edg/" in dane["agent"]


def _dziennik(katalog: Path) -> list[dict[str, object]]:
    plik = katalog / "dziennik-okna.json"
    return json.loads(plik.read_text(encoding="utf-8")) if plik.exists() else []


def _ostatni_krok(wyniki: Path) -> str:
    # Raport przy przekroczeniu: ostatni zapisany krok albo brak jakiegokolwiek postępu.
    if not wyniki.exists():
        return "strona nie zapisała żadnego kroku (okno się nie wczytało albo skrypt strony nie ruszył)"
    dane = json.loads(wyniki.read_text(encoding="utf-8"))
    return f"ostatni krok: {dane.get('krok', 'brak')}, zapisane pola: {sorted(dane)}"
