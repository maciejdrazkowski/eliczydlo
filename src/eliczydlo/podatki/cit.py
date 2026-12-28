"""Podatek dochodowy od osób prawnych: dochód podatkowy, zaliczki,
dane do CIT-8.

Zakres:

    `podatki/cit.py` — dochód podatkowy z wyniku bilansowego przez
    ewidencję różnic; zaliczki; ewidencja faktycznych wpłat
    (rozszerzenie `podatki/wplaty.py` o rodzaj „zaliczka CIT" —
    pusty rejestr znaczy „nie zapłacono"); stawki jako nowe klucze
    `podatki/rejestr_regul.py`. Rozszerzenie `CHECK` na
    `forma_opodatkowania` (migracja 0026) albo osobna kartoteka
    podatkowa spółki — do rozstrzygnięcia w paczce, nie tutaj.

Za decyzją ratyfikowaną: **CIT klasyczny, stawka 9% dla małego
podatnika; estońskiego (ryczałtu od dochodów spółek) nie budujemy.**

## Jak liczy się dochód podatkowy

Nie osobnym rachunkiem prowadzonym obok ksiąg. Wynikiem RACHUNKOWYM,
skorygowanym o pozycje, które księgi ujmują inaczej niż ustawa
podatkowa:

    dochód podatkowy = wynik rachunkowy
                     + korekty zwiększające   (NKUP, przychody
                       podatkowe spoza ksiąg, nadwyżka amortyzacji
                       bilansowej nad podatkową)
                     − korekty zmniejszające  (przychody niepodatkowe,
                       koszty podatkowe spoza ksiąg, nadwyżka
                       amortyzacji podatkowej nad bilansową)

Ta równość jest KOTWICĄ tego modułu, ale pilnuje jej TEST, nie kod. Wewnątrz
modułu jest ona tożsamością z konstrukcji — `dochod` liczy się przez
dodanie sumy korekt do wyniku — więc metoda jej sprawdzająca
przechodziłaby zawsze i wyglądałaby jak kontrola. Dowód musi przyjść
spoza kodu, który równość realizuje, i przychodzi:
`tests/test_podatki_cit.py` wpisuje spodziewaną różnicę LICZBĄ
policzoną ręcznie ze scenariusza. `DochodPodatkowy.sprawdz` pilnuje
czego innego — spójności samej listy korekt; co dokładnie, mówi jej
własny docstring.

## Dlaczego korekty są WPISAMI, a nie regułą w kodzie

„Koszty niestanowiące kosztów uzyskania przychodu" nie są zbiorem,
który da się wyliczyć z planu kont. Ta sama reprezentacja
(poczęstunek, kara umowna, odsetki budżetowe) bywa kosztem podatkowym
albo nie bywa — zależnie od okoliczności zdarzenia, o których księga
nie wie. Program rozpoznający je po numerze konta myliłby się cicho i
zawsze w jedną stronę: zaniżałby podatek. Dlatego każda korekta jest
WIERSZEM `roznica_podatkowa` (migracja 0037) z opisem i podstawą
prawną, wpisanym przez człowieka.

JEDEN WYJĄTEK jest wyliczany, nie wpisywany: różnica amortyzacyjna.
Wynika w całości z kartoteki środka trwałego (dwie stawki, wartość
początkowa, data przyjęcia) i liczy ją
`ksiegi.amortyzacja.RataAmortyzacji.roznica`. Zapisana jako wiersz
byłaby drugim źródłem prawdy, rozjeżdżającym się przy pierwszej
zmianie stawki bilansowej — a zmiana stawki bilansowej jest dozwolona.
Ten sam argument stoi przy planie amortyzacji, który też jest liczony,
a nie przechowywany.

## Czego ten moduł NIE robi

* **Nie księguje.** Podatek dochodowy jako koszt (Wn 870 / Ma 223) jest
  dekretem i należy do `ksiegi`, nie tutaj — `podatki` jest w tym repo
  czystym konsumentem (docstring `podatki/obliczenia.py`). Ten moduł
  czyta księgi i pisze wyłącznie do własnych dwóch tabel podatkowych.
* **Nie generuje deklaracji CIT-8.** Macierz go nie zamawia i nie ma
  czym go zweryfikować — powstaje ZESTAWIENIE danych, drukowane do
  `20_BIEZACE/`, z którego deklarację wypełnia człowiek.
* **Odliczenie straty z lat ubiegłych prowadzi tabela strat CIT** (`cit cit8 strata`),
  a nie zestawienie. Strat sprzed pierwszego roku programu nie ma skąd wziąć, więc
  wpisuje je człowiek; program nie zgaduje ich zerem po cichu: `EwidencjaRoczna` wypisuje
  stratę roku osobnym wierszem.
* **Nie sprawdza statusu małego podatnika.** Limit art. 4a pkt 10 dotyczy
  przychodu roku poprzedniego, którego program nie zna. Status wpisuje
  człowiek do `profil_cit` razem z podstawą, z której go ma. Stawkę 9%
  program przyznaje dopiero po potwierdzeniu warunków (art. 19 ust. 1a–1c,
  zyski kapitałowe) i tylko w zaliczkach oraz w roku, w których przychód
  mieści się w limicie roku, sprawdzanym przez program (patrz
  `stawka_cit`).
* **Nie wie o formach prawnych.** Odmowa dla jednoosobowej działalności
  mieszka w warstwie usług (`uslugi.cit.wymagaj_cit`), decyzja.
"""

from __future__ import annotations

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
import calendar
import json
import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal, TypeVar

from eliczydlo.core import db, dziennik as core_dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.transakcja import transakcja
from eliczydlo.ksiegi import amortyzacja as ksiegi_amortyzacja
from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.ksiegi import zamkniecie as ksiegi_zamkniecie
from eliczydlo.kpir import kst as kpir_kst
from eliczydlo.kpir import srodki_trwale as kpir_srodki_trwale
from eliczydlo.ksiegi.model import OkresObrotowy, na_grosze, z_groszy
from eliczydlo.kursy.nbp import przelicz_euro
from eliczydlo.podatki import cit8_odpowiedzi, cit_straty, rejestr_regul, wplaty
from eliczydlo.zlozenia import model as zlozenia_model
from eliczydlo.terminarz.swieta import swieta_ustawowe

_ZLOTY = Decimal("1")
_KONIEC_SWIATA = "9999-12-31"

StatusPodatnika = Literal["maly", "rozpoczynajacy", "pozostaly", "ryczalt"]
CzestotliwoscZaliczek = Literal["miesieczna", "kwartalna"]
#: Odpowiedź spółki na pytanie z art. 38ae ust. 4 pkt 1. Brak odpowiedzi to `None` w kartotece.
DzialalnoscArt38ae = Literal["tak", "nie"]
Kierunek = Literal["zwieksza", "zmniejsza"]
RodzajRoznicy = Literal[
    "nkup",
    "przychod_niepodatkowy",
    "koszt_podatkowy_spoza_ksiag",
    "przychod_podatkowy_spoza_ksiag",
]

#: Zbiory dopuszczalnych wartości — te same, co `CHECK` w migracji 0037.
#: Wypisane także tutaj, bo CLI potrzebuje ich jako `choices`, a odczyt
#: jako zawężenia napisu z bazy do typu (wzorzec `ksiegi.polityka`).
STATUSY_PODATNIKA: tuple[StatusPodatnika, ...] = (
    "maly",
    "rozpoczynajacy",
    "pozostaly",
    "ryczalt",
)
CZESTOTLIWOSCI_ZALICZEK: tuple[CzestotliwoscZaliczek, ...] = (
    "miesieczna",
    "kwartalna",
)

DZIALALNOSCI_ART38AE: tuple[DzialalnoscArt38ae, ...] = ("tak", "nie")

#: Rodzaj korekty amortyzacyjnej. NIE MA GO w `CHECK` migracji 0037 i to
#: jest celowe: ten rodzaj nigdy nie powstaje jako wiersz ewidencji, bo
#: jest wyliczany z kartoteki środka trwałego. Nazwa stoi tu, bo
#: zestawienie i wydruk muszą go jakoś nazwać.
RODZAJ_AMORTYZACJA = "amortyzacja"

#: Rodzaje napędu samochodu osobowego, zgodne z `CHECK` migracji 0191.
NAPEDY_SAMOCHODU: tuple[str, ...] = ("spalinowy", "elektryczny", "wodorowy")
#: Granica emisji CO2 silnika spalinowego z art. 16 ust. 1 pkt 4 lit. b i c (g/km).
PROG_EMISJI_CO2_G_KM = 50
#: Klucze limitu CIT według kategorii z art. 16 ust. 1 pkt 4 lit. a–c. Ta sama kategoria
#: zasila pkt 49a (leasing, najem), bo ust. 5e i pkt 49a odsyłają do tych samych limitów.
KLUCZE_LIMITU_CIT: dict[str, str] = {
    "a": rejestr_regul.CIT_SAMOCHOD_LIMIT_KAT_A,
    "b": rejestr_regul.CIT_SAMOCHOD_LIMIT_KAT_B,
    "c": rejestr_regul.CIT_SAMOCHOD_LIMIT_KAT_C,
}


def kategoria_limitu_samochodu(naped: str | None, emisja_co2: int | None) -> str:
    """Kategoria z art. 16 ust. 1 pkt 4 CIT dla samochodu osobowego: `a`, `b` albo `c`.

    Elektryczny i wodorowy to zawsze lit. a. Spalinowy wymaga emisji CO2 silnika: bez niej
    nie wiadomo, czy limit to 150 000, czy 100 000 zł, więc program odmawia zamiast przyjąć
    kategorię domyślną."""
    if naped not in NAPEDY_SAMOCHODU:
        raise NieprawidloweDaneError(
            "Samochód nie ma wpisanego rodzaju napędu (spalinowy, elektryczny albo wodorowy). "
            "Limit odpisu z art. 16 ust. 1 pkt 4 ustawy o CIT zależy od napędu, więc program "
            "nie policzy odpisu, dopóki go nie wpiszesz poleceniem `ksiegi amortyzacja samochod`.",
            kod="cit.samochod_bez_napedu",
        )
    if naped in ("elektryczny", "wodorowy"):
        return "a"
    if emisja_co2 is None:
        raise NieprawidloweDaneError(
            "Samochód spalinowy nie ma wpisanej emisji CO2. Limit odpisu z art. 16 ust. 1 pkt 4 "
            "lit. b albo c ustawy o CIT zależy od tej emisji (poniżej albo od 50 g/km), a program "
            "nie zgaduje jej z dokumentu. Wpisz ją poleceniem `ksiegi amortyzacja samochod`.",
            kod="cit.samochod_bez_emisji",
        )
    if emisja_co2 < PROG_EMISJI_CO2_G_KM:
        return "b"
    return "c"


def _klucz_limitu_kategorii(kategoria: str, data_przyjecia: date) -> str:
    """Lit. c wprowadzona do ewidencji przed 1.01.2026 ma dotychczasowe 150 000 zł (art. 30 ustawy
    z 2.12.2021), więc o kluczu decyduje data wprowadzenia, a nie miesiąc odpisu."""
    if kategoria == "c" and data_przyjecia < rejestr_regul.NOWE_LIMITY_SAMOCHODU_OD:
        return rejestr_regul.CIT_SAMOCHOD_LIMIT_KAT_C_PRZED_2026
    return KLUCZE_LIMITU_CIT[kategoria]


def klucz_limitu_samochodu(naped: str | None, emisja_co2: int | None, data_przyjecia: date) -> str:
    """Klucz rejestru reguł limitu CIT dla samochodu osobowego (patrz `kategoria_limitu_samochodu`)."""
    return _klucz_limitu_kategorii(kategoria_limitu_samochodu(naped, emisja_co2), data_przyjecia)


def najnizszy_limit_samochodu(data_przyjecia: date, na_dzien: date) -> Decimal | None:
    """Najniższy limit samochodu osobowego (lit. c) obowiązujący na dzień, albo `None`, gdy reguły na ten dzień
    w programie nie ma (reguły limitu są od 1.01.2026; program nie zgaduje limitu sprzed tej daty). Od tego limitu
    zależy, czy składnik KŚT 745 bez odpowiedzi o samochód osobowy wymaga odpowiedzi: poniżej niego każda odpowiedź
    daje pełny koszt."""
    klucz = _klucz_limitu_kategorii("c", data_przyjecia)
    if not rejestr_regul.obowiazuje_klucz(klucz, na_dzien):
        return None
    return rejestr_regul.wartosc(klucz, na_dzien)


@dataclass(frozen=True)
class OpisRodzaju:
    """Kierunek i nazwa jednego rodzaju korekty.

    Kierunek jest własnością RODZAJU, nie wiersza, i dlatego nie ma go w
    kolumnie: koszt niestanowiący kosztu uzyskania przychodu zwiększa
    dochód podatkowy ZAWSZE, a nie czasem. Kolumna `kierunek` obok
    `rodzaj` dałaby się wypełnić sprzecznie z rodzajem — uzasadnienie
    pełne w nagłówku sekcji (B) migracji 0037."""

    kierunek: Kierunek
    nazwa: str


RODZAJE_ROZNIC: dict[RodzajRoznicy, OpisRodzaju] = {
    "nkup": OpisRodzaju(
        kierunek="zwieksza",
        nazwa="koszt niestanowiący kosztu uzyskania przychodu",
    ),
    "przychod_niepodatkowy": OpisRodzaju(
        kierunek="zmniejsza",
        nazwa="przychód ujęty w księgach, niebędący przychodem podatkowym",
    ),
    "koszt_podatkowy_spoza_ksiag": OpisRodzaju(
        kierunek="zmniejsza",
        nazwa="koszt uzyskania przychodu nieujęty w księgach tego okresu",
    ),
    "przychod_podatkowy_spoza_ksiag": OpisRodzaju(
        kierunek="zwieksza",
        nazwa="przychód podatkowy nieujęty w księgach tego okresu",
    ),
}


_T = TypeVar("_T", bound=str)


def _dozwolona(wartosc: str, dozwolone: tuple[_T, ...], kolumna: str) -> _T:
    """Zawęża napis z bazy do typu, odmawiając na wartości spoza zbioru.

    Wzorzec `ksiegi.polityka._dozwolona`: pilnuje ROZJAZDU między
    `CHECK` migracji 0037 a tym plikiem, a nie samej treści wiersza —
    tej pilnuje schemat."""
    for kandydat in dozwolone:
        if wartosc == kandydat:
            return kandydat
    raise ValueError(
        f"Kolumna `{kolumna}` ma wartość {wartosc!r}, spoza zbioru {dozwolone}. "
        "Schemat na to nie pozwala, więc albo wiersz powstał z pominięciem "
        "więzów, albo zbiór dopuszczalnych wartości rozjechał się między "
        "migracją a kodem."
    )


# ---------------------------------------------------------------------
# Kartoteka podatkowa spółki
# ---------------------------------------------------------------------


@dataclass(frozen=True)
class ProfilCit:
    """Jeden wiersz kartoteki podatkowej spółki — z datą obowiązywania.

    `obowiazuje_do is None` znaczy „obowiązuje nadal", nie „okres się
    nie zaczął". Ta sama pułapka, co przy `profil_podatkowy` (migracja
    0026) i `polityka_rachunkowosci` (0036)."""

    id: int
    obowiazuje_od: date
    obowiazuje_do: date | None
    status_podatnika: StatusPodatnika
    czestotliwosc_zaliczek: CzestotliwoscZaliczek
    podstawa: str
    #: Działalność z art. 38ae ust. 4 pkt 1 (`None`: nie odpowiedziano). Czyta ją tylko
    #: `_ocena_art38ae`, i to dopiero przy przekroczonym progu przychodu roku poprzedniego.
    dzialalnosc_38ae: DzialalnoscArt38ae | None = None

    @property
    def klucz_stawki(self) -> str:
        """Klucz rejestru reguł, którym liczy się podatek tej spółki.

        Dwa tytuły do stawki obniżonej („mały podatnik" i „podatnik
        rozpoczynający działalność") prowadzą do TEGO SAMEGO klucza, i
        to nie jest uproszczenie: ustawa daje im tę samą stawkę.
        Rozróżnienie zostaje w `status_podatnika`, bo kontrola pyta o
        PODSTAWĘ stosowania 9%, nie o samą stawkę."""
        if self.status_podatnika == "pozostaly":
            return rejestr_regul.CIT_STAWKA_PODSTAWOWA
        return rejestr_regul.CIT_STAWKA_OBNIZONA

    def status_potwierdzony_w(self, okres: OkresObrotowy | None) -> bool:
        """Czy status z tej kartoteki wystarcza do stawki w `okres`, czyli w roku podatkowym.

        Mały podatnik i rozpoczynający płacą 9% tylko przy warunkach, które człowiek potwierdza na
        rok podatkowy: program nie wie, czy spółka dalej mieści się w progu przychodu z art. 4a pkt 10
        ustawy o CIT. Rok podatkowy to okres obrotowy z ksiąg, nie rok kalendarzowy: okres od 1 września
        2026 do 31 grudnia 2027 ma jedną potwierdzoną kartotekę na cały swój rok. Status potwierdza
        kartoteka, która zaczyna się w tym okresie. Kartoteka z okresu poprzedniego nie wystarcza.
        `None` (brak roku podatkowego) nie potwierdza statusu obniżonego. Pozostały i ryczałt nie zależą od roku."""
        if okres is None:
            return self.status_podatnika not in NAZWY_STATUSU_OBNIZONEJ_STAWKI
        return self.status_potwierdzony_w_roku(okres.data_od, okres.data_do)

    def status_potwierdzony_w_roku(self, rok_od: date, rok_do: date) -> bool:
        """Ta sama reguła co w `status_potwierdzony_w`, dla roku podatkowego podanego datami `rok_od`..`rok_do`.
        Używa jej kontrola, gdy rok jest przewidywany (`rok_podatkowy_dla_dnia`), a nie okresem z ksiąg."""
        if self.status_podatnika not in NAZWY_STATUSU_OBNIZONEJ_STAWKI:
            return True
        return rok_od <= self.obowiazuje_od <= rok_do


#: Nazwy statusów z obniżoną stawką do komunikatów (klucze to `STATUSY_PODATNIKA`).
NAZWY_STATUSU_OBNIZONEJ_STAWKI: dict[str, str] = {
    "maly": "mały podatnik",
    "rozpoczynajacy": "podatnik rozpoczynający działalność",
}


def _profil_z_wiersza(w: sqlite3.Row) -> ProfilCit:
    do = w["obowiazuje_do"]
    return ProfilCit(
        id=int(w["id"]),
        obowiazuje_od=date.fromisoformat(str(w["obowiazuje_od"])),
        obowiazuje_do=None if do is None else date.fromisoformat(str(do)),
        status_podatnika=_dozwolona(
            str(w["status_podatnika"]), STATUSY_PODATNIKA, "status_podatnika"
        ),
        czestotliwosc_zaliczek=_dozwolona(
            str(w["czestotliwosc_zaliczek"]),
            CZESTOTLIWOSCI_ZALICZEK,
            "czestotliwosc_zaliczek",
        ),
        podstawa=str(w["podstawa"]),
        dzialalnosc_38ae=(
            None
            if w["dzialalnosc_38ae"] is None
            else _dozwolona(
                str(w["dzialalnosc_38ae"]), DZIALALNOSCI_ART38AE, "dzialalnosc_38ae"
            )
        ),
    )


def profil_lub_brak(conn: sqlite3.Connection, na_dzien: date) -> ProfilCit | None:
    """Kartoteka obowiązująca danego dnia albo `None`.

    `None` jest odpowiedzią PRAWDZIWĄ, więc zwracana jest wprost —
    odmowa należy do `profil`, bo tylko wołający wie, czy brak
    kartoteki jest w jego sytuacji błędem."""
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        """
        SELECT * FROM profil_cit
         WHERE obowiazuje_od <= ?
           AND COALESCE(obowiazuje_do, ?) >= ?
        """,
        (na_dzien.isoformat(), _KONIEC_SWIATA, na_dzien.isoformat()),
    ).fetchone()
    return None if wiersz is None else _profil_z_wiersza(wiersz)


def profil(conn: sqlite3.Connection, na_dzien: date) -> ProfilCit:
    """Kartoteka obowiązująca danego dnia — albo odmowa."""
    wynik = profil_lub_brak(conn, na_dzien)
    if wynik is None:
        raise PodatkiError(
            f"Na dzień {na_dzien.isoformat()} nie ma kartoteki podatkowej "
            "spółki, więc nie wiadomo, czy podatek liczy się stawką "
            f"{rejestr_regul.procent_tekst(rejestr_regul.CIT_STAWKA_OBNIZONA, na_dzien)}% czy "
            f"{rejestr_regul.procent_tekst(rejestr_regul.CIT_STAWKA_PODSTAWOWA, na_dzien)}%. Program nie wybiera stawki za spółkę: status małego "
            "podatnika zależy od przychodu roku poprzedniego, którego ta "
            "baza nie zna. Zapisz kartotekę poleceniem `cit profil ustal`.", kod="podatki.profil_cit_nieustalony"
        )
    return wynik


def historia_profili(conn: sqlite3.Connection) -> list[ProfilCit]:
    """Wszystkie kartoteki, od najstarszej. Historia jest treścią: rok
    zamknięty ma być czytelny stawką, która wtedy obowiązywała."""
    conn.row_factory = sqlite3.Row
    return [
        _profil_z_wiersza(w)
        for w in conn.execute("SELECT * FROM profil_cit ORDER BY obowiazuje_od")
    ]


def ustal_profil(
    conn: sqlite3.Connection,
    *,
    obowiazuje_od: date,
    status_podatnika: StatusPodatnika,
    czestotliwosc_zaliczek: CzestotliwoscZaliczek,
    podstawa: str,
) -> int:
    """Zapisuje kartotekę podatkową obowiązującą od wskazanego dnia.

    Poprzednia, jeżeli otwarta, zostaje DOMKNIĘTA dniem poprzedzającym —
    nie nadpisana. Na tej różnicy stoi cała tabela: spółka, która w
    trzecim roku przestała być małym podatnikiem, ma mieć rok drugi
    nadal policzony dziewięcioma procentami, a nadpisanie wiersza
    odebrałoby mu to bez śladu."""
    if not podstawa.strip():
        raise NieprawidloweDaneError(
            "Kartoteka podatkowa wymaga podstawy: skąd wiadomo, że spółka ma "
            "taki status. Wpis bez podstawy jest cudzą pamięcią, nie "
            "ustaleniem — a to jest pierwsza rzecz, o którą pyta kontrola "
            f"przy stawce {rejestr_regul.procent_tekst(rejestr_regul.CIT_STAWKA_OBNIZONA, obowiazuje_od)}%.", kod="podatki.cit_roznica"
        )
    if status_podatnika == "pozostaly" and czestotliwosc_zaliczek == "kwartalna":
        raise NieprawidloweDaneError(
            "Zaliczki kwartalne przysługują tylko rozpoczynającym działalność w pierwszym roku i małym "
            "podatnikom (art. 25 ust. 1b ustawy o CIT). Pozostały podatnik płaci miesięcznie: ustal kartotekę "
            "z częstotliwością „miesięczna”.",
            kod="podatki.cit_kwartalna_pozostaly",
        )
    with transakcja(conn):
        conn.row_factory = sqlite3.Row
        otwarty = conn.execute(
            "SELECT id, obowiazuje_od FROM profil_cit WHERE obowiazuje_do IS NULL"
        ).fetchone()
        if otwarty is not None:
            poprzedni_od = date.fromisoformat(str(otwarty["obowiazuje_od"]))
            if poprzedni_od >= obowiazuje_od:
                raise NieprawidloweDaneError(
                    f"Otwarta kartoteka podatkowa obowiązuje od "
                    f"{poprzedni_od.isoformat()}, czyli nie wcześniej niż nowa "
                    f"({obowiazuje_od.isoformat()}). Nowa zaczyna się PO "
                    "poprzedniej — inaczej nie dałoby się rozstrzygnąć, która "
                    "obowiązuje w dniach wspólnych.", kod="podatki.cit_roznica"
                )
            koniec = date.fromordinal(obowiazuje_od.toordinal() - 1)
            conn.execute(
                "UPDATE profil_cit SET obowiazuje_do = ? WHERE id = ?",
                (koniec.isoformat(), int(otwarty["id"])),
            )
        cur = conn.execute(
            """
            INSERT INTO profil_cit (
                obowiazuje_od, obowiazuje_do, status_podatnika,
                czestotliwosc_zaliczek, podstawa
            ) VALUES (?, NULL, ?, ?, ?)
            """,
            (
                obowiazuje_od.isoformat(),
                status_podatnika,
                czestotliwosc_zaliczek,
                podstawa.strip(),
            ),
        )
        profil_id = db.wymagany_lastrowid(cur)
        core_dziennik.zapisz(
            conn,
            operacja="ustalenie_profilu_cit",
            encja="profil_cit",
            encja_id=profil_id,
            dane_po={
                "obowiazuje_od": obowiazuje_od.isoformat(),
                "status_podatnika": status_podatnika,
                "czestotliwosc_zaliczek": czestotliwosc_zaliczek,
                "podstawa": podstawa.strip(),
            },
        )
    return profil_id


def otwarta_kartoteka(conn: sqlite3.Connection) -> ProfilCit | None:
    """Kartoteka otwarta (`obowiazuje_do IS NULL`), którą usuwa `usun_ostatni_profil`, albo `None`. Nie zależy
    od dnia: kartoteka wpisana z datą w przyszłości też jest otwarta i też się usuwa. Czysty odczyt."""
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute("SELECT * FROM profil_cit WHERE obowiazuje_do IS NULL").fetchone()
    return None if wiersz is None else _profil_z_wiersza(wiersz)


def usun_ostatni_profil(conn: sqlite3.Connection) -> None:
    """Usuwa otwartą kartotekę CIT (`obowiazuje_do IS NULL`), bo została wpisana błędnie, i otwiera poprzednią,
    jeśli była. Odmawia, gdy nie ma kartoteki, gdy jej rok należy do zamkniętego okresu obrotowego, albo gdy
    zapisano ZAW-RD z tym samym początkiem (wybór ryczałtu jest związany z zawiadomieniem).

    Kolejność ma znaczenie: najpierw DELETE, potem UPDATE poprzedniej kartoteki. Trigger nakładania działa
    też przy UPDATE, więc gdyby poprzednia była otwarta jednocześnie z usuwaną, wpis by nie przeszedł."""
    with transakcja(conn):
        conn.row_factory = sqlite3.Row
        otwarty = conn.execute("SELECT * FROM profil_cit WHERE obowiazuje_do IS NULL").fetchone()
        if otwarty is None:
            raise PodatkiError("Nie ma kartoteki CIT do usunięcia.", kod="podatki.cit_profil_brak")
        od = date.fromisoformat(str(otwarty["obowiazuje_od"]))
        if conn.execute(
            "SELECT 1 FROM okres_obrotowy WHERE status = 'zamkniety' AND data_do >= ?", (od.isoformat(),)
        ).fetchone() is not None:
            raise PodatkiError(
                f"Kartoteka od {od.isoformat()} należy do zamkniętego okresu obrotowego, więc jej nie usuwam.",
                kod="podatki.cit_profil_okres_zamkniety",
            )
        if conn.execute(
            "SELECT 1 FROM estonski_zawiadomienie WHERE okres_od = ?", (od.isoformat(),)
        ).fetchone() is not None:
            raise PodatkiError(
                f"Wybór ryczałtu od {od.isoformat()} jest związany z zapisanym ZAW-RD, więc kartoteki nie usuwam. "
                "Program nie cofa zawiadomienia ZAW-RD, więc kartoteka z tym zawiadomieniem zostaje.",
                kod="podatki.cit_profil_zaw_rd",
            )
        # Rok, za który złożono CIT-8, ma już zeznanie: kartoteka obejmująca jego okres nie znika (zmieniłoby to stawkę).
        for okres in conn.execute(
            "SELECT data_od FROM okres_obrotowy WHERE data_do >= ?", (od.isoformat(),)
        ).fetchall():
            rok = int(str(okres["data_od"])[:4])
            if zlozenia_model.zlozono_warunkiem(conn, zlozenia_model.WARUNEK_CIT8, str(rok)):
                raise PodatkiError(
                    f"Za {rok} rok złożono CIT-8, a kartoteka od {od.isoformat()} obejmuje ten okres. Usunięcie "
                    "zmieniłoby stawkę roku, który ma już zeznanie. Program tego nie robi; korektę CIT-8 składa się "
                    "poza programem.",
                    kod="podatki.cit_profil_cit8",
                )
        profil_id = int(otwarty["id"])
        conn.execute("DELETE FROM profil_cit WHERE id = ?", (profil_id,))
        poprzedni_koniec = date.fromordinal(od.toordinal() - 1).isoformat()
        poprzedni = conn.execute(
            "SELECT id FROM profil_cit WHERE obowiazuje_do = ?", (poprzedni_koniec,)
        ).fetchone()
        if poprzedni is not None:
            conn.execute("UPDATE profil_cit SET obowiazuje_do = NULL WHERE id = ?", (int(poprzedni["id"]),))
        core_dziennik.zapisz(
            conn,
            operacja="usuniecie_profilu_cit",
            encja="profil_cit",
            encja_id=profil_id,
            dane_przed={
                "obowiazuje_od": od.isoformat(),
                "status_podatnika": otwarty["status_podatnika"],
                "czestotliwosc_zaliczek": otwarty["czestotliwosc_zaliczek"],
                "podstawa": otwarty["podstawa"],
            },
        )


# ---------------------------------------------------------------------
# Ewidencja różnic
# ---------------------------------------------------------------------


@dataclass(frozen=True)
class RoznicaPodatkowa:
    """Jeden wpis ewidencji różnic."""

    id: int
    okres_id: int
    data_ujecia: date
    rodzaj: RodzajRoznicy
    kwota: Decimal
    opis: str
    podstawa_prawna: str
    dekret_id: int | None
    #: Przychód niepodatkowy: `CHARAKTERY_PRZYCHODU`. Wiersze sprzed rozróżnienia: None.
    charakter: str | None = None
    #: Koszt spoza ksiąg ujęty w księgach lat ubiegłych: rok ujęcia (K_6). None = nieujęty (K_8).
    rok_ujecia_w_ksiegach: int | None = None
    #: Wiersz sprzed migracji 0336 z pytaniem bez odpowiedzi (migracja 0484). Odpowiedź o charakter albo rok
    #: wypełnia kolumnę, a znacznik zostaje. Odpowiedź „nieujęty w księgach” zdejmuje znacznik i zostawia rok NULL,
    #: czyli koszt K_8. Wiersz bez znacznika nie ma pytania: nowy wpis kosztu bez roku to świadomy K_8.
    wymaga_odpowiedzi: bool = False

    @property
    def kierunek(self) -> Kierunek:
        return RODZAJE_ROZNIC[self.rodzaj].kierunek

    @property
    def brak_odpowiedzi(self) -> bool:
        """Czy wiersz czeka na charakter (przychód niepodatkowy) albo rok ujęcia (koszt spoza ksiąg)."""
        if not self.wymaga_odpowiedzi:
            return False
        if self.rodzaj == "przychod_niepodatkowy":
            return self.charakter is None
        return self.rodzaj == "koszt_podatkowy_spoza_ksiag" and self.rok_ujecia_w_ksiegach is None

    @property
    def czego_brakuje(self) -> str:
        """Jaka odpowiedź czeka na wpis: „charakter” albo „rok”. Pusty napis, gdy nic nie czeka."""
        if not self.brak_odpowiedzi:
            return ""
        return "charakter" if self.rodzaj == "przychod_niepodatkowy" else "rok"


def _roznica_z_wiersza(w: sqlite3.Row) -> RoznicaPodatkowa:
    return RoznicaPodatkowa(
        id=int(w["id"]),
        okres_id=int(w["okres_id"]),
        data_ujecia=date.fromisoformat(str(w["data_ujecia"])),
        rodzaj=_dozwolona(
            str(w["rodzaj"]), tuple(RODZAJE_ROZNIC), "rodzaj"
        ),
        kwota=z_groszy(int(w["kwota_grosze"])),
        opis=str(w["opis"]),
        podstawa_prawna=str(w["podstawa_prawna"]),
        dekret_id=None if w["dekret_id"] is None else int(w["dekret_id"]),
        charakter=None if w["charakter"] is None else str(w["charakter"]),
        rok_ujecia_w_ksiegach=(
            None if w["rok_ujecia_w_ksiegach"] is None else int(w["rok_ujecia_w_ksiegach"])
        ),
        wymaga_odpowiedzi=bool(w["wymaga_odpowiedzi"]),
    )


#: Charakter przychodu niepodatkowego: trwale zwolniony (K_1) albo przejściowy (K_2 w JPK_KR_PD).
CHARAKTERY_PRZYCHODU: tuple[str, ...] = ("trwaly", "przejsciowy")


def _sprawdz_charakter_i_rok(
    conn: sqlite3.Connection,
    *,
    okres_id: int,
    rodzaj: RodzajRoznicy,
    charakter: str | None,
    rok: int | None,
) -> None:
    """Charakter i rok ujęcia wpisywane do ewidencji.

    Przychód niepodatkowy bez charakteru odmawia: program nie zgaduje, czy to K_1, czy K_2. Rok
    ujęcia w księgach dotyczy tylko kosztu spoza ksiąg i musi być wcześniejszy niż rok początku
    okresu, bo tylko wtedy koszt ujęty w księgach jest „lat ubiegłych” (K_6)."""
    if rodzaj == "przychod_niepodatkowy":
        if charakter not in CHARAKTERY_PRZYCHODU:
            raise NieprawidloweDaneError(
                "Przychód niepodatkowy trzeba oznaczyć: „trwaly” (przychód trwale zwolniony, pole K_1) "
                "albo „przejsciowy” (przychód niepodlegający opodatkowaniu w roku bieżącym, pole K_2). "
                "Program nie zgaduje, do którego pola należy.",
                kod="podatki.cit_roznica",
            )
    elif charakter is not None:
        raise NieprawidloweDaneError(
            f"Charakter przychodu dotyczy tylko przychodu niepodatkowego, a rodzaj to „{rodzaj}”.",
            kod="podatki.cit_roznica",
        )
    if rok is None:
        return
    if rodzaj != "koszt_podatkowy_spoza_ksiag":
        raise NieprawidloweDaneError(
            f"Rok ujęcia w księgach dotyczy tylko kosztu spoza ksiąg, a rodzaj to „{rodzaj}”.",
            kod="podatki.cit_roznica",
        )
    rok_okresu = ksiegi_model.okres_po_id(conn, okres_id).data_od.year
    if not 1990 <= rok < rok_okresu:
        raise NieprawidloweDaneError(
            f"Rok ujęcia w księgach ({rok}) musi być wcześniejszy niż rok początku okresu ({rok_okresu}): "
            "koszt K_6 to koszt ujęty w księgach lat ubiegłych.",
            kod="podatki.cit_roznica",
        )


def zapisz_roznice(
    conn: sqlite3.Connection,
    *,
    okres_id: int,
    data_ujecia: date,
    rodzaj: RodzajRoznicy,
    kwota: Decimal,
    opis: str,
    podstawa_prawna: str,
    dekret_id: int | None = None,
    charakter: str | None = None,
    rok_ujecia_w_ksiegach: int | None = None,
    potwierdzenie_innego_kosztu: bool = False,
) -> int:
    """Zapisuje jedną korektę dochodu i zwraca jej `id`.

    Kwota musi być DODATNIA i podana z dokładnością do grosza. Jedno i
    drugie jest odmową, nie zaokrągleniem:

    * kwota ujemna cicho odwróciłaby kierunek korekty — ten sam powód,
      dla którego `podatki.wplaty.zapisz` odmawia wpłaty ujemnej;
    * kwota drobniejsza niż grosz odbija się o `ksiegi.model.na_grosze`,
      które ODMAWIA zamiast zaokrąglić. Zaokrąglenie w tym miejscu
      rozbiłoby kotwicę: suma korekt ma się zgadzać z
      różnicą wyników co do grosza, a zaokrąglona korekta zgadza się
      tylko przypadkiem."""
    if not opis.strip():
        raise NieprawidloweDaneError(
            "Korekta dochodu wymaga opisu — czego dotyczy. Wiersz bez opisu "
            "jest liczbą dopisaną do dochodu bez powodu.", kod="podatki.cit_roznica"
        )
    if not podstawa_prawna.strip():
        raise NieprawidloweDaneError(
            "Korekta dochodu wymaga podstawy prawnej. To jest pierwszy "
            "wiersz, o który zapyta kontrola, i program nie wpisze go za "
            "księgowego.", kod="podatki.cit_roznica"
        )
    if rodzaj not in RODZAJE_ROZNIC:
        raise NieprawidloweDaneError(
            f"Nieznany rodzaj różnicy „{rodzaj}”. Dopuszczalne: "
            + ", ".join(RODZAJE_ROZNIC)
            + ".", kod="podatki.cit_roznica"
        )
    _sprawdz_charakter_i_rok(
        conn, okres_id=okres_id, rodzaj=rodzaj, charakter=charakter, rok=rok_ujecia_w_ksiegach
    )
    if kwota <= 0:
        raise NieprawidloweDaneError(
            f"Kwota korekty musi być dodatnia, podano {kwota} zł. Kierunek "
            "korekty bierze się z jej RODZAJU, nie ze znaku kwoty — minus "
            "odwróciłby korektę po cichu.", kod="podatki.cit_roznica"
        )
    rok = ksiegi_model.okres_po_id(conn, okres_id).data_od.year
    if zlozenia_model.zlozono_warunkiem(conn, zlozenia_model.WARUNEK_CIT8, str(rok)):
        raise NieprawidloweDaneError(
            f"Za {rok} rok złożono CIT-8: ewidencji różnic podatkowych już się w tym okresie nie zmienia, więc "
            "korekty nie da się tu dopisać. Korektę CIT-8 złóż poza programem.",
            kod="podatki.cit_roznica_po_cit8",
        )
    okres = ksiegi_model.okres_po_id(conn, okres_id)
    if not okres.data_od <= data_ujecia <= okres.data_do:
        raise NieprawidloweDaneError(
            f"Data ujęcia {data_ujecia:%d.%m.%Y} nie leży w okresie obrotowym „{okres.nazwa}” "
            f"({okres.data_od:%d.%m.%Y}–{okres.data_do:%d.%m.%Y}): korekta nie ma w nim czego ujmować.",
            kod="podatki.cit_roznica",
        )
    grosze = na_grosze(kwota)

    with transakcja(conn):
        cur = conn.execute(
            """
            INSERT INTO roznica_podatkowa (
                okres_id, data_ujecia, rodzaj, kwota_grosze, opis,
                podstawa_prawna, dekret_id, charakter, rok_ujecia_w_ksiegach
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                okres_id,
                data_ujecia.isoformat(),
                rodzaj,
                grosze,
                opis.strip(),
                podstawa_prawna.strip(),
                dekret_id,
                charakter,
                rok_ujecia_w_ksiegach,
            ),
        )
        roznica_id = db.wymagany_lastrowid(cur)
        dane_po: dict[str, object] = {
            "okres_id": okres_id,
            "data_ujecia": data_ujecia.isoformat(),
            "rodzaj": rodzaj,
            "kwota": str(kwota),
            "opis": opis.strip(),
            "podstawa_prawna": podstawa_prawna.strip(),
            "charakter": charakter,
            "rok_ujecia_w_ksiegach": rok_ujecia_w_ksiegach,
        }
        # Klucz pojawia się tylko przy potwierdzeniu: brak klucza znaczy, że pytania nie było albo nikt na nie nie odpowiedział.
        if potwierdzenie_innego_kosztu:
            dane_po["potwierdzenie_innego_kosztu"] = True
        core_dziennik.zapisz(
            conn,
            operacja="zapis_roznicy_podatkowej",
            encja="roznica_podatkowa",
            encja_id=roznica_id,
            dane_po=dane_po,
        )
    return roznica_id


def usun_roznice(conn: sqlite3.Connection, roznica_id: int) -> None:
    """Usuwa wpis ewidencji różnic.

    Wolno USUNĄĆ, a nie trzeba stornować — z tego samego powodu, co w
    `podatki.wplaty.usun`: to jest rejestr podatkowy pomocniczy, nie
    księga rachunkowa. Pomyłka w kwocie NKUP jest błędem zapisu, a nie
    zdarzeniem gospodarczym, które trzeba zachować w historii; sama
    księga pozostaje nietknięta i dopisywalna.

    Granicą jest ZŁOŻONY CIT-8 za rok okresu, a nie zamknięcie okresu: po jego złożeniu
    wyzwalacz z migracji o ewidencji różnic odrzuca usunięcie, bo dochód roku wszedł już do zeznania.

    Brak wiersza o tym `id` jest błędem, nie cichym powodzeniem —
    inaczej literówka w numerze wyglądałaby jak udane usunięcie."""
    with transakcja(conn):
        wiersz = conn.execute(
            "SELECT okres_id FROM roznica_podatkowa WHERE id = ?", (roznica_id,)
        ).fetchone()
        if wiersz is None:
            raise PodatkiError(
                f"Nie ma korekty dochodu o numerze {roznica_id} — nic nie usunięto.", kod="podatki.roznica_nieznana"
            )
        okres = ksiegi_model.okres_po_id(conn, int(wiersz[0]))
        if zlozenia_model.zlozono_warunkiem(conn, zlozenia_model.WARUNEK_CIT8, str(okres.data_od.year)):
            raise PodatkiError(
                f"Za {okres.data_od.year} rok złożono CIT-8, więc korekta {roznica_id} weszła do zeznania. "
                "Program jej nie usuwa; korektę CIT-8 składa się poza programem. Nic nie usunięto.",
                kod="podatki.cit_roznica_po_cit8",
            )
        # Nkup z odwróceniem nie usuwa się: klucz obcy `odwrocenie_nkup.nkup_roznica_id` blokuje
        # DELETE. Odmowa wskazuje korektę odwracającą, którą trzeba usunąć najpierw.
        odwrocenie = conn.execute(
            "SELECT roznica_id FROM odwrocenie_nkup WHERE nkup_roznica_id = ?", (roznica_id,)
        ).fetchone()
        if odwrocenie is not None:
            raise PodatkiError(
                f"Korekta {roznica_id} ma odwrócenie: korekta odwracająca nr {odwrocenie[0]}. "
                f"Najpierw usuń korektę nr {odwrocenie[0]}, potem tę — nic nie usunięto.",
                kod="podatki.roznica_ma_odwrocenie",
            )
        kursor = conn.execute(
            "DELETE FROM roznica_podatkowa WHERE id = ?", (roznica_id,)
        )
        if kursor.rowcount == 0:
            raise PodatkiError(
                f"Nie ma korekty dochodu o numerze {roznica_id} — nic nie usunięto.", kod="podatki.roznica_nieznana"
            )
        core_dziennik.zapisz(
            conn,
            operacja="usuniecie_roznicy_podatkowej",
            encja="roznica_podatkowa",
            encja_id=roznica_id,
            dane_przed={"id": roznica_id},
        )


def uzupelnij_roznice(
    conn: sqlite3.Connection,
    roznica_id: int,
    *,
    charakter: str | None = None,
    rok_ujecia_w_ksiegach: int | None = None,
    nieujety_w_ksiegach: bool = False,
) -> None:
    """Wpisuje brakującą odpowiedź do wiersza sprzed migracji 0336. Jedna z trzech:
    charakter przychodu niepodatkowego, rok ujęcia kosztu spoza ksiąg albo koszt nieujęty w księgach (K_8).
    Działa także po zamknięciu okresu: wyzwalacz z migracji 0484 przepuszcza tylko te trzy zmiany i nic więcej.
    Odpowiedź, która już jest, nie zmienia się, a kolejna to odmowa. Zapis idzie do dziennika zdarzeń."""
    podano = [
        nazwa
        for nazwa, wartosc in (
            ("charakter", charakter is not None),
            ("rok ujęcia w księgach", rok_ujecia_w_ksiegach is not None),
            ("nieujęty w księgach", nieujety_w_ksiegach),
        )
        if wartosc
    ]
    if len(podano) != 1:
        raise NieprawidloweDaneError(
            "Odpowiedź na wpis trzeba podać dokładnie jedną: charakter przychodu niepodatkowego, rok ujęcia kosztu "
            "albo nieujęcie kosztu w księgach. Podano: " + (", ".join(podano) if podano else "nic") + ".",
            kod="podatki.roznica_uzupelnij",
        )
    with transakcja(conn):
        wiersz = conn.execute(
            "SELECT okres_id, rodzaj, charakter, rok_ujecia_w_ksiegach, wymaga_odpowiedzi "
            "FROM roznica_podatkowa WHERE id = ?",
            (roznica_id,),
        ).fetchone()
        if wiersz is None:
            raise PodatkiError(
                f"Nie ma korekty dochodu o numerze {roznica_id} — nic nie uzupełniono.",
                kod="podatki.roznica_nieznana",
            )
        okres_id = int(wiersz[0])
        rodzaj = _dozwolona(str(wiersz[1]), tuple(RODZAJE_ROZNIC), "rodzaj")
        stary_charakter = None if wiersz[2] is None else str(wiersz[2])
        stary_rok = None if wiersz[3] is None else int(wiersz[3])
        if nieujety_w_ksiegach and rodzaj != "koszt_podatkowy_spoza_ksiag":
            raise NieprawidloweDaneError(
                f"Nieujęcie w księgach dotyczy tylko kosztu spoza ksiąg, a korekta {roznica_id} to rodzaj „{rodzaj}”. "
                "Przychód oznacza się charakterem. Nic nie zmieniono.",
                kod="podatki.roznica_uzupelnij",
            )
        if not int(wiersz[4]):
            raise NieprawidloweDaneError(
                f"Korekta {roznica_id} nie czeka na odpowiedź: ma ją już zapisaną (np. „nieujęty w księgach”) "
                "albo pytanie nigdy nie padło. Nic nie zmieniono.",
                kod="podatki.roznica_bez_pytania",
            )
        if stary_charakter is not None or stary_rok is not None:
            # Komunikat nazywa tylko wypełnione pole: wpis przychodu nie ma roku, a wpis kosztu nie ma charakteru.
            wypelnione: list[str] = []
            if stary_charakter is not None:
                wypelnione.append(f"charakter „{stary_charakter}”")
            if stary_rok is not None:
                wypelnione.append(f"rok {stary_rok}")
            raise NieprawidloweDaneError(
                f"Korekta {roznica_id} ma już odpowiedź ({', '.join(wypelnione)}). "
                "Odpowiedzi nie podmienia się, więc nic nie zmieniono.",
                kod="podatki.roznica_odpowiedziana",
            )
        _sprawdz_charakter_i_rok(
            conn, okres_id=okres_id, rodzaj=rodzaj, charakter=charakter, rok=rok_ujecia_w_ksiegach
        )
        if nieujety_w_ksiegach:
            # Znacznik schodzi z 1 na 0, a rok i charakter zostają NULL (K_8). Wyzwalacz 0484 przepuszcza tylko
            # tę zmianę w zamkniętym okresie.
            kursor = conn.execute(
                "UPDATE roznica_podatkowa SET wymaga_odpowiedzi = 0 WHERE id = ? AND wymaga_odpowiedzi = 1 "
                "AND charakter IS NULL AND rok_ujecia_w_ksiegach IS NULL",
                (roznica_id,),
            )
        elif charakter is not None:
            kursor = conn.execute(
                "UPDATE roznica_podatkowa SET charakter = ? WHERE id = ? AND charakter IS NULL",
                (charakter, roznica_id),
            )
        else:
            kursor = conn.execute(
                "UPDATE roznica_podatkowa SET rok_ujecia_w_ksiegach = ? WHERE id = ? "
                "AND rok_ujecia_w_ksiegach IS NULL",
                (rok_ujecia_w_ksiegach, roznica_id),
            )
        if kursor.rowcount == 0:
            raise NieprawidloweDaneError(
                f"Korekta {roznica_id} została właśnie uzupełniona przez inny zapis, więc nic nie zmieniono.",
                kod="podatki.roznica_odpowiedziana",
            )
        core_dziennik.zapisz(
            conn,
            operacja="uzupelnienie_roznicy_podatkowej",
            encja="roznica_podatkowa",
            encja_id=roznica_id,
            dane_przed={"charakter": stary_charakter, "rok_ujecia_w_ksiegach": stary_rok, "wymaga_odpowiedzi": True},
            dane_po={
                "charakter": charakter,
                "rok_ujecia_w_ksiegach": rok_ujecia_w_ksiegach,
                "nieujety_w_ksiegach": nieujety_w_ksiegach,
                "wymaga_odpowiedzi": not nieujety_w_ksiegach,
            },
        )


def roznice_bez_odpowiedzi(conn: sqlite3.Connection, *, okres_id: int) -> list[RoznicaPodatkowa]:
    """Wpisy okresu, na które trzeba odpowiedzieć przed plikiem JPK_KR_PD (migracja 0484)."""
    return [r for r in roznice(conn, okres_id=okres_id) if r.brak_odpowiedzi]


def roznice(
    conn: sqlite3.Connection, *, okres_id: int, do_dnia: date | None = None
) -> list[RoznicaPodatkowa]:
    """Wpisy ewidencji różnic okresu, chronologicznie.

    `do_dnia` przycina listę do korekt UJĘTYCH nie później niż tego
    dnia — bo tego potrzebuje zaliczka: zaliczka za sierpień liczy
    dochód narastająco do sierpnia i korekta z listopada nie ma prawa do
    niej wejść."""
    conn.row_factory = sqlite3.Row
    sql = "SELECT * FROM roznica_podatkowa WHERE okres_id = ?"
    parametry: list[object] = [okres_id]
    if do_dnia is not None:
        sql += " AND data_ujecia <= ?"
        parametry.append(do_dnia.isoformat())
    sql += " ORDER BY data_ujecia, id"
    return [_roznica_z_wiersza(w) for w in conn.execute(sql, parametry).fetchall()]


# ---------------------------------------------------------------------
# Dochód podatkowy
# ---------------------------------------------------------------------


@dataclass(frozen=True)
class KorektaDochodu:
    """Jedna pozycja rachunku „wynik rachunkowy → dochód podatkowy".

    Wspólna reprezentacja dla korekt WPISANYCH (`roznica_id` jest
    liczbą) i WYLICZONYCH z kartoteki środka trwałego (`roznica_id` jest
    `None`). Rozróżnienie zostaje widoczne, bo kontrola pyta o dowód
    innego rodzaju dla jednych i drugich: przy wpisie o dokument, przy
    amortyzacji o kartotekę."""

    rodzaj: str
    kierunek: Kierunek
    kwota_grosze: int
    opis: str
    podstawa_prawna: str
    roznica_id: int | None
    #: Z ewidencji: charakter przychodu niepodatkowego i rok ujęcia kosztu spoza ksiąg. Korekty wyliczone: None.
    charakter: str | None = None
    rok_ujecia_w_ksiegach: int | None = None

    @property
    def kwota(self) -> Decimal:
        return z_groszy(self.kwota_grosze)

    @property
    def wplyw_groszy(self) -> int:
        """Wpływ na dochód podatkowy ze znakiem."""
        return (
            self.kwota_grosze
            if self.kierunek == "zwieksza"
            else -self.kwota_grosze
        )


def _wymagaj_dzien_w_okresie(okres: OkresObrotowy, na_dzien: date) -> None:
    if not okres.data_od <= na_dzien <= okres.data_do:
        raise NieprawidloweDaneError(
            f"Dzień {na_dzien.isoformat()} leży poza okresem obrotowym "
            f"„{okres.nazwa}” ({okres.data_od.isoformat()} – "
            f"{okres.data_do.isoformat()}). Dochód narastająco liczony na "
            "dzień spoza okresu albo pomija część roku, albo wciąga rok "
            "następny — obie odpowiedzi wyglądają jak liczba, więc program "
            "odmawia zamiast którąś podać.", kod="podatki.cit_dzien_poza_okresem"
        )


#: Konto podatku dochodowego. Jest kontem wynikowym, więc wynik z ksiąg jest już po tym
#: podatku. CIT liczy się od wyniku PRZED nim, a podatek nie jest kosztem uzyskania
#: przychodu (art. 16 ust. 1 pkt 15 ustawy o CIT). Analityka tego konta (`870.x`) to ten
#: sam podatek, więc wyłącza się ją po numerze syntetycznym, a nie po pełnym numerze.
KONTO_PODATEK_DOCHODOWY = "870"


def _dekret_zamkniecia(conn: sqlite3.Connection, okres: OkresObrotowy) -> int | None:
    """Dekret przeksięgowania wyniku okresu zamkniętego albo `None`.

    Zamknięcie zdejmuje konta wynikowe tym dekretem, więc liczący wynik albo przychód
    z obrotów musi go pominąć. Okres bez obrotów wynikowych nie ma dekretu i nie ma
    czego pomijać."""
    pieczec = ksiegi_zamkniecie.pieczec(conn, okres.id)
    if pieczec is None or pieczec["dekret_wyniku_id"] is None:
        return None
    return int(pieczec["dekret_wyniku_id"])


def wynik_rachunkowy(
    conn: sqlite3.Connection, *, okres: OkresObrotowy, na_dzien: date
) -> Decimal:
    """Wynik okresu przed CIT narastająco do dnia włącznie; dodatni = zysk.

    Liczony z obrotów OKRESU (od `okres.data_od`), a nie z sald kont. Salda zeruje
    dekret zamknięcia, a obroty okresu zostają nienaruszone, więc wynik jest ten sam
    przed zamknięciem i po nim. Dekret zamknięcia jest pomijany (`_dekret_zamkniecia`).
    Obroty poprzednich okresów, także niezamkniętych, nie wchodzą do wyniku tego roku.
    Konto `KONTO_PODATEK_DOCHODOWY` i jego analityka są pomijane, bo to podatek, a nie koszt."""
    _wymagaj_dzien_w_okresie(okres, na_dzien)
    salda = ksiegi_zamkniecie.salda_wynikowe(
        conn,
        na_dzien=na_dzien,
        od=okres.data_od,
        pomin_dekret_id=_dekret_zamkniecia(conn, okres),
    )
    return z_groszy(
        -sum(
            saldo
            for numer, saldo in salda
            if ksiegi_model.konto_syntetyczne(numer) != KONTO_PODATEK_DOCHODOWY
        )
    )


def _koszt_podatkowy_raty(
    skladnik: sqlite3.Row, rata: ksiegi_amortyzacja.RataAmortyzacji
) -> Decimal:
    """Koszt podatkowy miesiąca, w którym nie ma raty bilansowej.

    Samochód osobowy (KŚT 741) ma koszt po limicie z art. 16 ust. 1 pkt 4 ustawy o CIT, tak
    jak przy księgowaniu odpisu: nadwyżka ponad limit nie jest kosztem także wtedy, gdy
    odpis w ogóle nie trafił do ksiąg. Limit liczy się od wartości samochodu i na ostatni
    dzień miesiąca, a klucz lit. c zależy od daty przyjęcia, tak samo jak
    `uslugi.ksiegi.zaksieguj_odpis_amortyzacyjny`."""
    osobowy = kpir_kst.odpowiedz_samochod_osobowy(
        skladnik["kst"], skladnik["kategoria_samochodu"], skladnik["samochod_osobowy"]
    )
    if rata.kwota_podatkowa == 0 or osobowy is False:
        return rata.kwota_podatkowa
    rok, miesiac = int(rata.miesiac[:4]), int(rata.miesiac[5:7])
    dzien = date(rok, miesiac, calendar.monthrange(rok, miesiac)[1])
    data_przyjecia = date.fromisoformat(skladnik["data_przyjecia"])
    if osobowy is None:
        # KST 745 bez odpowiedzi: NULL nie jest „nieosobowy”. Poniżej najniższego limitu każda odpowiedź daje pełny
        # koszt, więc rata idzie w całości; bez reguły na ten dzień albo powyżej nie wiadomo, czy limit obowiązuje.
        najnizszy = najnizszy_limit_samochodu(data_przyjecia, dzien)
        if najnizszy is not None and Decimal(str(skladnik["wartosc_poczatkowa"])) <= najnizszy:
            return rata.kwota_podatkowa
        raise NieprawidloweDaneError(
            f"Składnik {skladnik['id']} (KŚT 745) nie ma odpowiedzi, czy samochód jest osobowy, więc korekta CIT nie "
            f"może policzyć limitu odpisu za {rata.miesiac}. Podaj napęd dla samochodu osobowego "
            f"(`ksiegi amortyzacja samochod --srodek {skladnik['id']} --naped ...`) albo `srodki-trwale uzupelnij "
            f"--id {skladnik['id']} --kategoria-samochodu nie_osobowy --rok-eksportu {rata.miesiac[:4]}` dla "
            "samochodu nieosobowego.",
            kod="podatki.cit_samochod_bez_odpowiedzi",
        )
    klucz = klucz_limitu_samochodu(skladnik["naped_samochodu"], skladnik["emisja_co2"], data_przyjecia)
    if not rejestr_regul.obowiazuje_klucz(klucz, dzien):
        raise NieprawidloweDaneError(
            f"Składnik {skladnik['id']} jest samochodem osobowym, ale program nie ma limitu odpisu za {rata.miesiac}: "
            "reguły limitu w programie zaczynają się od 1.01.2026. Nadwyżkę ponad limit trzeba policzyć poza programem, a gdy CIT-8 "
            "za ten rok jest złożony, złożyć jego korektę.",
            kod="podatki.cit_limit_bez_reguly",
        )
    return kpir_srodki_trwale.koszt_samochodu(
        rata.kwota_podatkowa,
        Decimal(str(skladnik["wartosc_poczatkowa"])),
        klucz,
        dzien,
    )


def korekty_amortyzacji(
    conn: sqlite3.Connection, *, okres: OkresObrotowy, na_dzien: date
) -> tuple[KorektaDochodu, ...]:
    """Różnice między amortyzacją bilansową a podatkową — wyliczone.

    Korekta prostuje WYNIK RACHUNKOWY, a w wyniku rachunkowym siedzą odpisy,
    które faktycznie weszły do ksiąg. Dlatego w każdym miesiącu odcinka liczy się
    zaksięgowany odpis bilansowy albo zero, gdy rata bilansowa już nie istnieje (plan
    bilansowy się skończył, a podatkowy trwa). Koszt podatkowy po końcu planu
    bilansowego nie ma pokrycia w wyniku, więc trafia do korekty. Rata zaplanowana, lecz
    niezaksięgowana, nie obniżyła wyniku o nic — więc nie ma czego prostować. Program nie podstawia jej za
    księgowego: brak odpisu w księgach jest luką W KSIĘGACH, do
    naprawienia poleceniem `ksiegi amortyzacja ksieguj`, a nie cichą
    korektą podatkową, po której nikt by tej luki nie zobaczył.

    Znak bierze się z `RataAmortyzacji.roznica` (bilansowa − podatkowa):
    nadwyżka bilansowa znaczy koszt w księgach większy niż podatkowy,
    czyli dochód podatkowy WYŻSZY od wyniku rachunkowego. Przy polityce
     (stawki równe) różnica jest zerem w każdym wierszu i lista
    wychodzi pusta — to jest wynik pomiaru, a nie założenie kodu.

    Zbierane po SKŁADNIKU, nie po miesiącu: jedna korekta na środek
    trwały za cały odcinek, bo zestawienie dwunastu wierszy po kilka
    groszy jest nieczytelne, a suma i tak jest tą samą liczbą.

    Składnik bez stawki bilansowej z kosztem podatkowym w okresie zatrzymuje wyliczenie
    (`podatki.cit_stawka_bilansowa_nieustalona`): bez stawki program nie wie, co jest w
    księgach, więc nie zakłada zera i nie wypuszcza liczby bez tego składnika."""
    _wymagaj_dzien_w_okresie(okres, na_dzien)
    conn.row_factory = sqlite3.Row
    granica = f"{na_dzien.year:04d}-{na_dzien.month:02d}"
    od = f"{okres.data_od.year:04d}-{okres.data_od.month:02d}"
    skladniki = conn.execute(
        """
        SELECT id, nazwa, kst, kategoria_samochodu, samochod_osobowy, data_przyjecia, wartosc_poczatkowa,
               naped_samochodu, emisja_co2, stawka_amortyzacji_bilansowa
          FROM srodek_trwaly
         ORDER BY id
        """
    ).fetchall()

    korekty: list[KorektaDochodu] = []
    for skladnik in skladniki:
        roznica_groszy = 0
        raty = [
            rata
            for rata in ksiegi_amortyzacja.plan_amortyzacji(conn, int(skladnik["id"]))
            if od <= rata.miesiac <= granica
        ]
        if skladnik["stawka_amortyzacji_bilansowa"] is None:
            if any(rata.kwota_podatkowa != 0 for rata in raty):
                numer = int(skladnik["id"])
                raise PodatkiError(
                    f"Składnik {numer} („{skladnik['nazwa']}”) nie ma ustalonej stawki amortyzacji "
                    "bilansowej, a w tym okresie ma koszt podatkowy. Bez stawki program nie wie, "
                    "jaki odpis jest w księgach, więc nie zakłada zera i nie podstawia stawki "
                    "podatkowej. "
                    f"CO ZROBIĆ: wpisz stawkę poleceniem `ksiegi amortyzacja stawka --srodek {numer} "
                    "--stawka STAWKA`, a odpisy zaksięguj poleceniem `ksiegi amortyzacja ksieguj "
                    f"--srodek {numer} --miesiac RRRR-MM`.",
                    kod="podatki.cit_stawka_bilansowa_nieustalona",
                )
            continue
        for rata in raty:
            if rata.zaksiegowany:
                roznica_groszy += na_grosze(rata.roznica)
            elif not rata.kwota_bilansowa:
                # Brak raty bilansowej to brak odpisu w księgach, więc do dochodu wchodzi
                # koszt podatkowy tego miesiąca. Rata zaplanowana, lecz niezaksięgowana, to luka
                # w księgach i nie wchodzi tu wcale.
                koszt = _koszt_podatkowy_raty(skladnik, rata)
                roznica_groszy += na_grosze(rata.kwota_bilansowa - koszt)
        if roznica_groszy == 0:
            continue
        korekty.append(
            KorektaDochodu(
                rodzaj=RODZAJ_AMORTYZACJA,
                kierunek="zwieksza" if roznica_groszy > 0 else "zmniejsza",
                kwota_grosze=abs(roznica_groszy),
                opis=(
                    f"różnica amortyzacji bilansowej i podatkowej — "
                    f"{skladnik['nazwa']} (składnik {int(skladnik['id'])})"
                ),
                podstawa_prawna=(
                    "art. 16a–16m ustawy o CIT — odpis amortyzacyjny "
                    "stanowi koszt uzyskania przychodu w wysokości "
                    "wynikającej ze stawki PODATKOWEJ; nadwyżka odpisu "
                    "bilansowego kosztem podatkowym nie jest"
                ),
                roznica_id=None,
            )
        )
    return tuple(korekty)


@dataclass(frozen=True)
class DochodPodatkowy:
    """Rachunek „wynik rachunkowy → dochód podatkowy" wraz z listą korekt.

    NIE MA TU STAWKI ANI PODATKU i to jest podział, nie przeoczenie:
    dochód podatkowy nie zależy od żadnej reguły przepisowej z datą —
    jest arytmetyką na wyniku ksiąg i na ewidencji różnic. Stawka
    wchodzi dopiero przy zaliczce i przy zestawieniu rocznym, i dopiero
    tam pojawia się stempel `wersja_regul_cit`."""

    okres: OkresObrotowy
    na_dzien: date
    wynik_rachunkowy: Decimal
    korekty: tuple[KorektaDochodu, ...]

    @property
    def suma_korekt(self) -> Decimal:
        return z_groszy(sum(k.wplyw_groszy for k in self.korekty))

    @property
    def dochod(self) -> Decimal:
        """Dochód podatkowy — wynik rachunkowy plus suma korekt ze znakiem.

        Ujemny znaczy STRATĘ PODATKOWĄ i jest zwracany ujemny, nie
        przycięty do zera: przycięcie należy do podstawy opodatkowania
        (`EwidencjaRoczna.podstawa_opodatkowania`), a strata jest
        liczbą, którą trzeba wykazać."""
        return self.wynik_rachunkowy + self.suma_korekt

    def sprawdz(self) -> None:
        """Odmawia, gdy lista korekt jest wewnętrznie sprzeczna.

        CZEGO TA METODA NIE SPRAWDZA i dlaczego to trzeba powiedzieć:
        równości „dochód − wynik rachunkowy = suma korekt". Ta równość
        jest TOŻSAMOŚCIĄ z konstrukcji — `dochod` liczy się przez
        dodanie `suma_korekt` do wyniku — więc metoda jej pilnująca
        przechodziłaby zawsze i wyglądałaby jak kontrola. Kotwicą tej
        równości jest TEST
        (`tests/test_podatki_cit.py::test_dochod_podatkowy_rozni_sie_od_
        rachunkowego_o_dokladnie_sume_korekt`), który wpisuje spodziewaną
        różnicę liczbą policzoną ręcznie: dowód tożsamości musi przyjść
        spoza kodu, który ją realizuje.

        Sprawdzane jest to, czego program NAPRAWDĘ może nie dotrzymać:

        1. **Żaden wpis ewidencji nie wszedł do rachunku dwa razy.** To
           jest realny tryb awarii: `roznice` i `korekty_amortyzacji`
           są dwoma źródłami i zmiana zakresu jednego z nich mogłaby
           kiedyś objąć te same pozycje.
        2. **Kierunek każdej korekty WPISANEJ zgadza się z katalogiem
           `RODZAJE_ROZNIC`.** Kierunek amortyzacji jest liczony ze
           znaku różnicy i sprawdzeniu nie podlega — nie ma katalogu, z
           którym miałby się zgadzać.
        3. **Każda kwota jest dodatnia.** Kwota ujemna z kierunkiem
           „zmniejsza" odwróciłaby korektę po cichu.
        """
        widziane: set[int] = set()
        for korekta in self.korekty:
            if korekta.kwota_grosze <= 0:
                raise AssertionError(
                    f"Korekta „{korekta.opis}” ma kwotę {korekta.kwota} zł. "
                    "Kierunek korekty bierze się z jej rodzaju, a kwota "
                    "niedodatnia odwróciłaby go po cichu."
                )
            if korekta.roznica_id is None:
                continue
            if korekta.roznica_id in widziane:
                raise AssertionError(
                    f"Wpis ewidencji różnic nr {korekta.roznica_id} wszedł do "
                    "dochodu podatkowego dwa razy. Podatek wyszedłby wtedy "
                    "policzony od kwoty, której w ewidencji nie ma."
                )
            widziane.add(korekta.roznica_id)
            oczekiwany = RODZAJE_ROZNIC[
                _dozwolona(korekta.rodzaj, tuple(RODZAJE_ROZNIC), "rodzaj")
            ].kierunek
            if korekta.kierunek != oczekiwany:
                raise AssertionError(
                    f"Wpis nr {korekta.roznica_id} rodzaju „{korekta.rodzaj}” "
                    f"wszedł jako „{korekta.kierunek}”, a ten rodzaj zawsze "
                    f"„{oczekiwany}” dochód podatkowy."
                )


def dochod_podatkowy(
    conn: sqlite3.Connection, *, okres: OkresObrotowy, na_dzien: date | None = None
) -> DochodPodatkowy:
    """Dochód podatkowy okresu narastająco do dnia włącznie.

    `na_dzien=None` znaczy ostatni dzień okresu, czyli rachunek roczny.
    Korekty są zbierane w jednej kolejności zawsze: najpierw wpisy
    ewidencji chronologicznie, potem wyliczone różnice amortyzacyjne po
    numerze składnika — żeby dwa wydruki tego samego okresu dały się
    porównać wiersz po wierszu."""
    dzien = okres.data_do if na_dzien is None else na_dzien
    _wymagaj_dzien_w_okresie(okres, dzien)

    korekty: list[KorektaDochodu] = [
        KorektaDochodu(
            rodzaj=r.rodzaj,
            kierunek=r.kierunek,
            kwota_grosze=na_grosze(r.kwota),
            opis=r.opis,
            podstawa_prawna=r.podstawa_prawna,
            roznica_id=r.id,
            charakter=r.charakter,
            rok_ujecia_w_ksiegach=r.rok_ujecia_w_ksiegach,
        )
        for r in roznice(conn, okres_id=okres.id, do_dnia=dzien)
    ]
    korekty.extend(korekty_amortyzacji(conn, okres=okres, na_dzien=dzien))

    return DochodPodatkowy(
        okres=okres,
        na_dzien=dzien,
        wynik_rachunkowy=wynik_rachunkowy(conn, okres=okres, na_dzien=dzien),
        korekty=tuple(korekty),
    )


# ---------------------------------------------------------------------
# Podatek i zaliczki
# ---------------------------------------------------------------------


def podstawa_opodatkowania(dochod: Decimal) -> Decimal:
    """Dochód zaokrąglony do pełnych złotych, nie mniej niż zero.

    `[WIEDZA]` art. 63 Ordynacji podatkowej: podstawy opodatkowania
    zaokrągla się do pełnych złotych, końcówki poniżej 50 groszy pomija
    się, a 50 groszy i więcej zaokrągla w górę. Ten sam wzorzec, co w
    `podatki.pit36l_roczny` (podstawa i podatek zaokrąglane niezależnie).

    Strata daje podstawę ZERO, a nie podstawę ujemną — podatek od
    ujemnej podstawy byłby zwrotem, którego ustawa nie przewiduje."""
    return max(dochod, Decimal("0")).quantize(_ZLOTY, rounding=ROUND_HALF_UP)


def podatek(podstawa: Decimal, *, stawka: Decimal) -> Decimal:
    """Podatek od podstawy, zaokrąglony do pełnych złotych.

    `stawka` jest WYMAGANYM parametrem nazwanym, bez wartości domyślnej
    — ta sama zasada, co w `podatki.obliczenia`: wartość domyślna
    wskazująca konkretną stawkę odtwarzałaby tryb awarii „program liczy
    jedną stawką niezależnie od podmiotu i roku", tylko ukryty w
    sygnaturze. Stawkę rozstrzyga wołający przez `ProfilCit.klucz_stawki`
    i `rejestr_regul.wartosc`."""
    return (podstawa * stawka).quantize(_ZLOTY, rounding=ROUND_HALF_UP)


# ---------------------------------------------------------------------
# Stawka 9%: warunki z art. 19 ust. 1 pkt 2 i 1a–1e oraz art. 25 ust. 1g
# ---------------------------------------------------------------------

#: Operacja dziennika niosąca odpowiedzi człowieka i kurs, którym przeliczono
#: limit roku. Jeden wpis zawiera oba, więc stan stawki da się odtworzyć z
#: dziennika bez osobnej tabeli, a zmiana zapisuje się jako nowy wpis.
OPERACJA_POTWIERDZENIA_STAWKI = "potwierdzenie_stawki_cit"
ENCJA_OKRES = "okres_obrotowy"


@dataclass(frozen=True)
class PotwierdzenieStawki:
    """Odpowiedzi człowieka na warunki stawki 9% i kurs z dnia wskazanego
    przez przepis.

    Każda odpowiedź `True` oznacza, że wyłączenie ZACHODZI, więc stawki 9%
    nie ma: ust. 1a (utworzenie przez przekształcenie albo wniesienie
    składników powyżej 10 000 euro) i ust. 1c (podział, wkład) liczą się w
    roku zdarzenia i w roku następnym, a zyski kapitałowe wyłączają dochód
    z ust. 1 pkt 2 w ogóle. Program nie wycenia tych zdarzeń: wartość
    składników i daty wpisuje i potwierdza człowiek."""

    okres_id: int
    ust_1a: bool
    ust_1c: bool
    zyski_kapitalowe: bool
    #: Dzień, z którego jest kurs: pierwszy dzień roboczy roku podatkowego.
    dzien_kursu: date
    kurs: Decimal
    tabela: str
    data_publikacji: date


def pierwszy_dzien_roboczy(od: date) -> date:
    """Pierwszy dzień roboczy roku podatkowego zaczynającego się `od`.

    Pomija soboty, niedziele i dni ustawowo wolne, także te z tego samego
    roku co `od` (np. 1.01 wolny, więc 2.01 w sobotę przechodzi na 4.01)."""
    kandydat = od
    while kandydat.weekday() >= 5 or kandydat in swieta_ustawowe(kandydat.year):
        kandydat += timedelta(days=1)
    return kandydat


def potwierdzenie_stawki(
    conn: sqlite3.Connection, okres: OkresObrotowy
) -> PotwierdzenieStawki | None:
    """Ostatnie potwierdzenie warunków stawki tego okresu albo `None`."""
    ostatni: sqlite3.Row | None = None
    for wpis in core_dziennik.wpisy_encji(
        conn, encja=ENCJA_OKRES, encja_id=okres.id
    ):
        if wpis["operacja"] == OPERACJA_POTWIERDZENIA_STAWKI:
            ostatni = wpis
    if ostatni is None:
        return None
    dane = json.loads(str(ostatni["dane_po"]))
    return PotwierdzenieStawki(
        okres_id=okres.id,
        ust_1a=bool(dane["ust_1a"]),
        ust_1c=bool(dane["ust_1c"]),
        zyski_kapitalowe=bool(dane["zyski_kapitalowe"]),
        dzien_kursu=date.fromisoformat(dane["dzien_kursu"]),
        kurs=Decimal(dane["kurs"]),
        tabela=str(dane["tabela"]),
        data_publikacji=date.fromisoformat(dane["data_publikacji"]),
    )


def zapisz_potwierdzenie_stawki(
    conn: sqlite3.Connection,
    *,
    okres: OkresObrotowy,
    ust_1a: bool,
    ust_1c: bool,
    zyski_kapitalowe: bool,
    dzien_kursu: date,
    kurs: Decimal,
    tabela: str,
    data_publikacji: date,
) -> None:
    """Dopisuje do dziennika okresu odpowiedzi człowieka i kurs NBP.

    Kurs musi być z pierwszego dnia roboczego roku podatkowego, bo tylko on
    liczy limit (`stawka_cit` to sprawdza przy odczycie). Wpis jest dopisany,
    nie nadpisany: poprzednie potwierdzenia zostają w historii."""
    if kurs <= 0:
        raise NieprawidloweDaneError(
            f"Kurs {kurs} nie jest dodatni. Bez kursu nie da się przeliczyć "
            "limitu przychodów na złote, więc potwierdzenie nie zostaje zapisane.",
            kod="podatki.cit_kurs_nieprawidlowy",
        )
    with transakcja(conn):
        core_dziennik.zapisz(
            conn,
            operacja=OPERACJA_POTWIERDZENIA_STAWKI,
            encja=ENCJA_OKRES,
            encja_id=okres.id,
            dane_po={
                "ust_1a": ust_1a,
                "ust_1c": ust_1c,
                "zyski_kapitalowe": zyski_kapitalowe,
                "dzien_kursu": dzien_kursu.isoformat(),
                "kurs": str(kurs),
                "tabela": tabela,
                "data_publikacji": data_publikacji.isoformat(),
            },
        )


def _dodaj_miesiace(dzien: date, ile: int) -> date:
    rok, miesiac0 = divmod(dzien.year * 12 + (dzien.month - 1) + ile, 12)
    miesiac = miesiac0 + 1
    dzien_w_miesiacu = min(dzien.day, _ostatni_dzien_miesiaca(rok, miesiac).day)
    return date(rok, miesiac, dzien_w_miesiacu)


def _nastepny_miesiac(rok: int, miesiac: int) -> tuple[int, int]:
    return (rok + 1, 1) if miesiac == 12 else (rok, miesiac + 1)


def _dwanascie_miesiecy(od: date, do: date) -> bool:
    """Czy rok podatkowy trwa dokładnie 12 miesięcy (art. 19 ust. 1 pkt 2
    lit. b: inne długości przeliczają limit ułamkiem)."""
    return do == _dodaj_miesiace(od, 12) - timedelta(days=1)


def _pelne_miesiace(od: date, do: date) -> int:
    """Pełne miesiące kalendarzowe zawarte w okresie.

    Gdy okres nie obejmuje żadnego pełnego miesiąca, przepis liczy za miesiąc
    30 dni (art. 19 ust. 1 pkt 2 lit. b), więc wynik to dni podzielone przez 30."""
    liczba = 0
    rok, miesiac = od.year, od.month
    if od.day != 1:
        rok, miesiac = _nastepny_miesiac(rok, miesiac)
    while _ostatni_dzien_miesiaca(rok, miesiac) <= do:
        liczba += 1
        rok, miesiac = _nastepny_miesiac(rok, miesiac)
    if liczba == 0:
        return ((do - od).days + 1) // 30
    return liczba


def limit_przychodow_zl(okres: OkresObrotowy, *, kurs: Decimal) -> Decimal:
    """Limit przychodów roku w złotych, o którym mowa w art. 19 ust. 1 pkt 2.

    2 000 000 euro przeliczone kursem z pierwszego dnia roboczego roku (lit. a).
    Rok inny niż 12-miesięczny: kwota to 1/12 limitu razy pełne miesiące
    (lit. b), przeliczana tym samym kursem."""
    limit_euro = rejestr_regul.wartosc(
        rejestr_regul.CIT_LIMIT_PRZYCHODOW_EURO, okres.data_od
    )
    if not _dwanascie_miesiecy(okres.data_od, okres.data_do):
        limit_euro = limit_euro * _pelne_miesiace(okres.data_od, okres.data_do) / Decimal(12)
    return przelicz_euro(limit_euro, kurs)


def limit_zaliczki_zl(okres: OkresObrotowy, *, kurs: Decimal) -> Decimal:
    """Limit przychodów dla zaliczki za miesiąc z art. 25 ust. 1g: 2 000 000 euro przeliczone kursem z
    pierwszego dnia roboczego roku, BEZ skalowania. Skalowanie 1/12 z art. 19 ust. 1 pkt 2 lit. b dotyczy
    rozliczenia rocznego; zaliczki mają próg w pełnej kwocie także w roku krótszym albo dłuższym niż 12 miesięcy."""
    limit_euro = rejestr_regul.wartosc(rejestr_regul.CIT_LIMIT_PRZYCHODOW_EURO, okres.data_od)
    return przelicz_euro(limit_euro, kurs)


def przychod_narastajaco(
    conn: sqlite3.Connection, *, okres: OkresObrotowy, na_dzien: date
) -> Decimal:
    """Przychód okresu narastająco do dnia włącznie: obroty kont przychodowych
    (`ksiegi.zamkniecie.przychody_groszy`) bez dekretu zamknięcia tego okresu."""
    _wymagaj_dzien_w_okresie(okres, na_dzien)
    return z_groszy(
        ksiegi_zamkniecie.przychody_groszy(
            conn,
            od=okres.data_od,
            na_dzien=na_dzien,
            pomin_dekret_id=_dekret_zamkniecia(conn, okres),
        )
    )


def przychod_podatkowy_narastajaco(
    conn: sqlite3.Connection, *, okres: OkresObrotowy, na_dzien: date
) -> Decimal:
    """Przychód podatkowy okresu narastająco do dnia włącznie, porównywany z progiem art. 19 ust. 1 pkt 2.

    Próg mierzy przychody osiągnięte w roku, a nie obroty ksiąg. Księgi dają przychody ujęte w księgach,
    ewidencja dokłada przychód podatkowy spoza ksiąg i odejmuje przychód ujęty w księgach, który nie jest
    przychodem podatkowym. Korekty z ulgi na złe długi (art. 18f) używają tych samych rodzajów, ale przychodu
    nie zmieniają (zmieniają podstawę), więc wpisy powiązane z `zly_dlug_cit` są pomijane."""
    przychod = przychod_narastajaco(conn, okres=okres, na_dzien=na_dzien)
    ulga = {int(w[0]) for w in conn.execute("SELECT roznica_id FROM zly_dlug_cit")}
    for wpis in roznice(conn, okres_id=okres.id, do_dnia=na_dzien):
        if wpis.id in ulga:
            continue
        if wpis.rodzaj == "przychod_podatkowy_spoza_ksiag":
            przychod += wpis.kwota
        elif wpis.rodzaj == "przychod_niepodatkowy":
            przychod -= wpis.kwota
    return przychod


# ---------------------------------------------------------------------
# Art. 38ae: podwyższona stawka dla sektora paliwowo-energetycznego
# ---------------------------------------------------------------------

#: Operacja dziennika z kursem NBP z ostatniego dnia roboczego roku. Zapis idzie
#: do dziennika ROKU POPRZEDNIEGO, bo to jego przychód mierzy próg.
OPERACJA_KURSU_ART38AE = "kurs_roku_art38ae"
OPERACJA_ODPOWIEDZI_ART38AE = "odpowiedz_art38ae"
ENCJA_PROFIL_CIT = "profil_cit"

#: Wynik oceny: „nie” (przepis nie dotyczy roku), „tak” (działalność i próg),
#: „ust_3” (rok poprzedni krótszy niż 12 miesięcy i podlegał przepisowi).
OcenaArt38ae = Literal["nie", "tak", "ust_3"]


@dataclass(frozen=True)
class KursRokuPodatkowego:
    """Kurs EUR z ostatniego dnia roboczego roku, z którego liczy się próg art. 38ae."""

    okres_id: int
    dzien_kursu: date
    kurs: Decimal
    tabela: str
    data_publikacji: date


@dataclass(frozen=True)
class _Ocena:
    dotyczy: OcenaArt38ae
    #: Zdanie dla człowieka, dlaczego program nie liczy stawki. Pusty przy „nie”.
    uzasadnienie: str
    #: Początek łańcucha lat pod podwyższoną stawką, w którym leży ten rok (art. 38ae ust. 3), albo `None` przy „nie”.
    poczatek: date | None = None


def ostatni_dzien_roboczy(do: date) -> date:
    """Ostatni dzień roboczy nie później niż `do`: bez sobót, niedziel i dni ustawowo wolnych."""
    kandydat = do
    while kandydat.weekday() >= 5 or kandydat in swieta_ustawowe(kandydat.year):
        kandydat -= timedelta(days=1)
    return kandydat


def kurs_roku_art38ae(conn: sqlite3.Connection, okres: OkresObrotowy) -> KursRokuPodatkowego | None:
    """Ostatni zapisany kurs roku tego okresu albo `None`."""
    ostatni: sqlite3.Row | None = None
    for wpis in core_dziennik.wpisy_encji(conn, encja=ENCJA_OKRES, encja_id=okres.id):
        if wpis["operacja"] == OPERACJA_KURSU_ART38AE:
            ostatni = wpis
    if ostatni is None:
        return None
    dane = json.loads(str(ostatni["dane_po"]))
    return KursRokuPodatkowego(
        okres_id=okres.id,
        dzien_kursu=date.fromisoformat(dane["dzien_kursu"]),
        kurs=Decimal(dane["kurs"]),
        tabela=str(dane["tabela"]),
        data_publikacji=date.fromisoformat(dane["data_publikacji"]),
    )


def zapisz_kurs_roku_art38ae(
    conn: sqlite3.Connection,
    *,
    okres: OkresObrotowy,
    dzien_kursu: date,
    kurs: Decimal,
    tabela: str,
    data_publikacji: date,
) -> None:
    """Dopisuje do dziennika roku kurs NBP z ostatniego dnia roboczego. Wpis jest dopisany,
    nie nadpisany, jak potwierdzenie stawki 9%."""
    if kurs <= 0:
        raise NieprawidloweDaneError(
            f"Kurs {kurs} nie jest dodatni. Bez kursu nie da się przeliczyć progu "
            "przychodów z art. 38ae, więc kurs nie zostaje zapisany.",
            kod="podatki.cit_kurs_nieprawidlowy",
        )
    with transakcja(conn):
        core_dziennik.zapisz(
            conn,
            operacja=OPERACJA_KURSU_ART38AE,
            encja=ENCJA_OKRES,
            encja_id=okres.id,
            dane_po={
                "dzien_kursu": dzien_kursu.isoformat(),
                "kurs": str(kurs),
                "tabela": tabela,
                "data_publikacji": data_publikacji.isoformat(),
            },
        )


def ustaw_dzialalnosc_art38ae(
    conn: sqlite3.Connection, *, profil_id: int, odpowiedz: str
) -> None:
    """Wpisuje odpowiedź „tak” albo „nie” do kartoteki CIT i zapisuje to w dzienniku."""
    if odpowiedz not in DZIALALNOSCI_ART38AE:
        raise NieprawidloweDaneError(
            f"Odpowiedź {odpowiedz!r} nie jest „tak” ani „nie”.",
            kod="podatki.cit_odpowiedz_art38ae",
        )
    with transakcja(conn):
        wiersz = conn.execute(
            "SELECT id FROM profil_cit WHERE id = ?", (profil_id,)
        ).fetchone()
        if wiersz is None:
            raise PodatkiError(
                f"Nie ma kartoteki CIT o numerze {profil_id}, więc odpowiedzi o art. 38ae "
                "nie ma gdzie zapisać. Numer kartoteki pokazuje `cit profil pokaz --na-dzien RRRR-MM-DD`.",
                kod="podatki.profil_cit_nieznany",
            )
        conn.execute(
            "UPDATE profil_cit SET dzialalnosc_38ae = ? WHERE id = ?", (odpowiedz, profil_id)
        )
        core_dziennik.zapisz(
            conn,
            operacja=OPERACJA_ODPOWIEDZI_ART38AE,
            encja=ENCJA_PROFIL_CIT,
            encja_id=profil_id,
            dane_po={"dzialalnosc_38ae": odpowiedz},
        )


def _prog_zl(
    klucz: str, poprzedni: OkresObrotowy, kurs: Decimal, *, rok_stosowania: date
) -> Decimal:
    """Próg z art. 38ae w złotych dla roku, którego przychód mierzy `poprzedni`.

    Ust. 6: rok poprzedni krótszy albo dłuższy niż 12 miesięcy ma próg iloczynem 1/12
    kwoty i pełnych miesięcy. Rok krótszy niż miesiąc liczy się jako jeden pełny miesiąc:
    `_pelne_miesiace` daje wtedy zero albo dni podzielone przez 30, więc `max(1, …)`.
    Przepis nie każe zaokrąglać, więc kwota idzie bez zaokrąglenia."""
    kwota = rejestr_regul.wartosc(klucz, rok_stosowania)
    miesiace = max(1, _pelne_miesiace(poprzedni.data_od, poprzedni.data_do))
    return kwota * kurs * Decimal(miesiace) / Decimal(12)


def _luka_w_ksiegach_roku_poprzedniego(conn: sqlite3.Connection, okres: OkresObrotowy) -> None:
    """Brak okresu kończącego się dzień przed `okres`, a księgi programu sięgają wcześniej: to
    luka, w której przychodu roku poprzedniego nie da się ustalić, więc odmowa. Gdy księgi zaczynają
    się dopiero w `okres` albo po nim, luki nie ma; to, czy spółka wtedy istniała, rozstrzyga
    data rozpoczęcia (`_ocena_art38ae`), nie brak ksiąg."""
    koniec_poprzedniego = okres.data_od - timedelta(days=1)
    pierwszy = min(
        (o.data_od for o in ksiegi_model.okresy(conn)), default=okres.data_od
    )
    if pierwszy <= koniec_poprzedniego:
        raise PodatkiError(
            f"Księgi programu zaczynają się {pierwszy.isoformat()}, a nie ma okresu "
            f"obrotowego kończącego się {koniec_poprzedniego.isoformat()}. Przychód roku "
            "poprzedniego jest więc nieznany, a od niego zależy, czy art. 38ae dotyczy tego "
            "roku. CO ZROBIĆ: otwórz brakujący okres roku poprzedniego albo zaimportuj jego "
            "księgi (`ksiegi okres lista` pokazuje istniejące okresy).",
            kod="podatki.cit_brak_danych_roku_poprzedniego",
        )


def _kurs_progu_art38ae(conn: sqlite3.Connection, poprzedni: OkresObrotowy) -> KursRokuPodatkowego:
    kurs = kurs_roku_art38ae(conn, poprzedni)
    if kurs is None:
        raise PodatkiError(
            f"Nie ma kursu NBP z ostatniego dnia roboczego roku {poprzedni.data_od.isoformat()} "
            f"do {poprzedni.data_do.isoformat()}, a od niego zależy próg art. 38ae. "
            f"CO ZROBIĆ: pobierz kurs poleceniem `cit art38ae kurs --okres {poprzedni.id}`.",
            kod="podatki.cit_brak_kursu_art38ae",
        )
    dzien = ostatni_dzien_roboczy(poprzedni.data_do)
    if kurs.dzien_kursu != dzien:
        raise PodatkiError(
            f"Kurs z dnia {kurs.dzien_kursu.isoformat()} nie jest kursem z ostatniego dnia "
            f"roboczego roku poprzedniego ({dzien.isoformat()}), który wskazuje art. 38ae ust. 4 "
            "pkt 3. CO ZROBIĆ: pobierz kurs ponownie poleceniem `cit art38ae kurs`.",
            kod="podatki.cit_kurs_nie_z_dnia_art38ae",
        )
    return kurs


def _bez_ksiag_roku_poprzedniego(
    karta: ProfilCit | None, okres: OkresObrotowy, poczatek: date
) -> _Ocena:
    """Spółka istniała przed `okres`, a program nie ma ksiąg jej roku poprzedniego, więc nie zna
    przychodu, od którego zależy próg. Próg dotyczy tylko działalności z ust. 4 pkt 1: odpowiedź
    „nie” zamyka sprawę (stawka jak dziś), a „tak” albo brak odpowiedzi to odmowa. Zerowego
    przychodu program tu nie zakłada."""
    if karta is None:
        raise PodatkiError(
            f"Na dzień {okres.data_od.isoformat()} nie ma kartoteki podatkowej CIT. Spółka istnieje "
            f"od {poczatek.isoformat()}, a program nie ma ksiąg roku poprzedniego, więc bez kartoteki "
            "nie wiadomo, czy art. 38ae dotyczy tego roku. CO ZROBIĆ: zapisz kartotekę poleceniem "
            "`cit profil ustal`.",
            kod="podatki.profil_cit_nieustalony",
        )
    if karta.dzialalnosc_38ae == "nie":
        return _Ocena("nie", "")
    if karta.dzialalnosc_38ae is None:
        raise PodatkiError(
            f"Spółka istnieje od {poczatek.isoformat()}, a program nie ma ksiąg roku poprzedniego, "
            "więc nie zna jej przychodu. Od przychodu zależy próg z art. 38ae ust. 4 pkt 3, ale "
            "tylko przy działalności z pkt 1 (wydobycie gazu lub ropy, produkcja paliw ciekłych, "
            "obrót gazem, paliwami lub ropą, przesył lub dystrybucja energii), a program nie wie, "
            "czy spółka ją prowadzi. CO ZROBIĆ: odpowiedz poleceniem `cit art38ae odpowiedz --profil "
            f"{karta.id} --odpowiedz nie` (gdy nie prowadzi) albo `--odpowiedz tak`, który wymaga "
            "ksiąg roku poprzedniego.",
            kod="podatki.cit_brak_odpowiedzi_art38ae",
        )
    raise PodatkiError(
        f"Spółka istnieje od {poczatek.isoformat()} i prowadzi działalność z art. 38ae ust. 4 pkt 1, "
        "a program nie ma ksiąg roku poprzedniego, więc nie zna przychodu, od którego zależy próg "
        "50 000 000 euro. Program nie ma osobnego wpisu przychodu roku poprzedniego. CO ZROBIĆ: "
        "otwórz okres roku poprzedniego i zaimportuj jego księgi (`ksiegi okres lista` pokazuje "
        "okresy), potem `cit art38ae kurs --okres N`.",
        kod="podatki.cit_brak_danych_roku_poprzedniego",
    )


def _krocej_niz_12(od: date, do: date) -> bool:
    """Czy okres od `od` do `do` trwa krócej niż 12 kolejnych miesięcy kalendarzowych (art. 38ae ust. 3)."""
    return do < _dodaj_miesiace(od, 12) - timedelta(days=1)


def _poczatek_stawki_z_poprzedniego(
    conn: sqlite3.Connection, poprzedni: OkresObrotowy, poczatek_dzialalnosci: date | None
) -> date | None:
    """Art. 38ae ust. 3: rok `poprzedni` przenosi podwyższoną stawkę na rok następny, gdy podlegał jej i łączny
    okres pod tą stawką, od początku łańcucha do końca `poprzedni`, trwa krócej niż 12 kolejnych miesięcy.
    Zwraca początek łańcucha albo `None`. Rok 12-miesięczny i dłuższy nie przenosi stawki i nie jest oceniany."""
    if not _krocej_niz_12(poprzedni.data_od, poprzedni.data_do):
        return None
    ocena = _ocena_art38ae(
        conn,
        okres=poprzedni,
        karta=profil_lub_brak(conn, poprzedni.data_do),
        poczatek_dzialalnosci=poczatek_dzialalnosci,
    )
    if ocena.poczatek is None or not _krocej_niz_12(ocena.poczatek, poprzedni.data_do):
        return None
    return ocena.poczatek


def _ocena_art38ae(
    conn: sqlite3.Connection,
    *,
    okres: OkresObrotowy,
    karta: ProfilCit | None,
    poczatek_dzialalnosci: date | None,
) -> _Ocena:
    """Czy art. 38ae dotyczy roku `okres` (ust. 1 i 3, ust. 4 pkt 1 i 3, ust. 5, ust. 6).

    Rok przed wejściem przepisu jest „nie” bez kursu. Gdy księgi roku poprzedniego są, próg liczy
    się z ich przychodu. Gdy ich nie ma, rozstrzyga data rozpoczęcia spółki: spółka założona w tym
    roku nie miała roku poprzedniego, więc przychód wynosi zero; spółka istniejąca wcześniej
    wymaga odpowiedzi o działalność (`_bez_ksiag_roku_poprzedniego`). Przekroczenie progu bez
    odpowiedzi o działalność to odmowa: program nie zgaduje, czy spółka prowadzi działalność z pkt 1.
    Pkt 2 i 4 oraz ust. 13 i 14 wymagają danych spoza programu, więc przy odpowiedzi „tak”
    program tylko odmawia."""
    if not rejestr_regul.obowiazuje_klucz(
        rejestr_regul.CIT_ART38AE_PROG_PRZYCHODOW_EURO, okres.data_od
    ):
        return _Ocena("nie", "")
    poprzedni = ksiegi_model.okres_dla_daty(conn, okres.data_od - timedelta(days=1))
    przychod = Decimal("0")
    if poprzedni is None:
        _luka_w_ksiegach_roku_poprzedniego(conn, okres)
        if poczatek_dzialalnosci is None:
            raise PodatkiError(
                "Brak daty rozpoczęcia działalności w config.toml [dzialalnosc] i brak ksiąg roku "
                "poprzedniego: program nie wie, czy rok poprzedni był, więc nie liczy progu art. 38ae. "
                "CO ZROBIĆ: wpisz data_rozpoczecia w [dzialalnosc] albo zaimportuj księgi roku "
                "poprzedniego (`ksiegi okres lista` pokazuje okresy).",
                kod="podatki.cit_brak_danych_roku_poprzedniego",
            )
        if poczatek_dzialalnosci < okres.data_od:
            return _bez_ksiag_roku_poprzedniego(karta, okres, poczatek_dzialalnosci)
    else:
        przychod = przychod_narastajaco(conn, okres=poprzedni, na_dzien=poprzedni.data_do)
    poczatek_stawki = None
    if poprzedni is not None:
        poczatek_stawki = _poczatek_stawki_z_poprzedniego(conn, poprzedni, poczatek_dzialalnosci)
    # Odpowiedź „nie” zamyka przepis bez progu, więc kurs progu nie jest potrzebny. Ust. 3 zostaje dalej.
    if poczatek_stawki is None and karta is not None and karta.dzialalnosc_38ae == "nie":
        return _Ocena("nie", "")
    if poprzedni is not None and przychod > 0:
        kurs = _kurs_progu_art38ae(conn, poprzedni)
        prog = _prog_zl(
            rejestr_regul.CIT_ART38AE_PROG_PRZYCHODOW_EURO,
            poprzedni,
            kurs.kurs,
            rok_stosowania=okres.data_od,
        )
        if przychod > prog:
            if karta is None:
                raise PodatkiError(
                    f"Na dzień {okres.data_od.isoformat()} nie ma kartoteki podatkowej CIT, "
                    "a przychód roku poprzedniego przekracza próg art. 38ae. Bez kartoteki "
                    "nie wiadomo, czy spółka prowadzi tę działalność. CO ZROBIĆ: zapisz "
                    "kartotekę poleceniem `cit profil ustal`.",
                    kod="podatki.profil_cit_nieustalony",
                )
            if karta.dzialalnosc_38ae is None:
                raise PodatkiError(
                    "Przychód roku poprzedniego przekracza próg z art. 38ae ust. 4 pkt 3, "
                    "więc program musi wiedzieć, czy spółka prowadzi działalność z ust. 4 "
                    "pkt 1 (wydobycie gazu lub ropy, produkcja paliw ciekłych, obrót gazem, "
                    "paliwami lub ropą, przesył lub dystrybucja energii). Bez odpowiedzi "
                    "program nie liczy stawki. CO ZROBIĆ: odpowiedz poleceniem `cit art38ae "
                    "odpowiedz --profil "
                    f"{karta.id} --odpowiedz tak` albo `--odpowiedz nie`.",
                    kod="podatki.cit_brak_odpowiedzi_art38ae",
                )
            if karta.dzialalnosc_38ae == "tak":
                ponad_750 = przychod > _prog_zl(
                    rejestr_regul.CIT_ART38AE_PROG_GRUPY_EURO,
                    poprzedni,
                    kurs.kurs,
                    rok_stosowania=okres.data_od,
                )
                warunek_grupy = (
                    "Przychód roku poprzedniego ponad 750 000 000 euro wyłącza warunek pkt 2 "
                    "(ust. 5), ale pkt 4 i ust. 13 i 14 wymagają danych spoza programu."
                    if ponad_750
                    else "Warunek pkt 2 (jednostka grupy z ustawy o opodatkowaniu wyrównawczym) "
                    "program też musiałby sprawdzić."
                )
                return _Ocena(
                    "tak",
                    "Spółka prowadzi działalność z art. 38ae ust. 4 pkt 1 i przychód roku "
                    "poprzedniego przekracza próg z ust. 4 pkt 3, więc stawki 30 %, 26 % albo "
                    "23 % (ust. 1) mogą dotyczyć tego roku. " + warunek_grupy + " Program "
                    "tych stawek nie liczy, bo nie zna danych tych warunków. CO ZROBIĆ: policz "
                    "CIT za ten rok poza programem.",
                    poczatek=poczatek_stawki or okres.data_od,
                )
    if poczatek_stawki is not None:
        # Ust. 3: po roku (albo łańcuchu lat) krótszym niż 12 kolejnych miesięcy, który podlegał przepisowi,
        # następny rok też podlega, choćby spółka nie spełniała warunków.
        return _Ocena(
            "ust_3",
            "Rok poprzedni (albo łańcuch lat przed nim) podlegał art. 38ae i łącznie trwał krócej niż 12 "
            "miesięcy, więc ust. 3 każe stosować podwyższoną stawkę także w tym roku, choćby spółka nie "
            "spełniała warunków. Stawki 30 %, 26 % albo 23 % program nie liczy. CO ZROBIĆ: policz "
            "CIT za ten rok poza programem.",
            poczatek=poczatek_stawki,
        )
    return _Ocena("nie", "")


def wpis_przeksztalcenia(conn: sqlite3.Connection) -> date | None:
    """Data wpisu przekształcenia JDG w spółkę do KRS (migracja 0199) albo `None`, gdy
    przekształcenia nie ma. Ta sama data czyta się w bazie JDG i w bazie spółki."""
    wiersz = conn.execute("SELECT data_wpisu_krs FROM przeksztalcenie WHERE id = 1").fetchone()
    return None if wiersz is None else date.fromisoformat(str(wiersz[0]))


def koniec_kpir(cfg: Konfiguracja, conn: sqlite3.Connection, *, ksiega_kpir: bool) -> date | None:
    """Ostatni dzień prowadzenia KPiR albo `None`, gdy działalność trwa. Koniec to dzień zakończenia z configu
    albo, gdy podmiot prowadzi KPiR i ma wpis przekształcenia w spółkę, dzień przed wpisem do KRS (wcześniejszy
    z tych dwóch). Ta sama data ogranicza wpisy KPiR i odpisy amortyzacyjne w JPK_ST, więc żadne z nich nie liczy
    się osobno.

    `ksiega_kpir` przychodzi od wołającego z warstwy usług, która rozstrzyga, czy podmiot prowadzi KPiR. Ten moduł
    nie zna form prawnych ani rodzajów ksiąg, więc nie zgaduje tego sam."""
    koniec = cfg.data_zakonczenia
    if ksiega_kpir:
        wpis = wpis_przeksztalcenia(conn)
        if wpis is not None:
            przeksztalcenie = wpis - timedelta(days=1)
            koniec = przeksztalcenie if koniec is None else min(koniec, przeksztalcenie)
    return koniec


def stawka_9_wylaczona_przeksztalceniem(conn: sqlite3.Connection, na_dzien: date) -> bool:
    """Art. 19 ust. 1a pkt 2 ustawy o CIT: podatnik utworzony w wyniku przekształcenia przedsiębiorcy
    będącego osobą fizyczną nie stosuje stawki 9 % w roku podatkowym, w którym został utworzony, i w roku
    podatkowym bezpośrednio po nim. Rok podatkowy to okres obrotowy z ksiąg, a pierwszy bywa dłuższy niż
    kalendarzowy (art. 8 ust. 2a). Program nie przyjmuje roku kalendarzowego w zastępstwie okresów z ksiąg:
    bez okresu od dnia wpisu odmawia (`koniec_wylaczenia_9_procent`). Gdy pierwszy okres z ksiąg zaczyna się
    po wpisie, po najpóźniejszym końcu drugiego roku od wpisu wyłączenia już nie ma, a przed nim program odmawia.
    Wyłączenie działa samo, bez potwierdzenia człowieka, bo wynika z faktu wpisu, a nie z warunków,
    które program nie zna."""
    wpis = wpis_przeksztalcenia(conn)
    if wpis is None or na_dzien < wpis:
        return False
    okresy = _okresy_od_wpisu(conn, wpis)
    if okresy and okresy[0].data_od > wpis:
        # Pierwszy rok spółki zaczyna się we wpisie, więc okres z ksiąg, który zaczyna się później, to co najmniej
        # drugi rok. Po jego końcu wyłączenie już minęło. Przed tą granicą nie wiadomo, który to rok, więc program
        # nie zgaduje i odmawia (`koniec_wylaczenia_9_procent` wtedy nie zwraca końca).
        if na_dzien > okresy[0].data_do or na_dzien > _najpozniej_koniec_drugiego_roku(wpis):
            return False
    koniec = koniec_wylaczenia_9_procent(conn, wpis)
    if koniec is None:
        raise PodatkiError(
            "Wyłączenie stawki 9 % z art. 19 ust. 1a pkt 2 ustawy o CIT obejmuje dwa pierwsze lata podatkowe "
            "spółki od wpisu do KRS, a program nie zna ich dat: nie ma założonego okresu obrotowego od tego dnia. "
            "CO ZROBIĆ: załóż okres obrotowy od dnia wpisu (`python -m eliczydlo ksiegi okres otworz`).",
            kod="podatki.przeksztalcenie_brak_okresu",
        )
    return na_dzien <= koniec


def _okresy_od_wpisu(conn: sqlite3.Connection, wpis: date) -> list[OkresObrotowy]:
    """Okresy z ksiąg kończące się w dniu wpisu albo później, od najwcześniejszego."""
    return [o for o in ksiegi_model.okresy(conn) if o.data_do >= wpis]


def _najpozniej_koniec_drugiego_roku(wpis: date) -> date:
    """Najpóźniejszy dzień, w którym może się kończyć drugi rok podatkowy spółki od wpisu. Pierwszy rok kończy się
    najpóźniej 31.12 roku po wpisie (art. 8 ust. 2 i 2a ustawy o CIT), a drugi najpóźniej po dwunastu miesiącach
    (art. 8 ust. 1 i 2). Zmiany roku podatkowego (art. 8 ust. 3, rok po zmianie do 23 miesięcy) program nie zna
    i nie uwzględnia: to zakładane granice, takie same jak dla drugiego roku bez założonego okresu."""
    return date(wpis.year + 2, 12, 31)


def koniec_wylaczenia_9_procent(conn: sqlite3.Connection, wpis: date) -> date | None:
    """Ostatni dzień wyłączenia stawki 9 % z art. 19 ust. 1a pkt 2 CIT: koniec drugiego roku podatkowego spółki
    od wpisu. Lata to okresy obrotowe z ksiąg, nie lata kalendarzowe, bo pierwszy okres bywa dłuższy niż rok
    albo zaczyna się w połowie roku. `None`, gdy od wpisu nie ma założonego okresu albo pierwszy okres z ksiąg
    zaczyna się po wpisie: wtedy program nie wie, które lata są pierwsze, więc nie zgaduje."""
    okresy = _okresy_od_wpisu(conn, wpis)
    if not okresy or okresy[0].data_od > wpis:
        return None
    if len(okresy) > 1:
        return okresy[1].data_do
    # Drugi rok nie jest jeszcze założony: ma dwanaście miesięcy od dnia po końcu pierwszego.
    poczatek_drugiego = okresy[0].data_do + timedelta(days=1)
    return poczatek_drugiego.replace(year=poczatek_drugiego.year + 1) - timedelta(days=1)


def rok_podatkowy_dla_dnia(conn: sqlite3.Connection, dzien: date) -> tuple[date, date] | None:
    """`(od, do)` roku podatkowego, do którego należy `dzien`.

    Rok to okres obrotowy z ksiąg. Gdy żaden okres dnia nie obejmuje, rok jest przewidywany: kolejne
    dwanaście miesięcy od dnia po końcu ostatniego okresu (ta sama miara co `koniec_wylaczenia_9_procent`).
    Bez żadnego okresu rok jest kalendarzowy. `None` dla dnia przed pierwszym okresem albo w przerwie między
    okresami: program nie wie, którego roku dzień dotyczy, więc nie zgaduje."""
    okresy = ksiegi_model.okresy(conn)
    for okres in okresy:
        if okres.data_od <= dzien <= okres.data_do:
            return okres.data_od, okres.data_do
    if not okresy:
        return date(dzien.year, 1, 1), date(dzien.year, 12, 31)
    od = max(okres.data_do for okres in okresy) + timedelta(days=1)
    if dzien < od:
        return None
    while True:
        do = ksiegi_model.koniec_okresu_miesiecy(od, 12)
        if dzien <= do:
            return od, do
        od = do + timedelta(days=1)


def stawka_cit(
    conn: sqlite3.Connection,
    *,
    okres: OkresObrotowy,
    karta: ProfilCit,
    na_dzien: date,
    poczatek_dzialalnosci: date | None,
    zaliczka: bool,
) -> Decimal:
    """Stawka CIT, którą liczy się podatek na dzień `na_dzien` okresu.

    `zaliczka=True` to zaliczka za miesiąc (art. 25 ust. 1g), limit bez skalowania. `zaliczka=False` to
    rozliczenie roczne (art. 19 ust. 1 pkt 2), limit skalowany do długości okresu.

    Forma „ryczalt” (estoński CIT) nie ma tej stawki, jej podatek liczy `uslugi.estonski`: odmowa.
    Spółka „pozostała” płaci 19%. Mały podatnik i rozpoczynający (art. 19 ust.
    1d i 1e) płacą 9% tylko gdy: status jest potwierdzony na rok podatkowy `okres`
    (`ProfilCit.status_potwierdzony_w`), człowiek potwierdził brak wyłączeń z ust. 1a
    i 1c, kurs jest z pierwszego dnia roboczego roku, a przychód narastająco do
    `na_dzien` mieści się w limicie roku. Przy zyskach kapitałowych w limicie
    program odmawia (9% nie rozdziela źródeł), a ponad limitem 19% jest jednoznaczne.
    Przy zaliczkach ta sama reguła działa miesiąc po miesiącu (art. 25 ust. 1g),
    więc po przekroczeniu limitu zostaje 19% do końca roku.

    Brak potwierdzenia albo kursu to odmowa: program nie zgaduje stawki."""
    if karta.status_podatnika == "ryczalt":
        raise PodatkiError(
            "Kartoteka CIT ma formę ryczałtu od dochodów spółek (estoński CIT). "
            "Zaliczek CIT i zeznania CIT-8 za ten okres nie ma: podatek i deklarację CIT-8E prowadzi ekran "
            "„Estoński CIT” (`estonski`).",
            kod="podatki.cit_forma_ryczalt",
        )
    if karta.status_podatnika == "rozpoczynajacy" and not (
        poczatek_dzialalnosci is not None
        and okres.data_od <= poczatek_dzialalnosci <= okres.data_do
    ):
        raise PodatkiError(
            f"Kartoteka „rozpoczynający” obowiązuje tylko w roku rozpoczęcia działalności (art. 19 ust. 1e "
            f"ustawy o CIT). Okres „{okres.nazwa}” tym rokiem nie jest albo program nie zna daty rozpoczęcia "
            "spółki. CO ZROBIĆ: ustal kartotekę ze statusem „maly” albo „pozostaly” poleceniem "
            "`cit profil ustal`, zgodnie z przychodem roku poprzedniego.",
            kod="podatki.cit_rozpoczynajacy_poza_rokiem",
        )
    ocena = _ocena_art38ae(
        conn, okres=okres, karta=karta, poczatek_dzialalnosci=poczatek_dzialalnosci
    )
    if ocena.dotyczy != "nie":
        raise PodatkiError(ocena.uzasadnienie, kod="podatki.cit_art38ae_poza_programem")
    if karta.status_podatnika == "pozostaly":
        return rejestr_regul.wartosc(rejestr_regul.CIT_STAWKA_PODSTAWOWA, na_dzien)
    if stawka_9_wylaczona_przeksztalceniem(conn, na_dzien):
        return rejestr_regul.wartosc(rejestr_regul.CIT_STAWKA_PODSTAWOWA, na_dzien)
    potwierdzenie = potwierdzenie_stawki(conn, okres)
    if potwierdzenie is None:
        raise PodatkiError(
            f"Okres „{okres.nazwa}” nie ma potwierdzenia warunków stawki {rejestr_regul.procent_tekst(rejestr_regul.CIT_STAWKA_OBNIZONA, na_dzien)}% "
            "(art. 19 ust. 1 pkt 2 i 1a–1c ustawy o CIT), więc program nie "
            "wybiera stawki. CO ZROBIĆ: potwierdź warunki poleceniem "
            "`cit stawka potwierdz` (albo w oknie i na stronie).",
            kod="podatki.cit_brak_potwierdzenia_stawki",
        )
    if potwierdzenie.ust_1a or potwierdzenie.ust_1c:
        return rejestr_regul.wartosc(rejestr_regul.CIT_STAWKA_PODSTAWOWA, na_dzien)
    # Potwierdzenie okresu nie pyta o status, a status z poprzedniego okresu nie mówi nic o tym roku podatkowym.
    # Bez statusu potwierdzonego na ten rok 9% to zgadywanie, więc odmowa zamiast cichego 9%.
    if not karta.status_potwierdzony_w(okres):
        nazwa = NAZWY_STATUSU_OBNIZONEJ_STAWKI[karta.status_podatnika]
        raise PodatkiError(
            f"Kartoteka CIT od {karta.obowiazuje_od.isoformat()} ma status „{nazwa}”, który nie jest "
            f"potwierdzony na rok podatkowy „{okres.nazwa}” ({okres.data_od.isoformat()} do "
            f"{okres.data_do.isoformat()}). Program nie przenosi statusu z poprzedniego roku podatkowego, "
            "więc 9% na podstawie tej kartoteki nie przysługuje. CO ZROBIĆ: zapisz kartotekę od "
            f"{okres.data_od.isoformat()} poleceniem `cit profil ustal` z potwierdzonym statusem "
            "(albo w oknie i na stronie).",
            kod="podatki.cit_status_niepotwierdzony_na_rok",
        )
    dzien_wymagany = pierwszy_dzien_roboczy(okres.data_od)
    if potwierdzenie.dzien_kursu != dzien_wymagany:
        raise PodatkiError(
            f"Kurs limitu z dnia {potwierdzenie.dzien_kursu.isoformat()} nie jest "
            f"z pierwszego dnia roboczego roku podatkowego ({dzien_wymagany.isoformat()}), "
            "który wskazuje art. 19 ust. 1 pkt 2 lit. a. Potwierdź warunki ponownie.",
            kod="podatki.cit_kurs_nie_z_dnia_przepisu",
        )
    if zaliczka:
        limit = limit_zaliczki_zl(okres, kurs=potwierdzenie.kurs)
    else:
        limit = limit_przychodow_zl(okres, kurs=potwierdzenie.kurs)
    przychod = przychod_podatkowy_narastajaco(conn, okres=okres, na_dzien=na_dzien)
    # Ponad limit 9% przestaje obowiązywać i cała podstawa idzie 19% (art. 19 ust. 1 pkt 1), więc zyski
    # kapitałowe nie wymagają rozdzielenia źródeł.
    if przychod > limit:
        return rejestr_regul.wartosc(rejestr_regul.CIT_STAWKA_PODSTAWOWA, na_dzien)
    # W limicie 9% dotyczy przychodów innych niż z zysków kapitałowych (art. 19 ust. 1 pkt 2), a program ich
    # nie rozdziela, więc odmawia.
    if potwierdzenie.zyski_kapitalowe:
        raise PodatkiError(
            f"Okres „{okres.nazwa}” ma zyski kapitałowe. Art. 19 ust. 1 pkt 2 stosuje 9 % tylko do przychodów "
            "innych niż z zysków kapitałowych, a program nie rozdziela tych źródeł. Liczenie 19 % na całą "
            "podstawę mogłoby zawyżyć podatek, więc program nie liczy zaliczki ani zeznania CIT-8. "
            "CO ZROBIĆ: policz podatek poza programem albo, jeśli pomyłką było „tak”, popraw warunki "
            "poleceniem `cit stawka potwierdz`.",
            kod="podatki.cit_zyski_kapitalowe",
        )
    return rejestr_regul.wartosc(rejestr_regul.CIT_STAWKA_OBNIZONA, na_dzien)


def _ostatni_dzien_miesiaca(rok: int, miesiac: int) -> date:
    return date(
        rok + 1 if miesiac == 12 else rok,
        1 if miesiac == 12 else miesiac + 1,
        1,
    ) - date.resolution


def miesiace_zaliczek(
    okres: OkresObrotowy, czestotliwosc: CzestotliwoscZaliczek
) -> tuple[str, ...]:
    """Miesiące ('YYYY-MM'), za które okres płaci zaliczkę.

    Kwartał to kwartał roku KALENDARZOWEGO (art. 25 ust. 1b ustawy o CIT),
    więc granice kwartałów leżą w marcu, czerwcu, wrześniu i grudniu, także
    wtedy, gdy rok podatkowy spółki zaczyna się w innym miesiącu. Pierwszy
    kwartał okresu zaczętego w maju kończy się więc w czerwcu.

    Ostatni, niepełny kwartał ZOSTAJE na liście, bo okres kończy się
    rozliczeniem rocznym i miesiąc końcowy jest granicą, do której liczy
    się dochód, niezależnie od tego, ile miesięcy zebrało się od
    poprzedniej zaliczki."""
    miesiace: list[str] = []
    rok, miesiac = okres.data_od.year, okres.data_od.month
    while (rok, miesiac) <= (okres.data_do.year, okres.data_do.month):
        koniec = _ostatni_dzien_miesiaca(rok, miesiac)
        ostatni = koniec >= okres.data_do
        koniec_kwartalu = miesiac % 3 == 0
        if czestotliwosc == "miesieczna" or koniec_kwartalu or ostatni:
            miesiace.append(f"{rok:04d}-{miesiac:02d}")
        rok, miesiac = (rok + 1, 1) if miesiac == 12 else (rok, miesiac + 1)
    return tuple(miesiace)


@dataclass(frozen=True)
class Zaliczka:
    """Zaliczka CIT za jeden okres rozliczeniowy, narastająco."""

    miesiac: str
    dochod: DochodPodatkowy
    stawka: Decimal
    status_podatnika: StatusPodatnika
    #: Podatek narastająco od początku okresu, przed odjęciem wpłat.
    podatek_narastajaco: Decimal
    #: Zaliczki FAKTYCZNIE zapłacone za miesiące tego okresu do tego
    #: miesiąca włącznie — `podatki.wplaty`, rodzaj `zaliczka_cit`.
    zaplacono: Decimal
    wersja_regul: str
    #: Próg z art. 25 ust. 18 obowiązujący tego dnia, albo `None`, gdy reguła
    #: jeszcze nie obowiązuje — wtedy nie ma zwolnienia z wpłaty.
    prog_nie_wplacania: Decimal | None = None
    #: Zwolnienie z zaliczek na starcie (art. 25 ust. 11–16): odpowiedź człowieka
    #: „korzysta” za rok okresu. Zaliczki tego roku są zerem.
    zwolniona_z_zaliczek: bool = False
    #: Strata z lat ubiegłych odliczona w roku okresu (`_odliczenie_straty`), już odjęta od podstawy zaliczki.
    odliczenie_straty: Decimal = Decimal("0")

    @property
    def podstawa(self) -> Decimal:
        return podstawa_opodatkowania(self.dochod.dochod - self.odliczenie_straty)

    def naleznosc_za_miesiac(self, podatek_poprzedni: Decimal) -> Decimal:
        """Zaliczka należna za okres tej zaliczki, bez odjęcia wpłat: podatek narastająco do `miesiac` minus
        `podatek_poprzedni` (podatek narastająco do końca poprzedniej zaliczki, patrz
        `podatek_do_poprzedniej_zaliczki`), nie mniej niż zero. Przy zaliczkach miesięcznych to jeden miesiąc, przy
        kwartalnych cały kwartał (zaliczka za trzy miesiące). `do_zaplaty` odejmuje wpłaty, więc po zapłaceniu
        zaliczki wynosi zero; szacunek miesiąca otwartego potrzebuje kwoty należnej, nie reszty."""
        if self.zwolniona_z_zaliczek:
            return Decimal("0")
        return max(self.podatek_narastajaco - podatek_poprzedni, Decimal("0"))

    def nalezna_za_miesiac(self, zaplacono_przed: Decimal) -> Decimal:
        """Zaliczka należna za ten miesiąc, gdy przed nią wpłacono `zaplacono_przed`
        (wpłaty za miesiące okresu wcześniejsze niż `miesiac`). Nigdy ujemna — nadpłata
        rozlicza się w kolejnych miesiącach albo w zeznaniu rocznym, a nie ujemną zaliczką
        (wzorzec `podatki.deklaracja.wylicz_narastajaco`).

        Różnica do progu z art. 25 ust. 18 nie jest wpłacana, gdy nie przekracza progu.
        Porównanie idzie do różnicy NARASTAJĄCO, więc niewpłacona kwota wraca w następnym
        miesiącu razem z nową zaliczką.

        Przy zwolnieniu z zaliczek na starcie zaliczka wynosi zero w całym roku."""
        if self.zwolniona_z_zaliczek:
            return Decimal("0")
        roznica = max(self.podatek_narastajaco - zaplacono_przed, Decimal("0"))
        if self.prog_nie_wplacania is not None and roznica <= self.prog_nie_wplacania:
            return Decimal("0")
        return roznica

    @property
    def do_zaplaty(self) -> Decimal:
        """Kwota, która zostaje do wpłaty za ten miesiąc PO wpłatach do tego miesiąca włącznie
        (`zaplacono`). Ten sam wzór co `nalezna_za_miesiac`, tylko z wpłatami tego miesiąca
        odjętymi; kwota należna przed wpłatą tego miesiąca to `nalezna_za_miesiac(zaplacono - wplacono_w_miesiacu)`."""
        return self.nalezna_za_miesiac(self.zaplacono)


def _rrrr_mm(dzien: date) -> str:
    return f"{dzien.year:04d}-{dzien.month:02d}"


def _miesiace_od_do(od_miesiaca: str, do_miesiaca: str) -> list[str]:
    """Miesiące ('RRRR-MM') od `od_miesiaca` do `do_miesiaca` włącznie."""
    indeks = int(od_miesiaca[:4]) * 12 + int(od_miesiaca[5:7]) - 1
    koniec = int(do_miesiaca[:4]) * 12 + int(do_miesiaca[5:7]) - 1
    return [f"{i // 12:04d}-{i % 12 + 1:02d}" for i in range(indeks, koniec + 1)]


def _wymagaj_okresu_wplat_na_granicy(
    conn: sqlite3.Connection, *, od_miesiaca: str, do_miesiaca: str
) -> None:
    """Odmowa, gdy zaliczka CIT za miesiąc dzielący granicę okresów nie wskazuje okresu.

    Wpłata ma tylko miesiąc RRRR-MM, a granica wypada w jego środku, więc nie wiadomo, który
    okres ją rozlicza. Program nie liczy jej ani do jednego, ani do obu. Wskazanie okresu zdejmuje
    odmowę: wtedy wpłata liczy się tylko do wskazanego okresu (`wplaty.suma_zaplacona_za_okresy_do`).
    Odmowa wskazuje polecenie, które wskazanie robi."""
    for miesiac in _miesiace_od_do(od_miesiaca, do_miesiaca):
        okresy = ksiegi_model.okresy_miesiaca(conn, miesiac)
        if len(okresy) < 2:
            continue
        wplata_id = wplaty.wplata_bez_okresu_cit(conn, miesiac=miesiac)
        if wplata_id is None:
            continue
        opis = " albo ".join(f"nr {o.id} („{o.nazwa}”)" for o in okresy)
        raise NieprawidloweDaneError(
            f"Wpłata CIT nr {wplata_id} za {miesiac} nie wskazuje okresu, a miesiąc dzieli granicę "
            f"okresów: {opis}. Program nie zgaduje, do którego okresu ona należy, więc zaliczki "
            "i ewidencja CIT obejmujące ten miesiąc są wstrzymane. CO ZROBIĆ: wskaż okres "
            f"poleceniem `podatki wplata uzupelnij-okres --id {wplata_id} --okres-obrotowy N`, gdzie N "
            f"to numer okresu: {opis}.",
            kod=wplaty.KOD_WPLATA_NA_GRANICY,
        )


def _odliczenie_straty(conn: sqlite3.Connection, rok: int) -> Decimal:
    """Suma straty z lat ubiegłych odliczonej w `rok` (tabela strat CIT)."""
    return sum(
        (kwota for _strata, kwota, _wczesniej in cit_straty.odliczenia_roku(conn, rok)),
        Decimal("0"),
    )


def podatek_do_poprzedniej_zaliczki(
    conn: sqlite3.Connection, *, okres: OkresObrotowy, miesiac: str | None, stawka: Decimal
) -> Decimal:
    """Podatek narastająco do końca `miesiac` w tym samym okresie, czyli poprzedniej zaliczki. `None`, gdy przed
    bieżącą zaliczką nie ma wcześniejszego miesiąca zaliczkowego: narastanie zaczyna się od początku okresu, więc zero."""
    if miesiac is None:
        return Decimal("0")
    rok, mies = int(miesiac[:4]), int(miesiac[5:7])
    koniec = _ostatni_dzien_miesiaca(rok, mies)
    dochod = dochod_podatkowy(conn, okres=okres, na_dzien=koniec)
    dochod.sprawdz()
    odliczenie = _odliczenie_straty(conn, okres.data_do.year)
    return podatek(podstawa_opodatkowania(dochod.dochod - odliczenie), stawka=stawka)


def zaliczka(
    conn: sqlite3.Connection,
    *,
    okres: OkresObrotowy,
    miesiac: str,
    poczatek_dzialalnosci: date | None,
) -> Zaliczka:
    """Zaliczka CIT narastająco za miesiące od początku okresu do
    `miesiac` ('YYYY-MM') włącznie.

    ODEJMUJE ZALICZKI ZAPŁACONE, nie należne, i to jest ta sama decyzja,
    co przy PIT: pusty rejestr wpłat znaczy
    „nie zapłacono". Odjęcie zaliczek NALEŻNYCH schowałoby zaległość —
    program pokazywałby zaliczkę bieżącą jako zapłaconą, mimo że
    pieniądze nie wyszły. Błąd w stronę „zapłać drugi raz" widać od
    razu; błąd w stronę „już zapłacone" wychodzi przy kontroli.

    Zaliczki zapłacone liczone są PER OKRES (`suma_zaplacona_za_okresy_do`),
    a nie po dacie przelewu: zaliczka za grudzień jest płatna w roku
    następnym i mimo to należy do rozliczenia roku, którego dotyczy."""
    # Miesiąc po końcu okresu nie należy do niego: przycięcie do `data_do` liczyłoby zaliczkę na koniec okresu,
    # a wpłaty bez okresu wzięłyby też wpłaty następnego roku. Okres kończący się w środku miesiąca przycina się.
    if miesiac > _rrrr_mm(okres.data_do):
        raise NieprawidloweDaneError(
            f"Miesiąc {miesiac} jest po końcu okresu obrotowego {okres.data_od.isoformat()} – "
            f"{okres.data_do.isoformat()}, więc zaliczka za ten miesiąc do niego nie należy. Zaliczkę liczy się "
            "w okresie, do którego należy jej miesiąc.",
            kod="podatki.cit_miesiac_poza_okresem",
        )
    koniec = _ostatni_dzien_miesiaca(int(miesiac[:4]), int(miesiac[5:7]))
    na_dzien = min(koniec, okres.data_do)
    _wymagaj_dzien_w_okresie(okres, na_dzien)
    _wymagaj_okresu_wplat_na_granicy(
        conn, od_miesiaca=_rrrr_mm(okres.data_od), do_miesiaca=miesiac
    )

    karta = profil(conn, na_dzien)
    stawka = stawka_cit(
        conn,
        okres=okres,
        karta=karta,
        na_dzien=na_dzien,
        poczatek_dzialalnosci=poczatek_dzialalnosci,
        zaliczka=True,
    )
    dochod = dochod_podatkowy(conn, okres=okres, na_dzien=na_dzien)
    dochod.sprawdz()
    odliczenie = _odliczenie_straty(conn, okres.data_do.year)

    return Zaliczka(
        miesiac=miesiac,
        dochod=dochod,
        stawka=stawka,
        status_podatnika=karta.status_podatnika,
        podatek_narastajaco=podatek(
            podstawa_opodatkowania(dochod.dochod - odliczenie), stawka=stawka
        ),
        odliczenie_straty=odliczenie,
        zaplacono=wplaty.suma_zaplacona_za_okresy_do(
            conn,
            rodzaj=wplaty.RODZAJ_ZALICZKA_CIT,
            rok=okres.data_od.year,
            od_miesiaca=f"{okres.data_od.year:04d}-{okres.data_od.month:02d}",
            do_miesiaca=miesiac,
            okres_obrotowy_id=okres.id,
        ),
        wersja_regul=rejestr_regul.wersja_regul_cit(na_dzien),
        prog_nie_wplacania=_prog_nie_wplacania(na_dzien),
        # Odpowiedzi CIT-8 idą pod rokiem końca okresu, tak jak `uslugi/cit8.py::_okres_roku` (okres 2026-07 do 2027-06 to rok 2027).
        zwolniona_z_zaliczek=cit8_odpowiedzi.zwolnienie_z_zaliczek(conn, rok=okres.data_do.year),
    )


def miesiace_do_zaksiegowania(
    conn: sqlite3.Connection, *, okres: OkresObrotowy, na_dzien: date
) -> tuple[str, ...]:
    """Miesiące od początku okresu do `na_dzien` włącznie, w których składnik ma ratę bilansową
    (czyli odpis da się jeszcze zaksięgować), a odpisu nie ma w księgach. Miesiąc po końcu planu
    bilansowego nie jest na liście: nie ma czego zaksięgować, więc jego koszt podatkowy wchodzi do
    korekty już teraz (patrz `korekty_amortyzacji`). Tylko informacja dla człowieka: taki miesiąc nie zmienia
    dochodu, dopóki nie zostanie zaksięgowany."""
    od = f"{okres.data_od.year:04d}-{okres.data_od.month:02d}"
    granica = f"{na_dzien.year:04d}-{na_dzien.month:02d}"
    miesiace: set[str] = set()
    for (skladnik_id,) in conn.execute("SELECT id FROM srodek_trwaly").fetchall():
        for rata in ksiegi_amortyzacja.plan_amortyzacji(conn, int(skladnik_id)):
            if od <= rata.miesiac <= granica and not rata.zaksiegowany and rata.kwota_bilansowa != 0:
                miesiace.add(rata.miesiac)
    return tuple(sorted(miesiace))


def _prog_nie_wplacania(na_dzien: date) -> Decimal | None:
    """Próg z art. 25 ust. 18 obowiązujący tego dnia, albo `None`.

    Brak reguły nie jest błędem: przed oknem reguły program po prostu nie
    daje zwolnienia z wpłaty, a zaliczka liczy się jak dotąd."""
    for regula in rejestr_regul.obowiazujace(na_dzien):
        if regula.klucz == rejestr_regul.CIT_PROG_NIE_WPLACANIA_ZALICZKI:
            return regula.wartosc
    return None


# ---------------------------------------------------------------------
# Zestawienie roczne — dane do CIT-8
# ---------------------------------------------------------------------


@dataclass(frozen=True)
class EwidencjaRoczna:
    """Dane do CIT-8 za cały okres obrotowy.

    To NIE JEST deklaracja i nie udaje deklaracji: nie ma numerów pól
    formularza, wariantu ani nagłówka urzędu. Jest zestawieniem liczb, z
    których deklarację wypełnia człowiek — macierz generatora nie
    zamawia, a generator zbudowany bez czego go zweryfikować byłby
    dokumentem składanym na podstawie kodu, którego nikt nie sprawdził."""

    okres: OkresObrotowy
    status_podatnika: StatusPodatnika
    czestotliwosc_zaliczek: CzestotliwoscZaliczek
    podstawa_statusu: str
    stawka: Decimal
    dochod: DochodPodatkowy
    zaliczki_zaplacone: Decimal
    wersja_regul: str
    #: Odliczona strata z lat ubiegłych (art. 7 ust. 5) za rok zeznania; zero, gdy jej nie ma.
    odliczenie_straty: Decimal = Decimal("0")

    @property
    def podstawa_opodatkowania(self) -> Decimal:
        return podstawa_opodatkowania(self.dochod.dochod - self.odliczenie_straty)

    @property
    def podatek_nalezny(self) -> Decimal:
        return podatek(self.podstawa_opodatkowania, stawka=self.stawka)

    @property
    def strata_podatkowa(self) -> Decimal:
        """Strata roku jako liczba DODATNIA albo zero.

        wykazywana osobno, mimo że podstawa opodatkowania jest wtedy
        zerem: strata jest wielkością, którą deklaracja pokazuje i którą
        odlicza się w latach następnych. Odliczenie straty z lat ubiegłych
        prowadzi tabela strat CIT (`cit_straty.odliczenia_roku`), nie ta właściwość."""
        return max(-self.dochod.dochod, Decimal("0"))

    @property
    def do_zaplaty(self) -> Decimal:
        """Dopłata podatku po rozliczeniu zaliczek; zero, gdy nadpłata."""
        return max(self.podatek_nalezny - self.zaliczki_zaplacone, Decimal("0"))

    @property
    def nadplata(self) -> Decimal:
        """Nadpłata; zero, gdy trzeba dopłacić.

        Dwie osobne właściwości zamiast jednej liczby ze znakiem, bo
        „−1 200 zł do zapłaty" na wydruku czyta się dokładnie tak samo
        jak dopłata, tylko z myślnikiem, którego łatwo nie zauważyć."""
        return max(self.zaliczki_zaplacone - self.podatek_nalezny, Decimal("0"))


def ewidencja_roczna(
    conn: sqlite3.Connection,
    *,
    okres: OkresObrotowy,
    poczatek_dzialalnosci: date | None,
) -> EwidencjaRoczna:
    """Zestawienie danych do CIT-8 za cały okres obrotowy."""
    _wymagaj_okresu_wplat_na_granicy(
        conn, od_miesiaca=_rrrr_mm(okres.data_od), do_miesiaca=_rrrr_mm(okres.data_do)
    )
    karta = profil(conn, okres.data_do)
    stawka = stawka_cit(
        conn,
        okres=okres,
        karta=karta,
        na_dzien=okres.data_do,
        poczatek_dzialalnosci=poczatek_dzialalnosci,
        zaliczka=False,
    )
    dochod = dochod_podatkowy(conn, okres=okres)
    try:
        dochod.sprawdz()
    except AssertionError as blad:
        # Odmowa kotwicy to błąd programu z komunikatem, a nie ślad stosu: wołający pokazuje go pod odbiorcę.
        raise PodatkiError(str(blad), kod="podatki.cit_kotwica_niezgodna") from blad
    ostatni = f"{okres.data_do.year:04d}-{okres.data_do.month:02d}"
    odliczenie = _odliczenie_straty(conn, okres.data_do.year)
    return EwidencjaRoczna(
        okres=okres,
        status_podatnika=karta.status_podatnika,
        czestotliwosc_zaliczek=karta.czestotliwosc_zaliczek,
        podstawa_statusu=karta.podstawa,
        stawka=stawka,
        dochod=dochod,
        zaliczki_zaplacone=wplaty.suma_zaplacona_za_okresy_do(
            conn,
            rodzaj=wplaty.RODZAJ_ZALICZKA_CIT,
            rok=okres.data_od.year,
            od_miesiaca=f"{okres.data_od.year:04d}-{okres.data_od.month:02d}",
            do_miesiaca=ostatni,
            okres_obrotowy_id=okres.id,
        ),
        wersja_regul=rejestr_regul.wersja_regul_cit(okres.data_do),
        odliczenie_straty=odliczenie,
    )


#: Nagłówek wydruku ewidencji CIT. Trzy kolumny: pozycja (klucz
#: techniczny, stały), tytuł (zdanie dla człowieka) i kwota.
POLA_EWIDENCJI: tuple[str, ...] = ("pozycja", "tytul", "kwota")


def wiersze_ewidencji(ewidencja: EwidencjaRoczna) -> tuple[tuple[str, str, str], ...]:
    """Zestawienie jako gotowe wiersze — dla CLI, dla okna i dla CSV.

    Rendering trzymany w module domenowym, a nie w `__main__`, z tego
    samego powodu, co `rejestr_regul.raport_gotowosci`: to jest treść
    pod odbiorcę i chce się ją dać przetestować bez odpalania całego
    CLI.

    KAŻDA KOREKTA MA WŁASNY WIERSZ. Zestawienie z samą sumą korekt
    byłoby zestawieniem, którego nie da się sprawdzić — a cała wartość
    tego dokumentu polega na tym, że da się przejść od wyniku ksiąg do
    dochodu podatkowego pozycja po pozycji."""

    def kwota(wartosc: Decimal) -> str:
        return f"{wartosc:.2f}"

    wiersze: list[tuple[str, str, str]] = [
        (
            "WYNIK_RACHUNKOWY",
            "Wynik finansowy brutto z ksiąg rachunkowych",
            kwota(ewidencja.dochod.wynik_rachunkowy),
        )
    ]
    for numer, korekta in enumerate(ewidencja.dochod.korekty, start=1):
        znak = "+" if korekta.kierunek == "zwieksza" else "-"
        zrodlo = (
            "wpis" if korekta.roznica_id is not None else "wyliczone z kartoteki"
        )
        wiersze.append(
            (
                f"KOREKTA_{numer:03d}",
                f"{znak} [{korekta.rodzaj}] {korekta.opis} "
                f"({zrodlo}; {korekta.podstawa_prawna})",
                kwota(korekta.kwota),
            )
        )
    wiersze.extend(
        [
            (
                "SUMA_KOREKT",
                "Razem korekty (ze znakiem)",
                kwota(ewidencja.dochod.suma_korekt),
            ),
            (
                "DOCHOD",
                "Dochód (strata) podatkowy",
                kwota(ewidencja.dochod.dochod),
            ),
            (
                "STRATA",
                "Strata podatkowa roku (do odliczenia w latach następnych)",
                kwota(ewidencja.strata_podatkowa),
            ),
            (
                "ODLICZENIE_STRATY",
                "Odliczenie straty z lat ubiegłych (art. 7 ust. 5, z tabeli strat CIT)",
                kwota(ewidencja.odliczenie_straty),
            ),
            (
                "PODSTAWA",
                "Podstawa opodatkowania (pełne złote)",
                kwota(ewidencja.podstawa_opodatkowania),
            ),
            (
                "STAWKA",
                f"Stawka CIT — status podatnika: {ewidencja.status_podatnika} "
                f"({ewidencja.podstawa_statusu})",
                f"{ewidencja.stawka}",
            ),
            (
                "PODATEK",
                "Podatek należny za rok podatkowy",
                kwota(ewidencja.podatek_nalezny),
            ),
            (
                "ZALICZKI",
                "Zaliczki FAKTYCZNIE zapłacone (pusty rejestr znaczy "
                "„nie zapłacono”)",
                kwota(ewidencja.zaliczki_zaplacone),
            ),
            ("DO_ZAPLATY", "Do zapłaty", kwota(ewidencja.do_zaplaty)),
            ("NADPLATA", "Nadpłata", kwota(ewidencja.nadplata)),
            ("WERSJA_REGUL", "Wersja reguł CIT użytych do wyliczenia", ewidencja.wersja_regul),
        ]
    )
    return tuple(wiersze)


__all__ = [
    "CZESTOTLIWOSCI_ZALICZEK",
    "POLA_EWIDENCJI",
    "RODZAJE_ROZNIC",
    "RODZAJ_AMORTYZACJA",
    "STATUSY_PODATNIKA",
    "CzestotliwoscZaliczek",
    "DochodPodatkowy",
    "EwidencjaRoczna",
    "Kierunek",
    "KorektaDochodu",
    "NieprawidloweDaneError",
    "OpisRodzaju",
    "PodatkiError",
    "ProfilCit",
    "RodzajRoznicy",
    "RoznicaPodatkowa",
    "StatusPodatnika",
    "Zaliczka",
    "dochod_podatkowy",
    "ewidencja_roczna",
    "historia_profili",
    "korekty_amortyzacji",
    "miesiace_do_zaksiegowania",
    "miesiace_zaliczek",
    "podatek",
    "podatek_do_poprzedniej_zaliczki",
    "podstawa_opodatkowania",
    "profil",
    "profil_lub_brak",
    "roznice",
    "ustal_profil",
    "usun_roznice",
    "wiersze_ewidencji",
    "wynik_rachunkowy",
    "zaliczka",
    "zapisz_roznice",
]
