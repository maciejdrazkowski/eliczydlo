"""Stan księgi jako dane, nie wydruk.

`kpir status` nie drukuje wprost na `stdout`: Pulpit GUI potrzebuje tych
samych danych jako struktury, nie tekstu do sparsowania z powrotem.

`stan_ksiegi` jest jedynym źródłem prawdy o stanie roku księgi:
remanent, lista miesięcy z sumami i statusem zamknięcia. CLI dostaje
cienki formater (`formatuj_stan_ksiegi`) budujący DOKŁADNIE ten sam
tekst, jaki drukuje `kpir status` — żadna reguła
księgowa nie przenosi się do formatera, on tylko układa napisy."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from decimal import Decimal

from eliczydlo.kpir.model import (
    czy_miesiac_zamkniety,
    czy_remanent_istnieje,
    suma_kosztow_do_dochodu,
    suma_przychodu,
)


@dataclass(frozen=True)
class StanMiesiaca:
    """Stan jednego miesiąca roku księgi."""

    miesiac: str  # "YYYY-MM"
    zamkniety: bool
    przychod: Decimal
    koszty: Decimal


@dataclass(frozen=True)
class StanKsiegi:
    """Stan całego roku księgi — wejście dla Pulpitu GUI i dla
    formatera CLI `kpir status`."""

    rok: int
    remanent_istnieje: bool
    miesiace: tuple[StanMiesiaca, ...]


def stan_ksiegi(conn: sqlite3.Connection, rok: int) -> StanKsiegi:
    """Wylicza stan księgi za dany rok — funkcja domenowa, bez efektów
    ubocznych (nic nie drukuje, nic nie zapisuje)."""
    conn.row_factory = sqlite3.Row

    remanent = czy_remanent_istnieje(conn, rok)

    wiersze = conn.execute(
        "SELECT DISTINCT miesiac FROM kpir_wpis WHERE rok = ? ORDER BY miesiac",
        (rok,),
    ).fetchall()

    miesiace = tuple(
        StanMiesiaca(
            miesiac=wiersz["miesiac"],
            zamkniety=czy_miesiac_zamkniety(conn, wiersz["miesiac"]),
            przychod=suma_przychodu(conn, wiersz["miesiac"]),
            koszty=suma_kosztow_do_dochodu(conn, wiersz["miesiac"]),
        )
        for wiersz in wiersze
    )

    return StanKsiegi(rok=rok, remanent_istnieje=remanent, miesiace=miesiace)


def formatuj_stan_ksiegi(stan: StanKsiegi) -> str:
    """Cienki formater dla CLI (`kpir status`) — buduje dokładnie ten sam
    tekst, jaki drukowało `_polecenie_kpir_status` przed, jedna
    linia na `print`, złączone znakiem nowej linii bez końcowego."""
    linie = [f"kpir status: rok={stan.rok}"]

    if stan.remanent_istnieje:
        linie.append("  remanent początkowy: TAK")
    else:
        linie.append(
            "  remanent początkowy: BRAK — wymagany przed jakimkolwiek "
            "wpisem (`kpir remanent`)"
        )

    if not stan.miesiace:
        linie.append("  brak wpisów KPIR w tym roku.")

    for m in stan.miesiace:
        status = "ZAMKNIĘTY" if m.zamkniety else "otwarty"
        linie.append(
            f"  {m.miesiac}: {status:10s} przychód={m.przychod} zł, koszty={m.koszty} zł"
        )

    return "\n".join(linie)
