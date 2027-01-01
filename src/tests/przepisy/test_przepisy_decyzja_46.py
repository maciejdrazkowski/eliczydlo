"""Decyzja 46: `przepisy.brak_wartosci` niesie podstawy ostatniej znanej wersji, a zły ELI to `Odmowa`.

Dane są fikcyjne i leżą w katalogu tymczasowym. ELI `DU/1991/350` jest w `akty.toml`, bo walidacja
danych go sprawdza.
"""

from datetime import date
from pathlib import Path

import pytest

from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.podstawa import Podstawa

ELI = "DU/1991/350"


def _fakt_z_wersjami(tmp_path: Path, *wersje: str) -> Path:
    (tmp_path / "rdzen.toml").write_text(
        """
[[fakt]]
klucz = "rdzen.minimalne_wynagrodzenie"
nazwa = "Minimalne wynagrodzenie za pracę"
jednostka = "ZL"
czytaj_na = "dzien_zdarzenia"
odnawiane = "rok_kalendarzowy"
gdzie_szukac = "rozporządzenie testowe"
"""
        + "".join(wersje),
        encoding="utf-8",
    )
    return tmp_path


def _wersja(od: str, paragraf: str, do: str | None = None) -> str:
    linie = [f"od = {od}"]
    if do is not None:
        linie.append(f"do = {do}")
        linie.append('koniec = "nastepna_wartosc"')
    linie += [
        'od_rodzaj = "przepis"',
        f'od_podstawa = {{ eli = "{ELI}", jednostka = "{paragraf}" }}',
        'wartosc = "5000"',
        f'podstawy = [{{ eli = "{ELI}", jednostka = "{paragraf}" }}]',
    ]
    return "\n[[fakt.wersja]]\n" + "\n".join(linie) + "\n"


def test_brak_wartosci_przed_pierwsza_wersja_niesie_podstawy_ostatniej(tmp_path: Path) -> None:
    # Jedyna znana wersja zaczyna się 2027 r. na podstawie § 2, więc odmowa za 2026 r. niesie § 2.
    katalog = _fakt_z_wersjami(tmp_path, _wersja("2027-01-01", "§ 2", do="2027-12-31"))
    with pytest.raises(Odmowa) as blad:
        wczytaj(katalog).wartosc("rdzen.minimalne_wynagrodzenie", date(2026, 12, 31))
    assert blad.value.kod == "przepisy.brak_wartosci"
    assert blad.value.przepisy == (Podstawa(eli=ELI, jednostka="§ 2"),)


def test_brak_wartosci_w_dziurze_niesie_podstawy_ostatniej_wersji(tmp_path: Path) -> None:
    # Dziura między 2025 a 2027 r.: ostatnia znana wersja to wersja z 2027 r. (§ 2), a nie ta sprzed dziury.
    katalog = _fakt_z_wersjami(
        tmp_path,
        _wersja("2025-01-01", "§ 1", do="2025-12-31"),
        _wersja("2027-01-01", "§ 2", do="2027-12-31"),
    )
    with pytest.raises(Odmowa) as blad:
        wczytaj(katalog).wartosc("rdzen.minimalne_wynagrodzenie", date(2026, 6, 1))
    assert blad.value.kod == "przepisy.brak_wartosci"
    assert blad.value.przepisy == (Podstawa(eli=ELI, jednostka="§ 2"),)


def test_obowiazuje_bez_wersji_niesie_podstawy_ostatniej(tmp_path: Path) -> None:
    katalog = _fakt_z_wersjami(tmp_path, _wersja("2027-01-01", "§ 2", do="2027-12-31"))
    with pytest.raises(Odmowa) as blad:
        wczytaj(katalog).obowiazuje("rdzen.minimalne_wynagrodzenie", date(2026, 12, 31))
    assert blad.value.kod == "przepisy.brak_wartosci"
    assert blad.value.przepisy == (Podstawa(eli=ELI, jednostka="§ 2"),)


def test_zly_eli_w_podstawie_to_odmowa_a_nie_wyjatek_bledu() -> None:
    # Podstawę z formą ELI, której nie ma w akty.toml, wpisuje użytkownik. Błąd programu to ValueError,
    # a tu ma być odmowa z podpowiedzią, więc sam wyjątek ValueError nie wystarcza.
    with pytest.raises(Odmowa) as blad:
        wczytaj().brzmienie(Podstawa(eli="du/2004", jednostka="art. 1"), date(2027, 1, 1))
    assert blad.value.kod == "przepisy.zly_eli"
    assert blad.value.co_dalej == "Podaj ELI w formie DU/RRRR/POZ albo MP/RRRR/POZ, np. DU/2004/535."
    assert not isinstance(blad.value, ValueError)
