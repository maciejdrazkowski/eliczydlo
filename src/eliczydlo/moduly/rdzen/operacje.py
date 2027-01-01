"""Operacje modułu rdzen: założenie firmy, aktualizacja bazy, kopie ksiąg i kopia bazy do pobrania."""

from __future__ import annotations

from eliczydlo.moduly.rdzen import usluga
from eliczydlo.moduly.rdzen.dane import (
    AktualizujBaze,
    OpodatkowanieNowejFirmy,
    WyslijKopie,
    UstawSkroty,
    ZalozFirme,
    ZrobKopie,
)
from eliczydlo.moduly.rdzen.operacje_zapisy import OPERACJE_ZAPISY
from eliczydlo.moduly.rdzen.przepisy import (
    BrakiRoku,
    PokazPrzepis,
    WynikBrakow,
    WynikPrzepisu,
    braki_przepisow,
    pokaz_przepis,
)
from eliczydlo.moduly.rdzen.usluga import Kopia
from eliczydlo.operacje.deklaracja import (
    Menu,
    Nazwy,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
    WynikPlik,
    Zakres,
)
from eliczydlo.silnik.firma import Forma, StatusVat
from eliczydlo.silnik.pliki import Plik

# Cała kopia trzyma się w pamięci przy wysyłaniu, więc większej nie wydaje się zdalnie.
LIMIT_KOPII_BAJTOW = 256 * 1024 * 1024

NAZWY_FORMY: Nazwy = (
    (Forma.JDG, "Jednoosobowa działalność"),
    (Forma.SPOLKA_CYWILNA, "Spółka cywilna"),
    (Forma.SPOLKA_ZOO, "Spółka z ograniczoną odpowiedzialnością"),
)
NAZWY_OPODATKOWANIA: Nazwy = (
    (OpodatkowanieNowejFirmy.SKALA, "Skala podatkowa"),
    (OpodatkowanieNowejFirmy.LINIOWY, "Podatek liniowy"),
    (OpodatkowanieNowejFirmy.RYCZALT, "Ryczałt"),
    (OpodatkowanieNowejFirmy.CIT, "CIT"),
    (OpodatkowanieNowejFirmy.CIT_ESTONSKI, "CIT estoński"),
    (OpodatkowanieNowejFirmy.U_WSPOLNIKOW, "U wspólników"),
    (OpodatkowanieNowejFirmy.KARTA, "Karta podatkowa"),
)
NAZWY_VAT: Nazwy = (
    (StatusVat.CZYNNY, "Czynny"),
    (StatusVat.ZWOLNIONY, "Zwolniony"),
)

def _zdanie_przepisu(w: WynikPrzepisu) -> str:
    wartosci = ", ".join(str(wartosc.wartosc) for wartosc in w.wartosci) or "brak wartości"
    return f"{w.nazwa}: {wartosci}. Stan prawny na {w.stan_prawny.isoformat()}."


def _zdanie_brakow(w: WynikBrakow) -> str:
    if not w.braki:
        return f"Na {w.rok} rok nie brakuje wartości przepisów."
    return " ".join(f"{b.nazwa} od {b.od.isoformat()}: {b.gdzie_szukac}." for b in w.braki)


OPERACJE_RDZENIA = (
    Operacja(
        klucz="rdzen.kopia",
        nazwa="Kopia bazy",
        opis="Oddaje kopię bazy otwartej firmy jako plik do odczytu.",
        skutek=Skutek.ODCZYT,
        polecenie=Kopia,
        wykonaj=usluga.kopia,
        pola=(),
        wynik=WynikPlik(limit_bajtow=LIMIT_KOPII_BAJTOW),
    ),
    Operacja(
        klucz="rdzen.firma_zaloz",
        nazwa="Załóż firmę",
        opis="Zakłada nową firmę: katalog, config, bazę z migracjami, podmiot, formę i profile.",
        skutek=Skutek.ZAPIS,
        polecenie=ZalozFirme,
        wykonaj=usluga.firma_zaloz,
        zakres=Zakres.PROGRAM,
        pola=(
            PoleWejscia("nip", "NIP firmy"),
            PoleWejscia("nazwa", "Nazwa firmy"),
            PoleWejscia("forma", "Forma", nazwy=NAZWY_FORMY),
            PoleWejscia("opodatkowanie", "Opodatkowanie", nazwy=NAZWY_OPODATKOWANIA),
            PoleWejscia("vat", "Status VAT", nazwy=NAZWY_VAT),
            PoleWejscia("data_rozpoczecia", "Dzień rozpoczęcia"),
            PoleWejscia("katalog", "Katalog firmy", "Katalog musi być pusty albo nie istnieć."),
        ),
        wynik=WynikKarta(lambda w: f"Założono firmę o NIP {w.nip}."),
        cofniecie="Program nie usuwa założonej firmy. Gdy założono ją omyłkowo, usuń katalog firmy ręcznie.",
    ),
    Operacja(
        klucz="rdzen.baza_aktualizuj",
        nazwa="Aktualizuj bazę",
        opis="Sprawdza kopię bazy, a potem stosuje oczekujące migracje.",
        skutek=Skutek.ZAPIS,
        polecenie=AktualizujBaze,
        wykonaj=usluga.baza_aktualizuj,
        zakres=Zakres.PROGRAM,
        pola=(),
        wynik=WynikKarta(
            lambda w: "Baza jest aktualna."
            if not w.migracje
            else f"Zastosowano migracje: {', '.join(w.migracje)}."
        ),
        cofniecie="Kopia sprzed aktualizacji zostaje w katalogu kopii. Odtworzenie z niej przywraca bazę sprzed migracji.",
        menu=Menu("Ustawienia", 10),
    ),
    Operacja(
        klucz="rdzen.kopia_zrob",
        nazwa="Zrób kopię",
        opis="Zapisuje całą bazę firmy do nowego pliku kopii i dopisuje jej wpis.",
        skutek=Skutek.ZAPIS,
        polecenie=ZrobKopie,
        wykonaj=usluga.kopia_zrob,
        pola=(
            PoleWejscia(
                "raz_dziennie",
                "Najwyżej raz dziennie",
                "Tak: gdy dziś jest już udana kopia, nie robi nowej.",
            ),
        ),
        wynik=WynikKarta(lambda w: f"Kopia {w.nazwa_pliku or ''} jest gotowa."),
        cofniecie="Kopia nie zmienia danych firmy. Starej kopii program nie kasuje.",
        menu=Menu("Ustawienia", 20),
    ),
    Operacja(
        klucz="rdzen.kopia_wyslij",
        nazwa="Wyślij kopię",
        opis="Wysyła kopię bazy do aktywnych celów i kasuje kopie lokalne spoza okna zachowania.",
        skutek=Skutek.SIEC,
        polecenie=WyslijKopie,
        wykonaj=usluga.wyslij_kopie,
        pola=(
            PoleWejscia("kopia_id", "Numer kopii", "Puste: nowa kopia bazy."),
            PoleWejscia(
                "raz_dziennie",
                "Najwyżej raz dziennie",
                "Tak: gdy dziś jest już udana kopia, wysyła ją zamiast nowej.",
            ),
        ),
        wynik=WynikKarta(lambda w: f"Wysłano kopię {w.nazwa} do: {', '.join(w.cele)}."),
        cofniecie="Wysłanej kopii program nie cofa u celu. Usuń ją tam ręcznie, gdy nie jest potrzebna.",
    ),
    Operacja(
        klucz="rdzen.skroty_ustaw",
        nazwa="Skróty klawiszowe",
        opis="Włącza albo wyłącza skróty jednoznakowe na stronie. Ustawienie dotyczy tego komputera.",
        skutek=Skutek.ZAPIS,
        polecenie=UstawSkroty,
        wykonaj=usluga.skroty_ustaw,
        zakres=Zakres.PROGRAM,
        pola=(
            PoleWejscia(
                "wlaczone",
                "Skróty jednoznakowe",
                "Tak: skróty działają. Nie: skróty są wyłączone.",
            ),
        ),
        wynik=WynikKarta(lambda w: "Skróty są włączone." if w.wlaczone else "Skróty są wyłączone."),
        cofniecie="Ustawienie zmienisz tą samą operacją.",
        menu=Menu("Ustawienia", 30),
    ),
    Operacja(
        klucz="rdzen.przepis_pokaz",
        nazwa="Pokaż przepis",
        opis="Pokazuje wartość i brzmienie przepisu na dzień. Podaje się klucz albo ELI i jednostkę, nie oba naraz.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazPrzepis,
        wykonaj=pokaz_przepis,
        pola=(
            PoleWejscia("klucz", "Klucz przepisu", "Np. pit.liniowy_stawka. Puste, gdy podajesz ELI i jednostkę.", nieobowiazkowe=True),
            PoleWejscia("eli", "ELI aktu", "Np. DU/1991/350. Tylko razem z jednostką.", nieobowiazkowe=True),
            PoleWejscia("jednostka", "Jednostka", "Np. art. 30c ust. 1. Tylko razem z ELI.", nieobowiazkowe=True),
            PoleWejscia("dzien", "Dzień"),
        ),
        wynik=WynikKarta(_zdanie_przepisu),
        menu=Menu("Doradca", 10),
    ),
    Operacja(
        klucz="rdzen.przepisy_braki",
        nazwa="Braki przepisów",
        opis="Wymienia przepisy, których nie ma wartości na dany rok, i wskazuje, gdzie szukać ich tekstu.",
        skutek=Skutek.ODCZYT,
        polecenie=BrakiRoku,
        wykonaj=braki_przepisow,
        pola=(PoleWejscia("rok", "Rok"),),
        wynik=WynikKarta(_zdanie_brakow),
        menu=Menu("Doradca", 20),
    ),
)

OPERACJE = (*OPERACJE_RDZENIA, *OPERACJE_ZAPISY)
