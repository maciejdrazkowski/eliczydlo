"""Operacje darowizn CIT: lista roku, dodanie przekazanej i otrzymanej oraz cofnięcie.

Żadnych reguł i SQL: to robi usługa. Nazwy wszystkich członków enumów są tu, bo rejestr tego wymaga.
"""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.cit import usluga_darowizny as usluga
from eliczydlo.moduly.cit.dane_darowizny import (
    CelDarowizny,
    CofnijDarowizne,
    DodajDarowizne,
    DodajDarowizneOtrzymana,
    KierunekDarowizny,
    ListaDarowizn,
    PokazDarowizny,
    RodzajDarowizny,
    WierszDarowizny,
    ZapisanaDarowizna,
)
from eliczydlo.operacje.deklaracja import (
    CofaOperacja,
    CzynnoscWiersza,
    KolumnaWyniku,
    Menu,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
    WynikLista,
)
from eliczydlo.silnik.kwoty import kwota_tekst

_NAZWY_CELU = (
    (CelDarowizny.POZYTEK_PUBLICZNY, "Pożytek publiczny"),
    (CelDarowizny.KULT_RELIGIJNY, "Kult religijny"),
    (CelDarowizny.KSZTALCENIE_ZAWODOWE, "Kształcenie zawodowe"),
)
_NAZWY_RODZAJU = (
    (RodzajDarowizny.GOTOWKA, "Gotówka"),
    (RodzajDarowizny.RZECZ, "Rzecz: materiały dydaktyczne albo środki trwałe"),
)
_NAZWY_KIERUNKU = (
    (KierunekDarowizny.PRZEKAZANA, "Przekazana"),
    (KierunekDarowizny.OTRZYMANA, "Otrzymana"),
)

_COFNIECIE_WPISU = "Wpis cofniesz na liście darowizn."
_COFA_DODANIE = CofaOperacja(operacja="cit.darowizna_cofnij", pole_polecenia="darowizna_id", pole_wyniku="id")


def _brak_blokady(w: WierszDarowizny) -> str:
    # Każda darowizna z listy da się cofnąć, bo cofnięcie zostawia wpis w dzienniku.
    return ""


def _data(dzien: date) -> str:
    # Dzień bez zera, miesiąc z zerem, jak w zdaniach dla użytkownika: 3.11.2026.
    return f"{dzien.day}.{dzien.month:02d}.{dzien.year}"


def _zdanie_zapisu(w: ZapisanaDarowizna) -> str:
    zdanie = f"Zapisano darowiznę z {_data(w.data)} na {kwota_tekst(w.kwota)} zł."
    return " ".join((zdanie, *w.uwagi))


def _zdanie_cofniecia(w: ZapisanaDarowizna) -> str:
    zdanie = f"Cofnięto darowiznę z {_data(w.data)} na {kwota_tekst(w.kwota)} zł."
    return " ".join((zdanie, *w.uwagi))


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaDarowizny = (
    Operacja[PokazDarowizny, ListaDarowizn, WierszDarowizny, Never]
    | Operacja[DodajDarowizne, ZapisanaDarowizna, Never, Never]
    | Operacja[DodajDarowizneOtrzymana, ZapisanaDarowizna, Never, Never]
    | Operacja[CofnijDarowizne, ZapisanaDarowizna, Never, Never]
)

OPERACJE_DAROWIZN: tuple[OperacjaDarowizny, ...] = (
    Operacja(
        klucz="cit.darowizny",
        nazwa="Darowizny w roku",
        opis="Czynne darowizny przekazane i otrzymane z roku podatkowego dnia. Cofnięta darowizna nie jest na liście",
        skutek=Skutek.ODCZYT,
        polecenie=PokazDarowizny,
        wykonaj=usluga.pokaz_darowizny,
        pola=(PoleWejscia(nazwa="dzien", etykieta="Dzień w roku podatkowym"),),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku(nazwa="id", naglowek="Numer"),
                KolumnaWyniku(nazwa="kierunek", naglowek="Kierunek", nazwy=_NAZWY_KIERUNKU),
                KolumnaWyniku(nazwa="data", naglowek="Dzień"),
                KolumnaWyniku(nazwa="kwota", naglowek="Kwota"),
                KolumnaWyniku(nazwa="kontrahent", naglowek="Obdarowany albo darczyńca"),
                KolumnaWyniku(nazwa="cel", naglowek="Cel", nazwy=_NAZWY_CELU, brak=""),
            ),
            pusto="Nie ma darowizn w tym roku podatkowym.",
            dodaj="cit.darowizna_dodaj",
            czynnosci=(
                CzynnoscWiersza(
                    operacja="cit.darowizna_cofnij",
                    z_wiersza=(("darowizna_id", "id"),),
                    blokada=_brak_blokady,
                ),
            ),
        ),
        menu=Menu("CIT", 31),
    ),
    Operacja(
        klucz="cit.darowizna_dodaj",
        nazwa="Dodaj darowiznę przekazaną",
        opis="Darowizna na cel pożytku publicznego, kultu albo kształcenia zawodowego. Limit liczy się w odliczeniu roku",
        skutek=Skutek.ZAPIS,
        polecenie=DodajDarowizne,
        wykonaj=usluga.dodaj_darowizne,
        pola=(
            PoleWejscia(nazwa="cel", etykieta="Cel darowizny", nazwy=_NAZWY_CELU),
            PoleWejscia(nazwa="data", etykieta="Dzień przekazania"),
            PoleWejscia(
                nazwa="kwota",
                etykieta="Kwota w złotych z groszami. Towar z VAT: wartość z VAT ponad podatek naliczony (art. 18 ust. 1b)",
            ),
            PoleWejscia(nazwa="obdarowany", etykieta="Obdarowany"),
            PoleWejscia(nazwa="identyfikator", etykieta="Numer identyfikacyjny obdarowanego"),
            PoleWejscia(
                nazwa="adres",
                etykieta="Adres obdarowanego",
            ),
            PoleWejscia(nazwa="udokumentowana", etykieta="Wpłata lub przekazanie udokumentowane"),
            PoleWejscia(nazwa="obdarowany_wykluczony", etykieta="Obdarowany wyłączony z odliczenia"),
            PoleWejscia(nazwa="zaliczona_do_kosztow", etykieta="Darowizna zaliczona do kosztów"),
            PoleWejscia(
                nazwa="rodzaj_darowizny",
                etykieta="Dla szkoły: gotówka czy rzecz (tylko przy kształceniu zawodowym)",
                nazwy=_NAZWY_RODZAJU,
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="rzecz_kompletna_do_12_lat",
                etykieta="Rzecz kompletna, zdatna do użytku i nie starsza niż 12 lat (tylko rzecz dla szkoły)",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie=_COFNIECIE_WPISU,
        cofa_operacja=_COFA_DODANIE,
    ),
    Operacja(
        klucz="cit.darowizna_otrzymana_dodaj",
        nazwa="Dodaj darowiznę otrzymaną",
        opis="Darowizna otrzymana przez spółkę. Przy osobie prawnej i dużej kwocie program wyszczególnia darczyńcę",
        skutek=Skutek.ZAPIS,
        polecenie=DodajDarowizneOtrzymana,
        wykonaj=usluga.dodaj_darowizne_otrzymana,
        pola=(
            PoleWejscia(nazwa="data", etykieta="Dzień otrzymania"),
            PoleWejscia(nazwa="kwota", etykieta="Kwota w złotych z groszami"),
            PoleWejscia(nazwa="darczynca", etykieta="Darczyńca"),
            PoleWejscia(nazwa="adres", etykieta="Adres darczyńcy"),
            PoleWejscia(nazwa="osoba_prawna", etykieta="Darczyńca jest osobą prawną"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie=_COFNIECIE_WPISU,
        cofa_operacja=_COFA_DODANIE,
    ),
    Operacja(
        klucz="cit.darowizna_cofnij",
        nazwa="Cofnij darowiznę",
        opis="Cofnięcie zostawia wpis w dzienniku i zdejmuje darowiznę z listy",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijDarowizne,
        wykonaj=usluga.cofnij_darowizne,
        pola=(
            PoleWejscia(nazwa="darowizna_id", etykieta="Numer darowizny"),
            PoleWejscia(nazwa="powod", etykieta="Powód cofnięcia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_cofniecia),
        cofniecie="",
    ),
)
