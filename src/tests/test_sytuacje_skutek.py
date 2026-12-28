"""Liczydła skutku kwoty i wspólnego rozliczenia na poziomie karty (`sl.policz`).

Kwoty oczekiwane liczone ręcznie w docstringach. Dochód z księgi, profil, okresy obrotowe i ewidencja CIT są
podstawiane atrapami, poza testem spółki cywilnej, który czyta prawdziwą księgę przez `dochod_roku`.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from eliczydlo.bledy import PodatkiError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie
from eliczydlo.podatki import karty_sytuacji as ks
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import os_podatkow
from eliczydlo.uslugi.sytuacje import wykrywacze as sy_wykrywacze
from eliczydlo.uslugi.sytuacje import wyliczenia as sl
from eliczydlo.uslugi.sytuacje.stan import Stan
from tests.conftest import oznacz_podmiot

DZIS = date(2026, 12, 23)
NIP_SPOLKI = "1132988888"
# Kwoty w zdaniach idą przez formatuj_kwote_z_odstepem: odstęp tysięcy to spacja niełamliwa.
NBSP = "\u00a0"


def _stan(forma_prawna: str) -> Stan:
    """Stan bez bazy, dla testów, w których dane czytają atrapy."""
    return Stan(SimpleNamespace(forma_prawna=forma_prawna), None, DZIS)


def _liczenie(rodzaj_liczenia: str, /, **parametry: str) -> ks.Liczenie:
    """Liczenie karty. Słowa kluczowe to parametry liczenia, w tym `rodzaj`, więc rodzaj idzie pozycyjnie."""
    return ks.Liczenie(
        nazwa="wynik",
        etykieta="Skutek",
        rodzaj=rodzaj_liczenia,
        parametry=tuple(parametry.items()),
        wzor="",
        dane="",
    )


def _policz(
    liczenie: ks.Liczenie,
    *,
    stan: Stan,
    kwota: Decimal | None,
    odpowiedzi: dict[str, str],
    okres: str = "2026-10",
) -> sl.Wynik:
    karta = replace(ks.karta("B01"), liczenia=(liczenie,))
    trafienie = sy_wykrywacze.Trafienie(
        karta="B01",
        klucz=f"JPK_V7M:{okres}",
        okres=okres,
        termin=None,
        kwota=kwota,
        pozycja_skrzynki=None,
    )
    return sl.policz(karta, stan, trafienie, odpowiedzi)["wynik"]


def _dochod_ksiegi(
    monkeypatch: pytest.MonkeyPatch, kwota: Decimal | None, miesiace: int = 12, powod: str | None = None
) -> None:
    def dochod_roku(cfg, conn, rok, *, dzisiaj):
        return os_podatkow.DochodRoku(kwota=kwota, zamkniete_miesiace=miesiace, powod=powod)

    monkeypatch.setattr(os_podatkow, "dochod_roku", dochod_roku)


def _forma_profilu(monkeypatch: pytest.MonkeyPatch, forma: str) -> None:
    monkeypatch.setattr(os_podatkow, "forma_roku", lambda conn, rok: forma)


def _okres_2026() -> SimpleNamespace:
    return SimpleNamespace(id=3, nazwa="2026", data_od=date(2026, 1, 1), data_do=date(2026, 12, 31))


def _okresy(monkeypatch: pytest.MonkeyPatch, *okresy: SimpleNamespace) -> None:
    monkeypatch.setattr(uslugi_ksiegi, "okresy", lambda conn: list(okresy))


def _ewidencja(
    monkeypatch: pytest.MonkeyPatch,
    *,
    dochod: Decimal,
    strata: Decimal = Decimal("0"),
    stawka: Decimal = Decimal("0.09"),
) -> list[int]:
    """Atrapa ewidencji CIT. Zwraca listę identyfikatorów okresów, o które pytała funkcja."""
    wywolania: list[int] = []

    def ewidencja_roczna(cfg, conn, *, okres_id):
        wywolania.append(okres_id)
        return SimpleNamespace(
            dochod=SimpleNamespace(dochod=dochod),
            odliczenie_straty=strata,
            stawka=stawka,
        )

    monkeypatch.setattr(uslugi_cit, "ewidencja_roczna", ewidencja_roczna)
    return wywolania


def test_udzial_dzieli_kwote_spolki_a_dochod_z_odpowiedzi_zostaje(monkeypatch: pytest.MonkeyPatch) -> None:
    """Spółka cywilna, liniowy 2026, udział wspólnika 0,5, koszt spółki 20 000 zł, dochód wspólnika 100 000 zł z odpowiedzi.

    Kwota wspólnika 20 000 · 0,5 = 10 000. Dochód z odpowiedzi nie jest dzielony, bo to dochód wspólnika, i księgi
    nie wolno czytać. Liniowy dla 100 000: składka 4,9 % = 4 900, poniżej minimum 5 190,48, więc 5 190,48;
    podstawa 100 000 − 5 190,48 = 94 809,52 → 94 810, PIT 18 013,90 → 18 014.
    Dla 90 000: składka też minimum; podstawa 84 809,52 → 84 810, PIT 16 113,90 → 16 114.
    Skutek 18 014 − 16 114 = 1 900 zł."""

    def bez_ksiegi(cfg, conn, rok, *, dzisiaj):
        raise AssertionError("dochód z odpowiedzi nie powinien czytać księgi")

    monkeypatch.setattr(os_podatkow, "dochod_roku", bez_ksiegi)
    wynik = _policz(
        _liczenie("skutek_kwoty", forma_z="forma", udzial_z="udzial", dochod_z="dochod", rodzaj="koszt"),
        stan=_stan("sp_cywilna"),
        kwota=Decimal("20000"),
        odpowiedzi={"forma": "liniowy", "udzial": "0,5", "dochod": "100000"},
    )
    assert wynik.kwota == Decimal("1900")
    assert "dochód podany przez Ciebie" in wynik.dopisek


def test_spolka_cywilna_dzieli_dochod_spolki_z_ksiegi_przez_udzial(ksiega_spolki, tmp_path) -> None:
    """Spółka cywilna, księga 2027, prawdziwe `dochod_roku` bez atrapy.

    W styczniu przychód netto 240 000 zł, zamknięty tylko styczeń. Dochód spółki do stycznia 240 000 zł,
    udział 0,5 daje dochód wspólnika 120 000 zł. Koszt spółki 20 000 zł, udział 0,5, kwota wspólnika 10 000 zł.
    Liniowy 2027: składka 4,9 % z 120 000 = 5 880, powyżej minimum 12 · 445,50 = 5 346 zł (1 marca 2027);
    podstawa 120 000 − 5 880 = 114 120, PIT 19 % = 21 682,80 → 21 683.
    Dla 110 000: składka 4,9 % = 5 390, podstawa 104 610, PIT 19 875,90 → 19 876.
    Skutek: PIT 21 683 − 19 876 = 1 807, składka 5 880 − 5 390 = 490, razem 2 297 zł."""
    kpir_model.zaksieguj_przychod(
        ksiega_spolki,
        rok=2027,
        miesiac="2027-01",
        data_zdarzenia=date(2027, 1, 15),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Kontrahent Testowy",
        opis="Usługa",
        kwota_netto=Decimal("240000.00"),
        nip_pracodawcow=[],
    )
    zamkniecie.zamknij_miesiac(ksiega_spolki, "2027-01")
    stan = Stan(_cfg_spolki(tmp_path), ksiega_spolki, date(2027, 2, 15))

    wynik = _policz(
        _liczenie("skutek_kwoty", forma_z="forma", udzial_z="udzial", rodzaj="koszt"),
        stan=stan,
        kwota=Decimal("20000"),
        okres="2027-02",
        odpowiedzi={"forma": "liniowy", "udzial": "0,5"},
    )
    assert wynik.kwota == Decimal("2297")
    assert f"240{NBSP}000,00 zł" in wynik.dopisek
    assert f"120{NBSP}000,00 zł" in wynik.dopisek
    assert "1 zamknięty miesiąc" in wynik.dopisek
    assert "to nie cały rok" in wynik.dopisek


def test_spolka_cywilna_bez_udzialu_mowi_o_wspolniku(monkeypatch: pytest.MonkeyPatch) -> None:
    """Bez odpowiedzi o formie i udziale wspólnika wynik nie ma kwoty, tylko zdanie o wspólniku."""
    _dochod_ksiegi(monkeypatch, Decimal("200000"))
    wynik = _policz(
        _liczenie("skutek_kwoty", forma_z="forma", udzial_z="udzial", rodzaj="koszt"),
        stan=_stan("sp_cywilna"),
        kwota=Decimal("20000"),
        odpowiedzi={},
    )
    assert wynik.kwota is None
    assert wynik.dopisek == "Skutek zależy od podatku każdego wspólnika."


def test_forma_z_profilu_liniowy_z_ksiegi_pokazuje_kwote_i_zastrzezenie(monkeypatch: pytest.MonkeyPatch) -> None:
    """JDG bez formy w karcie, profil na 1 grudnia: liniowy. Dochód z księgi 200 000 zł za 3 zamknięte miesiące.

    Koszt 20 000 zł: liniowy 200 000 i 180 000 daje podatek 36 138 − 32 524 = 3 614 i składkę 9 800 − 8 820 = 980.
    Razem 4 594. Dopisek nazywa rok i formę, mówi o szacunku, o 3 zamkniętych miesiącach i o tym, że to nie cały rok.
    Karta bez `dochod_z` nie prosi o dochód roczny.

    Ten sam dochód przy 12 zamkniętych miesiącach: zdania o części roku nie ma."""
    _forma_profilu(monkeypatch, "liniowy")
    _dochod_ksiegi(monkeypatch, Decimal("200000"), miesiace=3)
    wynik = _policz(_liczenie("skutek_kwoty", rodzaj="koszt"), stan=_stan("jdg"), kwota=Decimal("20000"), odpowiedzi={})
    assert wynik.kwota == Decimal("4594")
    assert "Szacunek za rok 2026 (podatek liniowy)" in wynik.dopisek
    assert f"200{NBSP}000,00 zł" in wynik.dopisek
    assert "3 zamknięte miesiące" in wynik.dopisek
    assert "to nie cały rok" in wynik.dopisek
    assert "wpisz dochód roczny" not in wynik.dopisek

    _dochod_ksiegi(monkeypatch, Decimal("200000"), miesiace=12)
    roczny = _policz(_liczenie("skutek_kwoty", rodzaj="koszt"), stan=_stan("jdg"), kwota=Decimal("20000"), odpowiedzi={})
    assert "12 zamkniętych miesięcy" in roczny.dopisek
    assert "to nie cały rok" not in roczny.dopisek


def test_odpowiedz_o_dochodzie_ma_pierwszenstwo_przed_ksiega(monkeypatch: pytest.MonkeyPatch) -> None:
    """Forma liniowy w karcie, dochód z odpowiedzi 100 000 zł, księga 200 000 zł. Liczy się odpowiedź.

    Koszt 20 000: dochód 100 000 daje PIT 18 014 (składka minimum 5 190,48); dochód 80 000 daje PIT 14 214
    (podstawa 80 000 − 5 190,48 = 74 809,52 → 74 810, PIT 14 213,90 → 14 214). Skutek 18 014 − 14 214 = 3 800 zł.
    Z księgi wyszłoby 3 614 + 980 = 4 594 zł."""
    _dochod_ksiegi(monkeypatch, Decimal("200000"))
    wynik = _policz(
        _liczenie("skutek_kwoty", forma="liniowy", dochod_z="dochod", rodzaj="koszt"),
        stan=_stan("jdg"),
        kwota=Decimal("20000"),
        odpowiedzi={"dochod": "100000"},
    )
    assert wynik.kwota == Decimal("3800")
    assert "dochód podany przez Ciebie" in wynik.dopisek
    assert "to nie cały rok" not in wynik.dopisek


def test_brak_zamknietych_miesiecy_to_odmowa_z_powodem(monkeypatch: pytest.MonkeyPatch) -> None:
    """Bez zamkniętego miesiąca księgi nie ma dochodu do liczenia: wynik nieznany z powodem z osi podatków.

    Forma liniowy z profilu na 1 grudnia (łatana, bo test nie ma bazy). Dochód z księgi to odmowa z powodem, nie zero."""
    _forma_profilu(monkeypatch, "liniowy")
    _dochod_ksiegi(monkeypatch, None, miesiace=0, powod="brak zamkniętych miesięcy księgi w tym roku")
    wynik = _policz(
        _liczenie("skutek_kwoty", forma="liniowy", rodzaj="koszt"),
        stan=_stan("jdg"),
        kwota=Decimal("20000"),
        odpowiedzi={},
    )
    assert wynik.kwota is None
    assert wynik.powod == "brak zamkniętych miesięcy księgi w tym roku"


def test_ryczalt_z_profilu_przychod_podnosi_podatek(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ryczałt z profilu, przychód 20 000 zł, stawka 12 %: podatek rośnie o 2 400 zł, więc skutek to −2 400 zł.

    Dopisek nazywa formę. Bez księgi, bo ryczałt jej nie czyta."""
    _forma_profilu(monkeypatch, "ryczalt")
    wynik = _policz(
        _liczenie("skutek_kwoty", rodzaj="przychod", stawka_z="stawka"),
        stan=_stan("jdg"),
        kwota=Decimal("20000"),
        odpowiedzi={"stawka": "0,12"},
    )
    assert wynik.kwota == Decimal("-2400")
    assert "Szacunek za rok 2026 (ryczałt)" in wynik.dopisek


def test_brak_profilu_to_odmowa_nie_forma_domyslna(monkeypatch: pytest.MonkeyPatch) -> None:
    """Profil nieustalony na 1 grudnia: program nie zgaduje formy, tylko mówi, co uzupełnić."""
    _forma_profilu(monkeypatch, os_podatkow.FORMA_NIEZNANA)
    wynik = _policz(
        _liczenie("skutek_kwoty", rodzaj="koszt"),
        stan=_stan("jdg"),
        kwota=Decimal("20000"),
        odpowiedzi={},
    )
    assert wynik.kwota is None
    assert "Uzupełnij profil podatkowy" in wynik.powod


def test_spolka_zoo_liczy_cit_z_podstawy_ewidencji(monkeypatch: pytest.MonkeyPatch) -> None:
    """Spółka z o.o., rok 2026, podstawa z ewidencji 100 000 zł, stawka 9 %, koszt 20 000 zł.

    Podatek 100 000 · 0,09 = 9 000; po kosztach 80 000 · 0,09 = 7 200. Skutek 1 800 zł, składki w CIT nie ma.
    Dopisek nazywa okres, podaje podstawę i mówi, że to stan zapisów, nie cały rok."""
    _okresy(monkeypatch, _okres_2026())
    wywolania = _ewidencja(monkeypatch, dochod=Decimal("100000"))
    wynik = _policz(_liczenie("skutek_kwoty", rodzaj="koszt"), stan=_stan("sp_zoo"), kwota=Decimal("20000"), odpowiedzi={})
    assert wynik.kwota == Decimal("1800")
    assert wywolania == [3]
    assert "Szacunek za rok 2026 (CIT)" in wynik.dopisek
    assert f"podstawa z zapisów w księdze okresu „2026” wynosi 100{NBSP}000,00 zł" in wynik.dopisek
    assert "stan zapisów, nie cały rok" in wynik.dopisek
    assert "składka" not in wynik.dopisek


def test_cit_odlicza_strate_przed_podatkiem(monkeypatch: pytest.MonkeyPatch) -> None:
    """Spółka z o.o., dochód 60 000 zł, strata z lat ubiegłych do odliczenia 50 000 zł: podstawa 10 000 zł.

    Koszt 20 000: podstawa −10 000 obcięta do zera. Skutek 10 000 · 0,09 = 900 zł."""
    _okresy(monkeypatch, _okres_2026())
    _ewidencja(monkeypatch, dochod=Decimal("60000"), strata=Decimal("50000"))
    wynik = _policz(_liczenie("skutek_kwoty", rodzaj="koszt"), stan=_stan("sp_zoo"), kwota=Decimal("20000"), odpowiedzi={})
    assert wynik.kwota == Decimal("900")
    assert f"wynosi 10{NBSP}000,00 zł" in wynik.dopisek


def test_cit_przy_stracie_przychod_nie_daje_podatku_ponad_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    """Spółka z o.o. ze stratą roku 50 000 zł (dochód −50 000, nic do odliczenia), przychód 20 000 zł, stawka 9 %.

    Dochód po przychodzie −30 000, podstawa 0, podatek 0 zł, więc skutek 0 zł. Przychód dodaje się do straty przed
    obcięciem do zera, a nie do zera."""
    _okresy(monkeypatch, _okres_2026())
    _ewidencja(monkeypatch, dochod=Decimal("-50000"))
    wynik = _policz(
        _liczenie("skutek_kwoty", rodzaj="przychod"),
        stan=_stan("sp_zoo"),
        kwota=Decimal("20000"),
        odpowiedzi={},
    )
    assert wynik.kwota == Decimal("0")


def test_cit_dochod_z_ma_pierwszenstwo_przed_ewidencja(monkeypatch: pytest.MonkeyPatch) -> None:
    """Spółka z o.o. w trakcie roku: ewidencja pokazuje podstawę 100 000 zł, człowiek wpisał dochód 15 000 zł.

    Liczy się odpowiedź: podstawa 15 000, koszt 20 000 → −5 000 → 0. Skutek 15 000 · 0,09 = 1 350 zł.
    Dopisek mówi, że dochód podał człowiek, a nie że to stan zapisów."""
    _okresy(monkeypatch, _okres_2026())
    _ewidencja(monkeypatch, dochod=Decimal("100000"))
    wynik = _policz(
        _liczenie("skutek_kwoty", rodzaj="koszt", dochod_z="dochod"),
        stan=_stan("sp_zoo"),
        kwota=Decimal("20000"),
        odpowiedzi={"dochod": "15000"},
    )
    assert wynik.kwota == Decimal("1350")
    assert "dochód podany przez Ciebie" in wynik.dopisek
    assert "stan zapisów" not in wynik.dopisek


def test_cit_okres_obrotowy_z_miesiaca_sprawy_przy_roku_innym_niz_kalendarzowy(monkeypatch: pytest.MonkeyPatch) -> None:
    """Spółka z o.o. z rokiem obrotowym 1.04–31.03. W kalendarzowym 2027 kończy się jeden okres, a zaczyna drugi.

    Sprawa z miesiącem 2027-02 wpada w okres 2026/2027 (id 1). Sprawa z samym rokiem 2027 bierze okres, który
    kończy się w 2027 roku, czyli też id 1. Podstawa 100 000 zł, koszt 20 000 zł: skutek 1 800 zł.
    Okres wybiera się po miesiącu sprawy, a nie po roku kalendarzowym, bo rok obrotowy może się nie pokrywać z kalendarzowym."""
    _okresy(
        monkeypatch,
        SimpleNamespace(id=1, nazwa="2026/2027", data_od=date(2026, 4, 1), data_do=date(2027, 3, 31)),
        SimpleNamespace(id=2, nazwa="2027/2028", data_od=date(2027, 4, 1), data_do=date(2028, 3, 31)),
    )
    wywolania = _ewidencja(monkeypatch, dochod=Decimal("100000"))
    z_miesiacem = _policz(
        _liczenie("skutek_kwoty", rodzaj="koszt"),
        stan=_stan("sp_zoo"),
        kwota=Decimal("20000"),
        okres="2027-02",
        odpowiedzi={},
    )
    bez_miesiaca = _policz(
        _liczenie("skutek_kwoty", rodzaj="koszt"),
        stan=_stan("sp_zoo"),
        kwota=Decimal("20000"),
        okres="2027",
        odpowiedzi={},
    )
    assert z_miesiacem.kwota == Decimal("1800")
    assert bez_miesiaca.kwota == Decimal("1800")
    assert wywolania == [1, 1]
    assert "okresu „2026/2027”" in z_miesiacem.dopisek


def test_spolka_zoo_bez_okresu_obrotowego_to_odmowa(monkeypatch: pytest.MonkeyPatch) -> None:
    """Brak okresu obrotowego obejmującego miesiąc sprawy: nie ma ewidencji, więc nie ma skutku."""
    _okresy(monkeypatch)
    wynik = _policz(_liczenie("skutek_kwoty", rodzaj="koszt"), stan=_stan("sp_zoo"), kwota=Decimal("20000"), odpowiedzi={})
    assert wynik.kwota is None
    assert wynik.powod.startswith("Nie wiadomo, który okres obrotowy obejmuje rok 2026")


def test_odmowa_stawki_cit_z_ewidencji_zostaje_powodem(monkeypatch: pytest.MonkeyPatch) -> None:
    """Gdy ewidencja CIT odmawia stawki, skutek nie dostaje domyślnej stawki 9 %: wynik nieznany z tekstem odmowy."""
    _okresy(monkeypatch, _okres_2026())

    def bez_stawki(cfg, conn, *, okres_id):
        raise PodatkiError("Brak stawki CIT na ten dzień.", kod="podatki.brak_stawki")

    monkeypatch.setattr(uslugi_cit, "ewidencja_roczna", bez_stawki)
    wynik = _policz(_liczenie("skutek_kwoty", rodzaj="koszt"), stan=_stan("sp_zoo"), kwota=Decimal("20000"), odpowiedzi={})
    assert wynik.kwota is None
    assert wynik.powod == "Brak stawki CIT na ten dzień."


def test_wspolne_rozliczenie_na_liniowym_jest_odmowa(monkeypatch: pytest.MonkeyPatch) -> None:
    """Forma liniowy: wspólne rozliczenie z małżonkiem nie daje tu oszczędności, więc program odmawia z powodem."""
    _forma_profilu(monkeypatch, "liniowy")
    wynik = _policz(
        _liczenie("wspolne_rozliczenie", dochod_z="dochod", dochod_malzonka_z="malzonek"),
        stan=_stan("jdg"),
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
        stan=_stan("jdg"),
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
        stan=_stan("jdg"),
        kwota=None,
        odpowiedzi={"dochod": "180000", "malzonek": "0"},
    )
    assert wynik.kwota == Decimal("15600")
    assert "Szacunek za rok 2026" in wynik.dopisek


def test_karta_z_dwiema_tabelami_jest_bledem() -> None:
    """Dwa liczenia porównania form w jednej karcie: walidacja zgłasza jedną tabelę na kartę, nie dwie."""
    tabela = _liczenie("porownanie_form")
    karta = replace(
        ks.karta("B01"),
        liczenia=(replace(tabela, nazwa="pierwsza"), replace(tabela, nazwa="druga")),
    )
    bledy = ks.bledy_karty(karta, fakty=ks.FAKTY_PROGRAMU, rodzaje_liczen=ks.RODZAJE_LICZEN)
    assert "B01: karta ma dwie tabele" in bledy


def _cfg_spolki(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": NIP_SPOLKI, "nazwa": "Spółka Testowa", "forma_prawna": "sp_cywilna"},
            "dzialalnosc": {"data_rozpoczecia": date(2027, 1, 1)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
        },
    )


@pytest.fixture
def ksiega_spolki(tmp_path):
    polaczenie = db.polacz(tmp_path / "spolka.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie, nip=NIP_SPOLKI, nazwa="Spółka Testowa")
    kpir_model.zapisz_remanent_poczatkowy(polaczenie, rok=2027, data_spisu=date(2027, 1, 1), wartosc=Decimal("0"))
    yield polaczenie
    polaczenie.close()
