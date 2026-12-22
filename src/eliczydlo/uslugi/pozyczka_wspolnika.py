"""Pożyczka między spółką a wspólnikiem: jedyna droga zapisu dla CLI, okna i strony.

Rozstrzygnięcie PCC (zwolnienie, kto płaci 0,5 %) daje `podatki.pcc.rozstrzygnij_pozyczke_wspolnika`.
Pożyczka dla wspólnika wymaga odpowiedzi, czy jest oprocentowana (odpłatna): od niej zależy, czy podlega PCC.
Spółka nie ma pozycji PCC w żadnym kierunku, więc wpis nie tworzy terminu w skrzynce. Zostaje
wiersz z kwotą i datą, wpis w dzienniku i komunikat dla wpisującego, co spółka wpisuje, a co płaci
wspólnik.

Każda odmowa idzie PRZED zapisem wiersza. Wiersz i dziennik zapisują się w jednej transakcji.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.transakcja import transakcja
from eliczydlo.podatki import pcc
from eliczydlo.podatki import rejestr_regul
from eliczydlo.uslugi.ksiegi_dokumenty import wymagaj_spolki_wspolnika
from eliczydlo.uslugi.wejscie import operacja

#: Kierunki, które wpisuje człowiek. Opis idzie do okna, strony i pomocy CLI.
KIERUNKI: dict[str, str] = {
    pcc.POZYCZKA_OD_WSPOLNIKA: "wspólnik pożycza spółce (zwolnienie z PCC)",
    pcc.POZYCZKA_DLA_WSPOLNIKA: "spółka pożycza wspólnikowi (PCC zależy od oprocentowania)",
}


@dataclass(frozen=True)
class WynikPozyczkiWspolnika:
    """Zapisana pożyczka: kto pożycza i co PCC mówi o tej umowie."""

    id: int
    kierunek: str
    wspolnik: str
    data: date
    kwota: Decimal
    rozstrzygniecie: pcc.RozstrzygniecieUmowyPozyczki
    #: Zdanie dla wpisującego: co PCC mówi o tej umowie, a przy podatku płaconym przez wspólnika
    #: także stawka z rejestru reguł na dzień umowy.
    komunikat: str


def _komunikat(rozstrzygniecie: pcc.RozstrzygniecieUmowyPozyczki, data: date) -> str:
    if rozstrzygniecie.platnik is None:
        return rozstrzygniecie.komunikat
    # Stawka idzie z rejestru, nie z tekstu komunikatu: zmiana stawki nie zostawi starego zdania.
    stawka = rejestr_regul.wartosc(rejestr_regul.PCC_POZYCZKA_STAWKA, data) * 100
    procent = f"{stawka.normalize():f}".replace(".", ",")
    return f"{rozstrzygniecie.komunikat} Stawka {procent} % od kwoty pożyczki."


def _wspolnik(tekst: str) -> str:
    wspolnik = tekst.strip()
    if not wspolnik:
        raise NieprawidloweDaneError(
            "Podaj nazwę wspólnika, której program użyje w zapisie.", kod="pozyczka_wspolnika.wspolnik"
        )
    return wspolnik


def zapisz_pozyczke_wspolnika(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    kierunek: str,
    wspolnik: str,
    data: date,
    kwota: Decimal,
    oprocentowana: bool | None = None,
) -> WynikPozyczkiWspolnika:
    """Wpis pożyczki spółki z wspólnikiem z komunikatem PCC. Odmowa, gdy podmiot nie jest spółką z o.o.,
    kierunek jest nieznany, brakuje nazwy wspólnika albo kwota nie jest dodatnia i podana z groszami.
    `oprocentowana` (tak/nie: pożyczka jest odpłatna) jest wymagane dla `dla_wspolnika` i nie dotyczy
    `od_wspolnika`, gdzie zwolnienie wynika z art. 9 pkt 10 lit. i."""
    wymagaj_spolki_wspolnika(cfg)
    if kierunek not in KIERUNKI:
        raise NieprawidloweDaneError(
            f"Nieznany kierunek pożyczki {kierunek!r}. Dozwolone: {', '.join(KIERUNKI)}.",
            kod="pozyczka_wspolnika.kierunek",
        )
    wspolnik_n = _wspolnik(wspolnik)
    if kwota <= 0 or kwota != kwota.quantize(Decimal("0.01")):
        raise NieprawidloweDaneError(
            "Kwota pożyczki musi być dodatnia i podana w złotych z groszami.",
            kod="pozyczka_wspolnika.kwota",
        )
    if kierunek == pcc.POZYCZKA_DLA_WSPOLNIKA and oprocentowana is None:
        raise NieprawidloweDaneError(
            "Podaj, czy pożyczka dla wspólnika jest oprocentowana (odpłatna): tak albo nie. "
            "Od tego zależy, czy podlega PCC (art. 2 pkt 4 lit. b ustawy o PCC).",
            kod="pozyczka_wspolnika.oprocentowanie",
        )
    rozstrzygniecie = pcc.rozstrzygnij_pozyczke_wspolnika(
        kierunek, wartosc_grosze=int(kwota * 100), na_dzien=data, oprocentowana=oprocentowana
    )
    komunikat = _komunikat(rozstrzygniecie, data)
    kwota_g = int(kwota * 100)

    with operacja(conn, kontekst), transakcja(conn):
        cur = conn.execute(
            "INSERT INTO pozyczka_wspolnika (kierunek, wspolnik, data, kwota_grosze) VALUES (?, ?, ?, ?)",
            (kierunek, wspolnik_n, data.isoformat(), kwota_g),
        )
        id_wpisu = db.wymagany_lastrowid(cur)
        dziennik.zapisz(
            conn,
            operacja="pozyczka_wspolnika_wpis",
            encja="pozyczka_wspolnika",
            encja_id=id_wpisu,
            dane_po={
                "kierunek": kierunek,
                "data": data.isoformat(),
                "kwota_grosze": kwota_g,
                "zwolniona": rozstrzygniecie.zwolniona,
                "oprocentowana": oprocentowana,
            },
        )

    return WynikPozyczkiWspolnika(
        id=id_wpisu,
        kierunek=kierunek,
        wspolnik=wspolnik_n,
        data=data,
        kwota=kwota,
        rozstrzygniecie=rozstrzygniecie,
        komunikat=komunikat,
    )


@dataclass(frozen=True)
class WpisPozyczki:
    """Zapisana pożyczka z rejestru, tak jak ją widzi okno, strona i CLI `place pozyczka-wspolnika lista`."""

    id: int
    kierunek: str
    wspolnik: str
    data: date
    kwota: Decimal


def lista(cfg: Konfiguracja, conn: sqlite3.Connection) -> list[WpisPozyczki]:
    """Wszystkie pożyczki spółki z wspólnikami, od najstarszej. Spółka JDG nie prowadzi takiego rejestru, więc odmowa."""
    wymagaj_spolki_wspolnika(cfg)
    wiersze = conn.execute(
        "SELECT id, kierunek, wspolnik, data, kwota_grosze FROM pozyczka_wspolnika ORDER BY id"
    ).fetchall()
    return [
        WpisPozyczki(
            id=int(w[0]),
            kierunek=w[1],
            wspolnik=w[2],
            data=date.fromisoformat(w[3]),
            kwota=(Decimal(w[4]) / 100).quantize(Decimal("0.01")),
        )
        for w in wiersze
    ]


def usun(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    wpis_id: int,
) -> None:
    """Usuwa pomyłkowo wpisaną pożyczkę. Wiersz znika z rejestru, a dziennik zachowuje jego stan sprzed usunięcia."""
    wymagaj_spolki_wspolnika(cfg)
    with operacja(conn, kontekst), transakcja(conn):
        wiersz = conn.execute(
            "SELECT kierunek, wspolnik, data, kwota_grosze FROM pozyczka_wspolnika WHERE id = ?",
            (wpis_id,),
        ).fetchone()
        if wiersz is None:
            raise NieprawidloweDaneError(
                f"Nie ma pożyczki z wspólnikiem nr {wpis_id}. Numery są na liście pożyczek.",
                kod="pozyczka_wspolnika.brak_wpisu",
            )
        conn.execute("DELETE FROM pozyczka_wspolnika WHERE id = ?", (wpis_id,))
        dziennik.zapisz(
            conn,
            operacja="pozyczka_wspolnika_usuniecie",
            encja="pozyczka_wspolnika",
            encja_id=wpis_id,
            dane_przed={
                "kierunek": wiersz[0],
                "wspolnik": wiersz[1],
                "data": wiersz[2],
                "kwota_grosze": wiersz[3],
            },
        )
