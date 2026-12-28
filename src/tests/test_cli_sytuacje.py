"""Polecenia `sytuacje lista` i `sytuacje pokaz` z wiersza poleceń.

Testy jadą przez `main(argv)`, czyli tą samą drogą, którą uruchamia właściciel. Wynik liczy silnik sytuacji
(`uslugi.sytuacje.silnik`), a wiersz poleceń tylko go drukuje. Liczby policzono ręcznie, niezależnie od kodu:
- VAT 8 000 zł za 2026-10 (faktura sprzedaży za październik, bez wpłaty), termin 25.11.2026.
  Dzień 23.12.2026 to 28 dni po terminie: odsetki 8 000 × 10,50 % × 28 / 365 = 64,44 zł, do złotych 64 zł.
  Razem do zapłaty: 8 000 + 64 = 8 064 zł. Kwoty w napisach mają niełamliwy odstęp tysięcy.
- VAT 2 300 zł za 2026-11 (faktura z 05.11.2026), termin 25.12.2026. Dzień 29.12.2026 jest po obu terminach,
  więc oba okresy JPK są zaległe.
- Karta B01 ma `sprawdzono = 28.12.2026` i jest jedyną kartą tej wersji, więc zastrzeżenie na końcu nosi tę datę.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.__main__ import _drukuj_karte_sytuacji, main
from eliczydlo.core import db
from eliczydlo.jpk.dane import zapisz_nadwyzke_otwarcia
from eliczydlo.podatki.karty_sytuacji import PodstawaKarty, Rozstrzygniecie
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi.sytuacje import silnik
from eliczydlo.uslugi.sytuacje.warunki import WynikWarunku
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_profil_vat
from tests.test_bank_dopasowanie import _dodaj_fakture_sprzedazy
from tests.test_sytuacje_prawdziwe import KLUCZ, START_JDG, _faktura_vat_pazdziernik

DZIS = "2026-12-23"
ZASTRZEZENIE_KONIEC = "W razie wątpliwości zapytaj doradcę podatkowego."
NIE_WIDAC_SPRAW = "Nie widzimy spraw, które wymagają decyzji."


def _zaloz_jdg(katalog: Path, *, profil: bool, status: str = "czynny") -> Path:
    """JDG od października z nadwyżką otwarcia 0; z profilem VAT, jeśli `profil`. Zwraca config."""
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
        if profil and status == "czynny":
            oznacz_profil_vat(conn, status_vat="czynny", czestotliwosc_jpk="miesieczna", obowiazuje_od=START_JDG)
        elif profil:
            oznacz_profil_vat(conn, status_vat=status, obowiazuje_od=START_JDG)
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


def _dodaj_vat_listopad(plik: Path) -> None:
    conn = db.polacz(plik.parent / "dane" / "eliczydlo.db")
    try:
        faktura = _dodaj_fakture_sprzedazy(
            conn, numer="FV/2026/2", data="2026-11-05", pozycje=(("23", "10000.00", "2300.00"),)
        )
        rv.zasilanie_sprzedaz(conn, faktura)
        conn.commit()
    finally:
        conn.close()


def _widok(**zmiany: object) -> silnik.WidokKarty:
    """Widok karty z pustymi polami; test podaje tylko to, co sprawdza."""
    pola: dict[str, object] = {
        "kod": "B01", "klucz": KLUCZ, "tytul": "Test", "najpierw": "", "do_kiedy": "", "ile": "", "sytuacja": "",
        "pytania": (), "do_policzenia": (), "do_ustalenia": (), "wyjscia": (), "wstrzymane": (), "liczby": (),
        "poza_skala": (), "mity": (), "kiedy_do_doradcy": "", "wazna": True, "sygnal_brak": False, "komunikat": "",
        "zastrzezenie": "Zastrzeżenie testowe.", "stan_prawny_na": date(2026, 12, 28), "kod_stanu": "{}", "stan_kodu": "{}",
    }
    pola.update(zmiany)
    return silnik.WidokKarty(**pola)  # type: ignore[arg-type]


def test_b01_lista_i_pokaz_pokazuja_kwote_wyjscia_i_zastrzezenie(tmp_path: Path, capsys) -> None:
    plik = _zaloz_jdg(tmp_path / "jdg", profil=True)
    _dodaj_vat_pazdziernik(plik)
    capsys.readouterr()

    assert main(["--config", str(plik), "sytuacje", "lista", "--na-dzien", DZIS]) == 0
    lista = capsys.readouterr().out
    assert "JPK_V7 nie poszedł w terminie" in lista
    assert "8\u00a0000,00 zł za 2026-10" in lista
    assert NIE_WIDAC_SPRAW not in lista

    assert main(["--config", str(plik), "sytuacje", "pokaz", "--karta", "B01", "--klucz", KLUCZ, "--na-dzien", DZIS]) == 0
    pokaz = capsys.readouterr().out
    # Karta B01 ma sześć wyjść (w1–w6) i żadnego wstrzymanego na 23.12.2026: wszystkie idą na wydruk.
    assert pokaz.count("Wyjście ") == 6
    assert "Razem do zapłaty: 8\u00a0064,00 zł" in pokaz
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
    """Bez `--klucz` klucz to `zgloszona:RRRR-MM-DD` z dnia `--na-dzien`. Ręcznie: dzień 23.12.2026 daje klucz
    `zgloszona:2026-12-23`; sprawy zgłoszonej program nie zna kwoty, więc ma o tym powiedzieć, a nie podać zero."""
    plik = _zaloz_jdg(tmp_path / "zgloszona", profil=True)
    capsys.readouterr()

    assert main(["--config", str(plik), "sytuacje", "pokaz", "--karta", "B01", "--na-dzien", DZIS]) == 0
    wyjscie = capsys.readouterr().out
    assert "Klucz: zgloszona:2026-12-23" in wyjscie
    assert "Kwoty tej sprawy program nie zna" in wyjscie
    assert "Tego sygnału" not in wyjscie
    assert wyjscie.rstrip().splitlines()[-1].endswith(ZASTRZEZENIE_KONIEC)


def test_lista_drukuje_kazdy_inny_okres_z_poleceniem_pokaz(tmp_path: Path, capsys) -> None:
    """Dwa zaległe okresy JPK to jeden wiersz karty. Listopad musi być widoczny pod nim z własnym poleceniem `pokaz`.
    Ręcznie: termin października to 25.11.2026, listopada 25.12.2026; dzień 29.12.2026 jest po obu."""
    plik = _zaloz_jdg(tmp_path / "dwa", profil=True)
    _dodaj_vat_pazdziernik(plik)
    _dodaj_vat_listopad(plik)
    capsys.readouterr()

    assert main(["--config", str(plik), "sytuacje", "lista", "--na-dzien", "2026-12-29"]) == 0
    wyjscie = capsys.readouterr().out
    assert "JPK_V7M:2026-10" in wyjscie
    assert "JPK_V7M:2026-11" in wyjscie
    assert "sytuacje pokaz --karta B01 --klucz JPK_V7M:2026-11 --na-dzien 2026-12-29" in wyjscie


def test_lista_konczy_sie_zastrzezeniem_takze_gdy_nic_nie_ma(tmp_path: Path, capsys) -> None:
    """Zastrzeżenie jest ostatnim wierszem listy. Data to `sprawdzono` karty B01 (28.12.2026). Gdy żadna karta
    nie pasuje do firmy, bierze się najstarszą datę z katalogu, a ta jest ta sama, bo karta jest jedna."""
    plik = _zaloz_jdg(tmp_path / "sprawy", profil=True)
    _dodaj_vat_pazdziernik(plik)
    capsys.readouterr()

    assert main(["--config", str(plik), "sytuacje", "lista", "--na-dzien", DZIS]) == 0
    linie = capsys.readouterr().out.rstrip().splitlines()
    assert linie[-1].startswith("To pomocnicze wyliczenie")
    assert "na dzień 28.12.2026" in linie[-1]

    zwolniony = _zaloz_jdg(tmp_path / "zwolniony-lista", profil=True, status="zwolniony")
    capsys.readouterr()
    assert main(["--config", str(zwolniony), "sytuacje", "lista", "--na-dzien", DZIS]) == 0
    wyjscie = capsys.readouterr().out
    assert NIE_WIDAC_SPRAW in wyjscie
    assert wyjscie.rstrip().splitlines()[-1].startswith("To pomocnicze wyliczenie")


def test_pokaz_drukuje_warunki_pewnosc_podstawy_i_rozstrzygniecia(tmp_path: Path, capsys) -> None:
    """Ręcznie zliczone: w1 ma warunek „Zaległy VAT zapłacony w terminie wyznaczonym przez urząd.”, a pewność
    `PRZEPIS_WPROST` to „wprost z przepisu”."""
    plik = _zaloz_jdg(tmp_path / "warunki", profil=True)
    _dodaj_vat_pazdziernik(plik)
    capsys.readouterr()

    assert main(["--config", str(plik), "sytuacje", "pokaz", "--karta", "B01", "--klucz", KLUCZ, "--na-dzien", DZIS]) == 0
    wyjscie = capsys.readouterr().out
    assert "Zaległy VAT zapłacony w terminie wyznaczonym przez urząd." in wyjscie
    assert "skąd: " in wyjscie
    assert "Pewność: wprost z przepisu" in wyjscie
    assert "Podstawy:" in wyjscie
    assert "Rozstrzygnięcia:" in wyjscie
    assert "III SA/Wa 1986/20" in wyjscie


def test_wydruk_pokazuje_przeciwne_rozstrzygniecie_obok_zgodnego(capsys) -> None:
    """Rozstrzygnięcie przeciw wyjściu nie znika z wydruku. Stan „nie wiadomo” i zdanie „skąd” też idą na wydruk."""
    rozstrzygniecia = (
        Rozstrzygniecie(sygnatura="SYG-ZA", data="2026-01-10", strona="za", teza="Teza za.", adres="adres-za", rodzaj="wyrok"),
        Rozstrzygniecie(
            sygnatura="SYG-PRZECIW", data="2026-02-11", strona="przeciw", teza="Teza przeciw.",
            adres="adres-przeciw", rodzaj="wyrok",
        ),
    )
    warunki = (WynikWarunku(tekst="Warunek testowy.", stan="nie_wiadomo", ocenia="urzad", skad="rejestr testowy"),)
    wyjscie = silnik.WidokWyjscia(
        kod="w1", nazwa="Wyjście testowe", stan="mozliwe", warunki=warunki, kroki=(), do_kiedy="", koszt="",
        co_zamyka="", ryzyko="", pewnosc="SPORNE", rozstrzygniecia=rozstrzygniecia, ochrona="",
        skutek_w_ksiegach="", operacja_w_programie="", dowody=(), podstawy=(
            PodstawaKarty(eli="DU/1", jednostka="art. 1", cytat="Cytat.", skrot="s", wycinana=False),
        ),
    )

    _drukuj_karte_sytuacji(_widok(wyjscia=(wyjscie,)))
    wydruk = capsys.readouterr().out

    assert "SYG-ZA" in wydruk
    assert "SYG-PRZECIW" in wydruk
    assert "przeciw" in wydruk
    assert "Teza przeciw." in wydruk
    assert "nie wiadomo" in wydruk
    assert "Warunek testowy." in wydruk
    assert "rejestr testowy" in wydruk
    assert "sporne" in wydruk
    assert "art. 1" in wydruk


def test_zwolniony_z_vat_widzi_zdanie_o_braku_spraw_a_pokaz_mowi_o_vat(tmp_path: Path, capsys) -> None:
    """Zwolniony JDG z fakturą: karta B01 jest dla czynnych w VAT. Lista ma zdanie o braku spraw, a pokaz odmawia
    z powodem o statusie VAT, nie o formie: firma jest JDG na KPiR, więc „KPiR” nie może się pojawić w odmowie."""
    plik = _zaloz_jdg(tmp_path / "zwolniony", profil=True, status="zwolniony")
    _dodaj_vat_pazdziernik(plik)
    capsys.readouterr()

    assert main(["--config", str(plik), "sytuacje", "lista", "--na-dzien", DZIS]) == 0
    assert NIE_WIDAC_SPRAW in capsys.readouterr().out

    assert main(["--config", str(plik), "sytuacje", "pokaz", "--karta", "B01", "--klucz", KLUCZ, "--na-dzien", DZIS]) == 1
    odmowa = capsys.readouterr().out
    assert odmowa.startswith("BŁĄD:")
    assert "czynnych w VAT" in odmowa
    assert "status VAT: zwolniony" in odmowa
    assert "KPiR" not in odmowa


@pytest.mark.parametrize("klucz", ["JPK_V7M:2026-1", "zgloszona:2026-13-01", "JPK_V7M"])
def test_zly_format_klucza_to_odmowa_z_podanym_formatem(tmp_path: Path, capsys, klucz: str) -> None:
    plik = _zaloz_jdg(tmp_path / "zly", profil=True)
    capsys.readouterr()

    assert main(["--config", str(plik), "sytuacje", "pokaz", "--karta", "B01", "--klucz", klucz, "--na-dzien", DZIS]) == 1
    wyjscie = capsys.readouterr().out
    assert wyjscie.startswith("BŁĄD:")
    assert "RRRR-MM" in wyjscie


def test_klucz_poprawny_bez_sygnalu_mowi_o_zalatwieniu(tmp_path: Path, capsys) -> None:
    """JPK za wrzesień 2026 leży przed początkiem firmy (01.10.2026), więc sygnału nie ma. Odmowa mówi, że sprawa
    mogła być załatwiona albo dane się zmieniły, i nie drukuje pustych pól karty."""
    plik = _zaloz_jdg(tmp_path / "bez-sygnalu", profil=True)
    capsys.readouterr()

    assert main(["--config", str(plik), "sytuacje", "pokaz", "--karta", "B01", "--klucz", "JPK_V7M:2026-09", "--na-dzien", DZIS]) == 1
    wyjscie = capsys.readouterr().out
    assert wyjscie.startswith("BŁĄD: Tej sytuacji nie ma na dzień 23.12.2026")
    assert "już załatwiona albo dane się zmieniły" in wyjscie
    assert "sytuacje lista --na-dzien 2026-12-23" in wyjscie
    assert "Najpierw:" not in wyjscie


def test_karta_bez_wielkosci_liter_a_nieznana_to_odmowa(tmp_path: Path, capsys) -> None:
    plik = _zaloz_jdg(tmp_path / "karta", profil=True)
    _dodaj_vat_pazdziernik(plik)
    capsys.readouterr()

    assert main(["--config", str(plik), "sytuacje", "pokaz", "--karta", "b01", "--klucz", KLUCZ, "--na-dzien", DZIS]) == 0
    assert "JPK_V7 nie poszedł w terminie" in capsys.readouterr().out

    assert main(["--config", str(plik), "sytuacje", "pokaz", "--karta", "zz9", "--klucz", KLUCZ, "--na-dzien", DZIS]) == 1
    wyjscie = capsys.readouterr().out
    assert wyjscie.startswith("BŁĄD: Nie ma karty ZZ9")
