"""Warstwa usług ksiąg handlowych — jedyna brama do mutacji ksiąg.

Symetryczna do `uslugi.kpir`: CLI i (przyszłe) GUI wołają WYŁĄCZNIE
funkcje tego modułu, nigdy `ksiegi.*` wprost. Powód jest ten sam, co
przy KPiR i pilnuje go reguła 1 testu architektury: tutaj operacja
dostaje kopertę kontekstu (`command_id`, `source`, `reason`) i
sprawdzenie, że baza należy do podmiotu z koperty. Mutacja wywołana z
pominięciem tej warstwy omija jedno i drugie — i robi to po cichu, bo
działa.

Rozgałęzienie po formie prawnej podmiotu ma zamieszkać TUTAJ i w
nawigacji, nigdy jako `if spółka` w module domenowym.
Sama forma prawna jest przedmiotem osobnej zmiany; ten moduł jest
miejscem, w którym się o nią zapyta, gdy powstanie.

Wyjątki domenowe (`ksiegi.dekret_niezbilansowany`,
`ksiegi.okres_zamkniety`, `ksiegi.konto_nieznane`, …) propagują się
BEZ zmiany typu — wołający
decyduje, jak je pokazać.
"""

from __future__ import annotations

import calendar
import sqlite3
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

from eliczydlo.bledy import KsiegiError, NieprawidloweDaneError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.plik_wyniku import zapisz_wpis_z_plikiem
from eliczydlo.core.transakcja import transakcja
from eliczydlo.ksiegi import amortyzacja as ksiegi_amortyzacja
from eliczydlo.ksiegi import bilans_otwarcia as ksiegi_bilans_otwarcia
from eliczydlo.ksiegi import dziennik as ksiegi_dziennik
from eliczydlo.ksiegi import eksport as ksiegi_eksport
from eliczydlo.ksiegi import ksiega_glowna as ksiegi_ksiega_glowna
from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.ksiegi import obroty_salda as ksiegi_obroty_salda
from eliczydlo.ksiegi import plan_kont as ksiegi_plan_kont
from eliczydlo.ksiegi import polityka as ksiegi_polityka
from eliczydlo.ksiegi import rozrachunki as ksiegi_rozrachunki
from eliczydlo.ksiegi import sprawozdanie as ksiegi_sprawozdanie
from eliczydlo.ksiegi import zamkniecie as ksiegi_zamkniecie
from eliczydlo.ksiegi.amortyzacja import RataAmortyzacji, WynikOdpisu
from eliczydlo.ksiegi.bilans_otwarcia import PozycjaBilansuOtwarcia, SaldoKapitalu
from eliczydlo.ksiegi.dziennik import PozycjaDekretu
from eliczydlo.ksiegi.ksiega_glowna import KsiegaKonta
from eliczydlo.ksiegi.model import OkresObrotowy, RodzajKonta, TypSalda
from eliczydlo.ksiegi.obroty_salda import ZestawienieObrotowISald
from eliczydlo.ksiegi.plan_kont import Konto
from eliczydlo.ksiegi.polityka import (
    AmortyzacjaBilansowa,
    Leasing,
    OdroczonyPodatek,
    PolitykaRachunkowosci,
    RachunekPrzeplywow,
    WariantRzis,
    ZalacznikSprawozdania,
)
from eliczydlo.ksiegi.sprawozdanie import Sprawozdanie, WierszSprawozdania
from eliczydlo.kpir import kst as kpir_kst
from eliczydlo.kpir import srodki_trwale as kpir_srodki_trwale
from eliczydlo.ksiegi.zamkniecie import WynikZamknieciaOkresu
from eliczydlo.podatki import cit as podatki_cit
from eliczydlo.ksiegi.rozrachunki import (
    PozycjaWyciaguDoRozliczenia,
    RodzajRozrachunku,
    Rozliczenie,
    Rozrachunek,
    Wiekowanie,
    ZgodnoscZKsiega,
)
from eliczydlo.uslugi.wejscie import operacja

__all__ = [
    "AmortyzacjaBilansowa",
    "Konto",
    "KsiegaKonta",
    "Leasing",
    "OdroczonyPodatek",
    "OkresObrotowy",
    "PolitykaRachunkowosci",
    "PozycjaBilansuOtwarcia",
    "PozycjaDekretu",
    "PozycjaWyciaguDoRozliczenia",
    "RachunekPrzeplywow",
    "RataAmortyzacji",
    "RodzajRozrachunku",
    "Rozliczenie",
    "Rozrachunek",
    "SaldoKapitalu",
    "Sprawozdanie",
    "WariantRzis",
    "Wiekowanie",
    "WierszSprawozdania",
    "WynikOdpisu",
    "WynikZamknieciaOkresu",
    "ZalacznikSprawozdania",
    "ZestawienieObrotowISald",
    "ZgodnoscZKsiega",
    "cofnij_rozliczenie",
    "dodaj_konto",
    "dekrety_okresu",
    "eksportuj_ksiege_glowna",
    "eksportuj_sprawozdanie",
    "eksportuj_zestawienie",
    "historia_polityki",
    "kapitaly",
    "konta",
    "konto_rozrachunkowe_kontrahenta",
    "ksiega_glowna",
    "obroty_i_salda",
    "okresy",
    "otworz_okres_obrotowy",
    "otworz_rozrachunek",
    "pieczec_okresu",
    "plan_amortyzacji",
    "polityka_rachunkowosci",
    "pozycje_wyciagu_bez_rozliczenia",
    "rozlicz_rozrachunek",
    "rozlicz_wynik_finansowy",
    "rozliczenia_rozrachunku",
    "rozrachunek",
    "rozrachunki",
    "saldo_konta",
    "sprawozdanie",
    "stornuj_dekret",
    "ustal_polityke_rachunkowosci",
    "ustal_stawke_amortyzacji_bilansowej",
    "ustaw_dane_samochodu",
    "ustaw_znacznik_jpk_kr",
    "wiekowanie",
    "wprowadz_bilans_otwarcia",
    "zaksieguj_dekret",
    "zaksieguj_odpis_amortyzacyjny",
    "zamknij_konto",
    "zamknij_okres",
    "zasiej_plan_kont",
    "zatwierdz_dekret",
    "zapisz_dekret_roboczy",
    "zgodnosc_rozrachunkow_z_ksiega",
]


def otworz_okres_obrotowy(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    nazwa: str,
    data_od: date,
    data_do: date,
) -> int:
    """Zakłada okres obrotowy jako parę dat.

    Okres dłuższy niż dwanaście miesięcy jest DOPUSZCZALNY — pierwszy
    okres spółki rozpoczętej w drugiej połowie roku kalendarzowego wolno
    połączyć z rokiem następnym."""
    with operacja(conn, kontekst):
        return ksiegi_model.otworz_okres(
            conn, nazwa=nazwa, data_od=data_od, data_do=data_do
        )


def okresy(conn: sqlite3.Connection) -> list[OkresObrotowy]:
    """Czysty odczyt — bez koperty, bo nic nie mutuje."""
    return ksiegi_model.okresy(conn)


def zasiej_plan_kont(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    obowiazuje_od: date,
    sciezka_seed: Path | None = None,
) -> int:
    """Zasiewa wzorcowy plan kont z pliku. Zwraca liczbę kont."""
    with operacja(conn, kontekst):
        return ksiegi_plan_kont.zasiej_plan_kont(
            conn, obowiazuje_od=obowiazuje_od, sciezka_seed=sciezka_seed
        )


def dodaj_konto(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    numer: str,
    nazwa: str,
    rodzaj: RodzajKonta,
    typ_salda: TypSalda,
    obowiazuje_od: date,
    znacznik_jpk_kr: str | None = None,
) -> int:
    with operacja(conn, kontekst):
        return ksiegi_plan_kont.dodaj_konto(
            conn,
            numer=numer,
            nazwa=nazwa,
            rodzaj=rodzaj,
            typ_salda=typ_salda,
            obowiazuje_od=obowiazuje_od,
            znacznik_jpk_kr=znacznik_jpk_kr,
        )


def zamknij_konto(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    numer: str,
    obowiazuje_do: date,
) -> None:
    with operacja(conn, kontekst):
        ksiegi_plan_kont.zamknij_konto(conn, numer=numer, obowiazuje_do=obowiazuje_do)


def ustaw_znacznik_jpk_kr(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    numer: str,
    znacznik: str | None,
) -> None:
    """Przypisuje kontu znacznik JPK_KR_PD — leniwie, kiedy
    właściciel ten znacznik pozna, a nie przy zakładaniu konta."""
    with operacja(conn, kontekst):
        ksiegi_plan_kont.ustaw_znacznik_jpk_kr(conn, numer=numer, znacznik=znacznik)


def konta(conn: sqlite3.Connection, *, na_dzien: date | None = None) -> list[Konto]:
    """Czysty odczyt — bez koperty."""
    return ksiegi_plan_kont.konta(conn, na_dzien=na_dzien)


def zapisz_dekret_roboczy(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    data_operacji: date,
    data_zaksiegowania: date,
    opis: str,
    pozycje: list[PozycjaDekretu],
    dokument_id: int | None = None,
) -> int:
    """Dekret roboczy — wolno mieć niezbilansowany, wolno poprawiać."""
    with operacja(conn, kontekst):
        return ksiegi_dziennik.utworz_dekret_roboczy(
            conn,
            data_operacji=data_operacji,
            data_zaksiegowania=data_zaksiegowania,
            opis=opis,
            pozycje=pozycje,
            dokument_id=dokument_id,
        )


def zatwierdz_dekret(
    conn: sqlite3.Connection, *, kontekst: Kontekst, dekret_id: int
) -> None:
    """Zatwierdza dekret roboczy. Niezbilansowany zostaje ODMÓWIONY."""
    with operacja(conn, kontekst):
        ksiegi_dziennik.zatwierdz_dekret(conn, dekret_id)


def zaksieguj_dekret(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    data_operacji: date,
    data_zaksiegowania: date,
    opis: str,
    pozycje: list[PozycjaDekretu],
    dokument_id: int | None = None,
) -> int:
    """Dekret i jego zatwierdzenie w jednej operacji.

    Dekret niezbilansowany nie zostawia w bazie ANI JEDNEGO wiersza —
    ani dekretu roboczego, ani zapisu."""
    with operacja(conn, kontekst):
        return ksiegi_dziennik.zaksieguj(
            conn,
            data_operacji=data_operacji,
            data_zaksiegowania=data_zaksiegowania,
            opis=opis,
            pozycje=pozycje,
            dokument_id=dokument_id,
        )


def stornuj_dekret(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    dekret_id: int,
    data_zaksiegowania: date,
    opis: str,
) -> int:
    """Storno CZERWONE — jedyna metoda korekty w tym programie.

    Nazwa funkcji nie mówi „czerwonym", bo nie ma z czym tego mylić:
    storna czarnego nie ma jako ścieżki ani tutaj, ani w
    `ksiegi.dziennik`."""
    with operacja(conn, kontekst):
        return ksiegi_dziennik.stornuj_czerwonym(
            conn,
            dekret_id=dekret_id,
            data_zaksiegowania=data_zaksiegowania,
            opis=opis,
        )


def dekrety_okresu(conn: sqlite3.Connection, okres_id: int) -> list[sqlite3.Row]:
    """Czysty odczyt — bez koperty."""
    return ksiegi_dziennik.dekrety_okresu(conn, okres_id)


# ---------------------------------------------------------------------
# Odczyty ksiąg: księga główna, obroty i salda
#
# Wszystkie CZYSTE — bez koperty `operacja`, bo nie mutują niczego, a
# koperta jest bramą MUTACJI: stempluje `command_id` i zapisuje ślad w
# dzienniku zdarzeń. Zawinięcie w nią odczytu zaśmiecałoby dziennik
# wpisami o czytaniu i zamazywało to, po co on jest — odpowiedź na
# pytanie, kto i czym zmienił księgę. Sprawdzenie tożsamości podmiotu
# nie znika przez to z drogi: baza otwierana jest przez `core.db`, a ta
# odmawia otwarcia cudzej.
#
# Zrzuty ksiąg do `dane/eksport/` też są tutaj odczytami: piszą plik na
# dysk, a nie do bazy. Od składa je `uslugi.eksport
# .eksportuj_po_zmianie`, rozgałęziona po `prowadzi_ksiegi_handlowe` —
# do stało w tym miejscu zdanie, że nowego składnika celowo nie
# dostaje, i po przestało być prawdą.
#
# WYJĄTKIEM jest `eksportuj_sprawozdanie` na końcu tego modułu: ono
# MUTUJE (wpis `sprawozdanie_eksport` w `dziennik_zdarzen` przy każdym
# nadpisaniu wydruku) i dlatego jako jedyny eksport stoi w kopercie
# `operacja`. Powód jest w jego docstringu.
# ---------------------------------------------------------------------


def saldo_konta(
    conn: sqlite3.Connection,
    *,
    konto_numer: str,
    na_dzien: date,
    z_analityka: bool = False,
) -> Decimal:
    """Saldo konta na dzień, ze znakiem (dodatnie Wn, ujemne Ma)."""
    return ksiegi_ksiega_glowna.saldo_konta(
        conn, konto_numer=konto_numer, na_dzien=na_dzien, z_analityka=z_analityka
    )


def ksiega_glowna(
    conn: sqlite3.Connection,
    *,
    okres_id: int,
    konto_numer: str,
    na_dzien: date | None = None,
    z_analityka: bool = False,
) -> KsiegaKonta:
    """Zapisy konta w okresie, chronologicznie, z saldem narastającym."""
    okres = ksiegi_model.okres_po_id(conn, okres_id)
    return ksiegi_ksiega_glowna.ksiega_konta(
        conn,
        konto_numer=konto_numer,
        okres=okres,
        na_dzien=na_dzien,
        z_analityka=z_analityka,
    )


def obroty_i_salda(
    conn: sqlite3.Connection,
    *,
    okres_id: int,
    na_dzien: date | None = None,
    syntetycznie: bool = False,
) -> ZestawienieObrotowISald:
    """Zestawienie obrotów i sald okresu.

    Kontrola sum NIE jest tu wołana. Wołający — CLI, ekran, test —
    dostaje zestawienie razem z metodą `sprawdz` i decyduje, czy
    niezgodność ma zatrzymać jego pracę, czy zostać pokazana jako to,
    czym jest: dowodem, że do księgi trafiła kwota z pominięciem
    zatwierdzenia dekretu. Odmowa wewnątrz odczytu odebrałaby drugą
    możliwość, a to ona jest tą, w której zestawienie się przydaje."""
    okres = ksiegi_model.okres_po_id(conn, okres_id)
    return ksiegi_obroty_salda.zestawienie(
        conn, okres=okres, na_dzien=na_dzien, syntetycznie=syntetycznie
    )


def eksportuj_zestawienie(
    cfg: Konfiguracja, zestawienie: ZestawienieObrotowISald
) -> Path:
    """Zrzut zestawienia obrotów i sald do `dane/eksport/`."""
    katalog = cfg.sciezka("eksport")
    return ksiegi_eksport.eksportuj_zestawienie(
        zestawienie, katalog / ksiegi_eksport.nazwa_pliku_zestawienia(zestawienie)
    )


def eksportuj_ksiege_glowna(cfg: Konfiguracja, ksiega: KsiegaKonta) -> Path:
    """Zrzut księgi jednego konta do `dane/eksport/`."""
    katalog = cfg.sciezka("eksport")
    return ksiegi_eksport.eksportuj_ksiege_konta(
        ksiega, katalog / ksiegi_eksport.nazwa_pliku_ksiegi(ksiega)
    )


# ---------------------------------------------------------------------
# Rozrachunki
#
# Podział na mutacje i odczyty jest ten sam, co wyżej: koperta
# `operacja` obejmuje WYŁĄCZNIE to, co zmienia bazę. Rozrachunki mają
# tu jednak własną osobliwość, którą warto nazwać: `rozlicz_rozrachunek`
# NIE księguje niczego. Wpłata trafia do ksiąg dekretem — osobną,
# wcześniejszą operacją — a rozliczenie tylko WSKAZUJE, którego długu ten
# dekret dotyczył. Dlatego mutacją jest, ale mutacją powiązania: obroty,
# salda i bilans wychodzą z niej nietknięte.
# ---------------------------------------------------------------------


def konto_rozrachunkowe_kontrahenta(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    nip: str,
    obowiazuje_od: date,
    konto_syntetyczne: str = ksiegi_rozrachunki.KONTO_ODBIORCY,
    nazwa: str | None = None,
) -> str:
    """Numer konta analitycznego kontrahenta (`200.<NIP>`), zakładając je
    przy pierwszym użyciu. Idempotentna."""
    with operacja(conn, kontekst):
        return ksiegi_rozrachunki.zapewnij_konto_rozrachunkowe(
            conn,
            nip=nip,
            obowiazuje_od=obowiazuje_od,
            konto_syntetyczne=konto_syntetyczne,
            nazwa=nazwa,
        )


def otworz_rozrachunek(
    conn: sqlite3.Connection, *, kontekst: Kontekst, zapis_id: int, termin: date
) -> int:
    """Nazywa zapis rozrachunkiem i dopisuje mu termin płatności."""
    with operacja(conn, kontekst):
        return ksiegi_rozrachunki.otworz_rozrachunek(
            conn, zapis_id=zapis_id, termin=termin
        )


def rozlicz_rozrachunek(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rozrachunek_id: int,
    zapis_id: int,
    kwota: Decimal | None = None,
    wyciag_pozycja_id: int | None = None,
) -> int:
    """Zdejmuje z rozrachunku część albo całość kwoty. `kwota=None` znaczy
    „ile się da" — mniejszą z dwóch pozostałych wielkości."""
    with operacja(conn, kontekst):
        return ksiegi_rozrachunki.rozlicz(
            conn,
            rozrachunek_id=rozrachunek_id,
            zapis_id=zapis_id,
            kwota=kwota,
            wyciag_pozycja_id=wyciag_pozycja_id,
        )


def cofnij_rozliczenie(
    conn: sqlite3.Connection, *, kontekst: Kontekst, rozliczenie_id: int
) -> None:
    """Usuwa powiązanie rozliczenia. Nie rusza ani jednego zapisu."""
    with operacja(conn, kontekst):
        ksiegi_rozrachunki.cofnij_rozliczenie(conn, rozliczenie_id=rozliczenie_id)


def rozrachunki(
    conn: sqlite3.Connection,
    *,
    na_dzien: date | None = None,
    nip: str | None = None,
    rodzaj: RodzajRozrachunku | None = None,
    konto_syntetyczne: str | None = None,
    tylko_otwarte: bool = False,
) -> list[Rozrachunek]:
    """Czysty odczyt — bez koperty."""
    return ksiegi_rozrachunki.rozrachunki(
        conn,
        na_dzien=na_dzien,
        nip=nip,
        rodzaj=rodzaj,
        konto_syntetyczne=konto_syntetyczne,
        tylko_otwarte=tylko_otwarte,
    )


def rozrachunek(conn: sqlite3.Connection, rozrachunek_id: int) -> Rozrachunek:
    """Czysty odczyt — bez koperty."""
    return ksiegi_rozrachunki.rozrachunek(conn, rozrachunek_id)


def rozliczenia_rozrachunku(
    conn: sqlite3.Connection, rozrachunek_id: int
) -> list[Rozliczenie]:
    """Czysty odczyt — bez koperty."""
    return ksiegi_rozrachunki.rozliczenia(conn, rozrachunek_id)


def wiekowanie(
    conn: sqlite3.Connection,
    *,
    na_dzien: date,
    rodzaj: RodzajRozrachunku,
    konto_syntetyczne: str | None = None,
) -> Wiekowanie:
    """Czysty odczyt — bez koperty.

    Progi wiekowania celowo NIE są tu argumentem: są zwyczajowe, a nie
    ustawowe, i miejscem na ich zmianę jest wołanie modułu domenowego
    przez kogoś, kto wie, po co je zmienia — nie parametr, który każdy
    ekran ustawi po swojemu i zestawienia przestaną być porównywalne."""
    return ksiegi_rozrachunki.wiekowanie(
        conn, na_dzien=na_dzien, rodzaj=rodzaj, konto_syntetyczne=konto_syntetyczne
    )


def zgodnosc_rozrachunkow_z_ksiega(
    conn: sqlite3.Connection,
    *,
    na_dzien: date,
    konto_syntetyczne: str = ksiegi_rozrachunki.KONTO_ODBIORCY,
) -> ZgodnoscZKsiega:
    """Kotwica rozrachunków: suma otwartych = saldo konta.

    Jak przy zestawieniu obrotów i sald, kontrola NIE jest tu wołana —
    wołający dostaje wynik z metodą `sprawdz` i sam decyduje, czy
    różnica ma zatrzymać jego pracę, czy zostać pokazana jako to, czym
    jest: kwotą na koncie rozrachunkowym, do której żaden rozrachunek się
    nie przyznaje."""
    return ksiegi_rozrachunki.zgodnosc_z_ksiega(
        conn, na_dzien=na_dzien, konto_syntetyczne=konto_syntetyczne
    )


def pozycje_wyciagu_bez_rozliczenia(
    conn: sqlite3.Connection, *, od: date | None = None, do: date | None = None
) -> list[PozycjaWyciaguDoRozliczenia]:
    """Pozycje wyciągu dopasowane przez bank, których żadne rozliczenie
    rozrachunku jeszcze nie użyło. Czysty odczyt — i czytelnik
    `bank.dopasowanie`, bez zmian w `bank/**`."""
    return ksiegi_rozrachunki.pozycje_wyciagu_bez_rozliczenia(conn, od=od, do=do)


# ---------------------------------------------------------------------
# Bilans otwarcia, kapitały i amortyzacja bilansowa
#
# Podział na mutacje i odczyty ten sam, co wyżej. Warto nazwać jedną
# rzecz, której z nazw funkcji nie widać: `zaksieguj_odpis_
# amortyzacyjny` jest mutacją PODWÓJNĄ — księguje dekret ORAZ dopisuje
# ratę do ewidencji środków trwałych. Obie w jednej transakcji modułu
# domenowego, więc koperta obejmuje je razem; rozdzielenie ich na dwie
# operacje dałoby stan pośredni, w którym księga zna koszt, a ewidencja
# nie zna odpisu — czyli wartość netto składnika zawyżoną o ratę.
# ---------------------------------------------------------------------


def wprowadz_bilans_otwarcia(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres_id: int,
    pozycje: list[PozycjaBilansuOtwarcia],
    opis: str = "Bilans otwarcia",
) -> int:
    """Bilans otwarcia jako pierwszy dekret spółki (kapitał zakładowy po
    stronie Ma). Zwraca identyfikator dekretu.

    Analogiczna czynność do remanentu początkowego podmiotu na KPiR i
    stojąca w liście czynności właściciela w tym samym miejscu
    (`uslugi.inicjacja`). Analogiczna, a nie ta sama: spółka nie ma
    pozycji 1 KPiR, tylko bilans — i nie ma jednej kwoty, tylko tyle
    pozycji, ile kont wchodzi w okres z saldem."""
    with operacja(conn, kontekst):
        return ksiegi_bilans_otwarcia.wprowadz_bilans_otwarcia(
            conn, okres_id=okres_id, pozycje=pozycje, opis=opis
        )


def kapitaly(conn: sqlite3.Connection, *, na_dzien: date) -> tuple[SaldoKapitalu, ...]:
    """Salda kont kapitałów i wyniku (zespół 8) na dzień. Czysty odczyt —
    kapitał zakładowy nie ma własnej tabeli i mieć nie będzie, jego kwota
    JEST saldem konta 800."""
    return ksiegi_bilans_otwarcia.kapitaly(conn, na_dzien=na_dzien)


def ustal_stawke_amortyzacji_bilansowej(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    srodek_trwaly_id: int,
    stawka: Decimal,
) -> None:
    """Wpisuje składnikowi roczną stawkę amortyzacji BILANSOWEJ.

    Program nie podstawia jej ze stawki podatkowej, choćby polityka
    rachunkowości spółki kazała wpisać tę samą liczbę —
    równość obu stawek jest daną, a nie regułą kodu."""
    with operacja(conn, kontekst):
        ksiegi_amortyzacja.ustal_stawke_bilansowa(
            conn, srodek_trwaly_id=srodek_trwaly_id, stawka=stawka
        )


def plan_amortyzacji(
    conn: sqlite3.Connection, srodek_trwaly_id: int
) -> tuple[RataAmortyzacji, ...]:
    """Harmonogram odpisów składnika: rata bilansowa i podatkowa w jednym
    wierszu, z oznaczeniem rat już zaksięgowanych. Czysty odczyt — plan
    jest liczony, nie przechowywany."""
    return ksiegi_amortyzacja.plan_amortyzacji(conn, srodek_trwaly_id)


#: Podstawa nkup z limitu odpisu. Literał, bo to przepis, a nie wartość: sama kwota limitu
#: siedzi w rejestrze reguł, a ten napis tylko wskazuje, skąd bierze się korekta.
PODSTAWA_NKUP_LIMIT_ODPISU = (
    "art. 16 ust. 1 pkt 4 ustawy o CIT: odpis od samochodu osobowego w części przewyższającej "
    "limit z lit. a–c nie jest kosztem uzyskania przychodów"
)


def zaksieguj_odpis_amortyzacyjny(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    srodek_trwaly_id: int,
    miesiac: str,
    data_zaksiegowania: date | None = None,
) -> WynikOdpisu:
    """Miesięczna rata amortyzacji bilansowej: dekret Wn 400 / Ma 070
    (albo 075 dla WNiP) plus wiersz w ewidencji środków trwałych.

    Samochód osobowy: odpis podatkowy ponad limit z art. 16 ust. 1 pkt 4 CIT nie jest kosztem,
    więc jego nadwyżka trafia do ewidencji różnic jako nkup, w tej samej transakcji co dekret.
    Dane samochodu (napęd, emisja CO2) muszą być wpisane PRZED odpisem: brak danych odmawia,
    zanim cokolwiek zapisze się w księgach."""
    with operacja(conn, kontekst):
        samochod = _samochod_do_limitu(conn, srodek_trwaly_id)
        klucz: str | None = None
        dzien: date | None = None
        okres: OkresObrotowy | None = None
        if samochod is not None:
            klucz = podatki_cit.klucz_limitu_samochodu(
                samochod["naped_samochodu"], samochod["emisja_co2"]
            )
            rok, numer = int(miesiac[:4]), int(miesiac[5:7])
            dzien = date(rok, numer, calendar.monthrange(rok, numer)[1])
            okres = ksiegi_model.okres_dla_daty(conn, dzien)
            if okres is None:
                raise KsiegiError(
                    f"Dzień {dzien.isoformat()} nie należy do żadnego okresu obrotowego, "
                    "więc nkup z limitu odpisu nie ma gdzie wejść.",
                    kod="ksiegi.okres_nieznany",
                )
        wynik = ksiegi_amortyzacja.zaksieguj_odpis(
            conn,
            srodek_trwaly_id=srodek_trwaly_id,
            miesiac=miesiac,
            data_zaksiegowania=data_zaksiegowania,
        )
        if samochod is not None and klucz is not None and dzien is not None and okres is not None:
            _ujmij_nkup_z_limitu_odpisu(
                conn,
                wynik=wynik,
                wartosc_samochodu=Decimal(str(samochod["wartosc_poczatkowa"])),
                klucz=klucz,
                dzien=dzien,
                okres_id=okres.id,
            )
        return wynik


def _samochod_do_limitu(conn: sqlite3.Connection, srodek_trwaly_id: int) -> sqlite3.Row | None:
    """Wiersz składnika, jeśli jest samochodem osobowym (KŚT 741), inaczej `None`."""
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT * FROM srodek_trwaly WHERE id = ?", (srodek_trwaly_id,)
    ).fetchone()
    if wiersz is None or not kpir_kst.jest_samochod_osobowy(wiersz["kst"]):
        return None
    return wiersz


def _ujmij_nkup_z_limitu_odpisu(
    conn: sqlite3.Connection,
    *,
    wynik: WynikOdpisu,
    wartosc_samochodu: Decimal,
    klucz: str,
    dzien: date,
    okres_id: int,
) -> None:
    """Nadwyżka odpisu podatkowego ponad limit trafia do ewidencji różnic jako nkup.

    Limit liczy się od odpisu PODATKOWEGO tego miesiąca (rata podatkowa), bo to ona jest
    kosztem w art. 16 ust. 1 pkt 4. Korekta bilansowa − podatkowa jest osobnym wpisem
    (`korekty_amortyzacji`), więc ta sama kwota nie wchodzi do dochodu dwa razy."""
    plan = ksiegi_amortyzacja.plan_amortyzacji(conn, wynik.srodek_trwaly_id)
    rata = next((r for r in plan if r.miesiac == wynik.miesiac), None)
    if rata is None:
        raise KsiegiError(
            f"Brak raty podatkowej składnika {wynik.srodek_trwaly_id} za {wynik.miesiac}.",
            kod="ksiegi.odpis_poza_planem",
        )
    odpis_podatkowy = rata.kwota_podatkowa
    koszt = kpir_srodki_trwale.koszt_samochodu(
        odpis_podatkowy, wartosc_samochodu, klucz, dzien
    )
    nkup = odpis_podatkowy - koszt
    if nkup <= Decimal("0"):
        return
    podatki_cit.zapisz_roznice(
        conn,
        okres_id=okres_id,
        data_ujecia=dzien,
        rodzaj="nkup",
        kwota=nkup,
        opis=(
            f"Odpis {wynik.miesiac} powyżej limitu samochodu osobowego: odpis podatkowy "
            f"{odpis_podatkowy} zł, koszt {koszt} zł (składnik {wynik.srodek_trwaly_id})"
        ),
        podstawa_prawna=PODSTAWA_NKUP_LIMIT_ODPISU,
        dekret_id=wynik.dekret_id,
    )


def ustaw_dane_samochodu(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    srodek_trwaly_id: int,
    emisja_co2: int | None,
    naped: str,
) -> None:
    """Rodzaj napędu i emisja CO2 samochodu osobowego, potrzebne do limitu odpisu CIT.

    Odmawia, gdy składnik nie jest samochodem osobowym, gdy napęd spoza listy, gdy emisja
    jest przy napędzie elektrycznym albo wodorowym (nie ma wtedy wpływu na limit), gdy
    emisja jest ujemna, i gdy spalinowy nie ma emisji."""
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT * FROM srodek_trwaly WHERE id = ?", (srodek_trwaly_id,)
    ).fetchone()
    if wiersz is None:
        raise KsiegiError(
            f"Nie ma składnika majątku o identyfikatorze {srodek_trwaly_id}.",
            kod="ksiegi.skladnik_nieznany",
        )
    if not kpir_kst.jest_samochod_osobowy(wiersz["kst"]):
        raise NieprawidloweDaneError(
            f"Składnik {srodek_trwaly_id} nie jest samochodem osobowym (KŚT 741), więc rodzaj "
            "napędu i emisja CO2 nie mają tu znaczenia.",
            kod="ksiegi.nie_samochod",
        )
    if naped not in podatki_cit.NAPEDY_SAMOCHODU:
        raise NieprawidloweDaneError(
            f"Rodzaj napędu „{naped}” nie istnieje. Dozwolone: "
            + ", ".join(podatki_cit.NAPEDY_SAMOCHODU) + ".",
            kod="ksiegi.naped_samochodu",
        )
    if emisja_co2 is not None and emisja_co2 < 0:
        raise NieprawidloweDaneError(
            f"Emisja CO2 nie może być ujemna ({emisja_co2} g/km).", kod="ksiegi.emisja_co2"
        )
    if naped != "spalinowy" and emisja_co2 is not None:
        raise NieprawidloweDaneError(
            f"Emisja CO2 dotyczy wyłącznie silnika spalinowego, a napęd to „{naped}”. "
            "Bez emisji limit i tak wynika z napędu, więc wpis byłby zbędną daną.",
            kod="ksiegi.emisja_co2",
        )
    # Spalinowy bez emisji odmawia w samej regule limitu; wołamy ją tu, żeby odmowa padła
    # przy wpisie danych, a nie dopiero przy odpisie.
    podatki_cit.klucz_limitu_samochodu(naped, emisja_co2)
    with operacja(conn, kontekst):
        ksiegi_amortyzacja.ustaw_dane_samochodu(
            conn,
            srodek_trwaly_id=srodek_trwaly_id,
            emisja_co2=emisja_co2,
            naped=naped,
        )


# ---------------------------------------------------------------------
# Polityka rachunkowości, zamknięcie okresu i sprawozdanie
#
# Trzy czynności, jedna zasada: program nie wybiera za jednostkę. Wariant
# sprawozdania i zakres uproszczeń biorą się z `polityka_rachunkowosci`,
# a nie z argumentu wywołania ani z wartości domyślnej — dlatego
# `sprawozdanie` NIE ma parametru „wariant" i mieć go nie będzie.
# ---------------------------------------------------------------------


def ustal_polityke_rachunkowosci(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    obowiazuje_od: date,
    uchwala_data: date,
    uchwala_oznaczenie: str,
    zalacznik_sprawozdania: ZalacznikSprawozdania,
    wariant_rzis: WariantRzis,
    odroczony_podatek: OdroczonyPodatek,
    amortyzacja_bilansowa: AmortyzacjaBilansowa,
    prog_istotnosci_rmk: Decimal,
    leasing: Leasing,
    rachunek_przeplywow: RachunekPrzeplywow,
    konto_emerytalne: str | None = None,
) -> int:
    """Zapisuje politykę rachunkowości obowiązującą od wskazanego dnia
    Poprzednia zostaje domknięta, nie nadpisana."""
    with operacja(conn, kontekst):
        return ksiegi_polityka.ustal(
            conn,
            obowiazuje_od=obowiazuje_od,
            uchwala_data=uchwala_data,
            uchwala_oznaczenie=uchwala_oznaczenie,
            zalacznik_sprawozdania=zalacznik_sprawozdania,
            wariant_rzis=wariant_rzis,
            odroczony_podatek=odroczony_podatek,
            amortyzacja_bilansowa=amortyzacja_bilansowa,
            prog_istotnosci_rmk=prog_istotnosci_rmk,
            leasing=leasing,
            rachunek_przeplywow=rachunek_przeplywow,
            konto_emerytalne=konto_emerytalne,
        )


def polityka_rachunkowosci(
    conn: sqlite3.Connection, *, na_dzien: date
) -> PolitykaRachunkowosci | None:
    """Polityka obowiązująca danego dnia albo `None`. Czysty odczyt, i
    świadomie ten, który NIE odmawia: ekran ma prawo zapytać „czy jest?"
    bez łapania wyjątku, a odmowa należy do czynności, które bez polityki
    nie mają jak się odbyć (zamknięcie okresu, sprawozdanie)."""
    return ksiegi_polityka.obowiazujaca_lub_brak(conn, na_dzien)


def historia_polityki(conn: sqlite3.Connection) -> list[PolitykaRachunkowosci]:
    """Wszystkie polityki od najstarszej. Czysty odczyt."""
    return ksiegi_polityka.historia(conn)


def zamknij_okres(
    conn: sqlite3.Connection, *, kontekst: Kontekst, okres_id: int
) -> WynikZamknieciaOkresu:
    """Zamyka okres obrotowy: przeksięgowuje wynik na konto 860,
    pieczętuje zestawieniem obrotów i sald, blokuje dalsze księgowanie.

    Jedyna droga do zamknięcia okresu z CLI i z okna — tak samo jak
    `uslugi.kpir.zamknij_miesiac_i_eksportuj` jest jedyną drogą do
    zamknięcia miesiąca KPiR. Sama nieodwracalność stoi jednak niżej, w
    wyzwalaczach migracji 0036: warstwa usług pilnuje koperty i
    kolejności, nie granicy."""
    with operacja(conn, kontekst):
        return ksiegi_zamkniecie.zamknij_okres(conn, okres_id=okres_id)


def rozlicz_wynik_finansowy(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    data_operacji: date,
    konto_docelowe: str,
    opis: str,
) -> int:
    """Przenosi saldo konta 860 na 820 albo wprost na 801 — pod datą
    uchwały o podziale wyniku, w okresie wtedy OTWARTYM.

    `konto_docelowe` bez wartości domyślnej: podział wyniku jest
    decyzją organu zatwierdzającego, a domyślne konto byłoby uchwałą
    napisaną przez program."""
    with operacja(conn, kontekst):
        return ksiegi_zamkniecie.rozlicz_wynik(
            conn,
            data_operacji=data_operacji,
            konto_docelowe=konto_docelowe,
            opis=opis,
        )


def pieczec_okresu(conn: sqlite3.Connection, okres_id: int) -> sqlite3.Row | None:
    """Wiersz pieczęci zamknięcia okresu albo `None`. Czysty odczyt."""
    return ksiegi_zamkniecie.pieczec(conn, okres_id)


def sprawozdanie(
    conn: sqlite3.Connection,
    *,
    okres_id: int,
    na_dzien: date | None = None,
) -> Sprawozdanie:
    """Bilans i RZiS okresu, w wariancie wskazanym przez politykę
    rachunkowości.

    Kontrola aktywa = pasywa NIE jest tu wołana — tak samo jak przy
    `obroty_i_salda`. Wołający dostaje sprawozdanie razem z metodą
    `sprawdz` i decyduje, czy niezgodność ma zatrzymać jego pracę, czy
    zostać pokazana jako to, czym jest."""
    okres = ksiegi_model.okres_po_id(conn, okres_id)
    return ksiegi_sprawozdanie.sporzadz(conn, okres=okres, na_dzien=na_dzien)


def eksportuj_sprawozdanie(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    sprawozdanie: Sprawozdanie,
    *,
    kontekst: Kontekst,
) -> Path:
    """Wydruk sprawozdania do `20_BIEZACE/{rok}/sprawozdanie/`, ze
    śladem w dzienniku zdarzeń.

    `20_BIEZACE/`, a nie `dane/eksport/`, i to jest rozstrzygnięcie, nie
    przyzwyczajenie: `dane/eksport/` trzyma zrzuty robocze, którymi
    sprawdza się stan ksiąg, a `20_BIEZACE/` — dokumenty roku, obok
    JPK i deklaracji (`jpk/pkpir.py`, `jpk/st.py`, `jpk/v7m.py`
    zapisują tam tym samym wzorcem). Bilans i rachunek zysków i strat
    należą do tej drugiej rodziny: są dokumentem sprawozdawczym roku, a
    nie zrzutem na potrzeby jednej kontroli.

    Rok bierze się z DNIA sprawozdania, nie z nazwy okresu: nazwa jest
    etykietą dla człowieka („14.07.2026–31.12.2027”) i nie musi być
    rokiem.

    Dlaczego `conn` i `kontekst`, skoro sam CSV liczy się bez bazy:
    plik idzie w tryb `"w"`, czyli MILCZĄCO NADPISUJE poprzedni wydruk
    tego samego okresu. Bilans wydrukowany po raz drugi po dołożeniu
    dekretów jest INNYM dokumentem niż pierwszy, a bez wpisu w
    `dziennik_zdarzen` nie zostawał po tym żaden ślad — na pytanie
    „skąd wziął się plik w 20_BIEZACE i czy to ta wersja, którą
    wysłano” program nie miał czym odpowiedzieć. Nadpisanie jest
    odnotowane w `dane_przed` (rozmiar i czas poprzedniego pliku),
    wynik w `dane_po`.

    Zapis pliku idzie przez `core.plik_wyniku.zapisz_wpis_z_plikiem`: wpis i bajty w jednej transakcji, plik po commicie."""
    katalog = cfg.sciezka("biezace") / str(sprawozdanie.na_dzien.year) / "sprawozdanie"
    sciezka = katalog / ksiegi_eksport.nazwa_pliku_sprawozdania(sprawozdanie)
    with operacja(conn, kontekst):
        poprzedni: dict[str, object] | None = None
        if sciezka.exists():
            stan = sciezka.stat()
            poprzedni = {
                "sciezka": str(sciezka),
                "rozmiar_bajtow": stan.st_size,
                "zmodyfikowany": datetime.fromtimestamp(
                    stan.st_mtime, tz=timezone.utc
                ).isoformat(),
            }
        with transakcja(conn):
            zapisz_wpis_z_plikiem(
                conn,
                operacja="sprawozdanie_eksport",
                encja="sprawozdanie",
                sciezka=sciezka,
                bajty=ksiegi_eksport.sprawozdanie_csv(sprawozdanie),
                dane_przed=poprzedni,
                dane_po={
                    "sciezka": str(sciezka),
                    "na_dzien": sprawozdanie.na_dzien.isoformat(),
                    "zgadza_sie": sprawozdanie.zgadza_sie,
                    "nadpisanie": poprzedni is not None,
                },
            )
    return sciezka
