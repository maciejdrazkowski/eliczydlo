"""DRA i RCA płatnika na stronie dla spółki z o.o. (tor obu ksiąg).

Ekran „Płace > DRA i RCA płatnika” (`/dra-rca-platnika`) jest w torze obu ksiąg, więc spółka
składa tu DRA i RCA za miesiąc z osobami zgłoszonymi. Podatki (tor KPiR) spółce odpowiadają 404.
Suma 2517,37 zł to składki jednej pracownicy z zatwierdzoną listą (6000 zł), policzone ręcznie
w `test_zus_kedu_platnika.py`: IV.37 1898,40, VI.07 465,97, VII.03 153,00.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import pytest

from eliczydlo.uslugi import zus as uslugi_zus
from tests.conftest import NIP_TESTOWY, kontekst_testowy
from tests.test_zus_kedu_platnika import _anna_zatwierdzona, _chory_caly_listopad_poza_lista_a
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze import zaloguj
from tests.web.pomocnicze_ekranow import zasiej_ksiegi
from tests.web.pomocnicze_miesiaca import TOKEN, tekst_strony, wiersze

OKRES = "2026-12"
PLIK = f"{OKRES}-dra-platnika-kedu.xml"
NAZWA_SKROCONA = "TESTOWA SPOLKA"
# Ta sama treść, co odmowa `zus.dra_rca_zasilek_bez_pozycji` (`uslugi/zus.py`) i co zdanie w panelu DRA
# (`web/szablony/dra_rca_platnika/_panel.html`): test wiąże oba miejsca z jednym tekstem.
ZDANIE_ZASILKU_BEZ_POZYCJI = (
    "Dopisz pozycję tej umowy z zasiłkiem (brutto 0, gdy osoba nie ma wynagrodzenia) na liście, którą go wypłacasz, "
    "także roboczej z późniejszą wypłatą."
)


@pytest.fixture
def forma_prawna() -> str:
    return "sp_zoo"


@pytest.fixture(autouse=True)
def _nazwa_skrocona_spolki(podmiot_web: Path) -> None:
    """Spółka bierze nazwę skróconą płatnika z `[zus]`; bez niej DRA nie powstaje (odmowa). Płatnik wypłaca zasiłki
    powyżej 20 ubezpieczonych, więc `platnik_pobiera_wynagrodzenie` musi być ustawione: pomocnik zasiłku liczy z niego
    wynagrodzenie płatnika 0,1 %. Tak jak `test_place_wplaty.py` dopisujemy sekcję na końcu configu."""
    tekst = podmiot_web.read_bytes().decode("utf-8")
    assert "[zus]" not in tekst
    tekst += (
        f'\n[zus]\nnazwa_skrocona_platnika = "{NAZWA_SKROCONA}"\nplatnik_pobiera_wynagrodzenie = true\n'
    )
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
    assert re.search(r'action="/dra-rca-platnika/podglad(?:\?[^"]*)?"', odp.text)
    assert re.search(r'action="/dra-rca-platnika/wplata(?:\?okres=[0-9]{4}-[0-9]{2})"', odp.text)


@pokrywa_mutacje("podglad_dra_rca_kedu")
def test_podglad_platnika_bez_pliku_z_osobami(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    _przygotuj(ustawienia, baza_ksiegowa)
    katalog = _plik(ustawienia.cfg).parent
    przed = {p.name: p.read_bytes() for p in katalog.iterdir()} if katalog.exists() else {}

    odp = _post(klient, csrf_sesji, "/dra-rca-platnika/podglad", okres=OKRES)

    assert odp.status_code == 200, odp.text
    assert "Podgląd: pliku jeszcze nie zapisano." in tekst_strony(odp)
    assert ({p.name: p.read_bytes() for p in katalog.iterdir()} if katalog.exists() else {}) == przed
    assert not _plik(ustawienia.cfg).exists()


def test_podglad_platnika_bez_osob_odmawia_jak_zapis(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    _przygotuj(ustawienia, baza_ksiegowa, z_osobami=False)

    odmowa = _post(klient, csrf_sesji, "/dra-rca-platnika/podglad", okres=OKRES)

    assert odmowa.status_code == 409
    assert "nie powstał" in tekst_strony(odmowa)
    assert not _plik(ustawienia.cfg).exists()


def test_zasilek_platnika_bez_pozycji_panel_i_odmowa_maja_to_samo_zdanie(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    """Zasiłek płatnika za listopad bez pozycji na żadnej liście, przy 21 osobach (scenariusz odmowy z
    `test_zus_kedu_platnika.py`). Panel DRA za listopad i odmowa pliku na stronie mówią to samo: co dopisać."""
    _chory_caly_listopad_poza_lista_a(ustawienia.cfg, baza_ksiegowa, kontekst_testowy("zasiłek bez pozycji na stronie"))
    baza_ksiegowa.commit()

    panel = klient.get("/dra-rca-platnika?okres=2026-11")

    assert panel.status_code == 200
    assert ZDANIE_ZASILKU_BEZ_POZYCJI in tekst_strony(panel)

    odmowa = _post(klient, csrf_sesji, "/dra-rca-platnika/plik", okres="2026-11")

    assert ZDANIE_ZASILKU_BEZ_POZYCJI in tekst_strony(odmowa)
    assert not uslugi_zus.sciezka_pliku_platnika(ustawienia.cfg, "2026-11").exists()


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
    assert "IX.02 w pliku KEDU: 2517.37 zł" in tekst


def test_bez_osob_spolka_dostaje_powod_z_uslugi_i_odmowe_pliku(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    _przygotuj(ustawienia, baza_ksiegowa, z_osobami=False)

    odp = klient.get(f"/dra-rca-platnika?okres={OKRES}")

    tekst = tekst_strony(odp)
    assert "DRA i RCA płatnika za 2026-12 nie jest wymagana" in tekst
    assert "brak osób zgłoszonych" in tekst
    assert not re.search(r'action="/dra-rca-platnika/plik(?:\?[^"]*)?"', odp.text)

    odmowa = _post(klient, csrf_sesji, "/dra-rca-platnika/plik", okres=OKRES)
    assert odmowa.status_code == 409
    assert "Plik DRA i RCA płatnika nie powstał" in tekst_strony(odmowa)
    assert not _plik(ustawienia.cfg).exists()


@pokrywa_mutacje("ujmij_nkup_skladek_spolki")
def test_nkup_spolki_po_terminie_ujmuje_skladki_z_listy_i_wiaze_dra(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, zegar
):
    """Nkup składek płatnika za DRA 2026-12 po terminie spółki (15.01.2027). Kwota to składki płatnika
    pracownicy z listy za 2026-11, ręcznie: E 585,60 + R 390,00 + W 100,20 + FP+FS 147,00 + FGŚP 6,00
    = 1228,80 zł, ujęte 30.11.2026 (ostatni dzień miesiąca należności). Składek nie wpłacono, więc
    nic się nie odwraca. Wiązanie `nkup_dra` z DRA idzie w tej samej transakcji."""
    _przygotuj(ustawienia, baza_ksiegowa)
    zasiej_ksiegi(baza_ksiegowa, NIP_TESTOWY)
    baza_ksiegowa.commit()
    zegar.przesun(days=112)  # 21.01.2027, po terminie DRA spółki
    csrf = zaloguj(klient, zegar)

    odp = _post(klient, csrf, "/dra-rca-platnika/nkup", okres=OKRES)

    assert odp.status_code == 200, odp.text
    assert "Nkup składek płatnika ujęty" in tekst_strony(odp)
    # `wiersze` zamienia sqlite3.Row w krotki: Row nie jest równy krotce, więc porownanie wprost zawsze by odmawia.
    assert wiersze(
        baza_ksiegowa, "SELECT data_ujecia, kwota_grosze FROM roznica_podatkowa WHERE rodzaj = 'nkup'"
    ) == [("2026-11-30", 122880)]
    assert wiersze(baza_ksiegowa, "SELECT dra_okres FROM nkup_dra") == [(OKRES,)]


@pokrywa_mutacje("ujmij_nkup_skladek_spolki")
def test_nkup_spolki_przed_terminem_odmowa_bez_wiersza(klient, csrf_sesji, ustawienia, baza_ksiegowa, zegar):
    """Przed terminem DRA (15.01.2027) nkup nie ma czego ujmować: odmowa, bez wiersza różnicy i bez wiązania."""
    _przygotuj(ustawienia, baza_ksiegowa)
    zasiej_ksiegi(baza_ksiegowa, NIP_TESTOWY)
    baza_ksiegowa.commit()
    zegar.przesun(days=99)  # 08.01.2027, przed terminem DRA spółki
    csrf = zaloguj(klient, zegar)

    odp = _post(klient, csrf, "/dra-rca-platnika/nkup", okres=OKRES)

    assert odp.status_code == 200, odp.text
    assert "jeszcze nie minął" in tekst_strony(odp)
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM roznica_podatkowa WHERE rodzaj = 'nkup'").fetchone()[0] == 0
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM nkup_dra").fetchone()[0] == 0
