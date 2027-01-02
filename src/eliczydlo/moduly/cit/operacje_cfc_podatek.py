"""Operacje podatku od zagranicznych jednostek kontrolowanych CIT: podgląd roku, nieodliczone kwoty i odnotowanie zeznania.

Żadnych reguł i SQL: to robi usługa. Formularz przenosi płaskie pola, a wynik usługi pokazuje przydział wpłat.
"""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.cit import usluga_cfc_podatek as usluga
from eliczydlo.moduly.cit.dane_cfc import PokazCfc
from eliczydlo.moduly.cit.dane_cfc_podatek import (
    ListaPodatkuCfc,
    OdnotujZeznanieCfc,
    WierszPodatkuCfc,
    WynikZapisuCfc,
    ZapiszNieodliczoneCfc,
)
from eliczydlo.operacje.deklaracja import (
    KolumnaWyniku,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
    WynikLista,
)

_COFNIECIE_NIEODLICZONEJ = "Wpis cofniesz na liście wpisów firmy, w sekcji Firma."
_COFNIECIE_ZEZNANIA = "Złożenie cofniesz w liście złożeń firmy."

# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaPodatkuCfc = (
    Operacja[PokazCfc, ListaPodatkuCfc, WierszPodatkuCfc, Never]
    | Operacja[ZapiszNieodliczoneCfc, WynikZapisuCfc, Never, Never]
    | Operacja[OdnotujZeznanieCfc, WynikZapisuCfc, Never, Never]
)

OPERACJE_CFC_PODATEK: tuple[OperacjaPodatkuCfc, ...] = (
    Operacja(
        klucz="cit.cfc_podatek",
        nazwa="Podatek od zagranicznych jednostek kontrolowanych",
        opis="Podatek każdej kontrolowanej jednostki roku, termin zeznania i przydział wpłat. Nadwyżka wpłat jest osobno.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazCfc,
        wykonaj=usluga.pokaz_podatek_cfc,
        pola=(PoleWejscia(nazwa="dzien", etykieta="Dzień w roku podatkowym"),),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku(nazwa="id", naglowek="Numer"),
                KolumnaWyniku(nazwa="nazwa", naglowek="Jednostka"),
                KolumnaWyniku(nazwa="podatek", naglowek="Podatek"),
                KolumnaWyniku(nazwa="wplacono", naglowek="Wpłacono"),
                KolumnaWyniku(nazwa="zostalo", naglowek="Zostało"),
                KolumnaWyniku(nazwa="zlozono", naglowek="Złożono"),
            ),
            panel=(KolumnaWyniku(nazwa="powod", naglowek="Powód"),),
            pusto="Nie ma zagranicznych jednostek kontrolowanych w tym roku podatkowym.",
        ),
    ),
    Operacja(
        klucz="cit.cfc_nieodliczone_zapisz",
        nazwa="Zapisz nieodliczoną kwotę CFC",
        opis="Zapisuje kwotę CFC nieodliczoną po zamkniętym roku, z rokiem powstania. Odlicza się ją w pięciu kolejnych latach.",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszNieodliczoneCfc,
        wykonaj=usluga.zapisz_nieodliczone,
        pola=(
            PoleWejscia(nazwa="jednostka", etykieta="Nazwa jednostki"),
            PoleWejscia(nazwa="rok_stanu", etykieta="Rok, po którym kwota została"),
            PoleWejscia(nazwa="rok_powstania", etykieta="Rok powstania kwoty"),
            PoleWejscia(nazwa="kwota", etykieta="Kwota nieodliczona"),
        ),
        wynik=WynikKarta(lambda w: w.zdanie),
        cofniecie=_COFNIECIE_NIEODLICZONEJ,
    ),
    Operacja(
        klucz="cit.cfc_zeznanie_odnotuj",
        nazwa="Odnotuj złożenie zeznania CFC",
        opis="Odnotowuje złożenie zeznania o podatku od jednostki kontrolowanej. Zalicza ono obowiązek w terminie.",
        skutek=Skutek.ZAPIS,
        polecenie=OdnotujZeznanieCfc,
        wykonaj=usluga.odnotuj_zeznanie_cfc,
        pola=(
            PoleWejscia(nazwa="cfc_id", etykieta="Numer jednostki"),
            PoleWejscia(nazwa="dzien", etykieta="Dzień złożenia"),
            PoleWejscia(nazwa="numer", etykieta="Numer potwierdzenia", podpowiedz="Zostaw puste, gdy go nie ma."),
        ),
        wynik=WynikKarta(lambda w: w.zdanie),
        cofniecie=_COFNIECIE_ZEZNANIA,
    ),
)
