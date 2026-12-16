"""Zawieszenie prawa do korekty przez kontrolę albo postępowanie podatkowe (art. 81b Ordynacji).

Art. 81b § 1 pkt 1: uprawnienie do skorygowania deklaracji ulega zawieszeniu na czas
postępowania albo kontroli w zakresie, którego dotyczą. Korekta złożona w tym czasie
nie wywołuje skutków prawnych (§ 2), więc program jej nie przyjmuje.

Program nie zna stanu kontroli urzędu. Wpisy zapisuje człowiek w tabeli
`postepowanie_podatkowe` (migracja 0228), a ten moduł tylko czyta je przy
generowaniu korekty. Bez wpisu nic nie blokuje i program działa jak przedtem.

Prawo wraca po zakończeniu (§ 1 pkt 2 lit. a i b), z jednym wyjątkiem: postępowanie
zakończone decyzją określającą zobowiązanie zamyka korektę w tym zakresie na stałe.
Zakres wpisu uznajemy za cały zakres tej decyzji.

Nie obsłużono wyjątku z § 1a (korekta w postępowaniu z art. 119g, unikanie
opodatkowania), bo program nie zna zawiadomienia z art. 200 § 3 ani terminu
14 dni. Wpis dla takiego postępowania blokuje korektę jak każde inne.

Obejmuje korekty, które program składa: JPK_V7M, JPK_V7K i PIT-36L. PIT-28 i CIT-8
program składa wyłącznie jako pierwotne (CelZlozenia 1), więc nie ma tu czego blokować.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date

from eliczydlo.bledy import PodatkiError

#: Rodzaje wpisu. Kontrola kończy się protokołem, postępowanie może decyzją.
RODZAJE: dict[str, str] = {
    "kontrola": "kontroli podatkowej",
    "postepowanie": "postępowania podatkowego",
}

#: Podatki, których zakres wpisu obejmuje (zgodne z kolumną `podatek`).
PODATKI: tuple[str, ...] = ("VAT", "PIT", "CIT")

#: Deklaracje korygowane przez program i podatek, którego dotyczą.
PODATEK_DEKLARACJI: dict[str, str] = {
    "JPK_V7M": "VAT",
    "JPK_V7K": "VAT",
    "PIT-36L": "PIT",
}


@dataclass(frozen=True)
class Wpis:
    id: int
    rodzaj: str
    organ: str
    podatek: str
    okres_od: str
    okres_do: str
    data_wszczecia: date
    data_zakonczenia: date | None
    decyzja: bool


def _z_wiersza(w: sqlite3.Row | tuple) -> Wpis:
    return Wpis(
        id=int(w[0]),
        rodzaj=w[1],
        organ=w[2],
        podatek=w[3],
        okres_od=w[4],
        okres_do=w[5],
        data_wszczecia=date.fromisoformat(w[6]),
        data_zakonczenia=date.fromisoformat(w[7]) if w[7] else None,
        decyzja=bool(w[8]),
    )


def _miesiac(okres: str) -> str:
    """`RRRR-MM` jako `MM.RRRR`, tak jak człowiek czyta okres."""
    return f"{okres[5:7]}.{okres[:4]}"


def opis_zakresu(wpis: Wpis) -> str:
    if wpis.okres_od == wpis.okres_do:
        return f"za {_miesiac(wpis.okres_od)}"
    return f"za {_miesiac(wpis.okres_od)} do {_miesiac(wpis.okres_do)}"


def okres_kwartalu(okres: str) -> tuple[str, str]:
    """Pierwszy i ostatni miesiąc kwartału, w którym leży `okres` (RRRR-MM)."""
    rok, miesiac = int(okres[:4]), int(okres[5:7])
    pierwszy = ((miesiac - 1) // 3) * 3 + 1
    return f"{rok}-{pierwszy:02d}", f"{rok}-{pierwszy + 2:02d}"


def trwa_na_dzien(wpis: Wpis, na_dzien: date) -> bool:
    return wpis.data_wszczecia <= na_dzien and (
        wpis.data_zakonczenia is None or na_dzien < wpis.data_zakonczenia
    )


def lista(conn: sqlite3.Connection) -> list[Wpis]:
    """Wszystkie wpisy, od najstarszego."""
    wiersze = conn.execute(
        "SELECT id, rodzaj, organ, podatek, okres_od, okres_do, data_wszczecia, "
        "data_zakonczenia, decyzja FROM postepowanie_podatkowe ORDER BY id"
    ).fetchall()
    return [_z_wiersza(w) for w in wiersze]


def blokada_korekty(
    conn: sqlite3.Connection,
    *,
    podatek: str,
    okres_od: str,
    okres_do: str,
    na_dzien: date,
) -> Wpis | None:
    """Pierwszy wpis, który zawiesza korektę za ten podatek i okres na ten dzień.

    Wpis blokuje, gdy zakres przecina okres deklaracji i jest na dzień korekty
    albo kończy się decyzją określającą zobowiązanie (wtedy blokada zostaje po
    zakończeniu). Wpis w przyszłości i kontrola już zakończona nie blokują."""
    wiersze = conn.execute(
        "SELECT id, rodzaj, organ, podatek, okres_od, okres_do, data_wszczecia, "
        "data_zakonczenia, decyzja FROM postepowanie_podatkowe "
        "WHERE podatek = ? AND okres_od <= ? AND okres_do >= ? AND data_wszczecia <= ? "
        "AND (data_zakonczenia IS NULL OR data_zakonczenia > ? OR decyzja = 1) "
        "ORDER BY id",
        (podatek, okres_do, okres_od, na_dzien.isoformat(), na_dzien.isoformat()),
    ).fetchall()
    for w in wiersze:
        wpis = _z_wiersza(w)
        if trwa_na_dzien(wpis, na_dzien) or wpis.decyzja:
            return wpis
    return None


def sprawdz_korekty(
    conn: sqlite3.Connection,
    *,
    deklaracja: str,
    okres_od: str,
    okres_do: str,
    cel_zlozenia: int,
    na_dzien: date,
) -> None:
    """Odmowa korekty, gdy art. 81b § 1 zawiesza prawo do niej na ten dzień.

    `cel_zlozenia` 1 to złożenie pierwotne, którego zawieszenie nie dotyczy.
    `okres_od` i `okres_do` to okres deklaracji w postaci RRRR-MM."""
    if cel_zlozenia != 2:
        return
    podatek = PODATEK_DEKLARACJI[deklaracja]
    wpis = blokada_korekty(
        conn, podatek=podatek, okres_od=okres_od, okres_do=okres_do, na_dzien=na_dzien
    )
    if wpis is None:
        return
    if wpis.decyzja:
        skutek = (
            f"Postępowanie zakończyła decyzja określająca zobowiązanie "
            f"({wpis.data_zakonczenia.isoformat()}). Prawo do korekty nie wraca w zakresie "
            "tej decyzji (art. 81b § 1 pkt 2 lit. b Ordynacji podatkowej)."
        )
    else:
        skutek = (
            f"Prawo do korekty jest zawieszone na czas tego postępowania "
            f"(art. 81b § 1 pkt 1 Ordynacji podatkowej). Korekta złożona w tym czasie "
            "nie wywołuje skutków prawnych (§ 2), więc program jej nie składa. "
            "Złóż korektę po zakończeniu, a wpis zakończenia podaj poleceniem "
            "`podatki postepowanie zakoncz`."
        )
    raise PodatkiError(
        f"Korekty {deklaracja} {opis_zakresu(wpis)} nie można złożyć: trwa "
        f"{RODZAJE[wpis.rodzaj]} ({wpis.organ}, od {wpis.data_wszczecia.isoformat()}, "
        f"wpis nr {wpis.id}). {skutek}",
        kod="podatki.korekta_zawieszona_postepowaniem",
    )
