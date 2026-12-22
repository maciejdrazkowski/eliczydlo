"""Wiersze KPIR gotowe do pokazania w tabeli — ekran Księga GUI.
GUI odbiera gotowe struktury, nigdy
nie liczy sum ani narastających samo — `wiersze_roku` jest jedynym
źródłem danych tabeli 19 kolumn, wraz z sumami narastającymi przychodu i
kosztów do dochodu, licząc wiersz po wierszu w kolejności Lp.

Ten moduł NIE zapisuje niczego (funkcja czysto odczytowa) — pasuje do
zasady: ekran Księga jest z założenia tylko do odczytu,
w każdym miesiącu, również otwartym."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from decimal import Decimal

from eliczydlo.kpir import kolumny


@dataclass(frozen=True)
class WierszKpir:
    """Jeden wiersz księgi — WSZYSTKIE 19 kolumn wg wzoru Dz.U. 2025
    poz. 1299 (`kpir.kolumny.KOLUMNY`), plus `zamkniety` (miesiąc tego
    wiersza) i dwie sumy narastająco liczone od początku roku do
    WŁĄCZNIE tego wiersza."""

    id: int
    lp: int
    miesiac: str
    zamkniety: bool
    data_zdarzenia: str
    kol3_nr_ksef: str | None
    kol4_nr_dowodu: str | None
    kol5_id_podatkowy_kraj: str | None
    kol6_nazwa: str | None
    kol7_adres: str | None
    kol8_opis: str
    kol9_wartosc_sprzedanych_towarow: Decimal
    kol10_pozostale_przychody: Decimal
    kol11_razem_przychod: Decimal
    kol12_zakup_towarow: Decimal
    kol13_koszty_uboczne_zakupu: Decimal
    kol14_wynagrodzenia: Decimal
    kol15_pozostale_wydatki: Decimal
    kol16_razem_wydatki: Decimal
    kol18_koszty_br: Decimal
    kol19_uwagi: str | None
    przychod_narastajaco: Decimal
    koszty_narastajaco: Decimal
    #: Wynagrodzenie w naturze z kol. 14 (0, gdy nie zapisano). Już odjęte od kosztów narastająco.
    wynagrodzenie_natura: Decimal = Decimal("0")


def wiersze_roku(conn: sqlite3.Connection, rok: int) -> tuple[WierszKpir, ...]:
    """Wszystkie wiersze `rok`, posortowane po Lp. (kolejność księgi),
    z sumami narastająco kolumny 11 (przychód) i kosztów do dochodu
    (kol.12+13+16 minus natura, `kolumny.koszty_do_dochodu` — TA SAMA funkcja, której
    używa `kpir.stan.stan_ksiegi` per miesiąc, tu liczona narastająco
    wiersz po wierszu)."""
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        "SELECT k.*, COALESCE(n.kwota, '0') AS natura FROM kpir_wpis k "
        "LEFT JOIN wynagrodzenie_natura n ON n.kpir_wpis_id = k.id "
        "WHERE k.rok = ? ORDER BY k.lp",
        (rok,),
    ).fetchall()

    wynik: list[WierszKpir] = []
    przychod_suma = Decimal("0")
    koszty_suma = Decimal("0")
    for w in wiersze:
        kol9 = Decimal(w["kol9_wartosc_sprzedanych_towarow"])
        kol10 = Decimal(w["kol10_pozostale_przychody"])
        kol11 = Decimal(w["kol11_razem_przychod"])
        kol12 = Decimal(w["kol12_zakup_towarow"])
        kol13 = Decimal(w["kol13_koszty_uboczne_zakupu"])
        kol14 = Decimal(w["kol14_wynagrodzenia"])
        kol15 = Decimal(w["kol15_pozostale_wydatki"])
        kol16 = Decimal(w["kol16_razem_wydatki"])
        kol18 = Decimal(w["kol18_koszty_br"])
        natura = Decimal(w["natura"])

        przychod_suma += kol11
        koszty_suma += kolumny.koszty_do_dochodu(kol12, kol13, kol16, natura)

        wynik.append(
            WierszKpir(
                id=w["id"],
                lp=w["lp"],
                miesiac=w["miesiac"],
                zamkniety=bool(w["miesiac_zamkniety"]),
                data_zdarzenia=w["data_zdarzenia"],
                kol3_nr_ksef=w["kol3_nr_ksef"],
                kol4_nr_dowodu=w["kol4_nr_dowodu"],
                kol5_id_podatkowy_kraj=w["kol5_id_podatkowy_kraj"],
                kol6_nazwa=w["kol6_nazwa"],
                kol7_adres=w["kol7_adres"],
                kol8_opis=w["kol8_opis"],
                kol9_wartosc_sprzedanych_towarow=kol9,
                kol10_pozostale_przychody=kol10,
                kol11_razem_przychod=kol11,
                kol12_zakup_towarow=kol12,
                kol13_koszty_uboczne_zakupu=kol13,
                kol14_wynagrodzenia=kol14,
                kol15_pozostale_wydatki=kol15,
                kol16_razem_wydatki=kol16,
                kol18_koszty_br=kol18,
                kol19_uwagi=w["kol19_uwagi"],
                przychod_narastajaco=przychod_suma,
                koszty_narastajaco=koszty_suma,
                wynagrodzenie_natura=natura,
            )
        )
    return tuple(wynik)


def miesiace_dostepne(conn: sqlite3.Connection, rok: int) -> tuple[str, ...]:
    """Lista miesięcy ('YYYY-MM'), dla których księga `rok` ma choć
    jeden wpis — do filtra miesiąca na ekranie Księga."""
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        "SELECT DISTINCT miesiac FROM kpir_wpis WHERE rok = ? ORDER BY miesiac",
        (rok,),
    ).fetchall()
    return tuple(w["miesiac"] for w in wiersze)


@dataclass(frozen=True)
class WierszRemanentu:
    """Jeden remanent roku — wiersz tabeli ekranu-katalogu Remanentów.
    Ograniczony do tego, co schemat NAPRAWDĘ trzyma — trzech rzeczy
    ten typ NIE MA i mieć nie może, dopóki schemat się nie zmieni:

    * **kolumny `Status` (Szkic / Zamknięty) nie ma** — tabela `remanent`
      (migracja `0003`) nie ma kolumny statusu, a remanent powstaje
      JEDNYM zapisem razem z wpisem KPiR, więc stanu pośredniego program
      w ogóle nie zna. Ostrzeżenie „Szkic nie wpływa jeszcze na KPiR"
      opisywałoby mechanizm, którego nie ma.
    * **typu „Okresowy" nie ma** — `CHECK (typ IN ('poczatkowy',
      'koncowy'))` tej samej migracji odrzuci taki wiersz, więc `typ`
      przyjmuje dokładnie dwie wartości.
    * **`Wpływ na dochód` nie jest wielkością „na wiersz"** — korekta
      remanentowa (art. 24 ust. 2 ustawy o PIT, `podatki.pit36l_roczny.
      DaneRoczneP36L.korekta_remanentowa`) jest wielkością ROCZNĄ,
      liczącą oba remanenty roku RAZEM. Przypisanie jej pojedynczemu
      remanentowi byłoby wartością zastępczą, czyli dokładnie tym, czego zabrania
      zasada programu.

    `liczba_pozycji` jest za to liczbą PRAWDZIWĄ, nie oszacowaniem:
    `COUNT(*)` z tabeli `pozycja_remanentu` (migracja `0032`)."""

    id: int
    rok: int
    #: 'poczatkowy' | 'koncowy' — jedyne dwie wartości, które przepuszcza
    #: `CHECK` migracji `0003`. Etykiety („Początkowy"/„Końcowy") robi
    #: warstwa adapterów, nie ten odczyt.
    typ: str
    #: 'YYYY-MM-DD', tak jak leży w kolumnie `remanent.data`.
    data: str
    wartosc: Decimal
    #: `COUNT(*)` z `pozycja_remanentu` — zero dla remanentu zapisanego
    #: przed migracją `0032` i dla jawnie pustego spisu („spis wykonany,
    #: nic nie było do wymienienia"), które są różnymi rzeczami w
    #: `kpir.model.zapisz_pozycje_remanentu`, ale w bazie zostawiają
    #: identyczny ślad: zero wierszy pozycji.
    liczba_pozycji: int
    sciezka_dokumentu: str | None
    #: Wpis Lp. 1 roku dla remanentu początkowego; `None` dla końcowego,
    #: który księgi nie zmienia (koryguje dochód roczny, nie KPiR).
    kpir_wpis_id: int | None
    utworzono_ts: str


@dataclass(frozen=True)
class WierszPozycjiRemanentu:
    """Jedna pozycja spisu z natury (`pozycja_remanentu`, migracja
    `0032`) — wiersz sekcji „Pozycje remanentu" panelu prawego ekranu.

    `ilosc` i `jm` zostają NAPISAMI, nie `Decimal`/enumem: kolumny są
    tekstowe, a ilość spisu bywa dowolną liczbą w dowolnej jednostce
    („10 op.", „2 szt.") — panel ją pokazuje, nie liczy na niej. Kwoty
    (`cena_jednostkowa`, `wartosc`) są `Decimal`, jak wszędzie indziej w
    tym module."""

    lp: int
    nazwa: str
    ilosc: str
    jm: str
    cena_jednostkowa: Decimal
    wartosc: Decimal
    #: Zbiór pozycji (`kpir.model.ZBIORY_SPISU`): bez niego lista nie pokazuje, czemu suma pozycji
    #: jest większa niż remanent (składnik spisu VAT nie wchodzi do remanentu KPiR).
    zbior: str


def remanenty_roku(conn: sqlite3.Connection, rok: int) -> tuple[WierszRemanentu, ...]:
    """Remanenty `rok` posortowane po dacie spisu — cała tabela i oba
    kafle ekranu Remanenty w JEDNYM wywołaniu, wzorem `wiersze_roku`
    wyżej. `UNIQUE (rok, typ)` migracji `0003` sprawia, że wierszy jest
    najwyżej dwa.

    Dotąd jedyną drogą do wartości remanentu było `kpir.model.wartosc_
    remanentu` — jedna kwota na wywołanie i nic poza kwotą (bez daty,
    bez ścieżki dokumentu, bez powiązanego wpisu KPiR).

    Liczba pozycji idzie podzapytaniem skalarnym, nie `JOIN`-em z
    `GROUP BY`: remanent BEZ pozycji (zapisany przed migracją `0032`
    albo jako jawnie pusty spis) ma zostać w wyniku z `liczba_pozycji =
    0`, a nie zniknąć — jego wartość i tak wchodzi do dochodu rocznego,
    więc katalog, który go pomija, kłamie o stanie roku."""
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        """
        SELECT r.id, r.rok, r.typ, r.data, r.wartosc, r.sciezka_dokumentu,
               r.kpir_wpis_id, r.utworzono_ts,
               (SELECT COUNT(*) FROM pozycja_remanentu p
                 WHERE p.remanent_id = r.id) AS liczba_pozycji
          FROM remanent r
         WHERE r.rok = ?
         ORDER BY r.data
        """,
        (rok,),
    ).fetchall()

    return tuple(
        WierszRemanentu(
            id=w["id"],
            rok=w["rok"],
            typ=w["typ"],
            data=w["data"],
            wartosc=Decimal(w["wartosc"]),
            liczba_pozycji=w["liczba_pozycji"],
            sciezka_dokumentu=w["sciezka_dokumentu"],
            kpir_wpis_id=w["kpir_wpis_id"],
            utworzono_ts=w["utworzono_ts"],
        )
        for w in wiersze
    )


def pozycje_remanentu(
    conn: sqlite3.Connection, remanent_id: int
) -> tuple[WierszPozycjiRemanentu, ...]:
    """Pozycje spisu jednego remanentu w kolejności `lp` — czyli w tej
    samej, w której właściciel je wpisał (`kpir.model.zapisz_pozycje_
    remanentu` numeruje `enumerate(pozycje, start=1)`), a nie w
    kolejności wstawiania do bazy czy alfabetycznej.

    Pusty wynik znaczy dwie różne rzeczy naraz — spis jawnie pusty i
    remanent sprzed migracji `0032` — i ten odczyt ICH NIE ROZRÓŻNIA, bo
    baza ich nie rozróżnia (patrz `WierszRemanentu.liczba_pozycji`)."""
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        """
        SELECT lp, nazwa, ilosc, jm, cena_jednostkowa, wartosc, zbior
          FROM pozycja_remanentu
         WHERE remanent_id = ?
         ORDER BY lp
        """,
        (remanent_id,),
    ).fetchall()

    return tuple(
        WierszPozycjiRemanentu(
            lp=w["lp"],
            nazwa=w["nazwa"],
            ilosc=w["ilosc"],
            jm=w["jm"],
            cena_jednostkowa=Decimal(w["cena_jednostkowa"]),
            wartosc=Decimal(w["wartosc"]),
            zbior=w["zbior"],
        )
        for w in wiersze
    )
