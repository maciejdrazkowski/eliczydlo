"""Zamknięcie okresu obrotowego: przeksięgowanie wyniku, pieczęć,
twardość.

Zakres: (wiersz „
Zamknięcie okresu i roku, bilans + RZiS"):

    `ksiegi/zamkniecie.py` — pieczęć okresu zestawieniem obrotów i sald
    plus wersją reguł (wzorzec: `kpir/zamkniecie.py:79-104`,
    **kopiowany jako wzorzec, nie importowany**). Przeksięgowanie wyniku
    na koniec roku. Mapowanie konto → pozycja sprawozdania jako dane.
    Bilans i RZiS z kontrolą aktywa = pasywa. Wydruk do `20_BIEZACE/`.

Mapowanie, bilans i RZiS mieszkają w `ksiegi.sprawozdanie`; tutaj jest
sama czynność zamknięcia.

## Trzy rzeczy, które robi zamknięcie, i dlaczego w tej kolejności

1. **Przeksięgowanie wyniku.** Konta wynikowe (zespoły 4, 7 i 8-owe
   „Podatek dochodowy") schodzą do zera, a ich netto ląduje na koncie
   860 „Wynik finansowy". Bez tego rok następny zaczynałby się z
   przychodami i kosztami roku poprzedniego w saldach — a bilans
   otwarcia drugiego okresu jest w tym programie NETTEM RUCHÓW sprzed
   granicy (`obroty_salda`), więc przeniósłby je co do grosza.
2. **Pieczęć.** Skrót z zestawienia obrotów i sald PO przeksięgowaniu,
   wersja reguł na ostatni dzień okresu i wskazanie polityki
   rachunkowości, którą liczono.
3. **Status okresu.** Dopiero na końcu, bo od tej chwili w okresie nie
   powstanie już żaden dekret — pilnują tego wyzwalacze migracji 0036,
   nie ten moduł. Zamiana kolejności nie da się przeoczyć: dekret
   przeksięgowania odbiłby się od wyzwalacza w tej samej transakcji.

## Bilans otwarcia drugiego okresu NIE JEST WPISEM

To jest zdanie, które trzeba tu zapisać, bo brak kodu jest tu treścią, a
nie przeoczeniem. `bilans_otwarcia.wprowadz_bilans_otwarcia` odmawia dla
każdego okresu poza pierwszym (`ksiegi.okres_nie_pierwszy`), a bilans
otwarcia okresu drugiego powstaje sam: `obroty_salda` liczy kolumnę BO
jako netto ruchów sprzed `okres.data_od`. Zamknięcie okresu pierwszego
nie kopiuje więc żadnych sald do okresu drugiego i nie ma prawa —
kopia byłaby drugim źródłem tej samej liczby i rozjechałaby się przy
pierwszym stornie w roku poprzednim.

Kotwicą, na której to stoi, jest równość: bilans otwarcia okresu 2 =
salda zamknięcia okresu 1, dla każdego konta osobno. Sprawdza ją test
`test_ksiegi_zamkniecie.py`.

## Wzorzec skopiowany, nie zaimportowany

`kpir/zamkniecie.py` i `kpir/zamkniecie_roku.py` robią to samo dla
księgi przychodów i rozchodów: suma kontrolna z treści okresu plus
`wersja_regul`. Kod jest tu napisany od nowa, bo `ksiegi` nie wolno
zależeć od `kpir` (rozłączność torów, `ksiegi/__init__.py`), a i tak
pieczętuje co innego: tam sumy kolumn KPiR, tu zestawienie obrotów i
sald — jedyną kontrolę, na której stoi odbiór całego toru ksiąg.
"""

from __future__ import annotations

import hashlib
import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.bledy import KsiegiError
from eliczydlo.core import db, dziennik as core_dziennik
from eliczydlo.core.transakcja import transakcja
from eliczydlo.ksiegi import dziennik, model, obroty_salda, polityka
from eliczydlo.ksiegi import rozrachunki as ksiegi_rozrachunki
from eliczydlo.ksiegi import wycena_zobowiazan as ksiegi_wycena
from eliczydlo.ksiegi.bilans_otwarcia import (
    KONTO_ROZLICZENIE_WYNIKU,
    KONTO_WYNIK_FINANSOWY,
)
from eliczydlo.ksiegi.dziennik import PozycjaDekretu
from eliczydlo.ksiegi.model import STATUSY_W_KSIEGACH, Strona, nr_w_dzienniku_join, z_groszy
from eliczydlo.podatki import rejestr_regul

_STATUSY_SQL = ", ".join("?" for _ in STATUSY_W_KSIEGACH)

#: Konta, na które uchwała o podziale wyniku przenosi saldo 860: 820 „Rozliczenie
#: wyniku finansowego” (uchwały jeszcze nie ma) albo 801 „Kapitał zapasowy”.
KONTO_KAPITAL_ZAPASOWY = "801"
KONTA_PODZIALU_WYNIKU = (KONTO_ROZLICZENIE_WYNIKU, KONTO_KAPITAL_ZAPASOWY)


@dataclass(frozen=True)
class WynikZamknieciaOkresu:
    okres: model.OkresObrotowy
    #: Wynik finansowy okresu: dodatni = zysk, ujemny = strata.
    wynik_finansowy: Decimal
    #: Dekret przeksięgowania wyniku. `None` znaczy okres bez ani
    #: jednego obrotu na koncie wynikowym — stan prawdziwy (spółka
    #: zarejestrowana w grudniu, pierwszy okres bez sprzedaży), nie brak
    #: danych.
    dekret_wyniku_id: int | None
    suma_kontrolna: str
    wersja_regul: str
    polityka_id: int


def pieczec(conn: sqlite3.Connection, okres_id: int) -> sqlite3.Row | None:
    """Wiersz `zamkniecie_okresu` tego okresu albo `None`."""
    conn.row_factory = sqlite3.Row
    return conn.execute(
        "SELECT * FROM zamkniecie_okresu WHERE okres_id = ?", (okres_id,)
    ).fetchone()


def czy_zamkniety(conn: sqlite3.Connection, okres_id: int) -> bool:
    return pieczec(conn, okres_id) is not None


def _filtr_obrotow_wynikowych(
    *, od: date | None, na_dzien: date, pomin_dekret_id: int | None
) -> tuple[str, tuple[object, ...]]:
    """Warunek na dekrety (`d`) do obrotów kont wynikowych: dekret w księgach,
    data do `na_dzien` włącznie, opcjonalnie od `od`, bez dekretu `pomin_dekret_id`.

    `pomin_dekret_id` to dekret przeksięgowania wyniku okresu zamkniętego. Zdejmuje
    on konta wynikowe, więc każdy, kto liczy wynik albo przychód z obrotów, musi go
    pominąć; sam jest zapisem zamknięcia, a nie obrotem okresu."""
    warunki = [f"d.status IN ({_STATUSY_SQL})", "d.data_operacji <= ?"]
    parametry: list[object] = [*STATUSY_W_KSIEGACH, na_dzien.isoformat()]
    if od is not None:
        warunki.append("d.data_operacji >= ?")
        parametry.append(od.isoformat())
    if pomin_dekret_id is not None:
        warunki.append("d.id <> ?")
        parametry.append(pomin_dekret_id)
    return " AND ".join(warunki), tuple(parametry)


def salda_wynikowe(
    conn: sqlite3.Connection,
    *,
    na_dzien: date,
    od: date | None = None,
    pomin_dekret_id: int | None = None,
) -> list[tuple[str, int]]:
    """Salda kont wynikowych w groszach ZE ZNAKIEM (Wn dodatnie), do dnia
    włącznie, z pominięciem sald zerowych.

    Bez `od` i `pomin_dekret_id` saldo jest narastające od początku ksiąg, a nie
    od początku okresu — bo celem przeksięgowania jest wyzerowanie konta, a nie
    zdjęcie z niego kwoty okresu. Rozbieżności między tymi dwiema liczbami nie ma,
    dopóki okresy zamyka się po kolei, i właśnie tego pilnuje
    `ksiegi.okres_poprzedni_otwarty`. Z `od` liczą się same obroty okresu (patrz
    `_filtr_obrotow_wynikowych`)."""
    filtr, parametry = _filtr_obrotow_wynikowych(
        od=od, na_dzien=na_dzien, pomin_dekret_id=pomin_dekret_id
    )
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        f"""
        SELECT z.konto_numer AS numer,
               COALESCE(SUM(CASE z.strona WHEN 'Wn' THEN z.kwota_grosze
                                          ELSE -z.kwota_grosze END), 0) AS saldo_g
          FROM zapis AS z
          JOIN dekret AS d ON d.id = z.dekret_id
          JOIN konto AS k ON k.numer = z.konto_numer
         WHERE k.rodzaj = 'wynikowe'
           AND {filtr}
         GROUP BY z.konto_numer
        HAVING saldo_g <> 0
         ORDER BY z.konto_numer
        """,
        parametry,
    ).fetchall()
    return [(str(w["numer"]), int(w["saldo_g"])) for w in wiersze]


def _typy_kont(conn: sqlite3.Connection, numery: set[str]) -> dict[str, str]:
    """Typ salda kont o podanych numerach z planu. `konto.numer` jest unikalny."""
    if not numery:
        return {}
    conn.row_factory = sqlite3.Row
    znaki = ", ".join("?" for _ in numery)
    wiersze = conn.execute(
        f"SELECT numer, typ_salda FROM konto WHERE numer IN ({znaki})",
        tuple(numery),
    ).fetchall()
    return {str(w["numer"]): str(w["typ_salda"]) for w in wiersze}


#: Kody odmów `przychody_groszy`. Odmowa przychodu CIT jest odmową zaliczki, a nie wyjątkiem
#: zestawienia: wołający, który liczy CIT, zamienia je na „nieznana” z powodem, zamiast przepuścić
#: je dalej i zablokować wysyłkę JPK albo domknięcie miesiąca.
KODY_ODMOWY_PRZYCHODU_CIT: frozenset[str] = frozenset(
    {"ksiegi.przychod_konto_dwustronne", "ksiegi.konto_nieznane"}
)


def przychody_groszy(
    conn: sqlite3.Connection,
    *,
    od: date,
    na_dzien: date,
    pomin_dekret_id: int | None = None,
) -> int:
    """Przychód okresu w groszach: obroty kont przychodowych od `od` do `na_dzien`
    włącznie.

    Przychodowe to konta zespołu 7 o saldzie Ma (700, 701, 750, 760). Typ salda bierze
    się z konta SYNTETYCZNEGO, a nie z konta, na którym stoi zapis: analityka 700.1 jest
    przychodem tak jak 700, bo plan nie dziedziczy typu salda po syntetyce. Koszty tego
    zespołu (730, 755, 765) mają saldo Wn i do przychodu nie wchodzą, także wtedy,
    gdy trafią na nie obroty Ma (storno kosztu). Konto syntetyczne z typem „dwustronne”
    i obrotami odmawia, bo program nie wie, czy jego obroty Ma są przychodem. Storno
    przychodu (Wn na koncie przychodowym) zmniejsza przychód. Dekret przeksięgowania wyniku zamkniętego okresu
    zdejmuje konta zespołu 7 po obu stronach, więc `pomin_dekret_id` go wyłącza:
    bez tego zamknięcie zawyżałoby przychód o koszty.

    Konto `dwustronne` z obrotem netto zero (storno i przeksięgowanie zdjęły obroty) nie
    wnosi niczego do przychodu, więc nie odmawia."""
    filtr, parametry = _filtr_obrotow_wynikowych(
        od=od, na_dzien=na_dzien, pomin_dekret_id=pomin_dekret_id
    )
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        f"""
        SELECT z.konto_numer AS numer, k.nazwa AS nazwa,
               COALESCE(SUM(CASE z.strona WHEN 'Ma' THEN z.kwota_grosze
                                          ELSE -z.kwota_grosze END), 0) AS suma_g
          FROM zapis AS z
          JOIN dekret AS d ON d.id = z.dekret_id
          JOIN konto AS k ON k.numer = z.konto_numer
         WHERE k.rodzaj = 'wynikowe'
           AND z.konto_numer LIKE '7%'
           AND {filtr}
         GROUP BY z.konto_numer
        """,
        parametry,
    ).fetchall()
    typy = _typy_kont(
        conn, {model.konto_syntetyczne(str(w["numer"])) for w in wiersze}
    )
    suma = 0
    for w in wiersze:
        numer = str(w["numer"])
        syntetyczne = model.konto_syntetyczne(numer)
        typ = typy.get(syntetyczne)
        if typ is None:
            raise KsiegiError(
                f"W planie kont nie ma konta syntetycznego „{syntetyczne}” dla konta „{numer}”.",
                kod="ksiegi.konto_nieznane",
            )
        if typ == "Wn":
            continue
        if typ == "dwustronne":
            if int(w["suma_g"]) == 0:
                continue
            raise KsiegiError(
                f"Konto „{numer}” ({w['nazwa']}) należy do konta „{syntetyczne}” z typem "
                "salda „dwustronne” i ma obroty w tym okresie. Program nie wie, czy jego obroty "
                "Ma są przychodem, więc odmawia zamiast je pominąć, i nie zmienia typu salda "
                "istniejącego konta. Odmowa znika, gdy obroty tego konta netto wynoszą zero: storno "
                "zapisów na nim (`ksiegi dekret storno`) albo przeksięgowanie na konto o typie Ma "
                "(przychód) lub Wn (koszt) (`ksiegi dekret ksieguj`; nowe konto: `ksiegi konto dodaj`). "
                "Korekta idzie w otwartym okresie: zamknięty okres nie przyjmuje ani storna, ani nowych "
                "zapisów, więc tam odmowa zostaje.",
                kod="ksiegi.przychod_konto_dwustronne",
            )
        suma += int(w["suma_g"])
    return suma


def _saldo_konta_groszy(
    conn: sqlite3.Connection, *, konto_numer: str, na_dzien: date
) -> int:
    """Saldo jednego konta w groszach ze znakiem (Wn dodatnie)."""
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        f"""
        SELECT COALESCE(SUM(CASE z.strona WHEN 'Wn' THEN z.kwota_grosze
                                          ELSE -z.kwota_grosze END), 0) AS saldo_g
          FROM zapis AS z
          JOIN dekret AS d ON d.id = z.dekret_id
         WHERE z.konto_numer = ?
           AND d.status IN ({_STATUSY_SQL})
           AND d.data_operacji <= ?
        """,
        (konto_numer, *STATUSY_W_KSIEGACH, na_dzien.isoformat()),
    ).fetchone()
    return int(wiersz["saldo_g"])


def _strona_zdejmujaca(saldo_groszy: int) -> Strona:
    """Strona, po której trzeba zaksięgować, żeby saldo zeszło do zera.

    Saldo Wn (dodatnie) zdejmuje się zapisem po Ma i odwrotnie. Kwota
    idzie zawsze DODATNIA — kwota ujemna po stronie przeciwnej byłaby
    stornem, czyli twierdzeniem, że pierwotny zapis był błędny.
    Przeksięgowanie wyniku niczego nie prostuje."""
    return "Ma" if saldo_groszy > 0 else "Wn"


def hash_tresci_okresu(
    conn: sqlite3.Connection, okres: model.OkresObrotowy
) -> str:
    """Skrót SHA-256 z zestawienia obrotów i sald okresu.

    Skrót z ZESTAWIENIA, nie z listy dekretów, i to jest wybór: dekrety
    są wejściem, a pieczętuje się wynik. Dwie księgi o tych samych
    dekretach, ale różnych granicach okresu, mają różne zestawienia i
    mają dostać różne pieczęcie; skrót z wejścia dałby im tę samą.

    Postać kanoniczna jest ta sama co w eksporcie CSV (kropka
    dziesiętna, dwa miejsca, porządek po numerze konta), żeby dało się
    ją odtworzyć ręcznie z pliku, który i tak wchodzi do gita."""
    zestawienie = obroty_salda.zestawienie(conn, okres=okres)
    linie = [
        ";".join(
            (
                w.konto_numer,
                f"{w.bo_wn:.2f}",
                f"{w.bo_ma:.2f}",
                f"{w.obroty_wn:.2f}",
                f"{w.obroty_ma:.2f}",
                f"{w.saldo_wn:.2f}",
                f"{w.saldo_ma:.2f}",
            )
        )
        for w in zestawienie.wiersze
    ]
    tresc = "\n".join(linie)
    return hashlib.sha256(tresc.encode("utf-8")).hexdigest()


def _wymagaj_brak_zobowiazan_walutowych(
    conn: sqlite3.Connection, okres: model.OkresObrotowy
) -> None:
    """Odmowa zamknięcia, gdy zobowiązanie w walucie obcej otwarte na dzień bilansowy nie ma wyceny,
    albo wycena nie zgadza się już z jego resztą na ten dzień.

    UoR art. 30 ust. 1 każe wycenić zobowiązanie w walucie na dzień bilansowy po kursie NBP. Wycenę
    wykonuje osobne polecenie (`uslugi.ksiegi.wycen_zobowiazania_walutowe`), a wyceniona pozycja nie
    blokuje zamknięcia. Zapłata wpisana PO wycenie, z datą do dnia bilansowego, zmienia resztę rozrachunku
    na ten dzień i wtedy zapisana różnica nie odpowiada zobowiązaniu, więc zamknięcie odmawia. Zapłata
    z datą po dniu bilansowym reszty na ten dzień nie zmienia. Sprawdzane są też rozrachunki już w pełni
    rozliczone, bo wycena zapisana przed zapłatą zostaje w księdze.
    """
    dzien = okres.data_do
    walutowe = [
        r
        for r in ksiegi_rozrachunki.rozrachunki(conn, na_dzien=dzien, rodzaj="zobowiazanie")
        if ksiegi_rozrachunki.waluta_dekretu(conn, r.dekret_id) is not None
    ]
    niewycenione = [
        r
        for r in walutowe
        if not r.rozliczony
        and not ksiegi_wycena.wyceniony(conn, rozrachunek_id=r.id, dzien=dzien)
    ]
    if niewycenione:
        numery = ", ".join(str(r.id) for r in niewycenione)
        raise KsiegiError(
            f"Na dzień bilansowy {dzien.isoformat()} (koniec okresu „{okres.nazwa}”) "
            f"zostało {len(niewycenione)} zobowiązań w walucie obcej bez wyceny (rozrachunki {numery}). "
            f"Wyceń je poleceniem `ksiegi wycena zobowiazania --okres {okres.id}` "
            "(okno: ekran Zamknięcie, sekcja „Okres obrotowy (księgi handlowe)”, przycisk „Wyceń zobowiązania walutowe…”; "
            "strona: „Zamknięcie”, sekcja „Wycena zobowiązań w walucie”), a potem zamknij okres. "
            "Wycena zapisuje różnicę kursową i jej odwrócenie, więc zamknięcie nie zgaduje kursu.",
            kod="ksiegi.zamkniecie_waluta",
        )

    biezace = {r.id: r for r in walutowe}
    for w in ksiegi_wycena.wyceny_na_dzien(conn, dzien):
        r = biezace.get(w.rozrachunek_id)
        if r is None or r.pozostalo != w.wartosc_ksiegi:
            reszta = "brak rozrachunku" if r is None else f"{r.pozostalo} zł"
            raise KsiegiError(
                f"Rozrachunek {w.rozrachunek_id} zmienił się po wycenie {w.id}: wycena była z "
                f"{w.wartosc_ksiegi} zł, a na dzień bilansowy {dzien.isoformat()} zostaje {reszta}. "
                "Zapłata wpisana po wycenie zmieniła resztę, więc zapisana różnica jest stara. "
                f"Cofnij wycenę poleceniem `ksiegi wycena cofnij --wycena {w.id}` i wyceń ponownie "
                f"(`ksiegi wycena zobowiazania --okres {okres.id}`), potem zamknij okres.",
                kod="ksiegi.zamkniecie_wycena_nieaktualna",
            )


def _wymagaj_brak_dekretow_roboczych(
    conn: sqlite3.Connection, okres: model.OkresObrotowy
) -> None:
    conn.row_factory = sqlite3.Row
    robocze = conn.execute(
        "SELECT numer FROM dekret WHERE okres_id = ? AND status = 'roboczy' "
        "ORDER BY numer",
        (okres.id,),
    ).fetchall()
    if robocze:
        numery = ", ".join(str(w["numer"]) for w in robocze)
        raise KsiegiError(
            f"Okres „{okres.nazwa}” ma dekrety robocze (nr {numery}). Po "
            "zamknięciu nie dałoby się ich ani zatwierdzić, ani usunąć — "
            "zostałyby w bazie na zawsze poza księgami. Zatwierdź je albo "
            "usuń przed zamknięciem.", kod="ksiegi.okres_z_dekretami_roboczymi"
        )


def _wymagaj_poprzednie_zamkniete(
    conn: sqlite3.Connection, okres: model.OkresObrotowy
) -> None:
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT nazwa FROM okres_obrotowy WHERE data_od < ? AND status = 'otwarty' "
        "ORDER BY data_od LIMIT 1",
        (okres.data_od.isoformat(),),
    ).fetchone()
    if wiersz is not None:
        raise KsiegiError(
            f"Wcześniejszy okres obrotowy „{wiersz['nazwa']}” jest jeszcze "
            f"otwarty — nie da się zamknąć okresu „{okres.nazwa}” przed nim. "
            "Bilans otwarcia tego okresu jest netto ruchów sprzed jego "
            "granicy, więc dekret dopisany wstecz przesunąłby salda, które "
            "pieczęć właśnie opisała.", kod="ksiegi.okres_poprzedni_otwarty"
        )


def przeksieguj_wynik(
    conn: sqlite3.Connection, *, okres: model.OkresObrotowy
) -> tuple[int | None, Decimal]:
    """Sprowadza konta wynikowe do zera, przenosząc ich netto na 860.

    Zwraca `(dekret_id, wynik)`; `dekret_id` jest `None`, gdy nie było
    ani jednego niezerowego konta wynikowego. Wynik DODATNI to zysk.

    Dekret jest datowany OSTATNIM DNIEM OKRESU i to nie jest szczegół:
    przeksięgowanie wykonane pod inną datą wpadłoby albo do okresu
    następnego (gdzie zdjęłoby koszty, których ten okres nie poniósł),
    albo w środek okresu (gdzie zestawienie na dzień pokazywałoby wynik
    dwa razy — raz na kontach wynikowych, raz na 860).
    """
    salda = salda_wynikowe(conn, na_dzien=okres.data_do)
    if not salda:
        return None, Decimal("0")

    razem_groszy = sum(saldo for _, saldo in salda)
    # `razem` to koszty minus przychody; wynik jest jego przeciwieństwem.
    wynik = z_groszy(-razem_groszy)

    pozycje = [
        PozycjaDekretu(
            konto_numer=numer,
            strona=_strona_zdejmujaca(saldo),
            kwota=z_groszy(abs(saldo)),
            opis=None,
        )
        for numer, saldo in salda
    ]
    if razem_groszy != 0:
        # Przeciwwaga na 860. Zysk (wynik > 0) staje po stronie Ma —
        # wynik dodatni jest źródłem finansowania, jak każdy kapitał.
        pozycje.append(
            PozycjaDekretu(
                konto_numer=KONTO_WYNIK_FINANSOWY,
                strona="Ma" if wynik > 0 else "Wn",
                kwota=abs(wynik),
                opis=None,
            )
        )
    # Gdy `razem_groszy == 0`, przychody i koszty równoważą się co do
    # grosza: konta wynikowe trzeba wyzerować, ale na 860 nie ma czego
    # zaksięgować, a zapis na zero jest wierszem bez treści
    # (`zapis.kwota_grosze <> 0`, migracja 0033). Dekret bez pozycji 860
    # jest wtedy zbilansowany sam z siebie.

    dekret_id = dziennik.zaksieguj(
        conn,
        data_operacji=okres.data_do,
        data_zaksiegowania=okres.data_do,
        opis=f"Przeksięgowanie wyniku finansowego — okres „{okres.nazwa}”",
        pozycje=pozycje,
    )
    return dekret_id, wynik


def _wymagaj_analityki_tego_samego_rodzaju(conn: sqlite3.Connection, okres: model.OkresObrotowy) -> None:
    """Odmowa, gdy analityka ma rodzaj inny niż konto nadrzędne i stoi na niej saldo na koniec okresu.

    Przeksięgowanie wyniku bierze każde konto według własnego rodzaju (`salda_wynikowe`), a nie według konta nadrzędnego.
    Analityka o innym rodzaju niż konto, na którym stoi, nie ma więc jednego właściwego miejsca: saldo trafiłoby do wyniku
    albo zostało na bilansie zależnie od rodzaju analityki, a nie od tego, gdzie leży konto. Odmowa idzie przed
    przeksięgowaniem, więc niczego nie zapisuje; wskazuje konto, na które trzeba przeksięgować saldo."""
    wiersze = conn.execute(
        """
        SELECT a.numer AS analityka, a.rodzaj AS rodzaj_analityki,
               n.numer AS nadrzedne, n.rodzaj AS rodzaj_nadrzednego,
               COALESCE((
                   SELECT SUM(CASE z.strona WHEN 'Wn' THEN z.kwota_grosze ELSE -z.kwota_grosze END)
                     FROM zapis AS z
                     JOIN dekret AS d ON d.id = z.dekret_id
                    WHERE z.konto_numer = a.numer
                      AND d.status IN (""" + _STATUSY_SQL + """)
                      AND d.data_operacji <= ?
               ), 0) AS saldo_g
          FROM konto AS a
          JOIN konto AS n ON n.numer = a.numer_nadrzedny
         WHERE a.rodzaj <> n.rodzaj
         ORDER BY a.numer
        """,
        (*STATUSY_W_KSIEGACH, okres.data_do.isoformat()),
    ).fetchall()
    for w in wiersze:
        if int(w["saldo_g"]) == 0:
            continue
        raise KsiegiError(
            f"Konto analityczne „{w['analityka']}” ma rodzaj „{w['rodzaj_analityki']}”, a konto nadrzędne "
            f"„{w['nadrzedne']}” ma rodzaj „{w['rodzaj_nadrzednego']}”. Na analityce stoi saldo "
            f"{z_groszy(int(w['saldo_g']))}. Przeksięgowanie wyniku liczy takie konto według jego rodzaju, a nie "
            "według konta nadrzędnego, więc saldo trafiłoby poza miejsce, w którym stoi analityka. Przeksięguj je na "
            "konto o tym samym rodzaju co konto nadrzędne przed zamknięciem okresu.",
            kod="ksiegi.rodzaj_analityki",
        )


def zamknij_okres(
    conn: sqlite3.Connection, *, okres_id: int
) -> WynikZamknieciaOkresu:
    """Zamyka okres obrotowy: przeksięgowuje wynik, pieczętuje, blokuje.

    Wszystko w JEDNEJ transakcji, i to nie jest ostrożność na wyrost:
    między policzeniem skrótu a zapisem pieczęci równoległy pisarz
    mógłby dopisać dekret, a pieczęć od pierwszej chwili opisywałaby
    księgę, której nie ma. Ta sama uwaga stoi przy `kpir.zamkniecie.
    zamknij_miesiac` i z tego samego powodu.

    Warunki wstępne są cztery i każdy odmawia osobno: okres jeszcze nie
    zamknięty, poprzedni okres zamknięty, brak dekretów roboczych,
    ustalona polityka rachunkowości na ostatni dzień okresu. Piąty —
    domknięcie zestawienia obrotów i sald — jest sprawdzany DWA RAZY:
    przed przeksięgowaniem i po nim. Przed, bo zamykanie ksiąg, które
    się nie domykają, jest pieczętowaniem awarii; po, bo dekret
    przeksięgowania sam musi tę równość zachować.
    """
    with transakcja(conn):
        okres = model.okres_po_id(conn, okres_id)
        if czy_zamkniety(conn, okres_id) or okres.status == "zamkniety":
            raise KsiegiError(
                f"Okres obrotowy „{okres.nazwa}” jest już zamknięty. "
                "Zamknięcie jest jednorazowe: drugie przeksięgowanie wyniku "
                "zdjęłoby z kont wynikowych kwoty, których tam już nie ma.", kod="ksiegi.okres_juz_zamkniety"
            )
        _wymagaj_poprzednie_zamkniete(conn, okres)
        _wymagaj_brak_dekretow_roboczych(conn, okres)
        _wymagaj_brak_zobowiazan_walutowych(conn, okres)
        polityka_okresu = polityka.obowiazujaca(conn, okres.data_do)
        _wymagaj_analityki_tego_samego_rodzaju(conn, okres)

        obroty_salda.zestawienie(conn, okres=okres).sprawdz()
        dekret_wyniku_id, wynik = przeksieguj_wynik(conn, okres=okres)
        obroty_salda.zestawienie(conn, okres=okres).sprawdz()

        skrot = hash_tresci_okresu(conn, okres)
        wersja = rejestr_regul.wersja_regul(okres.data_do)
        # Pieczęcią jest `sha256=...`; wynik i liczba dekretów stoją obok
        # jako czytelny kontekst dla człowieka, nie jako część mechanizmu
        # wykrywania zmian (wzorzec `kpir.zamkniecie_roku.zamknij_rok`).
        liczba_dekretow = len(dziennik.dekrety_okresu(conn, okres_id))
        suma_kontrolna = (
            f"sha256={skrot};wynik={wynik};dekretow={liczba_dekretow}"
        )

        cur = conn.execute(
            """
            INSERT INTO zamkniecie_okresu (
                okres_id, suma_kontrolna, wersja_regul, polityka_id,
                dekret_wyniku_id, wynik_finansowy
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                okres_id,
                suma_kontrolna,
                wersja,
                polityka_okresu.id,
                dekret_wyniku_id,
                str(wynik),
            ),
        )
        db.wymagany_lastrowid(cur)
        # Status na końcu: po tej instrukcji w okresie nie powstanie już
        # żaden dekret (wyzwalacze migracji 0036), więc przeksięgowanie
        # musiało się odbyć wcześniej.
        conn.execute(
            "UPDATE okres_obrotowy SET status = 'zamkniety' WHERE id = ?",
            (okres_id,),
        )
        core_dziennik.zapisz(
            conn,
            operacja="zamkniecie_okresu_obrotowego",
            encja="okres_obrotowy",
            encja_id=okres_id,
            dane_przed={"status": "otwarty"},
            dane_po={
                "status": "zamkniety",
                "wynik_finansowy": str(wynik),
                "suma_kontrolna": suma_kontrolna,
                "wersja_regul": wersja,
                "polityka_id": polityka_okresu.id,
                "dekret_wyniku_id": dekret_wyniku_id,
            },
        )
    return WynikZamknieciaOkresu(
        okres=okres,
        wynik_finansowy=wynik,
        dekret_wyniku_id=dekret_wyniku_id,
        suma_kontrolna=suma_kontrolna,
        wersja_regul=wersja,
        polityka_id=polityka_okresu.id,
    )


def _pozniejsze_przeniesienie_wyniku(conn: sqlite3.Connection, *, data_operacji: date) -> sqlite3.Row | None:
    """Czynne przeniesienie z 860 na 820 albo 801 datowane PO `data_operacji`, albo `None`.

    Takie przeniesienie już zdjęło saldo 860, a saldo na `data_operacji` go nie zna. Drugi dekret z wcześniejszą
    datą przeniósłby ten sam wynik ponownie. Stornowane przeniesienie nie liczy się: jego wynik wrócił na 860."""
    conn.row_factory = sqlite3.Row
    return conn.execute(
        f"""
        SELECT d.id AS dekret_id, d.data_operacji AS data_operacji, z.konto_numer AS konto_numer,
               nr_d.nr AS nr_w_dzienniku
          FROM dekret AS d
          {nr_w_dzienniku_join('d')}
          JOIN zapis AS z ON z.dekret_id = d.id
         WHERE d.status = 'zatwierdzony'
           AND d.storno_do_dekretu_id IS NULL
           AND d.data_operacji > ?
           AND z.konto_numer IN (?, ?)
           AND EXISTS (
                SELECT 1 FROM zapis AS w WHERE w.dekret_id = d.id AND w.konto_numer = ?
           )
         ORDER BY d.data_operacji, d.id
         LIMIT 1
        """,
        (data_operacji.isoformat(), *KONTA_PODZIALU_WYNIKU, KONTO_WYNIK_FINANSOWY),
    ).fetchone()


def rozlicz_wynik(
    conn: sqlite3.Connection,
    *,
    data_operacji: date,
    konto_docelowe: str,
    opis: str,
) -> int:
    """Przenosi saldo konta 860 na wskazane konto (820 albo 801).

    `konto_docelowe` NIE MA WARTOŚCI DOMYŚLNEJ i to jest ta sama
    zasada, co przy `profil_podatkowy.forma_opodatkowania` (migracja
    0026): podział wyniku jest decyzją organu zatwierdzającego, a
    domyślne 820 albo 801 byłoby uchwałą napisaną przez program.
    Wołający podaje 820 „Rozliczenie wyniku finansowego", gdy uchwały
    jeszcze nie ma, albo wprost 801 „Kapitał zapasowy", gdy uchwała
    przeznaczyła zysk na kapitał.

    Data operacji jest ARGUMENTEM, a nie datą zamknięcia roku, bo
    podział wyniku jest zdarzeniem roku NASTĘPNEGO — dzieje się pod datą
    uchwały, w okresie wtedy otwartym. Zaksięgowany w roku zamkniętym
    odbiłby się od wyzwalaczy migracji 0036 i słusznie: rok zamknięty
    jest zamknięty także dla podziału swojego własnego wyniku.
    """
    if konto_docelowe not in KONTA_PODZIALU_WYNIKU:
        raise KsiegiError(
            f"Podział wyniku przenosi saldo na konto {' albo '.join(KONTA_PODZIALU_WYNIKU)}, "
            f"a podano „{konto_docelowe}”. Inne konto nie jest rozliczeniem wyniku finansowego spółki.",
            kod="ksiegi.konto_podzialu_wyniku",
        )
    with transakcja(conn):
        saldo_g = _saldo_konta_groszy(
            conn, konto_numer=KONTO_WYNIK_FINANSOWY, na_dzien=data_operacji
        )
        if saldo_g == 0:
            raise KsiegiError(
                f"Konto {KONTO_WYNIK_FINANSOWY} „Wynik finansowy” ma na dzień "
                f"{data_operacji.isoformat()} saldo zerowe — nie ma czego "
                "przenieść. Wynik przeksięgowuje się na to konto przy "
                "zamknięciu okresu (`ksiegi zamknij`); jeżeli okres nie "
                "został zamknięty, przenosić nie ma jeszcze czego.", kod="ksiegi.brak_wyniku_do_rozliczenia"
            )
        pozniejsze = _pozniejsze_przeniesienie_wyniku(conn, data_operacji=data_operacji)
        if pozniejsze is not None:
            raise KsiegiError(
                f"Wynik jest już przeniesiony dekretem nr {pozniejsze['nr_w_dzienniku']} (ID {pozniejsze['dekret_id']}) z dnia "
                f"{pozniejsze['data_operacji']} na konto {pozniejsze['konto_numer']}, a ten podział ma datę "
                f"{data_operacji.isoformat()}, wcześniejszą. Saldo konta {KONTO_WYNIK_FINANSOWY} na tę datę "
                "tamtego przeniesienia nie obejmuje, więc drugi dekret przeniósłby ten sam wynik ponownie. "
                "Najpierw storno tamtego dekretu, potem podział z właściwą datą.",
                kod="ksiegi.podzial_wyniku_pozniejszy",
            )
        kwota = z_groszy(abs(saldo_g))
        zdejmujaca = _strona_zdejmujaca(saldo_g)
        return dziennik.zaksieguj(
            conn,
            data_operacji=data_operacji,
            data_zaksiegowania=data_operacji,
            opis=opis,
            pozycje=[
                PozycjaDekretu(
                    konto_numer=KONTO_WYNIK_FINANSOWY,
                    strona=zdejmujaca,
                    kwota=kwota,
                    opis=None,
                ),
                PozycjaDekretu(
                    konto_numer=konto_docelowe,
                    strona="Wn" if zdejmujaca == "Ma" else "Ma",
                    kwota=kwota,
                    opis=None,
                ),
            ],
        )


#: Konto, na które trafia wynik przy zamknięciu, i konto, na które
#: przenosi go uchwała o podziale — wymienione tu, żeby wołający miał je
#: skąd wziąć bez sięgania do `bilans_otwarcia`.
__all__ = [
    "KONTO_ROZLICZENIE_WYNIKU",
    "KONTO_WYNIK_FINANSOWY",
    "WynikZamknieciaOkresu",
    "czy_zamkniety",
    "hash_tresci_okresu",
    "pieczec",
    "przeksieguj_wynik",
    "rozlicz_wynik",
    "salda_wynikowe",
    "zamknij_okres",
]
