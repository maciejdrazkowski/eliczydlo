"""Złe zapisy przepisów: każdy przypadek zatrzymuje wczytanie z komunikatem.

Błąd w pliku to błąd programu, więc wyjątek to `ValueError`, nie `Odmowa`. Zapisy są fikcyjne,
a podstawy wskazują akty z akty.toml, żeby w każdym przypadku błąd był jeden.
"""

import hashlib
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.przepisy import zbior
from eliczydlo.silnik.podstawa import Podstawa

_PODSTAWA = '{ eli = "DU/1991/350", jednostka = "art. 1" }'
_TRESC = "§ 1. Treść testowa."


def _fakt(
    *,
    od_rodzaj: str = "przepis",
    od_podstawa: bool = True,
    linie: str = "",
) -> str:
    podstawa = f"od_podstawa = {_PODSTAWA}\n" if od_podstawa else ""
    return f"""
[[fakt]]
klucz = "rdzen.stawka_testowa"
nazwa = "Stawka testowa"
jednostka = "ZL"
czytaj_na = "dzien_zdarzenia"
odnawiane = "nie"
gdzie_szukac = "rozporządzenie testowe"

[[fakt.wersja]]
od = 2026-01-01
od_rodzaj = "{od_rodzaj}"
{podstawa}{linie}wartosc = "100"
podstawy = [{_PODSTAWA}]
"""


def _tabela(wiersze: str, *, progi: bool = True) -> str:
    jednostka = 'jednostka_progu = "ZL"\n' if progi else ""
    return f"""
[[tabela]]
klucz = "rdzen.tabela_testowa"
nazwa = "Tabela testowa"
{jednostka}kolumny = {{ stawka = "ULAMEK" }}
czytaj_na = "dzien_zdarzenia"
odnawiane = "nie"
gdzie_szukac = "rozporządzenie testowe"

[[tabela.wersja]]
od = 2026-01-01
od_rodzaj = "przepis"
od_podstawa = {_PODSTAWA}
podstawy = [{_PODSTAWA}]
wiersze = [{wiersze}]
"""


_TERMIN = f"""
[[termin]]
klucz = "rdzen.termin_testowy"
nazwa = "Termin testowy"

[[termin.wersja]]
od = 2026-01-01
od_rodzaj = "przepis"
od_podstawa = {_PODSTAWA}
podstawy = [{_PODSTAWA}]
przesuniecie = "BRAK"
"""

_AKTY_DWA_RAZY = """stan_prawny = 2026-01-01

[[akt]]
eli = "DU/1991/350"

[[akt]]
eli = "DU/1991/350"
"""

_JEDNOSTKA = f"""
[[jednostka]]
jednostka = "art. 1"

[[jednostka.wersja]]
od = 2026-01-01
eli_tekstu = "DU/1991/350"
stan_prawny = 2026-01-01
sha256 = "{hashlib.sha256(_TRESC.encode("utf-8")).hexdigest()}"
tresc = "{_TRESC}"
"""

_ROW_A_DO = '{ kod = "a", nazwa = "a", do = "100", stawka = "0.1" }'
_ROW_B_DO = '{ kod = "b", nazwa = "b", do = "200", stawka = "0.2" }'
_ROW_A = '{ kod = "a", nazwa = "a", stawka = "0.1" }'
_ROW_B = '{ kod = "b", nazwa = "b", stawka = "0.2" }'

# Każdy przypadek: plik rdzen.toml, fragment komunikatu, akty.toml albo None, jednostki albo None.
_PRZYPADKI = (
    pytest.param(
        _fakt(linie='koniec = "uchylony"\n'),
        "wersja bez do nie może mieć koniec",
        None,
        None,
        id="koniec_bez_do",
    ),
    pytest.param(
        _fakt(linie='do = 2026-06-30\nkoniec = "zawieszony"\n'),
        "koniec ma nieznaną wartość",
        None,
        None,
        id="nieznana_wartosc_koniec",
    ),
    pytest.param(
        _fakt(od_rodzaj="znany_od", od_podstawa=False),
        "wymaga odczytano_z",
        None,
        None,
        id="znany_od_bez_odczytano_z",
    ),
    pytest.param(
        _fakt(od_rodzaj="wprowadzony", od_podstawa=False),
        "wymaga od_podstawa",
        None,
        None,
        id="wprowadzony_bez_od_podstawa",
    ),
    pytest.param(
        _fakt(od_rodzaj="przepis", od_podstawa=False),
        "wymaga od_podstawa",
        None,
        None,
        id="przepis_bez_od_podstawa",
    ),
    pytest.param(
        _fakt(od_rodzaj="znany_od", od_podstawa=False, linie='odczytano_z = "DU/2099/1"\n'),
        "nie jest eli_tekstu z akty.toml",
        None,
        None,
        id="odczytano_z_spoza_akty",
    ),
    pytest.param(
        _fakt() + _fakt(),
        "występuje dwa razy",
        None,
        None,
        id="klucz_dwa_razy",
    ),
    pytest.param(
        _fakt() + '\n[[foo]]\nklucz = "rdzen.x"\n',
        "nieznany rodzaj wpisu",
        None,
        None,
        id="nieznany_rodzaj_wpisu",
    ),
    pytest.param(
        _tabela(f"{_ROW_A_DO}, {_ROW_B_DO}"),
        "ostatni wiersz tabeli rdzen.tabela_testowa nie może mieć do",
        None,
        None,
        id="ostatni_wiersz_z_do",
    ),
    pytest.param(
        _tabela(f"{_ROW_A}, {_ROW_B}"),
        "wiersz a tabeli rdzen.tabela_testowa nie ma do, a nie jest ostatni",
        None,
        None,
        id="nieostatni_wiersz_bez_do",
    ),
    pytest.param(
        _tabela(f'{_ROW_A_DO}, {{ kod = "b", nazwa = "b", do_wlacznie = true, stawka = "0.2" }}'),
        "ma do_wlacznie bez do",
        None,
        None,
        id="do_wlacznie_bez_do",
    ),
    pytest.param(
        _tabela('{ kod = "a", nazwa = "a", stawka = "0.1", foo = "1" }'),
        "ma nieznane pola",
        None,
        None,
        id="nieznane_pole_wiersza",
    ),
    pytest.param(
        _tabela(""),
        "nie ma wierszy",
        None,
        None,
        id="tabela_bez_wierszy",
    ),
    pytest.param(
        _tabela('{ kod = "a", nazwa = "a", do = "100", stawka = "0.1" }', progi=False),
        "tabela kodów rdzen.tabela_testowa nie ma granic",
        None,
        None,
        id="tabela_kodow_z_do",
    ),
    pytest.param(
        _fakt(),
        "akt DU/1991/350 występuje w akty.toml dwa razy",
        _AKTY_DWA_RAZY,
        None,
        id="akt_dwa_razy",
    ),
    pytest.param(
        _fakt(),
        "jednostka art. 1 występuje dwa razy",
        None,
        _JEDNOSTKA + _JEDNOSTKA,
        id="jednostka_dwa_razy",
    ),
    pytest.param(
        _TERMIN + 'wzor = { typ = "dzien_miesiaca", miesiecy_po = 1, dzien = 20, x = 1 }\n',
        "nieznane pole x",
        None,
        None,
        id="nadmiarowe_pole_wzoru",
    ),
    pytest.param(
        _TERMIN + 'wzor = { typ = "data_roku", lat_po = 1, miesiac = 4, dzien = 31 }\n',
        "pole dzien wzoru",
        None,
        None,
        id="data_roku_dzien_spoza_miesiaca",
    ),
)


@pytest.mark.parametrize(("rdzen", "komunikat", "akty", "jednostki"), _PRZYPADKI)
def test_zly_zapis_nie_wczytuje_sie(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    rdzen: str,
    komunikat: str,
    akty: str | None,
    jednostki: str | None,
) -> None:
    katalog = tmp_path / "dane"
    katalog.mkdir()
    (katalog / "rdzen.toml").write_text(rdzen, encoding="utf-8")
    if akty is not None:
        plik_akty = tmp_path / "akty.toml"
        plik_akty.write_text(akty, encoding="utf-8")
        monkeypatch.setattr(zbior, "AKTY_PLIK", plik_akty)
    if jednostki is not None:
        (tmp_path / "jednostki").mkdir()
        (tmp_path / "jednostki" / "DU-1991-350.toml").write_text(jednostki, encoding="utf-8")
    # Jednostki czytają się dopiero przy brzmieniu, więc ten sam krok sprawdza i je.
    with pytest.raises(ValueError, match=komunikat):
        przepisy = zbior.wczytaj(katalog)
        przepisy.klucze()
        przepisy.brzmienie(Podstawa(eli="DU/1991/350", jednostka="art. 1"), date(2026, 6, 1))
