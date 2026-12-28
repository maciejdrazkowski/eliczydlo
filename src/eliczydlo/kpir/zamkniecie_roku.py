"""Zamknięcie roku KPIR — zadanie: remanent końcowy na 31.12,
walidacja kompletności (wszystkie miesiące zamknięte, oba remanenty
obecne), blokada edycji roku, eksport, suma kontrolna, dochód roczny.

Osobny plik obok `zamkniecie.py` (który obsługuje zamknięcie
MIESIĄCA i jedyny wyjątek edycyjny — uzupełnienie kol. 3 — i którego
AGENTS.md każe nie przepisywać). Ten moduł operuje o
poziom wyżej: na całym ROKU, wymagając, żeby wszystkie jego miesiące
były już zamknięte przez `zamkniecie.zamknij_miesiac`.

Kierunek zależności: `kpir` NIE WOLNO zależeć od
`podatki` ani `jpk` — dlatego `dochod_roczny` liczy dochód WYŁĄCZNIE
z danych własnych KPIR (kol. 9-16 + remanenty), bez stawek podatkowych
ani limitów odliczeń (to należy do `podatki`, który CZYTA ten moduł —
`podatki/pit36l_roczny.py` — a nie odwrotnie). `jpk/pkpir.py` też czyta
ten moduł (jpk zależy od kpir, odczyt) — dzięki temu P_4 w JPK_PKPiR i
dochód roczny w PIT-36L pochodzą z JEDNEGO wspólnego źródła prawdy
(`dochod_roczny` niżej), zamiast dwóch osobnych, potencjalnie
rozjeżdżających się wyliczeń tego samego wzoru.

USTALENIE ZNAKU KOREKTY REMANENTOWEJ (nie z pamięci — wprost z art. 24
ust. 2 ustawy o PIT): "dochodem [...] jest różnica pomiędzy przychodem
[...] a kosztami uzyskania, powiększona o różnicę pomiędzy wartością
remanentu końcowego i początkowego towarów [...], jeżeli wartość
remanentu końcowego jest wyższa niż wartość remanentu początkowego, lub
pomniejszona o różnicę pomiędzy wartością remanentu początkowego i
końcowego, jeżeli wartość remanentu początkowego jest wyższa". Oba
przypadki opisane w przepisie sprowadzają się do JEDNEGO wzoru:

    dochod = przychod - koszty + (remanent_koncowy - remanent_poczatkowy)

— gdy `koncowy > poczatkowy`, różnica jest dodatnia i dochód rośnie
("powiększona o różnicę"); gdy `poczatkowy > koncowy`, różnica jest
ujemna i dochód maleje o dokładnie tyle, o ile przepis każe go
pomniejszyć ("pomniejszona o różnicę"). Test `test_kpir_zamkniecie_
roku.py` sprawdza oba znaki wprost.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

from eliczydlo.bledy import KpirError

from eliczydlo.core import db, dziennik, pamiec_odczytu
from eliczydlo.core.pliki import pisarz_csv
from eliczydlo.core.transakcja import transakcja
from eliczydlo.kpir import kolumny
from eliczydlo.kpir import model as kpir_model

_TYPY_REMANENTU = ("poczatkowy", "koncowy")


def czy_rok_zamkniety(conn: sqlite3.Connection, rok: int) -> bool:
    row = conn.execute("SELECT 1 FROM zamkniecie_roku WHERE rok = ?", (rok,)).fetchone()
    return row is not None


def dochod_zapieczetowany(conn: sqlite3.Connection, rok: int) -> Decimal:
    """Dochód roczny zapisany przy `zamknij_rok` (`zamkniecie_roku.dochod_roczny`). Rok
    niezamknięty to błąd wołającego: najpierw `czy_rok_zamkniety`."""
    row = conn.execute("SELECT dochod_roczny FROM zamkniecie_roku WHERE rok = ?", (rok,)).fetchone()
    if row is None:
        raise ValueError(f"Rok {rok} nie jest zamknięty, więc nie ma zapieczętowanego dochodu.")
    return Decimal(row[0])


def wartosc_remanentu(conn: sqlite3.Connection, rok: int, typ: str) -> Decimal | None:
    """Zwraca wartość remanentu danego typu ('poczatkowy'/'koncowy') dla
    `rok`, albo `None`, jeśli jeszcze nie zapisany.

    Deleguje do `kpir.model.wartosc_remanentu` — ta funkcja
    istniała tu osobno i czytała tę samą kolumnę niezależnie; dwa
    odczyty tej samej rzeczy to dokładnie ta klasa ryzyka, przed którą
    broni `kpir.model.sprawdz_ciaglosc_remanentow`, więc zamiast dopisać
    trzeci, ten deleguje do jedynego źródła prawdy."""
    if typ not in _TYPY_REMANENTU:
        raise ValueError(f"Nieprawidłowy typ remanentu: {typ!r}")
    return kpir_model.wartosc_remanentu(conn, rok, typ)


def odmowa_remanentu_koncowego_na_31_12(rok: int, dni_spisu_zakonczenia: frozenset[date]) -> str | None:
    """Zdanie odmowy remanentu końcowego na 31.12 roku `rok` albo `None`, gdy remanent na 31.12 wolno zapisać.

    Odmowa dotyczy roku, w którym działalność zakończyła się albo przekształciła: wtedy spis z natury na ten
    dzień zastępuje remanent na 31.12. Ten sam tekst czyta ekran Remanenty, żeby przycisk nie obiecywał zapisu,
    który domena i tak odrzuci."""
    zdarzenia = sorted(d for d in dni_spisu_zakonczenia if d.year == rok)
    if not zdarzenia:
        return None
    return (
        f"Działalność zakończyła się albo przekształciła w tym roku ({zdarzenia[0].isoformat()}), "
        f"więc remanent na 31.12.{rok} nie zastępuje spisu na ten dzień. Spis z natury sporządza się przez "
        "`dzialalnosc spis` albo `przeksztalcenie spis`."
    )


def zapisz_remanent_koncowy(
    conn: sqlite3.Connection,
    rok: int,
    data_spisu: date,
    wartosc: Decimal,
    sciezka_dokumentu: str | None = None,
    *,
    pierwszy_rok_dzialalnosci: int | None = None,
    pozycje: list[kpir_model.PozycjaRemanentu] | None = None,
    dni_spisu_zakonczenia: frozenset[date] = frozenset(),
    ze_spisu_zakonczenia: bool = False,
    dzis: date | None = None,
) -> int:
    """Zapisuje remanent końcowy roku podatkowego: na 31.12 albo, gdy działalność
    zakończyła się w tym roku, na dzień zakończenia.
    Podstawa spisu na dzień zakończenia: § 20 ust. 1 rozporządzenia DU/2025/1299, art. 24
    ust. 3a ustawy o PIT oraz art. 14 ust. 5 ustawy o VAT, więc każda pozycja takiego spisu ma zbiór, a składniki spisu VAT stawkę. Spis na
    31.12 stawki nie niesie. Zwraca id wiersza `remanent` (w odróżnieniu od
    `zapisz_remanent_poczatkowy` NIE tworzy wpisu w `kpir_wpis` — wartość
    remanentu końcowego koryguje dochód roczny bezpośrednio (art. 24 ust.
    2 ustawy o PIT), nie jest kwotą żadnej z kolumn 9-16 księgi).

    Wymaga istniejącego remanentu początkowego dla `rok` (rok musi być
    już "otwarty" księgowo) i braku już zapisanego remanentu końcowego
    (jeden na rok — `UNIQUE (rok, typ)` w tabeli `remanent`).

    `pierwszy_rok_dzialalnosci` (opcjonalny, jak w `kpir.model
    .zapisz_remanent_poczatkowy` — `None` pomija sprawdzenie): po zapisie
    sprawdza, czy remanent POCZĄTKOWY roku `rok + 1`, jeśli już istnieje
    (rzadkie — wpisanie przyszłego roku przed zamknięciem tego — ale
    możliwe), zgadza się z wartością właśnie zapisaną tutaj. To jest ta
    sama tożsamość co przy zapisie początkowego, sprawdzana z DRUGIEJ
    strony, bo remanenty można wpisać w dowolnej kolejności.

    `pozycje` (wymagane — patrz `kpir.model.zapisz_remanent_
    poczatkowy` dla pełnego wyjaśnienia): muszą sumować się do
    `wartosc`, którą i tylko którą dalej czyta `dochod_roczny`, pieczęć
    roku i JPK_PKPiR P_2.

    `dni_spisu_zakonczenia` to dni, na które spis z natury idzie drogą spisu zakończenia albo
    przekształcenia (koniec działalności z configu i wpis przekształcenia). Na taki dzień remanent
    roczny jest odmową przed zapisem: tylko `ze_spisu_zakonczenia=True` (`dzialalnosc spis`,
    `przeksztalcenie spis`) niesie stawki VAT składników spisu. Bez tego remanent roczny na ten dzień
    zapisywałby spis bez podatku od spisu (art. 14 ust. 5 ustawy o VAT). Ten sam powód odmawia remanentu
    na 31.12, gdy dzień z tej listy wypada w roku `rok`."""
    # Spis z natury na dzień, który jeszcze nie nadszedł, nie ma czego opisać. `dzis` podaje usługa, testy podają wprost.
    if dzis is not None and data_spisu > dzis:
        raise ValueError(
            f"Spis na dzień {data_spisu.isoformat()} jeszcze nie nadszedł (dziś {dzis.isoformat()}). "
            "Remanentu z datą przyszłą nie zapisuje się."
        )
    # Dzień spisu zakończenia sprawdzany pierwszy: na ten dzień obowiązuje tylko droga spisu z pozycjami.
    if data_spisu in dni_spisu_zakonczenia and data_spisu.year == rok:
        if not ze_spisu_zakonczenia:
            raise ValueError(
                f"Spis na dzień {data_spisu.isoformat()} (zakończenie albo przekształcenie działalności) "
                "sporządza się przez `dzialalnosc spis` albo `przeksztalcenie spis`, a nie jako remanent "
                "roczny: tylko ta droga niesie stawki VAT składników spisu (art. 14 ust. 5 ustawy o VAT)."
            )
        if pozycje is None:
            raise ValueError(
                "Spis z dnia zakończenia działalności wymaga pozycji, a każda ma zbiór (remanent, spis_vat "
                "albo oba). Stawka VAT jest wymagana przy składnikach spisu VAT (art. 14 ust. 5 ustawy o VAT)."
            )
    elif data_spisu == date(rok, 12, 31):
        # Zakończenie albo przekształcenie w tym roku ma własny spis z natury na swój dzień. Remanent na 31.12
        # nie może go zastąpić: zająłby jedyny remanent końcowy roku i odebrał spisowi wartość z VAT.
        odmowa = odmowa_remanentu_koncowego_na_31_12(rok, dni_spisu_zakonczenia)
        if odmowa is not None:
            raise ValueError(odmowa)
        if pozycje and any(p.stawka_vat is not None for p in pozycje):
            raise ValueError(
                "Stawkę VAT podaje się tylko w spisie z dnia zakończenia działalności, "
                f"a spis na 31.12.{rok} jej nie ma."
            )
    else:
        raise ValueError(
            f"Remanent końcowy musi być sporządzony na 31.12.{rok} "
            f"(spis z natury na koniec roku podatkowego) albo na dzień zakończenia "
            f"działalności w tym roku, a podano {data_spisu.isoformat()}."
        )
    # Obecność remanentu początkowego i brak końcowego czytają stan bazy —
    # poza transakcją dwa równoległe wywołania przeszłyby kontrolę „już
    # istnieje" jednocześnie i o duplikat rozbiłby się dopiero `UNIQUE`.
    with transakcja(conn):
        if not kpir_model.czy_remanent_istnieje(conn, rok, "poczatkowy"):
            raise KpirError(
                f"Brak remanentu początkowego dla roku {rok} — nie można zapisać "
                "remanentu końcowego roku, który nie ma zapisanego początku.", kod="kpir.rok_niekompletny"
            )
        if kpir_model.czy_remanent_istnieje(conn, rok, "koncowy"):
            raise ValueError(f"Remanent końcowy dla roku {rok} już istnieje.")
        if wartosc < 0:
            raise ValueError("Wartość remanentu nie może być ujemna.")
        # Kwota idzie do JPK_PKPiR, którego schemat dopuszcza tylko pełne grosze.
        if wartosc != wartosc.quantize(Decimal("0.01")):
            raise ValueError(f"Kwota remanentu {wartosc} ma więcej niż dwa miejsca po przecinku.")

        # Stan miesięczny późniejszy niż ten remanent byłby w łańcuchu stanów roku ponad remanentem końcowym:
        # odmowa przed zapisem, zamiast wiersza, którego każde wyliczenie roku potem odrzuca. Ten sam miesiąc zastępuje stan.
        pozniejszy = conn.execute(
            "SELECT miesiac FROM remanent_miesieczny WHERE miesiac > ? AND miesiac LIKE ? ORDER BY miesiac LIMIT 1",
            (data_spisu.isoformat()[:7], f"{rok:04d}-%"),
        ).fetchone()
        if pozniejszy is not None:
            raise KpirError(
                f"Jest zapisany remanent na koniec {pozniejszy[0]}, czyli po dacie remanentu końcowego "
                f"({data_spisu.isoformat()}). Najpierw go wycofaj: `kpir remanent-miesieczny-wycofaj "
                f"--miesiac {pozniejszy[0]} --potwierdzam`.",
                kod="kpir.remanent_miesieczny_pozniejszy",
            )

        cur = conn.execute(
            """
            INSERT INTO remanent (rok, typ, data, wartosc, sciezka_dokumentu, kpir_wpis_id)
            VALUES (?, 'koncowy', ?, ?, ?, NULL)
            """,
            (rok, data_spisu.isoformat(), str(wartosc), sciezka_dokumentu),
        )
        remanent_id = db.wymagany_lastrowid(cur)
        kpir_model.zapisz_pozycje_remanentu(
            conn, remanent_id, pozycje, oczekiwana_wartosc=wartosc
        )
        dziennik.zapisz(
            conn,
            operacja="remanent_koncowy",
            encja="remanent",
            dane_po={"rok": rok, "data": data_spisu.isoformat(), "wartosc": str(wartosc)},
        )
        if pierwszy_rok_dzialalnosci is not None:
            kpir_model.sprawdz_i_odnotuj_ciaglosc_remanentow(
                conn, rok + 1, pierwszy_rok_dzialalnosci=pierwszy_rok_dzialalnosci
            )
    return remanent_id


def miesiac_startowy_roku(conn: sqlite3.Connection, rok: int) -> str:
    """Najwcześniejszy miesiąc z wpisami KPIR danego roku (zwykle miesiąc
    remanentu początkowego, wpisu nr 1 księgi tego roku)."""
    row = conn.execute(
        "SELECT MIN(miesiac) FROM kpir_wpis WHERE rok = ?", (rok,)
    ).fetchone()
    if row is None or row[0] is None:
        raise KpirError(f"Rok {rok} nie ma żadnych wpisów KPIR.", kod="kpir.rok_niekompletny")
    return row[0]


def miesiace_roku(conn: sqlite3.Connection, rok: int) -> list[str]:
    """Lista 'YYYY-MM' od miesiąca startowego roku do grudnia tego roku,
    włącznie, chronologicznie."""
    startowy = miesiac_startowy_roku(conn, rok)
    _, mies_od = (int(x) for x in startowy.split("-"))
    return [f"{rok:04d}-{m:02d}" for m in range(mies_od, 13)]


def _wpis_przeksztalcenia(conn: sqlite3.Connection) -> date | None:
    """Data wpisu przekształcenia JDG do KRS (migracja 0199). To ten sam odczyt co
    `podatki.cit.wpis_przeksztalcenia`; tu powtórzony, bo `podatki.cit` importuje `kpir`.
    W bloku `pamiec_odczytu.na_wywolanie()` czytany raz."""
    return pamiec_odczytu.raz(conn, "przeksztalcenie", lambda: _wpis_przeksztalcenia_z_bazy(conn))


def _wpis_przeksztalcenia_z_bazy(conn: sqlite3.Connection) -> date | None:
    wiersz = conn.execute("SELECT data_wpisu_krs FROM przeksztalcenie WHERE id = 1").fetchone()
    return None if wiersz is None else date.fromisoformat(str(wiersz[0]))


def _data_remanentu_koncowego(conn: sqlite3.Connection, rok: int) -> date:
    row = conn.execute(
        "SELECT data FROM remanent WHERE rok = ? AND typ = 'koncowy'", (rok,)
    ).fetchone()
    if row is None:
        raise KpirError(f"Brak remanentu końcowego dla roku {rok}.", kod="kpir.rok_niekompletny")
    return date.fromisoformat(str(row[0])[:10])


def koniec_dzialalnosci(conn: sqlite3.Connection, data_zakonczenia: date | None) -> date | None:
    """Ostatni dzień działalności JDG według danych programu: dzień PRZED wpisem przekształcenia do KRS,
    a bez wpisu data zakończenia z configu. `None`, gdy nic nie kończy działalności (działa do końca roku).

    Od wpisu księgi prowadzi spółka, więc JDG działa do dnia poprzedzającego wpis. Gdy config i wpis podają
    różne dni, program odmawia z obiema datami, zamiast wybrać jedną z nich."""
    wpis = _wpis_przeksztalcenia(conn)
    if wpis is None:
        return data_zakonczenia
    koniec = wpis - timedelta(days=1)
    if data_zakonczenia is not None and data_zakonczenia != koniec:
        raise KpirError(
            f"Data zakończenia działalności w configu to {data_zakonczenia.isoformat()}, a wpis przekształcenia "
            f"{wpis.isoformat()} daje koniec {koniec.isoformat()} (dzień przed wpisem). "
            "CO ZROBIĆ: popraw `data_zakonczenia` w config.toml na tę datę, albo popraw wpis poleceniem "
            "`przeksztalcenie korekta --data RRRR-MM-DD --potwierdz \"KORYGUJ WPIS PRZEKSZTAŁCENIA\"`.",
            kod="kpir.rozjazd_konca_dzialalnosci",
        )
    return koniec


def ostatni_dzien_jdg(conn: sqlite3.Connection, rok: int) -> date:
    """Ostatni dzień działalności JDG w roku `rok`, wyznaczony z remanentu końcowego i wpisu przekształcenia.

    Bez wpisu przekształcenia w tym roku liczy się dzień remanentu końcowego: 31.12 albo dzień zakończenia,
    na który spis idzie drogą spisu zakończenia. Wpis w tym roku przesuwa koniec na dzień przed wpisem i wymaga,
    by remanent końcowy był na dzień wpisu (`przeksztalcenie spis`): ten spis zamyka JDG. Wpis 1 stycznia
    zamyka działalność w poprzednim roku, więc rok wpisu nie ma JDG i to jest odmowa."""
    remanent = _data_remanentu_koncowego(conn, rok)
    wpis = _wpis_przeksztalcenia(conn)
    if wpis is None or wpis.year != rok:
        return remanent
    if remanent != wpis:
        raise KpirError(
            f"Remanent końcowy za {rok} jest na {remanent.isoformat()}, a wpis przekształcenia na "
            f"{wpis.isoformat()}. Spis zamykający JDG idzie na dzień wpisu. CO ZROBIĆ: zrób spis na dzień "
            "wpisu (`przeksztalcenie spis`) albo popraw wpis (`przeksztalcenie korekta --data RRRR-MM-DD --potwierdz \"KORYGUJ WPIS PRZEKSZTAŁCENIA\"`).",
            kod="kpir.rozjazd_konca_dzialalnosci",
        )
    koniec = wpis - timedelta(days=1)
    if koniec.year != rok:
        raise KpirError(
            f"Wpis przekształcenia {wpis.isoformat()} daje koniec działalności {koniec.isoformat()}, czyli przed "
            f"rokiem {rok}: JDG nie działała w {rok} i nie ma tu czego rozliczać.",
            kod="kpir.rozjazd_konca_dzialalnosci",
        )
    return koniec


def miesiac_koncowy_roku(conn: sqlite3.Connection, rok: int) -> str:
    """Ostatni miesiąc roku w księdze: miesiąc ostatniego dnia działalności JDG (`ostatni_dzien_jdg`).
    Miesiące po nim nie istnieją w KPiR, więc nie ma dla nich składek do liczenia. PIT-36, PIT-36L,
    kompletność roku i odliczenie składek czytają ten sam koniec."""
    return ostatni_dzien_jdg(conn, rok).strftime("%Y-%m")


def miesiace_do_zamkniecia(conn: sqlite3.Connection, rok: int) -> list[str]:
    """Miesiące roku od startu do `miesiac_koncowy_roku` włącznie: zakres, którego dotyczy zeznanie."""
    koniec = miesiac_koncowy_roku(conn, rok)
    return [m for m in miesiace_roku(conn, rok) if m <= koniec]


def suma_przychodu_rok(conn: sqlite3.Connection, rok: int) -> Decimal:
    rows = conn.execute(
        "SELECT kol11_razem_przychod FROM kpir_wpis WHERE rok = ?", (rok,)
    ).fetchall()
    return sum((Decimal(r[0]) for r in rows), Decimal("0"))


def suma_kosztow_rok(conn: sqlite3.Connection, rok: int) -> Decimal:
    """Koszty do wyliczenia dochodu = kol. 12 + kol. 13 + kol. 16 (PUŁAPKA
    kol. 16, `kpir.kolumny.koszty_do_dochodu` — pkt 14
    objaśnień do Dz.U. 2025 poz. 1299: kol. 16 sumuje TYLKO kol. 14+15,
    ale kol. 12 i 13 mimo to wchodzą osobno do kosztów przy liczeniu
    dochodu)."""
    rows = conn.execute(
        "SELECT k.kol12_zakup_towarow, k.kol13_koszty_uboczne_zakupu, k.kol16_razem_wydatki, "
        "COALESCE(n.kwota, '0') "
        "FROM kpir_wpis k LEFT JOIN wynagrodzenie_natura n ON n.kpir_wpis_id = k.id "
        "WHERE k.rok = ?",
        (rok,),
    ).fetchall()
    koszty = sum(
        (
            kolumny.koszty_do_dochodu(Decimal(r[0]), Decimal(r[1]), Decimal(r[2]), Decimal(r[3]))
            for r in rows
        ),
        Decimal("0"),
    )
    # Zmiany kosztu z korekt błędu rachunkowego w zamkniętych miesiącach roku (migracja 0473) wchodzą do roku,
    # w którym leżą miesiące kosztu pierwotnego, nie roku otrzymania korekty.
    return koszty + kpir_model.suma_poprawy_kosztu(conn, f"{rok:04d}-01", f"{rok:04d}-12")


def dochod_roczny(conn: sqlite3.Connection, rok: int) -> Decimal:
    """Dochód roczny wg art. 24 ust. 2 ustawy o PIT — patrz USTALENIE w
    docstringu modułu. Wymaga zapisanych obu remanentów (poczatkowy i
    koncowy) dla `rok`."""
    remanent_poczatkowy = wartosc_remanentu(conn, rok, "poczatkowy")
    remanent_koncowy = wartosc_remanentu(conn, rok, "koncowy")
    if remanent_poczatkowy is None or remanent_koncowy is None:
        raise KpirError(
            f"Brak remanentu początkowego i/lub końcowego dla roku {rok} — "
            "dochód roczny wymaga obu.", kod="kpir.rok_niekompletny"
        )
    przychod = suma_przychodu_rok(conn, rok)
    koszty = suma_kosztow_rok(conn, rok)
    korekta_remanentowa = remanent_koncowy - remanent_poczatkowy
    return przychod - koszty + korekta_remanentowa


def waliduj_kompletnosc_roku(conn: sqlite3.Connection, rok: int) -> None:
    """Rzuca `kpir.rok_niekompletny`, jeśli brakuje któregoś z remanentów
    albo istnieje choćby jeden niezamknięty miesiąc w zakresie roku.

    Rok zakończony wcześniej niż 31.12 kończy się miesiącem remanentu końcowego:
    miesiące po nim nie istnieją w księdze i nie muszą być zamknięte."""
    if wartosc_remanentu(conn, rok, "poczatkowy") is None:
        raise KpirError(f"Brak remanentu początkowego dla roku {rok}.", kod="kpir.rok_niekompletny")
    if wartosc_remanentu(conn, rok, "koncowy") is None:
        raise KpirError(
            f"Brak remanentu końcowego dla roku {rok} (spis na 31.12 albo na dzień "
            "zakończenia działalności).",
            kod="kpir.rok_niekompletny",
        )
    koniec = miesiac_koncowy_roku(conn, rok)
    brakujace = [
        m
        for m in miesiace_roku(conn, rok)
        if m <= koniec and not kpir_model.czy_miesiac_zamkniety(conn, m)
    ]
    if brakujace:
        raise KpirError(
            f"Rok {rok} ma niezamknięte miesiące: {', '.join(brakujace)}. "
            "Zamknij je najpierw na ekranie Księgowość > Zamknięcia (w wierszu poleceń: `kpir zamknij --okres RRRR-MM`).", kod="kpir.rok_niekompletny"
        )


def rok_kompletny(conn: sqlite3.Connection, rok: int) -> bool:
    """Prawda, gdy `waliduj_kompletnosc_roku` przechodzi. Odmowę kompletności
    (`kpir.rok_niekompletny`) zamienia na `False`; każdy inny błąd idzie dalej."""
    try:
        waliduj_kompletnosc_roku(conn, rok)
    except KpirError as blad:
        if blad.kod == "kpir.rok_niekompletny":
            return False
        raise
    return True


#: Grosz — wspólna precyzja normalizacji kwot przed zahaszowaniem
#: (patrz `_norm_kwota`), spójna z `core.kwoty` i `_zaokr` w innych
#: modułach.
_GROSZ = Decimal("0.01")

#: Kolumny `kpir_wpis` wchodzące do pieczęci zamknięcia roku, w STAŁEJ
# kolejności.
#: Celowo BEZ `id` (autoincrement, techniczny) i `utworzono_ts`
#: (znacznik zapisu, nie treść zdarzenia gospodarczego) — pieczęć utrwala
#: TREŚĆ wpisu w chwili zamknięcia, nie artefakty przechowywania.
_KOLUMNY_KPIR_DO_PIECZECI: tuple[str, ...] = (
    "rok", "lp", "miesiac", "data_zdarzenia",
    "kol3_nr_ksef", "kol4_nr_dowodu", "kol5_id_podatkowy_kraj",
    "kol6_nazwa", "kol7_adres", "kol8_opis",
    "kol9_wartosc_sprzedanych_towarow", "kol10_pozostale_przychody",
    "kol11_razem_przychod", "kol12_zakup_towarow",
    "kol13_koszty_uboczne_zakupu", "kol14_wynagrodzenia",
    "kol15_pozostale_wydatki", "kol16_razem_wydatki",
    "kol17_wolna", "kol18_koszty_br", "kol19_uwagi",
    "zrodlo_typ", "zrodlo_id", "miesiac_zamkniety",
)

#: Podzbiór powyższych, który jest kwotą (Decimal-w-TEXT) i wymaga
#: normalizacji reprezentacji przed hashowaniem — patrz `_norm_kwota`.
_KOLUMNY_KWOTOWE_KPIR: frozenset[str] = frozenset(
    {
        "kol9_wartosc_sprzedanych_towarow",
        "kol10_pozostale_przychody",
        "kol11_razem_przychod",
        "kol12_zakup_towarow",
        "kol13_koszty_uboczne_zakupu",
        "kol14_wynagrodzenia",
        "kol15_pozostale_wydatki",
        "kol16_razem_wydatki",
        "kol18_koszty_br",
    }
)

_KOLUMNY_REMANENT_DO_PIECZECI: tuple[str, ...] = ("rok", "typ", "data", "wartosc", "sciezka_dokumentu")

_KOLUMNY_ODPIS_DO_PIECZECI: tuple[str, ...] = ("srodek_trwaly_id", "miesiac", "kwota")

#: Wyłączenia z podstawy składki zdrowotnej (migracja 0023). Wchodzą do
#: pieczęci z tego samego powodu co odpisy: nie są wpisem w księdze, ale
#: rozstrzygają o kwocie daniny za ten rok. Podmiana kwoty wyłączenia po
#: zamknięciu roku zmieniłaby składkę roczną, nie ruszając ani jednego
#: wiersza KPiR.
_KOLUMNY_WYLACZENIA_DO_PIECZECI: tuple[str, ...] = (
    "miesiac", "przychod", "koszt", "podstawa_prawna", "opis",
    "srodek_trwaly_id", "kpir_wpis_id",
)

_KOLUMNY_KWOTOWE_WYLACZENIA: frozenset[str] = frozenset({"przychod", "koszt"})


def _norm_kwota(tekst: str) -> str:
    """Reprezentacja kwoty ustalona na potrzeby pieczęci: `Decimal`
    zaokrąglony do grosza (`ROUND_HALF_UP`, spójnie z `core.kwoty`).
    Sprowadza "0" i "0.00" (oba realnie występują w `kpir_wpis` — kolumny
    mają `DEFAULT '0'`) do JEDNEJ reprezentacji, żeby ta sama wartość
    pieniężna zapisana dwoma różnymi napisami nie dawała dwóch różnych
    skrótów tej samej księgi."""
    return str(Decimal(tekst).quantize(_GROSZ, rounding=ROUND_HALF_UP))


def _wiersz_do_pieczeci(nazwy_kolumn: tuple[str, ...], kwotowe: frozenset[str], wiersz: sqlite3.Row) -> list[Any]:
    wynik: list[Any] = []
    for nazwa in nazwy_kolumn:
        wartosc = wiersz[nazwa]
        if wartosc is not None and nazwa in kwotowe:
            wartosc = _norm_kwota(wartosc)
        wynik.append(wartosc)
    return wynik


def _wiersze_kpir_do_pieczeci(conn: sqlite3.Connection, rok: int) -> list[list[Any]]:
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        f"SELECT {', '.join(_KOLUMNY_KPIR_DO_PIECZECI)} FROM kpir_wpis "
        "WHERE rok = ? ORDER BY lp",
        (rok,),
    ).fetchall()
    return [
        _wiersz_do_pieczeci(_KOLUMNY_KPIR_DO_PIECZECI, _KOLUMNY_KWOTOWE_KPIR, w) for w in wiersze
    ]


def _remanenty_do_pieczeci(conn: sqlite3.Connection, rok: int) -> list[list[Any]]:
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        f"SELECT {', '.join(_KOLUMNY_REMANENT_DO_PIECZECI)} FROM remanent "
        "WHERE rok = ? ORDER BY typ",
        (rok,),
    ).fetchall()
    return [
        _wiersz_do_pieczeci(_KOLUMNY_REMANENT_DO_PIECZECI, frozenset({"wartosc"}), w) for w in wiersze
    ]


def _odpisy_amortyzacyjne_do_pieczeci(conn: sqlite3.Connection, rok: int) -> list[list[Any]]:
    """Odpisy amortyzacyjne zaksięgowane w danym ROKU (`miesiac` w
    zakresie `{rok}-01`..`{rok}-12`) — tabela `odpis_amortyzacyjny` jest
    źródłem osobnym od `kpir_wpis` ("środki trwałe NIE
    wchodzą do spisu z natury"), więc każdy odpis wchodzi do pieczęci
    tu, niezależnie od tego, że jego kwota jest TAKŻE widoczna jako
    część odpowiadającego wiersza `kpir_wpis` (kol.15/16)."""
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        f"SELECT {', '.join(_KOLUMNY_ODPIS_DO_PIECZECI)} FROM odpis_amortyzacyjny "
        "WHERE miesiac LIKE ? ORDER BY srodek_trwaly_id, miesiac",
        (f"{rok:04d}-%",),
    ).fetchall()
    return [
        _wiersz_do_pieczeci(_KOLUMNY_ODPIS_DO_PIECZECI, frozenset({"kwota"}), w) for w in wiersze
    ]


def _wylaczenia_ze_skladki_do_pieczeci(conn: sqlite3.Connection, rok: int) -> list[list[Any]]:
    """Wyłączenia z podstawy składki zdrowotnej za dany rok (migracja
    0023) — patrz `_KOLUMNY_WYLACZENIA_DO_PIECZECI`."""
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        f"SELECT {', '.join(_KOLUMNY_WYLACZENIA_DO_PIECZECI)} FROM wylaczenie_ze_skladki "
        "WHERE rok = ? ORDER BY miesiac, id",
        (rok,),
    ).fetchall()
    return [
        _wiersz_do_pieczeci(
            _KOLUMNY_WYLACZENIA_DO_PIECZECI, _KOLUMNY_KWOTOWE_WYLACZENIA, w
        )
        for w in wiersze
    ]


def _wynagrodzenia_natura_do_pieczeci(conn: sqlite3.Connection, rok: int) -> list[list[Any]]:
    """Kwoty wynagrodzeń w naturze za rok (tabela `wynagrodzenie_natura`). Zmieniają koszty
    roku, więc wchodzą do pieczęci. Sekcja pojawia się w treści tylko wtedy, gdy są wpisy
    (patrz `tresc_ksiegi_do_hashowania`): pieczęcie lat bez takich kwot zostają bez zmian."""
    rows = conn.execute(
        "SELECT k.lp, n.kwota FROM wynagrodzenie_natura n "
        "JOIN kpir_wpis k ON k.id = n.kpir_wpis_id "
        "WHERE k.rok = ? ORDER BY k.lp",
        (rok,),
    ).fetchall()
    return [[r[0], _norm_kwota(r[1])] for r in rows]


def _poprawy_kosztu_do_pieczeci(conn: sqlite3.Connection, rok: int) -> list[list[Any]]:
    """Zmiany kosztu z korekt błędu rachunkowego do miesięcy `rok` (migracja 0473), których wpis korekty też
    leży w `rok`. Pieczęć opisuje księgę w chwili zamknięcia, więc korekta wpisana później (w roku korekty)
    nie zmienia skrótu zamkniętego roku. Jej wpływ na koszt roku pierwotnego pokazuje `suma_kosztow_rok`.
    Sekcja pojawia się tylko wtedy, gdy są wpisy (patrz `tresc_ksiegi_do_hashowania`), więc pieczęcie lat bez takich
    korekt zostają bez zmian."""
    rows = conn.execute(
        "SELECT p.miesiac_pierwotny, p.kwota FROM poprawa_kosztu_zakupu AS p "
        "JOIN kpir_wpis AS k ON k.id = p.kpir_wpis_id "
        "WHERE p.miesiac_pierwotny LIKE ? AND k.rok = ? ORDER BY p.id",
        (f"{rok:04d}-%", rok),
    ).fetchall()
    return [[r[0], _norm_kwota(r[1])] for r in rows]


def tresc_ksiegi_do_hashowania(conn: sqlite3.Connection, rok: int) -> str:
    """Kanoniczna, deterministyczna serializacja treści księgi za `rok`,
    wejście do `hash_tresci_roku`. Listy (nie słowniki) w STAŁEJ
    kolejności kolumn i wierszy (`ORDER BY` w każdym zapytaniu) —
    dwa uruchomienia na tej samej księdze i przeniesienie bazy na inną
    maszynę dają identyczny wynik. `ensure_ascii=True` gwarantuje czyste
    ASCII niezależnie od kodowania systemu, na którym Python akurat
    działa."""
    dane = {
        "rok": rok,
        "kpir_wpis": _wiersze_kpir_do_pieczeci(conn, rok),
        "remanenty": _remanenty_do_pieczeci(conn, rok),
        "odpisy_amortyzacyjne": _odpisy_amortyzacyjne_do_pieczeci(conn, rok),
        "wylaczenia_ze_skladki": _wylaczenia_ze_skladki_do_pieczeci(conn, rok),
    }
    natura = _wynagrodzenia_natura_do_pieczeci(conn, rok)
    if natura:
        dane["wynagrodzenia_natura"] = natura
    poprawy = _poprawy_kosztu_do_pieczeci(conn, rok)
    if poprawy:
        dane["poprawy_kosztu"] = poprawy
    return json.dumps(dane, ensure_ascii=True, separators=(",", ":"))


def hash_tresci_roku(conn: sqlite3.Connection, rok: int) -> str:
    """SHA-256 (hex) treści księgi za `rok` — WŁAŚCIWA pieczęć
    zamknięcia roku.
    W odróżnieniu od starej `suma_kontrolna` (konkatenacja `dochod`,
    `remanent_poczatkowy`, `remanent_koncowy` — trzy zagregowane liczby),
    ten skrót zależy od TREŚCI każdego wpisu KPIR, obu remanentów i
    każdego odpisu amortyzacyjnego roku — zmiana daty, kontrahenta,
    opisu, przesunięcie kwoty między kolumnami, ALBO dopisanie jednego
    wpisu i odjęcie innego o identycznej kwocie (przypadek, który starą
    sumę kontrolną zostawiał bez zmian, bo dochód wychodził ten sam) —
    każde z tych zmienia ten skrót.

    Program nie porównuje tego skrótu z pieczęcią przy późniejszych odczytach:
    `uzupelnij_nr_ksef` legalnie wpisuje kolumnę 3 w zamkniętym miesiącu, więc
    zgodność z pieczęcią nie dowodzi, że treść się nie zmieniła, a niezgodność
    nie dowodzi, że ją zmieniono. Pieczęć jest odciskiem chwili zamknięcia."""
    tresc = tresc_ksiegi_do_hashowania(conn, rok)
    return hashlib.sha256(tresc.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class WynikZamknieciaRoku:
    rok: int
    dochod_roczny: Decimal
    suma_kontrolna: str
    remanent_poczatkowy: Decimal
    remanent_koncowy: Decimal


def zamknij_rok(conn: sqlite3.Connection, rok: int) -> WynikZamknieciaRoku:
    """Zamyka rok: wymaga pełnej kompletności (`waliduj_kompletnosc_roku`),
    liczy dochód roczny i zapisuje sumę kontrolną w `zamkniecie_roku`.
    Jednorazowe — odmowa `kpir.rok_juz_zamkniety` przy powtórnym wywołaniu.

    Blokada edycji roku wynika ze SKŁADU warunku kompletności: żeby
    zamknąć rok, KAŻDY jego miesiąc musi być już zamknięty (`zamkniecie.
    zamknij_miesiac`), a to JUŻ blokuje edycję wpisów KPIR tych miesięcy
    (odmowa `kpir.miesiac_zamkniety`) — `zamknij_rok` nie duplikuje
    tego mechanizmu, tylko go wymusza jako warunek wstępny i pieczętuje
    wynik (dochód roczny, remanenty) sumą kontrolną."""
    # Kontrola „rok już zamknięty", walidacja kompletności i policzenie
    # pieczęci czytają stan bazy. Muszą być w tej samej transakcji co zapis:
    # inaczej równoległy pisarz mógłby dopisać wpis KPIR między policzeniem
    # skrótu a INSERT-em i pieczęć od pierwszej chwili nie zgadzałaby się
    # z treścią księgi, którą rzekomo pieczętuje.
    with transakcja(conn):
        if czy_rok_zamkniety(conn, rok):
            raise KpirError(f"Rok {rok} jest już zamknięty.", kod="kpir.rok_juz_zamkniety")
        waliduj_kompletnosc_roku(conn, rok)

        remanent_poczatkowy = wartosc_remanentu(conn, rok, "poczatkowy")
        remanent_koncowy = wartosc_remanentu(conn, rok, "koncowy")
        assert remanent_poczatkowy is not None and remanent_koncowy is not None  # kompletnosc już sprawdzona
        dochod = dochod_roczny(conn, rok)
        skrot = hash_tresci_roku(conn, rok)
        # Pieczęcią jest `sha256=...` (patrz `hash_tresci_roku`) — dochód i
        # remanenty dopisane obok WYŁĄCZNIE jako czytelny kontekst dla
        # człowieka, nie jako część skrótu.
        suma_kontrolna = (
            f"sha256={skrot};dochod={dochod};remanent_poczatkowy={remanent_poczatkowy};"
            f"remanent_koncowy={remanent_koncowy}"
        )

        conn.execute(
            """
            INSERT INTO zamkniecie_roku (
                rok, suma_kontrolna, dochod_roczny, remanent_poczatkowy, remanent_koncowy
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (rok, suma_kontrolna, str(dochod), str(remanent_poczatkowy), str(remanent_koncowy)),
        )
        dziennik.zapisz(
            conn,
            operacja="zamkniecie_roku",
            encja="zamkniecie_roku",
            dane_po={
                "rok": rok,
                "dochod_roczny": str(dochod),
                "suma_kontrolna": suma_kontrolna,
            },
        )
    return WynikZamknieciaRoku(
        rok=rok,
        dochod_roczny=dochod,
        suma_kontrolna=suma_kontrolna,
        remanent_poczatkowy=remanent_poczatkowy,
        remanent_koncowy=remanent_koncowy,
    )


def eksportuj_zamkniecie_roku(conn: sqlite3.Connection, sciezka: Path) -> Path:
    """Eksport deterministyczny `zamkniecie_roku` do CSV — ten sam
    wzorzec co `kpir/eksport.py` (ORDER BY, `lineterminator=\"\\n\"`, bez
    znacznika czasu generacji w treści poza samą kolumną `zamknieto_ts`,
    która jest DANĄ zdarzenia zamknięcia, nie czasem eksportu)."""
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        """
        SELECT rok, zamknieto_ts, suma_kontrolna, dochod_roczny,
               remanent_poczatkowy, remanent_koncowy
        FROM zamkniecie_roku ORDER BY rok
        """
    ).fetchall()

    sciezka.parent.mkdir(parents=True, exist_ok=True)
    with sciezka.open("w", encoding="utf-8", newline="") as f:
        writer = pisarz_csv(f, lineterminator="\n")
        writer.writerow(
            [
                "rok",
                "zamknieto_ts",
                "suma_kontrolna",
                "dochod_roczny",
                "remanent_poczatkowy",
                "remanent_koncowy",
            ]
        )
        for w in wiersze:
            writer.writerow(
                [
                    w["rok"],
                    w["zamknieto_ts"],
                    w["suma_kontrolna"],
                    w["dochod_roczny"],
                    w["remanent_poczatkowy"],
                    w["remanent_koncowy"],
                ]
            )
    return sciezka
