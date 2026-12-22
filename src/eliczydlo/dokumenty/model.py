"""Minimalny agregat dokumentu: rejestr tego, co przyszło.

Warstwa domenowa — sam odczyt i sam zapis wiersza, bez sklejania z
plikami i bez decyzji „przyjąć czy odmówić". Te są w
`uslugi.dokumenty`, bo wymagają czytania dysku i transakcji.

Skrót liczy się jako **base64 z surowego SHA-256**, dokładnie tak, jak
podaje go KSeF w nagłówku `x-ms-meta-hash` (`ksef/pull.py`). Zapis
szesnastkowy byłby czytelniejszy dla człowieka i całkowicie nieprzydatny
dla programu: faktura pobrana z KSeF i ten sam plik wczytany ręcznie
dałyby dwa różne napisy, a kolumna wyglądałaby na porównywalną."""

from __future__ import annotations

import sqlite3
from base64 import b64encode
from dataclasses import dataclass
from datetime import date
from hashlib import sha256
from typing import Literal

from eliczydlo.podatki import przechowywanie

RodzajDokumentu = Literal[
    "faktura_sprzedazy", "faktura_zakupu", "wyciag_bankowy", "upo", "inny"
]
ZrodloDokumentu = Literal["ksef", "wystawienie", "recznie", "import"]
#: Na co dokument został zaksięgowany albo z czym jest związany.
#: `srodek_trwaly` dołączył w migracji 0026 — karta składnika majątku
#: (ekran 19) pokazuje fakturę zakupu, dokument OT i skany przypięte do
#: konkretnego środka. Do 0026 słownik `CHECK` w tabeli `dokument`
#: odrzucał tę wartość, więc wiązanie było niemożliwe niezależnie od
#: kodu. `wplata` i `umowa` dołączyły w migracji 0047 — potwierdzenie
#: przelewu i skan umowy to kopie przypięte do swojego wiersza, nie
#: dokumenty leżące bez księgowania.
EncjaDokumentu = Literal[
    "faktura_sprzedazy", "faktura_zakupu", "wyciag_bankowy", "srodek_trwaly",
    "wplata", "umowa",
]


@dataclass(frozen=True)
class Dokument:
    id: int
    rodzaj: str
    numer_dokumentu: str | None
    nr_ksef: str | None
    kontrahent_nip: str | None
    data_dokumentu: str | None
    kwota_brutto: str | None
    hash_sha256: str | None
    sciezka: str
    zrodlo: str
    wersja: int
    poprzednia_wersja_id: int | None
    encja_typ: str | None
    encja_id: int | None
    dodano_ts: str

    @property
    def zaksiegowany(self) -> bool:
        return self.encja_typ is not None


_KOLUMNY = """
    id, rodzaj, numer_dokumentu, nr_ksef, kontrahent_nip, data_dokumentu,
    kwota_brutto, hash_sha256, sciezka, zrodlo, wersja, poprzednia_wersja_id,
    encja_typ, encja_id, dodano_ts
"""


def skrot(bajty: bytes) -> str:
    """Skrót w postaci, w jakiej podaje go KSeF — base64, nie hex."""
    return b64encode(sha256(bajty).digest()).decode("ascii")


def _z_wiersza(wiersz: tuple) -> Dokument:
    return Dokument(*wiersz)


def _pobierz(conn: sqlite3.Connection, warunek: str, parametry: tuple) -> Dokument | None:
    wiersz = conn.execute(
        f"SELECT {_KOLUMNY} FROM dokument WHERE {warunek}", parametry
    ).fetchone()
    return None if wiersz is None else _z_wiersza(tuple(wiersz))


def po_id(conn: sqlite3.Connection, dokument_id: int) -> Dokument | None:
    return _pobierz(conn, "id = ?", (dokument_id,))


def po_hashu(conn: sqlite3.Connection, hash_sha256: str) -> Dokument | None:
    return _pobierz(conn, "hash_sha256 = ?", (hash_sha256,))


def po_nr_ksef(conn: sqlite3.Connection, nr_ksef: str) -> Dokument | None:
    return _pobierz(conn, "nr_ksef = ?", (nr_ksef,))


def po_encji(
    conn: sqlite3.Connection, *, encja_typ: str, encja_id: int
) -> list[Dokument]:
    """Dokumenty powiązane z jedną encją — od najstarszego do najnowszego.

    Wiązanie zapisuje `uslugi.dokumenty.powiaz_z_encja` od migracji 0019,
    ale odczytu w drugą stronę nie było: agregat umiał odpowiedzieć „czy
    ten papier już u mnie jest", a nie „jakie papiery stoją za tym
    wpisem". Karta składnika majątku (ekran 19) i podgląd faktury pytają
    właśnie o to drugie.

    Zwraca WSZYSTKIE wersje, także zastąpione korektą — inaczej niż
    `niezaksiegowane`, które historię pomija. Tutaj pomijanie byłoby
    błędem: pytanie brzmi „co stoi za tym wpisem", a stoi za nim również
    dokument, po którym przyszła korekta.
    """
    return [
        _z_wiersza(tuple(w))
        for w in conn.execute(
            f"SELECT {_KOLUMNY} FROM dokument "
            "WHERE encja_typ = ? AND encja_id = ? ORDER BY id",
            (encja_typ, encja_id),
        )
    ]


def podobne(
    conn: sqlite3.Connection, kontrahent_nip: str | None, numer_dokumentu: str | None
) -> list[Dokument]:
    """Miękki sygnał duplikatu: ten sam numer od tego samego kontrahenta.

    PDF przysłany mailem i XML z KSeF to ta sama faktura o różnych
    bajtach i różnych skrótach — twarde reguły ich nie połączą. Ta
    zwraca kandydatów DO OBEJRZENIA, nie wyrok; przy pustym numerze albo
    pustym NIP-ie nie zwraca nic, bo „wszystkie dokumenty bez numeru" nie
    są dla siebie podobne."""
    if not kontrahent_nip or not numer_dokumentu:
        return []
    return [
        _z_wiersza(tuple(w))
        for w in conn.execute(
            f"SELECT {_KOLUMNY} FROM dokument "
            "WHERE kontrahent_nip = ? AND TRIM(numer_dokumentu) = ? ORDER BY id",
            (kontrahent_nip, numer_dokumentu),
        )
    ]


def wersje(conn: sqlite3.Connection, dokument_id: int) -> list[Dokument]:
    """Cały łańcuch wersji, od najstarszej do najnowszej.

    Wchodzi się w niego z dowolnego ogniwa — po korekcie właściciel ma
    zwykle w ręku nowy dokument, a pytanie brzmi „co było przedtem"."""
    biezacy = po_id(conn, dokument_id)
    if biezacy is None:
        return []

    wstecz: list[Dokument] = []
    kursor = biezacy
    while kursor.poprzednia_wersja_id is not None:
        poprzedni = po_id(conn, kursor.poprzednia_wersja_id)
        if poprzedni is None:
            break
        wstecz.append(poprzedni)
        kursor = poprzedni

    lancuch = list(reversed(wstecz)) + [biezacy]
    nastepny = _pobierz(conn, "poprzednia_wersja_id = ?", (biezacy.id,))
    while nastepny is not None:
        lancuch.append(nastepny)
        nastepny = _pobierz(conn, "poprzednia_wersja_id = ?", (nastepny.id,))
    return lancuch


def niezaksiegowane(conn: sqlite3.Connection) -> list[Dokument]:
    """Dokumenty leżące bez wpisu w księdze.

    Zastąpione wersje są pomijane — dokument, po którym przyszła korekta,
    nie jest zaległością, tylko historią."""
    return [
        _z_wiersza(tuple(w))
        for w in conn.execute(
            f"SELECT {_KOLUMNY} FROM dokument AS d "
            "WHERE d.encja_typ IS NULL "
            "  AND NOT EXISTS (SELECT 1 FROM dokument AS n "
            "                   WHERE n.poprzednia_wersja_id = d.id) "
            "ORDER BY d.data_dokumentu, d.id"
        )
    ]


def zapisz_dokument(
    conn: sqlite3.Connection,
    *,
    rodzaj: str,
    sciezka: str,
    zrodlo: str,
    numer_dokumentu: str | None = None,
    nr_ksef: str | None = None,
    kontrahent_nip: str | None = None,
    data_dokumentu: str | None = None,
    kwota_brutto: str | None = None,
    hash_sha256: str | None = None,
    rozmiar_bajtow: int | None = None,
    wersja: int = 1,
    poprzednia_wersja_id: int | None = None,
    encja_typ: str | None = None,
    encja_id: int | None = None,
) -> int:
    kursor = conn.execute(
        """
        INSERT INTO dokument
            (rodzaj, numer_dokumentu, nr_ksef, kontrahent_nip, data_dokumentu,
             kwota_brutto, hash_sha256, rozmiar_bajtow, sciezka, zrodlo,
             wersja, poprzednia_wersja_id, encja_typ, encja_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            rodzaj, numer_dokumentu, nr_ksef, kontrahent_nip, data_dokumentu,
            kwota_brutto, hash_sha256, rozmiar_bajtow, sciezka, zrodlo,
            wersja, poprzednia_wersja_id, encja_typ, encja_id,
        ),
    )
    return int(kursor.lastrowid or 0)


def ustaw_nr_ksef(
    conn: sqlite3.Connection, *, encja_typ: str, encja_id: int, nr_ksef: str | None
) -> None:
    """Dopisuje numer KSeF do już zarejestrowanego dokumentu.

    Faktura sprzedaży trafia do rejestru w chwili powstania XML-a, a
    numer KSeF dostaje dopiero wtedy, gdy Ministerstwo ją przyjmie — i
    bywa, że drogą dosyłki albo rozstrzygnięcia nieznanego wyniku, nie
    zwykłą wysyłką. Dlatego to osobne wywołanie, a nie parametr
    rejestracji."""
    if not nr_ksef:
        return
    conn.execute(
        "UPDATE dokument SET nr_ksef = ? WHERE encja_typ = ? AND encja_id = ?",
        (nr_ksef, encja_typ, encja_id),
    )


def wymien_bajty(
    conn: sqlite3.Connection, dokument_id: int, *, hash_sha256: str, rozmiar_bajtow: int
) -> None:
    """Podmienia skrót i rozmiar dokumentu, gdy ponowne pobranie z KSeF dało zgodne bajty w miejsce
    niezgodnych zapisanych wcześniej. Ścieżka zostaje ta sama: pod nią leżą już nowe bajty."""
    conn.execute(
        "UPDATE dokument SET hash_sha256 = ?, rozmiar_bajtow = ? WHERE id = ?",
        (hash_sha256, rozmiar_bajtow, dokument_id),
    )


def zapomnij_o_encji(
    conn: sqlite3.Connection, *, encja_typ: str, encja_id: int, na_dzien: date
) -> None:
    """Usuwa wpis rejestru dla WŁASNEGO dokumentu faktury sprzedaży.

    Szkic bez otwartej próby wysyłki usuwa się bez ograniczeń: wznowienie
    przerwanego szkicu buduje XML na nowo i ma inne bajty. Szkic z otwartą
    próbą mógł dojść do KSeF, więc bramka traktuje go jak wysłany. Ten sam kompromis, co DELETE+INSERT na pozycjach faktury w
    `faktury/wystaw.py`. Faktura, która ma już numer i weszła do ksiąg albo
    JPK, nie znika przed przedawnieniem zobowiązania: bramka
    `podatki.przechowywanie` odmawia z przepisem i datą, od której wolno.
    Dokumentu OBCEGO (pobranego z KSeF, wczytanego ręcznie) nie usuwa się
    nigdy. Po to jest wersjonowanie."""
    if encja_typ != "faktura_sprzedazy":
        raise ValueError(f"zapomnij_o_encji obsługuje tylko fakturę sprzedaży, nie {encja_typ!r}")
    przechowywanie.sprawdz_fakture_sprzedazy(conn, faktura_id=encja_id, na_dzien=na_dzien)
    conn.execute(
        "DELETE FROM dokument WHERE encja_typ = ? AND encja_id = ? AND nr_ksef IS NULL "
        "AND zrodlo = 'wystawienie'",
        (encja_typ, encja_id),
    )


def powiaz_z_encja(
    conn: sqlite3.Connection, dokument_id: int, *, encja_typ: str, encja_id: int
) -> None:
    """Zapisuje, na co dokument został zaksięgowany."""
    conn.execute(
        "UPDATE dokument SET encja_typ = ?, encja_id = ? WHERE id = ?",
        (encja_typ, encja_id, dokument_id),
    )


#: Czy faktura zakupu ma ślad w księgach: status księgowania w KPiR, wpis KPiR, wiersz rejestru VAT, środek
#: trwały albo czynny dekret. Dowód sam w sobie tego nie robi: `encja_typ`/`encja_id` na dokumencie znaczą tylko
#: wskazanie, a pobranie z KSeF wiąże dokument od razu, przed księgowaniem.
_ZAPIS_ZAKUPU_SQL = """
    EXISTS (SELECT 1 FROM faktura_zakupu WHERE id = :id AND status_ksiegowania <> 'niezaksiegowana')
    OR EXISTS (SELECT 1 FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = :id)
    OR EXISTS (SELECT 1 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = :id)
    OR EXISTS (SELECT 1 FROM srodek_trwaly WHERE faktura_zakupu_id = :id)
"""
_ZAPIS_SPRZEDAZY_SQL = """
    EXISTS (SELECT 1 FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy' AND zrodlo_id = :id)
    OR EXISTS (SELECT 1 FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = :id)
"""
#: Czynny dekret w księgach handlowych wiążący dokument z tą encją. Storno zdejmuje go bez zmiany dokumentu.
_CZYNNY_DEKRET_SQL = """
    EXISTS (
        SELECT 1 FROM dokument dk JOIN dekret d ON d.dokument_id = dk.id
         WHERE dk.encja_typ = :typ AND dk.encja_id = :id
           AND d.storno_do_dekretu_id IS NULL AND d.status IN ('roboczy', 'zatwierdzony'))
"""


def zapisany_w_ksiegach(conn: sqlite3.Connection, *, encja_typ: str, encja_id: int) -> bool:
    """Czy encja ma FAKTYCZNY zapis w księgach. Powiązanie (`encja_typ` na dokumencie) to tylko wskazanie.

    Dwa dokumenty powiązane z jedną fakturą to jeden koszt, a dwa dokumenty wskazujące dwie zapisane faktury to
    podwójny koszt. Stąd predykat pytający o zapis, nie o samo wskazanie. Dla typów bez własnego wpisu (wyciąg,
    środek trwały, wpłata, umowa) liczy się tylko czynny dekret."""
    czesci = [_CZYNNY_DEKRET_SQL]
    if encja_typ == "faktura_zakupu":
        czesci.append(_ZAPIS_ZAKUPU_SQL)
    elif encja_typ == "faktura_sprzedazy":
        czesci.append(_ZAPIS_SPRZEDAZY_SQL)
    sql = "SELECT " + " OR ".join(f"({czesc})" for czesc in czesci)
    return bool(conn.execute(sql, {"typ": encja_typ, "id": encja_id}).fetchone()[0])


def odwiaz(conn: sqlite3.Connection, dokument_id: int) -> None:
    """Zdejmuje powiązanie dokumentu z encją, której już nie ma (usunięta
    wpłata). Dokument wraca do leżących — wiersz nie wskazuje wpisu,
    który zniknął."""
    conn.execute(
        "UPDATE dokument SET encja_typ = NULL, encja_id = NULL WHERE id = ?",
        (dokument_id,),
    )


def wskazania_wpisow(conn: sqlite3.Connection, dokument_id: int) -> list[tuple[str, int]]:
    """Wiersze `wplata` i `umowa`, które wskazują dokument przez
    `dokument_id` — pary (tabela, id)."""
    return [
        (str(w[0]), int(w[1]))
        for w in conn.execute(
            "SELECT 'wplata', id FROM wplata WHERE dokument_id = ? "
            "UNION ALL SELECT 'umowa', id FROM umowa WHERE dokument_id = ? "
            "ORDER BY 1, 2",
            (dokument_id, dokument_id),
        )
    ]
