"""Operacje inwestycji zwolnionych z PIT: zapis decyzji, kwot i pomocy, cofnięcia, lista roku i zwolnienie za rok."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.pit import usluga_inwestycje
from eliczydlo.moduly.pit.dane_inwestycje import (
    CofnijKwoty,
    CofnijPomoc,
    DodajInwestycje,
    KwotyMiesiaca,
    ListaInwestycji,
    ListaZwolnienia,
    PodstawaZwolnienia,
    PokazInwestycje,
    PokazZwolnienie,
    RodzajPomocy,
    WierszInwestycji,
    WierszZwolnienia,
    WycofajInwestycje,
    WynikInwestycji,
    ZapiszKwoty,
    ZapiszPomoc,
    ZmienInwestycje,
)
from eliczydlo.moduly.pit.dostepnosc import dostepnosc_formy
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
from eliczydlo.silnik.firma import Opodatkowanie
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.wybor import Gdy

_NAZWY_PODSTAWY = (
    (PodstawaZwolnienia.SSE, "SSE, dochód ze strefy ekonomicznej"),
    (PodstawaZwolnienia.PSI, "PSI, decyzja o wsparciu"),
)
_NAZWY_RODZAJU_POMOCY = (
    (RodzajPomocy.INWESTYCJA, "Nowa inwestycja"),
    (RodzajPomocy.PRACA, "Koszty pracy"),
)
# Wspólnik wybiera się tylko w spółce cywilnej, bo tylko tam dane należą do wspólnika.
_GDY_WSPOLNIK = Gdy(opodatkowanie=(Opodatkowanie.U_WSPOLNIKOW,))

_COFNIECIE_ZMIANY = "Zapisz poprzednie dane."
_COFNIECIE_WYCOFANIA = "Dodaj inwestycję ponownie."
_COFNIECIE_WPISU = "Wpis cofniesz i wpiszesz od nowa."


def _dzien_roku(rok: int) -> date:
    # Dzień wybiera stan prawny do formularza, a zły rok odmawia usługa, więc zbyt duży rok nie może tu wywalić programu.
    return date(min(max(rok, 1), 9999), 12, 31)


def _dzien_zwolnienia(p: PokazZwolnienie) -> date:
    return _dzien_roku(p.rok)


def _dzien_lista_roku(p: PokazInwestycje) -> date:
    return _dzien_roku(p.rok)


def _bez_blokady(_: WierszInwestycji) -> str:
    return ""


def _zdanie(w: WynikInwestycji) -> str:
    return w.zdanie


def _dodaj(k: Kontekst, p: DodajInwestycje) -> WynikInwestycji:
    inwestycja_id = usluga_inwestycje.dodaj_inwestycje(
        k,
        podstawa=p.podstawa,
        numer=p.numer,
        dzien_wszczecia=p.dzien_wszczecia,
        dzien_wydania=p.dzien_wydania,
        dzien_konca=p.dzien_konca,
        rodzaj_pomocy=p.rodzaj_pomocy,
        dzien_startu_pomocy=p.dzien_startu_pomocy,
        max_pomoc=p.max_pomoc,
    )
    return WynikInwestycji(inwestycja_id, f"Dodano decyzję {p.numer}.")


def _zmien(k: Kontekst, p: ZmienInwestycje) -> WynikInwestycji:
    usluga_inwestycje.zmien_inwestycje(
        k,
        p.inwestycja_id,
        numer=p.numer,
        dzien_wszczecia=p.dzien_wszczecia,
        dzien_wydania=p.dzien_wydania,
        dzien_konca=p.dzien_konca,
        dzien_startu_pomocy=p.dzien_startu_pomocy,
        max_pomoc=p.max_pomoc,
    )
    return WynikInwestycji(p.inwestycja_id, f"Zmieniono decyzję {p.numer}.")


def _wycofaj(k: Kontekst, p: WycofajInwestycje) -> WynikInwestycji:
    usluga_inwestycje.wycofaj_inwestycje(k, p.inwestycja_id)
    return WynikInwestycji(p.inwestycja_id, f"Wycofano inwestycję {p.inwestycja_id}.")


def _kwota_zapisz(k: Kontekst, p: ZapiszKwoty) -> WynikInwestycji:
    dane = KwotyMiesiaca(
        przychod=p.przychod,
        koszty=p.koszty,
        podatek_zwolniony=p.podatek_zwolniony,
        na_terenie_z_decyzji=p.na_terenie_z_decyzji,
        obejscie_prawa=p.obejscie_prawa,
    )
    kwota_id = usluga_inwestycje.zapisz_kwoty_inwestycji(k, p.inwestycja_id, p.miesiac, dane)
    return WynikInwestycji(kwota_id, f"Zapisano kwoty firmy za {p.miesiac}.")


def _kwota_cofnij(k: Kontekst, p: CofnijKwoty) -> WynikInwestycji:
    cofniecie_id = usluga_inwestycje.cofnij_kwoty_inwestycji(k, p.kwota_id, p.powod)
    return WynikInwestycji(cofniecie_id, "Cofnięto kwoty firmy za miesiąc.")


def _pomoc_zapisz(k: Kontekst, p: ZapiszPomoc) -> WynikInwestycji:
    pomoc_id = usluga_inwestycje.zapisz_pomoc(k, p.inwestycja_id, p.rok, p.pozostalo)
    return WynikInwestycji(pomoc_id, f"Zapisano pomoc pozostałą na 1 stycznia {p.rok}.")


def _pomoc_cofnij(k: Kontekst, p: CofnijPomoc) -> WynikInwestycji:
    cofniecie_id = usluga_inwestycje.cofnij_pomoc(k, p.pomoc_id, p.powod)
    return WynikInwestycji(cofniecie_id, "Cofnięto pomoc pozostałą na 1 stycznia.")


def _lista(k: Kontekst, p: PokazInwestycje) -> ListaInwestycji:
    return usluga_inwestycje.lista_inwestycji(k, p.rok)


def _zwolnienie(k: Kontekst, p: PokazZwolnienie) -> ListaZwolnienia:
    return usluga_inwestycje.pokaz_zwolnienie(k, p.rok, p.wspolnik_id)


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaInwestycji = (
    Operacja[DodajInwestycje, WynikInwestycji, Never, Never]
    | Operacja[ZmienInwestycje, WynikInwestycji, Never, Never]
    | Operacja[WycofajInwestycje, WynikInwestycji, Never, Never]
    | Operacja[ZapiszKwoty, WynikInwestycji, Never, Never]
    | Operacja[CofnijKwoty, WynikInwestycji, Never, Never]
    | Operacja[ZapiszPomoc, WynikInwestycji, Never, Never]
    | Operacja[CofnijPomoc, WynikInwestycji, Never, Never]
    | Operacja[PokazInwestycje, ListaInwestycji, WierszInwestycji, Never]
    | Operacja[PokazZwolnienie, ListaZwolnienia, WierszZwolnienia, Never]
)

OPERACJE_INWESTYCJI: tuple[OperacjaInwestycji, ...] = (
    Operacja(
        klucz="pit.inwestycja_dodaj",
        nazwa="Dodaj inwestycję zwolnioną",
        opis="Decyzja o wsparciu albo zezwolenie na strefę, z datami i najwyższą pomocą. Program sprawdza kolejność dat",
        skutek=Skutek.ZAPIS,
        polecenie=DodajInwestycje,
        wykonaj=_dodaj,
        pola=(
            PoleWejscia(nazwa="podstawa", etykieta="Podstawa zwolnienia", nazwy=_NAZWY_PODSTAWY),
            PoleWejscia(nazwa="numer", etykieta="Numer decyzji albo zezwolenia"),
            PoleWejscia(
                nazwa="dzien_wszczecia",
                etykieta="Dzień wszczęcia postępowania",
                podpowiedz="Od tego dnia zależy, ile lat trwa decyzja o wsparciu.",
            ),
            PoleWejscia(nazwa="dzien_wydania", etykieta="Dzień wydania decyzji"),
            PoleWejscia(nazwa="dzien_konca", etykieta="Dzień końca decyzji"),
            PoleWejscia(nazwa="rodzaj_pomocy", etykieta="Rodzaj pomocy", nazwy=_NAZWY_RODZAJU_POMOCY),
            PoleWejscia(
                nazwa="dzien_startu_pomocy",
                etykieta="Dzień startu pomocy",
                podpowiedz=(
                    "Termin zakończenia inwestycji z decyzji albo początek ponoszenia kosztów pracy. "
                    "Puste przy decyzji wydanej przed 2027 i przy zezwoleniu."
                ),
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="max_pomoc", etykieta="Najwyższa pomoc w złotych z groszami"),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie=_COFNIECIE_WYCOFANIA,
        cofa_operacja=CofaOperacja(operacja="pit.inwestycja_wycofaj", pole_polecenia="inwestycja_id", pole_wyniku="id"),
    ),
    Operacja(
        klucz="pit.inwestycja_zmien",
        nazwa="Zmień inwestycję zwolnioną",
        opis="Poprawia daty, numer i najwyższą pomoc decyzji. Kwoty i pomoc wpisuje się osobno",
        skutek=Skutek.ZAPIS,
        polecenie=ZmienInwestycje,
        wykonaj=_zmien,
        pola=(
            PoleWejscia(nazwa="inwestycja_id", etykieta="Numer inwestycji"),
            PoleWejscia(nazwa="numer", etykieta="Numer decyzji albo zezwolenia"),
            PoleWejscia(nazwa="dzien_wszczecia", etykieta="Dzień wszczęcia postępowania"),
            PoleWejscia(nazwa="dzien_wydania", etykieta="Dzień wydania decyzji"),
            PoleWejscia(nazwa="dzien_konca", etykieta="Dzień końca decyzji"),
            PoleWejscia(
                nazwa="dzien_startu_pomocy",
                etykieta="Dzień startu pomocy",
                podpowiedz="Termin zakończenia inwestycji albo początek kosztów pracy. Wymagany, gdy decyzja wszczęta od 2027; przy wcześniejszym wszczęciu puste.",
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="max_pomoc", etykieta="Najwyższa pomoc w złotych z groszami"),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie=_COFNIECIE_ZMIANY,
    ),
    Operacja(
        klucz="pit.inwestycja_wycofaj",
        nazwa="Wycofaj inwestycję zwolnioną",
        opis="Wycofanie zdejmuje inwestycję z listy, a wpis zostaje w bazie",
        skutek=Skutek.ZAPIS,
        polecenie=WycofajInwestycje,
        wykonaj=_wycofaj,
        pola=(PoleWejscia(nazwa="inwestycja_id", etykieta="Numer inwestycji"),),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie=_COFNIECIE_WYCOFANIA,
    ),
    Operacja(
        klucz="pit.inwestycja_kwota_zapisz",
        nazwa="Zapisz kwoty firmy za miesiąc",
        opis=(
            "Przychód, koszty i podatek zwolniony z działalności objętej decyzją za miesiąc. "
            "Kwoty są tylko z tej działalności, nie z całej firmy i nie udziału wspólnika."
        ),
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszKwoty,
        wykonaj=_kwota_zapisz,
        pola=(
            PoleWejscia(nazwa="inwestycja_id", etykieta="Numer inwestycji"),
            PoleWejscia(
                nazwa="miesiac",
                etykieta="Miesiąc, RRRR-MM",
                podpowiedz="W miesiącu wydania i w miesiącu końca decyzji wpisz tylko kwoty z dni objętych decyzją.",
            ),
            PoleWejscia(
                nazwa="przychod",
                etykieta="Przychód z działalności objętej decyzją w miesiącu, w złotych z groszami",
                podpowiedz="Tylko ta część kwot z KPiR albo ksiąg, która pochodzi z tej działalności na jej terenie. Bez dzielenia na wspólników.",
            ),
            PoleWejscia(
                nazwa="koszty",
                etykieta="Koszty z działalności objętej decyzją w miesiącu, w złotych z groszami",
                podpowiedz="Tylko koszty tej samej działalności, która jest w przychodzie powyżej.",
            ),
            PoleWejscia(
                nazwa="podatek_zwolniony",
                etykieta="Podatek, którego przez zwolnienie nie zapłacą wszyscy wspólnicy, w złotych z groszami",
                podpowiedz="Podatek po zdyskontowaniu według rozporządzenia o pomocy. Program dyskonta nie liczy.",
            ),
            PoleWejscia(nazwa="na_terenie_z_decyzji", etykieta="Działalność była na terenie z decyzji"),
            PoleWejscia(nazwa="obejscie_prawa", etykieta="Działalność była obejściem prawa"),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie=_COFNIECIE_WPISU,
        cofa_operacja=CofaOperacja(
            operacja="pit.inwestycja_kwota_cofnij", pole_polecenia="kwota_id", pole_wyniku="id"
        ),
    ),
    Operacja(
        klucz="pit.inwestycja_kwota_cofnij",
        nazwa="Cofnij kwoty firmy za miesiąc",
        opis="Cofnięcie zdejmuje kwoty miesiąca z zwolnienia, a wpis zostaje w bazie",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijKwoty,
        wykonaj=_kwota_cofnij,
        pola=(
            PoleWejscia(nazwa="kwota_id", etykieta="Numer wpisu kwot"),
            PoleWejscia(nazwa="powod", etykieta="Powód cofnięcia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie="Wpisz kwoty jeszcze raz.",
    ),
    Operacja(
        klucz="pit.inwestycja_pomoc_zapisz",
        nazwa="Zapisz pomoc pozostałą na 1 stycznia",
        opis="Pomoc publiczna, którą firma może jeszcze wykorzystać od 1 stycznia roku. Dotyczy całej firmy",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszPomoc,
        wykonaj=_pomoc_zapisz,
        pola=(
            PoleWejscia(nazwa="inwestycja_id", etykieta="Numer inwestycji"),
            PoleWejscia(nazwa="rok", etykieta="Rok, od 1 stycznia którego liczy się pomoc"),
            PoleWejscia(
                nazwa="pozostalo",
                etykieta="Pomoc pozostała na 1 stycznia, w złotych z groszami",
                podpowiedz="Kwota po zdyskontowaniu według rozporządzenia o pomocy. Program dyskonta nie liczy.",
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie=_COFNIECIE_WPISU,
        cofa_operacja=CofaOperacja(
            operacja="pit.inwestycja_pomoc_cofnij", pole_polecenia="pomoc_id", pole_wyniku="id"
        ),
    ),
    Operacja(
        klucz="pit.inwestycja_pomoc_cofnij",
        nazwa="Cofnij pomoc pozostałą na 1 stycznia",
        opis="Cofnięcie zdejmuje pomoc z roku, a wpis zostaje w bazie",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijPomoc,
        wykonaj=_pomoc_cofnij,
        pola=(
            PoleWejscia(nazwa="pomoc_id", etykieta="Numer wpisu pomocy"),
            PoleWejscia(nazwa="powod", etykieta="Powód cofnięcia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie="Wpisz pomoc jeszcze raz.",
    ),
    Operacja(
        klucz="pit.inwestycja_lista",
        nazwa="Inwestycje zwolnione",
        opis="Czynne decyzje SSE i PSI z kwotami i pomocą za wybrany rok",
        skutek=Skutek.ODCZYT,
        polecenie=PokazInwestycje,
        wykonaj=_lista,
        pola=(PoleWejscia(nazwa="rok", etykieta="Rok", podpowiedz="Program nie wybiera roku sam, wpisz go."),),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku(nazwa="id", naglowek="Numer"),
                KolumnaWyniku(nazwa="podstawa", naglowek="Podstawa", nazwy=_NAZWY_PODSTAWY),
                KolumnaWyniku(nazwa="numer", naglowek="Numer decyzji"),
                KolumnaWyniku(nazwa="dzien_wydania", naglowek="Wydana"),
                KolumnaWyniku(nazwa="miesiace", naglowek="Miesiące z kwotami"),
                KolumnaWyniku(nazwa="pomoc", naglowek="Pomoc na 1 stycznia", brak="brak"),
            ),
            panel=(
                KolumnaWyniku(nazwa="dzien_wszczecia", naglowek="Wszczęcie"),
                KolumnaWyniku(nazwa="dzien_konca", naglowek="Koniec decyzji"),
                KolumnaWyniku(nazwa="przychod", naglowek="Przychód w roku"),
                KolumnaWyniku(nazwa="koszty", naglowek="Koszty w roku"),
                KolumnaWyniku(nazwa="podatek_zwolniony", naglowek="Podatek zwolniony w roku"),
            ),
            pusto="Nie ma zwolnionych inwestycji za ten rok.",
            dodaj="pit.inwestycja_dodaj",
            czynnosci=(
                CzynnoscWiersza(
                    operacja="pit.inwestycja_wycofaj",
                    z_wiersza=(("inwestycja_id", "id"),),
                    blokada=_bez_blokady,
                ),
            ),
        ),
        menu=Menu("PIT", 62),
        dzien=_dzien_lista_roku,
        dostepnosc=dostepnosc_formy,
    ),
    Operacja(
        klucz="pit.inwestycja_zwolnienie",
        nazwa="Zwolnienie inwestycji za rok",
        opis="Dochód zwolniony z każdej czynnej decyzji za rok z miesiącami, które weszły do zwolnienia. Nic nie zapisuje",
        skutek=Skutek.ODCZYT,
        polecenie=PokazZwolnienie,
        wykonaj=_zwolnienie,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok", podpowiedz="Program nie wybiera roku sam, wpisz go."),
            PoleWejscia(nazwa="wspolnik_id", etykieta="Wspólnik", nieobowiazkowe=True, gdy=_GDY_WSPOLNIK),
        ),
        wynik=WynikLista[WierszZwolnienia](
            kolumny=(
                KolumnaWyniku(nazwa="inwestycja_id", naglowek="Numer"),
                KolumnaWyniku(nazwa="podstawa", naglowek="Podstawa", nazwy=_NAZWY_PODSTAWY),
                KolumnaWyniku(nazwa="miesiace", naglowek="Miesiące zwolnione"),
                KolumnaWyniku(nazwa="przychod", naglowek="Przychód"),
                KolumnaWyniku(nazwa="koszty", naglowek="Koszty"),
                KolumnaWyniku(nazwa="dochod", naglowek="Dochód zwolniony"),
            ),
            pusto="Nie ma zwolnienia za ten rok.",
        ),
        dzien=_dzien_zwolnienia,
    ),
)
