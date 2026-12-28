"""Rezydencja podatkowa odbiorcy wypłat spółki: kartoteka, z której czytają dywidenda, odsetki od
pożyczki wspólnika i zestawienie IFT. Jedyna droga zapisu dla CLI, okna i strony.

Program nie zgaduje rezydencji. Brak wiersza znaczy, że człowiek jeszcze nie odpowiedział, a nie
„Polska”. Kraj to kod z listy ISO 3166-1 alfa-2 zapisanej w `CountryCode.xsd` (plik urzędowy, nie
edytujemy go), bez wartości domyślnej.

Certyfikat rezydencji (data wystawienia i ważność do) nie zmienia wyliczenia podatku: stawka z umowy
o unikaniu podwójnego opodatkowania wymaga decyzji człowieka, więc program pokazuje o tym
ostrzeżenie i liczy stawkę ustawową."""

from __future__ import annotations

import functools
import re
import sqlite3
from dataclasses import dataclass
from datetime import date

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import dziennik
from eliczydlo.core.config import SCHEMATY_XSD_DOMYSLNE, Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.transakcja import transakcja
from eliczydlo.uslugi.ksiegi_dokumenty import prowadzi_ksiegi_handlowe
from eliczydlo.uslugi.wejscie import operacja

KRAJ_POLSKA = "PL"
OSOBY: tuple[str, ...] = ("fizyczna", "prawna")
#: Zdanie na pustą listę rezydencji. CLI wypisuje je zamiast pustej odpowiedzi, okno pokazuje to samo.
ZDANIE_BRAK_REZYDENCJI = "Nie ma wpisanej rezydencji żadnego odbiorcy wypłat."
_PLIK_KODOW_KRAJOW = SCHEMATY_XSD_DOMYSLNE / "CountryCode.xsd"
_RE_KOD_KRAJU = re.compile(r'<enumeration value="([A-Z]{2})"/>')


@functools.cache
def kody_krajow() -> frozenset[str]:
    return frozenset(_RE_KOD_KRAJU.findall(_PLIK_KODOW_KRAJOW.read_text(encoding="utf-8")))


@dataclass(frozen=True)
class Rezydencja:
    """Rezydencja odbiorcy wypłat. Certyfikat występuje razem albo wcale."""

    odbiorca: str
    osoba: str
    kraj: str
    cert_data: date | None
    cert_wazny_do: date | None
    #: Osoba z kartoteki płacowej, której wypłaty idą z umowy zlecenia albo dzieła (`None` bez takiej wypłaty).
    ubezpieczony_id: int | None = None

    @property
    def nierezydent(self) -> bool:
        return self.kraj != KRAJ_POLSKA

    def certyfikat_obejmuje(self, dzien: date) -> bool:
        return (
            self.cert_data is not None
            and self.cert_wazny_do is not None
            and self.cert_data <= dzien <= self.cert_wazny_do
        )


def opis_certyfikatu(rezydencja: Rezydencja) -> str:
    """Krótko, co wpisano o certyfikacie, do wierszy zestawienia i listy rezydencji."""
    if rezydencja.cert_data is None or rezydencja.cert_wazny_do is None:
        return "certyfikat brak"
    return (
        f"certyfikat od {rezydencja.cert_data.isoformat()} do {rezydencja.cert_wazny_do.isoformat()}: "
        "stawkę z umowy ustala człowiek"
    )


def ostrzezenie_certyfikatu(rezydencja: Rezydencja, dzien: date) -> str | None:
    """Informacja przy certyfikacie: program liczy stawkę ustawową, a stawkę z umowy ustala człowiek.
    Gdy certyfikat nie obejmuje dnia wypłaty, o tym też mówi."""
    if rezydencja.cert_data is None or rezydencja.cert_wazny_do is None:
        return None
    if rezydencja.certyfikat_obejmuje(dzien):
        return (
            f"Odbiorca {rezydencja.odbiorca} ma certyfikat rezydencji z kraju {rezydencja.kraj}, ważny w dniu "
            f"wypłaty {dzien.isoformat()}. Stawka z umowy o unikaniu podwójnego opodatkowania wymaga decyzji "
            "człowieka: program liczy ustawową stawkę 19 %."
        )
    return (
        f"Certyfikat rezydencji odbiorcy {rezydencja.odbiorca} (kraj {rezydencja.kraj}, ważny do "
        f"{rezydencja.cert_wazny_do.isoformat()}) nie obejmuje dnia wypłaty {dzien.isoformat()}. Program liczy "
        "ustawową stawkę 19 %; stawkę z umowy ustala człowiek na podstawie aktualnego certyfikatu."
    )


def _odbiorca(tekst: str) -> str:
    odbiorca = tekst.strip()
    if not odbiorca:
        raise NieprawidloweDaneError(
            "Podaj nazwę odbiorcy tak, jak ją wpisano przy wypłacie: po niej program łączy rezydencję z wypłatą.",
            kod="rezydencja.odbiorca",
        )
    return odbiorca


def _kraj(tekst: str) -> str:
    kraj = tekst.strip().upper()
    if not kraj:
        raise NieprawidloweDaneError(
            "Podaj kraj rezydencji podatkowej odbiorcy jako kod ISO, np. PL albo DE. Program nie wpisuje kraju sam.",
            kod="rezydencja.kraj_brak",
        )
    if kraj not in kody_krajow():
        raise NieprawidloweDaneError(
            f"Kraj {tekst.strip()!r} nie jest kodem ISO 3166-1 alfa-2 z listy (np. PL, DE, NL).",
            kod="rezydencja.kraj",
        )
    return kraj


def _osoba(tekst: str) -> str:
    osoba = tekst.strip()
    if osoba not in OSOBY:
        raise NieprawidloweDaneError(
            f"Osoba {tekst.strip()!r} nie jest ani fizyczna, ani prawna: od tego zależy formularz "
            "(IFT-1R dla osoby fizycznej, IFT-2R dla prawnej).",
            kod="rezydencja.osoba",
        )
    return osoba


def ustaw(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    odbiorca: str,
    osoba: str,
    kraj: str,
    cert_data: date | None = None,
    cert_wazny_do: date | None = None,
    ubezpieczony_id: int | None = None,
    odlacz: bool = False,
) -> Rezydencja:
    """Zapisuje albo zmienia rezydencję odbiorcy. Odmowa przed zapisem: zła osoba, kraj spoza listy,
    certyfikat bez pary dat, certyfikat dla Polski, ważność przed wystawieniem, powiązanie z osobą
    z kartoteki, która nie istnieje, nie jest fizyczna, ma inną nazwę albo ma już wpis pod inną nazwą,
    albo gdy nazwa ma już powiązanie z inną osobą albo wpis bez powiązania o innych danych.
    Brak `ubezpieczony_id` nie zdejmuje istniejącego powiązania; zdjęcie jest jawne: `odlacz=True`.
    Brak obu dat certyfikatu przy tej samej osobie i kraju zostawia certyfikat zapisany wcześniej:
    ponowny zapis odbiorcy nie kasuje go po cichu. Zmiana kraju lub osoby daty czyści.
    Wpis bez powiązania z kartoteką (wspólnik) jest tylko dla spółki z o.o.; JDG wpisuje osobę z umowy przez `ubezpieczony_id`."""
    odbiorca_n = _odbiorca(odbiorca)
    osoba_n = _osoba(osoba)
    kraj_n = _kraj(kraj)
    if cert_data is None and cert_wazny_do is None:
        # Certyfikat dotyczy konkretnej osoby i kraju, więc tylko one przenoszą daty z dotychczasowego wpisu.
        dotychczasowy = dla_odbiorcy(conn, odbiorca_n)
        if dotychczasowy is not None and dotychczasowy.osoba == osoba_n and dotychczasowy.kraj == kraj_n:
            cert_data = dotychczasowy.cert_data
            cert_wazny_do = dotychczasowy.cert_wazny_do
    if ubezpieczony_id is None and _powiazanie_odbiorcy(conn, odbiorca_n) is None:
        # JDG nie ma wspólników, więc jej rezydencję odbiorcy wpisuje się przy osobie z kartoteki płacowej (umowa).
        # Bez numeru osoby program nie zgaduje, kogo to dotyczy: odmawia z podaniem, czego brakuje.
        if not prowadzi_ksiegi_handlowe(cfg):
            raise NieprawidloweDaneError(
                "Jednoosobowa działalność nie ma wspólników. Rezydencję odbiorcy wpisuje się przy osobie z umowy: "
                "podaj jej numer z kartoteki płacowej (`--ubezpieczony NR`, numer osoby z `place umowa lista`).",
                kod="rezydencja.ubezpieczony_wymagany",
            )
    if osoba_n == "prawna":
        # Wypłaty zapisane bez rezydencji albo jako osoby fizyczne zostały policzone z PIT. Wpis osoby prawnej
        # nie przelicza ich na CIT, więc zgodność z tym wpisem zostaje odrzucona.
        policzone_z_pit = sum(
            conn.execute(
                f"SELECT COUNT(*) FROM {tabela} WHERE wspolnik = ? "
                "AND (rezydencja_kraj IS NULL OR rezydencja_osoba IS NOT 'prawna')",
                (odbiorca_n,),
            ).fetchone()[0]
            for tabela in ("dywidenda", "odsetki_wspolnika")
        )
        if policzone_z_pit:
            raise NieprawidloweDaneError(
                f"Odbiorca {odbiorca_n!r} ma {policzone_z_pit} wypłat rozliczonych z PIT (bez rezydencji albo jako osoba "
                "fizyczna). Osoba prawna nie może być wpisana do takich wypłat: program ich nie przelicza na CIT.",
                kod="rezydencja.osoba_prawna_wyplaty_z_pit",
            )
    if odlacz and ubezpieczony_id is not None:
        raise NieprawidloweDaneError(
            "Podaj numer osoby albo zdjęcie powiązania (--odlacz), nie oba naraz.",
            kod="rezydencja.ubezpieczony_odlacz",
        )
    obecny = _powiazanie_odbiorcy(conn, odbiorca_n)
    if ubezpieczony_id is not None and obecny is not None and obecny != ubezpieczony_id:
        raise NieprawidloweDaneError(
            f"Ta nazwa jest już powiązana z osobą nr {obecny} z kartoteki. Zdejmij tamto powiązanie "
            "(--odlacz) zanim przypniesz inną osobę.",
            kod="rezydencja.ubezpieczony_inny",
        )
    if ubezpieczony_id is not None and obecny is None:
        # Wpis bez powiązania może być rezydencją innej osoby o tej samej nazwie (np. wspólnika). Przypięcie
        # nie może po cichu zmienić jego kraju: wolno tylko z tymi samymi danymi.
        dotychczasowy = dla_odbiorcy(conn, odbiorca_n)
        if dotychczasowy is not None and (
            dotychczasowy.osoba,
            dotychczasowy.kraj,
            dotychczasowy.cert_data,
            dotychczasowy.cert_wazny_do,
        ) != (osoba_n, kraj_n, cert_data, cert_wazny_do):
            raise NieprawidloweDaneError(
                f"Odbiorca {odbiorca_n!r} ma już rezydencję bez powiązania z kartoteką (kraj "
                f"{dotychczasowy.kraj}). Jeśli to ta sama osoba, wpisz ją z tym samym krajem i certyfikatem; "
                "jeśli inna, program nie prowadzi dwóch wpisów o tej nazwie.",
                kod="rezydencja.ubezpieczony_nadpisanie",
            )
    if odlacz:
        powiazany: int | None = None
    else:
        powiazany = ubezpieczony_id if ubezpieczony_id is not None else obecny
    if powiazany is not None:
        _sprawdz_powiazanie_z_kartoteka(conn, odbiorca_n, osoba_n, powiazany)
    if (cert_data is None) != (cert_wazny_do is None):
        raise NieprawidloweDaneError(
            "Certyfikat rezydencji ma dwie daty: wystawienia i ważności do. Podaj obie albo żadnej.",
            kod="rezydencja.certyfikat_para",
        )
    if cert_data is not None and cert_wazny_do is not None:
        if kraj_n == KRAJ_POLSKA:
            raise NieprawidloweDaneError(
                "Rezydent Polski nie przedstawia certyfikatu rezydencji: zostaw daty certyfikatu puste.",
                kod="rezydencja.certyfikat_polska",
            )
        if cert_wazny_do < cert_data:
            raise NieprawidloweDaneError(
                f"Certyfikat ważny do {cert_wazny_do.isoformat()} wygasa przed wystawieniem "
                f"{cert_data.isoformat()}.",
                kod="rezydencja.certyfikat_daty",
            )
    with operacja(conn, kontekst), transakcja(conn):
        # `powiazany` to podane powiązanie, a bez podania zostaje dotychczasowe; zdjęcie idzie tylko z `odlacz`.
        conn.execute(
            """
            INSERT INTO rezydencja_odbiorcy
                (odbiorca, osoba, kraj, cert_data, cert_wazny_do, ubezpieczony_id)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT (odbiorca) DO UPDATE SET
                osoba = excluded.osoba,
                kraj = excluded.kraj,
                cert_data = excluded.cert_data,
                cert_wazny_do = excluded.cert_wazny_do,
                ubezpieczony_id = excluded.ubezpieczony_id
            """,
            (
                odbiorca_n,
                osoba_n,
                kraj_n,
                None if cert_data is None else cert_data.isoformat(),
                None if cert_wazny_do is None else cert_wazny_do.isoformat(),
                powiazany,
            ),
        )
        zapisana = _z_wiersza(
            tuple(
                conn.execute(
                    f"SELECT {_KOLUMNY} FROM rezydencja_odbiorcy WHERE odbiorca = ?", (odbiorca_n,)
                ).fetchone()
            )
        )
        # Wypłaty zapisane bez rezydencji dostają właśnie wpisaną (odpowiedź na pytanie zestawienia). Wypłaty z
        # zapisaną rezydencją zostają z nią: zmiana kraju nie przenosi ich do innej deklaracji.
        migawka_zapisanej = migawka(zapisana)
        uzupelnione = sum(
            conn.execute(
                f"UPDATE {tabela} SET rezydencja_osoba = ?, rezydencja_kraj = ?, rezydencja_cert_data = ?, "
                "rezydencja_cert_wazny_do = ? WHERE wspolnik = ? AND rezydencja_kraj IS NULL",
                (*migawka_zapisanej, odbiorca_n),
            ).rowcount
            for tabela in ("dywidenda", "odsetki_wspolnika")
        )
        dziennik.zapisz(
            conn,
            operacja="rezydencja_odbiorcy_ustaw",
            encja="rezydencja_odbiorcy",
            encja_id=None,
            dane_po={
                "odbiorca": odbiorca_n,
                "osoba": osoba_n,
                "kraj": kraj_n,
                "cert_data": None if cert_data is None else cert_data.isoformat(),
                "cert_wazny_do": None if cert_wazny_do is None else cert_wazny_do.isoformat(),
                "ubezpieczony_id": zapisana.ubezpieczony_id,
                "wyplaty_bez_rezydencji_uzupelnione": uzupelnione,
            },
        )
    return zapisana


def _powiazanie_odbiorcy(conn: sqlite3.Connection, odbiorca: str) -> int | None:
    wiersz = conn.execute("SELECT ubezpieczony_id FROM rezydencja_odbiorcy WHERE odbiorca = ?", (odbiorca,)).fetchone()
    return None if wiersz is None or wiersz[0] is None else int(wiersz[0])


def _klucz_nazwy(tekst: str) -> tuple[str, ...]:
    """Nazwa osoby bez względu na wielkość liter i kolejność członów: „Jan Kowalski” i „Kowalski Jan” to ta sama osoba."""
    return tuple(sorted(tekst.casefold().split()))


def nazwa_powiazanej(conn: sqlite3.Connection, ubezpieczony_id: int) -> str | None:
    """Imię i nazwisko osoby z kartoteki, do komunikatu po zapisie. PESEL nie wchodzi do komunikatów."""
    wiersz = conn.execute("SELECT imie, nazwisko FROM ubezpieczony WHERE id = ?", (ubezpieczony_id,)).fetchone()
    return None if wiersz is None else f"{wiersz[0]} {wiersz[1]}"


def _sprawdz_powiazanie_z_kartoteka(conn: sqlite3.Connection, odbiorca: str, osoba: str, ubezpieczony_id: int) -> None:
    """Kartoteka płacowa ma osoby fizyczne, a jedna osoba ma jeden wpis rezydencji: wpis z inną nazwą
    dla tej samej osoby to odmowa, a nie drugi wiersz. Nazwa odbiorcy musi być nazwą tej osoby, bo numer
    z listy umów (`#`) jest numerem umowy, a numer osoby trzeba wskazać osobno."""
    if osoba != "fizyczna":
        raise NieprawidloweDaneError(
            "Osoba z kartoteki płacowej jest osobą fizyczną: wpisz ją jako fizyczną (IFT-1R), a nie prawną.",
            kod="rezydencja.ubezpieczony_osoba",
        )
    nazwa = nazwa_powiazanej(conn, ubezpieczony_id)
    if nazwa is None:
        raise NieprawidloweDaneError(
            f"Nie ma osoby z kartoteki płacowej o numerze {ubezpieczony_id}. Numer osoby jest w `place umowa lista` "
            "(osoba nr N), a nie numer umowy.",
            kod="rezydencja.ubezpieczony_brak",
        )
    if _klucz_nazwy(odbiorca) != _klucz_nazwy(nazwa):
        raise NieprawidloweDaneError(
            f"Osoba nr {ubezpieczony_id} z kartoteki to {nazwa}, a odbiorca to {odbiorca!r}. Sprawdź numer osoby "
            "w `place umowa lista` i wpisz nazwę tak, jak przy wypłacie.",
            kod="rezydencja.ubezpieczony_nazwa",
        )
    inny = conn.execute(
        "SELECT odbiorca FROM rezydencja_odbiorcy WHERE ubezpieczony_id = ? AND odbiorca <> ?",
        (ubezpieczony_id, odbiorca),
    ).fetchone()
    if inny is not None:
        raise NieprawidloweDaneError(
            f"Ta osoba z kartoteki ma już rezydencję pod nazwą {inny[0]!r}. Jedna osoba ma jeden wpis: "
            "zmień tamten wpis albo wpisz tę rezydencję pod tą samą nazwą.",
            kod="rezydencja.ubezpieczony_zajety",
        )


def _z_wiersza(wiersz: tuple[object, ...]) -> Rezydencja:
    cert_data, cert_wazny_do, ubezpieczony_id = wiersz[3], wiersz[4], wiersz[5]
    return Rezydencja(
        odbiorca=str(wiersz[0]),
        osoba=str(wiersz[1]),
        kraj=str(wiersz[2]),
        cert_data=None if cert_data is None else date.fromisoformat(str(cert_data)),
        cert_wazny_do=None if cert_wazny_do is None else date.fromisoformat(str(cert_wazny_do)),
        ubezpieczony_id=None if ubezpieczony_id is None else int(str(ubezpieczony_id)),
    )


_KOLUMNY = "odbiorca, osoba, kraj, cert_data, cert_wazny_do, ubezpieczony_id"


def dla_odbiorcy(conn: sqlite3.Connection, odbiorca: str) -> Rezydencja | None:
    wiersz = conn.execute(
        f"SELECT {_KOLUMNY} FROM rezydencja_odbiorcy WHERE odbiorca = ?", (odbiorca.strip(),)
    ).fetchone()
    return None if wiersz is None else _z_wiersza(tuple(wiersz))


def dla_ubezpieczonego(conn: sqlite3.Connection, ubezpieczony_id: int) -> Rezydencja | None:
    """Rezydencja osoby z kartoteki płacowej. Wypłaty z umów czytają ją po numerze osoby, bo nazwa nie jest
    jednoznaczna."""
    wiersz = conn.execute(
        f"SELECT {_KOLUMNY} FROM rezydencja_odbiorcy WHERE ubezpieczony_id = ?", (ubezpieczony_id,)
    ).fetchone()
    return None if wiersz is None else _z_wiersza(tuple(wiersz))


def nierezydent_ubezpieczonego(conn: sqlite3.Connection, ubezpieczony_id: int) -> bool:
    """Osoba z kartoteki płacowej z rezydencją inną niż Polska. Jej zlecenie i dzieło idą ryczałtem 20 %
    (art. 29 ust. 1 pkt 1 PIT), a lista płac i zestawienie IFT czytają tę samą regułę."""
    rezydencja = dla_ubezpieczonego(conn, ubezpieczony_id)
    return rezydencja is not None and rezydencja.nierezydent


MigawkaRezydencji = tuple[str | None, str | None, str | None, str | None]


def migawka(rezydencja: Rezydencja | None) -> MigawkaRezydencji:
    """Rezydencja zapisywana na wierszu wypłaty (osoba, kraj, certyfikat z dnia wypłaty). `None` to wypłata
    bez rezydencji: zestawienie o nią pyta, dopóki człowiek nie wpisze rezydencji odbiorcy."""
    if rezydencja is None:
        return (None, None, None, None)
    return (
        rezydencja.osoba,
        rezydencja.kraj,
        None if rezydencja.cert_data is None else rezydencja.cert_data.isoformat(),
        None if rezydencja.cert_wazny_do is None else rezydencja.cert_wazny_do.isoformat(),
    )


def z_migawki(
    odbiorca: str,
    osoba: str | None,
    kraj: str | None,
    cert_data: str | None,
    cert_wazny_do: str | None,
) -> Rezydencja | None:
    """Rezydencja z wiersza wypłaty. Bez kraju wypłata jest bez rezydencji."""
    if osoba is None or kraj is None:
        return None
    return Rezydencja(
        odbiorca=odbiorca,
        osoba=osoba,
        kraj=kraj,
        cert_data=None if cert_data is None else date.fromisoformat(cert_data),
        cert_wazny_do=None if cert_wazny_do is None else date.fromisoformat(cert_wazny_do),
    )


def lista(conn: sqlite3.Connection) -> tuple[Rezydencja, ...]:
    wiersze = conn.execute(f"SELECT {_KOLUMNY} FROM rezydencja_odbiorcy ORDER BY odbiorca").fetchall()
    return tuple(_z_wiersza(tuple(w)) for w in wiersze)


def linie_listy(wiersze: tuple[Rezydencja, ...]) -> tuple[str, ...]:
    """Lista rezydencji do wypisania. CLI, okno i strona pokazują te same wiersze."""
    return tuple(
        f"{r.odbiorca}  osoba {r.osoba}  kraj {r.kraj}  {opis_certyfikatu(r)}"
        + ("" if r.ubezpieczony_id is None else f"  kartoteka nr {r.ubezpieczony_id}")
        for r in wiersze
    )
