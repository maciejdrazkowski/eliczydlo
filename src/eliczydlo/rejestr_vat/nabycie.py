"""Nabycie towarów z państwa UE (WNT), import towarów rozliczany w deklaracji
(art. 33a ustawy o VAT) i dowody wywozu dla dostaw ze stawką 0 %.

Wiersz nabycia powstaje z ręcznie wpisanych danych dokumentu (faktura dostawcy
z UE, zgłoszenie celne): program nie ma źródła tych dokumentów w KSeF. Każdy
wiersz wpisuje się po obu stronach rejestru VAT: sprzedażowej (K_23/K_24 dla
WNT, K_25/K_26 dla importu) i zakupowej (K_42/K_43, prawo do odliczenia pełne).
Oba wiersze czyta `jpk.dane` z tej samej tabeli, więc kwoty nie mogą się
rozjechać.

Moduł niczego nie zgaduje: brak kursu NBP i tabeli, numeru VAT UE dostawcy
z WNT, stawki spoza 23/8/5 albo dowodu wywozu to odmowa z komunikatem.
Kurs dla waluty obcej podaje użytkownik (z tabeli A z dnia poprzedzającego
obowiązek, art. 31a ustawy o VAT); program nie ma dostępu do NBP.

Dowód wywozu: stawka 0 % dla WDT albo eksportu wymaga dowodu zapisanego przed
terminem złożenia deklaracji za okres dostawy (art. 42 ust. 1 pkt 2, art. 41
ust. 6 ustawy o VAT). Bez dowodu w tym terminie JPK za okres nie zawiera
stawki 0 % i program odmawia jego wygenerowania.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from eliczydlo.bledy import NieprawidloweDaneError, VatJpkError
from eliczydlo.core.transakcja import transakcja
from eliczydlo.faktury.model import STAWKI_Z_VAT
from eliczydlo.podatki.momenty import obowiazek_wdt, okres_miesieczny
from eliczydlo.rejestr_vat.import_uslug import klasyfikuj_dostawce
from eliczydlo.terminarz.model import przesun_na_dzien_roboczy

RodzajNabycia = Literal["WNT", "IMP"]
RodzajDowodu = Literal["WDT", "EKS"]

#: Stawka 0 % wymagająca dowodu, po rodzaju dowodu (stawki faktury sprzedaży).
_STAWKA_DOWODU: dict[str, str] = {"WDT": "0 WDT", "EKS": "0 EX"}

#: Dzień 25. następnego miesiąca: termin złożenia deklaracji VAT za okres
#: miesięczny i za kwartał (art. 103 ust. 1 i 2 ustawy o VAT).
DZIEN_DEKLARACJI_VAT = 25

_GROSZ = Decimal("0.01")
_STO = Decimal("100")
_TABELA_NBP = re.compile(r"\d{1,3}/A/NBP/\d{4}")
_KOD_WALUTY = re.compile(r"[A-Z]{3}")

#: Wartość w kolumnie `nr_kontrahenta` importu: zgłoszenie celne nie niesie
#: numeru identyfikacyjnego dostawcy, a pole w JPK jest wymagane.
NR_KONTRAHENTA_IMPORTU = "BRAK"


@dataclass(frozen=True)
class WynikNabycia:
    id: int
    okres: str
    netto_pln: Decimal
    podatek_pln: Decimal


@dataclass(frozen=True)
class WierszNabycia:
    """Wiersz `rejestr_vat_nabycie_towarow` odczytany do JPK i VAT-UE."""

    id: int
    okres: str
    rodzaj: str
    kod_kraju_tin: str | None
    nr_kontrahenta: str
    nazwa_kontrahenta: str
    dowod: str
    data_wystawienia: str
    netto_pln: Decimal
    podatek_pln: Decimal


def _zaokr(kwota: Decimal) -> Decimal:
    return kwota.quantize(_GROSZ, rounding=ROUND_HALF_UP)


def _stawka(stawka_vat: str) -> Decimal:
    if stawka_vat not in STAWKI_Z_VAT:
        raise NieprawidloweDaneError(
            f"Stawka {stawka_vat!r} nie jest stawką podstawową ani obniżoną: wpisz 23, 8 albo 5 "
            "(stawka wynika z rodzaju towaru).",
            kod="rejestr_vat.nabycie_stawka",
        )
    return Decimal(stawka_vat)


def _netto_pln(
    kwota: Decimal, waluta: str, kurs: Decimal | None, tabela_nbp: str | None
) -> Decimal:
    if kwota <= 0:
        raise NieprawidloweDaneError("Kwota netto musi być większa od zera.", kod="rejestr_vat.nabycie_kwota")
    kod = (waluta or "").strip().upper()
    if kod == "PLN":
        if kurs is not None or tabela_nbp is not None:
            raise NieprawidloweDaneError(
                "Dokument w PLN nie ma kursu ani tabeli NBP: usuń je albo popraw walutę.",
                kod="rejestr_vat.nabycie_kurs",
            )
        return _zaokr(kwota)
    if not _KOD_WALUTY.fullmatch(kod):
        raise NieprawidloweDaneError(
            f"Waluta {waluta!r} to nie trzyliterowy kod ISO (np. EUR).", kod="rejestr_vat.nabycie_kurs"
        )
    if kurs is None or tabela_nbp is None:
        raise NieprawidloweDaneError(
            f"Dokument w {kod} wymaga kursu średniego NBP i numeru tabeli A z dnia poprzedzającego "
            "obowiązek (np. 4,3000 i 173/A/NBP/2026). Program nie ma dostępu do NBP i kursu "
            "nie zgaduje.",
            kod="rejestr_vat.nabycie_kurs",
        )
    if kurs <= 0:
        raise NieprawidloweDaneError("Kurs NBP musi być większy od zera.", kod="rejestr_vat.nabycie_kurs")
    if not _TABELA_NBP.fullmatch(tabela_nbp):
        raise NieprawidloweDaneError(
            f"Numer tabeli NBP {tabela_nbp!r} nie ma postaci „173/A/NBP/2026”.",
            kod="rejestr_vat.nabycie_kurs",
        )
    return _zaokr(kwota * kurs)


def _zapisz(
    conn: sqlite3.Connection,
    *,
    rodzaj: RodzajNabycia,
    kod_kraju_tin: str | None,
    nr_kontrahenta: str,
    nazwa_kontrahenta: str,
    dowod: str,
    data_wystawienia: date,
    data_obowiazku: date,
    waluta: str,
    kwota: Decimal,
    stawka_vat: str,
    kurs: Decimal | None,
    tabela_nbp: str | None,
) -> WynikNabycia:
    nazwa = (nazwa_kontrahenta or "").strip()
    if not nazwa:
        raise NieprawidloweDaneError("Podaj nazwę kontrahenta.", kod="rejestr_vat.nabycie_dane")
    dowod_n = (dowod or "").strip()
    if not dowod_n:
        raise NieprawidloweDaneError("Podaj numer dokumentu.", kod="rejestr_vat.nabycie_dane")
    stawka = _stawka(stawka_vat)
    netto = _netto_pln(kwota, waluta, kurs, tabela_nbp)
    podatek = _zaokr(netto * stawka / _STO)
    okres = okres_miesieczny(data_obowiazku)
    kod_waluty = waluta.strip().upper()

    with transakcja(conn):
        try:
            cur = conn.execute(
                """
                INSERT INTO rejestr_vat_nabycie_towarow (
                    okres, rodzaj, kod_kraju_tin, nr_kontrahenta, nazwa_kontrahenta, dowod,
                    data_wystawienia, data_obowiazku, waluta, kwota_waluty, kurs, tabela_nbp,
                    netto_pln, stawka_vat, podatek_pln
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    okres, rodzaj, kod_kraju_tin, nr_kontrahenta, nazwa, dowod_n,
                    data_wystawienia.isoformat(), data_obowiazku.isoformat(), kod_waluty,
                    str(kwota), str(kurs) if kurs is not None else None, tabela_nbp,
                    str(netto), stawka_vat, str(podatek),
                ),
            )
        except sqlite3.IntegrityError as blad:
            raise NieprawidloweDaneError(
                f"Dokument {dowod_n} od kontrahenta {nr_kontrahenta} jest już w rejestrze nabyć. "
                "Drugi raz go nie dodaję.",
                kod="rejestr_vat.nabycie_duplikat",
            ) from blad
    return WynikNabycia(id=cur.lastrowid or 0, okres=okres, netto_pln=netto, podatek_pln=podatek)


def zapisz_wnt(
    conn: sqlite3.Connection,
    *,
    dowod: str,
    nazwa_dostawcy: str,
    kraj_dostawcy: str,
    nr_vat_dostawcy: str,
    data_dostawy: date,
    data_wystawienia: date,
    waluta: str,
    kwota: Decimal,
    stawka_vat: str,
    kurs: Decimal | None = None,
    tabela_nbp: str | None = None,
) -> WynikNabycia:
    """WNT: nabycie towaru od dostawcy z innego państwa UE (art. 9 ust. 1 i art. 10
    ustawy o VAT). Obowiązek podatkowy: z chwilą wystawienia faktury, najpóźniej
    15. dnia miesiąca następującego po miesiącu dostawy (art. 20 ust. 5 ustawy o VAT).

    Dostawca musi mieć numer VAT UE z przedrostkiem kraju; bez niego nie ma WNT,
    więc odmowa (nie wybiera się za użytkownika, czy to podatnik)."""
    dostawca = klasyfikuj_dostawce(kraj_dostawcy, nr_vat_dostawcy)
    if not dostawca.z_ue:
        raise NieprawidloweDaneError(
            f"WNT wymaga dostawcy z państwa UE z numerem VAT UE, a kraj {dostawca.kraj} nie jest "
            "takim państwem. Dostawa z kraju spoza UE to import towarów (art. 33a), nie WNT.",
            kod="rejestr_vat.nabycie_wnt_kraj",
        )
    return _zapisz(
        conn,
        rodzaj="WNT",
        kod_kraju_tin=dostawca.kod_kraju_tin,
        nr_kontrahenta=dostawca.nr_bez_kodu,
        nazwa_kontrahenta=nazwa_dostawcy,
        dowod=dowod,
        data_wystawienia=data_wystawienia,
        data_obowiazku=obowiazek_wdt(data_dostawy, data_wystawienia),
        waluta=waluta,
        kwota=kwota,
        stawka_vat=stawka_vat,
        kurs=kurs,
        tabela_nbp=tabela_nbp,
    )


def zapisz_import(
    conn: sqlite3.Connection,
    *,
    dowod: str,
    nazwa_dostawcy: str,
    data_dopuszczenia: date,
    waluta: str,
    kwota: Decimal,
    stawka_vat: str,
    kurs: Decimal | None = None,
    tabela_nbp: str | None = None,
) -> WynikNabycia:
    """Import towarów rozliczany w deklaracji (art. 33a ust. 1 ustawy o VAT).

    `kwota` to podstawa opodatkowania z dokumentu celnego (wartość celna z cłem),
    `dowod` to numer zgłoszenia celnego. Okres rozliczenia wynika z dnia
    dopuszczenia towaru, a ten dzień wpisuje użytkownik z dokumentu celnego."""
    return _zapisz(
        conn,
        rodzaj="IMP",
        kod_kraju_tin=None,
        nr_kontrahenta=NR_KONTRAHENTA_IMPORTU,
        nazwa_kontrahenta=nazwa_dostawcy,
        dowod=dowod,
        data_wystawienia=data_dopuszczenia,
        data_obowiazku=data_dopuszczenia,
        waluta=waluta,
        kwota=kwota,
        stawka_vat=stawka_vat,
        kurs=kurs,
        tabela_nbp=tabela_nbp,
    )


def wiersze_okresu(conn: sqlite3.Connection, okres: str) -> tuple[WierszNabycia, ...]:
    """Nabycia z obowiązkiem w `okres` ('RRRR-MM'), w kolejności zapisu."""
    wiersze = conn.execute(
        "SELECT id, okres, rodzaj, kod_kraju_tin, nr_kontrahenta, nazwa_kontrahenta, dowod, "
        "data_wystawienia, netto_pln, podatek_pln "
        "FROM rejestr_vat_nabycie_towarow WHERE okres = ? ORDER BY id",
        (okres,),
    ).fetchall()
    return tuple(
        WierszNabycia(
            id=w[0],
            okres=w[1],
            rodzaj=w[2],
            kod_kraju_tin=w[3],
            nr_kontrahenta=w[4],
            nazwa_kontrahenta=w[5],
            dowod=w[6],
            data_wystawienia=w[7],
            netto_pln=Decimal(w[8]),
            podatek_pln=Decimal(w[9]),
        )
        for w in wiersze
    )


def zapisz_dowod(
    conn: sqlite3.Connection,
    *,
    faktura_sprzedazy_id: int,
    rodzaj: RodzajDowodu,
    data_otrzymania: date,
    dokument: str,
) -> int:
    """Zapisuje dowód wywozu dla faktury z WDT (`rodzaj='WDT'`) albo eksportu
    (`rodzaj='EKS'`). Dowód dotyczy wyłącznie faktury z odpowiednią stawką 0 %."""
    opis = (dokument or "").strip()
    if not opis:
        raise NieprawidloweDaneError(
            "Podaj opis dowodu (np. numer CMR, MRN albo potwierdzenie wywozu).",
            kod="rejestr_vat.dowod_dane",
        )
    if rodzaj not in _STAWKA_DOWODU:
        raise NieprawidloweDaneError(f"Nieznany rodzaj dowodu {rodzaj!r}.", kod="rejestr_vat.dowod_dane")
    if conn.execute("SELECT 1 FROM faktura_sprzedazy WHERE id = ?", (faktura_sprzedazy_id,)).fetchone() is None:
        raise NieprawidloweDaneError(
            f"Brak faktury sprzedaży id={faktura_sprzedazy_id}.", kod="rejestr_vat.dowod_faktura"
        )
    stawki = {
        w[0]
        for w in conn.execute(
            "SELECT stawka_vat FROM pozycja_faktury_sprzedazy WHERE faktura_id = ?",
            (faktura_sprzedazy_id,),
        ).fetchall()
    }
    if _STAWKA_DOWODU[rodzaj] not in stawki:
        raise NieprawidloweDaneError(
            f"Faktura id={faktura_sprzedazy_id} nie ma stawki {_STAWKA_DOWODU[rodzaj]}: dowód "
            f"{rodzaj} dotyczy tylko takiej dostawy.",
            kod="rejestr_vat.dowod_stawka",
        )
    with transakcja(conn):
        try:
            cur = conn.execute(
                "INSERT INTO dowod_wdt_eksportu (faktura_sprzedazy_id, rodzaj, data_otrzymania, dokument) "
                "VALUES (?, ?, ?, ?)",
                (faktura_sprzedazy_id, rodzaj, data_otrzymania.isoformat(), opis),
            )
        except sqlite3.IntegrityError as blad:
            raise NieprawidloweDaneError(
                f"Faktura id={faktura_sprzedazy_id} ma już dowód wywozu. Drugi nie wchodzi.",
                kod="rejestr_vat.dowod_duplikat",
            ) from blad
    return cur.lastrowid or 0


def termin_deklaracji(okres_konca: str) -> date:
    """Termin złożenia deklaracji VAT za okres kończący się w miesiącu `okres_konca`
    ('RRRR-MM'): 25. dnia następnego miesiąca, przesunięty na dzień roboczy."""
    rok, miesiac = int(okres_konca[:4]), int(okres_konca[5:7])
    rok_n, miesiac_n = (rok + 1, 1) if miesiac == 12 else (rok, miesiac + 1)
    return przesun_na_dzien_roboczy(date(rok_n, miesiac_n, DZIEN_DEKLARACJI_VAT))


def sprawdz_dowody_zerowe(conn: sqlite3.Connection, okresy: tuple[str, ...], termin: date) -> None:
    """Odmowa, gdy WDT albo eksport w `okresy` ma stawkę 0 % bez dowodu wywozu
    zapisanego do `termin` (włącznie). Jedna odmowa na pierwszą taką fakturę."""
    if not okresy:
        return
    znaki = ",".join("?" * len(okresy))
    wiersze = conn.execute(
        "SELECT w.faktura_sprzedazy_id, w.dowod_sprzedazy, w.okres, w.k_21, w.k_22, "
        "d.rodzaj, d.data_otrzymania "
        "FROM rejestr_vat_sprzedaz w "
        "LEFT JOIN dowod_wdt_eksportu d ON d.faktura_sprzedazy_id = w.faktura_sprzedazy_id "
        f"WHERE w.okres IN ({znaki}) AND (w.k_21 IS NOT NULL OR w.k_22 IS NOT NULL) "
        "ORDER BY w.faktura_sprzedazy_id",
        okresy,
    ).fetchall()
    for _faktura_id, dowod_sprzedazy, okres, k_21, _k_22, rodzaj_dowodu, data_dowodu in wiersze:
        wymagany = "WDT" if k_21 is not None else "EKS"
        opis = "wewnątrzwspólnotowej dostawy" if wymagany == "WDT" else "eksportu"
        if rodzaj_dowodu != wymagany or data_dowodu is None:
            raise VatJpkError(
                f"Faktura {dowod_sprzedazy} za {okres} ma stawkę 0 % z {opis}, a program nie ma "
                f"dowodu wywozu. Bez dowodu zapisanego do {termin.strftime('%d.%m.%Y')} stawka "
                "0 % nie wchodzi do deklaracji za ten okres (art. 42 ust. 1 pkt 2 i art. 41 ust. 6 "
                "ustawy o VAT). Zapisz dowód wywozu: `rejestr-vat dowod-wdt`.",
                kod="rejestr_vat.dowod_brak",
            )
        if date.fromisoformat(data_dowodu) > termin:
            raise VatJpkError(
                f"Faktura {dowod_sprzedazy} za {okres}: dowód wywozu z {data_dowodu} przyszedł po "
                f"terminie deklaracji {termin.strftime('%d.%m.%Y')}, więc stawka 0 % nie wchodzi "
                "do tej deklaracji (art. 42 ust. 1 pkt 2 i art. 41 ust. 6 ustawy o VAT).",
                kod="rejestr_vat.dowod_po_terminie",
            )
