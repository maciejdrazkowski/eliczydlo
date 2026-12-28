"""Testy zadania: `podatki.deklaracja.wylicz_narastajaco` czyta formę
opodatkowania z `podatki.profil` zamiast liczyć zawsze liniowo.

Zakres: `liniowy` (bez zmian, dowód wsteczniej zgodności), `skala`
(nowa ścieżka — progresja 12%/32%, kwota zmniejszająca podatek w pełnej
wysokości, składka zdrowotna 9% bez odliczenia od podstawy), `ryczalt`
(odmowa z nazwanym powodem — stawka zależy od rodzaju działalności,
którego profil nie przechowuje).

Oczekiwane kwoty policzone RĘCZNIE, ten sam styl co `test_podatki_
deklaracja.py`."""

from __future__ import annotations

from eliczydlo.bledy import PodatkiError
import sqlite3
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from eliczydlo.core import db
from eliczydlo.kpir import model as kpir_model
from eliczydlo.podatki import deklaracja, profil as podatki_profil, rejestr_regul
from eliczydlo.podatki import skladki_spoleczne as podatki_skladki_spoleczne
from tests.conftest import zasiej_zbieg_tytulow


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    yield polaczenie
    polaczenie.close()


def _profil(conn, **nadpisz):
    pola = dict(
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        forma_opodatkowania="skala",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
    )
    pola.update(nadpisz)
    return podatki_profil.zapisz(conn, **pola)


def test_brak_profilu_odmawia_kodem(conn: sqlite3.Connection):
    """Bez zapisanego profilu na dzień liczenia każde wyjście odmawia kodem
    `podatki.brak_profilu`: zaliczka narastająco, wydruk PIT-36L i składka
    zdrowotna nie dostają formy zastępczej. Przy liniowym profilu te same
    liczby co przed zmianą są w `test_profil_liniowy_liczy_tak_samo_jak_brak_profilu`."""
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )

    with pytest.raises(PodatkiError) as blad:
        deklaracja.wylicz_narastajaco(conn, "2026-07", "2026-07")
    assert blad.value.kod == "podatki.brak_profilu"
    # Odmowa podaje drogę wpisu profilu: okno, stronę i polecenie CLI.
    assert "Kartoteki > Profile podatkowe" in str(blad.value)
    assert "/profile-podatkowe" in str(blad.value)
    assert "podatki profil zapisz" in str(blad.value)

    with pytest.raises(PodatkiError) as blad:
        deklaracja.generuj_wydruk(
            conn,
            miesiac_startowy="2026-07",
            miesiac_docelowy="2026-07",
            dzisiaj=date(2026, 7, 28),
            nip_firmy="1122003017",
            koniec_dzialalnosci=None,
        )
    assert blad.value.kod == "podatki.brak_profilu"

    with pytest.raises(PodatkiError) as blad:
        deklaracja.skladka_za_miesiac_wg_profilu(conn, "2026-08")
    assert blad.value.kod == "podatki.brak_profilu"


def test_profil_liniowy_liczy_zaliczke_narastajaco(conn: sqlite3.Connection):
    """Profil zapisany jawnie jako 'liniowy' daje golden z pola: przychód
    sierpnia 5 000 zł × 19 % = 950 zł zaliczki narastająco, minimum
    zdrowotnej w lipcu 432,54 zł."""
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-08",
        data_zdarzenia=date(2026, 8, 15),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Kontrahent Testowy",
        opis="Usługa",
        kwota_netto=Decimal("5000"),
        nip_pracodawcow=[],
    )
    _profil(conn, forma_opodatkowania="liniowy")

    wynik = deklaracja.wylicz_narastajaco(conn, "2026-07", "2026-08")

    # Te same liczby co test_narastajaco_z_przychodem_w_drugim_miesiacu w
    # test_podatki_deklaracja.py.
    assert wynik.skladka_zdrowotna == Decimal("432.54")
    assert wynik.zaliczka_narastajaco == Decimal("950")


def test_skala_uzywa_stawki_zdrowotnej_9_procent_nie_4_9(conn: sqlite3.Connection):
    """Dochód sierpnia (10 000 zł) jest podstawą składki za wrzesień.
    Liniowiec: max(10000*0.049, 432.54) = 490,00 zł. Skala: max(10000*0.09,
    432.54) = 900,00 zł — inna liczba dowodzi, że silnik naprawdę zmienił
    stawkę, nie tylko etykietę."""
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-08",
        data_zdarzenia=date(2026, 8, 15),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Kontrahent Testowy",
        opis="Usługa",
        kwota_netto=Decimal("10000"),
        nip_pracodawcow=[],
    )
    _profil(conn, forma_opodatkowania="skala")

    wynik = deklaracja.wylicz_narastajaco(conn, "2026-07", "2026-09")

    assert wynik.miesiac_podstawy_skladki == "2026-08"
    assert wynik.dochod_podstawy_skladki == Decimal("10000")
    assert wynik.skladka_zdrowotna == Decimal("900.00")


def test_skala_liczy_progresywnie_z_kwota_zmniejszajaca(conn: sqlite3.Connection):
    """Dochód narastająco 40 000 zł, poniżej progu 120 000 zł: podatek =
    40000 × 12% - 3600 = 1200 zł. Liniowiec dałby 40000 × 19% = 7600 zł —
    zupełnie inny rząd wielkości, więc pomyłka formuły byłaby widoczna od
    razu, nie tylko o grosze."""
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-08",
        data_zdarzenia=date(2026, 8, 15),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Kontrahent Testowy",
        opis="Usługa",
        kwota_netto=Decimal("40000"),
        nip_pracodawcow=[],
    )
    _profil(conn, forma_opodatkowania="skala")

    wynik = deklaracja.wylicz_narastajaco(conn, "2026-07", "2026-08")

    assert wynik.dochod_narastajaco == Decimal("40000")
    assert wynik.zaliczka_narastajaco == Decimal("1200")
    assert wynik.zaliczka_biezaca == Decimal("1200")


def test_skala_ponizej_kwoty_wolnej_zaliczka_zero(conn: sqlite3.Connection):
    """Dochód narastająco 20 000 zł, poniżej kwoty wolnej 30 000 zł:
    20000×12%-3600 = -1200, ma wyjść 0, nie liczba ujemna."""
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-08",
        data_zdarzenia=date(2026, 8, 15),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Kontrahent Testowy",
        opis="Usługa",
        kwota_netto=Decimal("20000"),
        nip_pracodawcow=[],
    )
    _profil(conn, forma_opodatkowania="skala")

    wynik = deklaracja.wylicz_narastajaco(conn, "2026-07", "2026-08")

    assert wynik.zaliczka_narastajaco == Decimal("0")
    assert wynik.zaliczka_biezaca == Decimal("0")


def test_forma_ryczalt_odmawia_z_nazwanym_powodem(conn: sqlite3.Connection):
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    _profil(conn, forma_opodatkowania="ryczalt")

    with pytest.raises(
        PodatkiError, match="'ryczalt'"
    ):
        deklaracja.wylicz_narastajaco(conn, "2026-07", "2026-07")


def test_generuj_wydruk_odmawia_dla_profilu_skala(conn: sqlite3.Connection):
    """Wydruk jest tekstem PIT-36L — nie wolno mu podpisać poprawnie
    policzonej zaliczki skali nagłówkiem "podatek liniowy 19%"."""
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    _profil(conn, forma_opodatkowania="skala")

    with pytest.raises(
        PodatkiError, match="PIT-36L"
    ):
        deklaracja.generuj_wydruk(
            conn,
            miesiac_startowy="2026-07",
            miesiac_docelowy="2026-07",
            dzisiaj=date(2026, 7, 28),
            nip_firmy="1122003017",
            koniec_dzialalnosci=None,
        )


def test_generuj_wydruk_dziala_dla_profilu_liniowy(conn: sqlite3.Connection):
    """Wydruk PIT-36L dla profilu liniowego nadal powstaje."""
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    _profil(conn, forma_opodatkowania="liniowy")
    tresc = deklaracja.generuj_wydruk(
        conn,
        miesiac_startowy="2026-07",
        miesiac_docelowy="2026-07",
        dzisiaj=date(2026, 7, 28),
        nip_firmy="1122003017",
        koniec_dzialalnosci=None,
    )
    assert "PIT-36L" in tresc


# ---: skladka_za_miesiac_wg_profilu (ekran 14 / skladka_roczna) ------


def _z_dochodem_lipca(conn: sqlite3.Connection, kwota: str = "40000") -> None:
    """Remanent zerowy + przychód lipca — podstawa składki za sierpień
    (art. 81 ust. 2c: dochód miesiąca POPRZEDZAJĄCEGO)."""
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-07",
        data_zdarzenia=date(2026, 7, 15),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Kontrahent Testowy",
        opis="Usługa",
        kwota_netto=Decimal(kwota),
        nip_pracodawcow=[],
    )


def test_skladka_za_miesiac_wg_profilu_liniowy_zgadza_sie_ze_skladka_za_miesiac(
    conn: sqlite3.Connection,
):
    """Profil liniowy: wynik ma być identyczny z bezpośrednim wywołaniem
    `skladka_za_miesiac` — dowód, że dyspozytor niczego nie przelicza
    inaczej, tylko wybiera właściwą funkcję."""
    _z_dochodem_lipca(conn)
    _profil(conn, forma_opodatkowania="liniowy")

    bezposrednio = deklaracja.skladka_za_miesiac(conn, "2026-08")
    wg_profilu = deklaracja.skladka_za_miesiac_wg_profilu(conn, "2026-08")

    assert wg_profilu.forma == "liniowy"
    assert (
        wg_profilu.miesiac_podstawy,
        wg_profilu.dochod_podstawy,
        wg_profilu.skladka,
    ) == bezposrednio
    assert wg_profilu.stopa == Decimal("0.049")
    assert wg_profilu.stopa_klucz == rejestr_regul.SKLADKA_ZDROWOTNA_STAWKA


def test_skladka_za_miesiac_wg_profilu_skala_zgadza_sie_ze_skladka_za_miesiac_skala(
    conn: sqlite3.Connection,
):
    """: profil skali ma przełączyć dyspozytora na `skladka_za_miesiac
    _skala` (9%) — dokładnie ta gałąź, której `skladka_roczna
    .skladki_miesieczne` przed nie znała, licząc zawsze 4,9%."""
    _z_dochodem_lipca(conn)
    _profil(conn, forma_opodatkowania="skala")

    bezposrednio_skala = deklaracja.skladka_za_miesiac_skala(conn, "2026-08")
    bezposrednio_liniowy = deklaracja.skladka_za_miesiac(conn, "2026-08")
    wg_profilu = deklaracja.skladka_za_miesiac_wg_profilu(conn, "2026-08")

    assert wg_profilu.forma == "skala"
    assert (
        wg_profilu.miesiac_podstawy,
        wg_profilu.dochod_podstawy,
        wg_profilu.skladka,
    ) == bezposrednio_skala
    assert wg_profilu.stopa == Decimal("0.09")
    assert wg_profilu.stopa_klucz == rejestr_regul.SKLADKA_ZDROWOTNA_STAWKA_OGOLNA
    # Kwota RÓŻNA od liniowego — inaczej ten test nie odróżniałby niczego
    # (przy dochodzie 40 000 zł podstawa jest daleko nad progiem minimum,
    # więc 9% i 4,9% dają różne złotówki, nie tylko różną etykietę).
    assert wg_profilu.skladka != bezposrednio_liniowy[2]


def test_skladka_za_miesiac_wg_profilu_ryczalt_odmawia(conn: sqlite3.Connection):
    _z_dochodem_lipca(conn)
    _profil(conn, forma_opodatkowania="ryczalt")

    with pytest.raises(PodatkiError):
        deklaracja.skladka_za_miesiac_wg_profilu(conn, "2026-08")


def test_strata_miesiaca_wnosi_zero_a_podstawa_jest_narastajaca(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
):
    """Art. 81 ust. 2c pkt 3-4 ustawy o świadczeniach: dochód za kolejne miesiące jest
    różnicą narastających przychodów i kosztów pomniejszoną o dochody poprzednich miesięcy.
    Ręcznie, skala 2026, przychody I-IV: 0, 5 000, 10 000, 30 000; koszty 10 000 w każdym.
    Dochód narastająco: I -10 000 (wnosi 0), II -15 000 (0), III -15 000 (0), IV 5 000.
    Podstawa składki za maj to dochód kwietnia = 5 000 zł; 9% = 450,00 zł.
    Przed poprawką podstawą był sam dochód kwietnia, 20 000 zł, czyli 1 800,00 zł.
    Składki społeczne zerowe, żeby test dotyczył wyłącznie narastania."""
    przychody = {1: Decimal("0"), 2: Decimal("5000"), 3: Decimal("10000"), 4: Decimal("30000")}
    monkeypatch.setattr(
        deklaracja,
        "_suma_przychodu_miesiaca",
        lambda _conn, miesiac: przychody.get(int(miesiac[5:7]), Decimal("0")),
    )
    monkeypatch.setattr(
        deklaracja,
        "_suma_kosztow_miesiaca",
        lambda _conn, _miesiac: Decimal("10000"),
    )
    monkeypatch.setattr(
        podatki_skladki_spoleczne,
        "odliczenie_miesiaca",
        lambda _conn, _miesiac, **_kw: SimpleNamespace(odliczenie_pit=Decimal("0")),
    )
    od = date(2026, 1, 1)

    assert deklaracja.dochod_podstawy_skladki(conn, "2026-04", od_dzialalnosci=od) == Decimal("5000")
    miesiac_podstawy, dochod_podstawy, skladka = deklaracja.skladka_za_miesiac_skala(
        conn, "2026-05", od_dzialalnosci=od
    )
    assert miesiac_podstawy == "2026-04"
    assert dochod_podstawy == Decimal("5000")
    assert skladka == Decimal("450.00")
