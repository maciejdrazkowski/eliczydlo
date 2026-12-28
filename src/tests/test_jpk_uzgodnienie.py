"""Testy `jpk.uzgodnienie` — stały test antyrozjazdowy KPIR<->JPK (
zadanie): suma netto sprzedaży w JPK_V7M = suma kolumny 9 KPIR za ten
sam okres, z tolerancją na tytuły niepodlegające VAT."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import KonfiguracjaError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.jpk import uzgodnienie
from eliczydlo.klienci import polecenia
from eliczydlo.kpir import model as kpir_model
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.rejestr_vat import nabycie
from eliczydlo.uslugi import oss as uslugi_oss
from tests.conftest import kontekst_testowy, oznacz_podmiot, oznacz_profil_vat
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy, zapisz_xml_sme

_OKRES = "2026-10"


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    # Bez profilu VAT metoda JPK za miesiąc jest nieznana (reguła 5), a WDT z dowodem nie wchodzi do pliku.
    # Testy liczą JPK miesięczny, jak w opisach przy każdym teście (termin za październik to 25.11).
    oznacz_profil_vat(polaczenie)
    kpir_model.zapisz_remanent_poczatkowy(
        polaczenie, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    yield polaczenie
    polaczenie.close()


def _zaksieguj_przychod_z_faktury(
    conn: sqlite3.Connection, faktura_id: int, kwota: str, miesiac: str = _OKRES
) -> int:
    conn.row_factory = sqlite3.Row
    faktura = conn.execute("SELECT * FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()
    return kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac=miesiac,
        data_zdarzenia=date.fromisoformat(faktura["data_wystawienia"]),
        kraj_kontrahenta=faktura["nabywca_kod_kraju"],
        nip_kontrahenta=faktura["nabywca_nip"],
        nazwa_kontrahenta=faktura["nabywca_nazwa"],
        opis=f"Faktura {faktura['numer']}",
        kwota_netto=Decimal(kwota),
        nip_pracodawcow=[],
        nr_ksef=faktura["nr_ksef"],
        zrodlo_id=faktura_id,
    )


def _wdt_w_eur(conn: sqlite3.Connection, *, kwota_kpir: str, netto_pln_kpir: str) -> int:
    """WDT 1000 EUR: rejestr liczy podstawę po kursie VAT 4,2500 (4250,00 zł), KPiR po kursie PIT
    4,2600 (4260,00 zł) zapisanym na fakturze w `netto_pln_kpir`."""
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, data="2026-10-05", pozycje=(("0 WDT", "1000.00", "0.00"),)
    )
    conn.execute(
        "UPDATE faktura_sprzedazy SET waluta = 'EUR', kurs_nbp = '4.2500', netto_pln_kpir = ?, "
        "nabywca_kod_kraju = 'DE', nabywca_rodzaj_id = 'vat_ue' WHERE id = ?",
        (netto_pln_kpir, faktura_id),
    )
    conn.commit()
    rv.zasilanie_sprzedaz(conn, faktura_id)
    # Dowód wywozu z 20.10 jest przed terminem deklaracji za październik (25.11): WDT wchodzi do JPK 0 % w tym miesiącu.
    nabycie.zapisz_dowod(
        conn, faktura_sprzedazy_id=faktura_id, rodzaj="WDT", data_otrzymania=date(2026, 10, 20), dokument="CMR 1/2026"
    )
    _zaksieguj_przychod_z_faktury(conn, faktura_id, kwota_kpir)
    return faktura_id


def test_wdt_w_eur_roznica_kursowa_wyjasniona_gdy_kpir_zgodny_z_kursem_pit(conn):
    _wdt_w_eur(conn, kwota_kpir="4260.00", netto_pln_kpir="4260.00")

    raport = uzgodnienie.uzgodnij(conn, _OKRES)
    assert raport.suma_kpir_kol9 == Decimal("4260.00")
    assert raport.suma_jpk_netto_sprzedaz == Decimal("4250.00")
    assert raport.roznica_niewyjasniona == Decimal("0")
    assert raport.zgodne is True
    assert any("różnica kursowa 10.00" in linia for linia in raport.wyjasnienia)


def test_wdt_w_eur_kwota_kpir_spoza_kursu_pit_zostaje_niewyjasniona(conn):
    # KPiR 4000,00 przy kursie PIT z faktury 4260,00: to błąd zapisu, nie różnica kursowa.
    _wdt_w_eur(conn, kwota_kpir="4000.00", netto_pln_kpir="4260.00")

    raport = uzgodnienie.uzgodnij(conn, _OKRES)
    assert raport.zgodne is False
    assert raport.roznica_niewyjasniona == Decimal("-250.00")


def test_zgodne_gdy_kpir_i_jpk_sie_pokrywaja(conn):
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, data="2026-10-05", pozycje=(("23", "1000.00", "230.00"),)
    )
    rv.zasilanie_sprzedaz(conn, faktura_id)
    _zaksieguj_przychod_z_faktury(conn, faktura_id, "1000.00")

    raport = uzgodnienie.uzgodnij(conn, _OKRES)
    assert raport.suma_kpir_kol9 == Decimal("1000.00")
    assert raport.suma_jpk_netto_sprzedaz == Decimal("1000.00")
    assert raport.zgodne is True
    assert raport.roznica_niewyjasniona == Decimal("0")
    assert raport.wyjasnienia == ()


def test_wnt_w_miesiacu_nie_blokuje_zgodnosci_uzgodnienia(conn):
    """Ręcznie: w październiku 2026 jest faktura sprzedaży 1000,00 zł netto w KPiR i WNT 1000,00 zł netto (230,00 zł
    VAT) w rejestrze nabycia. Ewidencja sprzedaży niesie WNT tylko jako nabycie (K_23/K_24), więc suma JPK to 1000,00 zł,
    KPiR 1000,00 zł, różnica 0,00 zł i raport zgodny. Przed poprawką wiersz WNT szedł do niewyjaśnionych (zgodne False)."""
    faktura_id = _dodaj_fakture_sprzedazy(conn, data="2026-10-05", pozycje=(("23", "1000.00", "230.00"),))
    rv.zasilanie_sprzedaz(conn, faktura_id)
    _zaksieguj_przychod_z_faktury(conn, faktura_id, "1000.00")
    conn.execute(
        "INSERT INTO rejestr_vat_nabycie_towarow (okres, rodzaj, kod_kraju_tin, nr_kontrahenta, nazwa_kontrahenta, "
        "dowod, data_wystawienia, data_obowiazku, waluta, kwota_waluty, kurs, tabela_nbp, netto_pln, "
        "stawka_vat, podatek_pln, prawo_do_odliczenia, vat_do_odliczenia_pln, srodek_trwaly) VALUES (?, 'WNT', 'DE', "
        "'DE123456789', 'Dostawca Testowy GmbH', 'DE-FV/2026/9', '2026-10-10', '2026-10-10', 'PLN', '1000.00', NULL, "
        "NULL, '1000.00', '23', '230.00', 'pelne', '230.00', 0)",
        (_OKRES,),
    )
    conn.commit()

    raport = uzgodnienie.uzgodnij(conn, _OKRES)
    assert raport.suma_kpir_kol9 == Decimal("1000.00")
    assert raport.suma_jpk_netto_sprzedaz == Decimal("1000.00")
    assert raport.roznica_niewyjasniona == Decimal("0")
    assert not raport.niewyjasnione
    assert raport.zgodne is True
    assert any("nabycie DE-FV/2026/9" in linia for linia in raport.wyjasnienia)


def test_sprzedaz_sme_bez_kwot_k_wyjasniona_w_uzgodnieniu(conn, tmp_path):
    # Ręcznie: KPiR ma 5 000,00 zł przychodu z faktury SME, a JPK nie ma jej w żadnej kolumnie K
    # (poza terytorium kraju bez prawa do odliczenia). Różnica to skutek zwolnienia, nie błąd.
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", data="2026-10-05", pozycje=(("zw", "5000.00", "0.00"),)
    )
    # Faktura w złotych zapisuje netto w złotych dla KPiR (`faktury.wystaw`), tak jak na produkcji.
    conn.execute("UPDATE faktura_sprzedazy SET netto_pln_kpir = '5000.00' WHERE id = ?", (faktura_id,))
    conn.commit()
    zapisz_xml_sme(conn, faktura_id, tmp_path, numer="FV/2026/1", dzien=date(2026, 10, 5), kwota="5000.00")
    rv.zasilanie_sprzedaz(conn, faktura_id)
    _zaksieguj_przychod_z_faktury(conn, faktura_id, "5000.00")

    raport = uzgodnienie.uzgodnij(conn, _OKRES)
    assert raport.suma_kpir_kol9 == Decimal("5000.00")
    assert raport.suma_jpk_netto_sprzedaz == Decimal("0")
    assert raport.roznica_niewyjasniona == Decimal("0")
    assert raport.zgodne is True
    assert any("bez kwot w JPK" in linia for linia in raport.wyjasnienia)


def test_sprzedaz_sme_z_inna_kwota_w_kpir_zostaje_niewyjasniona(conn, tmp_path):
    # Ręcznie: faktura SME na 5 000,00 zł, a w KPiR zaksięgowano 50 000,00 zł. To błąd zapisu, nie skutek
    # zwolnienia, więc różnica zostaje niewyjaśniona.
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/2", data="2026-10-06", pozycje=(("zw", "5000.00", "0.00"),)
    )
    conn.execute("UPDATE faktura_sprzedazy SET netto_pln_kpir = '5000.00' WHERE id = ?", (faktura_id,))
    conn.commit()
    zapisz_xml_sme(conn, faktura_id, tmp_path, numer="FV/2026/2", dzien=date(2026, 10, 6), kwota="5000.00")
    rv.zasilanie_sprzedaz(conn, faktura_id)
    _zaksieguj_przychod_z_faktury(conn, faktura_id, "50000.00")

    raport = uzgodnienie.uzgodnij(conn, _OKRES)
    assert raport.roznica_niewyjasniona == Decimal("50000.00")
    assert raport.zgodne is False
    assert any("NIEWYJAŚNIONA" in linia for linia in raport.wyjasnienia)


def test_faktura_niezasilona_do_rejestru_vat_wyjasniona_a_nie_ukryta(conn):
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, data="2026-10-05", pozycje=(("23", "1000.00", "230.00"),)
    )
    # Świadomie BRAK rv.zasilanie_sprzedaz — symulacja zaległości.
    _zaksieguj_przychod_z_faktury(conn, faktura_id, "1000.00")

    raport = uzgodnienie.uzgodnij(conn, _OKRES)
    assert raport.suma_kpir_kol9 == Decimal("1000.00")
    assert raport.suma_jpk_netto_sprzedaz == Decimal("0")
    assert raport.zgodne is False
    assert raport.roznica_niewyjasniona == Decimal("1000.00")
    assert len(raport.wyjasnienia) == 1
    assert "BRAK w rejestrze VAT" in raport.wyjasnienia[0]
    assert str(faktura_id) in raport.wyjasnienia[0]


def test_dowod_wewnetrzny_tolerowany_jako_nie_podlega_vat(conn):
    # Dowód wewnętrzny w kol.9 — tytuł niepodlegający VAT (:
    # dowody wewnętrzne poza ewidencją VAT sprzedaży). Wpisujemy WPROST do
    # kpir_wpis, bez modelu wysokopoziomowego (brak dedykowanej funkcji
    # księgującej dowody wewnętrzne w obecnym zakresie kodu).
    conn.execute(
        """
        INSERT INTO kpir_wpis (
            rok, lp, miesiac, data_zdarzenia, kol8_opis,
            kol9_wartosc_sprzedanych_towarow, kol10_pozostale_przychody,
            kol11_razem_przychod, kol12_zakup_towarow, kol13_koszty_uboczne_zakupu,
            kol14_wynagrodzenia, kol15_pozostale_wydatki, kol16_razem_wydatki,
            kol18_koszty_br, zrodlo_typ
        ) VALUES (2026, 2, ?, '2026-10-15', 'Dowód wewnętrzny testowy',
                  '500.00', '0', '500.00', '0', '0', '0', '0', '0', '0', 'dowod_wewnetrzny')
        """,
        (_OKRES,),
    )
    conn.commit()

    raport = uzgodnienie.uzgodnij(conn, _OKRES)
    assert raport.suma_kpir_kol9 == Decimal("500.00")
    assert raport.suma_jpk_netto_sprzedaz == Decimal("0")
    assert raport.zgodne is True  # w pełni wyjaśnione tolerancją
    assert len(raport.wyjasnienia) == 1
    assert "nie podlega VAT" in raport.wyjasnienia[0]


def test_okres_pusty_zgodny_bez_wyjasnien(conn):
    raport = uzgodnienie.uzgodnij(conn, _OKRES)
    assert raport.zgodne is True
    assert raport.suma_kpir_kol9 == Decimal("0")
    assert raport.wyjasnienia == ()


def test_tekst_raportu_zawiera_okres_i_wynik(conn):
    raport = uzgodnienie.uzgodnij(conn, _OKRES)
    tekst = raport.tekst_raportu()
    assert _OKRES in tekst
    assert "zero niewyjaśnionych rozbieżności" in tekst


def _faktura_mieszana_oss(conn: sqlite3.Connection, *, pozycje: tuple[tuple[str, str, str], ...]) -> int:
    """Faktura z pozycją 2 w procedurze OSS (WSTO, stawka 19 %) z dnia w rejestracji od 1.01.2026."""
    uslugi_oss.zarejestruj(conn, kontekst=kontekst_testowy(reason="test uzgodnienia"), data_rejestracji=date(2026, 1, 1))
    faktura_id = _dodaj_fakture_sprzedazy(conn, data="2026-10-05", pozycje=pozycje)
    conn.execute(
        "UPDATE pozycja_faktury_sprzedazy SET oss_rodzaj = 'wsto', oss_stawka_panstwa = '19', "
        "oss_zrodlo_stawki = 'test: DE 19 %' WHERE faktura_id = ? AND lp = 2",
        (faktura_id,),
    )
    conn.commit()
    return faktura_id


def test_faktura_mieszana_pln_czesc_oss_wyjasniona_osobna_linia(conn):
    # Ręcznie: faktura 8000,00 zł netto = 5000,00 zł 23 % (JPK, K_19) + 3000,00 zł WSTO w procedurze OSS (poza JPK).
    # KPiR ma 8000,00 zł. Różnica 3000,00 zł to część OSS: osobna linia, zero niewyjaśnionych.
    faktura_id = _faktura_mieszana_oss(
        conn, pozycje=(("23", "5000.00", "1150.00"), ("np I", "3000.00", "0.00"))
    )
    rv.zasilanie_sprzedaz(conn, faktura_id)
    _zaksieguj_przychod_z_faktury(conn, faktura_id, "8000.00")

    raport = uzgodnienie.uzgodnij(conn, _OKRES)
    assert raport.suma_jpk_netto_sprzedaz == Decimal("5000.00")
    assert raport.roznica_niewyjasniona == Decimal("0")
    assert raport.zgodne is True
    assert any("3000.00 zł netto w procedurze OSS" in linia for linia in raport.wyjasnienia)


def test_faktura_mieszana_eur_czesc_oss_odjeta_przed_roznica_kursowa(conn):
    # Ręcznie: faktura 1000 EUR netto = 600 EUR 23 % (JPK po kursie VAT 4,2500 = 2550,00 zł) + 400 EUR OSS.
    # KPiR po kursie PIT 4,2600 ma 4260,00 zł. Część OSS po kursie PIT: 4260 x 400 / 1000 = 1704,00 zł.
    # KPiR bez OSS: 4260,00 - 1704,00 = 2556,00 zł. Różnica kursowa: 2556,00 - 2550,00 = 6,00 zł.
    # Razem 1704,00 + 6,00 = 1710,00 zł = 4260,00 - 2550,00.
    faktura_id = _faktura_mieszana_oss(
        conn, pozycje=(("23", "600.00", "138.00"), ("np I", "400.00", "0.00"))
    )
    conn.execute(
        "UPDATE faktura_sprzedazy SET waluta = 'EUR', kurs_nbp = '4.2500', netto_pln_kpir = '4260.00', "
        "nabywca_kod_kraju = 'DE', nabywca_rodzaj_id = 'brak_id' WHERE id = ?",
        (faktura_id,),
    )
    conn.commit()
    rv.zasilanie_sprzedaz(conn, faktura_id)
    _zaksieguj_przychod_z_faktury(conn, faktura_id, "4260.00")

    raport = uzgodnienie.uzgodnij(conn, _OKRES)
    assert raport.suma_jpk_netto_sprzedaz == Decimal("2550.00")
    assert raport.roznica_niewyjasniona == Decimal("0")
    assert raport.zgodne is True
    assert any("część w procedurze OSS 1704.00 zł" in linia for linia in raport.wyjasnienia)
    assert any("różnica kursowa 6.00 zł" in linia for linia in raport.wyjasnienia)


def test_stary_wiersz_bez_oss_netto_nie_daje_falszywej_rozbieznosci(conn):
    """Ręcznie: faktura 8000,00 zł netto = 5000,00 zł 23 % + 3000,00 zł WSTO w procedurze OSS (rejestracja od 1.01.2026).
    Wiersz sprzed migracji 0343 ma `oss_netto` 0 i całe 8000,00 zł w K (3000,00 zł OSS nie zostało wyjęte z K).
    KPiR 8000,00 zł, JPK 8000,00 zł: zgodne, bez linii OSS. Gdyby część OSS liczyła się z dat rejestracji,
    3000,00 zł byłoby odjęte od KPiR i 3000,00 zł zostałoby niewyjaśnione."""
    faktura_id = _faktura_mieszana_oss(
        conn, pozycje=(("23", "5000.00", "1150.00"), ("np I", "3000.00", "0.00"))
    )
    rv.zasilanie_sprzedaz(conn, faktura_id)
    conn.execute(
        "UPDATE rejestr_vat_sprzedaz SET oss_procedura = 0, k_11 = '3000.00', oss_netto = '0' "
        "WHERE faktura_sprzedazy_id = ?",
        (faktura_id,),
    )
    conn.commit()
    _zaksieguj_przychod_z_faktury(conn, faktura_id, "8000.00")

    raport = uzgodnienie.uzgodnij(conn, _OKRES)
    assert raport.suma_jpk_netto_sprzedaz == Decimal("8000.00")
    assert raport.roznica_niewyjasniona == Decimal("0")
    assert raport.zgodne is True
    assert not any("procedurze OSS" in linia for linia in raport.wyjasnienia)


def test_faktura_wystawiona_przed_wykonaniem_wyjasniona_przesunieciem_okresu(conn):
    """Faktura 1000,00 netto wystawiona 30.09, usługa wykonana 02.10. KPiR ma przychód we wrześniu (art. 14 ust. 1c
    PIT: nie później niż wystawienie), rejestr VAT w październiku (art. 19a ust. 1 VAT: wykonanie).
    Ręcznie: wrzesień KPiR 1000,00 − JPK 0,00 = 1000,00 wyjaśnione, niewyjaśniona 0,00; październik
    JPK 1000,00 − KPiR 0,00 = −1000,00 wyjaśnione, niewyjaśniona 0,00. Przed poprawką oba miesiące zgłaszały
    rozbieżność niewyjaśnioną: 1000,00 we wrześniu i −1000,00 w październiku."""
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/9", data="2026-09-30", pozycje=(("23", "1000.00", "230.00"),)
    )
    conn.execute("UPDATE faktura_sprzedazy SET data_sprzedazy = '2026-10-02' WHERE id = ?", (faktura_id,))
    conn.commit()
    rv.zasilanie_sprzedaz(conn, faktura_id)
    _zaksieguj_przychod_z_faktury(conn, faktura_id, "1000.00", miesiac="2026-09")

    wrzesien = uzgodnienie.uzgodnij(conn, "2026-09")
    pazdziernik = uzgodnienie.uzgodnij(conn, "2026-10")

    assert wrzesien.suma_kpir_kol9 == Decimal("1000.00")
    assert wrzesien.suma_jpk_netto_sprzedaz == Decimal("0")
    assert wrzesien.roznica_niewyjasniona == Decimal("0")
    assert any("przesunięcie okresu" in w and "KPiR za 2026-09" in w for w in wrzesien.wyjasnienia)
    assert pazdziernik.suma_jpk_netto_sprzedaz == Decimal("1000.00")
    assert pazdziernik.roznica_niewyjasniona == Decimal("0")
    assert any("rejestr VAT za 2026-10" in w for w in pazdziernik.wyjasnienia)


def test_uzgodnienie_odmawia_spolce_bez_kpir(conn, tmp_path):
    """Spółka z o.o. nie prowadzi KPiR, więc uzgodnienie KPiR z JPK nie ma z czym zestawiać. Przed poprawką
    `polecenia.uzgodnij_kpir_jpk` zwracało raport, a każda faktura spółki była zgłaszana jako BRAK wpisu KPiR.
    Odmowa `KonfiguracjaError` pada przed odczytem rejestru (okno i strona idą tą funkcją). JDG przechodzi bez zmian."""
    spolka = Konfiguracja(katalog_glowny=tmp_path, dane_surowe={"firma": {"forma_prawna": "sp_zoo"}})
    jdg = Konfiguracja(katalog_glowny=tmp_path, dane_surowe={"firma": {"forma_prawna": "jdg"}})

    with pytest.raises(KonfiguracjaError):
        polecenia.uzgodnij_kpir_jpk(spolka, conn, _OKRES, kontekst=None)

    assert polecenia.uzgodnij_kpir_jpk(jdg, conn, _OKRES, kontekst=None).zgodne


def _raport_kasy_23(conn: sqlite3.Connection, *, okres: str, dowod: str, data: str, brutto: str) -> None:
    """Raport kasy (RO) 23 %: netto i podatek liczone ręcznie z brutto (brutto / 1,23)."""
    netto, podatek = {"1230.00": ("1000.00", "230.00")}[brutto]
    conn.execute(
        "INSERT INTO rejestr_vat_raport_kasy (okres, dowod_sprzedazy, data_raportu, stawka, "
        "brutto, netto, podatek, k_19, k_20) VALUES (?, ?, ?, '23', ?, ?, ?, ?, ?)",
        (okres, dowod, data, brutto, netto, podatek, netto, podatek),
    )
    conn.commit()


def _przychod_bez_faktury(conn: sqlite3.Connection, *, miesiac: str, kwota: str) -> None:
    """Ręczny przychód KPiR bez faktury: `zrodlo_id` pusty, jak w `kpir zaksieguj przychod` bez `--faktura-id`."""
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac=miesiac,
        data_zdarzenia=date(2026, int(miesiac[5:]), 12),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Klient z kasy",
        opis="Sprzedaż z kasy",
        kwota_netto=Decimal(kwota),
        nip_pracodawcow=[],
    )


def test_raport_kasy_zgodny_z_przychodem_bez_faktury_w_kpir(conn):
    # Ręcznie: RO brutto 1230,00 zł przy 23 % daje netto 1000,00 zł i VAT 230,00 zł. KPiR ma 1000,00 zł
    # przychodu bez faktury, więc JPK (netto z RO) i KPiR się zgadzają.
    _raport_kasy_23(conn, okres=_OKRES, dowod="RO/2026/0001", data="2026-10-12", brutto="1230.00")
    _przychod_bez_faktury(conn, miesiac=_OKRES, kwota="1000.00")

    raport = uzgodnienie.uzgodnij(conn, _OKRES)
    assert raport.suma_kpir_kol9 == Decimal("1000.00")
    assert raport.suma_jpk_netto_sprzedaz == Decimal("1000.00")
    assert raport.roznica_niewyjasniona == Decimal("0")
    assert raport.zgodne is True
    assert any("zgodny z raportami kasy" in linia for linia in raport.wyjasnienia)


def test_faktura_do_paragonu_nie_liczy_sie_drugi_raz_obok_raportu_kasy(conn):
    # Ręcznie: RO netto 1000,00 zł (brutto 1230,00 przy 23 %) i faktura do paragonu FV/2026/20 netto 100,00 zł.
    # JPK ma sumę 1000,00 zł (sama RO), KPiR 1000,00 zł przychodu bez faktury: zgodne, a FP jest tylko wyjaśnieniem.
    _raport_kasy_23(conn, okres=_OKRES, dowod="RO/2026/0001", data="2026-10-12", brutto="1230.00")
    _przychod_bez_faktury(conn, miesiac=_OKRES, kwota="1000.00")
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/20", data="2026-10-14", pozycje=(("23", "100.00", "23.00"),)
    )
    conn.execute("UPDATE faktura_sprzedazy SET faktura_do_paragonu = 1 WHERE id = ?", (faktura_id,))
    conn.commit()
    rv.zasilanie_sprzedaz(conn, faktura_id)

    raport = uzgodnienie.uzgodnij(conn, _OKRES)
    assert raport.suma_kpir_kol9 == Decimal("1000.00")
    assert raport.suma_jpk_netto_sprzedaz == Decimal("1000.00")
    assert raport.roznica_niewyjasniona == Decimal("0")
    assert raport.zgodne is True
    assert any("FV/2026/20" in linia for linia in raport.wyjasnienia)


def test_raport_kasy_bez_wpisu_w_kpir_zostaje_niewyjasniony(conn):
    # Ręcznie: RO netto 1000,00 zł, KPiR 0 zł. JPK ma 1000,00 zł sprzedaży, KPiR 0 zł: różnica -1000,00 zł.
    _raport_kasy_23(conn, okres=_OKRES, dowod="RO/2026/0001", data="2026-10-12", brutto="1230.00")

    raport = uzgodnienie.uzgodnij(conn, _OKRES)
    assert raport.suma_jpk_netto_sprzedaz == Decimal("1000.00")
    assert raport.roznica_niewyjasniona == Decimal("-1000.00")
    assert raport.zgodne is False
    assert any("NIEWYJAŚNIONA" in linia for linia in raport.wyjasnienia)


def _faktura_w_rejestrze(
    conn: sqlite3.Connection,
    *,
    seria: str,
    nr: int,
    data: str,
    pozycje: tuple[tuple[str, str, str], ...],
    eur: bool = False,
    z_rejestrem: bool = True,
) -> int:
    """Faktura w rejestrze VAT, której seria jest ZAL albo ROZ. Kwoty idą z pozycji, jak u FV, a seria
    zmienia się po zasileniu, bo rejestr ZAL/ROZ bierze kwoty z XML, którego ten test nie buduje."""
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer=f"FV/2026/{nr}", data=data, pozycje=pozycje
    )
    if eur:
        # Kurs VAT 4,2500 z testu WDT; netto w złotych po tym kursie (netto z pozycji × 4,25).
        netto_pln = (Decimal(pozycje[0][1]) * Decimal("4.25")).quantize(Decimal("0.01"))
        conn.execute(
            "UPDATE faktura_sprzedazy SET waluta = 'EUR', kurs_nbp = '4.2500', netto_pln_kpir = ?, "
            "nabywca_kod_kraju = 'DE', nabywca_rodzaj_id = 'vat_ue' WHERE id = ?",
            (str(netto_pln), faktura_id),
        )
        conn.commit()
    if z_rejestrem:
        rv.zasilanie_sprzedaz(conn, faktura_id)
    if eur and z_rejestrem:
        # Dowód wywozu z 20. dnia miesiąca faktury jest przed terminem deklaracji za ten miesiąc: WDT 0 % w nim.
        nabycie.zapisz_dowod(
            conn,
            faktura_sprzedazy_id=faktura_id,
            rodzaj="WDT",
            data_otrzymania=date.fromisoformat(data[:8] + "20"),
            dokument=f"CMR {nr}/2026",
        )
    conn.execute(
        "UPDATE faktura_sprzedazy SET seria = ?, numer = ? WHERE id = ?",
        (seria, f"{seria}/2026/{nr}", faktura_id),
    )
    conn.commit()
    return faktura_id


def _rozlicz_zaliczke(conn: sqlite3.Connection, *, roz_id: int, zal_id: int) -> None:
    conn.execute(
        "INSERT INTO rozliczenie_zaliczki (rozliczenie_id, zaliczka_id) VALUES (?, ?)", (roz_id, zal_id)
    )
    conn.commit()


def test_zaliczka_bez_wpisu_w_kpir_wyjasniona_w_miesiacu_wystawienia(conn):
    # Ręcznie: zaliczka netto 3000,00 zł (VAT 690,00 zł) w październiku. Zaliczka nie jest przychodem w KPiR,
    # więc JPK ma 3000,00 zł, KPiR 0 zł: różnica -3000,00 zł jest wyjaśniona zaliczką.
    _faktura_w_rejestrze(
        conn, seria="ZAL", nr=1, data="2026-10-05", pozycje=(("23", "3000.00", "690.00"),)
    )

    raport = uzgodnienie.uzgodnij(conn, _OKRES)
    assert raport.suma_jpk_netto_sprzedaz == Decimal("3000.00")
    assert raport.roznica_niewyjasniona == Decimal("0")
    assert raport.zgodne is True
    assert any("zaliczka nie jest przychodem" in linia for linia in raport.wyjasnienia)


def test_rozliczenie_zaliczki_pln_wyjasnione_pelnym_netto_w_kpir(conn):
    # Ręcznie: zaliczka 3000,00 zł netto w październiku, rozliczona fakturą ROZ w listopadzie, na którą
    # KPiR bierze pełne netto zamówienia 10000,00 zł. JPK w listopadzie ma resztę 7000,00 zł.
    # 10000,00 - 7000,00 = 3000,00 zł = zaliczka, więc listopad zgodny.
    zal_id = _faktura_w_rejestrze(
        conn, seria="ZAL", nr=1, data="2026-10-05", pozycje=(("23", "3000.00", "690.00"),)
    )
    roz_id = _faktura_w_rejestrze(
        conn, seria="ROZ", nr=2, data="2026-11-05", pozycje=(("23", "7000.00", "1610.00"),)
    )
    _rozlicz_zaliczke(conn, roz_id=roz_id, zal_id=zal_id)
    _zaksieguj_przychod_z_faktury(conn, roz_id, "10000.00", miesiac="2026-11")

    listopad = uzgodnienie.uzgodnij(conn, "2026-11")
    assert listopad.suma_kpir_kol9 == Decimal("10000.00")
    assert listopad.suma_jpk_netto_sprzedaz == Decimal("7000.00")
    assert listopad.roznica_niewyjasniona == Decimal("0")
    assert listopad.zgodne is True

    pazdziernik = uzgodnienie.uzgodnij(conn, _OKRES)
    assert pazdziernik.roznica_niewyjasniona == Decimal("0")
    assert pazdziernik.zgodne is True


def test_rozliczenie_zaliczki_bez_wiersza_w_rejestrze_zostaje_niewyjasnione(conn):
    # Ręcznie: zaliczka 3000,00 zł rozliczona w ROZ, ale nigdy nie zasilona do rejestru. Listopad: KPiR
    # 10000,00 zł, JPK 7000,00 zł, a program nie zna zaliczki, więc różnica 3000,00 zł zostaje niewyjaśniona.
    zal_id = _faktura_w_rejestrze(
        conn, seria="ZAL", nr=1, data="2026-10-05", pozycje=(("23", "3000.00", "690.00"),),
        z_rejestrem=False,
    )
    roz_id = _faktura_w_rejestrze(
        conn, seria="ROZ", nr=2, data="2026-11-05", pozycje=(("23", "7000.00", "1610.00"),)
    )
    _rozlicz_zaliczke(conn, roz_id=roz_id, zal_id=zal_id)
    _zaksieguj_przychod_z_faktury(conn, roz_id, "10000.00", miesiac="2026-11")

    raport = uzgodnienie.uzgodnij(conn, "2026-11")
    assert raport.roznica_niewyjasniona == Decimal("3000.00")
    assert raport.zgodne is False


def test_rozliczenie_zaliczki_w_eur_roznica_kursowa_bez_zaliczki(conn):
    # Ręcznie: zaliczka 1000 EUR po kursie VAT 4,2500 = 4250,00 zł (październik, bez KPiR). ROZ 3000 EUR
    # po kursie PIT 4,2600 = 12780,00 zł w KPiR; w rejestrze reszta 2000 EUR po 4,2500 = 8500,00 zł.
    # Listopad: 12780,00 - 8500,00 - 4250,00 = 30,00 zł różnicy kursowej; zaliczka 4250,00 zł nie jest
    # różnicą kursową.
    zal_id = _faktura_w_rejestrze(
        conn, seria="ZAL", nr=1, data="2026-10-05", pozycje=(("0 WDT", "1000.00", "0.00"),), eur=True
    )
    roz_id = _faktura_w_rejestrze(
        conn, seria="ROZ", nr=2, data="2026-11-05", pozycje=(("0 WDT", "2000.00", "0.00"),), eur=True
    )
    conn.execute("UPDATE faktura_sprzedazy SET netto_pln_kpir = '12780.00' WHERE id = ?", (roz_id,))
    conn.commit()
    _rozlicz_zaliczke(conn, roz_id=roz_id, zal_id=zal_id)
    _zaksieguj_przychod_z_faktury(conn, roz_id, "12780.00", miesiac="2026-11")

    listopad = uzgodnienie.uzgodnij(conn, "2026-11")
    assert listopad.suma_jpk_netto_sprzedaz == Decimal("8500.00")
    assert any("różnica kursowa 30.00" in linia for linia in listopad.wyjasnienia)
    assert listopad.roznica_niewyjasniona == Decimal("0")
    assert listopad.zgodne is True


def _faktura_kasowa(conn: sqlite3.Connection, *, nr: int) -> int:
    """Faktura 23 % na metodzie kasowej, wystawiona 5.10.2026. Rejestr niesie całą fakturę z `kasowa = 1`
    (migracja 0231), a JPK bierze z niej części z dni zapłaty przez `podatki.vat_kasowy`."""
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer=f"FV/2026/{nr}", data="2026-10-05", pozycje=(("23", "1000.00", "230.00"),)
    )
    rv.zasilanie_sprzedaz(conn, faktura_id)
    conn.execute("UPDATE rejestr_vat_sprzedaz SET kasowa = 1 WHERE faktura_sprzedazy_id = ?", (faktura_id,))
    conn.commit()
    return faktura_id


def test_kasowa_bez_zaplaty_w_okresie_nie_wchodzi_do_jpk_a_kpir_wyjasniony(conn):
    """Ręcznie: faktura 1000,00 zł netto wykonana w październiku, bez zapłaty. JPK za październik nie ma ani
    grosza (VAT idzie z zapłaty, art. 21 ust. 1 ustawy o VAT), KPiR ma 1000,00 zł, różnica 1000,00 zł wyjaśniona
    metodą kasową. Przed poprawką wiersz z `kasowa = 1` wchodził do sumy JPK: 1000,00 zł zamiast 0,00 zł."""
    faktura_id = _faktura_kasowa(conn, nr=1)
    _zaksieguj_przychod_z_faktury(conn, faktura_id, "1000.00")

    raport = uzgodnienie.uzgodnij(conn, _OKRES)
    assert raport.suma_jpk_netto_sprzedaz == Decimal("0.00")
    assert raport.suma_kpir_kol9 == Decimal("1000.00")
    assert any("metoda kasowa" in linia for linia in raport.wyjasnienia)
    assert raport.zgodne is True


def test_kasowa_zaplata_w_listopadzie_wyjasniona_przychodem_z_pazdziernika(conn):
    """Ręcznie: faktura z października (1000,00 zł netto, 230,00 zł VAT) zapłacona 5.11.2026 w całości (1230,00 zł).
    Listopad: JPK ma część z zapłaty 1000,00 zł netto, KPiR listopad 0,00 zł. Różnica -1000,00 zł wyjaśniona
    przychodem w KPiR za październik. Przed poprawką listopad w JPK był 0,00 zł (rejestr czytany z jego okresu)."""
    faktura_id = _faktura_kasowa(conn, nr=1)
    conn.execute(
        "INSERT INTO vat_kasowy_zaplata (faktura_sprzedazy_id, data_zaplaty, kwota_brutto) VALUES (?, ?, ?)",
        (faktura_id, "2026-11-05", "1230.00"),
    )
    conn.commit()
    _zaksieguj_przychod_z_faktury(conn, faktura_id, "1000.00")

    listopad = uzgodnienie.uzgodnij(conn, "2026-11")
    assert listopad.suma_jpk_netto_sprzedaz == Decimal("1000.00")
    assert listopad.suma_kpir_kol9 == Decimal("0")
    assert any("metoda kasowa" in linia for linia in listopad.wyjasnienia)
    assert listopad.zgodne is True


def test_faktura_do_paragonu_poza_suma_jpk_a_kpir_wyjasniony(conn):
    """Ręcznie: faktura do paragonu 1000,00 zł netto (230,00 zł VAT) w październiku. Sprzedaż jest w raporcie kasy RO,
    więc FP nie wchodzi do sum JPK (jak w deklaracji): JPK 0,00 zł, KPiR 1000,00 zł, różnica wyjaśniona jako FP.
    Przed poprawką wiersz z typem FP szedł do sumy: 1000,00 zł zamiast 0,00 zł."""
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/3", data="2026-10-12", pozycje=(("23", "1000.00", "230.00"),)
    )
    conn.execute("UPDATE faktura_sprzedazy SET faktura_do_paragonu = 1 WHERE id = ?", (faktura_id,))
    conn.commit()
    rv.zasilanie_sprzedaz(conn, faktura_id)
    _zaksieguj_przychod_z_faktury(conn, faktura_id, "1000.00")

    raport = uzgodnienie.uzgodnij(conn, _OKRES)
    assert raport.suma_jpk_netto_sprzedaz == Decimal("0")
    assert any("paragonu" in linia for linia in raport.wyjasnienia)
    assert raport.zgodne is True


def test_wdt_bez_dowodu_wykazane_w_pozniejszym_okresie_wyjasnione_w_obu_miesiacach(conn):
    """Ręcznie: WDT 1000,00 zł netto z 15.09.2026, stawka krajowa 23 %, bez dowodu wywozu przed terminem. Wrzesień:
    KPiR 1000,00 zł, JPK 0,00 zł (dostawa wykazana w późniejszym okresie), różnica wyjaśniona WDT. Listopad, gdzie
    JPK ją wykazuje (K_19 1000,00 zł), KPiR 0,00 zł, różnica -1000,00 zł wyjaśniona przychodem z września.
    Przed poprawką wrzesień dostawał 1000,00 zł z rejestru zamiast 0,00 zł."""
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/4", data="2026-09-15", pozycje=(("0 WDT", "1000.00", "0.00"),)
    )
    conn.execute(
        "UPDATE faktura_sprzedazy SET nabywca_kod_kraju = 'DE', nabywca_rodzaj_id = 'vat_ue' WHERE id = ?",
        (faktura_id,),
    )
    conn.commit()
    rv.zasilanie_sprzedaz(conn, faktura_id)
    nabycie.zapisz_stawke_krajowa(conn, faktura_sprzedazy_id=faktura_id, stawka_vat="23", cena="netto")
    _zaksieguj_przychod_z_faktury(conn, faktura_id, "1000.00", miesiac="2026-09")

    wrzesien = uzgodnienie.uzgodnij(conn, "2026-09")
    assert wrzesien.suma_jpk_netto_sprzedaz == Decimal("0")
    assert wrzesien.zgodne is True
    assert any("WDT" in linia for linia in wrzesien.wyjasnienia)

    listopad = uzgodnienie.uzgodnij(conn, "2026-11")
    assert listopad.suma_jpk_netto_sprzedaz == Decimal("1000.00")
    assert listopad.zgodne is True


def test_wdt_bez_stawki_krajowej_pokazuje_odmowe_jpk_i_nie_jest_zgodne(conn):
    """Ręcznie: WDT 1000,00 zł netto z 15.09.2026, bez dowodu wywozu i bez wpisanej stawki krajowej. Wrzesień: KPiR
    1000,00 zł, JPK 0,00 zł, niewyjaśnione 1000,00 zł, a wiersz w rejestrze VAT jest. Listopad: KPiR 0,00 zł, JPK
    0,00 zł, różnica 0,00 zł, ale plik JPK odmawia tej dostawy, więc raport podaje odmowę i nie mówi „zgodne”."""
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/4", data="2026-09-15", pozycje=(("0 WDT", "1000.00", "0.00"),)
    )
    conn.execute(
        "UPDATE faktura_sprzedazy SET nabywca_kod_kraju = 'DE', nabywca_rodzaj_id = 'vat_ue' WHERE id = ?",
        (faktura_id,),
    )
    conn.commit()
    rv.zasilanie_sprzedaz(conn, faktura_id)
    _zaksieguj_przychod_z_faktury(conn, faktura_id, "1000.00", miesiac="2026-09")

    wrzesien = uzgodnienie.uzgodnij(conn, "2026-09")
    assert wrzesien.roznica_niewyjasniona == Decimal("1000.00")
    assert any("FV/2026/4" in linia and "jest w rejestrze VAT" in linia for linia in wrzesien.niewyjasnione)
    assert not any("BRAK w rejestrze VAT" in linia for linia in wrzesien.wyjasnienia)

    listopad = uzgodnienie.uzgodnij(conn, "2026-11")
    assert listopad.suma_jpk_netto_sprzedaz == Decimal("0")
    assert listopad.roznica_niewyjasniona == Decimal("0")
    assert any(
        linia.startswith("poza JPK za 2026-11: ") and "FV/2026/4" in linia for linia in listopad.niewyjasnione
    )
    assert listopad.zgodne is False


def test_dwa_znoszace_sie_braki_nie_daja_zgodnosci(conn):
    """Ręcznie: faktura A za 1000,00 zł netto jest w rejestrze VAT za październik, a nie w KPiR. Faktura B za
    1000,00 zł netto jest w KPiR, a nie w rejestrze VAT. Suma KPiR 1000,00 zł = suma JPK 1000,00 zł, więc różnica
    sum wynosi 0,00 zł, ale obie pozycje są niewyjaśnione. Przed poprawką raport mówił „zgodne”."""
    faktura_a = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", data="2026-10-05", pozycje=(("23", "1000.00", "230.00"),)
    )
    rv.zasilanie_sprzedaz(conn, faktura_a)
    faktura_b = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/2", data="2026-10-06", pozycje=(("23", "1000.00", "230.00"),)
    )
    _zaksieguj_przychod_z_faktury(conn, faktura_b, "1000.00")

    raport = uzgodnienie.uzgodnij(conn, _OKRES)
    assert raport.suma_kpir_kol9 == Decimal("1000.00")
    assert raport.suma_jpk_netto_sprzedaz == Decimal("1000.00")
    assert raport.roznica_niewyjasniona == Decimal("0")
    assert raport.zgodne is False
    assert len(raport.niewyjasnione) == 2
    assert any(f"faktura_sprzedazy_id={faktura_a}:" in linia and "BRAK odpowiadającego" in linia
               for linia in raport.niewyjasnione)
    assert any(f"faktura_sprzedazy_id={faktura_b} " in linia and "BRAK w rejestrze VAT" in linia
               for linia in raport.niewyjasnione)


def test_dwie_faktury_pln_z_inna_kwota_w_kpir_nie_znosza_sie_w_zgodnosc(conn):
    """Ręcznie: faktura A za 1000,00 zł netto ma w KPiR 900,00 zł (−100,00 zł), faktura B za 1000,00 zł netto ma w KPiR
    1100,00 zł (+100,00 zł). Suma KPiR 2000,00 zł = suma JPK 2000,00 zł, różnica sum 0,00 zł, ale obie kwoty są
    niewyjaśnione. Przed poprawką raport mówił „zgodne”."""
    faktura_a = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", data="2026-10-05", pozycje=(("23", "1000.00", "230.00"),)
    )
    rv.zasilanie_sprzedaz(conn, faktura_a)
    _zaksieguj_przychod_z_faktury(conn, faktura_a, "900.00")
    faktura_b = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/2", data="2026-10-06", pozycje=(("23", "1000.00", "230.00"),)
    )
    rv.zasilanie_sprzedaz(conn, faktura_b)
    _zaksieguj_przychod_z_faktury(conn, faktura_b, "1100.00")

    raport = uzgodnienie.uzgodnij(conn, _OKRES)
    assert raport.suma_kpir_kol9 == Decimal("2000.00")
    assert raport.suma_jpk_netto_sprzedaz == Decimal("2000.00")
    assert raport.roznica_niewyjasniona == Decimal("0")
    assert raport.zgodne is False
    assert len(raport.niewyjasnione) == 2


def test_faktura_w_rejestrze_bez_wpisu_kpir_zostaje_niewyjasniona(conn):
    """Ręcznie: faktura za 1000,00 zł netto jest w rejestrze VAT za październik, a w KPiR nie ma jej wpisu. Suma JPK
    1000,00 zł, suma KPiR 0,00 zł, różnica −1000,00 zł, niewyjaśniona w całości."""
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/3", data="2026-10-07", pozycje=(("23", "1000.00", "230.00"),)
    )
    rv.zasilanie_sprzedaz(conn, faktura_id)

    raport = uzgodnienie.uzgodnij(conn, _OKRES)
    assert raport.suma_kpir_kol9 == Decimal("0")
    assert raport.suma_jpk_netto_sprzedaz == Decimal("1000.00")
    assert raport.roznica_niewyjasniona == Decimal("-1000.00")
    assert raport.zgodne is False
    assert len(raport.niewyjasnione) == 1
    assert "BRAK odpowiadającego wpisu KPIR" in raport.niewyjasnione[0]


def _kasowa_10000(conn: sqlite3.Connection) -> int:
    """Faktura 23 % na metodzie kasowej, wystawiona 5.10.2026: 10000,00 zł netto, 2300,00 zł VAT."""
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/7", data="2026-10-05", pozycje=(("23", "10000.00", "2300.00"),)
    )
    rv.zasilanie_sprzedaz(conn, faktura_id)
    conn.execute("UPDATE rejestr_vat_sprzedaz SET kasowa = 1 WHERE faktura_sprzedazy_id = ?", (faktura_id,))
    conn.commit()
    return faktura_id


def test_kasowa_kwota_kpir_inna_niz_faktura_zostaje_niewyjasniona(conn):
    """Ręcznie: faktura kasowa 10000,00 zł netto wykonana w październiku, bez zapłaty, więc JPK za październik 0,00 zł.
    KPiR ma 1000,00 zł. Metoda kasowa nie tłumaczy kwoty spoza faktury, więc 1000,00 zł zostaje niewyjaśnione.
    Przed poprawką wiersz szedł jako „metoda kasowa — wyjaśnione”, zgodne True."""
    faktura_id = _kasowa_10000(conn)
    _zaksieguj_przychod_z_faktury(conn, faktura_id, "1000.00")

    raport = uzgodnienie.uzgodnij(conn, _OKRES)
    assert raport.suma_jpk_netto_sprzedaz == Decimal("0.00")
    assert raport.suma_kpir_kol9 == Decimal("1000.00")
    assert raport.roznica_niewyjasniona == Decimal("1000.00")
    assert len(raport.niewyjasnione) == 1
    assert raport.zgodne is False


def test_kasowa_zaplata_z_kpir_innej_kwoty_zostaje_niewyjasniona(conn):
    """Ręcznie: faktura kasowa 10000,00 zł netto z października, zapłacona 5.11.2026 w całości (12300,00 zł brutto).
    JPK listopad to 10000,00 zł. KPiR za październik ma 1000,00 zł, nie 10000,00 zł, więc przychód z października nie
    tłumaczy listopadowego JPK: różnica -10000,00 zł zostaje niewyjaśniona. Przed poprawką listopad był zgodny."""
    faktura_id = _kasowa_10000(conn)
    conn.execute(
        "INSERT INTO vat_kasowy_zaplata (faktura_sprzedazy_id, data_zaplaty, kwota_brutto) VALUES (?, ?, ?)",
        (faktura_id, "2026-11-05", "12300.00"),
    )
    conn.commit()
    _zaksieguj_przychod_z_faktury(conn, faktura_id, "1000.00")

    listopad = uzgodnienie.uzgodnij(conn, "2026-11")
    assert listopad.suma_jpk_netto_sprzedaz == Decimal("10000.00")
    assert listopad.roznica_niewyjasniona == Decimal("-10000.00")
    assert listopad.zgodne is False


def test_faktura_do_paragonu_z_kpir_innej_kwoty_zostaje_niewyjasniona(conn):
    """Ręcznie: faktura do paragonu 1000,00 zł netto w październiku, w KPiR 500,00 zł. FP jest poza JPK, więc JPK 0,00 zł,
    a różnica 500,00 zł zostaje niewyjaśniona: wyjaśnia FP tylko cały przychód z faktury. Przed poprawką zgodne True."""
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/8", data="2026-10-12", pozycje=(("23", "1000.00", "230.00"),)
    )
    conn.execute("UPDATE faktura_sprzedazy SET faktura_do_paragonu = 1 WHERE id = ?", (faktura_id,))
    conn.commit()
    rv.zasilanie_sprzedaz(conn, faktura_id)
    _zaksieguj_przychod_z_faktury(conn, faktura_id, "500.00")

    raport = uzgodnienie.uzgodnij(conn, _OKRES)
    assert raport.suma_jpk_netto_sprzedaz == Decimal("0")
    assert raport.roznica_niewyjasniona == Decimal("500.00")
    assert raport.zgodne is False


def test_korekta_eur_czesc_oss_liczona_ze_znakiem_wiersza(conn):
    # Ręcznie: korekta FK w EUR. Przed: linia krajowa 23 % 1000 EUR i linia OSS (WSTO) 1000 EUR. Po: obie 900 EUR.
    # Netto w walucie ze znakiem wiersza: -1000 - 1000 + 900 + 900 = -200 EUR. Zmiana OSS: -100 EUR.
    # Kurs PIT 4,30: KPiR za korektę to -200 x 4,30 = -860,00 zł. Kurs VAT 4,20: netto OSS z rejestru -100 x 4,20 = -420,00 zł.
    # Część OSS po kursie PIT: -860,00 x (-100 / -200) = -430,00 zł. Przed poprawką mianownik to suma bez znaku (3800 EUR),
    # więc wychodziło 22,63 zł.
    faktura_id = _dodaj_fakture_sprzedazy(
        conn,
        data="2026-10-05",
        pozycje=(
            ("23", "1000.00", "230.00"),
            ("np I", "1000.00", "0.00"),
            ("23", "900.00", "207.00"),
            ("np I", "900.00", "0.00"),
        ),
    )
    conn.execute(
        "UPDATE pozycja_faktury_sprzedazy SET stan_przed = 1 WHERE faktura_id = ? AND lp IN (1, 2)", (faktura_id,)
    )
    conn.execute(
        "UPDATE pozycja_faktury_sprzedazy SET oss_rodzaj = 'wsto', oss_stawka_panstwa = '19', "
        "oss_zrodlo_stawki = 'test: DE 19 %' WHERE faktura_id = ? AND lp IN (2, 4)",
        (faktura_id,),
    )
    conn.commit()
    netto_waluty = uzgodnienie._netto_pozycji(conn, faktura_id)
    assert netto_waluty == Decimal("-200.00")
    f = uzgodnienie._Faktura(
        numer="FK/2026/1",
        waluta="EUR",
        pit=Decimal("-860.00"),
        netto_rejestru=Decimal("-420.00"),
        oss_netto=Decimal("-420.00"),
        kurs_vat=Decimal("4.20"),
        netto_waluty=netto_waluty,
        bez_kwot=False,
        zaliczkowa=False,
        rozliczeniowa=False,
        kasowa=False,
        fp=False,
        wywoz=False,
    )
    assert uzgodnienie._oss_w_kpir(f) == Decimal("-430.00")


def test_korekta_pln_netto_zero_przenoszaca_kwote_z_oss_zgadza_sie(conn):
    # Ręcznie: FV 5.10 za 1000,00 zł netto krajowo (K_19) i 100,00 zł w procedurze OSS, KPiR 1100,00 zł.
    # FK 6.10 przenosi 100,00 zł z OSS do krajowej: przed 1000,00 zł + 100,00 zł OSS, po 1100,00 zł krajowo.
    # Netto korekty w złotych: -1000 - 100 + 1100 = 0, więc KPiR za nią nie ma wpisu. Rejestr: K_19 +100,00 zł
    # (JPK) i oss_netto -100,00 zł. Zgodność: KPiR 1100,00 zł = JPK (1000,00 + 100,00) zł, bez różnicy.
    # Przed poprawką `_oss_w_kpir` zerowało oss_netto (netto 0), więc 100,00 zł zostawało niewyjaśnione.
    fv_id = _faktura_mieszana_oss(
        conn, pozycje=(("23", "1000.00", "230.00"), ("np I", "100.00", "0.00"))
    )
    rv.zasilanie_sprzedaz(conn, fv_id)
    _zaksieguj_przychod_z_faktury(conn, fv_id, "1100.00")

    fk_id = _dodaj_fakture_sprzedazy(
        conn,
        numer="FK/2026/1",
        data="2026-10-06",
        pozycje=(
            ("23", "1000.00", "230.00"),
            ("np I", "100.00", "0.00"),
            ("23", "1100.00", "253.00"),
            ("np I", "0.00", "0.00"),
        ),
        seria="FK",
        koryguje_fakture_id=fv_id,
        typ_korekty=2,
    )
    conn.execute(
        "UPDATE pozycja_faktury_sprzedazy SET stan_przed = 1 WHERE faktura_id = ? AND lp IN (1, 2)", (fk_id,)
    )
    conn.execute(
        "UPDATE pozycja_faktury_sprzedazy SET oss_rodzaj = 'wsto', oss_stawka_panstwa = '19', "
        "oss_zrodlo_stawki = 'test: DE 19 %' WHERE faktura_id = ? AND lp IN (2, 4)",
        (fk_id,),
    )
    conn.commit()
    rv.zasilanie_sprzedaz(conn, fk_id)
    oss_fk = conn.execute(
        "SELECT oss_netto FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", (fk_id,)
    ).fetchone()[0]
    assert Decimal(oss_fk) == Decimal("-100.00")

    raport = uzgodnienie.uzgodnij(conn, _OKRES)
    assert raport.suma_kpir_kol9 == Decimal("1100.00")
    assert raport.suma_jpk_netto_sprzedaz == Decimal("1100.00")
    assert raport.roznica_niewyjasniona == Decimal("0")
    assert raport.zgodne is True
    assert any("korekta z netto zero" in linia for linia in raport.wyjasnienia)


def test_wywoz_w_uzgodnieniu_czytany_najwyzej_raz_na_miesiac(conn, monkeypatch):
    """Ręcznie: 10 dostaw WDT po 1000,00 zł netto z 15.09.2026, każda w KPiR, bez dowodu wywozu i bez stawki
    krajowej, więc żadna nie wchodzi do JPK. Każda dostawa szuka swojego wywozu w pięciu miesiącach naprzód
    (październik–luty). Odczyt wywozu ma iść raz na miesiąc okresu i raz na każdy z pięciu miesięcy naprzód,
    czyli najwyżej 6 wywołań, a nie 51. Różnica 10 000,00 zł zostaje niewyjaśniona."""
    for numer in range(1, 11):
        faktura_id = _dodaj_fakture_sprzedazy(
            conn, numer=f"FV/2026/{numer}", data="2026-09-15", pozycje=(("0 WDT", "1000.00", "0.00"),)
        )
        conn.execute(
            "UPDATE faktura_sprzedazy SET nabywca_kod_kraju = 'DE', nabywca_rodzaj_id = 'vat_ue' WHERE id = ?",
            (faktura_id,),
        )
        conn.commit()
        rv.zasilanie_sprzedaz(conn, faktura_id)
        _zaksieguj_przychod_z_faktury(conn, faktura_id, "1000.00", miesiac="2026-09")

    wywolania: list[str] = []
    oryginalny = nabycie.wywoz_do_okresu

    def licznik(polaczenie, miesiac):
        wywolania.append(miesiac)
        return oryginalny(polaczenie, miesiac)

    monkeypatch.setattr(nabycie, "wywoz_do_okresu", licznik)

    wrzesien = uzgodnienie.uzgodnij(conn, "2026-09")

    assert len(wywolania) <= 6
    assert wrzesien.roznica_niewyjasniona == Decimal("10000.00")
    assert len(wrzesien.niewyjasnione) == 10
