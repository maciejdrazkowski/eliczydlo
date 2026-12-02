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
* **Nie prowadzi odliczenia straty z lat ubiegłych.** `[WIEDZA]` strata
  podatkowa podlega odliczeniu w latach następnych, ale program nie ma
  skąd wziąć strat sprzed swojego pierwszego roku i nie zgaduje ich
  zerem po cichu: `EwidencjaRoczna` wypisuje stratę roku osobnym
  wierszem i mówi wprost, że odliczenia nie prowadzi.
* **Nie sprawdza statusu małego podatnika.** Limit jest wyrażony w euro
  i przeliczany kursem NBP, a program nie zna przychodu spółki za rok
  poprzedni. Status wpisuje człowiek do `profil_cit` razem z podstawą,
  z której go ma — patrz komentarz przy `CIT_STAWKA_OBNIZONA` w
  `podatki/rejestr_regul.py`.
* **Nie wie o formach prawnych.** Odmowa dla jednoosobowej działalności
  mieszka w warstwie usług (`uslugi.cit.wymagaj_cit`), decyzja.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal, TypeVar

from eliczydlo.core import db, dziennik as core_dziennik
from eliczydlo.core.transakcja import transakcja
from eliczydlo.ksiegi import amortyzacja as ksiegi_amortyzacja
from eliczydlo.ksiegi import zamkniecie as ksiegi_zamkniecie
from eliczydlo.ksiegi.model import OkresObrotowy, na_grosze, z_groszy
from eliczydlo.podatki import rejestr_regul, wplaty

_ZLOTY = Decimal("1")
_KONIEC_SWIATA = "9999-12-31"

StatusPodatnika = Literal["maly", "rozpoczynajacy", "pozostaly"]
CzestotliwoscZaliczek = Literal["miesieczna", "kwartalna"]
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
)
CZESTOTLIWOSCI_ZALICZEK: tuple[CzestotliwoscZaliczek, ...] = (
    "miesieczna",
    "kwartalna",
)

#: Rodzaj korekty amortyzacyjnej. NIE MA GO w `CHECK` migracji 0037 i to
#: jest celowe: ten rodzaj nigdy nie powstaje jako wiersz ewidencji, bo
#: jest wyliczany z kartoteki środka trwałego. Nazwa stoi tu, bo
#: zestawienie i wydruk muszą go jakoś nazwać.
RODZAJ_AMORTYZACJA = "amortyzacja"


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


class ProfilCitNieustalonyError(RuntimeError):
    """Dla wskazanego dnia nie ma kartoteki podatkowej spółki.

    Odmowa, a nie stawka domyślna. 9% i 19% różnią się o ponad połowę
    podatku, a wybór między nimi zależy od faktu, którego program nie
    zna (przychód roku poprzedniego wobec limitu małego podatnika).
    Stawka przyjęta domyślnie byłaby zgadywaniem tego faktu — i w
    jedną, tańszą stronę."""


class RoznicaNieznanaError(RuntimeError):
    """Nie ma wiersza ewidencji różnic o tym identyfikatorze."""


class NieprawidlowaRoznicaError(ValueError):
    """Wpisu nie da się zapisać — komunikat pisany pod odbiorcę w oknie
    albo terminalu (co jest nie tak z WPISANĄ WARTOŚCIĄ)."""


class DzienPozaOkresemError(ValueError):
    """Dzień, na który pytamy o dochód, leży poza okresem obrotowym.

    Odmowa, nie przycięcie do granicy: dochód narastająco „do dnia
    spoza okresu" albo pomija część roku, albo wciąga rok następny, a
    obie odpowiedzi wyglądają jak liczba."""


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
        raise ProfilCitNieustalonyError(
            f"Na dzień {na_dzien.isoformat()} nie ma kartoteki podatkowej "
            "spółki, więc nie wiadomo, czy podatek liczy się stawką 9% czy "
            "19%. Program nie wybiera stawki za spółkę: status małego "
            "podatnika zależy od przychodu roku poprzedniego, którego ta "
            "baza nie zna. Zapisz kartotekę poleceniem `cit profil ustal`."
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
        raise NieprawidlowaRoznicaError(
            "Kartoteka podatkowa wymaga podstawy: skąd wiadomo, że spółka ma "
            "taki status. Wpis bez podstawy jest cudzą pamięcią, nie "
            "ustaleniem — a to jest pierwsza rzecz, o którą pyta kontrola "
            "przy stawce 9%."
        )
    with transakcja(conn):
        conn.row_factory = sqlite3.Row
        otwarty = conn.execute(
            "SELECT id, obowiazuje_od FROM profil_cit WHERE obowiazuje_do IS NULL"
        ).fetchone()
        if otwarty is not None:
            poprzedni_od = date.fromisoformat(str(otwarty["obowiazuje_od"]))
            if poprzedni_od >= obowiazuje_od:
                raise NieprawidlowaRoznicaError(
                    f"Otwarta kartoteka podatkowa obowiązuje od "
                    f"{poprzedni_od.isoformat()}, czyli nie wcześniej niż nowa "
                    f"({obowiazuje_od.isoformat()}). Nowa zaczyna się PO "
                    "poprzedniej — inaczej nie dałoby się rozstrzygnąć, która "
                    "obowiązuje w dniach wspólnych."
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

    @property
    def kierunek(self) -> Kierunek:
        return RODZAJE_ROZNIC[self.rodzaj].kierunek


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
        raise NieprawidlowaRoznicaError(
            "Korekta dochodu wymaga opisu — czego dotyczy. Wiersz bez opisu "
            "jest liczbą dopisaną do dochodu bez powodu."
        )
    if not podstawa_prawna.strip():
        raise NieprawidlowaRoznicaError(
            "Korekta dochodu wymaga podstawy prawnej. To jest pierwszy "
            "wiersz, o który zapyta kontrola, i program nie wpisze go za "
            "księgowego."
        )
    if rodzaj not in RODZAJE_ROZNIC:
        raise NieprawidlowaRoznicaError(
            f"Nieznany rodzaj różnicy „{rodzaj}”. Dopuszczalne: "
            + ", ".join(RODZAJE_ROZNIC)
            + "."
        )
    if kwota <= 0:
        raise NieprawidlowaRoznicaError(
            f"Kwota korekty musi być dodatnia, podano {kwota} zł. Kierunek "
            "korekty bierze się z jej RODZAJU, nie ze znaku kwoty — minus "
            "odwróciłby korektę po cichu."
        )
    grosze = na_grosze(kwota)

    with transakcja(conn):
        cur = conn.execute(
            """
            INSERT INTO roznica_podatkowa (
                okres_id, data_ujecia, rodzaj, kwota_grosze, opis,
                podstawa_prawna, dekret_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                okres_id,
                data_ujecia.isoformat(),
                rodzaj,
                grosze,
                opis.strip(),
                podstawa_prawna.strip(),
                dekret_id,
            ),
        )
        roznica_id = db.wymagany_lastrowid(cur)
        core_dziennik.zapisz(
            conn,
            operacja="zapis_roznicy_podatkowej",
            encja="roznica_podatkowa",
            encja_id=roznica_id,
            dane_po={
                "okres_id": okres_id,
                "data_ujecia": data_ujecia.isoformat(),
                "rodzaj": rodzaj,
                "kwota": str(kwota),
                "opis": opis.strip(),
                "podstawa_prawna": podstawa_prawna.strip(),
            },
        )
    return roznica_id


def usun_roznice(conn: sqlite3.Connection, roznica_id: int) -> None:
    """Usuwa wpis ewidencji różnic.

    Wolno USUNĄĆ, a nie trzeba stornować — z tego samego powodu, co w
    `podatki.wplaty.usun`: to jest rejestr podatkowy pomocniczy, nie
    księga rachunkowa. Pomyłka w kwocie NKUP jest błędem zapisu, a nie
    zdarzeniem gospodarczym, które trzeba zachować w historii; sama
    księga pozostaje nietknięta i dopisywalna.

    Granicą jest ZAMKNIĘCIE OKRESU, nie ten kod: po zamknięciu usunięcie
    odbija się o wyzwalacz migracji 0037, bo dochód roku zamkniętego
    wszedł już do zeznania.

    Brak wiersza o tym `id` jest błędem, nie cichym powodzeniem —
    inaczej literówka w numerze wyglądałaby jak udane usunięcie."""
    with transakcja(conn):
        kursor = conn.execute(
            "DELETE FROM roznica_podatkowa WHERE id = ?", (roznica_id,)
        )
        if kursor.rowcount == 0:
            raise RoznicaNieznanaError(
                f"Nie ma korekty dochodu o numerze {roznica_id} — nic nie usunięto."
            )
        core_dziennik.zapisz(
            conn,
            operacja="usuniecie_roznicy_podatkowej",
            encja="roznica_podatkowa",
            encja_id=roznica_id,
            dane_przed={"id": roznica_id},
        )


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
        raise DzienPozaOkresemError(
            f"Dzień {na_dzien.isoformat()} leży poza okresem obrotowym "
            f"„{okres.nazwa}” ({okres.data_od.isoformat()} – "
            f"{okres.data_do.isoformat()}). Dochód narastająco liczony na "
            "dzień spoza okresu albo pomija część roku, albo wciąga rok "
            "następny — obie odpowiedzi wyglądają jak liczba, więc program "
            "odmawia zamiast którąś podać."
        )


def wynik_rachunkowy(
    conn: sqlite3.Connection, *, okres: OkresObrotowy, na_dzien: date
) -> Decimal:
    """Wynik finansowy okresu narastająco do dnia włącznie; dodatni = zysk.

    DWA ŹRÓDŁA, i to nie jest nadmiarowość — to jest jedyny sposób, żeby
    ta funkcja nie kłamała po zamknięciu okresu. Zamknięcie przeksięgowuje
    konta wynikowe na 860 dekretem datowanym OSTATNIM DNIEM OKRESU
    (`ksiegi.zamkniecie.przeksieguj_wynik`), więc od tego dnia salda
    wynikowe są zerowe. Liczone z sald po zamknięciu dałyby wynik ZERO —
    liczbę fałszywą, a wyglądającą jak spółka bez obrotów.

    Dlatego: okres zamknięty i pytanie o jego ostatni dzień → wynik z
    PIECZĘCI (`zamkniecie_okresu.wynik_finansowy`). Każdy inny przypadek
    (okres otwarty, albo pytanie o dzień w środku okresu, przed dekretem
    przeksięgowania) → z sald kont wynikowych."""
    _wymagaj_dzien_w_okresie(okres, na_dzien)
    pieczec = ksiegi_zamkniecie.pieczec(conn, okres.id)
    if pieczec is not None and na_dzien >= okres.data_do:
        return Decimal(str(pieczec["wynik_finansowy"]))
    salda = ksiegi_zamkniecie.salda_wynikowe(conn, na_dzien=na_dzien)
    return z_groszy(-sum(saldo for _, saldo in salda))


def korekty_amortyzacji(
    conn: sqlite3.Connection, *, okres: OkresObrotowy, na_dzien: date
) -> tuple[KorektaDochodu, ...]:
    """Różnice między amortyzacją bilansową a podatkową — wyliczone.

    LICZĄ SIĘ WYŁĄCZNIE ODPISY ZAKSIĘGOWANE, i to jest rozstrzygnięcie,
    nie ograniczenie implementacji. Korekta prostuje WYNIK RACHUNKOWY, a
    w wyniku rachunkowym siedzą tylko odpisy, które faktycznie weszły do
    ksiąg. Rata zaplanowana, lecz niezaksięgowana, nie obniżyła wyniku o
    nic — więc nie ma czego prostować. Program nie podstawia jej za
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
    groszy jest nieczytelne, a suma i tak jest tą samą liczbą."""
    _wymagaj_dzien_w_okresie(okres, na_dzien)
    conn.row_factory = sqlite3.Row
    granica = f"{na_dzien.year:04d}-{na_dzien.month:02d}"
    od = f"{okres.data_od.year:04d}-{okres.data_od.month:02d}"
    skladniki = conn.execute(
        """
        SELECT DISTINCT o.srodek_trwaly_id AS id, s.nazwa AS nazwa
          FROM odpis_amortyzacyjny AS o
          JOIN srodek_trwaly AS s ON s.id = o.srodek_trwaly_id
         WHERE o.dekret_id IS NOT NULL
           AND o.miesiac >= ? AND o.miesiac <= ?
         ORDER BY o.srodek_trwaly_id
        """,
        (od, granica),
    ).fetchall()

    korekty: list[KorektaDochodu] = []
    for skladnik in skladniki:
        plan = ksiegi_amortyzacja.plan_amortyzacji(conn, int(skladnik["id"]))
        roznica_groszy = sum(
            na_grosze(rata.roznica)
            for rata in plan
            if rata.zaksiegowany
            and rata.dekret_id is not None
            and od <= rata.miesiac <= granica
        )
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
                    "bilansowego kosztem podatkowym nie jest `[WIEDZA]`"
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

    Kwartał liczony od POCZĄTKU OKRESU, nie od stycznia, i to jest
    konsekwencja decyzji rok podatkowy spółki jest parą dat, a
    pierwszy okres wolno połączyć z rokiem następnym. Kwartał przybity
    do miesięcy 3/6/9/12 opisywałby wyłącznie rok kalendarzowy, a przy
    okresie zaczętym w lipcu wypadałby w środku pierwszego kwartału tej
    spółki.

    Ostatni, niepełny kwartał ZOSTAJE na liście — okres kończy się
    rozliczeniem rocznym i miesiąc końcowy jest granicą, do której liczy
    się dochód, niezależnie od tego, ile miesięcy zebrało się od
    poprzedniej zaliczki."""
    miesiace: list[str] = []
    rok, miesiac = okres.data_od.year, okres.data_od.month
    numer = 0
    while (rok, miesiac) <= (okres.data_do.year, okres.data_do.month):
        numer += 1
        koniec = _ostatni_dzien_miesiaca(rok, miesiac)
        ostatni = koniec >= okres.data_do
        if czestotliwosc == "miesieczna" or numer % 3 == 0 or ostatni:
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

    @property
    def podstawa(self) -> Decimal:
        return podstawa_opodatkowania(self.dochod.dochod)

    @property
    def do_zaplaty(self) -> Decimal:
        """Kwota do wpłaty za ten okres. Nigdy ujemna — nadpłata
        rozlicza się w kolejnych miesiącach albo w zeznaniu rocznym, a
        nie ujemną zaliczką (wzorzec `obliczenia.zaliczka_pit_narastajaco`)."""
        return max(self.podatek_narastajaco - self.zaplacono, Decimal("0"))


def zaliczka(
    conn: sqlite3.Connection, *, okres: OkresObrotowy, miesiac: str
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
    koniec = _ostatni_dzien_miesiaca(int(miesiac[:4]), int(miesiac[5:7]))
    na_dzien = min(koniec, okres.data_do)
    _wymagaj_dzien_w_okresie(okres, na_dzien)

    karta = profil(conn, na_dzien)
    stawka = rejestr_regul.wartosc(karta.klucz_stawki, na_dzien)
    dochod = dochod_podatkowy(conn, okres=okres, na_dzien=na_dzien)
    dochod.sprawdz()

    return Zaliczka(
        miesiac=miesiac,
        dochod=dochod,
        stawka=stawka,
        status_podatnika=karta.status_podatnika,
        podatek_narastajaco=podatek(
            podstawa_opodatkowania(dochod.dochod), stawka=stawka
        ),
        zaplacono=wplaty.suma_zaplacona_za_okresy_do(
            conn,
            rodzaj=wplaty.RODZAJ_ZALICZKA_CIT,
            rok=okres.data_od.year,
            do_miesiaca=miesiac,
        ),
        wersja_regul=rejestr_regul.wersja_regul_cit(na_dzien),
    )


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

    @property
    def podstawa_opodatkowania(self) -> Decimal:
        return podstawa_opodatkowania(self.dochod.dochod)

    @property
    def podatek_nalezny(self) -> Decimal:
        return podatek(self.podstawa_opodatkowania, stawka=self.stawka)

    @property
    def strata_podatkowa(self) -> Decimal:
        """Strata roku jako liczba DODATNIA albo zero.

        Wykazywana osobno, mimo że podstawa opodatkowania jest wtedy
        zerem: strata jest wielkością, którą deklaracja pokazuje i którą
        `[WIEDZA]` odlicza się w latach następnych. Program tego
        odliczenia NIE PROWADZI (patrz docstring modułu) i mówi to
        wprost na wydruku, zamiast milczeć."""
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
    conn: sqlite3.Connection, *, okres: OkresObrotowy
) -> EwidencjaRoczna:
    """Zestawienie danych do CIT-8 za cały okres obrotowy."""
    karta = profil(conn, okres.data_do)
    stawka = rejestr_regul.wartosc(karta.klucz_stawki, okres.data_do)
    dochod = dochod_podatkowy(conn, okres=okres)
    dochod.sprawdz()
    ostatni = f"{okres.data_do.year:04d}-{okres.data_do.month:02d}"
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
            do_miesiaca=ostatni,
        ),
        wersja_regul=rejestr_regul.wersja_regul_cit(okres.data_do),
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
                "Strata podatkowa roku — program NIE prowadzi jej "
                "odliczenia w latach następnych",
                kwota(ewidencja.strata_podatkowa),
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
    "DzienPozaOkresemError",
    "EwidencjaRoczna",
    "Kierunek",
    "KorektaDochodu",
    "NieprawidlowaRoznicaError",
    "OpisRodzaju",
    "ProfilCit",
    "ProfilCitNieustalonyError",
    "RodzajRoznicy",
    "RoznicaNieznanaError",
    "RoznicaPodatkowa",
    "StatusPodatnika",
    "Zaliczka",
    "dochod_podatkowy",
    "ewidencja_roczna",
    "historia_profili",
    "korekty_amortyzacji",
    "miesiace_zaliczek",
    "podatek",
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
