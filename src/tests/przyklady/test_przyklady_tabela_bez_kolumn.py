"""Fakt tabeli bez kolumn: `klucz` to nazwa tabeli, `wartosc` to kod wiersza, który ma być w tabeli na dzień przykładu.

Tabela `vat.wylaczenia_zwolnienia` nie ma kolumn (`kolumny = {}`), a 12 przykładów VAT czyta ją w ten sposób.
`obecny = false` zapisuje brak wiersza: tabela `rdzen.odpady_bez_ewidencji` nie ma kodu `17 03 02`, więc przykład
o tym odpadzie potwierdza, że nie ma zwolnienia. Wiersz, który jest w tabeli, odrzuca taki przykład.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.przepisy import zbior
from przyklady.format import BladPrzykladu, Przyklad, wczytaj
from przyklady.kontrola import _akty_wersji_faktow
from przyklady.uruchom import PrzepisySledzone, _porownaj_fakty, _porownaj_odczyty
from tests.przyklady.przyklad_tymczasowy import zapisz

_KLUCZ = "vat.wylaczenia_zwolnienia"
_KLUCZ_ODPADOW = "rdzen.odpady_bez_ewidencji"
_DZIEN_ODPADOW = date(2027, 3, 31)


def _z_faktem(tmp_path: Path, wartosc: str) -> Przyklad:
    tresc = f'[[fakt]]\nid = "wylaczenie"\nklucz = "{_KLUCZ}"\nwartosc = {wartosc}\npodstawy = [1]\n'
    # Dzień przykładu siedzi w nagłówku szablonu, więc zmienia się go na przykładzie, a nie w treści faktu.
    return replace(wczytaj(zapisz(tmp_path, (), tresc)), na_dzien=date(2027, 6, 30))


def _odpad(tmp_path: Path, kod: str, obecny: str | None, klucz: str = _KLUCZ_ODPADOW) -> Przyklad:
    linia_obecny = "" if obecny is None else f"obecny = {obecny}\n"
    tresc = (
        f'[[fakt]]\nid = "brak"\nklucz = "{klucz}"\nwartosc = "{kod}"\n{linia_obecny}podstawy = [1]\n'
    )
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


# Brak wiersza potwierdzony przez `obecny = false`.


def test_brak_wiersza_potwierdzony_przechodzi(tmp_path: Path) -> None:
    # Kod 17 03 02 nie jest w tabeli zwolnień na 31.03.2027, więc brak jest prawdą.
    p = _odpad(tmp_path, "17 03 02", "false")
    assert _porownaj_fakty(p, zbior.wczytaj()) == []


def test_brak_wiersza_dla_kodu_z_gwiazdka_przechodzi(tmp_path: Path) -> None:
    p = _odpad(tmp_path, "13 02 05*", "false")
    assert _porownaj_fakty(p, zbior.wczytaj()) == []


def test_wiersz_istniejacy_przy_obecny_false_jest_bledem(tmp_path: Path) -> None:
    # 17 01 01 jest w tabeli zwolnień, więc fakt „nie ma” jest fałszywy.
    p = _odpad(tmp_path, "17 01 01", "false")
    bledy = _porownaj_fakty(p, zbior.wczytaj())
    assert bledy and "wiersz 17 01 01 jest w tabeli na 2027-03-31, a fakt mówi, że go nie ma" in bledy[0]


def test_brak_wiersza_bez_obecny_jest_bledem_jak_dotad(tmp_path: Path) -> None:
    # Bez `obecny` wiersz ma być, więc brak kodu 17 03 02 to błąd.
    p = _odpad(tmp_path, "17 03 02", None)
    bledy = _porownaj_fakty(p, zbior.wczytaj())
    assert bledy and "wiersza 17 03 02 nie ma w tabeli na 2027-03-31" in bledy[0]


def test_wiersz_obecny_true_jawnie_jak_dotad(tmp_path: Path) -> None:
    p = _odpad(tmp_path, "17 01 01", "true")
    assert _porownaj_fakty(p, zbior.wczytaj()) == []


def test_brak_bez_tabeli_bez_kolumn_jest_bledem(tmp_path: Path) -> None:
    # Klucz spoza tabeli bez kolumn nie ma wierszy, więc `obecny = false` nie ma tu sensu.
    p = _odpad(tmp_path, "17 03 02", "false", klucz="pit.br_limit_podstawowy")
    bledy = _porownaj_fakty(p, zbior.wczytaj())
    assert bledy and "obecny = false dotyczy tylko tabeli bez kolumn" in bledy[0]


def test_brak_wiersza_potwierdza_odczyt_tabeli_przez_regule(tmp_path: Path) -> None:
    # Reguła czyta tabelę, więc bez faktu tabeli odczyt jest niezgodny z przykładem.
    przepisy = zbior.wczytaj()
    sledzone = PrzepisySledzone(przepisy)
    sledzone.tabela(_KLUCZ_ODPADOW, _DZIEN_ODPADOW)
    p = _odpad(tmp_path, "17 03 02", "false")
    assert _porownaj_odczyty(p, sledzone) == []
    bez_faktu = wczytaj(zapisz(tmp_path / "bez", (), ""))
    assert _porownaj_odczyty(bez_faktu, sledzone) != []


def test_brak_wiersza_daje_podstawy_tabeli(tmp_path: Path) -> None:
    # Podstawy faktu bierze się z wersji tabeli także bez wiersza, bo kod nie ma czego szukać.
    przepisy = zbior.wczytaj()
    p = _odpad(tmp_path, "17 03 02", "false")
    tabela = przepisy.tabela(_KLUCZ_ODPADOW, _DZIEN_ODPADOW)
    akty = _akty_wersji_faktow(p, przepisy)
    assert {pod.eli for pod in tabela.podstawy} <= akty


# Błędy kształtu faktu.


def test_obecny_inny_niz_bool_jest_bledem(tmp_path: Path) -> None:
    with pytest.raises(BladPrzykladu) as blad:
        _odpad(tmp_path, "17 03 02", '"nie"')
    assert blad.value.pole == "fakt.1.obecny"


def test_obecny_przy_komorce_jest_bledem(tmp_path: Path) -> None:
    with pytest.raises(BladPrzykladu) as blad:
        _odpad(tmp_path, "17 03 02", "false", klucz=f"{_KLUCZ_ODPADOW}/17 01 01/limit")
    assert blad.value.pole == "fakt.1.obecny"


def test_obecny_false_z_wartoscia_logiczna_jest_bledem(tmp_path: Path) -> None:
    # Wartość bez cudzysłowu to bool, a przy `obecny = false` wartością jest kod wiersza.
    tresc = '[[fakt]]\nid = "brak"\nklucz = "rdzen.odpady_bez_ewidencji"\nwartosc = true\nobecny = false\npodstawy = [1]\n'
    with pytest.raises(BladPrzykladu) as blad:
        wczytaj(zapisz(tmp_path, (), tresc))
    assert blad.value.pole == "fakt.1.wartosc"
