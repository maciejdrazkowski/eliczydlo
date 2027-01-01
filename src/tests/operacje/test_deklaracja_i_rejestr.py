"""Deklaracja operacji i rejestr: każdy przypadek ValueError ma osobny test."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum, auto
from types import ModuleType

import pytest

from eliczydlo.operacje.deklaracja import (
    CofaOperacja,
    KolumnaWyniku,
    KrokPotwierdzenia,
    Menu,
    Operacja,
    PoleWejscia,
    Skutek,
    StanWykonania,
    WieleDokumentow,
    WynikKarta,
    WynikLista,
    WynikPlik,
)
from eliczydlo.operacje.rejestr import Rejestr
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.pliki import Plik
from eliczydlo.silnik.wybor import Gdy


class Wlasciciel(Enum):
    JA = auto()
    KONTRAHENT = auto()


@dataclass(frozen=True, slots=True)
class Dane:
    nazwa: str
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class Wynik:
    id: int
    nazwa: str


@dataclass(frozen=True, slots=True)
class Podglad:
    skutki: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Pozycja:
    stawka: Decimal
    opis: str


@dataclass(frozen=True, slots=True)
class Faktura:
    pozycje: tuple[Pozycja, ...]


@dataclass(frozen=True, slots=True)
class Sprzedaz:
    czyj: Wlasciciel


@dataclass(frozen=True, slots=True)
class Dwa:
    a: int
    b: int


@dataclass(frozen=True, slots=True)
class PlikZapis:
    plik: Plik


@dataclass(frozen=True, slots=True)
class Haslo:
    haslo: str


@dataclass(frozen=True, slots=True)
class Cofnij:
    wpis_id: int
    tabela: str


def _wykonaj(k: object, d: Dane) -> Wynik:
    return Wynik(id=1, nazwa=d.nazwa)


def _wykonaj_cofnij(k: object, d: Cofnij) -> Wynik:
    return Wynik(id=d.wpis_id, nazwa=d.tabela)


def _potwierdzenie() -> KrokPotwierdzenia[Dane, Podglad]:
    return KrokPotwierdzenia(
        podglad=lambda k, d: Podglad(skutki=(d.nazwa,)),
        pytanie=lambda p: "Wysłać?",
        dane=(KolumnaWyniku("nazwa", "Nazwa"),),
        przycisk="Wyślij",
    )


def _operacja(**zmiany: object) -> Operacja[Dane, Wynik, Wynik, Podglad]:
    domyslne: dict[str, object] = {
        "klucz": "rdzen.test",
        "nazwa": "Test",
        "opis": "Operacja testowa.",
        "skutek": Skutek.ODCZYT,
        "polecenie": Dane,
        "wykonaj": _wykonaj,
        "pola": (PoleWejscia("nazwa", "Nazwa"), PoleWejscia("kwota", "Kwota")),
        "wynik": WynikKarta(zdanie=lambda w: w.nazwa),
    }
    return Operacja(**(domyslne | zmiany))


def _modul(*operacje: Operacja[Dane, Wynik, Wynik, Podglad]) -> ModuleType:
    modul = ModuleType("modul_testowy")
    modul.OPERACJE = operacje
    return modul


def _cofajaca_i_wplata(cofa: CofaOperacja) -> tuple[Operacja[Dane, Wynik, Wynik, Podglad], Operacja[Cofnij, Wynik, Wynik, Podglad]]:
    wplata = _operacja(
        klucz="rdzen.wplata",
        skutek=Skutek.ZAPIS,
        cofniecie="Cofnij wpłatę.",
        cofa_operacja=cofa,
    )
    wpis_cofnij = Operacja(
        klucz="rdzen.wpis_cofnij",
        nazwa="Cofnij wpis",
        opis="Cofa wpis.",
        skutek=Skutek.ZAPIS,
        polecenie=Cofnij,
        wykonaj=_wykonaj_cofnij,
        pola=(PoleWejscia("wpis_id", "Numer wpisu"), PoleWejscia("tabela", "Tabela")),
        wynik=WynikKarta(zdanie=lambda w: w.nazwa),
        cofniecie="Wpis cofa się ponownie księgowaniem.",
    )
    return wplata, wpis_cofnij


# --- przypadki ValueError -----------------------------------------------------------


def test_pole_bez_pole_wejscia_daje_valueerror():
    with pytest.raises(ValueError, match="kwota"):
        _operacja(pola=(PoleWejscia("nazwa", "Nazwa"),))


def test_pole_w_pozycji_bez_pole_wejscia_daje_valueerror():
    with pytest.raises(ValueError, match="opis"):
        _operacja(
            polecenie=Faktura,
            pola=(PoleWejscia("pozycje", "Pozycje", pozycje=(PoleWejscia("stawka", "Stawka"),)),),
        )


def test_enum_bez_jednej_nazwy_daje_valueerror():
    with pytest.raises(ValueError, match="Enum bez nazwy"):
        _operacja(
            polecenie=Sprzedaz,
            pola=(PoleWejscia("czyj", "Czyj", nazwy=((Wlasciciel.JA, "Ja"),)),),
        )


def test_szesc_kolumn_przechodzi() -> None:
    kolumny = tuple(KolumnaWyniku(f"k{i}", f"Kolumna {i}") for i in range(6))
    lista = WynikLista(kolumny=kolumny, pusto="Pusto.")
    assert _operacja(wynik=lista).wynik is lista


def test_siedem_kolumn_daje_valueerror():
    kolumny = tuple(KolumnaWyniku(f"k{i}", f"Kolumna {i}") for i in range(7))
    with pytest.raises(ValueError, match="najwyżej 6 kolumn"):
        _operacja(wynik=WynikLista(kolumny=kolumny, pusto="Pusto."))


def test_sześć_kolumn_przechodzi():
    kolumny = tuple(KolumnaWyniku(f"k{i}", f"Kolumna {i}") for i in range(6))
    op = _operacja(wynik=WynikLista(kolumny=kolumny, pusto="Pusto."))
    assert len(op.wynik.kolumny) == 6


def test_gdy_bez_dzien_daje_valueerror():
    with pytest.raises(ValueError, match="wymaga dzien"):
        _operacja(
            pola=(PoleWejscia("nazwa", "Nazwa", gdy=Gdy(forma=(Forma.JDG,))), PoleWejscia("kwota", "Kwota")),
        )


def test_siec_z_potwierdzeniem_bez_odczytaj_wynik_daje_valueerror():
    with pytest.raises(ValueError, match="bez odczytaj_wynik"):
        _operacja(
            skutek=Skutek.SIEC,
            potwierdzenie=_potwierdzenie(),
            stan_wyniku=lambda w: StanWykonania.WYKONANE,
        )


def test_wiele_przy_dwoch_polach_daje_valueerror():
    wiele = WieleDokumentow(pytanie=lambda n: "Wysłać?", przycisk=lambda n: "Wyślij", wiersz=lambda p: ("Dok", "1"))
    with pytest.raises(ValueError, match="wiele wymaga"):
        _operacja(
            polecenie=Dwa,
            pola=(PoleWejscia("a", "A"), PoleWejscia("b", "B")),
            skutek=Skutek.SIEC,
            potwierdzenie=KrokPotwierdzenia(
                podglad=lambda k, d: Podglad(skutki=()),
                pytanie=lambda p: "Wysłać?",
                dane=(),
                przycisk="Wyślij",
                wiele=wiele,
            ),
            stan_wyniku=lambda w: StanWykonania.WYKONANE,
            odczytaj_wynik=lambda k, id_polecenia: None,
        )


def test_plik_z_siec_daje_valueerror():
    with pytest.raises(ValueError, match="Plik razem z SIEC"):
        _operacja(
            polecenie=PlikZapis,
            pola=(PoleWejscia("plik", "Plik", limit_bajtow=1024),),
            skutek=Skutek.SIEC,
        )


def test_pole_poufne_w_siec_bez_tylko_lokalnie_daje_valueerror():
    with pytest.raises(ValueError, match="tylko_lokalnie"):
        _operacja(
            polecenie=Haslo,
            pola=(PoleWejscia("haslo", "Hasło", poufne=True),),
            skutek=Skutek.SIEC,
        )


def test_podpowiedzi_razem_z_wybory_daje_valueerror():
    with pytest.raises(ValueError, match="podpowiedzi"):
        _operacja(
            pola=(
                PoleWejscia(
                    "nazwa",
                    "Nazwa",
                    podpowiedzi=lambda k: ("Ala",),
                    wybory=lambda k, d: (("ala", "Ala"),),
                ),
                PoleWejscia("kwota", "Kwota"),
            ),
        )


def test_plik_z_potwierdzeniem_przy_zapisie_przechodzi():
    op = _operacja(
        polecenie=PlikZapis,
        pola=(PoleWejscia("plik", "Plik", limit_bajtow=1024),),
        skutek=Skutek.ZAPIS,
        potwierdzenie=KrokPotwierdzenia(
            podglad=lambda k, d: Podglad(skutki=()),
            pytanie=lambda p: "Zapisać plik?",
            dane=(),
            przycisk="Zapisz",
        ),
        wynik=WynikKarta(zdanie=lambda w: w.nazwa),
    )
    assert op.skutek is Skutek.ZAPIS


def test_plik_przy_odczycie_przechodzi():
    op = _operacja(
        polecenie=PlikZapis,
        pola=(PoleWejscia("plik", "Plik", limit_bajtow=1024),),
        skutek=Skutek.ODCZYT,
        wynik=WynikPlik(limit_bajtow=1024),
    )
    assert op.skutek is Skutek.ODCZYT


# --- pozostałe przypadki konstruktora ----------------------------------------------


def test_potwierdzenie_wysylki_bez_stan_wyniku_daje_valueerror():
    with pytest.raises(ValueError, match="bez stan_wyniku"):
        _operacja(
            skutek=Skutek.SIEC,
            potwierdzenie=_potwierdzenie(),
            odczytaj_wynik=lambda k, id_polecenia: None,
        )


def test_poufne_przy_odczycie_daje_valueerror():
    with pytest.raises(ValueError, match="ODCZYT"):
        _operacja(
            polecenie=Haslo,
            pola=(PoleWejscia("haslo", "Hasło", poufne=True),),
            skutek=Skutek.ODCZYT,
        )


def test_poufne_przy_potwierdzeniu_w_polu_innym_niz_opcjonalne_daje_valueerror():
    with pytest.raises(ValueError, match="poufne przy potwierdzeniu"):
        _operacja(
            polecenie=Haslo,
            pola=(PoleWejscia("haslo", "Hasło", poufne=True),),
            skutek=Skutek.ZAPIS,
            potwierdzenie=_potwierdzenie(),
        )


def test_wiele_poza_siec_daje_valueerror():
    wiele = WieleDokumentow(pytanie=lambda n: "Wysłać?", przycisk=lambda n: "Wyślij", wiersz=lambda p: ("Dok", "1"))
    with pytest.raises(ValueError, match="wiele wymaga"):
        _operacja(
            polecenie=Dwa,
            pola=(PoleWejscia("a", "A"), PoleWejscia("b", "B")),
            skutek=Skutek.ZAPIS,
            potwierdzenie=KrokPotwierdzenia(
                podglad=lambda k, d: Podglad(skutki=()),
                pytanie=lambda p: "Zapisać?",
                dane=(),
                przycisk="Zapisz",
                wiele=wiele,
            ),
        )


def test_podpowiedzi_w_polu_innym_niz_str_daje_valueerror():
    with pytest.raises(ValueError, match="podpowiedzi"):
        _operacja(
            pola=(
                PoleWejscia("nazwa", "Nazwa"),
                PoleWejscia("kwota", "Kwota", podpowiedzi=lambda k: ("1",)),
            ),
        )


def test_menu_razem_z_ekran_daje_valueerror():
    with pytest.raises(ValueError, match="menu razem z ekran"):
        _operacja(menu=Menu("Zakupy", 20), ekran="/zakupy/nowy")


def test_dostepnosc_bez_dzien_daje_valueerror():
    with pytest.raises(ValueError, match="wymaga dzien"):
        _operacja(dostepnosc=lambda k, dzien: None)


# --- rejestr --------------------------------------------------------------------------------------


def test_dwa_takie_same_klucze_daja_valueerror():
    with pytest.raises(ValueError, match="Powtórzony klucz"):
        Rejestr(moduly=(_modul(_operacja()), _modul(_operacja())))


def test_przedrostek_zakupy_daje_valueerror():
    with pytest.raises(ValueError, match="przedrostek"):
        Rejestr(moduly=(_modul(_operacja(klucz="zakupy.zapis")),))


def test_nieznany_klucz_po_niepewnym_daje_valueerror():
    wysylka = _operacja(
        klucz="rdzen.wyslij",
        skutek=Skutek.SIEC,
        potwierdzenie=_potwierdzenie(),
        stan_wyniku=lambda w: StanWykonania.WYKONANE,
        odczytaj_wynik=lambda k, id_polecenia: None,
        po_niepewnym=("rdzen.nieznana",),
    )
    with pytest.raises(ValueError, match="nieznany klucz rdzen.nieznana"):
        Rejestr(moduly=(_modul(wysylka),))


def test_operacja_sprawdzajaca_bez_stan_wyniku_daje_valueerror():
    wysylka = _operacja(
        klucz="rdzen.wyslij",
        skutek=Skutek.SIEC,
        potwierdzenie=_potwierdzenie(),
        stan_wyniku=lambda w: StanWykonania.WYKONANE,
        odczytaj_wynik=lambda k, id_polecenia: None,
        po_niepewnym=("rdzen.sprawdz",),
    )
    sprawdz = _operacja(klucz="rdzen.sprawdz")
    with pytest.raises(ValueError, match="stan_wyniku"):
        Rejestr(moduly=(_modul(wysylka, sprawdz),))


def test_cofa_operacja_z_nieznanym_kluczem_daje_valueerror():
    wplata, wpis_cofnij = _cofajaca_i_wplata(CofaOperacja("rdzen.nieznana", "wpis_id", "id"))
    with pytest.raises(ValueError, match="nieznany klucz rdzen.nieznana"):
        Rejestr(moduly=(_modul(wplata), _modul(wpis_cofnij)))


def test_cofa_operacja_z_nieistniejacym_polem_wyniku_daje_valueerror():
    wplata, wpis_cofnij = _cofajaca_i_wplata(CofaOperacja("rdzen.wpis_cofnij", "wpis_id", "brak_pola"))
    with pytest.raises(ValueError, match="brak_pola"):
        Rejestr(moduly=(_modul(wplata), _modul(wpis_cofnij)))


def test_cofa_operacja_z_nieistniejacym_polem_polecenia_daje_valueerror():
    wplata, wpis_cofnij = _cofajaca_i_wplata(CofaOperacja("rdzen.wpis_cofnij", "nieznane", "id"))
    with pytest.raises(ValueError, match="nieznane"):
        Rejestr(moduly=(_modul(wplata), _modul(wpis_cofnij)))


def test_cofa_operacja_z_dodatkowym_nieistniejacym_polem_polecenia_daje_valueerror():
    cofa = CofaOperacja("rdzen.wpis_cofnij", "wpis_id", "id", (("tabela_zla", "tabela"),))
    wplata, wpis_cofnij = _cofajaca_i_wplata(cofa)
    with pytest.raises(ValueError, match="tabela_zla"):
        Rejestr(moduly=(_modul(wplata), _modul(wpis_cofnij)))


def test_cofa_operacja_z_dodatkowym_nieistniejacym_polem_wyniku_daje_valueerror():
    cofa = CofaOperacja("rdzen.wpis_cofnij", "wpis_id", "id", (("tabela", "zla_kolumna"),))
    wplata, wpis_cofnij = _cofajaca_i_wplata(cofa)
    with pytest.raises(ValueError, match="zla_kolumna"):
        Rejestr(moduly=(_modul(wplata), _modul(wpis_cofnij)))


def test_poprawne_cofanie_przechodzi_i_operacja_jest_do_odczytu_po_kluczu():
    wplata, wpis_cofnij = _cofajaca_i_wplata(CofaOperacja("rdzen.wpis_cofnij", "wpis_id", "id", (("tabela", "nazwa"),)))
    rejestr = Rejestr(moduly=(_modul(wplata), _modul(wpis_cofnij)))
    assert rejestr.operacja("rdzen.wplata") is wplata
    assert len(rejestr.wszystkie()) == 2


def test_pusty_rejestr_jest_pusty():
    assert Rejestr(moduly=()).wszystkie() == ()


def test_rejestr_programu_ma_operacje_rdzenu():
    # Moduł rdzen dopisany do spisu daje operacje do CLI, zdalnie i strony
    from eliczydlo.operacje.rejestr import REJESTR

    assert any(op.klucz.startswith("rdzen.") for op in REJESTR.wszystkie())
