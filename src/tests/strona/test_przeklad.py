"""Zamiana typów silnika na typy widoku. Wartości oczekiwane są wpisane ręcznie, nie liczone kodem."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import cast

import pytest

from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.podstawa import Brzmienie, Podstawa, Przepisy
from eliczydlo.silnik.slad import Kwota, Obliczenie, Ustalenie
from eliczydlo.silnik.warianty import Wariant, WynikWariantu
from eliczydlo.strona.przeklad import (
    formularz_z_odmowa,
    komunikat_z_odmowy,
    przepis_widoku,
    slad_widoku,
    wariant_widoku,
)
from eliczydlo.strona.widok import (
    Brak,
    Czynnosc,
    Formularz,
    Para,
    Pole,
    PrzepisWidoku,
    RodzajCzynnosci,
    RodzajPola,
    Sekcja,
    TabelaPol,
    Ton,
    UstalenieWidoku,
    WariantWidoku,
    WierszPol,
    WymaganaZgoda,
)

_PODSTAWA = Podstawa(eli="DU/2004/535", jednostka="art. 9a ust. 1", cytat="Przepis testowy.")
_NAZWA_PODSTAWY = "art. 9a ust. 1, DU/2004/535"
_ZAPIS = Czynnosc(
    etykieta="Zapisz",
    adres="/zapisz",
    rodzaj=RodzajCzynnosci.ZAPIS,
    id_polecenia="id-1",
    formularz="formularz",
)


class _Przepisy:
    """Atrapa odczytu przepisów: zwraca brzmienie albo rzuca przygotowaną odmowę."""

    stan_prawny = date(2026, 12, 31)

    def __init__(self, wynik: Brzmienie | Odmowa) -> None:
        self._wynik = wynik

    def brzmienie(self, podstawa: Podstawa, dzien: date) -> Brzmienie:
        if isinstance(self._wynik, Odmowa):
            raise self._wynik
        return self._wynik


def _przepisy(wynik: Brzmienie | Odmowa) -> Przepisy:
    # Atrapa spełnia tylko metodę używaną przez widok, reszta protokołu w tych testach nie działa
    return cast(Przepisy, _Przepisy(wynik))


def _brzmienie(tresc: str) -> Brzmienie:
    return Brzmienie(
        podstawa=_PODSTAWA,
        jednostka=_PODSTAWA.jednostka,
        tresc=tresc,
        eli_tekstu=_PODSTAWA.eli,
        stan_prawny=date(2026, 4, 1),
        sha256="0" * 64,
    )


def _formularz(czesci: tuple[Sekcja | TabelaPol, ...]) -> Formularz:
    return Formularz(id="formularz", zapis=_ZAPIS, czesci=czesci)


def _tabela_pozycji() -> TabelaPol:
    def wiersz(nr: int) -> WierszPol:
        pole = Pole(klucz=f"pozycje.{nr}.cena", etykieta="Cena", rodzaj=RodzajPola.KWOTA, wartosc="10,00")
        return WierszPol(pola=(pole,))

    return TabelaPol(klucz="pozycje", tytul="Pozycje", wiersze=(wiersz(0), wiersz(1)), dodaj="dodaj:pozycje")


def test_komunikat_z_odmowy_ma_ton_blad_i_zachowuje_przepisy() -> None:
    odmowa = OpisOdmowy(
        kod="art9a.limit",
        komunikat="Limit przekroczony.",
        co_dalej="Zmień kwotę.",
        pole=None,
        przepisy=(_PODSTAWA,),
    )
    komunikat = komunikat_z_odmowy(odmowa, _ZAPIS)
    assert komunikat.ton is Ton.BLAD
    assert komunikat.co_sie_stalo == "Limit przekroczony."
    assert komunikat.co_dalej == "Zmień kwotę."
    assert komunikat.kod == "art9a.limit"
    assert komunikat.czynnosc == _ZAPIS
    assert komunikat.przepisy == (PrzepisWidoku(nazwa=_NAZWA_PODSTAWY),)


def test_odmowa_przy_polu_w_zwinietej_sekcji_rozwija_ja_z_bledem() -> None:
    pole = Pole(klucz="jst_nip", etykieta="NIP jednostki", rodzaj=RodzajPola.TEKST, opcjonalne=True)
    f = _formularz((Sekcja(tytul="Rzadsze przypadki", pola=(pole,), zwinieta=True),))
    odmowa = OpisOdmowy(
        kod="jst.nip",
        komunikat="NIP jednostki ma 10 cyfr.",
        co_dalej="Popraw NIP.",
        pole="jst_nip",
        przepisy=(),
    )
    nowy, komunikat = formularz_z_odmowa(f, (odmowa,))
    oczekiwane_pole = Pole(
        klucz="jst_nip",
        etykieta="NIP jednostki",
        rodzaj=RodzajPola.TEKST,
        opcjonalne=True,
        blad="NIP jednostki ma 10 cyfr.",
    )
    assert nowy.czesci == (Sekcja(tytul="Rzadsze przypadki", pola=(oczekiwane_pole,), zwinieta=False),)
    assert komunikat.pola == (Brak(etykieta="NIP jednostki", klucz="jst_nip"),)


def test_odmowa_z_kluczem_pozycji_1_cena_trafia_do_drugiego_wiersza() -> None:
    # Tabela pól wymaga adresu przelicz, bo jej przyciski wysyłają na niego, a nie na zapis
    f = Formularz(id="formularz", zapis=_ZAPIS, czesci=(_tabela_pozycji(),), przelicz="/przelicz")
    odmowa = OpisOdmowy(
        kod="pozycja.cena",
        komunikat="Cena musi być dodatnia.",
        co_dalej="Popraw cenę.",
        pole="pozycje.1.cena",
        przepisy=(),
    )
    nowy, komunikat = formularz_z_odmowa(f, (odmowa,))
    (tabela,) = nowy.czesci
    assert isinstance(tabela, TabelaPol)
    assert tabela.wiersze[0].pola[0].blad == ""
    assert tabela.wiersze[1].pola[0].blad == "Cena musi być dodatnia."
    assert komunikat.pola == (Brak(etykieta="Cena", klucz="pozycje.1.cena"),)


@pytest.mark.parametrize("pole", [None, "nieznane.pole"])
def test_odmowa_bez_znanego_pola_trafia_w_calosci_do_komunikatu(pole: str | None) -> None:
    pole_nazwy = Pole(klucz="nazwa", etykieta="Nazwa", rodzaj=RodzajPola.TEKST, wartosc="Firma")
    f = _formularz((Sekcja(tytul="Dane", pola=(pole_nazwy,)),))
    odmowa = OpisOdmowy(
        kod="kod.testowy",
        komunikat="Nie policzono.",
        co_dalej="Sprawdź dane.",
        pole=pole,
        przepisy=(_PODSTAWA,),
    )
    nowy, komunikat = formularz_z_odmowa(f, (odmowa,))
    assert nowy == f
    assert komunikat.ton is Ton.BLAD
    assert komunikat.co_sie_stalo == "Nie policzono."
    assert komunikat.co_dalej == "Sprawdź dane."
    assert komunikat.kod == "kod.testowy"
    assert komunikat.przepisy == (PrzepisWidoku(nazwa=_NAZWA_PODSTAWY),)
    assert komunikat.pola == ()


def test_odmowa_z_polem_zgody_dokłada_zgode_z_trescia_odmowy() -> None:
    zgoda = WymaganaZgoda(klucz="zgoda_art9a", ostrzezenie="", tresc="Znam ryzyko i je akceptuję.")
    f = _formularz((Sekcja(tytul="Dane", pola=(Pole(klucz="nazwa", etykieta="Nazwa", rodzaj=RodzajPola.TEKST),)),))
    odmowa = OpisOdmowy(
        kod="art9a.zgoda",
        komunikat="Bez zgody nie wyślesz tej operacji.",
        co_dalej="Zaznacz zgodę.",
        pole="zgoda_art9a",
        przepisy=(_PODSTAWA,),
    )
    nowy, komunikat = formularz_z_odmowa(f, (odmowa,), zgody=(zgoda,))
    assert nowy.zgody == (
        WymaganaZgoda(
            klucz="zgoda_art9a",
            ostrzezenie="Bez zgody nie wyślesz tej operacji.",
            tresc="Znam ryzyko i je akceptuję.",
            przepisy=(PrzepisWidoku(nazwa=_NAZWA_PODSTAWY),),
        ),
    )
    assert komunikat.pola == ()


def test_formularz_bez_odmow_daje_value_error() -> None:
    with pytest.raises(ValueError, match="co najmniej jednej odmowy"):
        formularz_z_odmowa(_formularz(()), ())


def test_stawka_0_085_ma_w_sladzie_8_5_procent() -> None:
    kwota = Kwota(
        klucz="vat.stawka",
        nazwa="Stawka",
        wartosc=Decimal("0.085"),
        jednostka=Jednostka.ULAMEK,
        wzor="",
        skladniki=(),
        przepisy=(),
        zaokraglenie=None,
    )
    slad = slad_widoku(kwota, date(2026, 12, 31), _przepisy(_brzmienie("Treść.")))
    assert slad.wartosc == "8,5 %"


def test_slad_zamienia_ustalenia_na_tak_i_date_w_formacie_polskim() -> None:
    kwota = Kwota(
        klucz="vat.stawka",
        nazwa="Stawka",
        wartosc=Decimal("0.085"),
        jednostka=Jednostka.ULAMEK,
        wzor="",
        skladniki=(),
        przepisy=(),
        zaokraglenie=None,
    )
    ustalenia = (
        Ustalenie(klucz="zwolnienie", nazwa="W zwolnieniu", wartosc=True, opis="Mieści się.", przepisy=()),
        Ustalenie(klucz="termin", nazwa="Termin", wartosc=date(2026, 4, 1), opis="Dzień.", przepisy=()),
    )
    slad = slad_widoku(kwota, date(2026, 12, 31), _przepisy(_brzmienie("Treść.")), ustalenia)
    assert slad.ustalenia == (
        UstalenieWidoku(nazwa="W zwolnieniu", wartosc="tak", opis="Mieści się."),
        UstalenieWidoku(nazwa="Termin", wartosc="01.04.2026", opis="Dzień."),
    )


def test_brak_brzmienia_daje_pusta_tresc_a_nie_wyjatek() -> None:
    odmowa = Odmowa(
        kod="przepisy.brak_brzmienia",
        komunikat="Brak treści na ten dzień.",
        co_dalej="Sprawdź akt.",
        przepisy=(_PODSTAWA,),
    )
    widok = przepis_widoku(_PODSTAWA, date(2026, 12, 31), _przepisy(odmowa))
    assert widok == PrzepisWidoku(nazwa=_NAZWA_PODSTAWY)


def test_brzmienie_daje_tresc_i_stan_prawny_w_formacie_polskim() -> None:
    widok = przepis_widoku(_PODSTAWA, date(2026, 12, 31), _przepisy(_brzmienie("Ustęp pierwszy.")))
    assert widok == PrzepisWidoku(nazwa=_NAZWA_PODSTAWY, tresc="Ustęp pierwszy.", stan_prawny="01.04.2026")


def test_inna_odmowa_przy_czytaniu_brzmienia_idzie_dalej() -> None:
    odmowa = Odmowa(
        kod="przepisy.brak_wartosci",
        komunikat="Nie znamy wartości.",
        co_dalej="Sprawdź akt.",
        przepisy=(_PODSTAWA,),
    )
    with pytest.raises(Odmowa) as blad:
        przepis_widoku(_PODSTAWA, date(2026, 12, 31), _przepisy(odmowa))
    assert blad.value.kod == "przepisy.brak_wartosci"


def test_wariant_z_obliczeniem_ma_skutki_w_napisach() -> None:
    cechy = Cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.LINIOWY, StatusVat.CZYNNY)
    kwota = Kwota(
        klucz="podatek",
        nazwa="Podatek",
        wartosc=Decimal("1000"),
        jednostka=Jednostka.ZL,
        wzor="",
        skladniki=(),
        przepisy=(),
        zaokraglenie=None,
    )
    obliczenie = Obliczenie(
        regula="test:wariant",
        dzien=date(2026, 12, 31),
        kwoty=(kwota,),
        ustalenia=(),
        wyniki=("podatek",),
    )
    wynik = WynikWariantu(wariant=Wariant(kod="a", nazwa="Wariant A", cechy=cechy), obliczenie=obliczenie, odmowa=None)
    assert wariant_widoku(wynik, ("podatek",)) == WariantWidoku(
        kod="a",
        nazwa="Wariant A",
        skutki=(Para(etykieta="Podatek", wartosc="1 000,00 zł"),),
    )


def test_wariant_z_odmowa_nie_ma_skutkow() -> None:
    cechy = Cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.LINIOWY, StatusVat.CZYNNY)
    odmowa = OpisOdmowy(kod="b", komunikat="Nie dotyczy.", co_dalej="Wybierz inny.", pole=None, przepisy=())
    wynik = WynikWariantu(wariant=Wariant(kod="b", nazwa="Wariant B", cechy=cechy), obliczenie=None, odmowa=odmowa)
    assert wariant_widoku(wynik, ("podatek",)) == WariantWidoku(
        kod="b",
        nazwa="Wariant B",
        skutki=(),
        odmowa="Nie dotyczy.",
    )
