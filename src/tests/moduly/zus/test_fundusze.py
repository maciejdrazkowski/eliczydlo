"""Fundusz Pracy i FS właściciela za miesiąc. Oczekiwane wartości z tabeli F opisu kroku, nie z funkcji testowanych.

Zegar stoi na 2.01.2027. Dane są fikcyjne.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly.rdzen import usluga_zapisy
from eliczydlo.moduly.rdzen.dane_osoby import Adres, Rola, ZapiszOsobe
from eliczydlo.moduly.rdzen.usluga_osoby import zapisz_osobe
from eliczydlo.moduly.zus import usluga_fundusze
from eliczydlo.moduly.zus.dane_fundusze import CofnijPodstawe, DaneFunduszy, Plec, ZapiszPodstaweFp
from eliczydlo.moduly.zus.dane_tytul import OknoPodlegania, RodzajTytulu
from eliczydlo.moduly.zus.reguly_fundusze import WYBOR_FUNDUSZE_WLASCICIELA
from eliczydlo.moduly.zus.usluga_fundusze import KOD_PODSTAWY_FP, RODZAJ_PODSTAWY_FP
from eliczydlo.przepisy.zbior import ZbiorPrzepisow, wczytaj
from eliczydlo.silnik import potwierdzenie
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

WARSZAWA = ZoneInfo("Europe/Warsaw")
ZEGAR = Zegar(datetime(2027, 1, 2, 12, 0, tzinfo=WARSZAWA))
JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)
GRUDZIEN_2026 = Okres.miesiac(2026, 12)
STYCZEN_2026 = Okres.miesiac(2026, 1)
STYCZEN_2027 = Okres.miesiac(2027, 1)
GRUDZIEN_2025 = Okres.miesiac(2025, 12)
URODZONY_1985 = date(1985, 3, 10)
BRAK_ADRESU = Adres(None, None, None, None, None, None, None, None)
PESEL_WLASCICIELA = "85030700009"
NIP_WLASCICIELA = "5260250274"


@pytest.fixture(scope="module")
def przepisy() -> ZbiorPrzepisow:
    return wczytaj()


@pytest.fixture
def k(tmp_path: Path, przepisy: ZbiorPrzepisow) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "fundusze.sqlite")
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2000, 1, 1), do=None), cechy=JDG),),
    )
    yield replace(kontekst_testowy(conn), przepisy=przepisy, zegar=ZEGAR, firma=firma)
    conn.close()


def _dane(
    podstawa: str = "5652.00",
    *,
    inne: str = "0",
    dni: int = 31,
    miesiac: Okres = GRUDZIEN_2026,
    er: bool = True,
    zwolniony: bool = False,
    plec: Plec | None = Plec.MEZCZYZNA,
    urodzenie: date | None = URODZONY_1985,
) -> DaneFunduszy:
    return DaneFunduszy(
        podstawa_er=Decimal(podstawa),
        inne_podstawy=Decimal(inne),
        dni_podstawy=dni,
        miesiac=miesiac,
        er_obowiazkowe=er,
        zwolniony=zwolniony,
        plec=plec,
        data_urodzenia=urodzenie,
    )


def _licz(przepisy: ZbiorPrzepisow, dane: DaneFunduszy, cechy: Cechy = JDG, dzien: date | None = None) -> Obliczenie:
    return policz(WYBOR_FUNDUSZE_WLASCICIELA, dane, cechy=cechy, na_dzien=dzien or dane.miesiac.do, przepisy=przepisy)


def _fp_fs(przepisy: ZbiorPrzepisow, dane: DaneFunduszy, cechy: Cechy = JDG) -> Decimal:
    return _licz(przepisy, dane, cechy).kwota("fp_fs").wartosc


def _okno(od: date, do: date, *, er: bool = True, zawieszone: bool = False) -> OknoPodlegania:
    return OknoPodlegania(
        okres=Okres(od, do),
        okres_ubezpieczenia_id=1,
        okres_wspolnika_id=None,
        kod_tytulu=None,
        rodzaj=RodzajTytulu.DZIALALNOSC,
        er_obowiazkowe=er,
        er_dobrowolne=False,
        chorobowe=True,
        wypadkowe=True,
        ulga=None,
        zawieszone=zawieszone,
    )


# Wiersze F-01 do F-08: kwota składki i próg.


def test_f01_podstawa_5652_daje_138_47(przepisy: ZbiorPrzepisow) -> None:
    assert _fp_fs(przepisy, _dane("5652.00")) == Decimal("138.47")


def test_f01_fgsp_dla_wlasciciela_zero(przepisy: ZbiorPrzepisow) -> None:
    assert _licz(przepisy, _dane("5652.00")).kwota("fgsp").wartosc == Decimal("0")


def test_f02_podstawa_4805_ponizej_progu_daje_zero(przepisy: ZbiorPrzepisow) -> None:
    assert _fp_fs(przepisy, _dane("4805.00")) == Decimal("0")


def test_f03_podstawa_4806_na_progu_daje_117_75(przepisy: ZbiorPrzepisow) -> None:
    assert _fp_fs(przepisy, _dane("4806.00")) == Decimal("117.75")


def test_f04_podstawa_4807_daje_117_77(przepisy: ZbiorPrzepisow) -> None:
    assert _fp_fs(przepisy, _dane("4807.00")) == Decimal("117.77")


def test_f05_razem_z_innymi_4805_daje_zero(przepisy: ZbiorPrzepisow) -> None:
    assert _fp_fs(przepisy, _dane("1441.80", inne="3363.20")) == Decimal("0")


def test_f06_razem_z_innymi_4806_daje_35_32(przepisy: ZbiorPrzepisow) -> None:
    assert _fp_fs(przepisy, _dane("1441.80", inne="3364.20")) == Decimal("35.32")


def test_f07_styczen_2026_17_dni_prog_2635_55_daje_75_94(przepisy: ZbiorPrzepisow) -> None:
    dane = _dane("3099.48", dni=17, miesiac=STYCZEN_2026)
    assert _fp_fs(przepisy, dane) == Decimal("75.94")


def test_f08_styczen_2026_10_dni_prog_zaokraglony_do_1550_32_daje_37_98(przepisy: ZbiorPrzepisow) -> None:
    dane = _dane("1550.32", dni=10, miesiac=STYCZEN_2026)
    assert _fp_fs(przepisy, dane) == Decimal("37.98")


# Wiek (F-09, F-10): zwolnienie od pierwszego dnia miesiąca, w którym osiągnięto wiek.


@pytest.mark.parametrize(
    ("plec", "urodzenie", "oczekiwane"),
    [
        (Plec.KOBIETA, date(1971, 11, 30), Decimal("0")),
        (Plec.KOBIETA, date(1971, 12, 1), Decimal("0")),
        (Plec.KOBIETA, date(1971, 12, 2), Decimal("138.47")),
        (Plec.MEZCZYZNA, date(1966, 11, 30), Decimal("0")),
        (Plec.MEZCZYZNA, date(1966, 12, 1), Decimal("0")),
        (Plec.MEZCZYZNA, date(1966, 12, 2), Decimal("138.47")),
    ],
)
def test_f09_f10_wiek_zwalnia_od_pierwszego_dnia_miesiaca(
    przepisy: ZbiorPrzepisow, plec: Plec, urodzenie: date, oczekiwane: Decimal,
) -> None:
    assert _fp_fs(przepisy, _dane("5652.00", plec=plec, urodzenie=urodzenie)) == oczekiwane


def test_f09_osiagniety_1_grudnia_ustalenie_bez_fp_prawda(przepisy: ZbiorPrzepisow) -> None:
    wynik = _licz(przepisy, _dane("5652.00", plec=Plec.KOBIETA, urodzenie=date(1971, 12, 1)))
    assert wynik.ustalenie("bez_fp_ze_wzgledu_na_wiek").wartosc is True


def test_f11_miesiac_zwolniony_daje_zero(przepisy: ZbiorPrzepisow) -> None:
    assert _fp_fs(przepisy, _dane("5652.00", zwolniony=True)) == Decimal("0")


def test_f12_dobrowolne_er_daje_zero(przepisy: ZbiorPrzepisow) -> None:
    assert _fp_fs(przepisy, _dane("5652.00", er=False)) == Decimal("0")


def test_f19_zero_dni_podstawy_daje_zero(przepisy: ZbiorPrzepisow) -> None:
    assert _fp_fs(przepisy, _dane("5652.00", dni=0)) == Decimal("0")


def test_f13_styczen_2027_bez_stawki_to_odmowa(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(przepisy, _dane("6019.80", miesiac=STYCZEN_2027))
    assert blad.value.kod == "przepisy.brak_wartosci"


def test_f14_grudzien_2025_przed_wyborem_to_odmowa(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(przepisy, _dane("5652.00", miesiac=GRUDZIEN_2025), dzien=date(2025, 12, 31))
    assert blad.value.kod == "przepisy.brak_reguly"


def test_f15_spolka_zoo_wspolnik_daje_138_47(przepisy: ZbiorPrzepisow) -> None:
    assert _fp_fs(przepisy, _dane("5652.00"), SPOLKA_ZOO) == Decimal("138.47")


def test_f16_podstawa_300000_bez_limitu_rocznego_daje_7350(przepisy: ZbiorPrzepisow) -> None:
    assert _fp_fs(przepisy, _dane("300000.00")) == Decimal("7350.00")


def test_f18_dni_podstawy_21_daje_93_80(przepisy: ZbiorPrzepisow) -> None:
    assert _fp_fs(przepisy, _dane("3828.77", dni=21)) == Decimal("93.80")


def test_f20_wiek_nieznany_daje_138_47_i_ustalenie(przepisy: ZbiorPrzepisow) -> None:
    wynik = _licz(przepisy, _dane("5652.00", plec=None, urodzenie=None))
    assert wynik.kwota("fp_fs").wartosc == Decimal("138.47")
    assert wynik.ustalenie("wiek_nieznany").wartosc is True


def test_wiek_zwalnia_takze_w_spolce_zoo(przepisy: ZbiorPrzepisow) -> None:
    # Zwolnienie zależy od osoby, a nie od formy firmy, więc wiek działa także w spółce z o.o.
    dane = _dane("5652.00", plec=Plec.MEZCZYZNA, urodzenie=date(1966, 12, 1))
    assert _fp_fs(przepisy, dane, SPOLKA_ZOO) == Decimal("0")


# Dni podstawy po zawieszeniu (usługa): dni zawieszone odejmuje się, także gdy okno ma obowiązkowe E i R.


def test_zawieszenie_od_polowy_miesiaca_zostawia_pierwsze_15_dni() -> None:
    okna = (_okno(date(2026, 12, 1), date(2026, 12, 31)), _okno(date(2026, 12, 16), date(2026, 12, 31), zawieszone=True))
    assert usluga_fundusze.dni_er_podstawy(okna, set()) == 15


def test_bez_zawieszenia_caly_miesiac_to_31_dni() -> None:
    assert usluga_fundusze.dni_er_podstawy((_okno(date(2026, 12, 1), date(2026, 12, 31)),), set()) == 31


def test_okno_bez_er_nie_liczy_dni() -> None:
    okna = (_okno(date(2026, 12, 1), date(2026, 12, 31), er=False),)
    assert usluga_fundusze.dni_er_podstawy(okna, set()) == 0


def test_niezdolnosc_odejmuje_dni_z_podlegania() -> None:
    okna = (_okno(date(2026, 12, 1), date(2026, 12, 31)),)
    niezdolne = {date(2026, 12, d) for d in range(10, 13)}
    assert usluga_fundusze.dni_er_podstawy(okna, niezdolne) == 28


def test_dzien_zawieszony_i_niezdolny_odejmowany_raz() -> None:
    # 20.12 jest zawieszony (od 16.12) i niezdolny: odjęcie dwa razy dałoby 14, a poprawny wynik to 15.
    okna = (_okno(date(2026, 12, 1), date(2026, 12, 31)), _okno(date(2026, 12, 16), date(2026, 12, 31), zawieszone=True))
    assert usluga_fundusze.dni_er_podstawy(okna, {date(2026, 12, 20)}) == 15


def test_niezdolnosc_w_calosci_w_zawieszeniu_nie_odejmuje_sie_drugi_raz() -> None:
    # Niezdolne 20 do 22.12 leżą w zawieszeniu od 16.12, więc zostaje 15 dni, a nie 12.
    okna = (_okno(date(2026, 12, 1), date(2026, 12, 31)), _okno(date(2026, 12, 16), date(2026, 12, 31), zawieszone=True))
    niezdolne = {date(2026, 12, d) for d in range(20, 23)}
    assert usluga_fundusze.dni_er_podstawy(okna, niezdolne) == 15


# Usługa: ręczna kwota składek i podstawa ujemna bez zapisu, potem zapis i cofnięcie w bazie.


def _podmiot(k: Kontekst) -> None:
    # Usługi zus czytają datę rozpoczęcia z wiersza podmiotu, więc firma bez niego to błąd programu.
    k.conn.execute(
        "INSERT INTO podmiot (id, nip, data_rozpoczecia, utworzono) VALUES (1, '1234567890', '2000-01-01', '')",
    )
    k.conn.commit()


def _wlasciciel(k: Kontekst) -> int:
    return zapisz_osobe(
        k,
        ZapiszOsobe(
            id=None,
            imie="Jan",
            nazwisko="Testowy",
            pesel=PESEL_WLASCICIELA,
            data_urodzenia=URODZONY_1985,
            kobieta=False,
            nip=NIP_WLASCICIELA,
            rola=Rola.WLASCICIEL,
            adres=BRAK_ADRESU,
            kod_urzedu_skarbowego=None,
        ),
    )


def _reczna_spoleczne(conn: sqlite3.Connection, osoba_id: int, miesiac: str, kwota_gr: int) -> None:
    # Kwota ręczna wpisuje się wprost, bo jej zapis należy do N07-1-7.
    conn.execute(
        "INSERT INTO skladka_reczna (osoba_id, wspolnik_id, miesiac, rodzaj, kwota_gr, utworzono) "
        "VALUES (?, NULL, ?, 'spoleczne', ?, '2026-01-01T00:00:00.000Z')",
        (osoba_id, miesiac, kwota_gr),
    )


def _potwierdzony(k: Kontekst, podglad: object) -> Kontekst:
    return replace(k, potwierdzony_podglad=potwierdzenie.skrot(podglad))


def test_f21_podstawa_ujemna_to_odmowa_przed_zapisem(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga_fundusze.podglad_podstawa_fp_zapisz(
            k, ZapiszPodstaweFp(osoba_id=1, miesiac=GRUDZIEN_2026, podstawa=Decimal("-1")),
        )
    assert blad.value.kod == "zus.podstawa_fp_ujemna"
    assert blad.value.pole == "podstawa"


def test_f17_reczna_kwota_bez_podstawy_to_odmowa(k: Kontekst) -> None:
    _podmiot(k)
    wlasciciel = _wlasciciel(k)
    _reczna_spoleczne(k.conn, wlasciciel, "2026-12", 138000)
    with pytest.raises(Odmowa) as blad:
        usluga_fundusze.fundusze_wlasciciela(k, wlasciciel, GRUDZIEN_2026)
    assert blad.value.kod == "zus.fundusze_bez_podstawy"
    assert blad.value.pole == "miesiac"


def test_cofniecie_podstawy_zdejmuje_wpis(k: Kontekst) -> None:
    _podmiot(k)
    wlasciciel = _wlasciciel(k)
    zapis = ZapiszPodstaweFp(osoba_id=wlasciciel, miesiac=GRUDZIEN_2026, podstawa=Decimal("5652.00"))
    podglad_zapisu = usluga_fundusze.podglad_podstawa_fp_zapisz(k, zapis)
    wynik = usluga_fundusze.zapisz_podstawa_fp(_potwierdzony(k, podglad_zapisu), zapis)
    assert usluga_zapisy.kwota_wpisana(k, RODZAJ_PODSTAWY_FP, KOD_PODSTAWY_FP, GRUDZIEN_2026, wlasciciel) == Decimal(
        "5652.00",
    )
    cofniecie = CofnijPodstawe(osoba_id=wlasciciel, miesiac=GRUDZIEN_2026, wpis_id=wynik.id, powod="Pomyłka w kwocie")
    podglad_cofniecia = usluga_fundusze.podglad_cofnij_podstawe_fp(k, cofniecie)
    usluga_fundusze.cofnij_podstawe_fp(_potwierdzony(k, podglad_cofniecia), cofniecie)
    assert usluga_zapisy.kwota_wpisana(k, RODZAJ_PODSTAWY_FP, KOD_PODSTAWY_FP, GRUDZIEN_2026, wlasciciel) is None


def test_cofniecie_bez_wpisu_to_odmowa(k: Kontekst) -> None:
    _podmiot(k)
    wlasciciel = _wlasciciel(k)
    with pytest.raises(Odmowa) as blad:
        usluga_fundusze.podglad_cofnij_podstawe_fp(
            k, CofnijPodstawe(osoba_id=wlasciciel, miesiac=GRUDZIEN_2026, wpis_id=1, powod="Nic nie ma"),
        )
    assert blad.value.kod == "rdzen.wpisu_nie_ma"
