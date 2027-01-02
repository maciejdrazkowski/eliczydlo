"""Wpłaty podatków: przypadki WP-01 do WP-13 i O-30 do O-38 z opisu kroku N10-1-24.

Wartości oczekiwane są przepisane z przykładów, nie policzone funkcją, którą testujemy. Zegar testowy to 31.12.2026.
Dane są fikcyjne, a kwoty bez podanej w przykładzie wartości (np. wpłata PIT roczny) dobrane tak, żeby sumy były czytelne.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen.dane_osoby import Adres, Rola, UdzialWspolnika, UstawWspolnikow, ZapiszOsobe
from eliczydlo.moduly.rdzen.dane_wplata_podatku import PodatekWplaty, ZapisanaWplata, ZapiszWplatePodatku
from eliczydlo.moduly.rdzen.dane_zapisy import CofnijWpis, TabelaWpisu, Wplata
from eliczydlo.moduly.rdzen.operacje_wplata_podatku import OPERACJE_WPLATA_PODATKU
from eliczydlo.moduly.rdzen.usluga_osoby import ustaw_wspolnikow, wspolnicy, zapisz_osobe
from eliczydlo.moduly.rdzen.usluga_wplata_podatku import zapisz_wplate_podatku
from eliczydlo.moduly.rdzen.usluga_zapisy import cofnij_wpis, wplata, wplaty
from eliczydlo.operacje.deklaracja import CofaOperacja, PoleWejscia
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

DZIS = date(2026, 12, 31)
BRAK_ADRESU = Adres(None, None, None, None, None, None, None, None)
PESEL_ANNY = "85030700009"
PESEL_BEATY = "44051401458"


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "wplata-podatku.sqlite")
    yield polaczenie
    polaczenie.close()


def _w_firmie(k: Kontekst, forma: Forma, opodatkowanie: Opodatkowanie, ksiega: Ksiega) -> Kontekst:
    # Firma działa od 2000 roku, bo przykłady płacą też za 2025 rok.
    cechy = Cechy(forma=forma, ksiega=ksiega, opodatkowanie=opodatkowanie, vat=StatusVat.CZYNNY)
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2000, 1, 1), do=None), cechy=cechy),),
    )
    return replace(k, firma=firma)


def _osoba(k: Kontekst, imie: str, pesel: str) -> int:
    return zapisz_osobe(
        k,
        ZapiszOsobe(
            id=None,
            imie=imie,
            nazwisko="Testowa",
            pesel=pesel,
            data_urodzenia=None,
            kobieta=None,
            nip=None,
            rola=Rola.WSPOLNIK,
            adres=BRAK_ADRESU,
            kod_urzedu_skarbowego=None,
        ),
    )


def _udzial(osoba_id: int, licznik: int, mianownik: int) -> UdzialWspolnika:
    return UdzialWspolnika(osoba_id=osoba_id, licznik=licznik, mianownik=mianownik, forma=Opodatkowanie.SKALA)


def _spolka(conn: sqlite3.Connection) -> tuple[Kontekst, int, int]:
    """Spółka cywilna z dwiema osobami po 1/2 od 2000 roku."""
    k = _w_firmie(kontekst_testowy(conn), Forma.SPOLKA_CYWILNA, Opodatkowanie.SKALA, Ksiega.KPIR)
    anna = _osoba(k, "Anna", PESEL_ANNY)
    beata = _osoba(k, "Beata", PESEL_BEATY)
    ustaw_wspolnikow(
        k,
        UstawWspolnikow(od=date(2000, 1, 1), wspolnicy=(_udzial(anna, 1, 2), _udzial(beata, 1, 2))),
    )
    return k, anna, beata


def _wspolnik_id(k: Kontekst, osoba_id: int, dzien: date) -> str:
    for wiersz in wspolnicy(k, dzien):
        if wiersz.osoba_id == osoba_id:
            return wiersz.id
    raise AssertionError("Na ten dzień nie ma wspólnika tej osoby.")


def _wplata(
    k: Kontekst,
    rodzaj: PodatekWplaty,
    okres: Okres,
    data: date,
    kwota: str,
    *,
    wspolnik_id: str | None = None,
    zwrot: bool = False,
) -> ZapisanaWplata:
    return zapisz_wplate_podatku(
        k,
        ZapiszWplatePodatku(
            rodzaj=rodzaj,
            okres=okres,
            data=data,
            kwota=Decimal(kwota),
            zwrot=zwrot,
            wspolnik_id=wspolnik_id,
            uwagi=None,
        ),
    )


def _suma(wiersze: tuple[Wplata, ...]) -> Decimal:
    return sum((wiersz.kwota for wiersz in wiersze), Decimal("0"))


def _pole(nazwa: str) -> PoleWejscia:
    operacja = OPERACJE_WPLATA_PODATKU[0]
    for pole in operacja.pola:
        if pole.nazwa == nazwa:
            return pole
    raise AssertionError(f"Brak pola {nazwa}.")


MAJ_2026 = Okres.miesiac(2026, 5)


def test_wp_01_czesc_zaliczki_wchodzi_do_sumy_wplat(conn: sqlite3.Connection) -> None:
    # Zaliczka 1 607,00 za maj 2026 i wpłata 607,00: suma wpłat to 607,00, a reszta zostaje po stronie zobowiązania.
    k = _w_firmie(kontekst_testowy(conn), Forma.JDG, Opodatkowanie.SKALA, Ksiega.KPIR)
    _wplata(k, PodatekWplaty.PIT_ZALICZKA, MAJ_2026, date(2026, 6, 20), "607.00")
    assert _suma(wplaty(k, "pit_zaliczka", 2026)) == Decimal("607.00")


def test_wp_02_cofniecie_wplaty_wraca_do_zera(conn: sqlite3.Connection) -> None:
    k = _w_firmie(kontekst_testowy(conn), Forma.JDG, Opodatkowanie.SKALA, Ksiega.KPIR)
    wpis = _wplata(k, PodatekWplaty.PIT_ZALICZKA, MAJ_2026, date(2026, 6, 20), "607.00")
    cofnij_wpis(k, CofnijWpis(tabela=TabelaWpisu.WPLATA, wpis_id=wpis.id, powod="Wpisana omyłkowo."))
    assert _suma(wplaty(k, "pit_zaliczka", 2026)) == Decimal("0.00")


def test_wp_03_spolka_cywilna_zaliczka_bez_wspolnika_odmowa(conn: sqlite3.Connection) -> None:
    k, _, _ = _spolka(conn)
    with pytest.raises(Odmowa) as blad:
        _wplata(k, PodatekWplaty.PIT_ZALICZKA, MAJ_2026, date(2026, 6, 20), "607.00")
    assert blad.value.kod == "rdzen.wplata_brak_wspolnika"
    assert wplaty(k, "pit_zaliczka", 2026) == ()


def test_spolka_cywilna_zaliczka_ze_wspolnikiem_zapisuje_osobe(conn: sqlite3.Connection) -> None:
    # Odwrotna strona WP-03: wpłata wspólnika ma jego osobę i nie widać jej u firmy.
    k, anna, _ = _spolka(conn)
    wspolnik = _wspolnik_id(k, anna, DZIS)
    _wplata(k, PodatekWplaty.PIT_ZALICZKA, MAJ_2026, date(2026, 6, 20), "607.00", wspolnik_id=wspolnik)
    assert _suma(wplaty(k, "pit_zaliczka", 2026, osoba_id=anna)) == Decimal("607.00")
    assert wplaty(k, "pit_zaliczka", 2026) == ()


def test_wybor_wspolnika_zawiera_tego_kto_odszedl_w_okresie(conn: sqlite3.Connection) -> None:
    # Przypadek z recenzji: wspólnik Anna odeszla 15.05.2027, a zaliczka za maj 2027 ma dzień okresu 31.05.2027.
    # Beata ma dwa okna w roku, bo od 16.05.2027 zostaje sama, i na liście jest tylko raz.
    k, anna, beata = _spolka(conn)
    wspolnik_anny = _wspolnik_id(k, anna, DZIS)
    ustaw_wspolnikow(
        k,
        UstawWspolnikow(od=date(2027, 5, 16), wspolnicy=(_udzial(beata, 1, 1),)),
    )
    wybory = _pole("wspolnik_id").wybory
    assert wybory is not None
    ids = [wspolnik_id for wspolnik_id, _ in wybory(k, date(2027, 5, 31))]
    assert len(ids) == 2
    assert wspolnik_anny in ids


def test_wp_04_vat_ze_wspolnikiem_odmowa(conn: sqlite3.Connection) -> None:
    k, anna, _ = _spolka(conn)
    wspolnik = _wspolnik_id(k, anna, DZIS)
    with pytest.raises(Odmowa) as blad:
        _wplata(k, PodatekWplaty.VAT, MAJ_2026, date(2026, 6, 20), "500.00", wspolnik_id=wspolnik)
    assert blad.value.kod == "rdzen.wplata_wspolnik_zbedny"
    assert wplaty(k, "vat", 2026) == ()


def test_wp_04_vat_bez_wspolnika_zapisuje_bez_osoby(conn: sqlite3.Connection) -> None:
    k, _, _ = _spolka(conn)
    _wplata(k, PodatekWplaty.VAT, MAJ_2026, date(2026, 6, 20), "500.00")
    wiersze = wplaty(k, "vat", 2026)
    assert _suma(wiersze) == Decimal("500.00")
    assert [wiersz.osoba_id for wiersz in wiersze] == [None]


def test_wp_05_zaplata_przed_rokiem_odmowa(conn: sqlite3.Connection) -> None:
    k = _w_firmie(kontekst_testowy(conn), Forma.JDG, Opodatkowanie.SKALA, Ksiega.KPIR)
    with pytest.raises(Odmowa) as blad:
        _wplata(k, PodatekWplaty.PIT_ZALICZKA, Okres.miesiac(2026, 1), date(2025, 12, 31), "607.00")
    assert blad.value.kod == "rdzen.wplata_przed_rokiem"
    assert wplaty(k, "pit_zaliczka", 2026) == ()


def test_wp_05_pierwszego_stycznia_zapis_przyjety(conn: sqlite3.Connection) -> None:
    k = _w_firmie(kontekst_testowy(conn), Forma.JDG, Opodatkowanie.SKALA, Ksiega.KPIR)
    _wplata(k, PodatekWplaty.PIT_ZALICZKA, Okres.miesiac(2026, 1), date(2026, 1, 1), "607.00")
    assert _suma(wplaty(k, "pit_zaliczka", 2026)) == Decimal("607.00")


def test_wp_06_data_z_przyszlosci_odmowa(conn: sqlite3.Connection) -> None:
    k = _w_firmie(kontekst_testowy(conn), Forma.JDG, Opodatkowanie.SKALA, Ksiega.KPIR)
    with pytest.raises(Odmowa) as blad:
        _wplata(k, PodatekWplaty.PIT_ZALICZKA, MAJ_2026, date(2027, 1, 1), "607.00")
    assert blad.value.kod == "rdzen.wplata_z_przyszlosci"


def test_wp_07_pit_roczny_za_2025_ma_okres_grudzien(conn: sqlite3.Connection) -> None:
    k = _w_firmie(kontekst_testowy(conn), Forma.JDG, Opodatkowanie.SKALA, Ksiega.KPIR)
    _wplata(k, PodatekWplaty.PIT_ROCZNY, Okres.rok(2025), date(2026, 4, 30), "1000.00")
    assert [wiersz.okres for wiersz in wplaty(k, "pit_roczny", 2025)] == ["2025-12"]


def test_wp_08_zwrot_vat_zmniejsza_sume(conn: sqlite3.Connection) -> None:
    k = _w_firmie(kontekst_testowy(conn), Forma.JDG, Opodatkowanie.SKALA, Ksiega.KPIR)
    _wplata(k, PodatekWplaty.VAT, MAJ_2026, date(2026, 6, 20), "500.00")
    _wplata(k, PodatekWplaty.VAT, MAJ_2026, date(2026, 8, 10), "200.00", zwrot=True)
    assert _suma(wplaty(k, "vat", 2026)) == Decimal("300.00")


@pytest.mark.parametrize(
    ("rodzaj", "okres"),
    [
        pytest.param(PodatekWplaty.PIT_ZALICZKA, MAJ_2026, id="pit-zaliczka"),
        pytest.param(PodatekWplaty.PIT_ZALICZKA_ODSETKI, MAJ_2026, id="pit-zaliczka-odsetki"),
        pytest.param(PodatekWplaty.PIT_ROCZNY, Okres.rok(2025), id="pit-roczny"),
        pytest.param(PodatekWplaty.PIT_DANINA, Okres.rok(2025), id="pit-danina"),
        pytest.param(PodatekWplaty.RYCZALT, MAJ_2026, id="ryczalt"),
        pytest.param(PodatekWplaty.RYCZALT_ROCZNY, Okres.rok(2025), id="ryczalt-roczny"),
    ],
)
def test_wp_09_spolka_zoo_nie_placi_pit_danina_ani_ryczaltu_firmy(
    conn: sqlite3.Connection, rodzaj: PodatekWplaty, okres: Okres
) -> None:
    k = _w_firmie(kontekst_testowy(conn), Forma.SPOLKA_ZOO, Opodatkowanie.CIT, Ksiega.KSIEGI_RACHUNKOWE)
    with pytest.raises(Odmowa) as blad:
        _wplata(k, rodzaj, okres, date(2026, 6, 20), "607.00")
    assert blad.value.kod == "rdzen.wplata_nie_dla_spolki"
    assert blad.value.pole == "rodzaj"


@pytest.mark.parametrize(
    ("rodzaj", "kod_wplaty"),
    [
        pytest.param(PodatekWplaty.PIT4, "pit4", id="pit4"),
        pytest.param(PodatekWplaty.PIT8AR, "pit8ar", id="pit8ar"),
        pytest.param(PodatekWplaty.VAT, "vat", id="vat"),
    ],
)
def test_wp_09_spolka_zoo_zaplaca_pit4_pit8ar_i_vat(
    conn: sqlite3.Connection, rodzaj: PodatekWplaty, kod_wplaty: str
) -> None:
    k = _w_firmie(kontekst_testowy(conn), Forma.SPOLKA_ZOO, Opodatkowanie.CIT, Ksiega.KSIEGI_RACHUNKOWE)
    _wplata(k, rodzaj, MAJ_2026, date(2026, 6, 20), "300.00")
    wiersze = wplaty(k, kod_wplaty, 2026)
    assert _suma(wiersze) == Decimal("300.00")
    assert [wiersz.osoba_id for wiersz in wiersze] == [None]


def test_wp_10_formularz_ma_puste_data_i_kwota() -> None:
    # Ekran Rozliczenie podaje kwotę w adresie, a sam formularz zaczyna z pustymi polami.
    assert _pole("data").podstaw is None
    assert _pole("kwota").podstaw is None


def test_wp_11_wynik_ma_id_i_tabele_wplata_a_cofniecie_idzie_do_wpis_cofnij(conn: sqlite3.Connection) -> None:
    k = _w_firmie(kontekst_testowy(conn), Forma.JDG, Opodatkowanie.SKALA, Ksiega.KPIR)
    wynik = _wplata(k, PodatekWplaty.PIT_ZALICZKA, MAJ_2026, date(2026, 6, 20), "607.00")
    assert wynik.tabela is TabelaWpisu.WPLATA
    zapis = wplata(k, wynik.id)
    assert zapis is not None
    assert zapis.kwota == Decimal("607.00")
    operacja = OPERACJE_WPLATA_PODATKU[0]
    assert operacja.cofa_operacja == CofaOperacja("rdzen.wpis_cofnij", "wpis_id", "id", (("tabela", "tabela"),))


def test_wp_12_danina_za_2025_ma_okres_grudzien_2025(conn: sqlite3.Connection) -> None:
    k = _w_firmie(kontekst_testowy(conn), Forma.JDG, Opodatkowanie.SKALA, Ksiega.KPIR)
    _wplata(k, PodatekWplaty.PIT_DANINA, Okres.rok(2025), date(2026, 4, 30), "1000.00")
    wiersze = wplaty(k, "pit_danina", 2025)
    assert [(wiersz.rodzaj, wiersz.okres) for wiersz in wiersze] == [("pit_danina", "2025-12")]


def test_wp_13_zaliczka_i_odsetki_to_dwie_wplaty(conn: sqlite3.Connection) -> None:
    k = _w_firmie(kontekst_testowy(conn), Forma.JDG, Opodatkowanie.SKALA, Ksiega.KPIR)
    _wplata(k, PodatekWplaty.PIT_ZALICZKA, MAJ_2026, date(2026, 6, 20), "1607.00")
    _wplata(k, PodatekWplaty.PIT_ZALICZKA_ODSETKI, MAJ_2026, date(2026, 6, 20), "12.00")
    assert _suma(wplaty(k, "pit_zaliczka", 2026)) == Decimal("1607.00")
    assert _suma(wplaty(k, "pit_zaliczka_odsetki", 2026)) == Decimal("12.00")


def test_o_30_zmiana_udzialu_zostawia_wplaty_przy_osobie(conn: sqlite3.Connection) -> None:
    # Zmiana udziału tworzy nowego wspólnika, ale wpłaty sumują się po osobie: 6 × 1 000 zł przed i 6 × 1 000 zł po.
    k, anna, beata = _spolka(conn)
    stary = _wspolnik_id(k, anna, date(2026, 3, 1))
    for miesiac in range(1, 7):
        _wplata(
            k,
            PodatekWplaty.PIT_ZALICZKA,
            Okres.miesiac(2026, miesiac),
            date(2026, miesiac, 28),
            "1000.00",
            wspolnik_id=stary,
        )
    ustaw_wspolnikow(
        k,
        UstawWspolnikow(od=date(2026, 7, 1), wspolnicy=(_udzial(anna, 1, 4), _udzial(beata, 3, 4))),
    )
    nowy = _wspolnik_id(k, anna, date(2026, 7, 1))
    assert nowy != stary
    for miesiac in range(7, 13):
        _wplata(
            k,
            PodatekWplaty.PIT_ZALICZKA,
            Okres.miesiac(2026, miesiac),
            date(2026, miesiac, 28),
            "1000.00",
            wspolnik_id=nowy,
        )
    wiersze = wplaty(k, "pit_zaliczka", 2026, osoba_id=anna)
    assert len(wiersze) == 12
    assert _suma(wiersze) == Decimal("12000.00")


def test_o_31_wplata_i_cofniecie_przez_wpis_cofnij(conn: sqlite3.Connection) -> None:
    k = _w_firmie(kontekst_testowy(conn), Forma.JDG, Opodatkowanie.SKALA, Ksiega.KPIR)
    wpis = _wplata(k, PodatekWplaty.PIT_ZALICZKA, MAJ_2026, date(2026, 6, 20), "607.00")
    assert _suma(wplaty(k, "pit_zaliczka", 2026)) == Decimal("607.00")
    cofnij_wpis(k, CofnijWpis(tabela=TabelaWpisu.WPLATA, wpis_id=wpis.id, powod="Pomyłka w kwocie."))
    assert _suma(wplaty(k, "pit_zaliczka", 2026)) == Decimal("0.00")


def test_o_32_vat_za_trzeci_kwartal_ma_okres_wrzesien(conn: sqlite3.Connection) -> None:
    k = _w_firmie(kontekst_testowy(conn), Forma.JDG, Opodatkowanie.SKALA, Ksiega.KPIR)
    _wplata(k, PodatekWplaty.VAT, Okres.kwartal(2026, 3), date(2026, 10, 20), "400.00")
    assert [wiersz.okres for wiersz in wplaty(k, "vat", 2026)] == ["2026-09"]


def test_o_33_pit_roczny_za_2025_zaplacony_w_kwietniu_ma_okres_grudzien(conn: sqlite3.Connection) -> None:
    k = _w_firmie(kontekst_testowy(conn), Forma.JDG, Opodatkowanie.SKALA, Ksiega.KPIR)
    _wplata(k, PodatekWplaty.PIT_ROCZNY, Okres.rok(2025), date(2026, 4, 20), "1000.00")
    assert [wiersz.okres for wiersz in wplaty(k, "pit_roczny", 2025)] == ["2025-12"]


def test_o_34_zwrot_vat_500_daje_minus_500(conn: sqlite3.Connection) -> None:
    k = _w_firmie(kontekst_testowy(conn), Forma.JDG, Opodatkowanie.SKALA, Ksiega.KPIR)
    wynik = _wplata(k, PodatekWplaty.VAT, MAJ_2026, date(2026, 6, 20), "500.00", zwrot=True)
    assert wynik.kwota == Decimal("-500.00")
    assert _suma(wplaty(k, "vat", 2026)) == Decimal("-500.00")


def test_o_35_zaliczka_za_styczen_z_data_grudnia_poprzedniego_roku_odmowa(conn: sqlite3.Connection) -> None:
    k = _w_firmie(kontekst_testowy(conn), Forma.JDG, Opodatkowanie.SKALA, Ksiega.KPIR)
    with pytest.raises(Odmowa) as blad:
        _wplata(k, PodatekWplaty.PIT_ZALICZKA, Okres.miesiac(2026, 1), date(2025, 12, 31), "607.00")
    assert blad.value.kod == "rdzen.wplata_przed_rokiem"


def test_o_36_data_1_stycznia_2027_odmowa_z_przyszlosci(conn: sqlite3.Connection) -> None:
    k = _w_firmie(kontekst_testowy(conn), Forma.JDG, Opodatkowanie.SKALA, Ksiega.KPIR)
    with pytest.raises(Odmowa) as blad:
        _wplata(k, PodatekWplaty.PIT_ZALICZKA, MAJ_2026, date(2027, 1, 1), "607.00")
    assert blad.value.kod == "rdzen.wplata_z_przyszlosci"


def test_o_39_wspolnik_w_jdg_odmowa_i_nic_nie_zapisuje(conn: sqlite3.Connection) -> None:
    # JDG nie ma wspólnika, więc wskazany wspólnik to odmowa, a nie cicho pominięcie.
    k = _w_firmie(kontekst_testowy(conn), Forma.JDG, Opodatkowanie.SKALA, Ksiega.KPIR)
    with pytest.raises(Odmowa) as blad:
        _wplata(k, PodatekWplaty.PIT_ZALICZKA, MAJ_2026, date(2026, 6, 20), "607.00", wspolnik_id="1")
    assert (blad.value.kod, blad.value.pole) == ("rdzen.wplata_wspolnik_zbedny", "wspolnik_id")
    assert wplaty(k, "pit_zaliczka", 2026) == ()


def test_o_40_wspolnik_w_spolce_zoo_odmowa_i_nic_nie_zapisuje(conn: sqlite3.Connection) -> None:
    k = _w_firmie(kontekst_testowy(conn), Forma.SPOLKA_ZOO, Opodatkowanie.CIT, Ksiega.KSIEGI_RACHUNKOWE)
    with pytest.raises(Odmowa) as blad:
        _wplata(k, PodatekWplaty.VAT, MAJ_2026, date(2026, 6, 20), "500.00", wspolnik_id="1")
    assert (blad.value.kod, blad.value.pole) == ("rdzen.wplata_wspolnik_zbedny", "wspolnik_id")
    assert wplaty(k, "vat", 2026) == ()


def test_o_39_srodowisko_zoo_placi_za_siebie_bez_wspolnika(conn: sqlite3.Connection) -> None:
    # Przypadek z recenzji: opłata za środowisko za rok 2025 zapłacona 20.03.2026 przez spółkę z o.o. Spółka płaci ją sama.
    k = _w_firmie(kontekst_testowy(conn), Forma.SPOLKA_ZOO, Opodatkowanie.CIT, Ksiega.KSIEGI_RACHUNKOWE)
    wynik = _wplata(k, PodatekWplaty.SRODOWISKO, Okres.rok(2025), date(2026, 3, 20), "900.00")
    assert wynik.rodzaj is PodatekWplaty.SRODOWISKO
    assert wynik.okres == "2025-12"
    assert [(w.rodzaj, w.osoba_id) for w in wplaty(k, "srodowisko", 2025)] == [("srodowisko", None)]


def test_o_37_rodzaj_nie_ma_zus_spoleczne() -> None:
    # Pole rodzaj ma dokładnie rodzaje z PodatekWplaty, a składki ZUS idą przez zus.wplata_zapisz.
    nazwy = _pole("rodzaj").nazwy
    assert {rodzaj.name for rodzaj, _ in nazwy} == {rodzaj.name for rodzaj in PodatekWplaty}
    assert "ZUS_SPOLECZNE" not in PodatekWplaty.__members__


def test_o_38_spolka_cywilna_ryczalt_bez_wspolnika_i_vat_ze_wspolnikiem(conn: sqlite3.Connection) -> None:
    k, anna, _ = _spolka(conn)
    with pytest.raises(Odmowa) as blad_ryczaltu:
        _wplata(k, PodatekWplaty.RYCZALT, MAJ_2026, date(2026, 6, 20), "300.00")
    assert blad_ryczaltu.value.kod == "rdzen.wplata_brak_wspolnika"
    with pytest.raises(Odmowa) as blad_vat:
        _wplata(
            k,
            PodatekWplaty.VAT,
            MAJ_2026,
            date(2026, 6, 20),
            "300.00",
            wspolnik_id=_wspolnik_id(k, anna, DZIS),
        )
    assert blad_vat.value.kod == "rdzen.wplata_wspolnik_zbedny"
