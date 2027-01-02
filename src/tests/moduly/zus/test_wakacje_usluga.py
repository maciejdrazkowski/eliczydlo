"""Wakacje składkowe w usłudze: przypadki W-23 do W-25 kroku N07-2-3 i pełna ścieżka zapisu wniosku.

Baza jest tymczasowa. Podleganie, składki, zgłoszenia z umów i kurs NBP są podmienione atrapami,
bo ich prawdziwe źródła wymagają pełnej historii firmy. Oczekiwane wartości są przepisane z kroku, a nie
liczone funkcją testowaną. Dane są fikcyjne.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import NamedTuple

import pytest

from eliczydlo.moduly.place import usluga_umowy
from eliczydlo.moduly.place.dane_umowa import ZgloszeniMiesiaca
from eliczydlo.moduly.rdzen import usluga_kurs
from eliczydlo.moduly.rdzen.dane_kurs import KursNbp
from eliczydlo.moduly.rdzen.dane_osoby import Adres, Rola, ZapiszOsobe
from eliczydlo.moduly.rdzen.usluga_osoby import zapisz_osobe
from eliczydlo.moduly.rdzen.usluga_zapisy import oswiadczenie
from eliczydlo.moduly.zus import usluga_spoleczne, usluga_tytul
from eliczydlo.moduly.zus.dane_tytul import OknoPodlegania, RodzajTytulu
from eliczydlo.moduly.zus.dane_wakacje import WniosekWakacji, ZapisanyWniosek
from eliczydlo.moduly.zus.usluga_wakacje_wniosek import (
    RODZAJ_WNIOSKU,
    podglad_zapisz_wniosek,
    zapisz_wniosek_wakacji,
)
from eliczydlo.moduly.zus.usluga_zwolnienie import KOD_WAKACJI
from eliczydlo.silnik import potwierdzenie
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.slad import Kwota, Obliczenie
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

BRAK_ADRESU = Adres(None, None, None, None, None, None, None, None)
NIP_WLASCICIELA = "5260250274"
PESEL_WLASCICIELA = "85030700009"
JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
SPOLKA_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.U_WSPOLNIKOW, vat=StatusVat.CZYNNY,
)
STYCZEN_2027 = Okres.miesiac(2027, 1)
ZLOZONO = date(2026, 12, 10)


class _Wywolania(NamedTuple):
    """Co usługa zapytała o źródła spoza bazy, w kolejności wywołań."""

    zgloszenia: list[Okres]
    kursy: list[tuple[str, date]]


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "wakacje_usluga.sqlite")
    yield kontekst_testowy(conn)
    conn.close()


def _platnik(k: Kontekst, cechy: Cechy) -> tuple[Kontekst, int]:
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2000, 1, 1), do=None), cechy=cechy),),
    )
    k = replace(k, firma=firma)
    wlasciciel = zapisz_osobe(
        k,
        ZapiszOsobe(
            id=None,
            imie="Jan",
            nazwisko="Testowa",
            pesel=PESEL_WLASCICIELA,
            data_urodzenia=None,
            kobieta=None,
            nip=NIP_WLASCICIELA,
            rola=Rola.WLASCICIEL,
            adres=BRAK_ADRESU,
            kod_urzedu_skarbowego=None,
        ),
    )
    return k, wlasciciel


def _okno(okres: Okres) -> OknoPodlegania:
    return OknoPodlegania(
        okres=okres,
        okres_ubezpieczenia_id=None,
        okres_wspolnika_id=None,
        kod_tytulu=None,
        rodzaj=RodzajTytulu.DZIALALNOSC,
        er_obowiazkowe=True,
        er_dobrowolne=False,
        chorobowe=True,
        wypadkowe=True,
        ulga=None,
        zawieszone=False,
    )


def _kwota(klucz: str, wartosc: str) -> Kwota:
    return Kwota(
        klucz=klucz,
        nazwa=klucz,
        wartosc=Decimal(wartosc),
        jednostka=Jednostka.ZL,
        wzor="",
        skladniki=(),
        przepisy=(),
        zaokraglenie=None,
    )


def _skladki() -> Obliczenie:
    """Składki za styczeń 2027: E, R i W razem 1757,17 zł, chorobowa 147,49 zł, razem 1904,66 zł."""
    kwoty = (
        _kwota("emerytalna", "1100.00"),
        _kwota("rentowa", "450.00"),
        _kwota("wypadkowa", "207.17"),
        _kwota("chorobowa", "147.49"),
    )
    return Obliczenie(regula="zus.skladki_miesiaca", dzien=STYCZEN_2027.do, kwoty=kwoty, ustalenia=(), wyniki=())


def _atrapy(monkeypatch: pytest.MonkeyPatch, zgloszeni: int) -> _Wywolania:
    """Podmienia źródła spoza bazy i zwraca zapisy wywołań. Zgłoszonych z umów jest tyle, ile podano."""
    wywolania = _Wywolania(zgloszenia=[], kursy=[])

    def zgloszeni_z_umow(_k: Kontekst, miesiac: Okres) -> ZgloszeniMiesiaca:
        wywolania.zgloszenia.append(miesiac)
        return ZgloszeniMiesiaca(ubezpieczeni=zgloszeni, wypadkowe=zgloszeni)

    def kurs(_k: Kontekst, waluta: str, najpozniej: date) -> KursNbp:
        wywolania.kursy.append((waluta, najpozniej))
        return KursNbp(kurs=Decimal("4.0000"), tabela="000/A/NBP/2026", data=najpozniej)

    def podleganie(_k: Kontekst, _osoba_id: int, okres: Okres) -> tuple[OknoPodlegania, ...]:
        return (_okno(okres),)

    def skladki(_k: Kontekst, _osoba_id: int, _miesiac: Okres) -> Obliczenie:
        return _skladki()

    monkeypatch.setattr(usluga_umowy, "zgloszeni_miesiaca", zgloszeni_z_umow)
    monkeypatch.setattr(usluga_kurs, "kurs_nbp", kurs)
    monkeypatch.setattr(usluga_tytul, "podleganie", podleganie)
    monkeypatch.setattr(usluga_spoleczne, "skladki_spoleczne", skladki)
    return wywolania


def _wniosek(osoba_id: int) -> WniosekWakacji:
    return WniosekWakacji(
        osoba_id=osoba_id,
        miesiac=STYCZEN_2027,
        zlozono=ZLOZONO,
        przychod_rok_1=Decimal("500000"),
        przychod_rok_2=Decimal("400000"),
        dla_bylego_pracodawcy=False,
        de_minimis_wolne=Decimal("100000"),
    )


def _zapisz(k: Kontekst, p: WniosekWakacji) -> ZapisanyWniosek:
    """Zapis tak, jak po kliknięciu „Zapisz wniosek”: najpierw podgląd, potem potwierdzenie."""
    podglad = podglad_zapisz_wniosek(k, p)
    return zapisz_wniosek_wakacji(replace(k, potwierdzony_podglad=potwierdzenie.skrot(podglad)), p)


def test_w23_spolka_cywilna_nie_liczy_pracownikow_spolki(k: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    k, osoba = _platnik(k, SPOLKA_CYWILNA)
    wywolania = _atrapy(monkeypatch, zgloszeni=11)
    zapisany = _zapisz(k, _wniosek(osoba))
    # Pracowników spółki cywilnej zgłasza spółka, więc płatnik ich nie liczy (art. 17a ust. 1 pkt 1).
    assert wywolania.zgloszenia == []
    assert zapisany.obliczenie.kwota("zwolnione_skladki").wartosc == Decimal("1904.66")


def test_w24_jdg_z_dziesiecioma_pracownikami_odmowa(k: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    k, osoba = _platnik(k, JDG)
    wywolania = _atrapy(monkeypatch, zgloszeni=10)
    with pytest.raises(Odmowa) as blad:
        zapisz_wniosek_wakacji(k, _wniosek(osoba))
    assert blad.value.kod == "zus.wakacje_za_duzo_osob"
    # Liczy się miesiąc przed złożeniem wniosku, czyli listopad 2026.
    assert set(wywolania.zgloszenia) == {Okres.miesiac(2026, 11)}
    assert oswiadczenie(k, RODZAJ_WNIOSKU, KOD_WAKACJI, STYCZEN_2027, osoba) is None


def test_w25_kurs_z_bazy_nie_jest_polem_wniosku(k: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    k, osoba = _platnik(k, JDG)
    wywolania = _atrapy(monkeypatch, zgloszeni=1)
    zapisany = _zapisz(k, _wniosek(osoba))
    # Kurs bierze usługa z ostatniego dnia roku przed rokiem wniosku, a wniosek go nie niesie.
    assert set(wywolania.kursy) == {("EUR", date(2025, 12, 31))}
    assert zapisany.obliczenie.kwota("limit_przychodu_zl").wartosc == Decimal("8000000")
    assert zapisany.obliczenie.kwota("zwolnione_skladki").wartosc == Decimal("1904.66")


def test_zapis_wniosku_zapisuje_oswiadczenie_i_obliczenie(k: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    k, osoba = _platnik(k, JDG)
    _atrapy(monkeypatch, zgloszeni=1)
    zapisany = _zapisz(k, _wniosek(osoba))
    wpis = oswiadczenie(k, RODZAJ_WNIOSKU, KOD_WAKACJI, STYCZEN_2027, osoba)
    assert wpis is not None
    assert wpis.id == zapisany.oswiadczenie_id
    assert wpis.wartosc == "zlozony"
    assert wpis.data_oswiadczenia == ZLOZONO
    assert zapisany.miesiac == STYCZEN_2027
