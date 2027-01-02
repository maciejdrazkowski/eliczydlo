"""Operacje informacji o dochodach: wpisy PIT-11, PIT-11A i PIT-40A, ich wycofanie, lista roku i zestawienie."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.pit import usluga
from eliczydlo.moduly.pit.dane_informacje import (
    DodajInformacje,
    InformacjaPit,
    ListaInformacji,
    OdczytRoku,
    RodzajInformacji,
    WycofajInformacje,
    WynikInformacji,
    ZestawienieInformacji,
    ZestawienieZrodla,
    ZrodloInformacji,
)
from eliczydlo.moduly.pit.reguly_informacje import OD
from eliczydlo.moduly.pit.reguly_wspolne import brak_nie_osoba
from eliczydlo.moduly.rdzen.numery import sprawdz_nip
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
from eliczydlo.silnik.odmowa import OpisOdmowy
from eliczydlo.silnik.wybor import Dostepnosc, Gdy, Stan

_NAZWY_RODZAJU = (
    (RodzajInformacji.PIT_11, "PIT-11"),
    (RodzajInformacji.PIT_11A, "PIT-11A"),
    (RodzajInformacji.PIT_40A, "PIT-40A"),
)
_NAZWY_ZRODLA = tuple((zrodlo, usluga.nazwa_zrodla(zrodlo)) for zrodlo in ZrodloInformacji)

# Pole wspólnika ma się pokazać tylko w spółce cywilnej, bo tylko tam dane należą do wspólnika.
_GDY_WSPOLNIK = Gdy(opodatkowanie=(Opodatkowanie.U_WSPOLNIKOW,))

_POLA_ROKU = (
    PoleWejscia(nazwa="rok", etykieta="Rok dochodu", podpowiedz="Program nie wybiera roku sam, wpisz go."),
    PoleWejscia(nazwa="wspolnik_id", etykieta="Wspólnik", gdy=_GDY_WSPOLNIK),
)


def _dzien_roku(rok: int) -> date:
    # Dzień wybiera stan prawny do formularza, a zły rok odmawia usługa, więc zbyt duży rok nie może tu wywalić programu.
    return date(min(max(rok, 1), 9999), 12, 31)


def _dzien(p: DodajInformacje | OdczytRoku) -> date:
    return _dzien_roku(p.rok)


def _dostepnosc(k: Kontekst, dzien: date) -> Dostepnosc:
    # Spółka z o.o. nie płaci PIT, więc informacji o dochodach dla jej osoby nie ma. Odmowę daje reguła.
    brak = brak_nie_osoba(OD)
    if brak.gdy.pasuje(k.firma.na_dzien(dzien)):
        return Dostepnosc(
            brak.stan,
            OpisOdmowy(
                kod=brak.kod,
                komunikat=brak.komunikat,
                co_dalej=brak.co_dalej,
                pole=None,
                przepisy=brak.przepisy,
            ),
        )
    return Dostepnosc(Stan.LICZY, None)


def _bez_blokady(_: InformacjaPit) -> str:
    return ""


def _ostrzezenie_nip(informacja: InformacjaPit) -> str:
    return f"Informacja {informacja.id}: NIP płatnika ma błędną cyfrę kontrolną, przepisz go z dokumentu."


def _lista(k: Kontekst, p: OdczytRoku) -> ListaInformacji:
    # Stary program nie sprawdzał NIP, więc przeniesiony wpis może mieć zły numer. Lista go pokazuje, a nie ukrywa.
    wiersze = usluga.informacje_roku(k, p.rok, p.wspolnik_id)
    return ListaInformacji(
        wiersze=wiersze,
        uwagi=tuple(_ostrzezenie_nip(i) for i in wiersze if not sprawdz_nip(i.platnik_nip)),
    )


def _zestawienie(k: Kontekst, p: OdczytRoku) -> ZestawienieInformacji:
    return usluga.zestawienie_informacji(k, p.rok, p.wspolnik_id)


def _zdanie(w: WynikInformacji) -> str:
    return w.zdanie


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R zostaje Never.
type OperacjaInformacji = (
    Operacja[OdczytRoku, ListaInformacji, InformacjaPit, Never]
    | Operacja[DodajInformacje, WynikInformacji, Never, Never]
    | Operacja[WycofajInformacje, WynikInformacji, Never, Never]
    | Operacja[OdczytRoku, ZestawienieInformacji, ZestawienieZrodla, Never]
)

OPERACJE_INFORMACJE: tuple[OperacjaInformacji, ...] = (
    Operacja(
        klucz="pit.informacje",
        nazwa="Informacje o dochodach",
        opis="Lista PIT-11, PIT-11A i PIT-40A za wybrany rok bez wycofanych",
        skutek=Skutek.ODCZYT,
        polecenie=OdczytRoku,
        wykonaj=_lista,
        pola=_POLA_ROKU,
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku(nazwa="id", naglowek="Numer"),
                KolumnaWyniku(nazwa="rodzaj", naglowek="Rodzaj", nazwy=_NAZWY_RODZAJU),
                KolumnaWyniku(nazwa="platnik_nazwa", naglowek="Płatnik"),
                KolumnaWyniku(nazwa="zrodlo", naglowek="Źródło", nazwy=_NAZWY_ZRODLA),
                KolumnaWyniku(nazwa="dochod", naglowek="Dochód"),
                KolumnaWyniku(nazwa="zwolnione", naglowek="Przychód zwolniony", brak="brak odpowiedzi"),
            ),
            panel=(
                KolumnaWyniku(nazwa="przychod", naglowek="Przychód razem"),
                KolumnaWyniku(nazwa="koszty", naglowek="Koszty"),
                KolumnaWyniku(nazwa="zaliczka", naglowek="Zaliczka"),
                KolumnaWyniku(nazwa="skladki_spoleczne", naglowek="Składki społeczne"),
                KolumnaWyniku(nazwa="platnik_nip", naglowek="NIP płatnika"),
            ),
            pusto="Nie ma informacji o dochodach za ten rok.",
            dodaj="pit.informacja_dodaj",
            czynnosci=(
                CzynnoscWiersza(
                    operacja="pit.informacja_wycofaj",
                    z_wiersza=(("id", "id"),),
                    blokada=_bez_blokady,
                ),
            ),
        ),
        dzien=_dzien,
        dostepnosc=_dostepnosc,
        menu=Menu("Podatki", 30),
    ),
    Operacja(
        klucz="pit.informacja_dodaj",
        nazwa="Dodaj informację o dochodach",
        opis="Informacja PIT-11, PIT-11A albo PIT-40A od płatnika. Poprawka to wycofanie i nowy wpis",
        skutek=Skutek.ZAPIS,
        polecenie=DodajInformacje,
        wykonaj=usluga.dodaj_informacje,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok dochodu", podpowiedz="Program nie wybiera roku sam, wpisz go."),
            PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj informacji", nazwy=_NAZWY_RODZAJU),
            PoleWejscia(nazwa="platnik_nazwa", etykieta="Nazwa płatnika"),
            PoleWejscia(nazwa="platnik_nip", etykieta="NIP płatnika"),
            PoleWejscia(nazwa="zrodlo", etykieta="Źródło dochodu", nazwy=_NAZWY_ZRODLA),
            PoleWejscia(
                nazwa="przychod",
                etykieta="Przychód razem z przychodem zwolnionym, w złotych z groszami",
            ),
            PoleWejscia(nazwa="koszty", etykieta="Koszty uzyskania przychodu, w złotych z groszami"),
            PoleWejscia(nazwa="zaliczka", etykieta="Zaliczka na podatek, w złotych z groszami"),
            PoleWejscia(nazwa="skladki_spoleczne", etykieta="Składki społeczne, w złotych z groszami"),
            PoleWejscia(
                nazwa="zwolnione",
                etykieta="Przychód zwolniony (powrót, rodzina 4+, senior), puste znaczy brak odpowiedzi",
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="uwagi", etykieta="Uwagi", nieobowiazkowe=True),
            PoleWejscia(nazwa="wspolnik_id", etykieta="Wspólnik", gdy=_GDY_WSPOLNIK),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie="Wycofanie informacji: pit.informacja_wycofaj z jej numerem.",
        cofa_operacja=CofaOperacja(operacja="pit.informacja_wycofaj", pole_polecenia="id", pole_wyniku="id"),
        dzien=_dzien,
        dostepnosc=_dostepnosc,
    ),
    Operacja(
        klucz="pit.informacja_wycofaj",
        nazwa="Wycofaj informację o dochodach",
        opis="Wycofanie zdejmuje informację z listy roku, a wpis zostaje w bazie",
        skutek=Skutek.ZAPIS,
        polecenie=WycofajInformacje,
        wykonaj=usluga.wycofaj_informacje,
        pola=(PoleWejscia(nazwa="id", etykieta="Numer informacji"),),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie="Wycofaną informację wpisz ponownie.",
    ),
    Operacja(
        klucz="pit.informacje_zestawienie",
        nazwa="Zestawienie informacji o dochodach",
        opis="Dochód i strata każdego źródła z informacji za rok, bez dochodu z działalności",
        skutek=Skutek.ODCZYT,
        polecenie=OdczytRoku,
        wykonaj=_zestawienie,
        pola=_POLA_ROKU,
        wynik=WynikLista[ZestawienieZrodla](
            kolumny=(
                KolumnaWyniku(nazwa="zrodlo", naglowek="Źródło", nazwy=_NAZWY_ZRODLA),
                KolumnaWyniku(nazwa="przychod", naglowek="Przychód"),
                KolumnaWyniku(nazwa="koszty", naglowek="Koszty"),
                KolumnaWyniku(nazwa="dochod", naglowek="Dochód"),
                KolumnaWyniku(nazwa="strata", naglowek="Strata"),
                KolumnaWyniku(nazwa="zwolnione", naglowek="Przychód zwolniony", brak="brak odpowiedzi"),
            ),
            panel=(
                KolumnaWyniku(nazwa="zaliczka", naglowek="Zaliczka"),
                KolumnaWyniku(nazwa="skladki_spoleczne", naglowek="Składki społeczne"),
            ),
            pusto="Nie ma informacji o dochodach za ten rok.",
            suma=(("dochod", "razem_dochody"), ("strata", "razem_straty")),
        ),
        dzien=_dzien,
        dostepnosc=_dostepnosc,
    ),
)
