"""Wakacje składkowe w usłudze na bazie z migracjami: przypadki W-23 do W-26 kroku N07-2-3.

Bez atrap źródeł: okresy, współpracujący, liczba ubezpieczonych i kurs NBP są zapisane w bazie tymczasowej,
a składki liczy prawdziwa usługa składek. Oczekiwane wartości są przepisane z przykładów kroku, a nie liczone
funkcją testowaną. Dane są fikcyjne.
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

from eliczydlo.moduly.place.dane_osoba import ZapiszLiczbeUbezpieczonych
from eliczydlo.moduly.place.usluga_osoba import zapisz_liczbe_ubezpieczonych
from eliczydlo.moduly.rdzen import usluga_kurs
from eliczydlo.moduly.rdzen.dane_kurs import WpiszKurs
from eliczydlo.moduly.rdzen.dane_osoby import Adres, Rola, ZapiszOsobe
from eliczydlo.moduly.rdzen.usluga_osoby import zapisz_osobe
from eliczydlo.moduly.rdzen.usluga_zapisy import oswiadczenie
from eliczydlo.moduly.zus import usluga_kartoteka
from eliczydlo.moduly.zus.dane_kartoteka import PodstawaZdrowotnej, Skladka, ZapiszOkres, ZmianaPodstawy
from eliczydlo.moduly.zus.dane_wakacje import ZapisanyWniosek
from eliczydlo.moduly.zus.dane_wakacje import RozstrzygnijWakacje, WniosekWakacji, WynikWniosku
from eliczydlo.moduly.zus.usluga_wakacje_wniosek import (
    RODZAJ_WNIOSKU,
    podglad_rozstrzygnij_wakacje,
    podglad_zapisz_wniosek,
    rozstrzygnij_wakacje,
    zapisz_wniosek_wakacji,
)
from eliczydlo.moduly.zus.usluga_zwolnienie import KOD_WAKACJI
from eliczydlo.przepisy.zbior import ZbiorPrzepisow, wczytaj
from eliczydlo.silnik import potwierdzenie
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

WARSZAWA = ZoneInfo("Europe/Warsaw")
ZEGAR = Zegar(datetime(2027, 1, 2, 12, 0, tzinfo=WARSZAWA))
BRAK_ADRESU = Adres(None, None, None, None, None, None, None, None)
NIP_WLASCICIELA = "5260250274"
PESEL_WLASCICIELA = "85030700009"
PESEL_WSPOLPRACUJACEJ = "44051401458"
JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
SPOLKA_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.U_WSPOLNIKOW, vat=StatusVat.CZYNNY,
)
STYCZEN_2027 = Okres.miesiac(2027, 1)
ZLOZONO = date(2026, 12, 10)
OD_TYTULU = date(2026, 1, 1)
ZGLOSZONO_W_TERMINIE = date(2025, 12, 30)
ZAKRES_SPOLECZNY = (Skladka.EMERYTALNE, Skladka.RENTOWE, Skladka.WYPADKOWE, Skladka.CHOROBOWE)
# Kurs z ostatniego dnia roboczego 2025 r. (tabela 000/A/NBP/2026), wpisany ręcznie jak w tabeli kursów.
KURS_EURO = Decimal("4.2500")


@pytest.fixture(scope="module")
def przepisy() -> ZbiorPrzepisow:
    return wczytaj()


@pytest.fixture
def k(tmp_path: Path, przepisy: ZbiorPrzepisow) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "wakacje_usluga.sqlite")
    # Usługi zus czytają datę rozpoczęcia z wiersza podmiotu, więc firma bez niego to błąd programu.
    conn.execute(
        "INSERT INTO podmiot (id, nip, data_rozpoczecia, utworzono) VALUES (1, '1234567890', '2000-01-01', '')",
    )
    conn.commit()
    yield replace(kontekst_testowy(conn), przepisy=przepisy, zegar=ZEGAR)
    conn.close()


def _w_firmie(k: Kontekst, cechy: Cechy) -> Kontekst:
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2000, 1, 1), do=None), cechy=cechy),),
    )
    return replace(k, firma=firma)


def _potwierdzony(k: Kontekst, podglad: object) -> Kontekst:
    return replace(k, potwierdzony_podglad=potwierdzenie.skrot(podglad))


def _osoba(k: Kontekst, imie: str, pesel: str, rola: Rola, *, nip: str | None = None) -> int:
    return zapisz_osobe(
        k,
        ZapiszOsobe(
            id=None,
            imie=imie,
            nazwisko="Testowy",
            pesel=pesel,
            data_urodzenia=None,
            kobieta=None,
            nip=nip,
            rola=rola,
            adres=BRAK_ADRESU,
            kod_urzedu_skarbowego=None,
        ),
    )


def _okres_platnika(k: Kontekst, osoba_id: int) -> None:
    """Okres ubezpieczenia właściciela od 1.01.2026 bez końca, z E, R, W i chorobowym."""
    p = ZapiszOkres(
        id=None,
        osoba_id=osoba_id,
        kod_tytulu="0510",
        od=OD_TYTULU,
        do=None,
        zgloszono=ZGLOSZONO_W_TERMINIE,
        zakres=ZAKRES_SPOLECZNY,
        podstawa_zdrowotnej=PodstawaZdrowotnej.DOCHOD,
        zmiana_podstawy=ZmianaPodstawy.BEZ_ZMIAN,
        podstawa_deklarowana=None,
        rezygnacja_z_ulgi=False,
        wspolpracuje_z=None,
    )
    podglad = usluga_kartoteka.podglad_zapisz_okres(k, p)
    usluga_kartoteka.zapisz_okres(_potwierdzony(k, podglad), p)


def _kurs(k: Kontekst) -> None:
    """Kurs euro z ostatniego dnia roboczego 2025 r., wpisany jak z tabeli NBP."""
    p = WpiszKurs(
        waluta="EUR", dzien=date(2025, 12, 31), jednostek=1, kurs=KURS_EURO,
        tabela="000/A/NBP/2026", data=date(2025, 12, 31),
    )
    usluga_kurs.wpisz_kurs(k, p)


def _liczba(k: Kontekst, liczba: int) -> None:
    zapisz_liczbe_ubezpieczonych(k, ZapiszLiczbeUbezpieczonych(rok_skladkowy=2026, liczba=liczba))


def _jdg(k: Kontekst) -> tuple[Kontekst, int]:
    k = _w_firmie(k, JDG)
    wlasciciel = _osoba(k, "Jan", PESEL_WLASCICIELA, Rola.WLASCICIEL, nip=NIP_WLASCICIELA)
    _okres_platnika(k, wlasciciel)
    _kurs(k)
    _liczba(k, 1)
    return k, wlasciciel


def _spolka_cywilna(k: Kontekst) -> tuple[Kontekst, int]:
    """Spółka cywilna z dwoma wspólnikami. Pracowników zgłasza spółka, więc płatnik ich nie liczy."""
    k = _w_firmie(k, SPOLKA_CYWILNA)
    wspolnik = _osoba(k, "Anna", PESEL_WLASCICIELA, Rola.WLASCICIEL, nip=NIP_WLASCICIELA)
    _okres_platnika(k, wspolnik)
    _kurs(k)
    _liczba(k, 11)
    return k, wspolnik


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
    podglad = potwierdzenie.skrot(podglad_zapisz_wniosek(k, p))
    return zapisz_wniosek_wakacji(replace(k, potwierdzony_podglad=podglad), p)


def _liczba_wierszy(conn: sqlite3.Connection, tabela: str) -> int:
    return int(conn.execute(f"SELECT COUNT(*) FROM {tabela}").fetchone()[0])


def test_w23_spolka_cywilna_nie_liczy_pracownikow_spolki(k: Kontekst) -> None:
    k, wspolnik = _spolka_cywilna(k)
    zapisany = _zapisz(k, _wniosek(wspolnik))
    # Jedenastu zgłoszonych to pracownicy spółki, których zgłasza spółka, więc płatnik liczy tylko siebie.
    assert zapisany.obliczenie.kwota("ubezpieczeni").wartosc == Decimal(1)


def test_w24_jdg_z_dziesiecioma_pracownikami_odmowa(k: Kontekst) -> None:
    k, osoba = _jdg(k)
    _liczba(k, 10)
    with pytest.raises(Odmowa) as blad:
        zapisz_wniosek_wakacji(k, _wniosek(osoba))
    assert blad.value.kod == "zus.wakacje_za_duzo_osob"
    assert oswiadczenie(k, RODZAJ_WNIOSKU, KOD_WAKACJI, STYCZEN_2027, osoba) is None


def test_w25_kurs_z_bazy_nie_jest_polem_wniosku(k: Kontekst) -> None:
    k, osoba = _jdg(k)
    zapisany = _zapisz(k, _wniosek(osoba))
    # Kurs bierze usługa z ostatniego dnia roku przed rokiem wniosku, więc wniosek go nie niesie.
    assert zapisany.obliczenie.kwota("limit_przychodu_zl").wartosc == Decimal("8500000.00")


def test_zapis_wniosku_zapisuje_oswiadczenie(k: Kontekst) -> None:
    k, osoba = _jdg(k)
    zapisany = _zapisz(k, _wniosek(osoba))
    wpis = oswiadczenie(k, RODZAJ_WNIOSKU, KOD_WAKACJI, STYCZEN_2027, osoba)
    assert wpis is not None
    assert wpis.id == zapisany.oswiadczenie_id
    assert wpis.wartosc == "zlozony"
    assert wpis.data_oswiadczenia == ZLOZONO


def test_brak_kursu_nie_zapisuje_wniosku(k: Kontekst) -> None:
    k = _w_firmie(k, JDG)
    osoba = _osoba(k, "Jan", PESEL_WLASCICIELA, Rola.WLASCICIEL, nip=NIP_WLASCICIELA)
    _okres_platnika(k, osoba)
    _liczba(k, 1)
    with pytest.raises(Odmowa) as blad:
        zapisz_wniosek_wakacji(k, _wniosek(osoba))
    assert blad.value.kod == "rdzen.brak_kursu"
    assert oswiadczenie(k, RODZAJ_WNIOSKU, KOD_WAKACJI, STYCZEN_2027, osoba) is None


def test_odmowa_reguly_nie_zapisuje_i_rozstrzygniecie_mowi_brak_wniosku(k: Kontekst) -> None:
    k, osoba = _jdg(k)
    zly = replace(_wniosek(osoba), dla_bylego_pracodawcy=True)
    with pytest.raises(Odmowa) as blad:
        zapisz_wniosek_wakacji(k, zly)
    assert blad.value.kod == "zus.wakacje_byly_pracodawca"
    assert oswiadczenie(k, RODZAJ_WNIOSKU, KOD_WAKACJI, STYCZEN_2027, osoba) is None
    przyznanie = _rozstrzygniecie(osoba, "przyznane_bez_chorobowego")
    with pytest.raises(Odmowa) as blad_rozstrzygnij:
        podglad_rozstrzygnij_wakacje(k, przyznanie)
    assert blad_rozstrzygnij.value.kod == "zus.wakacje_brak_wniosku"


def _rozstrzygniecie(osoba_id: int, wynik: str) -> RozstrzygnijWakacje:
    return RozstrzygnijWakacje(
        osoba_id=osoba_id,
        miesiac=STYCZEN_2027,
        wynik=WynikWniosku.PRZYZNANE if wynik.startswith("przyznane") else WynikWniosku.ODMOWA,
        data=date(2027, 1, 5),
        chorobowe_zwolnione=wynik == "przyznane_z_chorobowym",
    )
