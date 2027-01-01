"""Klasy tabel bazy i opisy, z których `wzorce.wyzwalacze` składa reguły.

Klasa mówi, czego baza nie pozwala zmienić ani usunąć. Opis mówi, które kolumny
i tabele pozycji wchodzą w regułę. Nazwy tabel i kolumn są w tym module tylko danymi.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum, auto
from typing import Literal, TypeAlias

# Wartość kolumny w zapisie SQL: liczba (np. grosze), tekst albo NULL.
SqlWartosc: TypeAlias = int | str | None


class Klasa(StrEnum):
    ZAPIS = auto()
    DOKUMENT = auto()
    OKNO = auto()
    DECYZJA = auto()
    OBLICZENIE = auto()
    DZIENNIK = auto()
    KARTOTEKA = auto()
    STAN = auto()


@dataclass(frozen=True, slots=True)
class Pozycje:
    tabela: str
    # Kolumna wskazuje NAGŁÓWEK, także przy trzech poziomach, żeby reguła nie wymagała złączeń.
    klucz: str
    # Kolumny, po których storno sumuje kwoty `kwota_gr` i sprawdza, że dają zero.
    grupa_storna: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class OpisTabeli:
    klasa: Klasa
    # Jeden moduł z listy zamkniętej, który tworzy tabelę w migracji.
    tworzy: str
    pozycje: tuple[Pozycje, ...] = ()
    klucz_okna: tuple[str, ...] = ()
    # Najwyżej jeden czynny wiersz o tym kluczu.
    klucz_czynny: tuple[str, ...] = ()
    # Klucz czynny działa tylko, gdy ta kolumna nie jest NULL.
    klucz_gdy: str | None = None
    # Wszystkie UNIQUE poza `id`. Kontrola schematu je czyta, a `podmiana` szuka nimi konfliktu.
    klucze: tuple[tuple[str, ...], ...] = ()
    # Wolno zmienić raz, z NULL na wartość.
    dopinane: tuple[str, ...] = ()
    # Wartości kolumny `zamkniecie.ksiega`.
    ksiegi: tuple[str, ...] = ()
    # Kolumna porównywana z zamknięciem.
    data_okresu: str | None = None
    # Tylko DOKUMENT. Samo pole i odczyt; wyzwalacza nie ma.
    korekta: Literal["calosc", "roznica"] | None = None
    # Suma WN = suma MA przy zatwierdzeniu. Tabela pozycji ma `kolumna` (WN albo MA) i `kwota_gr`.
    bilans: bool = False
    # Zapis bez pozycji wolno zatwierdzić, gdy ta kolumna ma wartość.
    puste_gdy: str | None = None
    # Nazwy wyzwalaczy spoza wzorca, tworzone ręcznie w migracji.
    wlasne: tuple[str, ...] = ()


# Tabele rdzenia w kolejności migracji 0001_rdzen.sql. Moduły dopisują swoje tabele.
TABELE: dict[str, OpisTabeli] = {
    "dziennik_zdarzen": OpisTabeli(Klasa.DZIENNIK, "rdzen"),
    "wykonanie_operacji": OpisTabeli(Klasa.STAN, "rdzen", klucze=(("id_polecenia",),)),
    "plik": OpisTabeli(
        Klasa.DZIENNIK,
        "rdzen",
        dopinane=("sha256", "rozmiar"),
        klucze=(("klucz",), ("sha256",)),
    ),
    "plik_oczekujacy": OpisTabeli(Klasa.STAN, "rdzen"),
    "podmiot": OpisTabeli(Klasa.KARTOTEKA, "rdzen"),
    "ustawienie": OpisTabeli(Klasa.OKNO, "rdzen", klucz_okna=("klucz",)),
    "forma_prawna": OpisTabeli(
        Klasa.OKNO,
        "rdzen",
        ksiegi=("kpir", "ryczalt", "vat", "handlowe"),
        data_okresu="od",
    ),
    "profil_pit": OpisTabeli(
        Klasa.OKNO, "rdzen", ksiegi=("kpir", "ryczalt"), data_okresu="od"
    ),
    "profil_vat": OpisTabeli(Klasa.OKNO, "rdzen", ksiegi=("vat",), data_okresu="od"),
    "profil_urzad": OpisTabeli(Klasa.OKNO, "rdzen"),
    "profil_cit": OpisTabeli(
        Klasa.OKNO, "rdzen", ksiegi=("handlowe",), data_okresu="od"
    ),
    "wspolnik": OpisTabeli(
        Klasa.OKNO,
        "rdzen",
        klucz_okna=("nazwa", "osoba_id"),
        ksiegi=("kpir", "ryczalt"),
        data_okresu="od",
    ),
    "okres_zawieszenia": OpisTabeli(
        Klasa.KARTOTEKA,
        "rdzen",
        wlasne=(
            "trg_okres_zawieszenia_nakladanie_wstaw",
            "trg_okres_zawieszenia_nakladanie_zmiana",
        ),
    ),
    "zdarzenie_podmiotu": OpisTabeli(Klasa.DECYZJA, "rdzen", klucze=(("cofa_id",),)),
    "osoba": OpisTabeli(Klasa.KARTOTEKA, "rdzen", klucze=(("pesel",),)),
    "podatek_lokalny": OpisTabeli(Klasa.KARTOTEKA, "rdzen"),
    "kontrahent": OpisTabeli(
        Klasa.KARTOTEKA, "rdzen", klucze=(("nip",), ("identyfikator",))
    ),
    "obliczenie_zapisane": OpisTabeli(Klasa.OBLICZENIE, "rdzen"),
    "obliczenie_kwota": OpisTabeli(
        Klasa.OBLICZENIE, "rdzen", klucze=(("obliczenie_id", "klucz"),)
    ),
    "zamkniecie": OpisTabeli(
        Klasa.DECYZJA,
        "rdzen",
        klucz_czynny=("ksiega", "od", "do"),
        klucze=(("cofa_id",),),
        wlasne=("trg_zamkniecie_handlowe",),
    ),
    "deklaracja": OpisTabeli(
        Klasa.DOKUMENT,
        "rdzen",
        korekta="calosc",
        klucze=(("koryguje_id",),),
    ),
    "deklaracja_uzasadnienie": OpisTabeli(Klasa.DZIENNIK, "rdzen"),
    "wysylka": OpisTabeli(
        Klasa.DZIENNIK,
        "rdzen",
        dopinane=(
            "wyslano",
            "numer_referencyjny",
            "zakonczono",
            "wynik",
            "komunikat",
            "upo_numer",
            "upo_plik_id",
        ),
        klucze=(("id_polecenia",), ("deklaracja_id",)),
    ),
    "zlozenie": OpisTabeli(Klasa.DECYZJA, "rdzen", klucze=(("cofa_id",),)),
    "oswiadczenie": OpisTabeli(
        Klasa.DECYZJA,
        "rdzen",
        klucz_czynny=("rodzaj", "kod", "od", "do", "osoba_id"),
        klucze=(("cofa_id",),),
    ),
    "kwota_wpisana": OpisTabeli(
        Klasa.DECYZJA,
        "rdzen",
        klucz_czynny=("rodzaj", "kod", "od", "do", "osoba_id"),
        klucze=(("cofa_id",),),
    ),
    "kurs_waluty": OpisTabeli(
        Klasa.DECYZJA,
        "rdzen",
        klucz_czynny=("cel", "waluta", "w_walucie", "na"),
        klucze=(("cofa_id",),),
    ),
    "strata": OpisTabeli(
        Klasa.KARTOTEKA,
        "rdzen",
        klucze=(("podatek", "rok", "zrodlo", "ifnull(osoba_id, 0)"),),
    ),
    "strata_odliczenie": OpisTabeli(
        Klasa.DECYZJA,
        "rdzen",
        klucz_czynny=("strata_id", "rok"),
        klucze=(("cofa_id",),),
    ),
    "zakres_skladek": OpisTabeli(Klasa.KARTOTEKA, "rdzen"),
    "dokument": OpisTabeli(Klasa.KARTOTEKA, "rdzen", klucze=(("plik_id",),)),
    "rozstrzygniecie_duplikatu": OpisTabeli(
        Klasa.DECYZJA,
        "rdzen",
        klucz_czynny=("dokument_a_id", "dokument_b_id"),
        klucze=(("cofa_id",),),
    ),
    "umowa": OpisTabeli(Klasa.KARTOTEKA, "rdzen"),
    "kopia_zapasowa": OpisTabeli(Klasa.DZIENNIK, "rdzen"),
    "wplata": OpisTabeli(
        Klasa.ZAPIS,
        "rdzen",
        klucz_czynny=("wyciag_pozycja_id", "rodzaj", "okres", "osoba_id"),
        klucz_gdy="wyciag_pozycja_id",
        dopinane=(
            "wyciag_pozycja_id",
            "pewnosc",
            "dokument_id",
            "dekret_id",
            "kpir_wpis_id",
        ),
        klucze=(("koryguje_id",),),
    ),
    "zaplata": OpisTabeli(
        Klasa.ZAPIS,
        "rdzen",
        klucz_czynny=("wyciag_pozycja_id", "faktura_sprzedazy_id", "faktura_zakupu_id"),
        klucz_gdy="wyciag_pozycja_id",
        dopinane=("podzielona",),
        klucze=(("koryguje_id",),),
    ),
    "czynnosc_cywilnoprawna": OpisTabeli(Klasa.DECYZJA, "pcc", klucze=(("cofa_id",),)),
    "pcc_deklaracja_zbiorcza": OpisTabeli(Klasa.DECYZJA, "pcc", klucze=(("cofa_id",),)),
}
