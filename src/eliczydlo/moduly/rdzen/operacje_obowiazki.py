"""Operacje obowiązków: opłata za środowisko, gotówka AML, PKD, opłata za pełnomocnictwo i złożenie wykazu.

Żadnych reguł, SQL ani sieci. Każda operacja wywołuje funkcję z `usluga_obowiazki`.
"""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.rdzen import usluga_obowiazki
from eliczydlo.moduly.rdzen.dane_obowiazki import (
    Adresat,
    Kierunek,
    Pelnomocnictwo,
    RodzajKorzystania,
    SprawdzGotowke,
    SprawdzPelnomocnictwo,
    SprawdzPkd,
    SprawdzSrodowisko,
    ZapiszZlozenieSrodowiska,
)
from eliczydlo.operacje.deklaracja import Nazwy, Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.kwoty import wartosc_tekst
from eliczydlo.silnik.slad import Obliczenie

NAZWY_RODZAJU: Nazwy = (
    (RodzajKorzystania.GAZY_I_PYLY, "Gazy i pyły"),
    (RodzajKorzystania.UPRAWNIENIA_DO_EMISJI, "Uprawnienia do emisji"),
    (RodzajKorzystania.SKLADOWANIE_ODPADOW, "Składowanie odpadów"),
)
NAZWY_KIERUNKU: Nazwy = (
    (Kierunek.PRZYJETA, "Przyjęta"),
    (Kierunek.DOKONANA, "Dokonana"),
)
NAZWY_PELNOMOCNICTWA: Nazwy = (
    (Pelnomocnictwo.DEKLARACJE_ELEKTRONICZNE, "Podpisywanie deklaracji elektronicznych"),
    (Pelnomocnictwo.OGOLNE_PODATKOWE, "Ogólne w sprawach podatkowych"),
    (Pelnomocnictwo.INNE, "Inne"),
)
NAZWY_ADRESATA: Nazwy = (
    (Adresat.URZAD_ALBO_SAD, "Urząd albo sąd"),
    (Adresat.KSEF_LUB_KONTRAHENT, "KSeF albo kontrahent"),
)


def _zdanie_srodowiska(o: Obliczenie) -> str:
    kwota = o.kwota("do_zaplaty")
    czesci = [f"Do zapłaty za środowisko: {wartosc_tekst(kwota.wartosc, kwota.jednostka)}."]
    if o.ustalenie("bez_wykazu").wartosc is False:
        czesci.append("Trzeba złożyć wykaz opłat.")
    return " ".join(czesci)


def _zdanie_gotowki(o: Obliczenie) -> str:
    if o.ustalenie("instytucja_obowiazana").wartosc is True:
        return (
            "Firma jest instytucją obowiązaną przy tej płatności i stosuje środki bezpieczeństwa finansowego. "
            "Zgłoszenie do GIIF dotyczy wpłaty albo wypłaty ponad 15 000 euro i trzeba je złożyć w ciągu 7 dni."
        )
    return "Płatność nie wymaga zgłoszenia."


def _zdanie_pkd(o: Obliczenie) -> str:
    if o.ustalenie("wolno").wartosc is True:
        return "Kod PKD 2007 wolno użyć."
    return "Kodu PKD 2007 nie wolno użyć."


def _zdanie_pelnomocnictwa(o: Obliczenie) -> str:
    kwota = o.kwota("oplata")
    return f"Opłata za pełnomocnictwo: {wartosc_tekst(kwota.wartosc, kwota.jednostka)}."


def _zdanie_zapisu(_: None) -> str:
    return "Zapisano kwoty roku."


def _zdanie_zlozenia(_: int) -> str:
    return "Złożenie wykazu opłaty za środowisko zostało odnotowane."


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaObowiazkow = (
    Operacja[SprawdzSrodowisko, Obliczenie, Never, Never]
    | Operacja[SprawdzSrodowisko, None, Never, Never]
    | Operacja[SprawdzGotowke, Obliczenie, Never, Never]
    | Operacja[SprawdzPkd, Obliczenie, Never, Never]
    | Operacja[SprawdzPelnomocnictwo, Obliczenie, Never, Never]
    | Operacja[ZapiszZlozenieSrodowiska, int, Never, Never]
)

OPERACJE_OBOWIAZKOW: tuple[OperacjaObowiazkow, ...] = (
    Operacja(
        klucz="rdzen.srodowisko_oblicz",
        nazwa="Opłata za środowisko",
        opis="Liczy opłatę za korzystanie ze środowiska za rok i mówi, czy trzeba złożyć wykaz.",
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzSrodowisko,
        wykonaj=usluga_obowiazki.sprawdz_srodowisko,
        pola=(
            PoleWejscia("rok", "Rok korzystania"),
            PoleWejscia(
                "oplaty",
                "Opłaty roczne według stawek",
                pozycje=(
                    PoleWejscia("rodzaj", "Rodzaj korzystania", nazwy=NAZWY_RODZAJU),
                    PoleWejscia("kwota", "Kwota roczna"),
                ),
            ),
            PoleWejscia(
                "prog_uchwaly",
                "Próg z uchwały sejmiku",
                "Puste: sejmik nie podwyższył progu.",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_srodowiska),
    ),
    Operacja(
        klucz="rdzen.gotowka_sprawdz",
        nazwa="Gotówka a obowiązek AML",
        opis=(
            "Sprawdza, czy płatność gotówkowa za towar czyni firmę instytucją obowiązaną "
            "i czy trzeba ją zgłosić do GIIF."
        ),
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzGotowke,
        wykonaj=usluga_obowiazki.sprawdz_gotowke,
        pola=(
            PoleWejscia("dzien", "Dzień transakcji"),
            PoleWejscia("kierunek", "Kierunek płatności", nazwy=NAZWY_KIERUNKU),
            PoleWejscia("kwota", "Kwota płatności"),
            PoleWejscia(
                "kurs",
                "Kurs średni NBP",
                "Puste: kurs euro z dnia transakcji z bazy NBP.",
                nieobowiazkowe=True,
            ),
            PoleWejscia("za_towar", "Płatność za towar", "Nie: płatność za usługę."),
        ),
        wynik=WynikKarta(zdanie=_zdanie_gotowki),
    ),
    Operacja(
        klucz="rdzen.pkd_sprawdz",
        nazwa="Kod PKD 2007",
        opis="Sprawdza, czy w dniu użycia wolno jeszcze podać kod PKD 2007.",
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzPkd,
        wykonaj=usluga_obowiazki.sprawdz_pkd,
        pola=(
            PoleWejscia("dzien", "Dzień użycia kodu"),
            PoleWejscia(
                "zmiana_wpisu",
                "Dzień zmiany wpisu albo wniosku",
                "JDG: dzień zmiany wpisu w CEIDG. Spółka: dzień wniosku o zmianę przedmiotu działalności.",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_pkd),
    ),
    Operacja(
        klucz="rdzen.pelnomocnictwo_oplata",
        nazwa="Opłata za pełnomocnictwo",
        opis="Liczy opłatę skarbową za pełnomocnictwo według rodzaju, adresata i liczby stosunków.",
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzPelnomocnictwo,
        wykonaj=usluga_obowiazki.sprawdz_oplate_pelnomocnictwa,
        pola=(
            PoleWejscia("dzien", "Dzień złożenia dokumentu"),
            PoleWejscia("rodzaj", "Rodzaj pełnomocnictwa", nazwy=NAZWY_PELNOMOCNICTWA),
            PoleWejscia("adresat", "Adresat dokumentu", nazwy=NAZWY_ADRESATA),
            PoleWejscia("bliska_osoba", "Pełnomocnik to osoba bliska", "Małżonek, wstępny, zstępny albo rodzeństwo."),
            PoleWejscia("ubezpieczenia", "Sprawa ubezpieczeń społecznych"),
            PoleWejscia("stosunki", "Liczba stosunków pełnomocnictwa", "Liczba par mocodawca i pełnomocnik."),
        ),
        wynik=WynikKarta(zdanie=_zdanie_pelnomocnictwa),
    ),
    Operacja(
        klucz="rdzen.srodowisko_zapisz",
        nazwa="Zapisz opłaty za środowisko",
        opis="Zapisuje roczne kwoty opłaty i próg z uchwały. Ponowny zapis roku zastępuje poprzednie kwoty.",
        skutek=Skutek.ZAPIS,
        polecenie=SprawdzSrodowisko,
        wykonaj=usluga_obowiazki.zapisz_srodowisko,
        pola=(
            PoleWejscia("rok", "Rok korzystania"),
            PoleWejscia(
                "oplaty",
                "Opłaty roczne według stawek",
                pozycje=(
                    PoleWejscia("rodzaj", "Rodzaj korzystania", nazwy=NAZWY_RODZAJU),
                    PoleWejscia("kwota", "Kwota roczna"),
                ),
            ),
            PoleWejscia(
                "prog_uchwaly",
                "Próg z uchwały sejmiku",
                "Puste: sejmik nie podwyższył progu.",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Zapisz kwoty roku ponownie albo cofnij je na liście wpisów.",
    ),
    Operacja(
        klucz="rdzen.srodowisko_zlozone",
        nazwa="Złożono wykaz opłaty za środowisko",
        opis="Odnotowuje złożenie wykazu opłaty za środowisko za rok w urzędzie.",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszZlozenieSrodowiska,
        wykonaj=usluga_obowiazki.zapisz_zlozenie_srodowiska,
        pola=(
            PoleWejscia("rok", "Rok korzystania"),
            PoleWejscia("dzien_zlozenia", "Dzień złożenia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zlozenia),
        cofniecie="Cofnij złożenie na liście złożeń.",
    ),
)
