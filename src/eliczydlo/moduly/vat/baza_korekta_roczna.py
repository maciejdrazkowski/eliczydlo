"""SQL korekty rocznej: środki trwałe z wpisami zakupu, podatek mieszany roku i rata zmiany prawa. Bez reguł i bez zapisu."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from decimal import Decimal

from eliczydlo.silnik.baza.odczyt import sql_czynne


@dataclass(frozen=True, slots=True)
class WierszSrodka:
    # Jeden wiersz na wpis zakupu środka. Środek bez wpisu ma pola wpisu równe None.
    srodek_id: int
    faktura_zakupu_id: int | None
    rok_oddania: int | None
    nieruchomosc: bool | None
    wpis_id: int | None
    dowod: str | None
    podatek_gr: int | None
    proporcja: Decimal | None
    netto_gr: int | None
    # Kwota K_41: podatek odliczony od środka. Podatek nieodliczony to podatek z dokumentu minus ta kwota.
    k41_gr: int | None


_WIERSZE_SRODKOW = """
    SELECT s.id, s.faktura_zakupu_id, s.rok_oddania, s.nieruchomosc, w.id, w.dowod, w.podatek_dokumentu_gr,
        w.proporcja,
        (SELECT k.kwota_gr FROM vat_wpis_kwota AS k WHERE k.wpis_id = w.id AND k.pole = 'K_40'),
        (SELECT k.kwota_gr FROM vat_wpis_kwota AS k WHERE k.wpis_id = w.id AND k.pole = 'K_41')
    FROM {srodki} AS s
    LEFT JOIN {wpisy} AS w
        ON w.id = s.vat_wpis_id
        OR (s.faktura_zakupu_id IS NOT NULL AND w.faktura_zakupu_id = s.faktura_zakupu_id AND w.srodek_trwaly = 1)
    WHERE ? IS NULL OR s.id = ?
    ORDER BY s.id, w.id
"""


def wiersze_srodkow(conn: sqlite3.Connection, srodek_id: int | None) -> list[WierszSrodka]:
    zapytanie = _WIERSZE_SRODKOW.format(srodki=sql_czynne("vat_srodek_korekty"), wpisy=sql_czynne("vat_wpis"))
    wiersze: list[
        tuple[
            int,
            int | None,
            int | None,
            int | None,
            int | None,
            str | None,
            int | None,
            str | None,
            int | None,
            int | None,
        ]
    ] = conn.execute(zapytanie, (srodek_id, srodek_id)).fetchall()
    return [
        WierszSrodka(
            srodek_id=id_,
            faktura_zakupu_id=faktura,
            rok_oddania=rok,
            nieruchomosc=None if nieruchomosc is None else bool(nieruchomosc),
            wpis_id=wpis_id,
            dowod=dowod,
            podatek_gr=podatek_gr,
            proporcja=None if proporcja is None else Decimal(proporcja),
            netto_gr=netto_gr,
            k41_gr=k41_gr,
        )
        for (
            id_,
            faktura,
            rok,
            nieruchomosc,
            wpis_id,
            dowod,
            podatek_gr,
            proporcja,
            netto_gr,
            k41_gr,
        ) in wiersze
    ]


def podatek_mieszany_gr(conn: sqlite3.Connection, rok: int) -> int:
    # Wpis środka ze swojej faktury idzie do korekty środków, a pozostałe wpisy tej samej faktury zostają w sumie.
    wiersz: tuple[int] = conn.execute(
        f"""SELECT COALESCE(SUM(w.podatek_dokumentu_gr), 0) FROM {sql_czynne("vat_wpis")} AS w
            WHERE w.okres BETWEEN ? AND ? AND w.prawo_do_odliczenia = 'czesciowe'
            AND NOT (w.srodek_trwaly = 1 AND EXISTS (
                SELECT 1 FROM {sql_czynne("vat_srodek_korekty")} AS s
                WHERE s.faktura_zakupu_id = w.faktura_zakupu_id OR s.vat_wpis_id = w.id))""",
        (f"{rok:04d}-01", f"{rok:04d}-12"),
    ).fetchone()
    return int(wiersz[0])


def brak_podatku_dowod(conn: sqlite3.Connection, rok: int) -> str | None:
    # Zakup z częściowym odliczeniem bez pełnej kwoty podatku nie daje się policzyć, więc zwraca swój dowód.
    wiersz: tuple[str] | None = conn.execute(
        f"""SELECT w.dowod FROM {sql_czynne("vat_wpis")} AS w
            WHERE w.okres BETWEEN ? AND ? AND w.prawo_do_odliczenia = 'czesciowe' AND w.podatek_dokumentu_gr IS NULL
            ORDER BY w.okres, w.id LIMIT 1""",
        (f"{rok:04d}-01", f"{rok:04d}-12"),
    ).fetchone()
    return None if wiersz is None else wiersz[0]


def rata_zmiany_prawa(conn: sqlite3.Connection, faktura_zakupu_id: int, rok: int) -> bool:
    # Rata zmiany prawa z roku R+1 jest już w ewidencji, więc środek nie wchodzi drugi raz do korekty roku R.
    wiersz: tuple[int] | None = conn.execute(
        f"""SELECT 1 FROM {sql_czynne("vat_wpis")} AS w
            WHERE w.rodzaj = 'korekta_naliczonego' AND w.faktura_zakupu_id = ?
            AND w.dowod LIKE ? AND w.okres BETWEEN ? AND ?
            LIMIT 1""",
        (faktura_zakupu_id, f"KOR-ZMIANA-{faktura_zakupu_id}-S-%", f"{rok + 1:04d}-01", f"{rok + 1:04d}-12"),
    ).fetchone()
    return wiersz is not None
