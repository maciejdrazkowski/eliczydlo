"""Działy na pasku, jedno miejsce każdej grupy menu i brak porównań formy firmy w warunkach menu."""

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
from eliczydlo.silnik.firma import DOPUSZCZALNE, Cechy, Firma, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat
from eliczydlo.silnik.odmowa import OpisOdmowy
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.wybor import Dostepnosc, Stan
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.strona import dzialy, menu as menu_modul
from eliczydlo.strona.dzialy import DODATKOWE_WIECEJ, GRUPY, Dzial, Miejsce
from eliczydlo.strona.ekrany import EKRANY, Ekran, StanEkranu, WidokEkranu
from eliczydlo.strona.menu import Nawigacja, dzial_adresu, menu, sprawdz_ekrany

if TYPE_CHECKING:
    from collections.abc import Callable

    from eliczydlo.silnik.kontekst import Kontekst

MIESIAC = Okres.miesiac(2026, 11)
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
        dzien=lambda _p: MIESIAC.do,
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


def _dostepnosc(stan: Stan, komunikat: str = "") -> Callable[[Kontekst, date], Dostepnosc]:
    odmowa = OpisOdmowy(
        kod="test.odmowa", komunikat=komunikat, co_dalej="Nic nie trzeba robić.", pole=None, przepisy=()
    )

    def dostepnosc(k: Kontekst, dzien: date) -> Dostepnosc:
        return Dostepnosc(stan, odmowa if komunikat else None)

    return dostepnosc


def _dzialy_na_pasku(nawigacja: Nawigacja) -> list[str]:
    return [pozycja.etykieta for pozycja in nawigacja.dzialy]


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


def test_nieznana_grupa_daje_blad_w_kontroli_i_w_menu() -> None:
    rejestr = _rejestr(_op("bank.rachunki", Menu("Nieznana", 1)))
    assert dzialy.nieznane_grupy(rejestr, ()) == ("Nieznana",)
    assert sprawdz_ekrany(rejestr, ()) == ("Grupa menu Nieznana nie ma miejsca w działach ani na stronie Więcej.",)
    with pytest.raises(ValueError, match="Nieznana"):
        menu(_kontekst(), MIESIAC, "/", rejestr, ())


def test_grupy_programu_maja_miejsce() -> None:
    assert dzialy.nieznane_grupy(REJESTR, EKRANY) == ()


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
        _op("podatki.terminy", Menu("Podatki", 1)),
        _op("miesiac.propozycja", Menu("Miesiąc", 50)),
    )
    nawigacja = menu(_kontekst(), MIESIAC, "/op/miesiac/propozycja", rejestr, ())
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
    rejestr = _rejestr(_op("bank.rachunek_dodaj"))
    ekran = _ekran_z_menu("/bank/dodaj", ("bank.rachunek_dodaj",), Menu("Bank", 2))
    assert dzial_adresu("/op/bank/rachunek_dodaj", rejestr, (ekran,)) is Dzial.ROZLICZENIE


def test_strona_wiecej_nie_zaznacza_zadnego_dzialu() -> None:
    rejestr = _rejestr(_op("kpir.ksiega", Menu("Księga", 10)))
    assert dzial_adresu("/op/kpir/ksiega", rejestr, ()) is None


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


@pytest.mark.parametrize("cechy", DOPUSZCZALNE)
def test_dopuszczalny_zestaw_firmy_przechodzi_przez_menu(cechy: Cechy) -> None:
    nawigacja = menu(_kontekst(cechy), MIESIAC, "/", REJESTR, EKRANY)
    assert set(_dzialy_na_pasku(nawigacja)) <= {dzial.value for dzial in Dzial}
    assert all(pozycja.adres.startswith("/") for pozycja in nawigacja.dzialy)


def _ekran_z_menu(adres: str, operacje: tuple[str, ...], pozycja: Menu) -> Ekran:
    def widok(k: Kontekst, s: StanEkranu) -> WidokEkranu:
        return WidokEkranu(szablon="ekran.html", dane=None)

    return Ekran(adres=adres, nazwa="Ekran", operacje=operacje, widok=widok, menu=pozycja)
