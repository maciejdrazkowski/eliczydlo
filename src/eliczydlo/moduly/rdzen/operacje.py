"""Operacje modułu rdzen: założenie firmy, aktualizacja bazy, kopie ksiąg i kopia bazy do pobrania."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.rdzen import usluga
from eliczydlo.moduly.rdzen.dane import (
    NAZWY_OPODATKOWANIA,
    AktualizujBaze,
    Motyw,
    OpodatkowanieNowejFirmy,
    StatusCit,
    WpisKopii,
    ZaliczkiCit,
    WyslijKopie,
    UstawMotyw,
    UstawSkroty,
    ZalozFirme,
    ZalozonaFirma,
    ZrobKopie,
    WynikAktualizacji,
    WynikMotywu,
    WynikSkrotow,
    WynikWysylkiKopii,
)
from eliczydlo.moduly.rdzen.operacje_firma import OPERACJE_FIRMY
from eliczydlo.moduly.rdzen.operacje_gus import OPERACJE_GUS
from eliczydlo.moduly.rdzen.operacje_haslo import OPERACJE_HASLO
from eliczydlo.moduly.rdzen.operacje_dokumenty import OPERACJE_DOKUMENTOW
from eliczydlo.moduly.rdzen.operacje_umowy import OPERACJE_UMOW
from eliczydlo.moduly.rdzen.operacje_duplikaty import OPERACJE_DUPLIKATOW
from eliczydlo.moduly.rdzen.operacje_kontrahent import OPERACJE_KONTRAHENTOW
from eliczydlo.moduly.rdzen.operacje_kopie import OPERACJE_KOPII, OPERACJE_WYSYLKI_KOPII
from eliczydlo.moduly.rdzen.operacje_kurs import OPERACJE_KURS
from eliczydlo.moduly.rdzen.operacje_niewyplacalnosc import OPERACJE_NIEWYPLACALNOSCI
from eliczydlo.moduly.rdzen.operacje_obowiazki import OPERACJE_OBOWIAZKOW
from eliczydlo.moduly.rdzen.operacje_odpady import OPERACJE_ODPADOW
from eliczydlo.moduly.rdzen.operacje_odtworzenie import OPERACJE_ODTWORZENIA
from eliczydlo.moduly.rdzen.operacje_osoby import OPERACJE_OSOB
from eliczydlo.moduly.rdzen.operacje_profile import OPERACJE_PROFILU
from eliczydlo.moduly.rdzen.operacje_zmiany_firmy import OPERACJE_ZMIANY_FIRMY
from eliczydlo.moduly.rdzen.operacje_reorganizacja import OPERACJE_REORGANIZACJI
from eliczydlo.moduly.rdzen.operacje_udzialy_podatek import OPERACJE_UDZIALOW
from eliczydlo.moduly.rdzen.operacje_kapital import OPERACJE_KAPITALU
from eliczydlo.moduly.rdzen.operacje_ksiega_udzialow import OPERACJE_KSIEGI_UDZIALOW
from eliczydlo.moduly.rdzen.operacje_obciazenia import OPERACJE_OBCIAZEN
from eliczydlo.moduly.rdzen.operacje_uchwaly import OPERACJE_UCHWAL
from eliczydlo.moduly.rdzen.operacje_zaskarzenie import OPERACJE_ZASKARZENIA
from eliczydlo.moduly.rdzen.operacje_zawiazanie import OPERACJE_ZAWIAZANIA
from eliczydlo.moduly.rdzen.operacje_zarzad import OPERACJE_ZARZADU
from eliczydlo.moduly.rdzen.operacje_umowy_zarzadu import OPERACJE_UMOWY_ZARZADU
from eliczydlo.moduly.rdzen.operacje_zgromadzenie import OPERACJE_ZGROMADZENIA
from eliczydlo.moduly.rdzen.operacje_o_programie import OPERACJE_O_PROGRAMIE
from eliczydlo.moduly.rdzen.operacje_wersja import OPERACJE_WERSJI
from eliczydlo.moduly.rdzen.operacje_wplata_podatku import OPERACJE_WPLATA_PODATKU
from eliczydlo.moduly.rdzen.operacje_wycena import OPERACJE_WYCENA
from eliczydlo.moduly.rdzen.operacje_wysylka_plikow import (
    OPERACJE_WYSYLKI_PLIKOW,
    stan_wysylki_kopii,
    zdanie_wysylki_kopii,
)
from eliczydlo.moduly.rdzen.operacje_pliki import OPERACJE_PLIKOW
from eliczydlo.moduly.rdzen.usluga_wysylka_plikow import wyslij_kopie_i_pliki
from eliczydlo.moduly.rdzen.operacje_wystapienie import OPERACJE_WYSTAPIENIA
from eliczydlo.moduly.rdzen.operacje_dzialalnosc import OPERACJE_DZIALALNOSCI
from eliczydlo.moduly.rdzen.operacje_czynnosc import OPERACJE_CZYNNOSCI
from eliczydlo.moduly.rdzen.operacje_koniec import OPERACJE_KONCA
from eliczydlo.moduly.rdzen.operacje_przeksztalcenie import OPERACJE_PRZEKSZTALCENIA
from eliczydlo.moduly.rdzen.operacje_eksport_historii import OPERACJE_EKSPORTU_HISTORII
from eliczydlo.moduly.rdzen.operacje_historia import OPERACJE_HISTORII
from eliczydlo.moduly.rdzen.operacje_zapisy import OPERACJE_ZAPISY
from eliczydlo.moduly.rdzen.operacje_podatek_lokalny import OPERACJE_PODATKOW_LOKALNYCH
from eliczydlo.moduly.rdzen.operacje_stawki_lokalne import OPERACJE_STAWEK_LOKALNYCH
from eliczydlo.moduly.rdzen.operacje_wysylki import OPERACJE_WYSYLKI
from eliczydlo.moduly.rdzen.operacje_zlozenia import OPERACJE_ZLOZENIA
from eliczydlo.moduly.rdzen.operacje_rejestr import OPERACJE_REJESTRU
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
    KolumnaWyniku,
    Menu,
    Nazwy,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
    WynikPlik,
    Zakres,
)
from eliczydlo.silnik.firma import Forma, Ksiega, StatusVat
from eliczydlo.silnik.kwoty import wartosc_tekst
from eliczydlo.silnik.odmowa import OpisOdmowy
from eliczydlo.silnik.pliki import Plik
from eliczydlo.silnik.podstawa import Wartosc

# Cała kopia trzyma się w pamięci przy wysyłaniu, więc większej nie wydaje się zdalnie.
LIMIT_KOPII_BAJTOW = 256 * 1024 * 1024

NAZWY_MOTYWU: Nazwy = (
    (Motyw.SYSTEMOWY, "Według systemu"),
    (Motyw.JASNY, "Jasny"),
    (Motyw.CIEMNY, "Ciemny"),
)
_ZDANIE_MOTYWU = {
    Motyw.SYSTEMOWY: "Motyw idzie za ustawieniem systemu.",
    Motyw.JASNY: "Motyw jest jasny.",
    Motyw.CIEMNY: "Motyw jest ciemny.",
}

NAZWY_FORMY: Nazwy = (
    (Forma.JDG, "Jednoosobowa działalność"),
    (Forma.SPOLKA_CYWILNA, "Spółka cywilna"),
    (Forma.SPOLKA_ZOO, "Spółka z ograniczoną odpowiedzialnością"),
)
NAZWY_KSIEG: Nazwy = (
    (Ksiega.KPIR, "KPiR"),
    (Ksiega.EWIDENCJA_RYCZALTU, "Ewidencja przychodów ryczałtu"),
    (Ksiega.KSIEGI_RACHUNKOWE, "Księgi rachunkowe"),
)
NAZWY_STATUS_CIT: Nazwy = (
    (StatusCit.MALY, "Mały podatnik"),
    (StatusCit.ROZPOCZYNAJACY, "Podatnik rozpoczynający działalność"),
    (StatusCit.POZOSTALY, "Pozostały podatnik"),
)
NAZWY_ZALICZKI_CIT: Nazwy = (
    (ZaliczkiCit.MIESIECZNE, "Miesięczne"),
    (ZaliczkiCit.KWARTALNE, "Kwartalne"),
)
NAZWY_VAT: Nazwy = (
    (StatusVat.CZYNNY, "Czynny"),
    (StatusVat.ZWOLNIONY, "Zwolniony"),
)


def _zdanie_przepisu(w: WynikPrzepisu) -> str:
    # Wynik pokazuje wartość z podstawą, termin wzorem słowami, wiersze tabeli i odmowę z podstawą
    # ostatniej znanej wersji oraz tym, co dalej. Brzmienie tekstu ustawy nie wchodzi w jedno zdanie. Stan prawny dzień-miesiąc-rok jak w reszcie programu.
    czesci = [_zdanie_wartosci(wartosc) for wartosc in w.wartosci]
    if w.termin_opis:
        czesci.append(_z_kropka(w.termin_opis))
    if w.obowiazuje:
        czesci.append("Przepis obowiązuje w tym dniu.")
    czesci.extend(w.tabela_opis)
    if w.odmowa is not None:
        czesci.append(_zdanie_odmowy(w.odmowa))
    if not czesci:
        czesci.append(_z_kropka(w.nazwa))
    return f"{' '.join(czesci)} Stan prawny na {w.stan_prawny:%d.%m.%Y}."


def _zdanie_wartosci(wartosc: Wartosc) -> str:
    podstawy = "; ".join(f"{podstawa.jednostka} ({podstawa.eli})" for podstawa in wartosc.podstawy)
    return f"Wartość {wartosc_tekst(wartosc.wartosc, wartosc.jednostka)} wynika z: {podstawy}."


def _zdanie_odmowy(o: OpisOdmowy) -> str:
    czesci = [_z_kropka(o.komunikat)]
    if o.przepisy:
        etykieta = "Ostatnia znana podstawa" if o.kod == "przepisy.brak_wartosci" else "Podstawa"
        czesci.append(_z_kropka(f"{etykieta}: " + "; ".join(f"{p.jednostka} ({p.eli})" for p in o.przepisy)))
    czesci.append(_z_kropka(o.co_dalej))
    return " ".join(czesci)


def _z_kropka(tekst: str) -> str:
    return tekst if tekst.endswith(".") else f"{tekst}."


def _zdanie_brakow(w: WynikBrakow) -> str:
    if not w.braki:
        return f"Na {w.rok} rok nie brakuje wartości przepisów."
    return " ".join(f"{b.nazwa} od {b.od.isoformat()}. Gdzie szukać: {b.gdzie_szukac}." for b in w.braki)


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaRdzenia = (
    Operacja[Kopia, Plik, Never, Never]
    | Operacja[ZalozFirme, ZalozonaFirma, Never, Never]
    | Operacja[AktualizujBaze, WynikAktualizacji, Never, Never]
    | Operacja[ZrobKopie, WpisKopii, Never, Never]
    | Operacja[WyslijKopie, WynikWysylkiKopii, Never, Never]
    | Operacja[UstawSkroty, WynikSkrotow, Never, Never]
    | Operacja[UstawMotyw, WynikMotywu, Never, Never]
    | Operacja[PokazPrzepis, WynikPrzepisu, Never, Never]
    | Operacja[BrakiRoku, WynikBrakow, Never, Never]
)

OPERACJE_RDZENIA: tuple[OperacjaRdzenia, ...] = (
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
        wykonaj=usluga.zaloz_w_rejestrze,
        zakres=Zakres.PROGRAM,
        zapisany_wynik=usluga.zapisany_zalozenie,
        pola=(
            PoleWejscia("nip", "NIP firmy"),
            PoleWejscia("nazwa", "Nazwa firmy"),
            PoleWejscia("forma", "Forma", nazwy=NAZWY_FORMY),
            PoleWejscia("opodatkowanie", "Opodatkowanie", nazwy=NAZWY_OPODATKOWANIA),
            PoleWejscia(
                "ksiega",
                "Księga",
                "Wymagana przy spółce cywilnej. O księdze decyduje opodatkowanie wspólników i limit przychodów. Przy JDG brak znaczy KPiR na skali i liniowym.",
                nazwy=NAZWY_KSIEG,
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                "status_cit",
                "Status CIT",
                "Tylko przy zwykłym CIT. Wybierz status podatnika.",
                nazwy=NAZWY_STATUS_CIT,
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                "zaliczki_cit",
                "Zaliczki CIT",
                "Tylko przy zwykłym CIT. Kwartalne tylko dla małego i rozpoczynającego (art. 25 ust. 1b ustawy o CIT).",
                nazwy=NAZWY_ZALICZKI_CIT,
                nieobowiazkowe=True,
            ),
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
        zapisany_wynik=usluga.zapisany_aktualizacji,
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
        wynik=WynikKarta(lambda w: f"Kopia {usluga.nazwa_pliku_kopii(w)} jest gotowa."),
        cofniecie="Kopia nie zmienia danych firmy. Starej kopii program nie kasuje.",
        menu=Menu("Ustawienia", 20),
    ),
    Operacja(
        klucz="rdzen.kopia_wyslij",
        nazwa="Wyślij kopię",
        opis=(
            "Wysyła bazę, a przy kopii bez numeru także eksporty, załączniki i dokumenty bieżące do aktywnych "
            "celów. Potem kasuje kopie lokalne spoza okna zachowania."
        ),
        skutek=Skutek.SIEC,
        polecenie=WyslijKopie,
        wykonaj=wyslij_kopie_i_pliki,
        pola=(
            PoleWejscia("kopia_id", "Numer kopii", "Puste: nowa kopia bazy."),
            PoleWejscia(
                "raz_dziennie",
                "Najwyżej raz dziennie",
                "Tak: gdy dziś jest już udana kopia, wysyła ją zamiast nowej.",
            ),
        ),
        wynik=WynikKarta(zdanie_wysylki_kopii),
        cofniecie="Wysłanej kopii program nie cofa u celu. Usuń ją tam ręcznie, gdy nie jest potrzebna.",
        stan_wyniku=stan_wysylki_kopii,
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
        klucz="rdzen.motyw_ustaw",
        nazwa="Motyw",
        opis="Wygląd strony: według systemu, jasny albo ciemny. Ustawienie dotyczy tego komputera.",
        skutek=Skutek.ZAPIS,
        polecenie=UstawMotyw,
        wykonaj=usluga.motyw_ustaw,
        zakres=Zakres.PROGRAM,
        pola=(
            PoleWejscia(
                "motyw",
                "Motyw",
                "Według systemu: tak jak ustawienie komputera. Jasny albo ciemny: zawsze ten sam.",
                nazwy=NAZWY_MOTYWU,
            ),
        ),
        wynik=WynikKarta(lambda w: _ZDANIE_MOTYWU[w.motyw]),
        cofniecie="Motyw zmienisz tą samą operacją.",
        menu=Menu("Ustawienia", 40),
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
        wynik=WynikKarta(_zdanie_przepisu, pola=(KolumnaWyniku("brzmienie", "Brzmienie"),)),
        menu=Menu("Doradca", 95),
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
        menu=Menu("Doradca", 96),
    ),
)

OPERACJE = (
    *OPERACJE_RDZENIA,
    *OPERACJE_FIRMY,
    *OPERACJE_PROFILU,
    *OPERACJE_ZMIANY_FIRMY,
    *OPERACJE_ZAPISY,
    *OPERACJE_PODATKOW_LOKALNYCH,
    *OPERACJE_STAWEK_LOKALNYCH,
    *OPERACJE_WPLATA_PODATKU,
    *OPERACJE_ZLOZENIA,
    *OPERACJE_REJESTRU,
    *OPERACJE_WYSYLKI,
    *OPERACJE_OSOB,
    *OPERACJE_ODPADOW,
    *OPERACJE_OBOWIAZKOW,
    *OPERACJE_NIEWYPLACALNOSCI,
    *OPERACJE_HASLO,
    *OPERACJE_KONTRAHENTOW,
    *OPERACJE_DOKUMENTOW,
    *OPERACJE_UMOW,
    *OPERACJE_DUPLIKATOW,
    *OPERACJE_GUS,
    *OPERACJE_KOPII,
    *OPERACJE_WYSYLKI_KOPII,
    *OPERACJE_ODTWORZENIA,
    *OPERACJE_WYSYLKI_PLIKOW,
    *OPERACJE_PLIKOW,
    *OPERACJE_KURS,
    *OPERACJE_REORGANIZACJI,
    *OPERACJE_UDZIALOW,
    *OPERACJE_UCHWAL,
    *OPERACJE_ZASKARZENIA,
    *OPERACJE_KAPITALU,
    *OPERACJE_KSIEGI_UDZIALOW,
    *OPERACJE_OBCIAZEN,
    *OPERACJE_ZAWIAZANIA,
    *OPERACJE_ZARZADU,
    *OPERACJE_UMOWY_ZARZADU,
    *OPERACJE_ZGROMADZENIA,
    *OPERACJE_WYCENA,
    *OPERACJE_WERSJI,
    *OPERACJE_O_PROGRAMIE,
    *OPERACJE_WYSTAPIENIA,
    *OPERACJE_DZIALALNOSCI,
    *OPERACJE_CZYNNOSCI,
    *OPERACJE_KONCA,
    *OPERACJE_PRZEKSZTALCENIA,
    *OPERACJE_EKSPORTU_HISTORII,
    *OPERACJE_HISTORII,
)
