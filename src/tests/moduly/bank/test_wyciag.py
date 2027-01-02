"""Wgranie wyciągu: przykłady 5-01 do 5-12 i 5-15, 5-17, 5-18, 5-19 z opisu N17-1-5."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.bank import baza_wyciag, usluga_rachunek, usluga_wyciag
from eliczydlo.moduly.bank.dane_rachunek import DodajRachunek, RodzajRachunku
from eliczydlo.moduly.bank.dane_wyciag import (
    LIMIT_PLIKU_WYCIAGU_BAJTOW,
    CofnijWyjasnienie,
    PokazRozjazdy,
    WgrajWyciag,
    WynikWgrania,
    WyjasnijRozjazd,
)
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.pliki import Plik
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

# Fikcyjne numery z poprawną sumą MOD 97, bo program sprawdza ją przy dodawaniu rachunku.
_A = "96123456780000000000000001"
_B = "62876543210000000000000002"

_CSV_NAGLOWEK = (
    "Data operacji;Data księgowania;Opis operacji;Kwota;Saldo po operacji;"
    "Nazwa kontrahenta;Rachunek kontrahenta;Nr referencyjny"
)


@pytest.fixture
def k(tmp_path: Path) -> Kontekst:
    kontekst = kontekst_testowy(baza_testowa(tmp_path / "wyciagi.sqlite"))
    return replace(kontekst, katalog_plikow=tmp_path / "pliki")


def _rachunek(k: Kontekst, numer: str) -> int:
    return usluga_rachunek.dodaj_rachunek(
        k,
        DodajRachunek(nazwa="Konto", iban=numer, bank=None, waluta="PLN", domyslny=False, rodzaj=RodzajRachunku.ROZLICZENIOWY),
    ).id


def _mt940(
    poczatek: str | None,
    pozycje: tuple[str, ...],
    koniec: str | None,
    *,
    koniec_data: str = "261103",
    rachunek: str = _A,
) -> bytes:
    linie = [":20:WYC1", f":25:{rachunek}", ":28C:1/1"]
    if poczatek is not None:
        linie.append(f":60F:C261101PLN{poczatek}")
    linie.extend(f":61:{pozycja}" for pozycja in pozycje)
    if koniec is not None:
        linie.append(f":62F:C{koniec_data}PLN{koniec}")
    linie.append("-")
    return "\n".join(linie).encode("ascii")


def _csv(*wiersze: str) -> bytes:
    return "\n".join((_CSV_NAGLOWEK, *wiersze)).encode("utf-8")


def _plik(nazwa: str, tresc: bytes) -> Plik:
    return Plik(nazwa=nazwa, typ_mime="text/plain", tresc=tresc)


def _wgraj(
    k: Kontekst, plik: Plik, rachunek_id: int | None, *, profil: str | None = None, powod: str | None = None
) -> WynikWgrania:
    return usluga_wyciag.wgraj_wyciag(k, WgrajWyciag(plik=plik, profil=profil, rachunek_id=rachunek_id, powod_rozjazdu=powod))


def _odmowa(funkcja: Callable[..., object], *argumenty: object) -> Odmowa:
    with pytest.raises(Odmowa) as blad:
        funkcja(*argumenty)
    return blad.value


def _liczba(conn: sqlite3.Connection, tabela: str) -> int:
    wiersz: tuple[int] = conn.execute(f"SELECT COUNT(*) FROM {tabela}").fetchone()
    return wiersz[0]


_POZYCJA_250 = "2611031103D250,00NTRFREF1"


def test_5_01_pierwsze_wgranie_dodaje_wyciag_bez_rozjazdu(k: Kontekst) -> None:
    rachunek = _rachunek(k, _A)
    wynik = _wgraj(k, _plik("wyciag.sta", _mt940("1000,00", (_POZYCJA_250,), "750,00")), rachunek)
    assert wynik.wyciagi[0].nowe == 1
    assert wynik.wyciagi[0].rozjazd is None


def test_5_02_ten_sam_plik_drugi_raz_nic_nie_dopisuje(k: Kontekst) -> None:
    rachunek = _rachunek(k, _A)
    plik = _plik("wyciag.sta", _mt940("1000,00", (_POZYCJA_250,), "750,00"))
    _wgraj(k, plik, rachunek)
    wynik = _wgraj(k, plik, rachunek)
    assert wynik.zdanie == "Ten wyciąg jest już wczytany."
    assert wynik.wyciagi[0].nowe == 0


def test_5_03_nowy_wyciag_z_jedna_stara_i_dwiema_nowymi_pozycjami(k: Kontekst) -> None:
    rachunek = _rachunek(k, _A)
    _wgraj(k, _plik("a.sta", _mt940("1000,00", (_POZYCJA_250,), "750,00")), rachunek)
    wynik = _wgraj(
        k,
        _plik(
            "b.sta",
            _mt940("1000,00", (_POZYCJA_250, "2611041104D10,00NTRFREF2", "2611051105D20,00NTRFREF3"), "720,00", koniec_data="261105"),
        ),
        rachunek,
    )
    assert (wynik.wyciagi[0].nowe, wynik.wyciagi[0].pominiete) == (2, 1)


def test_5_04_dwie_jednakowe_oplaty_w_jednym_csv_i_powtorka(k: Kontekst) -> None:
    rachunek = _rachunek(k, _A)
    plik = _plik("wyciag.csv", _csv("2027-01-05;2027-01-05;Oplata;-5,00;;;;REF", "2027-01-05;2027-01-05;Oplata;-5,00;;;;REF"))
    pierwsze = _wgraj(k, plik, rachunek)
    assert pierwsze.wyciagi[0].nowe == 2
    drugie = _wgraj(k, plik, rachunek)
    assert drugie.wyciagi[0].nowe == 0


def test_5_05_csv_bez_numeru_i_bez_rachunku_id_odmawia(k: Kontekst) -> None:
    blad = _odmowa(_wgraj, k, _plik("wyciag.csv", _csv("2027-01-05;2027-01-05;Oplata;-5,00;;;;REF")), None)
    assert (blad.kod, blad.pole) == ("bank.ktory_rachunek", "rachunek_id")


def test_5_06_plik_rachunku_a_wybrano_b_odmawia(k: Kontekst) -> None:
    rachunek_b = _rachunek(k, _B)
    blad = _odmowa(_wgraj, k, _plik("wyciag.sta", _mt940("1000,00", (_POZYCJA_250,), "750,00")), rachunek_b)
    assert (blad.kod, blad.pole) == ("bank.inny_rachunek", "rachunek_id")


def test_5_07_roznica_salda_bez_powodu_odmawia_i_nic_nie_zapisuje(k: Kontekst) -> None:
    rachunek = _rachunek(k, _A)
    blad = _odmowa(_wgraj, k, _plik("wyciag.sta", _mt940("1000,00", (_POZYCJA_250,), "749,99")), rachunek)
    assert (blad.kod, blad.pole) == ("bank.rozjazd_salda", "powod_rozjazdu")
    assert "0.01 PLN" in blad.komunikat
    assert _liczba(k.conn, "wyciag") == 0


def test_5_08_roznica_z_powodem_zapisuje_decyzje_z_roznica(k: Kontekst) -> None:
    rachunek = _rachunek(k, _A)
    wynik = _wgraj(
        k,
        _plik("wyciag.sta", _mt940("1000,00", (_POZYCJA_250,), "749,99")),
        rachunek,
        powod="Zaokrąglenie w banku",
    )
    assert wynik.wyciagi[0].rozjazd == Decimal("-0.01")
    decyzje = baza_wyciag.aktywne_decyzje(k.conn)
    assert [(d.poprzedni_wyciag_id, d.roznica_wal) for d in decyzje] == [(None, Decimal("-0.01"))]


def test_5_09_ciaglosc_salda_daje_uwage_i_rozjazd(k: Kontekst) -> None:
    rachunek = _rachunek(k, _A)
    _wgraj(k, _plik("a.sta", _mt940("1000,00", (_POZYCJA_250,), "750,00")), rachunek)
    wynik = _wgraj(
        k,
        _plik("b.sta", _mt940("700,00", ("2612011201C5,00NTRFREF4",), "705,00", koniec_data="261201")),
        rachunek,
    )
    assert wynik.wyciagi[0].rozjazd == Decimal("-50.00")
    assert len(wynik.uwagi) == 1


def test_5_10_wyjasnienie_chowa_rozjazd_a_cofniecie_przywraca(k: Kontekst) -> None:
    rachunek = _rachunek(k, _A)
    a = _wgraj(k, _plik("a.sta", _mt940("1000,00", (_POZYCJA_250,), "750,00")), rachunek).wyciagi[0]
    b = _wgraj(
        k,
        _plik("b.sta", _mt940("700,00", ("2612011201C5,00NTRFREF4",), "705,00", koniec_data="261201")),
        rachunek,
    ).wyciagi[0]
    okres = Okres.rok(2026)
    wyjasnienie = usluga_wyciag.wyjasnij_rozjazd(
        k, WyjasnijRozjazd(wyciag_id=b.id, poprzedni_id=a.id, powod="Pomyłka w saldzie banku")
    )
    assert usluga_wyciag.rozjazdy(k, PokazRozjazdy(okres=okres)).wiersze == ()
    usluga_wyciag.cofnij_wyjasnienie(k, CofnijWyjasnienie(decyzja_id=wyjasnienie.id, powod="Pomyłka"))
    wiersze = usluga_wyciag.rozjazdy(k, PokazRozjazdy(okres=okres)).wiersze
    assert [w.roznica for w in wiersze] == [Decimal("-50.00")]


def test_5_11_zgodna_para_nie_ma_rozjazdu_do_wyjasnienia(k: Kontekst) -> None:
    rachunek = _rachunek(k, _A)
    a = _wgraj(k, _plik("a.sta", _mt940("1000,00", (_POZYCJA_250,), "750,00")), rachunek).wyciagi[0]
    c = _wgraj(
        k,
        _plik("c.sta", _mt940("750,00", ("2612011201C10,00NTRFREF5",), "760,00", koniec_data="261202")),
        rachunek,
    ).wyciagi[0]
    blad = _odmowa(usluga_wyciag.wyjasnij_rozjazd, k, WyjasnijRozjazd(wyciag_id=c.id, poprzedni_id=a.id, powod="x"))
    assert blad.kod == "bank.rozjazdu_nie_ma"


def test_5_12_nieznany_profil_odmawia(k: Kontekst) -> None:
    blad = _odmowa(_wgraj, k, _plik("wyciag.csv", _csv("2027-01-05;2027-01-05;Oplata;-5,00;;;;REF")), _rachunek(k, _A), profil="xyz")
    assert blad.kod == "bank.nieznany_profil"


def test_5_15_mt940_bez_salda_zamkniecia_zapisuje_bez_rozjazdu(k: Kontekst) -> None:
    rachunek = _rachunek(k, _A)
    wynik = _wgraj(k, _plik("wyciag.sta", _mt940("1000,00", (_POZYCJA_250,), None)), rachunek)
    assert wynik.wyciagi[0].nowe == 1
    assert wynik.wyciagi[0].rozjazd is None


def test_5_17_trzy_pozycje_z_jednakowymi_polami_dostaja_osobne_skroty(k: Kontekst) -> None:
    rachunek = _rachunek(k, _A)
    wynik = _wgraj(
        k,
        _plik(
            "wyciag.sta",
            _mt940("1000,00", ("2611031103D5,00NTRFX", "2611031103C5,00NTRFX", "2611031103D5,00NTRFX"), "995,00"),
        ),
        rachunek,
    )
    assert wynik.wyciagi[0].nowe == 3
    assert k.conn.execute("SELECT COUNT(DISTINCT skrot) FROM wyciag_pozycja").fetchone() == (3,)


def test_5_18_ta_sama_operacja_z_csv_po_mt940_jest_podobna(k: Kontekst) -> None:
    rachunek = _rachunek(k, _A)
    _wgraj(k, _plik("wyciag.sta", _mt940("1000,00", (_POZYCJA_250,), "750,00")), rachunek)
    wynik = _wgraj(
        k,
        _plik("wyciag.csv", _csv("2026-11-03;2026-11-03;Przelew inny;-250,00;;;;REF9")),
        rachunek,
    )
    assert (wynik.wyciagi[0].nowe, wynik.wyciagi[0].podobne) == (1, 1)
    assert "1 operacji może się powtarzać. Sprawdź je przed przypisaniem." in wynik.uwagi


def test_5_19_plik_powyzej_20_mb_odmawia(k: Kontekst) -> None:
    blad = _odmowa(_wgraj, k, _plik("wyciag.sta", b"0" * (LIMIT_PLIKU_WYCIAGU_BAJTOW + 1)), _rachunek(k, _A))
    assert (blad.kod, blad.pole) == ("bank.plik_za_duzy", "plik")
