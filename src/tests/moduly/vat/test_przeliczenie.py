"""Przeliczenie kwot z walut na złote i moment wewnątrzwspólnotowej dostawy: reguły, usługa i odmowy.

Oczekiwane wartości są policzone ręcznie z tekstu art. 20 ust. 1, art. 31a ust. 1 i art. 106e ust. 11 zd. 3 ustawy o VAT.
Rachunki są zapisane w testach, a nie wyliczone funkcją testowaną. Dzień kursu NBP dla poniedziałku 4.01.2027 to
czwartek 31.12.2026, bo 1.01 jest dniem wolnym, a 2 i 3.01 weekendem.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen import usluga_kurs
from eliczydlo.moduly.rdzen.dane_kurs import WpiszKurs
from eliczydlo.moduly.spis import kody_odmow
from eliczydlo.moduly.vat import usluga
from eliczydlo.moduly.vat.dane_przeliczenie import DanePrzeliczenia, DaneWdt, PrzeliczKwote, Przeznaczenie, ZrodloKursu
from eliczydlo.moduly.vat.operacje import OPERACJE
from eliczydlo.moduly.vat.podstawy import VAT_31A_1, VAT_106E_11_ZD3
from eliczydlo.moduly.vat.reguly_przeliczenie import WYBOR_MOMENT_WDT, WYBOR_PRZELICZENIE_WALUTY
from eliczydlo.moduly.vat.usluga_przeliczenie import ostatni_dzien_ebc
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, firma_testowa, kontekst_testowy

PRZEPISY = wczytaj()
ZWOLNIONY = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.ZWOLNIONY)
CZYNNY = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
ZEGAR = Zegar(datetime(2027, 1, 20, 12, 0, tzinfo=UTC))


def _dane_nbp(
    kwota: str,
    kurs: str,
    dzien_kursu: date,
    dzien_odniesienia: date,
    przeznaczenie: Przeznaczenie = Przeznaczenie.PODSTAWA,
) -> DanePrzeliczenia:
    return DanePrzeliczenia(
        kwota=Decimal(kwota),
        waluta="EUR",
        zrodlo=ZrodloKursu.NBP,
        kurs=Decimal(kurs),
        dzien_kursu=dzien_kursu,
        dzien_odniesienia=dzien_odniesienia,
        ostatni_dzien_ebc=None,
        przeznaczenie=przeznaczenie,
    )


def _przelicz(dane: DanePrzeliczenia) -> Obliczenie:
    return policz(WYBOR_PRZELICZENIE_WALUTY, dane, cechy=ZWOLNIONY, na_dzien=dane.dzien_odniesienia, przepisy=PRZEPISY)


def _wdt(dostawa: date, faktura: date | None = None, cechy: Cechy = CZYNNY) -> Obliczenie:
    return policz(
        WYBOR_MOMENT_WDT, DaneWdt(dostawa=dostawa, faktura=faktura), cechy=cechy, na_dzien=dostawa, przepisy=PRZEPISY
    )


def _kod_odmowy(wywolanie: Callable[[], object]) -> str:
    with pytest.raises(Odmowa) as info:
        wywolanie()
    return info.value.kod


# Ostatni dzień kursu EBC: dni od poniedziałku do piątku, poza zamknięciami TARGET (1.01, Wielki Piątek,
# Poniedziałek Wielkanocny, 1.05, 25 i 26.12).


def test_ostatni_dzien_ebc_pomija_weekend_i_nowy_rok() -> None:
    assert ostatni_dzien_ebc(date(2027, 1, 5)) == date(2027, 1, 4)
    # Poniedziałek po Nowym Roku: niedziela, sobota i piątek 1.01 są pominięte.
    assert ostatni_dzien_ebc(date(2027, 1, 4)) == date(2026, 12, 31)
    # Poniedziałek po Bożym Narodzeniu: niedziela, sobota, piątek 25.12 i sobota 26.12 są pominięte.
    assert ostatni_dzien_ebc(date(2026, 12, 28)) == date(2026, 12, 24)


def test_ostatni_dzien_ebc_pomija_wielkanoc() -> None:
    # Wielkanoc 2026 to 5.04, więc Wielki Piątek to 3.04, a Poniedziałek Wielkanocny to 6.04.
    assert ostatni_dzien_ebc(date(2026, 4, 6)) == date(2026, 4, 2)
    # Wielkanoc 2027 to 28.03, więc Poniedziałek Wielkanocny to 29.03 i Wielki Piątek to 26.03.
    assert ostatni_dzien_ebc(date(2027, 3, 29)) == date(2027, 3, 25)
    # We wtorek 30.03 poniedziałek jest zamknięty, a piątek 26.03 też, więc kurs jest z czwartku 25.03.
    assert ostatni_dzien_ebc(date(2027, 3, 30)) == date(2027, 3, 25)


def test_nbp_kurs_z_dnia_terminu_daje_kwote_w_zlotych() -> None:
    o = _przelicz(_dane_nbp("100", "4.2512", date(2027, 1, 4), date(2027, 1, 5)))
    assert o.kwota("kwota_zl").wartosc == Decimal("425.12")
    assert o.ustalenie("dzien_kursu").wartosc == date(2027, 1, 4)


def test_nbp_w_poniedzialek_kurs_z_dnia_roboczego_przed_nowym_rokiem() -> None:
    # 1.01.2027 to dzień wolny, więc poprzedni dzień roboczy dla 4.01.2027 to czwartek 31.12.2026.
    o = _przelicz(_dane_nbp("100", "4.2512", date(2026, 12, 31), date(2027, 1, 4)))
    assert o.kwota("kwota_zl").wartosc == Decimal("425.12")
    assert o.ustalenie("dzien_kursu").wartosc == date(2026, 12, 31)


def test_nbp_kurs_z_innego_dnia_odmawia_z_dniem_kursu() -> None:
    with pytest.raises(Odmowa) as info:
        _przelicz(_dane_nbp("100", "4.2512", date(2027, 1, 3), date(2027, 1, 5)))
    assert info.value.kod == "vat.kurs_zly_dzien"
    assert info.value.pole == "dzien_kursu"
    assert info.value.komunikat == "Kurs ma być z 04.01.2027."


def test_podatek_z_faktury_zaokragla_do_groszy_z_przepisem() -> None:
    # 10 euro po kursie 4.2525 to 42.525 zł, a połowa grosza zaokrąglana w górę daje 42,53 zł.
    dane = _dane_nbp("10", "4.2525", date(2027, 1, 4), date(2027, 1, 5), Przeznaczenie.PODATEK_FAKTURY)
    o = _przelicz(dane)
    assert o.kwota("kwota_przeliczona").wartosc == Decimal("42.525")
    assert o.kwota("kwota_zl").wartosc == Decimal("42.53")
    assert o.kwota("kwota_zl").przepisy == (VAT_106E_11_ZD3,)


def test_podstawa_zaokragla_do_groszy_bez_przepisu() -> None:
    o = _przelicz(_dane_nbp("10", "4.2525", date(2027, 1, 4), date(2027, 1, 5), Przeznaczenie.PODSTAWA))
    assert o.kwota("kwota_zl").wartosc == Decimal("42.53")
    assert o.kwota("kwota_zl").przepisy == ()


def test_ebc_kurs_z_ostatniego_dnia_przed_dniem() -> None:
    dane = DanePrzeliczenia(
        kwota=Decimal("100"),
        waluta="USD",
        zrodlo=ZrodloKursu.EBC,
        kurs=Decimal("3.9"),
        dzien_kursu=date(2027, 1, 4),
        dzien_odniesienia=date(2027, 1, 5),
        ostatni_dzien_ebc=date(2027, 1, 4),
        przeznaczenie=Przeznaczenie.PODSTAWA,
    )
    assert _przelicz(dane).kwota("kwota_zl").wartosc == Decimal("390")


def _dane_ebc(kurs: Decimal | None, dzien_kursu: date | None) -> DanePrzeliczenia:
    return DanePrzeliczenia(
        kwota=Decimal("100"),
        waluta="USD",
        zrodlo=ZrodloKursu.EBC,
        kurs=kurs,
        dzien_kursu=dzien_kursu,
        dzien_odniesienia=date(2027, 1, 5),
        ostatni_dzien_ebc=date(2027, 1, 4),
        przeznaczenie=Przeznaczenie.PODSTAWA,
    )


def test_ebc_bez_kursu_odmawia_polem_kurs() -> None:
    with pytest.raises(Odmowa) as info:
        _przelicz(_dane_ebc(None, None))
    # Brak jest w kursie i w dniu, odmowa wskazuje pierwsze pole z przepisu: kurs.
    assert info.value.kod == "vat.brak_kursu_ebc_przeliczenia"
    assert info.value.pole == "kurs"
    assert info.value.przepisy == (VAT_31A_1,)


def test_ebc_bez_dnia_kursu_odmawia_polem_dzien_kursu() -> None:
    with pytest.raises(Odmowa) as info:
        _przelicz(_dane_ebc(Decimal("3.9"), None))
    assert info.value.kod == "vat.brak_kursu_ebc_przeliczenia"
    assert info.value.pole == "dzien_kursu"
    assert info.value.przepisy == (VAT_31A_1,)


def test_ebc_komplet_danych_liczy_jak_dotad() -> None:
    # 100 USD po kursie 3,9 zł za dolara to 390,00 zł, a dzień kursu 4.01.2027 jest ostatnim dniem EBC przed 5.01.
    o = _przelicz(_dane_ebc(Decimal("3.9"), date(2027, 1, 4)))
    assert o.kwota("kwota_zl").wartosc == Decimal("390")
    assert o.kwota("kurs").wartosc == Decimal("3.9")
    assert o.ustalenie("dzien_kursu").wartosc == date(2027, 1, 4)


def test_nbp_bez_kursu_to_blad_programu() -> None:
    # Kurs NBP daje usługa z rdzenia razem z dniem, więc brak to błąd programu, nie odmowa dla użytkownika.
    dane = DanePrzeliczenia(
        kwota=Decimal("100"),
        waluta="EUR",
        zrodlo=ZrodloKursu.NBP,
        kurs=None,
        dzien_kursu=None,
        dzien_odniesienia=date(2027, 1, 5),
        ostatni_dzien_ebc=None,
        przeznaczenie=Przeznaczenie.PODSTAWA,
    )
    with pytest.raises(ValueError):
        _przelicz(dane)


def test_ebc_kurs_z_innego_dnia_odmawia() -> None:
    dane = DanePrzeliczenia(
        kwota=Decimal("100"),
        waluta="USD",
        zrodlo=ZrodloKursu.EBC,
        kurs=Decimal("3.9"),
        dzien_kursu=date(2027, 1, 1),
        dzien_odniesienia=date(2027, 1, 5),
        ostatni_dzien_ebc=date(2027, 1, 4),
        przeznaczenie=Przeznaczenie.PODSTAWA,
    )
    with pytest.raises(Odmowa) as info:
        _przelicz(dane)
    assert info.value.kod == "vat.kurs_zly_dzien"
    assert info.value.komunikat == "Kurs ma być z 04.01.2027."


def test_ebc_bez_dnia_ostatniego_kursu_to_blad_programu() -> None:
    dane = DanePrzeliczenia(
        kwota=Decimal("100"),
        waluta="USD",
        zrodlo=ZrodloKursu.EBC,
        kurs=Decimal("3.9"),
        dzien_kursu=date(2027, 1, 4),
        dzien_odniesienia=date(2027, 1, 5),
        ostatni_dzien_ebc=None,
        przeznaczenie=Przeznaczenie.PODSTAWA,
    )
    with pytest.raises(ValueError):
        _przelicz(dane)


def test_wdt_bez_faktury_termin_15_dnia_nastepnego_miesiaca() -> None:
    assert _wdt(date(2026, 3, 10)).ustalenie("dzien_obowiazku").wartosc == date(2026, 4, 15)


def test_wdt_faktura_wczesniej_niz_termin_daje_dzien_faktury() -> None:
    assert _wdt(date(2026, 3, 10), date(2026, 3, 20)).ustalenie("dzien_obowiazku").wartosc == date(2026, 3, 20)


def test_wdt_faktura_w_dniu_dostawy_daje_dzien_dostawy() -> None:
    assert _wdt(date(2026, 3, 10), date(2026, 3, 10)).ustalenie("dzien_obowiazku").wartosc == date(2026, 3, 10)


def test_wdt_faktura_po_terminie_daje_termin() -> None:
    assert _wdt(date(2026, 3, 10), date(2026, 4, 20)).ustalenie("dzien_obowiazku").wartosc == date(2026, 4, 15)


def test_wdt_faktura_przed_dostawa_odmawia() -> None:
    # Faktura 31.08, dostawa 2.09: program nie wybiera między sierpniem a wrześniem, tylko odmawia.
    with pytest.raises(Odmowa) as info:
        _wdt(date(2026, 9, 2), date(2026, 8, 31))
    assert info.value.kod == "vat.wdt_faktura_przed_dostawa"
    assert info.value.pole == "faktura"


def test_wdt_zwolniony_nie_ma_momentu_wdt() -> None:
    assert _kod_odmowy(lambda: _wdt(date(2026, 3, 10), cechy=ZWOLNIONY)) == "vat.wdt_tylko_czynny"


def test_wdt_przed_dniem_wyboru_odmawia_brakiem_reguly() -> None:
    assert _kod_odmowy(lambda: _wdt(date(2024, 12, 31))) == "przepisy.brak_reguly"


def test_wdt_w_2025_bez_danych_odmawia_brakiem_wartosci() -> None:
    # Dane terminu mają początek 1.02.2026, więc wcześniejszy dzień to brak wartości, a nie zgadywany termin.
    assert _kod_odmowy(lambda: _wdt(date(2025, 6, 10))) == "przepisy.brak_wartosci"


def test_kody_i_operacja_sa_w_spisie() -> None:
    kody = kody_odmow()
    assert "vat.kurs_zly_dzien" in kody
    assert "vat.wdt_faktura_przed_dostawa" in kody
    assert "vat.wdt_tylko_czynny" in kody
    assert "vat.brak_kursu_ebc_przeliczenia" in kody
    assert "vat.waluta_przelicz" in {operacja.klucz for operacja in OPERACJE}


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "vat_przeliczenie.sqlite")
    yield replace(kontekst_testowy(conn), przepisy=PRZEPISY, zegar=ZEGAR)
    conn.close()


def _wpisz_kurs(k: Kontekst, dzien: date, kurs: str, tabela: str) -> None:
    usluga_kurs.wpisz_kurs(
        k,
        WpiszKurs(waluta="EUR", dzien=dzien, jednostek=1, kurs=Decimal(kurs), tabela=tabela, data=dzien),
    )


def _nbp(dzien_odniesienia: date) -> PrzeliczKwote:
    return PrzeliczKwote(
        kwota=Decimal("100"),
        waluta="EUR",
        zrodlo=ZrodloKursu.NBP,
        dzien_odniesienia=dzien_odniesienia,
        przeznaczenie=Przeznaczenie.PODSTAWA,
        kurs_ebc=None,
        dzien_kursu_ebc=None,
    )


def _ebc(kurs_ebc: Decimal | None, dzien_kursu_ebc: date | None) -> PrzeliczKwote:
    return PrzeliczKwote(
        kwota=Decimal("100"),
        waluta="EUR",
        zrodlo=ZrodloKursu.EBC,
        dzien_odniesienia=date(2027, 1, 5),
        przeznaczenie=Przeznaczenie.PODATEK_FAKTURY,
        kurs_ebc=kurs_ebc,
        dzien_kursu_ebc=dzien_kursu_ebc,
    )


def test_usluga_nbp_bierze_kurs_z_dnia_terminu(k: Kontekst) -> None:
    _wpisz_kurs(k, date(2027, 1, 4), "4.2512", "001/A/NBP/2027")
    wynik = usluga.przelicz(k, _nbp(date(2027, 1, 5)))
    assert wynik.kwota_zl == Decimal("425.12")
    assert wynik.kurs == Decimal("4.2512")
    assert wynik.dzien_kursu == date(2027, 1, 4)
    assert wynik.tabela == "001/A/NBP/2027"


def test_usluga_nbp_w_poniedzialek_bierze_kurs_z_31_12(k: Kontekst) -> None:
    # Dzień poprzedni to niedziela bez tabeli, więc usługa szuka kursu z 31.12.2026, a nie z 3.01.2027.
    _wpisz_kurs(k, date(2026, 12, 31), "4.2512", "001/A/NBP/2026")
    wynik = usluga.przelicz(k, _nbp(date(2027, 1, 4)))
    assert wynik.dzien_kursu == date(2026, 12, 31)
    assert wynik.tabela == "001/A/NBP/2026"


def test_usluga_nbp_bez_kursu_odmawia(k: Kontekst) -> None:
    assert _kod_odmowy(lambda: usluga.przelicz(k, _nbp(date(2027, 1, 5)))) == "rdzen.brak_kursu"


def test_usluga_ebc_z_podanym_kursem(k: Kontekst) -> None:
    wynik = usluga.przelicz(k, _ebc(Decimal("4.3"), date(2027, 1, 4)))
    assert wynik.kwota_zl == Decimal("430")
    assert wynik.kurs == Decimal("4.3")
    assert wynik.dzien_kursu == date(2027, 1, 4)
    assert wynik.tabela is None


def test_usluga_ebc_bez_kursu_wskazuje_pole(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as brak_kursu:
        usluga.przelicz(k, _ebc(None, date(2027, 1, 4)))
    assert brak_kursu.value.kod == "vat.brak_kursu_ebc_przeliczenia"
    # Pole odmowy to nazwa z formularza operacji, a reguła nazywa je `kurs` i `dzien_kursu`.
    assert brak_kursu.value.pole == "kurs_ebc"
    assert brak_kursu.value.przepisy == (VAT_31A_1,)
    with pytest.raises(Odmowa) as brak_dnia:
        usluga.przelicz(k, _ebc(Decimal("4.3"), None))
    assert brak_dnia.value.kod == "vat.brak_kursu_ebc_przeliczenia"
    assert brak_dnia.value.pole == "dzien_kursu_ebc"


def test_usluga_ebc_z_innym_dniem_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as info:
        usluga.przelicz(k, _ebc(Decimal("4.3"), date(2027, 1, 3)))
    assert info.value.kod == "vat.kurs_zly_dzien"
    assert info.value.komunikat == "Kurs ma być z 04.01.2027."


def test_usluga_moment_wdt_dla_czynnego(k: Kontekst) -> None:
    okres = OkresCech(okno=Okno(date(2026, 1, 1), None), cechy=CZYNNY)
    czynna = replace(k, firma=replace(firma_testowa(), okresy=(okres,)))
    o = usluga.moment_wdt(czynna, DaneWdt(dostawa=date(2026, 3, 10), faktura=None))
    assert o.ustalenie("dzien_obowiazku").wartosc == date(2026, 4, 15)


def test_usluga_moment_wdt_dla_zwolnionego_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as info:
        usluga.moment_wdt(k, DaneWdt(dostawa=date(2026, 3, 10), faktura=None))
    assert info.value.kod == "vat.wdt_tylko_czynny"

