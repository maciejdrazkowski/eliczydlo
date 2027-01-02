"""Usługa dokumentacji cen transferowych: transakcje roku z tabeli `transakcja_tp`, odpowiedzi formularza i obliczenie.

Transakcja zapisuje się jednym wierszem, a cofnięcie dopisuje wiersz z `cofa_id`. Odpowiedzi o grupie, wielkości,
analizie i żądaniu idą przez `odpowiedzi`, więc każda zmiana trafia do dziennika rdzenia.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from decimal import Decimal

from eliczydlo.moduly.cit.dane_dokumentacja_tp import (
    TEMAT_DOKUMENTACJI,
    TEMAT_ZADANIA,
    CofnijTransakcjeTp,
    DaneDokumentacjiTp,
    DodajTransakcjeTp,
    ListaTransakcjiTp,
    OdpowiedziDokumentacjiTp,
    OdpowiedziZadaniaTp,
    PokazTransakcjeTp,
    RodzajTransakcji,
    StronaTransakcji,
    TransakcjaTp,
    ZapiszDaneDokumentacjiTp,
    ZapiszZadanieTp,
)
from eliczydlo.moduly.cit.odpowiedzi import odpowiedzi, zapisz_odpowiedzi
from eliczydlo.moduly.cit.reguly_dokumentacja_tp import WYBOR_DOKUMENTACJI
from eliczydlo.moduly.rdzen import usluga_kurs
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import Zaokraglenie, na_grosze, z_groszy, zaokraglij
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja

_TABELA = "transakcja_tp"
_KOLUMNY = "t.id, t.nazwa, t.rodzaj, t.strona, t.wartosc_gr, t.powiazany, t.raj, t.zwolnienie"
_GROSZ = Decimal("0.01")
_PLN = "PLN"

type _Surowy = tuple[int, str, str, str, int, int, int | None, int]


def dokumentacja_tp(k: Kontekst, rok: Okres) -> Obliczenie:
    """Obowiązek dokumentacji za rok z transakcji i odpowiedzi. Nic nie zapisuje."""
    return _licz(k, _dane(k, rok))


def lista_transakcji_tp(k: Kontekst, p: PokazTransakcjeTp) -> ListaTransakcjiTp:
    return ListaTransakcjiTp(_czynne(k.conn, Okres(od=p.od, do=p.do)), uwagi=())


def dodaj_transakcje_tp(k: Kontekst, p: DodajTransakcjeTp) -> TransakcjaTp:
    nazwa = p.nazwa.strip()
    if not nazwa:
        raise Odmowa("cit.tp_nazwa_brak", "Wpisz nazwę transakcji.", "Uzupełnij pole.", pole="nazwa")
    if p.kwota <= 0 or p.kwota != p.kwota.quantize(_GROSZ):
        raise Odmowa(
            "cit.tp_wartosc",
            "Kwota musi być większa od zera i mieć pełne grosze.",
            "Popraw kwotę.",
            pole="kwota",
        )
    # Zwolnienie bez podstawy zostawia nieznany przepis, więc program odmawia zamiast zapisać transakcję bez niej
    if p.zwolnienie and not (p.podstawa_zwolnienia or "").strip():
        raise Odmowa(
            "cit.tp_podstawa_brak",
            "Transakcja jest zwolniona z dokumentacji, ale nie podano podstawy zwolnienia.",
            "Wpisz przepis, na podstawie którego transakcja jest zwolniona.",
            pole="podstawa_zwolnienia",
        )
    wartosc = _wartosc_zl(k, p)
    teraz = k.zegar.teraz()
    with transakcja(k.conn):
        transakcja_id = _wstaw(k.conn, p, nazwa, wartosc, teraz)
        wynik = TransakcjaTp(
            id=transakcja_id,
            nazwa=nazwa,
            rodzaj=p.rodzaj,
            strona=p.strona,
            wartosc=wartosc,
            powiazany=p.powiazany,
            raj=p.raj,
            zwolnienie=p.zwolnienie,
        )
        dziennik.zapisz(k, "cit.transakcja_tp_dodaj", _TABELA, transakcja_id, None, wynik)
    return wynik


def cofnij_transakcje_tp(k: Kontekst, p: CofnijTransakcjeTp) -> TransakcjaTp:
    if not p.powod.strip():
        raise Odmowa("cit.tp_brak_powodu", "Nie podano powodu.", "Wpisz jedno zdanie.", pole="powod")
    wpis = _czynna(k.conn, p.id)
    if wpis is None:
        raise Odmowa(
            "cit.tp_transakcja_nieznana",
            "Nie ma czynnej transakcji o tym numerze.",
            "Wybierz transakcję z listy.",
            pole="id",
        )
    teraz = k.zegar.teraz()
    with transakcja(k.conn):
        cofniecie_id = _cofnij(k.conn, p.id, p.powod, teraz)
        dziennik.zapisz(k, "cit.transakcja_tp_cofnij", _TABELA, cofniecie_id, wpis, None, powod=p.powod)
    return wpis


def zapisz_dane_dokumentacji(k: Kontekst, p: ZapiszDaneDokumentacjiTp) -> Obliczenie:
    okres = Okres(od=p.od, do=p.do)
    with transakcja(k.conn):
        zapisz_odpowiedzi(
            k,
            TEMAT_DOKUMENTACJI,
            okres,
            OdpowiedziDokumentacjiTp(
                mikro_lub_maly=p.mikro_lub_maly,
                konsolidacja=p.konsolidacja,
                skonsolidowane_sprawozdanie=p.skonsolidowane_sprawozdanie,
                przychody_grupy=p.przychody_grupy,
                dzien_ostatniej_analizy=p.dzien_ostatniej_analizy,
            ),
        )
        return _licz(k, _dane(k, okres))


def zapisz_zadanie_tp(k: Kontekst, p: ZapiszZadanieTp) -> Obliczenie:
    okres = Okres(od=p.od, do=p.do)
    with transakcja(k.conn):
        zapisz_odpowiedzi(k, TEMAT_ZADANIA, okres, OdpowiedziZadaniaTp(dzien_zadania=p.dzien_zadania))
        return _licz(k, _dane(k, okres))


def _wartosc_zl(k: Kontekst, p: DodajTransakcjeTp) -> Decimal:
    if p.waluta == _PLN:
        return p.kwota
    # Kurs bierze się z ostatniego dnia roboczego przed dniem operacji, jak w art. 11k ust. 4.
    kurs = usluga_kurs.kurs_nbp(k, p.waluta, p.dzien_operacji - timedelta(days=1)).kurs
    return zaokraglij(p.kwota * kurs, Zaokraglenie.GROSZ_OD_POLOWY)


def _licz(k: Kontekst, dane: DaneDokumentacjiTp) -> Obliczenie:
    return policz(
        WYBOR_DOKUMENTACJI,
        dane,
        cechy=k.firma.na_dzien(dane.koniec_roku),
        na_dzien=dane.koniec_roku,
        przepisy=k.przepisy,
    )


def _dane(k: Kontekst, rok: Okres) -> DaneDokumentacjiTp:
    odp = odpowiedzi(k, TEMAT_DOKUMENTACJI, rok)
    zadanie = odpowiedzi(k, TEMAT_ZADANIA, rok)
    return DaneDokumentacjiTp(
        koniec_roku=rok.do,
        transakcje=_czynne(k.conn, rok),
        mikro_lub_maly=odp.mikro_lub_maly,
        konsolidacja=odp.konsolidacja,
        skonsolidowane_sprawozdanie=odp.skonsolidowane_sprawozdanie,
        przychody_grupy=odp.przychody_grupy,
        dzien_ostatniej_analizy=odp.dzien_ostatniej_analizy,
        dzien_zadania=zadanie.dzien_zadania,
    )


def _czynne(conn: sqlite3.Connection, okres: Okres) -> tuple[TransakcjaTp, ...]:
    # Transakcja należy do roku, gdy jej zakres lat zachodzi na okres. Cofnięta i cofnięcie są pominięte.
    wiersze: list[_Surowy] = conn.execute(
        f"SELECT {_KOLUMNY} FROM transakcja_tp AS t "
        "WHERE t.rok_od <= ? AND t.rok_do >= ? AND t.cofa_id IS NULL "
        "AND NOT EXISTS (SELECT 1 FROM transakcja_tp AS c WHERE c.cofa_id = t.id) ORDER BY t.id",
        (okres.do.isoformat(), okres.od.isoformat()),
    ).fetchall()
    return tuple(_transakcja(wiersz) for wiersz in wiersze)


def _czynna(conn: sqlite3.Connection, transakcja_id: int) -> TransakcjaTp | None:
    wiersz: _Surowy | None = conn.execute(
        f"SELECT {_KOLUMNY} FROM transakcja_tp AS t "
        "WHERE t.id = ? AND t.cofa_id IS NULL "
        "AND NOT EXISTS (SELECT 1 FROM transakcja_tp AS c WHERE c.cofa_id = t.id)",
        (transakcja_id,),
    ).fetchone()
    return None if wiersz is None else _transakcja(wiersz)


def _wstaw(
    conn: sqlite3.Connection,
    p: DodajTransakcjeTp,
    nazwa: str,
    wartosc: Decimal,
    teraz: datetime,
) -> int:
    kursor = conn.execute(
        "INSERT INTO transakcja_tp (rok_od, rok_do, nazwa, rodzaj, strona, wartosc_gr, powiazany, raj, zwolnienie, "
        "podstawa_zwolnienia, utworzono) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            p.od.isoformat(),
            p.do.isoformat(),
            nazwa,
            p.rodzaj.value,
            p.strona.value,
            na_grosze(wartosc),
            int(p.powiazany),
            None if p.raj is None else int(p.raj),
            int(p.zwolnienie),
            (p.podstawa_zwolnienia or "").strip() or None,
            chwila_utc(teraz),
        ),
    )
    return int(kursor.lastrowid or 0)


def _cofnij(conn: sqlite3.Connection, transakcja_id: int, powod: str, teraz: datetime) -> int:
    # Cofnięcie to kopia wiersza z `cofa_id`, a wiersz cofany zostaje, jak w pozostałych tabelach DECYZJA.
    kursor = conn.execute(
        "INSERT INTO transakcja_tp (rok_od, rok_do, nazwa, rodzaj, strona, wartosc_gr, powiazany, raj, zwolnienie, "
        "podstawa_zwolnienia, cofa_id, powod_cofniecia, utworzono) "
        "SELECT rok_od, rok_do, nazwa, rodzaj, strona, wartosc_gr, powiazany, raj, zwolnienie, podstawa_zwolnienia, "
        "id, ?, ? FROM transakcja_tp WHERE id = ?",
        (powod, chwila_utc(teraz), transakcja_id),
    )
    return int(kursor.lastrowid or 0)


def _transakcja(wiersz: _Surowy) -> TransakcjaTp:
    id_, nazwa, rodzaj, strona, wartosc_gr, powiazany, raj, zwolnienie = wiersz
    return TransakcjaTp(
        id=id_,
        nazwa=nazwa,
        rodzaj=RodzajTransakcji(rodzaj),
        strona=StronaTransakcji(strona),
        wartosc=z_groszy(wartosc_gr),
        powiazany=bool(powiazany),
        raj=None if raj is None else bool(raj),
        zwolnienie=bool(zwolnienie),
    )
