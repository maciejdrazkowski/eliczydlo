"""Ekran „Zgłoszenie do ZUS”: formularz podglądu, pod nim tekst zgłoszenia i formularz odnotowania złożenia.

Ekran niczego nie liczy. Tekst składa operacja `place.zgloszenie_pokaz` z wartości formularza, a odnotowanie idzie
operacją `place.zgloszenie_odnotuj`. Bez numeru umowy i rodzaju ekran nie pokazuje podglądu.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from eliczydlo.moduly.place.dane_odnotowanie import TekstZgloszenia
from eliczydlo.operacje.deklaracja import Menu
from eliczydlo.operacje.wejscie_danych import FormyDaty, z_tekstow
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.strona.ekrany import Ekran, WidokEkranu
from eliczydlo.strona.widok import Para

if TYPE_CHECKING:
    from eliczydlo.operacje.rejestr import OperacjaRejestru
    from eliczydlo.silnik.kontekst import Kontekst
    from eliczydlo.strona.ekrany import StanEkranu
    from eliczydlo.strona.widok import Formularz, Komunikat

NAZWA = "Zgłoszenie do ZUS"
ADRES = "/place/zgloszenie"
OPERACJA_POKAZ = "place.zgloszenie_pokaz"
OPERACJA_ODNOTUJ = "place.zgloszenie_odnotuj"
OPERACJA_COFNIJ = "place.zgloszenie_odnotowanie_cofnij"
# Bez tych pól podgląd nie ma czego złożyć, więc ekran go nie pokazuje i nie zgłasza odmowy.
_POLA_PODGLADU = ("umowa_id", "rodzaj")
_ZDANIE_BEZ_PODGLADU = "Wpisz numer umowy i rodzaj zgłoszenia, żeby zobaczyć tekst."


@dataclass(frozen=True, slots=True)
class PodgladZgloszenia:
    tytul: str
    pola: tuple[Para, ...]
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class EkranZgloszenia:
    # Dane szablonu `ekrany/place_zgloszenie.html`; `baza.html` czyta `komunikat`
    tytul: str
    zdanie: str
    pokaz: Formularz
    podglad: PodgladZgloszenia | None
    podglad_odmowa: Komunikat | None
    zdanie_bez_podgladu: str
    odnotuj: Formularz
    komunikat: Komunikat | None


def _podglad_z_tekstu(tekst: TekstZgloszenia) -> PodgladZgloszenia:
    return PodgladZgloszenia(
        tytul=tekst.tytul,
        pola=tuple(Para(etykieta=pole.nazwa, wartosc=pole.wartosc) for pole in tekst.pola),
        uwagi=tekst.uwagi,
    )


def _podglad(k: Kontekst, op: OperacjaRejestru, teksty: dict[str, str]) -> tuple[PodgladZgloszenia | None, Komunikat | None]:
    # Odmowa przy złej wartości pola wraca jako komunikat przy podglądzie, a nie zamiast całego ekranu
    from eliczydlo.strona.przeklad import komunikat_z_odmowy

    if any(not teksty.get(pole, "").strip() for pole in _POLA_PODGLADU):
        return None, None
    nazwy = {pole.nazwa for pole in op.pola}
    wejscie = {nazwa: tekst for nazwa, tekst in teksty.items() if nazwa in nazwy and tekst.strip()}
    polecenie = z_tekstow(op, wejscie, {}, FormyDaty.KALENDARZ)
    if isinstance(polecenie, tuple):
        return None, komunikat_z_odmowy(polecenie[0])
    try:
        tekst = op.wykonaj(k, polecenie)
    except Odmowa as odmowa:
        return None, komunikat_z_odmowy(odmowa.opis())
    return _podglad_z_tekstu(tekst), None


def widok(k: Kontekst, stan: StanEkranu) -> WidokEkranu:
    # Import w czasie pracy: `strona.operacje` importuje pakiet `strona.ekrany`, więc na poziomie modułu byłby cykl
    from eliczydlo.strona.operacje import formularz_operacji
    from eliczydlo.strona.przeklad import formularz_z_odmowa

    op_pokaz = stan.rejestr.operacja(OPERACJA_POKAZ)
    op_odnotuj = stan.rejestr.operacja(OPERACJA_ODNOTUJ)
    podglad, podglad_odmowa = _podglad(k, op_pokaz, dict(stan.wartosci))
    odnotuj = formularz_operacji(k, op_odnotuj, stan)
    komunikat = stan.komunikat
    if stan.odmowy:
        odnotuj, komunikat = formularz_z_odmowa(odnotuj, stan.odmowy)
    return WidokEkranu(
        szablon="ekrany/place_zgloszenie.html",
        dane=EkranZgloszenia(
            tytul=NAZWA,
            zdanie=op_pokaz.opis,
            pokaz=formularz_operacji(k, op_pokaz, stan),
            podglad=podglad,
            podglad_odmowa=podglad_odmowa,
            zdanie_bez_podgladu=_ZDANIE_BEZ_PODGLADU,
            odnotuj=odnotuj,
            komunikat=komunikat,
        ),
    )


EKRAN = Ekran(
    adres=ADRES,
    nazwa=NAZWA,
    operacje=(OPERACJA_POKAZ, OPERACJA_ODNOTUJ, OPERACJA_COFNIJ),
    widok=widok,
    menu=Menu("Płace", 55),
)
