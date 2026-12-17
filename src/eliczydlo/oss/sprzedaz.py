"""Procedura OSS na bazie: odmowa przed wystawieniem faktury, próg sprzedaży i deklaracja VIU-DO.

Czyta `faktura_sprzedazy`, `pozycja_faktury_sprzedazy`, `oss_rejestracja` i `oss_kurs_ebc`.
Nic nie zapisuje; zapis (rejestracja, kurs, złożenie) jest w `eliczydlo.uslugi.oss`.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from eliczydlo.bledy import OssError
from eliczydlo.faktury.model import KRAJE_UE, DaneFaktury, PozycjaFaktury
from eliczydlo.oss.model import (
    RODZAJ_POZA_OSS,
    RODZAJE_PROGOWE,
    OssPozycja,
    STAWKA_VAT_POZA_KRAJEM,
    cel_zagraniczny,
    czy_konsument_z_ue,
    koniec_kwartalu,
    prog_pln_na_dzien,
    w_euro,
    wartosc_pln,
    zaokr,
)

#: Statusy faktury, które już wyszły z programu albo czekają na wysyłkę. Szkic i odrzucona
#: nie są sprzedażą (odrzucona nie dotarła do KSeF, a szkic nie ma numeru).
STATUSY_WYSTAWIONE: tuple[str, ...] = ("wyslana", "przyjeta", "offline")

#: Kurs EBC z ostatniego dnia kwartału, a gdy go wtedy nie publikowano, z dnia następnego
#: (art. 130c ust. 7 ustawy o VAT). Tylko ten jeden dzień zapasowy, bez szerszego okna.


@dataclass(frozen=True)
class WierszDeklaracji:
    kraj: str
    stawka: Decimal
    netto_eur: Decimal
    vat_eur: Decimal


@dataclass(frozen=True)
class Deklaracja:
    """Deklaracja VIU-DO za kwartał (art. 130c ust. 4 ustawy o VAT). Kwoty w euro."""

    rok: int
    kwartal: int
    koniec: date
    kurs_ebc_pln: Decimal | None
    wiersze: tuple[WierszDeklaracji, ...]
    vat_ogolem: Decimal


@dataclass(frozen=True)
class Stan:
    rejestracja: date | None
    prog_pln: Decimal
    suma_poprzedni_rok: Decimal
    suma_biezacy_rok: Decimal

    @property
    def przekroczony(self) -> bool:
        return self.suma_poprzedni_rok > self.prog_pln or self.suma_biezacy_rok > self.prog_pln


def rejestracja(conn: sqlite3.Connection) -> date | None:
    wiersz = conn.execute("SELECT data_rejestracji FROM oss_rejestracja WHERE id = 1").fetchone()
    return None if wiersz is None else date.fromisoformat(wiersz[0])


def kurs_ebc_na_koniec(conn: sqlite3.Connection, koniec: date) -> Decimal:
    """Kurs EBC z ostatniego dnia kwartału, a gdy wtedy nie publikowano, z dnia następnego
    (art. 130c ust. 7 ustawy o VAT). Brak kursu to odmowa: program nie zgaduje."""
    for dzien in (koniec, koniec + timedelta(days=1)):
        wiersz = conn.execute(
            "SELECT kurs_pln FROM oss_kurs_ebc WHERE dzien = ?", (dzien.isoformat(),)
        ).fetchone()
        if wiersz is not None:
            return Decimal(wiersz[0])
    raise OssError(
        f"Brak kursu EBC z {koniec.isoformat()} (ostatni dzień kwartału) ani z dnia następnego: "
        "wpisz go poleceniem `oss kurs-ebc --dzien RRRR-MM-DD --kurs K --zrodlo Z`.",
        kod="oss.brak_kursu_ebc",
    )


def _suma_progowa_pln(conn: sqlite3.Connection, rok: int, *, do: date | None = None) -> Decimal:
    """Suma netto w złotych sprzedaży WSTO i TBE wystawionej w `rok` (do dnia `do`, jeśli podany)."""
    znaki = ",".join("?" * len(RODZAJE_PROGOWE))
    zapytanie = (
        "SELECT f.data_sprzedazy, f.waluta, f.kurs_nbp, p.wartosc_netto "
        "FROM pozycja_faktury_sprzedazy AS p "
        "JOIN faktura_sprzedazy AS f ON f.id = p.faktura_id "
        f"WHERE p.oss_rodzaj IN ({znaki}) "
        f"AND f.status IN ({','.join('?' * len(STATUSY_WYSTAWIONE))}) "
        "AND substr(f.data_sprzedazy, 1, 4) = ?"
    )
    parametry: list[object] = [*RODZAJE_PROGOWE, *STATUSY_WYSTAWIONE, f"{rok:04d}"]
    if do is not None:
        zapytanie += " AND f.data_sprzedazy <= ?"
        parametry.append(do.isoformat())
    suma = Decimal("0")
    for _data, waluta, kurs, netto in conn.execute(zapytanie, parametry).fetchall():
        suma += wartosc_pln(
            Decimal(netto), waluta, None if kurs is None else Decimal(kurs)
        )
    return suma


def okres_viu_do(rok: int, kwartal: int) -> str:
    """Okres wpisu w rejestrze złożeń w postaci RRRR-MM: ostatni miesiąc kwartału."""
    return koniec_kwartalu(rok, kwartal).strftime("%Y-%m")


def stan(conn: sqlite3.Connection, na_dzien: date) -> Stan:
    """Próg i sumy na dzień: podstawa komunikatu w skrzynce i w `oss stan`."""
    return Stan(
        rejestracja=rejestracja(conn),
        prog_pln=prog_pln_na_dzien(na_dzien),
        suma_poprzedni_rok=_suma_progowa_pln(conn, na_dzien.year - 1),
        suma_biezacy_rok=_suma_progowa_pln(conn, na_dzien.year, do=na_dzien),
    )


def sprawdz_sprzedaz(conn: sqlite3.Connection, dane: DaneFaktury) -> None:
    """Odmowa przed rezerwacją numeru, zanim faktura wyjdzie do KSeF (AGENTS, reguła 8).

    Przepisy: art. 22a i 28k (próg i wybór), art. 130a-130b (procedura, rejestracja).
    Zwykła sprzedaż krajowa i sprzedaż poniżej progu bez rejestracji przechodzą bez zmian."""
    oznaczone = [p for p in dane.pozycje if p.oss is not None]
    nabywca = dane.nabywca
    if dane.korekta is not None and oznaczone:
        raise OssError(
            "Korekta sprzedaży w procedurze OSS nie jest obsługiwana: korektę wystaw poza "
            "programem albo wpisz zmianę w VIU-DO.",
            kod="oss.korekta",
        )
    if czy_konsument_z_ue(nabywca.kod_kraju, nabywca.rodzaj_id, KRAJE_UE):
        for numer, pozycja in enumerate(dane.pozycje, start=1):
            if pozycja.oss is None:
                raise OssError(
                    f"Pozycja {numer}: brak oznaczenia OSS (wsto, tbe albo poza_oss) dla konsumenta "
                    f"z {nabywca.kod_kraju}. Program nie zgaduje rodzaju sprzedaży.",
                    kod="oss.pozycja_bez_oznaczenia",
                )
    elif oznaczone:
        raise OssError(
            "Oznaczenie OSS dotyczy wyłącznie konsumenta z innego państwa UE bez numeru identyfikacyjnego.",
            kod="oss.nabywca_nie_konsument",
        )
    if not oznaczone:
        return
    for numer, pozycja in enumerate(dane.pozycje, start=1):
        if pozycja.oss is not None and pozycja.oss.rodzaj == RODZAJ_POZA_OSS and (
            pozycja.oss.stawka_panstwa is not None or pozycja.oss.zrodlo is not None
        ):
            raise OssError(
                f"Pozycja {numer}: stawka państwa i źródło są tylko przy WSTO albo TBE, nie przy poza_oss.",
                kod="oss.stawka_przy_poza_oss",
            )
    progowe: list[tuple[int, PozycjaFaktury, OssPozycja]] = []
    for numer, pozycja in enumerate(dane.pozycje, start=1):
        if pozycja.oss is not None and pozycja.oss.rodzaj in RODZAJE_PROGOWE:
            progowe.append((numer, pozycja, pozycja.oss))
    if not progowe:
        return
    kurs = dane.kurs.kurs if dane.kurs is not None else None
    try:
        wartosc = sum(
            (wartosc_pln(p.wartosc_netto, dane.waluta, kurs) for _n, p, _o in progowe),
            Decimal("0"),
        )
    except ValueError as blad:
        raise OssError(str(blad), kod="oss.waluta") from blad
    dzien = dane.data_sprzedazy
    zagraniczna = cel_zagraniczny(
        prog_pln=prog_pln_na_dzien(dzien),
        suma_poprzedni_rok=_suma_progowa_pln(conn, dzien.year - 1),
        suma_biezacy_do_dostawy=_suma_progowa_pln(conn, dzien.year, do=dzien) + zaokr(wartosc),
        rejestracja=rejestracja(conn),
        data_sprzedazy=dzien,
    )
    if not zagraniczna:
        for numer, pozycja, oss in progowe:
            if oss.stawka_panstwa is not None or oss.zrodlo is not None:
                raise OssError(
                    f"Pozycja {numer}: stawka państwa przy sprzedaży opodatkowanej w Polsce. "
                    "Próg nie przekroczony i brak zgłoszenia OSS, więc sprzedaż idzie wg stawki krajowej; "
                    "stawki państwa nie wpisuje się przy takiej sprzedaży.",
                    kod="oss.stawka_przy_sprzedazy_krajowej",
                )
        return
    # Brak zgłoszenia OSS nie blokuje faktury: po przekroczeniu progu sprzedaż i tak idzie w kraju
    # konsumenta (art. 22a ust. 2 ustawy o VAT), a rozliczyć ją można też poza OSS. Odmowa dotyczy
    # tylko tego, czego program nie może policzyć: stawki państwa i jej źródła.
    for numer, pozycja, oss in progowe:
        if oss.stawka_panstwa is None:
            raise OssError(
                f"Pozycja {numer}: brak stawki VAT państwa konsumenta ({nabywca.kod_kraju}). "
                "Wpisz stawkę ze źródłem przy pozycji; program nie przyjmuje wartości domyślnej.",
                kod="oss.brak_stawki_panstwa",
            )
        if oss.zrodlo is None:
            raise OssError(
                f"Pozycja {numer}: stawka {oss.stawka_panstwa}% bez źródła. Wpisz, skąd ją wzięto.",
                kod="oss.brak_zrodla_stawki",
            )
        if pozycja.stawka_vat != STAWKA_VAT_POZA_KRAJEM:
            raise OssError(
                f"Pozycja {numer}: w sprzedaży w kraju konsumenta stawka VAT PL to "
                f"{STAWKA_VAT_POZA_KRAJEM!r} (podatek należy się za granicą), nie {pozycja.stawka_vat!r}.",
                kod="oss.stawka_vat_pl",
            )


def deklaracja(conn: sqlite3.Connection, rok: int, kwartal: int) -> Deklaracja:
    """Zestawienie VIU-DO za kwartał: per państwo konsumenta i stawka, netto i VAT w euro.

    Liczą się pozycje WSTO/TBE z kodem `np I` i wpisaną stawką państwa, czyli sprzedaż
    opodatkowana za granicą. Kwoty w złotych przelicza się kursem EBC z ostatniego dnia kwartału
    (art. 130c ust. 7). Zaokrąglenie raz na grupę (art. 130c ust. 4 pkt 2), nie na pozycję."""
    koniec = koniec_kwartalu(rok, kwartal)
    poczatek = date(rok, koniec.month - 2, 1)
    znaki = ",".join("?" * len(STATUSY_WYSTAWIONE))
    wiersze_bazy = conn.execute(
        "SELECT f.waluta, f.kurs_nbp, f.nabywca_kod_kraju, p.oss_stawka_panstwa, p.wartosc_netto "
        "FROM pozycja_faktury_sprzedazy AS p "
        "JOIN faktura_sprzedazy AS f ON f.id = p.faktura_id "
        f"WHERE p.oss_rodzaj IN ({','.join('?' * len(RODZAJE_PROGOWE))}) "
        "AND p.stawka_vat = ? AND p.oss_stawka_panstwa IS NOT NULL "
        f"AND f.status IN ({znaki}) AND f.data_sprzedazy BETWEEN ? AND ?",
        [*RODZAJE_PROGOWE, STAWKA_VAT_POZA_KRAJEM, *STATUSY_WYSTAWIONE,
         poczatek.isoformat(), koniec.isoformat()],
    ).fetchall()
    kurs_ebc = None
    if any(waluta == "PLN" for waluta, *_ in wiersze_bazy):
        kurs_ebc = kurs_ebc_na_koniec(conn, koniec)
    grupy: dict[tuple[str, Decimal], list[Decimal]] = {}
    for waluta, _kurs_nbp, kraj, stawka_txt, netto_txt in wiersze_bazy:
        stawka = Decimal(stawka_txt)
        netto_eur = w_euro(Decimal(netto_txt), waluta, kurs_ebc)
        grupa = grupy.setdefault((kraj, stawka), [Decimal("0"), Decimal("0")])
        grupa[0] += netto_eur
        grupa[1] += netto_eur * stawka / Decimal("100")
    wiersze = tuple(
        WierszDeklaracji(kraj=kraj, stawka=stawka, netto_eur=zaokr(netto), vat_eur=zaokr(vat))
        for (kraj, stawka), (netto, vat) in sorted(grupy.items())
    )
    return Deklaracja(
        rok=rok,
        kwartal=kwartal,
        koniec=koniec,
        kurs_ebc_pln=kurs_ebc,
        wiersze=wiersze,
        vat_ogolem=sum((w.vat_eur for w in wiersze), Decimal("0")),
    )
