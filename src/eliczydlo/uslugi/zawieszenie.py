"""Zawieszenie działalności wpisane do CEIDG (tabela `okres_zawieszenia`,
migracja 0185).

Ta warstwa zapisuje i odczytuje okresy oraz odmawia zapisu, gdy program
wie, że zawieszenie byłoby nieważne: krótsze niż 30 dni (art. 23 ust. 1
ustawy Prawo przedsiębiorców; wyjątek dla pełnego lutego z art. 23 ust. 3),
nakładające się na inny okres, albo w czasie, gdy przedsiębiorca ma pracownika
w umowie placowej (art. 22 tej ustawy).
Skutki zawieszenia (JPK, składki, zaliczki, faktury, odpis) liczą moduły
domenowe przez `podatki.profil.czy_zawieszona` i `zawieszony_caly_okres`.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.transakcja import transakcja
from eliczydlo.podatki import rejestr_regul
from eliczydlo.place import kartoteka as place_kartoteka
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi.wejscie import operacja


#: Kod kraju i identyfikator, tak jak kol. 5 KPiR (dla PL: „PL” + NIP).
_IDENTYFIKATOR_KONTRAHENTA = re.compile(r"[A-Z]{2}[0-9A-Z]+")


def _minimalny_okres_dni(na_dzien: date) -> int:
    """Najkrótsze zawieszenie wpisywane do CEIDG, z rejestru reguł (art. 23 ust. 1)."""
    return int(rejestr_regul.wartosc(rejestr_regul.ZAWIESZENIE_MINIMALNY_OKRES_DNI, na_dzien))


def _pelny_luty(od: date, do: date) -> bool:
    """Art. 23 ust. 3 ustawy Prawo przedsiębiorców: zawieszenie obejmujące wyłącznie
    pełny miesiąc luty danego roku ma minimum równe liczbie dni lutego, czyli zawsze
    przechodzi, gdy zaczyna się 1 lutego i kończy ostatnim dniem lutego."""
    koniec_lutego = date(od.year, 3, 1) - timedelta(days=1)
    return od == date(od.year, 2, 1) and do == koniec_lutego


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
        minimum = _minimalny_okres_dni(od)
        if dni < minimum and not _pelny_luty(od, do):
            raise NieprawidloweDaneError(
                f"Zawieszenie od {od.isoformat()} do {do.isoformat()} trwa {dni} dni. "
                f"Najkrótsze zawieszenie wpisywane do CEIDG to {minimum} dni: "
                f"„niekrótszy jednak niż {minimum} dni” (art. 23 ust. 1 ustawy Prawo "
                "przedsiębiorców). Wpisz dłuższy okres albo, gdy zawieszenie ma objąć "
                "cały luty, okres od 1.02 do ostatniego dnia lutego: art. 23 ust. 3 mówi "
                "o zawieszeniu „wyłącznie pełny miesiąc luty danego roku kalendarzowego”."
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


def ustaw_podmiot_powiazany(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    kontekst: Kontekst,
    *,
    identyfikator: str,
    podmiot_powiazany: bool,
) -> None:
    """Odpowiedź, czy kontrahent jest podmiotem powiązanym (art. 23m ust. 1 pkt 4 ustawy o
    PIT). Bez niej program nie wie, czy przychód od tego kontrahenta jest z metody kasowej
    (art. 14c ust. 5 pkt 1), więc przy odpowiedzi „tak” w okresie zawieszenia odmawia.
    Zmiana trafia do dziennika z wartością poprzednią."""
    uslugi_kpir.wymagaj_kpir(cfg)
    klucz = identyfikator.strip().upper()
    if not _IDENTYFIKATOR_KONTRAHENTA.fullmatch(klucz):
        raise NieprawidloweDaneError(
            f"„{identyfikator}” nie jest identyfikatorem kontrahenta. Wpisz kod kraju i numer "
            "tak jak w KPiR, np. PL1234567890."
        )
    with operacja(conn, kontekst), transakcja(conn):
        wiersz = conn.execute(
            "SELECT podmiot_powiazany FROM kontrahent_powiazany WHERE identyfikator = ?",
            (klucz,),
        ).fetchone()
        conn.execute(
            "INSERT INTO kontrahent_powiazany (identyfikator, podmiot_powiazany) VALUES (?, ?) "
            "ON CONFLICT(identyfikator) DO UPDATE SET podmiot_powiazany = excluded.podmiot_powiazany",
            (klucz, int(podmiot_powiazany)),
        )
        dziennik.zapisz(
            conn,
            operacja="kontrahent_podmiot_powiazany",
            encja="kontrahent_powiazany",
            dane_przed={"podmiot_powiazany": None if wiersz is None else wiersz[0]},
            dane_po={"podmiot_powiazany": int(podmiot_powiazany), "identyfikator": klucz},
        )

