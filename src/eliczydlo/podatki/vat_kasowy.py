"""Metoda kasowa VAT po stronie sprzedaży (art. 21 ustawy o VAT).

Mały podatnik na metodzie kasowej rozlicza podatek z dnia otrzymania zapłaty (art. 21 ust. 1).
Część zapłaty daje obowiązek w tej części. Dla nabywcy niebędącego czynnym podatnikiem VAT
obowiązek musi powstać najpóźniej 180. dnia od wykonania usługi albo wydania towaru (pkt 2),
więc reszta należności wchodzi do rozliczenia w tym dniu, nawet bez zapłaty. Przy czynnym
nabywcy (pkt 1) jest tylko zapłata.

Moduł liczy zdarzenia obowiązku z kwot faktury i listy zapłat. Nic nie zapisuje: wiersze
rejestru i zapłaty leżą w bazie, a ten moduł tylko je czyta i dzieli. Zaokrąglenie idzie
od sumy skumulowanej, więc po ostatniej zapłacie kwoty sumują się do faktury co do grosza.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.faktury.odtworz import nr_ksef_korygowanych_zakupu
from eliczydlo.podatki import maly_podatnik as podatki_maly
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import rejestr_regul
from eliczydlo.podatki.momenty import okres_miesieczny

_GROSZ = Decimal("0.01")

#: Pary kolumn rejestru sprzedaży objęte metodą kasową: (kolumna podstawy, kolumna VAT).
#: Stawki 0 % i zw nie mają kolumny VAT. Faktury z innymi stawkami (np I, np II, 0 WDT,
#: 0 EX) nie wchodzą na metodę kasową, bo `faktury.wystaw` ich nie wystawia w tym trybie.
PARY_KOLUMN: tuple[tuple[str, str | None], ...] = (
    ("k_10", None),
    ("k_13", None),
    ("k_15", "k_16"),
    ("k_17", "k_18"),
    ("k_19", "k_20"),
)

#: Kolumny K, które dzielą się między zapłaty (wszystkie pary powyżej).
KOLUMNY_KWOT: tuple[str, ...] = tuple(k for para in PARY_KOLUMN for k in para if k is not None)


@dataclass(frozen=True)
class Zdarzenie:
    """Część obowiązku podatkowego z jednego dnia (zapłaty albo 180. dnia)."""

    data: date
    #: Kwoty K (netto w kolumnach podstaw, VAT w kolumnach VAT) dla tej części.
    kwoty: Mapping[str, Decimal]

    @property
    def okres(self) -> str:
        return okres_miesieczny(self.data)

    @property
    def brutto(self) -> Decimal:
        return sum(self.kwoty.values(), Decimal("0"))


def dzien_180(data_wykonania: date) -> date:
    """180. dzień od wykonania usługi albo wydania towaru (art. 21 ust. 1 pkt 2)."""
    dni = int(rejestr_regul.wartosc(rejestr_regul.VAT_DNI_KASOWA_NABYWCA_NIECZYNNY, data_wykonania))
    return data_wykonania + timedelta(days=dni)


def _czesc(wartosc: Decimal, skumulowane: Decimal, calosc: Decimal) -> Decimal:
    """Część `wartosc` przypadająca na zapłaty do `skumulowane` z `calosc` (zaokrąglona do grosza)."""
    return (wartosc * skumulowane / calosc).quantize(_GROSZ, rounding=ROUND_HALF_UP)


def rozloz(
    kwoty_faktury: Mapping[str, Decimal],
    zaplaty: Sequence[tuple[date, Decimal]],
    *,
    data_wykonania: date,
    czynny_nabywca: bool,
) -> tuple[Zdarzenie, ...]:
    """Obowiązek podatkowy faktury z metodą kasową rozbity na zdarzenia.

    `kwoty_faktury`: kwoty K faktury (podstawy i VAT w PLN) kluczem nazwy kolumny.
    `zaplaty`: pary (dzień zapłaty, kwota brutto). Zapłata po 180. dniu nabywcy niebędącego
    czynnym nie daje już obowiązku (reszta weszła w dniu 180.), więc jest pomijana.
    Dla nabywcy niebędącego czynnym dzień 180. dostaje resztę należności, jeśli coś zostało.

    Nadpłata (suma zapłat ponad brutto faktury) to błąd danych, nie zdarzenie."""
    podstawy = {k: Decimal(str(kwoty_faktury.get(k, "0"))) for k in KOLUMNY_KWOT}
    calosc = sum(
        (podstawy[base] + (podstawy[vat] if vat else Decimal("0")) for base, vat in PARY_KOLUMN),
        Decimal("0"),
    )
    if calosc <= 0:
        return ()

    limit = None if czynny_nabywca else dzien_180(data_wykonania)
    przyjete = sorted(
        (d, kwota) for d, kwota in zaplaty if limit is None or d <= limit
    )
    if sum((kwota for _, kwota in przyjete), Decimal("0")) > calosc:
        raise NieprawidloweDaneError(
            "Zapłaty za fakturę przekraczają jej wartość brutto. Metoda kasowa nie wylicza nadpłaty: "
            "sprawdź wpisane zapłaty.",
            kod="podatki.vat_kasowy_nadplata",
        )

    zdarzenia: list[Zdarzenie] = []
    skumulowane = Decimal("0")

    def dodaj(dzien: date, kwota: Decimal) -> None:
        nonlocal skumulowane
        nowe = skumulowane + kwota
        kwoty: dict[str, Decimal] = {}
        for base, vat in PARY_KOLUMN:
            kwoty[base] = _czesc(podstawy[base], nowe, calosc) - _czesc(podstawy[base], skumulowane, calosc)
            if vat is not None:
                kwoty[vat] = _czesc(podstawy[vat], nowe, calosc) - _czesc(podstawy[vat], skumulowane, calosc)
        skumulowane = nowe
        zdarzenia.append(Zdarzenie(data=dzien, kwoty={k: v for k, v in kwoty.items() if v != 0}))

    for dzien, kwota in przyjete:
        if kwota > 0:
            dodaj(dzien, kwota)
    if limit is not None and skumulowane < calosc:
        dodaj(limit, calosc - skumulowane)
    return tuple(zdarzenia)


def wymagaj_metody_kasowej(conn: sqlite3.Connection, *, dzien: date, jpk: str | None = None) -> None:
    """Odmowa, gdy profil obowiązujący `dzien` nie pozwala na metodę kasową: profil musi być
    kwartalny (art. 99 ust. 2 ustawy o VAT), a podatnik mały (art. 2 pkt 25). `jpk` to nazwa pliku
    ("V7M" albo "V7K") przy generowaniu JPK; przy wystawianiu faktury `None`."""
    profil = podatki_profil.obowiazujacy(conn, dzien)
    if profil.czestotliwosc_jpk != "kwartalna":
        raise PodatkiError(podatki_profil.TEKST_METODA_KASOWA_TAK, kod="podatki.profil")
    if jpk == "V7M":
        raise PodatkiError(
            "JPK_V7M nie wychodzi za okres na metodzie kasowej: mały podatnik na tej metodzie składa "
            "deklaracje kwartalne (art. 99 ust. 2 ustawy o VAT), czyli JPK_V7K.",
            kod="jpk.v7m_metoda_kasowa",
        )
    wymagaj_maly_podatnik_kasowa(conn, rok=dzien.year)


def wymagaj_maly_podatnik_kasowa(conn: sqlite3.Connection, *, rok: int) -> None:
    """Odmowa wyboru metody kasowej, gdy sprzedaż roku poprzedniego przekroczyła limit małego
    podatnika (art. 2 pkt 25 i art. 21 ust. 1 ustawy o VAT). Zerowa sprzedaż przechodzi bez kursu,
    każda inna wymaga potwierdzonego kursu euro (`maly-podatnik kurs zapisz`)."""
    obrot = podatki_maly.obrot_sprzedazy_vat_roku(conn, rok - 1)
    if obrot == 0:
        return
    try:
        profil = podatki_profil.obowiazujacy(conn, date(rok, 1, 1))
    except PodatkiError:
        profil = None
    klucz = (
        rejestr_regul.MALY_PODATNIK_VAT_POSREDNIK_EURO
        if profil is not None and profil.posrednik_art2pkt25b
        else rejestr_regul.MALY_PODATNIK_VAT_EURO
    )
    if not podatki_maly.czy_maly_podatnik(conn, klucz=klucz, rok=rok, obrot_roku_poprzedniego=obrot):
        raise PodatkiError(
            f"Sprzedaż z VAT w {rok - 1} r. wynosi {obrot} zł, powyżej limitu małego podatnika na "
            f"{rok} r. (art. 2 pkt 25 ustawy o VAT). Metody kasowej nie wybiera się, więc faktura "
            "nie wychodzi z programu z tą odpowiedzią; rozlicz VAT według zasad ogólnych.",
            kod="podatki.vat_kasowy_nie_maly_podatnik",
        )


def czynny_nabywca_z_wykazu(conn: sqlite3.Connection, nip: str) -> bool | None:
    """Stan nabywcy z ostatniego sprawdzenia w wykazie (`kontrahenci_cache`): `True` czynny,
    `False` inny, `None` gdy wykaz nie znał podmiotu. `None` to odmowa, nie zgadywanie."""
    wiersz = conn.execute("SELECT status_vat FROM kontrahenci_cache WHERE nip = ?", (nip,)).fetchone()
    if wiersz is None or wiersz[0] is None:
        return None
    return str(wiersz[0]).strip().lower() == "czynny"


def wiersze_okresu(conn: sqlite3.Connection, okres: str) -> list[tuple[dict, dict]]:
    """Wiersze JPK z metody kasowej za `okres`: pary (dane wiersza rejestru faktury, kwoty K części).

    Zapłaty idą z `wyciag_pozycja` (dodatnia kwota przypisana do faktury) i z `vat_kasowy_zaplata`.
    Dane wiersza są te same co w `jpk.dane.zbierz`, więc wiersz części wygląda jak wiersz rejestru."""
    conn.row_factory = sqlite3.Row
    faktury = conn.execute(
        "SELECT w.*, f.nabywca_kod_kraju, f.nabywca_rodzaj_id, "
        "COALESCE(f.nr_ksef, w.nr_ksef) AS nr_ksef_jpk "
        "FROM rejestr_vat_sprzedaz w LEFT JOIN faktura_sprzedazy f ON f.id = w.faktura_sprzedazy_id "
        "WHERE w.kasowa = 1 ORDER BY w.faktura_sprzedazy_id"
    ).fetchall()
    wynik: list[tuple[dict, dict]] = []
    for faktura in faktury:
        zaplaty: list[tuple[date, Decimal]] = []
        for wiersz in conn.execute(
            "SELECT data_waluty, kwota FROM wyciag_pozycja WHERE faktura_sprzedazy_id = ?",
            (faktura["faktura_sprzedazy_id"],),
        ):
            kwota = Decimal(wiersz["kwota"])
            if kwota > 0:
                zaplaty.append((date.fromisoformat(wiersz["data_waluty"]), kwota))
        for wiersz in conn.execute(
            "SELECT data_zaplaty, kwota_brutto FROM vat_kasowy_zaplata WHERE faktura_sprzedazy_id = ?",
            (faktura["faktura_sprzedazy_id"],),
        ):
            zaplaty.append((date.fromisoformat(wiersz["data_zaplaty"]), Decimal(wiersz["kwota_brutto"])))
        data_wykonania = date.fromisoformat(faktura["data_sprzedazy"] or faktura["data_wystawienia"])
        kwoty_faktury = {k: Decimal(faktura[k]) for k in KOLUMNY_KWOT if faktura[k] is not None}
        for zdarzenie in rozloz(
            kwoty_faktury,
            zaplaty,
            data_wykonania=data_wykonania,
            czynny_nabywca=bool(faktura["nabywca_czynny"]),
        ):
            if zdarzenie.okres != okres:
                continue
            kwoty = {k: v for k, v in zdarzenie.kwoty.items() if v != 0}
            wynik.append((dict(faktura), kwoty))
    return wynik


def rozloz_zakup(
    kwoty: Mapping[str, Decimal],
    brutto: Decimal,
    zaplaty: Sequence[tuple[date, Decimal]],
) -> tuple[Zdarzenie, ...]:
    """Część zakupu na metodzie kasowej przypadająca na każdą zapłatę (art. 86 ust. 10e ustawy o VAT).

    `kwoty`: netto i VAT do odliczenia faktury (PLN) kluczem nazwy kolumny rejestru zakupu.
    `brutto`: brutto faktury, do którego zapłaty są stosunkiem. Netto i VAT dzielą się tym samym
    stosunkiem, a zaokrąglenie idzie od sumy skumulowanej, więc części sumują się do faktury.
    Zapłaty o kwocie zero i mniejszej nie dają części."""
    if brutto <= 0:
        return ()
    zdarzenia: list[Zdarzenie] = []
    skumulowane = Decimal("0")
    for dzien, kwota in sorted(zaplaty):
        if kwota <= 0:
            continue
        nowe = skumulowane + kwota
        czesc = {
            kolumna: _czesc(wartosc, nowe, brutto) - _czesc(wartosc, skumulowane, brutto)
            for kolumna, wartosc in kwoty.items()
        }
        skumulowane = nowe
        zdarzenia.append(Zdarzenie(data=dzien, kwoty={k: v for k, v in czesc.items() if v != 0}))
    return tuple(zdarzenia)


def zaplaty_zakupu(conn: sqlite3.Connection, faktura_zakupu_id: int) -> list[tuple[date, Decimal]]:
    """Zapłaty brutto za zakup: wiersze dopasowanego wyciągu z ujemną kwotą (wydatek), gotówka
    z `zaplata_bez_rachunku` i ręczne zapłaty spoza wyciągu z `vat_kasowy_zaplata_zakup`."""
    zaplaty: list[tuple[date, Decimal]] = []
    for data_waluty, kwota in conn.execute(
        "SELECT data_waluty, kwota FROM wyciag_pozycja WHERE faktura_zakupu_id = ?", (faktura_zakupu_id,)
    ):
        if Decimal(kwota) < 0:
            zaplaty.append((date.fromisoformat(data_waluty), -Decimal(kwota)))
    for data, kwota in conn.execute(
        "SELECT data, kwota FROM zaplata_bez_rachunku WHERE faktura_zakupu_id = ?", (faktura_zakupu_id,)
    ):
        zaplaty.append((date.fromisoformat(data), Decimal(kwota)))
    for data_zaplaty, kwota in conn.execute(
        "SELECT data_zaplaty, kwota_brutto FROM vat_kasowy_zaplata_zakup WHERE faktura_zakupu_id = ?",
        (faktura_zakupu_id,),
    ):
        zaplaty.append((date.fromisoformat(data_zaplaty), Decimal(kwota)))
    return zaplaty


def _wiersze(conn: sqlite3.Connection, sql: str) -> list[dict]:
    """Wiersze zapytania jako słowniki po nazwach kolumn, bez zmiany `row_factory` połączenia."""
    kursor = conn.execute(sql)
    kolumny = [opis[0] for opis in kursor.description]
    return [dict(zip(kolumny, wiersz)) for wiersz in kursor.fetchall()]


def _pierwotne_korekty(conn: sqlite3.Connection, korekta: dict) -> list[tuple[int, Decimal, bool]]:
    """Faktury pierwotne korekty zakupu: dla każdego `DaneFaKorygowanej` z XML korekty (id, brutto, czy była na
    metodzie kasowej wg wiersza rejestru). Fakturę wskazuje numer KSeF; bez wskazania, bez jednej pewnej
    faktury albo bez wiersza rejestru program odmawia, nie zgaduje."""
    dowod = f"{korekta['dowod_zakupu']} (faktura zakupu id={korekta['faktura_zakupu_id']})"
    try:
        numery = nr_ksef_korygowanych_zakupu(conn, korekta["faktura_zakupu_id"])
    except ValueError as blad:
        raise NieprawidloweDaneError(
            f"Korekta zakupu {dowod}: nie da się odczytać, które faktury koryguje. {blad}",
            kod="podatki.vat_kasowy_korekta_bez_faktury",
        ) from blad
    if not numery:
        raise NieprawidloweDaneError(
            f"Korekta zakupu {dowod} nie wskazuje faktury korygowanej (NrKSeFFaKorygowanej w XML), więc program "
            "nie wie, czy VAT z tego zakupu został odliczony.",
            kod="podatki.vat_kasowy_korekta_bez_faktury",
        )
    if any(nr is None for nr in numery):
        raise NieprawidloweDaneError(
            f"Korekta zakupu {dowod} koryguje fakturę spoza KSeF (bez NrKSeFFaKorygowanej). Program nie zna jej "
            "zapisu VAT, więc nie liczy zmniejszenia.",
            kod="podatki.vat_kasowy_korekta_bez_faktury",
        )
    wynik: list[tuple[int, Decimal, bool]] = []
    for nr_ksef in numery:
        pierwotne = conn.execute("SELECT id, brutto FROM faktura_zakupu WHERE nr_ksef = ?", (nr_ksef,)).fetchall()
        if len(pierwotne) != 1:
            raise NieprawidloweDaneError(
                f"Korekta zakupu {dowod} koryguje fakturę {nr_ksef}, a takich faktur w bazie jest {len(pierwotne)}. "
                "Bez jednej pewnej faktury pierwotnej program nie liczy odliczenia.",
                kod="podatki.vat_kasowy_korekta_bez_faktury",
            )
        pierwotna_id, brutto = pierwotne[0]
        rejestr = conn.execute(
            "SELECT kasowa FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (pierwotna_id,)
        ).fetchone()
        if rejestr is None:
            raise NieprawidloweDaneError(
                f"Korekta zakupu {dowod} koryguje fakturę {nr_ksef} (id={pierwotna_id}), która nie ma wiersza "
                "rejestru VAT zakupu. Bez niego program nie wie, czy była na metodzie kasowej.",
                kod="podatki.vat_kasowy_korekta_bez_faktury",
            )
        wynik.append((pierwotna_id, Decimal(str(brutto)), bool(rejestr[0])))
    return wynik


def _data_pelnej_zaplaty(zaplaty: Sequence[tuple[date, Decimal]], brutto: Decimal) -> date | None:
    """Dzień, w którym zapłaty narastająco osiągają brutto faktury; `None`, gdy nigdy."""
    skumulowane = Decimal("0")
    for data, kwota in sorted(zaplaty):
        skumulowane += kwota
        if skumulowane >= brutto:
            return data
    return None


def _zmniejszenie_w_okresie(conn: sqlite3.Connection, korekta: dict, okres: str) -> bool:
    """Czy korekta zakupu zmniejsza odliczenie w `okres` (K to okres wiersza korekty).

    Zmniejszenie wchodzi w okresie, w którym odliczenie faktury pierwotnej jest wykazane (art. 86 ust. 19a zd. 2
    ustawy o VAT). Na metodzie kasowej to okres zapłaty (art. 86 ust. 10e), więc zapłaty liczą się do końca
    okresu korekty. Faktura, której do końca K nie zapłacono w całości, nie ma jeszcze odliczenia do
    zmniejszenia: zmniejszenie idzie w okres pełnej zapłaty. Dlatego korekta ze zapłatą po K nie daje odmowy
    w K, a daje zmniejszenie w okresie tej zapłaty. Gdy faktura nigdy nie została zapłacona, odmawia w K.

    Korekta zbiorcza (kilka faktur pierwotnych) z fakturą kasową niezapłaconą do końca K odmawia w K i później:
    XML nie dzieli kwoty korekty na faktury, a program nie zgaduje podziału. Okresy przed K nie są dotknięte."""
    k = korekta["okres"]
    if okres < k:
        return False
    pierwotne = _pierwotne_korekty(conn, korekta)
    niezaplacone_w_k = []
    for pierwotna_id, brutto, kasowa in pierwotne:
        if not kasowa:
            continue
        data_pelna = _data_pelnej_zaplaty(zaplaty_zakupu(conn, pierwotna_id), brutto)
        if data_pelna is None or okres_miesieczny(data_pelna) > k:
            niezaplacone_w_k.append((pierwotna_id, data_pelna))
    if not niezaplacone_w_k:
        return okres == k
    if len(pierwotne) > 1:
        raise NieprawidloweDaneError(
            f"Korekta zakupu {korekta['dowod_zakupu']} (faktura zakupu id={korekta['faktura_zakupu_id']}) koryguje "
            f"{len(pierwotne)} faktury, a faktura na metodzie kasowej nie jest zapłacona w całości do końca "
            "okresu korekty. Program nie dzieli kwot korekty między faktury: podziel korektę na osobne korekty "
            "dla każdej faktury.",
            kod="podatki.vat_kasowy_korekta_zbiorcza_niezaplacona",
        )
    _, data_pelna = niezaplacone_w_k[0]
    if data_pelna is None:
        if okres == k:
            raise NieprawidloweDaneError(
                f"Korekta zakupu {korekta['dowod_zakupu']} koryguje fakturę na metodzie kasowej, która nie jest "
                "zapłacona w całości. Metoda kasowa odlicza VAT przy zapłacie, więc korekta zmniejsza odliczenie "
                "dopiero po zapłaceniu całej faktury pierwotnej. Program nie rozkłada korekty na część zapłaty.",
                kod="podatki.vat_kasowy_korekta_niezaplacona",
            )
        return False
    return okres == okres_miesieczny(data_pelna)


def zakupy_okresu(conn: sqlite3.Connection, okres: str) -> list[tuple[dict, dict]]:
    """Wiersze JPK z zakupu na metodzie kasowej za `okres`: pary (dane wiersza rejestru zakupu,
    kwoty K części). Odliczenie powstaje w okresie zapłaty, więc okres części to miesiąc zapłaty.

    Zapłaty przekraczające brutto faktury to błąd danych: nadpłaty nie ma w tej metodzie.

    Korekta zakupu z ujemnym brutto nie ma zapłat, które by ją rozkładały. Jej kwoty (ujemne) idą w całości
    w okresie, w którym zmniejszenie się wykazuje (`_zmniejszenie_w_okresie`): okresie korekty, a przy fakturze
    pierwotnej na metodzie kasowej, zapłaconej w całości dopiero później, w okresie tej zapłaty. Korekta ze
    zapłatami, których nikt nie rozkłada, to odmowa, tak samo jak korekta niezapłaconej albo częściowo
    zapłaconej faktury pierwotnej."""
    wynik: list[tuple[dict, dict]] = []
    wiersze = _wiersze(
        conn,
        "SELECT z.*, f.brutto AS brutto_faktury FROM rejestr_vat_zakup z "
        "JOIN faktura_zakupu f ON f.id = z.faktura_zakupu_id "
        "WHERE z.kasowa = 1 AND z.prawo_do_odliczenia != 'brak' ORDER BY z.faktura_zakupu_id",
    )
    for wiersz in wiersze:
        brutto = Decimal(wiersz["brutto_faktury"])
        kolumna_netto, kolumna_vat = ("k_40", "k_41") if wiersz["srodek_trwaly"] else ("k_42", "k_43")
        kwoty = {kolumna_netto: Decimal(wiersz[kolumna_netto]), kolumna_vat: Decimal(wiersz[kolumna_vat])}
        zaplaty = zaplaty_zakupu(conn, wiersz["faktura_zakupu_id"])
        if brutto < 0:
            if zaplaty:
                raise NieprawidloweDaneError(
                    f"Korekta zakupu {wiersz['dowod_zakupu']} (faktura zakupu id={wiersz['faktura_zakupu_id']}) "
                    "ma zapłaty, a metoda kasowa ich dla korekty nie rozkłada. Usuń zapłaty korekty "
                    "albo zaksięguj ją bez metody kasowej.",
                    kod="podatki.vat_kasowy_korekta_zaplata",
                )
            kwoty_korekty = {k: v for k, v in kwoty.items() if v != 0}
            if kwoty_korekty and _zmniejszenie_w_okresie(conn, wiersz, okres):
                wynik.append((wiersz, kwoty_korekty))
            continue
        if sum((kwota for _, kwota in zaplaty), Decimal("0")) > brutto:
            raise NieprawidloweDaneError(
                f"Zakup {wiersz['dowod_zakupu']} (faktura zakupu id={wiersz['faktura_zakupu_id']}): zapłaty "
                f"przekraczają brutto {brutto} zł. Metoda kasowa nie wylicza nadpłaty: sprawdź wpisane zapłaty.",
                kod="podatki.vat_kasowy_zakup_nadplata",
            )
        for zdarzenie in rozloz_zakup(kwoty, brutto, zaplaty):
            if zdarzenie.okres == okres:
                wynik.append((wiersz, dict(zdarzenie.kwoty)))
    return wynik
