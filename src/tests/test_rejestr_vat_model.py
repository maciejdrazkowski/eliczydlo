"""Testy `rejestr_vat.model` — zasilanie z faktur sprzedaży/zakupu, 
zadanie `rejestr_vat` jest czystym konsumentem:
testy budują wprost wiersze `faktura_sprzedazy`/`pozycja_faktury_sprzedazy`/
`faktura_zakupu`, tak jak zrobiłyby to moduły `faktury`/`ksef`."""

from __future__ import annotations

from eliczydlo.bledy import VatJpkError
import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.core import db
from eliczydlo.faktury.fa3 import buduj_fa3
from eliczydlo.faktury.model import DaneFaktury, Podmiot, PozycjaFaktury
from eliczydlo.faktury.odtworz import _NS, ZakupXmlError
from eliczydlo.rejestr_vat import model as rv

@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()

def _dodaj_fakture_sprzedazy(
    conn: sqlite3.Connection,
    *,
    numer: str = "FV/2026/1",
    status: str = "przyjeta",
    nr_ksef: str | None = "1234567890-20260901-ABCDEF123456-A1",
    data: str = "2026-09-05",
    pozycje: tuple[tuple[str, str, str], ...] = (("23", "1000.00", "230.00"),),
    seria: str = "FV",
    koryguje_fakture_id: int | None = None,
    typ_korekty: int | None = None,
) -> int:
    """`seria` wchodzi do klucza `UNIQUE (seria, rok, nr_w_roku)`: korekta FK z numerem FK/2026/1
    nie koliduje z FV/2026/1. Seria FK wymaga `koryguje_fakture_id` i `typ_korekty` już w INSERT-cie."""
    rok = int(numer.split("/")[1])
    nr_w_roku = int(numer.split("/")[2])
    cur = conn.execute(
        """
        INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy,
            sprzedawca_nip, nabywca_nip, nabywca_nazwa, nabywca_adres,
            tryb_vat, netto, vat, brutto, status, nr_ksef,
            seria, koryguje_fakture_id, typ_korekty
        ) VALUES (?, ?, ?, ?, ?, '1122003017', '1111111111', 'Gmina Testowa',
                  'ul. Testowa 1', 'vat', '0', '0', '0', ?, ?, ?, ?, ?)
        """,
        (numer, rok, nr_w_roku, data, data, status, nr_ksef, seria, koryguje_fakture_id, typ_korekty),
    )
    faktura_id = db.wymagany_lastrowid(cur)
    for lp, (stawka, netto, vat) in enumerate(pozycje, start=1):
        brutto = str(Decimal(netto) + Decimal(vat))
        conn.execute(
            """
            INSERT INTO pozycja_faktury_sprzedazy (
                faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto,
                stawka_vat, kwota_vat, wartosc_brutto
            ) VALUES (?, ?, 'Usługa programistyczna', '1', 'szt', ?, ?, ?, ?, ?)
            """,
            (faktura_id, lp, netto, netto, stawka, vat, brutto),
        )
    conn.commit()
    return faktura_id

def plik_xml_zakupu(conn: sqlite3.Connection, nazwa: str, p16: str = "2") -> str:
    """Wspólny pomocnik: plik FA(3) zakupu obok bazy testowej, z `Adnotacje/P_16` = `p16`. Zakup z KSeF bez pliku
    odmawia odliczenia (`faktury.odtworz.wymagaj_xml_zakupu_z_ksef`), więc zakup z KSeF w teście ma realny XML."""
    katalog = Path(conn.execute("PRAGMA database_list").fetchone()[2]).parent
    sciezka = katalog / f"{nazwa}.xml"
    sciezka.write_text(
        f'<Faktura xmlns="{_NS["f"]}"><Fa><Adnotacje><P_16>{p16}</P_16></Adnotacje></Fa></Faktura>',
        encoding="utf-8",
    )
    return str(sciezka)


def _dodaj_fakture_zakupu(
    conn: sqlite3.Connection,
    *,
    nr_ksef: str = "9999999999-20260905-ABCDEF123456-A1",
    sprzedawca_nazwa: str = "Dostawca Sp. z o.o.",
    netto: str = "1000.00",
    vat: str = "230.00",
    data: str = "2026-09-10",
    przyjecie_ksef: str | None = None,
) -> int:
    """`przyjecie_ksef` = chwila z KSeF (`data_przyjecia_ksef`); domyślnie `data`. Zakup z KSeF dostaje plik XML
    z P_16 = 2 (bez metody kasowej), jak po pobraniu z KSeF."""
    przyjecie = przyjecie_ksef or data
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, status_walidacji_xsd
        ) VALUES (?, 'F/1', '1112223344', ?, '1122003017', ?, ?, ?, ?, ?, ?, ?, 'PLN', ?, 'ok')
        """,
        (nr_ksef, sprzedawca_nazwa, data, przyjecie, przyjecie, przyjecie, netto, vat,
         str(Decimal(netto) + Decimal(vat)), plik_xml_zakupu(conn, nr_ksef)),
    )
    conn.commit()
    return db.wymagany_lastrowid(cur)

def zasiej_obrot_roku_poprzedniego(conn: sqlite3.Connection, rok: int) -> None:
    """Sprzedaż opodatkowana 100 000 zł netto z datą w roku `rok - 1`, zapisana w rejestrze. Proporcja art. 90
    roku `rok` wynosi wtedy 100 %. Gdy rejestr ma już sprzedaż za `rok - 1`, nic nie dokłada."""
    if conn.execute("SELECT 1 FROM rejestr_vat_sprzedaz WHERE okres LIKE ?", (f"{rok - 1}-%",)).fetchone() is not None:
        return
    # Numer w formacie FV/RRRR/NR (schemat: UNIQUE (seria, rok, nr_w_roku)); NR 900 jest poza numerami,
    # które testy nadają ręcznie (1-3), więc nie zderza się z żadną fakturą testu.
    sprzedaz = _dodaj_fakture_sprzedazy(
        conn, numer=f"FV/{rok - 1}/900", pozycje=(("23", "100000.00", "23000.00"),), data=f"{rok - 1}-06-10"
    )
    rv.zasilanie_sprzedaz(conn, sprzedaz)

# --- sprzedaż ---

def test_zasilanie_sprzedaz_jedna_stawka(conn):
    faktura_id = _dodaj_fakture_sprzedazy(conn)
    rv_id = rv.zasilanie_sprzedaz(conn, faktura_id)

    conn.row_factory = sqlite3.Row
    wiersz = conn.execute("SELECT * FROM rejestr_vat_sprzedaz WHERE id = ?", (rv_id,)).fetchone()
    assert wiersz["okres"] == "2026-09"
    assert wiersz["nr_kontrahenta"] == "1111111111"
    assert wiersz["k_19"] == "1000.00"
    assert wiersz["k_20"] == "230.00"
    assert wiersz["k_10"] is None
    assert wiersz["off"] == 0

def test_zasilanie_sprzedaz_wielostawkowa_rozbija_kwoty(conn):
    faktura_id = _dodaj_fakture_sprzedazy(
        conn,
        pozycje=(("23", "1000.00", "230.00"), ("8", "500.00", "40.00"), ("zw", "100.00", "0.00")),
    )
    rv_id = rv.zasilanie_sprzedaz(conn, faktura_id)

    conn.row_factory = sqlite3.Row
    wiersz = conn.execute("SELECT * FROM rejestr_vat_sprzedaz WHERE id = ?", (rv_id,)).fetchone()
    assert wiersz["k_19"] == "1000.00"
    assert wiersz["k_20"] == "230.00"
    assert wiersz["k_17"] == "500.00"
    assert wiersz["k_18"] == "40.00"
    assert wiersz["k_10"] == "100.00"

_KOLUMNY_K = (
    "k_10", "k_11", "k_12", "k_13", "k_15", "k_16", "k_17", "k_18", "k_19", "k_20", "k_21", "k_22",
)


def zapisz_xml_sme(
    conn: sqlite3.Connection, faktura_id: int, tmp_path, *, numer: str, dzien: date, kwota: str
) -> None:
    """XML FA(3) faktury ze zwolnieniem SME (P_19C z numerem EX i państwem DE) pod `sciezka_xml`, tak jak
    po wystawieniu. Kraj nabywcy w bazie to DE, bo tak zapisuje się sprzedaż SME."""
    dane = DaneFaktury(
        jst=False, gv=False,
        numer=numer,
        data_wystawienia=dzien,
        data_sprzedazy=dzien,
        miejsce_wystawienia="Warszawa",
        sprzedawca=Podmiot(nip="1122003017", nazwa="Testowa", adres_l1="ul. A 1", adres_l2="00-001 A"),
        nabywca=Podmiot(nip="1111111111", nazwa="Nabywca", adres_l1="ul. B 2", adres_l2="00-002 B"),
        tryb_vat="zwolniony_113",
        zwolnienie_sme_kraj="DE",
        zwolnienie_sme_ex="PL123456EX",
        pozycje=(PozycjaFaktury(nazwa="Usluga", ilosc=Decimal("1"), jm="szt", cena_netto=Decimal(kwota), stawka_vat="zw"),),
    )
    xml = tmp_path / f"{numer.replace('/', '_')}.xml"
    xml.write_bytes(buduj_fa3(dane))
    conn.execute(
        "UPDATE faktura_sprzedazy SET sciezka_xml = ?, nabywca_kod_kraju = 'DE' WHERE id = ?",
        (str(xml), faktura_id),
    )
    conn.commit()


def test_zasilanie_sprzedaz_sme_nie_ma_zadnej_kolumny_k(conn, tmp_path):
    # Ręcznie: sprzedaż SME 5 000,00 zł netto do DE, zwolnienie z P_19C, VAT 0,00. Sprzedaż poza terytorium
    # kraju bez prawa do odliczenia (art. 86 ust. 8 pkt 1) nie ma kolumny JPK: ani K_10 (krajowa), ani K_11
    # (z prawem), ani K_21 (WDT). Wiersz zostaje w rejestrze, bez kwot.
    faktura_id = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("zw", "5000.00", "0.00"),))
    zapisz_xml_sme(conn, faktura_id, tmp_path, numer="FV/2026/1", dzien=date(2026, 9, 5), kwota="5000.00")

    rv_id = rv.zasilanie_sprzedaz(conn, faktura_id)

    conn.row_factory = sqlite3.Row
    wiersz = conn.execute("SELECT * FROM rejestr_vat_sprzedaz WHERE id = ?", (rv_id,)).fetchone()
    assert wiersz["faktura_sprzedazy_id"] == faktura_id
    for kolumna in _KOLUMNY_K:
        assert wiersz[kolumna] is None, kolumna


def test_zw_do_kraju_ue_bez_xml_odmawia_zamiast_k_10(conn):
    # Bez XML nie wiadomo, czy to SME. Sprzedaż do DE bez P_19C nie może trafić do K_10 (krajowej).
    faktura_id = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/3", pozycje=(("zw", "5000.00", "0.00"),))
    conn.execute("UPDATE faktura_sprzedazy SET nabywca_kod_kraju = 'DE' WHERE id = ?", (faktura_id,))
    conn.commit()

    with pytest.raises(VatJpkError, match="XML"):
        rv.zasilanie_sprzedaz(conn, faktura_id)
    assert conn.execute(
        "SELECT COUNT(*) FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", (faktura_id,)
    ).fetchone()[0] == 0


def test_zasilanie_sprzedaz_idempotentne(conn):
    faktura_id = _dodaj_fakture_sprzedazy(conn)
    id1 = rv.zasilanie_sprzedaz(conn, faktura_id)
    id2 = rv.zasilanie_sprzedaz(conn, faktura_id)
    assert id1 == id2
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_sprzedaz").fetchone()[0] == 1

def test_zasilanie_sprzedaz_robocza_odrzucona(conn):
    faktura_id = _dodaj_fakture_sprzedazy(conn, status="robocza")
    with pytest.raises(VatJpkError):
        rv.zasilanie_sprzedaz(conn, faktura_id)

def test_zasilanie_sprzedaz_offline_ustawia_flage_off(conn):
    faktura_id = _dodaj_fakture_sprzedazy(conn, status="offline", nr_ksef=None)
    rv_id = rv.zasilanie_sprzedaz(conn, faktura_id)
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute("SELECT * FROM rejestr_vat_sprzedaz WHERE id = ?", (rv_id,)).fetchone()
    assert wiersz["off"] == 1
    assert wiersz["nr_ksef"] is None

def test_zasilanie_sprzedaz_gtu_i_tp(conn):
    faktura_id = _dodaj_fakture_sprzedazy(conn)
    rv_id = rv.zasilanie_sprzedaz(conn, faktura_id, gtu=frozenset({"10"}), tp=True)
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute("SELECT * FROM rejestr_vat_sprzedaz WHERE id = ?", (rv_id,)).fetchone()
    assert wiersz["gtu_10"] == 1
    assert wiersz["gtu_01"] == 0
    assert wiersz["tp"] == 1

def test_zasilanie_sprzedaz_nieznany_gtu_odrzucone(conn):
    faktura_id = _dodaj_fakture_sprzedazy(conn)
    with pytest.raises(ValueError, match="GTU"):
        rv.zasilanie_sprzedaz(conn, faktura_id, gtu=frozenset({"99"}))

def test_kody_gtu_z_napisu_i_z_listy_dwucyfrowe_a_nieznany_to_odmowa():
    assert rv.kody_gtu(" 1, 12,") == frozenset({"01", "12"})
    assert rv.kody_gtu(["13", "06"]) == frozenset({"06", "13"})
    assert rv.kody_gtu("") == frozenset()
    with pytest.raises(ValueError, match="14"):
        rv.kody_gtu("12,14")

def test_zasilanie_sprzedaz_nieznana_faktura(conn):
    with pytest.raises(VatJpkError):
        rv.zasilanie_sprzedaz(conn, 999)

# --- zakup ---

def test_zasilanie_zakup_pelne_odliczenie(conn):
    faktura_id = _dodaj_fakture_zakupu(conn)
    rv_id = rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="pelne")
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute("SELECT * FROM rejestr_vat_zakup WHERE id = ?", (rv_id,)).fetchone()
    assert wiersz["k_42"] == "1000.00"
    assert wiersz["k_43"] == "230.00"
    assert wiersz["k_40"] is None
    assert wiersz["okres"] == "2026-09"

def test_zasilanie_zakup_z_innym_prawem_niz_wiersz_odmawia_i_nie_rusza_wiersza(conn):
    """Wiersz już istnieje z prawem 'pelne' (K_43 230). Ponowne zasilenie z 'brak' to odmowa,
    a wiersz zostaje taki, jaki był: dekret i JPK nie mogą liczyć z dwóch różnych wierszy."""
    faktura_id = _dodaj_fakture_zakupu(conn)
    rv_id = rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="pelne")
    with pytest.raises(VatJpkError, match="ma już wiersz rejestru VAT zakupu"):
        rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="brak")
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT prawo_do_odliczenia, k_43 FROM rejestr_vat_zakup WHERE id = ?", (rv_id,)
    ).fetchone()
    assert wiersz["prawo_do_odliczenia"] == "pelne"
    assert wiersz["k_43"] == "230.00"


def test_zasilanie_zakup_z_ta_sama_proporcja_zwraca_istniejacy_wiersz(conn):
    """Ta sama proporcja zapisana jako 0,5 i 0.50 to ten sam wiersz; inna proporcja to odmowa."""
    faktura_id = _dodaj_fakture_zakupu(conn)
    rv_id = rv.zasilanie_zakup(
        conn, faktura_id, prawo_do_odliczenia="czesciowe", proporcja=Decimal("0.5"), podstawa_czesciowego="art90"
    )
    assert (
        rv.zasilanie_zakup(
            conn, faktura_id, prawo_do_odliczenia="czesciowe", proporcja=Decimal("0.50"), podstawa_czesciowego="art90"
        )
        == rv_id
    )
    with pytest.raises(VatJpkError, match="ma już wiersz rejestru VAT zakupu"):
        rv.zasilanie_zakup(
            conn, faktura_id, prawo_do_odliczenia="czesciowe", proporcja=Decimal("0.4"), podstawa_czesciowego="art90"
        )


# Przykładowa faktura z KSeF: KSeF zapisał chwilę
# przyjęcia w UTC, a JPK_V7M odmówił `DataWplywu` z godziną.
_PRZYJECIE_BIK = "2026-11-04T06:57:34.088427+00:00"

@pytest.mark.parametrize(
    ("przyjecie", "data_wplywu", "okres"),
    [
        (_PRZYJECIE_BIK, "2026-11-04", "2026-11"),
        # 23:30 UTC 30.11 to 00:30 1.12 w Polsce: prawo do odliczenia od grudnia.
        ("2026-11-30T23:30:00+00:00", "2026-12-01", "2026-12"),
        # Czas letni: 22:30 UTC 31.08 to 00:30 1.09 w Polsce.
        ("2026-08-31T22:30:00+00:00", "2026-09-01", "2026-09"),
    ],
)
def test_zasilanie_zakup_z_ksef_zapisuje_dzien_wplywu_w_polsce(conn, przyjecie, data_wplywu, okres):
    faktura_id = _dodaj_fakture_zakupu(conn, data="2026-08-30", przyjecie_ksef=przyjecie)
    rv_id = rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="pelne")
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute("SELECT * FROM rejestr_vat_zakup WHERE id = ?", (rv_id,)).fetchone()
    assert wiersz["data_wplywu"] == data_wplywu
    assert wiersz["okres"] == okres

def test_zasilanie_zakup_srodek_trwaly_uzywa_k40_k41(conn):
    faktura_id = _dodaj_fakture_zakupu(conn)
    rv_id = rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="pelne", srodek_trwaly=True)
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute("SELECT * FROM rejestr_vat_zakup WHERE id = ?", (rv_id,)).fetchone()
    assert wiersz["k_40"] == "1000.00"
    assert wiersz["k_41"] == "230.00"
    assert wiersz["k_42"] is None

def test_zasilanie_zakup_czesciowe_odliczenie_mnozy_tylko_vat(conn):
    faktura_id = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00")
    rv_id = rv.zasilanie_zakup(
        conn, faktura_id, prawo_do_odliczenia="czesciowe", proporcja=Decimal("0.5"), podstawa_czesciowego="art90"
    )
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute("SELECT * FROM rejestr_vat_zakup WHERE id = ?", (rv_id,)).fetchone()
    assert wiersz["k_42"] == "1000.00"  # netto w pełnej wysokości
    assert wiersz["k_43"] == "115.00"  # 230.00 * 0.5

def test_zasilanie_zakup_brak_odliczenia_puste_kolumny_k(conn):
    faktura_id = _dodaj_fakture_zakupu(conn)
    rv_id = rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="brak")
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute("SELECT * FROM rejestr_vat_zakup WHERE id = ?", (rv_id,)).fetchone()
    assert wiersz["k_40"] is None
    assert wiersz["k_41"] is None
    assert wiersz["k_42"] is None
    assert wiersz["k_43"] is None
    assert wiersz["prawo_do_odliczenia"] == "brak"

def test_zasilanie_zakup_czesciowe_bez_proporcji_odrzucone(conn):
    faktura_id = _dodaj_fakture_zakupu(conn)
    with pytest.raises(ValueError, match="proporcja"):
        rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="czesciowe")


def test_zasilanie_zakup_czesciowe_bez_podstawy_odrzucone_przed_zapisem(conn):
    # Proporcja bez źródła nie idzie do korekty rocznej: program nie zgaduje, skąd wzięła się liczba.
    faktura_id = _dodaj_fakture_zakupu(conn)
    with pytest.raises(VatJpkError) as blad:
        rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="czesciowe", proporcja=Decimal("0.5"))
    assert blad.value.kod == "rejestr_vat.podstawa_brak"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zakup").fetchone()[0] == 0


def test_zasilanie_zakup_podstawa_przy_pelnym_prawie_odrzucona(conn):
    # Przy `pelne` dopuszczalne źródła to art. 90 i szacunek; `pojazd_86a` to źródło pojazdu i nadal odrzucone.
    faktura_id = _dodaj_fakture_zakupu(conn)
    with pytest.raises(VatJpkError) as blad:
        rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="pelne", podstawa_czesciowego="pojazd_86a")
    assert blad.value.kod == "rejestr_vat.podstawa_zla"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zakup").fetchone()[0] == 0

def test_zasilanie_zakup_proporcja_poza_zakresem_odrzucona(conn):
    faktura_id = _dodaj_fakture_zakupu(conn)
    with pytest.raises(ValueError):
        rv.zasilanie_zakup(
            conn, faktura_id, prawo_do_odliczenia="czesciowe", proporcja=Decimal("1.5")
        )

def test_zasilanie_zakup_idempotentne(conn):
    faktura_id = _dodaj_fakture_zakupu(conn)
    id1 = rv.zasilanie_zakup(conn, faktura_id)
    id2 = rv.zasilanie_zakup(conn, faktura_id)
    assert id1 == id2
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zakup").fetchone()[0] == 1


def test_zasilanie_zakup_po_stornie_poprawia_kwoty_po_zaliczce(conn):
    """Dekret bez zaliczki zapisał pełny VAT. Po stornie dekret z zaliczką niesie tylko różnicę.

    Dane fikcyjne, liczone ręcznie: netto 1000,00, VAT 230,00; zaliczka netto 200,00, VAT 46,00.
    Różnica: netto 800,00, VAT 184,00. Prawo się nie zmienia, więc sama zgodność prawa nie wystarcza:
    wiersz musi wziąć nowe K_42 i K_43, a nie zostawić starych."""
    faktura_id = _dodaj_fakture_zakupu(conn)
    id_wiersza = rv.zasilanie_zakup(conn, faktura_id)
    assert Decimal(conn.execute("SELECT k_43 FROM rejestr_vat_zakup").fetchone()[0]) == Decimal("230.00")

    id_po_poprawie = rv.zasilanie_zakup(
        conn,
        faktura_id,
        kwoty_pln=(Decimal("800.00"), Decimal("184.00")),
        po_stornie=True,
    )

    assert id_po_poprawie == id_wiersza
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zakup").fetchone()[0] == 1
    k_42, k_43 = conn.execute("SELECT k_42, k_43 FROM rejestr_vat_zakup").fetchone()
    assert (Decimal(k_42), Decimal(k_43)) == (Decimal("800.00"), Decimal("184.00"))


def test_zasilanie_zakup_zmiana_kwot_bez_storna_odmawia(conn):
    """Bez `po_stornie` inne kwoty niż w wierszu to odmowa: cicha zgoda zostawiłaby stary VAT w K_43.

    Dane jak w teście wyżej: wiersz 1000,00 i 230,00, nowe kwoty 800,00 i 184,00. Wiersz ma zostać bez zmian."""
    faktura_id = _dodaj_fakture_zakupu(conn)
    rv.zasilanie_zakup(conn, faktura_id)

    with pytest.raises(VatJpkError, match="Kwoty K_40 do K_43") as blad:
        rv.zasilanie_zakup(conn, faktura_id, kwoty_pln=(Decimal("800.00"), Decimal("184.00")))

    assert blad.value.kod == "rejestr_vat.sprzeczny_wiersz"
    k_43 = conn.execute("SELECT k_43 FROM rejestr_vat_zakup").fetchone()[0]
    assert Decimal(k_43) == Decimal("230.00")

def test_zasilanie_zakup_odfiltrowuje_sprzedawce_testowego(conn):
    faktura_id = _dodaj_fakture_zakupu(conn, sprzedawca_nazwa="Seed Test Sprzedawca")
    assert rv.zasilanie_zakup(conn, faktura_id) is None
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zakup").fetchone()[0] == 0

def _ustaw_daty(
    conn: sqlite3.Connection,
    faktura_id: int,
    *,
    data_wystawienia: str | None,
    data_sprzedazy: str | None,
) -> None:
    """Obie kolumny są NULLowalne od migracji 0004 (linie 21-22), a
    `_dodaj_fakture_sprzedazy` zawsze je wypełnia — stan bez daty bierze
    się z awarii albo z ręcznej naprawy bazy, więc odtwarzamy go
    UPDATE-em zamiast zmieniać helper."""
    conn.execute(
        "UPDATE faktura_sprzedazy SET data_wystawienia = ?, data_sprzedazy = ? "
        "WHERE id = ?",
        (data_wystawienia, data_sprzedazy, faktura_id),
    )
    conn.commit()

@pytest.mark.parametrize("data_sprzedazy", ["2026-09-05", None])
def test_zasilanie_sprzedaz_bez_daty_wystawienia_odmawia(conn, data_sprzedazy):
    """Straż stoi na WIERSZU, przed obiema linijkami liczącymi okres.

    Zbiór wejść wywracających to dokładnie `data_wystawienia IS NULL`,
    ale gdy `data_sprzedazy` też jest pusta, `TypeError` padał dwie
    linie wcześniej — z `date.fromisoformat(data_sprzedazy or
    data_wystawienia)`. Kto zabezpieczyłby tylko drugie wywołanie,
    dostałby ten sam błąd spod innego numeru linii i uznał, że
    naprawił. Dlatego oba podprzypadki są tu sparametryzowane."""
    faktura_id = _dodaj_fakture_sprzedazy(conn)
    _ustaw_daty(
        conn, faktura_id, data_wystawienia=None, data_sprzedazy=data_sprzedazy
    )

    with pytest.raises(VatJpkError) as blad:
        rv.zasilanie_sprzedaz(conn, faktura_id)

    assert "daty wystawienia" in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_sprzedaz").fetchone()[0] == 0

def test_zasilanie_sprzedaz_bez_daty_sprzedazy_nadal_dziala(conn):
    """Kontrola pozytywna, bez której straż mogłaby odmawiać zawsze:
    sama pusta `data_sprzedazy` jest legalna — okres liczy się wtedy
    z daty wystawienia."""
    faktura_id = _dodaj_fakture_sprzedazy(conn)
    _ustaw_daty(
        conn, faktura_id, data_wystawienia="2026-09-05", data_sprzedazy=None
    )

    wiersz_id = rv.zasilanie_sprzedaz(conn, faktura_id)

    assert wiersz_id is not None
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_sprzedaz").fetchone()[0] == 1


def _zakup_z_xml_metoda(conn: sqlite3.Connection, tmp_path, p16: str | None) -> int:
    """Zakup z KSeF, którego XML niesie `Adnotacje/P_16` = `p16` (albo nie niesie adnotacji, gdy `None`)."""
    from eliczydlo.faktury.odtworz import _NS

    adnotacje = f"<Adnotacje><P_16>{p16}</P_16></Adnotacje>" if p16 is not None else ""
    xml = tmp_path / "zakup.xml"
    xml.write_text(f'<Faktura xmlns="{_NS["f"]}"><Fa>{adnotacje}</Fa></Faktura>', encoding="utf-8")
    faktura_id = _dodaj_fakture_zakupu(conn)
    conn.execute("UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?", (str(xml), faktura_id))
    conn.commit()
    return faktura_id


def test_zakup_z_metoda_kasowa_w_xml_zapisuje_wiersz_kasowy(conn, tmp_path):
    """Sprzedawca na metodzie kasowej (P_16 = 1): wiersz idzie z `kasowa = 1` i nie jest odmawiany. Odliczenie
    wychodzi z zapłat (`podatki.vat_kasowy`), jak u nabywcy na metodzie kasowej. Bez poprawki zasilenie odmawia
    i nie zapisuje wiersza (test czerwony)."""
    faktura_id = _zakup_z_xml_metoda(conn, tmp_path, "1")
    rv_id = rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="pelne")
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute("SELECT * FROM rejestr_vat_zakup WHERE id = ?", (rv_id,)).fetchone()
    assert wiersz["kasowa"] == 1
    assert wiersz["k_42"] == "1000.00"
    assert wiersz["k_43"] == "230.00"


def test_zakup_z_ksef_bez_pliku_xml_odmawia_z_poleceniem(conn, tmp_path):
    """Zakup z KSeF bez pliku XML: bez P_16 nie wiadomo, czy odliczenie idzie z zapłaty, więc program nie zgaduje.
    Odmowa nazywa, co przywrócić, i nie zapisuje wiersza. Bez poprawki zasilenie wpisywało odliczenie."""
    faktura_id = _dodaj_fakture_zakupu(conn)
    conn.execute(
        "UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?", (str(tmp_path / "zniknal.xml"), faktura_id)
    )
    conn.commit()
    from eliczydlo.bledy import VatJpkError

    with pytest.raises(VatJpkError, match="nie ma pliku XML") as blad:
        rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="pelne")
    assert blad.value.kod == "faktury.zakup_bez_xml"
    assert "przywróć ten plik XML" in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zakup").fetchone()[0] == 0


def test_zakup_z_ksef_bez_pliku_xml_przy_braku_prawa_przechodzi(conn, tmp_path):
    """Przy 'brak' P_16 nie ma znaczenia (wiersz nie wchodzi do JPK), więc brak XML nie odmawia."""
    faktura_id = _dodaj_fakture_zakupu(conn)
    conn.execute(
        "UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?", (str(tmp_path / "zniknal.xml"), faktura_id)
    )
    conn.commit()
    assert rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="brak") is not None


def test_zakup_spoza_ksef_bez_xml_nie_odmawia(conn):
    """Zakup spoza KSeF nie ma XML z zasady (`sciezka_xml` pusta): brak pliku to nadal zwykłe odliczenie."""
    faktura_id = _dodaj_fakture_zakupu(conn)
    conn.execute(
        "UPDATE faktura_zakupu SET zrodlo = 'poza_ksef', sciezka_xml = '' WHERE id = ?", (faktura_id,)
    )
    conn.commit()
    assert rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="pelne") is not None


@pytest.mark.parametrize("p16", ["0", None])
def test_zakup_bez_metody_kasowej_w_xml_odlicza_pelny_vat(conn, tmp_path, p16):
    """P_16 = 0 albo brak adnotacji: zwykłe odliczenie. VAT 230,00 zł idzie w całości do K_43 (pozostałe)."""
    faktura_id = _zakup_z_xml_metoda(conn, tmp_path, p16)
    rv_id = rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="pelne")
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute("SELECT * FROM rejestr_vat_zakup WHERE id = ?", (rv_id,)).fetchone()
    assert wiersz["k_42"] == "1000.00"
    assert wiersz["k_43"] == "230.00"


def test_zakup_z_metoda_kasowa_przy_braku_prawa_zostaje_bez_kolumn_k(conn, tmp_path):
    """Przy 'brak' nie ma odliczenia, więc metoda kasowa sprzedawcy nie odmawia: K_40..K_43 puste."""
    faktura_id = _zakup_z_xml_metoda(conn, tmp_path, "1")
    rv_id = rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="brak")
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute("SELECT * FROM rejestr_vat_zakup WHERE id = ?", (rv_id,)).fetchone()
    assert wiersz["k_42"] is None
    assert wiersz["k_43"] is None


# --- data wykonania starego zakupu z KSeF (migracja 0121: w 0.1.0 kolumny nie było, więc NULL) ---


def _plik_fa_z_p6(conn: sqlite3.Connection, faktura_id: int, p6: str | None) -> None:
    """Podmienia plik zakupu na FA(3) z `P_6` (albo bez niego), tak jak zapisuje go pobieranie z KSeF."""
    katalog = Path(conn.execute("PRAGMA database_list").fetchone()[2]).parent
    sciezka = katalog / f"p6-{faktura_id}.xml"
    p_6 = f"<P_6>{p6}</P_6>" if p6 is not None else ""
    sciezka.write_text(f'<Faktura xmlns="{_NS["f"]}"><Fa>{p_6}</Fa></Faktura>', encoding="utf-8")
    conn.execute("UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?", (str(sciezka), faktura_id))
    conn.commit()


def test_stary_zakup_z_p6_przed_wystawieniem_liczy_kurs_z_dnia_wykonania(conn):
    # Ręcznie: wystawienie 10.03.2027 (środa), P_6 5.03.2027 (piątek). Kurs VAT z dnia roboczego przed P_6, czyli
    # 4.03.2027 (czwartek). Kurs PIT z dnia przed wystawieniem, czyli 9.03.2027 (wtorek). Dni są różne, więc VAT
    # potrzebuje własnego kursu. Bez P_6 dzień VAT byłby 9.03 i kurs VAT by nie był potrzebny.
    faktura_id = _dodaj_fakture_zakupu(conn, data="2027-03-10", przyjecie_ksef="2027-03-10")
    _plik_fa_z_p6(conn, faktura_id, "2027-03-05")

    assert rv.data_wykonania_zakupu(conn, faktura_id) == date(2027, 3, 5)
    assert rv.dni_kursu_vat_zakupu(date(2027, 3, 10), date(2027, 3, 5), None).dzien_tabeli_vat == date(2027, 3, 4)
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute("SELECT * FROM faktura_zakupu WHERE id = ?", (faktura_id,)).fetchone()
    assert rv.kurs_vat_brakuje(conn, wiersz) is True


def test_stary_zakup_z_p6_w_pozniejszym_miesiacu_daje_pozniejszy_okres(conn):
    # Ręcznie: wpływ 10.03.2027, wykonanie 6.04.2027. Okres odliczenia to późniejszy z miesiąca wpływu i miesiąca
    # wykonania (art. 86 ust. 10 i 10b pkt 1 ustawy o VAT), czyli kwiecień 2027. Bez P_6 byłby marzec.
    faktura_id = _dodaj_fakture_zakupu(conn, data="2027-03-10", przyjecie_ksef="2027-03-10")
    _plik_fa_z_p6(conn, faktura_id, "2027-04-06")

    assert rv.okres_odliczenia_zakupu(conn, faktura_id) == "2027-04"


def test_zakup_bez_pliku_odmawia_zamiast_daty_wystawienia(conn, tmp_path):
    faktura_id = _dodaj_fakture_zakupu(conn, data="2027-03-10", przyjecie_ksef="2027-03-10")
    conn.execute(
        "UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?", (str(tmp_path / "nie-ma.xml"), faktura_id)
    )
    conn.commit()

    with pytest.raises(ZakupXmlError) as blad:
        rv.data_wykonania_zakupu(conn, faktura_id)
    assert blad.value.kod == "faktury.zakup_bez_xml"

    with pytest.raises(ZakupXmlError):
        rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="pelne")
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zakup").fetchone()[0] == 0


def test_zakup_z_nieczytelnym_xml_odmawia(conn, tmp_path):
    faktura_id = _dodaj_fakture_zakupu(conn, data="2027-03-10", przyjecie_ksef="2027-03-10")
    zly = tmp_path / "zly.xml"
    zly.write_bytes(b"to nie jest xml")
    conn.execute("UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?", (str(zly), faktura_id))
    conn.commit()

    with pytest.raises(ZakupXmlError) as blad:
        rv.data_wykonania_zakupu(conn, faktura_id)
    assert blad.value.kod == "faktury.zakup_xml_nieczytelny"


def test_zakup_z_xml_bez_p6_bierze_date_wystawienia(conn):
    faktura_id = _dodaj_fakture_zakupu(conn, data="2027-03-10", przyjecie_ksef="2027-03-10")
    _plik_fa_z_p6(conn, faktura_id, None)

    assert rv.data_wykonania_zakupu(conn, faktura_id) == date(2027, 3, 10)


def _zloz_jpk_v7k_recznie(conn, okres: str) -> None:
    """Złożony JPK_V7K za `okres` odnotowany ręcznie (kanał `jpk_v7k`, jak w migracji 0081). Plik za ostatni miesiąc
    kwartału niesie deklarację kwartalną za cały kwartał."""
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('jpk_v7k', 'JPK_V7K', ?, '2027-04-25', 'przyjete', 'recznie')",
        (okres,),
    )
    conn.commit()


def _zloz_jpk_recznie(conn, okres: str) -> None:
    """Złożony JPK_V7M za `okres`, tak jak odnotowuje go ręczne złożenie (kanał `inny`, status `przyjete`)."""
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('inny', 'JPK_V7M', ?, '2027-04-20', 'przyjete', 'recznie')",
        (okres,),
    )
    conn.commit()


def test_p6_w_zlozonym_okresie_wplywu_dostaje_zdanie_o_okresie_vat(conn):
    # Ręcznie: wpływ 10.03.2027 (śr), wykonanie 5.03.2027 (pt). Okres odliczenia to max(wpływ, wykonanie), czyli
    # marzec 2027. JPK_V7M za marzec złożony, więc wiersz nie wchodzi do złożonego pliku: program mówi o tym wprost.
    faktura_id = _dodaj_fakture_zakupu(conn, data="2027-03-10", przyjecie_ksef="2027-03-10")
    _plik_fa_z_p6(conn, faktura_id, "2027-03-05")
    _zloz_jpk_recznie(conn, "2027-03")

    assert rv.okres_odliczenia_zakupu(conn, faktura_id) == "2027-03"
    zdanie = rv.ostrzezenie_okresu_zakupu(conn, faktura_id, wysylka_z_programu=True)
    assert zdanie is not None
    assert "2027-03" in zdanie
    assert "jpk v7m --okres 2027-03" in zdanie
    assert "jpk wyslij --okres 2027-03" in zdanie
    assert "jpk v7k --okres 2027-03" in zdanie
    assert "jpk wyslij-v7k --okres 2027-03" in zdanie


def test_zakup_bez_odliczenia_w_zlozonym_okresie_nie_dostaje_zdania(conn):
    # Ten sam układ co wyżej (wpływ 10.03.2027, JPK_V7M za marzec złożony), ale wiersz ma prawo `brak`:
    # do JPK nie wchodzi, więc nie ma czego korygować.
    faktura_id = _dodaj_fakture_zakupu(conn, data="2027-03-10", przyjecie_ksef="2027-03-10")
    _plik_fa_z_p6(conn, faktura_id, "2027-03-05")
    rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="brak")
    _zloz_jpk_recznie(conn, "2027-03")

    assert rv.ostrzezenie_okresu_zakupu(conn, faktura_id, wysylka_z_programu=True) is None


def _zakup_kasowy_z_xml(conn: sqlite3.Connection, data: str) -> int:
    """Zakup od dostawcy na metodzie kasowej: `P_16` = 1 w XML, więc wiersz rejestru dostaje `kasowa = 1`."""
    faktura_id = _dodaj_fakture_zakupu(conn, data=data, przyjecie_ksef=data)
    conn.execute(
        "UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?",
        (plik_xml_zakupu(conn, f"kasowy-{faktura_id}", p16="1"), faktura_id),
    )
    conn.commit()
    return faktura_id


def test_zdanie_bez_wysylki_z_programu_nie_obiecuje_jpk_wyslij(conn):
    # Ręcznie: wpływ 10.03.2027, wykonanie 5.03.2027, okres marzec 2027. JPK_V7M za marzec złożony. Spółka nie wysyła
    # z programu, więc zdanie podaje tylko pliki do podpisania i wysłania poza programem, bez `jpk wyslij`.
    faktura_id = _dodaj_fakture_zakupu(conn, data="2027-03-10", przyjecie_ksef="2027-03-10")
    _plik_fa_z_p6(conn, faktura_id, "2027-03-05")
    rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="pelne")
    _zloz_jpk_recznie(conn, "2027-03")

    zdanie = rv.ostrzezenie_okresu_zakupu(conn, faktura_id, wysylka_z_programu=False)
    assert zdanie is not None
    assert "jpk v7m --okres 2027-03" in zdanie
    assert "jpk v7k --okres 2027-03" in zdanie
    assert "jpk wyslij" not in zdanie
    assert "poza programem" in zdanie


def test_kasowy_zakup_ostrzega_okresem_zaplaty_a_nie_wplywu(conn):
    # Ręcznie: wpływ 10.02.2027 (okres 2027-02), zapłata gotówką 1230,00 zł 20.03.2027 (okres 2027-03). Wiersz kasowy
    # wchodzi do JPK w okresie zapłaty. JPK za luty złożony, za marzec nie: zdania nie ma, mimo zamkniętego wpływu.
    faktura_id = _zakup_kasowy_z_xml(conn, "2027-02-10")
    rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="pelne")
    conn.execute(
        "INSERT INTO vat_kasowy_zaplata_zakup (faktura_zakupu_id, data_zaplaty, kwota_brutto) "
        "VALUES (?, '2027-03-20', '1230.00')",
        (faktura_id,),
    )
    conn.commit()
    _zloz_jpk_recznie(conn, "2027-02")

    assert conn.execute(
        "SELECT kasowa FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (faktura_id,)
    ).fetchone()[0] == 1
    assert rv.ostrzezenie_okresu_zakupu(conn, faktura_id, wysylka_z_programu=True) is None


def test_kasowy_zakup_wskazuje_okres_zaplaty_gdy_jpk_za_niego_zlozony(conn):
    # Ten sam wiersz (wpływ luty 2027, zapłata 20.03.2027), ale złożony JPK za marzec: zdanie wskazuje marzec. Luty nie
    # pada, bo wiersz kasowy nie wchodzi okresem wpływu.
    faktura_id = _zakup_kasowy_z_xml(conn, "2027-02-10")
    rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="pelne")
    conn.execute(
        "INSERT INTO vat_kasowy_zaplata_zakup (faktura_zakupu_id, data_zaplaty, kwota_brutto) "
        "VALUES (?, '2027-03-20', '1230.00')",
        (faktura_id,),
    )
    conn.commit()
    _zloz_jpk_recznie(conn, "2027-03")

    zdanie = rv.ostrzezenie_okresu_zakupu(conn, faktura_id, wysylka_z_programu=True)
    assert zdanie is not None
    assert "2027-03" in zdanie
    assert "2027-02" not in zdanie
    assert "jpk v7m --okres 2027-03" in zdanie
    assert "jpk wyslij --okres 2027-03" in zdanie


def test_kasowy_zakup_bez_zaplaty_nie_ostrzega_o_okresie_wplywu(conn):
    # Wpływ 10.02.2027, JPK za luty złożony, zapłaty jeszcze nie ma: wiersz wejdzie do JPK dopiero w okresie zapłaty,
    # więc zamkniętego okresu do wskazania nie ma.
    faktura_id = _zakup_kasowy_z_xml(conn, "2027-02-10")
    rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="pelne")
    _zloz_jpk_recznie(conn, "2027-02")

    assert rv.ostrzezenie_okresu_zakupu(conn, faktura_id, wysylka_z_programu=True) is None


def _zakup_kasowy(
    conn: sqlite3.Connection, *, nr_ksef: str, data: str, netto: str, vat: str, nr_korygowanej: str | None = None
) -> int:
    """Zakup od dostawcy na metodzie kasowej: `P_16` = 1 w XML, więc wiersz rejestru dostaje `kasowa = 1`. Korekta
    wskazuje `nr_korygowanej` w `DaneFaKorygowanej`, tak jak zapisuje ją pobieranie z KSeF; zwykły zakup bierze
    wspólny pomocnik `plik_xml_zakupu`."""
    faktura_id = _dodaj_fakture_zakupu(conn, nr_ksef=nr_ksef, netto=netto, vat=vat, data=data, przyjecie_ksef=data)
    if nr_korygowanej is None:
        sciezka = plik_xml_zakupu(conn, f"kasowy-{nr_ksef}", p16="1")
    else:
        sciezka = str(Path(conn.execute("PRAGMA database_list").fetchone()[2]).parent / f"kasowy-{nr_ksef}.xml")
        Path(sciezka).write_text(
            f'<Faktura xmlns="{_NS["f"]}"><Fa><DaneFaKorygowanej>'
            f"<NrKSeFFaKorygowanej>{nr_korygowanej}</NrKSeFFaKorygowanej></DaneFaKorygowanej>"
            "<Adnotacje><P_16>1</P_16></Adnotacje></Fa></Faktura>",
            encoding="utf-8",
        )
    conn.execute("UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?", (sciezka, faktura_id))
    conn.commit()
    return faktura_id


def _korekta_kasowa_z_zaplata(conn: sqlite3.Connection) -> tuple[int, int]:
    """Oryginał 1000,00 + 230,00 zł na metodzie kasowej, wpływ 10.02.2027, zapłacony w całości 10.02.2027 (1230,00 zł),
    i korekta -100,00 + -23,00 zł (brutto -123,00 zł), wpływ 10.03.2027, okres wiersza 2027-03. Zwraca (oryginal, korekta)."""
    oryginal = _zakup_kasowy(conn, nr_ksef="ORYG-KAS", data="2027-02-10", netto="1000.00", vat="230.00")
    rv.zasilanie_zakup(conn, oryginal, prawo_do_odliczenia="pelne")
    conn.execute(
        "INSERT INTO vat_kasowy_zaplata_zakup (faktura_zakupu_id, data_zaplaty, kwota_brutto) "
        "VALUES (?, '2027-02-10', '1230.00')",
        (oryginal,),
    )
    conn.commit()
    korekta = _zakup_kasowy(
        conn, nr_ksef="KOR-KAS", data="2027-03-10", netto="-100.00", vat="-23.00", nr_korygowanej="ORYG-KAS"
    )
    rv.zasilanie_zakup(conn, korekta, prawo_do_odliczenia="pelne")
    return oryginal, korekta


def test_kasowa_korekta_ostrzega_okresem_zaplaty_faktury_pierwotnej(conn):
    # Reęcznie: po korekcie do zapłaty zostaje 1230,00 - 123,00 = 1107,00 zł. Zapłacono 1230,00 zł, więc w marcu
    # zmniejszenie to min(123,00; 1230,00 - 1107,00) = 123,00 zł. Korekta wchodzi do JPK za marzec, więc złożony marzec daje zdanie.
    _, korekta = _korekta_kasowa_z_zaplata(conn)
    assert tuple(
        conn.execute("SELECT kasowa, okres FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (korekta,)).fetchone()
    ) == (1, "2027-03")
    assert rv.ostrzezenie_okresu_zakupu(conn, korekta, wysylka_z_programu=True) is None

    _zloz_jpk_recznie(conn, "2027-03")

    zdanie = rv.ostrzezenie_okresu_zakupu(conn, korekta, wysylka_z_programu=True)
    assert zdanie is not None
    assert "2027-03" in zdanie
    assert "jpk v7m --okres 2027-03" in zdanie
    assert "jpk wyslij --okres 2027-03" in zdanie
    # Korekta nie wchodzi okresem zapłaty: w lutym, gdy zapłacono oryginał, nic nie zmniejsza odliczenia.
    assert zdanie.startswith("Korekta zakupu na metodzie kasowej zmniejsza odliczenie nie wcześniej niż w okresie jej")
    assert "wchodzi do JPK w okresie zapłaty" not in zdanie
    assert "2027-02" not in zdanie


def test_kasowa_korekta_nie_ostrzega_za_okres_przed_jej_wplywem(conn):
    # Ten sam układ, ale złożony JPK tylko za luty (okres zapłaty oryginału). Korekta nie zmniejsza odliczenia w lutym,
    # bo zmniejszenie zaczyna się od jej okresu, więc w lutym nie ma czego wskazać i zdanie nie powstaje.
    _, korekta = _korekta_kasowa_z_zaplata(conn)
    _zloz_jpk_recznie(conn, "2027-02")

    assert rv.ostrzezenie_okresu_zakupu(conn, korekta, wysylka_z_programu=True) is None


def test_kasowy_zakup_podaje_kazdy_zamkniety_okres_zaplaty(conn):
    # Reęcznie: zakup 1000,00 + 230,00 zł (brutto 1230,00 zł), wpływ 10.02.2027 (okres 2027-02). Zapłaty po 615,00 zł:
    # 10.03.2027 (marzec) i 10.04.2027 (kwiecień). Oba JPK złożone: zdanie wymienia oba okresy, każdy z własnymi poleceniami.
    faktura_id = _zakup_kasowy(conn, nr_ksef="KAS-DWA", data="2027-02-10", netto="1000.00", vat="230.00")
    rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="pelne")
    for data in ("2027-03-10", "2027-04-10"):
        conn.execute(
            "INSERT INTO vat_kasowy_zaplata_zakup (faktura_zakupu_id, data_zaplaty, kwota_brutto) VALUES (?, ?, '615.00')",
            (faktura_id, data),
        )
    conn.commit()
    _zloz_jpk_recznie(conn, "2027-03")
    _zloz_jpk_recznie(conn, "2027-04")

    zdanie = rv.ostrzezenie_okresu_zakupu(conn, faktura_id, wysylka_z_programu=True)
    assert zdanie is not None
    assert "jpk v7m --okres 2027-03" in zdanie and "jpk wyslij --okres 2027-03" in zdanie
    assert "jpk v7m --okres 2027-04" in zdanie and "jpk wyslij --okres 2027-04" in zdanie


def test_kwartalny_zakup_podaje_plik_z_deklaracja_gdy_jest_zlozony(conn):
    # Ręcznie: wpływ 10.01.2027 (okres 2027-01), wiersz `pelne`, bez zapłat. JPK_V7K za marzec (ostatni miesiąc kwartału)
    # złożony: niesie deklarację za styczeń-marzec i obejmuje styczeń. Zdanie podaje plik za styczeń i plik za marzec.
    faktura_id = _dodaj_fakture_zakupu(conn, data="2027-01-10", przyjecie_ksef="2027-01-10")
    rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="pelne")
    _zloz_jpk_v7k_recznie(conn, "2027-03")

    zdanie = rv.ostrzezenie_okresu_zakupu(conn, faktura_id, wysylka_z_programu=True)
    assert zdanie is not None
    assert "jpk v7k --okres 2027-01" in zdanie
    assert "jpk v7k --okres 2027-03" in zdanie and "jpk wyslij-v7k --okres 2027-03" in zdanie


def test_kwartalny_zakup_bez_zlozonego_pliku_za_kwartal_nie_podaje_deklaracji(conn):
    # Ręcznie: ten sam wpływ 10.01.2027, a złożony tylko JPK_V7M za styczeń. Plik za marzec nie jest złożony, więc
    # deklaracja kwartalna nie jest jeszcze w urzędzie i zdanie jej nie wymienia.
    faktura_id = _dodaj_fakture_zakupu(conn, data="2027-01-10", przyjecie_ksef="2027-01-10")
    rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="pelne")
    _zloz_jpk_recznie(conn, "2027-01")

    zdanie = rv.ostrzezenie_okresu_zakupu(conn, faktura_id, wysylka_z_programu=True)
    assert zdanie is not None
    assert "2027-01" in zdanie
    assert "2027-03" not in zdanie


def test_v7m_za_marzec_i_kwiecien_nie_daje_dopisku_o_deklaracji(conn):
    # Ręcznie: wpływ 10.01.2027 (okres 2027-01), wiersz `pelne`, bez zapłat. Złożone JPK_V7M za marzec i kwiecień, a plik
    # V7K za marzec nie jest złożony. Plik V7M nie niesie deklaracji kwartalnej, więc zdanie nie wspomina o niej ani
    # o plikach za marzec i kwiecień.
    faktura_id = _dodaj_fakture_zakupu(conn, data="2027-01-10", przyjecie_ksef="2027-01-10")
    rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="pelne")
    _zloz_jpk_recznie(conn, "2027-03")
    _zloz_jpk_recznie(conn, "2027-04")

    zdanie = rv.ostrzezenie_okresu_zakupu(conn, faktura_id, wysylka_z_programu=True)
    assert zdanie is not None
    assert "2027-01" in zdanie
    assert "Przy rozliczeniu kwartalnym" not in zdanie
    assert "2027-03" not in zdanie and "2027-04" not in zdanie


def test_v7k_za_grudzien_daje_dopisek_przez_granice_roku(conn):
    # Ręcznie: wpływ 10.11.2026 (okres 2026-11), wiersz `pelne`. Złożony JPK_V7K za grudzień 2026 (ostatni miesiąc
    # kwartału październik-grudzień) niesie deklarację za ten kwartał, więc zdanie o listopadzie dopisuje grudzień 2026.
    faktura_id = _dodaj_fakture_zakupu(conn, data="2026-11-10", przyjecie_ksef="2026-11-10")
    rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="pelne")
    _zloz_jpk_v7k_recznie(conn, "2026-12")

    zdanie = rv.ostrzezenie_okresu_zakupu(conn, faktura_id, wysylka_z_programu=True)
    assert zdanie is not None
    assert "2026-11" in zdanie
    assert "deklaracja jest w pliku za 2026-12" in zdanie
    assert "jpk v7k --okres 2026-12" in zdanie and "jpk wyslij-v7k --okres 2026-12" in zdanie


def test_proba_v7k_bez_wyniku_daje_dopisek_o_deklaracji_tylko_w_prodzie(conn):
    # Ręcznie: wpływ 10.01.2027 (okres 2027-01), wiersz `pelne`, bez zapłat. Plik JPK_V7K za marzec (ostatni miesiąc
    # kwartału) wysłany na produkcję bez wyniku: wiersz deklaracji i próba prod bez `zakonczono_ts`. Taka próba zamyka
    # styczeń (`wysylka_w_drodze_od`), a plik za marzec niesie deklarację, więc zdanie dopisuje go do korekty.
    faktura_id = _dodaj_fakture_zakupu(conn, data="2027-01-10", przyjecie_ksef="2027-01-10")
    rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="pelne")
    conn.execute(
        "INSERT INTO jpk_v7k_deklaracja (okres, z_deklaracja, sciezka_xml) "
        "VALUES ('2027-03', 1, 'JPK_V7K_2027-03.xml')"
    )
    conn.execute(
        "INSERT INTO proba_wysylki_jpk_v7k (okres, srodowisko, tryb_autoryzacji) "
        "VALUES ('2027-03', 'prod', 'dane_autoryzujace')"
    )
    conn.commit()

    zdanie = rv.ostrzezenie_okresu_zakupu(conn, faktura_id, wysylka_z_programu=True)
    assert zdanie is not None
    assert "deklaracja jest w pliku za 2027-03" in zdanie
    assert "`jpk v7k --okres 2027-03` i `jpk wyslij-v7k --okres 2027-03`" in zdanie

    # Ta sama próba na środowisku test nie zamyka okresu zakupu i nie niesie deklaracji. Styczeń zamyka tu złożony V7M,
    # więc zdanie powstaje, ale bez dopisku o deklaracji.
    conn.execute("UPDATE proba_wysylki_jpk_v7k SET srodowisko = 'test' WHERE okres = '2027-03'")
    conn.commit()
    _zloz_jpk_recznie(conn, "2027-01")

    zdanie = rv.ostrzezenie_okresu_zakupu(conn, faktura_id, wysylka_z_programu=True)
    assert zdanie is not None
    assert "deklaracja" not in zdanie
    assert "2027-03" not in zdanie


def test_dwa_kwartaly_naraz_daja_dwa_pliki_deklaracji(conn):
    # Ręcznie: zakup 1000,00 + 230,00 zł (brutto 1230,00 zł) na metodzie kasowej, wpływ 10.02.2027 (okres 2027-02).
    # Zapłaty po 615,00 zł: 15.02.2027 (luty) i 10.05.2027 (maj). Złożone JPK_V7K za marzec i czerwiec: każdy niesie
    # deklarację swojego kwartału, więc zdanie wymienia oba pliki, a luty i maj są zamknięte przez nie.
    faktura_id = _zakup_kasowy(conn, nr_ksef="KAS-DWA-KW", data="2027-02-10", netto="1000.00", vat="230.00")
    rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="pelne")
    for data in ("2027-02-15", "2027-05-10"):
        conn.execute(
            "INSERT INTO vat_kasowy_zaplata_zakup (faktura_zakupu_id, data_zaplaty, kwota_brutto) VALUES (?, ?, '615.00')",
            (faktura_id, data),
        )
    conn.commit()
    _zloz_jpk_v7k_recznie(conn, "2027-03")
    _zloz_jpk_v7k_recznie(conn, "2027-06")

    zdanie = rv.ostrzezenie_okresu_zakupu(conn, faktura_id, wysylka_z_programu=True)
    assert zdanie is not None
    assert "JPK za 2027-02 i 2027-05 albo późniejsze" in zdanie
    assert "deklaracje są w plikach za 2027-03 i 2027-06" in zdanie
    assert "jpk v7k --okres 2027-03" in zdanie and "jpk v7k --okres 2027-06" in zdanie


def test_kasowy_zakup_z_pozniejszym_plikiem_mowi_albo_pozniejsze(conn):
    # Ręcznie: zakup 1000,00 + 230,00 zł (brutto 1230,00 zł), wpływ 10.02.2027. Zapłaty po 615,00 zł: 10.03.2027 (marzec)
    # i 10.04.2027 (kwiecień). Złożony tylko JPK za kwiecień. Marzec jest zamknięty, bo późniejszy plik go niesie, więc
    # zdanie mówi „albo późniejsze”, a nie że oba pliki są już złożone.
    faktura_id = _zakup_kasowy(conn, nr_ksef="KAS-PO", data="2027-02-10", netto="1000.00", vat="230.00")
    rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="pelne")
    for data in ("2027-03-10", "2027-04-10"):
        conn.execute(
            "INSERT INTO vat_kasowy_zaplata_zakup (faktura_zakupu_id, data_zaplaty, kwota_brutto) VALUES (?, ?, '615.00')",
            (faktura_id, data),
        )
    conn.commit()
    _zloz_jpk_recznie(conn, "2027-04")

    zdanie = rv.ostrzezenie_okresu_zakupu(conn, faktura_id, wysylka_z_programu=True)
    assert zdanie is not None
    assert "JPK za 2027-03 i 2027-04 albo późniejsze są już złożone albo wysłane bez wyniku" in zdanie
    assert "jpk v7m --okres 2027-03" in zdanie and "jpk v7m --okres 2027-04" in zdanie


def test_kasowa_korekta_podaje_tylko_okres_zaplaty_pierwotnej_z_realnym_zmniejszeniem(conn):
    # Ręcznie: oryginał 1000,00 + 230,00 zł na metodzie kasowej, wpływ 10.02.2027, zapłata 1230,00 zł 10.04.2027.
    # Korekta -100,00 - 23,00 zł (brutto -123,00 zł), wpływ 10.03.2027, okres 2027-03. W marcu nic nie zapłacono, więc
    # zmniejszenie w marcu to 0,00 zł. W kwietniu zapłacono 1230,00 zł, po korekcie do zapłaty zostaje 1107,00 zł, więc
    # zmniejszenie to min(123,00; 1230,00 - 1107,00) = 123,00 zł. Złożone JPK za marzec i kwiecień: zdanie wymienia kwiecień.
    oryginal = _zakup_kasowy(conn, nr_ksef="ORYG-APR", data="2027-02-10", netto="1000.00", vat="230.00")
    rv.zasilanie_zakup(conn, oryginal, prawo_do_odliczenia="pelne")
    conn.execute(
        "INSERT INTO vat_kasowy_zaplata_zakup (faktura_zakupu_id, data_zaplaty, kwota_brutto) "
        "VALUES (?, '2027-04-10', '1230.00')",
        (oryginal,),
    )
    conn.commit()
    korekta = _zakup_kasowy(
        conn, nr_ksef="KOR-APR", data="2027-03-10", netto="-100.00", vat="-23.00", nr_korygowanej="ORYG-APR"
    )
    rv.zasilanie_zakup(conn, korekta, prawo_do_odliczenia="pelne")
    _zloz_jpk_recznie(conn, "2027-03")
    _zloz_jpk_recznie(conn, "2027-04")

    zdanie = rv.ostrzezenie_okresu_zakupu(conn, korekta, wysylka_z_programu=True)
    assert zdanie is not None
    assert "jpk v7m --okres 2027-04" in zdanie and "jpk wyslij --okres 2027-04" in zdanie
    assert "2027-03" not in zdanie
    assert "i tylko o tyle, o ile odliczono już więcej, niż wynosi należność po korekcie" in zdanie


def test_kasowa_korekta_z_wlasna_zaplata_mowi_zamiast_wyjatku(conn):
    # Oryginal 1230,00 zł na metodzie kasowej, wpływ 10.02.2027, bez zapłaty. Korekta -123,00 zł, wpływ 10.03.2027, a jej
    # własna zapłata 123,00 zł (20.03.2027). Korekta nie rozkłada zapłat, więc JPK za marzec nie powstanie z programu: zdanie
    # mówi to zamiast przerywać ostrzeżenie. Oryginal bez zapłaty nie dodaje okresów, więc zostaje sam marzec.
    oryginal = _zakup_kasowy(conn, nr_ksef="ORYG-WL", data="2027-02-10", netto="1000.00", vat="230.00")
    rv.zasilanie_zakup(conn, oryginal, prawo_do_odliczenia="pelne")
    korekta = _zakup_kasowy(
        conn, nr_ksef="KOR-WL", data="2027-03-10", netto="-100.00", vat="-23.00", nr_korygowanej="ORYG-WL"
    )
    rv.zasilanie_zakup(conn, korekta, prawo_do_odliczenia="pelne")
    conn.execute(
        "INSERT INTO vat_kasowy_zaplata_zakup (faktura_zakupu_id, data_zaplaty, kwota_brutto) "
        "VALUES (?, '2027-03-20', '123.00')",
        (korekta,),
    )
    conn.commit()
    _zloz_jpk_recznie(conn, "2027-03")

    zdanie = rv.ostrzezenie_okresu_zakupu(conn, korekta, wysylka_z_programu=True)
    assert zdanie is not None
    assert zdanie.startswith("JPK za 2027-03 nie powstanie")
    assert "ma zapłaty" in zdanie


def test_p6_w_otwartym_okresie_nie_dostaje_zdania(conn):
    # Ręcznie: wpływ 10.03.2027, wykonanie 5.03.2027, okres marzec 2027, żadnego złożenia nie ma: brak zdania.
    faktura_id = _dodaj_fakture_zakupu(conn, data="2027-03-10", przyjecie_ksef="2027-03-10")
    _plik_fa_z_p6(conn, faktura_id, "2027-03-05")

    assert rv.ostrzezenie_okresu_zakupu(conn, faktura_id, wysylka_z_programu=True) is None


def test_odmowa_po_utrwaleniu_cofa_date_wykonania_i_dziennik(conn):
    # Wiersz z prawem `brak` powstaje bez odczytu XML (P_16 nie jest potrzebny), więc datę z P_6 nie utrwala. Potem
    # zasilanie z `pelne` trafia w sprzeczny wiersz i odmawia, już po utrwaleniu w tej samej transakcji. Ręcznie: data z
    # P_6 5.03.2027 nie może zostać w bazie po odmowie, a dziennik nie ma wpisu.
    faktura_id = _dodaj_fakture_zakupu(conn, data="2027-03-10", przyjecie_ksef="2027-03-10")
    _plik_fa_z_p6(conn, faktura_id, "2027-03-05")
    rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="brak")
    conn.execute("UPDATE faktura_zakupu SET data_wykonania = NULL WHERE id = ?", (faktura_id,))
    conn.execute("DELETE FROM dziennik_zdarzen WHERE operacja = 'zakup_data_wykonania_z_xml'")
    conn.commit()

    with pytest.raises(VatJpkError):
        rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="pelne")

    # Utrwalenie w tej transakcji zapisało datę i dziennik, a odmowa w bloku cofnęła jedno i drugie.
    assert conn.execute("SELECT data_wykonania FROM faktura_zakupu WHERE id = ?", (faktura_id,)).fetchone()[0] is None
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'zakup_data_wykonania_z_xml'"
    ).fetchone()[0] == 0


def test_zasilanie_utrwala_date_wykonania_z_xml_przed_zapisem(conn):
    faktura_id = _dodaj_fakture_zakupu(conn, data="2027-03-10", przyjecie_ksef="2027-03-10")
    _plik_fa_z_p6(conn, faktura_id, "2027-03-05")

    rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="pelne")

    assert conn.execute("SELECT data_wykonania FROM faktura_zakupu WHERE id = ?", (faktura_id,)).fetchone()[0] == "2027-03-05"
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'zakup_data_wykonania_z_xml'"
    ).fetchone()[0] == 1


def test_kwota_wiersza_zwyklej_faktury_zakupu_pyta_baze_najwyzej_dwa_razy(conn):
    # Zwykła faktura zakupu, brutto 1000,00 + 230,00 = 1230,00 zł. Bez VAT RR wynik to brutto z wiersza faktury.
    # Zapytań ma być najwyżej dwa: jedno o VAT RR i jedno o brutto. Kod sprzed poprawki pyta o VAT RR dwa razy.
    faktura = _dodaj_fakture_zakupu(conn)
    zapytania: list[str] = []
    conn.set_trace_callback(zapytania.append)
    try:
        kwota = rv.kwota_wiersza_zakupu(conn, faktura)
    finally:
        conn.set_trace_callback(None)

    assert kwota == Decimal("1230.00")
    assert len(zapytania) <= 2
