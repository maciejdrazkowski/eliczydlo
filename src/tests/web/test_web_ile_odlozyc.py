"""Ekran „Ile odłożyć” na stronie i polecenie `podatki ile-odlozyc` w CLI:
strona i terminal pokazują te same napisy, które zwraca ten sam adapter
(`klienci.polecenia.pobierz_ile_odlozyc`), a strona nie zamienia odmowy
(„nieznana”) na zero. Liczby same sprawdza `test_uslugi_ile_odlozyc.py`;
tu chodzi o to, że strona działa i nic po drodze się nie rozjeżdża.
"""

from __future__ import annotations

import pytest

from eliczydlo.klienci import polecenia
from tests.conftest import zasiej_zbieg_tytulow
from tests.pomocnicze_ile_odlozyc import wplata_klienta, zapisz_profil, zaksieguj_marzec
from tests.web.pomocnicze_miesiaca import OKRES, kontekst, tekst_strony, uruchom_cli


@pytest.fixture(autouse=True)
def _zbieg_tytulow(baza_ksiegowa):
    """Składka i zaliczka liczą się tylko przy zbiegu tytułów (kod 05 10)."""
    zasiej_zbieg_tytulow(baza_ksiegowa)


def test_strona_ile_odlozyc_pokazuje_napisy_z_adaptera(klient, csrf_sesji, ustawienia, podmiot_web, baza_ksiegowa):
    dane = polecenia.pobierz_ile_odlozyc(ustawienia.cfg, baza_ksiegowa, OKRES, kontekst=kontekst())

    odp = klient.get(f"/ile-odlozyc?okres={OKRES}")

    assert odp.status_code == 200, odp.text
    tekst = tekst_strony(odp)
    assert "Ile odłożyć" in tekst
    for skladnik in (dane.vat, dane.pit, dane.zdrowotna, dane.razem):
        assert skladnik.napis() in tekst
        if skladnik.status == "nieznana":
            assert skladnik.powod.split(".")[0] in tekst


def test_cli_ile_odlozyc_pokazuje_te_same_napisy_co_adapter(ustawienia, podmiot_web, baza_ksiegowa, capsys):
    dane = polecenia.pobierz_ile_odlozyc(ustawienia.cfg, baza_ksiegowa, OKRES, kontekst=kontekst())

    kod, wyjscie = uruchom_cli(podmiot_web, capsys, "podatki", "ile-odlozyc", "--okres", OKRES)

    assert kod == 0, wyjscie
    assert f"Ile odłożyć — {OKRES}" in wyjscie
    assert dane.razem.napis() in wyjscie
    assert dane.vat.napis() in wyjscie


OKRES_Z_KWOTAMI = "2026-03"
KWOTY_MARCA = ("230,00 zł", "190,00 zł", "432,54 zł", "852,54 zł")


def test_strona_cli_i_usluga_pokazuja_te_same_kwoty_z_profilem_i_wplata(
    klient, csrf_sesji, ustawienia, podmiot_web, baza_ksiegowa, capsys
):
    """Profil liniowy, KPiR marca i wpłata 1230 zł za fakturę 1000 zł netto
    + VAT 230 zł. Usługa daje 230,00 / 190,00 / 432,54 / 852,54 zł; te same literały
    muszą być na stronie i w wyjściu CLI. Na pustej bazie kwoty byłyby „nieznana”
    albo zero i nie dowodziłyby zgodności."""
    zapisz_profil(baza_ksiegowa)
    zaksieguj_marzec(baza_ksiegowa)
    wplata_klienta(baza_ksiegowa, faktura_id=1)

    dane = polecenia.pobierz_ile_odlozyc(
        ustawienia.cfg, baza_ksiegowa, OKRES_Z_KWOTAMI, kontekst=kontekst()
    )
    assert (dane.vat.napis(), dane.pit.napis(), dane.zdrowotna.napis(), dane.razem.napis()) == KWOTY_MARCA

    odp = klient.get(f"/ile-odlozyc?okres={OKRES_Z_KWOTAMI}")

    assert odp.status_code == 200, odp.text
    tekst = tekst_strony(odp)
    for napis in KWOTY_MARCA:
        assert napis in tekst

    kod, wyjscie = uruchom_cli(podmiot_web, capsys, "podatki", "ile-odlozyc", "--okres", OKRES_Z_KWOTAMI)

    assert kod == 0, wyjscie
    for napis in KWOTY_MARCA:
        assert napis in wyjscie
