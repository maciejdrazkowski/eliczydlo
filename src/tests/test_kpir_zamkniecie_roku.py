"""Testy `kpir.zamkniecie_roku` — zadanie: remanent końcowy,
kompletność, zamknięcie roku, dochód roczny z korektą remanentową (oba
znaki)."""

from __future__ import annotations

from eliczydlo.bledy import KpirError
import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.core import db, dziennik
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie, zamkniecie_roku
from tests.stare_fikstury import oznacz_profil_vat

@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_profil_vat(polaczenie)
    yield polaczenie
    polaczenie.close()

def _dodaj_wpis_zakupu(conn: sqlite3.Connection, miesiac: str, nr_ksef: str, netto: str = "100.0") -> int:
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, status_walidacji_xsd
        ) VALUES (?, 'F/1', '1112223344', 'Dostawca', '1122003017', ?, ?, ?, ?, ?, 0.0, ?, 'PLN', 'x.xml', 'ok')
        """,
        (nr_ksef, f"{miesiac}-15", f"{miesiac}-15", f"{miesiac}-15", f"{miesiac}-15", netto, netto),
    )
    conn.commit()
    faktura_id = db.wymagany_lastrowid(cur)
    wpis_id = kpir_model.zaksieguj_fakture_zakupu(
        conn, faktura_id, miesiac=miesiac, kolumna_kosztu="15"
    ).wpis_id
    assert wpis_id is not None
    return wpis_id

def _przygotuj_rok_kompletny(
    conn: sqlite3.Connection, rok: int, remanent_poczatkowy: Decimal, remanent_koncowy: Decimal
) -> None:
    """Rok z remanentem początkowym w styczniu, jednym wpisem kosztowym,
    wszystkimi miesiącami (styczeń-grudzień) zamkniętymi i remanentem
    końcowym na 31.12."""
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=rok, data_spisu=date(rok, 1, 1), wartosc=remanent_poczatkowy
    )
    _dodaj_wpis_zakupu(conn, f"{rok}-01", "ROK-1")
    for miesiac_nr in range(1, 13):
        zamkniecie.zamknij_miesiac(conn, f"{rok}-{miesiac_nr:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=rok, data_spisu=date(rok, 12, 31), wartosc=remanent_koncowy
    )

def test_zapisz_remanent_koncowy_wymaga_daty_31_12(conn: sqlite3.Connection):
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0")
    )
    with pytest.raises(ValueError, match="31.12"):
        zamkniecie_roku.zapisz_remanent_koncowy(
            conn, rok=2026, data_spisu=date(2026, 12, 30), wartosc=Decimal("100")
        )

def test_zapisz_remanent_koncowy_wymaga_poczatkowego(conn: sqlite3.Connection):
    with pytest.raises(KpirError):
        zamkniecie_roku.zapisz_remanent_koncowy(
            conn, rok=2026, data_spisu=date(2026, 12, 31), wartosc=Decimal("100")
        )

def test_zapisz_remanent_koncowy_podwojnie_odrzucone(conn: sqlite3.Connection):
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0")
    )
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=2026, data_spisu=date(2026, 12, 31), wartosc=Decimal("100")
    )
    with pytest.raises(ValueError):
        zamkniecie_roku.zapisz_remanent_koncowy(
            conn, rok=2026, data_spisu=date(2026, 12, 31), wartosc=Decimal("200")
        )

def test_dochod_roczny_wymaga_obu_remanentow(conn: sqlite3.Connection):
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0")
    )
    with pytest.raises(KpirError):
        zamkniecie_roku.dochod_roczny(conn, 2026)

def test_zapisz_remanent_koncowy_odmawia_daty_przyszlej(conn: sqlite3.Connection):
    """Spis na 31.12.2026, gdy dziś jest 22.12.2026, to spis z przyszłości: domena go nie przyjmuje i nie
    zostawia wiersza. Daty podane wprost, bez zegara. Ten sam spis po upływie dnia przechodzi.
    """
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0")
    )
    with pytest.raises(ValueError, match="jeszcze nie nadszedł"):
        zamkniecie_roku.zapisz_remanent_koncowy(
            conn,
            rok=2026,
            data_spisu=date(2026, 12, 31),
            wartosc=Decimal("100"),
            dzis=date(2026, 12, 22),
        )
    assert conn.execute("SELECT COUNT(*) FROM remanent WHERE rok = 2026 AND typ = 'koncowy'").fetchone()[0] == 0

    zamkniecie_roku.zapisz_remanent_koncowy(
        conn,
        rok=2026,
        data_spisu=date(2026, 12, 31),
        wartosc=Decimal("100"),
        dzis=date(2027, 1, 5),
    )
    assert conn.execute("SELECT COUNT(*) FROM remanent WHERE rok = 2026 AND typ = 'koncowy'").fetchone()[0] == 1


def test_dochod_roczny_remanent_koncowy_wiekszy_zwieksza_dochod(conn: sqlite3.Connection):
    # Przychód 0, koszty 100 (jeden wpis kosztowy), remanent 0 -> 500.
    # Dochód bez korekty = -100. Korekta = +500 -> dochód = 400.
    _przygotuj_rok_kompletny(conn, 2026, Decimal("0"), Decimal("500"))
    assert zamkniecie_roku.dochod_roczny(conn, 2026) == Decimal("400")

def test_dochod_roczny_remanent_poczatkowy_wiekszy_zmniejsza_dochod(conn: sqlite3.Connection):
    # Remanent 500 -> 0. Dochód bez korekty = -100. Korekta = -500 -> -600.
    _przygotuj_rok_kompletny(conn, 2027, Decimal("500"), Decimal("0"))
    assert zamkniecie_roku.dochod_roczny(conn, 2027) == Decimal("-600")

def test_waliduj_kompletnosc_brak_remanentu_koncowego(conn: sqlite3.Connection):
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0")
    )
    _dodaj_wpis_zakupu(conn, "2026-01", "ROK-1")
    zamkniecie.zamknij_miesiac(conn, "2026-01")
    with pytest.raises(KpirError, match="remanentu końcowego"):
        zamkniecie_roku.waliduj_kompletnosc_roku(conn, 2026)

def test_waliduj_kompletnosc_niezamkniety_miesiac(conn: sqlite3.Connection):
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0")
    )
    _dodaj_wpis_zakupu(conn, "2026-01", "ROK-1")
    zamkniecie.zamknij_miesiac(conn, "2026-01")
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=2026, data_spisu=date(2026, 12, 31), wartosc=Decimal("0")
    )
    # Luty-grudzień nie mają wpisów, ale są w zakresie roku (miesiace_roku
    # obejmuje styczeń-grudzień) i nie są zamknięte.
    with pytest.raises(KpirError, match="niezamknięte miesiące") as odmowa:
        zamkniecie_roku.waliduj_kompletnosc_roku(conn, 2026)
    # Wskazówka ma mówić, gdzie zamknąć miesiąc (ekran), a nie nazwę funkcji w kodzie.
    assert "Księgowość > Zamknięcia" in str(odmowa.value)
    assert "zamknij_miesiac" not in str(odmowa.value)

def test_zamknij_rok_kompletny(conn: sqlite3.Connection):
    _przygotuj_rok_kompletny(conn, 2026, Decimal("0"), Decimal("500"))
    wynik = zamkniecie_roku.zamknij_rok(conn, 2026)
    assert wynik.dochod_roczny == Decimal("400")
    assert wynik.remanent_poczatkowy == Decimal("0")
    assert wynik.remanent_koncowy == Decimal("500")
    assert zamkniecie_roku.czy_rok_zamkniety(conn, 2026) is True
    # Pieczęcią jest skrót SHA-256 —
    # "dochod=.../remanent_..." dopisane wyłącznie jako czytelny kontekst.
    assert wynik.suma_kontrolna.startswith("sha256=")
    assert f"sha256={zamkniecie_roku.hash_tresci_roku(conn, 2026)}" in wynik.suma_kontrolna

    wpisy = dziennik.wpisy(conn, encja="zamkniecie_roku")
    ostatni = [w for w in wpisy if w["operacja"] == "zamkniecie_roku"][-1]
    assert "400" in ostatni["dane_po"]

# --- pieczęć zamknięcia roku: skrót SHA-256 treści księgi ---

def test_hash_tresci_roku_deterministyczny_dwa_wywolania(conn: sqlite3.Connection):
    _przygotuj_rok_kompletny(conn, 2026, Decimal("0"), Decimal("500"))
    pierwszy = zamkniecie_roku.hash_tresci_roku(conn, 2026)
    drugi = zamkniecie_roku.hash_tresci_roku(conn, 2026)
    assert pierwszy == drugi
    assert len(pierwszy) == 64  # hex sha256

def test_hash_tresci_roku_zmienia_sie_po_zmianie_daty_wpisu(conn: sqlite3.Connection):
    """Zmiana daty zdarzenia na wpisie (bez ruszania dochodu/remanentów)
    MUSI zmienić skrót — to dokładnie ta klasa zmiany, której stara suma
    kontrolna (konkatenacja trzech liczb) w ogóle nie widziała."""
    _przygotuj_rok_kompletny(conn, 2026, Decimal("0"), Decimal("500"))
    przed = zamkniecie_roku.hash_tresci_roku(conn, 2026)

    conn.execute(
        "UPDATE kpir_wpis SET data_zdarzenia = '2026-01-02' "
        "WHERE rok = 2026 AND kol3_nr_ksef = 'ROK-1'"
    )
    conn.commit()

    po = zamkniecie_roku.hash_tresci_roku(conn, 2026)
    assert po != przed

def test_hash_tresci_roku_zmienia_sie_po_zmianie_kontrahenta(conn: sqlite3.Connection):
    _przygotuj_rok_kompletny(conn, 2026, Decimal("0"), Decimal("500"))
    przed = zamkniecie_roku.hash_tresci_roku(conn, 2026)

    conn.execute(
        "UPDATE kpir_wpis SET kol6_nazwa = 'Podstawiony kontrahent' "
        "WHERE rok = 2026 AND kol3_nr_ksef = 'ROK-1'"
    )
    conn.commit()

    po = zamkniecie_roku.hash_tresci_roku(conn, 2026)
    assert po != przed

def test_hash_tresci_roku_wykrywa_dopisanie_i_odjecie_wpisu_tej_samej_kwoty(
    conn: sqlite3.Connection,
):
    """Przypadek, który stara suma kontrolna przepuszczała niezauważenie:
    dochód roczny to suma zagregowana, więc dopisanie jednego wpisu
    kosztowego i odjęcie innego o IDENTYCZNEJ kwocie zostawia dochód
    (i starą sumę kontrolną) bez zmian. Skrót treści księgi MUSI się
    różnić, bo zbiór wpisów faktycznie się zmienił."""
    _przygotuj_rok_kompletny(conn, 2026, Decimal("0"), Decimal("500"))
    przed = zamkniecie_roku.hash_tresci_roku(conn, 2026)
    dochod_przed = zamkniecie_roku.dochod_roczny(conn, 2026)

    # Manipulacja bezpośrednio na bazie (z pominięciem warstwy domenowej,
    # która normalnie blokuje edycję zamkniętego miesiąca) — symuluje
    # nieautoryzowaną zmianę treści księgi, przed którą ma bronić pieczęć.
    conn.execute(
        "DELETE FROM kpir_wpis WHERE rok = 2026 AND kol3_nr_ksef = 'ROK-1'"
    )
    lp = conn.execute(
        "SELECT COALESCE(MAX(lp), 0) + 1 FROM kpir_wpis WHERE rok = 2026"
    ).fetchone()[0]
    conn.execute(
        """
        INSERT INTO kpir_wpis (
            rok, lp, miesiac, data_zdarzenia, kol8_opis,
            kol15_pozostale_wydatki, kol16_razem_wydatki,
            zrodlo_typ, miesiac_zamkniety
        ) VALUES (2026, ?, '2026-01', '2026-01-20', 'Wpis podstawiony w miejsce oryginalnego',
                  '100.0', '100.0', 'dowod_wewnetrzny', 1)
        """,
        (lp,),
    )
    conn.commit()

    dochod_po = zamkniecie_roku.dochod_roczny(conn, 2026)
    assert dochod_po == dochod_przed  # ta sama kwota -> dochód bez zmian

    po = zamkniecie_roku.hash_tresci_roku(conn, 2026)
    assert po != przed  # ale skrót ZAUWAŻA podmianę wpisu

def test_zamknij_rok_podwojnie_blokowane(conn: sqlite3.Connection):
    _przygotuj_rok_kompletny(conn, 2026, Decimal("0"), Decimal("500"))
    zamkniecie_roku.zamknij_rok(conn, 2026)
    with pytest.raises(zamkniecie_roku.KpirError):
        zamkniecie_roku.zamknij_rok(conn, 2026)

def test_zamknij_rok_niekompletny_blokowany(conn: sqlite3.Connection):
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0")
    )
    with pytest.raises(KpirError):
        zamkniecie_roku.zamknij_rok(conn, 2026)

def test_eksportuj_zamkniecie_roku(conn: sqlite3.Connection, tmp_path):
    _przygotuj_rok_kompletny(conn, 2026, Decimal("0"), Decimal("500"))
    zamkniecie_roku.zamknij_rok(conn, 2026)
    sciezka = zamkniecie_roku.eksportuj_zamkniecie_roku(conn, tmp_path / "zamkniecia-roku.csv")
    tresc = sciezka.read_text(encoding="utf-8")
    assert "2026" in tresc
    assert "dochod_roczny" in tresc

def test_hash_tresci_roku_zmienia_sie_po_zmianie_wylaczenia_ze_skladki(
    conn: sqlite3.Connection,
):
    """Wyłączenie z podstawy składki zdrowotnej (migracja 0023) nie jest
    wpisem w księdze, ale rozstrzyga o kwocie daniny za ten rok. Podmiana
    kwoty wyłączenia po zamknięciu roku zmieniłaby składkę roczną, nie
    ruszając ANI JEDNEGO wiersza KPiR — i bez tego skrótu przeszłaby
    niezauważona."""
    _przygotuj_rok_kompletny(conn, 2026, Decimal("0"), Decimal("500"))
    conn.execute(
        """
        INSERT INTO wylaczenie_ze_skladki (rok, miesiac, przychod, koszt, podstawa_prawna, opis)
        VALUES (2026, '2026-09', '120000', '5800.00', 'art. 81 ust. 2zd pkt 3 u.ś.o.z.', 'Zbycie')
        """
    )
    conn.commit()
    przed = zamkniecie_roku.hash_tresci_roku(conn, 2026)

    conn.execute("UPDATE wylaczenie_ze_skladki SET przychod = '90000' WHERE rok = 2026")
    conn.commit()

    po = zamkniecie_roku.hash_tresci_roku(conn, 2026)
    assert po != przed
