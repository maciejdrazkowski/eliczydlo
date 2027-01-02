"""Składki zapłacone i wpisy składki zdrowotnej właściciela na bazie z migracjami: okresy, storno, osoby współpracujące, wspólnik i odmowy.

Zegar stoi na 2.01.2027, a podmiot zaczął działalność 1.01.2020. Dane są fikcyjne. Wpłaty zapisuje się przez
`zapisz_wplate`, bo zapis przez `zus.wplata_zapisz` powstaje w N07-2-8. Oczekiwane wartości są z opisu kroku N07-3-1.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly.rdzen import baza as rdzen_baza
from eliczydlo.moduly.rdzen import usluga_zapisy
from eliczydlo.moduly.rdzen.dane_osoby import Adres, Rola, ZapiszOsobe
from eliczydlo.moduly.rdzen.dane_zapisy import NowaWplata
from eliczydlo.moduly.rdzen.usluga_osoby import zapisz_osobe
from eliczydlo.moduly.zus import usluga_wplaty, usluga_zasilek, usluga_zdrowotna_wpisy
from eliczydlo.moduly.zus.dane_kartoteka import RodzajSkladki
from eliczydlo.moduly.zus.dane_zdrowotna import (
    KodKwoty,
    KodOswiadczenia,
    PytanieWplat,
    SkladkaZaplacona,
    ZapiszKwoteZdrowotnej,
    ZapiszOswiadczenieZdrowotnej,
    ZasilekMacierzynski,
)
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

WARSZAWA = ZoneInfo("Europe/Warsaw")
ZEGAR = Zegar(datetime(2027, 1, 2, 12, 0, tzinfo=WARSZAWA))
NIP_PODMIOTU = "5260250274"
PESEL_WLASCICIELA = "85030700009"
PESEL_WSPOLPRACUJACEJ = "44051401458"
PESEL_DRUGIEJ = "02070803628"
BRAK_ADRESU = Adres(None, None, None, None, None, None, None, None)
JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
ROK_2026 = Okres.rok(2026)


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "wplaty.sqlite")
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2000, 1, 1), do=None), cechy=JDG),),
    )
    kontekst = replace(kontekst_testowy(conn), firma=firma, zegar=ZEGAR)
    with transakcja(conn):
        rdzen_baza.wstaw_podmiot(conn, NIP_PODMIOTU, date(2020, 1, 1), ZEGAR.teraz())
    yield kontekst
    conn.close()


def _osoba(k: Kontekst, imie: str, pesel: str, rola: Rola) -> int:
    return zapisz_osobe(
        k,
        ZapiszOsobe(
            id=None,
            imie=imie,
            nazwisko="Testowa",
            pesel=pesel,
            data_urodzenia=None,
            kobieta=None,
            nip=None,
            rola=rola,
            adres=BRAK_ADRESU,
            kod_urzedu_skarbowego=None,
        ),
    )


def _osoba_wspolnika(conn: sqlite3.Connection, imie: str) -> int:
    # Zapis wspólnika przez usługę wymaga całej spółki, więc osobę i okno wstawia się wprost.
    kursor = conn.execute(
        "INSERT INTO osoba (imie, nazwisko, rola, data_urodzenia, kobieta, utworzono) "
        "VALUES (?, 'Testowa', 'wspolnik', '1980-05-01', 0, '2026-01-01T00:00:00.000Z')",
        (imie,),
    )
    return int(kursor.lastrowid or 0)


def _okno_wspolnika(
    conn: sqlite3.Connection, osoba_id: int, licznik: int, mianownik: int, od: date, do: date | None
) -> int:
    kursor = conn.execute(
        'INSERT INTO wspolnik (nazwa, udzial_licznik, udzial_mianownik, forma, od, "do", utworzono, osoba_id) '
        "VALUES ('Spółka testowa', ?, ?, 'SKALA', ?, ?, '2026-01-01T00:00:00.000Z', ?)",
        (licznik, mianownik, od.isoformat(), None if do is None else do.isoformat(), osoba_id),
    )
    return int(kursor.lastrowid or 0)


def _reczna(conn: sqlite3.Connection, wspolnik_id: int, miesiac: str, rodzaj: str, kwota_gr: int) -> None:
    # Składka ręczna wspólnika to wiersz bez osoby, z oknem wspólnika, jak zapisuje ją N07-1-7.
    conn.execute(
        "INSERT INTO skladka_reczna (osoba_id, wspolnik_id, miesiac, rodzaj, kwota_gr, utworzono) "
        "VALUES (NULL, ?, ?, ?, ?, '2026-01-01T00:00:00.000Z')",
        (wspolnik_id, miesiac, rodzaj, kwota_gr),
    )


def _wplata(
    k: Kontekst, rodzaj: str, data: date, okres: str, kwota: str, osoba_id: int | None = None
) -> int:
    return usluga_zapisy.zapisz_wplate(
        k, NowaWplata(rodzaj=rodzaj, data=data, okres=okres, kwota=Decimal(kwota), osoba_id=osoba_id)
    )


def _wlasciciel(k: Kontekst) -> int:
    return _osoba(k, "Jan", PESEL_WLASCICIELA, Rola.WLASCICIEL)


def _wszystkie(k: Kontekst, okres: Okres) -> tuple[SkladkaZaplacona, ...]:
    return usluga_wplaty.skladki_zaplacone(k, PytanieWplat(wspolnik_id=None, zaplacone=okres, naleznosc=None))


def test_brak_obu_okresow_to_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga_wplaty.skladki_zaplacone(k, PytanieWplat(wspolnik_id=None, zaplacone=None, naleznosc=None))
    assert blad.value.kod == "zus.wplaty_bez_okresu"
    assert blad.value.pole == "zaplacone"


def test_wplata_zdrowotnej_za_luty_zapisana_w_marcu(k: Kontekst) -> None:
    wlasciciel = _wlasciciel(k)
    _wplata(k, "zus_zdrowotna", date(2026, 3, 20), "2026-02", "450.00", wlasciciel)
    wynik = usluga_wplaty.skladki_zaplacone(
        k,
        PytanieWplat(
            wspolnik_id=None,
            zaplacone=Okres(date(2026, 3, 1), date(2026, 3, 31)),
            naleznosc=None,
        ),
    )
    # Właściciel JDG nie ma numeru osoby w wyniku, bo pytano o niego samego.
    assert wynik == (
        SkladkaZaplacona(
            rodzaj=RodzajSkladki.ZDROWOTNA,
            data=date(2026, 3, 20),
            okres_naleznosci=Okres.miesiac(2026, 2),
            kwota=Decimal("450.00"),
            osoba_id=None,
        ),
    )


def test_pytanie_o_naleznosc_bierze_miesiac_okresu(k: Kontekst) -> None:
    wlasciciel = _wlasciciel(k)
    _wplata(k, "zus_spoleczne", date(2026, 4, 20), "2026-03", "1000.00", wlasciciel)
    _wplata(k, "zus_spoleczne", date(2026, 5, 20), "2026-04", "1000.00", wlasciciel)
    wynik = usluga_wplaty.skladki_zaplacone(
        k,
        PytanieWplat(wspolnik_id=None, zaplacone=None, naleznosc=Okres.miesiac(2026, 4)),
    )
    assert [(s.data, s.kwota) for s in wynik] == [(date(2026, 5, 20), Decimal("1000.00"))]


def test_zaleglosc_z_2023_zaplacona_w_2026(k: Kontekst) -> None:
    wlasciciel = _wlasciciel(k)
    _wplata(k, "zus_zdrowotna", date(2026, 5, 15), "2023-12", "300.00", wlasciciel)
    wynik = _wszystkie(k, ROK_2026)
    assert wynik == (
        SkladkaZaplacona(
            rodzaj=RodzajSkladki.ZDROWOTNA,
            data=date(2026, 5, 15),
            okres_naleznosci=Okres.miesiac(2023, 12),
            kwota=Decimal("300.00"),
            osoba_id=None,
        ),
    )
    wg_naleznosci = usluga_wplaty.skladki_zaplacone(
        k, PytanieWplat(wspolnik_id=None, zaplacone=None, naleznosc=Okres.rok(2023))
    )
    assert wg_naleznosci == wynik


def test_storno_liczy_sie_w_dniu_wplaty_pierwotnej(k: Kontekst) -> None:
    wlasciciel = _wlasciciel(k)
    wplata_id = _wplata(k, "zus_fp_fs", date(2026, 6, 10), "2026-05", "200.00", wlasciciel)
    usluga_zapisy.cofnij_wplate(k, wplata_id, "Wpisano dwa razy.")
    wynik = _wszystkie(k, ROK_2026)
    assert [(s.data, s.kwota) for s in wynik] == [
        (date(2026, 6, 10), Decimal("200.00")),
        (date(2026, 6, 10), Decimal("-200.00")),
    ]
    assert sum(s.kwota for s in wynik) == Decimal("0")


def test_wplata_bez_podzialu_to_odmowa(k: Kontekst) -> None:
    _wlasciciel(k)
    _wplata(k, "zus_bez_podzialu", date(2026, 5, 10), "2026-04", "5000.00", None)
    with pytest.raises(Odmowa) as blad:
        _wszystkie(k, ROK_2026)
    assert blad.value.kod == "zus.wplata_bez_podzialu"
    assert blad.value.pole == "wplata_id"
    assert blad.value.komunikat == "Wpłata do ZUS z dnia 10.05.2026 nie ma podziału na składki."


def test_wplata_bez_podzialu_cofnieta_nie_blokuje(k: Kontekst) -> None:
    _wlasciciel(k)
    wplata_id = _wplata(k, "zus_bez_podzialu", date(2026, 5, 10), "2026-04", "5000.00", None)
    usluga_zapisy.cofnij_wplate(k, wplata_id, "Zapisano z podziałem.")
    assert _wszystkie(k, ROK_2026) == ()


def test_osoby_wspolpracujace_maja_wlasne_numery(k: Kontekst) -> None:
    wlasciciel = _wlasciciel(k)
    pierwsza = _osoba(k, "Anna", PESEL_WSPOLPRACUJACEJ, Rola.OSOBA_WSPOLPRACUJACA)
    druga = _osoba(k, "Ola", PESEL_DRUGIEJ, Rola.OSOBA_WSPOLPRACUJACA)
    _wplata(k, "zus_zdrowotna", date(2026, 2, 10), "2026-01", "300.00", wlasciciel)
    _wplata(k, "zus_zdrowotna", date(2026, 2, 10), "2026-01", "250.00", pierwsza)
    _wplata(k, "zus_spoleczne", date(2026, 2, 10), "2026-01", "150.00", druga)
    wynik = _wszystkie(k, Okres.miesiac(2026, 2))
    assert [(s.osoba_id, s.rodzaj, s.kwota) for s in wynik] == [
        (None, RodzajSkladki.ZDROWOTNA, Decimal("300.00")),
        (pierwsza, RodzajSkladki.ZDROWOTNA, Decimal("250.00")),
        (druga, RodzajSkladki.SPOLECZNE, Decimal("150.00")),
    ]


def test_wspolnik_zmiana_udzialu_sumuje_wszystkie_okna(k: Kontekst) -> None:
    conn = k.conn
    wspolnik = _osoba_wspolnika(conn, "Ewa")
    stary = _okno_wspolnika(conn, wspolnik, 1, 2, date(2026, 1, 1), date(2026, 6, 30))
    nowy = _okno_wspolnika(conn, wspolnik, 3, 4, date(2026, 7, 1), None)
    # Sześć wpłat przed zmianą udziału i sześć po niej, wszystkie na tę samą osobę.
    for miesiac in range(1, 13):
        _wplata(k, "zus_spoleczne", date(2026, miesiac, 20), f"2026-{miesiac:02d}", "1000.00", wspolnik)
    for okno in (stary, nowy):
        wynik = usluga_wplaty.skladki_zaplacone(
            k, PytanieWplat(wspolnik_id=str(okno), zaplacone=ROK_2026, naleznosc=None)
        )
        assert sum(s.kwota for s in wynik) == Decimal("12000")
        assert all(s.osoba_id is None for s in wynik)


def test_wspolnik_przeniesiony_zero_wchodzi_do_wyniku(k: Kontekst) -> None:
    conn = k.conn
    wspolnik = _osoba_wspolnika(conn, "Ewa")
    okno = _okno_wspolnika(conn, wspolnik, 1, 2, date(2026, 1, 1), None)
    _reczna(conn, okno, "2026-03", "zdrowotna", 0)
    wynik = usluga_wplaty.skladki_zaplacone(
        k, PytanieWplat(wspolnik_id=str(okno), zaplacone=Okres.miesiac(2026, 3), naleznosc=None)
    )
    assert wynik == (
        SkladkaZaplacona(
            rodzaj=RodzajSkladki.ZDROWOTNA,
            data=date(2026, 3, 31),
            okres_naleznosci=None,
            kwota=Decimal("0"),
            osoba_id=None,
        ),
    )


def test_wplata_i_reczna_w_tym_samym_miesiacu_to_odmowa(k: Kontekst) -> None:
    conn = k.conn
    wspolnik = _osoba_wspolnika(conn, "Ewa")
    okno = _okno_wspolnika(conn, wspolnik, 1, 2, date(2026, 1, 1), None)
    _reczna(conn, okno, "2026-03", "zdrowotna", 30000)
    _wplata(k, "zus_zdrowotna", date(2026, 3, 20), "2026-02", "300.00", wspolnik)
    with pytest.raises(Odmowa) as blad:
        usluga_wplaty.skladki_zaplacone(
            k, PytanieWplat(wspolnik_id=str(okno), zaplacone=Okres.miesiac(2026, 3), naleznosc=None)
        )
    assert blad.value.kod == "zus.wplata_i_reczna"
    assert blad.value.pole == "miesiac"


def test_wspolnik_reczna_przy_pytaniu_o_naleznosc_to_odmowa(k: Kontekst) -> None:
    conn = k.conn
    wspolnik = _osoba_wspolnika(conn, "Ewa")
    okno = _okno_wspolnika(conn, wspolnik, 1, 2, date(2026, 1, 1), None)
    _reczna(conn, okno, "2026-03", "zdrowotna", 30000)
    with pytest.raises(Odmowa) as blad:
        usluga_wplaty.skladki_zaplacone(
            k, PytanieWplat(wspolnik_id=str(okno), zaplacone=None, naleznosc=Okres.miesiac(2026, 3))
        )
    assert blad.value.kod == "zus.wplaty_wspolnika_miesiac"
    assert blad.value.pole == "naleznosc"


def test_skladka_reczna_zero_jest_wpisem_a_brak_wiersza_nie(k: Kontekst) -> None:
    conn = k.conn
    wspolnik = _osoba_wspolnika(conn, "Ewa")
    okno = _okno_wspolnika(conn, wspolnik, 1, 2, date(2026, 1, 1), None)
    _reczna(conn, okno, "2026-03", "zdrowotna", 0)
    assert usluga_wplaty.skladka_reczna(
        k, osoba_id=None, wspolnik_id=okno, miesiac=Okres.miesiac(2026, 3), rodzaj=RodzajSkladki.ZDROWOTNA
    ) == Decimal("0")
    assert usluga_wplaty.skladka_reczna(
        k, osoba_id=None, wspolnik_id=okno, miesiac=Okres.miesiac(2026, 4), rodzaj=RodzajSkladki.ZDROWOTNA
    ) is None


def test_zasilek_macierzynski_zwraca_okna_bez_przycinania(k: Kontekst) -> None:
    wlasciciel = _wlasciciel(k)
    usluga_zdrowotna_wpisy.zapisz_kwote(
        k,
        ZapiszKwoteZdrowotnej(
            osoba_id=wlasciciel,
            kod=KodKwoty.ZASILEK_MACIERZYNSKI,
            okres=Okres(date(2026, 3, 1), date(2026, 5, 31)),
            kwota=Decimal("3000"),
            zrodlo="Decyzja ZUS",
        ),
    )
    wynik = usluga_zasilek.zasilek_macierzynski(k, wlasciciel, Okres(date(2026, 4, 1), date(2026, 4, 30)))
    assert wynik == (
        ZasilekMacierzynski(od=date(2026, 3, 1), do=date(2026, 5, 31), kwota_miesieczna=Decimal("3000")),
    )
    assert usluga_zasilek.zasilek_macierzynski(k, wlasciciel, Okres.miesiac(2026, 7)) == ()


def test_kwota_ujemna_to_odmowa(k: Kontekst) -> None:
    wlasciciel = _wlasciciel(k)
    with pytest.raises(Odmowa) as blad:
        usluga_zdrowotna_wpisy.zapisz_kwote(
            k,
            ZapiszKwoteZdrowotnej(
                osoba_id=wlasciciel,
                kod=KodKwoty.INNE_PRZYCHODY,
                okres=Okres.miesiac(2026, 3),
                kwota=Decimal("-1"),
                zrodlo="Ewidencja",
            ),
        )
    assert blad.value.kod == "zus.zdrowotna_kwota_ujemna"
    assert blad.value.pole == "kwota"


def test_kwota_za_czesc_miesiaca_to_odmowa(k: Kontekst) -> None:
    wlasciciel = _wlasciciel(k)
    with pytest.raises(Odmowa) as blad:
        usluga_zdrowotna_wpisy.zapisz_kwote(
            k,
            ZapiszKwoteZdrowotnej(
                osoba_id=wlasciciel,
                kod=KodKwoty.SWIADCZENIE,
                okres=Okres(date(2026, 1, 1), date(2026, 1, 15)),
                kwota=Decimal("1000"),
                zrodlo="Decyzja ZUS",
            ),
        )
    assert blad.value.kod == "zus.zdrowotna_okres_wpisu"
    assert blad.value.pole == "okres"


def test_oswiadczenie_poprzedniego_roku_tylko_caly_rok(k: Kontekst) -> None:
    wlasciciel = _wlasciciel(k)
    with pytest.raises(Odmowa) as blad:
        usluga_zdrowotna_wpisy.zapisz_oswiadczenie(
            k,
            ZapiszOswiadczenieZdrowotnej(
                osoba_id=wlasciciel,
                kod=KodOswiadczenia.PRZYCHOD_POPRZEDNIEGO_ROKU,
                okres=Okres(date(2026, 1, 1), date(2026, 6, 30)),
                wartosc=True,
                data_oswiadczenia=date(2026, 1, 15),
            ),
        )
    assert blad.value.kod == "zus.zdrowotna_poprzedni_rok_okres"
    assert blad.value.pole == "okres"


def test_oswiadczenie_jedyny_tytul_zapisuje_pelne_miesiace(k: Kontekst) -> None:
    wlasciciel = _wlasciciel(k)
    wpis = usluga_zdrowotna_wpisy.zapisz_oswiadczenie(
        k,
        ZapiszOswiadczenieZdrowotnej(
            osoba_id=wlasciciel,
            kod=KodOswiadczenia.JEDYNY_TYTUL,
            okres=Okres(date(2026, 1, 1), date(2026, 3, 31)),
            wartosc=False,
            data_oswiadczenia=date(2026, 1, 15),
        ),
    )
    assert wpis.id > 0
    assert wpis.zdanie.endswith("nie.")


def test_nieistniejaca_osoba_to_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga_zdrowotna_wpisy.zapisz_kwote(
            k,
            ZapiszKwoteZdrowotnej(
                osoba_id=999,
                kod=KodKwoty.SWIADCZENIE,
                okres=Okres.miesiac(2026, 3),
                kwota=Decimal("1000"),
                zrodlo="Decyzja ZUS",
            ),
        )
    assert blad.value.kod == "zus.brak_osoby"
