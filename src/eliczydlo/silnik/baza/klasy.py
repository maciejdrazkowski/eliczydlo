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
    # Pozycja bez kwoty (oznaczenie) nie ma kolumny `kwota_gr`, więc storno jej nie sumuje.
    kwota: bool = True


# Relacja w warunku częściowego indeksu. Generator zna te pięć.
Relacja: TypeAlias = Literal["IS NULL", "IS NOT NULL", "= 'storno'", "= 'suma'", "= 1"]


@dataclass(frozen=True, slots=True)
class Klucz:
    # Kolumna albo `ifnull(kolumna, stała)`, jak w indeksie `strata_rok`.
    kolumny: tuple[str, ...]
    # Warunek WHERE częściowego indeksu, w kolejności z migracji. Pusty przy zwykłym UNIQUE.
    # Podmiana stosuje go do wiersza istniejącego i do NEW, bo indeks nie widzi innych wierszy.
    gdy: tuple[tuple[str, Relacja], ...] = ()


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
    klucze: tuple[Klucz, ...] = ()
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
    # Roboczy zapis z pozycjami wolno usunąć (przeniesienie bez zatwierdzenia). Zatwierdzony zostaje chroniony.
    # Tylko ZAPIS. Pozostałe tabele zostają przy zakazie usuwania.
    usuwa_robocze: bool = False
    # Wiersz dopisany do nagłówka znika tylko razem z roboczym nagłówkiem: (tabela nagłówka, kolumna wskazująca ją).
    # Nie jest to wzorzec pozycji, bo ten blokuje wstawienie po zatwierdzeniu, a tu dopisuje się to po zatwierdzeniu.
    usuwa_gdy_roboczy: tuple[str, str] | None = None
    # Nazwy wyzwalaczy spoza wzorca, tworzone ręcznie w migracji.
    wlasne: tuple[str, ...] = ()


# Tabele rdzenia w kolejności migracji 0001_rdzen.sql. Moduły dopisują swoje tabele.
TABELE: dict[str, OpisTabeli] = {
    "dziennik_zdarzen": OpisTabeli(Klasa.DZIENNIK, "rdzen"),
    "wykonanie_operacji": OpisTabeli(Klasa.STAN, "rdzen", klucze=(Klucz(("id_polecenia",)),)),
    "plik": OpisTabeli(
        Klasa.DZIENNIK,
        "rdzen",
        dopinane=("sha256", "rozmiar"),
        klucze=(
            Klucz(("klucz",)),
            Klucz(("sha256",), gdy=(("sha256", "IS NOT NULL"),)),
        ),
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
    "zdarzenie_podmiotu": OpisTabeli(Klasa.DECYZJA, "rdzen", klucze=(Klucz(("cofa_id",)),)),
    "osoba": OpisTabeli(Klasa.KARTOTEKA, "rdzen", klucze=(Klucz(("pesel",)),)),
    "podatek_lokalny": OpisTabeli(Klasa.KARTOTEKA, "rdzen"),
    "kontrahent": OpisTabeli(
        Klasa.KARTOTEKA, "rdzen", klucze=(Klucz(("nip",)), Klucz(("identyfikator",)))
    ),
    "obliczenie_zapisane": OpisTabeli(Klasa.OBLICZENIE, "rdzen"),
    "obliczenie_kwota": OpisTabeli(
        Klasa.OBLICZENIE, "rdzen", klucze=(Klucz(("obliczenie_id", "klucz")),)
    ),
    "zamkniecie": OpisTabeli(
        Klasa.DECYZJA,
        "rdzen",
        klucz_czynny=("ksiega", "od", "do"),
        klucze=(Klucz(("cofa_id",)),),
        wlasne=("trg_zamkniecie_handlowe",),
    ),
    "deklaracja": OpisTabeli(
        Klasa.DOKUMENT,
        "rdzen",
        korekta="calosc",
        klucze=(
            Klucz(
                ("koryguje_id",),
                gdy=(("koryguje_id", "IS NOT NULL"), ("zatwierdzono", "IS NOT NULL")),
            ),
        ),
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
        klucze=(
            Klucz(("id_polecenia",)),
            Klucz(
                ("deklaracja_id",),
                gdy=(("deklaracja_id", "IS NOT NULL"), ("zakonczono", "IS NULL")),
            ),
            Klucz(
                ("faktura_sprzedazy_id",),
                gdy=(("faktura_sprzedazy_id", "IS NOT NULL"), ("zakonczono", "IS NULL")),
            ),
        ),
    ),
    "zlozenie": OpisTabeli(Klasa.DECYZJA, "rdzen", klucze=(Klucz(("cofa_id",)),)),
    "oswiadczenie": OpisTabeli(
        Klasa.DECYZJA,
        "rdzen",
        klucz_czynny=("rodzaj", "kod", "od", "do", "osoba_id"),
        klucze=(Klucz(("cofa_id",)),),
    ),
    "kwota_wpisana": OpisTabeli(
        Klasa.DECYZJA,
        "rdzen",
        klucz_czynny=("rodzaj", "kod", "od", "do", "osoba_id"),
        klucze=(Klucz(("cofa_id",)),),
    ),
    "kurs_waluty": OpisTabeli(
        Klasa.DECYZJA,
        "rdzen",
        klucz_czynny=("cel", "waluta", "w_walucie", "na"),
        klucze=(Klucz(("cofa_id",)),),
    ),
    "strata": OpisTabeli(
        Klasa.KARTOTEKA,
        "rdzen",
        klucze=(
            Klucz(
                ("podatek", "rok", "zrodlo", "ifnull(osoba_id, 0)"),
                gdy=(("wycofano", "IS NULL"),),
            ),
        ),
    ),
    "strata_odliczenie": OpisTabeli(
        Klasa.DECYZJA,
        "rdzen",
        klucz_czynny=("strata_id", "rok"),
        klucze=(Klucz(("cofa_id",)),),
    ),
    # Jeden czynny zakres na okres i składkę, a osobno na okno umowy płacowej. Wycofany wiersz zostaje i nie blokuje nowego.
    "zakres_skladek": OpisTabeli(
        Klasa.KARTOTEKA,
        "rdzen",
        klucze=(
            Klucz(("okres_ubezpieczenia_id", "skladka"), gdy=(("wycofano", "IS NULL"),)),
            Klucz(
                ("umowa_placowa_id", "skladka"),
                gdy=(("umowa_placowa_id", "IS NOT NULL"), ("wycofano", "IS NULL")),
            ),
        ),
    ),
    "odpad_roczny": OpisTabeli(
        Klasa.KARTOTEKA, "rdzen", klucze=(Klucz(("rok", "kod"), gdy=(("wycofano", "IS NULL"),)),)
    ),
    # Najwyżej jedno czynne zawiązanie na umowę, bo wycofane wiersze zostają w tabeli.
    "zawiazanie_spolki": OpisTabeli(
        Klasa.KARTOTEKA, "rdzen", klucze=(Klucz(("umowa_id",), gdy=(("wycofano", "IS NULL"),)),)
    ),
    # Okno siedziby i sądu, bez klucza: jedna historia dla całej spółki.
    "dane_spolki": OpisTabeli(Klasa.OKNO, "rdzen"),
    # Kartoteka członków zarządu. Wycofany wpis zostaje, a koniec mandatu ma powód.
    "czlonek_zarzadu": OpisTabeli(Klasa.KARTOTEKA, "rdzen"),
    # Cofnięcie dopisuje wiersz z `cofa_id`. Dzień wpisu do księgi protokołów dopina się raz, z NULL.
    "uchwala_wspolnikow": OpisTabeli(
        Klasa.DECYZJA, "rdzen", klucze=(Klucz(("cofa_id",)),), dopinane=("wpisano_do_ksiegi",)
    ),
    # Stan początkowy, podwyższenie, obniżenie i umorzenie. Wycofany wpis zostaje w tabeli.
    "zmiana_kapitalu": OpisTabeli(Klasa.KARTOTEKA, "rdzen"),
    "udzialowiec": OpisTabeli(
        Klasa.KARTOTEKA,
        "rdzen",
        klucze=(Klucz(("to_spolka",), gdy=(("to_spolka", "= 1"), ("wycofano", "IS NULL"))),),
    ),
    "udzial_ruch": OpisTabeli(Klasa.DECYZJA, "rdzen", klucze=(Klucz(("cofa_id",)),)),
    # Zastaw albo użytkowanie części udziałów na rzecz jednej osoby. Okno kończy się wpisem `do`.
    "udzial_obciazenie": OpisTabeli(
        Klasa.OKNO, "rdzen", klucz_okna=("udzialowiec_id", "rodzaj", "na_rzecz")
    ),
    "dokument": OpisTabeli(Klasa.KARTOTEKA, "rdzen", klucze=(Klucz(("plik_id",)),)),
    "rozstrzygniecie_duplikatu": OpisTabeli(
        Klasa.DECYZJA,
        "rdzen",
        klucz_czynny=("dokument_a_id", "dokument_b_id"),
        klucze=(Klucz(("cofa_id",)),),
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
        klucze=(
            Klucz(
                ("koryguje_id",),
                gdy=(("rodzaj_zapisu", "= 'storno'"),),
            ),
        ),
    ),
    "zaplata": OpisTabeli(
        Klasa.ZAPIS,
        "rdzen",
        klucz_czynny=("wyciag_pozycja_id", "faktura_sprzedazy_id", "faktura_zakupu_id"),
        klucz_gdy="wyciag_pozycja_id",
        dopinane=("podzielona",),
        klucze=(
            Klucz(
                ("koryguje_id",),
                gdy=(("rodzaj_zapisu", "= 'storno'"),),
            ),
        ),
    ),
    "czynnosc_cywilnoprawna": OpisTabeli(Klasa.DECYZJA, "pcc", klucze=(Klucz(("cofa_id",)),)),
    "pcc_deklaracja_zbiorcza": OpisTabeli(Klasa.DECYZJA, "pcc", klucze=(Klucz(("cofa_id",)),)),
    "informacja_pit": OpisTabeli(Klasa.KARTOTEKA, "pit"),
    "postepowanie_podatkowe": OpisTabeli(Klasa.KARTOTEKA, "ordynacja"),
    # Najwyżej jedna czynna odpowiedź na pismo, bo wycofane wiersze zostają w tabeli.
    "pismo_organu": OpisTabeli(
        Klasa.KARTOTEKA,
        "ordynacja",
        klucze=(Klucz(("odpowiedz_na_id",), gdy=(("odpowiedz_na_id", "IS NOT NULL"), ("wycofano", "IS NULL"))),),
    ),
    "kontrola_celno_skarbowa": OpisTabeli(Klasa.KARTOTEKA, "ordynacja"),
    "interpretacja_indywidualna": OpisTabeli(Klasa.KARTOTEKA, "ordynacja"),
    "pelnomocnictwo": OpisTabeli(Klasa.KARTOTEKA, "ordynacja"),
    "mdr_informacja": OpisTabeli(
        Klasa.DOKUMENT,
        "ordynacja",
        korekta="calosc",
        klucze=(Klucz(("koryguje_id",), gdy=(("koryguje_id", "IS NOT NULL"),)),),
        dopinane=("przekazano", "potwierdzono", "nsp", "wycofano", "powod_wycofania"),
    ),
    "inwestycja_zwolniona": OpisTabeli(Klasa.KARTOTEKA, "pit"),
    "inwestycja_kwota": OpisTabeli(
        Klasa.DECYZJA, "pit", klucz_czynny=("inwestycja_id", "miesiac"), klucze=(Klucz(("cofa_id",)),)
    ),
    "inwestycja_pomoc": OpisTabeli(
        Klasa.DECYZJA, "pit", klucz_czynny=("inwestycja_id", "rok"), klucze=(Klucz(("cofa_id",)),)
    ),
    # Internet ma jeden czynny wpis na rok i osobę. Klucz działa tylko przy wpisie z rokiem pierwszym.
    "zeznanie_odliczenie": OpisTabeli(
        Klasa.DECYZJA,
        "pit",
        klucz_czynny=("rodzaj", "rok", "osoba_id"),
        klucz_gdy="rok_pierwszego",
        klucze=(Klucz(("cofa_id",)),),
    ),
    "inwestycja_utrata": OpisTabeli(
        Klasa.DECYZJA, "pit", klucz_czynny=("inwestycja_id", "osoba_id"), klucze=(Klucz(("cofa_id",)),)
    ),
    # Reszta ulgi przypada osobie (NULL = właściciel JDG). Cofnięcie to osobny wiersz z `cofa_id`.
    "ulga_kwota": OpisTabeli(
        Klasa.DECYZJA,
        "pit",
        klucz_czynny=("ulga", "rok_powstania", "rok_liczenia", "osoba_id"),
        klucze=(Klucz(("cofa_id",)),),
    ),
    # Zgłoszenie ulgi albo doliczenia. Cofnięcie to osobny wiersz z `cofa_id`, a jedno czynne zgłoszenie przypada na klucz.
    "ulga_zgloszenie": OpisTabeli(
        Klasa.DECYZJA,
        "pit",
        klucz_czynny=("rodzaj", "ulga", "rok", "osoba_id"),
        klucze=(Klucz(("cofa_id",)),),
    ),
    # Klucz czynny dotyczy tylko pomniejszeń zaliczek, które mają miesiąc. Odliczeń i zwrotów w roku może być kilka.
    "ulga_odliczenie": OpisTabeli(
        Klasa.DECYZJA,
        "pit",
        klucz_czynny=("ulga_kwota_id", "rok", "miesiac", "sposob"),
        klucz_gdy="miesiac",
        klucze=(Klucz(("cofa_id",)),),
    ),
    "pozyczka_wspolnika": OpisTabeli(Klasa.KARTOTEKA, "cit"),
    # Budynek za miesiąc podatku od przychodów z budynków. Jeden czynny budynek na miesiąc i nazwę, cofnięcie zostaje.
    "cit_budynek_miesiac": OpisTabeli(Klasa.DECYZJA, "cit", klucz_czynny=("od", "nazwa"), klucze=(Klucz(("cofa_id",)),)),
    # Składnik majątku przeniesiony za granicę w dniu zdarzenia. Jeden czynny składnik na dzień i nazwę, cofnięcie zostaje.
    "cit_exit_skladnik": OpisTabeli(Klasa.DECYZJA, "cit", klucz_czynny=("dzien", "nazwa"), klucze=(Klucz(("cofa_id",)),)),
    # Transakcja do dokumentacji cen transferowych. Cofnięcie zostawia wiersz z `cofa_id`.
    "transakcja_tp": OpisTabeli(Klasa.DECYZJA, "cit", klucze=(Klucz(("cofa_id",)),)),
    # Różnica podatkowa CIT. Jedna czynna różnica na miesiąc DRA i datę ujęcia; charakter i odpowiedź o księgach dopina się raz.
    "roznica_podatkowa": OpisTabeli(
        Klasa.DECYZJA,
        "cit",
        klucz_czynny=("okres_dra", "data_ujecia"),
        klucz_gdy="okres_dra",
        klucze=(Klucz(("cofa_id",)),),
        dopinane=("charakter", "rok_ujecia_w_ksiegach", "nieujete_w_ksiegach"),
    ),
    "doradca_wersja": OpisTabeli(
        Klasa.DZIENNIK, "doradca", klucze=(Klucz(("miesiac", "numer")),)
    ),
    "doradca_wersja_pozycja": OpisTabeli(
        Klasa.DZIENNIK, "doradca", klucze=(Klucz(("wersja_id", "zrodlo", "pozycja")),)
    ),
    "doradca_wersja_kwota": OpisTabeli(
        Klasa.DZIENNIK, "doradca", klucze=(Klucz(("wersja_id", "klucz")),)
    ),
    "doradca_przyjecie": OpisTabeli(
        Klasa.DZIENNIK, "doradca", klucze=(Klucz(("wersja_id",)),)
    ),
    # Odpowiedź na pytanie karty. Liczy się ostatni wiersz faktu, więc zapis nie zmienia się po wstawieniu.
    "doradca_odpowiedz": OpisTabeli(Klasa.DZIENNIK, "doradca"),
    # Kolejny numer decyzji w sprawie jest unikalny w parze karta i klucz.
    "doradca_decyzja": OpisTabeli(
        Klasa.DZIENNIK, "doradca", klucze=(Klucz(("karta", "klucz", "nr")),)
    ),
    # Cofnięcie dowodu zostawia wiersz z `cofa_id`. Czynny jest jeden dowód kodu i pliku przy decyzji.
    # Darowizna CIT przekazana albo otrzymana. Cofnięcie zostawia wiersz z `cofa_id`.
    "cit_darowizna": OpisTabeli(Klasa.DECYZJA, "cit", klucze=(Klucz(("cofa_id",)),)),
    # Zagraniczna jednostka kontrolowana. Czynna jest jedna jednostka o nazwie, kraju i roku od; cofnięcie zostaje wierszem z `cofa_id`.
    "cit_cfc_rok": OpisTabeli(Klasa.DECYZJA, "cit", klucz_czynny=("nazwa", "kraj", "od"), klucze=(Klucz(("cofa_id",)),)),
    # Koszt na rzecz podmiotu powiązanego do przerzuconych dochodów. Czynny jeden koszt na podmiot i rok; cofnięcie zostaje wierszem z `cofa_id`.
    "cit_koszt_powiazany": OpisTabeli(Klasa.DECYZJA, "cit", klucz_czynny=("nazwa", "rok_od", "rok_do"), klucze=(Klucz(("cofa_id",)),)),
    # Transakcja zbycia udziałów do zaliczki spółki nieruchomościowej. Wiele transakcji jednego zbywcy; cofnięcie zostaje wierszem z `cofa_id`.
    "cit_udzialy_zbycie": OpisTabeli(Klasa.DECYZJA, "cit", klucze=(Klucz(("cofa_id",)),)),
    # Zakład poza gminą siedziby do informacji CIT-ST. Czynny jest jeden zakład na rok i gminę; cofnięcie zostaje wierszem z `cofa_id`.
    "cit_zaklad": OpisTabeli(Klasa.DECYZJA, "cit", klucz_czynny=("rok", "gmina"), klucze=(Klucz(("cofa_id",)),)),
    # Wkład kapitałowy CIT, art. 15cb: dopłata albo zysk zatrzymany. Cofnięcie zostaje wierszem z `cofa_id`.
    "cit_wklad_kapitalu": OpisTabeli(Klasa.DECYZJA, "cit", klucze=(Klucz(("cofa_id",)),)),
    # Koszt roku z wkładów. Jeden czynny wiersz na rok; ponowne ujęcie cofa poprzedni wiersz.
    "cit_koszt_kapitalu": OpisTabeli(Klasa.DECYZJA, "cit", klucz_czynny=("rok",), klucze=(Klucz(("cofa_id",)),)),
    # Zwrot wkładu, sumowany przy kontroli kwoty. Cofnięcie zostaje wierszem z `cofa_id`.
    "cit_zwrot_doplaty": OpisTabeli(Klasa.DECYZJA, "cit", klucze=(Klucz(("cofa_id",)),)),
    # Wypłata z podatkiem u źródła. Storno to wiersz z `koryguje_id`, a wypłata zostaje w bazie.
    "cit_wyplata_zrodlo": OpisTabeli(
        Klasa.ZAPIS,
        "cit",
        klucze=(Klucz(("koryguje_id",), gdy=(("rodzaj_zapisu", "= 'storno'"),)),),
    ),
    # Kartoteka certyfikatów rezydencji. Wpis zostaje, bo o obowiązywaniu certyfikatu decyduje reguła przy wypłacie.
    "rezydencja_odbiorcy": OpisTabeli(Klasa.KARTOTEKA, "cit"),
    "doradca_dowod": OpisTabeli(
        Klasa.DECYZJA,
        "doradca",
        klucz_czynny=("decyzja_id", "dowod", "plik_id"),
        klucze=(Klucz(("cofa_id",)),),
    ),
    "vat_wpis": OpisTabeli(
        Klasa.ZAPIS,
        "vat",
        pozycje=(
            Pozycje("vat_wpis_kwota", "wpis_id", ("pole",)),
            Pozycje("vat_wpis_oznaczenie", "wpis_id", kwota=False),
        ),
        klucz_czynny=(
            "rodzaj",
            "faktura_sprzedazy_id",
            "faktura_zakupu_id",
            "nr_kontrahenta",
            "dowod",
            "stawka",
            "okres",
            "data_obowiazku",
            "zaplata_id",
            "srodek_trwaly",
        ),
        klucze=(Klucz(("koryguje_id",), gdy=(("rodzaj_zapisu", "= 'storno'"),)),),
        puste_gdy="powod_braku_vat",
        wlasne=("trg_vat_wpis_miesiac_zamkniety",),
    ),
    "vat_wpis_kwota": OpisTabeli(Klasa.ZAPIS, "vat", klucze=(Klucz(("wpis_id", "pole")),)),
    "vat_wpis_oznaczenie": OpisTabeli(Klasa.ZAPIS, "vat", klucze=(Klucz(("wpis_id", "kod")),)),
    # Ewidencja prezentów osób: storno i poprawka jak w zapisie, a wpis VAT dopina się raz.
    "vat_prezent": OpisTabeli(
        Klasa.ZAPIS,
        "vat",
        klucze=(Klucz(("koryguje_id",), gdy=(("rodzaj_zapisu", "= 'storno'"),)),),
        ksiegi=("vat",),
        data_okresu="data",
        dopinane=("vat_wpis_id",),
    ),
    "vat_srodek_korekty": OpisTabeli(Klasa.DECYZJA, "vat", klucze=(Klucz(("cofa_id",)),)),
    # Kartoteka pojazdu: jeden czynny wiersz na numer rejestracyjny, wycofanie to ustawienie `wycofano`.
    "vat_pojazd": OpisTabeli(
        Klasa.KARTOTEKA, "vat", klucze=(Klucz(("nr_rejestracyjny",), gdy=(("wycofano", "IS NULL"),)),)
    ),
    "vat_pojazd_faktura": OpisTabeli(Klasa.KARTOTEKA, "vat", klucze=(Klucz(("faktura_zakupu_id",)),)),
    "vat_zmiana_przeznaczenia": OpisTabeli(Klasa.DECYZJA, "vat", klucze=(Klucz(("cofa_id",)),)),
    "vat_sprzedaz_rodzaj": OpisTabeli(Klasa.DECYZJA, "vat", klucze=(Klucz(("cofa_id",)),)),
    # Okna procedur SME, OSS i IOSS: numer i państwa mają własne okna, a nakładania pilnuje wzorzec 4.
    "vat_procedura": OpisTabeli(Klasa.OKNO, "vat", klucz_okna=("procedura",)),
    "vat_procedura_panstwo": OpisTabeli(Klasa.OKNO, "vat", klucz_okna=("procedura_id", "panstwo")),
    # Zestawienie IOSS: pozycja za miesiąc, a zmiana idzie storno i nowym wpisem, jak w zapisie VAT.
    "vat_ioss_pozycja": OpisTabeli(Klasa.ZAPIS, "vat", klucze=(Klucz(("koryguje_id",), gdy=(("rodzaj_zapisu", "= 'storno'"),)),)),
    # Pozycje informacji VAT-UE zapisuje wydanie deklaracji jeden raz. Nie mają kolumny zatwierdzono,
    # a poprawia je korekta deklaracji, nie storno, więc klasa DZIENNIK, jak `deklaracja_uzasadnienie`.
    "deklaracja_vat_ue_pozycja": OpisTabeli(Klasa.DZIENNIK, "vat"),
    "osoba_status": OpisTabeli(
        Klasa.OKNO, "place", klucz_okna=("osoba_id", "rodzaj", "wycofany_nr")
    ),
    "stopa_wypadkowa_platnika": OpisTabeli(Klasa.OKNO, "place"),
    # Okna warunków umowy jednego stosunku. Numer `umowa_nr` nadaje pierwsze okno, a trigger pilnuje, żeby kolejne wskazywały na nie.
    "umowa_placowa": OpisTabeli(
        Klasa.OKNO, "place", klucz_okna=("umowa_nr",), wlasne=("trg_umowa_placowa_nr",)
    ),
    # Zwolnienia art. 21 przypięte do umowy, nie do okna. Wycofanie ustawia `wycofano`, wiersz zostaje.
    "umowa_zwolnienie_art21": OpisTabeli(Klasa.KARTOTEKA, "place"),
    # Zdarzenia umowy o prowadzenie PPK. Czynne jest jedno zdarzenie danego rodzaju i dnia; cofnięcie to osobny wiersz.
    "ppk_zdarzenie": OpisTabeli(
        Klasa.DECYZJA, "place", klucz_czynny=("umowa_placowa_id", "rodzaj", "dzien"), klucze=(Klucz(("cofa_id",)),)
    ),
    # Lista płac za miesiąc. Korekta całości zastępuje listę, więc czynna jest ostatnia zatwierdzona.
    "lista_plac": OpisTabeli(
        Klasa.DOKUMENT,
        "place",
        pozycje=(
            Pozycje("lista_plac_pozycja", "lista_plac_id"),
            Pozycje("lista_plac_skladnik", "lista_plac_id"),
            Pozycje("lista_plac_ekwiwalent", "lista_plac_id"),
            Pozycje("lista_plac_ewidencja", "lista_plac_id"),
            Pozycje("lista_plac_nieobecnosc", "lista_plac_id"),
        ),
        korekta="calosc",
        dopinane=("data_przekazania_ppk", "kpir_wpis_pracownikow_id", "kpir_wpis_umow_id", "dekret_id"),
    ),
    # Tabele pozycji nie dostają własnych wyzwalaczy wzorcowych, bo generuje je nagłówek. Klucze są do porównania z bazą.
    "lista_plac_pozycja": OpisTabeli(Klasa.DOKUMENT, "place", klucze=(Klucz(("lista_plac_id", "umowa_placowa_id")),)),
    "lista_plac_skladnik": OpisTabeli(Klasa.DOKUMENT, "place", klucze=(Klucz(("pozycja_id", "skladnik")),)),
    "lista_plac_ekwiwalent": OpisTabeli(Klasa.DOKUMENT, "place", klucze=(Klucz(("lista_plac_id", "umowa_placowa_id")),)),
    "lista_plac_ewidencja": OpisTabeli(Klasa.DOKUMENT, "place", klucze=(Klucz(("lista_plac_id", "umowa_placowa_id")),)),
    "lista_plac_nieobecnosc": OpisTabeli(Klasa.DOKUMENT, "place"),
    # Wypłata zasiłku jest znana dopiero po zatwierdzeniu listy, więc wolno ją dopiąć raz.
    "zasilek_nieobecnosc": OpisTabeli(
        Klasa.DECYZJA, "place", dopinane=("data_wyplaty",), klucze=(Klucz(("cofa_id",)),)
    ),
    # Jeden czynny wniosek o wyrównanie na umowę i datę porodu, a cofnięty nie blokuje nowego.
    "wniosek_wyrownania_macierzynskiego": OpisTabeli(
        Klasa.DECYZJA,
        "place",
        klucz_czynny=("umowa_placowa_id", "data_porodu"),
        klucze=(Klucz(("cofa_id",)),),
    ),
    # Klasa STAN, a nie OKNO: OKNO zakazuje usuwania, a usunięcie pustego ostatniego roku jest celem.
    # Nakładanie lat pisze migracja ręcznie, jak w `okres_zawieszenia`.
    "okres_obrotowy": OpisTabeli(
        Klasa.STAN,
        "ksiegi",
        klucze=(Klucz(("nazwa",)),),
        ksiegi=("handlowe",),
        data_okresu="od",
        wlasne=("trg_okres_obrotowy_nakladanie_wstaw", "trg_okres_obrotowy_nakladanie_zmiana"),
    ),
    # Dekret: zatwierdzony zapis się nie zmienia, a storno odwraca go do zera. Pozycje to tabela `zapis`.
    "dekret": OpisTabeli(
        Klasa.ZAPIS,
        "ksiegi",
        pozycje=(Pozycje("zapis", "dekret_id", ("konto_id", "strona")),),
        klucze=(
            Klucz(("okres_obrotowy_id", "numer")),
            # Indeks storna: jedno storno na dekret. Kontrola schematu wymaga, żeby każdy częściowy UNIQUE był w opisie.
            Klucz(("koryguje_id",), gdy=(("rodzaj_zapisu", "= 'storno'"),)),
        ),
        ksiegi=("handlowe",),
        data_okresu="data_ujecia",
        bilans=True,
        usuwa_robocze=True,
    ),
    # Pozycja dekretu nie ma własnych wyzwalaczy wzorcowych, bo generuje je nagłówek.
    "zapis": OpisTabeli(Klasa.ZAPIS, "ksiegi", klucze=(Klucz(("dekret_id", "lp")),)),
    # Spis inwentaryzacji: zatwierdzony się nie zmienia, a storno odwraca kwoty do zera.
    "inwentaryzacja": OpisTabeli(
        Klasa.ZAPIS,
        "ksiegi",
        pozycje=(Pozycje("inwentaryzacja_pozycja", "inwentaryzacja_id", ("konto", "rodzaj")),),
    ),
    # Pozycje spisu należą do nagłówka, więc ich numer składnika nie ma własnego klucza w bazie.
    "inwentaryzacja_pozycja": OpisTabeli(Klasa.ZAPIS, "ksiegi"),
    # Wycena pozycji walutowej na dzień bilansowy. Cofnięcie to wiersz z `cofa_id`, a czynna jest jedna wycena pozycji na dzień.
    "wycena_zobowiazania": OpisTabeli(
        Klasa.DECYZJA,
        "ksiegi",
        klucz_czynny=("rozrachunek_id", "konto", "dzien"),
        klucze=(Klucz(("cofa_id",)),),
        ksiegi=("handlowe",),
        data_okresu="dzien",
    ),
    # Rozrachunek otwiera zapis na analityce zespołu 2. Kartoteka: termin i wycofanie się poprawia, wiersza nie usuwa się.
    "rozrachunek": OpisTabeli(Klasa.KARTOTEKA, "ksiegi", klucze=(Klucz(("zapis_id",)),)),
    # Rozliczenie zdejmuje kwotę z rozrachunku. Cofnięcie to storno z dniem, a zamknięte księgi handlowe go blokują.
    "rozliczenie_rozrachunku": OpisTabeli(
        Klasa.ZAPIS,
        "ksiegi",
        klucze=(Klucz(("koryguje_id",), gdy=(("rodzaj_zapisu", "= 'storno'"),)),),
        ksiegi=("handlowe",),
        data_okresu="dzien",
    ),
    "dekret_kurs_waluty": OpisTabeli(
        Klasa.DZIENNIK, "ksiegi", klucze=(Klucz(("dekret_id",)),), usuwa_gdy_roboczy=("dekret", "dekret_id")
    ),
    "dekret_uzupelnienie_dowodu": OpisTabeli(
        Klasa.DZIENNIK, "ksiegi", klucze=(Klucz(("dekret_id",)),), usuwa_gdy_roboczy=("dekret", "dekret_id")
    ),
    # Rola dekretu faktury albo listy. Dekret ma jedną rolę, a storno zostawia ślad tutaj.
    "dekret_pomocniczy_faktury": OpisTabeli(Klasa.DZIENNIK, "ksiegi"),
    "dekret_roznicy_zaplaty": OpisTabeli(Klasa.DZIENNIK, "ksiegi"),
    "wyciag_pozycja_dekret": OpisTabeli(Klasa.DZIENNIK, "ksiegi"),
    # Zaliczka zakupu: jedna czynna zaliczka na fakturę, cofnięcie zostaje wierszem z `cofa_id`.
    "zaliczka_zakupu": OpisTabeli(
        Klasa.DECYZJA, "ksiegi", klucz_czynny=("faktura_zakupu_id",), klucze=(Klucz(("cofa_id",)),)
    ),
    # Zwrot albo dopłata z przelewu: jeden czynny ruch na pozycję wyciągu, cofnięcie zostaje wierszem z `cofa_id`.
    "zaliczka_ruch_wyciagu": OpisTabeli(
        Klasa.DECYZJA, "ksiegi", klucz_czynny=("pozycja_id",), klucze=(Klucz(("cofa_id",)),)
    ),
    # Konta nie usuwa się, bo usunięcie odbierałoby ślad konta w zapisach, a zostaje tylko wycofanie.
    "konto": OpisTabeli(Klasa.KARTOTEKA, "ksiegi", klucze=(Klucz(("numer",)),)),
    # Czynne przypisanie jest jedno na parę układu i strony. Wycofane wiersze zostają w tabeli.
    "konto_pozycja": OpisTabeli(
        Klasa.KARTOTEKA, "ksiegi", klucze=(Klucz(("konto_id", "uklad", "strona"), gdy=(("wycofano", "IS NULL"),)),)
    ),
    # Dane porównawcze wpisane ręcznie. Czynny wiersz jest jeden na pozycję, a zmiana idzie wycofaniem i nowym wierszem.
    "sprawozdanie_porownawcze": OpisTabeli(
        Klasa.KARTOTEKA,
        "ksiegi",
        klucze=(Klucz(("okres_obrotowy_id", "pozycja"), gdy=(("wycofano", "IS NULL"),)),),
    ),
    # Wersje polityki zmienia się tylko przez okno, a dawna wersja zostaje w bazie, domknięta dniem przed zmianą.
    "polityka_rachunkowosci": OpisTabeli(Klasa.OKNO, "ksiegi", ksiegi=("handlowe",), data_okresu="od"),
    "ryczalt_przychod": OpisTabeli(
        Klasa.ZAPIS,
        "ryczalt",
        klucze=(Klucz(("koryguje_id",), gdy=(("rodzaj_zapisu", "= 'storno'"),)),),
        ksiegi=("ryczalt",),
        data_okresu="data_uzyskania",
        dopinane=("nr_ksef", "kontrahent_kraj", "kontrahent_numer", "bez_kontrahenta"),
    ),
    # Jedna reguła na nabywcę. Wycofana reguła zostaje w tabeli, bo ten sam nabywca może wrócić z nową regułą.
    "regula_przychodu": OpisTabeli(
        Klasa.KARTOTEKA, "ryczalt", klucze=(Klucz(("nabywca_kraj", "nabywca_numer")),)
    ),
    # Komunikat ministra przepisany przez użytkownika. Cofnięcie zostawia wiersz z `cofa_id`.
    "ksef_komunikat": OpisTabeli(
        Klasa.DECYZJA,
        "faktury",
        klucz_czynny=("rodzaj", "zamieszczono"),
        klucze=(Klucz(("cofa_id",)),),
        dopinane=("zakonczono",),
    ),
    # Oznaczenie OSS albo IOSS na pozycji. Poprawka cofa czynne oznaczenie i wpisuje nowe, bo pozycja sprzedaży się nie zmienia.
    "faktura_oss_oznaczenie": OpisTabeli(
        Klasa.DECYZJA,
        "faktury",
        klucz_czynny=("pozycja_id",),
        klucze=(Klucz(("cofa_id",)),),
    ),
    "faktura_sprzedazy": OpisTabeli(
        Klasa.DOKUMENT,
        "faktury",
        pozycje=(Pozycje("faktura_sprzedazy_pozycja", "faktura_id"),),
        korekta="roznica",
        dopinane=(
            "nr_ksef",
            "nr_ksef_nadano",
            "otrzymano_poza_ksef",
            "kod_ii_url",
            "usluga_dla_pracodawcy",
            "te_same_czynnosci",
            "ujeta_na_kasie",
            "gtu",
            "tp",
        ),
        klucze=(
            Klucz(("seria", "rok", "nr_w_roku")),
            Klucz(("numer",)),
            Klucz(("nr_ksef",)),
        ),
    ),
    # Pozycje dokumentu: części `pozycja`, `stan_przed`, `zamowienie`, `zamowienie_przed` i `suma`.
    "faktura_sprzedazy_pozycja": OpisTabeli(
        Klasa.DOKUMENT,
        "faktury",
        klucze=(
            Klucz(("faktura_id", "czesc", "lp")),
            Klucz(("faktura_id", "stawka"), gdy=(("czesc", "= 'suma'"),)),
        ),
    ),
    "faktura_zakupu": OpisTabeli(
        Klasa.DOKUMENT,
        "faktury",
        korekta="roznica",
        dopinane=(
            "nr_ksef",
            "nadano",
            "trwaly_zapis",
            "sha256",
            "plik_id",
            "stan_xsd",
            "bledy_xsd",
            "zbiorcze_sprawdzono",
            "anulowano",
            "powod_anulowania",
        ),
        klucze=(Klucz(("nr_ksef",)),),
    ),
    "ksef_identyfikator_zbiorczy": OpisTabeli(
        Klasa.DZIENNIK,
        "faktury",
        klucze=(Klucz(("identyfikator", "nr_ksef")),),
    ),
    "faktura_historyczna": OpisTabeli(
        Klasa.DZIENNIK,
        "faktury",
        klucze=(
            Klucz(("sha256",)),
            Klucz(("numer", "klucz_nabywcy", "data_wystawienia")),
        ),
    ),
    # Jedna czynna decyzja na zobowiązanie, okres i osobę. Wycofanie ustawia `wycofano`, wiersz zostaje.
    "decyzja_organu": OpisTabeli(
        Klasa.KARTOTEKA,
        "ordynacja",
        klucze=(Klucz(("zobowiazanie", "okres", "COALESCE(osoba_id, 0)"), gdy=(("wycofano", "IS NULL"),)),),
    ),
    "decyzja_organu_wplata": OpisTabeli(Klasa.ZAPIS, "ordynacja"),
    # Podział wpłaty raty ZUS_DRA na składki. Storno idzie przez usługę raty razem z wpłatą, więc zapis nie ma pozycji.
    "decyzja_organu_wplata_skladka": OpisTabeli(Klasa.ZAPIS, "ordynacja"),
    # Umorzenie zaległości. Wycofanie ustawia `wycofano`, wiersz zostaje, a czynnych umorzeń na okres może być kilka.
    "umorzenie_zaleglosci": OpisTabeli(Klasa.KARTOTEKA, "ordynacja"),
    # Rata decyzji albo podatku lokalnego. Cofnięcie dopisuje wiersz z `cofa_id`, a rata nie zmienia się po zapisie.
    "rata": OpisTabeli(
        Klasa.DECYZJA,
        "ordynacja",
        klucz_czynny=("decyzja_organu_id", "podatek_lokalny_id", "nr"),
        dopinane=("w_tym_odsetki_gr",),
        klucze=(Klucz(("cofa_id",)),),
    ),
    # Kartoteka składek właściciela (N07). Okresy zmienia się w miejscu z dziennikiem, nie usuwa.
    "okres_ubezpieczenia": OpisTabeli(Klasa.KARTOTEKA, "zus"),
    "ulga_skladkowa": OpisTabeli(Klasa.KARTOTEKA, "zus"),
    "okres_wspolnika": OpisTabeli(Klasa.KARTOTEKA, "zus"),
    "podstawa_etatu": OpisTabeli(Klasa.KARTOTEKA, "zus"),
    # Zmiany od pierwszego dnia miesiąca. Cofnięcie dopisuje wiersz z `cofa_id`.
    "okres_wspolnika_chorobowa": OpisTabeli(
        Klasa.DECYZJA,
        "zus",
        klucz_czynny=("okres_wspolnika_id", "od"),
        klucze=(Klucz(("cofa_id",)),),
    ),
    "okres_wspolnika_tytul": OpisTabeli(
        Klasa.DECYZJA,
        "zus",
        klucz_czynny=("okres_wspolnika_id", "od"),
        klucze=(Klucz(("cofa_id",)),),
    ),
    # Zgłoszenia ZUA, ZZA i ZWUA wspólnika. Wiersz bez złożenia pochodzi tylko z przeniesienia, a złożenie dopina się raz.
    "okres_wspolnika_zgloszenie": OpisTabeli(
        Klasa.DZIENNIK,
        "zus",
        klucze=(Klucz(("zlozenie_id",)),),
        dopinane=("zlozono", "zlozenie_id"),
    ),
    "skladka_reczna": OpisTabeli(
        Klasa.DECYZJA,
        "zus",
        klucz_czynny=("osoba_id", "wspolnik_id", "miesiac", "rodzaj"),
        klucze=(Klucz(("cofa_id",)),),
    ),
    # Rachunki firmy i kontrahentów. Wycofanie ustawia `wycofano`, wiersz zostaje.
    "rachunek_bankowy": OpisTabeli(
        Klasa.KARTOTEKA,
        "bank",
        klucze=(
            Klucz(("numer_norm",)),
            # Najwyżej jeden rachunek domyślny na fakturach.
            Klucz(("domyslny",), gdy=(("domyslny", "= 1"),)),
        ),
    ),
    "kontrahent_sprawdzenie": OpisTabeli(Klasa.DZIENNIK, "bank"),
    # Korekta całości: nowe zawiadomienie zastępuje poprzednie, więc jedna korekta na zatwierdzone.
    "zawiadomienie_zaw_nr": OpisTabeli(
        Klasa.DOKUMENT,
        "bank",
        korekta="calosc",
        klucze=(
            Klucz(("koryguje_id",), gdy=(("koryguje_id", "IS NOT NULL"), ("zatwierdzono", "IS NOT NULL"))),
        ),
    ),
    "wyciag": OpisTabeli(Klasa.DZIENNIK, "bank", klucze=(Klucz(("skrot",)),)),
    "wyciag_pozycja": OpisTabeli(Klasa.DZIENNIK, "bank", klucze=(Klucz(("skrot",)),)),
    "wyciag_rozjazd_decyzja": OpisTabeli(
        Klasa.DECYZJA,
        "bank",
        klucz_czynny=("wyciag_id", "poprzedni_wyciag_id"),
        klucze=(Klucz(("cofa_id",)),),
    ),
    "wyciag_pozycja_decyzja": OpisTabeli(
        Klasa.DECYZJA,
        "bank",
        klucz_czynny=("pozycja_id", "rodzaj", "faktura_sprzedazy_id", "faktura_zakupu_id"),
        klucze=(Klucz(("cofa_id",)),),
    ),
    "wyciag_pozycja_wplata": OpisTabeli(
        Klasa.DECYZJA,
        "bank",
        klucz_czynny=("wplata_id",),
        klucze=(Klucz(("cofa_id",)),),
    ),
    "bank_regula": OpisTabeli(
        Klasa.KARTOTEKA, "bank", klucze=(Klucz(("wzorzec",), gdy=(("wycofano", "IS NULL"),)),)
    ),
    # Wpis księgi i jego kwoty na kolumny. Storno odwraca kwoty do zera, a zapis zatwierdza się z pozycjami.
    # Zrodlo z dowodem jest czynne tylko jako jeden wpis, więc `klucz_czynny` pilnuje tego dla `zrodlo_id`.
    "kpir_wpis": OpisTabeli(
        Klasa.ZAPIS,
        "kpir",
        pozycje=(Pozycje("kpir_wpis_kwota", "wpis_id", ("kolumna",)),),
        klucz_czynny=("zrodlo", "zrodlo_id", "faktura_zakupu_id", "czesc"),
        klucz_gdy="zrodlo_id",
        klucze=(
            Klucz(("rok", "lp")),
            Klucz(("koryguje_id",), gdy=(("rodzaj_zapisu", "= 'storno'"),)),
        ),
        dopinane=("numer_ksef", "numer_dowodu", "oznaczenie", "faktura_zakupu_id"),
        ksiegi=("kpir",),
        data_okresu="data_ujecia",
    ),
    "kpir_wpis_kwota": OpisTabeli(Klasa.ZAPIS, "kpir", klucze=(Klucz(("wpis_id", "kolumna")),)),
    # Kartoteka środka trwałego. Dane się poprawia, a cofnięcie to `wycofano`, więc wiersza się nie usuwa.
    # Numer inwentarzowy musi być unikalny tam, gdzie jest podany.
    "srodek_trwaly": OpisTabeli(
        Klasa.KARTOTEKA,
        "kpir",
        klucze=(Klucz(("numer_inwentarzowy",), gdy=(("numer_inwentarzowy", "IS NOT NULL"),)),),
    ),
    # Stawka obowiązuje od miesiąca. Jedna czynna stawka na środek i miesiąc, zmiana idzie nowym wierszem.
    "srodek_trwaly_stawka": OpisTabeli(
        Klasa.DECYZJA,
        "kpir",
        klucz_czynny=("srodek_trwaly_id", "od"),
        klucze=(Klucz(("cofa_id",)),),
    ),
    # Ulepszenie to decyzja o wydatku. Cofnięcie zostawia wiersz, a nowe ulepszenie idzie osobnym wierszem.
    "srodek_trwaly_ulepszenie": OpisTabeli(Klasa.DECYZJA, "kpir", klucze=(Klucz(("cofa_id",)),)),
    # Odpis jest zapisem bez pozycji. Storno odwraca go do zera, a wpis KPiR dopina się raz.
    "odpis_amortyzacyjny": OpisTabeli(
        Klasa.ZAPIS,
        "kpir",
        klucze=(Klucz(("koryguje_id",), gdy=(("rodzaj_zapisu", "= 'storno'"),)),),
        dopinane=("kpir_wpis_id",),
    ),
    # Składnik używany ponad rok. Jedna czynna decyzja na środek, cofnięcie to osobny wiersz.
    "srodek_po_roku": OpisTabeli(
        Klasa.DECYZJA,
        "kpir",
        klucz_czynny=("srodek_trwaly_id",),
        klucze=(Klucz(("cofa_id",)),),
    ),
    "srodek_po_roku_odsetki": OpisTabeli(Klasa.DZIENNIK, "kpir"),
    # Część różnicy w miesiącu jest zapisem bez pozycji, a poprawka idzie storno i nowym wierszem.
    "srodek_po_roku_czesc": OpisTabeli(
        Klasa.ZAPIS,
        "kpir",
        klucze=(Klucz(("koryguje_id",), gdy=(("rodzaj_zapisu", "= 'storno'"),)),),
        dopinane=("kpir_wpis_id",),
    ),
    # Różnica kursowa jednej zapłaty. Zapis bez pozycji w księdze KPiR, dzień ujęcia to dzień zapłaty.
    "roznica_kursowa": OpisTabeli(
        Klasa.ZAPIS,
        "kpir",
        klucze=(Klucz(("koryguje_id",), gdy=(("rodzaj_zapisu", "= 'storno'"),)),),
        dopinane=("kpir_wpis_id",),
        ksiegi=("kpir",),
        data_okresu="data_zaplaty",
    ),
    # Metoda po pierwszym odpisie. Jedna czynna metoda na środek, zmiana idzie cofnięciem i nowym wierszem.
    "srodek_trwaly_metoda": OpisTabeli(
        Klasa.DECYZJA,
        "kpir",
        klucz_czynny=("srodek_trwaly_id",),
        klucze=(Klucz(("cofa_id",)),),
        dopinane=("liniowa_od", "gmina_do_roku"),
    ),
    # Wpłata na środek. Storno odwraca kwoty do zera, a wpis KPiR dopina się raz.
    "srodek_wplata": OpisTabeli(
        Klasa.ZAPIS,
        "kpir",
        klucze=(Klucz(("koryguje_id",), gdy=(("rodzaj_zapisu", "= 'storno'"),)),),
        dopinane=("kpir_wpis_id",),
    ),
    "srodek_wplata_powiazanie": OpisTabeli(
        Klasa.DECYZJA,
        "kpir",
        klucz_czynny=("srodek_wplata_id",),
        klucze=(Klucz(("cofa_id",)),),
    ),
    # Cofnięcie wpłaty na środek. Jedno czynne cofnięcie na wpłatę, a wpis KPiR dopina się raz.
    "srodek_wplata_cofniecie": OpisTabeli(
        Klasa.DECYZJA,
        "kpir",
        klucz_czynny=("srodek_wplata_id",),
        klucze=(Klucz(("cofa_id",)),),
        dopinane=("kpir_wpis_id",),
    ),
    # Dane samochodu przy środku trwałym. Jeden wiersz na środek, poprawia się go, bez usuwania.
    "samochod_srodka": OpisTabeli(Klasa.KARTOTEKA, "kpir", klucze=(Klucz(("srodek_trwaly_id",)),)),
    # Wydatek na samochód. Storno odwraca go do zera, a wpis korekty dopina się raz.
    "samochod_wydatek": OpisTabeli(
        Klasa.ZAPIS,
        "kpir",
        klucze=(Klucz(("koryguje_id",), gdy=(("rodzaj_zapisu", "= 'storno'"),)),),
        dopinane=("korekta_wpis_id",),
    ),
    # Okres ewidencji przebiegu pojazdu. Nakładania okresów pilnuje wzorzec okna dla każdego pojazdu.
    "pojazd_ewidencja": OpisTabeli(Klasa.OKNO, "kpir", klucz_okna=("pojazd_id",)),
    "pojazd_licznik": OpisTabeli(Klasa.DECYZJA, "kpir", klucze=(Klucz(("cofa_id",)),)),
    "pojazd_przejazd": OpisTabeli(Klasa.DECYZJA, "kpir", klucze=(Klucz(("cofa_id",)),)),
    "pojazd_potwierdzenie": OpisTabeli(Klasa.DECYZJA, "kpir", klucze=(Klucz(("cofa_id",)),)),
    # Wykreślenie środka z kartoteki. Jedno czynne wykreślenie na środek, a wpisy KPiR dopinają się raz.
    "srodek_trwaly_wykreslenie": OpisTabeli(
        Klasa.DECYZJA,
        "kpir",
        klucz_czynny=("srodek_trwaly_id",),
        klucze=(Klucz(("cofa_id",)),),
        dopinane=("dokument", "wpis_przychod_id", "wpis_koszt_id"),
    ),
    # Spis z natury. Nagłówek jest dokumentem z pozycjami w jednej transakcji, a poprawka to nowy wiersz z `koryguje_id`.
    "remanent": OpisTabeli(
        Klasa.DOKUMENT,
        "kpir",
        pozycje=(Pozycje("remanent_pozycja", "remanent_id", kwota=False),),
        klucze=(Klucz(("koryguje_id",)),),
        # Spis pusty i przejęty zatwierdzają się bez pozycji, a żadna kolumna nie odróżnia ich od zapisu z pustą
        # listą. Kolumna `rodzaj` jest zawsze wypełniona, więc wyzwalacza pustego zatwierdzenia nie ma. Odmowę daje usługa.
        puste_gdy="rodzaj",
        ksiegi=("kpir",),
        data_okresu="dzien",
        korekta="calosc",
    ),
    # Pozycje spisu należą do nagłówka. Zatwierdzony spis się nie zmienia, a numer składnika jest w spisie unikalny.
    "remanent_pozycja": OpisTabeli(Klasa.ZAPIS, "kpir", klucze=(Klucz(("remanent_id", "numer")),)),
}
