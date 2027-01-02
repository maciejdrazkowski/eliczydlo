"""Księga KPiR (N03-1-3): przykłady U3-7 do U3-11 z opisu kroku, sumy kolumn i dokumenty do porównania z VAT.

Każdy przykład ma osobny test z wartością z opisu. Firma testowa jest KPiR od 2026 r., a dane są fikcyjne.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.kpir import usluga_ksiega, usluga_wpis
from eliczydlo.moduly.kpir.dane_ksiega import PokazKsiege, SkladnikKwoty, StronaZapisu, WierszKsiegi
from eliczydlo.moduly.kpir.dane_wpis import (
    KolumnaKpir,
    KwotaWpisu,
    OznaczenieWpisu,
    RodzajDowodu,
    StornujWpis,
    ZapiszWpis,
    ZrodloWpisu,
)
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.transakcja import transakcja
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "ksiega.sqlite")
    yield kontekst_testowy(conn)
    conn.close()


def _zapis(dzien: date, opis: str, kolumna: KolumnaKpir, kwota: str, numer: str | None = None) -> ZapiszWpis:
    """Wpis ręczny z jedną kwotą. Numer dowodu podaje się zawsze, bo usługa wymaga go dla faktury."""
    return ZapiszWpis(
        data_ujecia=dzien,
        opis=opis,
        kwoty=(KwotaWpisu(kolumna, Decimal(kwota)),),
        numer_ksef=None,
        numer_dowodu=numer if numer is not None else f"DOW {opis}",
        kontrahent_identyfikator="PL1234567890",
        kontrahent_nazwa=None,
        kontrahent_adres=None,
        w_tym_natura=None,
        opis_br=None,
        uwagi=None,
        oznaczenie=OznaczenieWpisu.ZWYKLY,
        rodzaj_dowodu=RodzajDowodu.FAKTURA,
        zrodlo=ZrodloWpisu.RECZNY,
        zrodlo_id=None,
    )


def _dopisz(k: Kontekst, zapis: ZapiszWpis) -> int:
    with transakcja(k.conn):
        return usluga_wpis.dopisz_wpis(k, zapis)


def _storno(k: Kontekst, wpis_id: int, dzien: date) -> int:
    with transakcja(k.conn):
        return usluga_wpis.dopisz_storno(k, StornujWpis(wpis_id=wpis_id, data_ujecia=dzien, powod="Pomyłka w kwocie"))


def _lp(wiersze: tuple[WierszKsiegi, ...]) -> list[int]:
    return [w.lp for w in wiersze]


def test_u3_7_kolumna_sprzedaz_ma_inny_numer_przed_i_po_2026() -> None:
    # Wykaz czytamy z prawdziwych danych przepisów, bo atrapa przepisów nie ma tabeli kolumn KPiR.
    przepisy = wczytaj()
    assert przepisy.tabela("kpir.kolumny", date(2025, 12, 31)).dla_symbolu("sprzedaz")[0].kod == "7"
    assert przepisy.tabela("kpir.kolumny", date(2026, 1, 1)).dla_symbolu("sprzedaz")[0].kod == "9"


def test_u3_8_storno_w_tym_samym_miesiacu_nie_trafia_do_wydruku(k: Kontekst) -> None:
    # Pierwszy wpis roku dostaje lp 1. Ekran pokazuje wszystkie wiersze, a wydruk bez pary 2 i 3 zostaje 1 i 4.
    _dopisz(k, _zapis(date(2027, 1, 10), "Zakup A", KolumnaKpir.ZAKUP_TOWAROW, "100.00"))
    wpis_b = _dopisz(k, _zapis(date(2027, 1, 12), "Zakup B", KolumnaKpir.ZAKUP_TOWAROW, "100.00"))
    _storno(k, wpis_b, date(2027, 1, 20))
    _dopisz(k, _zapis(date(2027, 1, 25), "Zakup C", KolumnaKpir.ZAKUP_TOWAROW, "100.00"))
    assert _lp(usluga_ksiega.wiersze_ksiegi(k, 2027, do_wydruku=False)) == [1, 2, 3, 4]
    assert _lp(usluga_ksiega.wiersze_ksiegi(k, 2027, do_wydruku=True)) == [1, 4]


def test_u3_9_storno_w_innym_miesiacu_zostaje_w_wydruku(k: Kontekst) -> None:
    wpis = _dopisz(k, _zapis(date(2027, 1, 10), "Zakup A", KolumnaKpir.ZAKUP_TOWAROW, "100.00"))
    _storno(k, wpis, date(2027, 2, 5))
    assert _lp(usluga_ksiega.wiersze_ksiegi(k, 2027, do_wydruku=True)) == [1, 2]


def test_u3_10_narastajaco_do_marca_dzieli_skladniki(k: Kontekst) -> None:
    for i in range(30):
        dzien = date(2027, 1 + i % 3, 1 + i // 3)
        _dopisz(k, _zapis(dzien, f"Sprzedaż {i}", KolumnaKpir.SPRZEDAZ, "100.00", numer=f"FS {i}/2027"))
        _dopisz(k, _zapis(dzien, f"Koszt {i}", KolumnaKpir.ZAKUP_TOWAROW, "40.00", numer=f"FZ {i}/2027"))
    marzec = Okres.miesiac(2027, 3)
    przychod = usluga_ksiega.pokaz_ksiege(
        k, PokazKsiege(miesiac=marzec, rok=None, narastajaco=True, skladnik=SkladnikKwoty.PRZYCHOD)
    )
    assert len(przychod.wiersze) == 30
    assert przychod.suma_przychodu == Decimal("3000.00")
    koszt = usluga_ksiega.pokaz_ksiege(
        k, PokazKsiege(miesiac=marzec, rok=None, narastajaco=True, skladnik=SkladnikKwoty.KOSZT)
    )
    assert len(koszt.wiersze) == 30
    assert koszt.suma_kosztow == Decimal("1200.00")


def test_u3_11_miesiac_i_rok_razem_daje_odmowe_okres_listy(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga_ksiega.pokaz_ksiege(k, PokazKsiege(miesiac=Okres.miesiac(2027, 1), rok=2027))
    assert blad.value.kod == "kpir.okres_listy"


def test_sumy_stycznia_z_przykladu_dla_sum_kolumn(k: Kontekst) -> None:
    # Styczeń 2027 z opisu: sprzedaż 1 000,00, pozostałe przychody 200,00, zakup 300,00, koszty uboczne 30,00,
    # wynagrodzenia 400,00, pozostałe wydatki 50,00, inne 999,00 i badania 50,00.
    wpisy = (
        (date(2027, 1, 5), "Sprzedaż", KolumnaKpir.SPRZEDAZ, "1000.00"),
        (date(2027, 1, 6), "Inne przychody", KolumnaKpir.POZOSTALE_PRZYCHODY, "200.00"),
        (date(2027, 1, 7), "Zakup", KolumnaKpir.ZAKUP_TOWAROW, "300.00"),
        (date(2027, 1, 8), "Koszty uboczne", KolumnaKpir.KOSZTY_UBOCZNE, "30.00"),
        (date(2027, 1, 9), "Wynagrodzenia", KolumnaKpir.WYNAGRODZENIA, "400.00"),
        (date(2027, 1, 10), "Pozostałe wydatki", KolumnaKpir.POZOSTALE_WYDATKI, "50.00"),
        (date(2027, 1, 11), "Inne", KolumnaKpir.INNE, "999.00"),
    )
    for dzien, opis, kolumna, kwota in wpisy:
        _dopisz(k, _zapis(dzien, opis, kolumna, kwota))
    # Badania wymagają opisu, więc dostają go osobno.
    _dopisz(k, replace(_zapis(date(2027, 1, 12), "Badania", KolumnaKpir.BADANIA_ROZWOJ, "50.00"), opis_br="Badania"))
    suma = usluga_ksiega.sumy_kolumn(k, Okres.miesiac(2027, 1))
    assert suma.razem_przychod == Decimal("1200.00")
    assert suma.razem_wydatki == Decimal("450.00")
    assert suma.badania_rozwoj == Decimal("50.00")


def test_dokument_z_dwoch_wpisow_daje_jeden_wiersz_80(k: Kontekst) -> None:
    # Faktura zakupu 100,00 i korekta -20,00 to jeden dokument z kwotą 80,00, jak w opisie kroku.
    _dopisz(k, _zapis(date(2027, 1, 10), "Zakup blachy", KolumnaKpir.ZAKUP_TOWAROW, "100.00", numer="FV 5/2027"))
    _dopisz(k, _zapis(date(2027, 1, 15), "Korekta blachy", KolumnaKpir.ZAKUP_TOWAROW, "-20.00", numer="FV 5/2027"))
    dokumenty = usluga_ksiega.dokumenty_miesiaca(k, Okres.miesiac(2027, 1))
    assert len(dokumenty) == 1
    assert dokumenty[0].strona is StronaZapisu.ZAKUP
    assert dokumenty[0].kwota == Decimal("80.00")
    assert dokumenty[0].vat_nieodliczony == Decimal("0")
    assert dokumenty[0].prywatny is False
