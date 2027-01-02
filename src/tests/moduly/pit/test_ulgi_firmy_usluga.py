"""Zgłoszenia ulgi na prototyp w bazie SQLite: zapis, odmowy kontroli, cofnięcie i zajęcie ulgi w późniejszym roku.

Przykłady O2, O22 i odmowy z tabeli usługi z planu. Zgłoszenia, które wymagają listy wspólników, są w kroku z N10.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.pit import baza, usluga_ulgi, usluga_ulgi_firmy
from eliczydlo.moduly.pit.dane_ulgi import Ulga
from eliczydlo.moduly.pit.dane_ulgi_firmy import (
    CofnijZgloszenie,
    ZgloszeniePrototyp,
)
from eliczydlo.moduly.rdzen import usluga_zlozenia
from eliczydlo.moduly.rdzen.dane_zlozenia import WydanieDeklaracji
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "zgloszenia.sqlite")
    # Osoby testowe nie mają wierszy w tabeli osoba, więc klucz obcy tylko zapisuje numer.
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute("INSERT INTO podmiot (id, nip, data_rozpoczecia, utworzono) VALUES (1, '1234567890', '2020-01-01', '')")
    conn.commit()
    katalog = tmp_path / "pliki"
    katalog.mkdir()
    yield replace(kontekst_testowy(conn), katalog_plikow=katalog)
    conn.close()


def _zeznanie(k: Kontekst, rodzaj: str, rok: int) -> None:
    # Obliczenie bez śladu, jak po przeniesieniu: deklaracja wskazuje je numerem, a zeznanie zapisuje się przez usługę.
    kursor = k.conn.execute(
        'INSERT INTO obliczenie_zapisane (rodzaj, od, "do", osoba_id, wspolnik_id, pochodzenie, slad_json, utworzono) '
        "VALUES (?, ?, ?, NULL, NULL, 'przeniesione', NULL, '2026-12-31T22:30:00.000Z')",
        (rodzaj, f"{rok}-01-01", f"{rok}-12-31"),
    )
    k.conn.commit()
    assert kursor.lastrowid is not None
    usluga_zlozenia.wydaj_deklaracje(
        k,
        WydanieDeklaracji(
            rodzaj=rodzaj,
            okres=Okres.rok(rok),
            osoba_id=None,
            schemat=f"{rodzaj} testowy",
            nazwa_pliku="zeznanie.xml",
            tresc=b"<zeznanie/>",
            obliczenie=None,
            koryguje_id=None,
            powod_korekty=None,
            obliczenie_id=kursor.lastrowid,
        ),
    )


def _firma(k: Kontekst, forma: Forma, ksiega: Ksiega, opodatkowanie: Opodatkowanie) -> Kontekst:
    cechy = Cechy(forma=forma, ksiega=ksiega, opodatkowanie=opodatkowanie, vat=StatusVat.ZWOLNIONY)
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=cechy),),
    )
    return replace(k, firma=firma)


def _jdg(k: Kontekst) -> Kontekst:
    return _firma(k, Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA)


def _prototyp(
    rok: int = 2026,
    koszty_produkcji: str = "100000",
    koszty_wprowadzenia: str = "0",
    zwrocone: str = "0",
    zwolnione: str = "0",
    udzial: tuple[int | None, int | None] = (None, None),
) -> ZgloszeniePrototyp:
    return ZgloszeniePrototyp(
        rok=rok,
        wspolnik_id=None,
        koszty_produkcji=Decimal(koszty_produkcji),
        koszty_wprowadzenia=Decimal(koszty_wprowadzenia),
        zwrocone_lub_odliczone=Decimal(zwrocone),
        w_dochodzie_zwolnionym=Decimal(zwolnione),
        produkt_z_prac_br=True,
        udzial_licznik=udzial[0],
        udzial_mianownik=udzial[1],
    )


def test_zgloszenie_prototyp_zapisuje_zgloszenie(k: Kontekst) -> None:
    k = _jdg(k)
    wynik = usluga_ulgi_firmy.zglos_ulge(k, _prototyp())
    assert wynik.id > 0
    assert wynik.zdanie == "Zgłoszenie zapisano."
    assert baza.zgloszenie_czynne(k.conn, wynik.id)


def test_cofniecie_zdejmuje_zgloszenie_z_listy(k: Kontekst) -> None:
    k = _jdg(k)
    zapisane = usluga_ulgi_firmy.zglos_ulge(k, _prototyp())
    cofniecie = usluga_ulgi_firmy.cofnij_zgloszenie(k, CofnijZgloszenie(zapisane.id, "Pomyłka w kosztach."))
    assert not baza.zgloszenie_czynne(k.conn, zapisane.id)
    assert not baza.zgloszenie_czynne(k.conn, cofniecie.id)
    with pytest.raises(Odmowa) as blad:
        usluga_ulgi_firmy.cofnij_zgloszenie(k, CofnijZgloszenie(zapisane.id, "Drugi raz."))
    assert blad.value.kod == "pit.ulga_zgloszenie_brak"


UWAGA_ZEZNANIE = "Zeznanie za ten rok jest już zapisane. Zapisz je ponownie, żeby uwzględnić zmianę."


def test_bez_zeznania_uwagi_sa_puste(k: Kontekst) -> None:
    k = _jdg(k)
    assert usluga_ulgi_firmy.zglos_ulge(k, _prototyp(rok=2026)).uwagi == ()


# O21: zeznanie za rok zapisane, nowe zgłoszenie za ten rok przechodzi z uwagą o ponownym zapisie zeznania.
# Pierwsze czynne zgłoszenie tego samego rodzaju i roku nadal odmawia z `baza.jest_czynny`, więc O21 idzie po cofnięciu.
@pytest.mark.parametrize("rodzaj", ["PIT-36", "PIT-36L", "PIT-28"])
def test_zeznanie_zapisane_daje_uwage_przy_zgloszeniu(k: Kontekst, rodzaj: str) -> None:
    k = _jdg(k)
    _zeznanie(k, rodzaj, 2026)
    assert usluga_ulgi_firmy.zglos_ulge(k, _prototyp(rok=2026)).uwagi == (UWAGA_ZEZNANIE,)


def test_o21_zeznanie_potem_nowe_zgloszenie_z_uwaga(k: Kontekst) -> None:
    k = _jdg(k)
    pierwsze = usluga_ulgi_firmy.zglos_ulge(k, _prototyp(rok=2026))
    _zeznanie(k, "PIT-36", 2026)
    with pytest.raises(Odmowa) as blad:
        usluga_ulgi_firmy.zglos_ulge(k, _prototyp(rok=2026, koszty_produkcji="50000"))
    assert blad.value.kod == "baza.jest_czynny"
    usluga_ulgi_firmy.cofnij_zgloszenie(k, CofnijZgloszenie(pierwsze.id, "Nowe koszty."))
    nowe = usluga_ulgi_firmy.zglos_ulge(k, _prototyp(rok=2026, koszty_produkcji="50000"))
    assert nowe.uwagi == (UWAGA_ZEZNANIE,)


def test_zeznanie_innego_roku_nie_daje_uwagi(k: Kontekst) -> None:
    k = _jdg(k)
    _zeznanie(k, "PIT-36", 2025)
    assert usluga_ulgi_firmy.zglos_ulge(k, _prototyp(rok=2026)).uwagi == ()


def test_drugie_czynne_zgloszenie_tego_samego_roku_odmawia(k: Kontekst) -> None:
    k = _jdg(k)
    usluga_ulgi_firmy.zglos_ulge(k, _prototyp())
    with pytest.raises(Odmowa) as blad:
        usluga_ulgi_firmy.zglos_ulge(k, _prototyp())
    assert blad.value.kod == "baza.jest_czynny"


# O2: zgłoszenie za rok, z którego odliczono już w późniejszym roku, nie przechodzi ponownie.
def test_zgloszenie_uzyte_w_pozniejszym_roku_odmawia(k: Kontekst) -> None:
    k = _jdg(k)
    kwota_id = usluga_ulgi.zapisz_kwote_ulgi(k, Ulga.PROTOTYP, 2026, 2026, None, Decimal("3000"))
    usluga_ulgi.zapisz_odliczenie_ulgi(k, kwota_id, 2027, Decimal("1000"))
    with pytest.raises(Odmowa) as blad:
        usluga_ulgi_firmy.zglos_ulge(k, _prototyp(rok=2026))
    assert blad.value.kod == "pit.ulga_uzyta_pozniej"


# O10: po cofnięciu rozliczenia z późniejszego roku zgłoszenie za rok wcześniejszy przechodzi.
def test_po_cofnieciu_odliczenia_z_pozniejszego_roku_zgloszenie_przechodzi(k: Kontekst) -> None:
    k = _jdg(k)
    kwota_id = usluga_ulgi.zapisz_kwote_ulgi(k, Ulga.PROTOTYP, 2026, 2026, None, Decimal("3000"))
    odliczenie_id = usluga_ulgi.zapisz_odliczenie_ulgi(k, kwota_id, 2027, Decimal("1000"))
    usluga_ulgi.cofnij_odliczenie_ulgi(k, odliczenie_id, "Korekta rozliczenia.")
    assert usluga_ulgi_firmy.zglos_ulge(k, _prototyp(rok=2026)).id > 0


# O22: spółka z o.o. zgłasza prototyp, więc odmowa z CIT.
def test_spolka_zoo_nie_zglasza_ulgi_osobistej(k: Kontekst) -> None:
    k = _firma(k, Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT)
    with pytest.raises(Odmowa) as blad:
        usluga_ulgi_firmy.zglos_ulge(k, _prototyp())
    assert blad.value.kod == "pit.ulga_nie_dla_spolki"


# Spółka cywilna bez wspólnika nie ma czyją ulgę zapisać.
def test_spolka_cywilna_bez_wspolnika_odmawia(k: Kontekst) -> None:
    k = _firma(k, Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.U_WSPOLNIKOW)
    with pytest.raises(Odmowa) as blad:
        usluga_ulgi_firmy.zglos_ulge(k, _prototyp())
    assert blad.value.kod == "pit.ulga_wymaga_wspolnika"


# Na ryczałcie ulga na prototyp nie przysługuje, więc zgłoszenie odmawia już przy zapisie.
def test_ryczalt_odmawia_zgloszenia(k: Kontekst) -> None:
    k = _firma(k, Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT)
    with pytest.raises(Odmowa) as blad:
        usluga_ulgi_firmy.zglos_ulge(k, _prototyp())
    assert blad.value.kod == "pit.ulga_nie_na_ryczalcie"


def test_ujemny_koszt_odmawia(k: Kontekst) -> None:
    k = _jdg(k)
    with pytest.raises(Odmowa) as blad:
        usluga_ulgi_firmy.zglos_ulge(k, _prototyp(koszty_produkcji="-1"))
    assert blad.value.kod == "pit.ulga_kwota_ujemna"
    assert blad.value.pole == "koszty_produkcji"


def test_wylaczenia_wieksze_niz_koszty_odmawiaja(k: Kontekst) -> None:
    k = _jdg(k)
    with pytest.raises(Odmowa) as blad:
        usluga_ulgi_firmy.zglos_ulge(k, _prototyp(zwrocone="60000", zwolnione="50000"))
    assert blad.value.kod == "pit.ulga_koszty_za_male"


# Udział: w całości 1/1 albo licznik i mianownik razem, a pusty albo zły udział odmawia.
@pytest.mark.parametrize(
    ("udzial", "kod"),
    [
        pytest.param((1, None), "pit.ulga_zly_udzial", id="jedno-pole-puste"),
        pytest.param((2, 1), "pit.ulga_zly_udzial", id="licznik-wiekszy"),
        pytest.param((0, 4), "pit.ulga_zly_udzial", id="licznik-zerowy"),
    ],
)
def test_zly_udzial_odmawia(k: Kontekst, udzial: tuple[int | None, int | None], kod: str) -> None:
    k = _jdg(k)
    with pytest.raises(Odmowa) as blad:
        usluga_ulgi_firmy.zglos_ulge(k, _prototyp(udzial=udzial))
    assert blad.value.kod == kod


def test_udzial_1_na_4_zapisuje_sie(k: Kontekst) -> None:
    k = _jdg(k)
    assert usluga_ulgi_firmy.zglos_ulge(k, _prototyp(udzial=(1, 4))).id > 0
