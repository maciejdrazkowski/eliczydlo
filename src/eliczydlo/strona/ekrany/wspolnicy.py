"""Ekrany osoby i składu wspólników: formularze `rdzen.osoba_zapisz` i `rdzen.wspolnik_zapisz`.

Formularz bierze pola z tej samej operacji, którą wykonuje zapis, więc ekran nie ma własnej listy pól. Wspólny szablon
`operacja.html` pokazuje formularz operacji, a odmowę z zapisu przekłada formularz_z_odmowa tak jak przy innych ekranach.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import TYPE_CHECKING

from eliczydlo.moduly.rdzen import usluga_osoby
from eliczydlo.moduly.rdzen.dane_osoby import DaneOsoby, ZapiszOsobe
from eliczydlo.operacje.wejscie_danych import na_teksty
from eliczydlo.strona.ekrany import Ekran, WidokEkranu

if TYPE_CHECKING:
    from eliczydlo.operacje.rejestr import OperacjaRejestru
    from eliczydlo.silnik.kontekst import Kontekst
    from eliczydlo.strona.ekrany import StanEkranu

OPERACJA_OSOBY = "rdzen.osoba_zapisz"
OPERACJA_WSPOLNICY = "rdzen.wspolnik_zapisz"


def _widok_operacji(operacja: str) -> Callable[[Kontekst, StanEkranu], WidokEkranu]:
    def widok(k: Kontekst, stan: StanEkranu) -> WidokEkranu:
        # Import w czasie pracy: `strona.operacje` importuje pakiet `strona.ekrany`, więc na poziomie modułu byłby cykl
        from eliczydlo.strona.operacje import EkranOperacji, formularz_operacji
        from eliczydlo.strona.przeklad import formularz_z_odmowa

        op = stan.rejestr.operacja(operacja)
        if operacja == OPERACJA_OSOBY:
            stan = _z_zapisanej_osoby(k, op, stan)
        formularz = formularz_operacji(k, op, stan)
        komunikat = stan.komunikat
        if stan.odmowy:
            formularz, komunikat = formularz_z_odmowa(formularz, stan.odmowy)
        return WidokEkranu(
            szablon="operacja.html",
            dane=EkranOperacji(tytul=op.nazwa, zdanie=op.opis, formularz=formularz, komunikat=komunikat),
        )

    return widok


def _z_zapisanej_osoby(k: Kontekst, op: OperacjaRejestru, stan: StanEkranu) -> StanEkranu:
    # `?id=` z listy osób pokazuje zapisane dane, żeby zmiana jednego pola nie wymagała wpisania reszty od nowa.
    # Pola już wpisane w formularzu (np. po odmowie) zostają, bo to wpis użytkownika, a nie zapis.
    wartosci = dict(stan.wartosci)
    numer = wartosci.get("id", "")
    if not numer.isdigit():
        return stan
    osoba = usluga_osoby.osoba(k, int(numer))
    for klucz, tekst in na_teksty(op, _formularz_osoby(osoba)):
        wartosci.setdefault(klucz, tekst)
    return replace(stan, wartosci=tuple(wartosci.items()))


def _formularz_osoby(osoba: DaneOsoby) -> ZapiszOsobe:
    return ZapiszOsobe(
        id=osoba.id,
        imie=osoba.imie,
        nazwisko=osoba.nazwisko,
        pesel=osoba.pesel,
        data_urodzenia=osoba.data_urodzenia,
        kobieta=osoba.kobieta,
        nip=osoba.nip,
        rola=osoba.rola,
        adres=osoba.adres,
        kod_urzedu_skarbowego=osoba.kod_urzedu_skarbowego,
        kraj_zamieszkania=osoba.kraj_zamieszkania,
        adres_zagraniczny=osoba.adres_zagraniczny,
        nr_zagraniczny=osoba.nr_zagraniczny,
        kraj_wydania_numeru=osoba.kraj_wydania_numeru,
    )


EKRAN_OSOBY = Ekran(
    adres="/firma/osoby/wpis",
    nazwa="Osoba firmy",
    operacje=(OPERACJA_OSOBY,),
    widok=_widok_operacji(OPERACJA_OSOBY),
)

EKRAN_WSPOLNICY = Ekran(
    adres="/firma/wspolnicy",
    nazwa="Wspólnicy",
    operacje=(OPERACJA_WSPOLNICY,),
    widok=_widok_operacji(OPERACJA_WSPOLNICY),
)
