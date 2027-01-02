"""Odczyty faktur dla innych modułów: sprzedaż w okresie, zakupy w okresie i faktura do ewidencji VAT.

Wiersze faktur sprzedaży bierze się z `baza.py`. Listy po okresie (sprzedaż i zakupy) są tu, bo `baza.py` ma odczyt
jednej faktury, a nie zbioru. Zakupy nie mają odczytu w `baza.py`, więc kolumny zakupów czyta się tutaj.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from eliczydlo.moduly.faktury import baza, baza_odczyt
from eliczydlo.moduly.faktury.dane import DokumentKasowy, SposobWystawienia
from eliczydlo.moduly.faktury.dane_oss import OznaczenieOss, RodzajOss, SprzedazOss, WysylkaOss
from eliczydlo.moduly.faktury.dane_odczyt import LiczbaFaktur
from eliczydlo.moduly.faktury.dane_szkic import RodzajFaktury, RodzajIdNabywcy
from eliczydlo.moduly.faktury.usluga_stan import (
    data_wystawienia,
    dzien_polski,
    przeslano_do_ksef,
    sposob_faktury,
    wczytaj_fakture,
    wymagane,
)
from eliczydlo.moduly.rdzen.dane_dokumenty import CelDokumentu, SzukajWpisu, TrafienieWpisu
from eliczydlo.moduly.vat.dane import PodstawaZwolnienia
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import z_groszy
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres

KODY_ODMOW: tuple[str, ...] = ("faktury.nie_do_vat", "faktury.brak_kursu")


@dataclass(frozen=True, slots=True)
class SprzedazZFaktury:
    faktura_id: int
    # Dzień, który wybiera okres: data sprzedaży, potem koniec okresu, potem data wystawienia.
    dzien: date | None
    # Wartość netto w złotych, None gdy faktura w walucie bez kursu.
    wartosc_netto: Decimal | None
    # None, gdy faktura nie ma stawki zw.
    zwolnienie: PodstawaZwolnienia | None
    # None, dopóki faktura o to nie pyta.
    srodek_trwaly: bool | None


@dataclass(frozen=True, slots=True)
class Zakup:
    faktura_id: int
    # Dzień, który wybiera okres: obowiązek podatkowy, potem wykonanie, potem wystawienie.
    obowiazek: date
    # Dzień w Polsce, w którym podatnik otrzymał fakturę z KSeF, a bez tego poza KSeF.
    otrzymanie: date
    vat: Decimal


@dataclass(frozen=True, slots=True)
class WierszStawki:
    stawka: str
    netto: Decimal
    podatek: Decimal
    netto_wal: Decimal | None
    podatek_wal: Decimal | None


@dataclass(frozen=True, slots=True)
class PozycjaDoVat:
    id: int
    lp: int
    nazwa: str
    stawka: str
    netto: Decimal
    podatek: Decimal
    zalacznik_15: bool
    oss_rodzaj: str | None
    oss_stawka: Decimal | None


@dataclass(frozen=True, slots=True)
class FakturaDoVat:
    faktura_id: int
    rodzaj: RodzajFaktury
    numer: str
    data_wystawienia: date
    data_sprzedazy: date | None
    okres: Okres | None
    termin_platnosci: date | None
    sposob: SposobWystawienia
    dokument_kasowy: DokumentKasowy
    nr_ksef: str | None
    nabywca_rodzaj_id: RodzajIdNabywcy
    nabywca_numer: str | None
    nabywca_kraj: str
    nabywca_nazwa: str | None
    koryguje_id: int | None
    dzien_przyczyny: date | None
    wyjatek_potwierdzenia: str | None
    waluta: str
    kurs: Decimal | None
    tabela_nbp: str | None
    tryb_vat: str
    metoda_kasowa: bool | None
    mpp: bool | None
    usluga_budowlana: bool
    usluga_art19a_ust3_4: bool | None
    usluga_art19a_5pkt4: bool | None
    ujeta_na_kasie: bool | None
    faktura_do_paragonu: bool
    posrednik: bool
    gtu: str | None
    tp: bool | None
    dzien_zaliczki: date | None
    przeslano_do_ksef: date | None
    nr_ksef_nadano: date | None
    otrzymano_poza_ksef: date | None
    srodek_trwaly: bool | None
    stawki: tuple[WierszStawki, ...]
    pozycje: tuple[PozycjaDoVat, ...]

# Dzień faktury sprzedaży to data sprzedaży, potem koniec okresu, potem data wystawienia. Ta sama kolejność w SQL.
_DZIEN_SPRZEDAZY_SQL = "COALESCE(f.data_sprzedazy, f.okres_do, f.data_wystawienia)"

# Ostatnia próba odrzucona znaczy, że faktura do KSeF nie weszła, więc do ewidencji nie idzie. Zastępcza liczy się sama.
_SPRZEDAZ_SQL = f"""
SELECT f.id FROM faktura_sprzedazy AS f
WHERE f.zatwierdzono IS NOT NULL
  AND (f.srodowisko IS NULL OR f.srodowisko = 'prod')
  AND {_DZIEN_SPRZEDAZY_SQL} BETWEEN ? AND ?
  AND COALESCE((SELECT w.wynik FROM wysylka AS w WHERE w.faktura_sprzedazy_id = f.id
                ORDER BY w.id DESC LIMIT 1), '') <> 'odrzucone'
ORDER BY {_DZIEN_SPRZEDAZY_SQL}, f.id
"""

# Dzień zakupu to obowiązek podatkowy, potem wykonanie, potem wystawienie. Test i demo to nie prawdziwe faktury.
_ZAKUPY_SQL = """
SELECT z.id, z.data_obowiazku, z.data_wykonania, z.data_wystawienia, z.data_przyjecia, z.nadano, z.vat_gr
FROM faktura_zakupu AS z
WHERE z.zatwierdzono IS NOT NULL AND z.anulowano IS NULL AND z.vat_gr IS NOT NULL
  AND (z.srodowisko IS NULL OR z.srodowisko = 'prod')
  AND COALESCE(z.data_obowiazku, z.data_wykonania, z.data_wystawienia) BETWEEN ? AND ?
ORDER BY COALESCE(z.data_obowiazku, z.data_wykonania, z.data_wystawienia), z.id
"""


def sprzedaz_wystawiona(k: Kontekst, okres: Okres) -> tuple[SprzedazZFaktury, ...]:
    """Faktury sprzedaży z dniem w okresie, także krótszym niż miesiąc. Bez odrzuconych i bez środowisk test i demo."""
    wiersze = k.conn.execute(_SPRZEDAZ_SQL, (okres.od.isoformat(), okres.do.isoformat())).fetchall()
    return tuple(_sprzedaz(k, int(wiersz[0])) for wiersz in wiersze)


def zakupy(k: Kontekst, okres: Okres) -> tuple[Zakup, ...]:
    wiersze = k.conn.execute(_ZAKUPY_SQL, (okres.od.isoformat(), okres.do.isoformat())).fetchall()
    return tuple(_zakup(*wiersz) for wiersz in wiersze)


# Faktura zakupu do płatności: tryb wystawienia z metadanych, numer KSeF i sprzedawca z kraju i identyfikatora.
_DO_ZAPLATY_SQL = """
SELECT z.id, z.tryb_wystawienia, z.nr_ksef, z.sprzedawca_kraj, z.sprzedawca_identyfikator
FROM faktura_zakupu AS z
WHERE z.id = ?
"""


@dataclass(frozen=True, slots=True)
class FakturaDoZaplaty:
    id: int
    # Z metadanych: Online to KSEF, Offline to OFFLINE24, None to tryb nieznany.
    dokument: SposobWystawienia | None
    nr_ksef: str | None
    # Tylko polski sprzedawca ma NIP, a zagraniczny None.
    sprzedawca_nip: str | None


def do_oznaczenia(k: Kontekst, ids: tuple[int, ...]) -> tuple[FakturaDoZaplaty, ...]:
    """Faktury zakupu do płatności w kolejności `ids`. Brak faktury i powtórzone id to błąd programu."""
    if len(set(ids)) != len(ids):
        raise ValueError("Ta sama faktura zakupu jest na liście płatności dwa razy: błąd programu.")
    wynik: list[FakturaDoZaplaty] = []
    for faktura_id in ids:
        wiersz = k.conn.execute(_DO_ZAPLATY_SQL, (faktura_id,)).fetchone()
        if wiersz is None:
            raise ValueError(f"Nie ma faktury zakupu {faktura_id}: błąd programu.")
        wynik.append(_do_zaplaty(*wiersz))
    return tuple(wynik)


def _do_zaplaty(
    faktura_id: int, tryb: str | None, nr_ksef: str | None, kraj: str, identyfikator: str | None
) -> FakturaDoZaplaty:
    return FakturaDoZaplaty(
        id=faktura_id,
        dokument=_sposob_zakupu(tryb),
        nr_ksef=nr_ksef,
        sprzedawca_nip=_nip_polski(kraj, identyfikator),
    )


def _sposob_zakupu(tryb: str | None) -> SposobWystawienia | None:
    match tryb:
        case None:
            return None
        case "Online":
            return SposobWystawienia.KSEF
        case "Offline":
            return SposobWystawienia.OFFLINE24
        case _:
            raise ValueError(f"Nieznany tryb wystawienia faktury zakupu: {tryb}: błąd danych.")


def _nip_polski(kraj: str, identyfikator: str | None) -> str | None:
    # Identyfikator zapisany z prefiksem kraju (PL1234563218) albo bez niego. NIP to sama cyfra bez PL.
    if identyfikator is None or kraj.upper() != "PL":
        return None
    return identyfikator.replace(" ", "").upper().removeprefix("PL")


def jest_wystawiona(k: Kontekst, faktura_id: int) -> bool:
    """Prawda tylko dla faktury sprzedaży, która istnieje, nie jest szkicem i nie ma odrzuconej ostatniej próby."""
    return baza_odczyt.wystawiona(k.conn, faktura_id)


def faktura_do_vat(k: Kontekst, faktura_sprzedazy_id: int) -> FakturaDoVat:
    wiersz = wczytaj_fakture(k, faktura_sprzedazy_id)
    ostatnia = baza.ostatnia_wysylka(k.conn, faktura_sprzedazy_id)
    if wiersz.zatwierdzono is None or (ostatnia is not None and ostatnia.wynik == "odrzucone"):
        raise Odmowa(
            "faktury.nie_do_vat",
            "Tej faktury nie ujmuje się w ewidencji VAT.",
            "Wybierz fakturę wystawioną.",
            pole="faktura_sprzedazy_id",
        )
    sposob = sposob_faktury(wiersz)
    rodzaj = RodzajFaktury[wymagane(wiersz.rodzaj, "rodzaj")]
    return FakturaDoVat(
        faktura_id=faktura_sprzedazy_id,
        rodzaj=rodzaj,
        numer=wymagane(wiersz.numer, "numer"),
        data_wystawienia=data_wystawienia(wiersz),
        data_sprzedazy=_data_opcjonalna(wiersz.data_sprzedazy),
        okres=_okres(wiersz),
        termin_platnosci=_data_opcjonalna(wiersz.termin_platnosci),
        sposob=sposob,
        dokument_kasowy=DokumentKasowy[wymagane(wiersz.dokument_kasowy, "dokument_kasowy")],
        nr_ksef=wiersz.nr_ksef,
        nabywca_rodzaj_id=RodzajIdNabywcy[wiersz.nabywca_rodzaj_id.upper()],
        nabywca_numer=wiersz.nabywca_numer,
        nabywca_kraj=wiersz.nabywca_kraj,
        nabywca_nazwa=wiersz.nabywca_nazwa,
        koryguje_id=wiersz.koryguje_id,
        dzien_przyczyny=_data_opcjonalna(wiersz.dzien_przyczyny),
        wyjatek_potwierdzenia=wiersz.wyjatek_potwierdzenia,
        waluta=wiersz.waluta,
        kurs=None if wiersz.kurs is None else Decimal(wiersz.kurs),
        tabela_nbp=wiersz.tabela_nbp,
        tryb_vat=wiersz.tryb_vat,
        metoda_kasowa=_bool_opcjonalny(wiersz.metoda_kasowa),
        mpp=_bool_opcjonalny(wiersz.mpp),
        usluga_budowlana=bool(wiersz.usluga_budowlana),
        usluga_art19a_ust3_4=_bool_opcjonalny(wiersz.usluga_art19a_ust3_4),
        usluga_art19a_5pkt4=_bool_opcjonalny(wiersz.usluga_art19a_5pkt4),
        ujeta_na_kasie=_bool_opcjonalny(wiersz.ujeta_na_kasie),
        faktura_do_paragonu=bool(wiersz.faktura_do_paragonu),
        posrednik=bool(wiersz.posrednik),
        gtu=wiersz.gtu,
        tp=_bool_opcjonalny(wiersz.tp),
        dzien_zaliczki=_dzien_zaliczki(rodzaj, wiersz),
        przeslano_do_ksef=przeslano_do_ksef(k, wiersz),
        nr_ksef_nadano=None if wiersz.nr_ksef_nadano is None else dzien_polski(wiersz.nr_ksef_nadano),
        otrzymano_poza_ksef=_data_opcjonalna(wiersz.otrzymano_poza_ksef),
        # Odczyt nie zna jeszcze środka trwałego: kolumna wchodzi w kroku N18-1-2.
        srodek_trwaly=None,
        stawki=tuple(_wiersz_stawki(w) for w in baza.pozycje(k.conn, faktura_sprzedazy_id, "suma")),
        pozycje=_pozycje_do_vat(k, faktura_sprzedazy_id),
    )


# Oznaczenia OSS i IOSS. Czynne oznaczenie to decyzja bez cofnięcia, a bez niej kolumny pozycji (migracja 0065).
_POZYCJE_OSS_SQL = """
SELECT p.id AS pozycja_id, p.faktura_id, p.nazwa, p.netto_gr, p.netto_wal,
       f.numer, f.waluta, f.nabywca_kraj, f.nabywca_nazwa, f.nabywca_numer, f.zatwierdzono,
       CASE WHEN o.id IS NULL THEN p.oss_rodzaj ELSE o.oss_rodzaj END AS rodzaj,
       CASE WHEN o.id IS NULL THEN p.oss_stawka ELSE o.oss_stawka END AS stawka,
       CASE WHEN o.id IS NULL THEN p.oss_zrodlo ELSE o.oss_zrodlo END AS zrodlo,
       o.oss_kraj_wysylki AS kraj_wysylki,
       o.id AS decyzja_id
FROM faktura_sprzedazy_pozycja AS p
JOIN faktura_sprzedazy AS f ON f.id = p.faktura_id
LEFT JOIN faktura_oss_oznaczenie AS o ON o.pozycja_id = p.id AND o.cofa_id IS NULL
  AND NOT EXISTS (SELECT 1 FROM faktura_oss_oznaczenie AS c WHERE c.cofa_id = o.id)
WHERE p.czesc = 'pozycja'
"""

# Lista bierze zatwierdzone, nieodrzucone faktury z prod albo bez środowiska. Nabywca w Polsce wchodzi tylko z oznaczeniem.
_LISTA_OSS_SQL = (
    _POZYCJE_OSS_SQL
    + """  AND f.zatwierdzono IS NOT NULL
  AND (f.srodowisko IS NULL OR f.srodowisko = 'prod')
  AND COALESCE((SELECT w.wynik FROM wysylka AS w WHERE w.faktura_sprzedazy_id = f.id
                ORDER BY w.id DESC LIMIT 1), '') <> 'odrzucone'
  AND (f.nabywca_kraj <> 'PL' OR p.oss_rodzaj IS NOT NULL OR o.id IS NOT NULL)
ORDER BY p.faktura_id, p.lp, p.id
"""
)


@dataclass(frozen=True, slots=True)
class WierszOss:
    # `dzien` to dzień okresu: korekta należy do okresu faktury, której dotyczy. Bez dnia nie wchodzi do okresu.
    pozycja_id: int
    faktura_id: int
    numer: str
    dzien: date | None
    nabywca_kraj: str
    nabywca: str
    nazwa: str
    netto_wal: Decimal
    netto_gr: Decimal | None
    waluta: str
    zatwierdzona: bool
    rodzaj: RodzajOss | None
    stawka: Decimal | None
    zrodlo: str | None
    decyzja_id: int | None
    kraj_wysylki: str | None


def _dzien_okresu(conn: sqlite3.Connection, faktura_id: int) -> date | None:
    # Korekta jest składana w deklaracji za bieżący okres, ale musi wskazać okres, którego dotyczy (art. 130c ust. 5a), więc kwota idzie do okresu faktury pierwotnej.
    wiersz = baza.faktura(conn, faktura_id)
    while wiersz is not None and wiersz.koryguje_id is not None:
        wiersz = baza.faktura(conn, wiersz.koryguje_id)
    return None if wiersz is None else _dzien_sprzedazy(wiersz)


def _wiersz_oss(conn: sqlite3.Connection, w: sqlite3.Row) -> WierszOss:
    faktura_id = int(w["faktura_id"])
    return WierszOss(
        pozycja_id=int(w["pozycja_id"]),
        faktura_id=faktura_id,
        numer=w["numer"] or "",
        dzien=_dzien_okresu(conn, faktura_id),
        nabywca_kraj=w["nabywca_kraj"],
        nabywca=w["nabywca_nazwa"] or w["nabywca_numer"] or "",
        nazwa=w["nazwa"] or "",
        netto_wal=(
            Decimal(w["netto_wal"]) if w["netto_wal"] is not None else z_groszy(wymagane(w["netto_gr"], "netto_gr"))
        ),
        netto_gr=None if w["netto_gr"] is None else z_groszy(w["netto_gr"]),
        waluta=w["waluta"],
        zatwierdzona=w["zatwierdzono"] is not None,
        rodzaj=None if w["rodzaj"] is None else RodzajOss(w["rodzaj"]),
        stawka=None if w["stawka"] is None else Decimal(w["stawka"]),
        zrodlo=w["zrodlo"],
        decyzja_id=w["decyzja_id"],
        kraj_wysylki=w["kraj_wysylki"],
    )


def _wiersze_oss_sql(k: Kontekst, sql: str, parametry: tuple[int, ...]) -> tuple[WierszOss, ...]:
    kursor = k.conn.cursor()
    kursor.row_factory = sqlite3.Row
    return tuple(_wiersz_oss(k.conn, w) for w in kursor.execute(sql, parametry).fetchall())


def wiersze_oss(k: Kontekst) -> tuple[WierszOss, ...]:
    """Pozycje sprzedaży do listy OSS. Bez szkiców, odrzuconych i środowisk test i demo."""
    return _wiersze_oss_sql(k, _LISTA_OSS_SQL, ())


def wiersz_oss(k: Kontekst, pozycja_id: int) -> WierszOss | None:
    """Pozycja o tym numerze bez filtrów listy, także szkic. Brak pozycji daje None."""
    wiersze = _wiersze_oss_sql(k, _POZYCJE_OSS_SQL + " AND p.id = ?", (pozycja_id,))
    return None if not wiersze else wiersze[0]


def oznaczenia_oss(k: Kontekst, pozycje: tuple[int, ...]) -> tuple[OznaczenieOss, ...]:
    """Czynne oznaczenie każdej pozycji w kolejności `pozycje`. Nieznana pozycja to błąd programu."""
    wynik: list[OznaczenieOss] = []
    for pozycja_id in pozycje:
        wiersz = wiersz_oss(k, pozycja_id)
        if wiersz is None:
            raise ValueError(f"Pozycja {pozycja_id} nie istnieje: błąd programu.")
        wynik.append(OznaczenieOss(pozycja_id, wiersz.rodzaj, wiersz.stawka, wiersz.zrodlo, wiersz.kraj_wysylki))
    return tuple(wynik)


def wysylki_wsto_oss(k: Kontekst, okres: Okres) -> tuple[WysylkaOss, ...]:
    """Sprzedaż WSTO w okresie z krajem wysyłki. Pozycja bez decyzji nie ma kraju, więc dostaje None."""
    return tuple(
        WysylkaOss(pozycja_id=w.pozycja_id, numer=w.numer, kraj_wysylki=w.kraj_wysylki)
        for w in wiersze_oss(k)
        if w.rodzaj is RodzajOss.WSTO and w.dzien is not None and okres.od <= w.dzien <= okres.do
    )


def sprzedaz_oss(k: Kontekst, okres: Okres) -> tuple[SprzedazOss, ...]:
    """Sprzedaż WSTO i TBE w okresie, po państwie, stawce i walucie faktury. Korekta wchodzi z minusem."""
    grupy: dict[tuple[str, Decimal, str], Decimal] = {}
    for w in wiersze_oss(k):
        if w.rodzaj not in (RodzajOss.WSTO, RodzajOss.TBE) or w.dzien is None or not okres.od <= w.dzien <= okres.do:
            continue
        if w.stawka is None:
            raise ValueError(f"Pozycja {w.pozycja_id} ma rodzaj OSS bez stawki: błąd danych.")
        klucz = (w.nabywca_kraj, w.stawka, w.waluta)
        grupy[klucz] = grupy.get(klucz, Decimal("0")) + w.netto_wal
    wynik: list[SprzedazOss] = []
    for (panstwo, stawka, waluta), podstawa in sorted(grupy.items()):
        podatek = (podstawa * stawka / Decimal(100)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        wynik.append(SprzedazOss(panstwo, stawka, waluta, podstawa, podatek))
    return tuple(wynik)


def sprzedaz_wsto(k: Kontekst, rok: int) -> Decimal:
    """Suma netto w złotych pozycji WSTO i TBE z roku. Faktura bez kursu zatrzymuje wynik, bo zaniżyłaby próg."""
    suma = Decimal("0")
    for w in wiersze_oss(k):
        if w.rodzaj not in (RodzajOss.WSTO, RodzajOss.TBE) or w.dzien is None or w.dzien.year != rok:
            continue
        if w.netto_gr is None:
            raise Odmowa(
                "faktury.brak_kursu",
                "Nie da się przeliczyć faktury na złote, więc sygnał progu byłby zaniżony.",
                "Wpisz kurs waluty na tej fakturze.",
                pole="netto",
            )
        suma += w.netto_gr
    return suma


def _pozycje_do_vat(k: Kontekst, faktura_id: int) -> tuple[PozycjaDoVat, ...]:
    pozycje = baza.pozycje(k.conn, faktura_id, "pozycja")
    oznaczone = {o.pozycja_id: o for o in oznaczenia_oss(k, tuple(wymagane(w.id, "id") for w in pozycje))}
    return tuple(_pozycja(w, oznaczone[wymagane(w.id, "id")]) for w in pozycje)


def _sprzedaz(k: Kontekst, faktura_id: int) -> SprzedazZFaktury:
    wiersz = wczytaj_fakture(k, faktura_id)
    dzien = _dzien_sprzedazy(wiersz)
    return SprzedazZFaktury(
        faktura_id=faktura_id,
        dzien=dzien,
        wartosc_netto=wiersz.netto_gr,
        zwolnienie=_zwolnienie(wiersz, baza.pozycje(k.conn, faktura_id, "suma")),
        # Odczyt nie zna jeszcze środka trwałego: kolumna wchodzi w kroku N18-1-2, a dziś zwraca None.
        srodek_trwaly=None,
    )


def _zakup(
    faktura_id: int,
    data_obowiazku: str | None,
    data_wykonania: str | None,
    wystawienia: str,
    data_przyjecia: str | None,
    nadano: str | None,
    vat_gr: int,
) -> Zakup:
    obowiazek = _pierwsza(data_obowiazku, data_wykonania, wystawienia)
    # Zakup z numerem KSeF liczy dzień nadania w Polsce, a bez niego dzień przyjęcia albo wystawienia.
    otrzymanie = dzien_polski(nadano) if nadano is not None else _pierwsza(data_przyjecia, wystawienia)
    return Zakup(faktura_id=faktura_id, obowiazek=obowiazek, otrzymanie=otrzymanie, vat=z_groszy(vat_gr))


def _okres(wiersz: baza.WierszFaktury) -> Okres | None:
    if wiersz.okres_od is None:
        return None
    return Okres(date.fromisoformat(wiersz.okres_od), date.fromisoformat(wymagane(wiersz.okres_do, "okres_do")))


def _dzien_sprzedazy(wiersz: baza.WierszFaktury) -> date | None:
    return _pierwsza_opcjonalna(wiersz.data_sprzedazy, wiersz.okres_do, wiersz.data_wystawienia)


def _zwolnienie(wiersz: baza.WierszFaktury, suma: tuple[baza.WierszPozycji, ...]) -> PodstawaZwolnienia | None:
    if not any(pozycja.stawka == "zw" for pozycja in suma):
        return None
    if wiersz.tryb_vat == "zwolniony":
        return PodstawaZwolnienia.ART_113
    podstawa = wiersz.podstawa_zwolnienia or ""
    if podstawa.startswith("art. 43"):
        return PodstawaZwolnienia.ART_43
    if podstawa.startswith("art. 113"):
        return PodstawaZwolnienia.ART_113
    return PodstawaZwolnienia.ROZPORZADZENIE


def _dzien_zaliczki(rodzaj: RodzajFaktury, wiersz: baza.WierszFaktury) -> date | None:
    # Przy zaliczce dzień zaliczki to data sprzedaży, bo wpłata już dotyczy tej dostawy; inaczej dzień zapłaty przed.
    if rodzaj in (RodzajFaktury.ZAL, RodzajFaktury.KOR_ZAL):
        return _data_opcjonalna(wiersz.data_sprzedazy)
    return _data_opcjonalna(wiersz.zaplata_przed_sprzedaza)


def _wiersz_stawki(wiersz: baza.WierszPozycji) -> WierszStawki:
    return WierszStawki(
        stawka=wiersz.stawka,
        netto=wymagane(wiersz.netto_gr, "netto_gr"),
        podatek=wymagane(wiersz.vat_gr, "vat_gr"),
        netto_wal=None if wiersz.netto_wal is None else Decimal(wiersz.netto_wal),
        podatek_wal=None if wiersz.vat_wal is None else Decimal(wiersz.vat_wal),
    )


def _pozycja(wiersz: baza.WierszPozycji, oznaczenie: OznaczenieOss) -> PozycjaDoVat:
    return PozycjaDoVat(
        id=wymagane(wiersz.id, "id"),
        lp=wiersz.lp,
        nazwa=wymagane(wiersz.nazwa, "nazwa"),
        stawka=wiersz.stawka,
        netto=wymagane(wiersz.netto_gr, "netto_gr"),
        podatek=wymagane(wiersz.vat_gr, "vat_gr"),
        zalacznik_15=bool(wiersz.zalacznik_15),
        oss_rodzaj=None if oznaczenie.rodzaj is None else oznaczenie.rodzaj.value,
        oss_stawka=oznaczenie.stawka,
    )


def _data_opcjonalna(wartosc: str | None) -> date | None:
    return None if wartosc is None else date.fromisoformat(wartosc)


def _bool_opcjonalny(wartosc: int | None) -> bool | None:
    return None if wartosc is None else bool(wartosc)


def _pierwsza(*wartosci: str | None) -> date:
    return wymagane(_pierwsza_opcjonalna(*wartosci), "data")


def _pierwsza_opcjonalna(*wartosci: str | None) -> date | None:
    for wartosc in wartosci:
        if wartosc is not None:
            return date.fromisoformat(wartosc)
    return None


def liczby_faktur(k: Kontekst, okres: Okres) -> tuple[LiczbaFaktur, ...]:
    """Liczby faktur każdego kontrahenta z kartoteki i z faktur. Kontrahent bez faktur w okresie ma zera."""
    return tuple(
        LiczbaFaktur(
            identyfikator=str(wiersz["identyfikator"]),
            sprzedaz=int(wiersz["sprzedaz"]),
            zakup=int(wiersz["zakup"]),
            nabywca=bool(wiersz["nabywca"]),
            dostawca=bool(wiersz["dostawca"]),
        )
        for wiersz in baza_odczyt.liczby_wiersze(k.conn, okres)
    )


def wpisy_do_dokumentu(k: Kontekst, p: SzukajWpisu) -> tuple[TrafienieWpisu, ...]:
    """Czynne dokumenty celu uszeregowane pod kryteria. Oddaje najwyżej `p.limit` wierszy."""
    if p.limit < 0:
        raise ValueError("Limit wyników wyszukiwania nie może być ujemny: błąd programu.")
    wiersze = baza_odczyt.wpisy_wiersze(
        k.conn,
        p.cel,
        tekst=p.tekst,
        kwota_gr=_grosze(p.kwota),
        dzien=p.dzien,
        limit=p.limit,
    )
    return tuple(_trafienie(p.cel, wiersz) for wiersz in wiersze)


def wpis_dokumentu(k: Kontekst, cel: CelDokumentu, wiersz_id: int) -> TrafienieWpisu | None:
    """Dokument o tym id albo None przy braku wiersza, wycofanego i odrzuconego."""
    wiersze = baza_odczyt.wpisy_wiersze(
        k.conn, cel, tekst=None, kwota_gr=None, dzien=None, limit=1, wiersz_id=wiersz_id
    )
    return None if not wiersze else _trafienie(cel, wiersze[0])


def _grosze(kwota: Decimal | None) -> int | None:
    return None if kwota is None else int((kwota * 100).to_integral_value(rounding=ROUND_HALF_UP))


def _trafienie(cel: CelDokumentu, wiersz: sqlite3.Row) -> TrafienieWpisu:
    brutto_gr = wiersz["brutto_gr"]
    return TrafienieWpisu(
        cel=cel,
        wiersz_id=int(wiersz["wiersz_id"]),
        numer=str(wiersz["numer"]),
        opis=str(wiersz["opis"]),
        dzien=_data_opcjonalna(wiersz["dzien"]),
        kwota=None if brutto_gr is None else z_groszy(int(brutto_gr)),
        zaksiegowany=bool(wiersz["zaksiegowany"]),
    )
