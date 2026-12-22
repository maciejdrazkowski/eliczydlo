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

Wyjątek z § 1a dotyczy postępowania z art. 119g (unikanie opodatkowania), rodzaj
`postepowanie_119g`: korektę składa się w 14 dniach od doręczenia zawiadomienia z art. 200
§ 3. Program przyjmuje ją w tym terminie, a po nim odmawia. Termin liczy się według art. 12
§ 1 (dzień doręczenia się nie liczy) i § 5 (ostatni dzień na dzień wolny przesuwa się).
Bez daty doręczenia program nie zgaduje terminu i odmawia z kodem, który podaje polecenie
uzupełnienia. Nie sprawdza, czy korekta uwzględnia ocenę prawną z zawiadomienia (§ 1b),
ani jednokrotności korekty (§ 1a) i wyłączeń z § 1c, bo nie ma do nich danych.

Obejmuje korekty, które program składa: JPK_V7M, JPK_V7K, PIT-36L, PIT-36 i VAT-UEK (korekta
informacji VAT-UE, którą OP art. 3 pkt 5 zalicza do deklaracji). PIT-28 i CIT-8
program składa wyłącznie jako pierwotne (CelZlozenia 1), więc nie ma tu czego blokować.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta

from eliczydlo.bledy import PodatkiError
from eliczydlo.podatki import rejestr_regul as rr
from eliczydlo.terminarz.model import przesun_na_dzien_roboczy

#: Rodzaje wpisu. Kontrola kończy się protokołem, postępowanie może decyzją.
RODZAJE: dict[str, str] = {
    "kontrola": "kontroli podatkowej",
    "postepowanie": "postępowania podatkowego",
    "postepowanie_119g": "postępowania podatkowego z art. 119g (unikanie opodatkowania)",
}

#: Rodzaje, które kończy decyzja określająca zobowiązanie (art. 81b § 1 pkt 2 lit. b).
RODZAJE_POSTEPOWANIA: tuple[str, ...] = ("postepowanie", "postepowanie_119g")

#: Podatki, których zakres wpisu obejmuje (zgodne z kolumną `podatek`).
PODATKI: tuple[str, ...] = ("VAT", "PIT", "CIT")

#: Deklaracje korygowane przez program i podatek, którego dotyczą.
PODATEK_DEKLARACJI: dict[str, str] = {
    "JPK_V7M": "VAT",
    "JPK_V7K": "VAT",
    "VAT-UEK": "VAT",
    "PIT-36L": "PIT",
    "PIT-36": "PIT",
}

_KOLUMNY = (
    "id, rodzaj, organ, podatek, okres_od, okres_do, data_wszczecia, "
    "data_zakonczenia, decyzja, data_doreczenia_zawiadomienia"
)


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
    data_doreczenia: date | None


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
        data_doreczenia=date.fromisoformat(w[9]) if w[9] else None,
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


def koniec_terminu_119g(doreczenie: date) -> date:
    """Ostatni dzień terminu z art. 81b § 1a (liczba dni z rejestru) od doręczenia zawiadomienia.

    Dzień doręczenia się nie liczy (art. 12 § 1 Ordynacji), a ostatni dzień przypadający
    na sobotę albo dzień ustawowo wolny przesuwa się na następny dzień roboczy (art. 12 § 5)."""
    dni = int(rr.wartosc(rr.KOREKTA_119G_TERMIN_DNI, doreczenie))
    return przesun_na_dzien_roboczy(doreczenie + timedelta(days=dni))


def _korekta_119g_w_terminie(wpis: Wpis, na_dzien: date) -> bool:
    """Wpis 119g z datą doręczenia, a dzień korekty mieści się w terminie z § 1a.
    Decyzja wydana przed dniem korekty zamyka tę drogę."""
    if wpis.rodzaj != "postepowanie_119g" or wpis.data_doreczenia is None:
        return False
    if not wpis.data_doreczenia < na_dzien <= koniec_terminu_119g(wpis.data_doreczenia):
        return False
    decyzja_przed_dniem = wpis.decyzja and wpis.data_zakonczenia is not None and wpis.data_zakonczenia <= na_dzien
    return not decyzja_przed_dniem


def lista(conn: sqlite3.Connection) -> list[Wpis]:
    """Wszystkie wpisy, od najstarszego."""
    wiersze = conn.execute(
        f"SELECT {_KOLUMNY} FROM postepowanie_podatkowe ORDER BY id"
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
    zakończeniu). Wpis w przyszłości i kontrola już zakończona nie blokują.
    Korekta 119g w 14-dniowym terminie od doręczenia nie jest blokowana."""
    wiersze = conn.execute(
        f"SELECT {_KOLUMNY} FROM postepowanie_podatkowe "
        "WHERE podatek = ? AND okres_od <= ? AND okres_do >= ? AND data_wszczecia <= ? "
        "AND (data_zakonczenia IS NULL OR data_zakonczenia > ? OR decyzja = 1) "
        "ORDER BY id",
        (podatek, okres_do, okres_od, na_dzien.isoformat(), na_dzien.isoformat()),
    ).fetchall()
    for w in wiersze:
        wpis = _z_wiersza(w)
        if _korekta_119g_w_terminie(wpis, na_dzien):
            continue
        if trwa_na_dzien(wpis, na_dzien) or wpis.decyzja:
            return wpis
    return None


def _skutek_119g(wpis: Wpis, na_dzien: date) -> str:
    """Zdanie o terminie z art. 81b § 1a dla wpisu 119g z datą doręczenia, które nie
    pozwala złożyć korekty na `na_dzien`."""
    assert wpis.data_doreczenia is not None
    doreczenie = wpis.data_doreczenia.isoformat()
    dni = rr.liczba_tekst(rr.KOREKTA_119G_TERMIN_DNI, wpis.data_doreczenia)
    if na_dzien <= wpis.data_doreczenia:
        return (
            f"Termin {dni} dni na korektę z art. 81b § 1a Ordynacji biegnie od dnia następnego "
            f"po doręczeniu zawiadomienia z art. 200 § 3 ({doreczenie}), a nie od dnia doręczenia "
            "(art. 12 § 1 Ordynacji podatkowej)."
        )
    koniec = koniec_terminu_119g(wpis.data_doreczenia).isoformat()
    return (
        f"Termin {dni} dni na korektę z art. 81b § 1a Ordynacji od doręczenia zawiadomienia "
        f"z art. 200 § 3 ({doreczenie}) upłynął {koniec} (art. 12 § 1 i 5 Ordynacji podatkowej). "
        "Prawo do korekty jest zawieszone na czas postępowania (art. 81b § 1 pkt 1). "
        "Korekta złożona w tym czasie nie wywołuje skutków prawnych (§ 2), więc program jej nie składa."
    )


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
    kod = "podatki.korekta_zawieszona_postepowaniem"
    if wpis.rodzaj == "postepowanie_119g" and wpis.data_doreczenia is None:
        kod = "podatki.korekta_119g_bez_doreczenia"
        skutek = (
            "Program nie zna daty doręczenia zawiadomienia z art. 200 § 3 Ordynacji, a od niej "
            "zależy 14-dniowy termin z art. 81b § 1a, więc nie zgaduje. Uzupełnij: "
            f"`podatki postepowanie doreczenie --id {wpis.id} --data RRRR-MM-DD`."
        )
    elif wpis.decyzja:
        skutek = (
            f"Postępowanie zakończyła decyzja określająca zobowiązanie "
            f"({wpis.data_zakonczenia}). Prawo do korekty nie wraca w zakresie "
            "tej decyzji (art. 81b § 1 pkt 2 lit. b Ordynacji podatkowej)."
        )
    elif wpis.rodzaj == "postepowanie_119g":
        assert wpis.data_doreczenia is not None
        skutek = _skutek_119g(wpis, na_dzien) + (
            " Złóż korektę po zakończeniu, a wpis zakończenia podaj poleceniem "
            "`podatki postepowanie zakoncz`."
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
        kod=kod,
    )
