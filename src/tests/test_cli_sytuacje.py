"""Polecenia `sytuacje lista` i `sytuacje pokaz` z wiersza poleceń.

Testy jadą przez `main(argv)`, czyli tą samą drogą, którą uruchamia właściciel. Wynik liczy silnik sytuacji
(`uslugi.sytuacje.silnik`), a wiersz poleceń tylko go drukuje. Liczby policzono ręcznie, niezależnie od kodu:
- VAT 8 000 zł za 2026-10 (faktura sprzedaży za październik, bez wpłaty), termin 25.11.2026.
  Dzień 23.12.2026 to 28 dni po terminie: odsetki 8 000 × 10,50 % × 28 / 365 = 64,44 zł, do złotych 64 zł.
  Razem do zapłaty: 8 000 + 64 = 8 064 zł. Kwoty w napisach silnika mają niełamliwy odstęp tysięcy (`formatuj_kwote_z_odstepem`).
- Karta B01 ma `sprawdzono = 28.12.2026`, więc zastrzeżenie na końcu wydruku nosi tę datę.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.jpk.dane import zapisz_nadwyzke_otwarcia
from eliczydlo.uslugi import inicjacja
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_profil_vat
from tests.test_sytuacje_prawdziwe import KLUCZ, START_JDG, _faktura_vat_pazdziernik

DZIS = "2026-12-23"
ZASTRZEZENIE_KONIEC = "W razie wątpliwości zapytaj doradcę podatkowego."
NIE_WIDAC_SPRAW = "Nie widzimy spraw, które wymagają decyzji."


def _zaloz_jdg(katalog: Path, *, profil: bool) -> Path:
    """JDG od października z nadwyżką otwarcia 0, opcjonalnie z czynnym profilem miesięcznym; zwraca config."""
    wynik = inicjacja.zaloz_podmiot(
        katalog,
        kontekst=kontekst_testowy(f"sytuacje cli: założenie {katalog.name}"),
        nip=NIP_TESTOWY,
        nazwa="Testowa",
        data_rozpoczecia=START_JDG,
        forma_prawna="jdg",
        rejestr=katalog.parent / f"{katalog.name}-rejestr.toml",
    )
    conn = db.polacz(wynik.sciezka_bazy)
    try:
        zapisz_nadwyzke_otwarcia(conn, "2026-10", Decimal("0"))
        if profil:
            oznacz_profil_vat(conn, status_vat="czynny", czestotliwosc_jpk="miesieczna", obowiazuje_od=START_JDG)
        conn.commit()
    finally:
        conn.close()
    return wynik.plik_config


def _dodaj_vat_pazdziernik(plik: Path) -> None:
    conn = db.polacz(plik.parent / "dane" / "eliczydlo.db")
    try:
        _faktura_vat_pazdziernik(conn)
        conn.commit()
    finally:
        conn.close()


def test_b01_lista_i_pokaz_pokazuja_kwote_wyjscia_i_zastrzezenie(tmp_path: Path, capsys) -> None:
    plik = _zaloz_jdg(tmp_path / "jdg", profil=True)
    _dodaj_vat_pazdziernik(plik)
    capsys.readouterr()

    assert main(["--config", str(plik), "sytuacje", "lista", "--na-dzien", DZIS]) == 0
    lista = capsys.readouterr().out
    assert "JPK_V7 nie poszedł w terminie" in lista
    assert "8 000,00 zł za 2026-10" in lista
    assert NIE_WIDAC_SPRAW not in lista

    assert main(["--config", str(plik), "sytuacje", "pokaz", "--karta", "B01", "--klucz", KLUCZ, "--na-dzien", DZIS]) == 0
    pokaz = capsys.readouterr().out
    # Karta B01 ma sześć wyjść (w1–w6) i żadnego wstrzymanego na 23.12.2026: wszystkie idą na wydruk.
    assert pokaz.count("Wyjście ") == 6
    assert "Razem do zapłaty: 8 064,00 zł" in pokaz
    assert "Odsetki na dziś: 64,00 zł" in pokaz
    assert "na dzień 28.12.2026" in pokaz
    assert pokaz.rstrip().splitlines()[-1].endswith(ZASTRZEZENIE_KONIEC)


def test_jdg_bez_profilu_widzi_powod_i_nie_widzi_zdania_o_braku_spraw(tmp_path: Path, capsys) -> None:
    plik = _zaloz_jdg(tmp_path / "bez", profil=False)
    capsys.readouterr()

    assert main(["--config", str(plik), "sytuacje", "lista", "--na-dzien", DZIS]) == 0
    wyjscie = capsys.readouterr().out
    assert "Czego nie sprawdziliśmy" in wyjscie
    assert "Uzupełnij profil podatkowy" in wyjscie
    assert NIE_WIDAC_SPRAW not in wyjscie


def test_jdg_czynna_bez_spraw_widzi_zdanie_o_braku_spraw(tmp_path: Path, capsys) -> None:
    """20.10.2026 nic jeszcze nie jest zaległe: JPK za październik ma termin 25.11.2026, a firma nie ma sprzedaży."""
    plik = _zaloz_jdg(tmp_path / "czynna", profil=True)
    capsys.readouterr()

    assert main(["--config", str(plik), "sytuacje", "lista", "--na-dzien", "2026-10-20"]) == 0
    wyjscie = capsys.readouterr().out
    assert NIE_WIDAC_SPRAW in wyjscie
    assert "Czego nie sprawdziliśmy" not in wyjscie


def test_pokaz_bez_klucza_uzywa_zgloszonej_sytuacji_dla_dnia(tmp_path: Path, capsys) -> None:
    """Bez `--klucz` klucz to `zgloszona:RRRR-MM-DD` z dnia `--na-dzien`: sytuacja zgłoszona przez człowieka."""
    plik = _zaloz_jdg(tmp_path / "zgloszona", profil=True)
    capsys.readouterr()

    assert main(["--config", str(plik), "sytuacje", "pokaz", "--karta", "B01", "--na-dzien", DZIS]) == 0
    wyjscie = capsys.readouterr().out
    assert wyjscie.rstrip().splitlines()[-1].endswith(ZASTRZEZENIE_KONIEC)
