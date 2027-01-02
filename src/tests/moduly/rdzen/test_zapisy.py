"""Zapisy rdzenia: oświadczenia, kwoty wpisane, wpłaty, ustawienia i cofanie wpisów.

Wartości w testach pochodzą z opisu zapisów. Migracja i odmowy bazy są sprawdzane na schemacie
z migracjami programu.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen.dane_zapisy import (
    CofnietyWpis,
    CofnijWpis,
    RODZAJE_WPLAT,
    NowaWplata,
    PokazWpisy,
    RodzajWplaty,
    RodzajZapisu,
    TabelaWpisu,
)
from eliczydlo.moduly.rdzen.usluga_zapisy import (
    cofnij_kwote,
    cofnij_oswiadczenie,
    cofnij_wplate,
    cofnij_wpis,
    kwota_wpisana,
    kwoty_wpisane,
    oswiadczenia,
    oswiadczenie,
    oswiadczenie_na_dzien,
    podglad_cofniecia_wpisu,
    wpisy,
    wpisz_kwote,
    wplata,
    wplaty,
    zakoncz_ustawienie,
    zapisz_oswiadczenie,
    zapisz_wplate,
    zmien_ustawienie,
    ustawienie_na,
)
from eliczydlo.silnik.dziennik import wpisy_polecenia
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from tests.atrapy.kontekst import ID_POLECENIA_TESTOWY, baza_testowa, kontekst_testowy

ROK_2026 = Okres(date(2026, 1, 1), date(2026, 12, 31))
# Zegar testowy to 31.12.2026 23:30 w Warszawie, więc dziś jest 31.12.2026.
DZIS = date(2026, 12, 31)
CHWILA = "2026-12-31T22:30:00.000Z"


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "zapisy.sqlite")
    yield polaczenie
    polaczenie.close()


def _osoba(conn: sqlite3.Connection, rola: str = "wspolnik") -> int:
    kursor = conn.execute(
        "INSERT INTO osoba (imie, nazwisko, rola, utworzono) VALUES (?, ?, ?, ?)",
        ("Anna", "Testowa", rola, CHWILA),
    )
    assert kursor.lastrowid is not None
    return kursor.lastrowid


def test_oswiadczenie_zapisane_ma_koniec_okresu(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    oswiadczenie_id = zapisz_oswiadczenie(k, "pit.forma", "forma", ROK_2026, "tak", None)
    wpis = oswiadczenie(k, "pit.forma", "forma", ROK_2026)
    assert wpis is not None
    assert wpis.id == oswiadczenie_id
    assert (wpis.od, wpis.do, wpis.wartosc) == (date(2026, 1, 1), date(2026, 12, 31), "tak")


def test_zapis_oswiadczenia_idzie_do_dziennika(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    zapisz_oswiadczenie(k, "pit.forma", "forma", ROK_2026, "tak", None)
    wpisy_dziennika = wpisy_polecenia(conn, ID_POLECENIA_TESTOWY)
    assert [(w.operacja, w.tabela) for w in wpisy_dziennika] == [("rdzen.zapisz_oswiadczenie", "oswiadczenie")]


def test_drugi_czynny_taki_sam_wpis_odmawia(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    zapisz_oswiadczenie(k, "pit.forma", "forma", ROK_2026, "tak", None)
    with pytest.raises(Odmowa) as blad:
        zapisz_oswiadczenie(k, "pit.forma", "forma", ROK_2026, "nie", None)
    assert blad.value.kod == "baza.jest_czynny"
    assert blad.value.co_dalej == "Cofnij wpis na liście wpisów."


def test_pusta_wartosc_odmawia_bez_zapisu(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    with pytest.raises(Odmowa) as blad:
        zapisz_oswiadczenie(k, "pit.forma", "forma", ROK_2026, "   ", None)
    assert (blad.value.kod, blad.value.pole) == ("rdzen.pusta_wartosc", "wartosc")
    assert oswiadczenia(k, "pit.forma", ROK_2026) == ()
    assert wpisy_polecenia(conn, ID_POLECENIA_TESTOWY) == ()


def test_oswiadczenia_zachodza_na_okres_po_od_i_id(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    pozny = zapisz_oswiadczenie(
        k, "pit.forma", "pozny", Okres(date(2026, 6, 1), date(2026, 12, 31)), "tak", None
    )
    wczesny = zapisz_oswiadczenie(
        k, "pit.forma", "wczesny", Okres(date(2026, 1, 1), date(2026, 3, 31)), "nie", None
    )
    zapisz_oswiadczenie(k, "vat.forma", "inny_rodzaj", ROK_2026, "tak", None)
    zapisz_oswiadczenie(k, "pit.forma", "stary", Okres(date(2025, 1, 1), date(2025, 12, 31)), "tak", None)
    assert [o.id for o in oswiadczenia(k, "pit.forma", ROK_2026)] == [wczesny, pozny]


def test_dwa_nakladajace_sie_oswiadczenia_odmawiaja_a_brak_to_none(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    dzien = date(2026, 6, 1)
    assert oswiadczenie_na_dzien(k, "pit.forma", None, dzien) is None
    zapisz_oswiadczenie(k, "pit.forma", "forma", ROK_2026, "tak", None)
    assert oswiadczenie_na_dzien(k, "pit.forma", None, dzien) == "tak"
    zapisz_oswiadczenie(k, "pit.forma", "inna", ROK_2026, "nie", None)
    with pytest.raises(Odmowa) as blad:
        oswiadczenie_na_dzien(k, "pit.forma", None, dzien)
    assert blad.value.kod == "rdzen.oswiadczenie_niejednoznaczne"


def test_cofniecie_oswiadczenia_wymaga_powodu_i_czynnego_wpisu(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    oswiadczenie_id = zapisz_oswiadczenie(k, "pit.forma", "forma", ROK_2026, "tak", None)
    with pytest.raises(Odmowa) as blad:
        cofnij_oswiadczenie(k, oswiadczenie_id, "   ")
    assert (blad.value.kod, blad.value.pole) == ("rdzen.powod_pusty", "powod")
    cofnij_oswiadczenie(k, oswiadczenie_id, "Pomyłka w formie.")
    assert oswiadczenie(k, "pit.forma", "forma", ROK_2026) is None
    with pytest.raises(Odmowa) as drugi:
        cofnij_oswiadczenie(k, oswiadczenie_id, "Drugi raz.")
    assert (drugi.value.kod, drugi.value.pole) == ("rdzen.wpisu_nie_ma", "wpis_id")
    zapisz_oswiadczenie(k, "pit.forma", "forma", ROK_2026, "nie", None)


def test_kwota_firmy_i_osoby_sa_osobno(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    osoba_id = _osoba(conn)
    wpisz_kwote(k, "pit.skladki", "zdrowotna", ROK_2026, Decimal("1234.56"), "ręcznie")
    wpisz_kwote(k, "pit.skladki", "zdrowotna", ROK_2026, Decimal("300.00"), "ręcznie", osoba_id)
    assert kwota_wpisana(k, "pit.skladki", "zdrowotna", ROK_2026) == Decimal("1234.56")
    assert kwota_wpisana(k, "pit.skladki", "zdrowotna", ROK_2026, osoba_id) == Decimal("300.00")
    assert [w.kwota for w in kwoty_wpisane(k, "pit.skladki", ROK_2026)] == [Decimal("1234.56")]
    assert [w.kwota for w in kwoty_wpisane(k, "pit.skladki", ROK_2026, osoba_id)] == [Decimal("300.00")]


def test_ulamek_grosza_w_kwocie_odmawia(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    with pytest.raises(Odmowa) as blad:
        wpisz_kwote(k, "pit.skladki", "zdrowotna", ROK_2026, Decimal("0.005"), "ręcznie")
    assert (blad.value.kod, blad.value.pole) == ("rdzen.kwota_grosze", "kwota")
    assert blad.value.co_dalej == "Podaj najwyżej dwa miejsca po przecinku."
    assert kwoty_wpisane(k, "pit.skladki", ROK_2026) == ()


def test_cofniecie_kwoty_zdejmuje_ja_z_listy(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    kwota_id = wpisz_kwote(k, "pit.skladki", "zdrowotna", ROK_2026, Decimal("80.00"), "ręcznie")
    cofnij_kwote(k, kwota_id, "Zła kwota.")
    assert kwota_wpisana(k, "pit.skladki", "zdrowotna", ROK_2026) is None


def test_wplata_sumuje_sie_po_roku_i_rozdziela_osoby(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    osoba_id = _osoba(conn)
    pierwsza = zapisz_wplate(k, NowaWplata("zus_zdrowotna", DZIS, "2026-11", Decimal("500.00")))
    druga = zapisz_wplate(k, NowaWplata("zus_zdrowotna", DZIS, "2026-12", Decimal("250.50")))
    zapisz_wplate(k, NowaWplata("zus_zdrowotna", DZIS, "2026-12", Decimal("90.00"), osoba_id=osoba_id))
    firmy = wplaty(k, "zus_zdrowotna", 2026)
    assert [w.id for w in firmy] == [pierwsza, druga]
    assert sum(w.kwota for w in firmy) == Decimal("750.50")
    assert [w.kwota for w in wplaty(k, "zus_zdrowotna", 2026, osoba_id)] == [Decimal("90.00")]
    assert wplata(k, pierwsza) is not None


def test_zwrot_zapisuje_minus_pod_tym_samym_rodzajem_i_okresem(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    zapisz_wplate(k, NowaWplata("zus_zdrowotna", DZIS, "2026-11", Decimal("500.00")))
    zwrot_id = zapisz_wplate(k, NowaWplata("zus_zdrowotna", DZIS, "2026-11", Decimal("100.00"), zwrot=True))
    zwrot = wplata(k, zwrot_id)
    assert zwrot is not None
    assert (zwrot.kwota, zwrot.okres, zwrot.rodzaj) == (Decimal("-100.00"), "2026-11", "zus_zdrowotna")
    assert sum(w.kwota for w in wplaty(k, "zus_zdrowotna", 2026)) == Decimal("400.00")


@pytest.mark.parametrize("rodzaj", ["vat", "pcc:12", "podatek_lokalny:3:1"])
def test_rodzaj_z_wykazu_i_skladany_przechodzi(conn: sqlite3.Connection, rodzaj: str) -> None:
    k = kontekst_testowy(conn)
    zapisz_wplate(k, NowaWplata(rodzaj, DZIS, "2026-11", Decimal("10.00")))
    assert [w.rodzaj for w in wplaty(k, rodzaj, 2026)] == [rodzaj]


@pytest.mark.parametrize("rodzaj", ["nieznany", "PIT_ROCZNY", "pcc:0", "pcc:", "podatek_lokalny:3"])
def test_rodzaj_spoza_wykazu_odmawia(conn: sqlite3.Connection, rodzaj: str) -> None:
    k = kontekst_testowy(conn)
    with pytest.raises(Odmowa) as blad:
        zapisz_wplate(k, NowaWplata(rodzaj, DZIS, "2026-11", Decimal("10.00")))
    assert (blad.value.kod, blad.value.pole) == ("rdzen.wplata_rodzaj", "rodzaj")


@pytest.mark.parametrize(
    ("kwota", "kod"),
    [
        (Decimal("0.00"), "rdzen.kwota_zero"),
        (Decimal("-5.00"), "rdzen.kwota_zero"),
        (Decimal("0.001"), "rdzen.kwota_grosze"),
    ],
)
def test_kwota_wplaty_musi_byc_dodatnia_w_groszach(conn: sqlite3.Connection, kwota: Decimal, kod: str) -> None:
    k = kontekst_testowy(conn)
    with pytest.raises(Odmowa) as blad:
        zapisz_wplate(k, NowaWplata("vat", DZIS, "2026-11", kwota))
    assert blad.value.kod == kod


def test_data_wplaty_nie_moze_byc_z_przyszlosci(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    with pytest.raises(Odmowa) as blad:
        zapisz_wplate(k, NowaWplata("vat", date(2027, 1, 1), "2026-12", Decimal("10.00")))
    assert (blad.value.kod, blad.value.pole) == ("rdzen.wplata_z_przyszlosci", "data")
    zapisz_wplate(k, NowaWplata("vat", DZIS, "2026-12", Decimal("10.00")))


def test_storno_wplaty_i_drugie_storno_odrzuca_baza(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    wplata_id = zapisz_wplate(k, NowaWplata("zus_zdrowotna", DZIS, "2026-11", Decimal("500.00")))
    storno_id = cofnij_wplate(k, wplata_id, "Wpisano dwa razy.")
    assert wplata(k, wplata_id) is None
    storno = next(w for w in wplaty(k, "zus_zdrowotna", 2026) if w.id == storno_id)
    assert (storno.kwota, storno.rodzaj_zapisu, storno.koryguje_id) == (
        Decimal("-500.00"),
        RodzajZapisu.STORNO,
        wplata_id,
    )
    assert sum(w.kwota for w in wplaty(k, "zus_zdrowotna", 2026)) == Decimal("0")
    with pytest.raises(Odmowa) as blad:
        cofnij_wplate(k, wplata_id, "Drugi raz.")
    assert blad.value.kod == "baza.podmiana"


def test_lista_wpisow_uwaga_gdy_filtr_nic_nie_zostawia(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    pusta = wpisy(k, PokazWpisy(TabelaWpisu.WPLATA, ROK_2026))
    assert (pusta.wiersze, pusta.uwagi) == ((), ())
    zapisz_wplate(k, NowaWplata("zus_zdrowotna", DZIS, "2026-11", Decimal("500.00")))
    poza_okresem = wpisy(k, PokazWpisy(TabelaWpisu.WPLATA, Okres(date(2025, 1, 1), date(2025, 12, 31))))
    assert (poza_okresem.wiersze, poza_okresem.uwagi) == ((), ("Żaden wpis nie pasuje do filtra.",))
    lista = wpisy(k, PokazWpisy(TabelaWpisu.WPLATA, ROK_2026))
    assert [w.wartosc for w in lista.wiersze] == ["500,00"]


def test_cofniecie_wplaty_z_listy_przez_wpis(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    wplata_id = zapisz_wplate(k, NowaWplata("zus_zdrowotna", DZIS, "2026-11", Decimal("500.00")))
    polecenie = CofnijWpis(TabelaWpisu.WPLATA, wplata_id, "Zła kwota.")
    podglad = podglad_cofniecia_wpisu(k, polecenie)
    assert (podglad.rodzaj, podglad.okres, podglad.wartosc) == ("zus_zdrowotna", "2026-11", "500,00")
    assert cofnij_wpis(k, polecenie) == CofnietyWpis(id=wplata_id)
    assert wpisy(k, PokazWpisy(TabelaWpisu.WPLATA, ROK_2026)).wiersze == ()
    with pytest.raises(Odmowa) as blad:
        cofnij_wpis(k, polecenie)
    assert (blad.value.kod, blad.value.pole) == ("rdzen.wpisu_nie_ma", "wpis_id")


def test_ustawienie_zmienia_od_dnia_i_konczy_sie_w_dniu(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    zmien_ustawienie(k, "pit.stawka", "12", date(2026, 1, 1))
    zmien_ustawienie(k, "pit.stawka", "17", date(2026, 7, 1))
    assert ustawienie_na(k, "pit.stawka", date(2026, 6, 30)) == "12"
    assert ustawienie_na(k, "pit.stawka", date(2026, 7, 1)) == "17"
    assert ustawienie_na(k, "pit.stawka", date(2025, 12, 31)) is None
    zakoncz_ustawienie(k, "pit.stawka", date(2026, 8, 15))
    assert ustawienie_na(k, "pit.stawka", date(2026, 8, 15)) == "17"
    assert ustawienie_na(k, "pit.stawka", date(2026, 8, 16)) is None


def test_migracja_osoby_pilnuje_nip_daty_i_kobiety(conn: sqlite3.Connection) -> None:
    conn.execute(
        "INSERT INTO osoba (imie, nazwisko, rola, nip, data_urodzenia, kobieta, utworzono) "
        "VALUES ('Anna', 'Testowa', 'wspolnik', '1234567890', '1990-02-28', 0, ?)",
        (CHWILA,),
    )
    niepoprawne = (
        "INSERT INTO osoba (imie, nazwisko, rola, nip, utworzono) VALUES ('A', 'B', 'wspolnik', '123456789', ?)",
        "INSERT INTO osoba (imie, nazwisko, rola, data_urodzenia, utworzono) VALUES ('A', 'B', 'wspolnik', '1990-02-30', ?)",
        "INSERT INTO osoba (imie, nazwisko, rola, kobieta, utworzono) VALUES ('A', 'B', 'wspolnik', 2, ?)",
        "INSERT INTO osoba (imie, nazwisko, rola, utworzono) VALUES ('A', 'B', 'czlonek_zarzadu', ?)",
    )
    for polecenie in niepoprawne:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(polecenie, (CHWILA,))


def test_migracja_podatku_lokalnego_wymaga_kwoty_dodatniej(conn: sqlite3.Connection) -> None:
    conn.execute(
        "INSERT INTO podatek_lokalny (podatek, rok, dokument, gmina, kwota_gr, utworzono) "
        "VALUES ('nieruchomosci', 2027, 'decyzja', 'Gmina', 10000, ?)",
        (CHWILA,),
    )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO podatek_lokalny (podatek, rok, dokument, kwota_gr, utworzono) "
            "VALUES ('nieruchomosci', 2027, 'decyzja', 0, ?)",
            (CHWILA,),
        )


# Formy i statusy VAT, przy których zapisy mają działać tak samo. Spółki prowadzą księgi rachunkowe.
FORMY_I_VAT = (
    pytest.param(Forma.JDG, Opodatkowanie.SKALA, Ksiega.KPIR, StatusVat.CZYNNY, id="jdg-skala-vat-czynny"),
    pytest.param(Forma.JDG, Opodatkowanie.SKALA, Ksiega.KPIR, StatusVat.ZWOLNIONY, id="jdg-skala-vat-zwolniony"),
    pytest.param(Forma.JDG, Opodatkowanie.LINIOWY, Ksiega.KPIR, StatusVat.CZYNNY, id="jdg-liniowy-vat-czynny"),
    pytest.param(Forma.JDG, Opodatkowanie.LINIOWY, Ksiega.KPIR, StatusVat.ZWOLNIONY, id="jdg-liniowy-vat-zwolniony"),
    pytest.param(Forma.JDG, Opodatkowanie.RYCZALT, Ksiega.EWIDENCJA_RYCZALTU, StatusVat.CZYNNY, id="jdg-ryczalt-vat-czynny"),
    pytest.param(
        Forma.JDG, Opodatkowanie.RYCZALT, Ksiega.EWIDENCJA_RYCZALTU, StatusVat.ZWOLNIONY, id="jdg-ryczalt-vat-zwolniony"
    ),
    pytest.param(
        Forma.SPOLKA_CYWILNA,
        Opodatkowanie.U_WSPOLNIKOW,
        Ksiega.KSIEGI_RACHUNKOWE,
        StatusVat.CZYNNY,
        id="spolka-cywilna-vat-czynny",
    ),
    pytest.param(
        Forma.SPOLKA_CYWILNA,
        Opodatkowanie.U_WSPOLNIKOW,
        Ksiega.KSIEGI_RACHUNKOWE,
        StatusVat.ZWOLNIONY,
        id="spolka-cywilna-vat-zwolniony",
    ),
    pytest.param(Forma.SPOLKA_ZOO, Opodatkowanie.CIT, Ksiega.KSIEGI_RACHUNKOWE, StatusVat.CZYNNY, id="spolka-zoo-vat-czynny"),
    pytest.param(
        Forma.SPOLKA_ZOO, Opodatkowanie.CIT, Ksiega.KSIEGI_RACHUNKOWE, StatusVat.ZWOLNIONY, id="spolka-zoo-vat-zwolniony"
    ),
)

# Wartości rodzajów wpłat zapisane ręcznie; test wymaga tej samej kolejności co enum RodzajWplaty
PLAN_RODZAJE_WPLAT: tuple[tuple[str, str], ...] = (
    ("PIT_ZALICZKA", "pit_zaliczka"),
    ("PIT_ROCZNY", "pit_roczny"),
    ("RYCZALT", "ryczalt"),
    ("RYCZALT_ROCZNY", "ryczalt_roczny"),
    ("VAT", "vat"),
    ("PIT4", "pit4"),
    ("PIT8AR", "pit8ar"),
    ("PPK", "ppk"),
    ("PFRON", "pfron"),
    ("ZFSS", "zfss"),
    ("PIT_DANINA", "pit_danina"),
    ("SRODOWISKO", "srodowisko"),
    ("PIT_ZALICZKA_ODSETKI", "pit_zaliczka_odsetki"),
    ("CIT_ZALICZKA", "cit_zaliczka"),
    ("CIT_BUDYNKI", "cit_budynki"),
    ("CIT_ROCZNY", "cit_roczny"),
    ("CIT_MINIMALNY", "cit_minimalny"),
    ("CIT_EXIT", "cit_exit"),
    ("CIT_CFC", "cit_cfc"),
    ("CIT_NIERUCHOMOSCIOWA", "cit_nieruchomosciowa"),
    ("CIT_POZA_CELEM", "cit_poza_celem"),
    ("CIT_PRZEJSCIE", "cit_przejscie"),
    ("CIT_PRZEKSZTALCENIE", "cit_przeksztalcenie"),
    ("CIT_WYPLATY_WSPOLNIKOW", "cit_wyplaty_wspolnikow"),
    ("CIT_ESTONSKI_PODZIAL", "cit_estonski_podzial"),
    ("CIT_ESTONSKI_MIESIECZNY", "cit_estonski_miesieczny"),
    ("CIT_ESTONSKI_ZMIANA_WARTOSCI", "cit_estonski_zmiana_wartosci"),
    ("CIT_ESTONSKI_NIEUJAWNIONE", "cit_estonski_nieujawnione"),
    ("CIT_ESTONSKI_ZYSK_NETTO", "cit_estonski_zysk_netto"),
    ("CIT_ESTONSKI_ROZDYSPONOWANIE", "cit_estonski_rozdysponowanie"),
    ("CIT_ZRODLO", "cit_zrodlo"),
    ("ZUS_SPOLECZNE", "zus_spoleczne"),
    ("ZUS_ZDROWOTNA", "zus_zdrowotna"),
    ("ZUS_FP_FS", "zus_fp_fs"),
    ("ZUS_PLATNIKA", "zus_platnika"),
    ("ZUS_BEZ_PODZIALU", "zus_bez_podzialu"),
)


def _w_firmie(
    k: Kontekst, forma: Forma, opodatkowanie: Opodatkowanie, ksiega: Ksiega, vat: StatusVat
) -> Kontekst:
    cechy = Cechy(forma=forma, ksiega=ksiega, opodatkowanie=opodatkowanie, vat=vat)
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=cechy),),
    )
    return replace(k, firma=firma)


@pytest.mark.parametrize(("forma", "opodatkowanie", "ksiega", "vat"), FORMY_I_VAT)
def test_zapisy_dzialaja_przy_kazdej_formie_i_statusie_vat(
    conn: sqlite3.Connection, forma: Forma, opodatkowanie: Opodatkowanie, ksiega: Ksiega, vat: StatusVat
) -> None:
    k = _w_firmie(kontekst_testowy(conn), forma, opodatkowanie, ksiega, vat)
    osoba_id = _osoba(conn)
    oswiadczenie_id = zapisz_oswiadczenie(k, "pit.forma", "forma", ROK_2026, "tak", None)
    kwota_id = wpisz_kwote(k, "pit.zaliczka", "zaliczka", ROK_2026, Decimal("120.50"), "test")
    wplata_id = zapisz_wplate(k, NowaWplata("zus_zdrowotna", DZIS, "2026-12", Decimal("300.00"), osoba_id=osoba_id))
    assert oswiadczenie(k, "pit.forma", "forma", ROK_2026) is not None
    assert oswiadczenie(k, "pit.forma", "forma", ROK_2026).id == oswiadczenie_id
    assert kwota_wpisana(k, "pit.zaliczka", "zaliczka", ROK_2026) == Decimal("120.50")
    assert kwota_id == 1
    # Wpłata osoby nie wchodzi do wpłat firmy, a wpłata osoby jest ta sama co zapisana
    assert wplaty(k, "zus_zdrowotna", 2026) == ()
    assert [w.id for w in wplaty(k, "zus_zdrowotna", 2026, osoba_id=osoba_id)] == [wplata_id]


def test_rodzaje_wplat_sa_zgodne_z_planem_wartosc_po_wartosci() -> None:
    assert [(rodzaj.name, rodzaj.value) for rodzaj in RodzajWplaty] == list(PLAN_RODZAJE_WPLAT)
    assert RODZAJE_WPLAT == tuple(wartosc for _, wartosc in PLAN_RODZAJE_WPLAT)


def test_wpis_cofnij_dopasowuje_tabele_i_pokazuje_rodzaj_okres_i_wartosc(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    oswiadczenie_id = zapisz_oswiadczenie(k, "pit.forma", "forma", ROK_2026, "tak", None)
    kwota_id = wpisz_kwote(k, "pit.zaliczka", "zaliczka", ROK_2026, Decimal("120.50"), "test")
    wplata_id = zapisz_wplate(k, NowaWplata("zus_zdrowotna", DZIS, "2026-12", Decimal("300.00")))
    # Numery zaczynają się w każdej tabeli od 1, więc samo numer nie wskazuje tabeli
    assert (oswiadczenie_id, kwota_id, wplata_id) == (1, 1, 1)
    przypadki = (
        (TabelaWpisu.WPLATA, ("zus_zdrowotna", "2026-12", "300,00")),
        (TabelaWpisu.OSWIADCZENIE, ("pit.forma", "01.01.2026 do 31.12.2026", "tak")),
        (TabelaWpisu.KWOTA_WPISANA, ("pit.zaliczka", "01.01.2026 do 31.12.2026", "120,50")),
    )
    pozostale = {TabelaWpisu.OSWIADCZENIE, TabelaWpisu.KWOTA_WPISANA, TabelaWpisu.WPLATA}
    for tabela, (rodzaj, okres, wartosc) in przypadki:
        polecenie = CofnijWpis(tabela, 1, "Zła kwota.")
        podglad = podglad_cofniecia_wpisu(k, polecenie)
        assert (podglad.rodzaj, podglad.okres, podglad.wartosc) == (rodzaj, okres, wartosc)
        assert podglad.skutki
        assert cofnij_wpis(k, polecenie) == CofnietyWpis(id=1)
        assert wpisy(k, PokazWpisy(tabela, ROK_2026)).wiersze == ()
        pozostale.discard(tabela)
        # Cofnięcie jednej tabeli nie rusza wpisu o tym samym numerze z innej tabeli
        for inna in pozostale:
            assert wpisy(k, PokazWpisy(inna, ROK_2026)).wiersze != ()
    assert wplata_id == 1


def test_rola_osoby_zostaje_z_wartosciami_z_migracji_0003(conn: sqlite3.Connection) -> None:
    # Decyzja 89: przenoszone osoby mają dawne role, więc CHECK nie zwęża się do samego wspólnika
    for rola in ("wlasciciel", "osoba_wspolpracujaca", "wspolnik"):
        conn.execute(
            "INSERT INTO osoba (imie, nazwisko, rola, utworzono) VALUES ('Anna', 'Testowa', ?, ?)",
            (rola, CHWILA),
        )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO osoba (imie, nazwisko, rola, utworzono) VALUES ('Anna', 'Testowa', 'czlonek_zarzadu', ?)",
            (CHWILA,),
        )
