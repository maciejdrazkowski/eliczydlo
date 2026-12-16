"""Wspólnicy spółki cywilnej: udziały i zaliczki PIT (art. 8 ust. 1 ustawy o PIT).

Spółka cywilna prowadzi KPiR jak JDG (art. 24a ust. 1), ale podatku nie płaci. Dochód dzieli się
między wspólników według udziałów, a każdy wspólnik rozlicza swoją część w PIT. Zaliczkę liczy się
tu dla wspólnika na liniowym: jego przychody ze spółki nie łączą się z przychodami opodatkowanymi
skalą (art. 8 ust. 1a), więc są odrębną podstawą 19 %. Wspólnik na skali wymaga dochodu z innych
źródeł, którego program nie prowadzi, więc dla niego zaliczki nie ma.

Odliczenie składki zdrowotnej wspólnika nie jest tu liczone, bo program nie prowadzi składek
wspólników. Zaliczka jest wtedy 19 % podstawy z udziału bez tego odliczenia i wychodzi wyższa
od zaliczki wspólnika, który płaci składkę zdrowotną od tej części dochodu.

Moduł nie sprawdza formy prawnej podmiotu: to rozstrzyga `uslugi`. Dane, w tym udziały, wpisuje
człowiek; tu są tylko arytmetyka, odczyt KPiR i zapis wierszy."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import dziennik
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.transakcja import transakcja
from eliczydlo.podatki import obliczenia, rejestr_regul

ENCJA_WSPOLNIK = "wspolnik_spolki"
ENCJA_ZALICZKA = "zaliczka_wspolnika"

FORMY_OPODATKOWANIA: tuple[str, ...] = ("liniowy", "skala")

_GROSZ = Decimal("0.01")
_ZERO = Decimal("0")


@dataclass(frozen=True)
class Wspolnik:
    id: int
    nazwa: str
    udzial: Fraction
    forma_opodatkowania: str


@dataclass(frozen=True)
class ZaliczkaWspolnika:
    wspolnik_id: int
    nazwa: str
    miesiac: str
    udzial: Fraction
    dochod_udzialu: Decimal
    podstawa_narastajaco_zl: Decimal
    zaliczka_narastajaco: Decimal
    zaliczka: Decimal
    stawka: Decimal


def wczytaj_wspolnikow(conn: sqlite3.Connection) -> tuple[Wspolnik, ...]:
    wiersze = conn.execute(
        "SELECT id, nazwa, udzial_licznik, udzial_mianownik, forma_opodatkowania "
        "FROM wspolnik_spolki ORDER BY id"
    ).fetchall()
    return tuple(
        Wspolnik(
            id=int(w[0]),
            nazwa=str(w[1]),
            udzial=Fraction(int(w[2]), int(w[3])),
            forma_opodatkowania=str(w[4]),
        )
        for w in wiersze
    )


def suma_udzialow(wspolnicy: tuple[Wspolnik, ...]) -> Fraction:
    return sum((w.udzial for w in wspolnicy), Fraction(0))


def dodaj_wspolnika(
    conn: sqlite3.Connection,
    *,
    nazwa: str,
    udzial: Fraction,
    forma_opodatkowania: str,
    kontekst: Kontekst,
) -> Wspolnik:
    """Zapisuje wspólnika. Odmawia, gdy udział spoza (0, 1] albo gdy suma udziałów
    przekroczyłaby całość: udziały spółki dzielą jej dochód co do grosza, więc nadwyżka
    oznacza pomyłkę w danych, a nie wspólnika do dopisania."""
    nazwa = nazwa.strip()
    if not nazwa:
        raise NieprawidloweDaneError(
            "Wspólnik musi mieć nazwę (imię i nazwisko albo firmę).",
            kod="spolka.wspolnik_brak_nazwy",
        )
    if not (Fraction(0) < udzial <= Fraction(1)):
        raise NieprawidloweDaneError(
            f"Udział {udzial} jest poza przedziałem (0, 1]. Podaj udział jako ułamek, np. 1/2.",
            kod="spolka.udzial_poza_zakresem",
        )
    if forma_opodatkowania not in FORMY_OPODATKOWANIA:
        raise NieprawidloweDaneError(
            f"Forma opodatkowania {forma_opodatkowania!r} nieznana: dozwolone liniowy albo skala.",
            kod="spolka.forma_wspolnika_nieznana",
        )
    istniejacy = wczytaj_wspolnikow(conn)
    if suma_udzialow(istniejacy) + udzial > Fraction(1):
        raise NieprawidloweDaneError(
            f"Suma udziałów przekroczyłaby 1 (obecnie {suma_udzialow(istniejacy)}, dodawany {udzial}). "
            "Popraw udziały istniejących wspólników albo podany udział.",
            kod="spolka.udzialy_przekraczaja_calosc",
        )
    licznik, mianownik = udzial.numerator, udzial.denominator
    with transakcja(conn):
        kursor = conn.execute(
            "INSERT INTO wspolnik_spolki (nazwa, udzial_licznik, udzial_mianownik, forma_opodatkowania) "
            "VALUES (?, ?, ?, ?)",
            (nazwa, licznik, mianownik, forma_opodatkowania),
        )
        wspolnik_id = int(kursor.lastrowid or 0)
        dziennik.zapisz(
            conn,
            "spolka.wspolnik.dodaj",
            ENCJA_WSPOLNIK,
            dane_po={
                "nazwa": nazwa,
                "udzial": f"{licznik}/{mianownik}",
                "forma_opodatkowania": forma_opodatkowania,
                "kontekst": kontekst.command_id,
            },
            encja_id=wspolnik_id,
        )
    return Wspolnik(
        id=wspolnik_id, nazwa=nazwa, udzial=udzial, forma_opodatkowania=forma_opodatkowania
    )


def dochod_spolki_narastajaco(conn: sqlite3.Connection, miesiac: str) -> Decimal:
    """Dochód spółki od stycznia do `miesiac` włącznie z KPiR: przychód (kol. 11) minus
    koszty (kol. 12, 13 i 16) tak jak w `podatki.obliczenia.dochod`. Składek społecznych
    spółka nie ma, bo płacą je wspólnicy ze swojej części."""
    rok = miesiac[:4]
    wiersze = conn.execute(
        "SELECT kol11_razem_przychod, kol12_zakup_towarow, kol13_koszty_uboczne_zakupu, "
        "kol16_razem_wydatki FROM kpir_wpis WHERE miesiac >= ? AND miesiac <= ?",
        (f"{rok}-01", miesiac),
    ).fetchall()
    dochod = _ZERO
    for przychod, k12, k13, k16 in wiersze:
        dochod += obliczenia.dochod(
            Decimal(przychod), Decimal(k12), Decimal(k13), Decimal(k16)
        )
    return dochod


def _zaliczki_wspolnika_w_roku_przed(
    conn: sqlite3.Connection, wspolnik_id: int, miesiac: str
) -> Decimal:
    """Suma zaliczek zapisanych dla wspólnika w tym samym roku przed `miesiac`."""
    rok = miesiac[:4]
    wartosc = conn.execute(
        "SELECT COALESCE(SUM(zaliczka_grosze), 0) FROM zaliczka_wspolnika "
        "WHERE wspolnik_id = ? AND miesiac >= ? AND miesiac < ?",
        (wspolnik_id, f"{rok}-01", miesiac),
    ).fetchone()[0]
    return Decimal(int(wartosc)) / Decimal(100)


def miesiac_juz_policzony(conn: sqlite3.Connection, miesiac: str) -> bool:
    wiersz = conn.execute(
        "SELECT 1 FROM zaliczka_wspolnika WHERE miesiac = ? LIMIT 1", (miesiac,)
    ).fetchone()
    return wiersz is not None


def policz_zaliczki(
    conn: sqlite3.Connection,
    *,
    miesiac: str,
    wspolnicy: tuple[Wspolnik, ...],
    dochod_spolki: Decimal,
    kontekst: Kontekst,
) -> tuple[ZaliczkaWspolnika, ...]:
    """Liczy i zapisuje zaliczkę każdego wspólnika za `miesiac`.

    Dochód narastająco spółki dzieli się według udziałów, zaokrągla do pełnych złotych
    (art. 63 § 1 Ordynacji podatkowej), liczy 19 % narastająco i odejmuje zaliczki zapisane
    wcześniej w roku. Wynik nie jest ujemny, bo nadpłatę rozlicza się w rocznym PIT-36L."""
    stawka = rejestr_regul.wartosc(
        rejestr_regul.PIT_LINIOWY_STAWKA, date(int(miesiac[:4]), int(miesiac[5:7]), 1)
    )
    wyniki: list[ZaliczkaWspolnika] = []
    with transakcja(conn):
        for w in wspolnicy:
            dochod_udzialu = (dochod_spolki * Decimal(w.udzial.numerator) / Decimal(w.udzial.denominator)).quantize(
                _GROSZ, rounding=ROUND_HALF_UP
            )
            podstawa_zl = dochod_udzialu.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
            zaliczka_narast = obliczenia.podatek_liniowy(podstawa_zl, stawka_pit=stawka)
            wczesniej = _zaliczki_wspolnika_w_roku_przed(conn, w.id, miesiac)
            zaliczka = max(zaliczka_narast - wczesniej, _ZERO)
            conn.execute(
                "INSERT INTO zaliczka_wspolnika (wspolnik_id, miesiac, dochod_udzialu_grosze, "
                "podstawa_narastajaco_zl, zaliczka_narastajaco_grosze, zaliczka_grosze, stawka) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    w.id,
                    miesiac,
                    int(dochod_udzialu * 100),
                    int(podstawa_zl),
                    int(zaliczka_narast * 100),
                    int(zaliczka * 100),
                    str(stawka),
                ),
            )
            dziennik.zapisz(
                conn,
                "spolka.zaliczka.policz",
                ENCJA_ZALICZKA,
                dane_po={
                    "miesiac": miesiac,
                    "wspolnik_id": w.id,
                    "zaliczka_zl": str(zaliczka),
                    "kontekst": kontekst.command_id,
                },
                encja_id=w.id,
            )
            wyniki.append(
                ZaliczkaWspolnika(
                    wspolnik_id=w.id,
                    nazwa=w.nazwa,
                    miesiac=miesiac,
                    udzial=w.udzial,
                    dochod_udzialu=dochod_udzialu,
                    podstawa_narastajaco_zl=podstawa_zl,
                    zaliczka_narastajaco=zaliczka_narast,
                    zaliczka=zaliczka,
                    stawka=stawka,
                )
            )
    return tuple(wyniki)


def zaliczki_za_miesiac(conn: sqlite3.Connection, miesiac: str) -> tuple[ZaliczkaWspolnika, ...]:
    """Zapisane zaliczki za miesiąc, w kolejności wspólników."""
    wiersze = conn.execute(
        "SELECT z.wspolnik_id, w.nazwa, z.miesiac, w.udzial_licznik, w.udzial_mianownik, "
        "z.dochod_udzialu_grosze, z.podstawa_narastajaco_zl, z.zaliczka_narastajaco_grosze, "
        "z.zaliczka_grosze, z.stawka FROM zaliczka_wspolnika z "
        "JOIN wspolnik_spolki w ON w.id = z.wspolnik_id "
        "WHERE z.miesiac = ? ORDER BY z.wspolnik_id",
        (miesiac,),
    ).fetchall()
    return tuple(
        ZaliczkaWspolnika(
            wspolnik_id=int(w[0]),
            nazwa=str(w[1]),
            miesiac=str(w[2]),
            udzial=Fraction(int(w[3]), int(w[4])),
            dochod_udzialu=Decimal(int(w[5])) / Decimal(100),
            podstawa_narastajaco_zl=Decimal(int(w[6])),
            zaliczka_narastajaco=Decimal(int(w[7])) / Decimal(100),
            zaliczka=Decimal(int(w[8])) / Decimal(100),
            stawka=Decimal(str(w[9])),
        )
        for w in wiersze
    )
