"""SQL rejestru informacji o schematach podatkowych: tabela `mdr_informacja`. Zapisy idą tylko przez te funkcje."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime

from eliczydlo.moduly.ordynacja.dane_mdr import DodajMdr, PodstawaKorzystajacego, RodzajMdr, RolaWMdr
from eliczydlo.silnik.baza.chwila import chwila_utc

_KOLUMNY = (
    "id, rodzaj, rola, podstawa, data_zdarzenia, poinformowano, rok, koniec_okresu, nsp, korzysc_gr, "
    "korzysc_szacunkowa, transgraniczny, zgloszony_przed_zmiana, przekazano, potwierdzono, wycofano, powod_wycofania"
)
# Wpis skorygowany przez późniejszy wiersz nie jest już czynny, bo korekta całości zastępuje poprzedni wpis.
_CZYNNE = "zatwierdzono IS NOT NULL AND id NOT IN (SELECT koryguje_id FROM mdr_informacja WHERE koryguje_id IS NOT NULL)"

# Wiersz tak jak zwraca SELECT z `_KOLUMNY`.
type _Surowy = tuple[
    int, str, str | None, str | None, str | None, str | None, int | None, str | None, str | None, int | None,
    int, int, int, str | None, str | None, str | None, str | None,
]


@dataclass(frozen=True, slots=True)
class WierszMdr:
    id: int
    rodzaj: RodzajMdr
    rola: RolaWMdr | None
    podstawa: PodstawaKorzystajacego | None
    data_zdarzenia: date | None
    poinformowano: date | None
    rok: int | None
    koniec_okresu: date | None
    nsp: str | None
    korzysc_gr: int | None
    korzysc_szacunkowa: bool
    transgraniczny: bool
    zgloszony_przed_zmiana: bool
    przekazano: date | None
    potwierdzono: date | None
    wycofano: date | None
    powod_wycofania: str | None


def _iso(dzien: date | None) -> str | None:
    return None if dzien is None else dzien.isoformat()


def _data(tekst: str | None) -> date | None:
    return None if tekst is None else date.fromisoformat(tekst)


def _wiersz(surowy: _Surowy) -> WierszMdr:
    (
        id_, rodzaj, rola, podstawa, data_zdarzenia, poinformowano, rok, koniec_okresu, nsp, korzysc_gr,
        korzysc_szacunkowa, transgraniczny, zgloszony_przed_zmiana, przekazano, potwierdzono, wycofano,
        powod_wycofania,
    ) = surowy
    return WierszMdr(
        id=id_,
        rodzaj=RodzajMdr(rodzaj),
        rola=None if rola is None else RolaWMdr(rola),
        podstawa=None if podstawa is None else PodstawaKorzystajacego(podstawa),
        data_zdarzenia=_data(data_zdarzenia),
        poinformowano=_data(poinformowano),
        rok=rok,
        koniec_okresu=_data(koniec_okresu),
        nsp=nsp,
        korzysc_gr=korzysc_gr,
        korzysc_szacunkowa=bool(korzysc_szacunkowa),
        transgraniczny=bool(transgraniczny),
        zgloszony_przed_zmiana=bool(zgloszony_przed_zmiana),
        przekazano=_data(przekazano),
        potwierdzono=_data(potwierdzono),
        wycofano=_data(wycofano),
        powod_wycofania=powod_wycofania,
    )


def wstaw(
    conn: sqlite3.Connection,
    teraz: datetime,
    p: DodajMdr,
    *,
    korzysc_gr: int | None,
    koryguje_id: int | None,
    przekazano: date | None,
) -> int:
    """Wiersz roboczy, bo nowy zapis powstaje roboczy i zatwierdza się go osobno. `korzysc_gr` to grosze."""
    kursor = conn.execute(
        "INSERT INTO mdr_informacja (rodzaj, rola, podstawa, data_zdarzenia, poinformowano, rok, koniec_okresu, nsp, "
        "korzysc_gr, korzysc_szacunkowa, transgraniczny, zgloszony_przed_zmiana, przekazano, koryguje_id, utworzono) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            p.rodzaj.value,
            None if p.rola is None else p.rola.value,
            None if p.podstawa is None else p.podstawa.value,
            _iso(p.data_zdarzenia),
            _iso(p.poinformowano),
            p.rok,
            _iso(p.koniec_okresu),
            p.nsp,
            korzysc_gr,
            int(p.korzysc_szacunkowa),
            int(p.transgraniczny),
            int(p.zgloszony_przed_zmiana),
            _iso(przekazano),
            koryguje_id,
            chwila_utc(teraz),
        ),
    )
    return int(kursor.lastrowid or 0)


def zatwierdz(conn: sqlite3.Connection, id_: int, teraz: datetime) -> None:
    conn.execute("UPDATE mdr_informacja SET zatwierdzono = ? WHERE id = ?", (chwila_utc(teraz), id_))


def ma_korekte(conn: sqlite3.Connection, id_: int) -> bool:
    return conn.execute("SELECT 1 FROM mdr_informacja WHERE koryguje_id = ?", (id_,)).fetchone() is not None


def wiersz(conn: sqlite3.Connection, id_: int) -> WierszMdr | None:
    surowy: _Surowy | None = conn.execute(
        f"SELECT {_KOLUMNY} FROM mdr_informacja WHERE id = ?", (id_,)
    ).fetchone()
    return None if surowy is None else _wiersz(surowy)


def czynne(conn: sqlite3.Connection, z_wycofanymi: bool) -> tuple[WierszMdr, ...]:
    # Bez `z_wycofanymi` wycofany wpis nie jest otwartą sprawą, a lista pokazuje go z powodem.
    warunek = _CZYNNE if z_wycofanymi else f"{_CZYNNE} AND wycofano IS NULL"
    surowe: list[_Surowy] = conn.execute(f"SELECT {_KOLUMNY} FROM mdr_informacja WHERE {warunek} ORDER BY id").fetchall()
    return tuple(_wiersz(s) for s in surowe)


def ustaw_przekazano(conn: sqlite3.Connection, id_: int, dzien: date) -> None:
    conn.execute("UPDATE mdr_informacja SET przekazano = ? WHERE id = ?", (dzien.isoformat(), id_))


def ustaw_potwierdzenie(conn: sqlite3.Connection, id_: int, dzien: date, nsp: str | None) -> None:
    # Przy stosowaniu numer już jest w wierszu, więc `nsp` zostaje NULL i nie nadpisuje tego, co zapisano.
    conn.execute(
        "UPDATE mdr_informacja SET potwierdzono = ?, nsp = COALESCE(?, nsp) WHERE id = ?",
        (dzien.isoformat(), nsp, id_),
    )


def ustaw_wycofanie(conn: sqlite3.Connection, id_: int, dzien: date, powod: str) -> None:
    conn.execute(
        "UPDATE mdr_informacja SET wycofano = ?, powod_wycofania = ? WHERE id = ?",
        (dzien.isoformat(), powod, id_),
    )
