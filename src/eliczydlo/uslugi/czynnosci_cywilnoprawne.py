"""Czynności cywilnoprawne JDG i spółki cywilnej (PCC): zakup rzeczy ruchomych od osoby prywatnej
i pożyczka zaciągnięta. Człowiek wpisuje datę czynności, wartość i kto pożycza; program liczy podatek
w `podatki.pcc` z reguł na dzień czynności. Obie formy prowadzą KPiR i obie czynności podlegają
temu samemu podatkowi (art. 1 ust. 1 pkt 1 ustawy o PCC), więc bramą jest rodzaj księgi KPiR.
Umowa spółki cywilnej (art. 1 ust. 1 pkt 1 lit. k) nie jest tu wpisywana: jej podatek płacą
wspólnicy solidarnie (art. 4 pkt 9 i art. 5 ust. 2), a program nie dzieli kwot na wspólników.

Termin zapłaty i deklaracji to 14 dni od czynności (art. 10 ust. 1 ustawy o PCC), przesuwany
na dzień roboczy (art. 12 OP), więc wchodzi do terminów podmiotu jako termin przesuwany.
Czynność bez podatku (zwolniona albo pożyczka udzielona przez JDG) zapisuje się, ale nie daje
pozycji w skrzynce.

Pożyczka od osoby z I grupy podatkowej jest odmową: jej zwolnienie zależy od kwoty wolnej
i od rachunku bankowego (art. 9 pkt 10 lit. b i c), a program tego nie liczy. Zamiast zgadywać,
wydaje odmowę z tym powodem.

Pożyczka wspólnika spółki cywilnej nie jest umową pożyczki, tylko zmianą umowy spółki (art. 1 ust. 3 pkt 1
ustawy o PCC): 0,5 % od całej kwoty, bez progu 1000 zł i bez zwolnienia z I grupy (zwolnienie z art. 9 pkt 10
lit. i dotyczy tylko spółki kapitałowej). Program tej czynności nie wpisuje, więc odmawia z tym przepisem.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.bledy import KsiegiError, NieprawidloweDaneError
from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import formatuj_kwote, parsuj_kwote
from eliczydlo.core.transakcja import transakcja
from eliczydlo.podatki import pcc
from eliczydlo.uslugi.ksiegi_dokumenty import prowadzi_ksiegi_handlowe

OPERACJA = "czynnosc_cywilnoprawna.zapisz"
ENCJA = "czynnosc_cywilnoprawna"

#: Rodzaje czynności, które wpisuje człowiek. Opis idzie do okna, strony i pomocy CLI.
RODZAJE: dict[str, str] = {
    pcc.ZAKUP_RUCHOMOSCI: "zakup rzeczy ruchomych od osoby prywatnej (płaci kupujący)",
    pcc.POZYCZKA_ZACIAGNIETA: "pożyczka zaciągnięta przez JDG (płaci biorący pożyczkę)",
    pcc.POZYCZKA_UDZIELONA: "pożyczka udzielona przez JDG (podatku nie płaci JDG, wpis bez pozycji)",
}

#: Kto pożycza, tylko przy pożyczce zaciągniętej. `i_grupa` jest w wyborze, żeby odmowa
#: mówiła wprost, dlaczego program takiej pożyczki nie liczy. `wspolnik` jest w wyborze, bo
#: pożyczka wspólnika spółki cywilnej to zmiana umowy spółki: odmowa mówi, że program jej nie wpisuje.
POZYCZKODAWCY: dict[str, str] = {
    "inny": "osoba niebędąca wspólnikiem, spoza I grupy podatkowej",
    "i_grupa": "osoba niebędąca wspólnikiem, z I grupy podatkowej",
    "wspolnik": "wspólnik spółki cywilnej (pożyczka zmienia umowę spółki)",
}

_NAZWA_W_TERMINIE: dict[str, str] = {
    pcc.ZAKUP_RUCHOMOSCI: "zakupu rzeczy ruchomych",
    pcc.POZYCZKA_ZACIAGNIETA: "pożyczki zaciągniętej",
}


@dataclass(frozen=True)
class Czynnosc:
    id: int
    rodzaj: str
    data: date
    wartosc: Decimal
    pozyczkodawca: str | None
    podatek_zl: int
    #: Dzień ustawowy zapłaty (przed przesunięciem). `None`, gdy podatku nie ma.
    termin: date | None


def _czynnosc(
    czynnosc_id: int,
    rodzaj: str,
    dzien: date,
    wartosc: Decimal,
    pozyczkodawca: str | None,
    podatek: int,
) -> Czynnosc:
    # Zero podatku to zwolnienie albo brak obowiązku: wtedy nie ma terminu ani pozycji.
    termin = pcc.termin_zaplaty(dzien) if podatek > 0 else None
    return Czynnosc(
        id=czynnosc_id,
        rodzaj=rodzaj,
        data=dzien,
        wartosc=wartosc,
        pozyczkodawca=pozyczkodawca,
        podatek_zl=podatek,
        termin=termin,
    )


def zapisz(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    rodzaj: str,
    data: date,
    wartosc: str,
    pozyczkodawca: str | None = None,
    kontekst: Kontekst,
) -> Czynnosc:
    """Wpisuje czynność i zwraca ją z podatkiem policzonym na dzień czynności. Odmowa przed
    zapisem, gdy brakuje danej, której przepis wymaga, albo gdy przepis tej czynności nie
    obejmuje tego programu."""
    _wymagaj_kpir(cfg)
    if rodzaj not in RODZAJE:
        raise NieprawidloweDaneError(
            f"Nieznany rodzaj czynności {rodzaj!r}. Dozwolone: {', '.join(RODZAJE)}.",
            kod="czynnosc.nieznany_rodzaj",
        )
    kwota = parsuj_kwote(wartosc)
    if kwota <= 0 or kwota != kwota.quantize(Decimal("0.01")):
        raise NieprawidloweDaneError(
            "Wartość czynności musi być dodatnia i podana w złotych z groszami.",
            kod="czynnosc.nieprawidlowa_wartosc",
        )
    _wymagaj_pozyczkodawcy(rodzaj, pozyczkodawca)
    wartosc_grosze = int(kwota * 100)
    podatek = pcc.podatek_od_czynnosci(rodzaj, wartosc_grosze, data)

    with transakcja(conn):
        kursor = conn.execute(
            "INSERT INTO czynnosc_cywilnoprawna (rodzaj, data, wartosc_grosze, pozyczkodawca) "
            "VALUES (?, ?, ?, ?)",
            (rodzaj, data.isoformat(), wartosc_grosze, pozyczkodawca),
        )
        czynnosc_id = wymagany_lastrowid(kursor)
        dziennik.zapisz(
            conn,
            OPERACJA,
            ENCJA,
            dane_po={
                "rodzaj": rodzaj,
                "data": data.isoformat(),
                "wartosc_grosze": wartosc_grosze,
                "pozyczkodawca": pozyczkodawca,
                "podatek_zl": podatek,
            },
            encja_id=czynnosc_id,
        )
    return _czynnosc(czynnosc_id, rodzaj, data, kwota, pozyczkodawca, podatek)


def czynnosci(conn: sqlite3.Connection) -> tuple[Czynnosc, ...]:
    """Wszystkie wpisane czynności od najstarszej, z podatkiem na dzień czynności."""
    wiersze = conn.execute(
        "SELECT id, rodzaj, data, wartosc_grosze, pozyczkodawca "
        "FROM czynnosc_cywilnoprawna ORDER BY data, id"
    ).fetchall()
    wynik: list[Czynnosc] = []
    for czynnosc_id, rodzaj, dzien, grosze, pozyczkodawca in wiersze:
        data = date.fromisoformat(dzien)
        podatek = pcc.podatek_od_czynnosci(rodzaj, grosze, data)
        wynik.append(_czynnosc(czynnosc_id, rodzaj, data, Decimal(grosze) / 100, pozyczkodawca, podatek))
    return tuple(wynik)


def terminy(conn: sqlite3.Connection) -> list[tuple[date, str]]:
    """Terminy zapłaty PCC z czynności z podatkiem, w formie dla `terminy_jednorazowe`
    (przesuwane na dzień roboczy)."""
    wynik: list[tuple[date, str]] = []
    for czynnosc in czynnosci(conn):
        if czynnosc.termin is None:
            continue
        wynik.append(
            (
                czynnosc.termin,
                f"PCC-3 i zapłata: {_NAZWA_W_TERMINIE[czynnosc.rodzaj]} z "
                f"{czynnosc.data:%d.%m.%Y}, {formatuj_kwote(Decimal(czynnosc.podatek_zl))} zł",
            )
        )
    return wynik


def _wymagaj_kpir(cfg: Konfiguracja) -> None:
    if prowadzi_ksiegi_handlowe(cfg):
        raise KsiegiError(
            "Czynności cywilnoprawne w tym programie są wpisywane dla JDG i spółki cywilnej (obie "
            "prowadzą KPiR). Spółka z o.o. ma swój tor (umowa spółki w zdarzeniach podmiotu).",
            kod="czynnosc.tylko_kpir",
        )


def _wymagaj_pozyczkodawcy(rodzaj: str, pozyczkodawca: str | None) -> None:
    if rodzaj == pcc.POZYCZKA_ZACIAGNIETA:
        if pozyczkodawca is None:
            raise NieprawidloweDaneError(
                "Pożyczka zaciągnięta wymaga wskazania, kto pożycza: wspólnik albo osoba niebędąca wspólnikiem "
                "(spoza albo z I grupy podatkowej). Brak tej danej to odmowa, program nie zakłada wartości.",
                kod="czynnosc.brak_pozyczkodawcy",
            )
        if pozyczkodawca == "wspolnik":
            raise NieprawidloweDaneError(
                "Pożyczka od wspólnika spółki cywilnej to zmiana umowy spółki (art. 1 ust. 3 pkt 1 ustawy o PCC), "
                "nie umowa pożyczki: 0,5 % od całej kwoty, bez progu 1000 zł i bez zwolnienia dla I grupy "
                "(zwolnienie z art. 9 pkt 10 lit. i dotyczy tylko spółki kapitałowej). Płacą ją wspólnicy solidarnie, "
                "PCC-3 w 14 dni. Program tej czynności jeszcze nie wpisuje, więc nie tworzy terminu ani pozycji; "
                "podatek ustala doradca albo urząd. JDG nie ma wspólników.",
                kod="czynnosc.pozyczka_wspolnika",
            )
        if pozyczkodawca == "i_grupa":
            raise NieprawidloweDaneError(
                "Pożyczka od osoby z I grupy podatkowej ma zwolnienie zależne od kwoty wolnej "
                "i od rachunku bankowego (art. 9 pkt 10 lit. b i c ustawy o PCC). Program tego "
                "nie liczy, więc pożyczki nie wpisuje. Podatek ustala doradca albo urząd.",
                kod="czynnosc.pozyczka_i_grupa",
            )
        if pozyczkodawca not in POZYCZKODAWCY:
            raise NieprawidloweDaneError(
                f"Nieznany pożyczkodawca {pozyczkodawca!r}. Dozwolone: {', '.join(POZYCZKODAWCY)}.",
                kod="czynnosc.nieznany_pozyczkodawca",
            )
    elif pozyczkodawca is not None:
        raise NieprawidloweDaneError(
            "Pole pożyczkodawcy dotyczy tylko pożyczki zaciągniętej przez JDG albo spółkę cywilną.",
            kod="czynnosc.pozyczkodawca_nie_dotyczy",
        )
