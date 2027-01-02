"""Tabele dekretu: odczyt nagłówka i zapisów, numeracja, zatwierdzenie, usunięcie roboczego i powiązania z dokumentami.

Reguł i odmów tu nie ma. Zapis zakłada otwartą transakcję, którą otwiera usługa.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from eliczydlo.moduly.ksiegi.baza_dekretacja import powiazanie_dokumentu
from eliczydlo.moduly.ksiegi.dane_dekret import KursDekretu, RodzajDowodu, Strona, ZrodloDekretu, ZrodloKursu
from eliczydlo.silnik.baza.chwila import chwila_utc

# Wiersz tak jak zwraca SELECT z `_KOLUMNY`: nagłówek z uzupełnieniem dowodu.
type _Surowy = tuple[
    int, int, int | None, str, str, str, str | None, str | None, str | None, str, str | None, str | None,
    str | None, str, int | None, str, int | None, str | None, str | None,
]

# Dane dowodu biorą się z uzupełnienia, gdy nagłówek ich nie miał (przeniesienie). Odczyt łączy oba wiersze.
_KOLUMNY = (
    "d.id, d.okres_obrotowy_id, d.numer, d.data_operacji, d.data_ujecia, d.data_zaksiegowania, "
    "COALESCE(d.rodzaj_dowodu, u.rodzaj_dowodu), COALESCE(d.numer_dowodu, u.numer_dowodu), "
    "COALESCE(d.data_dowodu, u.data_dowodu), d.opis, d.osoba_odpowiedzialna, d.uzasadnienie_braku, "
    "d.dowody_zrodlowe, d.zrodlo, d.dokument_id, d.rodzaj_zapisu, d.koryguje_id, d.powod_korekty, d.zatwierdzono"
)
_Z_UZUPELNIENIEM = "FROM dekret AS d LEFT JOIN dekret_uzupelnienie_dowodu AS u ON u.dekret_id = d.id"


@dataclass(frozen=True, slots=True)
class WierszDekretu:
    id: int
    okres_obrotowy_id: int
    # NULL tylko w roboczym, bo numer nadaje zatwierdzenie.
    numer: int | None
    data_operacji: date
    data_ujecia: date
    data_zaksiegowania: date
    # NULL = przeniesiony bez rodzaju dowodu.
    rodzaj_dowodu: RodzajDowodu | None
    # NULL = przeniesiony bez numeru dowodu.
    numer_dowodu: str | None
    # NULL = jak data operacji.
    data_dowodu: date | None
    opis: str
    # NULL = przeniesiony bez osoby.
    osoba_odpowiedzialna: str | None
    # NULL = nie dotyczy.
    uzasadnienie_braku: str | None
    # NULL = nie dotyczy; wykaz ma jeden numer w linii.
    dowody_zrodlowe: str | None
    zrodlo: ZrodloDekretu
    # NULL = dowodu nie ma w kartotece.
    dokument_id: int | None
    rodzaj_zapisu: str
    koryguje_id: int | None
    powod_korekty: str | None
    # NULL = roboczy.
    zatwierdzono: str | None


@dataclass(frozen=True, slots=True)
class WierszZapisu:
    lp: int
    konto_id: int
    konto_numer: str
    strona: Strona
    kwota_gr: int
    waluta: str | None
    kwota_wal: str | None
    opis: str | None


def wczytaj(conn: sqlite3.Connection, dekret_id: int) -> WierszDekretu | None:
    wiersz: _Surowy | None = conn.execute(
        f"SELECT {_KOLUMNY} {_Z_UZUPELNIENIEM} WHERE d.id = ?", (dekret_id,)
    ).fetchone()
    return None if wiersz is None else _wiersz(wiersz)


def zapisy(conn: sqlite3.Connection, dekret_id: int) -> tuple[WierszZapisu, ...]:
    wiersze: list[tuple[int, int, str, str, int, str | None, str | None, str | None]] = conn.execute(
        "SELECT z.lp, z.konto_id, k.numer, z.strona, z.kwota_gr, z.waluta, z.kwota_wal, z.opis "
        "FROM zapis AS z JOIN konto AS k ON k.id = z.konto_id WHERE z.dekret_id = ? ORDER BY z.lp",
        (dekret_id,),
    ).fetchall()
    return tuple(
        WierszZapisu(
            lp=lp,
            konto_id=konto_id,
            konto_numer=numer,
            strona=Strona[strona],
            kwota_gr=kwota_gr,
            waluta=waluta,
            kwota_wal=kwota_wal,
            opis=opis,
        )
        for lp, konto_id, numer, strona, kwota_gr, waluta, kwota_wal, opis in wiersze
    )


def kurs(conn: sqlite3.Connection, dekret_id: int) -> KursDekretu | None:
    wiersz: tuple[str, str, str, str | None, str] | None = conn.execute(
        "SELECT waluta, kurs, dzien, tabela, zrodlo FROM dekret_kurs_waluty WHERE dekret_id = ?", (dekret_id,)
    ).fetchone()
    if wiersz is None:
        return None
    waluta, kurs_tekst, dzien, tabela, zrodlo = wiersz
    return KursDekretu(
        waluta=waluta,
        kurs=Decimal(kurs_tekst),
        dzien=date.fromisoformat(dzien),
        tabela=tabela,
        zrodlo=ZrodloKursu[zrodlo],
    )


def skopiuj_kurs(conn: sqlite3.Connection, z_dekretu_id: int, do_dekretu_id: int, teraz: datetime) -> None:
    # Storno bierze kurs oryginału bez zmian. Kwoty walutowe idą już w zapisach storna, odwrócone.
    conn.execute(
        "INSERT INTO dekret_kurs_waluty (dekret_id, waluta, kurs, dzien, tabela, zrodlo, netto_wal, vat_wal, utworzono) "
        "SELECT ?, waluta, kurs, dzien, tabela, zrodlo, netto_wal, vat_wal, ? "
        "FROM dekret_kurs_waluty WHERE dekret_id = ?",
        (do_dekretu_id, chwila_utc(teraz), z_dekretu_id),
    )


def nastepny_numer(conn: sqlite3.Connection, okres_id: int) -> int:
    # Numer to największy w okresie plus jeden. Zapis trzyma blokadę pisarza, więc dwa zapisy nie dostaną tego samego.
    wiersz: tuple[int] = conn.execute(
        "SELECT COALESCE(MAX(numer), 0) + 1 FROM dekret WHERE okres_obrotowy_id = ?", (okres_id,)
    ).fetchone()
    return int(wiersz[0])


def storno_dla(conn: sqlite3.Connection, dekret_id: int) -> int | None:
    wiersz: tuple[int] | None = conn.execute(
        "SELECT id FROM dekret WHERE koryguje_id = ? AND rodzaj_zapisu = 'storno'", (dekret_id,)
    ).fetchone()
    return None if wiersz is None else int(wiersz[0])


def uzupelniono(conn: sqlite3.Connection, dekret_id: int) -> bool:
    wiersz: tuple[int] | None = conn.execute(
        "SELECT id FROM dekret_uzupelnienie_dowodu WHERE dekret_id = ?", (dekret_id,)
    ).fetchone()
    return wiersz is not None


def zatwierdz(conn: sqlite3.Connection, dekret_id: int, numer: int, data_zaksiegowania: date, teraz: datetime) -> None:
    # Roboczy dekret dostaje numer i chwilę zatwierdzenia w jednym UPDATE. Baza pilnuje, że nic innego się nie zmienia.
    conn.execute(
        "UPDATE dekret SET numer = ?, data_zaksiegowania = ?, zatwierdzono = ? WHERE id = ?",
        (numer, data_zaksiegowania.isoformat(), chwila_utc(teraz), dekret_id),
    )


def usun_roboczy(conn: sqlite3.Connection, dekret_id: int) -> None:
    # Najpierw pozycje i dopiski, potem nagłówek. Baza dopuszcza to tylko dla roboczego.
    conn.execute("DELETE FROM zapis WHERE dekret_id = ?", (dekret_id,))
    conn.execute("DELETE FROM dekret_kurs_waluty WHERE dekret_id = ?", (dekret_id,))
    conn.execute("DELETE FROM dekret_uzupelnienie_dowodu WHERE dekret_id = ?", (dekret_id,))
    conn.execute("DELETE FROM dekret WHERE id = ?", (dekret_id,))


def saldo_konta(conn: sqlite3.Connection, konto_id: int) -> int:
    # Saldo to Wn minus Ma w groszach. Storno ma tę samą stronę i przeciwną kwotę, więc razem daje zero.
    wiersz: tuple[int] = conn.execute(
        "SELECT COALESCE(SUM(CASE WHEN strona = 'WN' THEN kwota_gr ELSE -kwota_gr END), 0) FROM zapis WHERE konto_id = ?",
        (konto_id,),
    ).fetchone()
    return int(wiersz[0])


def wycofaj_konto(conn: sqlite3.Connection, konto_id: int, teraz: datetime) -> None:
    conn.execute("UPDATE konto SET wycofano = ? WHERE id = ?", (chwila_utc(teraz), konto_id))


def bilans_otwarcia_czynny(conn: sqlite3.Connection, okres_id: int) -> bool:
    # Czynny bilans otwarcia to zatwierdzony, nieostornowany i niebędący stornem wiersz tego źródła.
    wiersz: tuple[int] = conn.execute(
        "SELECT COUNT(*) FROM dekret AS d WHERE d.okres_obrotowy_id = ? AND d.zrodlo = 'BILANS_OTWARCIA' "
        "AND d.zatwierdzono IS NOT NULL AND d.rodzaj_zapisu <> 'storno' "
        "AND NOT EXISTS (SELECT 1 FROM dekret AS s WHERE s.koryguje_id = d.id AND s.rodzaj_zapisu = 'storno')",
        (okres_id,),
    ).fetchone()
    return int(wiersz[0]) > 0


def powiazanie(conn: sqlite3.Connection, dekret_id: int) -> str | None:
    # Dokumenty, które wskazują dekret: wpłata do urzędu i lista płac. Kolejne kroki dopisują swoje tabele tutaj.
    wplata: tuple[str] | None = conn.execute(
        "SELECT data FROM wplata WHERE dekret_id = ? ORDER BY id LIMIT 1", (dekret_id,)
    ).fetchone()
    if wplata is not None:
        return f"wpłata z {date.fromisoformat(wplata[0]):%d.%m.%Y}"
    lista: tuple[str] | None = conn.execute(
        "SELECT miesiac_naleznosci FROM lista_plac WHERE dekret_id = ? ORDER BY id LIMIT 1", (dekret_id,)
    ).fetchone()
    if lista is not None:
        return f"lista płac za {lista[0]}"
    return powiazanie_dokumentu(conn, dekret_id)


def _wiersz(wiersz: _Surowy) -> WierszDekretu:
    (
        id_, okres, numer, operacji, ujecia, zaksiegowano, rodzaj, numer_dowodu, dowodu, opis, osoba, braku,
        zrodlowe, zrodlo, dokument, rodzaj_zapisu, koryguje, powod, zatwierdzono,
    ) = wiersz
    return WierszDekretu(
        id=id_,
        okres_obrotowy_id=okres,
        numer=numer,
        data_operacji=date.fromisoformat(operacji),
        data_ujecia=date.fromisoformat(ujecia),
        data_zaksiegowania=date.fromisoformat(zaksiegowano),
        rodzaj_dowodu=None if rodzaj is None else RodzajDowodu[rodzaj],
        numer_dowodu=numer_dowodu,
        data_dowodu=None if dowodu is None else date.fromisoformat(dowodu),
        opis=opis,
        osoba_odpowiedzialna=osoba,
        uzasadnienie_braku=braku,
        dowody_zrodlowe=zrodlowe,
        zrodlo=ZrodloDekretu[zrodlo],
        dokument_id=dokument,
        rodzaj_zapisu=rodzaj_zapisu,
        koryguje_id=koryguje,
        powod_korekty=powod,
        zatwierdzono=zatwierdzono,
    )
