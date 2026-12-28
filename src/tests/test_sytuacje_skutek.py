"""Liczydła skutku kwoty i wspólnego rozliczenia na poziomie karty (`sl.policz`).

Kwoty oczekiwane liczone ręcznie w docstringach. Dochód z księgi, forma profilu, okresy i ewidencja CIT są podstawiane
w teście, żeby wynik zależał tylko od reguł liczenia, a nie od danych bazy.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from eliczydlo.bledy import PodatkiError
from eliczydlo.podatki import karty_sytuacji as ks
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import os_podatkow
from eliczydlo.uslugi.sytuacje import wyliczenia as sl
from eliczydlo.uslugi.sytuacje import wykrywacze as sy_wykrywacze
from eliczydlo.uslugi.sytuacje.stan import Stan

DZIS = date(2026, 12, 23)


def _stan(forma_prawna: str) -> Stan:
    return Stan(SimpleNamespace(forma_prawna=forma_prawna), None, DZIS)


def _liczenie(rodzaj: str, **parametry: str) -> ks.Liczenie:
    return ks.Liczenie(
        nazwa="wynik",
        etykieta="Skutek",
        rodzaj=rodzaj,
        parametry=tuple(parametry.items()),
        wzor="",
        dane="",
    )


def _policz(liczenie: ks.Liczenie, *, forma_prawna: str, kwota: Decimal | None, odpowiedzi: dict[str, str]) -> sl.Wynik:
    karta = replace(ks.karta("B01"), liczenia=(liczenie,))
    trafienie = sy_wykrywacze.Trafienie(
        karta="B01",
        klucz="JPK_V7M:2026-10",
        okres="2026-10",
        termin=None,
        kwota=kwota,
        pozycja_skrzynki=None,
    )
    return sl.policz(karta, _stan(forma_prawna), trafienie, odpowiedzi)["wynik"]


def _dochod_ksiegi(monkeypatch: pytest.MonkeyPatch, kwota: Decimal | None, miesiace: int = 12, powod: str | None = None) -> None:
    def dochod_roku(cfg, conn, rok, *, dzisiaj):
        return os_podatkow.DochodRoku(kwota=kwota, zamkniete_miesiace=miesiace, powod=powod)

    monkeypatch.setattr(os_podatkow, "dochod_roku", dochod_roku)


def _forma_profilu(monkeypatch: pytest.MonkeyPatch, forma: str) -> None:
    monkeypatch.setattr(os_podatkow, "forma_roku", lambda conn, rok: forma)


def test_udzial_dzieli_kwote_spolki_a_dochod_z_odpowiedzi_zostaje(monkeypatch: pytest.MonkeyPatch) -> None:
    """Spółka cywilna, liniowy 2026, udział wspólnika 0,5, koszt spółki 20 000 zł, dochód wspólnika 100 000 zł z odpowiedzi.

    Kwota wspólnika 20 000 · 0,5 = 10 000. Dochód z odpowiedzi nie jest dzielony, bo to dochód wspólnika.
    Liniowy dla 100 000: składka 4,9 % poniżej minimum 5 190,48 zł, więc składka to minimum; podstawa 94 810 · 0,19 = 18 014.
    Liniowy dla 90 000: składka też minimum; podstawa 84 810 · 0,19 = 16 114. Skutek 18 014 − 16 114 = 1 900 zł.
    Księgi nie wolno czytać: tu dochód przychodzi z odpowiedzi."""

    def bez_ksiegi(cfg, conn, rok, *, dzisiaj):
        raise AssertionError("dochód z odpowiedzi nie powinien czytać księgi")

    monkeypatch.setattr(os_podatkow, "dochod_roku", bez_ksiegi)
    wynik = _policz(
        _liczenie("skutek_kwoty", forma_z="forma", udzial_z="udzial", dochod_z="dochod", rodzaj="koszt"),
        forma_prawna="sp_cywilna",
        kwota=Decimal("20000"),
        odpowiedzi={"forma": "liniowy", "udzial": "0,5", "dochod": "100000"},
    )
    assert wynik.kwota == Decimal("1900")


def test_udzial_dzieli_dochod_ksiegi_i_kwote_spolki(monkeypatch: pytest.MonkeyPatch) -> None:
    """Spółka cywilna, liniowy 2026, udział 0,5, koszt spółki 20 000 zł, dochód spółki z księgi 200 000 zł.

    Dochód wspólnika 200 000 · 0,5 = 100 000, kwota wspólnika 10 000. Skutek jak w poprzednim teście: 1 900 zł.
    Gdyby kwoty spółki nie dzielić, wyszłoby 3 800 zł (dochód 100 000, kwota 20 000: 18 014 − 14 214).
    Dopisek mówi o dochodzie z księgi, o 12 zamkniętych miesiącach i że to nie cały rok."""
    _dochod_ksiegi(monkeypatch, Decimal("200000"))
    wynik = _policz(
        _liczenie("skutek_kwoty", forma_z="forma", udzial_z="udzial", rodzaj="koszt"),
        forma_prawna="sp_cywilna",
        kwota=Decimal("20000"),
        odpowiedzi={"forma": "liniowy", "udzial": "0,5"},
    )
    assert wynik.kwota == Decimal("1900")
    assert "12 zamkniętych miesięcy" in wynik.dopisek
    assert "to nie cały rok" in wynik.dopisek


def test_spolka_cywilna_bez_udzialu_mowi_o_wspolniku(monkeypatch: pytest.MonkeyPatch) -> None:
    """Bez odpowiedzi o formie i udziale wspólnika wynik nie ma kwoty, tylko zdanie o wspólniku."""
    _dochod_ksiegi(monkeypatch, Decimal("200000"))
    wynik = _policz(
        _liczenie("skutek_kwoty", forma_z="forma", udzial_z="udzial", rodzaj="koszt"),
        forma_prawna="sp_cywilna",
        kwota=Decimal("20000"),
        odpowiedzi={},
    )
    assert wynik.kwota is None
    assert wynik.dopisek == "Skutek zależy od podatku każdego wspólnika."


def test_forma_z_profilu_liniowy_z_ksiegi_pokazuje_kwote_i_zastrzezenie(monkeypatch: pytest.MonkeyPatch) -> None:
    """Jednoosobowa działalność bez formy w karcie, profil na 1 grudnia: liniowy. Dochód z księgi 200 000 zł za 12 miesięcy.

    Koszt 20 000 zł: liniowy 200 000 i 180 000 daje podatek 36 138 − 32 524 = 3 614 i składkę 9 800 − 8 820 = 980.
    Razem 4 594. Dopisek nazywa rok sprawy, mówi o szacunku i o tym, że dochód to nie cały rok."""
    _forma_profilu(monkeypatch, "liniowy")
    _dochod_ksiegi(monkeypatch, Decimal("200000"))
    wynik = _policz(
        _liczenie("skutek_kwoty", rodzaj="koszt"),
        forma_prawna="jdg",
        kwota=Decimal("20000"),
        odpowiedzi={},
    )
    assert wynik.kwota == Decimal("4594")
    assert "Szacunek za rok 2026" in wynik.dopisek
    assert "200 000,00 zł" in wynik.dopisek
    assert "to nie cały rok" in wynik.dopisek


def test_odpowiedz_o_dochodzie_ma_pierwszenstwo_przed_ksiega(monkeypatch: pytest.MonkeyPatch) -> None:
    """Forma liniowy w karcie, dochód z odpowiedzi 100 000 zł, księga 200 000 zł. Liczy się odpowiedź.

    Koszt 20 000: dochód 100 000 daje PIT 18 014, dochód 80 000 daje 14 214 (składka minimum 5 190,48 po obu stronach,
    podstawa 94 810 i 74 810). Skutek 3 800 zł. Z księgi wyszłoby 3 614 + 980 = 4 594 zł."""
    _dochod_ksiegi(monkeypatch, Decimal("200000"))
    wynik = _policz(
        _liczenie("skutek_kwoty", forma="liniowy", dochod_z="dochod", rodzaj="koszt"),
        forma_prawna="jdg",
        kwota=Decimal("20000"),
        odpowiedzi={"dochod": "100000"},
    )
    assert wynik.kwota == Decimal("3800")


def test_brak_zamknietych_miesiecy_to_odmowa_z_powodem(monkeypatch: pytest.MonkeyPatch) -> None:
    """Bez zamkniętego miesiąca księgi nie ma dochodu do liczenia: wynik nieznany z powodem z osi podatków."""
    _dochod_ksiegi(monkeypatch, None, miesiace=0, powod="brak zamkniętych miesięcy księgi w tym roku")
    wynik = _policz(
        _liczenie("skutek_kwoty", forma="liniowy", rodzaj="koszt"),
        forma_prawna="jdg",
        kwota=Decimal("20000"),
        odpowiedzi={},
    )
    assert wynik.kwota is None
    assert wynik.powod == "brak zamkniętych miesięcy księgi w tym roku"


def test_ryczalt_z_profilu_liczy_przychod_razy_stawka(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ryczałt z profilu, przychód 20 000 zł, stawka 12 %: 20 000 · 0,12 = 2 400 zł. Bez księgi, bo ryczałt jej nie czyta."""
    _forma_profilu(monkeypatch, "ryczalt")
    wynik = _policz(
        _liczenie("skutek_kwoty", rodzaj="przychod", stawka_z="stawka"),
        forma_prawna="jdg",
        kwota=Decimal("20000"),
        odpowiedzi={"stawka": "0,12"},
    )
    assert wynik.kwota == Decimal("2400")


def test_brak_profilu_to_odmowa_nie_forma_domyslna(monkeypatch: pytest.MonkeyPatch) -> None:
    """Profil nieustalony na 1 grudnia: program nie zgaduje formy, tylko mówi, co uzupełnić."""
    _forma_profilu(monkeypatch, os_podatkow.FORMA_NIEZNANA)
    wynik = _policz(
        _liczenie("skutek_kwoty", rodzaj="koszt"),
        forma_prawna="jdg",
        kwota=Decimal("20000"),
        odpowiedzi={},
    )
    assert wynik.kwota is None
    assert "Uzupełnij profil podatkowy" in wynik.powod


def test_spolka_zoo_liczy_cit_z_podstawy_ewidencji(monkeypatch: pytest.MonkeyPatch) -> None:
    """Spółka z o.o., rok 2026, podstawa z ewidencji 100 000 zł, stawka 9 %, koszt 20 000 zł.

    Podatek 100 000 · 0,09 = 9 000; po kosztach 80 000 · 0,09 = 7 200. Skutek 1 800 zł, składki nie ma w CIT."""
    monkeypatch.setattr(
        uslugi_ksiegi,
        "okresy",
        lambda conn: [SimpleNamespace(id=3, data_od=date(2026, 1, 1), data_do=date(2026, 12, 31))],
    )
    monkeypatch.setattr(
        uslugi_cit,
        "ewidencja_roczna",
        lambda cfg, conn, *, okres_id: SimpleNamespace(podstawa_opodatkowania=Decimal("100000"), stawka=Decimal("0.09")),
    )
    wynik = _policz(
        _liczenie("skutek_kwoty", rodzaj="koszt"),
        forma_prawna="sp_zoo",
        kwota=Decimal("20000"),
        odpowiedzi={},
    )
    assert wynik.kwota == Decimal("1800")
    assert "Szacunek za rok 2026" in wynik.dopisek


def test_spolka_zoo_bez_okresu_obrotowego_to_odmowa(monkeypatch: pytest.MonkeyPatch) -> None:
    """Brak okresu obrotowego obejmującego rok 2026: nie ma ewidencji, więc nie ma skutku."""
    monkeypatch.setattr(uslugi_ksiegi, "okresy", lambda conn: [])
    wynik = _policz(
        _liczenie("skutek_kwoty", rodzaj="koszt"),
        forma_prawna="sp_zoo",
        kwota=Decimal("20000"),
        odpowiedzi={},
    )
    assert wynik.kwota is None
    assert wynik.powod.startswith("Nie wiadomo, który okres obrotowy obejmuje rok 2026")


def test_odmowa_stawki_cit_z_ewidencji_zostaje_powodem(monkeypatch: pytest.MonkeyPatch) -> None:
    """Gdy ewidencja CIT odmawia stawki, skutek nie dostaje domyślnej stawki 9 %: wynik nieznany z tekstem odmowy."""
    monkeypatch.setattr(
        uslugi_ksiegi,
        "okresy",
        lambda conn: [SimpleNamespace(id=3, data_od=date(2026, 1, 1), data_do=date(2026, 12, 31))],
    )

    def bez_stawki(cfg, conn, *, okres_id):
        raise PodatkiError("Brak stawki CIT na ten dzień.", kod="podatki.brak_stawki")

    monkeypatch.setattr(uslugi_cit, "ewidencja_roczna", bez_stawki)
    wynik = _policz(
        _liczenie("skutek_kwoty", rodzaj="koszt"),
        forma_prawna="sp_zoo",
        kwota=Decimal("20000"),
        odpowiedzi={},
    )
    assert wynik.kwota is None
    assert wynik.powod == "Brak stawki CIT na ten dzień."


def test_wspolne_rozliczenie_na_liniowym_jest_odmowa(monkeypatch: pytest.MonkeyPatch) -> None:
    """Forma liniowy: wspólne rozliczenie z małżonkiem nie daje tu oszczędności, więc program odmawia z powodem."""
    _forma_profilu(monkeypatch, "liniowy")
    wynik = _policz(
        _liczenie("wspolne_rozliczenie", dochod_z="dochod", dochod_malzonka_z="malzonek"),
        forma_prawna="jdg",
        kwota=None,
        odpowiedzi={"dochod": "180000", "malzonek": "0"},
    )
    assert wynik.kwota is None
    assert "tylko skali podatkowej" in wynik.powod


def test_wspolne_rozliczenie_na_ryczalcie_jest_odmowa(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ryczałt: oszczędności ze wspólnego rozliczenia nie ma, więc program odmawia."""
    _forma_profilu(monkeypatch, "ryczalt")
    wynik = _policz(
        _liczenie("wspolne_rozliczenie", dochod_z="dochod", dochod_malzonka_z="malzonek"),
        forma_prawna="jdg",
        kwota=None,
        odpowiedzi={"dochod": "180000", "malzonek": "0"},
    )
    assert wynik.kwota is None
    assert "tylko skali podatkowej" in wynik.powod


def test_wspolne_rozliczenie_na_skali_liczy_z_dopiskiem_o_szacunku(monkeypatch: pytest.MonkeyPatch) -> None:
    """Skala 2026, dochód własny 180 000 zł z odpowiedzi, małżonek 0 zł: 30 000 − 2 · 7 200 = 15 600 zł.

    Rachunek jak w testach podatków. Dopisek nazywa rok sprawy i mówi o szacunku."""
    _forma_profilu(monkeypatch, "skala")
    wynik = _policz(
        _liczenie("wspolne_rozliczenie", dochod_z="dochod", dochod_malzonka_z="malzonek"),
        forma_prawna="jdg",
        kwota=None,
        odpowiedzi={"dochod": "180000", "malzonek": "0"},
    )
    assert wynik.kwota == Decimal("15600")
    assert "Szacunek za rok 2026" in wynik.dopisek


def test_karta_z_dwiema_tabelami_jest_bledem() -> None:
    """Dwa liczenia porównania form w jednej karcie: walidacja zgłasza jedną tabelę na kartę, nie dwie."""
    tabela = _liczenie("porownanie_form")
    pierwsza = replace(tabela, nazwa="pierwsza")
    druga = replace(tabela, nazwa="druga")
    karta = replace(ks.karta("B01"), liczenia=(pierwsza, druga))
    bledy = ks.bledy_karty(karta, fakty=ks.FAKTY_PROGRAMU, rodzaje_liczen=ks.RODZAJE_LICZEN)
    assert "B01: karta ma dwie tabele" in bledy
