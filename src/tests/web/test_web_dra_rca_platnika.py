"""DRA i RCA płatnika na stronie (KEDU 5.7 z osobami zgłoszonymi): ekran „Płace” i panel na Podatkach (JDG).

Trasy wołają te same adaptery co okno i CLI: plik (`zapisz_dra_rca_kedu`, CLI
`zus dra-rca-kedu`), odnotowanie (`odnotuj_zlozenie_dra_rca_kedu`), wpłata
(`zaplac_skladki_platnika`), nkup (`ujmij_nkup_skladek_spolki`) i kod QR składek.
Sumy i kol. 15 liczone ręcznie w `test_zus_kedu_platnika.py` i `test_place_wplaty.py`.
PESEL właściciela JDG jest zmyślony (dane testowe ZUS) i nie może trafić do odpowiedzi,
wydruku ani `web.db`.
"""

from __future__ import annotations

import hashlib
import re
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.kpir import model as kpir_model
from eliczydlo.podatki import wplaty as podatki_wplaty
from tests.conftest import kontekst_testowy
from tests.test_zus_kedu_platnika import _anna_zatwierdzona, _wlasciciel_jdg
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_miesiaca import TOKEN, liczba_dziennika, tekst_strony, uruchom_cli

PESEL_WLASCICIEL = "75031500005"
OKRES = "2026-12"
TOKEN_2 = "b" * 32
PLIK = f"{OKRES}-dra-platnika-kedu.xml"
_RACHUNEK_ZUS = "74101000712222111111111100"


@pytest.fixture(autouse=True)
def _dane_platnika_jdg(podmiot_web: Path) -> None:
    """DRA bierze imię, nazwisko i datę urodzenia płatnika JDG z `[podatnik]`, a kod QR
    rachunek składkowy z `[zus]`. Dane zmyślone; data urodzenia zgodna z PESEL-em testowym."""
    tekst = podmiot_web.read_bytes().decode("utf-8")
    for pole, wartosc in (("imie", "Jan"), ("nazwisko", "Testowy"), ("data_urodzenia", "1975-03-15")):
        tekst, ile = re.subn(rf'(?m)^{pole} = "[^"]*"', f'{pole} = "{wartosc}"', tekst)
        assert ile == 1, pole
    assert "[zus]" not in tekst
    tekst += f'\n[zus]\nrachunek_skladkowy = "{_RACHUNEK_ZUS}"\n'
    podmiot_web.write_bytes(tekst.encode("utf-8"))


def _przygotuj(ustawienia, conn, *, z_osobami: bool = True) -> None:
    """JDG z właścicielem na pełnym ZUS i (opcjonalnie) pracownicą z zatwierdzoną listą
    za listopad, wypłata 10.12.2026. Remanent 2026 jak w `test_place_wplaty.py`: wpłata
    JDG wpada do KPiR."""
    if not kpir_model.czy_remanent_istnieje(conn, 2026, "poczatkowy"):
        kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0"))
    _wlasciciel_jdg(conn)
    if z_osobami:
        _anna_zatwierdzona(ustawienia.cfg, conn, kontekst_testowy("DRA płatnika: lista płac"))
    conn.commit()


def _post(klient, csrf, sciezka, token=TOKEN, **pola):
    return klient.post(sciezka, data={"csrf": csrf, "token_operacji": token, **pola})


def _plik(cfg) -> Path:
    return cfg.sciezka("biezace") / "2026" / "zus" / PLIK


def _liczba_wplat_platnika(conn) -> int:
    return conn.execute(
        "SELECT COUNT(*) FROM wplata WHERE rodzaj = ?", (podatki_wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA,)
    ).fetchone()[0]


def test_strona_pokazuje_wymog_i_przyciski_gdy_sa_osoby(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    _przygotuj(ustawienia, baza_ksiegowa)

    odp = klient.get(f"/podatki?okres={OKRES}&rok=2026&karta=skladka")

    assert odp.status_code == 200
    tekst = tekst_strony(odp)
    assert "DRA i RCA płatnika za 2026-12 jest wymagana" in tekst
    assert f"Plik DRA i RCA płatnika za {OKRES}" in tekst
    assert 'action="/dra-rca-platnika/plik"' in odp.text
    assert 'action="/dra-rca-platnika/wplata"' in odp.text
    assert PESEL_WLASCICIEL not in odp.text


def test_bez_osob_strona_mowi_ze_dra_nie_jest_wymagana_a_plik_odmawia(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    _przygotuj(ustawienia, baza_ksiegowa, z_osobami=False)

    odp = klient.get(f"/podatki?okres={OKRES}&rok=2026&karta=skladka")

    tekst = tekst_strony(odp)
    assert "DRA i RCA płatnika za 2026-12 nie jest wymagana" in tekst
    assert "brak osób zgłoszonych" in tekst
    assert 'action="/dra-rca-platnika/plik"' not in odp.text

    odmowa = _post(klient, csrf_sesji, "/dra-rca-platnika/plik", okres=OKRES)
    assert odmowa.status_code == 409
    assert "Plik DRA i RCA płatnika nie powstał" in tekst_strony(odmowa)
    assert "nie jest wymagana" in tekst_strony(odmowa)
    assert not _plik(ustawienia.cfg).exists()


@pokrywa_mutacje("zapisz_dra_rca_kedu")
def test_plik_jak_z_cli_i_wydruk_z_sumami_bez_peselu(
    klient, csrf_sesji, ustawienia, podmiot_web, baza_ksiegowa, capsys
):
    _przygotuj(ustawienia, baza_ksiegowa)

    odp = _post(klient, csrf_sesji, "/dra-rca-platnika/plik", okres=OKRES)

    assert odp.status_code == 200, odp.text
    plik = _plik(ustawienia.cfg)
    sha = hashlib.sha256(plik.read_bytes()).hexdigest()
    tekst = tekst_strony(odp)
    assert sha in tekst and str(plik) in tekst
    assert "Składki społeczne (IV.37): 3686.69 zł" in tekst
    assert "Do zapłaty (IX.02): 4876.67 zł" in tekst
    assert PESEL_WLASCICIEL not in odp.text

    # Ten sam plik bajt w bajt co w wierszu poleceń.
    plik.unlink()
    kod, wyjscie = uruchom_cli(podmiot_web, capsys, "zus", "dra-rca-kedu", "--okres", OKRES)
    assert kod == 0, wyjscie
    assert hashlib.sha256(plik.read_bytes()).hexdigest() == sha


def test_pobranie_oddaje_plik_i_odmawia_przy_innym_sha256(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    _przygotuj(ustawienia, baza_ksiegowa)
    assert _post(klient, csrf_sesji, "/dra-rca-platnika/plik", okres=OKRES).status_code == 200
    plik = _plik(ustawienia.cfg)
    sha = hashlib.sha256(plik.read_bytes()).hexdigest()

    odp = _post(klient, csrf_sesji, "/dra-rca-platnika/pobierz", okres=OKRES, sha256=sha)
    assert odp.status_code == 200
    assert "attachment" in odp.headers["content-disposition"]
    assert PLIK in odp.headers["content-disposition"]
    assert odp.content == plik.read_bytes()

    inny = _post(klient, csrf_sesji, "/dra-rca-platnika/pobierz", okres=OKRES, sha256="0" * 64)
    assert inny.status_code == 409
    assert "inny SHA-256" in tekst_strony(inny) and sha in tekst_strony(inny)


@pokrywa_mutacje("odnotuj_zlozenie_dra_rca_kedu")
def test_odnotowanie_zapisuje_wpis_zus_dra_z_sha256_pliku_raz_na_token(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    _przygotuj(ustawienia, baza_ksiegowa)
    assert _post(klient, csrf_sesji, "/dra-rca-platnika/plik", okres=OKRES).status_code == 200
    sha = hashlib.sha256(_plik(ustawienia.cfg).read_bytes()).hexdigest()
    pola = {"okres": OKRES, "sha256": sha, "zlozono": "2027-01-15", "identyfikator": "ePlatnik-2"}

    odp = _post(klient, csrf_sesji, "/dra-rca-platnika/odnotuj", token=TOKEN_2, **pola)
    powtorka = _post(klient, csrf_sesji, "/dra-rca-platnika/odnotuj", token=TOKEN_2, **pola)

    assert odp.status_code == 200, odp.text
    assert "Odnotowano złożenie ZUS DRA płatnika za 2026-12" in tekst_strony(odp)
    assert powtorka.status_code == 200
    wiersze = baza_ksiegowa.execute(
        "SELECT kanal, rodzaj, okres, zrodlo, sha256_pliku, identyfikator FROM zlozenie"
    ).fetchall()
    assert [tuple(w) for w in wiersze] == [("zus_dra", "ZUS DRA", OKRES, "recznie", sha, "ePlatnik-2")]


@pokrywa_mutacje("zaplac_skladki_platnika")
def test_wplata_w_terminie_daje_kol15_w_miesiacu_naleznosci_raz_na_token(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    """JDG, termin 20.01.2027: wpłata 4876,67 w terminie daje kol. 15 = 1228,80 (składki
    płatnika pracownicy) w miesiącu należności 2026-11, jak w `test_place_wplaty.py`."""
    _przygotuj(ustawienia, baza_ksiegowa)
    pola = {"okres": OKRES, "data_wplaty": "2027-01-20", "kwota_wplaty": "4876,67"}

    odp = _post(klient, csrf_sesji, "/dra-rca-platnika/wplata", token=TOKEN_2, **pola)
    powtorka = _post(klient, csrf_sesji, "/dra-rca-platnika/wplata", token=TOKEN_2, **pola)

    assert odp.status_code == 200, odp.text
    assert powtorka.status_code == 200
    assert _liczba_wplat_platnika(baza_ksiegowa) == 1
    kol15 = baza_ksiegowa.execute(
        "SELECT kol15_pozostale_wydatki FROM kpir_wpis WHERE miesiac = '2026-11'"
    ).fetchall()
    assert [Decimal(k[0]) for k in kol15] == [Decimal("1228.80")]


@pokrywa_mutacje("ujmij_nkup_skladek_spolki")
def test_nkup_w_jdg_to_odmowa_bez_wpisu(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    _przygotuj(ustawienia, baza_ksiegowa)

    odp = _post(klient, csrf_sesji, "/dra-rca-platnika/nkup", okres=OKRES)

    assert odp.status_code == 200
    assert "dotyczy spółki" in tekst_strony(odp)
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM roznica_podatkowa WHERE rodzaj = 'nkup'").fetchone()[0] == 0


def test_kod_qr_skladek_platnika_to_png_i_wpis_dziennika(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    _przygotuj(ustawienia, baza_ksiegowa)
    przed = liczba_dziennika(baza_ksiegowa, "qr_przelew_zapisany")

    odp = _post(klient, csrf_sesji, "/dra-rca-platnika/qr", okres=OKRES)

    assert odp.status_code == 200, odp.text
    assert "attachment" in odp.headers["content-disposition"]
    assert odp.content.startswith(b"\x89PNG\r\n\x1a\n")
    assert liczba_dziennika(baza_ksiegowa, "qr_przelew_zapisany") == przed + 1


def test_zle_wejscie_i_tylko_post(klient, csrf_sesji):
    assert _post(klient, csrf_sesji, "/dra-rca-platnika/plik", okres="").status_code == 400
    assert _post(klient, csrf_sesji, "/dra-rca-platnika/plik", token="krotki", okres=OKRES).status_code == 400
    assert klient.get("/dra-rca-platnika/plik").status_code == 405
    assert klient.get("/dra-rca-platnika/wplata").status_code == 405
