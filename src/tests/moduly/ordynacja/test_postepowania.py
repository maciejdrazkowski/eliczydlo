"""Kontrole i postępowania podatkowe: wpisy, odczyty, odmowy, operacje i terminy kart. Oczekiwane wartości są z przykładów, nie z kodu."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly.ordynacja import baza
from eliczydlo.moduly.ordynacja import usluga_postepowania as usluga
from eliczydlo.moduly.ordynacja.dane_postepowania import (
    DodajPostepowanie,
    PodatekPostepowania,
    PokazPostepowania,
    Postepowanie,
    RodzajPostepowania,
    WycofajPostepowanie,
    WznowPostepowanie,
    ZakonczPostepowanie,
    ZapiszDoreczenie,
)
from eliczydlo.moduly.ordynacja.operacje import OPERACJE
from eliczydlo.moduly.ordynacja.operacje_postepowania import OperacjaPostepowania
from eliczydlo.operacje.deklaracja import Menu, WynikLista
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

WARSZAWA = ZoneInfo("Europe/Warsaw")
PRZEPISY = wczytaj()


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "ordynacja.sqlite")
    yield polaczenie
    polaczenie.close()


def _kontekst(conn: sqlite3.Connection, dzien: date = date(2027, 3, 10)) -> Kontekst:
    # Zegar w połowie dnia, żeby data wpisu i dzisiejsza nie zależały od strefy hosta.
    zegar = Zegar(datetime(dzien.year, dzien.month, dzien.day, 12, 0, tzinfo=WARSZAWA))
    return replace(kontekst_testowy(conn), zegar=zegar)


def _dodaj(
    k: Kontekst,
    rodzaj: RodzajPostepowania = RodzajPostepowania.POSTEPOWANIE,
    podatek: PodatekPostepowania = PodatekPostepowania.VAT,
    od: Okres = Okres.miesiac(2027, 1),
    do: Okres = Okres.miesiac(2027, 3),
    wszczeto: date = date(2027, 1, 15),
) -> int:
    polecenie = DodajPostepowanie(
        rodzaj=rodzaj,
        organ="Urząd Skarbowy Testowy",
        podatek=podatek,
        od_miesiaca=od,
        do_miesiaca=do,
        wszczeto=wszczeto,
    )
    return usluga.dodaj(k, polecenie).id


def _wpis(conn: sqlite3.Connection, postepowanie_id: int) -> Postepowanie:
    wpis = baza.wczytaj(conn, postepowanie_id)
    assert wpis is not None
    return wpis


def _operacja(klucz: str) -> OperacjaPostepowania:
    return next(op for op in OPERACJE if op.klucz == klucz)


def test_dodanie_oddaje_wszystkie_pola(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    polecenie = DodajPostepowanie(
        rodzaj=RodzajPostepowania.KONTROLA,
        organ="Urząd Kontroli Skarbowej Testowy",
        podatek=PodatekPostepowania.PIT,
        od_miesiaca=Okres.miesiac(2027, 1),
        do_miesiaca=Okres.miesiac(2027, 2),
        wszczeto=date(2027, 1, 20),
    )
    wynik = usluga.dodaj(k, polecenie)
    assert wynik.postepowanie == Postepowanie(
        id=wynik.id,
        rodzaj=RodzajPostepowania.KONTROLA,
        organ="Urząd Kontroli Skarbowej Testowy",
        podatek=PodatekPostepowania.PIT,
        okres=Okres(date(2027, 1, 1), date(2027, 2, 28)),
        wszczeto=date(2027, 1, 20),
        zakonczono=None,
        decyzja=None,
        doreczono_zawiadomienie=None,
    )


def test_vat_od_stycznia_do_marca_pytanie_o_marzec_zwraca_jeden_wpis_a_o_kwiecien_zaden(
    conn: sqlite3.Connection,
) -> None:
    k = _kontekst(conn)
    wpis_id = _dodaj(k, od=Okres.miesiac(2027, 1), do=Okres.miesiac(2027, 3))
    jeden = usluga.postepowania(k, PodatekPostepowania.VAT, Okres.miesiac(2027, 3))
    assert [w.id for w in jeden] == [wpis_id]
    assert usluga.postepowania(k, PodatekPostepowania.VAT, Okres.miesiac(2027, 4)) == ()


def test_pytanie_o_pit_przy_wpisie_vat_nie_zwraca_wpisu(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    _dodaj(k, podatek=PodatekPostepowania.VAT)
    assert usluga.postepowania(k, PodatekPostepowania.PIT, Okres.miesiac(2027, 2)) == ()


def test_zakonczony_z_decyzja_i_bez_decyzji_oba_zwrocone(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    pierwszy = _dodaj(k, wszczeto=date(2027, 1, 15))
    drugi = _dodaj(k, wszczeto=date(2027, 1, 20))
    usluga.zakoncz(k, ZakonczPostepowanie(pierwszy, date(2027, 2, 10), True))
    usluga.zakoncz(k, ZakonczPostepowanie(drugi, date(2027, 2, 20), False))
    wpisy = usluga.postepowania(k, PodatekPostepowania.VAT, Okres.miesiac(2027, 2))
    assert [w.decyzja for w in wpisy] == [True, False]


def test_wycofany_wpis_nie_wraca_z_zadnej_funkcji_odczytu(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    wpis_id = _dodaj(k)
    usluga.wycofaj(k, WycofajPostepowanie(wpis_id, "Błędny wpis"))
    assert usluga.postepowania(k, PodatekPostepowania.VAT, Okres.miesiac(2027, 2)) == ()
    assert usluga.lista_postepowan(k, PokazPostepowania()).wiersze == ()


def test_lista_ma_trzy_wiersze_w_toku_przed_zakonczonymi_w_jednym_zapytaniu(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    vat = _dodaj(k, podatek=PodatekPostepowania.VAT, wszczeto=date(2027, 1, 15))
    usluga.zakoncz(k, ZakonczPostepowanie(vat, date(2027, 2, 1), True))
    pit = _dodaj(k, podatek=PodatekPostepowania.PIT, wszczeto=date(2027, 2, 1))
    cit = _dodaj(k, podatek=PodatekPostepowania.CIT, wszczeto=date(2027, 2, 5))

    zapytania: list[str] = []
    conn.set_trace_callback(zapytania.append)
    try:
        lista = usluga.lista_postepowan(k, PokazPostepowania())
    finally:
        conn.set_trace_callback(None)

    assert [w.id for w in lista.wiersze] == [cit, pit, vat]
    odczyty = [z for z in zapytania if z.lstrip().upper().startswith("SELECT") and "postepowanie_podatkowe" in z]
    assert len(odczyty) == 1


def test_kontrola_zakonczona_z_decyzja_daje_odmowe(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    wpis_id = _dodaj(k, rodzaj=RodzajPostepowania.KONTROLA)
    with pytest.raises(Odmowa) as blad:
        usluga.zakoncz(k, ZakonczPostepowanie(wpis_id, date(2027, 2, 10), True))
    assert blad.value.kod == "ordynacja.kontrola_bez_decyzji"
    assert blad.value.pole == "decyzja"


def test_kontrola_zakonczona_bez_decyzji_zapisuje_zakonczenie(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    wpis_id = _dodaj(k, rodzaj=RodzajPostepowania.KONTROLA)
    usluga.zakoncz(k, ZakonczPostepowanie(wpis_id, date(2027, 2, 10), None))
    wpis = _wpis(conn, wpis_id)
    assert wpis.zakonczono == date(2027, 2, 10)
    assert wpis.decyzja is None


def test_postepowanie_zakonczone_bez_decyzji_daje_odmowe(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    wpis_id = _dodaj(k, rodzaj=RodzajPostepowania.POSTEPOWANIE)
    with pytest.raises(Odmowa) as blad:
        usluga.zakoncz(k, ZakonczPostepowanie(wpis_id, date(2027, 2, 10), None))
    assert blad.value.kod == "ordynacja.postepowanie_bez_decyzji"
    assert blad.value.pole == "decyzja"


def test_doreczenie_przy_kontroli_daje_odmowe(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    wpis_id = _dodaj(k, rodzaj=RodzajPostepowania.KONTROLA)
    with pytest.raises(Odmowa) as blad:
        usluga.zapisz_doreczenie(k, ZapiszDoreczenie(wpis_id, date(2027, 2, 1)))
    assert blad.value.kod == "ordynacja.postepowanie_nie_unikanie"
    assert blad.value.pole == "doreczono"


def test_doreczenie_przy_unikaniu_zapisuje_date(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    wpis_id = _dodaj(k, rodzaj=RodzajPostepowania.UNIKANIE, wszczeto=date(2027, 1, 15))
    usluga.zapisz_doreczenie(k, ZapiszDoreczenie(wpis_id, date(2027, 2, 1)))
    assert _wpis(conn, wpis_id).doreczono_zawiadomienie == date(2027, 2, 1)


def test_koniec_dzien_przed_wszczeciem_daje_odmowe_a_w_dniu_wszczecia_zapisuje(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    wpis_id = _dodaj(k, wszczeto=date(2027, 1, 15))
    with pytest.raises(Odmowa) as blad:
        usluga.zakoncz(k, ZakonczPostepowanie(wpis_id, date(2027, 1, 14), True))
    assert blad.value.kod == "ordynacja.postepowanie_przed_wszczeciem"
    assert blad.value.pole == "zakonczono"
    usluga.zakoncz(k, ZakonczPostepowanie(wpis_id, date(2027, 1, 15), True))
    assert _wpis(conn, wpis_id).zakonczono == date(2027, 1, 15)


def test_wszczecie_jutro_daje_odmowe_przyszle(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    with pytest.raises(Odmowa) as blad:
        _dodaj(k, wszczeto=date(2027, 3, 11))
    assert blad.value.kod == "ordynacja.postepowanie_przyszle"
    assert blad.value.pole == "wszczeto"


def test_koniec_jutro_daje_odmowe_przyszle(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    wpis_id = _dodaj(k)
    with pytest.raises(Odmowa) as blad:
        usluga.zakoncz(k, ZakonczPostepowanie(wpis_id, date(2027, 3, 11), True))
    assert blad.value.kod == "ordynacja.postepowanie_przyszle"
    assert blad.value.pole == "zakonczono"


def test_drugie_zakonczenie_i_wznowienie_wpisu_w_toku_daja_odmowy(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    wpis_id = _dodaj(k)
    usluga.zakoncz(k, ZakonczPostepowanie(wpis_id, date(2027, 2, 10), True))
    with pytest.raises(Odmowa) as zakonczony:
        usluga.zakoncz(k, ZakonczPostepowanie(wpis_id, date(2027, 2, 11), True))
    assert zakonczony.value.kod == "ordynacja.postepowanie_zakonczone"

    usluga.wznow(k, WznowPostepowanie(wpis_id, "Pismo z urzędu"))
    wznowiony = _wpis(conn, wpis_id)
    assert wznowiony.zakonczono is None
    assert wznowiony.decyzja is None
    with pytest.raises(Odmowa) as trwa:
        usluga.wznow(k, WznowPostepowanie(wpis_id, "Pismo z urzędu"))
    assert trwa.value.kod == "ordynacja.postepowanie_trwa"


def test_miesiace_w_zlej_kolejnosci_daja_odmowe_okresu(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    with pytest.raises(Odmowa) as blad:
        _dodaj(k, od=Okres.miesiac(2027, 3), do=Okres.miesiac(2027, 1))
    assert blad.value.kod == "ordynacja.postepowanie_okres"
    assert blad.value.pole == "do_miesiaca"


def test_nieznany_numer_daje_odmowe(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    with pytest.raises(Odmowa) as blad:
        usluga.zakoncz(k, ZakonczPostepowanie(999, date(2027, 2, 10), True))
    assert blad.value.kod == "ordynacja.postepowanie_nieznane"
    assert blad.value.pole == "postepowanie_id"


def test_wycofany_wpis_jest_nieznany_dla_kolejnych_zmian(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    wpis_id = _dodaj(k)
    usluga.wycofaj(k, WycofajPostepowanie(wpis_id, "Błędny wpis"))
    with pytest.raises(Odmowa) as blad:
        usluga.zakoncz(k, ZakonczPostepowanie(wpis_id, date(2027, 2, 10), True))
    assert blad.value.kod == "ordynacja.postepowanie_nieznane"


def test_podglad_dodania_niczego_nie_zapisuje_i_ma_zdanie_o_korektach(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    polecenie = DodajPostepowanie(
        rodzaj=RodzajPostepowania.POSTEPOWANIE,
        organ="Urząd Skarbowy Testowy",
        podatek=PodatekPostepowania.VAT,
        od_miesiaca=Okres.miesiac(2027, 1),
        do_miesiaca=Okres.miesiac(2027, 3),
        wszczeto=date(2027, 1, 15),
    )
    podglad = usluga.podglad_dodaj(k, polecenie)
    assert podglad.okres == Okres(date(2027, 1, 1), date(2027, 3, 31))
    assert podglad.skutki == ("Korekty za ten okres mogą być zablokowane do zakończenia sprawy.",)
    assert usluga.postepowania(k, PodatekPostepowania.VAT, Okres.miesiac(2027, 2)) == ()


def test_zakonczenie_zapisuje_dziennik_przed_i_po(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    wpis_id = _dodaj(k)
    usluga.zakoncz(k, ZakonczPostepowanie(wpis_id, date(2027, 2, 10), True))
    wpisy = dziennik.wpisy_wiersza(conn, "postepowanie_podatkowe", wpis_id)
    assert [w.operacja for w in wpisy] == ["ordynacja.postepowanie_dodaj", "ordynacja.postepowanie_zakoncz"]
    assert wpisy[0].przed_json is None
    assert wpisy[0].po_json is not None
    assert wpisy[1].przed_json is not None
    assert wpisy[1].po_json is not None


def test_wycofanie_zapisuje_powod_w_dzienniku(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    wpis_id = _dodaj(k)
    usluga.wycofaj(k, WycofajPostepowanie(wpis_id, "Wpisano dwa razy"))
    wpisy = dziennik.wpisy_wiersza(conn, "postepowanie_podatkowe", wpis_id)
    assert wpisy[-1].operacja == "ordynacja.postepowanie_wycofaj"
    assert wpisy[-1].powod == "Wpisano dwa razy"


def test_cit_dla_jdg_bez_cit_i_pit_dla_spolki_zoo_sa_dozwolone(conn: sqlite3.Connection) -> None:
    # Kontrola może dotyczyć okresu sprzed zmiany formy albo podatku płatnika, więc usługa nie odrzuca podatku po formie.
    k = _kontekst(conn)
    cit = _dodaj(k, podatek=PodatekPostepowania.CIT)
    assert _wpis(conn, cit).podatek is PodatekPostepowania.CIT

    zoo = Cechy(
        forma=Forma.SPOLKA_ZOO,
        ksiega=Ksiega.KSIEGI_RACHUNKOWE,
        opodatkowanie=Opodatkowanie.CIT,
        vat=StatusVat.CZYNNY,
    )
    firma = Firma(
        id="spolka-testowa",
        nazwa="Spółka testowa",
        okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=zoo),),
    )
    k_zoo = replace(k, firma=firma)
    pit = _dodaj(k_zoo, podatek=PodatekPostepowania.PIT)
    assert _wpis(conn, pit).podatek is PodatekPostepowania.PIT


@pytest.mark.parametrize(
    ("klucz", "zdarzenie", "oczekiwany"),
    [
        pytest.param("ordynacja.kontrola_najwczesniej", date(2027, 3, 1), date(2027, 3, 9), id="najwczesniej"),
        pytest.param("ordynacja.kontrola_najpozniej", date(2027, 3, 1), date(2027, 3, 31), id="najpozniej"),
        pytest.param("ordynacja.zastrzezenia_dni", date(2027, 3, 1), date(2027, 3, 15), id="zastrzezenia-protokol"),
        pytest.param("ordynacja.wszczecie_po_kontroli", date(2027, 3, 15), date(2027, 9, 15), id="wszczecie-po-kontroli"),
        pytest.param(
            "ordynacja.kontrola_szesc_miesiecy", date(2027, 3, 5), date(2027, 9, 6), id="szesc-miesiecy-niedziela"
        ),
        pytest.param("ordynacja.sprzeciw_kontrola_dni", date(2027, 3, 5), date(2027, 3, 10), id="sprzeciw-dni-robocze"),
    ],
)
def test_terminy_kart_doradcy_daja_wartosci_z_opisu(klucz: str, zdarzenie: date, oczekiwany: date) -> None:
    assert PRZEPISY.termin(klucz, zdarzenie).dzien == oczekiwany


def test_operacje_maja_klucze_z_kroku() -> None:
    # OPERACJE zbiera też operacje innych kroków ordynacji, więc porównuje się tylko klucze postępowań.
    klucze = {op.klucz for op in OPERACJE if op.klucz.startswith(("ordynacja.postepowania", "ordynacja.postepowanie_"))}
    assert klucze == {
        "ordynacja.postepowania",
        "ordynacja.postepowanie_dodaj",
        "ordynacja.postepowanie_zakoncz",
        "ordynacja.postepowanie_wznow",
        "ordynacja.postepowanie_doreczenie",
        "ordynacja.postepowanie_wycofaj",
    }


def test_cofniecia_operacji_maja_tekst_z_kroku() -> None:
    oczekiwane = {
        "ordynacja.postepowanie_dodaj": "Błędny wpis wycofaj na liście.",
        "ordynacja.postepowanie_zakoncz": "Wznów wpis na liście.",
        "ordynacja.postepowanie_wznow": "Zakończ wpis ponownie.",
        "ordynacja.postepowanie_doreczenie": "Zapisz poprawną datę.",
        "ordynacja.postepowanie_wycofaj": "Dodaj wpis jeszcze raz.",
    }
    assert {op.klucz: op.cofniecie for op in OPERACJE if op.klucz in oczekiwane} == oczekiwane


def test_lista_jest_w_menu_urzad_40_i_ma_pusty_napis() -> None:
    op = _operacja("ordynacja.postepowania")
    assert op.menu == Menu("Urząd", 40)
    assert isinstance(op.wynik, WynikLista)
    assert op.wynik.pusto == "Nie ma zapisanych kontroli ani postępowań."


def test_rodzaj_i_podatek_formularza_nie_maja_domyslnego_wyboru() -> None:
    # Naprawa C342: formularz startuje bez wyboru, więc pusty wybór nie zapisuje błędnego wiersza.
    op = _operacja("ordynacja.postepowanie_dodaj")
    pola = {pole.nazwa: pole for pole in op.pola}
    assert pola["rodzaj"].podstaw is None
    assert pola["podatek"].podstaw is None


def test_dodanie_ma_potwierdzenie_a_cofniecie_wycofuje_wpis() -> None:
    op = _operacja("ordynacja.postepowanie_dodaj")
    assert op.potwierdzenie is not None
    assert op.cofa_operacja is not None
    assert op.cofa_operacja.operacja == "ordynacja.postepowanie_wycofaj"
