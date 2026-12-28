"""Reguły konta kosztu zakupu dla spółki z o.o. (migracja 0489).

Jedna reguła na sprzedawcę: konto kosztu z planu kont, prawo do odliczenia VAT i proporcja
z jej źródłem przy odliczeniu częściowym. Reguła tylko PODPOWIADA przy dekretacji zakupu.
Zapis następuje wyłącznie z decyzji człowieka (`uslugi.ksiegi.dodaj_regule_konta`), a odczyt
historii dekretów (`historia_sprzedawcow`) daje tej podpowiedzi materiał.

Moduł nie wie o formach prawnych: bramę spółki stawia usługa, a nie domena.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import cast, get_args

from eliczydlo.bledy import KsiegiError
from eliczydlo.core import db
from eliczydlo.kpir.model import RODZAJE_KOREKTY_ZAKUPU
from eliczydlo.kpir.reguly import znormalizuj_nip
from eliczydlo.ksiegi import plan_kont
from eliczydlo.ksiegi.plan_kont import Konto
from eliczydlo.rejestr_vat.model import PODSTAWY_CZESCIOWEGO, PodstawaCzesciowego, PrawoDoOdliczenia

ODLICZENIA: tuple[str, ...] = get_args(PrawoDoOdliczenia)

#: Decyzja, na którą wskazuje historia: konto, prawo do odliczenia, proporcja i źródło proporcji.
DecyzjaKonta = tuple[str, PrawoDoOdliczenia, Decimal | None, PodstawaCzesciowego | None]


@dataclass(frozen=True)
class RegulaKonta:
    id: int
    sprzedawca_nip: str
    konto_numer: str
    prawo: PrawoDoOdliczenia
    proporcja: Decimal | None
    podstawa: PodstawaCzesciowego | None


@dataclass(frozen=True)
class HistoriaKonta:
    """Decyzje dekretacji zakupów jednego sprzedawcy.

    `najwyzsze_netto` to najwyższa wartość netto faktury w złotych (faktury w walucie się nie liczą);
    `liczba` to liczba faktur, które weszły do historii."""

    decyzje: frozenset[DecyzjaKonta]
    najwyzsze_netto: Decimal
    liczba: int


@dataclass
class _FakturaZakupu:
    nip: str
    netto: Decimal
    waluta: str
    konta: set[str]
    decyzja: DecyzjaKonta


def konto_na_zakup(konto: Konto) -> bool:
    """Czy konto nadaje się na koszt zakupu: zespół 3, 4 i 5, a z zespołu 7 tylko koszty
    operacyjne i finansowe po stronie Wn (rodzaj wynikowe, saldo Wn)."""
    if konto.zespol in (3, 4, 5):
        return True
    if konto.zespol == 7:
        return konto.rodzaj == "wynikowe" and konto.typ_salda == "Wn"
    return False


def _z_wiersza(wiersz: sqlite3.Row) -> RegulaKonta:
    proporcja = wiersz["proporcja_odliczenia"]
    podstawa = wiersz["podstawa_czesciowego"]
    return RegulaKonta(
        id=int(wiersz["id"]),
        sprzedawca_nip=str(wiersz["sprzedawca_nip"]),
        konto_numer=str(wiersz["konto_numer"]),
        prawo=cast(PrawoDoOdliczenia, str(wiersz["prawo_do_odliczenia"])),
        proporcja=None if proporcja is None else Decimal(str(proporcja)),
        podstawa=None if podstawa is None else cast(PodstawaCzesciowego, str(podstawa)),
    )


def reguly(conn: sqlite3.Connection) -> dict[str, RegulaKonta]:
    """Zapisane reguły po NIP sprzedawcy. Czysty odczyt."""
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        "SELECT * FROM regula_konta_zakupu ORDER BY sprzedawca_nip"
    ).fetchall()
    return {str(w["sprzedawca_nip"]): _z_wiersza(w) for w in wiersze}


def wstaw(
    conn: sqlite3.Connection,
    *,
    sprzedawca_nip: str,
    konto_numer: str,
    prawo: PrawoDoOdliczenia,
    proporcja: Decimal | None,
    podstawa: PodstawaCzesciowego | None,
    dzien: date,
) -> int:
    """Zapisuje regułę. Wszystkie odmowy padają PRZED zapisem.

    Konto musi istnieć i być czynne `dzien`, a nadawać się na koszt zakupu. Proporcja (ułamek
    0 < p < 1) i źródło proporcji są wymagane przy odliczeniu częściowym i zabronione przy innym.
    Druga reguła dla tego samego NIP jest odmawiana: zmiana decyzji to usunięcie starej reguły
    i zapis nowej."""
    cyfry = znormalizuj_nip(sprzedawca_nip)
    if prawo not in ODLICZENIA:
        raise KsiegiError(
            f"Prawo do odliczenia ma być jednym z {', '.join(ODLICZENIA)}, a jest: {prawo!r}.",
            kod="ksiegi.regula_konta_odliczenie",
        )
    if prawo == "czesciowe":
        if proporcja is None or not (Decimal("0") < proporcja < Decimal("1")):
            raise KsiegiError(
                "Odliczenie częściowe wymaga proporcji jako ułamka między 0 a 1 (np. 0.5 dla pojazdu "
                "mieszanego). Bez niej podpowiedź byłaby zgadywaniem.",
                kod="ksiegi.regula_konta_proporcja",
            )
        if podstawa not in PODSTAWY_CZESCIOWEGO:
            raise KsiegiError(
                "Odliczenie częściowe wymaga źródła proporcji: art90, szacunek_ust8, pojazd_86a albo "
                "prewspolczynnik_86_2a. Program nie zgaduje, skąd wzięła się proporcja.",
                kod="ksiegi.regula_konta_podstawa",
            )
    elif proporcja is not None or podstawa is not None:
        raise KsiegiError(
            "Proporcja i źródło proporcji należą wyłącznie do odliczenia częściowego, a podano je "
            f"przy prawie {prawo!r}.",
            kod="ksiegi.regula_konta_proporcja_zbedna",
        )

    konto = plan_kont.wymagaj_konto_czynne(conn, konto_numer, dzien)
    if not konto_na_zakup(konto):
        raise KsiegiError(
            f"Konto {konto.numer} nie nadaje się na koszt zakupu.",
            kod="ksiegi.regula_konto",
        )
    if cyfry in reguly(conn):
        raise KsiegiError(
            f"Reguła konta dla NIP {cyfry} już istnieje. Żeby zmienić konto, usuń starą regułę "
            "i zapisz nową.",
            kod="ksiegi.regula_istnieje",
        )
    cur = conn.execute(
        """
        INSERT INTO regula_konta_zakupu (
            sprzedawca_nip, konto_numer, prawo_do_odliczenia, proporcja_odliczenia, podstawa_czesciowego
        ) VALUES (?, ?, ?, ?, ?)
        """,
        (
            cyfry,
            konto.numer,
            prawo,
            None if proporcja is None else format(proporcja.normalize(), "f"),
            podstawa,
        ),
    )
    return db.wymagany_lastrowid(cur)


def usun(conn: sqlite3.Connection, regula_id: int) -> None:
    """Usuwa regułę. Nieznane id to odmowa, nie ciche nicnierobienie."""
    wiersz = conn.execute(
        "SELECT id FROM regula_konta_zakupu WHERE id = ?", (regula_id,)
    ).fetchone()
    if wiersz is None:
        raise KsiegiError(
            f"Brak reguły konta zakupu id={regula_id}.", kod="ksiegi.regula_konta_nieznana"
        )
    conn.execute("DELETE FROM regula_konta_zakupu WHERE id = ?", (regula_id,))


def historia_sprzedawcow(conn: sqlite3.Connection) -> dict[str, HistoriaKonta]:
    """Historia decyzji zakupu po NIP sprzedawcy, z jednego zapytania i zwykłego przeglądu w Pythonie.

    Do historii wchodzi faktura zakupu z zatwierdzonym dekretem, który nie jest stornem ani nie został
    stornowany. Liczy się tylko zapis Wn na koncie kosztu (`konto_na_zakup`). Faktura z więcej niż jednym
    takim kontem nie wchodzi, bo nie ma jednej decyzji do powtórzenia. Zaliczka (wiersz `zaliczka_zakupu`)
    i korekta (`RODZAJE_KOREKTY_ZAKUPU`) też nie wchodzą: nie są osobną decyzją o koncie. Wymaga wiersza
    rejestru VAT zakupu bez środka trwałego, bo to on niesie prawo do odliczenia."""
    plan = {konto.numer: konto for konto in plan_kont.konta(conn)}
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        """
        SELECT f.id AS faktura_id,
               f.sprzedawca_nip AS nip,
               f.netto AS netto,
               f.waluta AS waluta,
               z.konto_numer AS konto,
               rv.prawo_do_odliczenia AS prawo,
               rv.proporcja_odliczenia AS proporcja,
               rv.podstawa_czesciowego AS podstawa,
               f.rodzaj_faktury AS rodzaj
          FROM faktura_zakupu AS f
          JOIN dokument AS d
            ON d.encja_typ = 'faktura_zakupu' AND d.encja_id = f.id
          JOIN dekret AS k
            ON k.dokument_id = d.id AND k.status = 'zatwierdzony' AND k.storno_do_dekretu_id IS NULL
          JOIN zapis AS z
            ON z.dekret_id = k.id AND z.strona = 'Wn'
          JOIN rejestr_vat_zakup AS rv
            ON rv.faktura_zakupu_id = f.id AND rv.srodek_trwaly = 0
         WHERE f.sprzedawca_nip IS NOT NULL
           AND NOT EXISTS (
               SELECT 1 FROM zaliczka_zakupu AS zz WHERE zz.faktura_zakupu_id = f.id
           )
         ORDER BY f.id
        """
    ).fetchall()

    faktury: dict[int, _FakturaZakupu] = {}
    for w in wiersze:
        if w["rodzaj"] in RODZAJE_KOREKTY_ZAKUPU:
            continue
        konto = plan.get(str(w["konto"]))
        if konto is None or not konto_na_zakup(konto):
            continue
        faktura = faktury.get(int(w["faktura_id"]))
        if faktura is None:
            prawo = str(w["prawo"])
            proporcja = w["proporcja"]
            # Źródło proporcji należy tylko do odliczenia częściowego (tak jak w `zapisz_regule`), więc przy innym prawie
            # historia go nie przenosi.
            podstawa = w["podstawa"] if prawo == "czesciowe" else None
            faktura = faktury[int(w["faktura_id"])] = _FakturaZakupu(
                nip=str(w["nip"]),
                netto=Decimal(str(w["netto"])),
                waluta=str(w["waluta"]),
                konta=set(),
                decyzja=(
                    konto.numer,
                    cast(PrawoDoOdliczenia, prawo),
                    None if proporcja is None else Decimal(str(proporcja)),
                    None if podstawa is None else cast(PodstawaCzesciowego, str(podstawa)),
                ),
            )
        faktura.konta.add(konto.numer)

    po_nip: dict[str, list[_FakturaZakupu]] = {}
    for faktura in faktury.values():
        if len(faktura.konta) == 1:
            po_nip.setdefault(faktura.nip, []).append(faktura)

    return {
        nip: HistoriaKonta(
            decyzje=frozenset(f.decyzja for f in lista),
            najwyzsze_netto=max(
                (f.netto for f in lista if f.waluta == "PLN"), default=Decimal("0")
            ),
            liczba=len(lista),
        )
        for nip, lista in po_nip.items()
    }
