"""Warstwa usług podatku dochodowego od osób prawnych — jedyna brama do
ewidencji CIT.


## Dlaczego to jest OSOBNY moduł, a nie gałąź w `uslugi/podatki.py`

`uslugi/podatki.py` liczy PIT osoby fizycznej i składkę zdrowotną
przedsiębiorcy: 2299 linii, w których każde wyliczenie czyta KPiR,
profil podatkowy z formą `liniowy/skala/ryczalt` i stawki PIT. Gałąź
CIT-owa w tym pliku byłaby warunkiem „czy to spółka" postawionym w
module, który obsługuje jednoosobową działalność — dokładnie to, czego
zakazuje decyzja i czego pilnuje reguła architektury 
(`test_uslugi_ksiegi_dokumenty.test_moduly_domenowe_nie_pytaja_o_forme_
prawna`).

Symetria jest ta sama, co przy parze `uslugi.kpir` ↔ `uslugi.ksiegi`:
dwa tory, dwie bramy, żadnego wspólnego `if`. Rozgałęzienie po formie
prawnej mieszka TUTAJ, w jednej funkcji `wymagaj_cit`, i pyta o
`cfg.rodzaj_ksiegi` — czyli o odpowiedź WYPROWADZONĄ z formy prawnej
(`core.config.RODZAJ_KSIEGI`), nie o samą formę. Dopisanie trzeciej
formy prawnej prowadzącej pełne księgi nie wymaga zmiany ani jednej
linii tego pliku.

## Co tu jest, czego nie ma w `podatki/cit.py`

Koperta kontekstu i sprawdzenie podmiotu (`uslugi.wejscie.operacja`)
przy każdej mutacji oraz wydruk do `20_BIEZACE/`. Sama arytmetyka
dochodu, stawki i zaliczek zostaje w module domenowym — tak samo jak
`uslugi.ksiegi` nie liczy sald, tylko je udostępnia.

## Czego ten moduł nie robi

Nie księguje podatku. Dekret Wn 870 „Podatek dochodowy" / Ma 223
„Rozrachunki z tytułu podatku dochodowego od osób prawnych" jest
zapisem w księgach i idzie przez `uslugi.ksiegi.zaksieguj_dekret` — tą
samą drogą, co każdy inny dekret. Osobne polecenie „zaksięguj CIT"
byłoby drugą drogą do dziennika, która wygląda inaczej niż wszystkie
pozostałe, a robi to samo.
"""

from __future__ import annotations

import csv
import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import httpx

from eliczydlo.bledy import KonfiguracjaError, NieprawidloweDaneError, PodatkiError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.kpir import srodki_trwale as kpir_srodki_trwale
from eliczydlo.podatki import rejestr_regul
from eliczydlo.kursy import nbp
from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.ksiegi.model import OkresObrotowy
from eliczydlo.podatki import cit as podatki_cit
from eliczydlo.podatki.cit import (
    CzestotliwoscZaliczek,
    DochodPodatkowy,
    EwidencjaRoczna,
    KorektaDochodu,
    PotwierdzenieStawki,
    ProfilCit,
    RodzajRoznicy,
    RoznicaPodatkowa,
    StatusPodatnika,
    Zaliczka,
)
from eliczydlo.uslugi.wejscie import operacja

__all__ = [
    "CzestotliwoscZaliczek",
    "ujmij_nkup_samochodu",
    "DochodPodatkowy",
    "EwidencjaRoczna",
    "KorektaDochodu",
    "ProfilCit",
    "PodatkiError",
    "RodzajRoznicy",
    "RoznicaPodatkowa",
    "StatusPodatnika",
    "Zaliczka",
    "dochod_podatkowy",
    "eksportuj_ewidencje_roczna",
    "ewidencja_roczna",
    "historia_profili",
    "miesiace_zaliczek",
    "PotwierdzenieStawki",
    "potwierdz_stawke",
    "potwierdzenie_stawki",
    "profil",
    "profil_lub_brak",
    "roznice",
    "ustal_profil",
    "usun_roznice",
    "wiersze_ewidencji",
    "wymagaj_cit",
    "zaliczka",
    "zapisz_roznice",
]

#: Rodzaj księgi, przy którym CIT ma sens. Ten sam napis, co
#: `uslugi.ksiegi_dokumenty.RODZAJ_KSIEGI_DEKRETOWANEJ`, i celowo NIE
#: importowany stamtąd: tamten moduł opisuje dekretację dokumentów, a
#: ten podatek dochodowy — wspólny import zawiązałby zależność między
#: dwoma torami, których jedynym punktem styku jest wartość napisu.
RODZAJ_KSIEGI_CIT = "ksiegi_handlowe"


def wymagaj_cit(cfg: Konfiguracja) -> None:
    """Odmawia ewidencji CIT podmiotowi, który płaci PIT.

    To jest CAŁE rozgałęzienie po formie prawnej w tym torze. Odmowa, a
    nie puste zestawienie: dochód podatkowy jednoosobowej działalności
    ISTNIEJE, tylko liczy się z KPiR i wchodzi do PIT-36L — pokazanie
    zera CIT-u byłoby zdaniem fałszywym, a nie brakiem danych."""
    if cfg.rodzaj_ksiegi == RODZAJ_KSIEGI_CIT:
        return
    raise KonfiguracjaError(
        f"Podmiot o forma_prawna = {cfg.forma_prawna!r} prowadzi "
        f"{cfg.rodzaj_ksiegi!r} i płaci podatek dochodowy od osób "
        "FIZYCZNYCH — CIT-u nie płaci wcale.\n"
        "CO ZROBIĆ: podatek dochodowy jednoosobowej działalności liczą "
        "`podatki zaliczka` i `podatki pit36l`. Forma prawna jest "
        "tożsamością podmiotu i nie zmienia się przełącznikiem — spółka to "
        "osobny podmiot, założony `podmiot zaloz --forma sp_zoo`.", kod="konfiguracja.forma_prawna_bez_cit"
    )


# ---------------------------------------------------------------------
# Kartoteka podatkowa
# ---------------------------------------------------------------------


def ustal_profil(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    obowiazuje_od: date,
    status_podatnika: StatusPodatnika,
    czestotliwosc_zaliczek: CzestotliwoscZaliczek,
    podstawa: str,
) -> int:
    """Zapisuje kartotekę podatkową spółki obowiązującą od danego dnia.
    Poprzednia zostaje domknięta, nie nadpisana."""
    with operacja(conn, kontekst):
        return podatki_cit.ustal_profil(
            conn,
            obowiazuje_od=obowiazuje_od,
            status_podatnika=status_podatnika,
            czestotliwosc_zaliczek=czestotliwosc_zaliczek,
            podstawa=podstawa,
        )


def profil_lub_brak(conn: sqlite3.Connection, *, na_dzien: date) -> ProfilCit | None:
    """Kartoteka obowiązująca danego dnia albo `None`. Czysty odczyt, i
    świadomie ten, który NIE odmawia — ekran ma prawo zapytać „czy
    jest?" bez łapania wyjątku."""
    return podatki_cit.profil_lub_brak(conn, na_dzien)


def profil(conn: sqlite3.Connection, *, na_dzien: date) -> ProfilCit:
    """Kartoteka obowiązująca danego dnia — albo odmowa."""
    return podatki_cit.profil(conn, na_dzien)


def historia_profili(conn: sqlite3.Connection) -> list[ProfilCit]:
    """Wszystkie kartoteki, od najstarszej. Czysty odczyt."""
    return podatki_cit.historia_profili(conn)


# ---------------------------------------------------------------------
# Ewidencja różnic
# ---------------------------------------------------------------------


def zapisz_roznice(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres_id: int,
    data_ujecia: date,
    rodzaj: RodzajRoznicy,
    kwota: Decimal,
    opis: str,
    podstawa_prawna: str,
    dekret_id: int | None = None,
) -> int:
    """Zapisuje jedną korektę dochodu podatkowego i zwraca jej `id`."""
    with operacja(conn, kontekst):
        return podatki_cit.zapisz_roznice(
            conn,
            okres_id=okres_id,
            data_ujecia=data_ujecia,
            rodzaj=rodzaj,
            kwota=kwota,
            opis=opis,
            podstawa_prawna=podstawa_prawna,
            dekret_id=dekret_id,
        )


#: Rodzaje kosztu samochodu osobowego, którego program nie policzy bez danych człowieka:
#: `leasing` (pkt 49a, także najem i dzierżawa) i `uzywanie` (pkt 51).
RODZAJE_KOSZTU_SAMOCHODU = ("leasing", "uzywanie")

PODSTAWA_NKUP_LEASING = (
    "art. 16 ust. 1 pkt 49a i ust. 5c\u20135e ustawy o CIT: opłata za samochód osobowy "
    "w części przewyższającej limit z pkt 4 lit. a\u2013c nie jest kosztem uzyskania przychodów"
)
PODSTAWA_NKUP_UZYWANIE = (
    "art. 16 ust. 1 pkt 51 ustawy o CIT: 25 % wydatków na używanie samochodu osobowego, "
    "który służy także celom niezwiązanym z działalnością, nie jest kosztem uzyskania przychodów"
)


def ujmij_nkup_samochodu(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres_id: int,
    data_ujecia: date,
    rodzaj: str,
    kwota: Decimal,
    opis: str,
    naped: str | None = None,
    emisja_co2: int | None = None,
    wartosc_samochodu: Decimal | None = None,
    czesc_objeta_limitem: Decimal | None = None,
) -> int:
    """Nkup z limitu kosztu samochodu osobowego, liczący się z danych wpisanych przez człowieka.

    `leasing` (pkt 49a, także najem i dzierżawa): program nie zna umowy, więc podaje się
    wartość samochodu, jego napęd, emisję CO2 (z tego kategoria z pkt 4) i część opłaty
    objętą limitem (spłatę wartości z harmonogramu, ust. 5c; przy najmie całą opłatę).
    `uzywanie` (pkt 51): sama decyzja, że samochód służy też celom prywatnym, stoi za wywołaniem,
    a program odejmuje 25 %; wartości samochodu nie potrzebuje, bo limit pkt 51 jej nie zna.

    `kwota` to koszt netto w złotych, w tym VAT nieodliczony (ust. 5a); to wołający go podaje.
    Odmowa bez zapisu: brak danych, kwota poza okresem, a także opłata mieszcząca się w limicie,
    bo wtedy nkup wynosi zero."""
    if rodzaj not in RODZAJE_KOSZTU_SAMOCHODU:
        raise NieprawidloweDaneError(
            f"Rodzaj kosztu samochodu „{rodzaj}” nie istnieje. Dozwolone: "
            + ", ".join(RODZAJE_KOSZTU_SAMOCHODU) + ".",
            kod="cit.samochod_rodzaj",
        )
    if kwota <= 0:
        raise NieprawidloweDaneError(
            f"Kwota kosztu samochodu musi być dodatnia, podano {kwota} zł.", kod="cit.samochod_kwota"
        )
    okres = ksiegi_model.okres_po_id(conn, okres_id)
    if not okres.data_od <= data_ujecia <= okres.data_do:
        raise NieprawidloweDaneError(
            f"Data ujecia {data_ujecia.isoformat()} nie leży w okresie obrotowym „{okres.nazwa}”, "
            "więc nkup nie ma tam gdzie wejść.",
            kod="cit.samochod_okres",
        )
    if rodzaj == "uzywanie":
        if any(x is not None for x in (naped, emisja_co2, wartosc_samochodu, czesc_objeta_limitem)):
            raise NieprawidloweDaneError(
                "Przy używaniu samochodu program nie przyjmuje danych leasingu ani napędu: "
                "udział z pkt 51 nie zależy od wartości samochodu.",
                kod="cit.samochod_dane_zbedne",
            )
        koszt = kpir_srodki_trwale.koszt_uzywania_samochodu_mieszany(
            kwota, data_ujecia, rejestr_regul.CIT_SAMOCHOD_UDZIAL_WYLACZONY_51
        )
        podstawa = PODSTAWA_NKUP_UZYWANIE
    else:
        if naped is None or wartosc_samochodu is None or czesc_objeta_limitem is None:
            raise NieprawidloweDaneError(
                "Leasing (pkt 49a) wymaga trzech danych: wartości samochodu, rodzaju napędu i części "
                "opłaty objętej limitem. Program nie zgaduje ich z umowy.",
                kod="cit.leasing_dane_niepelne",
            )
        kategoria = podatki_cit.kategoria_limitu_samochodu(naped, emisja_co2)
        leasing = kpir_srodki_trwale.LeasingSamochodu(
            wartosc_samochodu=wartosc_samochodu,
            kategoria=kategoria,
            czesc_objeta_limitem=czesc_objeta_limitem,
        )
        try:
            koszt = kpir_srodki_trwale.koszt_leasingu_samochodu(
                kwota, leasing, data_ujecia, podatki_cit.KLUCZE_LIMITU_CIT
            )
        except ValueError as blad:
            raise NieprawidloweDaneError(str(blad), kod="cit.leasing_dane") from blad
        podstawa = PODSTAWA_NKUP_LEASING
    nkup = kwota - koszt
    if nkup <= 0:
        raise NieprawidloweDaneError(
            "Opłata mieści się w limicie, więc nkup wynosi zero i nie ma czego ujmować.",
            kod="cit.samochod_bez_nkup",
        )
    return zapisz_roznice(
        conn,
        kontekst=kontekst,
        okres_id=okres_id,
        data_ujecia=data_ujecia,
        rodzaj="nkup",
        kwota=nkup,
        opis=opis,
        podstawa_prawna=podstawa,
    )


def usun_roznice(
    conn: sqlite3.Connection, *, kontekst: Kontekst, roznica_id: int
) -> None:
    """Usuwa wpis ewidencji różnic — wolno, bo to rejestr podatkowy
    pomocniczy, nie księga. Po zamknięciu okresu odmawia schemat."""
    with operacja(conn, kontekst):
        podatki_cit.usun_roznice(conn, roznica_id)


def roznice(
    conn: sqlite3.Connection, *, okres_id: int, do_dnia: date | None = None
) -> list[RoznicaPodatkowa]:
    """Wpisy ewidencji różnic okresu. Czysty odczyt."""
    return podatki_cit.roznice(conn, okres_id=okres_id, do_dnia=do_dnia)


# ---------------------------------------------------------------------
# Wyliczenia
# ---------------------------------------------------------------------


# ---------------------------------------------------------------------
# Stawka 9%: potwierdzenie warunków
# ---------------------------------------------------------------------


def potwierdz_stawke(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres_id: int,
    ust_1a: bool,
    ust_1c: bool,
    zyski_kapitalowe: bool,
    client: httpx.Client | None = None,
) -> PotwierdzenieStawki:
    """Zapisuje odpowiedzi na warunki stawki 9% i kurs NBP z pierwszego dnia
    roboczego roku podatkowego (art. 19 ust. 1 pkt 2 lit. a), i zwraca to, co
    zostało zapisane.

    Kurs bierze się tu, na polecenie człowieka, a nie w czasie liczenia
    zaliczki. Brak kursu (sieć, dzień jeszcze nieogłoszony) odmawia i nic nie
    zapisuje, więc stawka nie opiera się na kursie, którego nie ma."""
    okres = ksiegi_model.okres_po_id(conn, okres_id)
    dzien = podatki_cit.pierwszy_dzien_roboczy(okres.data_od)
    # Sieć przed zapisem: transakcja nie trzyma blokady bazy przez czas odpowiedzi NBP.
    wynik = nbp.kurs_dnia("EUR", dzien, client=client)
    if wynik.blad is not None or wynik.kurs is None:
        raise PodatkiError(
            wynik.blad or "NBP nie podał kursu.",
            kod="podatki.cit_brak_kursu_nbp",
        )
    assert wynik.tabela is not None
    assert wynik.data_publikacji is not None
    with operacja(conn, kontekst):
        podatki_cit.zapisz_potwierdzenie_stawki(
            conn,
            okres=okres,
            ust_1a=ust_1a,
            ust_1c=ust_1c,
            zyski_kapitalowe=zyski_kapitalowe,
            dzien_kursu=dzien,
            kurs=wynik.kurs,
            tabela=wynik.tabela,
            data_publikacji=wynik.data_publikacji,
        )
    potwierdzenie = podatki_cit.potwierdzenie_stawki(conn, okres)
    assert potwierdzenie is not None
    return potwierdzenie


def potwierdzenie_stawki(
    conn: sqlite3.Connection, *, okres_id: int
) -> PotwierdzenieStawki | None:
    """Ostatnie potwierdzenie warunków stawki tego okresu albo `None`. Czysty odczyt."""
    okres = ksiegi_model.okres_po_id(conn, okres_id)
    return podatki_cit.potwierdzenie_stawki(conn, okres)


def dochod_podatkowy(
    conn: sqlite3.Connection, *, okres_id: int, na_dzien: date | None = None
) -> DochodPodatkowy:
    """Rachunek „wynik rachunkowy → dochód podatkowy" narastająco.

    `sprawdz` NIE jest tu wołane — tak samo jak przy
    `uslugi.ksiegi.obroty_i_salda` i `uslugi.ksiegi.sprawozdanie`.
    Wołający dostaje wynik razem z metodą i decyduje, czy niezgodność ma
    zatrzymać jego pracę, czy zostać pokazana jako to, czym jest."""
    okres = ksiegi_model.okres_po_id(conn, okres_id)
    return podatki_cit.dochod_podatkowy(conn, okres=okres, na_dzien=na_dzien)


def zaliczka(conn: sqlite3.Connection, *, okres_id: int, miesiac: str) -> Zaliczka:
    """Zaliczka CIT narastająco do wskazanego miesiąca włącznie."""
    okres = ksiegi_model.okres_po_id(conn, okres_id)
    return podatki_cit.zaliczka(conn, okres=okres, miesiac=miesiac)


def miesiace_zaliczek(conn: sqlite3.Connection, *, okres_id: int) -> tuple[str, ...]:
    """Miesiące, za które okres płaci zaliczkę — wedle częstotliwości z
    kartoteki podatkowej. Odmawia, gdy kartoteki nie ma: kalendarz
    zaliczek zbudowany bez niej byłby zgadywaniem, czy spółka rozlicza
    się miesięcznie, czy kwartalnie."""
    okres = ksiegi_model.okres_po_id(conn, okres_id)
    karta = podatki_cit.profil(conn, okres.data_do)
    return podatki_cit.miesiace_zaliczek(okres, karta.czestotliwosc_zaliczek)


def ewidencja_roczna(conn: sqlite3.Connection, *, okres_id: int) -> EwidencjaRoczna:
    """Zestawienie danych do CIT-8 za cały okres obrotowy."""
    okres = ksiegi_model.okres_po_id(conn, okres_id)
    return podatki_cit.ewidencja_roczna(conn, okres=okres)


def wiersze_ewidencji(
    ewidencja: EwidencjaRoczna,
) -> tuple[tuple[str, str, str], ...]:
    """Zestawienie jako gotowe wiersze — dla CLI, okna i CSV. Czysta
    zamiana reprezentacji, wystawiona tu, żeby klient toru CIT miał
    jedną bramę zamiast dwóch (`uslugi.cit` do liczb, `podatki.cit` do
    ich renderowania)."""
    return podatki_cit.wiersze_ewidencji(ewidencja)


def okres_po_id(conn: sqlite3.Connection, okres_id: int) -> OkresObrotowy:
    """Okres obrotowy po identyfikatorze. Czysty odczyt, wystawiony tu,
    żeby CLI toru CIT nie musiał importować `ksiegi.model` wprost."""
    return ksiegi_model.okres_po_id(conn, okres_id)


# ---------------------------------------------------------------------
# Wydruk
# ---------------------------------------------------------------------


def eksportuj_ewidencje_roczna(
    cfg: Konfiguracja, ewidencja: EwidencjaRoczna
) -> Path:
    """Wydruk zestawienia do `20_BIEZACE/{rok}/cit/`.

    `20_BIEZACE/`, a nie `dane/eksport/`, i to jest to samo
    rozstrzygnięcie, co przy sprawozdaniu finansowym
    (`uslugi.ksiegi.eksportuj_sprawozdanie`): `dane/eksport/` trzyma
    zrzuty robocze, którymi sprawdza się stan ksiąg, a `20_BIEZACE/` —
    dokumenty roku, obok JPK i deklaracji. Zestawienie, z którego
    wypełnia się CIT-8, należy do tej drugiej rodziny.

    Rok bierze się z OSTATNIEGO DNIA okresu, nie z jego nazwy: nazwa
    jest etykietą dla człowieka („14.07.2026–31.12.2027”) i nie musi
    być rokiem.

    Nazwa pliku niesie obie granice okresu, bo ten sam rok podatkowy o
    innych granicach jest innym dokumentem, a plik, który go nadpisuje,
    kasuje dowód, w jakim kształcie zestawienie faktycznie powstało."""
    katalog = cfg.sciezka("biezace") / str(ewidencja.okres.data_do.year) / "cit"
    nazwa = (
        f"cit-ewidencja-{ewidencja.okres.data_od.isoformat()}_"
        f"{ewidencja.okres.data_do.isoformat()}.csv"
    )
    sciezka = katalog / nazwa
    sciezka.parent.mkdir(parents=True, exist_ok=True)
    with sciezka.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(podatki_cit.POLA_EWIDENCJI)
        for wiersz in podatki_cit.wiersze_ewidencji(ewidencja):
            writer.writerow(wiersz)
    return sciezka
