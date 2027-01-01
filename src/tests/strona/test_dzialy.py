"""Działy menu: miejsce pozycji w dziale, adres działu, zwinięte Rozliczenie i grupy bez miejsca.

Dane są fikcyjne. Przykłady z opisu kroku są na atrapach operacji, a test pełnego rejestru sprawdza
zestawy z `DOPUSZCZALNE` na prawdziwych deklaracjach programu.
"""

from __future__ import annotations

import types
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.operacje.deklaracja import KolumnaWyniku, Menu, Operacja, Skutek, WynikLista
from eliczydlo.operacje.rejestr import REJESTR, Rejestr
from eliczydlo.silnik.firma import DOPUSZCZALNE, Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.wybor import Dostepnosc, Stan
from eliczydlo.strona.dzialy import GRUPY, Dzial, dzial_adresu, nieznane_grupy, pozycje
from eliczydlo.strona.ekrany import EKRANY, Ekran, WidokEkranu
from eliczydlo.strona.menu import menu
from eliczydlo.strona.widok import GrupaMenu
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

DZIEN = date(2026, 12, 31)
MIESIAC = Okres.miesiac(2026, 12)

# Ksiega z grupy Księga (tytuł sekcji na Więcej) i adres, który ta księga ma prowadzić
OCZEKIWANA_KSIEGA: dict[Ksiega, str] = {
    Ksiega.KPIR: "/op/kpir/ksiega",
    Ksiega.EWIDENCJA_RYCZALTU: "/op/ryczalt/ewidencja",
    Ksiega.KSIEGI_RACHUNKOWE: "/op/ksiegi/okresy",
}


@dataclass(frozen=True, slots=True)
class Pusto:
    pass


@dataclass(frozen=True, slots=True)
class Wiersz:
    id: int
    napis: str


@dataclass(frozen=True, slots=True)
class Wynik:
    wiersze: tuple[Wiersz, ...]
    uwagi: tuple[str, ...]


def _wykonaj(k: Kontekst, d: object) -> Wynik:
    return Wynik(wiersze=(), uwagi=())


def _op(
    klucz: str,
    *,
    pozycja: Menu | None = None,
    dostepnosc: Callable[[Kontekst, date], Dostepnosc] | None = None,
    dodaj: str = "",
) -> Operacja[Pusto, Wynik, Wiersz, Wynik]:
    return Operacja(
        klucz=klucz,
        nazwa=klucz,
        opis="Atrapa do testu działów.",
        skutek=Skutek.ODCZYT,
        polecenie=Pusto,
        wykonaj=_wykonaj,
        pola=(),
        wynik=WynikLista(kolumny=(KolumnaWyniku("napis", "Napis"),), pusto="Pusto.", dodaj=dodaj),
        menu=pozycja,
        dostepnosc=dostepnosc,
        dzien=lambda _p: DZIEN,
    )


def _rejestr(*operacje: Operacja[Pusto, Wynik, Wiersz, Wynik]) -> Rejestr:
    modul = types.ModuleType("dzialy_probny")
    modul.OPERACJE = operacje
    return Rejestr(moduly=(modul,))


def _widok(k: Kontekst, s: object) -> WidokEkranu:
    return WidokEkranu(szablon="ekran.html", dane=None)


def _ekran(adres: str, operacje: tuple[str, ...], pozycja: Menu, nazwa: str) -> Ekran:
    return Ekran(adres=adres, nazwa=nazwa, operacje=operacje, widok=_widok, menu=pozycja)


def _nie_dotyczy() -> OpisOdmowy:
    return OpisOdmowy(
        kod="test.nie_dotyczy",
        komunikat="Ta forma firmy tego nie prowadzi.",
        co_dalej="Nic nie trzeba robić.",
        pole=None,
        przepisy=(),
    )


def _licz_gdy(warunek: Callable[[Kontekst], bool]) -> Callable[[Kontekst, date], Dostepnosc]:
    def dostepnosc(k: Kontekst, dzien: date) -> Dostepnosc:
        if warunek(k):
            return Dostepnosc(Stan.LICZY, None)
        return Dostepnosc(Stan.NIE_DOTYCZY, _nie_dotyczy())

    return dostepnosc


def _ksiega_jest(ksiega: Ksiega) -> Callable[[Kontekst, date], Dostepnosc]:
    return _licz_gdy(lambda k: k.firma.na_dzien(DZIEN).ksiega is ksiega)


def _forma_jest(forma: Forma) -> Callable[[Kontekst, date], Dostepnosc]:
    return _licz_gdy(lambda k: k.firma.na_dzien(DZIEN).forma is forma)


def _odmowa(k: Kontekst, dzien: date) -> Dostepnosc:
    raise Odmowa(kod="test.odmowa", komunikat="Program nie liczy tej umowy.", co_dalej="Zmień umowę.")


def _z_cechy(k: Kontekst, cechy: Cechy) -> Kontekst:
    firma = Firma(
        id="firma-menu",
        nazwa="Firma do menu",
        okresy=(OkresCech(okno=Okno(od=date(2020, 1, 1), do=None), cechy=cechy),),
    )
    return replace(k, firma=firma)


def _spis(grupy: tuple[GrupaMenu, ...]) -> list[tuple[str, list[str]]]:
    return [(grupa.nazwa, [pozycja.etykieta for pozycja in grupa.pozycje]) for grupa in grupy]


def _etykiety(grupy: tuple[GrupaMenu, ...]) -> list[str]:
    return [pozycja.etykieta for grupa in grupy for pozycja in grupa.pozycje]


def _ksiegi_rejestr() -> Rejestr:
    return _rejestr(
        _op("kpir.ksiega", pozycja=Menu("Księga", 10), dostepnosc=_ksiega_jest(Ksiega.KPIR)),
        _op("ryczalt.ewidencja", pozycja=Menu("Ryczałt", 10), dostepnosc=_ksiega_jest(Ksiega.EWIDENCJA_RYCZALTU)),
        _op("ksiegi.okresy", pozycja=Menu("Księgi", 10), dostepnosc=_ksiega_jest(Ksiega.KSIEGI_RACHUNKOWE)),
    )


def _licz_ksiegi(k: Kontekst, rejestr: Rejestr) -> list[str]:
    # Tylko Księga na stronie Więcej, bo wpisy działów tu nie wchodzą
    return [
        p.adres
        for p in pozycje(k, DZIEN, rejestr, ())
        if p.dzial is None and GRUPY[p.grupa].tytul == "Księga" and p.stan is Stan.LICZY
    ]


@pytest.fixture
def kontekst(tmp_path: Path) -> Kontekst:
    return kontekst_testowy(baza_testowa(tmp_path / "baza.sqlite"))


def test_grupa_bez_miejsca_jest_wskazana() -> None:
    rejestr = _rejestr(_op("bank.stan", pozycja=Menu("Magazyn", 1)))
    assert nieznane_grupy(rejestr, ()) == ("Magazyn",)


def test_pelny_rejestr_nie_ma_grupy_bez_miejsca() -> None:
    assert nieznane_grupy(REJESTR, EKRANY) == ()


def test_przyklad_1_1_jdg_na_kpir_ksiega_prowadzi_do_kpir(kontekst: Kontekst) -> None:
    k = _z_cechy(kontekst, Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY))
    assert _licz_ksiegi(k, _ksiegi_rejestr()) == ["/op/kpir/ksiega"]


def test_przyklad_1_2_ryczalt_prowadzi_do_ewidencji(kontekst: Kontekst) -> None:
    k = _z_cechy(kontekst, Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.ZWOLNIONY))
    assert _licz_ksiegi(k, _ksiegi_rejestr()) == ["/op/ryczalt/ewidencja"]


def test_przyklad_1_3_spolka_zoo_prowadzi_do_ksiag_okresow(kontekst: Kontekst) -> None:
    rejestr = _rejestr(
        *_ksiegi_rejestr().wszystkie(),
        _op("pit.liniowy", pozycja=Menu("PIT", 10), dostepnosc=_forma_jest(Forma.JDG)),
    )
    k = _z_cechy(kontekst, Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY))
    assert _licz_ksiegi(k, rejestr) == ["/op/ksiegi/okresy"]
    # Operacje PIT z NIE_DOTYCZY nie występują w menu spółki z o.o.
    assert not [p for p in pozycje(k, DZIEN, rejestr, ()) if p.grupa == "PIT"]


def test_przyklad_1_4_spolka_cywilna_ma_wspolnikow_w_firmie(kontekst: Kontekst) -> None:
    rejestr = _rejestr(
        *_ksiegi_rejestr().wszystkie(),
        _op("rdzen.wspolnicy", pozycja=Menu("Firma", 20), dostepnosc=_forma_jest(Forma.SPOLKA_CYWILNA)),
    )
    k = _z_cechy(kontekst, Cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY))
    assert _licz_ksiegi(k, rejestr) == ["/op/kpir/ksiega"]
    firma = [p for p in pozycje(k, DZIEN, rejestr, ()) if p.dzial is None and p.grupa == "Firma"]
    assert [p.adres for p in firma] == ["/op/rdzen/wspolnicy"]


def test_przyklad_1_5_dzial_bez_pozycji_znika_z_menu(kontekst: Kontekst) -> None:
    rejestr = _rejestr(
        _op("faktury.sprzedaz", pozycja=Menu("Sprzedaż", 20), dostepnosc=_licz_gdy(lambda k: False)),
        _op("faktury.zakup", pozycja=Menu("Zakupy", 10), dostepnosc=_licz_gdy(lambda k: True)),
    )
    grupy = menu(kontekst, MIESIAC, "/", rejestr, ())
    assert _etykiety(grupy) == ["Zakupy"]


def test_przyklad_1_6_nieobslugiwana_jedyna_pozycja_zostaje_z_powodem(kontekst: Kontekst) -> None:
    rejestr = _rejestr(_op("faktury.zakup", pozycja=Menu("Zakupy", 10), dostepnosc=_odmowa))
    grupy = menu(kontekst, MIESIAC, "/", rejestr, ())
    assert _etykiety(grupy) == ["Zakupy"]
    assert grupy[0].pozycje[0].powod == "Program nie liczy tej umowy."


def test_przyklad_1_7_podatki_przed_vat_i_jpk(kontekst: Kontekst) -> None:
    rejestr = _rejestr(
        _op("pit.podatki", pozycja=Menu("Podatki", 10), dostepnosc=_licz_gdy(lambda k: True)),
        _op("vat.vat_jpk", pozycja=Menu("VAT i JPK", 10), dostepnosc=_licz_gdy(lambda k: True)),
    )
    grupy = menu(kontekst, MIESIAC, "/op/pit/podatki", rejestr, ())
    assert _spis(grupy)[1] == ("Rozliczenie", ["pit.podatki", "vat.vat_jpk"])


def test_przyklad_1_8_operacja_bez_menu_zaznacza_rozliczenie(kontekst: Kontekst) -> None:
    rejestr = _rejestr(
        _op("bank.rachunki", pozycja=Menu("Bank", 1), dodaj="bank.rachunek_dodaj"),
        _op("bank.rachunek_dodaj"),
    )
    adres = "/op/bank/rachunek_dodaj"
    assert dzial_adresu(adres, rejestr, ()) is Dzial.ROZLICZENIE
    grupy = menu(kontekst, MIESIAC, adres, rejestr, ())
    dzialy = [pozycja for pozycja in grupy[0].pozycje if pozycja.etykieta == Dzial.ROZLICZENIE.value]
    assert [pozycja.aktywna for pozycja in dzialy] == [True]


def test_przyklad_1_13_rozliczenie_prowadzi_do_rozliczenia(kontekst: Kontekst) -> None:
    ekran = _ekran("/rozliczenie", ("rdzen.propozycja",), Menu("Miesiąc", 1), "Rozliczenie miesiąca")
    rejestr = _rejestr(
        _op("rdzen.propozycja"),
        _op("rdzen.terminy", pozycja=Menu("Podatki", 1), dostepnosc=_licz_gdy(lambda k: True)),
        _op("doradca.platnosci", pozycja=Menu("Podatki", 3), dostepnosc=_licz_gdy(lambda k: True)),
    )
    grupy = menu(kontekst, MIESIAC, "/rozliczenie", rejestr, (ekran,))
    rozliczenie = [p for p in grupy[0].pozycje if p.etykieta == Dzial.ROZLICZENIE.value]
    assert [p.adres for p in rozliczenie] == ["/rozliczenie?miesiac=2026-12"]
    assert _spis(grupy)[1] == ("Rozliczenie", ["Rozliczenie miesiąca", "rdzen.terminy", "doradca.platnosci"])


def test_przyklad_1_14_ekran_bierze_stan_z_pierwszej_operacji(kontekst: Kontekst) -> None:
    rejestr = _rejestr(
        _op("faktury.zakup_a", dostepnosc=_licz_gdy(lambda k: False)),
        _op("faktury.zakup_b", dostepnosc=_licz_gdy(lambda k: True)),
    )
    ekran = _ekran("/zakupy/nowy", ("faktury.zakup_a", "faktury.zakup_b"), Menu("Zakupy", 20), "Nowy zakup")
    assert menu(kontekst, MIESIAC, "/", rejestr, (ekran,)) == ()


def test_przyklad_1_16_widoczne_false_chowa_tylko_pozycje(kontekst: Kontekst) -> None:
    rejestr = _rejestr(
        _op("bank.ukryte", pozycja=Menu("Bank", 1, widoczne=lambda k: False)),
        _op("bank.widoczne", pozycja=Menu("Bank", 2, widoczne=None)),
    )
    assert {p.nazwa for p in pozycje(kontekst, DZIEN, rejestr, ())} == {"bank.widoczne"}
    assert _etykiety(menu(kontekst, MIESIAC, "/", rejestr, ())) == ["Rozliczenie"]


def test_dzial_adresu_spoza_menu_zwraca_none() -> None:
    assert dzial_adresu("/firmy", _rejestr(), ()) is None


def test_pelny_rejestr_ma_kazdy_dzial_i_wiecej_dla_kazdego_zestawu(kontekst: Kontekst) -> None:
    for cechy in DOPUSZCZALNE:
        p = pozycje(_z_cechy(kontekst, cechy), DZIEN, REJESTR, EKRANY)
        dzialy = {pozycja.dzial for pozycja in p}
        assert set(Dzial) <= dzialy, cechy
        assert None in dzialy, cechy


def test_pelny_rejestr_ksiega_prowadzi_do_wlasciwej_ksiegi(kontekst: Kontekst) -> None:
    for cechy in DOPUSZCZALNE:
        p = pozycje(_z_cechy(kontekst, cechy), DZIEN, REJESTR, EKRANY)
        ksiegi = [pozycja for pozycja in p if pozycja.dzial is None and GRUPY[pozycja.grupa].tytul == "Księga"]
        liczace = [pozycja for pozycja in ksiegi if pozycja.stan is Stan.LICZY]
        najmniejsza = min(liczace, key=lambda pozycja: pozycja.kolejnosc)
        assert najmniejsza.adres == OCZEKIWANA_KSIEGA[cechy.ksiega], cechy


def test_pelny_rejestr_rozliczenie_prowadzi_do_rozliczenia(kontekst: Kontekst) -> None:
    for cechy in DOPUSZCZALNE:
        grupy = menu(_z_cechy(kontekst, cechy), MIESIAC, "/", REJESTR, EKRANY)
        rozliczenie = [p for p in grupy[0].pozycje if p.etykieta == Dzial.ROZLICZENIE.value]
        assert len(rozliczenie) == 1, cechy
        assert rozliczenie[0].adres.startswith("/rozliczenie?"), cechy
