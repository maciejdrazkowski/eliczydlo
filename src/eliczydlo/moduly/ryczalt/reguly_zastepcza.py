"""Reguły trzech wyborów ryczałtu z N02-1-3: stawki zastępczej, wolnego zawodu i zwolnienia z art. 10.

Tabele kodów leżą w `przepisy/dane/ryczalt.toml`. Reguły czytają je przez `Rachunek`, więc zmiana stawki to zmiana danych.
"""

from __future__ import annotations

from typing import assert_never

from eliczydlo.moduly.ryczalt.dane import Punkt
from eliczydlo.moduly.ryczalt.dane_zastepcza import DaneZastepcza, DaneZawodu, DaneZwolnieniaArt10
from eliczydlo.moduly.ryczalt.podstawy import INNA_FORMA, SPOLKA_ZOO, U_12_3, U_4_1_11, U_WSPOLNIKA
from eliczydlo.moduly.ryczalt.reguly_stawki import OD
from eliczydlo.silnik.firma import Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Relacja, Rachunek
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Podmiot, Regula, Stan, Wiersz, Wybor

_TABELA_STAWEK = "ryczalt.stawka_zastepcza"
# Wiersz tabeli z 8,5 % dla całego przychodu, gdy nie ma ewidencji każdego rodzaju (art. 12 ust. 3 zd. 2).
_KOD_BEZ_EWIDENCJI = "bez_ewidencji"
_TABELA_ZAWODOW = "ryczalt.wolne_zawody"
_TABELA_ZWOLNIEN = "ryczalt.zwolnienia_art10"
# Punkty 152 do 154 mają własny limit w PIT, więc ryczałt ich nie zwalnia.
_KODY_DO_LIMITU = frozenset({"152", "153", "154"})


def stawka_zastepcza(r: Rachunek, d: DaneZastepcza) -> Obliczenie:
    if Punkt.P8 in d.punkty:
        raise Odmowa(
            kod="ryczalt.punkt8_poza_ewidencja",
            komunikat="Sprzedaż przetworzonych produktów rolnych ma osobną ewidencję.",
            co_dalej="Zapisz ją w ewidencji sprzedaży produktów, poza ewidencją firmy.",
            pole="punkty",
        )
    # Zbycie praw ma własne 10 % z art. 12 ust. 10, więc nie wchodzi do podziału z ust. 3 ani do liczby punktów.
    punkty = tuple(dict.fromkeys(punkt for punkt in d.punkty if punkt is not Punkt.ZBYCIE_PRAW))
    if len(punkty) < 2:
        raise Odmowa(
            kod="ryczalt.jedna_stawka",
            komunikat="Stawka bez podziału dotyczy przychodów z co najmniej dwóch różnych punktów.",
            co_dalej="Przy jednym punkcie stosuje się stawkę tego punktu z art. 12 ust. 1. Zbycie praw się do tego nie liczy.",
            pole="punkty",
        )
    if d.ewidencja_dla_kazdego_rodzaju is None:
        raise Odmowa(
            kod="ryczalt.brak_odpowiedzi_ewidencja",
            komunikat="Nie wiadomo, czy ewidencja pozwala ustalić przychody każdego rodzaju.",
            co_dalej="Odpowiedz tak albo nie.",
            pole="ewidencja_dla_kazdego_rodzaju",
        )
    # Każdy kod czyta się raz, bo drugi odczyt tego samego klucza zostaje odrzucony.
    kody = tuple(dict.fromkeys(_kod(punkt) for punkt in punkty))
    if not d.ewidencja_dla_kazdego_rodzaju:
        # Bez ewidencji każdego rodzaju przepis daje 8,5 % dla całego przychodu, a punkty z wierszem tabeli tę stawkę podwyższają.
        # Punkty 5 do 7 wiersza nie mają i nie podwyższają 8,5 %, więc są pomijane.
        wiersze = {wiersz.kod for wiersz in r.tabela(_TABELA_STAWEK).wiersze}
        podstawowa = r.wiersz_tabeli(_TABELA_STAWEK, kod=_KOD_BEZ_EWIDENCJI, jako="wiersz_bez_ewidencji").kwota("stawka")
        podwyzszone = tuple(
            r.wiersz_tabeli(_TABELA_STAWEK, kod=kod, jako=f"wiersz_{kod}").kwota("stawka")
            for kod in kody
            if kod in wiersze
        )
        r.ustal(
            "bez_ewidencji",
            "Brak ewidencji przychodów każdego rodzaju",
            True,
            "Bez ewidencji przepis daje jedną stawkę dla całego przychodu, bez podziału na punkty.",
            (U_12_3,),
        )
        r.ustal(
            "kilka_stawek",
            "Przepis daje więcej niż jedną stawkę",
            False,
            "Bez ewidencji jest jedna stawka, najwyższa z 8,5 % i stawek podwyższających.",
            (U_12_3,),
        )
        return r.wynik(r.wieksza("stawka", "Stawka bez ewidencji", podstawowa, *podwyzszone))
    r.ustal(
        "bez_ewidencji",
        "Brak ewidencji przychodów każdego rodzaju",
        False,
        "Ewidencja pozwala ustalić przychody każdego rodzaju, więc każdy rodzaj ma własną stawkę.",
        (U_12_3,),
    )
    if len(kody) == 1:
        # Jedyny kod to punkty 1 i 1b z tym samym wierszem, więc jedna stawka z tabeli jest właściwa także przy ewidencji.
        stawka = r.wiersz_tabeli(_TABELA_STAWEK, kod=kody[0], jako=f"wiersz_{kody[0]}").kwota("stawka")
        r.ustal(
            "kilka_stawek",
            "Przepis daje więcej niż jedną stawkę",
            False,
            "Wszystkie punkty mają ten sam wiersz tabeli, więc przepis daje jedną stawkę.",
            (U_12_3,),
        )
        return r.wynik(r.suma("stawka", "Stawka wspólna dla wszystkich punktów", stawka))
    # Punkty z różnymi wierszami to różne rodzaje z własnymi stawkami, nawet gdy stawki wychodzą tyle samo, więc jednej kwoty nie ma.
    r.ustal(
        "kilka_stawek",
        "Przepis daje więcej niż jedną stawkę",
        True,
        "Przy ewidencji każdy rodzaj ma własną stawkę, a punkty mają różne wiersze tabeli, więc jednej stawki nie ma.",
        (U_12_3,),
    )
    return r.wynik()


def wolny_zawod(r: Rachunek, d: DaneZawodu) -> Obliczenie:
    if d.zawod not in {wiersz.kod for wiersz in r.tabela(_TABELA_ZAWODOW).wiersze}:
        raise Odmowa(
            kod="ryczalt.zawod_spoza_listy",
            komunikat="Tego zawodu nie ma na liście wolnych zawodów z art. 4 ust. 1 pkt 11 ustawy o ryczałcie.",
            co_dalej="Wybierz zawód z listy. Inną działalność rozlicz jako zwykłą działalność.",
            pole="zawod",
        )
    if d.zatrudnia_do_istoty_zawodu is None:
        raise Odmowa(
            kod="ryczalt.brak_odpowiedzi_zatrudnienie",
            komunikat="Nie wiadomo, czy zatrudniasz osoby do czynności związanych z istotą zawodu.",
            co_dalej="Odpowiedz tak albo nie.",
            pole="zatrudnia_do_istoty_zawodu",
        )
    r.wiersz_tabeli(_TABELA_ZAWODOW, kod=d.zawod, jako="zawod")
    zatrudnia = d.zatrudnia_do_istoty_zawodu
    if zatrudnia:
        opis = "Zatrudnia osoby do czynności związanych z istotą zawodu, więc nie wykonuje go osobiście."
    else:
        opis = "Wykonuje zawód osobiście, bez zatrudniania do istoty zawodu."
    r.ustal("wolny_zawod", "Działalność jest wolnym zawodem", not zatrudnia, opis, (U_4_1_11,))
    return r.wynik()


def zwolnienie_art10(r: Rachunek, d: DaneZwolnieniaArt10) -> Obliczenie:
    if d.kod in _KODY_DO_LIMITU:
        raise Odmowa(
            kod="ryczalt.zwolnienie_do_limitu",
            komunikat="Ten przychód zwalnia się do limitu w PIT, a nie z ryczałtu.",
            co_dalej="Rozlicz go jako zwolnienie do limitu w PIT.",
            pole="kod",
        )
    if d.kod not in {wiersz.kod for wiersz in r.tabela(_TABELA_ZWOLNIEN).wiersze}:
        raise Odmowa(
            kod="ryczalt.zwolnienie_spoza_art10",
            komunikat="Tego zwolnienia nie ma w art. 10 ustawy o ryczałcie.",
            co_dalej="Sprawdź numer punktu w art. 21 ust. 1 PIT. Ryczałt nie zwalnia przychodu spoza art. 10.",
            pole="kod",
        )
    zero = r.zero("zero", "Zero", "Próg dodatniego przychodu", ())
    przychod = r.dana("przychod", "Przychód", d.przychod, Jednostka.ZL)
    if not r.porownaj("dodatni", "Przychód jest dodatni", przychod, Relacja.WIEKSZE, zero):
        raise Odmowa(
            kod="ryczalt.kwota_niedodatnia",
            komunikat="Kwota musi być większa od zera.",
            co_dalej="Popraw kwotę. Zwrot lub rabat zapisz jako zmniejszenie przychodu.",
            pole="przychod",
        )
    r.wiersz_tabeli(_TABELA_ZWOLNIEN, kod=d.kod, jako="zwolnienie")
    # Zwolnienie z art. 10 obejmuje cały przychód, więc zwolniona kwota to przychód.
    zwolniony = r.dana("zwolniony", "Przychód zwolniony", d.przychod, Jednostka.ZL)
    return r.wynik(zwolniony)


def _kod(punkt: Punkt) -> str:
    match punkt:
        case Punkt.P1 | Punkt.P1B:
            return "1"
        case Punkt.P2:
            return "2"
        case Punkt.P2A:
            return "2a"
        case Punkt.P2B:
            return "2b"
        case Punkt.P3:
            return "3"
        case Punkt.P4:
            return "4"
        # Punkty 5 do 7 nie mają wiersza w tabeli, więc ich kod nie jest w wierszach i bez ewidencji nie podwyższają stawki.
        case Punkt.P5:
            return "5"
        case Punkt.P6:
            return "6"
        case Punkt.P7:
            return "7"
        case Punkt.P8 | Punkt.ZBYCIE_PRAW:
            # Punkt 8 odmawia, a zbycie praw jest odfiltrowane przed odczytem kodów, więc tu nie powinno dojść.
            raise ValueError("Punkt 8 i zbycie praw nie mają kodu stawki zastępczej, to błąd programu.")
        case _:
            assert_never(punkt)


def _wzor_a[D](regula: Regula[D]) -> tuple[Wiersz[D] | Brak, ...]:
    # Ryczałt liczy regułę, a inne formy dostają odmowę z kodem formy.
    okno = Okno(OD, None)
    return (
        Wiersz(gdy=Gdy(opodatkowanie=(Opodatkowanie.RYCZALT,)), regula=regula, okno=okno),
        Brak(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.SKALA, Opodatkowanie.LINIOWY)),
            stan=Stan.NIE_DOTYCZY,
            kod=INNA_FORMA.kod,
            komunikat=INNA_FORMA.komunikat,
            co_dalej=INNA_FORMA.co_dalej,
            okno=okno,
        ),
        Brak(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.U_WSPOLNIKOW,)),
            stan=Stan.NIE_DOTYCZY,
            kod=U_WSPOLNIKA.kod,
            komunikat=U_WSPOLNIKA.komunikat,
            co_dalej=U_WSPOLNIKA.co_dalej,
            okno=okno,
        ),
        Brak(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.CIT, Opodatkowanie.CIT_ESTONSKI)),
            stan=Stan.NIE_DOTYCZY,
            kod=SPOLKA_ZOO.kod,
            komunikat=SPOLKA_ZOO.komunikat,
            co_dalej=SPOLKA_ZOO.co_dalej,
            okno=okno,
        ),
    )


STAWKA_ZASTEPCZA = Wybor(
    klucz="ryczalt.stawka_zastepcza",
    od=OD,
    wiersze=_wzor_a(stawka_zastepcza),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

WOLNY_ZAWOD = Wybor(
    klucz="ryczalt.wolny_zawod",
    od=OD,
    wiersze=_wzor_a(wolny_zawod),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

ZWOLNIENIE_ART10 = Wybor(
    klucz="ryczalt.zwolnienie_art10",
    od=OD,
    wiersze=_wzor_a(zwolnienie_art10),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)
