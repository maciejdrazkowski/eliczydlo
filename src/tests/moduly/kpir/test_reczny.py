"""Ręczny wpis KPiR (N03-1-14): przykłady U14-5 do U14-17 z opisu kroku, tabela dowodów i odmowy.

Oczekiwane wartości są z opisu kroku i jego przykładów, a nie z kodu. Firma testowa jest KPiR od 2026 r.
i ma podatek skalowy, chyba że test ustawi inaczej. Dane fikcyjne.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.kpir import baza, usluga_reczny
from eliczydlo.moduly.kpir.dane_reczny import OdejmijVatNalezny, UstawPracodawcow, WpisReczny
from eliczydlo.moduly.kpir.dane_wpis import KolumnaKpir, OznaczenieWpisu, RodzajDowodu, ZrodloWpisu
from eliczydlo.moduly.kpir.operacje_reczny import OPERACJE, OperacjaReczna
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.baza.odczyt import sql_czynne
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.wybor import Stan
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

PRZEPISY = wczytaj()
# Fikcyjny NIP z poprawną sumą kontrolną. Numery z przykładów opisu są prawdziwych firm, więc ich nie używamy.
NIP_PRACODAWCY = "1234563218"
DZIEN_STYCZNIA = date(2027, 1, 15)


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "reczny.sqlite")
    yield replace(kontekst_testowy(conn), przepisy=PRZEPISY)
    conn.close()


def _firma(
    k: Kontekst,
    *,
    opodatkowanie: Opodatkowanie = Opodatkowanie.SKALA,
    vat: StatusVat = StatusVat.CZYNNY,
) -> Kontekst:
    cechy = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=opodatkowanie, vat=vat)
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=cechy),),
    )
    return replace(k, firma=firma)


def _wpis(**zmiany: object) -> WpisReczny:
    """Sprzedaż 1 230,00 z faktury FV 1/2027, bez kontrahenta i bez KSeF."""
    wzor = WpisReczny(
        data_ujecia=DZIEN_STYCZNIA,
        opis="Sprzedaż usług",
        kolumna=KolumnaKpir.SPRZEDAZ,
        kwota=Decimal("1230.00"),
        w_tym_natura=None,
        oznaczenie=OznaczenieWpisu.ZWYKLY,
        rodzaj_dowodu=RodzajDowodu.FAKTURA,
        kod_dowodu_wewnetrznego=None,
        numer_ksef=None,
        numer_dowodu="FV 1/2027",
        kontrahent_identyfikator=None,
        kontrahent_nazwa=None,
        kontrahent_adres=None,
        uwagi=None,
        potwierdzono_pracodawce=False,
    )
    return replace(wzor, **zmiany)


def _zapisz(k: Kontekst, **zmiany: object) -> int:
    with transakcja(k.conn):
        return usluga_reczny.zapisz_reczny(k, _wpis(**zmiany)).wpis_id


def _ustaw_liste(k: Kontekst, nipy: str) -> None:
    with transakcja(k.conn):
        usluga_reczny.ustaw_pracodawcow(k, UstawPracodawcow(nipy=nipy, od=date(2026, 1, 1)))


def _odmowa(k: Kontekst, **zmiany: object) -> Odmowa:
    with transakcja(k.conn), pytest.raises(Odmowa) as blad:
        usluga_reczny.zapisz_reczny(k, _wpis(**zmiany))
    return blad.value


def _liczba_wpisow(conn: sqlite3.Connection) -> int:
    (liczba,) = conn.execute("SELECT COUNT(*) FROM kpir_wpis").fetchone()
    return int(liczba)


def _suma_kolumny_2027(conn: sqlite3.Connection, kolumna: str) -> int:
    (suma,) = conn.execute(
        "SELECT COALESCE(SUM(k.kwota_gr), 0) FROM kpir_wpis_kwota AS k "
        f"JOIN {sql_czynne('kpir_wpis')} AS w ON w.id = k.wpis_id "
        "WHERE k.kolumna = ? AND w.rok = 2027",
        (kolumna,),
    ).fetchone()
    return int(suma)


def _operacja(klucz: str) -> OperacjaReczna:
    (operacja,) = (op for op in OPERACJE if op.klucz == klucz)
    return operacja


def test_u14_5_odjecie_vat_wpisuje_minus_230_z_ostatniego_dnia_miesiaca(k: Kontekst) -> None:
    # U14-5: brutto 1 230,00 w styczniu, VAT należny 230,00 → wpis -230,00 z 31.01.2027, suma sprzedaży 1 000,00.
    k = _firma(k)
    _zapisz(k)
    with transakcja(k.conn):
        wpis_id = usluga_reczny.odejmij_vat_nalezny(k, OdejmijVatNalezny(Okres.miesiac(2027, 1), Decimal("230.00")))
    wiersz = baza.wczytaj(k.conn, wpis_id)
    assert wiersz is not None
    assert wiersz.data_ujecia == date(2027, 1, 31)
    assert baza.kwoty(k.conn, wpis_id) == (("sprzedaz", -23000),)
    assert wiersz.zrodlo == ZrodloWpisu.VAT_OD_BRUTTO
    assert wiersz.zrodlo_id == 202701
    assert _suma_kolumny_2027(k.conn, "sprzedaz") == 100000


def test_u14_6_firma_zwolniona_z_vat_nie_ma_operacji_odjecia(k: Kontekst) -> None:
    # U14-6: ta sama operacja w firmie ZWOLNIONY → operacja niedostępna, a zapis też odmawia.
    zwolniona = _firma(k, vat=StatusVat.ZWOLNIONY)
    operacja = _operacja("kpir.odejmij_vat_nalezny")
    assert operacja.dostepnosc is not None
    dostepnosc = operacja.dostepnosc(zwolniona, date(2027, 1, 31))
    assert dostepnosc.stan is Stan.NIE_DOTYCZY
    assert dostepnosc.odmowa is not None
    assert dostepnosc.odmowa.kod == "kpir.vat_zwolniony"
    with transakcja(k.conn), pytest.raises(Odmowa) as blad:
        usluga_reczny.odejmij_vat_nalezny(zwolniona, OdejmijVatNalezny(Okres.miesiac(2027, 1), Decimal("230.00")))
    assert blad.value.kod == "kpir.vat_zwolniony"


def test_u14_7_dowod_wewnetrzny_kosztu_bez_kodu_odmawia(k: Kontekst) -> None:
    # U14-7: dowód wewnętrzny kosztu bez kodu → kpir.brak_kodu_dowodu.
    blad = _odmowa(
        k,
        kolumna=KolumnaKpir.POZOSTALE_WYDATKI,
        kwota=Decimal("100.00"),
        rodzaj_dowodu=RodzajDowodu.DOWOD_WEWNETRZNY,
        numer_dowodu="WEW 1/2027",
    )
    assert blad.kod == "kpir.brak_kodu_dowodu"
    assert blad.pole == "kod_dowodu_wewnetrznego"
    assert _liczba_wpisow(k.conn) == 0


def test_kod_dowodu_na_przychodzie_odmawia(k: Kontekst) -> None:
    # Kod z tabeli dotyczy tylko wydatków, więc ten sam kod przy sprzedaży to ta sama odmowa.
    blad = _odmowa(k, kod_dowodu_wewnetrznego="6")
    assert blad.kod == "kpir.brak_kodu_dowodu"


def test_kod_dowodu_dopisuje_nazwe_do_uwag(k: Kontekst) -> None:
    # Wydatek z dowodem wewnętrznym kodu 6 dostaje nazwę z tabeli dowodów dopisaną do uwag.
    wpis_id = _zapisz(
        k,
        kolumna=KolumnaKpir.POZOSTALE_WYDATKI,
        kwota=Decimal("100.00"),
        rodzaj_dowodu=RodzajDowodu.DOWOD_WEWNETRZNY,
        kod_dowodu_wewnetrznego="6",
        numer_dowodu="CZ 1/2027",
        uwagi="Biuro",
    )
    wiersz = baza.wczytaj(k.conn, wpis_id)
    assert wiersz is not None
    assert wiersz.uwagi == (
        "Biuro; dowód wewnętrzny: czynsz, energia, telefon, woda, gaz i ogrzewanie w części na działalność"
    )


def test_u14_8_skladki_spoleczne_wlasciciela_maja_oznaczenie(k: Kontekst) -> None:
    # U14-8: koszt 1 000,00 w pozostałych wydatkach, odpowiedź „społeczne” → oznaczenie składek społecznych.
    wpis_id = _zapisz(
        k,
        kolumna=KolumnaKpir.POZOSTALE_WYDATKI,
        kwota=Decimal("1000.00"),
        oznaczenie=OznaczenieWpisu.SKLADKI_SPOLECZNE_WLASCICIELA,
        rodzaj_dowodu=RodzajDowodu.INNY,
        numer_dowodu="ZUS 1/2027",
    )
    wiersz = baza.wczytaj(k.conn, wpis_id)
    assert wiersz is not None
    assert wiersz.oznaczenie == OznaczenieWpisu.SKLADKI_SPOLECZNE_WLASCICIELA
    assert baza.kwoty(k.conn, wpis_id) == (("pozostale_wydatki", 100000),)


def test_u14_9_skladka_zdrowotna_wlasciciela_ma_oznaczenie(k: Kontekst) -> None:
    # U14-9: jak U14-8, odpowiedź „zdrowotna” → oznaczenie składki zdrowotnej.
    wpis_id = _zapisz(
        k,
        kolumna=KolumnaKpir.POZOSTALE_WYDATKI,
        kwota=Decimal("1000.00"),
        oznaczenie=OznaczenieWpisu.SKLADKA_ZDROWOTNA_WLASCICIELA,
        rodzaj_dowodu=RodzajDowodu.INNY,
        numer_dowodu="ZUS 2/2027",
    )
    wiersz = baza.wczytaj(k.conn, wpis_id)
    assert wiersz is not None
    assert wiersz.oznaczenie == OznaczenieWpisu.SKLADKA_ZDROWOTNA_WLASCICIELA


def test_u14_10_skladki_w_kolumnie_zakupu_odmawiaja(k: Kontekst) -> None:
    # U14-10: składki właściciela w kolumnie zakupu → kpir.skladki_zla_kolumna.
    blad = _odmowa(
        k,
        kolumna=KolumnaKpir.ZAKUP_TOWAROW,
        kwota=Decimal("1000.00"),
        oznaczenie=OznaczenieWpisu.SKLADKI_SPOLECZNE_WLASCICIELA,
        rodzaj_dowodu=RodzajDowodu.INNY,
        numer_dowodu="ZUS 3/2027",
    )
    assert blad.kod == "kpir.skladki_zla_kolumna"
    assert blad.pole == "kolumna"


def test_u14_11_zbycie_skladnika_odmawia_zapisu_osobno(k: Kontekst) -> None:
    # U14-11: oznaczenie zbycie składnika → kpir.zbycie_osobno.
    blad = _odmowa(k, oznaczenie=OznaczenieWpisu.ZBYCIE_SKLADNIKA)
    assert blad.kod == "kpir.zbycie_osobno"
    assert blad.pole == "oznaczenie"


def test_u14_12_natura_przy_pozostalych_wydatkach_odmawia(k: Kontekst) -> None:
    # U14-12: w naturze 100,00 przy kolumnie pozostałych wydatków → kpir.natura_zla_kolumna.
    blad = _odmowa(
        k,
        kolumna=KolumnaKpir.POZOSTALE_WYDATKI,
        kwota=Decimal("100.00"),
        w_tym_natura=Decimal("100.00"),
        rodzaj_dowodu=RodzajDowodu.INNY,
        numer_dowodu="RZ 1/2027",
    )
    assert blad.kod == "kpir.natura_zla_kolumna"
    assert blad.pole == "w_tym_natura"


def test_u14_13_przychod_od_pracodawcy_bez_potwierdzenia_odmawia_i_nie_zapisuje(k: Kontekst) -> None:
    # U14-13: liniowy, lista z NIP pracodawcy, przychód z identyfikatorem z przedrostkiem PL i kreskami, bez potwierdzenia → odmowa.
    liniowa = _firma(k, opodatkowanie=Opodatkowanie.LINIOWY)
    _ustaw_liste(liniowa, NIP_PRACODAWCY)
    blad = _odmowa(liniowa, kontrahent_identyfikator="PL 123-456-32-18", kwota=Decimal("5000.00"))
    assert blad.kod == "kpir.pracodawca_bez_potwierdzenia"
    assert blad.pole == "potwierdzono_pracodawce"
    assert _liczba_wpisow(k.conn) == 0


def test_u14_14_potwierdzony_pracodawca_zapisuje_a_skala_nie_odmawia(k: Kontekst) -> None:
    # U14-14: jak U14-13 z potwierdzeniem → wpis; ta sama firma na skali bez potwierdzenia → wpis.
    liniowa = _firma(k, opodatkowanie=Opodatkowanie.LINIOWY)
    _ustaw_liste(liniowa, NIP_PRACODAWCY)
    _zapisz(
        liniowa,
        kontrahent_identyfikator="PL 123-456-32-18",
        kwota=Decimal("5000.00"),
        potwierdzono_pracodawce=True,
    )
    skala = _firma(k)
    _zapisz(
        skala,
        kontrahent_identyfikator="PL 123-456-32-18",
        kwota=Decimal("5000.00"),
        numer_dowodu="FV 2/2027",
    )
    assert _liczba_wpisow(k.conn) == 2


def test_u14_15_lista_z_dziewiecioma_cyframi_odmawia(k: Kontekst) -> None:
    # U14-15: lista z numerem dziewięciocyfrowym → kpir.zly_nip, a lista się nie zapisuje.
    with transakcja(k.conn), pytest.raises(Odmowa) as blad:
        usluga_reczny.ustaw_pracodawcow(k, UstawPracodawcow(nipy="123456321", od=date(2026, 1, 1)))
    assert blad.value.kod == "kpir.zly_nip"
    assert blad.value.pole == "nipy"
    assert usluga_reczny.lista_pracodawcow(k, DZIEN_STYCZNIA) is None


def test_u14_16_pusta_lista_nie_odmawia(k: Kontekst) -> None:
    # U14-16: lista podana i pusta, przychód 5 000,00 z identyfikatorem pracodawcy, bez potwierdzenia → wpis.
    liniowa = _firma(k, opodatkowanie=Opodatkowanie.LINIOWY)
    _ustaw_liste(liniowa, "")
    assert usluga_reczny.lista_pracodawcow(liniowa, DZIEN_STYCZNIA) == ()
    wpis_id = _zapisz(liniowa, kontrahent_identyfikator=NIP_PRACODAWCY, kwota=Decimal("5000.00"))
    assert baza.kwoty(k.conn, wpis_id) == (("sprzedaz", 500000),)


def test_u14_17_brak_wiersza_listy_nie_odmawia(k: Kontekst) -> None:
    # U14-17: jak U14-16 bez wiersza ustawienia → wpis 5 000,00; odmowy nie ma, pole potwierdzenia formularz pokaże.
    liniowa = _firma(k, opodatkowanie=Opodatkowanie.LINIOWY)
    assert usluga_reczny.lista_pracodawcow(liniowa, DZIEN_STYCZNIA) is None
    wpis_id = _zapisz(liniowa, kontrahent_identyfikator=NIP_PRACODAWCY, kwota=Decimal("5000.00"))
    assert baza.kwoty(k.conn, wpis_id) == (("sprzedaz", 500000),)


def test_tabela_dowodow_ma_osiem_wierszy_z_opisu() -> None:
    # Osiem kodów z opisu kroku N03-1-14, dokładnie w tej kolejności i z tą nazwą.
    tabela = PRZEPISY.tabela("kpir.dowod_wewnetrzny_wydatki", DZIEN_STYCZNIA)
    assert [(wiersz.kod, wiersz.nazwa) for wiersz in tabela.wiersze] == [
        ("1", "produkty roślinne i zwierzęce kupione od krajowego producenta lub hodowcy"),
        ("2", "zioła, jagody, owoce leśne i grzyby leśne kupione od ludności"),
        ("3", "produkty z własnej uprawy lub hodowli"),
        ("4", "diety i inne należności za podróże służbowe"),
        ("5", "odpady poużytkowe kupione od ludności, bez metali nieżelaznych i złomu samochodowego"),
        ("6", "czynsz, energia, telefon, woda, gaz i ogrzewanie w części na działalność"),
        ("7", "opłaty sądowe i notarialne"),
        ("8", "parkowanie potwierdzone biletem albo kuponem"),
    ]
