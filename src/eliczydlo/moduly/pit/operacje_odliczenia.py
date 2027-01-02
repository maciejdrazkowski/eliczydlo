"""Operacje odliczeń od dochodu w PIT: wpisy IKZE, związków, internetu, darowizn i rehabilitacji, cofnięcie i lista roku."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.pit import usluga_odliczenia
from eliczydlo.moduly.pit.dane_odliczenia import (
    CofnijOdliczenie,
    DodajDarowizne,
    DodajIkze,
    DodajInternet,
    DodajRehabilitacje,
    DodajZwiazki,
    ListaOdliczen,
    PokazOdliczenia,
    RodzajDarowizny,
    RodzajRehabilitacji,
    UzupelnijDarowizne,
    WierszOdliczenia,
    WynikOdliczenia,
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
from eliczydlo.silnik.firma import Opodatkowanie
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.wybor import Gdy

# Wspólnik wybiera się tylko w spółce cywilnej, bo tylko tam odliczenia należą do wspólnika.
_GDY_WSPOLNIK = Gdy(opodatkowanie=(Opodatkowanie.U_WSPOLNIKOW,))

_NAZWY_DAROWIZNY = (
    (RodzajDarowizny.POZYTEK, "Pożytku publicznego"),
    (RodzajDarowizny.KULT, "Kultu religijnego"),
    (RodzajDarowizny.KREW, "Krew"),
    (RodzajDarowizny.KSZTALCENIE, "Kształcenie zawodowe"),
    (RodzajDarowizny.ODBUDOWA, "Odbudowa"),
    (RodzajDarowizny.ODREBNA, "Odrębna ustawa"),
)
_NAZWY_REHABILITACJI = (
    (RodzajRehabilitacji.PIELUCHOMAJTKI, "Pieluchomajtki i podobne wyroby"),
    (RodzajRehabilitacji.PRZEWODNIK, "Przewodnik osoby niewidomej albo niepełnosprawnej"),
    (RodzajRehabilitacji.PIES_ASYSTUJACY, "Pies asystujący"),
    (RodzajRehabilitacji.SAMOCHOD, "Używanie samochodu osobowego"),
    (RodzajRehabilitacji.LEKI, "Leki"),
    (RodzajRehabilitacji.BEZ_LIMITU, "Pozostałe wydatki bez limitu"),
)

_COFNIECIE = "Cofnij wpis na liście odliczeń."
_COFNIECIE_WPISU = "Dodaj wpis ponownie."


def _dzien_roku(rok: int) -> date:
    # Zły rok odmawia usługa, a tu tylko wybiera dzień do formularza, więc zbyt duży rok nie może wywalić programu.
    return date(min(max(rok, 1), 9999), 12, 31)


def _dzien_wpisu(p: DodajIkze | DodajZwiazki | DodajDarowizne | DodajRehabilitacje) -> date:
    return p.data


def _dzien_internetu(p: DodajInternet) -> date:
    return _dzien_roku(p.rok)


def _dzien_listy(p: PokazOdliczenia) -> date:
    return _dzien_roku(p.rok)


def _bez_blokady(_: WierszOdliczenia) -> str:
    return ""


def _zdanie(w: WynikOdliczenia) -> str:
    return w.zdanie


def _ikze_dodaj(k: Kontekst, p: DodajIkze) -> WynikOdliczenia:
    wpis_id = usluga_odliczenia.dodaj_ikze(k, p.data, p.kwota, p.wspolnik)
    return WynikOdliczenia(wpis_id, f"Zapisano wpłatę na IKZE za {p.data.year}.")


def _zwiazki_dodaj(k: Kontekst, p: DodajZwiazki) -> WynikOdliczenia:
    wpis_id = usluga_odliczenia.dodaj_zwiazki(k, p.data, p.kwota, p.wspolnik)
    return WynikOdliczenia(wpis_id, f"Zapisano składki na związki za {p.data.year}.")


def _internet_dodaj(k: Kontekst, p: DodajInternet) -> WynikOdliczenia:
    wpis_id = usluga_odliczenia.dodaj_internet(k, p.rok, p.kwota, p.pierwszy_rok, p.wspolnik)
    return WynikOdliczenia(wpis_id, f"Zapisano odliczenie za internet za {p.rok}.")


def _darowizna_dodaj(k: Kontekst, p: DodajDarowizne) -> WynikOdliczenia:
    wpis_id = usluga_odliczenia.dodaj_darowizne(
        k,
        p.data,
        p.rodzaj,
        p.kwota,
        p.litry,
        p.obdarowany,
        p.identyfikator,
        p.kraj,
        p.obdarowany_wylaczony,
        p.w_kosztach,
        p.wspolnik,
    )
    return WynikOdliczenia(wpis_id, f"Zapisano darowiznę z {p.data:%d.%m.%Y}.")


def _darowizna_uzupelnij(k: Kontekst, p: UzupelnijDarowizne) -> WynikOdliczenia:
    wpis_id = usluga_odliczenia.uzupelnij_darowizne(k, p)
    return WynikOdliczenia(wpis_id, f"Uzupełniono darowiznę {p.id}.")


def _rehabilitacja_dodaj(k: Kontekst, p: DodajRehabilitacje) -> WynikOdliczenia:
    wpis_id = usluga_odliczenia.dodaj_rehabilitacje(
        k,
        p.data,
        p.rodzaj,
        p.kwota,
        p.dofinansowanie,
        p.orzeczenie,
        p.dochod_osoby_w_limicie,
        p.wspolnik,
    )
    return WynikOdliczenia(wpis_id, f"Zapisano wydatek rehabilitacyjny z {p.data:%d.%m.%Y}.")


def _cofnij(k: Kontekst, p: CofnijOdliczenie) -> WynikOdliczenia:
    cofniecie_id = usluga_odliczenia.cofnij_odliczenie(k, p.id, p.powod)
    return WynikOdliczenia(cofniecie_id, "Cofnięto wpis odliczenia.")


def _lista(k: Kontekst, p: PokazOdliczenia) -> ListaOdliczen:
    return usluga_odliczenia.lista_odliczen(k, p.rok, p.wspolnik)


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaOdliczen = (
    Operacja[DodajIkze, WynikOdliczenia, Never, Never]
    | Operacja[DodajZwiazki, WynikOdliczenia, Never, Never]
    | Operacja[DodajInternet, WynikOdliczenia, Never, Never]
    | Operacja[DodajDarowizne, WynikOdliczenia, Never, Never]
    | Operacja[DodajRehabilitacje, WynikOdliczenia, Never, Never]
    | Operacja[UzupelnijDarowizne, WynikOdliczenia, Never, Never]
    | Operacja[CofnijOdliczenie, WynikOdliczenia, Never, Never]
    | Operacja[PokazOdliczenia, ListaOdliczen, WierszOdliczenia, Never]
)

OPERACJE_ODLICZEN: tuple[OperacjaOdliczen, ...] = (
    Operacja(
        klucz="pit.odliczenie_ikze_dodaj",
        nazwa="Dodaj wpłatę na IKZE",
        opis="Wpłaty na IKZE w roku bez wypłat transferowych. Limit i odliczenie liczy zeznanie",
        skutek=Skutek.ZAPIS,
        polecenie=DodajIkze,
        wykonaj=_ikze_dodaj,
        pola=(
            PoleWejscia(nazwa="data", etykieta="Dzień wpłaty"),
            PoleWejscia(nazwa="kwota", etykieta="Suma wpłaty w złotych z groszami"),
            PoleWejscia(nazwa="wspolnik", etykieta="Wspólnik", nieobowiazkowe=True, gdy=_GDY_WSPOLNIK),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie=_COFNIECIE,
        cofa_operacja=CofaOperacja(operacja="pit.odliczenie_cofnij", pole_polecenia="id", pole_wyniku="id"),
        dzien=_dzien_wpisu,
    ),
    Operacja(
        klucz="pit.odliczenie_zwiazki_dodaj",
        nazwa="Dodaj składki na związki zawodowe",
        opis="Składki zapłacone w roku na związki zawodowe. Limit liczy zeznanie",
        skutek=Skutek.ZAPIS,
        polecenie=DodajZwiazki,
        wykonaj=_zwiazki_dodaj,
        pola=(
            PoleWejscia(nazwa="data", etykieta="Dzień zapłaty"),
            PoleWejscia(nazwa="kwota", etykieta="Kwota składki w złotych z groszami"),
            PoleWejscia(nazwa="wspolnik", etykieta="Wspólnik", nieobowiazkowe=True, gdy=_GDY_WSPOLNIK),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie=_COFNIECIE,
        cofa_operacja=CofaOperacja(operacja="pit.odliczenie_cofnij", pole_polecenia="id", pole_wyniku="id"),
        dzien=_dzien_wpisu,
    ),
    Operacja(
        klucz="pit.odliczenie_internet_dodaj",
        nazwa="Dodaj odliczenie za internet",
        opis="Wydatki na internet za rok. Program sprawdza prawo do ulgi przed zapisem i podaje rok, w którym ulga "
        "zaczęła się po raz pierwszy",
        skutek=Skutek.ZAPIS,
        polecenie=DodajInternet,
        wykonaj=_internet_dodaj,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok zeznania"),
            PoleWejscia(nazwa="kwota", etykieta="Wydatki na internet w złotych z groszami"),
            PoleWejscia(
                nazwa="pierwszy_rok",
                etykieta="Rok, w którym odliczono ulgę po raz pierwszy",
                podpowiedz="Przy kwocie większej od zera to pole jest wymagane.",
            ),
            PoleWejscia(nazwa="wspolnik", etykieta="Wspólnik", nieobowiazkowe=True, gdy=_GDY_WSPOLNIK),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie=_COFNIECIE,
        cofa_operacja=CofaOperacja(operacja="pit.odliczenie_cofnij", pole_polecenia="id", pole_wyniku="id"),
        dzien=_dzien_internetu,
    ),
    Operacja(
        klucz="pit.darowizna_dodaj",
        ekran="/pit/darowizna",
        nazwa="Dodaj darowiznę",
        opis="Darowizna z dnia przekazania. Krew podaje się w litrach, a reszta w kwocie z kraju obdarowanego",
        skutek=Skutek.ZAPIS,
        polecenie=DodajDarowizne,
        wykonaj=_darowizna_dodaj,
        pola=(
            PoleWejscia(nazwa="data", etykieta="Dzień przekazania"),
            PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj darowizny", nazwy=_NAZWY_DAROWIZNY),
            PoleWejscia(
                nazwa="kwota",
                etykieta="Kwota darowizny w złotych z groszami",
                podpowiedz="Przy krwi pola nie wypełniaj, kwotę liczy program z litrów.",
            ),
            PoleWejscia(
                nazwa="litry",
                etykieta="Litry krwi",
                podpowiedz="Tylko przy krwi, najwyżej 6 miejsc po przecinku.",
            ),
            PoleWejscia(nazwa="obdarowany", etykieta="Nazwa obdarowanego", nieobowiazkowe=True),
            PoleWejscia(nazwa="identyfikator", etykieta="Numer identyfikacyjny obdarowanego", nieobowiazkowe=True),
            PoleWejscia(
                nazwa="kraj",
                etykieta="Kraj obdarowanego",
                podpowiedz="Dwie wielkie litery, np. PL. Przy krwi pole zostaje puste.",
            ),
            PoleWejscia(
                nazwa="obdarowany_wylaczony",
                etykieta="Obdarowany jest osobą fizyczną albo producentem z art. 26 ust. 5 pkt 2",
            ),
            PoleWejscia(nazwa="w_kosztach", etykieta="Darowizna jest kosztem uzyskania przychodów"),
            PoleWejscia(nazwa="wspolnik", etykieta="Wspólnik", nieobowiazkowe=True, gdy=_GDY_WSPOLNIK),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie=_COFNIECIE,
        cofa_operacja=CofaOperacja(operacja="pit.odliczenie_cofnij", pole_polecenia="id", pole_wyniku="id"),
        dzien=_dzien_wpisu,
    ),
    Operacja(
        klucz="pit.rehabilitacja_dodaj",
        nazwa="Dodaj wydatek na ulgę rehabilitacyjną",
        opis="Wydatek na rehabilitację w dniu poniesienia. Prawo do ulgi i limity liczy zeznanie",
        skutek=Skutek.ZAPIS,
        polecenie=DodajRehabilitacje,
        wykonaj=_rehabilitacja_dodaj,
        pola=(
            PoleWejscia(nazwa="data", etykieta="Dzień poniesienia wydatku"),
            PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj wydatku", nazwy=_NAZWY_REHABILITACJI),
            PoleWejscia(nazwa="kwota", etykieta="Kwota wydatku w złotych z groszami"),
            PoleWejscia(
                nazwa="dofinansowanie",
                etykieta="Dofinansowanie w złotych z groszami",
                podpowiedz="Wpisz 0, gdy wydatek nie był dofinansowany.",
            ),
            PoleWejscia(
                nazwa="orzeczenie",
                etykieta="Osoba, której dotyczy wydatek, ma orzeczenie",
            ),
            PoleWejscia(
                nazwa="dochod_osoby_w_limicie",
                etykieta="Dochód osoby na utrzymaniu mieści się w limicie",
                podpowiedz="Dla podatnika, który jest tą osobą, wpisz tak.",
            ),
            PoleWejscia(nazwa="wspolnik", etykieta="Wspólnik", nieobowiazkowe=True, gdy=_GDY_WSPOLNIK),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie=_COFNIECIE,
        cofa_operacja=CofaOperacja(operacja="pit.odliczenie_cofnij", pole_polecenia="id", pole_wyniku="id"),
        dzien=_dzien_wpisu,
    ),
    Operacja(
        klucz="pit.darowizna_uzupelnij",
        nazwa="Uzupełnij darowiznę",
        opis="Dopisuje brakujące odpowiedzi do darowizny. Wpis cofa się i zapisuje od nowa z tymi samymi danymi",
        skutek=Skutek.ZAPIS,
        polecenie=UzupelnijDarowizne,
        wykonaj=_darowizna_uzupelnij,
        pola=(
            PoleWejscia(nazwa="id", etykieta="Numer darowizny"),
            PoleWejscia(
                nazwa="obdarowany_wylaczony",
                etykieta="Obdarowany jest osobą fizyczną albo producentem z art. 26 ust. 5 pkt 2",
                podpowiedz="Zostaw puste, gdy odpowiedź nie zmienia się.",
            ),
            PoleWejscia(
                nazwa="w_kosztach",
                etykieta="Darowizna jest kosztem uzyskania przychodów",
                podpowiedz="Zostaw puste, gdy odpowiedź nie zmienia się.",
            ),
            PoleWejscia(
                nazwa="kraj",
                etykieta="Kraj obdarowanego",
                podpowiedz="Dwie wielkie litery, np. PL. Zostaw puste, gdy kraj nie zmienia się.",
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie="Uzupełnij darowiznę ponownie.",
    ),
    Operacja(
        klucz="pit.odliczenie_cofnij",
        nazwa="Cofnij wpis odliczenia",
        opis="Cofnięcie zdejmuje wpis z roku, a wpis zostaje w bazie",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijOdliczenie,
        wykonaj=_cofnij,
        pola=(
            PoleWejscia(nazwa="id", etykieta="Numer wpisu"),
            PoleWejscia(nazwa="powod", etykieta="Powód cofnięcia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie=_COFNIECIE_WPISU,
    ),
    Operacja(
        klucz="pit.odliczenia",
        nazwa="Odliczenia w zeznaniu",
        opis="Wpisy odliczeń za wybrany rok. Lista nic nie liczy ani nie zapisuje",
        skutek=Skutek.ODCZYT,
        polecenie=PokazOdliczenia,
        wykonaj=_lista,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok", podpowiedz="Program nie wybiera roku sam, wpisz go."),
            PoleWejscia(nazwa="wspolnik", etykieta="Wspólnik", nieobowiazkowe=True, gdy=_GDY_WSPOLNIK),
        ),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku(nazwa="id", naglowek="Numer"),
                KolumnaWyniku(nazwa="data", naglowek="Data"),
                KolumnaWyniku(nazwa="opis", naglowek="Opis"),
                KolumnaWyniku(nazwa="kwota", naglowek="Kwota"),
                KolumnaWyniku(nazwa="litry", naglowek="Litry"),
            ),
            pusto="Nie ma wpisanych odliczeń za ten rok.",
            czynnosci=(
                CzynnoscWiersza(
                    operacja="pit.odliczenie_cofnij",
                    z_wiersza=(("id", "id"),),
                    blokada=_bez_blokady,
                ),
            ),
        ),
        menu=Menu("PIT", 63),
        dzien=_dzien_listy,
    ),
)
