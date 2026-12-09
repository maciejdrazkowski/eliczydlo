"""DRA i RCA płatnika na stronie dla spółki z o.o. (tor obu ksiąg).

Ekran „Płace > DRA i RCA płatnika” (`/dra-rca-platnika`) jest w torze obu ksiąg, więc spółka
składa tu DRA i RCA za miesiąc z osobami zgłoszonymi. Podatki (tor KPiR) spółce odpowiadają 404.
Suma 2517,37 zł to składki jednej pracownicy z zatwierdzoną listą (6000 zł), policzone ręcznie
w `test_zus_kedu_platnika.py`: IV.37 1898,40, VI.07 465,97, VII.03 153,00.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from tests.conftest import kontekst_testowy
from tests.test_zus_kedu_platnika import _anna_zatwierdzona
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_miesiaca import TOKEN, tekst_strony

OKRES = "2026-12"
PLIK = f"{OKRES}-dra-platnika-kedu.xml"
NAZWA_SKROCONA = "TESTOWA SPOLKA"


@pytest.fixture
def forma_prawna() -> str:
    return "sp_zoo"


@pytest.fixture(autouse=True)
def _nazwa_skrocona_spolki(podmiot_web: Path) -> None:
    """Spółka bierze nazwę skróconą płatnika z `[zus]`; bez niej DRA nie powstaje (odmowa).
    Tak jak `test_place_wplaty.py` dopisujemy sekcję na końcu configu."""
    tekst = podmiot_web.read_bytes().decode("utf-8")
    assert "[zus]" not in tekst
    tekst += f'\n[zus]\nnazwa_skrocona_platnika = "{NAZWA_SKROCONA}"\n'
    podmiot_web.write_bytes(tekst.encode("utf-8"))


def _przygotuj(ustawienia, conn, *, z_osobami: bool = True) -> None:
    """Spółka bez właściciela w deklaracji; opcjonalnie pracownica z zatwierdzoną listą."""
    if z_osobami:
        _anna_zatwierdzona(ustawienia.cfg, conn, kontekst_testowy("DRA i RCA spółki: lista płac"))
    conn.commit()


def _post(klient, csrf, sciezka, token=TOKEN, **pola):
    return klient.post(sciezka, data={"csrf": csrf, "token_operacji": token, **pola})


def _plik(cfg) -> Path:
    return cfg.sciezka("biezace") / "2026" / "zus" / PLIK


def test_spolka_widzi_wymog_i_przyciski_na_ekranie_dra_rca(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    _przygotuj(ustawienia, baza_ksiegowa)

    odp = klient.get(f"/dra-rca-platnika?okres={OKRES}")

    assert odp.status_code == 200
    tekst = tekst_strony(odp)
    assert "DRA i RCA płatnika za 2026-12 jest wymagana" in tekst
    assert 'action="/dra-rca-platnika/plik"' in odp.text
    assert 'action="/dra-rca-platnika/wplata"' in odp.text


def test_podatki_odpowiadaja_spolce_404_a_ekran_dra_rca_jest_dostepny(klient, csrf_sesji):
    assert klient.get("/podatki").status_code == 404
    assert klient.get(f"/dra-rca-platnika?okres={OKRES}").status_code == 200


@pokrywa_mutacje("zapisz_dra_rca_kedu")
def test_spolka_zapisuje_plik_i_wydruk_z_suma(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    _przygotuj(ustawienia, baza_ksiegowa)

    odp = _post(klient, csrf_sesji, "/dra-rca-platnika/plik", okres=OKRES)

    assert odp.status_code == 200, odp.text
    plik = _plik(ustawienia.cfg)
    sha = hashlib.sha256(plik.read_bytes()).hexdigest()
    tekst = tekst_strony(odp)
    assert sha in tekst and str(plik) in tekst
    assert "Składki społeczne (IV.37): 1898.40 zł" in tekst
    assert "Do zapłaty (IX.02): 2517.37 zł" in tekst


def test_bez_osob_spolka_dostaje_powod_z_uslugi_i_odmowe_pliku(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    _przygotuj(ustawienia, baza_ksiegowa, z_osobami=False)

    odp = klient.get(f"/dra-rca-platnika?okres={OKRES}")

    tekst = tekst_strony(odp)
    assert "DRA i RCA płatnika za 2026-12 nie jest wymagana" in tekst
    assert "brak osób zgłoszonych" in tekst
    assert 'action="/dra-rca-platnika/plik"' not in odp.text

    odmowa = _post(klient, csrf_sesji, "/dra-rca-platnika/plik", okres=OKRES)
    assert odmowa.status_code == 409
    assert "Plik DRA i RCA płatnika nie powstał" in tekst_strony(odmowa)
    assert not _plik(ustawienia.cfg).exists()
