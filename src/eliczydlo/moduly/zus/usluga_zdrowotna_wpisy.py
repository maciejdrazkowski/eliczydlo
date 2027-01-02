"""Zapis kwot i oświadczeń składki zdrowotnej właściciela do rdzenia: sprawdza okres i kwotę, a zapis i cofnięcie robi rdzeń."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.rdzen import usluga_osoby, usluga_zapisy
from eliczydlo.moduly.zus.dane_zdrowotna import (
    NAZWY_KWOT,
    NAZWY_OSWIADCZEN,
    RODZAJ_WPISOW,
    KodKwoty,
    KodOswiadczenia,
    WpisZdrowotnej,
    ZapiszKwoteZdrowotnej,
    ZapiszOswiadczenieZdrowotnej,
)
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres


def zapisz_kwote(k: Kontekst, p: ZapiszKwoteZdrowotnej) -> WpisZdrowotnej:
    osoba = _imie_nazwisko(k, p.osoba_id)
    if p.kwota < 0:
        raise Odmowa(
            kod="zus.zdrowotna_kwota_ujemna",
            komunikat="Kwota nie może być ujemna.",
            co_dalej="Wpisz zero albo kwotę dodatnią.",
            pole="kwota",
        )
    if not _okres_kwoty_poprawny(p.kod, p.okres):
        raise Odmowa(
            kod="zus.zdrowotna_okres_wpisu",
            komunikat="Ten wpis dotyczy pełnych miesięcy albo całego roku.",
            co_dalej="Popraw początek i koniec okresu.",
            pole="okres",
        )
    wpis_id = usluga_zapisy.wpisz_kwote(
        k, RODZAJ_WPISOW, p.kod.name.lower(), p.okres, p.kwota, p.zrodlo, p.osoba_id
    )
    nazwa = NAZWY_KWOT[p.kod].lower()
    zdanie = f"Zapisano {nazwa} za {_okres_tekst(p.okres)}, {osoba}: {kwota_tekst(p.kwota)} zł."
    return WpisZdrowotnej(id=wpis_id, zdanie=zdanie)


def zapisz_oswiadczenie(k: Kontekst, p: ZapiszOswiadczenieZdrowotnej) -> WpisZdrowotnej:
    osoba = _imie_nazwisko(k, p.osoba_id)
    if p.kod is KodOswiadczenia.PRZYCHOD_POPRZEDNIEGO_ROKU and not _caly_rok(p.okres):
        raise Odmowa(
            kod="zus.zdrowotna_poprzedni_rok_okres",
            komunikat="Ten wybór działa przez cały rok kalendarzowy.",
            co_dalej="Podaj okres od 1 stycznia do 31 grudnia.",
            pole="okres",
        )
    if not _okres_oswiadczenia_poprawny(p.kod, p.okres):
        raise Odmowa(
            kod="zus.zdrowotna_okres_wpisu",
            komunikat="Ten wpis dotyczy pełnych miesięcy albo całego roku.",
            co_dalej="Popraw początek i koniec okresu.",
            pole="okres",
        )
    odpowiedz = "tak" if p.wartosc else "nie"
    wpis_id = usluga_zapisy.zapisz_oswiadczenie(
        k, RODZAJ_WPISOW, p.kod.name.lower(), p.okres, odpowiedz, p.data_oswiadczenia, p.osoba_id
    )
    nazwa = NAZWY_OSWIADCZEN[p.kod].lower()
    zdanie = f"Zapisano oświadczenie: {nazwa} za {_okres_tekst(p.okres)}, {osoba}: {odpowiedz}."
    return WpisZdrowotnej(id=wpis_id, zdanie=zdanie)


def _okres_kwoty_poprawny(kod: KodKwoty, okres: Okres) -> bool:
    # Zasiłek macierzyński wpisuje się za ciąg pełnych miesięcy, a pozostałe kwoty za jeden pełny miesiąc.
    if kod is KodKwoty.ZASILEK_MACIERZYNSKI:
        return _pelne_miesiace(okres)
    return okres == Okres.miesiac(okres.od.year, okres.od.month)


def _okres_oswiadczenia_poprawny(kod: KodOswiadczenia, okres: Okres) -> bool:
    if kod in (KodOswiadczenia.INNE_DZIALALNOSCI, KodOswiadczenia.JEDYNY_TYTUL):
        return _pelne_miesiace(okres)
    return _caly_rok(okres)


def _pelne_miesiace(okres: Okres) -> bool:
    return okres.od.day == 1 and okres.do == Okres.miesiac(okres.do.year, okres.do.month).do


def _caly_rok(okres: Okres) -> bool:
    return okres == Okres.rok(okres.od.year)


def _okres_tekst(okres: Okres) -> str:
    if okres == Okres.miesiac(okres.od.year, okres.od.month):
        return f"{okres.od:%m.%Y}"
    return f"{okres.od:%d.%m.%Y} do {okres.do:%d.%m.%Y}"


def _imie_nazwisko(k: Kontekst, osoba_id: int) -> str:
    for osoba in usluga_osoby.osoby(k, None):
        if osoba.id == osoba_id:
            return f"{osoba.imie} {osoba.nazwisko}"
    raise Odmowa(
        kod="zus.brak_osoby",
        komunikat="Nie ma takiej osoby w kartotece.",
        co_dalej="Wybierz osobę z listy.",
        pole="osoba_id",
    )
