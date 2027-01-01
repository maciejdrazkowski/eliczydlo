"""Czytnik wartości ze starej bazy: data, liczba całkowita, kwota w złotych i kurs.

Stara baza nie zawsze pilnuje typu i zakresu kolumny, bo wiele z nich ma tylko `NOT NULL` albo `GLOB`.
Zła wartość nie może przerwać przenoszenia, bo wtedy nie widać pozostałych wierszy. Czytnik zgłasza ją
jako `ZlaWartosc`, a `wiersz` zamienia to w odmowę tego jednego wiersza, po czym przenoszenie idzie dalej
i raport pokazuje wszystkie złe wiersze naraz. Odmowa blokuje przełączenie, więc częściowo zapisany wiersz
nie trafia do pracy.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from eliczydlo.przeniesienie.cel import Cel, Pochodzenie
from eliczydlo.przeniesienie.kwoty import na_gr
from eliczydlo.silnik.odmowa import Odmowa

# Zła wartość to wpis, którego nie da się zapisać, czyli zapis odrzucony.
KOD_ZLA_WARTOSC = "przeniesienie.zapis_odrzucony"
# Zły format w config.toml: odmowa z nazwą pola, nie wpis starej bazy.
KOD_ZLA_KONFIGURACJI = "przeniesienie.zla_konfiguracja"
_DATA = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_RACHUNEK_NRB = re.compile(r"[0-9]{26}")
_RACHUNEK_PL = re.compile(r"PL[0-9]{26}")
_RACHUNEK_OBCY = re.compile(r"[A-Z0-9]{15,34}")
_ZNAKI_ROZDZIELAJACE = re.compile(r"[\s.\-]")


class ZlaWartosc(Exception):
    """Wartość ze starej bazy, której nowy układ nie przyjmie. Zamienia ją w odmowę `wiersz`."""

    def __init__(self, pole: str, wartosc: object, oczekiwano: str, kod: str = KOD_ZLA_WARTOSC) -> None:
        super().__init__(pole)
        self.pole = pole
        self.wartosc = wartosc
        self.oczekiwano = oczekiwano
        self.kod = kod


def tekst(wartosc: object) -> str | None:
    return _tekst_pola("tekst", wartosc)


def _tekst_pola(pole: str, wartosc: object) -> str | None:
    # Tekst zapisany jako BLOB wraca z bazy jako bajty, a `str` pokazałby go jako `b'...'`.
    if isinstance(wartosc, bytes):
        try:
            return wartosc.decode("utf-8")
        except UnicodeDecodeError:
            # Uszkodzonych bajtów nie zamieniamy na znaki zastępcze, bo zmieniony tekst wszedłby do ksiąg po cichu.
            raise ZlaWartosc(pole, wartosc, "tekst w UTF-8") from None
    return None if wartosc is None else str(wartosc)


def data(pole: str, wartosc: object) -> date:
    napis = _tekst_pola(pole, wartosc)
    if napis is None or not _DATA.fullmatch(napis):
        raise ZlaWartosc(pole, wartosc, "data RRRR-MM-DD")
    try:
        return date.fromisoformat(napis)
    except ValueError:
        # `GLOB` w starej bazie przepuszcza 2026-13-45, więc dzień poza kalendarzem sprawdzamy tutaj.
        raise ZlaWartosc(pole, wartosc, "data RRRR-MM-DD") from None


def calkowita(pole: str, wartosc: object) -> int:
    if isinstance(wartosc, bool) or not isinstance(wartosc, int):
        raise ZlaWartosc(pole, wartosc, "liczba całkowita")
    return wartosc


def calkowita_lub_brak(pole: str, wartosc: object) -> int | None:
    return None if wartosc is None else calkowita(pole, wartosc)


def nip_konfiguracji(pole: str, wartosc: object) -> str | None:
    """NIP z configu: dziesięć cyfr, jak CHECK w `podmiot` (migracja 0001). Inny kształt to zła wartość pola."""
    if wartosc is None:
        return None
    # NIP w configu to tekst. Liczba zabrałaby zera wiodące, a lista NIP też wymaga tekstu.
    if not isinstance(wartosc, str) or len(wartosc) != 10 or not wartosc.isdigit() or not wartosc.isascii():
        raise ZlaWartosc(pole, wartosc, "dziesięć cyfr NIP w cudzysłowie", kod=KOD_ZLA_KONFIGURACJI)
    return wartosc


def data_konfiguracji(pole: str, wartosc: object) -> date | None:
    """Data z configu. TOML daje `date` albo tekst RRRR-MM-DD; inny zapis to zła wartość, a nie zgadywanie."""
    if wartosc is None:
        return None
    if isinstance(wartosc, date) and not isinstance(wartosc, datetime):
        return wartosc
    napis = _tekst_pola(pole, wartosc)
    if napis is None or not _DATA.fullmatch(napis):
        raise ZlaWartosc(pole, wartosc, "data RRRR-MM-DD", kod=KOD_ZLA_KONFIGURACJI)
    try:
        return date.fromisoformat(napis)
    except ValueError:
        raise ZlaWartosc(pole, wartosc, "data RRRR-MM-DD", kod=KOD_ZLA_KONFIGURACJI) from None


def lista_nip_konfiguracji(pole: str, wartosc: object) -> list[str]:
    """Lista NIP z configu: tablica tekstów po dziesięć cyfr. Liczba zamiast tekstu to zły typ, nie NIP."""
    if not isinstance(wartosc, list):
        raise ZlaWartosc(pole, wartosc, "lista tekstów po dziesięć cyfr NIP", kod=KOD_ZLA_KONFIGURACJI)
    wynik: list[str] = []
    for element in wartosc:
        if not isinstance(element, str) or len(element) != 10 or not element.isdigit() or not element.isascii():
            raise ZlaWartosc(pole, element, "dziesięć cyfr NIP", kod=KOD_ZLA_KONFIGURACJI)
        wynik.append(element)
    return wynik


def bool_konfiguracji(pole: str, wartosc: object) -> bool:
    """Wartość logiczna z configu. `1` ani `"tak"` nie są prawdą: to zły typ w TOML."""
    if not isinstance(wartosc, bool):
        raise ZlaWartosc(pole, wartosc, "true albo false", kod=KOD_ZLA_KONFIGURACJI)
    return wartosc


def tekst_konfiguracji(pole: str, wartosc: object) -> str | None:
    """Tekst z configu: napis albo liczba całkowita. Brak to `None`, a lista, tabela, logiczna albo ułamek to zły typ."""
    if wartosc is None:
        return None
    if isinstance(wartosc, bool) or not isinstance(wartosc, str | int):
        raise ZlaWartosc(pole, wartosc, "tekst albo liczba", kod=KOD_ZLA_KONFIGURACJI)
    return str(wartosc)


def numer_1_99(pole: str, wartosc: object) -> int | None:
    """Numer dokumentu w `zlozenie` ma CHECK `BETWEEN 1 AND 99` (migracja 0127). Poza zakresem to zła wartość."""
    numer = calkowita_lub_brak(pole, wartosc)
    if numer is not None and not 1 <= numer <= 99:
        raise ZlaWartosc(pole, wartosc, "liczba od 1 do 99")
    return numer


def kwota_gr_lub_brak(pole: str, wartosc: object) -> int | None:
    """Kwota w groszach albo `None`, gdy brak. Kwotę nieczytelną zgłasza z kodem z `kwoty`."""
    if wartosc is None:
        return None
    try:
        return na_gr(_tekst_pola(pole, wartosc))
    except Odmowa as odmowa:
        raise ZlaWartosc(pole, wartosc, "kwota w złotych", kod=odmowa.kod) from None


def klucz_rachunku(napis: str | None) -> str | None:
    """Klucz numeru rachunku do porównań, ten sam dla zapisu z wyciągu i z kartoteki. `None`, gdy to nie numer.

    Wyciąg zapisuje numer ze spacjami, kropkami albo myślnikami, czasem z ukośnikiem na początku (`/PL...`)
    albo z sufiksem waluty (`PL.../PLN`). Kartoteka trzyma sam numer. Klucz to wielkie litery bez tych znaków
    i bez sufiksu: polski numer 26 cyfr dostaje prefiks PL, a obcy IBAN zostaje bez zmian.
    """
    if napis is None:
        return None
    numer = napis.strip().lstrip("/").split("/", 1)[0]
    znaki = _ZNAKI_ROZDZIELAJACE.sub("", numer).upper()
    if _RACHUNEK_NRB.fullmatch(znaki):
        return "PL" + znaki
    if _RACHUNEK_PL.fullmatch(znaki):
        return znaki
    if _RACHUNEK_OBCY.fullmatch(znaki) and not znaki.startswith("PL"):
        return znaki
    return None


def rachunek_wlasny(pole: str, wartosc: object) -> str:
    """Numer rachunku własnego z wyciągu w postaci klucza. Brak numeru to zła wartość wiersza, a nie pusty klucz."""
    klucz = klucz_rachunku(_tekst_pola(pole, wartosc))
    if klucz is None:
        raise ZlaWartosc(pole, wartosc, "numer rachunku: 26 cyfr po PL albo IBAN")
    return klucz


def kurs(pole: str, wartosc: object) -> Decimal:
    """Kurs jako liczba dziesiętna. Tekst, który nie jest liczbą, nie ma porównywalnej wartości."""
    napis = _tekst_pola(pole, wartosc)
    if napis is None:
        raise ZlaWartosc(pole, wartosc, "liczba dziesiętna")
    try:
        wynik = Decimal(napis)
    except InvalidOperation:
        raise ZlaWartosc(pole, wartosc, "liczba dziesiętna") from None
    if not wynik.is_finite():
        raise ZlaWartosc(pole, wartosc, "liczba dziesiętna")
    return wynik


@contextmanager
def konfiguracja(c: Cel, klucz: str) -> Iterator[None]:
    """Blok jednego klucza configu. Zły format staje się odmową z nazwą pola, wartością i co_dalej.

    Config nie jest wierszem starej bazy, więc odmowa nie ma numeru wiersza, tylko nazwę klucza.
    """
    try:
        yield
    except ZlaWartosc as blad:
        c.odmowa(
            blad.kod,
            (Pochodzenie("config", klucz),),
            f"Config: pole {klucz} ma wartość {blad.wartosc!r}, a oczekiwano: {blad.oczekiwano}. "
            "Firma nie przenosi się, dopóki ta wartość nie jest poprawna.",
            f"Popraw {klucz} w config.toml i ponów przeniesienie. Stary plik zostaje bez zmian.",
        )


@contextmanager
def wiersz_starej(c: Cel, tabela: str, klucz: object) -> Iterator[None]:
    """Blok jednego wiersza starej bazy. Zła wartość w bloku staje się odmową tego wiersza i blok się kończy.

    Inne wiersze idą dalej, więc raport pokazuje wszystkie złe wiersze naraz, a nie tylko pierwszy.
    Nazwa nie jest `wiersz`, bo w modułach są zmienne o tej nazwie i przesłoniłyby funkcję.
    """
    try:
        yield
    except ZlaWartosc as blad:
        c.odmowa(
            blad.kod,
            (Pochodzenie(tabela, str(klucz)),),
            f"Wiersz {tabela} nr {klucz}: pole {blad.pole} ma wartość {blad.wartosc!r}, "
            f"a oczekiwano: {blad.oczekiwano}. Wiersz nie trafia do nowej bazy.",
            "Popraw ten wiersz w starym programie i ponów przeniesienie. Stary plik zostaje bez zmian.",
        )
