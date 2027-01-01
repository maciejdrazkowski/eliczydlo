"""Usługa zamknięć ksiąg: zamknięcie i otwarcie księgi za okres oraz odczyt zamknięć.

Funkcje zapisu nie otwierają transakcji. Woła je moduł księgi w swojej transakcji, a straż
`wymagaj_aktywnej` odmawia, gdy jej brak. Każdy zapis idzie do dziennika w tej samej transakcji.
"""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.rdzen import baza_zamkniecie
from eliczydlo.moduly.rdzen.dane_zamkniecie import KsiegaZamykana, Zamkniecie
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.transakcja import wymagaj_aktywnej

KODY_ODMOW: tuple[str, ...] = (
    "rdzen.okres_juz_zamkniety",
    "rdzen.zamkniecie_nieznane",
    "rdzen.zamkniecie_handlowe",
    "rdzen.brak_powodu",
)


def zamknij_ksiege_w_transakcji(
    k: Kontekst,
    ksiega: str,
    okres: Okres,
    suma_kontrolna: str,
    wersja_danych: str,
    obliczenie_id: int | None,
) -> int:
    """Zamyka księgę za okres i zwraca numer zamknięcia. Kolejność miesięcy i sumę kontrolną sprawdza wołający."""
    wymagaj_aktywnej(k.conn, "rdzen.zamknij_ksiege")
    zamykana = KsiegaZamykana(ksiega)
    # Miesiąc i rok mogą być zamknięte razem, więc odmowa dotyczy tylko takiego samego okresu.
    if any(zamkniety.okres == okres for zamkniety in baza_zamkniecie.zamkniecia_czynne(k.conn, zamykana, okres)):
        raise Odmowa(
            kod="rdzen.okres_juz_zamkniety",
            komunikat="Ten okres jest już zamknięty.",
            co_dalej="Odśwież stronę, żeby zobaczyć zamknięcie.",
            pole="okres",
        )
    teraz = k.zegar.teraz()
    zamkniecie_id = baza_zamkniecie.wstaw_zamkniecie(
        k.conn, teraz, zamykana, okres, suma_kontrolna, wersja_danych, obliczenie_id
    )
    dziennik.zapisz(
        k,
        "rdzen.zamkniecie",
        "zamkniecie",
        zamkniecie_id,
        None,
        Zamkniecie(zamkniecie_id, zamykana, okres, suma_kontrolna, wersja_danych, obliczenie_id, teraz),
    )
    return zamkniecie_id


def otworz_ksiege_w_transakcji(k: Kontekst, zamkniecie_id: int, powod: str) -> int:
    """Otwiera księgę przez cofnięcie zamknięcia i zwraca numer wiersza cofającego."""
    wymagaj_aktywnej(k.conn, "rdzen.otworz_ksiege")
    if not powod.strip():
        raise Odmowa(
            kod="rdzen.brak_powodu",
            komunikat="Brakuje powodu.",
            co_dalej="Wpisz krótki powód.",
            pole="powod",
        )
    zamkniecie = baza_zamkniecie.zamkniecie_czynne(k.conn, zamkniecie_id)
    if zamkniecie is None:
        raise Odmowa(
            kod="rdzen.zamkniecie_nieznane",
            komunikat="Nie ma czynnego zamknięcia o tym numerze.",
            co_dalej="Odśwież listę zamknięć.",
            pole="zamkniecie_id",
        )
    # Kontrola księgi idzie przed cofnięciem, żeby użytkownik dostał odmowę, a nie błąd wyzwalacza bazy.
    if zamkniecie.ksiega is KsiegaZamykana.HANDLOWE:
        raise Odmowa(
            kod="rdzen.zamkniecie_handlowe",
            komunikat="Zamkniętych ksiąg handlowych nie otwiera się ponownie.",
            co_dalej="Popraw błąd zapisem w bieżącym roku.",
            pole="zamkniecie_id",
        )
    cofniecie_id = baza_zamkniecie.cofnij_zamkniecie(k.conn, k.zegar.teraz(), zamkniecie_id, powod)
    dziennik.zapisz(k, "rdzen.otwarcie", "zamkniecie", cofniecie_id, zamkniecie, None, powod=powod)
    return cofniecie_id


def czy_zamknieta(k: Kontekst, ksiega: str, dzien: date) -> bool:
    """Czy dzień leży w którymkolwiek czynnym zamknięciu księgi."""
    return len(baza_zamkniecie.zamkniecia_czynne(k.conn, KsiegaZamykana(ksiega), Okres(dzien, dzien))) > 0


def zamkniecia(k: Kontekst, ksiega: str, okres: Okres) -> tuple[Zamkniecie, ...]:
    """Czynne zamknięcia księgi zachodzące na okres, po początku, potem po końcu."""
    return baza_zamkniecie.zamkniecia_czynne(k.conn, KsiegaZamykana(ksiega), okres)
