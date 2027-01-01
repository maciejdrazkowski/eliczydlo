"""Strona stara, dane firmy F02 i porównanie odpowiedzi: kody wyjścia i zapis różnic.

Adapter modułu rdzen jeszcze nie istnieje, więc przebieg starego programu jest tu sprawdzany tylko
do miejsca, w którym brak adaptera albo konfiguracji zatrzymuje bieg z kodem 2.
"""

import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

import eliczydlo
import porownanie.__main__ as wejscie
from porownanie import stare, strony, zdarzenia
from porownanie.model import Chwila, Obserwacja, Odpowiedz, Rodzaj, Roznica
from porownanie.zapis import wczytaj, zapisz

SRC = Path(eliczydlo.__file__).resolve().parents[1]
PRZYPADEK = "firma:F02/rdzen/001"


def _odpowiedzi(katalog: Path, nazwa: str, wartosc: str) -> None:
    obserwacja = Obserwacja("vat", Rodzaj.KWOTA, wartosc)
    zapisz(katalog / nazwa, (Odpowiedz(PRZYPADEK, ("vat",), (obserwacja,)),))


def test_f02_ma_zdarzenie_rdzen_przed_przelaczeniem() -> None:
    dane = zdarzenia.wczytaj(strony.FIRMY, "F02")

    assert dane.stary_program is True
    assert dane.dzien_przelaczenia == date(2026, 11, 1)
    (zdarzenie,) = dane.zdarzenia
    assert (zdarzenie.nr, zdarzenie.modul, zdarzenie.dzien) == (1, "rdzen", date(2026, 10, 20))
    assert zdarzenie.operacja == "rdzen.wplata_zapisz"
    assert ("kwota", "100.00") in zdarzenie.dane
    (pytanie,) = dane.pytania
    assert pytanie.chwila is Chwila.NA_KONCU
    assert pytanie.pola == ("suma",)


def test_345_00_wobec_345_01_daje_kod_1(tmp_path: Path) -> None:
    _odpowiedzi(tmp_path, "stary.json", "345.00")
    _odpowiedzi(tmp_path, "nowy.json", "345.01")

    assert wejscie.main(["porownaj", "--modul", "rdzen", "--katalog", str(tmp_path)]) == 1

    (roznica,) = wczytaj(tmp_path / "roznice.json", Roznica)
    assert roznica.przypadek == PRZYPADEK
    assert roznica.pole == "vat"
    assert roznica.stary.wartosc == "345.00"
    assert roznica.nowy.wartosc == "345.01"


def test_te_same_kwoty_daja_kod_0_i_pusty_plik_roznic(tmp_path: Path) -> None:
    _odpowiedzi(tmp_path, "stary.json", "345.00")
    _odpowiedzi(tmp_path, "nowy.json", "345.00")

    assert wejscie.main(["porownaj", "--modul", "rdzen", "--katalog", str(tmp_path)]) == 0
    assert wczytaj(tmp_path / "roznice.json", Roznica) == ()


def test_brak_odpowiedzi_nowego_to_kod_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _odpowiedzi(tmp_path, "stary.json", "345.00")

    assert wejscie.main(["porownaj", "--modul", "rdzen", "--katalog", str(tmp_path)]) == 2
    assert "nowy.json" in capsys.readouterr().err


def test_firma_bez_starego_programu_to_kod_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert wejscie.main(["stary", "--firma", "F16", "--katalog", str(tmp_path), "--drzewo", str(SRC)]) == 2

    assert "nie jest w starym programie" in capsys.readouterr().err
    assert not (tmp_path / strony.PLIK_KOPII).exists()


def test_stary_bez_konfiguracji_to_kod_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert wejscie.main(["stary", "--firma", "F02", "--katalog", str(tmp_path), "--drzewo", str(SRC)]) == 2

    assert strony.PLIK_KONFIGURACJI in capsys.readouterr().err
    assert not (tmp_path / strony.PLIK_KOPII).exists()


def test_stary_bez_adaptera_nie_zostawia_kopii(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / strony.PLIK_KONFIGURACJI).write_text("", encoding="utf-8")

    def brak_adaptera(modul: str, strona: str) -> strony.Adapter:
        raise strony.BladPrzygotowania(f"brak adaptera {modul}_{strona}")

    monkeypatch.setattr(stare, "adapter", brak_adaptera)

    assert wejscie.main(["stary", "--firma", "F02", "--katalog", str(tmp_path), "--drzewo", str(SRC)]) == 2
    assert "brak adaptera rdzen_stary" in capsys.readouterr().err
    assert not (tmp_path / strony.PLIK_KOPII).exists()


def test_brakujacy_adapter_to_blad_przygotowania() -> None:
    with pytest.raises(strony.BladPrzygotowania, match="brak adaptera nieistniejacy_stary"):
        strony.adapter("nieistniejacy", "stary")


def test_modul_startowy_nie_importuje_nowego_silnika() -> None:
    # Stary program ma drzewo bez nowego silnika, więc start polecenia nie może go ciągnąć.
    kod = (
        "import sys, porownanie.__main__; "
        "print([n for n in sys.modules if n.startswith(('eliczydlo.', 'przyklady'))])"
    )
    wynik = subprocess.run(
        [sys.executable, "-c", kod], cwd=SRC, capture_output=True, text=True, check=True
    )
    assert wynik.stdout.strip() == "[]"


def test_strona_nowa_nie_laduje_strony_starej() -> None:
    # Decyzja 69: strona nowa nie ładuje `porownanie.stare` ani adaptera starego silnika, nawet pośrednio.
    kod = (
        "import sys, porownanie.strona_nowa; "
        "print([n for n in sys.modules if n == 'porownanie.stare' "
        "or (n.startswith('porownanie.adaptery.') and n.endswith('_stary'))])"
    )
    wynik = subprocess.run(
        [sys.executable, "-c", kod], cwd=SRC, capture_output=True, text=True, check=True
    )
    assert wynik.stdout.strip() == "[]"
