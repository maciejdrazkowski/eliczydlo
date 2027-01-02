"""Operacje kartoteki składek właściciela: okres ubezpieczenia, podstawa z etatu i umowy zlecenia u innego płatnika."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.rdzen import usluga_osoby
from eliczydlo.moduly.rdzen.dane_osoby import Rola
from eliczydlo.moduly.zus import usluga_kartoteka
from eliczydlo.moduly.zus.dane_kartoteka import (
    PodstawaZdrowotnej,
    Skladka,
    SkutekZapisu,
    WynikZapisu,
    ZakonczOkres,
    ZapiszOkres,
    ZapiszPodstaweEtatu,
    ZapiszZlecenieObce,
    ZmianaPodstawy,
    ZmienPodstaweZlecenia,
)
from eliczydlo.operacje.deklaracja import KolumnaWyniku, KrokPotwierdzenia, Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.kontekst import Kontekst

# Osoby, których okres ubezpieczenia może dotyczyć: właściciel, wspólnik i osoba współpracująca.
_ROLE_OKRESU = (Rola.WLASCICIEL, Rola.WSPOLNIK, Rola.OSOBA_WSPOLPRACUJACA)

_NAZWY_SKLADEK = (
    (Skladka.EMERYTALNE, "Emerytalne"),
    (Skladka.RENTOWE, "Rentowe"),
    (Skladka.WYPADKOWE, "Wypadkowe"),
    (Skladka.CHOROBOWE, "Chorobowe"),
    (Skladka.ZDROWOTNE, "Zdrowotne"),
)
_NAZWY_PODSTAWY_ZDROWOTNEJ = (
    (PodstawaZdrowotnej.DOCHOD, "Dochód"),
    (PodstawaZdrowotnej.PRZYCHOD, "Przychód"),
    (PodstawaZdrowotnej.RYCZALT, "Ryczałt"),
)
_NAZWY_ZMIANY_PODSTAWY = (
    (ZmianaPodstawy.BEZ_ZMIAN, "Bez zmian"),
    (ZmianaPodstawy.NAJNIZSZA, "Najniższa"),
    (ZmianaPodstawy.KWOTA, "Kwota"),
)

_DANE_POTWIERDZENIA = (
    KolumnaWyniku(nazwa="przed", naglowek="Było"),
    KolumnaWyniku(nazwa="po", naglowek="Będzie"),
    KolumnaWyniku(nazwa="do_korekty", naglowek="Do korekty"),
    KolumnaWyniku(nazwa="uwagi", naglowek="Uwagi"),
)


def _wybory_osob(k: Kontekst, dzien: date) -> tuple[tuple[str, str], ...]:
    return tuple(
        (str(o.id), f"{o.imie} {o.nazwisko}") for o in usluga_osoby.osoby(k, None) if o.rola in _ROLE_OKRESU
    )


def _zdanie_zapisu(w: WynikZapisu) -> str:
    return f"Zapisano wpis (numer {w.id})."


def _pytanie(p: SkutekZapisu) -> str:
    return f"Zapisać? Było: {p.przed}. Będzie: {p.po}."


type OperacjaKartoteki = (
    Operacja[ZapiszOkres, WynikZapisu, Never, SkutekZapisu]
    | Operacja[ZakonczOkres, WynikZapisu, Never, SkutekZapisu]
    | Operacja[ZapiszPodstaweEtatu, WynikZapisu, Never, SkutekZapisu]
    | Operacja[ZapiszZlecenieObce, WynikZapisu, Never, SkutekZapisu]
    | Operacja[ZmienPodstaweZlecenia, WynikZapisu, Never, SkutekZapisu]
)

OPERACJE: tuple[OperacjaKartoteki, ...] = (
    Operacja(
        klucz="zus.okres_zapisz",
        nazwa="Okres ubezpieczenia",
        opis="Zapisuje okres ubezpieczenia osoby z tytułem, składkami i podstawą. Zmiany dotyczą już rozliczonych miesięcy.",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszOkres,
        wykonaj=usluga_kartoteka.zapisz_okres,
        pola=(
            PoleWejscia(
                nazwa="id", etykieta="Numer wpisu do poprawki", nieobowiazkowe=True,
                podpowiedz="Puste przy nowym okresie, numer istniejącego wpisu przy poprawce.",
            ),
            PoleWejscia(nazwa="osoba_id", etykieta="Osoba", wybory=_wybory_osob),
            PoleWejscia(nazwa="kod_tytulu", etykieta="Kod tytułu", podpowiedz="Cztery cyfry, na przykład 0510."),
            PoleWejscia(nazwa="od", etykieta="Od", podpowiedz="Pierwszy dzień okresu."),
            PoleWejscia(nazwa="do", etykieta="Do", nieobowiazkowe=True, podpowiedz="Puste, gdy okres trwa."),
            PoleWejscia(nazwa="zakres", etykieta="Składki", nazwy=_NAZWY_SKLADEK),
            PoleWejscia(
                nazwa="podstawa_zdrowotnej", etykieta="Podstawa zdrowotnej", nazwy=_NAZWY_PODSTAWY_ZDROWOTNEJ,
            ),
            PoleWejscia(nazwa="zmiana_podstawy", etykieta="Podstawa składek", nazwy=_NAZWY_ZMIANY_PODSTAWY),
            PoleWejscia(nazwa="podstawa_deklarowana", etykieta="Podstawa zadeklarowana", nieobowiazkowe=True),
            PoleWejscia(nazwa="zgloszono", etykieta="Zgłoszono", nieobowiazkowe=True),
            PoleWejscia(nazwa="rezygnacja_z_ulgi", etykieta="Rezygnacja z ulgi"),
            PoleWejscia(nazwa="wspolpracuje_z", etykieta="Osoba, z którą współpracuje", nieobowiazkowe=True),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Popraw wpis albo go wycofaj z podaniem powodu.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga_kartoteka.podglad_zapisz_okres,
            pytanie=_pytanie,
            dane=_DANE_POTWIERDZENIA,
            przycisk="Zapisz okres",
        ),
    ),
    Operacja(
        klucz="zus.okres_zakoncz",
        nazwa="Zakończ okres ubezpieczenia",
        opis="Kończy otwarty okres ubezpieczenia ostatnim dniem.",
        skutek=Skutek.ZAPIS,
        polecenie=ZakonczOkres,
        wykonaj=usluga_kartoteka.zakoncz_okres,
        pola=(
            PoleWejscia(nazwa="okres_id", etykieta="Numer okresu"),
            PoleWejscia(nazwa="do", etykieta="Ostatni dzień okresu"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Popraw wpis albo go wycofaj z podaniem powodu.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga_kartoteka.podglad_zakoncz_okres,
            pytanie=_pytanie,
            dane=_DANE_POTWIERDZENIA,
            przycisk="Zakończ okres",
        ),
    ),
    Operacja(
        klucz="zus.etat_zapisz",
        nazwa="Podstawa z etatu",
        opis="Zapisuje miesięczną podstawę z etatu u innego płatnika, z której liczy się limit roczny.",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszPodstaweEtatu,
        wykonaj=usluga_kartoteka.zapisz_podstawe_etatu,
        pola=(
            PoleWejscia(
                nazwa="id", etykieta="Numer wpisu do poprawki", nieobowiazkowe=True,
                podpowiedz="Puste przy nowym wpisie, numer istniejącego przy poprawce tego miesiąca.",
            ),
            PoleWejscia(nazwa="osoba_id", etykieta="Osoba", wybory=_wybory_osob),
            PoleWejscia(nazwa="miesiac_od", etykieta="Pierwszy miesiąc", podpowiedz="Miesiąc, od którego liczy się kwota."),
            PoleWejscia(nazwa="miesiac_do", etykieta="Ostatni miesiąc", nieobowiazkowe=True),
            PoleWejscia(nazwa="kwota", etykieta="Kwota miesięczna"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Popraw wpis tego samego miesiąca albo go wycofaj z podaniem powodu.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga_kartoteka.podglad_zapisz_podstawe_etatu,
            pytanie=_pytanie,
            dane=_DANE_POTWIERDZENIA,
            przycisk="Zapisz podstawę z etatu",
        ),
    ),
    Operacja(
        klucz="zus.zlecenie_zapisz",
        nazwa="Umowa zlecenia u innego płatnika",
        opis="Zapisuje umowę zlecenia, z której składki liczą się do limitu rocznego.",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszZlecenieObce,
        wykonaj=usluga_kartoteka.zapisz_zlecenie_obce,
        pola=(
            PoleWejscia(nazwa="osoba_id", etykieta="Osoba", wybory=_wybory_osob),
            PoleWejscia(nazwa="od", etykieta="Od"),
            PoleWejscia(nazwa="do", etykieta="Do"),
            PoleWejscia(nazwa="podstawa", etykieta="Podstawa miesięczna"),
            PoleWejscia(nazwa="wybrany_tytul", etykieta="Wybrany tytuł podlegania"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Cofnij wpis z podaniem powodu.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga_kartoteka.podglad_zapisz_zlecenie_obce,
            pytanie=_pytanie,
            dane=_DANE_POTWIERDZENIA,
            przycisk="Zapisz umowę",
        ),
    ),
    Operacja(
        klucz="zus.zlecenie_podstawa_zmien",
        nazwa="Zmiana podstawy zlecenia",
        opis="Zmienia podstawę umowy zlecenia od wskazanego miesiąca.",
        skutek=Skutek.ZAPIS,
        polecenie=ZmienPodstaweZlecenia,
        wykonaj=usluga_kartoteka.zmien_podstawe_zlecenia,
        pola=(
            PoleWejscia(nazwa="osoba_id", etykieta="Osoba", wybory=_wybory_osob),
            PoleWejscia(nazwa="umowa_od", etykieta="Początek umowy"),
            PoleWejscia(nazwa="od_miesiaca", etykieta="Od miesiąca"),
            PoleWejscia(nazwa="podstawa", etykieta="Nowa podstawa miesięczna"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Cofnij wpis z podaniem powodu.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga_kartoteka.podglad_zmien_podstawe_zlecenia,
            pytanie=_pytanie,
            dane=_DANE_POTWIERDZENIA,
            przycisk="Zmień podstawę",
        ),
    ),
)
