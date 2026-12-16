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

import sqlite3
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

from eliczydlo import __version__ as wersja_programu
from eliczydlo.bledy import KsiegiError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.plik_wyniku import zapisz_wpis_z_plikiem
from eliczydlo.core.transakcja import transakcja
from eliczydlo.ksiegi import amortyzacja as ksiegi_amortyzacja
from eliczydlo.ksiegi import bilans_otwarcia as ksiegi_bilans_otwarcia
from eliczydlo.ksiegi import dokumentacja_polityki as ksiegi_dokumentacja
from eliczydlo.ksiegi import dziennik as ksiegi_dziennik
from eliczydlo.ksiegi import eksport as ksiegi_eksport
from eliczydlo.ksiegi import ksiega_glowna as ksiegi_ksiega_glowna
from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.ksiegi import osoba as ksiegi_osoba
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
from eliczydlo.ksiegi.model import OkresObrotowy, RodzajKonta, TypDowodu, TypSalda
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
from eliczydlo.ksiegi.zamkniecie import WynikZamknieciaOkresu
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
    typ_dowodu: TypDowodu | None = None,
    uzasadnienie_dowodu: str | None = None,
    wykaz_dowodow: str | None = None,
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
            typ_dowodu=typ_dowodu,
            uzasadnienie_dowodu=uzasadnienie_dowodu,
            wykaz_dowodow=wykaz_dowodow,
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
    typ_dowodu: TypDowodu | None = None,
    uzasadnienie_dowodu: str | None = None,
    wykaz_dowodow: str | None = None,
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
            typ_dowodu=typ_dowodu,
            uzasadnienie_dowodu=uzasadnienie_dowodu,
            wykaz_dowodow=wykaz_dowodow,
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


def _nazwa_podmiotu(conn: sqlite3.Connection) -> str:
    """Nazwa jednostki z podmiotu. Bez niej żadna księga nie jest oznaczona (UoR art. 13 ust. 4 pkt 1)."""
    podmiot = conn.execute("SELECT nazwa FROM podmiot WHERE id = 1").fetchone()
    if podmiot is None:
        raise KsiegiError(
            "Brak danych podmiotu: księga musi nieść nazwę jednostki "
            "(UoR art. 13 ust. 4 pkt 1). Uzupełnij dane podmiotu.",
            kod="ksiegi.podmiot_brak",
        )
    return str(podmiot[0])


def naglowek_ksiegi(
    conn: sqlite3.Connection, *, nazwa_ksiegi: str, okres_od: date, okres_do: date
) -> ksiegi_eksport.NaglowekKsiegi:
    """Oznaczenie pliku ksiąg: nazwa jednostki z podmiotu i program z wersji.

    Jedno miejsce dla wszystkich eksportów CSV ksiąg, żeby zestawienie, księga
    konta i dziennik nie mogły oznaczać się inaczej (UoR art. 13 ust. 4 pkt 1 i 2)."""
    return ksiegi_eksport.NaglowekKsiegi(
        nazwa_jednostki=_nazwa_podmiotu(conn),
        nazwa_ksiegi=nazwa_ksiegi,
        okres_od=okres_od,
        okres_do=okres_do,
        nazwa_programu=f"eLiczydło {wersja_programu}",
    )


def eksportuj_zestawienie(
    cfg: Konfiguracja, conn: sqlite3.Connection, zestawienie: ZestawienieObrotowISald
) -> Path:
    """Zrzut zestawienia obrotów i sald do `dane/eksport/`, z nagłówkiem księgi."""
    katalog = cfg.sciezka("eksport")
    naglowek = naglowek_ksiegi(
        conn,
        nazwa_ksiegi="Zestawienie obrotów i sald",
        okres_od=zestawienie.od,
        okres_do=zestawienie.na_dzien,
    )
    return ksiegi_eksport.eksportuj_zestawienie(
        zestawienie,
        katalog / ksiegi_eksport.nazwa_pliku_zestawienia(zestawienie),
        naglowek,
    )


def eksportuj_ksiege_glowna(cfg: Konfiguracja, conn: sqlite3.Connection, ksiega: KsiegaKonta) -> Path:
    """Zrzut księgi jednego konta do `dane/eksport/`, z nagłówkiem księgi."""
    katalog = cfg.sciezka("eksport")
    naglowek = naglowek_ksiegi(
        conn,
        nazwa_ksiegi=f"Księga główna, konto {ksiega.konto.numer}",
        okres_od=ksiega.od,
        okres_do=ksiega.do,
    )
    return ksiegi_eksport.eksportuj_ksiege_konta(
        ksiega, katalog / ksiegi_eksport.nazwa_pliku_ksiegi(ksiega), naglowek
    )


def ustal_osobe_ksiag(conn: sqlite3.Connection, *, kontekst: Kontekst, nazwa: str, od: date) -> None:
    """Wskazuje osobę odpowiedzialną za zapisy od dnia `od` (UoR art. 14 ust. 4).

    Bez niej każdy nowy dekret jest odmawiany, więc to pierwsze polecenie
    świeżej księgi."""
    with operacja(conn, kontekst):
        ksiegi_osoba.ustal(conn, nazwa=nazwa, od=od)


def osoby_ksiag(conn: sqlite3.Connection) -> list[ksiegi_osoba.OsobaKsiag]:
    """Czysty odczyt — bez koperty."""
    return ksiegi_osoba.historia(conn)


def eksportuj_wydruk_dziennika(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres_id: int,
    data_sporzadzenia: date,
) -> Path:
    """Wydruk dziennika okresu do `20_BIEZACE/{rok}/ksiegi/`, ze śladem w dzienniku zdarzeń.

    Wydruk nadpisuje poprzedni plik tego samego okresu w trybie `"w"`, więc
    nadpisanie idzie do `dane_przed`, tak jak przy sprawozdaniu: druga wersja
    wydruku to inny dokument, a bez śladu nie wiadomo, która wyszła."""
    okres = ksiegi_model.okres_po_id(conn, okres_id)
    wiersze = ksiegi_eksport.wiersze_dziennika(conn, okres)
    podmiot = conn.execute("SELECT nazwa FROM podmiot WHERE id = 1").fetchone()
    if podmiot is None:
        raise KsiegiError(
            "Brak danych podmiotu: wydruk dziennika musi nieść nazwę jednostki "
            "(UoR art. 13 ust. 4 pkt 1). Uzupełnij dane podmiotu.",
            kod="ksiegi.podmiot_brak",
        )
    wydruk = ksiegi_eksport.przygotuj_wydruk_dziennika(
        wiersze,
        okres=okres,
        nazwa_jednostki=str(podmiot["nazwa"]),
        nazwa_programu=f"eLiczydło {wersja_programu}",
        data_sporzadzenia=data_sporzadzenia,
    )
    katalog = cfg.sciezka("biezace") / str(okres.data_do.year) / "ksiegi"
    sciezka = katalog / ksiegi_eksport.nazwa_pliku_wydruku_dziennika(okres)
    with operacja(conn, kontekst):
        poprzedni: dict[str, object] | None = None
        if sciezka.exists():
            stan = sciezka.stat()
            poprzedni = {
                "sciezka": str(sciezka),
                "rozmiar_bajtow": stan.st_size,
                "zmodyfikowany": datetime.fromtimestamp(stan.st_mtime, tz=timezone.utc).isoformat(),
            }
        with transakcja(conn):
            zapisz_wpis_z_plikiem(
                conn,
                operacja="dziennik_wydruk",
                encja="dziennik",
                sciezka=sciezka,
                bajty=ksiegi_eksport.tekst_wydruku_dziennika(wydruk).encode("utf-8"),
                dane_przed=poprzedni,
                dane_po={
                    "sciezka": str(sciezka),
                    "okres_id": okres.id,
                    "strony": len(wydruk.strony),
                    "suma_wn": str(wydruk.suma_wn),
                    "suma_ma": str(wydruk.suma_ma),
                    "nadpisanie": poprzedni is not None,
                },
            )
    return sciezka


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


def zaksieguj_odpis_amortyzacyjny(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    srodek_trwaly_id: int,
    miesiac: str,
    data_zaksiegowania: date | None = None,
) -> WynikOdpisu:
    """Miesięczna rata amortyzacji bilansowej: dekret Wn 400 / Ma 070
    (albo 075 dla WNiP) plus wiersz w ewidencji środków trwałych."""
    with operacja(conn, kontekst):
        return ksiegi_amortyzacja.zaksieguj_odpis(
            conn,
            srodek_trwaly_id=srodek_trwaly_id,
            miesiac=miesiac,
            data_zaksiegowania=data_zaksiegowania,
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
    metoda_wyceny: str | None = None,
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
            metoda_wyceny=metoda_wyceny,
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


def eksportuj_dokumentacje_polityki(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, na_dzien: date
) -> Path:
    """Wydruk dokumentacji polityki do `20_BIEZACE/{rok}/ksiegi/`, ze śladem w dzienniku zdarzeń.

    Tryb jak przy wydruku dziennika: nadpisanie idzie do `dane_przed`, bo druga
    wersja dokumentacji to inny dokument, a bez śladu nie wiadomo, która wyszła."""
    tekst = ksiegi_dokumentacja.tekst(
        conn,
        na_dzien=na_dzien,
        nazwa_jednostki=_nazwa_podmiotu(conn),
        nazwa_programu=f"eLiczydło {wersja_programu}",
    )
    katalog = cfg.sciezka("biezace") / str(na_dzien.year) / "ksiegi"
    sciezka = katalog / f"dokumentacja-polityki-{na_dzien.isoformat()}.txt"
    with operacja(conn, kontekst):
        poprzedni: dict[str, object] | None = None
        if sciezka.exists():
            stan = sciezka.stat()
            poprzedni = {
                "sciezka": str(sciezka),
                "rozmiar_bajtow": stan.st_size,
                "zmodyfikowany": datetime.fromtimestamp(stan.st_mtime, tz=timezone.utc).isoformat(),
            }
        with transakcja(conn):
            zapisz_wpis_z_plikiem(
                conn,
                operacja="dokumentacja_polityki",
                encja="polityka_rachunkowosci",
                sciezka=sciezka,
                bajty=tekst.encode("utf-8"),
                dane_przed=poprzedni,
                dane_po={
                    "sciezka": str(sciezka),
                    "na_dzien": na_dzien.isoformat(),
                    "nadpisanie": poprzedni is not None,
                },
            )
    return sciezka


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
