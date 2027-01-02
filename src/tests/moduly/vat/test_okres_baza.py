"""Okres rozliczeniowy VAT na bazie: import z art. 33a, wycofany wpis, Q-19 do Q-21 i pierwszy miesiąc po utracie.

Zegar testowy to 31.12.2026. Firma w testach jest czynna od 2026 r., a profile VAT zaczynają się w 2025 r., żeby
rejestracja nie wyłączała kwartałów w 2026 r. Dane są fikcyjne.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen import usluga_kurs
from eliczydlo.moduly.rdzen.dane_kurs import WpiszKurs
from eliczydlo.moduly.vat import baza_okres, usluga_kasowa, usluga_okres, usluga_wpis
from eliczydlo.moduly.vat.dane import RodzajMalego, ZapiszSprzedazBrutto
from eliczydlo.moduly.vat.dane_okres import (
    RodzajOkresu,
    ZapiszZal15Brak,
    ZapiszZawiadomienie,
    ZapiszZdarzenie,
    ZdarzenieKwartalu,
)
from eliczydlo.moduly.vat.dane_wpis import KwotaPola, NowyWpis, RodzajWpisu
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.baza.okno import zmien_od
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.transakcja import transakcja
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

CZYNNA = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
ZWOLNIONA = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.ZWOLNIONY)


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    try:
        yield replace(kontekst_testowy(conn), przepisy=wczytaj())
    finally:
        conn.close()


def _firma_czynna(k: Kontekst) -> Kontekst:
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=CZYNNA),),
    )
    return replace(k, firma=firma)


def _firma_okresy(k: Kontekst, okresy: tuple[tuple[Okno, Cechy], ...]) -> Kontekst:
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=tuple(OkresCech(okno=okno, cechy=cechy) for okno, cechy in okresy),
    )
    return replace(k, firma=firma)


def _profil_vat(
    k: Kontekst, od: date, czestotliwosc: str | None, metoda_kasowa: int | None = 0, status: str = "czynny"
) -> None:
    with transakcja(k.conn):
        zmien_od(
            k.conn,
            "profil_vat",
            od,
            {"status": status, "czestotliwosc_jpk": czestotliwosc, "metoda_kasowa": metoda_kasowa, "podstawa": "test"},
            teraz=k.zegar.teraz(),
        )


def _przygotuj_male_podatnika(k: Kontekst) -> None:
    # Status małego podatnika na 2026 r. bierze sprzedaż z 2025 r. i kurs EUR na 1.10.2025. Zero to poprawna sprzedaż.
    usluga_kasowa.zapisz_sprzedaz_brutto(k, ZapiszSprzedazBrutto(rok=2025, rodzaj=RodzajMalego.SPRZEDAZ, kwota=Decimal("0.00")))
    usluga_kurs.wpisz_kurs(
        k,
        WpiszKurs(waluta="EUR", dzien=date(2025, 10, 1), jednostek=1, kurs=Decimal("4.2586"), tabela="191/A/NBP/2025", data=date(2025, 10, 1)),
    )


def _bez_zal15(k: Kontekst) -> None:
    # Załącznik 15 bez sprzedaży w 2025 i 2026 r. Bez oświadczenia każdy miesiąc jest nieznany i reguła odmawia.
    usluga_okres.zapisz_zal15_brak(k, ZapiszZal15Brak(od=date(2025, 1, 1), do=date(2026, 12, 31)))


def _zawiadom(k: Kontekst, kwartal: int, dzien: date) -> None:
    usluga_okres.zapisz_zawiadomienie(k, ZapiszZawiadomienie(rok=2026, kwartal=kwartal, dzien=dzien))


def _utrata(k: Kontekst, dzien: date) -> None:
    usluga_okres.zapisz_zdarzenie(k, ZapiszZdarzenie(rodzaj=ZdarzenieKwartalu.UTRATA_PRAWA, dzien=dzien))


def _import(okres: Okres = Okres.miesiac(2026, 2), data_obowiazku: date | None = date(2026, 2, 10)) -> NowyWpis:
    return NowyWpis(
        rodzaj=RodzajWpisu.IMPORT_TOWAROW,
        okres=okres,
        dowod="IMP/1/2026",
        data_wystawienia=date(2026, 2, 10),
        data_sprzedazy=None,
        data_obowiazku=data_obowiazku,
        data_wplywu=None,
        nr_ksef=None,
        off=False,
        bfk=False,
        typ_dokumentu=None,
        faktura_sprzedazy_id=None,
        faktura_zakupu_id=None,
        kraj=None,
        nr_kontrahenta=None,
        nazwa_kontrahenta=None,
        waluta="PLN",
        kwota_wal=None,
        kurs=None,
        tabela_nbp=None,
        stawka=Decimal("0.23"),
        wartosc=Decimal("1000.00"),
        ilosc=None,
        opis=None,
        prawo_do_odliczenia=None,
        proporcja=None,
        srodek_trwaly=None,
        podatek_dokumentu=None,
        udzial_pojazdu=None,
        kasowa=False,
        nabywca_czynny=None,
        tp=False,
        powod_braku_vat=None,
        data_powrotu=None,
        call_off_id=None,
        wylaczenie_id=None,
        kwoty=(KwotaPola("K_25", Decimal("1000.00")),),
        oznaczenia=(),
    )


def test_import_33a_z_kwartalu_czyta_dzien_obowiazku_z_wpisu(k: Kontekst) -> None:
    k = _firma_czynna(k)
    with transakcja(k.conn):
        usluga_wpis.dodaj_wpis(k, _import())
    assert baza_okres.importy_33a(k.conn) == (date(2026, 2, 10),)


def test_import_33a_bez_dnia_obowiazku_bierze_pierwszy_dzien_miesiaca(k: Kontekst) -> None:
    k = _firma_czynna(k)
    with transakcja(k.conn):
        usluga_wpis.dodaj_wpis(k, _import(data_obowiazku=None))
    assert baza_okres.importy_33a(k.conn) == (date(2026, 2, 1),)


def test_wycofany_import_33a_nie_wchodzi_do_okresu(k: Kontekst) -> None:
    k = _firma_czynna(k)
    with transakcja(k.conn):
        wpis_id = usluga_wpis.dodaj_wpis(k, _import()).id
    with transakcja(k.conn):
        usluga_wpis.stornuj_wpis(k, wpis_id, "pomyłka")
    assert baza_okres.importy_33a(k.conn) == ()


def test_q19_czestotliwosc_null_to_odmowa(k: Kontekst) -> None:
    k = _firma_czynna(k)
    _profil_vat(k, date(2025, 1, 1), None, None)
    with pytest.raises(Odmowa) as blad:
        usluga_okres.okres_rozliczeniowy(k, Okres.kwartal(2026, 4))
    assert blad.value.kod == "vat.czestotliwosc_nieznana"


def test_q20_zwolniony_nie_ma_okresu_i_nie_skada_jpk_miesiecznego(k: Kontekst) -> None:
    # Atrapa firmy jest zwolniona, więc nie ma profilu VAT do czytania.
    with pytest.raises(Odmowa) as blad:
        usluga_okres.okres_rozliczeniowy(k, Okres.kwartal(2026, 4))
    assert blad.value.kod == "vat.tylko_czynny"
    assert usluga_okres.jpk_miesieczny(k, date(2026, 10, 15)) is False


def test_q21_miesieczny_tylko_w_q1_daje_jpk_w_roku(k: Kontekst) -> None:
    k = _firma_czynna(k)
    _przygotuj_male_podatnika(k)
    _bez_zal15(k)
    _profil_vat(k, date(2025, 1, 1), "miesieczna")
    _profil_vat(k, date(2026, 4, 1), "kwartalna")
    _zawiadom(k, 2, date(2026, 5, 20))
    _zawiadom(k, 3, date(2026, 8, 20))
    _zawiadom(k, 4, date(2026, 11, 20))
    assert usluga_okres.rodzaj_okresu(k, Okres.miesiac(2026, 2)) is RodzajOkresu.MIESIAC
    # Zmiana z miesięcznej na kwartalną nie zaczyna nowej rejestracji, więc maj nie wpada w wyłączenie.
    assert usluga_okres.rodzaj_okresu(k, Okres.miesiac(2026, 5)) is RodzajOkresu.KWARTAL
    assert usluga_okres.jpk_v7m_w_roku(k, 2026) is True


def test_q21_caly_rok_kwartalnie_nie_ma_jpk_miesiecznego(k: Kontekst) -> None:
    k = _firma_czynna(k)
    _przygotuj_male_podatnika(k)
    _bez_zal15(k)
    _profil_vat(k, date(2025, 1, 1), "kwartalna")
    _zawiadom(k, 1, date(2026, 2, 20))
    _zawiadom(k, 2, date(2026, 5, 20))
    _zawiadom(k, 3, date(2026, 8, 20))
    _zawiadom(k, 4, date(2026, 11, 20))
    assert usluga_okres.jpk_v7m_w_roku(k, 2026) is False


def test_pierwszy_miesiac_po_utracie_w_drugim_miesiacu_kwartalu(k: Kontekst) -> None:
    # Utrata 20.08.2026 wypada w drugim miesiącu III kwartału, więc termin za lipiec to 25.09.2026.
    k = _firma_czynna(k)
    _przygotuj_male_podatnika(k)
    _bez_zal15(k)
    _profil_vat(k, date(2025, 1, 1), "kwartalna")
    _zawiadom(k, 1, date(2026, 2, 20))
    _zawiadom(k, 2, date(2026, 5, 20))
    _utrata(k, date(2026, 8, 20))
    assert usluga_okres.pierwszy_miesiac_po_utracie(k, Okres.miesiac(2026, 7)) is True
    assert usluga_okres.pierwszy_miesiac_po_utracie(k, Okres.miesiac(2026, 8)) is False
    assert usluga_okres.pierwszy_miesiac_po_utracie(k, Okres.miesiac(2026, 9)) is False
    termin = usluga_okres.okres_rozliczeniowy(k, Okres.kwartal(2026, 3)).termin("termin_pierwszego_miesiaca")
    assert termin is not None
    assert termin.dzien == date(2026, 9, 25)


def test_czynna_do_15_11_liczy_iv_kwartal_z_ostatniego_dnia_czynnosci(k: Kontekst) -> None:
    # Firma czynna do 15.11.2026 rozlicza IV kwartał: cechy biorą się z ostatniego dnia, w którym była czynna.
    k = _firma_okresy(
        k,
        ((Okno(date(2026, 1, 1), date(2026, 11, 15)), CZYNNA), (Okno(date(2026, 11, 16), None), ZWOLNIONA)),
    )
    _przygotuj_male_podatnika(k)
    _bez_zal15(k)
    _profil_vat(k, date(2025, 1, 1), "kwartalna")
    _profil_vat(k, date(2026, 11, 16), None, None, status="zwolniony")
    _zawiadom(k, 4, date(2026, 10, 20))
    wynik = usluga_okres.okres_rozliczeniowy(k, Okres.kwartal(2026, 4))
    assert wynik.ustalenie("okres").wartosc == "KWARTAL"
    assert wynik.ustalenie("powod").wartosc == "zawiadomienie"


def test_zwolniona_przez_caly_iv_kwartal_odmawia(k: Kontekst) -> None:
    k = _firma_okresy(
        k,
        ((Okno(date(2026, 1, 1), date(2026, 9, 30)), CZYNNA), (Okno(date(2026, 10, 1), None), ZWOLNIONA)),
    )
    with pytest.raises(Odmowa) as blad:
        usluga_okres.okres_rozliczeniowy(k, Okres.kwartal(2026, 4))
    assert blad.value.kod == "vat.tylko_czynny"


def test_zwolniona_od_poczatku_kwartalu_i_czynna_od_srodka_liczy_sie(k: Kontekst) -> None:
    # Zwolniona od 1.10.2026 i czynna od 15.11.2026: cechy są z 31.12, więc kwartał nie dostaje odmowy czynności.
    k = _firma_okresy(
        k,
        (
            (Okno(date(2026, 1, 1), date(2026, 9, 30)), CZYNNA),
            (Okno(date(2026, 10, 1), date(2026, 11, 14)), ZWOLNIONA),
            (Okno(date(2026, 11, 15), None), CZYNNA),
        ),
    )
    _przygotuj_male_podatnika(k)
    _bez_zal15(k)
    _profil_vat(k, date(2025, 1, 1), "kwartalna")
    _profil_vat(k, date(2026, 10, 1), None, None, status="zwolniony")
    _profil_vat(k, date(2026, 11, 15), "kwartalna")
    _zawiadom(k, 4, date(2026, 11, 20))
    wynik = usluga_okres.okres_rozliczeniowy(k, Okres.kwartal(2026, 4))
    assert wynik.ustalenie("okres").wartosc == "KWARTAL"
    assert wynik.ustalenie("powod").wartosc == "zawiadomienie"
