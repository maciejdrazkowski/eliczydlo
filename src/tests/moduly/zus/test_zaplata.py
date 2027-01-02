"""Odczyty wpłat i złożeń ZUS: przypadki A-01 do A-07 z kroku N07-2-10.

Oczekiwane wartości są przepisane z tabeli kroku, a nie liczone funkcją testowaną.
Dane są fikcyjne. Zegar testowy to 31.12.2026, a przypadki z zmianą okresu przesuwają go na 3.03.2027.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen.dane_osoby import Adres, Rola, ZapiszOsobe
from eliczydlo.moduly.rdzen.dane_zapisy import NowaWplata, RodzajWplaty
from eliczydlo.moduly.rdzen.dane_zlozenia import KanalZlozenia, NoweZlozenie, StatusZlozenia, ZrodloZlozenia
from eliczydlo.moduly.rdzen.usluga_osoby import zapisz_osobe
from eliczydlo.moduly.rdzen.usluga_zapisy import cofnij_wplate, zapisz_wplate
from eliczydlo.moduly.rdzen.usluga_zlozenia import zapisz_zlozenie
from eliczydlo.moduly.zus.usluga_zaplata import SkutekZmiany, miesiace_rozliczone, skutek_zmiany
from eliczydlo.przepisy.zbior import ZbiorPrzepisow, wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.zegar import WARSZAWA, Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

DZIS = date(2026, 12, 31)
ZEGAR_2027 = Zegar(datetime(2027, 3, 3, 10, 0, tzinfo=WARSZAWA))
BRAK_ADRESU = Adres(None, None, None, None, None, None, None, None)
NIP_WLASCICIELA = "5260250274"
PESEL_PIERWSZY = "85030700009"
PESEL_DRUGI = "44051401458"
JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
SPOLKA_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.U_WSPOLNIKOW,
    vat=StatusVat.CZYNNY,
)
STYCZEN_2025 = Okres.miesiac(2025, 1)


@pytest.fixture(scope="module")
def przepisy() -> ZbiorPrzepisow:
    return wczytaj()


@pytest.fixture
def k(tmp_path: Path, przepisy: ZbiorPrzepisow) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "zaplata.sqlite")
    # Termin korekty czyta się z prawdziwych przepisów, a testowe przepisy go nie mają.
    yield replace(kontekst_testowy(conn), przepisy=przepisy)
    conn.close()


def _w_firmie(k: Kontekst, cechy: Cechy) -> Kontekst:
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2000, 1, 1), do=None), cechy=cechy),),
    )
    return replace(k, firma=firma)


def _osoba(
    k: Kontekst,
    imie: str,
    pesel: str | None,
    rola: Rola,
    *,
    nip: str | None = None,
    data_urodzenia: date | None = None,
    kobieta: bool | None = None,
) -> int:
    return zapisz_osobe(
        k,
        ZapiszOsobe(
            id=None,
            imie=imie,
            nazwisko="Testowa",
            pesel=pesel,
            data_urodzenia=data_urodzenia,
            kobieta=kobieta,
            nip=nip,
            rola=rola,
            adres=BRAK_ADRESU,
            kod_urzedu_skarbowego=None,
        ),
    )


def _jdg(k: Kontekst) -> tuple[Kontekst, int]:
    k = _w_firmie(k, JDG)
    wlasciciel = _osoba(k, "Jan", PESEL_PIERWSZY, Rola.WLASCICIEL, nip=NIP_WLASCICIELA)
    return k, wlasciciel


def _wplac(
    k: Kontekst,
    rodzaj: RodzajWplaty,
    okres: str,
    kwota: str,
    osoba_id: int | None,
    data: date = DZIS,
) -> int:
    return zapisz_wplate(
        k,
        NowaWplata(rodzaj=rodzaj.value, data=data, okres=okres, kwota=Decimal(kwota), osoba_id=osoba_id),
    )


def _dra(k: Kontekst, okres: str, status: StatusZlozenia, osoba_id: int | None) -> int:
    return zapisz_zlozenie(
        k,
        NoweZlozenie(
            kanal=KanalZlozenia.ZUS,
            rodzaj="DRA",
            okres=okres,
            zlozono=datetime(2026, 12, 20, 0, 0, tzinfo=WARSZAWA),
            status=status,
            zrodlo=ZrodloZlozenia.PROGRAM,
            osoba_id=osoba_id,
        ),
    )


def test_a01_wplata_spolecznych_wlasciciela_za_styczen_2025_rozlicza_miesiac(k: Kontekst) -> None:
    k, wlasciciel = _jdg(k)
    _wplac(k, RodzajWplaty.ZUS_SPOLECZNE, "2025-01", "1000.00", wlasciciel)
    assert miesiace_rozliczone(k, wlasciciel, STYCZEN_2025) == (STYCZEN_2025,)


def test_a02_wplata_w_calosci_wystornowana_nie_rozlicza_miesiaca(k: Kontekst) -> None:
    k, wlasciciel = _jdg(k)
    wplata_id = _wplac(k, RodzajWplaty.ZUS_SPOLECZNE, "2025-01", "1000.00", wlasciciel)
    cofnij_wplate(k, wplata_id, "Pomyłka w kwocie")
    assert miesiace_rozliczone(k, wlasciciel, STYCZEN_2025) == ()


def test_a03_dra_wyslana_i_przyjeta_rozlicza_a_odrzucona_nie(k: Kontekst) -> None:
    k, wlasciciel = _jdg(k)
    _dra(k, "2025-01", StatusZlozenia.WYSLANE, None)
    _dra(k, "2025-02", StatusZlozenia.PRZYJETE, None)
    _dra(k, "2025-03", StatusZlozenia.ODRZUCONE, None)
    wynik = miesiace_rozliczone(k, wlasciciel, Okres(date(2025, 1, 1), date(2025, 3, 31)))
    assert wynik == (Okres.miesiac(2025, 1), Okres.miesiac(2025, 2))


def test_a04_dra_wspolnika_spolki_cywilnej_rozlicza_tylko_jego(k: Kontekst) -> None:
    k = _w_firmie(k, SPOLKA_CYWILNA)
    pierwszy = _osoba(k, "Anna", PESEL_PIERWSZY, Rola.WSPOLNIK)
    drugi = _osoba(k, "Beata", PESEL_DRUGI, Rola.WSPOLNIK)
    _dra(k, "2025-01", StatusZlozenia.WYSLANE, pierwszy)
    assert miesiace_rozliczone(k, pierwszy, STYCZEN_2025) == (STYCZEN_2025,)
    assert miesiace_rozliczone(k, drugi, STYCZEN_2025) == ()


def test_a05_przeniesiona_wplata_bez_podzialu_rozlicza_miesiac_w_jdg(k: Kontekst) -> None:
    k, wlasciciel = _jdg(k)
    _wplac(k, RodzajWplaty.ZUS_BEZ_PODZIALU, "2025-01", "1000.00", None)
    assert miesiace_rozliczone(k, wlasciciel, STYCZEN_2025) == (STYCZEN_2025,)


def test_a06_skutek_zmiany_za_rozliczony_styczen_2027_daje_korekte_do_10_marca(k: Kontekst) -> None:
    k = replace(k, zegar=ZEGAR_2027)
    k, wlasciciel = _jdg(k)
    _wplac(k, RodzajWplaty.ZUS_SPOLECZNE, "2027-01", "1000.00", wlasciciel, data=date(2027, 2, 20))
    wynik = skutek_zmiany(k, (wlasciciel,), Okres.miesiac(2027, 1))
    assert wynik.do_korekty == (Okres.miesiac(2027, 1),)
    assert wynik.uwagi == ("Za ten miesiąc trzeba złożyć korektę DRA w 7 dni.",)
    assert wynik.termin is not None
    assert wynik.termin.dzien == date(2027, 3, 10)


def test_a07_skutek_zmiany_bez_rozliczonych_miesiecy_jest_pusty(k: Kontekst) -> None:
    k, wlasciciel = _jdg(k)
    assert skutek_zmiany(k, (wlasciciel,), Okres.miesiac(2027, 1)) == SkutekZmiany(
        do_korekty=(), uwagi=(), termin=None
    )


def test_osoba_wspolpracujaca_liczy_dra_wspolnika_spolki(k: Kontekst) -> None:
    # Regula bez przykładu w tabeli: osoba współpracująca nie wie, którego wspólnika DRA ją obejmuje.
    k = _w_firmie(k, SPOLKA_CYWILNA)
    wspolnik = _osoba(k, "Anna", PESEL_PIERWSZY, Rola.WSPOLNIK)
    wspolpracujaca = _osoba(
        k, "Ewa", None, Rola.OSOBA_WSPOLPRACUJACA, data_urodzenia=date(1985, 6, 1), kobieta=True
    )
    _dra(k, "2025-01", StatusZlozenia.WYSLANE, wspolnik)
    assert miesiace_rozliczone(k, wspolpracujaca, STYCZEN_2025) == (STYCZEN_2025,)


def test_a08_wplata_i_dra_spolki_bez_osoby_daja_korekte_wspolnika(k: Kontekst) -> None:
    # Po przeniesieniu spółki wpłata i DRA za 11.2026 nie mają osoby. Wspólnik ma ten miesiąc opłacony i zgłoszony,
    # więc jego zmiana od 1.11.2026 pokazuje korektę DRA z terminem 7 dni.
    k = replace(k, zegar=ZEGAR_2027)
    k = _w_firmie(k, SPOLKA_CYWILNA)
    wspolnik = _osoba(k, "Anna", PESEL_PIERWSZY, Rola.WSPOLNIK)
    listopad = Okres.miesiac(2026, 11)
    _wplac(k, RodzajWplaty.ZUS_SPOLECZNE, "2026-11", "1000.00", None, data=date(2026, 12, 10))
    _dra(k, "2026-11", StatusZlozenia.WYSLANE, None)
    assert miesiace_rozliczone(k, wspolnik, listopad) == (listopad,)
    wynik = skutek_zmiany(k, (wspolnik,), listopad)
    assert wynik.do_korekty == (listopad,)
    assert wynik.uwagi == ("Za ten miesiąc trzeba złożyć korektę DRA w 7 dni.",)
    assert wynik.termin is not None
    assert wynik.termin.dzien == date(2027, 3, 10)


def test_a09_skladka_platnika_bez_osoby_nie_rozlicza_wspolnika_spolki(k: Kontekst) -> None:
    # Składka płatnika (zus_platnika) bez osoby dotyczy pracowników spółki, a nie wspólnika.
    k = _w_firmie(k, SPOLKA_CYWILNA)
    wspolnik = _osoba(k, "Anna", PESEL_PIERWSZY, Rola.WSPOLNIK)
    _wplac(k, RodzajWplaty.ZUS_PLATNIKA, "2026-11", "1000.00", None, data=date(2026, 12, 10))
    assert miesiace_rozliczone(k, wspolnik, Okres.miesiac(2026, 11)) == ()
