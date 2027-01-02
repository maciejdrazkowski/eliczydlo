"""Ekran zmiany danych firmy: formularz `rdzen.firma_zmien` i pod nim sekcja „Zmiany w firmie”.

Formularz bierze pola z tej samej operacji, którą wykonuje zapis, więc ekran nie ma własnej listy pól. Wiersze zmian
układa operacja `rdzen.firma_zmiany`, a czynności wiersza (wycofanie i powód, dlaczego go nie ma) bierze z jej
deklaracji. Wspólny szablon `ekrany/firma_dane.html` składa formularz, listę i odnotowanie wniosku, a ekran niczego nie liczy.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, cast

from eliczydlo.moduly.rdzen import usluga_firma, usluga_zmiany_firmy
from eliczydlo.moduly.rdzen.dane_zmiany_firmy import PokazZmiany
from eliczydlo.operacje.deklaracja import WynikLista
from eliczydlo.strona.ekrany import Ekran, WidokEkranu
from eliczydlo.strona.widok import Czynnosc, Komorka, Kolumna, RodzajCzynnosci, Tabela

if TYPE_CHECKING:
    from collections.abc import Callable

    from eliczydlo.moduly.rdzen.dane_zmiany_firmy import ListaZmian, WierszZmiany
    from eliczydlo.silnik.kontekst import Kontekst
    from eliczydlo.strona.ekrany import StanEkranu
    from eliczydlo.strona.widok import Formularz, Komunikat

OPERACJA_ZMIANY_FIRMY = "rdzen.firma_zmien"
OPERACJA_LISTY_ZMIAN = "rdzen.firma_zmiany"
OPERACJA_WYCOFANIA_ZMIANY = "rdzen.firma_zmiane_wycofaj"
OPERACJA_ODNOTUJ_WNIOSEK = "rdzen.zlozenie_odnotuj"
# Kolumna, w której stoi odsyłacz „Wycofaj” albo powód, dlaczego zmiany nie da się wycofać
_KLUCZ_KOLUMNY_WYCOFANIA = "wycofanie"


@dataclass(frozen=True, slots=True)
class EkranFirmaDane:
    # Dane szablonu `ekrany/firma_dane.html`; `baza.html` czyta `komunikat`
    tytul: str
    zdanie: str
    formularz: Formularz
    zmiany: Tabela
    odnotuj: Czynnosc
    komunikat: Komunikat | None = None


def _tabela_zmian(stan: StanEkranu, lista: ListaZmian) -> Tabela:
    # Kolumny, daty i pusta lista idą z operacji listy; ekran dokłada tylko kolumnę wycofania
    from eliczydlo.strona.operacje import tabela_operacji

    op = stan.rejestr.operacja(OPERACJA_LISTY_ZMIAN)
    wynik = cast("WynikLista[WierszZmiany]", op.wynik)
    tabela = tabela_operacji(op, lista, (), stan.rejestr)
    zmiany = {str(zmiana.id): zmiana for zmiana in lista.wiersze}
    # Powód braku odsyłacza układa czynność wiersza w operacji, więc ekran go tylko przepisuje
    blokada: Callable[[WierszZmiany], str] = wynik.czynnosci[0].blokada
    wiersze = []
    for wiersz in tabela.wiersze:
        # Odsyłacz wycofania stoi w osobnej komórce, bo adres wiersza prowadziłby wtedy pierwszą komórkę
        if wiersz.adres:
            komorka = Komorka(tekst="Wycofaj", adres=wiersz.adres)
        else:
            komorka = Komorka(tekst=blokada(zmiany[wiersz.id]))
        wiersze.append(replace(wiersz, adres="", komorki=(*wiersz.komorki, komorka)))
    kolumny = (*tabela.kolumny, Kolumna(klucz=_KLUCZ_KOLUMNY_WYCOFANIA, naglowek="Czynność"))
    return replace(tabela, kolumny=kolumny, wiersze=tuple(wiersze))


def _z_zapisanych_pkd(k: Kontekst, stan: StanEkranu) -> StanEkranu:
    # Pierwsze wejście pokazuje zapisane dodatkowe kody PKD. Bez tego pusta tabela znaczyłaby „usuń wszystkie”.
    if stan.wartosci:
        return stan
    biezace = usluga_firma.biezace_formularz(k)
    # Pozycje tabeli numeruje się od 0 bez przerw, tak jak przyjmuje je wejście (`_pozycje` w `wejscie_danych`)
    wartosci = tuple(
        (f"pkd_pozostale.{nr}.kod", pozycja.kod) for nr, pozycja in enumerate(biezace.pkd_pozostale)
    )
    return replace(stan, wartosci=wartosci)


def _widok(k: Kontekst, stan: StanEkranu) -> WidokEkranu:
    # Import w czasie pracy: `strona.operacje` importuje pakiet `strona.ekrany`, więc na poziomie modułu byłby cykl
    from eliczydlo.strona.dzialy import adres_operacji
    from eliczydlo.strona.operacje import formularz_operacji
    from eliczydlo.strona.przeklad import formularz_z_odmowa

    stan = _z_zapisanych_pkd(k, stan)
    op = stan.rejestr.operacja(OPERACJA_ZMIANY_FIRMY)
    formularz = formularz_operacji(k, op, stan)
    komunikat = stan.komunikat
    if stan.odmowy:
        formularz, komunikat = formularz_z_odmowa(formularz, stan.odmowy)
    lista = usluga_zmiany_firmy.zmiany_firmy(k, PokazZmiany())
    return WidokEkranu(
        szablon="ekrany/firma_dane.html",
        dane=EkranFirmaDane(
            tytul=op.nazwa,
            zdanie=op.opis,
            formularz=formularz,
            zmiany=_tabela_zmian(stan, lista),
            odnotuj=Czynnosc(
                etykieta="Odnotuj wniosek",
                adres=adres_operacji(OPERACJA_ODNOTUJ_WNIOSEK),
                rodzaj=RodzajCzynnosci.ODSYLACZ,
            ),
            komunikat=komunikat,
        ),
    )


EKRAN_FIRMA_DANE = Ekran(
    adres="/firma/dane",
    nazwa="Zmień dane firmy",
    operacje=(OPERACJA_ZMIANY_FIRMY, OPERACJA_LISTY_ZMIAN, OPERACJA_WYCOFANIA_ZMIANY),
    widok=_widok,
)
