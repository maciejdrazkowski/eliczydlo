"""Operacje reguł nabywcy ryczałtu: formularze zapisu, zmiany i usunięcia oraz lista reguł.

Liczy i zapisuje `usluga`. Zmiana i usunięcie są czynnościami wiersza listy. Polecenia nie mają daty, więc operacje
nie mają `dzien` ani `dostepnosc`: reguła jest zapisem w tabeli nabywców, niezależnym od wpisów ewidencji.
"""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.ryczalt import usluga
from eliczydlo.moduly.ryczalt.dane_reguly import (
    ListaRegul,
    PokazReguly,
    RegulaPrzychodu,
    UsunRegule,
    ZapiszRegule,
    ZmienRegule,
)
from eliczydlo.moduly.ryczalt.operacje_ewidencja import _NAZWY_PUNKTU, _NAZWY_ZRODLA
from eliczydlo.operacje.deklaracja import (
    CzynnoscWiersza,
    KolumnaWyniku,
    Menu,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
    WynikLista,
)

_COFNIECIE_REGULY = "Regułę zmienisz albo usuniesz na liście."


def _blokada_czynnej(r: RegulaPrzychodu) -> str:
    return "" if r.czynna else "Ta reguła jest już wycofana."


def _zdanie_zapisu(r: RegulaPrzychodu) -> str:
    return f"Reguła dla nabywcy {r.nabywca_kraj} {r.nabywca_numer} jest czynna."


def _zdanie_usuniecia(r: RegulaPrzychodu) -> str:
    return f"Reguła dla nabywcy {r.nabywca_kraj} {r.nabywca_numer} jest wycofana."


type OperacjaZapisu = Operacja[ZapiszRegule, RegulaPrzychodu, Never, Never]
type OperacjaZmiany = Operacja[ZmienRegule, RegulaPrzychodu, Never, Never]
type OperacjaUsuniecia = Operacja[UsunRegule, RegulaPrzychodu, Never, Never]
type OperacjaListy = Operacja[PokazReguly, ListaRegul, RegulaPrzychodu, Never]
type OperacjaRegul = OperacjaZapisu | OperacjaZmiany | OperacjaUsuniecia | OperacjaListy

OPERACJA_ZAPISU: OperacjaZapisu = Operacja(
    klucz="ryczalt.regula_zapisz",
    nazwa="Zapisz regułę nabywcy",
    opis="Stałe źródło i punkt przychodu dla nabywcy. Sprzedaż tego nabywcy nie pyta o punkt.",
    skutek=Skutek.ZAPIS,
    polecenie=ZapiszRegule,
    wykonaj=usluga.zapisz_regule,
    pola=(
        PoleWejscia(nazwa="nabywca_kraj", etykieta="Kraj nabywcy", podpowiedz="Dwie wielkie litery, np. PL."),
        PoleWejscia(nazwa="nabywca_numer", etykieta="Numer nabywcy", podpowiedz="Polski NIP ma 10 cyfr."),
        PoleWejscia(nazwa="zrodlo", etykieta="Źródło przychodu", nazwy=_NAZWY_ZRODLA),
        PoleWejscia(nazwa="punkt", etykieta="Punkt", nazwy=_NAZWY_PUNKTU),
        PoleWejscia(nazwa="powiazany", etykieta="Podmiot powiązany", nieobowiazkowe=True),
    ),
    wynik=WynikKarta(zdanie=_zdanie_zapisu),
    cofniecie=_COFNIECIE_REGULY,
)

OPERACJA_ZMIANY: OperacjaZmiany = Operacja(
    klucz="ryczalt.regula_zmien",
    nazwa="Zmień regułę nabywcy",
    opis="Zmienia źródło, punkt albo powiązanie czynnej reguły. Wpisy ewidencji zostają bez zmian.",
    skutek=Skutek.ZAPIS,
    polecenie=ZmienRegule,
    wykonaj=usluga.zmien_regule,
    pola=(
        PoleWejscia(nazwa="regula_id", etykieta="Reguła", ukryte=True),
        PoleWejscia(nazwa="zrodlo", etykieta="Źródło przychodu", nazwy=_NAZWY_ZRODLA),
        PoleWejscia(nazwa="punkt", etykieta="Punkt", nazwy=_NAZWY_PUNKTU),
        PoleWejscia(nazwa="powiazany", etykieta="Podmiot powiązany", nieobowiazkowe=True),
    ),
    wynik=WynikKarta(zdanie=_zdanie_zapisu),
    cofniecie=_COFNIECIE_REGULY,
)

OPERACJA_USUNIECIA: OperacjaUsuniecia = Operacja(
    klucz="ryczalt.regula_usun",
    nazwa="Usuń regułę nabywcy",
    opis="Wycofuje regułę. Przy następnej sprzedaży tego nabywcy program znów zapyta o punkt.",
    skutek=Skutek.ZAPIS,
    polecenie=UsunRegule,
    wykonaj=usluga.usun_regule,
    pola=(PoleWejscia(nazwa="regula_id", etykieta="Reguła", ukryte=True),),
    wynik=WynikKarta(zdanie=_zdanie_usuniecia),
    cofniecie="Zapisz regułę jeszcze raz.",
)

OPERACJA_LISTY: OperacjaListy = Operacja(
    klucz="ryczalt.reguly",
    nazwa="Reguły nabywców",
    opis="Stałe reguły przychodu według nabywcy. Zaznaczenie „Pokaż wycofane” dokłada reguły wycofane.",
    skutek=Skutek.ODCZYT,
    polecenie=PokazReguly,
    wykonaj=usluga.pokaz_reguly,
    pola=(PoleWejscia(nazwa="wycofane", etykieta="Pokaż wycofane"),),
    wynik=WynikLista(
        kolumny=(
            KolumnaWyniku("nabywca_kraj", "Kraj"),
            KolumnaWyniku("nabywca_numer", "Numer nabywcy"),
            KolumnaWyniku("zrodlo", "Źródło przychodu", nazwy=_NAZWY_ZRODLA),
            KolumnaWyniku("punkt", "Punkt", nazwy=_NAZWY_PUNKTU),
        ),
        pusto="Nie ma reguł nabywców.",
        dodaj="ryczalt.regula_zapisz",
        panel=(KolumnaWyniku("powiazany", "Podmiot powiązany"),),
        czynnosci=(
            CzynnoscWiersza("ryczalt.regula_zmien", (("regula_id", "id"),), _blokada_czynnej),
            CzynnoscWiersza("ryczalt.regula_usun", (("regula_id", "id"),), _blokada_czynnej),
        ),
    ),
    menu=Menu("Ryczałt", 40),
)

OPERACJE_REGULY: tuple[OperacjaRegul, ...] = (
    OPERACJA_LISTY,
    OPERACJA_ZAPISU,
    OPERACJA_ZMIANY,
    OPERACJA_USUNIECIA,
)
