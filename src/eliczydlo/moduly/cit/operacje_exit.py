"""Operacje podatku od niezrealizowanych zysków: zapis zdarzenia dnia, cofnięcie i odczyt.

Żadnych reguł i SQL: to robi usługa. Nazwy wszystkich członków enumów są tu, bo rejestr tego wymaga.
"""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.cit import usluga_exit as usluga
from eliczydlo.moduly.cit.dane_exit import CelCzasowy, CofnijExit, DaneExit, PokazExit, WynikExit, ZdarzenieExit
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta

_NAZWY_ZDARZENIA = (
    (ZdarzenieExit.PRZENIESIENIE_SKLADNIKA, "Przeniesienie składnika majątku za granicę"),
    (ZdarzenieExit.ZMIANA_REZYDENCJI, "Zmiana rezydencji podatkowej"),
)
_NAZWY_CELU = (
    (CelCzasowy.BRAK, "Bez celu z art. 24g"),
    (CelCzasowy.PLYNNOSC, "Zarządzanie płynnością"),
    (CelCzasowy.PRZEWLASZCZENIE, "Przewłaszczenie w celu zabezpieczenia wierzytelności"),
    (CelCzasowy.WYMOGI_KAPITALOWE, "Ostrożnościowe wymogi kapitałowe"),
)


def _zdanie(w: WynikExit) -> str:
    return w.zdanie


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaExit = (
    Operacja[DaneExit, WynikExit, Never, Never]
    | Operacja[CofnijExit, WynikExit, Never, Never]
    | Operacja[PokazExit, WynikExit, Never, Never]
)

OPERACJE_EXIT: tuple[OperacjaExit, ...] = (
    Operacja(
        klucz="cit.exit_zapisz",
        nazwa="Zapisz zdarzenie dnia",
        opis="Przeniesienie składnika albo zmiana rezydencji z dnia, z wartościami składników i kwotami zagranicznymi",
        skutek=Skutek.ZAPIS,
        polecenie=DaneExit,
        wykonaj=usluga.zapisz_exit,
        pola=(
            PoleWejscia(nazwa="zdarzenie", etykieta="Zdarzenie", nazwy=_NAZWY_ZDARZENIA),
            PoleWejscia(nazwa="dzien", etykieta="Dzień powstania dochodu"),
            PoleWejscia(
                nazwa="skladniki",
                etykieta="Składniki majątku przeniesione w tym dniu",
                pozycje=(
                    PoleWejscia(nazwa="nazwa", etykieta="Nazwa składnika"),
                    PoleWejscia(nazwa="wartosc_rynkowa", etykieta="Wartość rynkowa w złotych z groszami"),
                    PoleWejscia(nazwa="wartosc_podatkowa", etykieta="Wartość podatkowa w złotych z groszami"),
                    PoleWejscia(
                        nazwa="zostaje_w_polskim_zakladzie",
                        etykieta="Składnik zostaje w polskim zakładzie przy zmianie rezydencji",
                    ),
                    PoleWejscia(nazwa="cel_czasowy", etykieta="Cel czasowego przeniesienia", nazwy=_NAZWY_CELU),
                    PoleWejscia(
                        nazwa="miesiace_przeniesienia",
                        etykieta="Na ile miesięcy przeniesiono składnik",
                        nieobowiazkowe=True,
                    ),
                    PoleWejscia(nazwa="zwolniony_art_24h", etykieta="Składnik zwolniony z art. 24h"),
                ),
            ),
            PoleWejscia(
                nazwa="podatek_zagraniczny",
                etykieta="Podatek zapłacony w obcym państwie od tego dochodu",
            ),
            PoleWejscia(
                nazwa="dochod_zagraniczny",
                etykieta="Dochód uzyskany w obcym państwie, który podlega podobnemu podatkowi",
            ),
            PoleWejscia(
                nazwa="dzien_ustania_bytu",
                etykieta="Dzień likwidacji albo przejęcia spółki, jeśli nastąpiła",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie="Cofnij zdarzenie tego dnia.",
    ),
    Operacja(
        klucz="cit.exit_cofnij",
        nazwa="Cofnij zdarzenie dnia",
        opis="Cofnięcie zostawia wpisy w dzienniku i zdejmuje składniki dnia z podatku",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijExit,
        wykonaj=usluga.cofnij_exit,
        pola=(
            PoleWejscia(nazwa="dzien", etykieta="Dzień zdarzenia"),
            PoleWejscia(nazwa="powod", etykieta="Powód cofnięcia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie="Zapisz zdarzenie dnia jeszcze raz.",
    ),
    Operacja(
        klucz="cit.exit_pokaz",
        nazwa="Podatek od niezrealizowanych zysków dnia",
        opis="Kwota i termin podatku od zdarzenia dnia oraz zdanie o deklaracji CIT-NZ",
        skutek=Skutek.ODCZYT,
        polecenie=PokazExit,
        wykonaj=usluga.pokaz_exit,
        pola=(PoleWejscia(nazwa="dzien", etykieta="Dzień zdarzenia"),),
        wynik=WynikKarta(zdanie=_zdanie),
    ),
)
