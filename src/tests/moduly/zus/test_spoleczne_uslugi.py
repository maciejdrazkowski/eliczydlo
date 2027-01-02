"""Usługi składek społecznych za miesiąc (N07-1-6) na bazie z migracjami.

Oczekiwane wartości są z opisu kroku (S-01, WS-04, przypadki usługi), a nie z funkcji testowanych.
Zegar stoi na 2.01.2027. Dane są fikcyjne.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly.place import usluga_osoba as place_osoba
from eliczydlo.moduly.place.dane_osoba import RodzajStatusu, UstawStope, ZapiszLiczbeUbezpieczonych, ZapiszStatus
from eliczydlo.moduly.place.usluga_osoba import ustaw_stope_wypadkowa, zapisz_liczbe_ubezpieczonych
from eliczydlo.moduly.rdzen.dane_osoby import Adres, Rola, ZapiszOsobe
from eliczydlo.moduly.rdzen.usluga_osoby import zapisz_osobe
from eliczydlo.moduly.zus import usluga_kartoteka, usluga_spoleczne, usluga_stopa, usluga_ulgi
from eliczydlo.moduly.zus.dane_kartoteka import (
    PodstawaZdrowotnej,
    RodzajUlgi,
    Skladka,
    ZapiszOkres,
    ZmianaPodstawy,
)
from eliczydlo.moduly.zus.dane_spoleczne import DaneStopyWypadkowej
from eliczydlo.moduly.zus.dane_ulgi import ZapiszUlge
from eliczydlo.moduly.zus.reguly_spoleczne import WYBOR_SKLADKI_MIESIACA, WYBOR_STOPA_WYPADKOWEJ
from eliczydlo.przepisy.zbior import ZbiorPrzepisow, wczytaj
from eliczydlo.silnik import potwierdzenie
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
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
    forma=Forma.SPOLKA_CYWILNA,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.U_WSPOLNIKOW,
    vat=StatusVat.CZYNNY,
)
OD = date(2026, 1, 1)
ZAKRES_PELNY = (Skladka.EMERYTALNE, Skladka.RENTOWE, Skladka.WYPADKOWE, Skladka.CHOROBOWE, Skladka.ZDROWOTNE)
ZAKRES_SPOLECZNY = (Skladka.EMERYTALNE, Skladka.RENTOWE)
# Zgłoszenie przed początkiem okresu mieści się w terminie, więc chorobowe zaczyna się od pierwszego dnia.
ZGLOSZONO_W_TERMINIE = date(2025, 12, 30)
GRUDZIEN_2026 = Okres.miesiac(2026, 12)
PODSTAWA = "Podstawa testowa"


@pytest.fixture(scope="module")
def przepisy() -> ZbiorPrzepisow:
    return wczytaj()


def kontekst_uslugi(katalog: Path, przepisy: ZbiorPrzepisow) -> Kontekst:
    conn = baza_testowa(katalog / "spoleczne_uslugi.sqlite")
    # Usługi zus czytają datę rozpoczęcia z wiersza podmiotu, więc firma bez niego to błąd programu.
    conn.execute(
        "INSERT INTO podmiot (id, nip, data_rozpoczecia, utworzono) VALUES (1, '1234567890', '2000-01-01', '')",
    )
    conn.commit()
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2000, 1, 1), do=None), cechy=JDG),),
    )
    return replace(kontekst_testowy(conn), przepisy=przepisy, zegar=ZEGAR, firma=firma)


@pytest.fixture
def k(tmp_path: Path, przepisy: ZbiorPrzepisow) -> Iterator[Kontekst]:
    kontekst = kontekst_uslugi(tmp_path, przepisy)
    yield kontekst
    kontekst.conn.close()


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
            nazwisko="Testowa",
            pesel=pesel,
            data_urodzenia=None,
            kobieta=None,
            nip=nip,
            rola=rola,
            adres=BRAK_ADRESU,
            kod_urzedu_skarbowego=None,
        ),
    )


def _osoba_bez_kontroli(conn: sqlite3.Connection, imie: str) -> int:
    # Wspólnik spółki cywilnej wchodzi wprost do tabeli, bo zapis osoby pilnuje jednego właściciela w JDG.
    kursor = conn.execute(
        "INSERT INTO osoba (imie, nazwisko, rola, data_urodzenia, kobieta, utworzono) "
        "VALUES (?, 'Testowa', 'wlasciciel', '1980-05-01', 0, '2026-01-01T00:00:00.000Z')",
        (imie,),
    )
    return int(kursor.lastrowid or 0)


def _wspolnik(conn: sqlite3.Connection, osoba_id: int, nazwa: str, od: date) -> int:
    # Zapis wspólnika nie ma funkcji usługi, więc okno wstawia się wprost. Zwraca id wiersza `wspolnik`.
    kursor = conn.execute(
        'INSERT INTO wspolnik (nazwa, udzial_licznik, udzial_mianownik, forma, od, "do", utworzono, osoba_id) '
        "VALUES (?, 1, 2, 'SKALA', ?, NULL, '2026-01-01T00:00:00.000Z', ?)",
        (nazwa, od.isoformat(), osoba_id),
    )
    return int(kursor.lastrowid or 0)


def _reczna(
    conn: sqlite3.Connection, *, osoba_id: int | None, wspolnik_id: int | None, miesiac: str, kwota_gr: int,
) -> None:
    # Składka ręczna wpisuje się wprost, bo zapis kwoty ręcznej należy do N07-1-7.
    conn.execute(
        "INSERT INTO skladka_reczna (osoba_id, wspolnik_id, miesiac, rodzaj, kwota_gr, utworzono) "
        "VALUES (?, ?, ?, 'spoleczne', ?, '2026-01-01T00:00:00.000Z')",
        (osoba_id, wspolnik_id, miesiac, kwota_gr),
    )


def _wlasciciel(k: Kontekst) -> int:
    wlasciciel = _osoba(k, "Jan", PESEL_WLASCICIELA, Rola.WLASCICIEL, nip=NIP_WLASCICIELA)
    # Odpowiedź o emeryturę jest potrzebna, żeby podleganie dało wynik.
    place_osoba.zapisz_status(
        k,
        ZapiszStatus(
            osoba_id=wlasciciel,
            rodzaj=RodzajStatusu.EMERYTURA_RENTA,
            od=date(2026, 1, 1),
            do=None,
            wartosc="0",
            podstawa="Oświadczenie osoby",
        ),
    )
    return wlasciciel


def _spolka_ws(k: Kontekst) -> tuple[Kontekst, int, int, int]:
    # Wspólnicy A i B od 1.01.2026 i osoba współpracująca C, jak w przypadkach WS-01 do WS-06.
    k = _w_firmie(k, JDG)
    anna = _osoba(k, "Anna", PESEL_WLASCICIELA, Rola.WLASCICIEL, nip=NIP_WLASCICIELA)
    bartosz = _osoba_bez_kontroli(k.conn, "Bartosz")
    celina = _osoba(k, "Celina", PESEL_WSPOLPRACUJACEJ, Rola.OSOBA_WSPOLPRACUJACA)
    _wspolnik(k.conn, anna, "Anna", OD)
    _wspolnik(k.conn, bartosz, "Bartosz", OD)
    return _w_firmie(k, SPOLKA_CYWILNA), anna, bartosz, celina


def _okres(
    osoba_id: int,
    *,
    od: date = OD,
    do: date | None = None,
    zakres: tuple[Skladka, ...] = ZAKRES_SPOLECZNY,
    wspolpracuje_z: int | None = None,
) -> ZapiszOkres:
    return ZapiszOkres(
        id=None,
        osoba_id=osoba_id,
        kod_tytulu="0510",
        od=od,
        do=do,
        zgloszono=ZGLOSZONO_W_TERMINIE,
        zakres=zakres,
        podstawa_zdrowotnej=PodstawaZdrowotnej.DOCHOD,
        zmiana_podstawy=ZmianaPodstawy.BEZ_ZMIAN,
        podstawa_deklarowana=None,
        rezygnacja_z_ulgi=False,
        wspolpracuje_z=wspolpracuje_z,
    )


def _zapisz_okres(k: Kontekst, p: ZapiszOkres) -> int:
    podglad = usluga_kartoteka.podglad_zapisz_okres(k, p)
    return usluga_kartoteka.zapisz_okres(_potwierdzony(k, podglad), p).id


def _ulga(
    okres_id: int,
    rodzaj: RodzajUlgi,
    od: date,
    do: date | None,
    *,
    poczatek: date,
) -> ZapiszUlge:
    return ZapiszUlge(
        id=None,
        okres_id=okres_id,
        rodzaj=rodzaj,
        od=od,
        do=do,
        poczatek_dzialalnosci=poczatek,
        pierwsza_dzialalnosc=True,
        koniec_poprzedniej=None,
        byly_pracodawca=False,
        rolnik_art_5a=False,
        podstawa_prawna="DU/2018/646 art. 18 ust. 1",
    )


def _zapisz_ulge(k: Kontekst, p: ZapiszUlge) -> int:
    podglad = usluga_ulgi.podglad_zapisz_ulge(k, p)
    return usluga_ulgi.zapisz_ulge(_potwierdzony(k, podglad), p).id


def _liczba(k: Kontekst, liczba: int, lata: tuple[int, ...] = (2025, 2026)) -> None:
    for rok in lata:
        zapisz_liczbe_ubezpieczonych(k, ZapiszLiczbeUbezpieczonych(rok_skladkowy=rok, liczba=liczba))


def _stopa(k: Kontekst, stopa: str) -> None:
    ustaw_stope_wypadkowa(
        k,
        UstawStope(od=date(2025, 4, 1), do=None, bez_konca=True, stopa=Decimal(stopa), podstawa=PODSTAWA),
    )


def _stopa_wyliczona(k: Kontekst, dane: DaneStopyWypadkowej, dzien: date) -> Decimal:
    wynik = policz(WYBOR_STOPA_WYPADKOWEJ, dane, cechy=k.firma.na_dzien(dzien), na_dzien=dzien, przepisy=k.przepisy)
    return wynik.kwota("stopa").wartosc


# Rok bez kwot ręcznych i kwoty ręczne (usługa składek za miesiąc).


def test_rok_bez_recznych_kwot_to_dwanascie_wywolan_reguly(
    k: Kontekst, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _liczba(k, 9)
    wlasciciel = _wlasciciel(k)
    _zapisz_okres(k, _okres(wlasciciel, zakres=ZAKRES_PELNY))
    wywolania: list[Any] = []
    oryginal = usluga_spoleczne.policz

    def liczac(wybor: Any, dane: Any, **kwargs: Any) -> Any:
        wywolania.append(wybor)
        return oryginal(wybor, dane, **kwargs)

    monkeypatch.setattr(usluga_spoleczne, "policz", liczac)
    wynik = usluga_spoleczne.skladki_spoleczne_okresu(k, wlasciciel, Okres.rok(2026))
    assert len(wynik) == 12
    assert sum(1 for wybor in wywolania if wybor is WYBOR_SKLADKI_MIESIACA) == 12


def test_kwota_reczna_ze_wspolnik_id_nie_zmienia_wyniku(k: Kontekst) -> None:
    _liczba(k, 9)
    wlasciciel = _wlasciciel(k)
    _zapisz_okres(k, _okres(wlasciciel, zakres=ZAKRES_PELNY))
    przed = usluga_spoleczne.skladki_spoleczne(k, wlasciciel, GRUDZIEN_2026).kwota("razem").wartosc
    wspolnik = _wspolnik(k.conn, _osoba_bez_kontroli(k.conn, "Bartosz"), "Bartosz", OD)
    _reczna(k.conn, osoba_id=None, wspolnik_id=wspolnik, miesiac="2026-12", kwota_gr=123456)
    po = usluga_spoleczne.skladki_spoleczne(k, wlasciciel, GRUDZIEN_2026).kwota("razem").wartosc
    assert przed == Decimal("1788.29")
    assert po == Decimal("1788.29")


def test_jest_kwota_reczna_to_odmowa_przy_sumie_za_miesiac(k: Kontekst) -> None:
    _liczba(k, 9)
    wlasciciel = _wlasciciel(k)
    _zapisz_okres(k, _okres(wlasciciel, zakres=ZAKRES_PELNY))
    _reczna(k.conn, osoba_id=wlasciciel, wspolnik_id=None, miesiac="2026-12", kwota_gr=150000)
    with pytest.raises(Odmowa) as blad:
        usluga_spoleczne.skladki_spoleczne(k, wlasciciel, GRUDZIEN_2026)
    assert blad.value.kod == "zus.jest_kwota_reczna"
    wynik = usluga_spoleczne.skladki_spoleczne_okresu(k, wlasciciel, GRUDZIEN_2026)
    assert wynik[-1].reczna == Decimal("1500.00")


def test_nieznana_podstawa_po_recznej_kwocie_to_odmowa(k: Kontekst) -> None:
    wlasciciel = _wlasciciel(k)
    _zapisz_okres(k, _okres(wlasciciel))
    _reczna(k.conn, osoba_id=wlasciciel, wspolnik_id=None, miesiac="2026-01", kwota_gr=100000)
    with pytest.raises(Odmowa) as blad:
        usluga_spoleczne.skladki_spoleczne_okresu(k, wlasciciel, Okres(date(2026, 1, 1), date(2026, 2, 28)))
    assert blad.value.kod == "zus.nieznana_podstawa_reczna"


def test_zmiana_podstawy_w_srodku_miesiaca_to_odmowa(k: Kontekst) -> None:
    _liczba(k, 9)
    wlasciciel = _wlasciciel(k)
    _zapisz_okres(k, _okres(wlasciciel, do=date(2027, 2, 28)))
    okres_nowy = _zapisz_okres(k, _okres(wlasciciel, od=date(2027, 3, 1)))
    # Preferencje kończą się 14.03, a od 15.03 jest podstawa pełna, więc w marcu są dwie podstawy.
    _zapisz_ulge(
        k,
        _ulga(okres_nowy, RodzajUlgi.PREFERENCYJNE, date(2027, 3, 1), date(2027, 3, 14), poczatek=date(2027, 3, 1)),
    )
    with pytest.raises(Odmowa) as blad:
        usluga_spoleczne.skladki_spoleczne(k, wlasciciel, Okres.miesiac(2027, 3))
    assert blad.value.kod == "zus.dwie_podstawy_w_miesiacu"


def test_koniec_ulgi_na_start_14_03_2027_daje_jedna_podstawe_za_17_dni(k: Kontekst) -> None:
    _liczba(k, 9, lata=(2026,))
    wlasciciel = _wlasciciel(k)
    # Ulga na start nie ma składek i kończy się 14.03, a od 15.03 jest zwykły okres z podstawą.
    okres_ulgi = _zapisz_okres(k, _okres(wlasciciel, od=date(2026, 10, 1), do=date(2027, 3, 14), zakres=()))
    _zapisz_okres(k, _okres(wlasciciel, od=date(2027, 3, 15)))
    _zapisz_ulge(
        k,
        _ulga(okres_ulgi, RodzajUlgi.ULGA_NA_START, date(2026, 10, 1), date(2027, 3, 14), poczatek=date(2026, 10, 1)),
    )
    wynik = usluga_spoleczne.skladki_spoleczne(k, wlasciciel, Okres.miesiac(2027, 3))
    # 6019,80 × 17 / 31 = 3301,1806, zaokrąglone do groszy.
    assert wynik.kwota("podstawa_er").wartosc == Decimal("3301.18")


# Stopa wypadkowa w usłudze (WS-04 i stopa z listy płac).


def test_ws04_liczba_ubezpieczonych_1_2_2_i_stopa_167(k: Kontekst) -> None:
    k, anna, bartosz, celina = _spolka_ws(k)
    _zapisz_okres(k, _okres(celina, zakres=ZAKRES_PELNY, wspolpracuje_z=bartosz))
    dzien = date(2026, 12, 31)
    liczby = [usluga_stopa.dane_stopy_osoby(k, osoba, dzien).liczba_ubezpieczonych for osoba in (anna, bartosz, celina)]
    assert liczby == [1, 2, 2]
    for osoba in (anna, bartosz, celina):
        dane = usluga_stopa.dane_stopy_osoby(k, osoba, dzien)
        assert _stopa_wyliczona(k, dane, dzien) == Decimal("0.0167")


def test_wlasciciel_jdg_z_15_pracownikami_ma_stope_093(k: Kontekst) -> None:
    _liczba(k, 15, lata=(2026,))
    _stopa(k, "0.0093")
    wlasciciel = _wlasciciel(k)
    dzien = date(2026, 12, 31)
    assert usluga_stopa.dane_stopy_osoby(k, wlasciciel, dzien) == DaneStopyWypadkowej(15, Decimal("0.0093"))
    assert usluga_stopa.stopa_firmy(k, dzien).kwota("stopa").wartosc == Decimal("0.0093")


def test_spolka_cywilna_15_pracownikow_firma_093_wspolnik_167(k: Kontekst) -> None:
    k, anna, _, _ = _spolka_ws(k)
    _liczba(k, 15, lata=(2026,))
    _stopa(k, "0.0093")
    dzien = date(2026, 12, 31)
    assert usluga_stopa.stopa_firmy(k, dzien).kwota("stopa").wartosc == Decimal("0.0093")
    dane = usluga_stopa.dane_stopy_osoby(k, anna, dzien)
    assert _stopa_wyliczona(k, dane, dzien) == Decimal("0.0167")
