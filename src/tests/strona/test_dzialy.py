"""Działy na pasku, jedno miejsce każdej grupy menu, przykłady z opisu kroku i brak porównań formy w menu.

Dane są fikcyjne. Przykłady są na atrapach operacji, a testy pełnego rejestru sprawdzają zestawy z `DOPUSZCZALNE`
na prawdziwych deklaracjach programu.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import TYPE_CHECKING, cast

import pytest

from eliczydlo.operacje.deklaracja import KolumnaWyniku, Menu, Operacja, Skutek, WynikLista
from eliczydlo.operacje.rejestr import REJESTR, Rejestr
from eliczydlo.silnik.firma import DOPUSZCZALNE, Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.wybor import Dostepnosc, Stan
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.strona import dzialy, menu as menu_modul
from eliczydlo.strona.dzialy import DODATKOWE_WIECEJ, GRUPY, Dzial, Miejsce, dzial_adresu, nieznane_grupy, pozycje
from eliczydlo.strona.ekrany import EKRANY, Ekran, StanEkranu, WidokEkranu
from eliczydlo.strona.menu import Nawigacja, menu, sprawdz_ekrany
from eliczydlo.strona.widok import GrupaMenu

if TYPE_CHECKING:
    from collections.abc import Callable

    from eliczydlo.silnik.kontekst import Kontekst

MIESIAC = Okres.miesiac(2026, 12)
DZIEN = MIESIAC.do
DAWNE_GRUPY = (
    "Miesiąc",
    "Sprzedaż",
    "Zakupy",
    "Bank",
    "Rozrachunki",
    "Podatki",
    "PIT",
    "CIT",
    "Podatki spółki",
    "VAT i JPK",
    "ZUS",
    "Urząd",
    "Płace",
    "Środki trwałe",
    "Kontrahenci",
    "Księga",
    "Ryczałt",
    "Księgi",
    "Kontrola ksiąg",
    "Doradca",
    "Ustawienia",
    "Firma",
)
NOWE_GRUPY = ("Dziś", "Rok i urzędy")

# Pierwsza pozycja sekcji Księga w paczce 1 i jej adres. Pozycję KPiR i ewidencji dodaje późniejszy krok.
OCZEKIWANA_KSIEGA_PACZKI_1: dict[Ksiega, str] = {
    Ksiega.KPIR: "/op/ksiegi/obowiazek_ksiag",
    Ksiega.EWIDENCJA_RYCZALTU: "/ryczalt/nowy",
    Ksiega.KSIEGI_RACHUNKOWE: "/op/ksiegi/okresy",
}
# Działy, które paczka 1 tworzy; Dziś, Sprzedaż i Zakupy dodaje krok z ich pozycjami
DZIALY_PACZKI_1 = {Dzial.ROZLICZENIE, Dzial.DORADCA}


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
    pozycja: Menu | None = None,
    *,
    dostepnosc: Callable[[Kontekst, date], Dostepnosc] | None = None,
    dodaj: str = "",
    ekran: str = "",
) -> Operacja[Pusto, Wynik, Wiersz, Wynik]:
    return Operacja(
        klucz=klucz,
        nazwa=klucz,
        opis="Atrapa do testu działów.",
        skutek=Skutek.ODCZYT,
        polecenie=Pusto,
        wykonaj=_wykonaj,
        pola=(),
        wynik=WynikLista(kolumny=(KolumnaWyniku("napis", "Napis"),), pusto="Pusto.", dodaj=dodaj, czynnosci=()),
        menu=pozycja,
        ekran=ekran,
        dostepnosc=dostepnosc,
        dzien=lambda _p: DZIEN,
    )


def _rejestr(*operacje: object) -> Rejestr:
    modul = ModuleType("dzialy_probny")
    modul.OPERACJE = operacje
    return Rejestr(moduly=(modul,))


def _kontekst(cechy: Cechy = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)) -> Kontekst:
    firma = Firma(id="1", nazwa="Firma Testowa", okresy=(OkresCech(Okno(date(2020, 1, 1), None), cechy),))
    zegar = Zegar(staly=datetime(2026, 12, 15, 12, 0, tzinfo=UTC))
    return cast(
        "Kontekst",
        SimpleNamespace(firma=firma, zegar=zegar, config=Path("brak-configu.toml"), conn=None),
    )


def _opis(komunikat: str) -> OpisOdmowy:
    return OpisOdmowy(kod="test.odmowa", komunikat=komunikat, co_dalej="Nic nie trzeba robić.", pole=None, przepisy=())


def _dostepnosc(stan: Stan, komunikat: str = "") -> Callable[[Kontekst, date], Dostepnosc]:
    odmowa = _opis(komunikat) if komunikat else None

    def dostepnosc(k: Kontekst, dzien: date) -> Dostepnosc:
        return Dostepnosc(stan, odmowa)

    return dostepnosc


def _licz_gdy(warunek: Callable[[Kontekst], bool]) -> Callable[[Kontekst, date], Dostepnosc]:
    def dostepnosc(k: Kontekst, dzien: date) -> Dostepnosc:
        if warunek(k):
            return Dostepnosc(Stan.LICZY, None)
        return Dostepnosc(Stan.NIE_DOTYCZY, _opis("Ta forma firmy tego nie prowadzi."))

    return dostepnosc


def _ksiega_jest(ksiega: Ksiega) -> Callable[[Kontekst, date], Dostepnosc]:
    return _licz_gdy(lambda k: k.firma.na_dzien(DZIEN).ksiega is ksiega)


def _forma_jest(forma: Forma) -> Callable[[Kontekst, date], Dostepnosc]:
    return _licz_gdy(lambda k: k.firma.na_dzien(DZIEN).forma is forma)


def _odmowa(k: Kontekst, dzien: date) -> Dostepnosc:
    raise Odmowa(kod="test.odmowa", komunikat="Program nie liczy tej umowy.", co_dalej="Zmień umowę.")


def _spis(grupy: tuple[GrupaMenu, ...]) -> list[tuple[str, list[str]]]:
    return [(grupa.nazwa, [pozycja.etykieta for pozycja in grupa.pozycje]) for grupa in grupy]


def _dzialy_na_pasku(nawigacja: Nawigacja) -> list[str]:
    return [pozycja.etykieta for pozycja in nawigacja.dzialy]


def _adresy_wiecej(nawigacja: Nawigacja, sekcja: str) -> list[str]:
    return [pozycja.adres for grupa in nawigacja.wiecej if grupa.nazwa == sekcja for pozycja in grupa.pozycje]


def _ksiegi_rejestr() -> Rejestr:
    return _rejestr(
        _op("kpir.ksiega", Menu("Księga", 10), dostepnosc=_ksiega_jest(Ksiega.KPIR)),
        _op("ryczalt.ewidencja", Menu("Ryczałt", 10), dostepnosc=_ksiega_jest(Ksiega.EWIDENCJA_RYCZALTU)),
        _op("ksiegi.okresy", Menu("Księgi", 10), dostepnosc=_ksiega_jest(Ksiega.KSIEGI_RACHUNKOWE)),
    )


def _ekran_z_menu(adres: str, operacje: tuple[str, ...], pozycja: Menu, nazwa: str = "Ekran") -> Ekran:
    def widok(k: Kontekst, s: StanEkranu) -> WidokEkranu:
        return WidokEkranu(szablon="ekran.html", dane=None)

    return Ekran(adres=adres, nazwa=nazwa, operacje=operacje, widok=widok, menu=pozycja)


# Miejsce grup


def test_dwadziescia_dwie_dawne_i_dwie_nowe_grupy_maja_jedno_miejsce() -> None:
    assert len(DAWNE_GRUPY) == 22
    assert len(set(DAWNE_GRUPY)) == 22
    assert set(GRUPY) == set(DAWNE_GRUPY) | set(NOWE_GRUPY)
    assert len(GRUPY) == 24
    assert all(isinstance(miejsce, Miejsce) for miejsce in GRUPY.values())


def test_miejsce_to_dzial_albo_wiecej_z_tytulem() -> None:
    for grupa, miejsce in GRUPY.items():
        assert miejsce.dzial is None or isinstance(miejsce.dzial, Dzial), grupa
        if miejsce.dzial is None:
            assert miejsce.tytul, f"Grupa {grupa} na stronie Więcej nie ma tytułu sekcji"


def test_bank_ma_drugie_wejscie_na_stronie_wiecej() -> None:
    assert DODATKOWE_WIECEJ["Bank"].dzial is None
    assert GRUPY["Bank"].dzial is Dzial.ROZLICZENIE


def test_grupa_bez_miejsca_jest_wskazana_w_kontroli_i_w_menu() -> None:
    rejestr = _rejestr(_op("bank.stan", Menu("Magazyn", 1)))
    assert nieznane_grupy(rejestr, ()) == ("Magazyn",)
    assert sprawdz_ekrany(rejestr, ()) == ("Grupa menu Magazyn nie ma miejsca w działach ani na stronie Więcej.",)
    with pytest.raises(ValueError, match="Magazyn"):
        menu(_kontekst(), MIESIAC, "/", rejestr, ())


def test_pelny_rejestr_nie_ma_grupy_bez_miejsca() -> None:
    assert nieznane_grupy(REJESTR, EKRANY) == ()


# Przykłady 1.1 do 1.16 z opisu kroku


def test_przyklad_1_1_jdg_na_kpir_ksiega_prowadzi_do_kpir() -> None:
    k = _kontekst(Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY))
    nawigacja = menu(k, MIESIAC, "/", _ksiegi_rejestr(), ())
    assert _adresy_wiecej(nawigacja, "Księga") == ["/op/kpir/ksiega?miesiac=2026-12"]


def test_przyklad_1_2_ryczalt_zwolniony_prowadzi_do_ewidencji() -> None:
    k = _kontekst(Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.ZWOLNIONY))
    nawigacja = menu(k, MIESIAC, "/", _ksiegi_rejestr(), ())
    assert _adresy_wiecej(nawigacja, "Księga") == ["/op/ryczalt/ewidencja?miesiac=2026-12"]


def test_przyklad_1_3_spolka_zoo_prowadzi_do_ksiag_okresow_a_pit_znika() -> None:
    rejestr = _rejestr(
        *_ksiegi_rejestr().wszystkie(),
        _op("pit.liniowy", Menu("PIT", 10), dostepnosc=_forma_jest(Forma.JDG)),
    )
    k = _kontekst(Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY))
    nawigacja = menu(k, MIESIAC, "/", rejestr, ())
    assert _adresy_wiecej(nawigacja, "Księga") == ["/op/ksiegi/okresy?miesiac=2026-12"]
    assert not [p for p in pozycje(k, DZIEN, rejestr, ()) if p.grupa == "PIT"]


def test_przyklad_1_4_spolka_cywilna_ma_wspolnikow_w_firmie() -> None:
    rejestr = _rejestr(
        *_ksiegi_rejestr().wszystkie(),
        _op("rdzen.wspolnicy", Menu("Firma", 20), dostepnosc=_forma_jest(Forma.SPOLKA_CYWILNA)),
    )
    k = _kontekst(Cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY))
    nawigacja = menu(k, MIESIAC, "/", rejestr, ())
    assert _adresy_wiecej(nawigacja, "Księga") == ["/op/kpir/ksiega?miesiac=2026-12"]
    assert _adresy_wiecej(nawigacja, "Firma") == ["/op/rdzen/wspolnicy?miesiac=2026-12"]


def test_przyklad_1_5_dzial_z_samym_nie_dotyczy_znika_z_menu() -> None:
    rejestr = _rejestr(
        _op("faktury.sprzedaz", Menu("Sprzedaż", 20), dostepnosc=_licz_gdy(lambda k: False)),
        _op("faktury.zakup", Menu("Zakupy", 10), dostepnosc=_licz_gdy(lambda k: True)),
    )
    assert _dzialy_na_pasku(menu(_kontekst(), MIESIAC, "/", rejestr, ())) == ["Zakupy"]


def test_przyklad_1_6_nieobslugiwana_jedyna_pozycja_zostaje_z_powodem() -> None:
    rejestr = _rejestr(_op("faktury.zakup", Menu("Zakupy", 10), dostepnosc=_odmowa))
    nawigacja = menu(_kontekst(), MIESIAC, "/", rejestr, ())
    assert _dzialy_na_pasku(nawigacja) == ["Zakupy"]
    assert nawigacja.dzialy[0].powod == "Program nie liczy tej umowy."


def test_przyklad_1_7_podatki_przed_vat_i_jpk() -> None:
    rejestr = _rejestr(
        _op("pit.podatki", Menu("Podatki", 10), dostepnosc=_dostepnosc(Stan.LICZY)),
        _op("vat.vat_jpk", Menu("VAT i JPK", 10), dostepnosc=_dostepnosc(Stan.LICZY)),
    )
    nawigacja = menu(_kontekst(), MIESIAC, "/op/pit/podatki", rejestr, ())
    assert _spis(nawigacja.w_dziale) == [("Więcej w dziale Rozliczenie", ["pit.podatki", "vat.vat_jpk"])]


def test_przyklad_1_8_operacja_bez_menu_zaznacza_rozliczenie_i_grupe_bank() -> None:
    rejestr = _rejestr(
        _op("bank.rachunki", Menu("Bank", 1), dodaj="bank.rachunek_dodaj"),
        _op("bank.rachunek_dodaj"),
    )
    adres = "/op/bank/rachunek_dodaj"
    assert dzial_adresu(adres, rejestr, ()) is Dzial.ROZLICZENIE
    nawigacja = menu(_kontekst(), MIESIAC, adres, rejestr, ())
    assert [pozycja.aktywna for pozycja in nawigacja.dzialy] == [True]
    assert _spis(nawigacja.w_dziale) == [("Więcej w dziale Rozliczenie", ["bank.rachunki"])]


def test_przyklad_1_13_rozliczenie_prowadzi_do_rozliczenia_a_terminy_stoja_w_podatkach() -> None:
    ekran = _ekran_z_menu("/rozliczenie", ("rdzen.propozycja",), Menu("Miesiąc", 1), "Rozliczenie miesiąca")
    rejestr = _rejestr(
        _op("rdzen.propozycja"),
        _op("rdzen.terminy", Menu("Podatki", 1), dostepnosc=_dostepnosc(Stan.LICZY)),
        _op("doradca.platnosci", Menu("Podatki", 3), dostepnosc=_dostepnosc(Stan.LICZY)),
    )
    nawigacja = menu(_kontekst(), MIESIAC, "/rozliczenie", rejestr, (ekran,))
    rozliczenie = [p for p in nawigacja.dzialy if p.etykieta == Dzial.ROZLICZENIE.value]
    assert [p.adres for p in rozliczenie] == ["/rozliczenie?miesiac=2026-12"]
    assert _spis(nawigacja.w_dziale) == [
        ("", ["Rozliczenie miesiąca"]),
        ("Więcej w dziale Rozliczenie", ["rdzen.terminy", "doradca.platnosci"]),
    ]


def test_przyklad_1_14_ekran_bierze_stan_z_pierwszej_operacji() -> None:
    rejestr = _rejestr(
        _op("faktury.zakup_a", dostepnosc=_dostepnosc(Stan.NIE_DOTYCZY, "Nie dotyczy firmy.")),
        _op("faktury.zakup_b", dostepnosc=_dostepnosc(Stan.LICZY)),
    )
    ekran = _ekran_z_menu("/zakupy/nowy", ("faktury.zakup_a", "faktury.zakup_b"), Menu("Zakupy", 20))
    nawigacja = menu(_kontekst(), MIESIAC, "/", rejestr, (ekran,))
    assert nawigacja.dzialy == ()
    assert nawigacja.wiecej == ()


def test_przyklad_1_16_widoczne_false_chowa_tylko_pozycje() -> None:
    rejestr = _rejestr(
        _op("bank.ukryte", Menu("Bank", 1, widoczne=lambda k: False)),
        _op("bank.widoczne", Menu("Bank", 2, widoczne=None)),
    )
    assert {p.nazwa for p in pozycje(_kontekst(), DZIEN, rejestr, ())} == {"bank.widoczne"}
    assert _dzialy_na_pasku(menu(_kontekst(), MIESIAC, "/", rejestr, ())) == ["Rozliczenie"]


def test_dzial_adresu_spoza_menu_zwraca_none() -> None:
    assert dzial_adresu("/firmy", _rejestr(), ()) is None


def test_strona_wiecej_nie_zaznacza_zadnego_dzialu() -> None:
    rejestr = _rejestr(_op("kpir.ksiega", Menu("Księga", 10)))
    assert dzial_adresu("/op/kpir/ksiega", rejestr, ()) is None


# Działy na pasku


def test_pusty_dzial_znika() -> None:
    rejestr = _rejestr(_op("bank.rachunki", Menu("Bank", 1)))
    assert _dzialy_na_pasku(menu(_kontekst(), MIESIAC, "/", rejestr, ())) == ["Rozliczenie"]


def test_nie_dotyczy_znika_a_nieobslugiwane_zostaje_z_powodem() -> None:
    rejestr = _rejestr(
        _op("faktury.zakup", Menu("Zakupy", 1), dostepnosc=_dostepnosc(Stan.NIE_DOTYCZY, "Nie dotyczy firmy.")),
        _op(
            "pcc.umowa",
            Menu("Podatki", 1),
            dostepnosc=_dostepnosc(Stan.NIEOBSLUGIWANE, "Program nie liczy tej umowy."),
        ),
    )
    nawigacja = menu(_kontekst(), MIESIAC, "/", rejestr, ())
    assert _dzialy_na_pasku(nawigacja) == ["Rozliczenie"]
    assert nawigacja.dzialy[0].powod == "Program nie liczy tej umowy."


def test_dzialy_stoja_w_kolejnosci_dzialu_a_nie_grup() -> None:
    rejestr = _rejestr(
        _op("doradca.sprawy", Menu("Doradca", 1)),
        _op("faktury.zakup", Menu("Zakupy", 50)),
        _op("bank.rachunki", Menu("Bank", 1)),
    )
    assert _dzialy_na_pasku(menu(_kontekst(), MIESIAC, "/", rejestr, ())) == ["Zakupy", "Rozliczenie", "Doradca"]


def test_otwarty_dzial_ma_glowna_liste_przed_zwinieta_nawet_gdy_zwinieta_ma_mniejsza_kolejnosc() -> None:
    rejestr = _rejestr(
        _op("rdzen.terminy", Menu("Podatki", 1)),
        _op("rdzen.propozycja", Menu("Miesiąc", 50)),
    )
    nawigacja = menu(_kontekst(), MIESIAC, "/op/rdzen/propozycja", rejestr, ())
    assert [grupa.nazwa for grupa in nawigacja.w_dziale] == ["", "Więcej w dziale Rozliczenie"]
    assert nawigacja.dzialy[0].aktywna


def test_pcc_zaznacza_rozliczenie_w_prawdziwym_rejestrze() -> None:
    assert dzial_adresu("/op/pcc/czynnosci", REJESTR, EKRANY) is Dzial.ROZLICZENIE


def test_operacja_bez_menu_zaznacza_dzial_przez_pozycje_ktora_ja_wymienia() -> None:
    rejestr = _rejestr(
        _op("pcc.lista", Menu("Podatki", 1), dodaj="pcc.umowa"),
        _op("pcc.umowa"),
    )
    assert dzial_adresu("/op/pcc/umowa", rejestr, ()) is Dzial.ROZLICZENIE


def test_operacja_z_ekranu_zaznacza_dzial_ekranu() -> None:
    rejestr = _rejestr(_op("bank.rachunek_dodaj", ekran="/bank/dodaj"))
    ekran = _ekran_z_menu("/bank/dodaj", ("bank.rachunek_dodaj",), Menu("Bank", 2))
    assert dzial_adresu("/op/bank/rachunek_dodaj", rejestr, (ekran,)) is Dzial.ROZLICZENIE


# Zgodność z formami firmy


def test_zadne_porownanie_w_menu_nie_dotyczy_formy_firmy() -> None:
    # Forma wchodzi do menu tylko przez `dostepnosc` i `widoczne`, więc kod menu nie może jej porównywać sam
    for modul in (menu_modul, dzialy):
        zrodlo = ast.parse(Path(modul.__file__).read_text(encoding="utf-8"))
        for wezel in ast.walk(zrodlo):
            if isinstance(wezel, ast.Compare):
                operandy = [wezel.left, *wezel.comparators]
                assert not any(_mowi_o_formie(operand) for operand in operandy), modul.__name__


def _mowi_o_formie(wezel: ast.expr) -> bool:
    for czesc in ast.walk(wezel):
        if isinstance(czesc, ast.Name) and czesc.id == "Forma":
            return True
        if isinstance(czesc, ast.Attribute) and czesc.attr == "forma":
            return True
    return False


# Rejestr na zestawach dopuszczalnych przez firmę, z wartościami paczki 1. Pełny układ menu (Dziś, Sprzedaż, Zakupy,
# KPiR, ewidencja) sprawdza krok, który dodaje ostatnią brakującą pozycję.


def test_pelny_rejestr_ma_kazdy_dzial_i_wiecej_dla_kazdego_zestawu() -> None:
    for cechy in DOPUSZCZALNE:
        dzialy_pozycji = {p.dzial for p in pozycje(_kontekst(cechy), DZIEN, REJESTR, EKRANY)}
        assert dzialy_pozycji == {*DZIALY_PACZKI_1, None}, cechy


def test_pelny_rejestr_ksiega_prowadzi_do_wlasciwej_ksiegi() -> None:
    for cechy in DOPUSZCZALNE:
        p = pozycje(_kontekst(cechy), DZIEN, REJESTR, EKRANY)
        ksiegi = [pozycja for pozycja in p if pozycja.dzial is None and GRUPY[pozycja.grupa].tytul == "Księga"]
        liczace = [pozycja for pozycja in ksiegi if pozycja.stan is Stan.LICZY]
        najmniejsza = min(liczace, key=lambda pozycja: pozycja.kolejnosc)
        assert najmniejsza.adres == OCZEKIWANA_KSIEGA_PACZKI_1[cechy.ksiega], cechy


def test_pelny_rejestr_rozliczenie_prowadzi_do_rozliczenia() -> None:
    for cechy in DOPUSZCZALNE:
        nawigacja = menu(_kontekst(cechy), MIESIAC, "/", REJESTR, EKRANY)
        rozliczenie = [p for p in nawigacja.dzialy if p.etykieta == Dzial.ROZLICZENIE.value]
        assert len(rozliczenie) == 1, cechy
        # Strony „/rozliczenie” paczka 1 jeszcze nie ma, więc dział otwiera pozycja o najmniejszej kolejności
        oczekiwany = "/op/cit/pozyczki" if cechy.forma is Forma.SPOLKA_ZOO else "/op/vat/limit"
        assert rozliczenie[0].adres == f"{oczekiwany}?miesiac=2026-12", cechy


@pytest.mark.parametrize("cechy", DOPUSZCZALNE)
def test_dopuszczalny_zestaw_firmy_przechodzi_przez_menu(cechy: Cechy) -> None:
    nawigacja = menu(_kontekst(cechy), MIESIAC, "/", REJESTR, EKRANY)
    assert set(_dzialy_na_pasku(nawigacja)) <= {dzial.value for dzial in Dzial}
    assert all(pozycja.adres.startswith("/") for pozycja in nawigacja.dzialy)
