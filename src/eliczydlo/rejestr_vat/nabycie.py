"""Nabycie towarów z państwa UE (WNT), import towarów rozliczany w deklaracji
(art. 33a ustawy o VAT) i dowody wywozu dla dostaw ze stawką 0 %.

Wiersz nabycia powstaje z ręcznie wpisanych danych dokumentu (faktura dostawcy
z UE, zgłoszenie celne): program nie ma źródła tych dokumentów w KSeF. Każdy
wiersz wpisuje się po obu stronach rejestru VAT: sprzedażowej (K_23/K_24 dla
WNT, K_25/K_26 dla importu) i zakupowej (K_42/K_43, według prawa do odliczenia wybranego przy zapisie).
Oba wiersze czyta `jpk.dane` z tej samej tabeli, więc kwoty nie mogą się
rozjechać.

Moduł niczego nie zgaduje: brak kursu NBP i tabeli, numeru VAT UE dostawcy
z WNT, stawki spoza 23/8/5 albo dowodu wywozu to odmowa z komunikatem.
Kurs dla waluty obcej podaje użytkownik (z tabeli A z dnia poprzedzającego
obowiązek, art. 31a ustawy o VAT); program nie ma dostępu do NBP.

Dowód wywozu: dostawa WDT albo eksportu wykazywana jest ze stawką 0 % w okresie,
w którym dowód przyszedł przed terminem deklaracji za ten okres (art. 42 ust. 1 pkt 2,
art. 41 ust. 6 ustawy o VAT). Dowód WDT po tym terminie wykazuje się korektą za okres
powstania obowiązku (art. 42 ust. 12a). Bez dowodu WDT i eksport idą do okresu następnego
(art. 42 ust. 12, art. 41 ust. 7), a gdy dowodu nie ma także tam, wykazuje się je ze stawką
krajową.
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
from eliczydlo.podatki import rejestr_regul
from eliczydlo.podatki.momenty import obowiazek_wdt, okres_miesieczny
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.rejestr_vat.import_uslug import klasyfikuj_dostawce
from eliczydlo.terminarz.model import przesun_na_dzien_roboczy

RodzajNabycia = Literal["WNT", "IMP"]
RodzajDowodu = Literal["WDT", "EKS"]

#: Stawka 0 % wymagająca dowodu, po rodzaju dowodu (stawki faktury sprzedaży).
_STAWKA_DOWODU: dict[str, str] = {"WDT": "0 WDT", "EKS": "0 EX"}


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
    vat_do_odliczenia_pln: Decimal | None

    @property
    def opis_odliczenia(self) -> str:
        """Zdanie o VAT wchodzącym do K_43 po zapisie. Ten sam tekst w wierszu poleceń, oknie i na stronie."""
        if self.vat_do_odliczenia_pln is None:
            return "bez prawa do odliczenia, K_43 pusty"
        return f"do odliczenia {self.vat_do_odliczenia_pln} zł (K_43)"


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
    #: None dla wiersza zapisanego przed wyborem prawa (migracja 0206); JPK za jego okres odmawia.
    prawo_do_odliczenia: str | None
    #: VAT wchodzący do K_43; None przy prawie 'brak'.
    vat_do_odliczenia_pln: Decimal | None


def _zaokr(kwota: Decimal) -> Decimal:
    return kwota.quantize(_GROSZ, rounding=ROUND_HALF_UP)


#: Prawo do odliczenia VAT z nabycia (art. 86 i 90 ustawy o VAT). Wybiera je człowiek przy zapisie;
#: `czesciowe` wymaga proporcji w przedziale (0, 1) i mnoży wyłącznie kwotę VAT.
PRAWA_DO_ODLICZENIA = ("pelne", "czesciowe", "brak")


def _vat_do_odliczenia(
    prawo: rv.PrawoDoOdliczenia | None, proporcja: Decimal | None, podatek: Decimal
) -> Decimal | None:
    """VAT wchodzący do K_43 po prawie do odliczenia; None, gdy prawa nie ma.

    Netto do K_42 idzie zawsze w pełnej wysokości, jak przy zakupie (rejestr_vat/README.md).
    Brak wyboru to odmowa, nie wartość domyślna."""
    if prawo is None or prawo not in PRAWA_DO_ODLICZENIA:
        raise NieprawidloweDaneError(
            "Wybierz prawo do odliczenia VAT: pełne, częściowe z proporcją albo brak (art. 86 i 90 ustawy o VAT).",
            kod="rejestr_vat.nabycie_odliczenie",
        )
    if prawo == "czesciowe":
        if proporcja is None or not (Decimal("0") < proporcja < Decimal("1")):
            raise NieprawidloweDaneError(
                "Częściowe prawo do odliczenia wymaga proporcji w przedziale (0, 1): 0,5 dla pojazdu z art. 86a, "
                "proporcja z art. 90 dla pozostałych towarów.",
                kod="rejestr_vat.nabycie_odliczenie",
            )
    elif proporcja is not None:
        raise NieprawidloweDaneError(
            "Proporcja ma sens wyłącznie przy częściowym prawie do odliczenia.",
            kod="rejestr_vat.nabycie_odliczenie",
        )
    if prawo == "brak":
        return None
    # Ten sam podział VAT co przy zakupie (`model.vat_nieodliczony`): odliczone to reszta po wyjęciu niepodlegającej odliczeniu.
    return podatek - rv.vat_nieodliczony(podatek, prawo, proporcja)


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
    prawo_do_odliczenia: rv.PrawoDoOdliczenia | None,
    proporcja: Decimal | None,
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
    vat_do_odliczenia = _vat_do_odliczenia(prawo_do_odliczenia, proporcja, podatek)
    okres = okres_miesieczny(data_obowiazku)
    kod_waluty = waluta.strip().upper()

    with transakcja(conn):
        try:
            cur = conn.execute(
                """
                INSERT INTO rejestr_vat_nabycie_towarow (
                    okres, rodzaj, kod_kraju_tin, nr_kontrahenta, nazwa_kontrahenta, dowod,
                    data_wystawienia, data_obowiazku, waluta, kwota_waluty, kurs, tabela_nbp,
                    netto_pln, stawka_vat, podatek_pln,
                    prawo_do_odliczenia, proporcja_odliczenia, vat_do_odliczenia_pln
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    okres, rodzaj, kod_kraju_tin, nr_kontrahenta, nazwa, dowod_n,
                    data_wystawienia.isoformat(), data_obowiazku.isoformat(), kod_waluty,
                    str(kwota), str(kurs) if kurs is not None else None, tabela_nbp,
                    str(netto), stawka_vat, str(podatek),
                    prawo_do_odliczenia, str(proporcja) if proporcja is not None else None,
                    str(vat_do_odliczenia) if vat_do_odliczenia is not None else None,
                ),
            )
        except sqlite3.IntegrityError as blad:
            raise NieprawidloweDaneError(
                f"Dokument {dowod_n} od kontrahenta {nr_kontrahenta} jest już w rejestrze nabyć. "
                "Drugi raz go nie dodaję.",
                kod="rejestr_vat.nabycie_duplikat",
            ) from blad
    return WynikNabycia(
        id=cur.lastrowid or 0,
        okres=okres,
        netto_pln=netto,
        podatek_pln=podatek,
        vat_do_odliczenia_pln=vat_do_odliczenia,
    )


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
    prawo_do_odliczenia: rv.PrawoDoOdliczenia | None,
    proporcja: Decimal | None = None,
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
        prawo_do_odliczenia=prawo_do_odliczenia,
        proporcja=proporcja,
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
    prawo_do_odliczenia: rv.PrawoDoOdliczenia | None,
    proporcja: Decimal | None = None,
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
        prawo_do_odliczenia=prawo_do_odliczenia,
        proporcja=proporcja,
    )


def rok_obowiazku(conn: sqlite3.Connection, nabycie_id: int) -> int:
    """Rok obowiązku podatkowego nabycia: rok, za który liczy się proporcja z art. 90."""
    wiersz = conn.execute(
        "SELECT data_obowiazku FROM rejestr_vat_nabycie_towarow WHERE id = ?", (nabycie_id,)
    ).fetchone()
    if wiersz is None:
        raise NieprawidloweDaneError(f"Brak nabycia id={nabycie_id}.", kod="rejestr_vat.nabycie_brak")
    return date.fromisoformat(wiersz[0]).year


def ustaw_odliczenie(
    conn: sqlite3.Connection,
    *,
    nabycie_id: int,
    prawo_do_odliczenia: rv.PrawoDoOdliczenia | None,
    proporcja: Decimal | None,
) -> None:
    """Wpisuje prawo do odliczenia nabyciu zapisanemu bez niego (wiersz sprzed wyboru przy zapisie)
    albo je zmienia. Podatek należny (K_24, K_26) i netto zostają bez zmian."""
    with transakcja(conn):
        wiersz = conn.execute(
            "SELECT podatek_pln FROM rejestr_vat_nabycie_towarow WHERE id = ?", (nabycie_id,)
        ).fetchone()
        if wiersz is None:
            raise NieprawidloweDaneError(f"Brak nabycia id={nabycie_id}.", kod="rejestr_vat.nabycie_brak")
        vat_do_odliczenia = _vat_do_odliczenia(prawo_do_odliczenia, proporcja, Decimal(wiersz[0]))
        conn.execute(
            "UPDATE rejestr_vat_nabycie_towarow "
            "SET prawo_do_odliczenia = ?, proporcja_odliczenia = ?, vat_do_odliczenia_pln = ? "
            "WHERE id = ?",
            (
                prawo_do_odliczenia,
                str(proporcja) if proporcja is not None else None,
                str(vat_do_odliczenia) if vat_do_odliczenia is not None else None,
                nabycie_id,
            ),
        )


def wiersze_okresu(conn: sqlite3.Connection, okres: str) -> tuple[WierszNabycia, ...]:
    """Nabycia z obowiązkiem w `okres` ('RRRR-MM'), w kolejności zapisu.

    Wiersz bez prawa do odliczenia (sprzed migracji 0206) wraca z `prawo_do_odliczenia=None`:
    brak prawa blokuje JPK, nie VAT-UE, więc odmowę podejmuje `jpk.dane`."""
    wiersze = conn.execute(
        "SELECT id, okres, rodzaj, kod_kraju_tin, nr_kontrahenta, nazwa_kontrahenta, dowod, "
        "data_wystawienia, netto_pln, podatek_pln, prawo_do_odliczenia, vat_do_odliczenia_pln "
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
            prawo_do_odliczenia=w[10],
            vat_do_odliczenia_pln=Decimal(w[11]) if w[11] is not None else None,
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
    dzien = int(rejestr_regul.wartosc(rejestr_regul.VAT_DZIEN_DEKLARACJI, date(rok_n, miesiac_n, 1)))
    return przesun_na_dzien_roboczy(date(rok_n, miesiac_n, dzien))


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
    """Okres ewidencji, w którym dostawa z dowodem wywozu trafia do JPK i VAT-UE, i jej stawka."""

    okres: str
    #: True: stawka 0 %, bo dowód przyszedł przed terminem tego okresu. False: stawka krajowa.
    zerowa: bool
    #: True: 0 % wykazany korektą za okres powstania obowiązku, bo dowód przyszedł po jego terminie.
    korekta: bool = False


def _okres_nastepny(rodzaj: str, okres0: str, *, kwartalny: bool) -> str:
    """Okres, w którym dostawa idzie ze stawką krajową, gdy dowodu nie ma przed terminem:
    następny kwartał dla JPK_V7K, a dla miesięcznego WDT kolejny po następnym miesiącu (art. 42 ust. 12 pkt 2),
    dla eksportu następny miesiąc (art. 41 ust. 7)."""
    if kwartalny:
        return _przesun_okres(okres0, 3)
    return _przesun_okres(okres0, 2 if rodzaj == "WDT" else 1)


def wykazania(
    rodzaj: str, okres_obowiazku: str, *, kwartalny: bool, dowod: date | None
) -> tuple[Wykazanie, ...]:
    """Gdzie i z jaką stawką wykazać WDT (`rodzaj='WDT'`) albo eksport (`'EKS'`).

    Dowód przed terminem deklaracji za okres powstania obowiązku daje 0 % w tym okresie.
    WDT z dowodem po tym terminie wraca do okresu powstania obowiązku korektą (art. 42 ust. 12a
    ustawy o VAT) i w okresie następnym nie ma jej wcale: art. 42 ust. 12 pkt 1 i 2 stawkę krajową
    stosuje tylko wtedy, gdy dowodu nie ma przed terminem tego okresu, a dostawę już wykazano
    za okres powstania. Jeśli okres następny już ją wykazał ze stawką krajową, korekta jego
    deklaracji usuwa ją (`brakujace_wywozu` to wskazuje). Eksport bez dowodu idzie do okresu
    następnego (art. 41 ust. 7), dowód po terminie zostaje tam ze stawką krajową.
    Stawki krajowej program nie zna: podaje ją człowiek, a bez niej pozycja nie wchodzi do JPK.

    Termin dowodu liczy się od deklaracji za okres (przy kwartale od końca kwartału), ale WDT i eksport
    wykazują się w miesiącu powstania obowiązku, także przy kwartalnym rozliczeniu: ewidencja JPK ujmuje
    faktury i dokumenty wg daty powstania obowiązku (objaśnienia do JPK, cz. II pkt 13). Suma kwartału
    w deklaracji się nie zmienia.
    """
    okres0 = _okres_pierwszy(okres_obowiazku, kwartalny=kwartalny)
    if dowod is not None and dowod <= termin_deklaracji(okres0):
        return (Wykazanie(okres=okres_obowiazku, zerowa=True),)
    if rodzaj == "WDT" and dowod is not None:
        return (Wykazanie(okres=okres_obowiazku, zerowa=True, korekta=True),)
    okres_nastepny = _okres_nastepny(rodzaj, okres0, kwartalny=kwartalny)
    zerowa = dowod is not None and dowod <= termin_deklaracji(okres_nastepny)
    return (Wykazanie(okres=okres_nastepny, zerowa=zerowa),)


def okres_korekty(rodzaj: str, okres_obowiazku: str, *, kwartalny: bool, dowod: date) -> str:
    """Okres, w którym można wykazać 0 % korektą, gdy dowód przyszedł po terminie.

    WDT wraca do okresu powstania obowiązku (art. 42 ust. 12a ustawy o VAT), eksport do
    okresu otrzymania dowodu (art. 41 ust. 9).
    """
    if rodzaj == "WDT":
        return okres_obowiazku
    okres = dowod.isoformat()[:7]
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


#: Kolumny K zwykłej sprzedaży, które może nieść wiersz dostawy albo eksportu tej samej faktury
#: (np. usługa 23 % na fakturze z eksportem). Należą do miesiąca powstania obowiązku.
_KOLUMNY_ZWYKLEJ_SPRZEDAZY = ("k_10", "k_11", "k_12", "k_13", "k_15", "k_16", "k_17", "k_18", "k_19", "k_20")


def _zwykla_sprzedaz(w: sqlite3.Row) -> dict[str, Decimal]:
    return {k: Decimal(w[k]) for k in _KOLUMNY_ZWYKLEJ_SPRZEDAZY if w[k] is not None}


def _scal(*czesci: dict[str, Decimal]) -> dict[str, Decimal]:
    """Sumuje kwoty K jednego wiersza, gdy zwykła sprzedaż i wywóz trafiają do tej samej kolumny."""
    wynik: dict[str, Decimal] = {}
    for czesc in czesci:
        for klucz, kwota in czesc.items():
            wynik[klucz] = wynik.get(klucz, Decimal("0")) + kwota
    return wynik


def wywoz_do_okresu(
    conn: sqlite3.Connection, okres: str, *, kwartalny: bool
) -> tuple[tuple[tuple[sqlite3.Row, dict[str, Decimal]], ...], tuple[str, ...]]:
    """Dostawy WDT i eksportu wykazane w `okres`, z kwotami K do ewidencji, oraz odmowy pozycji.

    Pozycja, która wypada ze stawką krajową, a nie ma wpisanej stawki, nie wchodzi do JPK.
    Odmowa dotyczy tylko tej pozycji; komunikat mówi, jak ją uzupełnić.

    Wiersz faktury z dostawą albo eksportem może nieść też zwykłą sprzedaż (kolumny K z
    `_KOLUMNY_ZWYKLEJ_SPRZEDAZY`). Ta część należy do okresu powstania obowiązku, a JPK czyta ten
    wiersz tylko przez tę funkcję, bo zwykłe odczytanie pomija wiersze z k_21 albo k_22. Gdy oba
    wypadają w `okres`, idą jednym wierszem ewidencji; gdy część wywozowa idzie gdzie indziej,
    zwykła sprzedaż zostaje w miesiącu powstania obowiązku osobno.
    """
    wiersze: list[tuple[sqlite3.Row, dict[str, Decimal]]] = []
    odmowy: list[str] = []
    for w in _wywozy(conn, _przesun_okres(okres, -5), okres):
        rodzaj = _rodzaj_wiersza(w)
        kolumna = "k_21" if rodzaj == "WDT" else "k_22"
        netto = Decimal(w[kolumna])
        czesc_wywozu: dict[str, Decimal] | None = None
        for wyk in wykazania(rodzaj, w["okres"], kwartalny=kwartalny, dowod=_dowod_z_wiersza(w, rodzaj)):
            if wyk.okres != okres:
                continue
            if wyk.zerowa:
                czesc_wywozu = {kolumna: netto}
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
            czesc_wywozu = {kol_podstawa: netto, kol_podatek: _zaokr(netto * Decimal(stawka) / _STO)}
        # Wiersz kasowy (kasowa = 1) należy do vat_kasowy, tak jak w zwykłym odczycie JPK.
        zwykla = _zwykla_sprzedaz(w) if w["okres"] == okres and w["kasowa"] == 0 else {}
        if czesc_wywozu is not None or zwykla:
            wiersze.append((w, _scal(zwykla, czesc_wywozu or {})))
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


def _zdanie_vat_ue(okres: str) -> str:
    """Naprawa WDT w informacji VAT-UE za miesiąc powstania obowiązku: złożenie, gdy jej nie było,
    korekta VAT-UEK, gdy już została złożona. Program nie wie, co wysłano, więc pokazuje oba przypadki."""
    return f"złóż VAT-UE za {okres}, a jeśli była już złożona, korektę VAT-UEK za {okres}"


def brakujace_wywozu(conn: sqlite3.Connection, dzisiaj: date) -> tuple[BrakWywozu, ...]:
    """Brak dowodu wywozu z terminem, dowód po terminie (korekta) i brak stawki krajowej."""
    pozycje: list[BrakWywozu] = []
    for w in _wywozy(conn, "0000-00", "9999-12"):
        rodzaj = _rodzaj_wiersza(w)
        okres = w["okres"]
        fid = w["faktura_sprzedazy_id"]
        numer = w["dowod_sprzedazy"]
        kwartalny = okres_kwartalny(conn, okres)
        okres_terminu = _okres_pierwszy(okres, kwartalny=kwartalny)
        dowod = _dowod_z_wiersza(w, rodzaj)
        wykazania_pozycji = wykazania(rodzaj, okres, kwartalny=kwartalny, dowod=dowod)
        if dowod is None:
            okres_wykazania = wykazania_pozycji[0].okres
            termin_pierwszy = termin_deklaracji(_okres_pierwszy(okres, kwartalny=kwartalny))
            termin = termin_pierwszy if dzisiaj <= termin_pierwszy else termin_deklaracji(okres_wykazania)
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
        elif dowod > termin_deklaracji(okres) and dowod <= termin_deklaracji(okres_terminu):
            # Ewidencja za miesiąc powstania obowiązku idzie przed końcem kwartału (art. 109 ust. 3c), więc
            # dowód po jej terminie wymaga korekty tego pliku, także gdy deklaracja kwartalna jeszcze trwa.
            # Dotyczy WDT i eksportu: oba wykazuje się w ewidencji za miesiąc powstania obowiązku.
            pozycje.append(
                BrakWywozu(
                    fid,
                    "korekta",
                    None,
                    f"Dowód wywozu dla faktury {numer} przyszedł po terminie pliku za {okres} "
                    f"({termin_deklaracji(okres):%d.%m.%Y}), a przed terminem deklaracji za {okres_terminu}. "
                    f"Wywóz jest w ewidencji za {okres} ze stawką 0 %, więc jeśli plik za {okres} już poszedł "
                    "bez niego, trzeba go skorygować.",
                    (
                        f"złóż korektę JPK za {okres} (jeśli plik już poszedł); {_zdanie_vat_ue(okres)}"
                        if rodzaj == "WDT"
                        else f"złóż korektę JPK za {okres}, jeśli plik już poszedł"
                    ),
                )
            )
        elif rodzaj == "WDT" and dowod > termin_deklaracji(okres_terminu):
            pozycje.append(
                BrakWywozu(
                    fid,
                    "korekta",
                    None,
                    f"Dowód wywozu dla faktury {numer} przyszedł po terminie za {okres_terminu}, więc JPK za "
                    f"{okres} wykazuje dostawę ze stawką 0 % korektą (art. 42 ust. 12a ustawy o VAT).",
                    f"złóż korektę JPK za {okres}; {_zdanie_vat_ue(okres)}",
                )
            )
            okres_nastepny = _okres_nastepny(rodzaj, okres_terminu, kwartalny=kwartalny)
            if dowod > termin_deklaracji(okres_nastepny):
                pozycje.append(
                    BrakWywozu(
                        fid,
                        "korekta",
                        None,
                        f"Dowód wywozu dla faktury {numer} przyszedł po terminie za {okres_nastepny}, więc tam dostawa "
                        f"była ze stawką krajową (art. 42 ust. 12 pkt 2). Wykazana już za {okres} ze stawką "
                        f"0 %, więc korekta JPK za {okres_nastepny} usuwa stawkę krajową (art. 42 ust. 12a).",
                        f"złóż korektę JPK za {okres_nastepny}",
                    )
                )
        elif rodzaj == "EKS" and not wykazania_pozycji[0].zerowa:
            korekta = okres_korekty(rodzaj, okres, kwartalny=kwartalny, dowod=dowod)
            pozycje.append(
                BrakWywozu(
                    fid,
                    "korekta",
                    None,
                    f"Dowód wywozu dla faktury {numer} przyszedł po terminie, więc JPK za {wykazania_pozycji[0].okres} "
                    f"wykazuje stawkę krajową. Stawkę 0 % wykazuje się korektą za {korekta}; "
                    "program korekty nie generuje.",
                    f"korekta 0 % za {korekta} (wykonaj ręcznie)",
                )
            )
        for wyk in wykazania_pozycji:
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
