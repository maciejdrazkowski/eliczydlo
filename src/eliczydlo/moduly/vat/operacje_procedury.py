"""Operacje sprzedaży wysyłkowej do UE: procedury OSS i IOSS, zestawienie IOSS, złożenia i wsto.

Żadnych reguł ani SQL, tylko deklaracja. Potwierdzenia dostają podgląd z usługi.
"""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.vat import usluga_procedury
from eliczydlo.moduly.vat.dane import Zapisane
from eliczydlo.moduly.vat.dane_procedury import (
    CofnijZlozenieProcedury,
    ListaProcedur,
    PodgladProcedury,
    PodgladZlozenia,
    PoprawDateProcedury,
    PokazProcedury,
    SprawdzWsto,
    StornujIoss,
    WierszProcedury,
    ZacznijProcedure,
    ZakonczProcedure,
    ZapiszIoss,
    ZlozProcedure,
)
from eliczydlo.moduly.vat.dane_sme import Procedura
from eliczydlo.operacje.deklaracja import (
    KolumnaWyniku,
    KrokPotwierdzenia,
    Nazwy,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
    WynikLista,
)
from eliczydlo.silnik.slad import Obliczenie

# Wszystkie wartości, bo enum bez nazwy nie wczyta się. SME usługa odrzuca kodem, a jego operacja jest osobna.
_NAZWY_PROCEDURY: Nazwy = (
    (Procedura.OSS, "OSS, sprzedaż na odległość w UE, deklaracja za kwartał"),
    (Procedura.IOSS, "IOSS, import małych przesyłek, deklaracja za miesiąc"),
    (Procedura.SME, "SME, zwolnienie w innym państwie UE, ma własną operację"),
)


def _zdanie_miejsca(obliczenie: Obliczenie) -> str:
    return f"Miejsce dostawy: {obliczenie.ustalenie('miejsce').wartosc}."


def _zdanie_zapisu(_wynik: Zapisane) -> str:
    return "Zapisano."


OPERACJE: tuple[
    Operacja[SprawdzWsto, Obliczenie, Never, Never]
    | Operacja[PokazProcedury, ListaProcedur, Never, Never]
    | Operacja[ZacznijProcedure, Zapisane, Never, PodgladProcedury]
    | Operacja[ZakonczProcedure, Zapisane, Never, PodgladProcedury]
    | Operacja[PoprawDateProcedury, Zapisane, Never, PodgladProcedury]
    | Operacja[ZlozProcedure, Zapisane, Never, Never]
    | Operacja[CofnijZlozenieProcedury, Zapisane, Never, PodgladZlozenia]
    | Operacja[ZapiszIoss, Zapisane, Never, Never]
    | Operacja[StornujIoss, Zapisane, Never, Never],
    ...,
] = (
    Operacja(
        klucz="vat.wsto_sprawdz",
        nazwa="Miejsce dostawy WSTO",
        opis="Miejsce dostawy dla konsumenta z UE, według progu 42 000 zł i wyboru",
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzWsto,
        wykonaj=usluga_procedury.sprawdz_wsto,
        pola=(
            PoleWejscia("poprzedni_rok", "Sprzedaż w poprzednim roku, zł bez VAT"),
            PoleWejscia("biezacy_przed", "Sprzedaż w tym roku przed dostawą, zł bez VAT"),
            PoleWejscia("ta_dostawa", "Ta dostawa, zł bez VAT"),
            PoleWejscia("siedziba_tylko_pl", "Siedziba tylko w Polsce, do 2026 r."),
            PoleWejscia("stale_miejsce_ue", "Stałe miejsce prowadzenia działalności w UE, od 2027 r."),
            PoleWejscia("wysylka_z_pl", "Wysyłka z Polski do innego państwa UE"),
            PoleWejscia("wybor_konsumpcji", "Dzień wyboru miejsca dostawy", nieobowiazkowe=True),
            PoleWejscia("dzien", "Dzień dostawy"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_miejsca),
    ),
    Operacja(
        klucz="vat.procedury_lista",
        nazwa="Procedury OSS, IOSS i ich zestawienie",
        opis="Okna procedur w roku, czynne pozycje IOSS za okresy procedury z krajem, stawką i kwotą",
        skutek=Skutek.ODCZYT,
        polecenie=PokazProcedury,
        wykonaj=usluga_procedury.procedury_lista,
        pola=(PoleWejscia("rok", "Rok"),),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku("rodzaj", "Rodzaj"),
                KolumnaWyniku("procedura", "Procedura"),
                KolumnaWyniku("opis", "Opis"),
            ),
            pusto="W tym roku nie ma procedur.",
        ),
    ),
    Operacja(
        klucz="vat.procedura_zacznij",
        nazwa="Rozpocznij procedurę OSS albo IOSS",
        opis="Numer i dzień rozpoczęcia procedury; SME ma własną operację",
        skutek=Skutek.ZAPIS,
        polecenie=ZacznijProcedure,
        wykonaj=usluga_procedury.zacznij_procedure,
        pola=(
            PoleWejscia("procedura", "Procedura", nazwy=_NAZWY_PROCEDURY),
            PoleWejscia("numer", "Numer identyfikacyjny"),
            PoleWejscia("od", "Pierwszy dzień procedury"),
            PoleWejscia("posrednik", "Numer identyfikacyjny pośrednika, tylko IOSS", nieobowiazkowe=True),
            PoleWejscia("panstwo", "Państwo identyfikacji"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Zakończ procedurę albo popraw datę.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga_procedury.podglad_zacznij,
            pytanie=lambda p: f"Rozpocząć {p.procedura.name} od {p.od:%d.%m.%Y}?",
            dane=(KolumnaWyniku("numer", "Numer"), KolumnaWyniku("od", "Od")),
            przycisk="Rozpocznij procedurę",
        ),
    ),
    Operacja(
        klucz="vat.procedura_zakoncz",
        nazwa="Zakończ procedurę OSS albo IOSS",
        opis="Ostatni dzień procedury; karty o deklaracjach po tym dniu zostają zatrzymane",
        skutek=Skutek.ZAPIS,
        polecenie=ZakonczProcedure,
        wykonaj=usluga_procedury.zakoncz_procedure,
        pola=(
            PoleWejscia("procedura", "Procedura", nazwy=_NAZWY_PROCEDURY),
            PoleWejscia("ostatni_dzien", "Ostatni dzień procedury"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Rozpocznij procedurę od nowa.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga_procedury.podglad_zakoncz,
            pytanie=lambda p: f"Zakończyć procedurę {p.procedura.name} z dniem {p.do:%d.%m.%Y}?",
            dane=(KolumnaWyniku("od", "Od"), KolumnaWyniku("do", "Do")),
            przycisk="Zakończ procedurę",
        ),
    ),
    Operacja(
        klucz="vat.procedura_popraw_date",
        nazwa="Popraw dzień rozpoczęcia procedury",
        opis="Nowy pierwszy dzień procedury; deklaracja, która wypadnie z okna, nie może być złożona",
        skutek=Skutek.ZAPIS,
        polecenie=PoprawDateProcedury,
        wykonaj=usluga_procedury.popraw_date_procedury,
        pola=(
            PoleWejscia("procedura_id", "Numer procedury"),
            PoleWejscia("od", "Nowy pierwszy dzień"),
            PoleWejscia("powod", "Powód poprawy"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Popraw datę jeszcze raz.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga_procedury.podglad_popraw_date,
            pytanie=lambda p: f"Zmienić pierwszy dzień procedury na {p.od:%d.%m.%Y}?",
            dane=(KolumnaWyniku("od", "Od"), KolumnaWyniku("do", "Do")),
            przycisk="Popraw datę",
        ),
    ),
    Operacja(
        klucz="vat.procedura_zloz",
        nazwa="Odnotuj złożenie deklaracji OSS albo IOSS",
        opis="Deklaracja za kwartał OSS albo miesiąc IOSS złożona w urzędzie, z dniem złożenia",
        skutek=Skutek.ZAPIS,
        polecenie=ZlozProcedure,
        wykonaj=usluga_procedury.zloz_procedure,
        pola=(
            PoleWejscia("procedura", "Procedura", nazwy=_NAZWY_PROCEDURY),
            PoleWejscia("okres", "Okres, cały kwartał albo cały miesiąc"),
            PoleWejscia("dzien", "Dzień złożenia"),
            PoleWejscia("identyfikator", "Identyfikator z urzędu"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Cofnij złożenie i podaj powód.",
    ),
    Operacja(
        klucz="vat.procedura_zloz_cofnij",
        nazwa="Cofnij złożenie deklaracji OSS albo IOSS",
        opis="Cofa odnotowane złożenie, także odrzucone przez urząd; okres wraca do złożenia",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijZlozenieProcedury,
        wykonaj=usluga_procedury.cofnij_zlozenie_procedury,
        pola=(
            PoleWejscia("zlozenie_id", "Numer złożenia"),
            PoleWejscia("powod", "Powód cofnięcia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Odnotuj złożenie jeszcze raz.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga_procedury.podglad_cofnij_zlozenie,
            pytanie=lambda p: f"Cofnąć złożenie za {p.okres}?",
            dane=(KolumnaWyniku("okres", "Okres"),),
            przycisk="Cofnij złożenie",
        ),
    ),
    Operacja(
        klucz="vat.ioss_zapisz",
        nazwa="Zapisz pozycję zestawienia IOSS",
        opis="Kwota sprzedaży IOSS za miesiąc w państwie konsumpcji, w walucie, w jakiej była",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszIoss,
        wykonaj=usluga_procedury.zapisz_ioss,
        pola=(
            PoleWejscia("okres", "Miesiąc, RRRR-MM"),
            PoleWejscia("kraj", "Państwo konsumpcji"),
            PoleWejscia("stawka", "Stawka tego państwa, %"),
            PoleWejscia("waluta", "Waluta"),
            PoleWejscia("podstawa", "Podstawa w tej walucie"),
            PoleWejscia("podatek", "Podatek w tej walucie"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Wystornuj wpis.",
    ),
    Operacja(
        klucz="vat.ioss_stornuj",
        nazwa="Wystornuj pozycję zestawienia IOSS",
        opis="Storno znosi czynną pozycję do zera; poprawiona pozycja idzie nowym wpisem",
        skutek=Skutek.ZAPIS,
        polecenie=StornujIoss,
        wykonaj=usluga_procedury.stornuj_ioss,
        pola=(
            PoleWejscia("wpis_id", "Numer pozycji"),
            PoleWejscia("powod", "Powód storna"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Zapisz pozycję jeszcze raz.",
    ),
)
