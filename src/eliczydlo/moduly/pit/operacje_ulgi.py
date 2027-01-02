"""Operacje reszt ulg: odczyt reszt za rok, wpis kwoty z rocznika i jego cofnięcie."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.pit import usluga_ulgi
from eliczydlo.moduly.pit.dane_ulgi import (
    CofnijReszte,
    ListaReszt,
    PokazReszty,
    Ulga,
    WierszReszty,
    WpiszReszte,
    WynikReszty,
)
from eliczydlo.operacje.deklaracja import (
    CofaOperacja,
    KolumnaWyniku,
    Menu,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
    WynikLista,
)
from eliczydlo.silnik.firma import Opodatkowanie
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.wybor import Gdy

_NAZWY_ULG = (
    (Ulga.BR, "BR, centrum badawczo-rozwojowe"),
    (Ulga.PROTOTYP, "Prototyp"),
    (Ulga.ZWIEKSZENIE_PRZYCHODOW, "Zwiększenie przychodów"),
    (Ulga.TERMOMODERNIZACJA, "Termomodernizacja"),
    (Ulga.ZABYTKI, "Zabytki"),
    (Ulga.TERMINAL, "Terminal"),
    (Ulga.WOT, "WOT"),
    (Ulga.ROBOTYZACJA, "Robotyzacja"),
    (Ulga.ASI, "ASI"),
)
# Wspólnik wybiera się tylko w spółce cywilnej, bo tylko tam dane należą do wspólnika.
_GDY_WSPOLNIK = Gdy(opodatkowanie=(Opodatkowanie.U_WSPOLNIKOW,))

_COFNIECIE_WPISU = "Cofnij wpis i wpisz go od nowa."
_COFNIECIE_REZTY = "Wpisz resztę ponownie."


def _dzien_roku(rok: int) -> date:
    # Zły rok odmawia usługa, a formularz dostaje dzień, który da się zbudować.
    return date(min(max(rok, 1), 9999), 12, 31)


def _dzien_pokazu(p: PokazReszty) -> date:
    return _dzien_roku(p.rok)


def _dzien_wpisu(p: WpiszReszte) -> date:
    # Wspólnika wybiera się na dzień roku powstania, bo w tym roku ulga powstała.
    return _dzien_roku(p.rok_powstania)


def _wybory_wspolnikow(k: Kontekst, dzien: date) -> tuple[tuple[str, str], ...]:
    return tuple((wspolnik.id, wspolnik.nazwa) for wspolnik in k.firma.wspolnicy)


def _zdanie(w: WynikReszty) -> str:
    return w.zdanie


def _lista(k: Kontekst, p: PokazReszty) -> ListaReszt:
    return usluga_ulgi.lista_reszt(k, p.rok, p.wspolnik_id)


def _wpisz(k: Kontekst, p: WpiszReszte) -> WynikReszty:
    # Ulga przypada osobie z roku powstania, bo wtedy wspólnik ją poniósł.
    osoba_id = usluga_ulgi.osoba_do_zapisu(k, p.rok_powstania, p.wspolnik_id)
    kwota_id = usluga_ulgi.zapisz_kwote_ulgi(
        k, p.ulga, p.rok_powstania, p.rok_liczenia, osoba_id, p.kwota, p.dodatkowa
    )
    return WynikReszty(kwota_id, "Zapisano resztę ulgi.")


def _cofnij(k: Kontekst, p: CofnijReszte) -> WynikReszty:
    cofniecie_id = usluga_ulgi.cofnij_kwote_ulgi(k, p.ulga_kwota_id, p.powod)
    return WynikReszty(cofniecie_id, "Cofnięto wpis.")


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaUlgi = (
    Operacja[PokazReszty, ListaReszt, WierszReszty, Never]
    | Operacja[WpiszReszte, WynikReszty, Never, Never]
    | Operacja[CofnijReszte, WynikReszty, Never, Never]
)

OPERACJE_ULGI: tuple[OperacjaUlgi, ...] = (
    Operacja(
        klucz="pit.ulgi_reszty",
        nazwa="Reszty ulg",
        opis="Reszty ulg, które można jeszcze odliczyć w roku, z ostatnim rokiem odliczenia, jeśli jest ustalony",
        skutek=Skutek.ODCZYT,
        polecenie=PokazReszty,
        wykonaj=_lista,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok", podpowiedz="Program nie wybiera roku sam, wpisz go."),
            PoleWejscia(
                nazwa="wspolnik_id",
                etykieta="Wspólnik",
                nieobowiazkowe=True,
                gdy=_GDY_WSPOLNIK,
                wybory=_wybory_wspolnikow,
            ),
        ),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku(nazwa="ulga", naglowek="Ulga", nazwy=_NAZWY_ULG),
                KolumnaWyniku(nazwa="rok_powstania", naglowek="Rok"),
                KolumnaWyniku(nazwa="ostatni_rok", naglowek="Ostatni rok", brak="nie ustalono"),
                KolumnaWyniku(nazwa="kwota", naglowek="Kwota"),
                KolumnaWyniku(nazwa="wykorzystano", naglowek="Wykorzystano"),
                KolumnaWyniku(nazwa="reszta", naglowek="Zostało"),
            ),
            pusto="Nie ma ulg do odliczenia.",
        ),
        menu=Menu("Podatki", 61),
        dzien=_dzien_pokazu,
        dostepnosc=usluga_ulgi.dostepnosc_ulg,
    ),
    Operacja(
        klucz="pit.ulga_reszta_wpisz",
        nazwa="Wpisz resztę ulgi",
        opis="Kwota ulgi z rocznika, której firma jeszcze nie odliczyła. Z załącznika PIT/BR wpisz obie kwoty",
        skutek=Skutek.ZAPIS,
        polecenie=WpiszReszte,
        wykonaj=_wpisz,
        dzien=_dzien_wpisu,
        pola=(
            PoleWejscia(nazwa="ulga", etykieta="Rodzaj ulgi", nazwy=_NAZWY_ULG),
            PoleWejscia(nazwa="rok_powstania", etykieta="Rok powstania ulgi"),
            PoleWejscia(
                nazwa="rok_liczenia",
                etykieta="Rok, od którego liczy się odliczenie",
                podpowiedz="Dla termomodernizacji to rok pierwszego wydatku, a dla reszty nie może być wcześniej niż rok powstania.",
            ),
            PoleWejscia(
                nazwa="wspolnik_id",
                etykieta="Wspólnik",
                nieobowiazkowe=True,
                gdy=_GDY_WSPOLNIK,
                wybory=_wybory_wspolnikow,
            ),
            PoleWejscia(nazwa="kwota", etykieta="Kwota ulgi jeszcze nieodliczona, w złotych z groszami"),
            PoleWejscia(
                nazwa="dodatkowa",
                etykieta="Kwota dodatkowa centrum badawczo-rozwojowego z PIT/BR.",
                podpowiedz="Część reszty z art. 26e ust. 3d. Puste znaczy zero.",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie=_COFNIECIE_WPISU,
        cofa_operacja=CofaOperacja(operacja="pit.ulga_reszta_cofnij", pole_polecenia="ulga_kwota_id", pole_wyniku="id"),
    ),
    Operacja(
        klucz="pit.ulga_reszta_cofnij",
        nazwa="Cofnij wpis reszty ulgi",
        opis="Cofnięcie zdejmuje resztę z listy, a wpis zostaje w bazie. Nie cofa się kwoty już odliczonej",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijReszte,
        wykonaj=_cofnij,
        pola=(
            PoleWejscia(nazwa="ulga_kwota_id", etykieta="Numer wpisu reszty"),
            PoleWejscia(nazwa="powod", etykieta="Powód cofnięcia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie=_COFNIECIE_REZTY,
    ),
)
