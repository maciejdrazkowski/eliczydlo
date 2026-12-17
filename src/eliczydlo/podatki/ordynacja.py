"""Odczyt rejestrów korespondencji z organem: pełnomocnictwa, interpretacje indywidualne,
pisma z terminami i informacje MDR.

Baza przechowuje tylko to, co wpisał człowiek. Daty końca terminu, doręczenia i zachowania
terminu liczy się tu z reguł `podatki.ordynacja_terminy`, więc zmiana przepisu nie wymaga
zmiany danych.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date

from eliczydlo.podatki import ordynacja_terminy as reguly

RODZAJE_PELNOMOCNICTWA: dict[str, str] = {
    "ogolne": "pełnomocnictwo ogólne (PPO-1, DU/2026/1220)",
    "szczegolne": "pełnomocnictwo szczególne i do doręczeń (PPS-1, DU/2026/1275)",
    "ksef": "pełnomocnik w KSeF",
}

SPOSOBY_OD_ORGANU: dict[str, str] = {
    "bezposrednio": "doręczone osobiście albo za pokwitowaniem",
    "awizo": "zawiadomienie w skrzynce, pismo w placówce lub urzędzie gminy (art. 150 Ordynacji)",
    "e_doreczenie": "adres do doręczeń elektronicznych (art. 144a Ordynacji)",
    "e_us": "konto w e-Urzędzie Skarbowym (art. 144 § 1a Ordynacji)",
}

SPOSOBY_DO_ORGANU: dict[str, str] = {
    "placowka": "nadane w placówce operatora wyznaczonego (art. 12 § 6 pkt 2)",
    "e_doreczenie": "wysłane na adres do doręczeń elektronicznych z dowodem otrzymania (art. 12 § 6 pkt 1)",
}

PODSTAWY_KORZYSTAJACEGO: dict[str, str] = {
    "promotor_nie_wystepuje": "promotor nie występuje (art. 86c § 1 pkt 1)",
    "nie_poinformowany": "korzystający nie został poinformowany przez promotora (art. 86c § 1 pkt 2)",
    "poinformowany_o_obowiazku": "promotor poinformował o obowiązku przekazania (art. 86c § 1 pkt 3)",
}

ROZLICZENIA: tuple[str, ...] = ("roczne", "kwartalne", "miesieczne")


@dataclass(frozen=True)
class Pelnomocnictwo:
    id: int
    rodzaj: str
    pelnomocnik: str
    zakres: str
    data_od: date
    data_do: date | None
    data_odwolania: date | None
    numer_crpo: str | None


@dataclass(frozen=True)
class Interpretacja:
    id: int
    znak: str
    zakres: str
    data_zlozenia: date
    dni_wylaczone: int
    data_doreczenia: date | None
    data_zmiany: date | None
    rozliczenie: str | None
    #: Koniec terminu z art. 14d § 1 (z wyłączeniami z art. 139 § 4 i przesunięciem z art. 12).
    termin_wydania: date
    #: Pierwszy dzień interpretacji milczącej (art. 14o), gdy nie doręczono jej w terminie.
    milczaca_od: date
    #: Termin wpłaty opłaty 40 zł (art. 14f § 1).
    oplata_do: date
    #: Koniec okresu ochrony po zmianie (art. 14m § 2), `None` bez zmiany interpretacji.
    ochrona_do: date | None


@dataclass(frozen=True)
class Pismo:
    id: int
    kierunek: str
    organ: str
    znak: str
    sposob: str
    data_zdarzenia: date
    data_odebrania: date | None
    dowod_otrzymania: date | None
    termin_rodzaj: str | None
    termin_liczba: int | None
    odpowiedz_na: int | None
    #: Data doręczenia pisma od organu (art. 150 § 4, art. 144a, e-US). `None` dla pisma do organu.
    doreczenie: date | None
    #: Koniec terminu do wykonania czynności. Dla pisma do organu termin z wezwania, na które odpowiada.
    termin_koniec: date | None
    #: Czy pismo do organu zachowało termin (art. 12 § 6). `None`, gdy nie ma terminu.
    zachowany: bool | None


@dataclass(frozen=True)
class Mdr:
    id: int
    rodzaj: str
    rola: str | None
    podstawa: str | None
    data_zdarzenia: date | None
    rok: int | None
    nsp: str | None
    korzysc: str | None
    przekazano: date | None
    #: Koniec terminu przekazania informacji (art. 86b, 86c, 86j Ordynacji).
    termin: date


def _d(tekst: str | None) -> date | None:
    return date.fromisoformat(tekst) if tekst else None


def lista_pelnomocnictw(conn: sqlite3.Connection) -> list[Pelnomocnictwo]:
    wiersze = conn.execute(
        "SELECT id, rodzaj, pelnomocnik, zakres, data_od, data_do, data_odwolania, numer_crpo "
        "FROM pelnomocnictwo ORDER BY data_od, id"
    ).fetchall()
    return [
        Pelnomocnictwo(
            id=w[0], rodzaj=w[1], pelnomocnik=w[2], zakres=w[3], data_od=date.fromisoformat(w[4]),
            data_do=_d(w[5]), data_odwolania=_d(w[6]), numer_crpo=w[7],
        )
        for w in wiersze
    ]


def lista_interpretacji(conn: sqlite3.Connection) -> list[Interpretacja]:
    wiersze = conn.execute(
        "SELECT id, znak, zakres, data_zlozenia, dni_wylaczone, data_doreczenia, data_zmiany, rozliczenie "
        "FROM interpretacja_indywidualna ORDER BY data_zlozenia, id"
    ).fetchall()
    wyniki: list[Interpretacja] = []
    for w in wiersze:
        zlozenie = date.fromisoformat(w[3])
        termin = reguly.termin_wydania_interpretacji(zlozenie, w[4])
        zmiana = _d(w[6])
        wyniki.append(
            Interpretacja(
                id=w[0], znak=w[1], zakres=w[2], data_zlozenia=zlozenie, dni_wylaczone=w[4],
                data_doreczenia=_d(w[5]), data_zmiany=zmiana, rozliczenie=w[7],
                termin_wydania=termin,
                milczaca_od=reguly.interpretacja_milczaca_od(termin),
                oplata_do=reguly.oplata_interpretacji_do(zlozenie),
                ochrona_do=reguly.koniec_ochrony_interpretacji(zmiana, w[7]) if zmiana else None,
            )
        )
    return wyniki


def lista_pism(conn: sqlite3.Connection) -> list[Pismo]:
    wiersze = conn.execute(
        "SELECT id, kierunek, organ, znak, sposob, data_zdarzenia, data_odebrania, dowod_otrzymania, "
        "termin_rodzaj, termin_liczba, odpowiedz_na FROM pismo_organu ORDER BY data_zdarzenia, id"
    ).fetchall()
    # Pismo do organu bierze termin z wezwania. Wezwanie to pismo od organu z terminem.
    terminy: dict[int, date] = {}
    doreczenia: dict[int, date] = {}
    for w in wiersze:
        if w[1] != "od_organu":
            continue
        doreczenie = _doreczenie_pisma_od_organu(w[4], date.fromisoformat(w[5]), _d(w[6]))
        doreczenia[w[0]] = doreczenie
        if w[8] is not None:
            terminy[w[0]] = reguly.termin_pisma(doreczenie, w[8], w[9])
    wyniki: list[Pismo] = []
    for w in wiersze:
        zdarzenie = date.fromisoformat(w[5])
        if w[1] == "od_organu":
            termin = terminy.get(w[0])
            wyniki.append(
                Pismo(
                    id=w[0], kierunek=w[1], organ=w[2], znak=w[3], sposob=w[4], data_zdarzenia=zdarzenie,
                    data_odebrania=_d(w[6]), dowod_otrzymania=None, termin_rodzaj=w[8], termin_liczba=w[9],
                    odpowiedz_na=None, doreczenie=doreczenia[w[0]], termin_koniec=termin, zachowany=None,
                )
            )
            continue
        termin = terminy.get(w[10])
        zachowany = None
        if termin is not None:
            dowod = _d(w[7])
            zachowany = reguly.termin_zachowany(termin, zdarzenie) and (w[4] == "placowka" or dowod is not None)
        wyniki.append(
            Pismo(
                id=w[0], kierunek=w[1], organ=w[2], znak=w[3], sposob=w[4], data_zdarzenia=zdarzenie,
                data_odebrania=None, dowod_otrzymania=_d(w[7]), termin_rodzaj=None, termin_liczba=None,
                odpowiedz_na=w[10], doreczenie=None, termin_koniec=termin, zachowany=zachowany,
            )
        )
    return wyniki


def _doreczenie_pisma_od_organu(sposob: str, zdarzenie: date, odebranie: date | None) -> date:
    if sposob == "awizo":
        return reguly.doreczenie_awizo(zdarzenie, odebranie)
    if sposob == "e_us":
        return reguly.doreczenie_e_us(zdarzenie, odebranie)
    if sposob == "e_doreczenie":
        return reguly.doreczenie_e_doreczenia(zdarzenie, odebranie)
    return zdarzenie


def lista_mdr(conn: sqlite3.Connection) -> list[Mdr]:
    wiersze = conn.execute(
        "SELECT id, rodzaj, rola, podstawa, data_zdarzenia, rok, nsp, korzysc, przekazano "
        "FROM mdr_informacja ORDER BY id"
    ).fetchall()
    wyniki: list[Mdr] = []
    for w in wiersze:
        if w[1] == "schemat":
            termin = reguly.termin_mdr_schemat(date.fromisoformat(w[4]))
        else:
            termin = reguly.termin_mdr_stosowania(w[5])
        wyniki.append(
            Mdr(
                id=w[0], rodzaj=w[1], rola=w[2], podstawa=w[3], data_zdarzenia=_d(w[4]), rok=w[5],
                nsp=w[6], korzysc=w[7], przekazano=_d(w[8]), termin=termin,
            )
        )
    return wyniki
