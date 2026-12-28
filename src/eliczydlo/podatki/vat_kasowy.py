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
from eliczydlo.podatki import status_vat as kartoteka_vat
from eliczydlo.podatki.momenty import okres_miesieczny

_GROSZ = Decimal("0.01")

#: Stawki faktury, które metoda kasowa rozkłada na zapłaty (23, 8, 5, 0 i zw). `faktury.wystaw` odmawia przed
#: rezerwacją numeru faktury z innymi stawkami, a `wiersze_okresu` odmawia wierszom, które je już nioszą.
STAWKI_KASOWE: tuple[str, ...] = ("23", "8", "5", "0", "zw")

#: Kolumny rejestru sprzedaży poza `PARY_KOLUMN`: WDT (K_21), eksport (K_22), np I (K_11) i np II (K_11, K_12).
#: Kwota w nich na metodzie kasowej to odmowa, bo zapłaty by ją pominęły, a `calosc` by jej nie liczył.
_KOLUMNY_BEZ_METODY_KASOWEJ: tuple[str, ...] = ("k_11", "k_12", "k_21", "k_22")

#: Pary kolumn rejestru sprzedaży objęte metodą kasową: (kolumna podstawy, kolumna VAT).
#: Stawki 0 % i zw nie mają kolumny VAT.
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


def _pierwszy_dzien_czynny(conn: sqlite3.Connection, dni: tuple[date, date]) -> date | None:
    """Pierwszy dzień z przedziału `dni` (włącznie), w którym kartoteka VAT jest czynna; `None`, gdy takiego nie ma."""
    dzien = dni[0]
    while dzien <= dni[1]:
        okres = kartoteka_vat.na_dzien(conn, dzien)
        if okres is not None and okres.status_vat == "czynny":
            return dzien
        dzien += timedelta(days=1)
    return None


def wymagaj_metody_kasowej(
    conn: sqlite3.Connection, *, dni: tuple[date, date], jpk: str | None = None, od_dzialalnosci: date | None = None
) -> None:
    """Odmowa, gdy kartoteka VAT pierwszego dnia CZYNNEGO w `dni` (pierwszy i ostatni dzień okresu albo jeden dzień
    faktury) nie pozwala na metodę kasową: kartoteka musi być kwartalna (art. 99 ust. 2 ustawy o VAT), a podatnik
    mały (art. 2 pkt 25). Dni nieczynne pomija: wiersz zwolnionego przed rejestracją nie ma częstotliwości i nie
    rozstrzyga metody. Bez dnia czynnego nie ma metody do sprawdzenia. `jpk` to nazwa pliku ("V7M" albo "V7K") przy
    generowaniu JPK; przy wystawianiu faktury `None`."""
    dzien = _pierwszy_dzien_czynny(conn, dni)
    if dzien is None:
        return
    kartoteka = kartoteka_vat.wymagaj_na_dzien(conn, dzien)
    if kartoteka.czestotliwosc_jpk is None:
        # Stary wiersz spółki bez częstotliwości: program nie wie, czy metoda kasowa jest dopuszczalna.
        raise PodatkiError(
            f"Kartoteka VAT na dzień {dzien.isoformat()} nie ma częstotliwości JPK, więc program nie "
            "rozstrzyga, czy metoda kasowa jest dopuszczalna. Uzupełnij kartotekę statusu VAT spółki "
            "(`vat-spolki popraw`).",
            kod="podatki.profil",
        )
    if kartoteka.czestotliwosc_jpk != "kwartalna":
        raise PodatkiError(podatki_profil.TEKST_METODA_KASOWA_TAK, kod="podatki.profil")
    if jpk == "V7M":
        raise PodatkiError(
            "JPK_V7M nie wychodzi za okres na metodzie kasowej: mały podatnik na tej metodzie składa "
            "deklaracje kwartalne (art. 99 ust. 2 ustawy o VAT), czyli JPK_V7K.",
            kod="jpk.v7m_metoda_kasowa",
        )
    wymagaj_maly_podatnik_kasowa(conn, rok=dzien.year, od_dzialalnosci=od_dzialalnosci)
    wymagaj_nie_przekroczono_w_roku(conn, dzien=dzien)


def wymagaj_maly_podatnik_kasowa(conn: sqlite3.Connection, *, rok: int, od_dzialalnosci: date | None = None) -> None:
    """Odmowa wyboru metody kasowej, gdy sprzedaż roku poprzedniego przekroczyła limit małego
    podatnika (art. 2 pkt 25 i art. 21 ust. 1 ustawy o VAT). Zerowa sprzedaż przechodzi bez kursu,
    każda inna wymaga potwierdzonego kursu euro (`maly-podatnik kurs zapisz`)."""
    obrot = podatki_maly.obrot_roku_poprzedniego_pewny(conn, rok=rok, od_dzialalnosci=od_dzialalnosci)
    if obrot == 0:
        return
    if not _maly_podatnik_w_limicie(conn, rok=rok, obrot=obrot):
        raise PodatkiError(
            f"Sprzedaż z VAT w {rok - 1} r. wynosi {obrot} zł, powyżej limitu małego podatnika na "
            f"{rok} r. (art. 2 pkt 25 ustawy o VAT). Metody kasowej nie wybiera się, więc faktura "
            "nie wychodzi z programu z tą odpowiedzią; rozlicz VAT według zasad ogólnych.",
            kod="podatki.vat_kasowy_nie_maly_podatnik",
        )


def _maly_podatnik_w_limicie(conn: sqlite3.Connection, *, rok: int, obrot: Decimal) -> bool:
    """Czy `obrot` sprzedaży mieści się w limicie małego podatnika na `rok`. Klucz limitu (zwykły albo pośrednika)
    bierze się z profilu obowiązującego na 1 stycznia `rok`."""
    try:
        profil = podatki_profil.obowiazujacy(conn, date(rok, 1, 1))
    except PodatkiError:
        profil = None
    klucz = (
        rejestr_regul.MALY_PODATNIK_VAT_POSREDNIK_EURO
        if profil is not None and profil.posrednik_art2pkt25b
        else rejestr_regul.MALY_PODATNIK_VAT_EURO
    )
    return podatki_maly.czy_maly_podatnik(conn, klucz=klucz, rok=rok, obrot_roku_poprzedniego=obrot)


def wymagaj_nie_przekroczono_w_roku(conn: sqlite3.Connection, *, dzien: date) -> None:
    """Odmowa, gdy sprzedaż narastająco od 1 stycznia do końca poprzedniego kwartału przekroczyła limit małego
    podatnika. Mały podatnik traci metodę kasową od rozliczenia za miesiąc następujący po kwartale, w którym
    przekroczył limit (art. 21 ust. 4 ustawy o VAT), więc dla `dzien` w kwartale K sprawdza się koniec K-1.
    Dzień w pierwszym kwartale nie ma poprzedniego kwartału w roku: tu sprawdza tylko rok poprzedni."""
    if dzien.month <= 3:
        return
    koniec_kwartalu = 3 * ((dzien.month - 1) // 3)
    okres_do = f"{dzien.year:04d}-{koniec_kwartalu:02d}"
    obrot = podatki_maly.obrot_sprzedazy_vat_okresow(conn, od=f"{dzien.year:04d}-01", do=okres_do)
    if obrot == 0:
        return
    if not _maly_podatnik_w_limicie(conn, rok=dzien.year, obrot=obrot):
        raise PodatkiError(
            f"Sprzedaż z VAT od początku {dzien.year} r. do {okres_do} wynosi {obrot} zł, powyżej limitu małego "
            "podatnika (art. 2 pkt 25 ustawy o VAT). Od rozliczenia za miesiąc po tym kwartale nie rozlicza się "
            "metodą kasową (art. 21 ust. 4 ustawy o VAT), więc faktury na metodzie kasowej nie wychodzą z programu; "
            "rozlicz VAT według zasad ogólnych.",
            kod="podatki.vat_kasowy_utrata_w_roku",
        )


def czynny_nabywca_z_wykazu(conn: sqlite3.Connection, nip: str, dzien: date) -> bool | None:
    """Stan nabywcy na `dzien` dostawy z odpowiedzi wykazu zapisanej na ten dzień (`status_vat_dostawcy_na_dzien`,
    migracja 0229): `True` czynny, `False` inny, `None` gdy nikt nie pytał wykazu o ten dzień. Ostatnie sprawdzenie
    z innej daty nie wystarcza: status liczy się na dzień dostawy (art. 21 ust. 1 pkt 1 i 2 ustawy o VAT).
    `None` to odmowa, nie zgadywanie."""
    wiersz = conn.execute(
        "SELECT status_vat FROM status_vat_dostawcy_na_dzien WHERE nip = ? AND dzien = ? "
        "ORDER BY id DESC LIMIT 1",
        (nip, dzien.isoformat()),
    ).fetchone()
    if wiersz is None or wiersz[0] is None:
        return None
    return str(wiersz[0]).strip().lower() == "czynny"


def wiersze_okresu(conn: sqlite3.Connection, okres: str) -> list[tuple[dict, dict]]:
    """Wiersze JPK z metody kasowej za `okres`: pary (dane wiersza rejestru faktury, kwoty K części).

    Zapłaty idą z `wyciag_pozycja` (dodatnia kwota przypisana do faktury) i z `vat_kasowy_zaplata`.
    Dane wiersza są te same co w `jpk.dane.zbierz`, więc wiersz części wygląda jak wiersz rejestru."""
    conn.row_factory = sqlite3.Row
    faktury = conn.execute(
        "SELECT w.*, f.nabywca_kod_kraju, f.nabywca_rodzaj_id, f.nr_ksef AS nr_ksef_faktury, "
        "f.offline_przypadek "
        "FROM rejestr_vat_sprzedaz w LEFT JOIN faktura_sprzedazy f ON f.id = w.faktura_sprzedazy_id "
        "WHERE w.kasowa = 1 AND (f.status IS NULL OR f.status <> 'odrzucona') ORDER BY w.faktura_sprzedazy_id"
    ).fetchall()
    wynik: list[tuple[dict, dict]] = []
    for faktura in faktury:
        for kolumna in _KOLUMNY_BEZ_METODY_KASOWEJ:
            if faktura[kolumna] is not None and Decimal(str(faktura[kolumna])) != Decimal("0"):
                raise NieprawidloweDaneError(
                    f"Faktura {faktura['dowod_sprzedazy']} na metodzie kasowej ma kwotę w {kolumna.upper()}, a metoda "
                    "kasowa nie rozkłada tej stawki (np I, np II, WDT, eksport). JPK nie powstaje, dopóki faktura "
                    "nie zostanie poprawiona.",
                    kod="podatki.vat_kasowy_stawka",
                )
        zaplaty = zaplaty_sprzedazy(conn, faktura["faktura_sprzedazy_id"])
        data_wykonania = date.fromisoformat(faktura["data_sprzedazy"] or faktura["data_wystawienia"])
        kwoty_faktury = {k: Decimal(faktura[k]) for k in KOLUMNY_KWOT if faktura[k] is not None}
        try:
            zdarzenia = rozloz(
                kwoty_faktury,
                zaplaty,
                data_wykonania=data_wykonania,
                czynny_nabywca=bool(faktura["nabywca_czynny"]),
            )
        except NieprawidloweDaneError as blad:
            # Błąd rozkładu blokuje JPK za wszystkie okresy, więc musi wskazać fakturę, którą trzeba poprawić.
            raise NieprawidloweDaneError(f"Faktura {faktura['dowod_sprzedazy']}: {blad}", kod=blad.kod) from blad
        for zdarzenie in zdarzenia:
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


def zaplaty_sprzedazy(conn: sqlite3.Connection, faktura_sprzedazy_id: int) -> list[tuple[date, Decimal]]:
    """Zapłaty brutto za fakturę sprzedaży: dodatnie wiersze dopasowanego wyciągu i ręczne zapłaty
    z `vat_kasowy_zaplata`. Ta sama lista służy metodzie kasowej i ulgom na złe długi (art. 89a)."""
    zaplaty: list[tuple[date, Decimal]] = []
    for data_waluty, kwota in conn.execute(
        "SELECT data_waluty, kwota FROM wyciag_pozycja WHERE faktura_sprzedazy_id = ?",
        (faktura_sprzedazy_id,),
    ):
        if Decimal(kwota) > 0:
            zaplaty.append((date.fromisoformat(data_waluty), Decimal(kwota)))
    # Przydziały rozdzielonej wpłaty (`bank.dopasowanie.rozdziel_wplate`) to zapłaty tej faktury z datą wpłaty.
    for data_waluty, kwota_grosze in conn.execute(
        "SELECT p.data_waluty, a.kwota_grosze FROM wyciag_pozycja_przypisanie a "
        "JOIN wyciag_pozycja p ON p.id = a.pozycja_id WHERE a.faktura_sprzedazy_id = ?",
        (faktura_sprzedazy_id,),
    ):
        zaplaty.append((date.fromisoformat(data_waluty), Decimal(kwota_grosze).scaleb(-2)))
    for data_zaplaty, kwota in conn.execute(
        "SELECT data_zaplaty, kwota_brutto FROM vat_kasowy_zaplata WHERE faktura_sprzedazy_id = ?",
        (faktura_sprzedazy_id,),
    ):
        zaplaty.append((date.fromisoformat(data_zaplaty), Decimal(kwota)))
    return zaplaty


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
    # Przydziały rozdzielonej zapłaty (`bank.dopasowanie.rozdziel_zaplate_zakupu`) to zapłaty tej faktury z datą wydatku.
    for data_waluty, kwota_grosze in conn.execute(
        "SELECT p.data_waluty, a.kwota_grosze FROM wyciag_pozycja_przypisanie_zakup a "
        "JOIN wyciag_pozycja p ON p.id = a.pozycja_id WHERE a.faktura_zakupu_id = ?",
        (faktura_zakupu_id,),
    ):
        zaplaty.append((date.fromisoformat(data_waluty), Decimal(kwota_grosze).scaleb(-2)))
    return zaplaty


def przekroczenie_brutto(conn: sqlite3.Connection, typ: str, faktura_id: int, kwota: Decimal) -> str | None:
    """Zapłata `kwota` dopisana do już zapisanych (z wyciągu i ręcznie) przekroczyłaby brutto faktury na metodzie
    kasowej. Zwraca komunikat z numerem faktury albo `None`. Poza metodą kasową zapłaty nie wchodzą do rozkładu,
    więc nie ma tam czego przekraczać. Nadpłata na metodzie kasowej blokuje JPK za wszystkie okresy, więc
    odmowa idzie przed zapisem dopasowania."""
    if typ == "sprzedaz":
        wiersz = conn.execute(
            "SELECT w.kasowa, f.brutto, f.numer FROM rejestr_vat_sprzedaz w "
            "JOIN faktura_sprzedazy f ON f.id = w.faktura_sprzedazy_id WHERE w.faktura_sprzedazy_id = ?",
            (faktura_id,),
        ).fetchone()
        zaplacone = sum((k for _, k in zaplaty_sprzedazy(conn, faktura_id)), Decimal("0"))
    else:
        wiersz = conn.execute(
            "SELECT z.kasowa, f.brutto, f.numer_faktury FROM rejestr_vat_zakup z "
            "JOIN faktura_zakupu f ON f.id = z.faktura_zakupu_id WHERE z.faktura_zakupu_id = ?",
            (faktura_id,),
        ).fetchone()
        zaplacone = sum((k for _, k in zaplaty_zakupu(conn, faktura_id)), Decimal("0"))
    if wiersz is None or wiersz[0] != 1:
        return None
    brutto = Decimal(wiersz[1])
    if brutto < 0:
        # Korekta z ujemnym brutto dostaje zwrot, nie zapłatę: wpływ przy zakupie, wypływ przy sprzedaży.
        # Zwrot mierzy się z wartością korekty, a nie z zapłatami zwykłej faktury (tam zwrot ma przeciwny znak).
        zwrocone = _zwroty_korekty(conn, typ, faktura_id)
        if zwrocone + abs(kwota) <= -brutto:
            return None
        return (
            f"Korekta {wiersz[2]}: wartość {-brutto} zł, zwrócone już {zwrocone} zł. Zwrot {abs(kwota)} zł "
            "przekroczy wartość korekty. Cofnij błędny zwrot (`podatki vat-kasowy cofnij`) albo sprawdź dopasowanie."
        )
    if zaplacone + kwota <= brutto:
        return None
    return (
        f"Faktura {wiersz[2]}: brutto {brutto} zł, zapłacone już {zaplacone} zł. Wpłata {kwota} zł przekroczy "
        "brutto, a na metodzie kasowej nadpłata nie daje obowiązku podatkowego. Cofnij błędną zapłatę "
        "(`podatki vat-kasowy cofnij`) albo sprawdź dopasowanie."
    )


def _zwroty_korekty(conn: sqlite3.Connection, typ: str, faktura_id: int) -> Decimal:
    """Zwroty za korektę z ujemnym brutto, jako wielkość dodatnia. Z wyciągu zwrot ma kierunek przeciwny do
    zapłaty za zwykłą fakturę: przy zakupie to wpływ (kwota dodatnia), przy sprzedaży wypływ (ujemna).
    Ręczny zwrot to zapłata z ujemną kwotą, jak korekta w `vat_kasowy_zaplata` i `vat_kasowy_zaplata_zakup`."""
    if typ == "sprzedaz":
        zapytanie_wyciagu = "SELECT kwota FROM wyciag_pozycja WHERE faktura_sprzedazy_id = ?"
        zapytanie_reczne = "SELECT kwota_brutto FROM vat_kasowy_zaplata WHERE faktura_sprzedazy_id = ?"
        znak_zwrotu_z_wyciagu = Decimal("-1")
    else:
        zapytanie_wyciagu = "SELECT kwota FROM wyciag_pozycja WHERE faktura_zakupu_id = ?"
        zapytanie_reczne = "SELECT kwota_brutto FROM vat_kasowy_zaplata_zakup WHERE faktura_zakupu_id = ?"
        znak_zwrotu_z_wyciagu = Decimal("1")
    suma = Decimal("0")
    for (kwota,) in conn.execute(zapytanie_wyciagu, (faktura_id,)).fetchall():
        if Decimal(kwota) * znak_zwrotu_z_wyciagu > 0:
            suma += abs(Decimal(kwota))
    for (kwota,) in conn.execute(zapytanie_reczne, (faktura_id,)).fetchall():
        if Decimal(kwota) < 0:
            suma += -Decimal(kwota)
    return suma


def reczna_ta_sama_wplata(
    conn: sqlite3.Connection, typ: str, faktura_id: int, data_wplywu: date, kwota: Decimal
) -> str | None:
    """Ręczna zapłata tej faktury o tej samej kwocie i dniu co pozycja wyciągu: to prawdopodobnie ta sama wpłata,
    policzona dwa razy (raz ręcznie, raz z wyciągu). Program nie rozstrzyga, który zapis jest prawdziwy: zwraca
    odmowę z numerem zapłaty do cofnięcia. `kwota` bez znaku. Inny dzień albo inna kwota to inna wpłata."""
    tabela, klucz = (
        ("vat_kasowy_zaplata", "faktura_sprzedazy_id")
        if typ == "sprzedaz"
        else ("vat_kasowy_zaplata_zakup", "faktura_zakupu_id")
    )
    for zaplata_id, data_zaplaty, kwota_zaplaty in conn.execute(
        f"SELECT id, data_zaplaty, kwota_brutto FROM {tabela} WHERE {klucz} = ?", (faktura_id,)
    ).fetchall():
        if date.fromisoformat(data_zaplaty) == data_wplywu and Decimal(kwota_zaplaty) == kwota:
            return (
                f"Ręczna zapłata nr {zaplata_id} tej faktury ({kwota_zaplaty} zł z dnia {data_zaplaty}) "
                "jest tą samą wpłatą, co pozycja wyciągu: usuń ręczny wpis (`podatki vat-kasowy cofnij`) "
                "i dopasuj wyciąg ponownie, bo inaczej JPK liczy ją dwa razy"
            )
    return None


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
    wynik: list[tuple[int, Decimal, bool]] = []
    for nr_ksef in numery:
        if nr_ksef is None:
            continue
        pierwotne = conn.execute("SELECT id, brutto FROM faktura_zakupu WHERE nr_ksef = ?", (nr_ksef,)).fetchall()
        if len(pierwotne) != 1:
            raise NieprawidloweDaneError(
                f"Korekta zakupu {dowod} koryguje fakturę {nr_ksef}, a takich faktur w bazie jest {len(pierwotne)}. "
                "Bez jednej pewnej faktury pierwotnej program nie liczy odliczenia.",
                kod="podatki.vat_kasowy_korekta_bez_faktury",
            )
        wynik.append(_pierwotna_z_rejestru(conn, dowod, pierwotne[0][0], nr_ksef))
    if any(nr is None for nr in numery):
        # Faktura spoza KSeF nie ma numeru, po którym program ją znajdzie, więc wskazuje ją podział kwoty korekty.
        wpisane = _podzial_korekty(conn, korekta["faktura_zakupu_id"])
        if not wpisane:
            raise NieprawidloweDaneError(
                f"Korekta zakupu {dowod} koryguje fakturę spoza KSeF (bez NrKSeFFaKorygowanej). Program nie zna jej "
                "zapisu VAT, więc nie liczy zmniejszenia. CO ZROBIĆ: wskaż fakturę pierwotną poleceniem "
                f"`podatki vat-kasowy podziel-korekte --korekta {korekta['faktura_zakupu_id']} --czesci ID=KWOTA`.",
                kod="podatki.vat_kasowy_korekta_bez_faktury",
            )
        juz_wskazane = {id_ for id_, _, _ in wynik}
        wynik.extend(
            _pierwotna_z_rejestru(conn, dowod, id_, "spoza KSeF")
            for id_ in sorted(wpisane)
            if id_ not in juz_wskazane
        )
    return wynik


def _pierwotna_z_rejestru(
    conn: sqlite3.Connection, dowod: str, pierwotna_id: int, opis: str
) -> tuple[int, Decimal, bool]:
    """Faktura pierwotna korekty jako (id, brutto, czy kasowa wg wiersza rejestru). Bez wiersza rejestru odmawia."""
    brutto = conn.execute("SELECT brutto FROM faktura_zakupu WHERE id = ?", (pierwotna_id,)).fetchone()[0]
    rejestr = conn.execute(
        "SELECT kasowa FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (pierwotna_id,)
    ).fetchone()
    if rejestr is None:
        raise NieprawidloweDaneError(
            f"Korekta zakupu {dowod} koryguje fakturę {opis} (id={pierwotna_id}), która nie ma wiersza "
            "rejestru VAT zakupu. Bez niego program nie wie, czy była na metodzie kasowej.",
            kod="podatki.vat_kasowy_korekta_bez_faktury",
        )
    return (pierwotna_id, Decimal(str(brutto)), bool(rejestr[0]))


def czy_korekta_spoza_ksef(conn: sqlite3.Connection, korekta_id: int) -> bool:
    """Czy korekta zakupu `korekta_id` koryguje fakturę bez numeru KSeF (NrKSeFN w XML). Korekta, której XML nie daje
    się odczytać, daje `False`: jej odmowę zgłasza `_pierwotne_korekty`."""
    try:
        numery = nr_ksef_korygowanych_zakupu(conn, korekta_id)
    except ValueError:
        return False
    return any(nr is None for nr in numery)


def kandydaci_pierwotnych_spoza_ksef(conn: sqlite3.Connection, korekta_id: int) -> dict[int, Decimal]:
    """Faktury zakupu, z których korekta `korekta_id` może wskazać fakturę pierwotną spoza KSeF: ten sam sprzedawca, wystawione
    nie później niż korekta, z wierszem rejestru VAT zakupu i dodatnim brutto. Zwraca id -> brutto."""
    wiersze = conn.execute(
        "SELECT f.id, f.brutto FROM faktura_zakupu f "
        "JOIN rejestr_vat_zakup z ON z.faktura_zakupu_id = f.id "
        "JOIN faktura_zakupu k ON k.id = ? "
        "WHERE f.sprzedawca_nip = k.sprzedawca_nip AND f.id <> k.id AND f.data_wystawienia <= k.data_wystawienia",
        (korekta_id,),
    ).fetchall()
    kandydaci: dict[int, Decimal] = {}
    for id_, brutto in wiersze:
        if Decimal(str(brutto)) > 0:
            kandydaci[int(id_)] = Decimal(str(brutto))
    return kandydaci


def _zaplacono_do(zaplaty: Sequence[tuple[date, Decimal]], okres: str) -> Decimal:
    """Suma zapłat do końca miesiąca `okres`."""
    return sum((kwota for data, kwota in zaplaty if okres_miesieczny(data) <= okres), Decimal("0"))


def _wczesniejsze_korekty(conn: sqlite3.Connection, korekta: dict, pierwotna_id: int, wiersze: Sequence[dict]) -> Decimal:
    """Suma brutto (bez znaku) wcześniejszych korekt tej samej faktury pierwotnej na metodzie kasowej. Korekta,
    której XML nie da się odczytać albo która jest zbiorcza, odmawia sama w swoim okresie, więc tu jej się nie liczy."""
    klucz = (korekta["okres"], korekta["faktura_zakupu_id"])
    suma = Decimal("0")
    for inna in wiersze:
        brutto = Decimal(inna["brutto_faktury"])
        if brutto >= 0 or (inna["okres"], inna["faktura_zakupu_id"]) >= klucz:
            continue
        try:
            pierwotne_innej = _pierwotne_korekty(conn, inna)
        except NieprawidloweDaneError:
            continue
        # Porównanie po id faktur: brakujący numer KSeF (None) nie łączy obcych faktur spoza KSeF.
        if [id_ for id_, _, _ in pierwotne_innej] == [pierwotna_id]:
            suma += -brutto
    return suma


def _wymagaj_braku_zaplaty_nierozpoznanej_korekty(
    conn: sqlite3.Connection, korekta: dict, okres: str, przyczyna: str
) -> None:
    """Korekta, której faktury pierwotnej program nie zna, nie ma zmniejszenia w żadnym okresie. Gdy w `okres`
    zapłacono fakturę kasowego zakupu tego samego dostawcy, ta zapłata może należeć do korekty, więc program odmawia
    zamiast po cichu odliczyć pełny VAT bez zmniejszenia. Bez takiej zapłaty okres przechodzi bez zmian. `przyczyna` to
    powód z `_pierwotne_korekty`, który odrzucił tę korektę, więc komunikat mówi, czego brakuje."""
    dostawca = conn.execute(
        "SELECT sprzedawca_nip, data_wystawienia FROM faktura_zakupu WHERE id = ?", (korekta["faktura_zakupu_id"],)
    ).fetchone()
    if dostawca is None or dostawca[0] is None:
        return
    # Korekta koryguje tylko faktury wystawione wcześniej (albo tego samego dnia), więc faktura wystawiona po
    # korekcie nie jest kandydatem na jej zapłatę, nawet gdy jest tego samego dostawcy.
    kandydaci = conn.execute(
        "SELECT f.id, f.numer_faktury, f.brutto FROM faktura_zakupu f "
        "JOIN rejestr_vat_zakup z ON z.faktura_zakupu_id = f.id "
        "WHERE z.kasowa = 1 AND z.prawo_do_odliczenia != 'brak' AND f.sprzedawca_nip = ? AND f.id != ? "
        "AND f.data_wystawienia <= ?",
        (dostawca[0], korekta["faktura_zakupu_id"], dostawca[1]),
    ).fetchall()
    for id_, numer, brutto in kandydaci:
        if Decimal(str(brutto)) <= 0:
            continue
        if any(okres_miesieczny(data) == okres for data, _ in zaplaty_zakupu(conn, id_)):
            raise NieprawidloweDaneError(
                f"{przyczyna} W {okres} zapłacono fakturę {numer} tego dostawcy na metodzie kasowej, a ta zapłata "
                "może należeć do korekty, więc program nie zgaduje. Jeśli faktury pierwotnej nie ma w bazie, pobierz ją z KSeF "
                "poleceniem `ksef pull`. Dopóki program nie zna faktury pierwotnej, ten okres nie przejdzie.",
                kod="podatki.vat_kasowy_korekta_bez_faktury",
            )


def pierwotne_korekty_zakupu(conn: sqlite3.Connection, korekta_id: int) -> list[tuple[int, Decimal, bool]]:
    """Faktury pierwotne korekty zakupu `korekta_id` jako (id, brutto, czy kasowa): te same, które liczy JPK. Usługa
    podziału kwoty korekty sprawdza na nich części, zanim je zapisze."""
    numer = conn.execute("SELECT numer_faktury FROM faktura_zakupu WHERE id = ?", (korekta_id,)).fetchone()
    if numer is None:
        raise NieprawidloweDaneError(
            f"Nie ma faktury zakupu id={korekta_id}.", kod="podatki.vat_kasowy_zakup_brak"
        )
    return _pierwotne_korekty(conn, {"dowod_zakupu": numer[0], "faktura_zakupu_id": korekta_id})


def _podzial_korekty(conn: sqlite3.Connection, korekta_id: int) -> dict[int, Decimal]:
    """Wpisany podział kwoty zbiorczej korekty zakupu między faktury pierwotne (`uslugi.vat_kasowy.podziel_korekte_zakupu`):
    kwoty brutto bez znaku po id faktury pierwotnej. Pusty słownik, gdy podziału nie wpisano."""
    return {
        id_: Decimal(kwota)
        for id_, kwota in conn.execute(
            "SELECT faktura_zakupu_id, kwota_brutto FROM podzial_korekty_zakupu WHERE korekta_faktura_zakupu_id = ?",
            (korekta_id,),
        ).fetchall()
    }


def _zmniejszenie_z_podzialu(
    conn: sqlite3.Connection,
    korekta: dict,
    wiersze: Sequence[dict],
    pierwotne: list[tuple[int, Decimal, bool]],
    zaplaty: dict[int, list[tuple[date, Decimal]]],
    podzial: dict[int, Decimal],
    poprzedni: str,
    okres: str,
) -> tuple[Decimal, Decimal]:
    """Zmniejszenie z wpisanego podziału kwoty zbiorczej korekty: każda faktura pierwotna liczy się osobno, z własnym
    udziałem, własną należnością (po wcześniejszych korektach tej faktury) i własnymi zapłatami. Suma to zmniejszenie
    w miesiącu. Dla jednej faktury podział daje ten sam wynik co liczenie bez niego, więc nie jest tu potrzebny."""
    k = korekta["okres"]

    def zmniejszenie(miesiac: str) -> Decimal:
        suma = Decimal("0")
        for id_, brutto, kasowa in pierwotne:
            udzial = podzial.get(id_, Decimal("0"))
            if udzial == 0:
                continue
            naleznosc = brutto - udzial - _wczesniejsze_korekty(conn, korekta, id_, wiersze)
            zaplacono = _zaplacono_do(zaplaty[id_], miesiac) if kasowa else brutto
            suma += min(udzial, max(Decimal("0"), zaplacono - naleznosc))
        return suma

    przed = zmniejszenie(poprzedni) if poprzedni >= k else Decimal("0")
    return przed, zmniejszenie(okres)


def _zmniejszenie_w_okresie(
    conn: sqlite3.Connection, korekta: dict, wiersze: Sequence[dict], okres: str
) -> tuple[Decimal, Decimal]:
    """Zmniejszenie odliczenia z korekty zakupu narastająco: (do końca poprzedniego miesiąca, do końca `okres`),
    w złotych brutto, od zera do kwoty korekty bez znaku.

    Na metodzie kasowej odlicza się tyle, ile zapłacono (art. 86 ust. 10e ustawy o VAT), a korekta zmniejsza tylko
    VAT już odliczony (art. 86 ust. 19a). Po korekcie do zapłaty zostaje brutto pierwotnej pomniejszone o korektę,
    więc zapłaty idą najpierw na tę należność, a zmniejszeniem jest ich część ponad nią. Zakup 1230 zł z korektą
    -123 zł i zapłatą 1107 zł daje odliczenie od 1107 zł i nie ma czego zmniejszać; zapłata 1230 zł daje
    zmniejszenie o całą korektę. Kolejne korekty tej samej faktury obniżają należność po kolei. Pierwotna bez metody
    kasowej ma VAT odliczony przy wpływie, więc liczy się jak zapłacona w całości.

    Korekta zbiorcza nie dzieli kwoty między faktury. Gdy każdy podział daje to samo (nic nie zapłacono albo
    zapłacono wszystko), program liczy. Gdy wynik zależy od podziału, a w `okres` coś się zmieniło, odmawia."""
    k = korekta["okres"]
    kwota = -Decimal(korekta["brutto_faktury"])
    if okres < k:
        return Decimal("0"), Decimal("0")
    poprzedni = okres_miesieczny(date.fromisoformat(f"{okres}-01") - timedelta(days=1))
    try:
        pierwotne = _pierwotne_korekty(conn, korekta)
    except NieprawidloweDaneError as blad:
        # Nieznana faktura pierwotna zatrzymuje JPK za okres korekty. W następnych okresach program nie wie, czyja
        # jest zapłata, więc odmawia tylko tam, gdzie zapłata tego dostawcy mogłaby należeć do korekty.
        if okres == k:
            raise
        _wymagaj_braku_zaplaty_nierozpoznanej_korekty(conn, korekta, okres, str(blad))
        return Decimal("0"), Decimal("0")
    zaplaty = {id_: zaplaty_zakupu(conn, id_) for id_, _, kasowa in pierwotne if kasowa}
    podzial = _podzial_korekty(conn, korekta["faktura_zakupu_id"]) if len(pierwotne) > 1 else {}
    if podzial:
        return _zmniejszenie_z_podzialu(conn, korekta, wiersze, pierwotne, zaplaty, podzial, poprzedni, okres)

    def zaplacono(miesiac: str) -> Decimal:
        return sum(
            (_zaplacono_do(zaplaty[id_], miesiac) if kasowa else brutto for id_, brutto, kasowa in pierwotne),
            Decimal("0"),
        )

    naleznosc = sum((brutto for _, brutto, _ in pierwotne), Decimal("0")) - kwota
    if len(pierwotne) == 1:
        naleznosc -= _wczesniejsze_korekty(conn, korekta, pierwotne[0][0], wiersze)

    def zmniejszenie(miesiac: str) -> Decimal:
        return min(kwota, max(Decimal("0"), zaplacono(miesiac) - naleznosc))

    przed = zmniejszenie(poprzedni) if poprzedni >= k else Decimal("0")
    if len(pierwotne) > 1 and (okres == k or zaplacono(okres) != zaplacono(poprzedni)):
        for miesiac in (okres,) if okres == k else (poprzedni, okres):
            if zmniejszenie(miesiac) != min(kwota, zaplacono(miesiac)):
                raise NieprawidloweDaneError(
                    f"Korekta zakupu {korekta['dowod_zakupu']} (faktura zakupu id={korekta['faktura_zakupu_id']}) "
                    f"koryguje {len(pierwotne)} faktury, a zapłacono tylko część należności z nich ({miesiac}). XML nie "
                    "dzieli kwoty korekty między faktury, więc program nie wie, ile odliczonego VAT korekta zmniejsza. "
                    f"Wpisz podział kwoty korekty (`podatki vat-kasowy podziel-korekte --korekta {korekta['faktura_zakupu_id']} "
                    f"--czesci ID=KWOTA;ID=KWOTA`), bo do tego czasu nie liczy jej odliczenia za {okres} "
                    "i JPK za ten okres nie powstaje.",
                    kod="podatki.vat_kasowy_korekta_zbiorcza_niezaplacona",
                )
    return przed, zmniejszenie(okres)


def zakupy_okresu(conn: sqlite3.Connection, okres: str) -> list[tuple[dict, dict]]:
    """Wiersze JPK z zakupu na metodzie kasowej za `okres`: pary (dane wiersza rejestru zakupu,
    kwoty K części). Odliczenie powstaje w okresie zapłaty, ale nie wcześniej niż w okresie otrzymania faktury.

    Zapłaty przekraczające brutto faktury to błąd danych: nadpłaty nie ma w tej metodzie.

    Korekta zakupu z ujemnym brutto nie ma własnych zapłat, które by ją rozkładały. Jej kwoty (ujemne) idą w tej
    części, w jakiej zapłaty faktury pierwotnej przekraczają należność po korekcie, w okresie, w którym to się stało
    (`_zmniejszenie_w_okresie`). Korekta z własnymi zapłatami to odmowa."""
    wynik: list[tuple[dict, dict]] = []
    wiersze = wiersze_kasowe_zakupu(conn)
    for wiersz in wiersze:
        kwoty = kwoty_zakupu_w_okresie(conn, wiersz, wiersze, okres)
        if kwoty:
            wynik.append((wiersz, kwoty))
    return wynik


def wiersze_kasowe_zakupu(conn: sqlite3.Connection) -> list[dict]:
    """Wiersze rejestru zakupu na metodzie kasowej (bez prawa `brak`) z brutto faktury. Tę listę czyta JPK
    (`zakupy_okresu`) i ostrzeżenie o okresie w rejestrze VAT, bo korekta liczy zmniejszenie z wierszy innych faktur."""
    return _wiersze(
        conn,
        "SELECT z.*, f.brutto AS brutto_faktury FROM rejestr_vat_zakup z "
        "JOIN faktura_zakupu f ON f.id = z.faktura_zakupu_id "
        "WHERE z.kasowa = 1 AND z.prawo_do_odliczenia != 'brak' ORDER BY z.faktura_zakupu_id",
    )


def kwoty_zakupu_w_okresie(
    conn: sqlite3.Connection, wiersz: dict, wiersze: Sequence[dict], okres: str
) -> dict[str, Decimal]:
    """Kwoty K części tego wiersza kasowego za `okres`; pusty słownik, gdy nic w tym okresie nie wchodzi.

    To jedyne miejsce reguły JPK dla zakupu kasowego. `zakupy_okresu` i ostrzeżenie w rejestrze VAT wołają tę samą
    funkcję, więc zdanie o zamkniętym okresie nie może rozjechać się z plikiem. Może rzucić `NieprawidloweDaneError`
    dla tego wiersza."""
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
        if not any(kwoty.values()):
            return {}
        przed, po = _zmniejszenie_w_okresie(conn, wiersz, wiersze, okres)
        kwoty_korekty = {k: _czesc(v, po, -brutto) - _czesc(v, przed, -brutto) for k, v in kwoty.items()}
        return {k: v for k, v in kwoty_korekty.items() if v != 0}
    if sum((kwota for _, kwota in zaplaty), Decimal("0")) > brutto:
        raise NieprawidloweDaneError(
            f"Zakup {wiersz['dowod_zakupu']} (faktura zakupu id={wiersz['faktura_zakupu_id']}): zapłaty "
            f"przekraczają brutto {brutto} zł. Metoda kasowa nie wylicza nadpłaty: sprawdź wpisane zapłaty.",
            kod="podatki.vat_kasowy_zakup_nadplata",
        )
    # Prawo do odliczenia nie powstaje przed otrzymaniem faktury (art. 86 ust. 10b pkt 1 ustawy o VAT),
    # więc zapłata wcześniejsza niż okres wiersza rejestru wchodzi do okresu wiersza.
    w_okresie: dict[str, Decimal] = {}
    for zdarzenie in rozloz_zakup(kwoty, brutto, zaplaty):
        if max(zdarzenie.okres, wiersz["okres"]) == okres:
            for kolumna, kwota in dict(zdarzenie.kwoty).items():
                w_okresie[kolumna] = w_okresie.get(kolumna, Decimal("0")) + kwota
    return w_okresie


def okresy_mozliwe_zakupu(conn: sqlite3.Connection, wiersz: dict) -> list[str]:
    """Okresy JPK, w których wiersz kasowego zakupu może wejść. To tylko zawężenie, który okres sprawdzić: czy wiersz
    tam jest, rozstrzyga `kwoty_zakupu_w_okresie`.

    Zwykła faktura wchodzi w okresie zapłaty, nie wcześniej niż w okresie wiersza. Korekta z ujemnym brutto wchodzi
    w swoim okresie i w okresach zapłat faktur pierwotnych, bo tam powstaje zmniejszenie. Gdy faktur pierwotnych nie
    da się odczytać, zostaje okres korekty: błąd wyjdzie wtedy z `kwoty_zakupu_w_okresie` dla tego okresu."""
    if Decimal(wiersz["brutto_faktury"]) >= 0:
        return sorted({max(okres_miesieczny(data), wiersz["okres"]) for data, _ in zaplaty_zakupu(conn, wiersz["faktura_zakupu_id"])})
    okresy = {wiersz["okres"]}
    try:
        pierwotne = _pierwotne_korekty(conn, wiersz)
    except NieprawidloweDaneError:
        return sorted(okresy)
    for pierwotna_id, _, kasowa in pierwotne:
        if kasowa:
            okresy.update(okres_miesieczny(data) for data, _ in zaplaty_zakupu(conn, pierwotna_id))
    return sorted(okresy)
