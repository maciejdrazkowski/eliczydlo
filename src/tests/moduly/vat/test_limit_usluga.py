"""Usługa limitu zwolnienia: odczyt limitu, powrót, zapisy sprzedaży i oznaczenia.

Oczekiwane wartości są zapisane ręcznie z kontraktu N04-1-10 i z przykładów, nie wyliczone przez testowaną funkcję.
Dane są fikcyjne. Zapisy idą w transakcji, tak jak w innych testach vat.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.faktury import usluga_odczyt as faktury_odczyt
from eliczydlo.moduly.rdzen import usluga_zapisy
from eliczydlo.moduly.vat import usluga_limit, usluga_wpis, usluga_zwolnienie
from eliczydlo.moduly.vat.dane import (
    CofnijOznaczenie,
    OznaczSprzedaz,
    PierwszaCzynnosc,
    PokazLimit,
    PokazPowrot,
    Przyczyna,
    RodzajCzynnosci,
    SprzedazBezFaktur,
    SprzedazRoku,
    Wylaczenie,
    ZapiszPrzyczyne,
    ZapiszWylaczenie,
)
from eliczydlo.moduly.vat.dane_wpis import KwotaPola, NowyWpis, RodzajWpisu
from eliczydlo.moduly.vat.operacje_limit import OPERACJE
from eliczydlo.operacje.deklaracja import WynikKarta
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.baza.okno import zmien_od
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.faktury_sprzedazy import CHWILA, szkic_sprzedazy, wstaw, zatwierdz_sprzedaz
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn: sqlite3.Connection = baza_testowa(tmp_path / "firma.sqlite")
    try:
        yield replace(kontekst_testowy(conn), przepisy=wczytaj())
    finally:
        conn.close()


def _kod(odmowa: Odmowa) -> str:
    return odmowa.kod


# Odmowy, które nie zależą od reguł: brak dnia pierwszej czynności i brak sumy z poprzedniego roku.


def test_limit_brak_pierwszej_czynnosci_to_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga_limit.limit_zwolnienia(k, PokazLimit(rok=2026))
    assert _kod(blad.value) == "vat.brak_pierwszej_czynnosci"
    assert blad.value.pole == "rok"


def test_limit_bez_sprzedazy_poprzedniego_roku_to_odmowa(k: Kontekst) -> None:
    # Firma sprzedawała wcześniej, niż program zna, a nie wpisano sprzedaży za poprzedni rok: usiłując policzyć, brakuje jej.
    with transakcja(k.conn):
        usluga_limit.rozpoczecie_zapisz(k, PierwszaCzynnosc(dzien=None))
    with pytest.raises(Odmowa) as blad:
        usluga_limit.limit_zwolnienia(k, PokazLimit(rok=2026))
    assert _kod(blad.value) == "vat.brak_sprzedazy_poprzedniego_roku"
    assert blad.value.pole == "rok"


# Zapisy sprzedaży bez faktur i sumy roku.


def test_sprzedaz_bez_faktur_zapisz_kod_zawiera_rodzaj_i_polecenie(k: Kontekst) -> None:
    dane = SprzedazBezFaktur(
        dzien=date(2026, 9, 15),
        rodzaj=RodzajCzynnosci.SPRZEDAZ_KRAJOWA,
        kwota=Decimal("1000.00"),
        powiazany_zaniza=False,
        wartosc_rynkowa=None,
    )
    with transakcja(k.conn):
        zapisane = usluga_limit.sprzedaz_bez_faktur_zapisz(k, dane)
    assert zapisane.id > 0
    kwoty = usluga_zapisy.kwoty_wpisane(k, "vat_sprzedaz_bez_faktur", Okres.rok(2026))
    assert len(kwoty) == 1
    assert kwoty[0].kod == f"SPRZEDAZ_KRAJOWA:{k.id_polecenia}"
    assert kwoty[0].kwota == Decimal("1000.00")


def test_sprzedaz_roku_druga_suma_tego_samego_roku_to_odmowa(k: Kontekst) -> None:
    with transakcja(k.conn):
        usluga_limit.sprzedaz_roku_zapisz(k, SprzedazRoku(rok=2026, do=None, kwota=Decimal("50000.00")))
    with pytest.raises(Odmowa) as blad, transakcja(k.conn):
        usluga_limit.sprzedaz_roku_zapisz(k, SprzedazRoku(rok=2026, do=date(2026, 6, 30), kwota=Decimal("1")))
    assert _kod(blad.value) == "vat.suma_roku_jest"


def test_sprzedaz_roku_do_w_innym_roku_to_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad, transakcja(k.conn):
        usluga_limit.sprzedaz_roku_zapisz(k, SprzedazRoku(rok=2026, do=date(2027, 1, 5), kwota=Decimal("1")))
    assert _kod(blad.value) == "vat.sprzedaz_roku_inny_rok"


def test_zapis_z_przyszlosci_to_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad, transakcja(k.conn):
        usluga_limit.sprzedaz_bez_faktur_zapisz(
            k,
            SprzedazBezFaktur(
                dzien=date(2099, 1, 1),
                rodzaj=RodzajCzynnosci.SPRZEDAZ_KRAJOWA,
                kwota=Decimal("1"),
                powiazany_zaniza=False,
                wartosc_rynkowa=None,
            ),
        )
    assert _kod(blad.value) == "vat.sprzedaz_z_przyszlosci"
    assert blad.value.pole == "dzien"


# Oznaczenia rodzaju sprzedaży.


def test_oznacz_nieistniejaca_sprzedaz_to_odmowa(k: Kontekst) -> None:
    # Faktura o numerze 999 nie istnieje w tej bazie, więc oznaczenie nie ma czego wskazać.
    with pytest.raises(Odmowa) as blad, transakcja(k.conn):
        usluga_limit.sprzedaz_oznacz(k, OznaczSprzedaz(zrodlo="wpis:999:K_20", rodzaj=RodzajCzynnosci.EKSPORT))
    assert _kod(blad.value) == "vat.brak_sprzedazy_do_oznaczenia"


def test_oznacz_faktury_numer_999_to_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad, transakcja(k.conn):
        usluga_limit.sprzedaz_oznacz(k, OznaczSprzedaz(zrodlo="faktura:999", rodzaj=RodzajCzynnosci.EKSPORT))
    assert _kod(blad.value) == "vat.brak_sprzedazy_do_oznaczenia"
    assert blad.value.pole == "zrodlo"


def test_oznacz_szkic_faktury_to_odmowa(k: Kontekst) -> None:
    faktura_id = szkic_sprzedazy(k.conn)
    with pytest.raises(Odmowa) as blad, transakcja(k.conn):
        usluga_limit.sprzedaz_oznacz(k, OznaczSprzedaz(zrodlo=f"faktura:{faktura_id}", rodzaj=RodzajCzynnosci.EKSPORT))
    assert _kod(blad.value) == "vat.brak_sprzedazy_do_oznaczenia"


def test_oznacz_wystawiona_faktura_zapisuje_oznaczenie(k: Kontekst) -> None:
    faktura_id = szkic_sprzedazy(k.conn)
    zatwierdz_sprzedaz(k.conn, faktura_id)
    with transakcja(k.conn):
        zapisane = usluga_limit.sprzedaz_oznacz(
            k, OznaczSprzedaz(zrodlo=f"faktura:{faktura_id}", rodzaj=RodzajCzynnosci.EKSPORT)
        )
    wiersz = k.conn.execute(
        "SELECT faktura_sprzedazy_id, rodzaj FROM vat_sprzedaz_rodzaj WHERE id = ?", (zapisane.id,)
    ).fetchone()
    assert wiersz == (faktura_id, "eksport")


def test_drugie_oznaczenie_tej_samej_sprzedazy_odmawia_do_cofniecia(k: Kontekst) -> None:
    # Pomyłka z recenzji: ta sama sprzedaż oznaczona dwa razy. Baza nie może mieć dwóch czynnych oznaczeń jednej sprzedaży.
    faktura_id = szkic_sprzedazy(k.conn)
    zatwierdz_sprzedaz(k.conn, faktura_id)
    with transakcja(k.conn):
        pierwsze = usluga_limit.sprzedaz_oznacz(
            k, OznaczSprzedaz(zrodlo=f"faktura:{faktura_id}", rodzaj=RodzajCzynnosci.SRODEK_TRWALY)
        )
    with pytest.raises(Odmowa) as blad, transakcja(k.conn):
        usluga_limit.sprzedaz_oznacz(k, OznaczSprzedaz(zrodlo=f"faktura:{faktura_id}", rodzaj=RodzajCzynnosci.EKSPORT))
    assert _kod(blad.value) == "baza.jest_czynny"
    # Cofnięcie pierwszego oznaczenia zdejmuje je, więc zostaje tylko nowe, czynne oznaczenie.
    with transakcja(k.conn):
        usluga_limit.sprzedaz_oznaczenie_cofnij(k, CofnijOznaczenie(oznaczenie_id=pierwsze.id, powod="pomyłka"))
    with transakcja(k.conn):
        usluga_limit.sprzedaz_oznacz(k, OznaczSprzedaz(zrodlo=f"faktura:{faktura_id}", rodzaj=RodzajCzynnosci.EKSPORT))
    czynne = k.conn.execute(
        "SELECT id FROM vat_sprzedaz_rodzaj s WHERE s.faktura_sprzedazy_id = ? AND s.cofa_id IS NULL "
        "AND NOT EXISTS (SELECT 1 FROM vat_sprzedaz_rodzaj c WHERE c.cofa_id = s.id)",
        (faktura_id,),
    ).fetchall()
    assert len(czynne) == 1


def test_zrodlo_bez_prefiksu_to_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad, transakcja(k.conn):
        usluga_limit.sprzedaz_oznacz(k, OznaczSprzedaz(zrodlo="cokolwiek", rodzaj=RodzajCzynnosci.EKSPORT))
    assert _kod(blad.value) == "vat.brak_sprzedazy_do_oznaczenia"
    assert blad.value.pole == "zrodlo"


def test_cofnij_nieistniejace_oznaczenie_to_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad, transakcja(k.conn):
        usluga_limit.sprzedaz_oznaczenie_cofnij(k, CofnijOznaczenie(oznaczenie_id=12345, powod="pomyłka"))
    assert _kod(blad.value) == "vat.brak_sprzedazy_do_oznaczenia"
    assert blad.value.pole == "oznaczenie_id"


def test_cofniecie_oznaczenia_spoza_czynnych_to_odmowa_bez_zapisu(k: Kontekst) -> None:
    # Nie ma oznaczenia o tym numerze, więc cofnięcie odmawia przed jakimkolwiek zapisem.
    with pytest.raises(Odmowa) as blad, transakcja(k.conn):
        usluga_limit.sprzedaz_oznaczenie_cofnij(k, CofnijOznaczenie(oznaczenie_id=1, powod="pomyłka"))
    assert _kod(blad.value) == "vat.brak_sprzedazy_do_oznaczenia"
    assert blad.value.pole == "oznaczenie_id"


# Powrót do zwolnienia: odmowa, gdy firma zwolniona nie wraca.


def test_powrot_firmy_zwolnionej_to_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga_limit.powrot(k, PokazPowrot(dzien=date(2026, 12, 31)))
    assert _kod(blad.value) == "vat.powrot_zwolniony"


# Dzień pierwszej czynności: kod DZIEN i WCZESNIEJ.


def test_rozpoczecie_zapisz_dzien_daje_kod_dzien(k: Kontekst) -> None:
    with transakcja(k.conn):
        usluga_limit.rozpoczecie_zapisz(k, PierwszaCzynnosc(dzien=date(2026, 9, 1)))
    wpis = usluga_zapisy.oswiadczenia(k, "vat_rozpoczecie", Okres(date(2026, 1, 1), date(2026, 12, 31)))
    assert len(wpis) == 1
    assert wpis[0].kod == "DZIEN"
    assert wpis[0].od == date(2026, 9, 1)
    assert wpis[0].do == date(2026, 9, 1)


def test_rozpoczecie_zapisz_wczesniej_daje_kod_wczesniej_z_1_stycznia(k: Kontekst) -> None:
    with transakcja(k.conn):
        usluga_limit.rozpoczecie_zapisz(k, PierwszaCzynnosc(dzien=None))
    wpis = usluga_zapisy.oswiadczenia(k, "vat_rozpoczecie", Okres(date(2026, 1, 1), date(2026, 12, 31)))
    assert len(wpis) == 1
    assert wpis[0].kod == "WCZESNIEJ"
    assert wpis[0].od == date(2026, 1, 1)


# Limit: przekroczenie, miesiące i odczyt na przykładzie z kontraktu (punkty 7–9 kroku).


def _firma_z_zwolnieniem(k: Kontekst) -> Kontekst:
    with transakcja(k.conn):
        usluga_limit.rozpoczecie_zapisz(k, PierwszaCzynnosc(dzien=date(2026, 1, 1)))
    return k


def test_limit_przekroczony_o_grosz_odbiera_zwolnienie(k: Kontekst) -> None:
    kk = _firma_z_zwolnieniem(k)
    with transakcja(kk.conn):
        usluga_limit.sprzedaz_bez_faktur_zapisz(
            kk,
            SprzedazBezFaktur(
                dzien=date(2026, 9, 15),
                rodzaj=RodzajCzynnosci.SPRZEDAZ_KRAJOWA,
                kwota=Decimal("240000.00"),
                powiazany_zaniza=False,
                wartosc_rynkowa=None,
            ),
        )
        usluga_limit.sprzedaz_bez_faktur_zapisz(
            kk,
            SprzedazBezFaktur(
                dzien=date(2026, 10, 3),
                rodzaj=RodzajCzynnosci.SPRZEDAZ_KRAJOWA,
                kwota=Decimal("0.01"),
                powiazany_zaniza=False,
                wartosc_rynkowa=None,
            ),
        )
    stan = usluga_limit.limit_zwolnienia(kk, PokazLimit(rok=2026))
    # 240 000,00 mieści się w limicie, 0,01 zł więcej już nie: dzień utraty to dzień tej czynności.
    assert stan.zwolnienie is False
    assert stan.dzien_utraty == date(2026, 10, 3)
    assert stan.wartosc_sprzedazy == Decimal("240000.01")
    assert stan.limit == Decimal("240000.00")
    assert stan.czynnosc is not None
    assert stan.czynnosc.dzien == date(2026, 10, 3)


def test_limit_miesiace_zaczynaja_sie_od_stycznia_z_zerami(k: Kontekst) -> None:
    kk = _firma_z_zwolnieniem(k)
    with transakcja(kk.conn):
        usluga_limit.sprzedaz_bez_faktur_zapisz(
            kk,
            SprzedazBezFaktur(
                dzien=date(2026, 9, 15),
                rodzaj=RodzajCzynnosci.SPRZEDAZ_KRAJOWA,
                kwota=Decimal("1000.00"),
                powiazany_zaniza=False,
                wartosc_rynkowa=None,
            ),
        )
    stan = usluga_limit.limit_zwolnienia(kk, PokazLimit(rok=2026))
    # Miesiące idą od stycznia do wrześniowej czynności; sty–sie są zerami.
    wartosci = [(m.okres.od.month, m.wartosc) for m in stan.miesiace]
    assert wartosci[0] == (1, Decimal(0))
    assert wartosci[7] == (8, Decimal(0))
    assert wartosci[8] == (9, Decimal("1000.00"))
    # Bez późniejszych czynności suma miesięcy równa się wartości sprzedaży.
    assert sum((m.wartosc for m in stan.miesiace), Decimal(0)) == stan.wartosc_sprzedazy


# Poprawki recenzji paczki 1: pola podstawy, K_10, dzień pierwszej sprzedaży i BRAK przed wyłączeniem.


def _wpis_sprzedazy(kwoty: tuple[KwotaPola, ...]) -> NowyWpis:
    # Wpis krajowej sprzedaży z ewidencji za styczeń 2026 r.; kwoty podaje wywołujący.
    return NowyWpis(
        rodzaj=RodzajWpisu.SPRZEDAZ,
        okres=Okres.miesiac(2026, 1),
        dowod="FV/1/2026",
        data_wystawienia=date(2026, 1, 15),
        data_sprzedazy=None,
        data_obowiazku=date(2026, 1, 15),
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
        kwoty=kwoty,
        oznaczenia=(),
    )


def test_do_limitu_wchodzi_tylko_podstawa_bez_podatku(k: Kontekst) -> None:
    # Przekazanie z ewidencji: podstawa 1000 zł i VAT 230 zł. Limit liczy 1000 zł, nie 1230 zł.
    kk = _firma_z_zwolnieniem(k)
    with transakcja(kk.conn):
        usluga_wpis.dodaj_wpis(
            kk, _wpis_sprzedazy((KwotaPola("K_19", Decimal("1000.00")), KwotaPola("K_20", Decimal("230.00"))))
        )
    stan = usluga_limit.limit_zwolnienia(kk, PokazLimit(rok=2026))
    assert stan.wartosc_sprzedazy == Decimal("1000.00")


def test_sprzedaz_zwolniona_k10_bez_oznaczenia_odmawia(k: Kontekst) -> None:
    # K_10 to sprzedaż zwolniona z art. 43. Art. 113 ust. 2 pkt 2 wyłącza ją z limitu tylko w części, więc bez
    # oznaczenia program nie zgaduje rodzaju i odmawia.
    kk = _firma_z_zwolnieniem(k)
    with transakcja(kk.conn):
        usluga_wpis.dodaj_wpis(kk, _wpis_sprzedazy((KwotaPola("K_10", Decimal("300000.00")),)))
    with pytest.raises(Odmowa) as blad:
        usluga_limit.limit_zwolnienia(kk, PokazLimit(rok=2026))
    assert _kod(blad.value) == "vat.brak_rodzaju_sprzedazy"


def test_dzien_pierwszej_sprzedazy_z_innego_roku_jest_znany(k: Kontekst) -> None:
    # Dzień z 2025 r. nie leży w latach 2026 i 2027, ale program go zna,
    # więc odmowa dotyczy sprzedaży z poprzedniego roku.
    with transakcja(k.conn):
        usluga_limit.rozpoczecie_zapisz(k, PierwszaCzynnosc(dzien=date(2025, 6, 1)))
    with pytest.raises(Odmowa) as blad:
        usluga_limit.limit_zwolnienia(k, PokazLimit(rok=2027))
    assert _kod(blad.value) == "vat.brak_sprzedazy_poprzedniego_roku"


def test_brak_zapisany_przed_wylaczeniem_nie_kasuje_wylaczenia(k: Kontekst) -> None:
    # BRAK na rok 2026 i doradztwo od 5.10.2026: od tego dnia zwolnienia nie ma, a BRAK nie może tego unieważnić.
    kk = _firma_z_zwolnieniem(k)
    with transakcja(kk.conn):
        usluga_zwolnienie.zapisz_wylaczenie(kk, ZapiszWylaczenie(kod=None, od=date(2026, 9, 1), do=None))
        usluga_zwolnienie.zapisz_wylaczenie(
            kk, ZapiszWylaczenie(kod=Wylaczenie.DORADZTWO, od=date(2026, 10, 5), do=None)
        )
    stan = usluga_limit.limit_zwolnienia(kk, PokazLimit(rok=2026))
    assert stan.zwolnienie is False
    assert stan.dzien_utraty == date(2026, 10, 5)
    assert stan.wylaczenia_sprawdzone is True


# Powrót do zwolnienia, profil VAT i sprzedaż poza krajem (recenzja paczki 1: r095, r101, r102).
# Zegar stoi w 2029 r., bo sprzedaż za lata 2025 do 2028 nie może być z przyszłości. Reguła powrotu zaczyna się
# 26.08.2026 r., więc powroty bada się w dniach od 1.09.2026 r.

_STATUS_CECH: dict[str, StatusVat] = {"czynny": StatusVat.CZYNNY, "zwolniony": StatusVat.ZWOLNIONY}


def _z_zegarem(k: Kontekst) -> Kontekst:
    return replace(k, zegar=Zegar(datetime(2029, 1, 20, 12, tzinfo=UTC)))


def _profil_vat(k: Kontekst, wpisy: tuple[tuple[date, str, str | None], ...]) -> Kontekst:
    # Profil zapisuje się w bazie przez zmien_od, jak w testach rdzenia. Cechy firmy dla powrotu biorą się z tych samych
    # okien, bo firma testowa jest statyczna i zawsze zwolniona.
    with transakcja(k.conn):
        for od, status, czestotliwosc in wpisy:
            zmien_od(
                k.conn,
                "profil_vat",
                od,
                {"status": status, "czestotliwosc_jpk": czestotliwosc, "metoda_kasowa": 0, "podstawa": "test"},
                teraz=k.zegar.teraz(),
            )
    okresy: list[OkresCech] = []
    for numer, (od, status, _) in enumerate(wpisy):
        do = wpisy[numer + 1][0] - timedelta(days=1) if numer + 1 < len(wpisy) else None
        cechy = Cechy(
            forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=_STATUS_CECH[status]
        )
        okresy.append(OkresCech(okno=Okno(od, do), cechy=cechy))
    return replace(k, firma=replace(k.firma, okresy=tuple(okresy)))


def _przyczyna(k: Kontekst, dzien: date, przyczyna: Przyczyna) -> None:
    with transakcja(k.conn):
        usluga_zwolnienie.zapisz_przyczyne(k, ZapiszPrzyczyne(dzien=dzien, przyczyna=przyczyna))


def _brak_wylaczen(k: Kontekst, rok: int) -> None:
    with transakcja(k.conn):
        usluga_zwolnienie.zapisz_wylaczenie(k, ZapiszWylaczenie(kod=None, od=date(rok, 1, 1), do=None))


def _sprzedaz_roku(k: Kontekst, rok: int, kwota: str) -> None:
    with transakcja(k.conn):
        usluga_limit.sprzedaz_roku_zapisz(k, SprzedazRoku(rok=rok, do=None, kwota=Decimal(kwota)))


# r095-1 (krytyczna): brak danych za 2025 r. nie może dać sprzedaży 0 zł i powrotu od 1.01.2026.


def test_powrot_bez_sprzedazy_2025_odmawia(k: Kontekst) -> None:
    kk = _profil_vat(
        _z_zegarem(k), ((date(2025, 1, 1), "zwolniony", None), (date(2025, 3, 10), "czynny", "miesieczna"))
    )
    _przyczyna(kk, date(2025, 3, 10), Przyczyna.LIMIT)
    _brak_wylaczen(kk, 2026)
    with pytest.raises(Odmowa) as blad:
        usluga_limit.powrot(kk, PokazPowrot(dzien=date(2026, 9, 1)))
    assert _kod(blad.value) == "vat.brak_sprzedazy_2025"


def test_powrot_z_sprzedaza_2025_ponad_limit_nie_jest_pewny(k: Kontekst) -> None:
    # Sprzedaż 500 000 zł za 2025 r. przekracza limit, więc zdanie nie może mówić, że firma może wrócić.
    kk = _profil_vat(
        _z_zegarem(k), ((date(2025, 1, 1), "zwolniony", None), (date(2025, 3, 10), "czynny", "miesieczna"))
    )
    _przyczyna(kk, date(2025, 3, 10), Przyczyna.LIMIT)
    _sprzedaz_roku(kk, 2025, "500000.00")
    _brak_wylaczen(kk, 2026)
    stan = usluga_limit.powrot(kk, PokazPowrot(dzien=date(2026, 9, 1)))
    operacja = next(op for op in OPERACJE if op.klucz == "vat.powrot")
    assert isinstance(operacja.wynik, WynikKarta)
    zdanie = operacja.wynik.zdanie(stan)
    assert zdanie.startswith("Powrót do zwolnienia nie jest pewny")
    assert "może" not in zdanie


# r095-6 i r102-2: dzień utraty to początek ciągu okien czynnych, a nie początek bieżącego okna profilu.


def test_dzien_utraty_cofa_sie_po_oknach_czynnych(k: Kontekst) -> None:
    # Utrata 10.03.2025 przez limit, od 1.04.2026 rozliczenie kwartalne (nowe okno). Przyczyna jest na 10.03.2025.
    kk = _profil_vat(
        _z_zegarem(k),
        (
            (date(2025, 1, 1), "zwolniony", None),
            (date(2025, 3, 10), "czynny", "miesieczna"),
            (date(2026, 4, 1), "czynny", "kwartalna"),
        ),
    )
    _przyczyna(kk, date(2025, 3, 10), Przyczyna.LIMIT)
    _sprzedaz_roku(kk, 2025, "100000.00")
    _sprzedaz_roku(kk, 2026, "100000.00")
    _brak_wylaczen(kk, 2027)
    stan = usluga_limit.powrot(kk, PokazPowrot(dzien=date(2027, 2, 1)))
    # Przepis przejściowy: sprzedaż 2025 r. mieści się w limicie, więc powrót od 1.01.2026, a nie od 1.01.2028.
    assert stan.czekanie.ustalenie("najwczesniej").wartosc == date(2026, 1, 1)
    assert stan.przeszkody == ()


def test_powrot_po_utracie_w_2027_na_kwartaly_w_2028_liczy_od_utraty(k: Kontekst) -> None:
    # Utrata 10.03.2027 przez limit, od 1.07.2028 rozliczenie kwartalne. Powrót od 1.01.2029, nie od 1.01.2030.
    kk = _profil_vat(
        _z_zegarem(k),
        (
            (date(2026, 1, 1), "zwolniony", None),
            (date(2027, 3, 10), "czynny", "miesieczna"),
            (date(2028, 7, 1), "czynny", "kwartalna"),
        ),
    )
    _przyczyna(kk, date(2027, 3, 10), Przyczyna.LIMIT)
    _sprzedaz_roku(kk, 2028, "100000.00")
    _brak_wylaczen(kk, 2029)
    stan = usluga_limit.powrot(kk, PokazPowrot(dzien=date(2029, 1, 15)))
    assert stan.czekanie.ustalenie("najwczesniej").wartosc == date(2029, 1, 1)
    assert stan.czekanie.ustalenie("moze_wrocic").wartosc is True
    assert stan.przeszkody == ()


# r095-7: czynne wyłączenie ze zwolnienia przy minionym czekaniu nie daje zdania „może wrócić”.


def test_powrot_przy_czynnym_wylaczeniu_nie_jest_pewny(k: Kontekst) -> None:
    # Utrata 1.01.2027 przez wyłączenie (doradztwo). Czekanie mija 1.01.2029, ale doradztwo trwa nadal.
    kk = _profil_vat(_z_zegarem(k), ((date(2026, 1, 1), "zwolniony", None), (date(2027, 1, 1), "czynny", "miesieczna")))
    _przyczyna(kk, date(2027, 1, 1), Przyczyna.WYLACZENIE)
    _sprzedaz_roku(kk, 2028, "100000.00")
    with transakcja(kk.conn):
        usluga_zwolnienie.zapisz_wylaczenie(
            kk, ZapiszWylaczenie(kod=Wylaczenie.DORADZTWO, od=date(2029, 1, 1), do=None)
        )
    stan = usluga_limit.powrot(kk, PokazPowrot(dzien=date(2029, 1, 15)))
    assert stan.czekanie.ustalenie("moze_wrocic").wartosc is True
    operacja = next(op for op in OPERACJE if op.klucz == "vat.powrot")
    assert isinstance(operacja.wynik, WynikKarta)
    zdanie = operacja.wynik.zdanie(stan)
    assert zdanie.startswith("Powrót do zwolnienia nie jest pewny")
    assert "może" not in zdanie


# r095-3: usługi poza krajem (K_11, K_12) i faktury z np I i np II nie wchodzą do limitu.


def test_usluga_poza_krajem_k11_k12_nie_wchodzi_do_limitu(k: Kontekst) -> None:
    # Firma czynna w 2026 r., więc ewidencja wpisów się liczy. K_11 i K_12 nie są sprzedażą z art. 2 pkt 22.
    kk = _profil_vat(_z_zegarem(k), ((date(2026, 1, 1), "czynny", "miesieczna"),))
    with transakcja(kk.conn):
        usluga_wpis.dodaj_wpis(
            kk,
            _wpis_sprzedazy(
                (
                    KwotaPola("K_11", Decimal("1000.00")),
                    KwotaPola("K_12", Decimal("2000.00")),
                    KwotaPola("K_19", Decimal("500.00")),
                )
            ),
        )
    wynik = usluga_limit.czynnosci_roku(kk, 2026)
    assert [czynnosc.wartosc_bez_podatku for czynnosc in wynik.czynnosci] == [Decimal("500.00")]


def test_faktura_z_np_i_np_ii_liczy_tylko_sprzedaz_krajowa(k: Kontekst) -> None:
    # Netto 1 500 zł: 1 000 zł stawką 23 %, 200 zł np I i 300 zł np II. Do limitu wchodzi tylko 1 000 zł.
    kk = _firma_z_zwolnieniem(_z_zegarem(k))
    faktura_id = szkic_sprzedazy(kk.conn)
    kk.conn.execute("UPDATE faktura_sprzedazy SET netto_gr = 150000 WHERE id = ?", (faktura_id,))
    pozycje: tuple[tuple[int, str, int, int], ...] = (
        (1, "23", 100000, 23000),
        (2, "np I", 20000, 0),
        (3, "np II", 30000, 0),
    )
    for lp, stawka, netto, vat in pozycje:
        wstaw(
            kk.conn,
            "faktura_sprzedazy_pozycja",
            {
                "faktura_id": faktura_id,
                "czesc": "suma",
                "lp": lp,
                "stawka": stawka,
                "netto_gr": netto,
                "vat_gr": vat,
                "brutto_gr": netto + vat,
                "zalacznik_15": 0,
                "utworzono": CHWILA,
            },
        )
    zatwierdz_sprzedaz(kk.conn, faktura_id)
    wiersze = faktury_odczyt.sprzedaz_wystawiona(kk, Okres.miesiac(2026, 3))
    assert len(wiersze) == 1
    assert wiersze[0].wartosc_netto == Decimal("1000.00")
    stan = usluga_limit.limit_zwolnienia(kk, PokazLimit(rok=2026))
    assert stan.wartosc_sprzedazy == Decimal("1000.00")
