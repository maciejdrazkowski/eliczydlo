"""VAT nieodliczony w koszcie KPiR: art. 23 ust. 1 pkt 43 lit. a tiret
drugie ustawy o PIT (Dz.U. 2026 poz. 592): VAT, którego nie odliczono,
nie powiększa wartości środka, więc jest kosztem. Środek trwały powyżej
progu 10 000 zł (art. 22d ust. 1) nie ma kosztu w KPiR: ten VAT wchodzi
do wartości początkowej (art. 22g ust. 3). Pojazd z art. 86a ust. 1: 50%
VAT odliczone, 50% w koszcie."""

from __future__ import annotations

import json
import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from eliczydlo.bledy import KpirError, NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.faktury.odtworz import _NS
from eliczydlo.kpir import model as kpir_model
from eliczydlo.rejestr_vat import model as rv_model
from eliczydlo.uslugi import korekty_vat
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.kpir import zamkniecie
from tests.stare_fikstury import kontekst_testowy, oznacz_podmiot, oznacz_profil_vat
from tests.test_korekty_vat_uslugi import _wejscie_pojazdu
from tests.test_rejestr_vat_model import plik_xml_zakupu

NIP_DOSTAWCY = "1112223344"
POLOWA = Decimal("0.5")


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    kpir_model.zapisz_remanent_poczatkowy(
        polaczenie, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": "1122003017", "nazwa": "kowalski.example Jan Kowalski", "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
        },
    )


def _faktura(
    conn: sqlite3.Connection,
    *,
    nr: str,
    netto: str,
    vat: str,
    zrodlo: str = "ksef",
) -> int:
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, zrodlo, status_walidacji_xsd
        ) VALUES (?, ?, ?, 'Dostawca Testowy', '1122003017', '2026-08-05', '2026-08-05',
                  '2026-08-05', '2026-08-05', ?, ?, ?, 'PLN', 'zakup.xml', ?, 'ok')
        """,
        (nr, f"FV/{nr}", NIP_DOSTAWCY, netto, vat, str(Decimal(netto) + Decimal(vat)), zrodlo),
    )
    # Zakup z KSeF dostaje realny plik XML: bez niego zasilanie odmawia odliczenia.
    faktura_id = db.wymagany_lastrowid(cur)
    conn.execute(
        "UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?",
        (plik_xml_zakupu(conn, f"zakup-{faktura_id}"), faktura_id),
    )
    conn.commit()
    return faktura_id


def _ksieguj(
    conn: sqlite3.Connection,
    cfg: Konfiguracja,
    faktura_id: int,
    *,
    odliczenie: str,
    proporcja: Decimal | None = None,
    podstawa_czesciowego: str | None = None,
    srodek: bool = False,
    rodzaj_samochodu: str | None = None,
) -> uslugi_kpir.WynikZaksiegowaniaZakupu:
    # `rodzaj_samochodu`: rodzaj limitu podany wprost. Przy pojazd_86a bez niego program odmawia, chyba że koszt nie
    # wchodzi do KPiR (środek powyżej progu).
    return uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg,
        conn,
        faktura_id,
        kontekst=kontekst_testowy(),
        miesiac="2026-08",
        kolumna_kosztu="13",
        odliczenie=odliczenie,
        proporcja=proporcja,
        podstawa_czesciowego=podstawa_czesciowego,
        srodek_trwaly=srodek,
        samochod=None if rodzaj_samochodu is None else uslugi_kpir.samochod_zakupu_z_pol(rodzaj_samochodu, None),
    )


def _kol13(conn: sqlite3.Connection, faktura_id: int) -> Decimal:
    wiersz = conn.execute(
        "SELECT kol13_koszty_uboczne_zakupu FROM kpir_wpis "
        "WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = ?",
        (faktura_id,),
    ).fetchone()
    return Decimal(wiersz[0])


def _rejestr(conn: sqlite3.Connection, faktura_id: int) -> tuple[Decimal | None, ...]:
    wiersz = conn.execute(
        "SELECT k_40, k_41, k_42, k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?",
        (faktura_id,),
    ).fetchone()
    return tuple(Decimal(w) if w is not None else None for w in wiersz)


def _srodek_w_rejestrze(conn: sqlite3.Connection, faktura_id: int) -> int:
    wiersz = conn.execute(
        "SELECT srodek_trwaly FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?",
        (faktura_id,),
    ).fetchone()
    return wiersz[0]


@pytest.mark.parametrize(
    ("odliczenie", "proporcja", "kol13"),
    [
        ("pelne", None, "1000.00"),
        ("brak", None, "1230.00"),
        ("czesciowe", POLOWA, "1115.00"),
    ],
)
def test_kol13_zawiera_vat_nieodliczony_dla_kazdego_odliczenia(conn, cfg, odliczenie, proporcja, kol13):
    f = _faktura(conn, nr="K1", netto="1000.00", vat="230.00")
    _ksieguj(
        conn,
        cfg,
        f,
        odliczenie=odliczenie,
        proporcja=proporcja,
        podstawa_czesciowego="pojazd_86a" if odliczenie == "czesciowe" else None,
        # Pojazd wymaga rodzaju limitu; „bez limitu” zostawia w koszcie całe netto i VAT nieodliczony.
        rodzaj_samochodu="bez_limitu" if odliczenie == "czesciowe" else None,
    )
    assert _kol13(conn, f) == Decimal(kol13)


def test_zwykly_zakup_brak_wchodzi_do_kpir_bez_informacji(conn, cfg):
    f = _faktura(conn, nr="K9", netto="1000.00", vat="230.00")
    wynik = _ksieguj(conn, cfg, f, odliczenie="brak")
    assert _kol13(conn, f) == Decimal("1230.00")
    assert wynik.informacja is None


def test_pojazd_86a_bez_rodzaju_samochodu_odmawia_a_bez_limitu_ksieguje_pelny_koszt(conn, cfg):
    # Podstawa pojazd_86a bez wyboru rodzaju: program nie wie, czy limit z pkt 46, 46a albo 47 dotyczy zakupu, więc
    # odmawia przed zapisem. Z wyborem `bez_limitu` zakup nie ma limitu: 1000 + połowa VAT 115 = 1115 zł w kol. 13.
    f = _faktura(conn, nr="K12", netto="1000.00", vat="230.00")
    with pytest.raises(NieprawidloweDaneError) as blad:
        _ksieguj(conn, cfg, f, odliczenie="czesciowe", proporcja=POLOWA, podstawa_czesciowego="pojazd_86a")
    assert blad.value.kod == "kpir.pojazd_86a_bez_rodzaju_samochodu"
    assert "bez_limitu" in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_id = ?", (f,)).fetchone()[0] == 0

    wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg,
        conn,
        f,
        kontekst=kontekst_testowy(),
        miesiac="2026-08",
        kolumna_kosztu="13",
        odliczenie="czesciowe",
        proporcja=POLOWA,
        podstawa_czesciowego="pojazd_86a",
        samochod=uslugi_kpir.samochod_zakupu_z_pol("bez_limitu", None),
    )
    assert _kol13(conn, f) == Decimal("1115.00")
    assert conn.execute("SELECT samochod_rodzaj FROM kpir_wpis WHERE id = ?", (wynik.wpis_id,)).fetchone()[0] == (
        "bez_limitu"
    )


def test_art_86a_polowa_vat_w_koszcie_polowa_w_odliczeniu(conn, cfg):
    f = _faktura(conn, nr="K2", netto="1000.00", vat="230.00")
    _ksieguj(
        conn, cfg, f, odliczenie="czesciowe", proporcja=POLOWA, podstawa_czesciowego="pojazd_86a",
        rodzaj_samochodu="bez_limitu",
    )
    assert _rejestr(conn, f) == (None, None, Decimal("1000.00"), Decimal("115.00"))
    assert _kol13(conn, f) == Decimal("1115.00")


def test_koszt_plus_odliczenie_daje_caly_vat_z_grosza_zaokraglonego(conn, cfg):
    # 0,03 zł × 0,5 = 0,015 → 0,02 (ROUND_HALF_UP): do odliczenia 0,02, w koszcie 0,01.
    f = _faktura(conn, nr="K3", netto="1000.00", vat="0.03")
    _ksieguj(
        conn, cfg, f, odliczenie="czesciowe", proporcja=POLOWA, podstawa_czesciowego="pojazd_86a",
        rodzaj_samochodu="bez_limitu",
    )
    k_42, k_43 = _rejestr(conn, f)[2:]
    assert k_43 == Decimal("0.02")
    assert _kol13(conn, f) - Decimal("1000.00") == Decimal("0.03") - k_43


def test_srodek_do_progu_brak_vat_nieodliczony_wchodzi_do_kpir(conn, cfg):
    # Wartość początkowa 1000,00 + 230,00 = 1230,00 nie przekracza 10 000 zł, więc
    # koszt powstaje od razu w miesiącu zakupu (art. 22d ust. 1 PIT): kol. 13 = 1230,00.
    f = _faktura(conn, nr="K4", netto="1000.00", vat="230.00")
    wynik = _ksieguj(conn, cfg, f, odliczenie="brak", srodek=True)
    assert _kol13(conn, f) == Decimal("1230.00")
    assert _rejestr(conn, f) == (None, None, None, None)
    assert _srodek_w_rejestrze(conn, f) == 1
    assert wynik.wartosc_powyzej_progu is False
    assert wynik.informacja is None


def test_srodek_do_progu_czesciowe_netto_i_nieodliczony_w_kpir(conn, cfg):
    # 1000,00 + nieodliczone 115,00 = 1115,00 (połowa z 230,00 odliczona w K_41).
    f = _faktura(conn, nr="K5", netto="1000.00", vat="230.00")
    # 1115 zł ≤ 10 000 zł: próg nie zdejmuje limitu, więc rodzaj podaje się wprost (`bez_limitu`).
    wynik = _ksieguj(
        conn, cfg, f, odliczenie="czesciowe", proporcja=POLOWA, podstawa_czesciowego="pojazd_86a", srodek=True,
        rodzaj_samochodu="bez_limitu",
    )
    assert _kol13(conn, f) == Decimal("1115.00")
    assert _rejestr(conn, f) == (Decimal("1000.00"), Decimal("115.00"), None, None)
    assert wynik.informacja is None


def test_srodek_pelne_bez_nieodliczonego_vat(conn, cfg):
    f = _faktura(conn, nr="K6", netto="1000.00", vat="230.00")
    wynik = _ksieguj(conn, cfg, f, odliczenie="pelne", srodek=True)
    assert _kol13(conn, f) == Decimal("1000.00")
    assert _rejestr(conn, f) == (Decimal("1000.00"), Decimal("230.00"), None, None)
    assert wynik.informacja is None


def test_srodek_powyzej_progu_vat_nieodliczony_idzie_do_wartosci_poczatkowej(conn, cfg):
    # 9000,00 + nieodliczone 2070,00 = 11 070,00 > 10 000 zł: koszt w KPiR zero,
    # VAT w wartości początkowej (art. 22g ust. 3 PIT), koszt odpisami z ewidencji.
    f = _faktura(conn, nr="K10", netto="9000.00", vat="2070.00")
    wynik = _ksieguj(conn, cfg, f, odliczenie="brak", srodek=True)
    assert _kol13(conn, f) == Decimal("0")
    assert wynik.wartosc_powyzej_progu is True
    assert wynik.wartosc_poczatkowa == Decimal("11070.00")
    assert wynik.informacja is not None
    assert "2070,00 zł" in wynik.informacja
    assert "art. 22g ust. 3" in wynik.informacja
    assert "11070.00" in wynik.opis_kosztu
    assert "odpisami" in wynik.opis_kosztu


def test_wpis_kpir_i_dziennik_podaja_vat_nieodliczony(conn, cfg):
    # Opis wpisu ma mówić, ile z kol. 13 to VAT nieodliczony (kol. 13 > netto),
    # a zdarzenie dziennika ma pole `vat_nieodliczony` (dowód w bazie, nie sam status).
    f = _faktura(conn, nr="K11", netto="1000.00", vat="230.00")
    wynik = _ksieguj(conn, cfg, f, odliczenie="brak")
    opis = conn.execute("SELECT kol8_opis FROM kpir_wpis WHERE id = ?", (wynik.wpis_id,)).fetchone()[0]
    assert "w tym VAT nieodliczony 230,00 zł" in opis
    dane = conn.execute(
        "SELECT dane_po FROM dziennik_zdarzen "
        "WHERE operacja = 'ksiegowanie_faktury_zakupu' ORDER BY id DESC LIMIT 1"
    ).fetchone()[0]
    assert json.loads(dane)["vat_nieodliczony"] == "230.00"


def test_zla_proporcja_przy_srodku_odmawia_przed_zapisem(conn, cfg):
    f = _faktura(conn, nr="K8", netto="1000.00", vat="230.00")
    with pytest.raises(NieprawidloweDaneError):
        _ksieguj(
            conn, cfg, f, odliczenie="czesciowe", proporcja=None, podstawa_czesciowego="pojazd_86a", srodek=True
        )
    wpisy = conn.execute(
        "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = ?",
        (f,),
    ).fetchone()
    assert wpisy[0] == 0
    rejestr = conn.execute(
        "SELECT COUNT(*) FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (f,)
    ).fetchone()
    assert rejestr[0] == 0


@pytest.mark.parametrize(
    ("vat", "odliczenie", "proporcja", "oczekiwane"),
    [
        ("230.00", "pelne", None, "0.00"),
        ("230.00", "brak", None, "230.00"),
        ("230.00", "czesciowe", POLOWA, "115.00"),
        ("0.03", "czesciowe", POLOWA, "0.01"),
        ("0.07", "czesciowe", POLOWA, "0.03"),
        ("0.00", "brak", None, "0.00"),
    ],
)
def test_vat_nieodliczony_wartosci_brzegowe(vat, odliczenie, proporcja, oczekiwane):
    assert rv_model.vat_nieodliczony(Decimal(vat), odliczenie, proporcja) == Decimal(oczekiwane)


@pytest.mark.parametrize(
    ("odliczenie", "proporcja"),
    [
        ("czesciowe", None),
        ("czesciowe", Decimal("0")),
        ("czesciowe", Decimal("1")),
        ("pelne", POLOWA),
    ],
)
def test_vat_nieodliczony_odmawia_zlej_proporcji(odliczenie, proporcja):
    with pytest.raises(ValueError):
        rv_model.vat_nieodliczony(Decimal("230"), odliczenie, proporcja)


def test_pojazd_50_proc_bez_wyboru_zostaje_w_koszcie_a_jawne_pelne_odmawia(conn, cfg):
    """Liczby ręcznie. Czynny podatnik, faktura za samochód: netto 1000,00 + VAT 230,00, pojazd 50 %
    (art. 86a ust. 1 ustawy o VAT): odliczone 115,00, nieodliczone 115,00 idzie do kosztu KPiR. Księgowanie
    bez wyboru bierze prawo i proporcję z wpisu pojazdu: kol. 15 = 1115,00. Jawne `pelne` przy tym wpisie
    to odmowa, a wpis i KPiR zostają bez zmian."""
    oznacz_profil_vat(conn)
    faktura = _faktura(conn, nr="POJAZD-1", netto="1000.00", vat="230.00")
    _wejscie_pojazdu(
        conn,
        faktura_zakupu_id=faktura,
        numer_pojazdu="WA00001", rodzaj_wiersza="nabycie", udzial_procent=50,
        ewidencja_przebiegu=False,
        przewoz_10_osob=False,
        srodek_trwaly=False,
        kontekst=kontekst_testowy(),
    )

    wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn, faktura, kontekst=kontekst_testowy(), miesiac="2026-08", kolumna_kosztu="15"
    )

    kol15 = conn.execute("SELECT kol15_pozostale_wydatki FROM kpir_wpis WHERE id = ?", (wynik.wpis_id,)).fetchone()[0]
    assert Decimal(kol15) == Decimal("1115.00")
    prawo, proporcja = conn.execute(
        "SELECT prawo_do_odliczenia, proporcja_odliczenia FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?",
        (faktura,),
    ).fetchone()
    assert (prawo, proporcja) == ("czesciowe", "0.5")

    druga = _faktura(conn, nr="POJAZD-2", netto="1000.00", vat="230.00")
    _wejscie_pojazdu(
        conn,
        faktura_zakupu_id=druga,
        numer_pojazdu="WA00001", rodzaj_wiersza="nabycie", udzial_procent=50,
        ewidencja_przebiegu=False,
        przewoz_10_osob=False,
        srodek_trwaly=False,
        kontekst=kontekst_testowy(),
    )
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn, druga, kontekst=kontekst_testowy(), miesiac="2026-08", kolumna_kosztu="15",
            odliczenie="pelne",
        )
    assert blad.value.kod == "kpir.prawo_rozni_sie_od_rejestru"
    # Wiersz z częściowym prawem bez źródła ma wskazać komendę, którą użytkownik wpisze, a nie nazwę funkcji.
    assert "uzupelnij_podstawe_czesciowego" not in str(blad.value)
    assert f"korekty-vat zrodlo uzupelnij --faktura-zakup {druga} --podstawa" in str(blad.value)
    assert conn.execute(
        "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = ?", (druga,)
    ).fetchone()[0] == 0
    assert conn.execute(
        "SELECT prawo_do_odliczenia FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (druga,)
    ).fetchone()[0] == "czesciowe"


def test_niezarejestrowany_bez_wyboru_ksieguje_caly_vat_w_koszcie(conn, cfg):
    """Firma niezarejestrowana jako czynny podatnik nie odlicza VAT (art. 88 ust. 4 ustawy o VAT),
    więc bez jawnego wyboru cały VAT idzie do kosztu KPiR (art. 23 ust. 1 pkt 43 lit. a PIT).
    Liczby ręcznie: netto 1000,00 + VAT 230,00 = kol. 15 1230,00 zł."""
    faktura = _faktura(conn, nr="NIEZAR-1", netto="1000.00", vat="230.00")

    wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn, faktura, kontekst=kontekst_testowy(), miesiac="2026-08", kolumna_kosztu="15"
    )

    kol15 = conn.execute("SELECT kol15_pozostale_wydatki FROM kpir_wpis WHERE id = ?", (wynik.wpis_id,)).fetchone()[0]
    assert Decimal(kol15) == Decimal("1230.00")
    prawo = conn.execute(
        "SELECT prawo_do_odliczenia FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (faktura,)
    ).fetchone()[0]
    assert prawo == "brak"


def test_zakup_spoza_ksef_bez_importu_nie_ma_vat_nieodliczonego(conn):
    f = _faktura(conn, nr="POZA-KSEF/X/1", netto="1000.00", vat="230.00", zrodlo="poza_ksef")
    with pytest.raises(KpirError, match="nie ma importu VAT") as blad:
        kpir_model.zaksieguj_fakture_zakupu(
            conn, f, miesiac="2026-08", kolumna_kosztu="13", vat_nieodliczony=Decimal("230.00")
        )
    assert blad.value.kod == "kpir.brak_importu_vat"


def test_zakup_spoza_ksef_z_importem_wlicza_nieodliczony_vat_do_kosztu(conn):
    # 10 000 zł netto i VAT importu 2 300 zł nieodliczony (`brak`): koszt 12 300 zł.
    f = _faktura(conn, nr="POZA-KSEF/X/5", netto="10000.00", vat="2300.00", zrodlo="poza_ksef")
    conn.execute(
        "UPDATE faktura_zakupu SET netto_pln = '10000.00', podatek_import_pln = '2300.00' WHERE id = ?", (f,)
    )
    conn.commit()
    wynik = kpir_model.zaksieguj_fakture_zakupu(
        conn, f, miesiac="2026-08", kolumna_kosztu="13", vat_nieodliczony=Decimal("2300.00")
    )
    assert wynik.koszt_w_kpir == Decimal("12300.00")


def test_zakup_spoza_ksef_zwykly_tor_odmawia(conn, cfg):
    # Import usług ma swój tor (zakup-zagraniczny), który zapisuje stronę zakupową rejestru.
    # Zwykły tor zapisałby tu VAT w walucie faktury jako zakup KSeF, więc odmawia.
    f = _faktura(conn, nr="POZA-KSEF/X/2", netto="1000.00", vat="230.00", zrodlo="poza_ksef")
    conn.execute("UPDATE faktura_zakupu SET netto_pln = '1000.00' WHERE id = ?", (f,))
    conn.commit()
    with pytest.raises(NieprawidloweDaneError, match="kpir zaksieguj zakup-zagraniczny") as blad:
        _ksieguj(conn, cfg, f, odliczenie="brak")
    assert blad.value.kod == "kpir.zakup_spoza_ksef_inna_droga"
    assert conn.execute(
        "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = ?", (f,)
    ).fetchone()[0] == 0


def test_zakup_spoza_ksef_przyjmuje_wpis_w_pozniejszym_miesiacu_tego_samego_roku(conn):
    # Koszt uproszczony (art. 22 ust. 4 PIT): wpis w miesiącu po wystawieniu, w tym samym roku.
    f = _faktura(conn, nr="POZA-KSEF/X/3", netto="1000.00", vat="230.00", zrodlo="poza_ksef")
    conn.execute("UPDATE faktura_zakupu SET netto_pln = '1000.00' WHERE id = ?", (f,))
    conn.commit()
    wynik = kpir_model.zaksieguj_fakture_zakupu(conn, f, miesiac="2026-10", kolumna_kosztu="13")
    assert wynik.koszt_w_kpir == Decimal("1000.00")


def test_zakup_spoza_ksef_odmawia_wpisu_w_innym_roku(conn):
    f = _faktura(conn, nr="POZA-KSEF/X/4", netto="1000.00", vat="230.00", zrodlo="poza_ksef")
    conn.execute("UPDATE faktura_zakupu SET netto_pln = '1000.00' WHERE id = ?", (f,))
    conn.commit()
    with pytest.raises(KpirError, match="art. 22 ust. 4") as blad:
        kpir_model.zaksieguj_fakture_zakupu(conn, f, miesiac="2027-01", kolumna_kosztu="13")
    assert blad.value.kod == "kpir.rok_inny_niz_wystawienia"


def test_srodek_netto_powyzej_progu_nie_wchodzi_do_kpir_jako_koszt(conn, cfg):
    # 20 000,00 netto > 10 000 zł: koszt odpisami, nie w miesiącu zakupu (art. 22d ust. 1 PIT).
    # Przy `pelne` wartość początkowa to samo netto.
    f = _faktura(conn, nr="K7", netto="20000.00", vat="4600.00")
    _ksieguj(conn, cfg, f, odliczenie="pelne", srodek=True)
    assert _kol13(conn, f) == Decimal("0")


def test_srodek_powyzej_progu_pojazd_86a_bez_rodzaju_ksieguje_bez_odmowy(conn, cfg):
    # Środek trwały powyżej progu: netto 12 300 zł, VAT 2 829 zł, połowa VAT nieodliczona (1 414,50 zł). Wartość
    # początkowa 13 714,50 zł przekracza 10 000 zł, więc koszt w KPiR to zero (odpisy z ewidencji). Limit z pkt 46,
    # 46a i 47 nie ma tu czego ograniczać: brak rodzaju nie odmawia, a wpis dostaje `bez_limitu`.
    f = _faktura(conn, nr="SP1", netto="12300.00", vat="2829.00")
    _ksieguj(conn, cfg, f, odliczenie="czesciowe", proporcja=POLOWA, podstawa_czesciowego="pojazd_86a", srodek=True)
    assert _kol13(conn, f) == Decimal("0")
    assert conn.execute(
        "SELECT samochod_rodzaj FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = ?", (f,)
    ).fetchone()[0] == "bez_limitu"


def test_srodek_powyzej_progu_z_jawnym_rodzajem_samochodu_odmawia(conn, cfg):
    # Ten sam środek powyżej progu: rodzaj podany wprost (poza majątkiem) nie ma skutku w KPiR, więc program odmawia
    # zamiast go zignorować. Bez wpisu KPiR.
    f = _faktura(conn, nr="SP2", netto="12300.00", vat="2829.00")
    with pytest.raises(KpirError) as blad:
        _ksieguj(
            conn, cfg, f, odliczenie="czesciowe", proporcja=POLOWA, podstawa_czesciowego="pojazd_86a", srodek=True,
            rodzaj_samochodu="poza_majatkiem",
        )
    assert blad.value.kod == "kpir.samochod_srodek_powyzej_progu"
    assert conn.execute(
        "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = ?", (f,)
    ).fetchone()[0] == 0


def test_srodek_ponizej_progu_pojazd_86a_bez_rodzaju_nadal_odmawia(conn, cfg):
    # Netto 1 000 zł + nieodliczone 115 zł = 1 115 zł, poniżej progu: koszt wchodzi do KPiR, więc limit działa i bez
    # rodzaju program odmawia. Brak progu nie zdejmuje limitu z kosztu, który w KPiR zostaje.
    f = _faktura(conn, nr="SP3", netto="1000.00", vat="230.00")
    with pytest.raises(NieprawidloweDaneError) as blad:
        _ksieguj(conn, cfg, f, odliczenie="czesciowe", proporcja=POLOWA, podstawa_czesciowego="pojazd_86a", srodek=True)
    assert blad.value.kod == "kpir.pojazd_86a_bez_rodzaju_samochodu"
    assert conn.execute(
        "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = ?", (f,)
    ).fetchone()[0] == 0


def test_p6_w_zamknietym_miesiacu_kpir_zostawia_date_bez_wpisu(conn, cfg):
    # Ręcznie: faktura wystawiona 5.08.2026, P_6 (wykonanie) 20.07.2026. Dzień operacji to wcześniejszy z obu, czyli
    # 20.07.2026, a lipiec jest zamknięty w KPiR. Wpis w zamkniętym lipcu nie powstaje, a data nie zostaje utrwalona.
    f = _faktura(conn, nr="P6-LIPIEC", netto="1000.00", vat="230.00")
    _plik_z_p6(conn, f, "2026-07-20")
    zamkniecie.zamknij_miesiac(conn, "2026-07")
    with pytest.raises(KpirError) as blad:
        uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg,
            conn,
            f,
            kontekst=kontekst_testowy(),
            miesiac="2026-07",
            kolumna_kosztu="13",
            odliczenie="pelne",
        )
    assert blad.value.kod == "kpir.miesiac_zamkniety"
    assert conn.execute("SELECT data_wykonania FROM faktura_zakupu WHERE id = ?", (f,)).fetchone()[0] is None
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'zakup_data_wykonania_z_xml'"
    ).fetchone()[0] == 0


def _plik_z_p6(conn, faktura_id: int, p6: str) -> None:
    """Podmienia plik zakupu na FA(3) z `P_6`, jak zapisuje go pobieranie z KSeF."""
    katalog = Path(conn.execute("PRAGMA database_list").fetchone()[2]).parent
    sciezka = katalog / f"p6-{faktura_id}.xml"
    sciezka.write_text(f'<Faktura xmlns="{_NS["f"]}"><Fa><P_6>{p6}</P_6></Fa></Faktura>', encoding="utf-8")
    conn.execute("UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?", (str(sciezka), faktura_id))
    conn.commit()


def _xml_korekty(tmp_path, nazwa: str, nr_ksef_oryginalu: str) -> str:
    """Korekta z `NrKSeFFaKorygowanej`, tak jak zapisuje ją pobieranie z KSeF."""
    sciezka = tmp_path / nazwa
    sciezka.write_text(
        f'<Faktura xmlns="{_NS["f"]}"><Fa><DaneFaKorygowanej>'
        f"<NrKSeFFaKorygowanej>{nr_ksef_oryginalu}</NrKSeFFaKorygowanej></DaneFaKorygowanej></Fa></Faktura>",
        encoding="utf-8",
    )
    return str(sciezka)


def _zloz_jpk_recznie(conn, okres: str) -> None:
    """Złożony JPK_V7M za `okres`, tak jak odnotowuje go ręczne złożenie (kanał `inny`, status `przyjete`)."""
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('inny', 'JPK_V7M', ?, '2027-04-20', 'przyjete', 'recznie')",
        (okres,),
    )
    conn.commit()


def _remanent_2027(conn) -> None:
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2027, data_spisu=date(2027, 1, 1), wartosc=Decimal("0"))


def _korekta_do_reprezentacji(conn, tmp_path, *, nr: str) -> int:
    """Korekta -1000,00 zł netto i -230,00 zł VAT do oryginału z reprezentacji. Oryginał nie jest kosztem w KPiR,
    ale ma wiersz rejestru `pelne` (VAT 230,00 zł), więc korekta bierze prawo z niego i zmienia tylko VAT. Korekta
    wystawiona 5.03.2027, otrzymana 10.03.2027 (okres wpływu 2027-03). Zwraca id korekty."""
    oryginal_nr = f"{nr}-ORYG"
    oryginal = _faktura(conn, nr=oryginal_nr, netto="1000.00", vat="230.00")
    conn.execute("UPDATE faktura_zakupu SET reprezentacja = 1 WHERE id = ?", (oryginal,))
    conn.commit()
    rv_model.zasilanie_zakup(conn, oryginal, prawo_do_odliczenia="pelne")
    korekta = _faktura(conn, nr=f"{nr}-KOR", netto="-1000.00", vat="-230.00")
    conn.execute(
        "UPDATE faktura_zakupu SET rodzaj_faktury = 'KOR', data_wystawienia = '2027-03-05', "
        "data_przyjecia_ksef = '2027-03-10', data_nadania_numeru = '2027-03-10', sciezka_xml = ? WHERE id = ?",
        (_xml_korekty(tmp_path, f"{nr}-kor.xml", oryginal_nr), korekta),
    )
    conn.commit()
    return korekta


def _ksieguj_korekte_tylko_vat(conn, cfg, korekta: int) -> uslugi_kpir.WynikZaksiegowaniaZakupu:
    return uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg,
        conn,
        korekta,
        kontekst=kontekst_testowy(),
        miesiac="2027-03",
        kolumna_kosztu="15",
        przyczyna_korekty="pozostale",
    )


def test_korekta_tylko_vat_przy_zlozonym_jpk_niesie_zdanie_z_okresem(conn, cfg, tmp_path):
    # Ręcznie: korekta -1000,00 zł netto i -230,00 zł VAT, wpływ 10.03.2027, okres 2027-03. JPK za marzec złożony,
    # więc wiersz nie wejdzie do złożonego pliku. Wpisu KPiR nie ma, a wynik mówi o okresie i o poleceniach korekty.
    _remanent_2027(conn)
    korekta = _korekta_do_reprezentacji(conn, tmp_path, nr="KT-1")
    _zloz_jpk_recznie(conn, "2027-03")

    wynik = _ksieguj_korekte_tylko_vat(conn, cfg, korekta)

    assert wynik.wpis_id is None
    assert wynik.rejestr_vat_id is not None
    assert wynik.informacja is not None
    assert "2027-03" in wynik.informacja
    assert "jpk v7m --okres 2027-03" in wynik.informacja
    assert "jpk wyslij --okres 2027-03" in wynik.informacja


def test_korekta_tylko_vat_bez_zlozonego_jpk_nie_ma_informacji(conn, cfg, tmp_path):
    # Ten sam układ bez złożonego JPK za marzec: nic nie jest zamknięte, więc wynik nie niesie żadnego zdania.
    _remanent_2027(conn)
    korekta = _korekta_do_reprezentacji(conn, tmp_path, nr="KT-2")

    wynik = _ksieguj_korekte_tylko_vat(conn, cfg, korekta)

    assert wynik.wpis_id is None
    assert wynik.rejestr_vat_id is not None
    assert wynik.informacja is None


@pytest.mark.parametrize(("forma", "wysyla"), [("jdg", True), ("sp_cywilna", False)])
def test_zdanie_korekty_tylko_vat_zalezy_od_formy_prawnej(conn, tmp_path, forma, wysyla):
    # Bramka JPK wysyła z programu tylko za osobę fizyczną. JDG może, spółka cywilna prowadzi KPiR, ale jej PIT płacą
    # wspólnicy, więc zdanie nie obiecuje `jpk wyslij`, tylko podpisanie i wysyłkę poza programem.
    _remanent_2027(conn)
    cfg_formy = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": "1122003017", "nazwa": "kowalski.example Jan Kowalski", "forma_prawna": forma},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
        },
    )
    korekta = _korekta_do_reprezentacji(conn, tmp_path, nr=f"KT-F-{forma}")
    _zloz_jpk_recznie(conn, "2027-03")

    wynik = _ksieguj_korekte_tylko_vat(conn, cfg_formy, korekta)

    assert wynik.informacja is not None
    assert ("jpk wyslij --okres 2027-03" in wynik.informacja) is wysyla
    assert ("poza programem" in wynik.informacja) is (not wysyla)
    assert "jpk v7m --okres 2027-03" in wynik.informacja


def test_cli_korekta_tylko_vat_pokazuje_zdanie_o_zlozonym_jpk(tmp_path, capsys):
    """CLI: korekta zmieniająca tylko VAT (oryginał z reprezentacji, bez wpisu KPiR) przy złożonym JPK za 2027-03 kończy
    się zdaniem o tym okresie. Wcześniej polecenie kończyło się na koszcie i użytkownik nie wiedział, że trzeba skorygować JPK.
    Jdg wysyła z programu, więc zdanie podaje `jpk wyslij`."""
    from eliczydlo.__main__ import main

    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        '[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "1122003017"\n'
        'nazwa = "Testowa"\nforma_prawna = "jdg"\n'
        "[podatnik]\n"
        'imie = "Jan"\nnazwisko = "Kowalski"\n'
        'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n',
        encoding="utf-8",
    )
    conn = db.polacz(tmp_path / "dane" / "k.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    _remanent_2027(conn)
    korekta = _korekta_do_reprezentacji(conn, tmp_path, nr="CLI-KT")
    _zloz_jpk_recznie(conn, "2027-03")
    conn.close()

    kod = main(
        ["--config", str(tmp_path / "config.toml"), "kpir", "zaksieguj", "zakup", "--faktura-id", str(korekta),
         "--miesiac", "2027-03", "--kolumna", "15", "--odliczenie", "pelne", "--przyczyna-korekty", "pozostale"]
    )

    wyjscie = capsys.readouterr().out
    assert kod == 0
    assert "tylko w VAT" in wyjscie
    assert "jpk v7m --okres 2027-03" in wyjscie
    assert "jpk wyslij --okres 2027-03" in wyjscie
