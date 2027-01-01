"""Lista terminów: stan, kwota, odmowy źródeł, zaległości i oznaczenia. Wartości z przykładów usługi, nie z kodu."""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly.ordynacja import operacje_terminy, usluga_terminy
from eliczydlo.moduly.ordynacja.dane_terminy import (
    CofnijTermin,
    PokazTerminy,
    StanTerminu,
    TerminNaLiscie,
    WynikTerminow,
    ZalatwTermin,
)
from eliczydlo.moduly.rdzen import usluga_zapisy
from eliczydlo.operacje.deklaracja import WynikLista
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.firma import OkresCech
from eliczydlo.silnik.kontekst import Kontekst, ZrodloZobowiazan
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.podstawa import Termin
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.silnik.zobowiazanie import Zobowiazanie
from tests.atrapy.kontekst import ID_POLECENIA_TESTOWY, baza_testowa, firma_testowa, kontekst_testowy

WARSZAWA = ZoneInfo("Europe/Warsaw")
ZEGAR = Zegar(datetime(2027, 1, 20, 12, 0, tzinfo=WARSZAWA))
RODZAJ_ZALATWIONY = "ordynacja.termin_zalatwiony"


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "terminy.sqlite")
    yield polaczenie
    polaczenie.close()


def _kontekst(
    conn: sqlite3.Connection,
    zrodla: tuple[ZrodloZobowiazan, ...] = (),
    *,
    zegar: Zegar = ZEGAR,
    firma_od: date = date(2024, 1, 1),
) -> Kontekst:
    cechy = firma_testowa().okresy[0].cechy
    firma = replace(firma_testowa(), okresy=(OkresCech(okno=Okno(od=firma_od, do=None), cechy=cechy),))
    return replace(kontekst_testowy(conn), zegar=zegar, firma=firma, zrodla_zobowiazan=zrodla)


def _zobowiazanie(
    klucz: str = "vat.wplata",
    *,
    dzien: date = date(2027, 1, 19),
    ustawowy: date | None = None,
    encja: str = "VAT",
    encja_id: str = "2026-12",
    kwota: Decimal | None = Decimal("1600.00"),
    zostalo: Decimal | None = None,
    zalatwiono: date | None = None,
    powod: OpisOdmowy | None = None,
    nazwa: str = "Zapłata VAT",
) -> Zobowiazanie:
    termin = Termin(
        klucz=klucz,
        nazwa=nazwa,
        najwczesniej=None,
        dzien_ustawowy=dzien if ustawowy is None else ustawowy,
        dzien=dzien,
        podstawy=(),
    )
    return Zobowiazanie(
        klucz=klucz,
        nazwa=nazwa,
        kwota=kwota,
        termin=termin,
        encja=encja,
        encja_id=encja_id,
        zostalo=zostalo,
        zalatwiono=zalatwiono,
        powod_braku_kwoty=powod,
    )


def _zrodlo(obowiazki: tuple[Zobowiazanie, ...], modul: str = "vat") -> ZrodloZobowiazan:
    def zobowiazania(_: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
        return tuple(z for z in obowiazki if okres.od <= z.termin.dzien <= okres.do)

    return ZrodloZobowiazan(modul=modul, zobowiazania=zobowiazania)


def _zrodlo_odmowa(kod: str, modul: str = "vat") -> ZrodloZobowiazan:
    def zobowiazania(_: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
        raise _odmowa(kod)

    return ZrodloZobowiazan(modul=modul, zobowiazania=zobowiazania)


def _odmowa(kod: str) -> Odmowa:
    return Odmowa(kod=kod, komunikat="Nie da się policzyć.", co_dalej="Uzupełnij dane firmy.")


def _wskazanie(z: Zobowiazanie) -> str:
    return f"{z.klucz}|{z.encja}|{z.encja_id}|{z.termin.dzien_ustawowy.isoformat()}"


def _wiersze(
    k: Kontekst, okres: Okres = Okres.miesiac(2027, 1), zalegle: bool = False
) -> tuple[TerminNaLiscie, ...]:
    return usluga_terminy.terminy(k, PokazTerminy(okres=okres, zalegle=zalegle)).wiersze


def _jeden(wiersze: tuple[TerminNaLiscie, ...]) -> TerminNaLiscie:
    assert len(wiersze) == 1
    return wiersze[0]


def _oznacz_zapisem(k: Kontekst, z: Zobowiazanie, data_oswiadczenia: date) -> None:
    dzien = z.termin.dzien_ustawowy
    usluga_zapisy.zapisz_oswiadczenie(
        k,
        RODZAJ_ZALATWIONY,
        f"{z.klucz}|{z.encja}|{z.encja_id}",
        Okres(dzien, dzien),
        "zalatwiony",
        data_oswiadczenia,
    )


# Stan i kwota, przykłady „Stan i kwota” z usługi.


@pytest.mark.parametrize(
    ("dzien", "stan"),
    [
        (date(2027, 1, 19), StanTerminu.PO_TERMINIE),
        (date(2027, 1, 20), StanTerminu.PILNE),
        (date(2027, 1, 27), StanTerminu.PILNE),
        (date(2027, 1, 28), StanTerminu.CZEKA),
    ],
)
def test_stan_po_terminie_pilne_czeka(conn: sqlite3.Connection, dzien: date, stan: StanTerminu) -> None:
    k = _kontekst(conn, (_zrodlo((_zobowiazanie(dzien=dzien),)),))
    assert _jeden(_wiersze(k)).stan is stan


def test_dzien_z_oznaczeniem_jest_zrobiony_z_data_oswiadczenia(conn: sqlite3.Connection) -> None:
    z = _zobowiazanie(dzien=date(2027, 1, 19))
    k = _kontekst(conn, (_zrodlo((z,)),))
    _oznacz_zapisem(k, z, date(2027, 1, 18))
    wiersz = _jeden(_wiersze(k))
    assert (wiersz.stan, wiersz.wykonano) == (StanTerminu.ZROBIONE, date(2027, 1, 18))
    assert wiersz.oswiadczenie_id is not None


def test_zalatwiono_daje_zrobione_zaplacone_i_zero(conn: sqlite3.Connection) -> None:
    z = _zobowiazanie(zostalo=Decimal("0.00"), zalatwiono=date(2027, 1, 18))
    k = _kontekst(conn, (_zrodlo((z,)),))
    wiersz = _jeden(_wiersze(k))
    assert wiersz.stan is StanTerminu.ZROBIONE
    assert wiersz.wykonano == date(2027, 1, 18)
    assert wiersz.opis_kwoty == "zapłacone"
    assert wiersz.kwota == Decimal("0")


def test_zalatwiono_ma_pierwszenstwo_przed_oswiadczeniem(conn: sqlite3.Connection) -> None:
    z = _zobowiazanie(zalatwiono=date(2027, 1, 18))
    k = _kontekst(conn, (_zrodlo((z,)),))
    _oznacz_zapisem(k, z, date(2027, 1, 19))
    assert _jeden(_wiersze(k)).wykonano == date(2027, 1, 18)


def test_kwota_1600_zostalo_600_jest_do_zaplaty(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, (_zrodlo((_zobowiazanie(zostalo=Decimal("600.00")),)),))
    wiersz = _jeden(_wiersze(k))
    assert (wiersz.kwota, wiersz.opis_kwoty) == (Decimal("600.00"), "do zapłaty")


def test_zostalo_none_daje_wplat_nie_sprawdzono_z_kwota_zobowiazania(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, (_zrodlo((_zobowiazanie(zostalo=None),)),))
    wiersz = _jeden(_wiersze(k))
    assert (wiersz.kwota, wiersz.opis_kwoty) == (Decimal("1600.00"), "wpłat nie sprawdzono")


def test_kwota_none_z_powodem_to_kwota_nieznana(conn: sqlite3.Connection) -> None:
    powod = _odmowa("ordynacja.kwota_nieznana").opis()
    k = _kontekst(conn, (_zrodlo((_zobowiazanie(kwota=None, powod=powod),)),))
    wiersz = _jeden(_wiersze(k))
    assert (wiersz.kwota, wiersz.opis_kwoty) == (None, "kwota nieznana")
    assert wiersz.powod_braku_kwoty == powod


def test_kwota_none_bez_powodu_to_bez_zaplaty_a_nie_kwota_nieznana(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, (_zrodlo((_zobowiazanie(kwota=None),)),))
    wiersz = _jeden(_wiersze(k))
    assert (wiersz.kwota, wiersz.opis_kwoty) == (None, "bez zapłaty")


def test_przyjety_jpk_zamyka_jpk_a_nie_wplate_vat_a_zus_zaplacony_jest_zrobiony(conn: sqlite3.Connection) -> None:
    jpk = _zobowiazanie(
        "vat.jpk",
        dzien=date(2027, 1, 25),
        encja="JPK_V7M",
        encja_id="2026-12",
        kwota=None,
        zalatwiono=date(2027, 1, 10),
    )
    wplata = _zobowiazanie("vat.wplata", dzien=date(2027, 1, 25), encja="VAT", encja_id="2026-12")
    zus = _zobowiazanie(
        "zus.skladki",
        dzien=date(2027, 1, 20),
        encja="ZUS",
        encja_id="firma:2026-12",
        zalatwiono=date(2027, 1, 12),
    )
    k = _kontekst(conn, (_zrodlo((jpk, wplata)), _zrodlo((zus,), modul="zus")))
    stany = {w.zobowiazanie.klucz: w.stan for w in _wiersze(k)}
    assert stany == {
        "vat.jpk": StanTerminu.ZROBIONE,
        "vat.wplata": StanTerminu.PILNE,
        "zus.skladki": StanTerminu.ZROBIONE,
    }


# Odmowy i zakres, przykłady „Odmowy i zakres” z usługi.


def test_odmowa_zrodla_zostawia_wiersze_pozostalych_i_wpis(conn: sqlite3.Connection) -> None:
    vat = _zrodlo(
        (
            _zobowiazanie(dzien=date(2027, 1, 19)),
            _zobowiazanie(dzien=date(2027, 1, 25), encja_id="2026-11"),
        )
    )
    k = _kontekst(conn, (_zrodlo_odmowa("firma.brak_cech", modul="zus"), vat))
    wynik = usluga_terminy.terminy(k, PokazTerminy(okres=Okres.miesiac(2027, 1), zalegle=False))
    assert len(wynik.wiersze) == 2
    assert [(b.modul, b.okres, b.powod.kod) for b in wynik.niesprawdzone] == [
        ("zus", Okres.miesiac(2027, 1), "firma.brak_cech")
    ]
    assert wynik.uwagi[0] == "Lista może być niepełna."


def test_dwa_zrodla_ordynacja_jedno_odmawia_drugie_zostaje(conn: sqlite3.Connection) -> None:
    k = _kontekst(
        conn,
        (
            _zrodlo_odmowa("firma.brak_cech", modul="ordynacja"),
            _zrodlo((_zobowiazanie("ordynacja.rata", dzien=date(2027, 1, 19), encja="rata", encja_id="3"),), "ordynacja"),
        ),
    )
    wynik = usluga_terminy.terminy(k, PokazTerminy(okres=Okres.miesiac(2027, 1), zalegle=False))
    assert [w.zobowiazanie.klucz for w in wynik.wiersze] == ["ordynacja.rata"]
    assert len(wynik.niesprawdzone) == 1


def test_wyjatek_zrodla_daje_modul_blad_bez_tresci_i_zapisuje_slad(
    conn: sqlite3.Connection, caplog: pytest.LogCaptureFixture
) -> None:
    def zobowiazania(_: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
        raise RuntimeError("tajne")

    k = _kontekst(conn, (ZrodloZobowiazan(modul="vat", zobowiazania=zobowiazania),))
    with caplog.at_level(logging.ERROR):
        wynik = usluga_terminy.terminy(k, PokazTerminy(okres=Okres.miesiac(2027, 1), zalegle=False))
    assert wynik.wiersze == ()
    assert len(wynik.niesprawdzone) == 1
    powod = wynik.niesprawdzone[0].powod
    assert powod == OpisOdmowy(
        kod="ordynacja.modul_blad",
        komunikat="Program nie sprawdził tych terminów.",
        co_dalej="Spróbuj ponownie. Jeśli błąd wraca, zgłoś go.",
        pole=None,
        przepisy=(),
    )
    assert not any("tajne" in tekst for tekst in (*wynik.uwagi, powod.komunikat, powod.co_dalej))
    assert any(rekord.exc_info is not None for rekord in caplog.records)


def test_ta_sama_odmowa_za_styczen_i_luty_to_jeden_wpis(conn: sqlite3.Connection) -> None:
    def zobowiazania(_: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
        if okres.od < date(2027, 3, 1):
            raise _odmowa("firma.brak_cech")
        return ()

    k = _kontekst(conn, (ZrodloZobowiazan(modul="vat", zobowiazania=zobowiazania),))
    wynik = usluga_terminy.terminy(k, PokazTerminy(okres=Okres(date(2027, 1, 1), date(2027, 2, 28)), zalegle=False))
    assert [b.okres for b in wynik.niesprawdzone] == [Okres(date(2027, 1, 1), date(2027, 2, 28))]


def test_odmowa_tylko_za_luty_zostawia_wiersze_stycznia(conn: sqlite3.Connection) -> None:
    jan = _zobowiazanie(dzien=date(2027, 1, 19))

    def zobowiazania(_: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
        if okres.od <= date(2027, 2, 28) and okres.do >= date(2027, 2, 1):
            raise _odmowa("firma.brak_cech")
        return tuple(z for z in (jan,) if okres.od <= z.termin.dzien <= okres.do)

    k = _kontekst(conn, (ZrodloZobowiazan(modul="vat", zobowiazania=zobowiazania),))
    wynik = usluga_terminy.terminy(k, PokazTerminy(okres=Okres(date(2027, 1, 1), date(2027, 2, 28)), zalegle=False))
    assert [w.dzien for w in wynik.wiersze] == [date(2027, 1, 19)]
    assert [b.okres for b in wynik.niesprawdzone] == [Okres.miesiac(2027, 2)]


def test_zrodlo_bez_odmow_wywolane_raz_dla_zaleglych(conn: sqlite3.Connection) -> None:
    wywolania: list[Okres] = []

    def zobowiazania(_: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
        wywolania.append(okres)
        return ()

    k = _kontekst(conn, (ZrodloZobowiazan(modul="vat", zobowiazania=zobowiazania),))
    usluga_terminy.terminy(k, PokazTerminy(okres=Okres.miesiac(2027, 1), zalegle=True))
    assert len(wywolania) == 1


def test_brak_reguly_sprzed_kwietnia_2026_to_uwaga_a_nie_brak(conn: sqlite3.Connection) -> None:
    def zobowiazania(_: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
        if okres.od < date(2026, 4, 1):
            raise _odmowa("przepisy.brak_reguly")
        return ()

    k = _kontekst(conn, (ZrodloZobowiazan(modul="vat", zobowiazania=zobowiazania),))
    wynik = usluga_terminy.terminy(k, PokazTerminy(okres=Okres.miesiac(2027, 1), zalegle=True))
    assert wynik.niesprawdzone == ()
    assert wynik.uwagi == (
        "VAT: zaległości sprzed kwietnia 2026 program nie sprawdza, bo nie zna ówczesnych przepisów.",
    )


def test_brak_wartosci_w_biezacym_okresie_jest_niesprawdzone(conn: sqlite3.Connection) -> None:
    def zobowiazania(_: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
        raise _odmowa("przepisy.brak_wartosci")

    k = _kontekst(conn, (ZrodloZobowiazan(modul="vat", zobowiazania=zobowiazania),))
    wynik = usluga_terminy.terminy(k, PokazTerminy(okres=Okres.miesiac(2027, 1), zalegle=False))
    assert [(b.modul, b.powod.kod) for b in wynik.niesprawdzone] == [("vat", "przepisy.brak_wartosci")]


def test_firma_bez_cech_w_zaleglej_czesci_jest_niesprawdzone_z_uwaga(conn: sqlite3.Connection) -> None:
    def zobowiazania(_: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
        if okres.od < date(2026, 12, 1):
            raise _odmowa("firma.brak_cech")
        return ()

    k = _kontekst(conn, (ZrodloZobowiazan(modul="vat", zobowiazania=zobowiazania),))
    wynik = usluga_terminy.terminy(k, PokazTerminy(okres=Okres.miesiac(2027, 1), zalegle=True))
    assert [(b.okres, b.powod.kod) for b in wynik.niesprawdzone] == [
        (Okres(date(2025, 1, 1), date(2026, 11, 30)), "firma.brak_cech")
    ]
    assert wynik.uwagi == (
        "Lista może być niepełna.",
        "VAT, 01.01.2025 do 30.11.2026: Nie da się policzyć. Uzupełnij dane firmy.",
    )


def test_firma_od_czerwca_2026_bez_odmow_i_wywolan_przed_tym_dniem(conn: sqlite3.Connection) -> None:
    wywolania: list[Okres] = []

    def zobowiazania(_: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
        wywolania.append(okres)
        if okres.od < date(2026, 6, 1):
            raise _odmowa("firma.brak_cech")
        return ()

    k = _kontekst(conn, (ZrodloZobowiazan(modul="vat", zobowiazania=zobowiazania),), firma_od=date(2026, 6, 1))
    wynik = usluga_terminy.terminy(k, PokazTerminy(okres=Okres(date(2026, 6, 1), date(2026, 12, 31)), zalegle=True))
    assert (wynik.niesprawdzone, wynik.uwagi) == ((), ())
    assert all(okres.od >= date(2026, 6, 1) for okres in wywolania)


def test_spolka_od_marca_2026_pyta_najwczesniej_od_1_3_2026(conn: sqlite3.Connection) -> None:
    wywolania: list[Okres] = []

    def zobowiazania(_: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
        wywolania.append(okres)
        return ()

    k = _kontekst(conn, (ZrodloZobowiazan(modul="vat", zobowiazania=zobowiazania),), firma_od=date(2026, 3, 1))
    usluga_terminy.terminy(k, PokazTerminy(okres=Okres.miesiac(2027, 1), zalegle=True))
    assert min(okres.od for okres in wywolania) == date(2026, 3, 1)


def test_okres_sprzed_poczatku_firmy_daje_pusty_wynik_bez_wywolan(conn: sqlite3.Connection) -> None:
    wywolania: list[Okres] = []

    def zobowiazania(_: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
        wywolania.append(okres)
        return ()

    k = _kontekst(conn, (ZrodloZobowiazan(modul="vat", zobowiazania=zobowiazania),), firma_od=date(2026, 6, 1))
    wynik = usluga_terminy.terminy(k, PokazTerminy(okres=Okres.miesiac(2025, 12), zalegle=False))
    assert wynik == WynikTerminow(wiersze=(), niesprawdzone=(), uwagi=())
    assert wywolania == []


# Zaległości i oznaczenia, przykłady „Zaległości i oznaczenia” z usługi.


def test_zaleglosc_jest_na_liscie_dopoki_nie_wykonana(conn: sqlite3.Connection) -> None:
    z = _zobowiazanie(dzien=date(2027, 11, 2))
    k = _kontekst(conn, (_zrodlo((z,)),), zegar=Zegar(datetime(2028, 1, 2, 12, 0, tzinfo=WARSZAWA)))
    okres = Okres.miesiac(2028, 1)
    assert len(_wiersze(k, okres, zalegle=True)) == 1
    assert _wiersze(k, okres, zalegle=False) == ()


def test_zaleglosc_oznaczona_5_11_2027_nie_wraca(conn: sqlite3.Connection) -> None:
    z = _zobowiazanie(dzien=date(2027, 11, 2))
    k = _kontekst(conn, (_zrodlo((z,)),), zegar=Zegar(datetime(2028, 1, 2, 12, 0, tzinfo=WARSZAWA)))
    _oznacz_zapisem(k, z, date(2027, 11, 5))
    assert _wiersze(k, Okres.miesiac(2028, 1), zalegle=True) == ()


def test_zaleglosc_zalatwiono_nie_ma_na_liscie(conn: sqlite3.Connection) -> None:
    z = _zobowiazanie(dzien=date(2027, 11, 2), zalatwiono=date(2027, 11, 5))
    k = _kontekst(conn, (_zrodlo((z,)),), zegar=Zegar(datetime(2028, 1, 2, 12, 0, tzinfo=WARSZAWA)))
    assert _wiersze(k, Okres.miesiac(2028, 1), zalegle=True) == ()


def test_dzien_ustawowy_31_1_po_przesunieciu_1_2_oznaczenie_dziala(conn: sqlite3.Connection) -> None:
    z = _zobowiazanie(dzien=date(2027, 2, 1), ustawowy=date(2027, 1, 31), encja_id="2026-12")
    k = _kontekst(conn, (_zrodlo((z,)),))
    usluga_terminy.zalatw_termin(k, ZalatwTermin(wskazanie=_wskazanie(z), wykonano=date(2027, 1, 20)))
    wiersz = _jeden(_wiersze(k, Okres.miesiac(2027, 2)))
    assert (wiersz.dzien, wiersz.stan) == (date(2027, 2, 1), StanTerminu.ZROBIONE)


def test_oznaczenie_jutrzejsza_data_to_odmowa_przyszlego_dnia(conn: sqlite3.Connection) -> None:
    z = _zobowiazanie()
    k = _kontekst(conn, (_zrodlo((z,)),))
    with pytest.raises(Odmowa) as blad:
        usluga_terminy.zalatw_termin(k, ZalatwTermin(wskazanie=_wskazanie(z), wykonano=date(2027, 1, 21)))
    assert blad.value.kod == "ordynacja.termin_przyszly_dzien"


def test_drugie_oznaczenie_to_juz_zalatwiony(conn: sqlite3.Connection) -> None:
    z = _zobowiazanie()
    k = _kontekst(conn, (_zrodlo((z,)),))
    usluga_terminy.zalatw_termin(k, ZalatwTermin(wskazanie=_wskazanie(z), wykonano=date(2027, 1, 20)))
    with pytest.raises(Odmowa) as blad:
        usluga_terminy.zalatw_termin(k, ZalatwTermin(wskazanie=_wskazanie(z), wykonano=date(2027, 1, 20)))
    assert blad.value.kod == "ordynacja.termin_juz_zalatwiony"


def test_cofniecie_nieoznaczonego_to_termin_nie_zalatwiony(conn: sqlite3.Connection) -> None:
    z = _zobowiazanie()
    k = _kontekst(conn, (_zrodlo((z,)),))
    with pytest.raises(Odmowa) as blad:
        usluga_terminy.cofnij_termin(k, CofnijTermin(wskazanie=_wskazanie(z), powod="Pomyłka"))
    assert blad.value.kod == "ordynacja.termin_nie_zalatwiony"


@pytest.mark.parametrize("wskazanie", ["vat.wplata|VAT|2026-12|2027-05-20", "nie to"])
def test_nieistniejace_wskazanie_to_termin_nieznany(conn: sqlite3.Connection, wskazanie: str) -> None:
    k = _kontekst(conn, (_zrodlo((_zobowiazanie(),)),))
    with pytest.raises(Odmowa) as blad:
        usluga_terminy.zalatw_termin(k, ZalatwTermin(wskazanie=wskazanie, wykonano=date(2027, 1, 20)))
    assert blad.value.kod == "ordynacja.termin_nieznany"


def test_nieistniejace_wskazanie_a_modul_odmowil_przepuszcza_odmowe(conn: sqlite3.Connection) -> None:
    def zobowiazania(_: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
        if okres.do < date(2027, 1, 1):
            raise _odmowa("firma.brak_cech")
        return ()

    k = _kontekst(conn, (ZrodloZobowiazan(modul="vat", zobowiazania=zobowiazania),))
    with pytest.raises(Odmowa) as blad:
        usluga_terminy.zalatw_termin(
            k, ZalatwTermin(wskazanie="vat.wplata|VAT|2026-12|2027-01-19", wykonano=date(2027, 1, 20))
        )
    assert blad.value.kod == "firma.brak_cech"


def test_cofniecie_terminu_zamknietego_zapisem_to_odmowa(conn: sqlite3.Connection) -> None:
    z = _zobowiazanie(zalatwiono=date(2027, 1, 18))
    k = _kontekst(conn, (_zrodlo((z,)),))
    with pytest.raises(Odmowa) as blad:
        usluga_terminy.cofnij_termin(k, CofnijTermin(wskazanie=_wskazanie(z), powod="Pomyłka"))
    assert blad.value.kod == "ordynacja.termin_zamkniety_zapisem"


def test_dwa_wiersze_z_tym_samym_wskazaniem_sa_powtorzone_i_nie_do_oznaczenia(conn: sqlite3.Connection) -> None:
    a = _zobowiazanie(nazwa="Zapłata A")
    b = _zobowiazanie(nazwa="Zapłata B")
    k = _kontekst(conn, (_zrodlo((a, b)),))
    wiersze = _wiersze(k)
    assert len(wiersze) == 2
    assert all(w.powtorzone for w in wiersze)
    with pytest.raises(Odmowa) as blad:
        usluga_terminy.zalatw_termin(k, ZalatwTermin(wskazanie=_wskazanie(a), wykonano=date(2027, 1, 20)))
    assert blad.value.kod == "ordynacja.termin_niejednoznaczny"


def test_dwoch_wspolnikow_oznaczenie_jednego_nie_zmienia_drugiego(conn: sqlite3.Connection) -> None:
    a = _zobowiazanie("zus.skladki", dzien=date(2027, 1, 25), encja="ZUS", encja_id="7:2026-12")
    b = _zobowiazanie("zus.skladki", dzien=date(2027, 1, 25), encja="ZUS", encja_id="8:2026-12")
    k = _kontekst(conn, (_zrodlo((a, b), modul="zus"),))
    usluga_terminy.zalatw_termin(k, ZalatwTermin(wskazanie=_wskazanie(a), wykonano=date(2027, 1, 20)))
    stany = {w.zobowiazanie.encja_id: w.stan for w in _wiersze(k)}
    assert stany == {"7:2026-12": StanTerminu.ZROBIONE, "8:2026-12": StanTerminu.PILNE}


def test_oznaczenie_cofniecie_i_ponowne_oznaczenie_daja_trzy_wpisy_dziennika(conn: sqlite3.Connection) -> None:
    z = _zobowiazanie(dzien=date(2027, 1, 25))
    k = _kontekst(conn, (_zrodlo((z,)),))
    usluga_terminy.zalatw_termin(k, ZalatwTermin(wskazanie=_wskazanie(z), wykonano=date(2027, 1, 20)))
    usluga_terminy.cofnij_termin(k, CofnijTermin(wskazanie=_wskazanie(z), powod="Pomyłka"))
    usluga_terminy.zalatw_termin(k, ZalatwTermin(wskazanie=_wskazanie(z), wykonano=date(2027, 1, 20)))
    assert len(dziennik.wpisy_polecenia(k.conn, ID_POLECENIA_TESTOWY)) == 3
    assert _jeden(_wiersze(k)).stan is StanTerminu.ZROBIONE


def test_znak_kreski_pionowej_w_polu_obowiazku_to_blad_programu(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, (_zrodlo((_zobowiazanie(encja="V|AT"),)),))
    with pytest.raises(ValueError):
        _wiersze(k)


# Operacje: kolumny, filtry i blokady z wiersza.


def _wiersz(
    stan: StanTerminu,
    *,
    powtorzone: bool = False,
    zalatwiono: date | None = None,
    oswiadczenie_id: int | None = None,
) -> TerminNaLiscie:
    return TerminNaLiscie(
        id=1,
        nazwa="Zapłata VAT",
        dzien=date(2027, 1, 25),
        kwota=Decimal("1600.00"),
        opis_kwoty="do zapłaty",
        stan=stan,
        wykonano=None,
        wskazanie="vat.wplata|VAT|2026-12|2027-01-25",
        powtorzone=powtorzone,
        oswiadczenie_id=oswiadczenie_id,
        powod_braku_kwoty=None,
        zobowiazanie=_zobowiazanie(zalatwiono=zalatwiono),
    )


def _lista() -> WynikLista[TerminNaLiscie]:
    op = next(op for op in operacje_terminy.OPERACJE if op.klucz == "ordynacja.terminy")
    assert isinstance(op.wynik, WynikLista)
    return op.wynik


def _blokada(operacja: str) -> Callable[[TerminNaLiscie], str]:
    return next(czynnosc.blokada for czynnosc in _lista().czynnosci if czynnosc.operacja == operacja)


def test_lista_ma_filtry_po_terminie_i_pilne() -> None:
    assert [filtr.klucz for filtr in _lista().filtry] == ["po_terminie", "pilne"]


def test_blokada_zalatw_zablokowana_dla_zrobione_i_powtorzone() -> None:
    blokada = _blokada("ordynacja.termin_zalatw")
    assert blokada(_wiersz(StanTerminu.ZROBIONE)) == "Ten termin jest już oznaczony."
    assert blokada(_wiersz(StanTerminu.PILNE, powtorzone=True)) == "Program nie odróżnia dwóch takich terminów."
    assert blokada(_wiersz(StanTerminu.PILNE)) == ""


def test_blokada_cofnij_zamknieta_zapisem_i_nieoznaczona() -> None:
    blokada = _blokada("ordynacja.termin_cofnij")
    assert blokada(_wiersz(StanTerminu.ZROBIONE, zalatwiono=date(2027, 1, 18))) == (
        "Ten termin zamknęła zapisana wpłata albo złożenie."
    )
    assert blokada(_wiersz(StanTerminu.PILNE)) == "Ten termin nie jest oznaczony."
    assert blokada(_wiersz(StanTerminu.ZROBIONE, oswiadczenie_id=4)) == ""
