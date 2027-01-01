"""Dane autoryzujące zeznania do wysyłki: osoba czytana z `Podmiot1` dokumentu, przychód podaje wołający.

Dzięki temu dane autoryzujące zgadzają się z dokumentem, który bramka przyjmuje.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation

from lxml import etree

from eliczydlo.moduly.pit.bramka_edeklaracje import korzen_deklaracji, nazwa_lokalna
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.porty import DaneAutoryzujace

_WZORZEC_NIP = re.compile(r"^[1-9]((\d[1-9])|([1-9]\d))\d{7}$")
_WZORZEC_PESEL = re.compile(r"^\d{11}$")
_MAX_IMIE = 30
_MAX_NAZWISKO = 81
_NAJSTARSZA_DATA = date(1900, 1, 1)
# Kwota w bramce ma najwyżej 16 cyfr razem z groszami.
_MAX_CYFR_KWOTY = 16
_KOD_DANE = "pit.wysylka_dane_podatnika"
_KOD_PRZYCHOD = "pit.przychod_autoryzacji_zly"


def dane_autoryzujace(xml: bytes, przychod: Decimal) -> DaneAutoryzujace:
    """Dane autoryzujące z `Podmiot1` zeznania i przychód z zeznania albo rocznego obliczenia.

    Dokument, który nie jest zeznaniem albo już je ma, to błąd programu. Brakujące albo złe dane osoby
    i zły przychód to odmowa, która nazywa pole, ale nie pokazuje jego wartości.
    """
    korzen = korzen_deklaracji(xml)
    if not _przychod_poprawny(przychod):
        raise Odmowa(
            kod=_KOD_PRZYCHOD,
            komunikat="Przychód w danych autoryzujących nie jest poprawną kwotą.",
            co_dalej="Podaj przychód nieujemny, z najwyżej dwoma miejscami po przecinku.",
            pole="przychod",
        )
    podmiot = _znajdz_podmiot(korzen)
    typ, identyfikator = _identyfikator(podmiot)
    return DaneAutoryzujace(
        typ_identyfikatora=typ,
        identyfikator=identyfikator,
        imie=_wymagane(podmiot, "ImiePierwsze", _MAX_IMIE),
        nazwisko=_wymagane(podmiot, "Nazwisko", _MAX_NAZWISKO),
        data_urodzenia=_data_urodzenia(podmiot),
        przychod=przychod,
    )


def _przychod_poprawny(kwota: Decimal) -> bool:
    # Liczba nieskończona albo ujemna nie jest kwotą przychodu. Zaokrąglenie wymaga precyzji kontekstu,
    # więc liczba zbyt duża dla niej nie może przejść dalej jako poprawna.
    if not kwota.is_finite() or kwota < 0:
        return False
    try:
        zaokraglona = kwota.quantize(Decimal("0.01"))
    except InvalidOperation:
        return False
    return kwota == zaokraglona and len(zaokraglona.as_tuple().digits) <= _MAX_CYFR_KWOTY


def _znajdz_podmiot(korzen: etree._Element) -> etree._Element:
    # Podmiot1 może być zagnieżdżony, więc szukamy go w całym dokumencie, a nie tylko wśród dzieci korzenia.
    for element in korzen.iter():
        if nazwa_lokalna(element.tag) == "Podmiot1":
            return element
    raise ValueError("Zeznanie nie ma elementu Podmiot1; to błąd programu.")


def _tekst(podmiot: etree._Element, nazwa: str) -> str | None:
    for element in podmiot.iter():
        if nazwa_lokalna(element.tag) == nazwa:
            tekst = str(element.text or "").strip()
            return tekst or None
    return None


def _odmowa_dane(pole: str, komunikat: str) -> Odmowa:
    return Odmowa(
        kod=_KOD_DANE,
        komunikat=komunikat,
        co_dalej="Uzupełnij dane podatnika i złóż zeznanie ponownie.",
        pole=pole,
    )


def _identyfikator(podmiot: etree._Element) -> tuple[str, str]:
    nip = _tekst(podmiot, "NIP")
    pesel = _tekst(podmiot, "PESEL")
    if nip is not None and pesel is None:
        if _WZORZEC_NIP.match(nip) is None:
            raise _odmowa_dane("NIP", "NIP w danych podatnika ma niepoprawny format.")
        return "NIP", nip
    if pesel is not None and nip is None:
        if _WZORZEC_PESEL.match(pesel) is None:
            raise _odmowa_dane("PESEL", "PESEL w danych podatnika ma niepoprawny format.")
        return "PESEL", pesel
    raise _odmowa_dane("identyfikator", "Podmiot1 ma mieć dokładnie jeden identyfikator: NIP albo PESEL.")


def _wymagane(podmiot: etree._Element, nazwa: str, maks: int) -> str:
    tekst = _tekst(podmiot, nazwa)
    if tekst is None or len(tekst) > maks:
        raise _odmowa_dane(nazwa, f"Pole {nazwa} danych podatnika musi mieć od 1 do {maks} znaków.")
    return tekst


def _data_urodzenia(podmiot: etree._Element) -> date:
    tekst = _tekst(podmiot, "DataUrodzenia")
    if tekst is None:
        raise _odmowa_dane("DataUrodzenia", "Brakuje daty urodzenia w danych podatnika.")
    try:
        data = date.fromisoformat(tekst)
    except ValueError:
        raise _odmowa_dane("DataUrodzenia", "Data urodzenia w danych podatnika nie jest datą ISO.") from None
    if data < _NAJSTARSZA_DATA:
        raise _odmowa_dane("DataUrodzenia", "Data urodzenia w danych podatnika jest wcześniejsza niż 1900-01-01.")
    return data
