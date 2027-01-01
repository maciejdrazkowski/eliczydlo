"""SQL modułu PCC: tabela `czynnosc_cywilnoprawna`, klasa DECYZJA. Zapisy idą tylko przez te funkcje."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime

from eliczydlo.moduly.pcc.dane import (
    CzasUzywania,
    DanePcc,
    DeklaracjaRodziny,
    FormaUmowy,
    Pozyczkodawca,
    Rodzaj,
    RodzajZmiany,
)
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.kwoty import na_grosze, z_groszy

# Wiersz czynności tak jak go zwraca SELECT z `_KOLUMNY_WIERSZA`.
type _Surowy = tuple[
    int,
    str,
    str,
    int,
    str | None,
    int | None,
    str | None,
    int | None,
    str | None,
    str | None,
    int | None,
    str | None,
    int | None,
    int | None,
    int | None,
    int | None,
    str | None,
    int | None,
    int | None,
    int | None,
    int,
]


@dataclass(frozen=True, slots=True)
class WierszCzynnosci:
    id: int
    dzien: date
    dane: DanePcc
    obliczenie_id: int | None
    cofnieta: bool


_KOLUMNY_WIERSZA = (
    "c.id, c.dzien, c.rodzaj, c.wartosc_gr, c.pozyczkodawca, c.oprocentowana, c.forma_umowy, c.oplaty_gr, "
    "c.rodzaj_zmiany, c.czas_uzywania, c.czesc_zwolniona_gr, c.dzien_umowy, "
    "c.wczesniej_gr, c.akt_notarialny, c.osoba_z_art_4a, c.pieniadze_na_rachunek, c.deklaracja, c.podatek_zaplacony, c.przewidziane_w_umowie, "
    "c.obliczenie_id, "
    "EXISTS (SELECT 1 FROM czynnosc_cywilnoprawna w WHERE w.cofa_id = c.id)"
)


def dodaj(conn: sqlite3.Connection, dzien: date, dane: DanePcc, obliczenie_id: int, teraz: datetime) -> int:
    kursor = conn.execute(
        "INSERT INTO czynnosc_cywilnoprawna "
        "(rodzaj, dzien, wartosc_gr, pozyczkodawca, oprocentowana, forma_umowy, oplaty_gr, "
        "rodzaj_zmiany, czas_uzywania, czesc_zwolniona_gr, dzien_umowy, "
        "wczesniej_gr, akt_notarialny, osoba_z_art_4a, pieniadze_na_rachunek, deklaracja, podatek_zaplacony, przewidziane_w_umowie, "
        "obliczenie_id, utworzono) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            dane.rodzaj.name,
            dzien.isoformat(),
            na_grosze(dane.wartosc),
            None if dane.pozyczkodawca is None else dane.pozyczkodawca.name,
            None if dane.oprocentowana is None else int(dane.oprocentowana),
            None if dane.forma_umowy is None else dane.forma_umowy.name,
            None if dane.oplaty is None else na_grosze(dane.oplaty),
            None if dane.rodzaj_zmiany is None else dane.rodzaj_zmiany.name,
            None if dane.czas_uzywania is None else dane.czas_uzywania.name,
            None if dane.czesc_zwolniona is None else na_grosze(dane.czesc_zwolniona),
            None if dane.dzien_umowy is None else dane.dzien_umowy.isoformat(),
            None if dane.wczesniej_od_tej_osoby is None else na_grosze(dane.wczesniej_od_tej_osoby),
            None if dane.akt_notarialny is None else int(dane.akt_notarialny),
            None if dane.osoba_z_art_4a is None else int(dane.osoba_z_art_4a),
            None if dane.pieniadze_na_rachunek is None else int(dane.pieniadze_na_rachunek),
            None if dane.deklaracja is None else dane.deklaracja.name,
            None if dane.podatek_zaplacony is None else int(dane.podatek_zaplacony),
            None if dane.przewidziane_w_umowie is None else int(dane.przewidziane_w_umowie),
            obliczenie_id,
            chwila_utc(teraz),
        ),
    )
    return int(kursor.lastrowid or 0)


def dodaj_cofniecie(conn: sqlite3.Connection, cofa_id: int, powod: str, teraz: datetime) -> int:
    # Wiersz cofający powtarza pola danych cofanego, żeby dziennik i wydruk nie zależały od starszego wiersza.
    kursor = conn.execute(
        "INSERT INTO czynnosc_cywilnoprawna "
        "(rodzaj, dzien, wartosc_gr, pozyczkodawca, oprocentowana, forma_umowy, oplaty_gr, "
        "rodzaj_zmiany, czas_uzywania, czesc_zwolniona_gr, dzien_umowy, "
        "wczesniej_gr, akt_notarialny, osoba_z_art_4a, pieniadze_na_rachunek, deklaracja, podatek_zaplacony, przewidziane_w_umowie, "
        "cofa_id, powod_cofniecia, utworzono) "
        "SELECT rodzaj, dzien, wartosc_gr, pozyczkodawca, oprocentowana, forma_umowy, oplaty_gr, "
        "rodzaj_zmiany, czas_uzywania, czesc_zwolniona_gr, dzien_umowy, "
        "wczesniej_gr, akt_notarialny, osoba_z_art_4a, pieniadze_na_rachunek, deklaracja, podatek_zaplacony, przewidziane_w_umowie, "
        "id, ?, ? FROM czynnosc_cywilnoprawna WHERE id = ?",
        (powod, chwila_utc(teraz), cofa_id),
    )
    return int(kursor.lastrowid or 0)


def wczytaj(conn: sqlite3.Connection, czynnosc_id: int) -> WierszCzynnosci | None:
    # Wiersz cofający nie jest czynnością, więc nie wraca jako wynik odczytu.
    wiersz: _Surowy | None = conn.execute(
        f"SELECT {_KOLUMNY_WIERSZA} FROM czynnosc_cywilnoprawna c WHERE c.id = ? AND c.cofa_id IS NULL",
        (czynnosc_id,),
    ).fetchone()
    return None if wiersz is None else _wiersz(wiersz)


def lista(conn: sqlite3.Connection) -> tuple[WierszCzynnosci, ...]:
    wiersze: list[_Surowy] = conn.execute(
        f"SELECT {_KOLUMNY_WIERSZA} FROM czynnosc_cywilnoprawna c "
        "WHERE c.cofa_id IS NULL AND NOT EXISTS (SELECT 1 FROM czynnosc_cywilnoprawna w WHERE w.cofa_id = c.id) "
        "ORDER BY c.dzien, c.id"
    ).fetchall()
    return tuple(_wiersz(wiersz) for wiersz in wiersze)


def _wiersz(wiersz: _Surowy) -> WierszCzynnosci:
    (
        id_,
        dzien,
        rodzaj,
        wartosc_gr,
        pozyczkodawca,
        oprocentowana,
        forma_umowy,
        oplaty_gr,
        rodzaj_zmiany,
        czas_uzywania,
        czesc_zwolniona_gr,
        dzien_umowy,
        wczesniej_gr,
        akt_notarialny,
        osoba_z_art_4a,
        pieniadze_na_rachunek,
        deklaracja,
        podatek_zaplacony,
        przewidziane_w_umowie,
        obliczenie_id,
        cofnieta,
    ) = wiersz
    return WierszCzynnosci(
        id=id_,
        dzien=date.fromisoformat(dzien),
        dane=DanePcc(
            rodzaj=Rodzaj[rodzaj],
            wartosc=z_groszy(wartosc_gr),
            pozyczkodawca=None if pozyczkodawca is None else Pozyczkodawca[pozyczkodawca],
            oprocentowana=None if oprocentowana is None else bool(oprocentowana),
            forma_umowy=None if forma_umowy is None else FormaUmowy[forma_umowy],
            oplaty=None if oplaty_gr is None else z_groszy(oplaty_gr),
            rodzaj_zmiany=None if rodzaj_zmiany is None else RodzajZmiany[rodzaj_zmiany],
            czas_uzywania=None if czas_uzywania is None else CzasUzywania[czas_uzywania],
            czesc_zwolniona=None if czesc_zwolniona_gr is None else z_groszy(czesc_zwolniona_gr),
            dzien_umowy=None if dzien_umowy is None else date.fromisoformat(dzien_umowy),
            wczesniej_od_tej_osoby=None if wczesniej_gr is None else z_groszy(wczesniej_gr),
            akt_notarialny=None if akt_notarialny is None else bool(akt_notarialny),
            osoba_z_art_4a=None if osoba_z_art_4a is None else bool(osoba_z_art_4a),
            pieniadze_na_rachunek=None if pieniadze_na_rachunek is None else bool(pieniadze_na_rachunek),
            deklaracja=None if deklaracja is None else DeklaracjaRodziny[deklaracja],
            podatek_zaplacony=None if podatek_zaplacony is None else bool(podatek_zaplacony),
            przewidziane_w_umowie=None if przewidziane_w_umowie is None else bool(przewidziane_w_umowie),
        ),
        obliczenie_id=obliczenie_id,
        cofnieta=bool(cofnieta),
    )


# Wybór zbiorczej deklaracji jest czynny, gdy nie ma wiersza, który go cofa. Cofający sam nie jest wyborem.
_CZYNNY_WYBOR_ZBIORCZY = (
    "w.cofa_id IS NULL AND NOT EXISTS (SELECT 1 FROM pcc_deklaracja_zbiorcza c WHERE c.cofa_id = w.id)"
)


def dodaj_zbiorcza(conn: sqlite3.Connection, miesiac: str, teraz: datetime) -> int:
    kursor = conn.execute(
        "INSERT INTO pcc_deklaracja_zbiorcza (miesiac, utworzono) VALUES (?, ?)",
        (miesiac, chwila_utc(teraz)),
    )
    return int(kursor.lastrowid or 0)


def dodaj_cofniecie_zbiorcza(conn: sqlite3.Connection, cofa_id: int, powod: str, teraz: datetime) -> int:
    # Wiersz cofający powtarza miesiąc cofanego wyboru, tak jak cofnięcie czynności powtarza jej dane.
    kursor = conn.execute(
        "INSERT INTO pcc_deklaracja_zbiorcza (miesiac, cofa_id, powod_cofniecia, utworzono) "
        "SELECT miesiac, id, ?, ? FROM pcc_deklaracja_zbiorcza WHERE id = ?",
        (powod, chwila_utc(teraz), cofa_id),
    )
    return int(kursor.lastrowid or 0)


def aktywny_wybor(conn: sqlite3.Connection, miesiac: str) -> int | None:
    wiersz: tuple[int] | None = conn.execute(
        f"SELECT w.id FROM pcc_deklaracja_zbiorcza w WHERE w.miesiac = ? AND {_CZYNNY_WYBOR_ZBIORCZY} "
        "ORDER BY w.id DESC LIMIT 1",
        (miesiac,),
    ).fetchone()
    return None if wiersz is None else int(wiersz[0])


def wybrane_miesiace(conn: sqlite3.Connection) -> tuple[str, ...]:
    wiersze: list[tuple[str]] = conn.execute(
        f"SELECT DISTINCT w.miesiac FROM pcc_deklaracja_zbiorcza w WHERE {_CZYNNY_WYBOR_ZBIORCZY} ORDER BY w.miesiac"
    ).fetchall()
    return tuple(wiersz[0] for wiersz in wiersze)
