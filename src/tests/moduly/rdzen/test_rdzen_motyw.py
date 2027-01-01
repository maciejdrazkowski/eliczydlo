"""Operacja rdzen.motyw_ustaw: zapis motywu w okno.toml, odczyt `wczytaj_motyw` i odmowy, według wzoru skrótów."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly.rdzen.dane import Motyw, UstawMotyw, UstawSkroty, WynikMotywu
from eliczydlo.moduly.rdzen.usluga import motyw_ustaw, skroty_ustaw
from eliczydlo.okno_plik import BladOkna, wczytaj_motyw, wczytaj_skroty, zapisz_motyw
from eliczydlo.operacje.rejestr import REJESTR
from eliczydlo.operacje.wejscie_danych import z_tekstow
from eliczydlo.silnik.kontekst import KontekstProgramu, Wejscie, Wykonawca
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.strona.operacje import _sprawdz_obslugi, _sprawdz_trybu
from eliczydlo.strona.ustawienia import Tryb
from tests.silnik.przepisy_testowe import PrzepisyTestowe

CHWILA = datetime(2027, 1, 1, 9, 0, tzinfo=ZoneInfo("Europe/Warsaw"))


def _kontekst(katalog: Path) -> KontekstProgramu:
    return KontekstProgramu(
        katalog_danych=katalog,
        config=None,
        zegar=Zegar(staly=CHWILA),
        przepisy=PrzepisyTestowe(),
        wykonawca=Wykonawca(osoba="Test", wejscie=Wejscie.CLI),
        id_polecenia="a" * 32,
    )


def test_brak_pliku_daje_wedlug_systemu(tmp_path: Path) -> None:
    assert wczytaj_motyw(tmp_path / "okno.toml") == "systemowy"


def test_brak_klucza_w_oknie_daje_wedlug_systemu(tmp_path: Path) -> None:
    plik = tmp_path / "okno.toml"
    plik.write_text("[okno]\nskroty = false\n", encoding="utf-8")
    assert wczytaj_motyw(plik) == "systemowy"


@pytest.mark.parametrize(("motyw", "napis"), [(Motyw.SYSTEMOWY, "systemowy"), (Motyw.JASNY, "jasny"), (Motyw.CIEMNY, "ciemny")])
def test_zapis_kazdej_wartosci_wraca_w_odczycie(tmp_path: Path, motyw: Motyw, napis: str) -> None:
    assert motyw_ustaw(_kontekst(tmp_path), UstawMotyw(motyw=motyw)) == WynikMotywu(motyw=motyw)
    assert wczytaj_motyw(tmp_path / "okno.toml") == napis


def test_zapis_wstawia_motyw_pod_naglowek_okno_i_zostawia_skroty_oraz_reszte(tmp_path: Path) -> None:
    plik = tmp_path / "okno.toml"
    plik.write_text(
        "# Ustawienia okna tego komputera.\n"
        "[okno]\n"
        "skroty = false\n"
        'tryb = "lokalny"\n'
        "\n"
        "[okno.kopia]\n"
        'host = "kopia.example"\n',
        encoding="utf-8",
    )
    motyw_ustaw(_kontekst(tmp_path), UstawMotyw(motyw=Motyw.CIEMNY))
    assert plik.read_text(encoding="utf-8") == (
        "# Ustawienia okna tego komputera.\n"
        "[okno]\n"
        'motyw = "ciemny"\n'
        "skroty = false\n"
        'tryb = "lokalny"\n'
        "\n"
        "[okno.kopia]\n"
        'host = "kopia.example"\n'
    )
    assert wczytaj_skroty(plik) is False


def test_zapis_zamienia_tylko_linie_motywu(tmp_path: Path) -> None:
    plik = tmp_path / "okno.toml"
    plik.write_text('[okno]\nmotyw = "jasny"\nskroty = false\n', encoding="utf-8")
    motyw_ustaw(_kontekst(tmp_path), UstawMotyw(motyw=Motyw.CIEMNY))
    assert plik.read_text(encoding="utf-8") == '[okno]\nmotyw = "ciemny"\nskroty = false\n'


def test_zapis_skrotow_zostawia_motyw(tmp_path: Path) -> None:
    k = _kontekst(tmp_path)
    motyw_ustaw(k, UstawMotyw(motyw=Motyw.JASNY))
    skroty_ustaw(k, UstawSkroty(wlaczone=False))
    plik = tmp_path / "okno.toml"
    assert wczytaj_motyw(plik) == "jasny"
    assert wczytaj_skroty(plik) is False


def test_uszkodzony_plik_daje_odmowe_i_zostaje_bez_zmian(tmp_path: Path) -> None:
    plik = tmp_path / "okno.toml"
    plik.write_text("[okno\nmotyw = ", encoding="utf-8")
    with pytest.raises(Odmowa) as blad:
        motyw_ustaw(_kontekst(tmp_path), UstawMotyw(motyw=Motyw.JASNY))
    assert blad.value.kod == "rdzen.motyw_zapis"
    assert str(plik) in blad.value.komunikat
    assert plik.read_text(encoding="utf-8") == "[okno\nmotyw = "
    assert not plik.with_name("okno.toml.tmp").exists()


def test_nieznana_wartosc_w_pliku_daje_blad_odczytu(tmp_path: Path) -> None:
    plik = tmp_path / "okno.toml"
    plik.write_text('[okno]\nmotyw = "zielony"\n', encoding="utf-8")
    with pytest.raises(BladOkna, match="motyw"):
        wczytaj_motyw(plik)


def test_zapis_nieznanego_motywu_to_blad_programu(tmp_path: Path) -> None:
    plik = tmp_path / "okno.toml"
    with pytest.raises(ValueError, match="zielony"):
        zapisz_motyw(plik, "zielony")
    assert not plik.exists()


def test_wejscie_przyjmuje_nazwy_wyboru() -> None:
    op = REJESTR.operacja("rdzen.motyw_ustaw")
    assert z_tekstow(op, {"motyw": "SYSTEMOWY"}, {}) == UstawMotyw(motyw=Motyw.SYSTEMOWY)
    assert z_tekstow(op, {"motyw": "CIEMNY"}, {}) == UstawMotyw(motyw=Motyw.CIEMNY)


def test_wejscie_odrzuca_nieznana_wartosc() -> None:
    wynik = z_tekstow(REJESTR.operacja("rdzen.motyw_ustaw"), {"motyw": "ZIELONY"}, {})
    assert isinstance(wynik, tuple)
    assert wynik
    assert "ZIELONY" in wynik[0].komunikat


@pytest.mark.parametrize("klucz", ["rdzen.skroty_ustaw", "rdzen.motyw_ustaw"])
def test_na_serwerze_motyw_niedostepny_jak_skroty(klucz: str) -> None:
    op = REJESTR.operacja(klucz)
    with pytest.raises(Odmowa) as blad:
        _sprawdz_trybu(Tryb.SERWER, op)
    assert blad.value.kod == "strona.operacja_programu"
    _sprawdz_trybu(Tryb.LOKALNY, op)


@pytest.mark.parametrize("klucz", ["rdzen.skroty_ustaw", "rdzen.motyw_ustaw"])
def test_strona_prowadzi_motyw_jak_skroty(klucz: str) -> None:
    _sprawdz_obslugi(REJESTR.operacja(klucz))
