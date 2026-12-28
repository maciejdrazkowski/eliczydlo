"""Testy `bank.model` — klucz idempotencji i import z deduplikacją,
 kryterium: syntetyczny
MT940 z 20 pozycjami → 100% deduplikacji przy podwójnym imporcie."""

from __future__ import annotations

import hashlib
import sqlite3
from decimal import Decimal

import pytest

from eliczydlo.bank import csv_import, mt940
from eliczydlo.bank import model as bank_model
from eliczydlo.core import db
from tests.conftest import REPO_ROOT

FIXTURE_20 = REPO_ROOT / "src" / "tests" / "fixtures" / "wyciag_syntetyczny_20.sta"


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def _przykladowa_pozycja(**nadpisania) -> bank_model.PozycjaWyciagu:
    domyslne = dict(
        rachunek_wlasny="PL61109010140000071219812874",
        data_waluty="2026-09-01",
        kwota=Decimal("1230.00"),
        opis="Zaplata FV/2026/1",
        zrodlo_pliku="test.sta",
        typ_zrodla="mt940",
        saldo_po=Decimal("11230.00"),
    )
    domyslne.update(nadpisania)
    return bank_model.PozycjaWyciagu(**domyslne)


def test_klucz_idempotencji_stabilny_dla_tych_samych_danych():
    a = _przykladowa_pozycja()
    b = _przykladowa_pozycja()
    assert bank_model.klucz_idempotencji(a) == bank_model.klucz_idempotencji(b)


def test_klucz_idempotencji_niewrazliwy_na_biale_znaki_w_opisie():
    a = _przykladowa_pozycja(opis="Zaplata   FV/2026/1")
    b = _przykladowa_pozycja(opis="Zaplata FV/2026/1")
    assert bank_model.klucz_idempotencji(a) == bank_model.klucz_idempotencji(b)


def test_klucz_idempotencji_rozny_dla_roznego_salda_po():
    a = _przykladowa_pozycja(saldo_po=Decimal("11230.00"))
    b = _przykladowa_pozycja(saldo_po=Decimal("99999.00"))
    assert bank_model.klucz_idempotencji(a) != bank_model.klucz_idempotencji(b)


def test_klucz_idempotencji_rozny_dla_roznej_kwoty():
    a = _przykladowa_pozycja(kwota=Decimal("100.00"))
    b = _przykladowa_pozycja(kwota=Decimal("200.00"))
    assert bank_model.klucz_idempotencji(a) != bank_model.klucz_idempotencji(b)


def test_importuj_pojedyncza_pozycje(conn):
    raport = bank_model.importuj(conn, [_przykladowa_pozycja()])
    assert raport.pominiete_duplikaty == 0
    assert len(raport.zaimportowane) == 1

    conn.row_factory = sqlite3.Row
    wiersz = conn.execute("SELECT * FROM wyciag_pozycja WHERE id = ?", raport.zaimportowane).fetchone()
    assert wiersz["kwota"] == "1230.00"
    assert wiersz["opis"] == "Zaplata FV/2026/1"
    assert wiersz["faktura_sprzedazy_id"] is None
    assert wiersz["faktura_zakupu_id"] is None
    assert wiersz["pewnosc_dopasowania"] is None


def test_importuj_ponownie_te_sama_pozycje_jest_no_op(conn):
    pozycja = _przykladowa_pozycja()
    bank_model.importuj(conn, [pozycja])
    raport2 = bank_model.importuj(conn, [pozycja])
    assert raport2.pominiete_duplikaty == 1
    assert raport2.zaimportowane == ()

    liczba = conn.execute("SELECT COUNT(*) FROM wyciag_pozycja").fetchone()[0]
    assert liczba == 1


def test_importuj_dwie_rozne_pozycje_o_tej_samej_dacie_kwocie_opisie_ale_innym_saldzie(conn):
    # Patrz README.md modułu bank, sekcja "Klucz idempotencji" — to NIE
    # są duplikaty (saldo bieżące różni się), obie muszą zostać zapisane.
    p1 = _przykladowa_pozycja(saldo_po=Decimal("11230.00"))
    p2 = _przykladowa_pozycja(saldo_po=Decimal("12460.00"))
    raport = bank_model.importuj(conn, [p1, p2])
    assert raport.pominiete_duplikaty == 0
    assert len(raport.zaimportowane) == 2


def test_importuj_zapisuje_do_dziennika_zdarzen(conn):
    raport = bank_model.importuj(conn, [_przykladowa_pozycja()])
    conn.row_factory = sqlite3.Row
    wpisy = conn.execute(
        "SELECT * FROM dziennik_zdarzen WHERE encja = 'wyciag_pozycja'"
    ).fetchall()
    assert len(wpisy) == 1
    assert wpisy[0]["operacja"] == "import_pozycji_wyciagu"


def test_fixture_20_pozycji_import_podwojny_100_procent_deduplikacji(conn):
    """Syntetyczny MT940 z 20
    pozycjami → 100% deduplikacji przy podwójnym imporcie."""
    pozycje = mt940.parsuj(FIXTURE_20.read_bytes(), "wyciag_syntetyczny_20.sta")
    assert len(pozycje) == 20

    raport1 = bank_model.importuj(conn, pozycje)
    assert raport1.pominiete_duplikaty == 0
    assert len(raport1.zaimportowane) == 20

    raport2 = bank_model.importuj(conn, pozycje)
    assert raport2.pominiete_duplikaty == 20
    assert raport2.zaimportowane == ()

    liczba_w_bazie = conn.execute("SELECT COUNT(*) FROM wyciag_pozycja").fetchone()[0]
    assert liczba_w_bazie == 20


def test_unique_hash_pozycji_na_poziomie_bazy_jest_ostatnia_linia_obrony(conn):
    pozycja = _przykladowa_pozycja()
    hash_pozycji = bank_model.klucz_idempotencji(pozycja)
    conn.execute(
        """
        INSERT INTO wyciag_pozycja (
            rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku, typ_zrodla, hash_pozycji
        ) VALUES ('x', '2026-01-01', '1.00', 'x', 'x', 'mt940', ?)
        """,
        (hash_pozycji,),
    )
    conn.commit()
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            """
            INSERT INTO wyciag_pozycja (
                rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku, typ_zrodla, hash_pozycji
            ) VALUES ('y', '2026-01-02', '2.00', 'y', 'y', 'csv', ?)
            """,
            (hash_pozycji,),
        )


def test_ta_sama_operacja_bez_salda_na_dwoch_rachunkach_daje_dwa_wiersze(conn):
    # Bez salda i referencji o tożsamości decyduje rachunek własny. Bez niego druga opłata z innego
    # rachunku w osobnym imporcie wyglądałaby jak duplikat i nie trafiłaby do bazy.
    oplata_a = _przykladowa_pozycja(
        rachunek_wlasny="PL61109010140000071219812874", kwota=Decimal("-15.00"),
        opis="Oplata za prowadzenie rachunku", saldo_po=None,
    )
    oplata_b = _przykladowa_pozycja(
        rachunek_wlasny="PL27114020040000300201355387", kwota=Decimal("-15.00"),
        opis="Oplata za prowadzenie rachunku", saldo_po=None,
    )
    bank_model.importuj(conn, [oplata_a])
    raport = bank_model.importuj(conn, [oplata_b])
    assert raport.pominiete_duplikaty == 0
    assert len(raport.zaimportowane) == 1
    assert conn.execute("SELECT COUNT(*) FROM wyciag_pozycja").fetchone()[0] == 2


def test_ta_sama_operacja_bez_salda_z_innym_rachunkiem_kontrahenta_daje_dwa_wiersze(conn):
    pierwsza = _przykladowa_pozycja(
        kwota=Decimal("-15.00"), saldo_po=None, kontrahent_rachunek="11111111111111111111111111",
    )
    druga = _przykladowa_pozycja(
        kwota=Decimal("-15.00"), saldo_po=None, kontrahent_rachunek="22222222222222222222222222",
    )
    bank_model.importuj(conn, [pierwsza])
    raport = bank_model.importuj(conn, [druga])
    assert raport.pominiete_duplikaty == 0
    assert len(raport.zaimportowane) == 1
    assert conn.execute("SELECT COUNT(*) FROM wyciag_pozycja").fetchone()[0] == 2


def test_ta_sama_operacja_bez_salda_z_innym_opisem_daje_dwa_wiersze(conn):
    pierwsza = _przykladowa_pozycja(kwota=Decimal("-15.00"), saldo_po=None, opis="Oplata za prowadzenie rachunku")
    druga = _przykladowa_pozycja(kwota=Decimal("-15.00"), saldo_po=None, opis="Oplata za wydanie karty")
    bank_model.importuj(conn, [pierwsza])
    raport = bank_model.importuj(conn, [druga])
    assert raport.pominiete_duplikaty == 0
    assert len(raport.zaimportowane) == 1
    assert conn.execute("SELECT COUNT(*) FROM wyciag_pozycja").fetchone()[0] == 2


# Wiersz zapisany przed normalizacją numeru rachunku własnego: numer szedł do hasha tak, jak wpisano go
# w pliku albo w poleceniu. Klucz poniżej liczymy ręcznie (sha256 składników rozdzielonych `|`), nie
# funkcją programu, więc test nie zgadza się z implementacją z definicji.
RACHUNEK_Z_PLIKU = "61 1090 1014 0000 0712 1981 2874"
RACHUNEK_INNY = "61 2222 1014 0000 0712 1981 2874"
PROFIL_TEST = csv_import.ProfilCSV(
    nazwa="test", kolumna_data_waluty="Data", kolumna_opis="Opis", kolumna_kwota="Kwota"
)
LINIA_CSV = "2026-09-01;Zaplata FV/2026/1;1230,00"


def _klucz_przed_normalizacja(rachunek: str, numer: int = 1) -> str:
    skladniki = "|".join([rachunek, "2026-09-01", "", "1230.00", "", "Zaplata FV/2026/1", "", ""])
    klucz = hashlib.sha256(skladniki.encode("utf-8")).hexdigest()
    if numer > 1:
        klucz = hashlib.sha256(f"{klucz}|{numer}".encode("utf-8")).hexdigest()
    return klucz


def _wstaw_wiersz_w_starym_zapisie(conn, rachunek: str, hash_pozycji: str) -> None:
    conn.execute(
        """
        INSERT INTO wyciag_pozycja (
            rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku, typ_zrodla, hash_pozycji
        ) VALUES (?, '2026-09-01', '1230.00', 'Zaplata FV/2026/1', 'stary.csv', 'csv', ?)
        """,
        (rachunek, hash_pozycji),
    )
    conn.commit()


def _pozycje_csv(*linie: str, rachunek: str = RACHUNEK_Z_PLIKU) -> list[bank_model.PozycjaWyciagu]:
    tresc = "Data;Opis;Kwota\n" + "".join(f"{linia}\n" for linia in linie)
    return csv_import.parsuj(
        tresc.encode("utf-8"), "wyciag.csv", profil=PROFIL_TEST, rachunek_wlasny_domyslny=rachunek
    )


def test_ponowny_import_csv_nie_dubluje_pozycji_zapisanej_przed_normalizacja_rachunku(conn):
    _wstaw_wiersz_w_starym_zapisie(conn, RACHUNEK_Z_PLIKU, _klucz_przed_normalizacja(RACHUNEK_Z_PLIKU))
    pozycje = _pozycje_csv(LINIA_CSV)
    assert pozycje[0].rachunek_wlasny == "PL61109010140000071219812874"

    raport = bank_model.importuj(conn, pozycje)

    assert raport.zaimportowane == ()
    assert raport.pominiete_duplikaty == 1
    assert conn.execute("SELECT COUNT(*) FROM wyciag_pozycja").fetchone()[0] == 1


def test_druga_taka_sama_operacja_po_starym_zapisie_nadal_wchodzi(conn):
    # W pliku są dwie identyczne linie (bez salda i referencji). Pierwsza to wiersz ze starym kluczem,
    # druga to prawdziwa druga operacja: wchodzi jak dziś, a kolejny import tego pliku nic nie dopisuje.
    _wstaw_wiersz_w_starym_zapisie(conn, RACHUNEK_Z_PLIKU, _klucz_przed_normalizacja(RACHUNEK_Z_PLIKU))
    pozycje = _pozycje_csv(LINIA_CSV, LINIA_CSV)

    raport = bank_model.importuj(conn, pozycje)
    assert len(raport.zaimportowane) == 1
    assert raport.pominiete_duplikaty == 1
    assert conn.execute("SELECT COUNT(*) FROM wyciag_pozycja").fetchone()[0] == 2

    powtorka = bank_model.importuj(conn, pozycje)
    assert powtorka.zaimportowane == ()
    assert powtorka.pominiete_duplikaty == 2


def test_wiersz_starym_kluczem_innego_rachunku_nie_blokuje_pozycji(conn):
    _wstaw_wiersz_w_starym_zapisie(conn, RACHUNEK_INNY, _klucz_przed_normalizacja(RACHUNEK_INNY))

    raport = bank_model.importuj(conn, _pozycje_csv(LINIA_CSV))

    assert len(raport.zaimportowane) == 1
    assert raport.pominiete_duplikaty == 0


def test_dwie_takie_same_operacje_w_jednym_pliku_daja_dwie_pozycje_bez_dubli_przy_powtorce(conn):
    pozycje = _pozycje_csv(LINIA_CSV, LINIA_CSV)

    raport = bank_model.importuj(conn, pozycje)
    assert len(raport.zaimportowane) == 2

    powtorka = bank_model.importuj(conn, pozycje)
    assert powtorka.zaimportowane == ()
    assert powtorka.pominiete_duplikaty == 2


def test_dwie_operacje_z_ta_sama_referencja_bez_salda_daja_dwie_pozycje(conn):
    # Ta sama data, kwota, opis i referencja banku, bez salda: dwie prawdziwe operacje. Ręcznie: pierwsza dostaje
    # hash bazowy, druga hash z numerem 2, więc w bazie są dwa wiersze. Ponowny import nic nie dopisuje.
    op = _przykladowa_pozycja(kwota=Decimal("-15.00"), saldo_po=None, opis="Oplata", nr_referencyjny_banku="REF7")

    raport = bank_model.importuj(conn, [op, op])
    assert len(raport.zaimportowane) == 2
    assert conn.execute("SELECT COUNT(*) FROM wyciag_pozycja").fetchone()[0] == 2

    powtorka = bank_model.importuj(conn, [op, op])
    assert powtorka.zaimportowane == ()
    assert powtorka.pominiete_duplikaty == 2


# Pozycje zapisane starym parserem: rachunek surowo (ukośnik, sufiks waluty), opis z jedną spacją w miejscu
# złamania linii `:86:`, kontrahent pusty. Hash ma inny, więc dopasowanie idzie po treści (`_ile_pod_starym_kluczem`).
# Liczby oczekiwane liczymy ręcznie w komentarzach, nie funkcją programu.


def test_stary_wiersz_z_ukosnikiem_walutą_i_spacja_w_opisie_nie_dubluje_pozycji(conn):
    stary = _przykladowa_pozycja(rachunek_wlasny="/PL61 1090 1014 0000 0712 1981 2874/PLN", opis="Zaplata FV/2026/1 ABC")
    bank_model.importuj(conn, [stary])

    raport = bank_model.importuj(conn, [_przykladowa_pozycja(opis="Zaplata FV/2026/1ABC")])

    # Ręcznie: `/PL61 1090 1014 0000 0712 1981 2874/PLN` po normalizacji to PL61109010140000071219812874, a opis
    # bez białych znaków jest równy: zero nowych pozycji, w bazie jedna.
    assert raport.zaimportowane == ()
    assert raport.pominiete_duplikaty == 1
    assert conn.execute("SELECT COUNT(*) FROM wyciag_pozycja").fetchone()[0] == 1


def test_stary_wiersz_bez_kontrahenta_przyjmuje_kontrahenta_z_nowego_parsera(conn):
    stary = _przykladowa_pozycja(opis="Zaplata FV/2026/1ABC")
    bank_model.importuj(conn, [stary])

    raport = bank_model.importuj(
        conn, [_przykladowa_pozycja(opis="Zaplata FV/2026/1ABC", kontrahent_rachunek="PL27114020040000300201355387")]
    )

    # Stary wiersz ma kontrahenta pustego, więc nowy numer z opisu nie tworzy drugiej pozycji.
    assert raport.zaimportowane == ()
    assert raport.pominiete_duplikaty == 1


def test_stary_wiersz_z_innym_kontrahentem_nie_pasuje_do_nowej_pozycji(conn):
    bank_model.importuj(conn, [_przykladowa_pozycja(kontrahent_rachunek="PL11111111111111111111111111")])

    raport = bank_model.importuj(conn, [_przykladowa_pozycja(kontrahent_rachunek="PL22222222222222222222222222")])

    # Oba wiersze mają niepusty kontrahent i są różne: to dwie różne operacje, obie zostają.
    assert len(raport.zaimportowane) == 1
    assert conn.execute("SELECT COUNT(*) FROM wyciag_pozycja").fetchone()[0] == 2


def test_stary_wiersz_z_inna_referencja_nie_pasuje(conn):
    bank_model.importuj(conn, [_przykladowa_pozycja(nr_referencyjny_banku="REF0001")])

    raport = bank_model.importuj(conn, [_przykladowa_pozycja(nr_referencyjny_banku="REF0002")])

    assert len(raport.zaimportowane) == 1
    assert conn.execute("SELECT COUNT(*) FROM wyciag_pozycja").fetchone()[0] == 2


def test_dwie_identyczne_operacje_z_plikiem_po_jednym_starym_wierszu_daja_jedna_nowa(conn):
    # Stary wiersz jest JEDNĄ z dwóch takich samych operacji (bez salda, bez referencji). Para z parą: pierwsza
    # w pliku trafia w stary wiersz, druga jest nową operacją. Ponowny import nic nie dopisuje.
    opis = "Oplata za prowadzenie rachunku"
    stary = _przykladowa_pozycja(
        rachunek_wlasny="/PL61 1090 1014 0000 0712 1981 2874/PLN", kwota=Decimal("-15.00"), saldo_po=None, opis=opis,
    )
    bank_model.importuj(conn, [stary])
    nowa = _przykladowa_pozycja(kwota=Decimal("-15.00"), saldo_po=None, opis=opis)

    raport = bank_model.importuj(conn, [nowa, nowa])

    assert len(raport.zaimportowane) == 1
    assert raport.pominiete_duplikaty == 1
    assert conn.execute("SELECT COUNT(*) FROM wyciag_pozycja").fetchone()[0] == 2

    powtorka = bank_model.importuj(conn, [nowa, nowa])
    assert powtorka.zaimportowane == ()
    assert powtorka.pominiete_duplikaty == 2


# Wyciąg zapisany przed normalizacją pola `:25:` ma w bazie surowy rachunek i hash liczony z tym rachunkiem.
# Klucz liczymy tu ręcznie (sha256 składników rozdzielonych `|`), a nie funkcją programu.
RACHUNEK_WYCIAGU_Z_25 = "PL61 1090 1014 0000 0712 1981 2874/PLN"
RACHUNEK_WYCIAGU_PO_NORMALIZACJI = "PL61109010140000071219812874"


def _klucz_wyciagu_przed_normalizacja(rachunek: str, saldo_zamkniecia: str = "11230.00") -> str:
    skladniki = "|".join([rachunek, "STMT0001", "10000.00", saldo_zamkniecia, "2026-09-30"])
    return hashlib.sha256(skladniki.encode("utf-8")).hexdigest()


def _wstaw_wyciag_w_starym_zapisie(conn, rachunek: str, hash_wyciagu: str) -> int:
    cur = conn.execute(
        "INSERT INTO bank_wyciag (rachunek_wlasny, numer, saldo_otwarcia, saldo_zamkniecia, data_otwarcia, "
        "data_zamkniecia, zrodlo_pliku, hash_wyciagu, waluta) "
        "VALUES (?, 'STMT0001', '10000.00', '11230.00', '2026-09-01', '2026-09-30', 'stary.sta', ?, 'PLN')",
        (rachunek, hash_wyciagu),
    )
    conn.commit()
    return int(cur.lastrowid)


def _wyciag_z_pliku(rachunek: str, saldo_zamkniecia: str = "11230.00") -> bank_model.WyciagBankowy:
    return bank_model.WyciagBankowy(
        rachunek_wlasny=rachunek,
        numer="STMT0001",
        saldo_otwarcia=Decimal("10000.00"),
        saldo_zamkniecia=Decimal(saldo_zamkniecia),
        data_otwarcia="2026-09-01",
        data_zamkniecia="2026-09-30",
        pozycje=(),
        zrodlo_pliku="wyciag.sta",
        waluta="PLN",
    )


def test_wyciag_zapisany_surowym_rachunkiem_nie_dubluje_sie_po_normalizacji(conn):
    stary_id = _wstaw_wyciag_w_starym_zapisie(
        conn, RACHUNEK_WYCIAGU_Z_25, _klucz_wyciagu_przed_normalizacja(RACHUNEK_WYCIAGU_Z_25)
    )

    ids = bank_model.zapisz_wyciagi(conn, [_wyciag_z_pliku(RACHUNEK_WYCIAGU_PO_NORMALIZACJI)])

    assert ids == (stary_id,)
    assert conn.execute("SELECT COUNT(*) FROM bank_wyciag").fetchone()[0] == 1


def test_wyciag_z_innym_saldem_zamkniecia_dostaje_wlasny_wiersz(conn):
    _wstaw_wyciag_w_starym_zapisie(
        conn, RACHUNEK_WYCIAGU_Z_25, _klucz_wyciagu_przed_normalizacja(RACHUNEK_WYCIAGU_Z_25)
    )

    # Bank poprawił saldo zamknięcia: to inna wersja wyciągu, a nie ponowny import tego samego.
    bank_model.zapisz_wyciagi(conn, [_wyciag_z_pliku(RACHUNEK_WYCIAGU_PO_NORMALIZACJI, "11000.00")])

    assert conn.execute("SELECT COUNT(*) FROM bank_wyciag").fetchone()[0] == 2


def test_wyciag_starym_kluczem_innego_rachunku_nie_blokuje_wyciagu(conn):
    inny = "PL22 2222 1014 0000 0712 1981 2874/PLN"
    _wstaw_wyciag_w_starym_zapisie(conn, inny, _klucz_wyciagu_przed_normalizacja(inny))

    bank_model.zapisz_wyciagi(conn, [_wyciag_z_pliku(RACHUNEK_WYCIAGU_PO_NORMALIZACJI)])

    assert conn.execute("SELECT COUNT(*) FROM bank_wyciag").fetchone()[0] == 2


def test_ponowny_zapis_tego_samego_wyciagu_nie_dodaje_wiersza(conn):
    bank_model.zapisz_wyciagi(conn, [_wyciag_z_pliku(RACHUNEK_WYCIAGU_PO_NORMALIZACJI)])
    bank_model.zapisz_wyciagi(conn, [_wyciag_z_pliku(RACHUNEK_WYCIAGU_PO_NORMALIZACJI)])

    assert conn.execute("SELECT COUNT(*) FROM bank_wyciag").fetchone()[0] == 1


def test_trzy_pozycje_z_saldem_w_jednym_pliku_z_ta_sama_trescia_daja_trzy_wiersze(conn):
    # Pierwsza i trzecia pozycja mają ten sam klucz bazowy. Trzecia dostaje numer wystąpienia 2, więc jest
    # osobną operacją, a nie duplikatem pierwszej. Ponowny import tego pliku nic nie dopisuje.
    pozycje = [
        _przykladowa_pozycja(kwota=Decimal("-500.00"), saldo_po=Decimal("500.00"), opis="Oplata", nr_referencyjny_banku="NONREF"),
        _przykladowa_pozycja(kwota=Decimal("500.00"), saldo_po=Decimal("1000.00"), opis="Wplata", nr_referencyjny_banku="NONREF"),
        _przykladowa_pozycja(kwota=Decimal("-500.00"), saldo_po=Decimal("500.00"), opis="Oplata", nr_referencyjny_banku="NONREF"),
    ]

    pierwszy = bank_model.importuj(conn, pozycje)
    drugi = bank_model.importuj(conn, pozycje)

    assert len(pierwszy.zaimportowane) == 3
    assert pierwszy.pominiete_duplikaty == 0
    assert drugi.zaimportowane == ()
    assert drugi.pominiete_duplikaty == 3
    assert conn.execute("SELECT COUNT(*) FROM wyciag_pozycja").fetchone()[0] == 3


def _pozycja_wyciagu_csv(**nadpisania) -> bank_model.PozycjaWyciagu:
    domyslne = dict(
        kwota=Decimal("-500.00"),
        data_waluty="2026-12-01",
        saldo_po=Decimal("1500.00"),
        opis="Oplata A",
        nr_referencyjny_banku=None,
        zrodlo_pliku="wyciag.csv",
        typ_zrodla="csv",
    )
    domyslne.update(nadpisania)
    return _przykladowa_pozycja(**domyslne)


def test_mt940_tej_samej_operacji_co_csv_z_innym_opisem_nie_dubluje_pozycji(conn):
    bank_model.importuj(conn, [_pozycja_wyciagu_csv()])

    raport = bank_model.importuj(
        conn,
        [
            _pozycja_wyciagu_csv(
                typ_zrodla="mt940",
                kwota=Decimal("-500"),
                saldo_po=Decimal("1500"),
                opis="~20Oplata~21 A",
                zrodlo_pliku="wyciag.sta",
            )
        ],
    )

    assert raport.zaimportowane == ()
    assert raport.pominiete_duplikaty == 1
    assert conn.execute("SELECT COUNT(*) FROM wyciag_pozycja").fetchone()[0] == 1


def test_mt940_tej_samej_operacji_co_csv_z_referencja_nonref_nie_dubluje_pozycji(conn):
    bank_model.importuj(conn, [_pozycja_wyciagu_csv()])

    raport = bank_model.importuj(
        conn,
        [
            _pozycja_wyciagu_csv(
                typ_zrodla="mt940",
                kwota=Decimal("-500"),
                saldo_po=Decimal("1500"),
                nr_referencyjny_banku="NONREF",
                zrodlo_pliku="wyciag.sta",
            )
        ],
    )

    assert raport.zaimportowane == ()
    assert raport.pominiete_duplikaty == 1
    assert conn.execute("SELECT COUNT(*) FROM wyciag_pozycja").fetchone()[0] == 1


def test_csv_bez_salda_potem_mt940_z_saldem_jest_mozliwym_duplikatem(conn):
    bank_model.importuj(conn, [_pozycja_wyciagu_csv(saldo_po=None)])

    raport = bank_model.importuj(
        conn, [_pozycja_wyciagu_csv(typ_zrodla="mt940", zrodlo_pliku="wyciag.sta")]
    )

    assert len(raport.zaimportowane) == 1
    assert raport.mozliwe_duplikaty == 1
    assert conn.execute("SELECT COUNT(*) FROM wyciag_pozycja").fetchone()[0] == 2


def test_csv_z_innym_saldem_potem_mt940_jest_mozliwym_duplikatem(conn):
    bank_model.importuj(conn, [_pozycja_wyciagu_csv(saldo_po=Decimal("1500.00"))])

    raport = bank_model.importuj(
        conn,
        [_pozycja_wyciagu_csv(typ_zrodla="mt940", saldo_po=Decimal("1400.00"), zrodlo_pliku="wyciag.sta")],
    )

    assert len(raport.zaimportowane) == 1
    assert raport.mozliwe_duplikaty == 1
    assert conn.execute("SELECT COUNT(*) FROM wyciag_pozycja").fetchone()[0] == 2


def test_mt940_z_saldem_po_csv_z_tym_samym_saldem_jest_parowana_bez_mozliwego_duplikatu(conn):
    bank_model.importuj(conn, [_pozycja_wyciagu_csv(saldo_po=Decimal("1500.00"))])

    raport = bank_model.importuj(
        conn, [_pozycja_wyciagu_csv(typ_zrodla="mt940", saldo_po=Decimal("1500"), zrodlo_pliku="wyciag.sta")]
    )

    assert raport.zaimportowane == ()
    assert raport.pominiete_duplikaty == 1
    assert raport.mozliwe_duplikaty == 0


def test_pozycja_bez_salda_z_innego_zrodla_jest_importowana_i_liczona_jako_mozliwy_duplikat(conn):
    bank_model.importuj(conn, [_pozycja_wyciagu_csv(saldo_po=None)])

    raport = bank_model.importuj(
        conn,
        [_pozycja_wyciagu_csv(typ_zrodla="mt940", saldo_po=None, opis="~20Oplata~21 A", zrodlo_pliku="wyciag.sta")],
    )

    assert len(raport.zaimportowane) == 1
    assert raport.mozliwe_duplikaty == 1
    assert conn.execute("SELECT COUNT(*) FROM wyciag_pozycja").fetchone()[0] == 2
