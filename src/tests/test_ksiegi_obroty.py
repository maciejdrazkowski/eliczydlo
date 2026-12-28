"""Księga główna i zestawienie obrotów i sald.

Te testy stoją na kotwicach ARYTMETYCZNYCH, a nie na oczekiwanych
liczbach wpisanych z ręki. Różnica jest istotna i warto ją wypowiedzieć:
test porównujący wynik z liczbą przepisaną z tej samej implementacji
przechodzi także wtedy, gdy implementacja liczy źle, o ile liczy źle
konsekwentnie. Księgowość podwójna daje coś lepszego — własną kontrolę,
której nie da się spełnić przypadkiem:

1. **suma obrotów Wn = suma obrotów Ma** na całym zestawieniu,
2. **suma sald Wn = suma sald Ma**,
3. **saldo narastające ostatniego wiersza księgi konta = saldo tego
   konta w zestawieniu** — dwa niezależne odczyty tej samej liczby,
   liczone innymi zapytaniami,
4. **storno czerwone ZDEJMUJE obroty** — dekret w pełni stornowany
   zostawia po sobie obroty zerowe, nie podwójne.

Czwarta jest tą, dla której decyzja w ogóle została podjęta, i tą,
którą najłatwiej zepsuć „poprawką" (`ABS(kwota)`, „bo obroty nie bywają
ujemne") — dlatego ma własny test z jawnym uzasadnieniem w nazwie.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.ksiegi import osoba
from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.ksiegi import eksport as ksiegi_eksport
from eliczydlo.ksiegi import ksiega_glowna, model, obroty_salda
from eliczydlo.ksiegi.dziennik import PozycjaDekretu
from eliczydlo.bledy import KsiegiError
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot

_START = date(2027, 1, 1)
_KONIEC = date(2027, 12, 31)


# --- przygotowanie ----------------------------------------------------


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "ksiegi.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def okres(conn: sqlite3.Connection) -> model.OkresObrotowy:
    kontekst = kontekst_testowy("przygotowanie")
    okres_id = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2027", data_od=_START, data_do=_KONIEC
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=_START)
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=_START)
    return model.okres_po_id(conn, okres_id)


def _ksieguj(
    conn: sqlite3.Connection,
    dzien: date,
    opis: str,
    pozycje: list[PozycjaDekretu],
) -> int:
    return uslugi_ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst_testowy(opis),
        data_operacji=dzien,
        data_zaksiegowania=dzien,
        opis=opis,
        pozycje=pozycje,
    )


def _miesiac_obrotu(conn: sqlite3.Connection) -> None:
    """Sprzedaż, zakup i zapłata — trzy dekrety, siedem kont, żadnego
    storna. Liczby dobrane tak, żeby konto 200 domknęło się do zera:
    saldo zerowe przy niezerowych obrotach jest przypadkiem, na którym
    najłatwiej pomylić „konto bez salda" z „kontem bez ruchu"."""
    _ksieguj(
        conn,
        date(2027, 3, 1),
        "FV 1/2027 sprzedaż",
        [
            PozycjaDekretu("200", "Wn", Decimal("1230.00")),
            PozycjaDekretu("700", "Ma", Decimal("1000.00")),
            PozycjaDekretu("221", "Ma", Decimal("230.00")),
        ],
    )
    _ksieguj(
        conn,
        date(2027, 3, 5),
        "FZ 7/2027 usługa obca",
        [
            PozycjaDekretu("402", "Wn", Decimal("500.00")),
            PozycjaDekretu("222", "Wn", Decimal("115.00")),
            PozycjaDekretu("210", "Ma", Decimal("615.00")),
        ],
    )
    _ksieguj(
        conn,
        date(2027, 3, 20),
        "wpłata odbiorcy",
        [
            PozycjaDekretu("130", "Wn", Decimal("1230.00")),
            PozycjaDekretu("200", "Ma", Decimal("1230.00")),
        ],
    )


# --- kotwica 1 i 2: sumy kolumn się domykają --------------------------


def test_sumy_obrotow_i_sald_domykaja_sie(
    conn: sqlite3.Connection, okres: model.OkresObrotowy
):
    """Kotwica arytmetyczna, nie liczba przepisana z implementacji.

    Każdy zatwierdzony dekret ma sumę Wn równą sumie Ma, więc obie
    równości MUSZĄ zachodzić po dowolnym zestawie poprawnych księgowań.
    Test, który zamiast tego porównywałby obroty z „3075,00", milczałby
    przy błędzie, który przesuwa kwotę z jednego konta na drugie."""
    _miesiac_obrotu(conn)
    zestawienie = obroty_salda.zestawienie(conn, okres=okres)

    assert zestawienie.suma_obrotow_wn == zestawienie.suma_obrotow_ma
    assert zestawienie.suma_sald_wn == zestawienie.suma_sald_ma
    assert zestawienie.suma_bo_wn == zestawienie.suma_bo_ma
    assert zestawienie.zgadza_sie
    zestawienie.sprawdz()

    # Obroty są niezerowe — inaczej równość zachodziłaby trywialnie i
    # test przechodziłby także na pustej księdze.
    assert zestawienie.suma_obrotow_wn > Decimal("0")


def test_konto_o_zerowym_saldzie_zostaje_w_zestawieniu(
    conn: sqlite3.Connection, okres: model.OkresObrotowy
):
    """Konto 200 ma obroty po obu stronach i saldo zero. Wypada z
    zestawienia tylko konto, na którym NIC się nie działo — pominięcie
    konta rozliczonego do zera ukryłoby fakt, że rozrachunek się
    domknął."""
    _miesiac_obrotu(conn)
    zestawienie = obroty_salda.zestawienie(conn, okres=okres)
    numery = [w.konto_numer for w in zestawienie.wiersze]

    assert "200" in numery
    wiersz = next(w for w in zestawienie.wiersze if w.konto_numer == "200")
    assert wiersz.saldo == Decimal("0")
    assert wiersz.obroty_wn == Decimal("1230.00")
    assert wiersz.obroty_ma == Decimal("1230.00")

    # Konto z założeń bez ani jednego zapisu nie zajmuje wiersza.
    assert "800" not in numery


# --- kotwica 3: dwa niezależne odczyty tej samej liczby ----------------


def test_saldo_z_ksiegi_konta_rowna_sie_saldu_z_zestawienia(
    conn: sqlite3.Connection, okres: model.OkresObrotowy
):
    """Dla KAŻDEGO konta w zestawieniu, nie dla jednego wybranego.

    Zestawienie liczy salda jednym zapytaniem grupującym, księga konta —
    innym, wiersz po wierszu, narastająco. Zgodność tych dwóch dróg jest
    tym, czego nie da się osiągnąć przypadkiem, a co runie przy pierwszym
    rozejściu porządku sortowania albo warunku na status dekretu."""
    _miesiac_obrotu(conn)
    zestawienie = obroty_salda.zestawienie(conn, okres=okres)
    assert zestawienie.wiersze

    for wiersz in zestawienie.wiersze:
        ksiega = ksiega_glowna.ksiega_konta(
            conn, konto_numer=wiersz.konto_numer, okres=okres
        )
        assert ksiega.saldo_koncowe == wiersz.saldo, wiersz.konto_numer
        assert ksiega.obroty_wn == wiersz.obroty_wn, wiersz.konto_numer
        assert ksiega.obroty_ma == wiersz.obroty_ma, wiersz.konto_numer


def test_saldo_narastajace_jest_ciagiem_a_nie_zbiorem(
    conn: sqlite3.Connection, okres: model.OkresObrotowy
):
    """Każdy wiersz księgi ma saldo poprzedniego wiersza powiększone o
    owną kwotą ze znakiem strony. To sprawdza ciągłość salda, a nie porządek: oczekiwane
    wylicza się z tych samych wierszy, więc przechodzi dla każdej kolejności. Porządek pilnuje
    `test_zapisy_wchodza_w_ksiege_chronologicznie_a_nie_wedlug_numeru`."""
    _miesiac_obrotu(conn)
    ksiega = ksiega_glowna.ksiega_konta(conn, konto_numer="200", okres=okres)

    poprzednie = ksiega.saldo_poczatkowe
    for wiersz in ksiega.wiersze:
        oczekiwane = poprzednie + (
            wiersz.kwota if wiersz.strona == "Wn" else -wiersz.kwota
        )
        assert wiersz.saldo_narastajaco == oczekiwane
        poprzednie = wiersz.saldo_narastajaco
    assert ksiega.saldo_koncowe == poprzednie


def test_zapisy_wchodza_w_ksiege_chronologicznie_a_nie_wedlug_numeru(
    conn: sqlite3.Connection, okres: model.OkresObrotowy
):
    """Zapisy na koncie idą w kolejności chronologicznej (UoR art. 15 ust. 2), nie w kolejności numerów
    dekretów. Dekret z kwietnia zaksięgowany pierwszy ma zapisany numer 1, ale w dzienniku stoi po dwóch
    marcowych, więc jego numer w księdze to 3 (`nr_w_dzienniku_join`: data zaksięgowania, potem numer). Ręcznie:
    200 Wn 200,00 (5 marca, nr 1), 200 Ma 150,00 (20 marca, nr 2), 200 Wn 500,00 (10 kwietnia, nr 3).
    Salda narastające 200,00, 50,00 i 550,00. Wg zapisanych numerów byłoby 500,00, 700,00, 550,00."""
    _ksieguj(
        conn,
        date(2027, 4, 10),
        "FV 2/2027 po terminie",
        [
            PozycjaDekretu("200", "Wn", Decimal("500.00")),
            PozycjaDekretu("700", "Ma", Decimal("500.00")),
        ],
    )
    _ksieguj(
        conn,
        date(2027, 3, 5),
        "FZ 1/2027",
        [
            PozycjaDekretu("200", "Wn", Decimal("200.00")),
            PozycjaDekretu("210", "Ma", Decimal("200.00")),
        ],
    )
    _ksieguj(
        conn,
        date(2027, 3, 20),
        "wpłata odbiorcy",
        [
            PozycjaDekretu("130", "Wn", Decimal("150.00")),
            PozycjaDekretu("200", "Ma", Decimal("150.00")),
        ],
    )
    ksiega = ksiega_glowna.ksiega_konta(conn, konto_numer="200", okres=okres)

    assert [
        (w.data_operacji, w.numer_dekretu, w.strona, w.saldo_narastajaco) for w in ksiega.wiersze
    ] == [
        (date(2027, 3, 5), 1, "Wn", Decimal("200.00")),
        (date(2027, 3, 20), 2, "Ma", Decimal("50.00")),
        (date(2027, 4, 10), 3, "Wn", Decimal("550.00")),
    ]
    assert ksiega.saldo_koncowe == Decimal("550.00")


# --- kotwica 4: storno czerwone ZDEJMUJE obroty -----------------------


def test_storno_czerwone_obniza_obroty_a_nie_podbija(
    conn: sqlite3.Connection, okres: model.OkresObrotowy
):
    """MUTACJA-DOWOD: celem jest `model.STATUSY_W_KSIEGACH` —
    zdjęcie z niej `"stornowany"` (czyli pominięcie w odczytach dekretu,
    do którego powstało storno) czerwieni WYŁĄCZNIE ten test: obroty
    konta 200 wychodzą wtedy −1230,00 zamiast zera, a sumy kolumn nadal
    się domykają, więc żadna z pozostałych kontrol tego nie widzi.
    Zmierzone — 1 czerwony, 31 zielonych.

    Po pełnym stornie obroty konta 200 mają wynosić ZERO. Storno czarne
    (zapis odwrotny po stronie przeciwnej) dałoby w tym miejscu 1230,00
    po każdej stronie — sumy kolumn nadal by się zgadzały, więc kontrole
    1 i 2 przepuściłyby wynik, a zestawienie pokazywałoby obroty,
    których nigdy nie było. Ten test jest jedynym, który tę różnicę
    widzi."""
    dekret_id = _ksieguj(
        conn,
        date(2027, 3, 1),
        "FV 1/2027 sprzedaż",
        [
            PozycjaDekretu("200", "Wn", Decimal("1230.00")),
            PozycjaDekretu("700", "Ma", Decimal("1000.00")),
            PozycjaDekretu("221", "Ma", Decimal("230.00")),
        ],
    )
    przed = obroty_salda.zestawienie(conn, okres=okres)
    wiersz_przed = next(w for w in przed.wiersze if w.konto_numer == "200")
    assert wiersz_przed.obroty_wn == Decimal("1230.00")

    uslugi_ksiegi.stornuj_dekret(
        conn,
        kontekst=kontekst_testowy("storno FV 1/2027"),
        dekret_id=dekret_id,
        data_zaksiegowania=date(2027, 4, 1),
        opis="storno FV 1/2027",
    )

    po = obroty_salda.zestawienie(conn, okres=okres)
    wiersz_po = next(w for w in po.wiersze if w.konto_numer == "200")
    assert wiersz_po.obroty_wn == Decimal("0.00")
    assert wiersz_po.obroty_ma == Decimal("0.00")
    assert wiersz_po.saldo == Decimal("0")
    po.sprawdz()

    # Zapisy dekretu stornowanego ZOSTAJĄ w księdze — obroty spadają
    # przez kwoty ujemne obok nich, a nie przez wymazanie historii.
    ksiega = ksiega_glowna.ksiega_konta(conn, konto_numer="200", okres=okres)
    assert len(ksiega.wiersze) == 2
    assert [w.storno for w in ksiega.wiersze] == [False, True]
    assert ksiega.wiersze[1].kwota == Decimal("-1230.00")
    assert ksiega.saldo_koncowe == Decimal("0")


def test_dekret_roboczy_nie_wchodzi_do_ksiag(
    conn: sqlite3.Connection, okres: model.OkresObrotowy
):
    """Dekret roboczy wolno mieć NIEZBILANSOWANY — doliczenie go
    rozbiłoby równość obrotów bez żadnego błędu w księgach."""
    _miesiac_obrotu(conn)
    uslugi_ksiegi.zapisz_dekret_roboczy(
        conn,
        kontekst=kontekst_testowy("szkic"),
        data_operacji=date(2027, 5, 1),
        data_zaksiegowania=date(2027, 5, 1),
        opis="szkic, celowo niezbilansowany",
        pozycje=[PozycjaDekretu("402", "Wn", Decimal("999.00"))],
    )

    zestawienie = obroty_salda.zestawienie(conn, okres=okres)
    zestawienie.sprawdz()
    wiersz = next(w for w in zestawienie.wiersze if w.konto_numer == "402")
    assert wiersz.obroty_wn == Decimal("500.00")

    ksiega = ksiega_glowna.ksiega_konta(conn, konto_numer="402", okres=okres)
    assert [w.kwota for w in ksiega.wiersze] == [Decimal("500.00")]


# --- granice okresu ---------------------------------------------------


def test_bilans_otwarcia_przenosi_saldo_z_poprzedniego_okresu(
    conn: sqlite3.Connection,
):
    """Bilans otwarcia jest SALDEM sprzed okresu, nie obrotami sprzed
    okresu. Konto 200, na którym w 2026 był obrót po obu stronach i
    zero salda, wchodzi w 2027 z zerem."""
    kontekst = kontekst_testowy("dwa okresy")
    poprzedni_id = uslugi_ksiegi.otworz_okres_obrotowy(
        conn,
        kontekst=kontekst,
        nazwa="2026",
        data_od=date(2026, 1, 1),
        data_do=date(2026, 12, 31),
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=date(2026, 1, 1))
    biezacy_id = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2027", data_od=_START, data_do=_KONIEC
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=_START)
    uslugi_ksiegi.zasiej_plan_kont(
        conn, kontekst=kontekst, obowiazuje_od=date(2026, 1, 1)
    )

    _ksieguj(
        conn,
        date(2026, 11, 10),
        "FV 9/2026",
        [
            PozycjaDekretu("200", "Wn", Decimal("2460.00")),
            PozycjaDekretu("700", "Ma", Decimal("2000.00")),
            PozycjaDekretu("221", "Ma", Decimal("460.00")),
        ],
    )
    _ksieguj(
        conn,
        date(2026, 12, 20),
        "wpłata odbiorcy",
        [
            PozycjaDekretu("130", "Wn", Decimal("2460.00")),
            PozycjaDekretu("200", "Ma", Decimal("2460.00")),
        ],
    )

    poprzedni = obroty_salda.zestawienie(
        conn, okres=model.okres_po_id(conn, poprzedni_id)
    )
    poprzedni.sprawdz()

    biezacy = obroty_salda.zestawienie(
        conn, okres=model.okres_po_id(conn, biezacy_id)
    )
    biezacy.sprawdz()
    bo = {w.konto_numer: (w.bo_wn, w.bo_ma) for w in biezacy.wiersze}

    assert bo["200"] == (Decimal("0.00"), Decimal("0.00"))
    assert bo["130"] == (Decimal("2460.00"), Decimal("0.00"))
    assert bo["700"] == (Decimal("0.00"), Decimal("2000.00"))
    # Obroty BIEŻĄCEGO okresu są zerowe — nic w nim jeszcze nie
    # zaksięgowano — a bilanse otwarcia i tak się domykają.
    assert biezacy.suma_obrotow_wn == Decimal("0")
    assert biezacy.suma_bo_wn == biezacy.suma_bo_ma == Decimal("2460.00")


def test_ostrzezenie_gdy_poprzedni_okres_nie_jest_zamkniety(
    conn: sqlite3.Connection,
):
    """Przychód 2 000 z 2026 jest w bilansie otwarcia 2027 na koncie 700, a rok 2026 jeszcze
    nie jest zamknięty, więc wynik nie został przeniesiony. Zestawienie 2027 ma to powiedzieć
    wprost, bez zmiany liczb. Po zamknięciu 2026 ostrzeżenia nie ma. Status zmienia się
    bezpośrednio w bazie, bo samo zamknięcie okresu nie jest tu przedmiotem testu."""
    kontekst = kontekst_testowy("dwa okresy")
    poprzedni_id = uslugi_ksiegi.otworz_okres_obrotowy(
        conn,
        kontekst=kontekst,
        nazwa="2026",
        data_od=date(2026, 1, 1),
        data_do=date(2026, 12, 31),
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=date(2026, 1, 1))
    biezacy_id = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2027", data_od=_START, data_do=_KONIEC
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=_START)
    uslugi_ksiegi.zasiej_plan_kont(
        conn, kontekst=kontekst, obowiazuje_od=date(2026, 1, 1)
    )
    _ksieguj(
        conn,
        date(2026, 11, 10),
        "FV 9/2026",
        [
            PozycjaDekretu("200", "Wn", Decimal("2460.00")),
            PozycjaDekretu("700", "Ma", Decimal("2000.00")),
            PozycjaDekretu("221", "Ma", Decimal("460.00")),
        ],
    )

    biezacy = obroty_salda.zestawienie(conn, okres=model.okres_po_id(conn, biezacy_id))
    biezacy.sprawdz()
    assert biezacy.ostrzezenie is not None
    assert "„2026”" in biezacy.ostrzezenie
    bo = {w.konto_numer: (w.bo_wn, w.bo_ma) for w in biezacy.wiersze}
    assert bo["700"] == (Decimal("0.00"), Decimal("2000.00"))

    conn.execute("UPDATE okres_obrotowy SET status = 'zamkniety' WHERE id = ?", (poprzedni_id,))
    conn.commit()
    zamkniety = obroty_salda.zestawienie(conn, okres=model.okres_po_id(conn, biezacy_id))
    assert zamkniety.ostrzezenie is None


def test_na_dzien_przycina_obroty_okresu(
    conn: sqlite3.Connection, okres: model.OkresObrotowy
):
    _miesiac_obrotu(conn)
    do_polowy = obroty_salda.zestawienie(conn, okres=okres, na_dzien=date(2027, 3, 10))
    do_polowy.sprawdz()

    wiersz = next(w for w in do_polowy.wiersze if w.konto_numer == "200")
    assert wiersz.obroty_wn == Decimal("1230.00")
    assert wiersz.obroty_ma == Decimal("0.00")
    assert wiersz.saldo == Decimal("1230.00")

    ksiega = ksiega_glowna.ksiega_konta(
        conn, konto_numer="200", okres=okres, na_dzien=date(2027, 3, 10)
    )
    assert ksiega.saldo_koncowe == wiersz.saldo


@pytest.mark.parametrize("dzien", [date(2026, 12, 31), date(2028, 1, 1)])
def test_dzien_spoza_okresu_jest_odmawiany_a_nie_przycinany(
    conn: sqlite3.Connection, okres: model.OkresObrotowy, dzien: date
):
    """Ciche przycięcie dałoby odpowiedź na pytanie, którego nikt nie
    zadał, i to bez śladu w wyniku."""
    with pytest.raises(ValueError, match="poza okresem"):
        obroty_salda.zestawienie(conn, okres=okres, na_dzien=dzien)
    with pytest.raises(ValueError, match="poza okresem"):
        ksiega_glowna.ksiega_konta(
            conn, konto_numer="200", okres=okres, na_dzien=dzien
        )


def test_nieznany_okres_odmawia(conn: sqlite3.Connection):
    with pytest.raises(KsiegiError) as exc:
        uslugi_ksiegi.obroty_i_salda(conn, okres_id=999)
    assert exc.value.kod == "ksiegi.okres_nieistnieje"


def test_ksiega_nieznanego_konta_odmawia(
    conn: sqlite3.Connection, okres: model.OkresObrotowy
):
    from eliczydlo.bledy import KsiegiError

    with pytest.raises(KsiegiError) as exc:
        ksiega_glowna.ksiega_konta(conn, konto_numer="999", okres=okres)
    assert exc.value.kod == "ksiegi.konto_nieznane"


# --- analityka --------------------------------------------------------


def _z_analityka(conn: sqlite3.Connection) -> None:
    kontekst = kontekst_testowy("analityka")
    for nip in ("1122003017", "1132568365"):
        uslugi_ksiegi.dodaj_konto(
            conn,
            kontekst=kontekst,
            numer=f"200.{nip}",
            nazwa=f"Odbiorca {nip}",
            rodzaj="bilansowe",
            typ_salda="dwustronne",
            obowiazuje_od=_START,
        )
    _ksieguj(
        conn,
        date(2027, 2, 1),
        "FV 1/2027",
        [
            PozycjaDekretu("200.1122003017", "Wn", Decimal("615.00")),
            PozycjaDekretu("700", "Ma", Decimal("500.00")),
            PozycjaDekretu("221", "Ma", Decimal("115.00")),
        ],
    )
    _ksieguj(
        conn,
        date(2027, 2, 2),
        "FV 2/2027",
        [
            PozycjaDekretu("200.1132568365", "Wn", Decimal("246.00")),
            PozycjaDekretu("700", "Ma", Decimal("200.00")),
            PozycjaDekretu("221", "Ma", Decimal("46.00")),
        ],
    )


def test_zwiniecie_analityki_nie_zmienia_zadnej_z_sum(
    conn: sqlite3.Connection, okres: model.OkresObrotowy
):
    """Zwinięcie analityki przenosi kwoty między wierszami, nigdy poza
    zestawienie. Gdyby zmieniło którąkolwiek sumę, znaczyłoby, że część
    analityki nie doliczyła się do żadnego konta — czyli dokładnie to,
    czemu ma zapobiec wyzwalacz `trg_konto_analityka_ma_nadrzedne`."""
    _z_analityka(conn)
    rozwinnite = obroty_salda.zestawienie(conn, okres=okres)
    zwiniete = obroty_salda.zestawienie(conn, okres=okres, syntetycznie=True)

    rozwinnite.sprawdz()
    zwiniete.sprawdz()
    for pole in (
        "suma_bo_wn",
        "suma_bo_ma",
        "suma_obrotow_wn",
        "suma_obrotow_ma",
        "suma_sald_wn",
        "suma_sald_ma",
    ):
        assert getattr(rozwinnite, pole) == getattr(zwiniete, pole), pole

    numery_rozwinnite = [w.konto_numer for w in rozwinnite.wiersze]
    assert "200.1122003017" in numery_rozwinnite
    assert "200" not in numery_rozwinnite

    wiersz = next(w for w in zwiniete.wiersze if w.konto_numer == "200")
    assert wiersz.obroty_wn == Decimal("861.00")
    assert wiersz.konto_nazwa == "Rozrachunki z odbiorcami"


def test_obroty_okresu_sprawozdawczego_licza_miesiac_na_dzien(
    conn: sqlite3.Connection, okres: model.OkresObrotowy
):
    """Narastające obroty idą od początku roku, a obroty okresu sprawozdawczego od 1. dnia miesiąca
    `na_dzien` do tego dnia. Ręcznie dla konta 200: luty 1000, marzec 500 (1.03) i 100 (20.03).
    Na 10.03: narastająco 1000 + 500 = 1500, okres 500 (wpis z 20.03 jeszcze nie wchodzi).
    Na 31.03: narastająco 1600, okres 600."""
    _ksieguj(
        conn,
        date(2027, 2, 1),
        "FV luty 2027",
        [
            PozycjaDekretu("200", "Wn", Decimal("1000.00")),
            PozycjaDekretu("700", "Ma", Decimal("1000.00")),
        ],
    )
    _ksieguj(
        conn,
        date(2027, 3, 1),
        "FV marzec 2027",
        [
            PozycjaDekretu("200", "Wn", Decimal("500.00")),
            PozycjaDekretu("700", "Ma", Decimal("500.00")),
        ],
    )
    _ksieguj(
        conn,
        date(2027, 3, 20),
        "FV marzec 2027 (druga)",
        [
            PozycjaDekretu("200", "Wn", Decimal("100.00")),
            PozycjaDekretu("700", "Ma", Decimal("100.00")),
        ],
    )

    na_10 = obroty_salda.zestawienie(conn, okres=okres, na_dzien=date(2027, 3, 10))
    na_10.sprawdz()
    wiersz = next(w for w in na_10.wiersze if w.konto_numer == "200")
    assert (wiersz.obroty_wn, wiersz.obroty_wn_okres) == (Decimal("1500.00"), Decimal("500.00"))
    assert na_10.suma_obrotow_okres_wn == na_10.suma_obrotow_okres_ma == Decimal("500.00")

    # Bez `na_dzien` zestawienie idzie do końca okresu (grudzień), a test mierzy marzec.
    na_31 = obroty_salda.zestawienie(conn, okres=okres, na_dzien=date(2027, 3, 31))
    na_31.sprawdz()
    wiersz = next(w for w in na_31.wiersze if w.konto_numer == "200")
    assert (wiersz.obroty_wn, wiersz.obroty_wn_okres) == (Decimal("1600.00"), Decimal("600.00"))
    assert na_31.suma_obrotow_okres_wn == na_31.suma_obrotow_okres_ma == Decimal("600.00")


def test_zwiniecie_nie_kompensuje_salda_wn_z_salda_ma(
    conn: sqlite3.Connection, okres: model.OkresObrotowy
):
    """Konto 200.1122003017 ma saldo Wn 1000, a 200.1132568365 saldo Ma 300 (nadpłata).
    Zwinięte konto 200 niesie oba salda obok siebie: Wn 1000 i Ma 300. Netto 700 Wn
    by zgubiło zobowiązanie i nie zgadzałoby się z sumami analityki."""
    kontekst = kontekst_testowy("analityka-przeciwna")
    for nip in ("1122003017", "1132568365"):
        uslugi_ksiegi.dodaj_konto(
            conn,
            kontekst=kontekst,
            numer=f"200.{nip}",
            nazwa=f"Odbiorca {nip}",
            rodzaj="bilansowe",
            typ_salda="dwustronne",
            obowiazuje_od=_START,
        )
    _ksieguj(
        conn,
        date(2027, 2, 1),
        "FV 1/2027",
        [
            PozycjaDekretu("200.1122003017", "Wn", Decimal("1000.00")),
            PozycjaDekretu("700", "Ma", Decimal("1000.00")),
        ],
    )
    _ksieguj(
        conn,
        date(2027, 2, 2),
        "Nadplata 2/2027",
        [
            PozycjaDekretu("221", "Wn", Decimal("300.00")),
            PozycjaDekretu("200.1132568365", "Ma", Decimal("300.00")),
        ],
    )
    rozwinnite = obroty_salda.zestawienie(conn, okres=okres)
    zwiniete = obroty_salda.zestawienie(conn, okres=okres, syntetycznie=True)

    rozwinnite.sprawdz()
    zwiniete.sprawdz()
    assert zwiniete.suma_sald_wn == rozwinnite.suma_sald_wn == Decimal("1300.00")
    assert zwiniete.suma_sald_ma == rozwinnite.suma_sald_ma == Decimal("1300.00")

    wiersz = next(w for w in zwiniete.wiersze if w.konto_numer == "200")
    assert (wiersz.saldo_wn, wiersz.saldo_ma) == (Decimal("1000.00"), Decimal("300.00"))
    assert (wiersz.obroty_wn, wiersz.obroty_ma) == (Decimal("1000.00"), Decimal("300.00"))


def test_ksiega_konta_z_analityka_sumuje_caly_pion(
    conn: sqlite3.Connection, okres: model.OkresObrotowy
):
    _z_analityka(conn)
    bez = ksiega_glowna.ksiega_konta(conn, konto_numer="200", okres=okres)
    assert bez.wiersze == ()
    assert bez.saldo_koncowe == Decimal("0")

    z_pionem = ksiega_glowna.ksiega_konta(
        conn, konto_numer="200", okres=okres, z_analityka=True
    )
    assert [w.konto_numer for w in z_pionem.wiersze] == [
        "200.1122003017",
        "200.1132568365",
    ]
    assert z_pionem.saldo_koncowe == Decimal("861.00")

    zwiniete = obroty_salda.zestawienie(conn, okres=okres, syntetycznie=True)
    wiersz = next(w for w in zwiniete.wiersze if w.konto_numer == "200")
    assert z_pionem.saldo_koncowe == wiersz.saldo


# --- kontrola odmawia, gdy księga naprawdę się nie domyka -------------


def test_zestawienie_odmawia_gdy_kwota_ominela_zatwierdzenie(
    conn: sqlite3.Connection, okres: model.OkresObrotowy
):
    """Zdjęty wyzwalacz bilansu udaje drogę, którą kontrola ma łapać:
    kwotę wpisaną do bazy z pominięciem zatwierdzenia dekretu. Bez tego
    testu `sprawdz` byłoby metodą, o której wiadomo tylko tyle, że nie
    rzuca na poprawnych danych."""
    _miesiac_obrotu(conn)
    conn.execute("DROP TRIGGER trg_dekret_bilans_przy_zatwierdzeniu")
    dekret_id = uslugi_ksiegi.zapisz_dekret_roboczy(
        conn,
        kontekst=kontekst_testowy("z pominięciem bramki"),
        data_operacji=date(2027, 6, 1),
        data_zaksiegowania=date(2027, 6, 1),
        opis="jedna strona bez drugiej",
        pozycje=[PozycjaDekretu("402", "Wn", Decimal("100.00"))],
    )
    conn.execute(
        "UPDATE dekret SET status = 'zatwierdzony', zatwierdzono_ts = '2027-06-01T00:00:00.000Z'"
        " WHERE id = ?",
        (dekret_id,),
    )
    conn.commit()

    zestawienie = obroty_salda.zestawienie(conn, okres=okres)
    assert not zestawienie.zgadza_sie
    with pytest.raises(KsiegiError) as wyjatek:
        zestawienie.sprawdz()
    assert wyjatek.value.kod == "ksiegi.zestawienie_niezgodne"
    komunikat = str(wyjatek.value)
    assert "obroty okresu" in komunikat
    assert "salda" in komunikat


# --- eksport CSV ------------------------------------------------------

_NAGLOWEK_ZESTAWIENIA = ksiegi_eksport.NaglowekKsiegi(
    nazwa_jednostki="Testowa spółka z o.o.",
    nazwa_ksiegi="Zestawienie obrotów i sald",
    okres_od=date(2027, 1, 1),
    okres_do=date(2027, 12, 31),
    nazwa_programu="eLiczydło 0.0.0-test",
)


def test_eksport_zestawienia_jest_deterministyczny_i_konczy_wierszem_sum(
    conn: sqlite3.Connection, okres: model.OkresObrotowy, tmp_path: Path
):
    _miesiac_obrotu(conn)
    zestawienie = obroty_salda.zestawienie(conn, okres=okres)

    pierwszy = ksiegi_eksport.eksportuj_zestawienie(
        zestawienie,
        tmp_path / "a" / ksiegi_eksport.nazwa_pliku_zestawienia(zestawienie),
        _NAGLOWEK_ZESTAWIENIA,
    )
    drugi = ksiegi_eksport.eksportuj_zestawienie(
        zestawienie,
        tmp_path / "b" / ksiegi_eksport.nazwa_pliku_zestawienia(zestawienie),
        _NAGLOWEK_ZESTAWIENIA,
    )
    bajty = pierwszy.read_bytes()
    assert bajty == drugi.read_bytes()
    assert b"\r\n" not in bajty
    assert pierwszy.name == "obroty-salda-2027-01-01_2027-12-31.csv"

    linie = bajty.decode("utf-8").splitlines()
    # Cztery wiersze nagłówka pliku, potem tabela: jednostka, księga, okres, program.
    assert linie[:4] == [
        "jednostka,Testowa spółka z o.o.",
        "ksiega,Zestawienie obrotów i sald",
        "okres,2027-01-01,2027-12-31",
        "program,eLiczydło 0.0.0-test",
    ]
    assert linie[4].startswith("konto,nazwa,bo_wn")
    ostatnia = linie[-1].split(",")
    assert ostatnia[0] == ksiegi_eksport.WIERSZ_SUM
    # Wiersz sum niesie obie kontrole: obroty Wn = obroty Ma, salda Wn =
    # salda Ma. Sprawdzane na TREŚCI PLIKU, bo to plik ogląda człowiek.
    assert ostatnia[4] == ostatnia[5]
    assert ostatnia[6] == ostatnia[7]
    assert ostatnia[4] == "3075.00"


def test_eksport_ksiegi_zaczyna_od_bilansu_otwarcia(
    conn: sqlite3.Connection, tmp_path: Path
):
    kontekst = kontekst_testowy("dwa okresy")
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn,
        kontekst=kontekst,
        nazwa="2026",
        data_od=date(2026, 1, 1),
        data_do=date(2026, 12, 31),
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=date(2026, 1, 1))
    biezacy_id = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2027", data_od=_START, data_do=_KONIEC
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=_START)
    uslugi_ksiegi.zasiej_plan_kont(
        conn, kontekst=kontekst, obowiazuje_od=date(2026, 1, 1)
    )
    _ksieguj(
        conn,
        date(2026, 12, 1),
        "wpłata 2026",
        [
            PozycjaDekretu("130", "Wn", Decimal("1000.00")),
            PozycjaDekretu("245", "Ma", Decimal("1000.00")),
        ],
    )
    _ksieguj(
        conn,
        date(2027, 2, 1),
        "opłata bankowa",
        [
            PozycjaDekretu("402", "Wn", Decimal("30.00")),
            PozycjaDekretu("130", "Ma", Decimal("30.00")),
        ],
    )

    ksiega = ksiega_glowna.ksiega_konta(
        conn, konto_numer="130", okres=model.okres_po_id(conn, biezacy_id)
    )
    naglowek = ksiegi_eksport.NaglowekKsiegi(
        nazwa_jednostki="Testowa spółka z o.o.",
        nazwa_ksiegi="Księga główna, konto 130",
        okres_od=_START,
        okres_do=_KONIEC,
        nazwa_programu="eLiczydło 0.0.0-test",
    )
    plik = ksiegi_eksport.eksportuj_ksiege_konta(
        ksiega, tmp_path / ksiegi_eksport.nazwa_pliku_ksiegi(ksiega), naglowek
    )
    linie = plik.read_text(encoding="utf-8").splitlines()

    assert plik.name == "ksiega-glowna-130-2027-01-01_2027-12-31.csv"
    # Nagłówek pliku zajmuje cztery wiersze, więc kolumny zaczynają się od piątego.
    assert linie[0] == "jednostka,Testowa spółka z o.o."
    # Przecinek w nazwie księgi musi być w cudzysłowie, inaczej czytnik CSV zmieniłby kolumny.
    assert linie[1] == 'ksiega,"Księga główna, konto 130"'
    assert linie[2] == "okres,2027-01-01,2027-12-31"
    assert linie[3] == "program,eLiczydło 0.0.0-test"
    assert linie[4].startswith("data_operacji,")
    assert linie[5].split(",")[6] == "1000.00"
    assert "bilans otwarcia" in linie[5]
    assert linie[6].split(",")[6] == "970.00"
    assert ksiega.saldo_koncowe == Decimal("970.00")


# --- droga z wiersza poleceń ------------------------------------------


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "sp_zoo"\n'
        "[podatnik]\n"
        'imie = "Jan"\nnazwisko = "Kowalski"\n'
        'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n',
        encoding="utf-8",
    )
    return tmp_path


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


def _przygotuj_cli(repo: Path) -> None:
    _uruchom(
        repo, "ksiegi", "okres", "otworz", "--nazwa", "2027",
        "--od", "2027-01-01", "--do", "2027-12-31",
    )
    _uruchom(repo, "ksiegi", "osoba", "ustal", "--nazwa", "Anna Testowa", "--od", "2027-01-01")
    _uruchom(repo, "ksiegi", "konto", "zasiej", "--od", "2027-01-01")
    _uruchom(
        repo, "ksiegi", "dekret", "ksieguj",
        "--data-operacji", "2027-03-01",
        "--data-ksiegowania", "2027-03-01",
        "--opis", "FV 1/2027",
        "--pozycja", "200:Wn:1230,00",
        "--pozycja", "700:Ma:1000,00",
        "--pozycja", "221:Ma:230,00",
    )


def test_cli_obroty_wypisuje_kontrole_i_zapisuje_csv(repo: Path, capsys):
    _przygotuj_cli(repo)
    capsys.readouterr()

    assert _uruchom(repo, "ksiegi", "obroty", "--okres", "1", "--csv") == 0
    wyjscie = capsys.readouterr().out
    assert "Kontrola — obroty okresu" in wyjscie
    assert "zgadza się" in wyjscie
    assert "RAZEM" in wyjscie
    assert "Rozrachunki z odbiorcami" in wyjscie

    plik = repo / "dane" / "eksport" / "obroty-salda-2027-01-01_2027-12-31.csv"
    assert plik.is_file()
    linie = plik.read_text(encoding="utf-8").splitlines()
    # Nagłówek pliku: jednostka z podmiotu, księga, okres i program (UoR art. 13 ust. 4).
    assert linie[0].startswith("jednostka,") and linie[0] != "jednostka,"
    assert linie[1] == "ksiega,Zestawienie obrotów i sald"
    assert linie[2] == "okres,2027-01-01,2027-12-31"
    assert linie[3].startswith("program,eLiczydło ")
    assert linie[4].startswith("konto,nazwa,bo_wn")
    assert linie[-1].startswith("RAZEM")


def test_cli_obroty_na_dzien_i_syntetycznie(repo: Path, capsys):
    _przygotuj_cli(repo)
    capsys.readouterr()
    assert (
        _uruchom(
            repo, "ksiegi", "obroty", "--okres", "1",
            "--na-dzien", "2027-02-28", "--syntetycznie",
        )
        == 0
    )
    wyjscie = capsys.readouterr().out
    assert "2027-01-01 — 2027-02-28" in wyjscie
    assert "analityka doliczona" in wyjscie
    assert "W tym okresie nie ma ani jednego zapisu." in wyjscie


def test_cli_ksiega_glowna_pokazuje_saldo_narastajace(repo: Path, capsys):
    _przygotuj_cli(repo)
    _uruchom(
        repo, "ksiegi", "dekret", "ksieguj",
        "--data-operacji", "2027-03-20",
        "--data-ksiegowania", "2027-03-20",
        "--opis", "wpłata",
        "--pozycja", "130:Wn:1230,00",
        "--pozycja", "200:Ma:1230,00",
    )
    capsys.readouterr()

    assert (
        _uruchom(repo, "ksiegi", "ksiega", "--okres", "1", "--konto", "200", "--csv")
        == 0
    )
    wyjscie = capsys.readouterr().out
    assert "bilans otwarcia: 0,00" in wyjscie
    assert "saldo końcowe: 0,00" in wyjscie
    assert "obroty okresu: Wn 1230,00, Ma 1230,00" in wyjscie
    assert (
        repo / "dane" / "eksport" / "ksiega-glowna-200-2027-01-01_2027-12-31.csv"
    ).is_file()


def test_cli_obroty_konczy_kodem_1_gdy_ksiega_sie_nie_domyka(repo: Path, capsys):
    """Kod wyjścia, nie tylko komunikat — zestawienie, które się nie
    domyka, ma zatrzymać skrypt, który je woła."""
    _przygotuj_cli(repo)
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        conn.execute("DROP TRIGGER trg_dekret_bilans_przy_zatwierdzeniu")
        conn.execute(
            "INSERT INTO dekret (okres_id, numer, data_operacji, data_zaksiegowania,"
            " opis, status, zatwierdzono_ts, osoba_odpowiedzialna)"
            " VALUES (1, 900, '2027-06-01', '2027-06-01', 'z pominięciem bramki',"
            " 'roboczy', NULL, 'Anna Testowa')"
        )
        dekret_id = conn.execute("SELECT MAX(id) FROM dekret").fetchone()[0]
        conn.execute(
            "INSERT INTO zapis (dekret_id, lp, konto_numer, strona, kwota_grosze)"
            " VALUES (?, 1, '402', 'Wn', 10000)",
            (dekret_id,),
        )
        conn.execute(
            "UPDATE dekret SET status = 'zatwierdzony',"
            " zatwierdzono_ts = '2027-06-01T00:00:00.000Z' WHERE id = ?",
            (dekret_id,),
        )
        conn.commit()
    finally:
        conn.close()
    capsys.readouterr()

    assert _uruchom(repo, "ksiegi", "obroty", "--okres", "1") == 1
    wyjscie = capsys.readouterr().out
    assert "NIE domyka" in wyjscie
    assert "RÓŻNICA" in wyjscie


def test_csv_ksiegi_konta_z_analityka_ma_inna_nazwe_i_naglowek(
    conn: sqlite3.Connection, okres: model.OkresObrotowy, tmp_path: Path
):
    """Konto 200 ma zapisy tylko na analityce (615 + 246 = 861 Wn), więc wariant bez analityki
    nie ma zapisu, a z analityką ma saldo 861,00. Każdy wariant ma własną nazwę pliku i
    nagłówek, żeby jeden nie nadpisywał drugiego."""
    _z_analityka(conn)
    naglowek = ksiegi_eksport.NaglowekKsiegi(
        nazwa_jednostki="Testowa spółka z o.o.",
        nazwa_ksiegi="Księga główna, konto 200",
        okres_od=_START,
        okres_do=_KONIEC,
        nazwa_programu="eLiczydło 0.0.0-test",
    )
    bez = ksiega_glowna.ksiega_konta(conn, konto_numer="200", okres=okres)
    z_pionem = ksiega_glowna.ksiega_konta(conn, konto_numer="200", okres=okres, z_analityka=True)
    assert bez.wiersze == ()
    assert z_pionem.saldo_koncowe == Decimal("861.00")

    plik_bez = ksiegi_eksport.eksportuj_ksiege_konta(
        bez, tmp_path / ksiegi_eksport.nazwa_pliku_ksiegi(bez), naglowek
    )
    plik_z = ksiegi_eksport.eksportuj_ksiege_konta(
        z_pionem, tmp_path / ksiegi_eksport.nazwa_pliku_ksiegi(z_pionem), naglowek
    )

    assert plik_bez.name == "ksiega-glowna-200-2027-01-01_2027-12-31.csv"
    assert plik_z.name == "ksiega-glowna-200-z-analityka-2027-01-01_2027-12-31.csv"
    linie_bez = plik_bez.read_text(encoding="utf-8").splitlines()
    linie_z = plik_z.read_text(encoding="utf-8").splitlines()
    assert linie_bez[1] == 'ksiega,"Księga główna, konto 200"'
    assert linie_z[1] == 'ksiega,"Księga główna, konto 200, z analityką"'


def test_cli_obroty_ostrzega_o_niezamknietym_poprzednim_okresie(repo: Path, capsys):
    """Okres 2026 otwarty, 2027 z dekretem: zestawienie 2027 wypisuje `UWAGA:` z nazwą 2026 i liczby zostają
    takie same. Po zamknięciu 2026 (SQL, bo sama procedura zamknięcia nie jest tu przedmiotem testu) uwagi nie ma.
    Przed poprawką zdanie z usługi nie trafiało do wyjścia CLI, więc asercja na `UWAGA:` pada."""
    _uruchom(
        repo, "ksiegi", "okres", "otworz", "--nazwa", "2026",
        "--od", "2026-01-01", "--do", "2026-12-31",
    )
    _przygotuj_cli(repo)
    capsys.readouterr()

    assert _uruchom(repo, "ksiegi", "obroty", "--okres", "2") == 0
    wyjscie = capsys.readouterr().out
    assert "UWAGA: Okres „2026” nie jest zamknięty." in wyjscie
    assert "zgadza się" in wyjscie

    conn = db.polacz(repo / "dane" / "k.db")
    conn.execute("UPDATE okres_obrotowy SET status = 'zamkniety' WHERE nazwa = '2026'")
    conn.commit()
    conn.close()

    assert _uruchom(repo, "ksiegi", "obroty", "--okres", "2") == 0
    assert "UWAGA:" not in capsys.readouterr().out
