"""SQL kartoteki składek właściciela: okresy, zakresy, zmiany i podstawa etatu. Zapisy idą tylko przez te funkcje."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime
from decimal import Decimal

from eliczydlo.moduly.zus.dane_kartoteka import (
    OkresOsoby,
    OkresWspolnika,
    PodstawaEtatu,
    PodstawaZdrowotnej,
    RodzajWspolnika,
    Skladka,
    TytulSkladek,
)
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.kwoty import z_groszy
from eliczydlo.silnik.okres import Okres

# Koniec okresu otwartego w porównaniach. Daty są tekstem RRRR-MM-DD, więc porządek tekstowy wystarcza.
_BEZ_KONCA = "9999-12-31"

# Wiersze tak jak je zwracają zapytania z tego pliku.
type _SurowyOkres = tuple[int, int, str, str, str | None, str | None, int | None, int | None]
type _SurowyOkresWspolnika = tuple[int, int, str, str | None, str, str | None, str | None, int | None, int | None, int | None]

_KOLUMNY_OKRESU = 'id, osoba_id, kod_tytulu, od, "do", zgloszono, podstawa_deklarowana_gr, wspolpracuje_z_osoba_id'
_KOLUMNY_WSPOLNIKA = 'id, osoba_id, rodzaj, kod_tytulu, od, "do", zgloszono, chorobowa, wniosek_er, podstawa_deklarowana_gr'


def _data(tekst: str | None) -> date | None:
    return None if tekst is None else date.fromisoformat(tekst)


def _flaga(wartosc: int | None) -> bool | None:
    return None if wartosc is None else wartosc == 1


def _bit(wartosc: bool | None) -> int | None:
    return None if wartosc is None else int(wartosc)


def _kwota(grosze: int | None) -> Decimal | None:
    return None if grosze is None else z_groszy(grosze)


def _zakres(conn: sqlite3.Connection, okres_id: int) -> tuple[Skladka, ...]:
    wiersze: list[tuple[str]] = conn.execute(
        "SELECT skladka FROM zakres_skladek WHERE okres_ubezpieczenia_id = ? AND wycofano IS NULL ORDER BY id",
        (okres_id,),
    ).fetchall()
    return tuple(Skladka(skladka) for (skladka,) in wiersze)


def _okres_osoby(conn: sqlite3.Connection, wiersz: _SurowyOkres) -> OkresOsoby:
    okres_id, osoba_id, kod, od, do, zgloszono, podstawa_gr, wspolpracuje_z = wiersz
    return OkresOsoby(
        id=okres_id,
        osoba_id=osoba_id,
        kod_tytulu=kod,
        od=date.fromisoformat(od),
        do=_data(do),
        zgloszono=_data(zgloszono),
        zakres=_zakres(conn, okres_id),
        podstawa_deklarowana=_kwota(podstawa_gr),
        wspolpracuje_z_osoba_id=wspolpracuje_z,
    )


def _okres_wspolnika(wiersz: _SurowyOkresWspolnika) -> OkresWspolnika:
    okres_id, osoba_id, rodzaj, kod, od, do, zgloszono, chorobowa, wniosek_er, podstawa_gr = wiersz
    return OkresWspolnika(
        id=okres_id,
        osoba_id=osoba_id,
        rodzaj=RodzajWspolnika(rodzaj),
        kod_tytulu=kod,
        od=date.fromisoformat(od),
        do=_data(do),
        zgloszono=_data(zgloszono),
        chorobowa=_flaga(chorobowa),
        wniosek_er=_flaga(wniosek_er),
        podstawa_deklarowana=_kwota(podstawa_gr),
    )


def wczytaj_okres(conn: sqlite3.Connection, okres_id: int) -> OkresOsoby | None:
    wiersz: _SurowyOkres | None = conn.execute(
        f"SELECT {_KOLUMNY_OKRESU} FROM okres_ubezpieczenia WHERE id = ?", (okres_id,)
    ).fetchone()
    return None if wiersz is None else _okres_osoby(conn, wiersz)


def okresy_osoby(conn: sqlite3.Connection, osoba_id: int, okres: Okres) -> tuple[OkresOsoby, ...]:
    wiersze: list[_SurowyOkres] = conn.execute(
        f'SELECT {_KOLUMNY_OKRESU} FROM okres_ubezpieczenia '
        'WHERE osoba_id = ? AND wycofano IS NULL AND od <= ? AND COALESCE("do", ?) >= ? ORDER BY od, id',
        (osoba_id, okres.do.isoformat(), _BEZ_KONCA, okres.od.isoformat()),
    ).fetchall()
    return tuple(_okres_osoby(conn, wiersz) for wiersz in wiersze)


def nakladajace_okresy(
    conn: sqlite3.Connection, osoba_id: int, od: date, do: date | None, pomin_id: int | None
) -> tuple[OkresOsoby, ...]:
    wiersze: list[_SurowyOkres] = conn.execute(
        f'SELECT {_KOLUMNY_OKRESU} FROM okres_ubezpieczenia '
        'WHERE osoba_id = ? AND wycofano IS NULL AND id <> ? AND od <= ? AND COALESCE("do", ?) >= ? ORDER BY od, id',
        (osoba_id, pomin_id or -1, do.isoformat() if do else _BEZ_KONCA, _BEZ_KONCA, od.isoformat()),
    ).fetchall()
    return tuple(_okres_osoby(conn, wiersz) for wiersz in wiersze)


def drugi_wlasciciel_okresu(conn: sqlite3.Connection, osoba_id: int, od: date, do: date | None) -> int | None:
    # Właściciel JDG to osoba z rolą `wlasciciel` z okresem ubezpieczenia w tych dniach (Y07-27).
    wiersz: tuple[int] | None = conn.execute(
        "SELECT ok.osoba_id FROM okres_ubezpieczenia ok JOIN osoba o ON o.id = ok.osoba_id "
        "WHERE o.rola = 'wlasciciel' AND ok.osoba_id <> ? AND ok.wycofano IS NULL AND ok.od <= ? "
        'AND COALESCE(ok."do", ?) >= ? ORDER BY ok.osoba_id LIMIT 1',
        (osoba_id, do.isoformat() if do else _BEZ_KONCA, _BEZ_KONCA, od.isoformat()),
    ).fetchone()
    return None if wiersz is None else int(wiersz[0])


def wspolnicy_nakladajace(conn: sqlite3.Connection, od: date, do: date | None) -> tuple[int, ...]:
    # Wspólnik płaci za okres, którego dotyka jego okno, więc liczy się każdy z wspólnym dniem, a osoba raz.
    wiersze: list[tuple[int]] = conn.execute(
        'SELECT DISTINCT osoba_id FROM wspolnik WHERE osoba_id IS NOT NULL AND od <= ? AND COALESCE("do", ?) >= ? '
        "ORDER BY osoba_id",
        (do.isoformat() if do else _BEZ_KONCA, _BEZ_KONCA, od.isoformat()),
    ).fetchall()
    return tuple(osoba for (osoba,) in wiersze)


def dodaj_okres(
    conn: sqlite3.Connection,
    *,
    osoba_id: int,
    kod_tytulu: str,
    od: date,
    do: date | None,
    zgloszono: date | None,
    podstawa_zdrowotnej: PodstawaZdrowotnej,
    podstawa_gr: int | None,
    wspolpracuje_z: int | None,
    teraz: datetime,
) -> int:
    kursor = conn.execute(
        'INSERT INTO okres_ubezpieczenia (osoba_id, kod_tytulu, od, "do", zgloszono, podstawa_zdrowotnej, '
        "podstawa_deklarowana_gr, wspolpracuje_z_osoba_id, utworzono) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            osoba_id,
            kod_tytulu,
            od.isoformat(),
            _iso(do),
            _iso(zgloszono),
            podstawa_zdrowotnej.value,
            podstawa_gr,
            wspolpracuje_z,
            chwila_utc(teraz),
        ),
    )
    return int(kursor.lastrowid or 0)


def popraw_okres(
    conn: sqlite3.Connection,
    okres_id: int,
    *,
    osoba_id: int,
    kod_tytulu: str,
    od: date,
    do: date | None,
    zgloszono: date | None,
    podstawa_zdrowotnej: PodstawaZdrowotnej,
    podstawa_gr: int | None,
    wspolpracuje_z: int | None,
) -> None:
    conn.execute(
        'UPDATE okres_ubezpieczenia SET osoba_id = ?, kod_tytulu = ?, od = ?, "do" = ?, zgloszono = ?, '
        "podstawa_zdrowotnej = ?, podstawa_deklarowana_gr = ?, wspolpracuje_z_osoba_id = ? WHERE id = ?",
        (
            osoba_id,
            kod_tytulu,
            od.isoformat(),
            _iso(do),
            _iso(zgloszono),
            podstawa_zdrowotnej.value,
            podstawa_gr,
            wspolpracuje_z,
            okres_id,
        ),
    )


def ustaw_koniec_okresu(conn: sqlite3.Connection, okres_id: int, do: date) -> None:
    conn.execute('UPDATE okres_ubezpieczenia SET "do" = ? WHERE id = ?', (do.isoformat(), okres_id))


def wycofaj_zakres(conn: sqlite3.Connection, okres_id: int, teraz: datetime) -> None:
    # Zakres nie usuwa się, więc poprawka zaznacza stare wiersze datą zamiast je kasować.
    conn.execute(
        "UPDATE zakres_skladek SET wycofano = ? WHERE okres_ubezpieczenia_id = ? AND wycofano IS NULL",
        (chwila_utc(teraz), okres_id),
    )


def dodaj_zakres(conn: sqlite3.Connection, okres_id: int, skladka: Skladka, teraz: datetime) -> None:
    conn.execute(
        "INSERT INTO zakres_skladek (okres_ubezpieczenia_id, skladka, utworzono) VALUES (?, ?, ?)",
        (okres_id, skladka.value, chwila_utc(teraz)),
    )


def wczytaj_okres_wspolnika(conn: sqlite3.Connection, okres_id: int) -> OkresWspolnika | None:
    wiersz: _SurowyOkresWspolnika | None = conn.execute(
        f"SELECT {_KOLUMNY_WSPOLNIKA} FROM okres_wspolnika WHERE id = ?", (okres_id,)
    ).fetchone()
    return None if wiersz is None else _okres_wspolnika(wiersz)


def okresy_wspolnika(conn: sqlite3.Connection, osoba_id: int, okres: Okres) -> tuple[OkresWspolnika, ...]:
    wiersze: list[_SurowyOkresWspolnika] = conn.execute(
        f"SELECT {_KOLUMNY_WSPOLNIKA} FROM okres_wspolnika "
        'WHERE osoba_id = ? AND wycofano IS NULL AND od <= ? AND COALESCE("do", ?) >= ? ORDER BY od, id',
        (osoba_id, okres.do.isoformat(), _BEZ_KONCA, okres.od.isoformat()),
    ).fetchall()
    return tuple(_okres_wspolnika(wiersz) for wiersz in wiersze)


def nakladajace_okresy_wspolnika(
    conn: sqlite3.Connection,
    osoba_id: int,
    rodzaj: RodzajWspolnika,
    od: date,
    do: date | None,
    pomin_id: int | None,
) -> tuple[OkresWspolnika, ...]:
    wiersze: list[_SurowyOkresWspolnika] = conn.execute(
        f"SELECT {_KOLUMNY_WSPOLNIKA} FROM okres_wspolnika "
        'WHERE osoba_id = ? AND rodzaj = ? AND wycofano IS NULL AND id <> ? AND od <= ? AND COALESCE("do", ?) >= ? '
        "ORDER BY od, id",
        (osoba_id, rodzaj.value, pomin_id or -1, do.isoformat() if do else _BEZ_KONCA, _BEZ_KONCA, od.isoformat()),
    ).fetchall()
    return tuple(_okres_wspolnika(wiersz) for wiersz in wiersze)


def drugi_jednoosobowa_zoo(conn: sqlite3.Connection, osoba_id: int, od: date, do: date | None) -> int | None:
    # Kontrola drugiego właściciela spółki z o.o.: inna osoba z jednoosobową zoo w tych dniach.
    wiersz: tuple[int] | None = conn.execute(
        "SELECT osoba_id FROM okres_wspolnika WHERE rodzaj = 'jednoosobowa_zoo' AND osoba_id <> ? "
        'AND wycofano IS NULL AND od <= ? AND COALESCE("do", ?) >= ? ORDER BY osoba_id LIMIT 1',
        (osoba_id, do.isoformat() if do else _BEZ_KONCA, _BEZ_KONCA, od.isoformat()),
    ).fetchone()
    return None if wiersz is None else int(wiersz[0])


def dodaj_okres_wspolnika(
    conn: sqlite3.Connection,
    *,
    osoba_id: int,
    rodzaj: RodzajWspolnika,
    kod_tytulu: str | None,
    od: date,
    do: date | None,
    zgloszono: date | None,
    chorobowa: bool | None,
    wniosek_er: bool | None,
    podstawa_gr: int | None,
    teraz: datetime,
) -> int:
    kursor = conn.execute(
        'INSERT INTO okres_wspolnika (osoba_id, rodzaj, kod_tytulu, od, "do", zgloszono, chorobowa, wniosek_er, '
        "podstawa_deklarowana_gr, utworzono) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            osoba_id,
            rodzaj.value,
            kod_tytulu,
            od.isoformat(),
            _iso(do),
            _iso(zgloszono),
            _bit(chorobowa),
            _bit(wniosek_er),
            podstawa_gr,
            chwila_utc(teraz),
        ),
    )
    return int(kursor.lastrowid or 0)


def popraw_okres_wspolnika(
    conn: sqlite3.Connection,
    okres_id: int,
    *,
    osoba_id: int,
    rodzaj: RodzajWspolnika,
    kod_tytulu: str | None,
    od: date,
    do: date | None,
    zgloszono: date | None,
    chorobowa: bool | None,
    wniosek_er: bool | None,
    podstawa_gr: int | None,
) -> None:
    conn.execute(
        'UPDATE okres_wspolnika SET osoba_id = ?, rodzaj = ?, kod_tytulu = ?, od = ?, "do" = ?, zgloszono = ?, '
        "chorobowa = ?, wniosek_er = ?, podstawa_deklarowana_gr = ? WHERE id = ?",
        (
            osoba_id,
            rodzaj.value,
            kod_tytulu,
            od.isoformat(),
            _iso(do),
            _iso(zgloszono),
            _bit(chorobowa),
            _bit(wniosek_er),
            podstawa_gr,
            okres_id,
        ),
    )


def dodaj_zmiane_chorobowej(conn: sqlite3.Connection, okres_id: int, od: date, chorobowa: bool, teraz: datetime) -> int:
    kursor = conn.execute(
        "INSERT INTO okres_wspolnika_chorobowa (okres_wspolnika_id, od, chorobowa, utworzono) VALUES (?, ?, ?, ?)",
        (okres_id, od.isoformat(), int(chorobowa), chwila_utc(teraz)),
    )
    return int(kursor.lastrowid or 0)


def ostatnia_zmiana_chorobowej(conn: sqlite3.Connection, okres_id: int, dzien: date) -> bool | None:
    # Zmiana z cofnięciem i cofnięta zmiana się nie liczą. Zmiana działa od swojego pierwszego dnia.
    wiersz: tuple[int] | None = conn.execute(
        "SELECT c.chorobowa FROM okres_wspolnika_chorobowa c WHERE c.okres_wspolnika_id = ? AND c.od <= ? "
        "AND c.cofa_id IS NULL AND NOT EXISTS (SELECT 1 FROM okres_wspolnika_chorobowa x WHERE x.cofa_id = c.id) "
        "ORDER BY c.od DESC, c.id DESC LIMIT 1",
        (okres_id, dzien.isoformat()),
    ).fetchone()
    return None if wiersz is None else wiersz[0] == 1


def dodaj_zmiane_tytulu(conn: sqlite3.Connection, okres_id: int, od: date, tytul: TytulSkladek, teraz: datetime) -> int:
    kursor = conn.execute(
        "INSERT INTO okres_wspolnika_tytul (okres_wspolnika_id, od, tytul, utworzono) VALUES (?, ?, ?, ?)",
        (okres_id, od.isoformat(), tytul.value, chwila_utc(teraz)),
    )
    return int(kursor.lastrowid or 0)


def ostatni_tytul(conn: sqlite3.Connection, okres_id: int, dzien: date) -> TytulSkladek | None:
    wiersz: tuple[str] | None = conn.execute(
        "SELECT t.tytul FROM okres_wspolnika_tytul t WHERE t.okres_wspolnika_id = ? AND t.od <= ? "
        "AND t.cofa_id IS NULL AND NOT EXISTS (SELECT 1 FROM okres_wspolnika_tytul x WHERE x.cofa_id = t.id) "
        "ORDER BY t.od DESC, t.id DESC LIMIT 1",
        (okres_id, dzien.isoformat()),
    ).fetchone()
    return None if wiersz is None else TytulSkladek(wiersz[0])


def osoby_wspolpracujace(conn: sqlite3.Connection, platnik_id: int, miesiac: Okres) -> tuple[int, ...]:
    wiersze: list[tuple[int]] = conn.execute(
        "SELECT DISTINCT ok.osoba_id FROM okres_ubezpieczenia ok WHERE ok.wycofano IS NULL "
        'AND ok.wspolpracuje_z_osoba_id = ? AND ok.od <= ? AND COALESCE(ok."do", ?) >= ? ORDER BY ok.osoba_id',
        (platnik_id, miesiac.do.isoformat(), _BEZ_KONCA, miesiac.od.isoformat()),
    ).fetchall()
    return tuple(osoba for (osoba,) in wiersze)


def bez_platnika_w_miesiacu(conn: sqlite3.Connection, miesiac: Okres) -> bool:
    # Osoba współpracująca bez płatnika nie może wypaść po cichu z DRA, więc wykrycie jest odmową.
    wiersz: tuple[int] | None = conn.execute(
        "SELECT 1 FROM okres_ubezpieczenia ok JOIN osoba o ON o.id = ok.osoba_id "
        "WHERE o.rola = 'osoba_wspolpracujaca' AND ok.wspolpracuje_z_osoba_id IS NULL AND ok.wycofano IS NULL "
        'AND ok.od <= ? AND COALESCE(ok."do", ?) >= ? LIMIT 1',
        (miesiac.do.isoformat(), _BEZ_KONCA, miesiac.od.isoformat()),
    ).fetchone()
    return wiersz is not None


def podstawa_etatu_gr(conn: sqlite3.Connection, osoba_id: int, dzien: date) -> int | None:
    wiersz: tuple[int] | None = conn.execute(
        "SELECT kwota_gr FROM podstawa_etatu WHERE osoba_id = ? AND wycofano IS NULL AND od <= ? "
        'AND COALESCE("do", ?) >= ? ORDER BY od DESC, id DESC LIMIT 1',
        (osoba_id, dzien.isoformat(), _BEZ_KONCA, dzien.isoformat()),
    ).fetchone()
    return None if wiersz is None else int(wiersz[0])


def skladka_reczna_gr(
    conn: sqlite3.Connection, osoba_id: int | None, wspolnik_id: int | None, miesiac: str, rodzaj: str
) -> int | None:
    # Czynny wpis to ten, którego nikt nie cofnął. Zero jest wpisem, więc brak wiersza to dopiero `None`.
    wiersz: tuple[int] | None = conn.execute(
        "SELECT s.kwota_gr FROM skladka_reczna s WHERE s.osoba_id IS ? AND s.wspolnik_id IS ? "
        "AND s.miesiac = ? AND s.rodzaj = ? AND s.cofa_id IS NULL "
        "AND NOT EXISTS (SELECT 1 FROM skladka_reczna c WHERE c.cofa_id = s.id) LIMIT 1",
        (osoba_id, wspolnik_id, miesiac, rodzaj),
    ).fetchone()
    return None if wiersz is None else int(wiersz[0])


# Wiersz ręcznej składki: id, osoba, wspólnik, miesiąc RRRR-MM, rodzaj i kwota w groszach.
type SurowaReczna = tuple[int, int | None, int | None, str, str, int]


def zapisz_skladke_reczna(
    conn: sqlite3.Connection,
    *,
    osoba_id: int | None,
    wspolnik_id: int | None,
    miesiac: str,
    rodzaj: str,
    kwota_gr: int,
    teraz: datetime,
) -> int:
    kursor = conn.execute(
        "INSERT INTO skladka_reczna (osoba_id, wspolnik_id, miesiac, rodzaj, kwota_gr, utworzono) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (osoba_id, wspolnik_id, miesiac, rodzaj, kwota_gr, chwila_utc(teraz)),
    )
    if kursor.lastrowid is None:
        raise RuntimeError("SQLite nie zwrócił numeru zapisanej składki ręcznej.")
    return int(kursor.lastrowid)


def czynna_skladka_reczna(conn: sqlite3.Connection, wpis_id: int) -> SurowaReczna | None:
    # Cofnięty wpis i wiersz cofnięcia nie są czynne, więc cofa się tylko to, co jeszcze liczy.
    wiersz: SurowaReczna | None = conn.execute(
        "SELECT s.id, s.osoba_id, s.wspolnik_id, s.miesiac, s.rodzaj, s.kwota_gr FROM skladka_reczna s "
        "WHERE s.id = ? AND s.cofa_id IS NULL AND NOT EXISTS (SELECT 1 FROM skladka_reczna c WHERE c.cofa_id = s.id)",
        (wpis_id,),
    ).fetchone()
    return wiersz


def cofnij_skladke_reczna(conn: sqlite3.Connection, wpis_id: int, powod: str, teraz: datetime) -> int:
    kursor = conn.execute(
        "INSERT INTO skladka_reczna (osoba_id, wspolnik_id, miesiac, rodzaj, kwota_gr, cofa_id, powod_cofniecia, utworzono) "
        "SELECT osoba_id, wspolnik_id, miesiac, rodzaj, kwota_gr, id, ?, ? FROM skladka_reczna WHERE id = ?",
        (powod, chwila_utc(teraz), wpis_id),
    )
    if kursor.lastrowid is None:
        raise RuntimeError("SQLite nie zwrócił numeru cofnięcia składki ręcznej.")
    return int(kursor.lastrowid)


# Wycofanie i cofnięcie wierszy kartoteki wspólnika. Nazwy tabel idą do SQL tylko z tych zbiorów, nigdy z danych.
_TABELE_WYCOFANIA = ("okres_ubezpieczenia", "ulga_skladkowa", "okres_wspolnika", "podstawa_etatu")
_TABELE_Z_OSOBA = ("okres_ubezpieczenia", "okres_wspolnika", "podstawa_etatu")
_TABELE_DECYZJI = ("okres_wspolnika_chorobowa", "okres_wspolnika_tytul")
_KOLUMNA_DECYZJI = {"okres_wspolnika_chorobowa": "chorobowa", "okres_wspolnika_tytul": "tytul"}
_WIERSZE_OKNA = {
    "okres_ubezpieczenia": 'SELECT osoba_id, od, "do", wycofano FROM okres_ubezpieczenia WHERE id = ?',
    "ulga_skladkowa": 'SELECT o.osoba_id, u.od, u."do", u.wycofano FROM ulga_skladkowa u '
    "JOIN okres_ubezpieczenia o ON o.id = u.okres_ubezpieczenia_id WHERE u.id = ?",
    "okres_wspolnika": 'SELECT osoba_id, od, "do", wycofano FROM okres_wspolnika WHERE id = ?',
    "podstawa_etatu": 'SELECT osoba_id, od, "do", wycofano FROM podstawa_etatu WHERE id = ?',
}


def wiersz_okna(conn: sqlite3.Connection, tabela: str, wiersz_id: int) -> tuple[int, date, date | None, bool] | None:
    # Zwraca osobę, początek, koniec i to, czy wiersz już wycofano. Ulga ma osobę przez swój okres ubezpieczenia.
    wiersz: tuple[int, str, str | None, str | None] | None = conn.execute(
        _WIERSZE_OKNA[tabela], (wiersz_id,)
    ).fetchone()
    if wiersz is None:
        return None
    osoba_id, od, do, wycofano = wiersz
    return osoba_id, date.fromisoformat(od), _data(do), wycofano is not None


def id_aktywnych(conn: sqlite3.Connection, tabela: str, osoba_id: int) -> tuple[int, ...]:
    if tabela not in _TABELE_Z_OSOBA:
        raise ValueError(f"Tabela {tabela} nie ma kolumny osoba_id.")
    wiersze: list[tuple[int]] = conn.execute(
        f"SELECT id FROM {tabela} WHERE osoba_id = ? AND wycofano IS NULL ORDER BY id", (osoba_id,)
    ).fetchall()
    return tuple(wiersz[0] for wiersz in wiersze)


def wycofaj_wiersz(conn: sqlite3.Connection, tabela: str, wiersz_id: int, teraz: datetime) -> None:
    # Poprawka zaznacza stary wiersz datą wycofania, zamiast go usuwać.
    if tabela not in _TABELE_WYCOFANIA:
        raise ValueError(f"Tabela {tabela} nie ma wycofania.")
    conn.execute(
        f"UPDATE {tabela} SET wycofano = ? WHERE id = ? AND wycofano IS NULL", (chwila_utc(teraz), wiersz_id)
    )


def wycofaj_okres_ubezpieczenia(conn: sqlite3.Connection, okres_id: int, teraz: datetime) -> None:
    # Okres cofa też swoje ulgi i zakres, żeby po nim nie zostały wiersze bez okresu.
    wycofaj_wiersz(conn, "okres_ubezpieczenia", okres_id, teraz)
    ulgi: list[tuple[int]] = conn.execute(
        "SELECT id FROM ulga_skladkowa WHERE okres_ubezpieczenia_id = ? AND wycofano IS NULL", (okres_id,)
    ).fetchall()
    for (ulga_id,) in ulgi:
        wycofaj_wiersz(conn, "ulga_skladkowa", ulga_id, teraz)
    wycofaj_zakres(conn, okres_id, teraz)


def liczba_ulg_okresu(conn: sqlite3.Connection, okres_id: int) -> int:
    wiersz: tuple[int] = conn.execute(
        "SELECT COUNT(*) FROM ulga_skladkowa WHERE okres_ubezpieczenia_id = ? AND wycofano IS NULL", (okres_id,)
    ).fetchone()
    return wiersz[0]


def _czynne_zmiany_sql(tabela: str) -> str:
    # Czynna zmiana nie ma cofnięcia, a cofnięcie jest osobnym wierszem wskazującym na zmianę.
    return (
        f"SELECT c.id FROM {tabela} c WHERE c.okres_wspolnika_id = ? AND c.cofa_id IS NULL "
        f"AND NOT EXISTS (SELECT 1 FROM {tabela} x WHERE x.cofa_id = c.id)"
    )


def liczba_czynnych_decyzji(conn: sqlite3.Connection, okres_wspolnika_id: int) -> int:
    return sum(
        len(conn.execute(_czynne_zmiany_sql(tabela), (okres_wspolnika_id,)).fetchall()) for tabela in _TABELE_DECYZJI
    )


def cofnij_zmiane(
    conn: sqlite3.Connection, tabela: str, zmiana_id: int, powod: str, teraz: datetime
) -> int:
    kolumna = _KOLUMNA_DECYZJI[tabela]
    kursor = conn.execute(
        f"INSERT INTO {tabela} (okres_wspolnika_id, od, {kolumna}, cofa_id, powod_cofniecia, utworzono) "
        f"SELECT okres_wspolnika_id, od, {kolumna}, id, ?, ? FROM {tabela} WHERE id = ?",
        (powod, chwila_utc(teraz), zmiana_id),
    )
    if kursor.lastrowid is None:
        raise RuntimeError("SQLite nie zwrócił numeru cofnięcia zmiany wspólnika.")
    return int(kursor.lastrowid)


def cofnij_decyzje_okresu(conn: sqlite3.Connection, okres_wspolnika_id: int, powod: str, teraz: datetime) -> None:
    for tabela in _TABELE_DECYZJI:
        zmiany: list[tuple[int]] = conn.execute(_czynne_zmiany_sql(tabela), (okres_wspolnika_id,)).fetchall()
        for (zmiana_id,) in zmiany:
            cofnij_zmiane(conn, tabela, zmiana_id, powod, teraz)


def czynna_zmiana(conn: sqlite3.Connection, tabela: str, zmiana_id: int) -> tuple[int, date, int | str] | None:
    # Wartość wraca surowa: 1 albo 0 dla chorobowej, kod tytułu dla tytułu.
    wiersz: tuple[int, str, int | str] | None = conn.execute(
        f"SELECT c.okres_wspolnika_id, c.od, c.{_KOLUMNA_DECYZJI[tabela]} FROM {tabela} c WHERE c.id = ? "
        "AND c.cofa_id IS NULL AND NOT EXISTS (SELECT 1 FROM "
        f"{tabela} x WHERE x.cofa_id = c.id)",
        (zmiana_id,),
    ).fetchone()
    if wiersz is None:
        return None
    okres_id, od, wartosc = wiersz
    return okres_id, date.fromisoformat(od), wartosc


def ostatni_tytul_od(conn: sqlite3.Connection, okres_wspolnika_id: int, dzien: date) -> date | None:
    wiersz: tuple[str] | None = conn.execute(
        "SELECT t.od FROM okres_wspolnika_tytul t WHERE t.okres_wspolnika_id = ? AND t.od <= ? "
        "AND t.cofa_id IS NULL AND NOT EXISTS (SELECT 1 FROM okres_wspolnika_tytul x WHERE x.cofa_id = t.id) "
        "ORDER BY t.od DESC, t.id DESC LIMIT 1",
        (okres_wspolnika_id, dzien.isoformat()),
    ).fetchone()
    return None if wiersz is None else date.fromisoformat(wiersz[0])


def ma_wspolpracujacych(conn: sqlite3.Connection, osoba_id: int) -> bool:
    wiersz: tuple[int] | None = conn.execute(
        "SELECT 1 FROM okres_ubezpieczenia WHERE wspolpracuje_z_osoba_id = ? AND wycofano IS NULL LIMIT 1",
        (osoba_id,),
    ).fetchone()
    return wiersz is not None


def czynne_skladki_osoby(conn: sqlite3.Connection, osoba_id: int) -> tuple[SurowaReczna, ...]:
    # Składki osoby to wpisy na nią samą oraz na jej wspólnickie okna. Okna sprawdza usługa, bo zależą od roku.
    wiersze: list[SurowaReczna] = conn.execute(
        "SELECT s.id, s.osoba_id, s.wspolnik_id, s.miesiac, s.rodzaj, s.kwota_gr FROM skladka_reczna s "
        "WHERE (s.osoba_id = ? OR s.wspolnik_id IN (SELECT id FROM wspolnik WHERE osoba_id = ?)) "
        "AND s.cofa_id IS NULL AND NOT EXISTS (SELECT 1 FROM skladka_reczna c WHERE c.cofa_id = s.id) "
        "ORDER BY s.miesiac, s.id",
        (osoba_id, osoba_id),
    ).fetchall()
    return tuple(wiersze)


type _SurowyEtat = tuple[int, int, str, str | None, int]


def _etat(wiersz: _SurowyEtat) -> PodstawaEtatu:
    etat_id, osoba_id, od, do, kwota_gr = wiersz
    return PodstawaEtatu(
        id=etat_id, osoba_id=osoba_id, od=date.fromisoformat(od), do=_data(do), kwota=z_groszy(kwota_gr)
    )


def wczytaj_etat(conn: sqlite3.Connection, etat_id: int) -> PodstawaEtatu | None:
    wiersz: _SurowyEtat | None = conn.execute(
        'SELECT id, osoba_id, od, "do", kwota_gr FROM podstawa_etatu WHERE id = ? AND wycofano IS NULL',
        (etat_id,),
    ).fetchone()
    return None if wiersz is None else _etat(wiersz)


def nakladajace_etaty(
    conn: sqlite3.Connection, osoba_id: int, od: date, do: date | None, pomin_id: int | None
) -> tuple[PodstawaEtatu, ...]:
    wiersze: list[_SurowyEtat] = conn.execute(
        'SELECT id, osoba_id, od, "do", kwota_gr FROM podstawa_etatu WHERE osoba_id = ? AND wycofano IS NULL '
        'AND id <> ? AND od <= ? AND COALESCE("do", ?) >= ? ORDER BY od, id',
        (osoba_id, pomin_id or -1, do.isoformat() if do else _BEZ_KONCA, _BEZ_KONCA, od.isoformat()),
    ).fetchall()
    return tuple(_etat(wiersz) for wiersz in wiersze)


def dodaj_etat(
    conn: sqlite3.Connection, *, osoba_id: int, od: date, do: date | None, kwota_gr: int, teraz: datetime
) -> int:
    kursor = conn.execute(
        'INSERT INTO podstawa_etatu (osoba_id, od, "do", kwota_gr, utworzono) VALUES (?, ?, ?, ?, ?)',
        (osoba_id, od.isoformat(), _iso(do), kwota_gr, chwila_utc(teraz)),
    )
    return int(kursor.lastrowid or 0)


def popraw_etat(conn: sqlite3.Connection, etat_id: int, *, od: date, do: date | None, kwota_gr: int) -> None:
    # Poprawka zmienia wiersz w miejscu: tabela nie ma wyzwalacza na zmianę, a dziennik trzyma wartości przed i po.
    conn.execute(
        'UPDATE podstawa_etatu SET od = ?, "do" = ?, kwota_gr = ? WHERE id = ?',
        (od.isoformat(), _iso(do), kwota_gr, etat_id),
    )


def _iso(dzien: date | None) -> str | None:
    return None if dzien is None else dzien.isoformat()
