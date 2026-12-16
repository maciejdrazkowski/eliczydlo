"""Zawieszenie działalności wpisane do CEIDG (tabela `okres_zawieszenia`,
migracja 0185).

Ta warstwa zapisuje i odczytuje okresy oraz odmawia zapisu, gdy program
wie, że zawieszenie byłoby nieważne: krótsze niż 30 dni (art. 23 ust. 1
ustawy Prawo przedsiębiorców), nakładające się na inny okres, albo w czasie,
gdy przedsiębiorca ma pracownika w umowie placowej (art. 22 tej ustawy).
Skutki zawieszenia (JPK, składki, zaliczki, faktury, odpis) liczą moduły
domenowe przez `podatki.profil.czy_zawieszona` i `zawieszony_caly_okres`.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.transakcja import transakcja
from eliczydlo.place import kartoteka as place_kartoteka
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi.wejscie import operacja

#: Najkrótsze zawieszenie wpisywane do CEIDG (art. 23 ust. 1 ustawy Prawo
#: przedsiębiorców). Dni liczą się włącznie z pierwszym i ostatnim.
MINIMALNY_OKRES_DNI = 30


@dataclass(frozen=True)
class Zawieszenie:
    id: int
    od: date
    #: `None` = zawieszenie bezterminowe.
    do: date | None
    podstawa: str
    #: Metoda kasowa PIT (art. 14c) dla przychodów i kosztów tego okresu: `True`
    #: zostają w podstawie składki, `False` wyłączone, `None` = nie odpowiedziano.
    przychody_kasowe: bool | None


def _parsuj_date(tekst: str, nazwa_pola: str) -> date:
    try:
        return date.fromisoformat(tekst.strip())
    except (ValueError, AttributeError):
        raise NieprawidloweDaneError(
            f"„{tekst}” nie jest poprawną datą dla pola „{nazwa_pola}”, wpisz jako "
            "RRRR-MM-DD, np. 2027-02-01."
        )


def _z_wiersza(w: sqlite3.Row) -> Zawieszenie:
    return Zawieszenie(
        id=int(w[0]),
        od=date.fromisoformat(w[1]),
        do=date.fromisoformat(w[2]) if w[2] else None,
        podstawa=w[3],
        przychody_kasowe=None if w[4] is None else bool(w[4]),
    )


def lista(conn: sqlite3.Connection) -> list[Zawieszenie]:
    """Wszystkie okresy zawieszenia, od najwcześniejszego."""
    wiersze = conn.execute(
        "SELECT id, od, do, podstawa, przychody_kasowe FROM okres_zawieszenia ORDER BY od"
    ).fetchall()
    return [_z_wiersza(w) for w in wiersze]


def _nakladajace(
    conn: sqlite3.Connection, od: date, do: date | None
) -> list[Zawieszenie]:
    koniec = do.isoformat() if do else "9999-12-31"
    wiersze = conn.execute(
        "SELECT id, od, do, podstawa, przychody_kasowe FROM okres_zawieszenia "
        "WHERE od <= ? AND COALESCE(do, '9999-12-31') >= ? ORDER BY od",
        (koniec, od.isoformat()),
    ).fetchall()
    return [_z_wiersza(w) for w in wiersze]


def _pracownicy_w_okresie(
    conn: sqlite3.Connection, od: date, do: date | None
) -> list[place_kartoteka.UmowaPlacowa]:
    """Umowy o pracę nachodzące na okres. Art. 22 ustawy Prawo przedsiębiorców
    dotyczy pracowników, a umowy zlecenia i powołania pracownikami nie są."""
    koniec = do or date(9999, 12, 31)
    return [
        u
        for u in place_kartoteka.lista_umow(conn)
        if u.rodzaj == "umowa_o_prace"
        and u.obowiazuje_od <= koniec
        and (u.obowiazuje_do or date(9999, 12, 31)) >= od
    ]


def sprawdz(
    conn: sqlite3.Connection, od: date, do: date | None, podstawa: str
) -> None:
    """Odmowy przed wpisem. Każda nazywa przyczynę i to, co zrobić.

    Wywołuje ją `dodaj` przed zapisem, a `dodaj` jest jedyną drogą zapisu,
    więc odmowa nie zostawia wiersza."""
    if not podstawa.strip():
        raise NieprawidloweDaneError(
            "Podaj podstawę zawieszenia, np. numer wniosku CEIDG. Program nie "
            "przyjmuje zawieszenia bez wskazania, skąd wiadomo o jego dacie."
        )
    if do is not None:
        if do < od:
            raise NieprawidloweDaneError(
                f"Koniec zawieszenia {do.isoformat()} jest przed jego początkiem "
                f"{od.isoformat()}."
            )
        dni = (do - od).days + 1
        if dni < MINIMALNY_OKRES_DNI:
            raise NieprawidloweDaneError(
                f"Zawieszenie od {od.isoformat()} do {do.isoformat()} trwa {dni} dni. "
                f"Najkrótsze zawieszenie wpisywane do CEIDG to {MINIMALNY_OKRES_DNI} dni "
                "(art. 23 ust. 1 ustawy Prawo przedsiębiorców). Wpisz dłuższy okres."
            )
    nakladajace = _nakladajace(conn, od, do)
    if nakladajace:
        wiersz = nakladajace[0]
        zakres = f"od {wiersz.od.isoformat()} " + (
            f"do {wiersz.do.isoformat()}" if wiersz.do else "bezterminowo"
        )
        raise NieprawidloweDaneError(
            f"Ten okres nachodzi na zawieszenie {zakres} (nr {wiersz.id}). "
            "Okresy zawieszenia nie mogą się nakładać."
        )
    umowy = _pracownicy_w_okresie(conn, od, do)
    if umowy:
        u = umowy[0]
        raise NieprawidloweDaneError(
            f"W tym okresie jest zatrudniony pracownik ({u.imie} {u.nazwisko}, umowa "
            f"od {u.obowiazuje_od.isoformat()}). Przedsiębiorca zatrudniający "
            "pracowników nie może zawiesić działalności (art. 22 ustawy Prawo "
            "przedsiębiorców). Zakończ umowę w kartotece placowej albo wybierz "
            "okres, w którym nikogo nie ma w umowie."
        )


def dodaj(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    kontekst: Kontekst,
    *,
    od_tekst: str,
    do_tekst: str | None,
    podstawa: str,
) -> int:
    """Wpisuje zawieszenie do CEIDG i zwraca jego id. `do_tekst` pusty
    znaczy zawieszenie bezterminowe."""
    uslugi_kpir.wymagaj_kpir(cfg)
    od = _parsuj_date(od_tekst, "Od")
    do = _parsuj_date(do_tekst, "Do") if do_tekst and do_tekst.strip() else None
    with operacja(conn, kontekst), transakcja(conn):
        sprawdz(conn, od, do, podstawa)
        id_nowy = wymagany_lastrowid(
            conn.execute(
                "INSERT INTO okres_zawieszenia (od, do, podstawa) VALUES (?, ?, ?)",
                (od.isoformat(), do.isoformat() if do else None, podstawa.strip()),
            )
        )
        dziennik.zapisz(
            conn,
            operacja="zawieszenie_zapisane",
            encja="okres_zawieszenia",
            encja_id=id_nowy,
            dane_po={
                "od": od.isoformat(),
                "do": do.isoformat() if do else None,
                "podstawa": podstawa.strip(),
            },
        )
    return id_nowy


def usun(
    cfg: Konfiguracja, conn: sqlite3.Connection, kontekst: Kontekst, zawieszenie_id: int
) -> None:
    """Usuwa błędnie wpisany okres. Zapis zostaje w dzienniku zdarzeń."""
    uslugi_kpir.wymagaj_kpir(cfg)
    with operacja(conn, kontekst), transakcja(conn):
        wiersz = conn.execute(
            "SELECT od, do, podstawa FROM okres_zawieszenia WHERE id = ?",
            (zawieszenie_id,),
        ).fetchone()
        if wiersz is None:
            raise NieprawidloweDaneError(f"Nie ma okresu zawieszenia nr {zawieszenie_id}.")
        conn.execute("DELETE FROM okres_zawieszenia WHERE id = ?", (zawieszenie_id,))
        dziennik.zapisz(
            conn,
            operacja="zawieszenie_usuniete",
            encja="okres_zawieszenia",
            encja_id=zawieszenie_id,
            dane_przed={"od": wiersz[0], "do": wiersz[1], "podstawa": wiersz[2]},
        )


def ustaw_przychody_kasowe(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    kontekst: Kontekst,
    zawieszenie_id: int,
    *,
    kasowe: bool,
) -> None:
    """Odpowiedź na pytanie z art. 14c PIT dla przychodów i kosztów okresu zawieszenia.

    `kasowe=True`: rozliczane metodą kasową, zostają w podstawie składki (art. 81 ust.
    2zd pkt 1 ustawy o świadczeniach opieki zdrowotnej). `kasowe=False`: wyłączane z
    podstawy. Od tej odpowiedzi zależy roczne rozliczenie składki, więc zmiana trafia
    do dziennika zdarzeń z wartością poprzednią."""
    uslugi_kpir.wymagaj_kpir(cfg)
    with operacja(conn, kontekst), transakcja(conn):
        wiersz = conn.execute(
            "SELECT przychody_kasowe FROM okres_zawieszenia WHERE id = ?",
            (zawieszenie_id,),
        ).fetchone()
        if wiersz is None:
            raise NieprawidloweDaneError(f"Nie ma okresu zawieszenia nr {zawieszenie_id}.")
        conn.execute(
            "UPDATE okres_zawieszenia SET przychody_kasowe = ? WHERE id = ?",
            (int(kasowe), zawieszenie_id),
        )
        dziennik.zapisz(
            conn,
            operacja="zawieszenie_przychody_kasowe",
            encja="okres_zawieszenia",
            encja_id=zawieszenie_id,
            dane_przed={"przychody_kasowe": wiersz[0]},
            dane_po={"przychody_kasowe": int(kasowe)},
        )

