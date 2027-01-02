"""SQL zasiłków i przerw: zapis wiersza, odczyt czynnych wierszy i podstawa z poprzedniego zasiłku. Reguł tu nie ma."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime
from decimal import Decimal
from dataclasses import dataclass
from enum import Enum
from typing import Final

from eliczydlo.moduly.place.dane_nieobecnosci import (
    KodNieobecnosci,
    PoprzedniaPodstawa,
    PrzyczynaChoroby,
    RodzajOpieki,
    WariantWniosku,
    WierszNieobecnosci,
)
from eliczydlo.moduly.place.dane_platnik import Wyplacajacy
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.baza.klasy import SqlWartosc
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import na_grosze, z_groszy
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres

_TABELA: Final = "zasilek_nieobecnosc"
TABELA: Final = _TABELA
TABELA_WNIOSKU: Final = "wniosek_wyrownania_macierzynskiego"
# Wiersz 315 to wyrównanie z wniosku. Sprawdzanie nakładania go nie obejmuje.
_KOD_WYROWNANIA: Final = KodNieobecnosci.K315.value
# Wiersz cofnięty i wiersz cofający (z `cofa_id`) nie są czynne.
_CZYNNY: Final = "z.cofa_id IS NULL AND NOT EXISTS (SELECT 1 FROM zasilek_nieobecnosc AS c WHERE c.cofa_id = z.id)"
# Kolejność jak w `_Surowy`. Nazwy w cudzysłowie, bo `do` to słowo kluczowe SQL.
_KOLUMNY: Final = (
    "id",
    "umowa_placowa_id",
    "miesiac_naleznosci",
    "kod",
    "od",
    "do",
    "wyplaca",
    "dni",
    "kwota_gr",
    "w_tym_podwyzszenie_gr",
    "podstawa_wymiaru",
    "data_wyplaty",
    "lista_plac_id",
    "rodzaj_opieki",
    "przyczyna",
    "drugi_rodzic",
    "wniosek_30a_data",
    "data_porodu",
    "urodzenie_dziecka",
    "inni_moga_zapewnic_opieke",
    "wymiar_pracy",
    "zasilek_bezrobotnej_gr",
    "rodzicielski_w_pierwszym_roku",
    "przeniesione",
    "pobiera_wynagrodzenie",
    "wariant_wniosku",
    "dziecko_do_2_lat",
    "pobiera_zasilek_bezrobotnych",
    "dni_czesci_drugiego_rodzica",
    "nie_wykorzystano_rodzicielskiego",
    "wyrownanie_do_100",
    "wyrownanie_macierzynskiego_gr",
    "wyrownanie_miesiac_naleznosci",
    "obliczenie_id",
    "cofa_id",
    "powod_cofniecia",
    "utworzono",
)
_WYBOR: Final = ", ".join(f'z."{kolumna}"' for kolumna in _KOLUMNY)
# Kody, których podstawa wymiaru jest podstawą zasiłku (311 do 314, 319, 325 i 327).
_KODY_PODSTAWY: Final = (
    KodNieobecnosci.K311,
    KodNieobecnosci.K312,
    KodNieobecnosci.K313,
    KodNieobecnosci.K314,
    KodNieobecnosci.K319,
    KodNieobecnosci.K325,
    KodNieobecnosci.K327,
)

# Wiersz z bazy w kolejności `_KOLUMNY`. Daty i chwile są tekstem, kwoty w groszach.
type _Surowy = tuple[
    int,
    int,
    str,
    str,
    str,
    str,
    str | None,
    int | None,
    int | None,
    int | None,
    str | None,
    str | None,
    int | None,
    str | None,
    str | None,
    int | None,
    str | None,
    str | None,
    str | None,
    int | None,
    str | None,
    int | None,
    int | None,
    int,
    int | None,
    str | None,
    int | None,
    int | None,
    int | None,
    int | None,
    int | None,
    int | None,
    str | None,
    int | None,
    int | None,
    str | None,
    str,
]


def dodaj(conn: sqlite3.Connection, wiersz: WierszNieobecnosci) -> int:
    """Wstawia wiersz i zwraca jego id. Sprawdzają go wyzwalacze bazy, więc zła wartość rzuca `IntegrityError`."""
    wartosci: dict[str, SqlWartosc] = {
        "umowa_placowa_id": wiersz.umowa_placowa_id,
        "miesiac_naleznosci": wiersz.miesiac_naleznosci,
        "kod": _nazwa(wiersz.kod),
        "od": wiersz.okres.od.isoformat(),
        "do": wiersz.okres.do.isoformat(),
        "wyplaca": _nazwa(wiersz.wyplaca),
        "dni": wiersz.dni,
        "kwota_gr": _grosze(wiersz.kwota),
        "w_tym_podwyzszenie_gr": _grosze(wiersz.w_tym_podwyzszenie),
        "podstawa_wymiaru": _dziesietna(wiersz.podstawa_wymiaru),
        "data_wyplaty": _dzien(wiersz.data_wyplaty),
        "lista_plac_id": wiersz.lista_plac_id,
        "rodzaj_opieki": _nazwa(wiersz.rodzaj_opieki),
        "przyczyna": _nazwa(wiersz.przyczyna),
        "drugi_rodzic": _liczba_tak_nie(wiersz.drugi_rodzic),
        "wniosek_30a_data": _dzien(wiersz.wniosek_30a_data),
        "data_porodu": _dzien(wiersz.data_porodu),
        "urodzenie_dziecka": _dzien(wiersz.urodzenie_dziecka),
        "inni_moga_zapewnic_opieke": _liczba_tak_nie(wiersz.inni_moga_zapewnic_opieke),
        "wymiar_pracy": _dziesietna(wiersz.wymiar_pracy),
        "zasilek_bezrobotnej_gr": _grosze(wiersz.zasilek_bezrobotnej),
        "rodzicielski_w_pierwszym_roku": _liczba_tak_nie(wiersz.rodzicielski_w_pierwszym_roku),
        "przeniesione": int(wiersz.przeniesione),
        "pobiera_wynagrodzenie": _liczba_tak_nie(wiersz.pobiera_wynagrodzenie),
        "wariant_wniosku": _nazwa(wiersz.wariant_wniosku),
        "dziecko_do_2_lat": _liczba_tak_nie(wiersz.dziecko_do_2_lat),
        "pobiera_zasilek_bezrobotnych": _liczba_tak_nie(wiersz.pobiera_zasilek_bezrobotnych),
        "dni_czesci_drugiego_rodzica": wiersz.dni_czesci_drugiego_rodzica,
        "nie_wykorzystano_rodzicielskiego": _liczba_tak_nie(wiersz.nie_wykorzystano_rodzicielskiego),
        "wyrownanie_do_100": _liczba_tak_nie(wiersz.wyrownanie_do_100),
        "wyrownanie_macierzynskiego_gr": _grosze(wiersz.wyrownanie_macierzynskiego),
        "wyrownanie_miesiac_naleznosci": wiersz.wyrownanie_miesiac_naleznosci,
        "obliczenie_id": wiersz.obliczenie_id,
        "cofa_id": wiersz.cofa_id,
        "powod_cofniecia": wiersz.powod_cofniecia,
        "utworzono": chwila_utc(wiersz.utworzono),
    }
    kolumny = ", ".join(f'"{nazwa}"' for nazwa in wartosci)
    znaki = ", ".join("?" for _ in wartosci)
    kursor = conn.execute(
        f"INSERT INTO {_TABELA} ({kolumny}) VALUES ({znaki})", tuple(wartosci.values())
    )
    if kursor.lastrowid is None:
        raise RuntimeError("SQLite nie zwrócił id nowego wiersza zasiłku.")
    return kursor.lastrowid


def czynne(
    conn: sqlite3.Connection,
    umowa_id: int,
    okres: Okres | None,
    kody: tuple[KodNieobecnosci, ...],
) -> tuple[WierszNieobecnosci, ...]:
    """Czynne wiersze jednej umowy o podanych kodach, które nakładają się na okres. `None` to bez ograniczenia dat."""
    return _wybierz(conn, ["z.umowa_placowa_id = ?"], [umowa_id], okres, kody)


def czynne_osoby(
    conn: sqlite3.Connection,
    osoba_id: int,
    okres: Okres | None,
    kody: tuple[KodNieobecnosci, ...],
) -> tuple[WierszNieobecnosci, ...]:
    """Jak `czynne`, ale ze wszystkich umów osoby. Zasiłek wiąże się z numerem umowy, czyli id pierwszego okna."""
    warunek = "z.umowa_placowa_id IN (SELECT umowa_nr FROM umowa_placowa WHERE osoba_id = ?)"
    return _wybierz(conn, [warunek], [osoba_id], okres, kody)


def poprzednia_podstawa(
    conn: sqlite3.Connection, umowa_id: int, przed: date
) -> PoprzedniaPodstawa | None:
    """Podstawa z ostatniego czynnego zasiłku zakończonego przed `przed`. Przerwy i wyrównanie 315 są pomijane.

    `None` znaczy brak takiego zasiłku albo wiersz przeniesiony bez podstawy. Wtedy podstawę liczy się z list płac.
    """
    znaki = ", ".join("?" for _ in _KODY_PODSTAWY)
    wiersz: tuple[str, str | None] | None = conn.execute(
        f'SELECT z."do", z.podstawa_wymiaru FROM {_TABELA} AS z '
        f"WHERE {_CZYNNY} AND z.umowa_placowa_id = ? AND z.kod IN ({znaki}) AND z.\"do\" < ? "
        'ORDER BY z."do" DESC, z.id DESC LIMIT 1',
        (umowa_id, *(kod.value for kod in _KODY_PODSTAWY), przed.isoformat()),
    ).fetchone()
    if wiersz is None:
        return None
    koniec, podstawa = wiersz
    if podstawa is None:
        return None
    return PoprzedniaPodstawa(koniec=date.fromisoformat(koniec), podstawa=Decimal(podstawa))


def wiersz_po_id(conn: sqlite3.Connection, wiersz_id: int) -> WierszNieobecnosci | None:
    """Wiersz o tym numerze, także cofnięty i cofający. Nie filtruje czynności."""
    surowy: _Surowy | None = conn.execute(
        f"SELECT {_WYBOR} FROM {_TABELA} AS z WHERE z.id = ?", (wiersz_id,)
    ).fetchone()
    return None if surowy is None else _z_wiersza(surowy)


def czynny(conn: sqlite3.Connection, wiersz_id: int) -> bool:
    return conn.execute(f"SELECT 1 FROM {_TABELA} AS z WHERE z.id = ? AND {_CZYNNY}", (wiersz_id,)).fetchone() is not None


def sprawdz_nakladanie(k: Kontekst, umowa_id: int, okres: Okres) -> None:
    """Odmowa, gdy okres ma wspólny dzień z czynnym wierszem tej umowy (poza 315) albo z 331 z listy, której nie zastąpiła korekta."""
    zasilek = k.conn.execute(
        f'SELECT 1 FROM {_TABELA} AS z WHERE {_CZYNNY} AND z.umowa_placowa_id = ? AND z.kod <> ? '
        'AND z."od" <= ? AND z."do" >= ? LIMIT 1',
        (umowa_id, _KOD_WYROWNANIA, okres.do.isoformat(), okres.od.isoformat()),
    ).fetchone()
    lista = k.conn.execute(
        'SELECT 1 FROM lista_plac_nieobecnosc AS n JOIN lista_plac AS l ON l.id = n.lista_plac_id '
        'WHERE n.umowa_placowa_id = ? AND n."od" <= ? AND n."do" >= ? '
        'AND NOT EXISTS (SELECT 1 FROM lista_plac AS c WHERE c.koryguje_id = l.id) LIMIT 1',
        (umowa_id, okres.do.isoformat(), okres.od.isoformat()),
    ).fetchone()
    if zasilek is not None or lista is not None:
        raise Odmowa(
            "place.nieobecnosc_naklada_sie",
            "W tym okresie jest już inna nieobecność tej umowy.",
            "Popraw daty albo cofnij tamten wpis.",
            pole="okres",
        )


def ustaw_wyplate(conn: sqlite3.Connection, wiersz_id: int, dzien: date) -> None:
    conn.execute(f"UPDATE {_TABELA} SET data_wyplaty = ? WHERE id = ?", (dzien.isoformat(), wiersz_id))


def lancuch_list(conn: sqlite3.Connection, lista_id: int) -> tuple[int, ...]:
    """Ta lista i listy wcześniejsze w łańcuchu `koryguje_id`."""
    wiersze = conn.execute(
        "WITH RECURSIVE lancuch(id) AS (SELECT ? UNION ALL "
        "SELECT l.koryguje_id FROM lista_plac AS l JOIN lancuch AS c ON l.id = c.id WHERE l.koryguje_id IS NOT NULL) "
        "SELECT id FROM lancuch",
        (lista_id,),
    ).fetchall()
    return tuple(int(wiersz[0]) for wiersz in wiersze)


def platnik_bez_wyplaty(conn: sqlite3.Connection, lista_ids: tuple[int, ...]) -> tuple[int, ...]:
    """Czynne wiersze płatnika z tych list, którym dzień wypłaty jeszcze nie wpisano."""
    if not lista_ids:
        return ()
    znaki = ", ".join("?" for _ in lista_ids)
    wiersze = conn.execute(
        f"SELECT z.id FROM {_TABELA} AS z WHERE {_CZYNNY} AND z.lista_plac_id IN ({znaki}) "
        "AND z.wyplaca = 'platnik' AND z.data_wyplaty IS NULL ORDER BY z.id",
        lista_ids,
    ).fetchall()
    return tuple(int(wiersz[0]) for wiersz in wiersze)


@dataclass(frozen=True, slots=True)
class ZapisanyWniosek:
    id: int
    umowa_placowa_id: int
    data_porodu: date
    zlozono: date | None
    miesiac_naleznosci: str
    zasilek_nieobecnosc_id: int | None
    cofa_id: int | None
    cofniety: bool


_CZYNNY_WNIOSEK: Final = (
    "w.cofa_id IS NULL AND NOT EXISTS (SELECT 1 FROM wniosek_wyrownania_macierzynskiego AS c WHERE c.cofa_id = w.id)"
)


def czynny_wniosek(conn: sqlite3.Connection, umowa_id: int, porod: date) -> int | None:
    wiersz = conn.execute(
        f"SELECT w.id FROM {TABELA_WNIOSKU} AS w WHERE {_CZYNNY_WNIOSEK} AND w.umowa_placowa_id = ? AND w.data_porodu = ?",
        (umowa_id, porod.isoformat()),
    ).fetchone()
    return None if wiersz is None else int(wiersz[0])


def wniosek_po_id(conn: sqlite3.Connection, wniosek_id: int) -> ZapisanyWniosek | None:
    wiersz = conn.execute(
        f"SELECT w.id, w.umowa_placowa_id, w.data_porodu, w.zlozono, w.miesiac_naleznosci, "
        f"w.zasilek_nieobecnosc_id, w.cofa_id, NOT ({_CZYNNY_WNIOSEK}) FROM {TABELA_WNIOSKU} AS w WHERE w.id = ?",
        (wniosek_id,),
    ).fetchone()
    if wiersz is None:
        return None
    id_, umowa_id, porod, zlozono, miesiac, zasilek_id, cofa_id, cofniety = wiersz
    return ZapisanyWniosek(
        id=int(id_),
        umowa_placowa_id=int(umowa_id),
        data_porodu=date.fromisoformat(porod),
        zlozono=None if zlozono is None else date.fromisoformat(zlozono),
        miesiac_naleznosci=str(miesiac),
        zasilek_nieobecnosc_id=None if zasilek_id is None else int(zasilek_id),
        cofa_id=None if cofa_id is None else int(cofa_id),
        cofniety=bool(cofniety),
    )


def dodaj_wniosek(
    conn: sqlite3.Connection,
    *,
    umowa_id: int,
    porod: date,
    zlozono: date | None,
    miesiac: str,
    zasilek_id: int | None,
    utworzono: datetime,
    cofa_id: int | None = None,
    powod: str | None = None,
) -> int:
    kursor = conn.execute(
        f"INSERT INTO {TABELA_WNIOSKU} (umowa_placowa_id, data_porodu, zlozono, miesiac_naleznosci, "
        "zasilek_nieobecnosc_id, cofa_id, powod_cofniecia, utworzono) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            umowa_id,
            porod.isoformat(),
            None if zlozono is None else zlozono.isoformat(),
            miesiac,
            zasilek_id,
            cofa_id,
            powod,
            chwila_utc(utworzono),
        ),
    )
    if kursor.lastrowid is None:
        raise RuntimeError("SQLite nie zwrócił id nowego wniosku.")
    return kursor.lastrowid


def _wybierz(
    conn: sqlite3.Connection,
    warunki_bazowe: list[str],
    parametry_bazowe: list[SqlWartosc],
    okres: Okres | None,
    kody: tuple[KodNieobecnosci, ...],
) -> tuple[WierszNieobecnosci, ...]:
    if not kody:
        return ()
    warunki = [_CZYNNY, *warunki_bazowe]
    parametry: list[SqlWartosc] = list(parametry_bazowe)
    if okres is not None:
        warunki.append('z."od" <= ? AND z."do" >= ?')
        parametry += [okres.do.isoformat(), okres.od.isoformat()]
    warunki.append(f"z.kod IN ({', '.join('?' for _ in kody)})")
    parametry += [kod.value for kod in kody]
    sql = f"SELECT {_WYBOR} FROM {_TABELA} AS z WHERE {' AND '.join(warunki)} ORDER BY z.\"od\", z.id"
    wiersze: list[_Surowy] = conn.execute(sql, tuple(parametry)).fetchall()
    return tuple(_z_wiersza(wiersz) for wiersz in wiersze)


def _z_wiersza(s: _Surowy) -> WierszNieobecnosci:
    (
        id_,
        umowa_placowa_id,
        miesiac_naleznosci,
        kod,
        od,
        do,
        wyplaca,
        dni,
        kwota_gr,
        w_tym_podwyzszenie_gr,
        podstawa_wymiaru,
        data_wyplaty,
        lista_plac_id,
        rodzaj_opieki,
        przyczyna,
        drugi_rodzic,
        wniosek_30a_data,
        data_porodu,
        urodzenie_dziecka,
        inni_moga_zapewnic_opieke,
        wymiar_pracy,
        zasilek_bezrobotnej_gr,
        rodzicielski_w_pierwszym_roku,
        przeniesione,
        pobiera_wynagrodzenie,
        wariant_wniosku,
        dziecko_do_2_lat,
        pobiera_zasilek_bezrobotnych,
        dni_czesci_drugiego_rodzica,
        nie_wykorzystano_rodzicielskiego,
        wyrownanie_do_100,
        wyrownanie_macierzynskiego_gr,
        wyrownanie_miesiac_naleznosci,
        obliczenie_id,
        cofa_id,
        powod_cofniecia,
        utworzono,
    ) = s
    return WierszNieobecnosci(
        id=id_,
        umowa_placowa_id=umowa_placowa_id,
        miesiac_naleznosci=miesiac_naleznosci,
        kod=KodNieobecnosci(kod),
        okres=Okres(date.fromisoformat(od), date.fromisoformat(do)),
        utworzono=datetime.fromisoformat(utworzono),
        wyplaca=_wyliczenie(Wyplacajacy, wyplaca),
        dni=dni,
        kwota=_zlotych(kwota_gr),
        w_tym_podwyzszenie=_zlotych(w_tym_podwyzszenie_gr),
        podstawa_wymiaru=_dziesietna_z_tekstu(podstawa_wymiaru),
        data_wyplaty=_dzien_z_tekstu(data_wyplaty),
        lista_plac_id=lista_plac_id,
        rodzaj_opieki=_wyliczenie(RodzajOpieki, rodzaj_opieki),
        przyczyna=_wyliczenie(PrzyczynaChoroby, przyczyna),
        drugi_rodzic=_tak_nie(drugi_rodzic),
        wniosek_30a_data=_dzien_z_tekstu(wniosek_30a_data),
        data_porodu=_dzien_z_tekstu(data_porodu),
        urodzenie_dziecka=_dzien_z_tekstu(urodzenie_dziecka),
        inni_moga_zapewnic_opieke=_tak_nie(inni_moga_zapewnic_opieke),
        wymiar_pracy=_dziesietna_z_tekstu(wymiar_pracy),
        zasilek_bezrobotnej=_zlotych(zasilek_bezrobotnej_gr),
        rodzicielski_w_pierwszym_roku=_tak_nie(rodzicielski_w_pierwszym_roku),
        przeniesione=bool(przeniesione),
        pobiera_wynagrodzenie=_tak_nie(pobiera_wynagrodzenie),
        wariant_wniosku=_wyliczenie(WariantWniosku, wariant_wniosku),
        dziecko_do_2_lat=_tak_nie(dziecko_do_2_lat),
        pobiera_zasilek_bezrobotnych=_tak_nie(pobiera_zasilek_bezrobotnych),
        dni_czesci_drugiego_rodzica=dni_czesci_drugiego_rodzica,
        nie_wykorzystano_rodzicielskiego=_tak_nie(nie_wykorzystano_rodzicielskiego),
        wyrownanie_do_100=_tak_nie(wyrownanie_do_100),
        wyrownanie_macierzynskiego=_zlotych(wyrownanie_macierzynskiego_gr),
        wyrownanie_miesiac_naleznosci=wyrownanie_miesiac_naleznosci,
        obliczenie_id=obliczenie_id,
        cofa_id=cofa_id,
        powod_cofniecia=powod_cofniecia,
    )


def _nazwa(wartosc: Enum | None) -> str | None:
    return None if wartosc is None else str(wartosc.value)


def _grosze(kwota: Decimal | None) -> int | None:
    return None if kwota is None else na_grosze(kwota)


def _zlotych(grosze: int | None) -> Decimal | None:
    return None if grosze is None else z_groszy(grosze)


def _dziesietna(wartosc: Decimal | None) -> str | None:
    # Zapis stałoprzecinkowy, bo domyślny tekst Decimala potrafi dać notację wykładniczą.
    return None if wartosc is None else format(wartosc, "f")


def _dziesietna_z_tekstu(tekst: str | None) -> Decimal | None:
    return None if tekst is None else Decimal(tekst)


def _dzien(dzien: date | None) -> str | None:
    return None if dzien is None else dzien.isoformat()


def _dzien_z_tekstu(tekst: str | None) -> date | None:
    return None if tekst is None else date.fromisoformat(tekst)


def _liczba_tak_nie(wartosc: bool | None) -> int | None:
    return None if wartosc is None else int(wartosc)


def _tak_nie(liczba: int | None) -> bool | None:
    return None if liczba is None else bool(liczba)


def _wyliczenie[E: Enum](typ: type[E], wartosc: str | None) -> E | None:
    return None if wartosc is None else typ(wartosc)
