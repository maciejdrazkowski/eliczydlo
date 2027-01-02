"""Fakt tabeli bez kolumn: `klucz` to nazwa tabeli, `wartosc` to kod wiersza, który ma być w tabeli na dzień przykładu.

Tabela `vat.wylaczenia_zwolnienia` nie ma kolumn (`kolumny = {}`), a 12 przykładów VAT czyta ją w ten sposób.
"""

from __future__ import annotations

from pathlib import Path

from eliczydlo.przepisy import zbior
from przyklady.format import Przyklad, wczytaj
from przyklady.uruchom import _porownaj_fakty
from tests.przyklady.przyklad_tymczasowy import zapisz

_KLUCZ = "vat.wylaczenia_zwolnienia"


def _z_faktem(tmp_path: Path, wartosc: str) -> Przyklad:
    tresc = f'[[fakt]]\nid = "wylaczenie"\nklucz = "{_KLUCZ}"\nwartosc = {wartosc}\npodstawy = [1]\n'
    return wczytaj(zapisz(tmp_path, (), tresc))


def test_wiersz_obecny_na_dzien_przykladu_przechodzi(tmp_path: Path) -> None:
    # Na 30.06.2027 tabela ma kod NOWE_SRODKI_TRANSPORTU, bo wpisano go od 26.08.2026.
    p = _z_faktem(tmp_path, '"NOWE_SRODKI_TRANSPORTU"')
    assert _porownaj_fakty(p, zbior.wczytaj()) == []


def test_wiersz_nieobecny_w_tabeli_jest_bledem(tmp_path: Path) -> None:
    p = _z_faktem(tmp_path, '"NIE_MA_TAKIEGO_KODU"')
    bledy = _porownaj_fakty(p, zbior.wczytaj())
    assert bledy and "wiersza NIE_MA_TAKIEGO_KODU nie ma w tabeli na 2027-06-30" in bledy[0]


def test_wartosc_logiczna_zamiast_kodu_jest_bledem(tmp_path: Path) -> None:
    p = _z_faktem(tmp_path, "true")
    bledy = _porownaj_fakty(p, zbior.wczytaj())
    assert bledy and "wartością tabeli bez kolumn jest kod wiersza" in bledy[0]


def test_klucz_z_ukosnikiem_dalej_czyta_komorke(tmp_path: Path) -> None:
    # Klucz z ukośnikiem to komórka, więc nie jest tabelą bez kolumn i nie przechodzi przez tę gałąź.
    tresc = '[[fakt]]\nid = "komorka"\nklucz = "pit.skala/1/stawka"\nwartosc = "0.12"\npodstawy = [1]\n'
    p = wczytaj(zapisz(tmp_path, (), tresc))
    bledy = _porownaj_fakty(p, zbior.wczytaj())
    assert all("nie ma w tabeli" not in blad for blad in bledy)
