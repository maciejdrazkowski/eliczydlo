"""Informacje od płatników i zestawienie pozycji PIT-37.

Ewidencja dokumentów, które osoba fizyczna dostaje od płatników za rok
podatkowy: od pracodawcy (PIT-11), od organu rentowego (PIT-11A,
PIT-40A — także za zasiłek chorobowy wypłacony przez ZUS). Z tych
wierszy powstaje zestawienie pozycji zeznania ze skali, zsumowanych per
źródło przychodu.

**Wynik działalności tu nie wchodzi.** Dochód z KPiR opodatkowany
liniowo idzie do odrębnego zeznania (PIT-36L) i nie łączy się z
dochodami ze skali (podstawa sprawdzona w ELI, zapis w
akapit „Wynik ELI").
Ten moduł nie importuje `kpir`: zestawienie nie ma skąd wziąć dochodu
firmy. Czyta `informacja_pit` oraz `okres_ubezpieczenia` (zbieg tytułów przy
składniku skali, patrz `skladnik_skali`).

**Program niczego tu nie wylicza.** Przychód, koszty uzyskania, dochód,
zaliczka i składki społeczne pochodzą z dokumentu płatnika i wpisuje je
człowiek. Brak którejkolwiek kwoty jest odmową zapisu, a nie zerem:
koszty „zryczałtowane” albo zaliczka „wg stawki” byłyby wartością
domyślną w polu idącym do urzędu (reguła 5 README). Zestawienie jest
wyłącznie sumą wpisanych kwot.

Tak jak `wplaty`, ten rejestr nie jest księgą: pomyłkę w przepisanej
kwocie usuwa się i wpisuje od nowa (ślad zostaje w dzienniku zdarzeń,
pisanym przez warstwę usług)."""

from __future__ import annotations

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.core import nip as core_nip
from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.core.transakcja import transakcja
from eliczydlo.podatki import ubezpieczenie

#: Rodzaje informacji od płatnika — nazwy formularzy, pod którymi
#: dokument przychodzi. Nazwy NIE zostały sprawdzone w źródle
#:; są etykietą
#: dokumentu, a program nie wyprowadza z nich żadnej kwoty.
RODZAJE_INFORMACJI = ("PIT-11", "PIT-11A", "PIT-40A")

#: Źródło przychodu, pod którym pozycja wchodzi do zestawienia. Zasiłek
#: chorobowy wypłacony przez ZUS przedsiębiorcy to `inne_zrodla`, nie
#: `stosunek_pracy` (ELI: art. 10 ust. 1 pkt 9, art. 20 ust.
#: 1–2 ustawy o PIT). Program o tym nie rozstrzyga sam — źródło wybiera
#: człowiek z dokumentu, tak jak kwoty.
ZRODLO_STOSUNEK_PRACY = "stosunek_pracy"
#: Działalność wykonywana osobiście: umowa zlecenia, dzieło (art. 10 ust. 1 pkt 2 ustawy o PIT).
#: To nie jest stosunek pracy, więc PIT-11 z tej umowy nie spełnia warunku zbiegu tytułów 05 10.
ZRODLO_DZIALALNOSC_OSOBISTA = "dzialalnosc_osobista"
ZRODLO_EMERYTURA_RENTA = "emerytura_renta"
ZRODLO_INNE = "inne_zrodla"
ZRODLA = (ZRODLO_STOSUNEK_PRACY, ZRODLO_DZIALALNOSC_OSOBISTA, ZRODLO_EMERYTURA_RENTA, ZRODLO_INNE)

NAZWY_ZRODEL = {
    ZRODLO_STOSUNEK_PRACY: "stosunek pracy",
    ZRODLO_DZIALALNOSC_OSOBISTA: "działalność wykonywana osobiście (zlecenie, dzieło)",
    ZRODLO_EMERYTURA_RENTA: "emerytury i renty",
    ZRODLO_INNE: "inne źródła (np. zasiłek z ZUS)",
}


@dataclass(frozen=True)
class InformacjaPit:
    id: int
    rok: int
    rodzaj_informacji: str
    platnik_nazwa: str
    platnik_nip: str
    zrodlo: str
    przychod: Decimal
    koszty_uzyskania: Decimal
    dochod: Decimal
    zaliczka: Decimal
    skladki_spoleczne: Decimal
    uwagi: str | None

    @property
    def zrodlo_nazwa(self) -> str:
        return NAZWY_ZRODEL[self.zrodlo]


@dataclass(frozen=True)
class PozycjaZestawienia:
    """Suma informacji z jednego źródła przychodu za rok."""

    zrodlo: str
    liczba_informacji: int
    przychod: Decimal
    koszty_uzyskania: Decimal
    dochod: Decimal
    zaliczka: Decimal
    skladki_spoleczne: Decimal

    @property
    def zrodlo_nazwa(self) -> str:
        return NAZWY_ZRODEL[self.zrodlo]


@dataclass(frozen=True)
class ZestawieniePit37:
    """Pozycje per źródło (tylko źródła z co najmniej jedną informacją,
    w kolejności `ZRODLA`) i ich sumy.

    `razem_dochody` to suma dochodów dodatnich pozycji, `razem_straty` —
    suma strat (wartości bezwzględne ujemnych dochodów, liczba nieujemna). Dochodu
    jednego źródła nie kompensuje się stratą innego: strata ze źródła
    obniża dochód z TEGO źródła w kolejnych latach (art. 9 ust. 3
    ustawy o PIT, ELI Dz.U. 2026 poz. 592), a nie dochód z innego źródła
    w tym samym roku. Dlatego nie ma jednej „sumy dochodów” ze znakiem."""

    rok: int
    pozycje: tuple[PozycjaZestawienia, ...]
    razem_przychod: Decimal
    razem_koszty_uzyskania: Decimal
    razem_dochody: Decimal
    razem_straty: Decimal
    razem_zaliczka: Decimal
    razem_skladki_spoleczne: Decimal


def sprawdz_rok(rok: int, dzisiaj: date) -> None:
    """Rok podatkowy: od 2000 do roku `dzisiaj` włącznie. Informacje od
    płatników dotyczą lat zakończonych albo trwającego; rok przyszły to
    literówka (np. `20226`), nie dokument. Datę podaje wołający (usługa) —
    model nie czyta zegara."""
    if rok < 2000:
        raise NieprawidloweDaneError(f"Rok {rok} jest sprzed 2000.", kod="podatki.pit37_informacja")
    biezacy = dzisiaj.year
    if rok > biezacy:
        raise NieprawidloweDaneError(
            f"Rok {rok} jest późniejszy niż bieżący ({biezacy}). Podaj rok podatkowy, "
            "którego dotyczy informacja od płatnika.", kod="podatki.pit37_informacja"
        )


def normalizuj_nip(nip: str) -> str:
    """NIP płatnika bez kresek i spacji; odmowa, gdy nie zostaje 10 cyfr."""
    oczyszczony = nip.replace("-", "").replace(" ", "").strip()
    if len(oczyszczony) != 10 or not oczyszczony.isdigit():
        raise NieprawidloweDaneError(
            f"NIP płatnika „{nip}” nie ma 10 cyfr. Przepisz go z informacji od płatnika.", kod="podatki.pit37_informacja"
        )
    if not core_nip.suma_kontrolna_ok(oczyszczony):
        raise NieprawidloweDaneError(
            f"NIP płatnika „{nip}” ma błędną cyfrę kontrolną. Przepisz go z informacji od płatnika.",
            kod="podatki.pit37_informacja",
        )
    return oczyszczony


def zapisz(
    conn: sqlite3.Connection,
    *,
    rok: int,
    rodzaj_informacji: str,
    platnik_nazwa: str,
    platnik_nip: str,
    zrodlo: str,
    przychod: Decimal,
    koszty_uzyskania: Decimal,
    dochod: Decimal,
    zaliczka: Decimal,
    skladki_spoleczne: Decimal,
    dzisiaj: date,
    uwagi: str | None = None,
    osobna_za_inny_okres: bool = False,
) -> int:
    """Zapisuje jedną informację od płatnika i zwraca jej `id`.

    Druga informacja od tego samego płatnika, rodzaju i źródła za ten rok odmawia, chyba że
    `osobna_za_inny_okres=True`: wtedy to osobny dokument (np. PIT-11 na wniosek w trakcie roku, potem
    ponowne zatrudnienie), który wchodzi do sumy. Korekta to usunięcie starej informacji i wpisanie nowej.

    Każda kwota jest wymagana (bez wartości domyślnych). Ujemny może
    być wyłącznie dochód — gdy koszty przekraczają przychód (strata,
    art. 9 ust. 2 ustawy o PIT); pozostałe kwoty są nieujemne. Dochód
    musi być równy przychodowi pomniejszonemu o koszty uzyskania —
    rozbieżność to odmowa, nie zapis „jak w dokumencie” (patrz niżej)."""
    sprawdz_rok(rok, dzisiaj)
    if rodzaj_informacji not in RODZAJE_INFORMACJI:
        raise NieprawidloweDaneError(
            f"Nieznany rodzaj informacji „{rodzaj_informacji}”. Dopuszczalne: "
            + ", ".join(RODZAJE_INFORMACJI)
            + ".", kod="podatki.pit37_informacja"
        )
    if zrodlo not in ZRODLA:
        raise NieprawidloweDaneError(
            f"Nieznane źródło przychodu „{zrodlo}”. Dopuszczalne: " + ", ".join(ZRODLA) + ".", kod="podatki.pit37_informacja"
        )
    nazwa = platnik_nazwa.strip()
    if not nazwa:
        raise NieprawidloweDaneError("Podaj nazwę płatnika z informacji.", kod="podatki.pit37_informacja")
    nip = normalizuj_nip(platnik_nip)
    for pole, kwota in (
        ("przychód", przychod),
        ("koszty uzyskania", koszty_uzyskania),
        ("zaliczka", zaliczka),
        ("składki społeczne", skladki_spoleczne),
    ):
        if kwota < 0:
            raise NieprawidloweDaneError(
                f"Kwota „{pole}” nie może być ujemna, podano {kwota} zł.", kod="podatki.pit37_informacja"
            )

    # Art. 9 ust. 2 ustawy o PIT (ELI Dz.U. 2026 poz. 592): dochód ze źródła
    # to nadwyżka przychodów nad kosztami, a przy odwrotnej relacji różnica
    # jest stratą. Każda z trzech kwot jest przepisana z dokumentu, więc
    # rozbieżność znaczy pomyłkę w przepisywaniu (albo dokument, którego ten
    # rejestr nie obsługuje) — nie wolno jej zapisać po cichu, bo zestawienie
    # sumuje dochód, a nie liczy go z przychodu i kosztów.
    if dochod != przychod - koszty_uzyskania:
        raise NieprawidloweDaneError(
            f"Dochód {dochod} zł nie zgadza się z przychodem i kosztami: "
            f"przychód {przychod} zł − koszty uzyskania {koszty_uzyskania} zł "
            f"= {przychod - koszty_uzyskania} zł. Sprawdź trzy kwoty z informacji "
            "od płatnika i wpisz je ponownie. Gdy koszty są wyższe od przychodu, "
            "dochód wpisuje się jako przychód − koszty, czyli liczbę ujemną "
            "(strata, np. „-500,00”, nie „0”); zestawienie PIT-37 wykazuje "
            "straty osobno od dochodów.", kod="podatki.pit37_informacja"
        )

    with transakcja(conn):
        # Drugi wpis tego samego płatnika, rodzaju i źródła za ten rok zsumowałby dochód dwa razy
        # w `skladnik_skali` i w PIT-37. Korekta informacji zastępuje starą, więc program odmawia
        # i każe usunąć starą, zamiast zgadywać, który wpis jest aktualny.
        duplikat = conn.execute(
            "SELECT id FROM informacja_pit WHERE rok = ? AND platnik_nip = ? "
            "AND rodzaj_informacji = ? AND zrodlo = ?",
            (rok, nip, rodzaj_informacji, zrodlo),
        ).fetchone()
        if duplikat is not None and not osobna_za_inny_okres:
            raise NieprawidloweDaneError(
                f"Za {rok} jest już informacja {rodzaj_informacji} od płatnika {nip} "
                f"w źródle „{NAZWY_ZRODEL[zrodlo]}” (nr {duplikat[0]}). Drugi taki wpis "
                "zsumowałby dochód dwa razy. Jeśli to korekta, usuń starą informację (w oknie albo "
                f"`pit37 informacja-usun --id {duplikat[0]}`) i wpisz nową. Jeśli to osobna informacja "
                "za inny okres (np. drugi PIT-11 po ponownym zatrudnieniu), zaznacz potwierdzenie "
                "„osobna informacja za inny okres” (w CLI `--osobna-za-inny-okres`).",
                kod="podatki.pit37_informacja",
            )
        kursor = conn.execute(
            "INSERT INTO informacja_pit (rok, rodzaj_informacji, platnik_nazwa, "
            "platnik_nip, zrodlo, przychod, koszty_uzyskania, dochod, zaliczka, "
            "skladki_spoleczne, uwagi) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                rok,
                rodzaj_informacji,
                nazwa,
                nip,
                zrodlo,
                f"{przychod:.2f}",
                f"{koszty_uzyskania:.2f}",
                f"{dochod:.2f}",
                f"{zaliczka:.2f}",
                f"{skladki_spoleczne:.2f}",
                uwagi,
            ),
        )
        id_nowej = wymagany_lastrowid(kursor)
    return id_nowej


def usun(conn: sqlite3.Connection, id_informacji: int) -> InformacjaPit:
    """Usuwa wpis i zwraca go (do śladu w dzienniku). Brak wiersza o tym
    `id` jest błędem — literówka w numerze nie może wyglądać jak udane
    usunięcie."""
    with transakcja(conn):
        wiersz = conn.execute(
            f"SELECT {_KOLUMNY} FROM informacja_pit WHERE id = ?", (id_informacji,)
        ).fetchone()
        if wiersz is None:
            raise NieprawidloweDaneError(
                f"Nie ma informacji od płatnika o numerze {id_informacji} — nic nie usunięto.", kod="podatki.pit37_informacja"
            )
        conn.execute("DELETE FROM informacja_pit WHERE id = ?", (id_informacji,))
    return _z_wiersza(wiersz)


_KOLUMNY = (
    "id, rok, rodzaj_informacji, platnik_nazwa, platnik_nip, zrodlo, przychod, "
    "koszty_uzyskania, dochod, zaliczka, skladki_spoleczne, uwagi"
)


def _z_wiersza(r) -> InformacjaPit:
    return InformacjaPit(
        id=int(r[0]),
        rok=int(r[1]),
        rodzaj_informacji=r[2],
        platnik_nazwa=r[3],
        platnik_nip=r[4],
        zrodlo=r[5],
        przychod=Decimal(r[6]),
        koszty_uzyskania=Decimal(r[7]),
        dochod=Decimal(r[8]),
        zaliczka=Decimal(r[9]),
        skladki_spoleczne=Decimal(r[10]),
        uwagi=r[11],
    )


def lista(
    conn: sqlite3.Connection, *, dzisiaj: date, rok: int | None = None
) -> list[InformacjaPit]:
    """Informacje posortowane po roku, źródle i numerze."""
    sql = f"SELECT {_KOLUMNY} FROM informacja_pit"
    parametry: list[object] = []
    if rok is not None:
        sprawdz_rok(rok, dzisiaj)
        sql += " WHERE rok = ?"
        parametry.append(rok)
    sql += " ORDER BY rok, zrodlo, id"
    return [_z_wiersza(r) for r in conn.execute(sql, parametry).fetchall()]


def informacje_roku(conn: sqlite3.Connection, rok: int) -> list[InformacjaPit]:
    """Wszystkie informacje od płatników za `rok`, bez kontroli daty (ta
    należy do `lista`). Wołający musi sam ręczyć za rok, np. moduł stawek
    daniny odmawia roku bez stawek, zanim tu dojdzie."""
    return [
        _z_wiersza(r)
        for r in conn.execute(
            f"SELECT {_KOLUMNY} FROM informacja_pit WHERE rok = ? ORDER BY zrodlo, id",
            (rok,),
        ).fetchall()
    ]


@dataclass(frozen=True)
class SkladnikZPracy:
    """Wpisy skali za rok (PIT-11, PIT-11A, PIT-40A) zsumowane do jednego
    składnika podstawy PIT-36 i daniny. Kwoty w groszach, bez zaokrąglania:
    zaokrągla wołający, raz, na sumie podstaw."""

    #: Suma (dochód minus składki społeczne) wszystkich wpisów.
    podstawa: Decimal
    #: Suma zaliczek pobranych przez płatników; od podatku odlicza się je
    #: w zeznaniu (art. 45 ust. 4 pkt 1 ustawy o PIT).
    zaliczki: Decimal


def skladnik_skali(conn: sqlite3.Connection, rok: int) -> SkladnikZPracy:
    """Składnik skali z informacji od płatników za `rok`.

    Odmawia (program nie zgaduje, brak danych to odmowa):
    - gdy którykolwiek wpis ma dochód ujemny: program nie wie, jak strata
      z tego źródła wchodzi do podstawy (`podatki.pit11_dochod_ujemny`);
    - gdy przy zbiegu tytułów 05 10 w roku nie ma wpisu z umowy o pracę
      (`podatki.brak_pit11_umowa_o_prace`). Zero byłoby zaniżeniem.

    Bez zbiegu i bez wpisów wynik to zero: zwykła działalność bez umowy.
    Wołają go `pit36_roczny.wylicz` (skala łączna) i `danina_solidarnosciowa`."""
    informacje = informacje_roku(conn, rok)
    for informacja in informacje:
        if informacja.dochod < 0:
            raise PodatkiError(
                f"Informacja od płatnika nr {informacja.id} za {rok} ma dochód ujemny "
                f"({informacja.dochod} zł). Program nie wie, jak ta strata wchodzi do "
                "podstawy za ten rok, więc nie poda kwoty. Sprawdź kwoty z informacji "
                "od płatnika.",
                kod="podatki.pit11_dochod_ujemny",
            )
    ma_umowe = any(i.zrodlo == ZRODLO_STOSUNEK_PRACY for i in informacje)
    if not ma_umowe and ubezpieczenie.zbieg_tytulow_w_roku(conn, rok):
        raise PodatkiError(
            f"Za {rok} masz zbieg tytułów 05 10 (umowa o pracę obok działalności), "
            "ale w programie nie ma informacji PIT-11 z tej umowy. Dochód z umowy "
            "wchodzi do podstawy zeznania (skala łączna, art. 27 ust. 1), więc bez "
            "PIT-11 program nie poda kwoty: wynik byłby zaniżony. Wpisz PIT-11 "
            "(`pit37 informacja-dodaj`).",
            kod="podatki.brak_pit11_umowa_o_prace",
        )
    zero = Decimal("0")
    return SkladnikZPracy(
        podstawa=sum((i.dochod - i.skladki_spoleczne for i in informacje), zero),
        zaliczki=sum((i.zaliczka for i in informacje), zero),
    )


def zestawienie(conn: sqlite3.Connection, rok: int, *, dzisiaj: date) -> ZestawieniePit37:
    """Sumy informacji od płatników za `rok`, per źródło przychodu.

    Dochód i strata są sumowane osobno (`razem_dochody`, `razem_straty`),
    bez kompensaty między pozycjami. Czyta wyłącznie `informacja_pit`.
    Pusty rok daje zestawienie bez pozycji i z zerowymi sumami — program
    nie dopisuje źródła, którego nikt nie wpisał."""
    informacje = lista(conn, rok=rok, dzisiaj=dzisiaj)
    zero = Decimal("0")
    pozycje: list[PozycjaZestawienia] = []
    for zrodlo in ZRODLA:
        z_tego = [i for i in informacje if i.zrodlo == zrodlo]
        if not z_tego:
            continue
        pozycje.append(
            PozycjaZestawienia(
                zrodlo=zrodlo,
                liczba_informacji=len(z_tego),
                przychod=sum((i.przychod for i in z_tego), zero),
                koszty_uzyskania=sum((i.koszty_uzyskania for i in z_tego), zero),
                dochod=sum((i.dochod for i in z_tego), zero),
                zaliczka=sum((i.zaliczka for i in z_tego), zero),
                skladki_spoleczne=sum((i.skladki_spoleczne for i in z_tego), zero),
            )
        )
    return ZestawieniePit37(
        rok=rok,
        pozycje=tuple(pozycje),
        razem_przychod=sum((p.przychod for p in pozycje), zero),
        razem_koszty_uzyskania=sum((p.koszty_uzyskania for p in pozycje), zero),
        razem_dochody=sum((p.dochod for p in pozycje if p.dochod > 0), zero),
        razem_straty=sum((-p.dochod for p in pozycje if p.dochod < 0), zero),
        razem_zaliczka=sum((p.zaliczka for p in pozycje), zero),
        razem_skladki_spoleczne=sum((p.skladki_spoleczne for p in pozycje), zero),
    )
