"""Ekran „O programie”: wersja, folder danych, plik ustawień, folder logów i baza, z przyciskami kopiowania.

Dane bierze usługa `rdzen.o_programie`, ekran tylko układa je w pary. Przyciski „Otwórz folder” stoją tylko tam,
gdzie program może otworzyć folder. Na serwerze widać sam tekst.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from eliczydlo.moduly.rdzen import usluga_o_programie
from eliczydlo.moduly.rdzen.dane_o_programie import OProgramie, PokazOProgramie
from eliczydlo.operacje.deklaracja import Menu
from eliczydlo.strona.ekrany import Ekran, WidokEkranu
from eliczydlo.strona.jezyk import odmiana
from eliczydlo.strona.widok import Czynnosc, Komunikat, Para, RodzajCzynnosci

if TYPE_CHECKING:
    from eliczydlo.silnik.kontekst import Kontekst
    from eliczydlo.strona.ekrany import StanEkranu

OPERACJA = "rdzen.o_programie"
_OTWORZ = (("dane", "Otwórz folder bazy"), ("ustawienia", "Otwórz folder ustawień"), ("logi", "Otwórz folder logów"))


@dataclass(frozen=True, slots=True)
class EkranOProgramie:
    # Dane szablonu `ekrany/o_programie.html`; `baza.html` czyta `komunikat`
    pary: tuple[Para, ...]
    czynnosci: tuple[Czynnosc, ...]
    komunikat: Komunikat | None = None


def _bajty(rozmiar: int) -> str:
    return odmiana(rozmiar, "bajt", "bajty", "bajtów")


def _pary(o: OProgramie) -> tuple[Para, ...]:
    # Kopiowanie tylko przy ścieżkach. Tekst o dzienniku systemowym nie jest ścieżką, więc nie ma przycisku
    return (
        Para("Wersja", o.wersja),
        Para("Folder danych", o.katalog_danych, kopiuj=o.katalog_danych),
        Para("Plik ustawień", o.plik_ustawien, kopiuj=o.plik_ustawien),
        Para("Folder logów", o.katalog_logow, kopiuj=o.katalog_logow if o.mozna_otworzyc else ""),
        Para("Baza", o.baza, kopiuj=o.baza),
        Para("Rozmiar bazy", _bajty(o.rozmiar_bazy)),
    )


def _czynnosci(o: OProgramie) -> tuple[Czynnosc, ...]:
    if not o.mozna_otworzyc:
        return ()
    return tuple(
        Czynnosc(etykieta=etykieta, adres=f"/o-programie/otworz/{miejsce}", rodzaj=RodzajCzynnosci.ODCZYT)
        for miejsce, etykieta in _OTWORZ
    )


def _widok(k: Kontekst, _stan: StanEkranu) -> WidokEkranu:
    o = usluga_o_programie.o_programie(k, PokazOProgramie())
    return WidokEkranu(
        szablon="ekrany/o_programie.html",
        dane=EkranOProgramie(pary=_pary(o), czynnosci=_czynnosci(o)),
    )


EKRAN = Ekran(
    adres="/o-programie",
    nazwa="O programie",
    operacje=(OPERACJA,),
    widok=_widok,
    menu=Menu("Ustawienia", 90),
)
