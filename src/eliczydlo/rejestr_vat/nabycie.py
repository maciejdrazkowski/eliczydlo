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

Dowód wywozu: dostawa WDT albo eksportu wykazywana jest ze stawką 0 % w okresie,
w którym dowód przyszedł przed terminem deklaracji za ten okres (art. 42 ust. 1 pkt 2,
art. 41 ust. 6 ustawy o VAT). Bez dowodu przechodzi do okresu następnego (art. 42 ust. 12,
art. 41 ust. 7), a gdy dowodu nie ma także tam, wykazuje się ją ze stawką krajową.
JPK za okres powstaje zawsze; pozycje, których nie wolno wykazać, nie wchodzą do niego.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core.transakcja import transakcja
from eliczydlo.faktury.model import KLUCZE_STAWEK_VAT
from eliczydlo.podatki import profil as podatki_profil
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


#: Stawki, z których liczy się VAT od nabycia: 23 i 8 z rejestru reguł, 5 jako stała (patrz
#: `faktury.model.procent_stawki`).
_STAWKI_Z_VAT = (*KLUCZE_STAWEK_VAT, "5")


def _stawka(stawka_vat: str) -> Decimal:
    if stawka_vat not in _STAWKI_Z_VAT:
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


def _przesun_okres(okres: str, miesiecy: int) -> str:
    """'RRRR-MM' przesunięty o `miesiecy` miesięcy."""
    indeks = int(okres[:4]) * 12 + int(okres[5:7]) - 1 + miesiecy
    return f"{indeks // 12:04d}-{indeks % 12 + 1:02d}"


def _koniec_kwartalu(okres: str) -> str:
    return _przesun_okres(okres, (3 - int(okres[5:7]) % 3) % 3)


def _okres_pierwszy(okres: str, *, kwartalny: bool) -> str:
    """Okres deklaracji, w którym dostawa z dowodem wywozu może wypaść po raz pierwszy."""
    return _koniec_kwartalu(okres) if kwartalny else okres


@dataclass(frozen=True)
class Wykazanie:
    """Okres deklaracji, w którym dostawa z dowodem wywozu trafia do JPK, i jej stawka."""

    okres: str
    #: True: stawka 0 %, bo dowód przyszedł przed terminem tego okresu. False: stawka krajowa.
    zerowa: bool


def wykazanie(rodzaj: str, okres_obowiazku: str, *, kwartalny: bool, dowod: date | None) -> Wykazanie:
    """Gdzie i z jaką stawką wykazać WDT (`rodzaj='WDT'`) albo eksport (`'EKS'`).

    Dowód przed terminem deklaracji za okres powstania obowiązku daje 0 % w tym okresie.
    Bez niego dostawa przechodzi do okresu następnego: dla WDT przy okresie miesięcznym do
    kolejnego po następnym (art. 42 ust. 12 pkt 2 ustawy o VAT), w pozostałych przypadkach do
    następnego (art. 42 ust. 12 pkt 1 i art. 41 ust. 7). Tam dowód przed terminem tego okresu
    daje 0 %, a brak dowodu stawkę krajową (art. 41 ust. 7a, art. 42 ust. 12). Stawki krajowej
    program nie zna: podaje ją człowiek, a bez niej pozycja nie wchodzi do JPK.
    """
    okres0 = _okres_pierwszy(okres_obowiazku, kwartalny=kwartalny)
    if dowod is not None and dowod <= termin_deklaracji(okres0):
        return Wykazanie(okres=okres0, zerowa=True)
    if kwartalny:
        skok = 3
    else:
        skok = 2 if rodzaj == "WDT" else 1
    okres_nastepny = _przesun_okres(okres0, skok)
    zerowa = dowod is not None and dowod <= termin_deklaracji(okres_nastepny)
    return Wykazanie(okres=okres_nastepny, zerowa=zerowa)


def okres_korekty(rodzaj: str, okres_obowiazku: str, *, kwartalny: bool, dowod: date) -> str:
    """Okres, w którym można wykazać 0 % korektą, gdy dowód przyszedł po terminie.

    WDT wraca do okresu powstania obowiązku (art. 42 ust. 12a ustawy o VAT), eksport do
    okresu otrzymania dowodu (art. 41 ust. 9).
    """
    okres = okres_obowiazku if rodzaj == "WDT" else dowod.isoformat()[:7]
    return _koniec_kwartalu(okres) if kwartalny else okres
#: Kolumny K stawki krajowej po stawce: (podstawa, podatek), jak w `SprzedazWiersz`.
_KOLUMNY_KRAJOWE: dict[str, tuple[str, str]] = {
    "23": ("k_19", "k_20"),
    "8": ("k_17", "k_18"),
    "5": ("k_15", "k_16"),
}

#: Wiersze rejestru z dostaw WDT albo eksportu (k_21 albo k_22), z dowodem wywozu i stawką krajową.
_SQL_WYWOZY = """
SELECT w.*, f.nabywca_kod_kraju, f.nabywca_rodzaj_id,
       d.rodzaj AS rodzaj_dowodu, d.data_otrzymania, s.stawka_vat AS stawka_krajowa
FROM rejestr_vat_sprzedaz w
LEFT JOIN faktura_sprzedazy f ON f.id = w.faktura_sprzedazy_id
LEFT JOIN dowod_wdt_eksportu d ON d.faktura_sprzedazy_id = w.faktura_sprzedazy_id
LEFT JOIN stawka_krajowa_wywozu s ON s.faktura_sprzedazy_id = w.faktura_sprzedazy_id
WHERE w.okres BETWEEN ? AND ? AND (w.k_21 IS NOT NULL OR w.k_22 IS NOT NULL)
  AND f.koryguje_fakture_id IS NULL
ORDER BY w.faktura_sprzedazy_id
"""


def okres_kwartalny(conn: sqlite3.Connection, okres: str) -> bool:
    """Czy za `okres` podatnik składa JPK_V7K (metoda z profilu, art. 99 ust. 2 i 3 ustawy o VAT)."""
    return podatki_profil.jpk_kwartalny(conn, okres, date.min) is True


def _wywozy(conn: sqlite3.Connection, od: str, do: str) -> list[sqlite3.Row]:
    conn.row_factory = sqlite3.Row
    return conn.execute(_SQL_WYWOZY, (od, do)).fetchall()


def _rodzaj_wiersza(w: sqlite3.Row) -> RodzajDowodu:
    return "WDT" if w["k_21"] is not None else "EKS"


def _dowod_z_wiersza(w: sqlite3.Row, rodzaj: str) -> date | None:
    if w["rodzaj_dowodu"] != rodzaj or w["data_otrzymania"] is None:
        return None
    return date.fromisoformat(w["data_otrzymania"])


def wywoz_do_okresu(
    conn: sqlite3.Connection, okres: str, *, kwartalny: bool, zlozona: bool = False
) -> tuple[tuple[tuple[sqlite3.Row, dict[str, Decimal]], ...], tuple[str, ...]]:
    """Dostawy WDT i eksportu wykazane w `okres`, z kwotami K do ewidencji, oraz odmowy pozycji.

    Pozycja, która wypada ze stawką krajową, a nie ma wpisanej stawki, nie wchodzi do JPK.
    Odmowa dotyczy tylko tej pozycji; komunikat mówi, jak ją uzupełnić.

    `zlozona`: JPK za `okres` jest już złożony. Wtedy WDT z dowodem po terminie wchodzi
    do korekty za okres powstania obowiązku ze stawką 0 % (art. 42 ust. 12a ustawy o VAT).
    Przed złożeniem takiej pozycji w okresie nie ma: JPK za `okres` powstaje bez niej.
    """
    wiersze: list[tuple[sqlite3.Row, dict[str, Decimal]]] = []
    odmowy: list[str] = []
    for w in _wywozy(conn, _przesun_okres(okres, -5), okres):
        rodzaj = _rodzaj_wiersza(w)
        kolumna = "k_21" if rodzaj == "WDT" else "k_22"
        dowod = _dowod_z_wiersza(w, rodzaj)
        wyk = wykazanie(rodzaj, w["okres"], kwartalny=kwartalny, dowod=dowod)
        if wyk.okres != okres:
            if (
                zlozona
                and rodzaj == "WDT"
                and dowod is not None
                and not wyk.zerowa
                and okres_korekty(rodzaj, w["okres"], kwartalny=kwartalny, dowod=dowod) == okres
            ):
                wiersze.append((w, {kolumna: Decimal(w[kolumna])}))
            continue
        netto = Decimal(w[kolumna])
        if wyk.zerowa:
            wiersze.append((w, {kolumna: netto}))
            continue
        stawka = w["stawka_krajowa"]
        if stawka is None:
            odmowy.append(
                f"Faktura {w['dowod_sprzedazy']} ({rodzaj}) idzie do JPK za {okres} ze stawką krajową, "
                "a program nie ma stawki dla tego towaru. Pozycja nie wchodzi do JPK, dopóki jej nie wpiszesz: "
                f"rejestr-vat stawka-krajowa --faktura {w['faktura_sprzedazy_id']} --stawka 23|8|5."
            )
            continue
        kol_podstawa, kol_podatek = _KOLUMNY_KRAJOWE[stawka]
        wiersze.append((w, {kol_podstawa: netto, kol_podatek: _zaokr(netto * Decimal(stawka) / _STO)}))
    return tuple(wiersze), tuple(odmowy)


@dataclass(frozen=True)
class BrakWywozu:
    """Pozycja skrzynki o dostawie WDT albo eksportu, której dowodu albo stawki brakuje."""

    faktura_sprzedazy_id: int
    #: 'brak_dowodu' (0 % jeszcze możliwe do terminu), 'korekta' (dowód po terminie),
    #: 'brak_stawki' (JPK wykazuje ze stawką krajową, a stawki nie ma).
    rodzaj_pozycji: str
    termin: date | None
    komunikat: str
    naprawa: str


def brakujace_wywozu(conn: sqlite3.Connection, dzisiaj: date) -> tuple[BrakWywozu, ...]:
    """Brak dowodu wywozu z terminem, dowód po terminie (korekta) i brak stawki krajowej."""
    pozycje: list[BrakWywozu] = []
    for w in _wywozy(conn, "0000-00", "9999-12"):
        rodzaj = _rodzaj_wiersza(w)
        okres = w["okres"]
        fid = w["faktura_sprzedazy_id"]
        numer = w["dowod_sprzedazy"]
        kwartalny = okres_kwartalny(conn, okres)
        dowod = _dowod_z_wiersza(w, rodzaj)
        wyk = wykazanie(rodzaj, okres, kwartalny=kwartalny, dowod=dowod)
        if dowod is None:
            termin_pierwszy = termin_deklaracji(_okres_pierwszy(okres, kwartalny=kwartalny))
            termin = termin_pierwszy if dzisiaj <= termin_pierwszy else termin_deklaracji(wyk.okres)
            if dzisiaj <= termin:
                pozycje.append(
                    BrakWywozu(
                        fid,
                        "brak_dowodu",
                        termin,
                        f"Brak dowodu wywozu dla faktury {numer} ({okres}), a dowód przyjęty do terminu "
                        f"{termin:%d.%m.%Y} daje stawkę 0 %.",
                        f"rejestr-vat dowod-wdt --faktura {fid} --rodzaj {rodzaj} --data-otrzymania RRRR-MM-DD "
                        "--dokument NUMER",
                    )
                )
        elif not wyk.zerowa:
            korekta = okres_korekty(rodzaj, okres, kwartalny=kwartalny, dowod=dowod)
            if rodzaj == "WDT":
                komunikat = (
                    f"Dowód wywozu dla faktury {numer} przyszedł po terminie, więc JPK za {wyk.okres} "
                    f"wykazuje stawkę krajową. Stawkę 0 % wykazuje się w korekcie JPK za {korekta} "
                    "(art. 42 ust. 12a ustawy o VAT), gdy JPK za ten okres jest już złożony. "
                    f"Stawki krajowej za {wyk.okres} program nie koryguje."
                )
                naprawa = (
                    f"jpk {'v7k' if kwartalny else 'v7m'} --okres {korekta} --uzasadnienie TEKST"
                )
            else:
                komunikat = (
                    f"Dowód wywozu dla faktury {numer} przyszedł po terminie. Korektę podatku należnego "
                    f"wykazuje się za {korekta}, w okresie otrzymania dowodu (art. 41 ust. 9 ustawy "
                    "o VAT); program tej korekty nie wykazuje."
                )
                naprawa = f"korekta podatku należnego za {korekta} (wykonaj ręcznie)"
            pozycje.append(BrakWywozu(fid, "korekta", None, komunikat, naprawa))
        if not wyk.zerowa and w["stawka_krajowa"] is None:
            pozycje.append(
                BrakWywozu(
                    fid,
                    "brak_stawki",
                    termin_deklaracji(wyk.okres),
                    f"Faktura {numer} idzie do JPK za {wyk.okres} ze stawką krajową, a programu nie ma "
                    "stawki dla tego towaru. Pozycja nie wchodzi do JPK, dopóki jej nie wpiszesz.",
                    f"rejestr-vat stawka-krajowa --faktura {fid} --stawka 23|8|5",
                )
            )
    return tuple(pozycje)


def zapisz_stawke_krajowa(conn: sqlite3.Connection, *, faktura_sprzedazy_id: int, stawka_vat: str) -> None:
    """Stawka krajowa dla dostawy WDT albo eksportu, która wypada ze stawką krajową.

    Stawkę wpisuje człowiek, bo zależy od towaru (art. 41 ust. 7a, art. 42 ust. 12 ustawy o VAT).
    Program jej nie zgaduje.
    """
    if stawka_vat not in _KOLUMNY_KRAJOWE:
        raise NieprawidloweDaneError(
            f"Stawka krajowa {stawka_vat!r}: wpisz 23, 8 albo 5.", kod="rejestr_vat.stawka_krajowa"
        )
    wiersz = conn.execute(
        "SELECT k_21, k_22 FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?",
        (faktura_sprzedazy_id,),
    ).fetchone()
    if wiersz is None or (wiersz[0] is None and wiersz[1] is None):
        raise NieprawidloweDaneError(
            f"Faktura id={faktura_sprzedazy_id} nie ma dostawy WDT ani eksportu w rejestrze VAT.",
            kod="rejestr_vat.stawka_krajowa_faktura",
        )
    with transakcja(conn):
        conn.execute(
            "INSERT INTO stawka_krajowa_wywozu (faktura_sprzedazy_id, stawka_vat) VALUES (?, ?) "
            "ON CONFLICT(faktura_sprzedazy_id) DO UPDATE SET stawka_vat = excluded.stawka_vat",
            (faktura_sprzedazy_id, stawka_vat),
        )
