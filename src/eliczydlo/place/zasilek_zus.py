"""Zasiłek chorobowy zgłaszany w ZUSRSA kodem i okresem, bez listy płac.

Dwa tory: zasiłek wypłacany przez ZUS (płatnik do 20 ubezpieczonych, art. 61 ust. 1 pkt 2 lit. a)
nie ma dni ani kwoty w ZUSRSA (migracja 0090); zasiłek wypłacany przez płatnika (ponad 20) ma dni
(III.B p5) i kwotę (III.B p6) z `place.zasilki`, a DRA rozlicza kwotę ze składek (migracja 0091).
Oba tory są poza `nieobecnosc_listy_plac`: zasiłek nie jest wynagrodzeniem płatnika. Klucz to
miesiąc należności, a daty zasiłku leżą w tym miesiącu. Zasiłek z ZUS idzie do RSA za ten miesiąc, czyli za
miesiąc choroby, bez względu na to, kiedy ZUS go wypłacił. Zasiłek płatnika idzie z listą do DRA miesiąca
wypłaty. Odmowy i reguły są w `uslugi.place`.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

_KOLUMNY = (
    "id, umowa_placowa_id, miesiac_naleznosci, kod_swiadczenia, okres_od, okres_do, liczba_dni, kwota, "
    "pobiera_wynagrodzenie, rodzaj_opieki, wariant_wniosku, dziecko_do_2_lat, wniosek_30a_data, data_porodu, "
    "pobiera_zasilek_dla_bezrobotnych, kwota_zasilku_bezrobotnego, przyczyna_100, dni_czesci_drugiego_rodzica, "
    "wymiar_pracy, nie_wykorzystano_urlopu_rodzicielskiego, wyrownanie_do_100, wyrownanie_macierzynskiego, "
    "podstawa_wymiaru, wyrownanie_miesiac_naleznosci, wniosek_id"
)


@dataclass(frozen=True)
class ZasilekZus:
    id: int
    umowa_id: int
    miesiac_naleznosci: str
    kod_swiadczenia: str
    okres_od: date
    okres_do: date
    #: Dni zasiłkowe (III.B p5) i kwota (III.B p6); oba puste dla zasiłku wypłacanego przez ZUS.
    liczba_dni: int | None
    kwota: Decimal | None
    #: Czy płatnik dopisuje wynagrodzenie od tego zasiłku (DRA V.02); zawsze False dla zasiłku z ZUS.
    pobiera_wynagrodzenie: bool
    #: Rodzaj opieki (312, art. 32 ust. 1 ustawy zasiłkowej); None dla pozostałych kodów.
    rodzaj_opieki: str | None
    #: Wariant wysokości (311 i 319, art. 31 ust. 1-3); None dla pozostałych kodów.
    wariant_wniosku: str | None
    #: Wyjątek z art. 34 (312): True, gdy chore dziecko ma do 2 lat; None, gdy pole nie dotyczy.
    dziecko_do_2_lat: bool | None
    #: Data złożenia wniosku z art. 30a (wariant `art_30a`); None dla pozostałych wariantów.
    wniosek_30a_data: date | None
    #: Data porodu (311 i 319 z wariantem `art_30a`): od niej liczy się termin wniosku z art. 30a ust. 1.
    data_porodu: date | None
    #: Odpowiedź o zasiłku dla bezrobotnych (art. 17c ust. 6) przy podwyższeniu; None, gdy program jej nie pyta.
    pobiera_zasilek_dla_bezrobotnych: bool | None
    #: Kwota zasiłku dla bezrobotnych po zaliczce na PIT (art. 17c ust. 6), wpisana przy „tak”; None w pozostałych.
    kwota_zasilku_bezrobotnego: Decimal | None
    #: Przyczyna z art. 11 ust. 2 przy 313 (`brak` to 80 %, pozostałe 100 %); None dla pozostałych kodów.
    przyczyna_100: str | None
    #: Dni zasiłku przypadające na część urlopu rodzicielskiego drugiego rodzica (art. 31 ust. 3f); tylko 319.
    dni_czesci_drugiego_rodzica: int | None
    #: Wymiar czasu pracy przy urlopie rodzicielskim (art. 31 ust. 4a), ułamek etatu; tylko 319.
    wymiar_pracy: Decimal | None
    #: Brak wykorzystania urlopu rodzicielskiego w pierwszym roku (art. 31 ust. 3g); 319 i 311 z art. 30a.
    nie_wykorzystano_urlopu_rodzicielskiego: bool | None
    #: Wniosek o wyrównanie do 100 % (art. 31 ust. 4); tylko 311 z art. 30a.
    wyrownanie_do_100: bool | None
    #: Jednorazowe wyrównanie do 100 % (art. 31 ust. 4), osobno od `kwota`; tylko 311 z wnioskiem, po pierwszym roku.
    wyrownanie_macierzynskiego: Decimal | None
    #: Podstawa wymiaru przyjęta przy powstaniu niezdolności (art. 36 ust. 1, art. 43); None, gdy ZUS wypłaca zasiłek.
    podstawa_wymiaru: Decimal | None
    #: Miesiąc listy, na którą wchodzi wyrównanie tego zasiłku (art. 31 ust. 4); None, gdy wyrównania nie ma.
    wyrownanie_miesiac_naleznosci: str | None
    #: Wniosek o wyrównanie, którego kwota jest na tym wierszu; może leżeć na innej umowie tej osoby. None, gdy brak.
    wniosek_id: int | None


def _z_wiersza(w: tuple) -> ZasilekZus:
    return ZasilekZus(
        id=w[0],
        umowa_id=w[1],
        miesiac_naleznosci=w[2],
        kod_swiadczenia=w[3],
        okres_od=date.fromisoformat(w[4]),
        okres_do=date.fromisoformat(w[5]),
        liczba_dni=w[6],
        kwota=None if w[7] is None else Decimal(w[7]),
        pobiera_wynagrodzenie=bool(w[8]),
        rodzaj_opieki=w[9],
        wariant_wniosku=w[10],
        dziecko_do_2_lat=None if w[11] is None else bool(w[11]),
        wniosek_30a_data=None if w[12] is None else date.fromisoformat(w[12]),
        data_porodu=None if w[13] is None else date.fromisoformat(w[13]),
        pobiera_zasilek_dla_bezrobotnych=None if w[14] is None else bool(w[14]),
        kwota_zasilku_bezrobotnego=None if w[15] is None else Decimal(w[15]),
        przyczyna_100=w[16],
        dni_czesci_drugiego_rodzica=w[17],
        wymiar_pracy=None if w[18] is None else Decimal(w[18]),
        nie_wykorzystano_urlopu_rodzicielskiego=None if w[19] is None else bool(w[19]),
        wyrownanie_do_100=None if w[20] is None else bool(w[20]),
        wyrownanie_macierzynskiego=None if w[21] is None else Decimal(w[21]),
        podstawa_wymiaru=None if w[22] is None else Decimal(w[22]),
        wyrownanie_miesiac_naleznosci=w[23],
        wniosek_id=w[24],
    )


def wstaw(
    conn: sqlite3.Connection,
    *,
    umowa_id: int,
    miesiac_naleznosci: str,
    kod_swiadczenia: str,
    okres_od: date,
    okres_do: date,
    liczba_dni: int | None,
    kwota: Decimal | None,
    pobiera_wynagrodzenie: bool,
    rodzaj_opieki: str | None,
    wariant_wniosku: str | None,
    dziecko_do_2_lat: bool | None,
    wniosek_30a_data: date | None,
    data_porodu: date | None,
    pobiera_zasilek_dla_bezrobotnych: bool | None,
    kwota_zasilku_bezrobotnego: Decimal | None,
    przyczyna_100: str | None,
    dni_czesci_drugiego_rodzica: int | None,
    wymiar_pracy: Decimal | None,
    nie_wykorzystano_urlopu_rodzicielskiego: bool | None,
    wyrownanie_do_100: bool | None,
    wyrownanie_macierzynskiego: Decimal | None,
    podstawa_wymiaru: Decimal | None,
) -> int:
    kursor = conn.execute(
        "INSERT INTO nieobecnosc_zus_rsa "
        "(umowa_placowa_id, miesiac_naleznosci, kod_swiadczenia, okres_od, okres_do, liczba_dni, kwota, "
        "pobiera_wynagrodzenie, rodzaj_opieki, wariant_wniosku, dziecko_do_2_lat, wniosek_30a_data, data_porodu, "
        "pobiera_zasilek_dla_bezrobotnych, kwota_zasilku_bezrobotnego, przyczyna_100, dni_czesci_drugiego_rodzica, "
        "wymiar_pracy, nie_wykorzystano_urlopu_rodzicielskiego, wyrownanie_do_100, wyrownanie_macierzynskiego, "
        "podstawa_wymiaru) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            umowa_id,
            miesiac_naleznosci,
            kod_swiadczenia,
            okres_od.isoformat(),
            okres_do.isoformat(),
            liczba_dni,
            None if kwota is None else str(kwota),
            int(pobiera_wynagrodzenie),
            rodzaj_opieki,
            wariant_wniosku,
            None if dziecko_do_2_lat is None else int(dziecko_do_2_lat),
            None if wniosek_30a_data is None else wniosek_30a_data.isoformat(),
            None if data_porodu is None else data_porodu.isoformat(),
            None if pobiera_zasilek_dla_bezrobotnych is None else int(pobiera_zasilek_dla_bezrobotnych),
            None if kwota_zasilku_bezrobotnego is None else str(kwota_zasilku_bezrobotnego),
            przyczyna_100,
            dni_czesci_drugiego_rodzica,
            None if wymiar_pracy is None else str(wymiar_pracy),
            None if nie_wykorzystano_urlopu_rodzicielskiego is None else int(nie_wykorzystano_urlopu_rodzicielskiego),
            None if wyrownanie_do_100 is None else int(wyrownanie_do_100),
            None if wyrownanie_macierzynskiego is None else str(wyrownanie_macierzynskiego),
            None if podstawa_wymiaru is None else str(podstawa_wymiaru),
        ),
    )
    return int(kursor.lastrowid or 0)


def dla_miesiaca(conn: sqlite3.Connection, miesiac_naleznosci: str) -> tuple[ZasilekZus, ...]:
    wiersze = conn.execute(
        f"SELECT {_KOLUMNY} FROM nieobecnosc_zus_rsa WHERE miesiac_naleznosci = ? ORDER BY id",
        (miesiac_naleznosci,),
    ).fetchall()
    return tuple(_z_wiersza(w) for w in wiersze)


def z_zus_do_miesiaca(conn: sqlite3.Connection, *, od: str, do: str) -> tuple[ZasilekZus, ...]:
    """Zasiłki wypłacane przez ZUS (bez kwoty) za miesiące od `od` do `do` włącznie."""
    wiersze = conn.execute(
        f"SELECT {_KOLUMNY} FROM nieobecnosc_zus_rsa "
        "WHERE kwota IS NULL AND miesiac_naleznosci BETWEEN ? AND ? ORDER BY miesiac_naleznosci, id",
        (od, do),
    ).fetchall()
    return tuple(_z_wiersza(w) for w in wiersze)


def platnika_przed_miesiacem(conn: sqlite3.Connection, miesiac_naleznosci: str) -> tuple[ZasilekZus, ...]:
    """Zasiłki wypłacane przez płatnika (z kwotą) za miesiące przed `miesiac_naleznosci`."""
    wiersze = conn.execute(
        f"SELECT {_KOLUMNY} FROM nieobecnosc_zus_rsa "
        "WHERE kwota IS NOT NULL AND miesiac_naleznosci < ? ORDER BY miesiac_naleznosci, id",
        (miesiac_naleznosci,),
    ).fetchall()
    return tuple(_z_wiersza(w) for w in wiersze)


def bez_pozycji_na_liscie(conn: sqlite3.Connection, zasilki: tuple[ZasilekZus, ...]) -> tuple[ZasilekZus, ...]:
    """Zasiłki, których umowa nie ma pozycji z zasiłkiem płatnika na żadnej liście (każdego statusu) za ich miesiąc
    należności. Zasiłek z taką pozycją ma miesiąc DRA z tej listy, więc odsiew idzie w SQL, zanim czyta się pliki DRA."""
    z_pozycja = {
        wiersz[0]
        for wiersz in conn.execute(
            "SELECT z.id FROM nieobecnosc_zus_rsa AS z WHERE z.kwota IS NOT NULL AND EXISTS ("
            "SELECT 1 FROM pozycja_listy_plac AS p JOIN lista_plac AS l ON l.id = p.lista_plac_id "
            "WHERE p.umowa_placowa_id = z.umowa_placowa_id AND l.miesiac_naleznosci = z.miesiac_naleznosci "
            "AND CAST(p.zasilek_platnika AS REAL) > 0)"
        ).fetchall()
    }
    return tuple(z for z in zasilki if z.id not in z_pozycja)


def dla_umowy_w_miesiacu(
    conn: sqlite3.Connection, umowa_id: int, miesiac_naleznosci: str
) -> tuple[ZasilekZus, ...]:
    wiersze = conn.execute(
        f"SELECT {_KOLUMNY} FROM nieobecnosc_zus_rsa "
        "WHERE umowa_placowa_id = ? AND miesiac_naleznosci = ? ORDER BY id",
        (umowa_id, miesiac_naleznosci),
    ).fetchall()
    return tuple(_z_wiersza(w) for w in wiersze)


def wyrownanie_do_wyplaty_w_miesiacu(conn: sqlite3.Connection, umowa_id: int, miesiac_naleznosci: str) -> Decimal:
    """Suma wyrównań do 100 % (art. 31 ust. 4), które wnioski tej umowy wpisały na listę za `miesiac_naleznosci`.
    Kwota należy do umowy wniosku, także gdy wiersz 311 leży na innej umowie tej osoby. Wyrównanie wchodzi na listę
    miesiąca wniosku, jak zasiłek płatnika."""
    wiersze = conn.execute(
        "SELECT n.wyrownanie_macierzynskiego FROM nieobecnosc_zus_rsa AS n "
        "JOIN wniosek_wyrownania_macierzynskiego AS w ON w.id = n.wniosek_id "
        "WHERE w.umowa_placowa_id = ? AND w.miesiac_naleznosci = ? "
        "AND n.wyrownanie_macierzynskiego IS NOT NULL",
        (umowa_id, miesiac_naleznosci),
    ).fetchall()
    return sum((Decimal(w[0]) for w in wiersze), Decimal(0))


@dataclass(frozen=True)
class WniosekWyrownania:
    """Wniosek o jednorazowe wyrównanie do 100 % (art. 31 ust. 4) jednej umowy za jeden poród."""

    id: int
    umowa_id: int
    data_porodu: date
    #: Miesiąc listy, na którą wchodzi wyrównanie.
    miesiac_naleznosci: str
    #: Wpis 311, z którym wniosek zapisano; None, gdy złożono go bez nowego zasiłku w miesiącu.
    zasilek_id: int | None


_KOLUMNY_WNIOSKU = "id, umowa_placowa_id, data_porodu, miesiac_naleznosci, zasilek_id"


def _z_wniosku(w: tuple) -> WniosekWyrownania:
    return WniosekWyrownania(
        id=w[0],
        umowa_id=w[1],
        data_porodu=date.fromisoformat(w[2]),
        miesiac_naleznosci=w[3],
        zasilek_id=w[4],
    )


def wnioski_osoby(conn: sqlite3.Connection, ubezpieczony_id: int) -> tuple[WniosekWyrownania, ...]:
    """Wnioski o wyrównanie wszystkich umów tej osoby: art. 31 ust. 4 dotyczy osoby, nie umowy."""
    wiersze = conn.execute(
        f"SELECT {_KOLUMNY_WNIOSKU} FROM wniosek_wyrownania_macierzynskiego "
        "WHERE umowa_placowa_id IN (SELECT id FROM umowa_placowa WHERE ubezpieczony_id = ?) ORDER BY id",
        (ubezpieczony_id,),
    ).fetchall()
    return tuple(_z_wniosku(w) for w in wiersze)


def wniosek_dla_porodu(
    conn: sqlite3.Connection, ubezpieczony_id: int, data_porodu: date
) -> WniosekWyrownania | None:
    """Pierwszy wniosek za ten poród, na dowolnej umowie tej osoby, albo None. Osoba ma co najwyżej jeden wniosek
    za poród: pilnuje tego usługa w transakcji zapisu."""
    w = conn.execute(
        f"SELECT {_KOLUMNY_WNIOSKU} FROM wniosek_wyrownania_macierzynskiego "
        "WHERE umowa_placowa_id IN (SELECT id FROM umowa_placowa WHERE ubezpieczony_id = ?) "
        "AND data_porodu = ? ORDER BY id LIMIT 1",
        (ubezpieczony_id, data_porodu.isoformat()),
    ).fetchone()
    return None if w is None else _z_wniosku(w)


def wstaw_wniosek(
    conn: sqlite3.Connection,
    *,
    umowa_id: int,
    data_porodu: date,
    miesiac_naleznosci: str,
    zasilek_id: int | None,
) -> int:
    kursor = conn.execute(
        "INSERT INTO wniosek_wyrownania_macierzynskiego "
        "(umowa_placowa_id, data_porodu, miesiac_naleznosci, zasilek_id) VALUES (?, ?, ?, ?)",
        (umowa_id, data_porodu.isoformat(), miesiac_naleznosci, zasilek_id),
    )
    return int(kursor.lastrowid or 0)


def wniosek_z_wpisu(conn: sqlite3.Connection, zasilek_id: int) -> WniosekWyrownania | None:
    """Wniosek o wyrównanie zapisany z tym wpisem 311, albo None."""
    w = conn.execute(
        f"SELECT {_KOLUMNY_WNIOSKU} FROM wniosek_wyrownania_macierzynskiego WHERE zasilek_id = ?",
        (zasilek_id,),
    ).fetchone()
    return None if w is None else _z_wniosku(w)


def wyczysc_wyrownanie(conn: sqlite3.Connection, *, wniosek_id: int) -> None:
    """Zdejmuje wyrównanie z każdego wiersza, który wniosek objal: zeruje kwotę, miesiąc listy i `wniosek_id`.
    Wołający ma transakcję i sprawdził, że na liście nie ma pozycji umowy wniosku."""
    conn.execute(
        "UPDATE nieobecnosc_zus_rsa SET wyrownanie_macierzynskiego = NULL, wyrownanie_miesiac_naleznosci = NULL, "
        "wniosek_id = NULL WHERE wniosek_id = ?",
        (wniosek_id,),
    )


def odczytaj_wniosek(conn: sqlite3.Connection, wniosek_id: int) -> WniosekWyrownania | None:
    w = conn.execute(
        f"SELECT {_KOLUMNY_WNIOSKU} FROM wniosek_wyrownania_macierzynskiego WHERE id = ?", (wniosek_id,)
    ).fetchone()
    return None if w is None else _z_wniosku(w)


def wnioski_bez_wpisu_miesiaca(conn: sqlite3.Connection, miesiac_naleznosci: str) -> tuple[WniosekWyrownania, ...]:
    """Wnioski za `miesiac_naleznosci` złożone bez wpisu 311: te nie mają wiersza w ZUSRSA, więc widok miesiąca
    pokazuje je osobno."""
    wiersze = conn.execute(
        f"SELECT {_KOLUMNY_WNIOSKU} FROM wniosek_wyrownania_macierzynskiego "
        "WHERE miesiac_naleznosci = ? AND zasilek_id IS NULL ORDER BY id",
        (miesiac_naleznosci,),
    ).fetchall()
    return tuple(_z_wniosku(w) for w in wiersze)


def kwota_wniosku(conn: sqlite3.Connection, wniosek: WniosekWyrownania) -> Decimal:
    """Suma wyrównań, które wniosek wpisał na zasiłki 311 pierwszego roku (kwota idąca na jego listę)."""
    wiersze = conn.execute(
        "SELECT wyrownanie_macierzynskiego FROM nieobecnosc_zus_rsa "
        "WHERE wniosek_id = ? AND wyrownanie_macierzynskiego IS NOT NULL",
        (wniosek.id,),
    ).fetchall()
    return sum((Decimal(w[0]) for w in wiersze), Decimal(0))


def usun_wniosek(conn: sqlite3.Connection, wniosek_id: int) -> None:
    conn.execute("DELETE FROM wniosek_wyrownania_macierzynskiego WHERE id = ?", (wniosek_id,))


def wyrownania_w_miesiacu(conn: sqlite3.Connection, miesiac_naleznosci: str) -> tuple[tuple[int, Decimal], ...]:
    """Wyrównania do 100 % (art. 31 ust. 4), które idą na listę za `miesiac_naleznosci`, jako (umowa wniosku, kwota)."""
    wiersze = conn.execute(
        "SELECT w.umowa_placowa_id, n.wyrownanie_macierzynskiego FROM nieobecnosc_zus_rsa AS n "
        "JOIN wniosek_wyrownania_macierzynskiego AS w ON w.id = n.wniosek_id "
        "WHERE w.miesiac_naleznosci = ? AND n.wyrownanie_macierzynskiego IS NOT NULL ORDER BY n.id",
        (miesiac_naleznosci,),
    ).fetchall()
    return tuple((int(w[0]), Decimal(w[1])) for w in wiersze)


def dla_osoby_w_roku(conn: sqlite3.Connection, ubezpieczony_id: int, rok: int) -> tuple[ZasilekZus, ...]:
    """Zasiłki wszystkich umów tej osoby z pierwszego do ostatniego dnia roku kalendarzowego.

    Limit art. 33 ust. 1-2 jest na ubezpieczonego, nie na umowę: druga umowa tej samej osoby w roku nie zaczyna licznika."""
    wiersze = conn.execute(
        f"SELECT {_KOLUMNY} FROM nieobecnosc_zus_rsa "
        "WHERE umowa_placowa_id IN (SELECT id FROM umowa_placowa WHERE ubezpieczony_id = ?) "
        "AND miesiac_naleznosci LIKE ? ORDER BY id",
        (ubezpieczony_id, f"{rok:04d}-%"),
    ).fetchall()
    return tuple(_z_wiersza(w) for w in wiersze)


def chorobowe_osoby(conn: sqlite3.Connection, ubezpieczony_id: int) -> tuple[ZasilekZus, ...]:
    """Zasiłki chorobowe 313 tej osoby na wszystkich jej umowach: okres zasiłkowy liczy się po osobie, a nie po
    umowie (art. 9 ust. 1 ustawy zasiłkowej: wlicza się wszystkie okresy niezdolności do pracy)."""
    wiersze = conn.execute(
        f"SELECT {_KOLUMNY} FROM nieobecnosc_zus_rsa WHERE kod_swiadczenia = '313' AND umowa_placowa_id IN "
        "(SELECT id FROM umowa_placowa WHERE ubezpieczony_id = ?) ORDER BY id",
        (ubezpieczony_id,),
    ).fetchall()
    return tuple(_z_wiersza(w) for w in wiersze)


def liczba_w_okresie_osoby(conn: sqlite3.Connection, ubezpieczony_id: int, od: date, do: date) -> int:
    """Zasiłki ZUS tej osoby na dowolnej umowie, których okres nachodzi na [od, do]."""
    return int(
        conn.execute(
            "SELECT COUNT(*) FROM nieobecnosc_zus_rsa AS z "
            "JOIN umowa_placowa AS u ON u.id = z.umowa_placowa_id "
            "WHERE u.ubezpieczony_id = ? AND z.okres_od <= ? AND z.okres_do >= ?",
            (ubezpieczony_id, do.isoformat(), od.isoformat()),
        ).fetchone()[0]
    )


def odczytaj(conn: sqlite3.Connection, zasilek_id: int) -> ZasilekZus | None:
    w = conn.execute(f"SELECT {_KOLUMNY} FROM nieobecnosc_zus_rsa WHERE id = ?", (zasilek_id,)).fetchone()
    return None if w is None else _z_wiersza(w)


def usun(conn: sqlite3.Connection, zasilek_id: int) -> None:
    conn.execute("DELETE FROM nieobecnosc_zus_rsa WHERE id = ?", (zasilek_id,))
