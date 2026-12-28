"""Rozdział wydatku z wyciągu na kilka faktur zakupu (C001#9) i identyfikator zbiorczy KSeF z bazy.

Dane fikcyjne. Liczby policzone ręcznie: faktury 1 000,00 zł i 230,00 zł, wydatek 1 230,00 zł (suma 1 230,00).
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bank import dopasowanie as dop
from eliczydlo.bank import model as bank_model
from eliczydlo.bank import rozrachunki as bank_rozrachunki
from eliczydlo.bledy import BankError
from eliczydlo.core import db
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.klienci import polecenia as klienci_polecenia
from eliczydlo.podatki import vat_kasowy as podatki_vat_kasowy
from eliczydlo.uslugi import kontrahenci as uslugi_kontrahenci
from eliczydlo.uslugi import prognoza_gotowki
from tests.conftest import kontekst_testowy, oznacz_podmiot

NIP_DOSTAWCY = "1112223344"
IDENTYFIKATOR = "A" * 35  # 35 znaków, jak wymaga migracja 0234


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    # Rachunek własny „PL0” w PLN: rozdział działa tylko dla wydatku z rachunku w złotych.
    polaczenie.execute(
        "INSERT INTO rachunek_bankowy (wlasciciel_typ, wlasciciel_nip, wlasciciel_nazwa, iban, "
        "nazwa_banku, waluta, zrodlo, aktywny, domyslny) "
        "VALUES ('wlasny', NULL, 'Testowa firma', 'PL0', NULL, 'PLN', 'recznie', 1, 0)"
    )
    polaczenie.commit()
    yield polaczenie
    polaczenie.close()


def _xml_zakupu(conn, nr: str) -> str:
    """Fikcyjny plik FA(3) zakupu obok bazy testowej. P_18A = 2 (zwykły przelew): zapłata nie pyta o MPP."""
    katalog = Path(conn.execute("PRAGMA database_list").fetchone()[2]).parent
    sciezka = katalog / f"{nr}.xml"
    sciezka.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<Faktura xmlns="http://crd.gov.pl/wzor/2025/06/25/13775/">'
        "<Fa><Adnotacje><P_18A>2</P_18A></Adnotacje></Fa></Faktura>",
        encoding="utf-8",
    )
    return str(sciezka)


def _faktura_zakupu(conn, *, nr: str, brutto: str, waluta: str = "PLN") -> int:
    kursor = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml
        ) VALUES (?, ?, ?, 'Dostawca Testowy', '1122003017', '2026-09-01', '2026-09-01',
                  '2026-09-01', '2026-09-01', ?, '0', ?, ?, ?)
        """,
        (nr, f"FZ/{nr}", NIP_DOSTAWCY, brutto, brutto, waluta, _xml_zakupu(conn, nr)),
    )
    conn.commit()
    return int(kursor.lastrowid or 0)


def _wydatek_z_rachunku(conn, *, rachunek: str, kwota: str, hash_pozycji: str) -> int:
    # Pozycja z dowolnego rachunku, także spoza kartoteki: rozdział ma to odrzucić, a nie zgadywać walutę.
    kursor = conn.execute(
        "INSERT INTO wyciag_pozycja (rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku, typ_zrodla, "
        "hash_pozycji) VALUES (?, '2026-09-05', ?, '', 'test.sta', 'mt940', ?)",
        (rachunek, kwota, hash_pozycji),
    )
    conn.commit()
    return int(kursor.lastrowid or 0)


def _wydatek(conn, *, kwota: str, data: str = "2026-09-05", opis: str = "") -> int:
    pozycja = bank_model.PozycjaWyciagu(
        rachunek_wlasny="PL0",
        data_waluty=data,
        kwota=Decimal(kwota),
        opis=opis,
        zrodlo_pliku="test.sta",
        typ_zrodla="mt940",
    )
    return bank_model.importuj(conn, [pozycja]).zaimportowane[0]


def _liczba_przydzialow(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM wyciag_pozycja_przypisanie_zakup").fetchone()[0]


def _znaczniki(conn) -> list[tuple[int, int | None]]:
    return [
        tuple(w)
        for w in conn.execute(
            "SELECT faktura_zakupu_id, zaplata_mpp FROM wyciag_pozycja_przypisanie_zakup ORDER BY faktura_zakupu_id"
        )
    ]


def _faktura_zakupu_p18a(conn, tmp_path, *, nr: str, brutto: str, vat: str, p18a: str) -> int:
    # Faktura z dokumentem FA(3) i polem P_18A: bez niego program nie wie, czy zapłata podlega MPP.
    sciezka = tmp_path / f"{nr}.xml"
    sciezka.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n<Faktura xmlns="http://crd.gov.pl/wzor/2025/06/25/13775/">'
        f"<Fa><Adnotacje><P_18A>{p18a}</P_18A></Adnotacje></Fa></Faktura>",
        encoding="utf-8",
    )
    netto = str(Decimal(brutto) - Decimal(vat))
    kursor = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, status_walidacji_xsd
        ) VALUES (?, ?, ?, 'Dostawca Testowy', '1122003017', '2027-01-04', '2027-01-04', '2027-01-04',
                  '2027-01-04', ?, ?, ?, 'PLN', ?, 'ok')
        """,
        (f"KSEF-{nr}", nr, NIP_DOSTAWCY, netto, vat, brutto, str(sciezka)),
    )
    conn.commit()
    return int(kursor.lastrowid or 0)


def test_identyfikator_z_bazy_obejmuje_faktury_w_opisie(conn):
    # Identyfikator z tabeli `ksef_identyfikator_zbiorczy` obejmuje numery KSEF-1 i KSEF-2 (migracja 0234).
    for nr in ("KSEF-1", "KSEF-2"):
        conn.execute(
            "INSERT INTO ksef_identyfikator_zbiorczy (identyfikator, nr_ksef) VALUES (?, ?)",
            (IDENTYFIKATOR, nr),
        )
    opis = f"Zapłata za faktury, Identyfikator zbiorczy KSeF {IDENTYFIKATOR}"

    assert dop.identyfikator_zbiorczy_obejmuje(conn, opis, "KSEF-1")
    assert dop.identyfikator_zbiorczy_obejmuje(conn, opis, "KSEF-2")
    # Faktura spoza identyfikatora nie jest objęta, choć identyfikator stoi w opisie.
    assert not dop.identyfikator_zbiorczy_obejmuje(conn, opis, "KSEF-3")
    # Bez identyfikatora w opisie nic nie obejmuje, a pusty numer to brak wiedzy.
    assert not dop.identyfikator_zbiorczy_obejmuje(conn, "Zapłata bez identyfikatora", "KSEF-1")
    assert not dop.identyfikator_zbiorczy_obejmuje(conn, opis, None)


def test_rozdzial_dzieli_wydatek_na_dwie_faktury_a_vat_kasowy_czyta_obie_zaplaty(conn):
    faktura_1 = _faktura_zakupu(conn, nr="K-1", brutto="1000.00")
    faktura_2 = _faktura_zakupu(conn, nr="K-2", brutto="230.00")
    pozycja = _wydatek(conn, kwota="-1230.00")

    dop.rozdziel_zaplate_zakupu(
        conn, pozycja, przydzialy=[(faktura_1, Decimal("1000.00")), (faktura_2, Decimal("230.00"))]
    )

    assert _liczba_przydzialow(conn) == 2
    assert podatki_vat_kasowy.zaplaty_zakupu(conn, faktura_1) == [(date(2026, 9, 5), Decimal("1000.00"))]
    assert podatki_vat_kasowy.zaplaty_zakupu(conn, faktura_2) == [(date(2026, 9, 5), Decimal("230.00"))]


def test_rozdzial_odmawia_gdy_suma_przydzialow_rozni_sie_od_wydatku(conn):
    faktura_1 = _faktura_zakupu(conn, nr="K-1", brutto="1000.00")
    pozycja = _wydatek(conn, kwota="-1230.00")

    with pytest.raises(BankError) as blad:
        dop.rozdziel_zaplate_zakupu(conn, pozycja, przydzialy=[(faktura_1, Decimal("1000.00"))])

    assert blad.value.kod == "bank.rozdzial_suma"
    assert _liczba_przydzialow(conn) == 0


def test_faktura_juz_oplacona_nie_przyjmuje_drugiego_rozdzialu(conn):
    faktura_1 = _faktura_zakupu(conn, nr="K-1", brutto="1000.00")
    faktura_2 = _faktura_zakupu(conn, nr="K-2", brutto="230.00")
    pierwsza = _wydatek(conn, kwota="-1230.00")
    dop.rozdziel_zaplate_zakupu(
        conn, pierwsza, przydzialy=[(faktura_1, Decimal("1000.00")), (faktura_2, Decimal("230.00"))]
    )
    druga = _wydatek(conn, kwota="-1000.00", data="2026-09-06")

    with pytest.raises(BankError) as blad:
        dop.rozdziel_zaplate_zakupu(conn, druga, przydzialy=[(faktura_1, Decimal("1000.00"))])
    assert blad.value.kod == "bank.faktura_juz_oplacona"

    assert _liczba_przydzialow(conn) == 2


def test_cofniecie_rozdzialu_zdejmuje_zaplaty_i_pozwala_rozdzielic_ponownie(conn):
    faktura_1 = _faktura_zakupu(conn, nr="K-1", brutto="1000.00")
    faktura_2 = _faktura_zakupu(conn, nr="K-2", brutto="230.00")
    pozycja = _wydatek(conn, kwota="-1230.00")
    przydzialy = [(faktura_1, Decimal("1000.00")), (faktura_2, Decimal("230.00"))]
    dop.rozdziel_zaplate_zakupu(conn, pozycja, przydzialy=przydzialy)

    dop.cofnij_rozdzial_zakupu(conn, pozycja)

    assert _liczba_przydzialow(conn) == 0
    assert podatki_vat_kasowy.zaplaty_zakupu(conn, faktura_1) == []
    dop.rozdziel_zaplate_zakupu(conn, pozycja, przydzialy=przydzialy)
    assert _liczba_przydzialow(conn) == 2


def test_cofniecie_bez_rozdzialu_odmawia(conn):
    pozycja = _wydatek(conn, kwota="-1230.00")

    with pytest.raises(BankError) as blad:
        dop.cofnij_rozdzial_zakupu(conn, pozycja)

    assert blad.value.kod == "bank.brak_rozdzialu"


def test_rozdzial_odmawia_fakture_z_brutto_niedodatnim(conn):
    # Korekta zakupu (brutto -230,00 zł) i faktura za 0,00 zł nie są do zapłaty: rozdział odmawia przed zapisem.
    korekta = _faktura_zakupu(conn, nr="K-KOR", brutto="-230.00")
    zerowa = _faktura_zakupu(conn, nr="K-ZERO", brutto="0.00")
    pozycja = _wydatek(conn, kwota="-230.00")

    with pytest.raises(BankError) as blad:
        dop.rozdziel_zaplate_zakupu(conn, pozycja, przydzialy=[(korekta, Decimal("230.00"))])
    assert blad.value.kod == "bank.rozdzial_brutto_niedodatnie"

    with pytest.raises(BankError) as blad_zerowej:
        dop.rozdziel_zaplate_zakupu(conn, pozycja, przydzialy=[(zerowa, Decimal("230.00"))])
    assert blad_zerowej.value.kod == "bank.rozdzial_brutto_niedodatnie"
    assert _liczba_przydzialow(conn) == 0


def test_przydzialy_ksieguja_reszte_brutto_i_nie_przekrocza_jej(conn):
    # Faktura 1 000,00 zł. Przydział 1 230,00 zł przekracza brutto: odmowa, zanim cokolwiek zapisze.
    # Potem 400,00 zł, 601,00 zł (o złotówkę za dużo: odmowa) i 600,00 zł (dokładnie reszta).
    # Ostatnia zapłata 1,00 zł na opłaconą w całości fakturę odmawia zatwierdzeniem przypisania.
    faktura = _faktura_zakupu(conn, nr="K-1", brutto="1000.00")
    za_duzo = _wydatek(conn, kwota="-1230.00", data="2026-09-04")
    with pytest.raises(BankError) as nadplata:
        dop.rozdziel_zaplate_zakupu(conn, za_duzo, przydzialy=[(faktura, Decimal("1230.00"))])
    assert nadplata.value.kod == "bank.nadplata_faktury"
    assert _liczba_przydzialow(conn) == 0

    czesc_1 = _wydatek(conn, kwota="-400.00", data="2026-09-05")
    dop.rozdziel_zaplate_zakupu(conn, czesc_1, przydzialy=[(faktura, Decimal("400.00"))])

    czesc_2 = _wydatek(conn, kwota="-601.00", data="2026-09-06")
    with pytest.raises(BankError) as o_zloty:
        dop.rozdziel_zaplate_zakupu(conn, czesc_2, przydzialy=[(faktura, Decimal("601.00"))])
    assert o_zloty.value.kod == "bank.nadplata_faktury"
    assert _liczba_przydzialow(conn) == 1

    reszta = _wydatek(conn, kwota="-600.00", data="2026-09-07")
    dop.rozdziel_zaplate_zakupu(conn, reszta, przydzialy=[(faktura, Decimal("600.00"))])
    assert _liczba_przydzialow(conn) == 2

    jeszcze_grosz = _wydatek(conn, kwota="-1.00", data="2026-09-08")
    with pytest.raises(BankError) as oplacona:
        dop.zatwierdz_dopasowanie(conn, jeszcze_grosz, faktura_id=faktura, typ="zakup")
    assert oplacona.value.kod == "bank.faktura_juz_oplacona"
    assert conn.execute("SELECT faktura_zakupu_id FROM wyciag_pozycja WHERE id = ?", (jeszcze_grosz,)).fetchone()[0] is None


def test_rozdzial_odmawia_gdy_rachunek_albo_faktura_nie_sa_w_zlotych(conn):
    # Rachunek w EUR, rachunek spoza kartoteki i faktura w EUR: każda z tych dróg odmawia bez zapisu.
    # Ostatni przypadek ma pierwszy przydział w złotych, więc sprawdza też, że zapis się cofa.
    conn.execute(
        "INSERT INTO rachunek_bankowy (wlasciciel_typ, wlasciciel_nip, wlasciciel_nazwa, iban, nazwa_banku, "
        "waluta, zrodlo, aktywny, domyslny) VALUES ('wlasny', NULL, 'Testowa firma', 'PL1', NULL, 'EUR', 'recznie', 1, 0)"
    )
    conn.commit()
    faktura_pln = _faktura_zakupu(conn, nr="K-1", brutto="1000.00")
    faktura_eur = _faktura_zakupu(conn, nr="K-EUR", brutto="230.00", waluta="EUR")
    z_rachunku_eur = _wydatek_z_rachunku(conn, rachunek="PL1", kwota="-1000.00", hash_pozycji="waluta-eur")
    z_rachunku_nieznanego = _wydatek_z_rachunku(conn, rachunek="PL9", kwota="-1000.00", hash_pozycji="waluta-brak")
    z_rachunku_pln = _wydatek(conn, kwota="-1230.00")

    proby = (
        (z_rachunku_eur, [(faktura_pln, Decimal("1000.00"))], "bank.rozdzial_waluta_rachunku"),
        (z_rachunku_nieznanego, [(faktura_pln, Decimal("1000.00"))], "bank.rozdzial_waluta_rachunku"),
        (
            z_rachunku_pln,
            [(faktura_pln, Decimal("1000.00")), (faktura_eur, Decimal("230.00"))],
            "bank.rozdzial_waluta_faktury",
        ),
    )
    for pozycja, przydzialy, kod in proby:
        with pytest.raises(BankError) as blad:
            dop.rozdziel_zaplate_zakupu(conn, pozycja, przydzialy=przydzialy)
        assert blad.value.kod == kod
    assert _liczba_przydzialow(conn) == 0


def test_rozdzielonej_zaplaty_nie_rozstrzyga_sie_drugi_raz(conn):
    # Pozycja rozdzielona ma FK NULL, więc bez tej odmowy automat i ręczne przypisanie przyjęłyby ją ponownie.
    faktura_1 = _faktura_zakupu(conn, nr="K-1", brutto="1000.00")
    faktura_2 = _faktura_zakupu(conn, nr="K-2", brutto="230.00")
    pozycja = _wydatek(conn, kwota="-1230.00")
    dop.rozdziel_zaplate_zakupu(
        conn, pozycja, przydzialy=[(faktura_1, Decimal("1000.00")), (faktura_2, Decimal("230.00"))]
    )

    with pytest.raises(BankError) as przypisanie:
        dop.zatwierdz_dopasowanie(conn, pozycja, faktura_id=faktura_1, typ="zakup")
    assert przypisanie.value.kod == "bank.rozdzial_juz_rozdzielona"

    with pytest.raises(BankError) as brak:
        dop.oznacz_bez_dopasowania(conn, pozycja)
    assert brak.value.kod == "bank.rozdzial_juz_rozdzielona"

    with pytest.raises(BankError) as ponownie:
        dop.rozdziel_zaplate_zakupu(conn, pozycja, przydzialy=[(faktura_1, Decimal("1230.00"))])
    assert ponownie.value.kod == "bank.rozdzial_juz_rozdzielona"

    assert _liczba_przydzialow(conn) == 2
    assert conn.execute("SELECT COUNT(*) FROM wyciag_pozycja_bez_dopasowania").fetchone()[0] == 0
    assert conn.execute("SELECT faktura_zakupu_id FROM wyciag_pozycja WHERE id = ?", (pozycja,)).fetchone()[0] is None


def test_rozdzial_odmawia_kwoty_z_ulamkiem_grosza_i_niedodatniej(conn):
    # 1000,005 zł to w groszach 100000,5: int() obcinałoby ułamek po cichu. Suma przydziałów (1230,000)
    # zgadza się z wydatkiem, więc odmowę daje dopiero walidacja kwot. Przydział 0,00 zł też jest odmową.
    faktura_1 = _faktura_zakupu(conn, nr="K-1", brutto="1000.00")
    faktura_2 = _faktura_zakupu(conn, nr="K-2", brutto="230.00")
    pozycja = _wydatek(conn, kwota="-1230.00")

    with pytest.raises(BankError) as ulamek:
        dop.rozdziel_zaplate_zakupu(
            conn, pozycja, przydzialy=[(faktura_1, Decimal("1000.005")), (faktura_2, Decimal("229.995"))]
        )
    assert ulamek.value.kod == "bank.rozdzial_kwota"

    with pytest.raises(BankError) as zerowa:
        dop.rozdziel_zaplate_zakupu(
            conn, pozycja, przydzialy=[(faktura_1, Decimal("1230.00")), (faktura_2, Decimal("0"))]
        )
    assert zerowa.value.kod == "bank.rozdzial_kwota"
    assert _liczba_przydzialow(conn) == 0


@pytest.mark.parametrize(("odpowiedz", "znacznik_mpp", "znacznik_zwyklej"), [(True, 1, 1), (False, 0, None)])
def test_odpowiedz_tak_o_mpp_obejmuje_caly_przelew_a_nie_tylko_fakture_z_obowiazkiem(
    conn, tmp_path, odpowiedz, znacznik_mpp, znacznik_zwyklej
):
    # Faktura 24 600,00 zł (VAT 4 600,00 zł, P_18A = 1) wymaga odpowiedzi. Faktura 230,00 zł (P_18A = 0) nie.
    # Przelew 24 830,00 zł jest jeden: „tak” znaczy, że obie zapłacono w MPP. Przy „nie” zwykła faktura zostaje
    # bez znacznika (NULL), bo o nią program nie pytał.
    mpp = _faktura_zakupu_p18a(conn, tmp_path, nr="MPP-1", brutto="24600.00", vat="4600.00", p18a="1")
    zwykla = _faktura_zakupu_p18a(conn, tmp_path, nr="ZW-1", brutto="230.00", vat="39.76", p18a="0")
    pozycja = _wydatek(conn, kwota="-24830.00", data="2027-01-05")

    dop.rozdziel_zaplate_zakupu(
        conn, pozycja, przydzialy=[(mpp, Decimal("24600.00")), (zwykla, Decimal("230.00"))], zaplata_mpp=odpowiedz
    )

    assert _znaczniki(conn) == [(mpp, znacznik_mpp), (zwykla, znacznik_zwyklej)]


def test_vat_przelewu_rowny_sumie_z_faktura_bez_obowiazku_mpp_idzie_do_obu(conn, tmp_path):
    # Przelew 24 830,00 zł, /VAT/ 4 639,76 zł = 4 600,00 (P_18A = 1) + 39,76 (P_18A = 0): każda faktura dostaje
    # swój VAT. Gdyby zwykła faktura straciła odpowiedź „tak”, kwota /VAT/ nie pasowałaby do żadnej.
    mpp = _faktura_zakupu_p18a(conn, tmp_path, nr="SU-1", brutto="24600.00", vat="4600.00", p18a="1")
    zwykla = _faktura_zakupu_p18a(conn, tmp_path, nr="SU-2", brutto="230.00", vat="39.76", p18a="0")
    pozycja = _wydatek(conn, kwota="-24830.00", data="2027-01-05", opis="PRZELEW /VAT/4639,76")
    dop.rozdziel_zaplate_zakupu(
        conn, pozycja, przydzialy=[(mpp, Decimal("24600.00")), (zwykla, Decimal("230.00"))], zaplata_mpp=True
    )

    zaplaty = {z.faktura_zakupu_id: z.vat_mpp for z in jpk_dane._zaplaty_mpp(conn)}
    assert zaplaty == {mpp: Decimal("4600.00"), zwykla: Decimal("39.76")}
    assert jpk_dane._zakupy_bez_znacznika_mpp(conn) == ()


def test_rozdzial_bez_odpowiedzi_mpp_odmawia_przed_zapisem(conn, tmp_path):
    # Faktura 24 600,00 zł z P_18A = 1 podlega MPP. Bez odpowiedzi i bez /VAT/ w opisie to odmowa.
    mpp = _faktura_zakupu_p18a(conn, tmp_path, nr="MPP-2", brutto="24600.00", vat="4600.00", p18a="1")
    pozycja = _wydatek(conn, kwota="-24600.00", data="2027-01-05")

    with pytest.raises(BankError) as blad:
        dop.rozdziel_zaplate_zakupu(conn, pozycja, przydzialy=[(mpp, Decimal("24600.00"))])

    assert blad.value.kod == "bank.mpp_brak_odpowiedzi"
    assert _liczba_przydzialow(conn) == 0


def test_opis_z_vat_rozstrzyga_mpp_a_sprzeczna_odpowiedz_odmawia(conn, tmp_path):
    # Opis niesie /VAT/4600,00: to kwota VAT tej faktury, więc zapłata była w MPP bez pytania.
    # Odpowiedź „nie” na taki przelew jest sprzeczna i odmawia przed zapisem.
    mpp = _faktura_zakupu_p18a(conn, tmp_path, nr="MPP-3", brutto="24600.00", vat="4600.00", p18a="1")
    pozycja = _wydatek(conn, kwota="-24600.00", data="2027-01-05", opis="PRZELEW /VAT/4600,00")

    with pytest.raises(BankError) as sprzeczne:
        dop.rozdziel_zaplate_zakupu(conn, pozycja, przydzialy=[(mpp, Decimal("24600.00"))], zaplata_mpp=False)
    assert sprzeczne.value.kod == "bank.mpp_sprzeczne"
    assert _liczba_przydzialow(conn) == 0

    dop.rozdziel_zaplate_zakupu(conn, pozycja, przydzialy=[(mpp, Decimal("24600.00"))])
    assert _znaczniki(conn) == [(mpp, 1)]


def test_cofniecie_rozdzialu_zapisuje_znacznik_mpp_w_dzienniku(conn, tmp_path):
    mpp = _faktura_zakupu_p18a(conn, tmp_path, nr="MPP-4", brutto="24600.00", vat="4600.00", p18a="1")
    pozycja = _wydatek(conn, kwota="-24600.00", data="2027-01-05")
    dop.rozdziel_zaplate_zakupu(conn, pozycja, przydzialy=[(mpp, Decimal("24600.00"))], zaplata_mpp=True)

    dop.cofnij_rozdzial_zakupu(conn, pozycja)

    dane_przed = conn.execute(
        "SELECT dane_przed FROM dziennik_zdarzen WHERE operacja = 'zaplata_rozdzial_cofniety'"
    ).fetchone()[0]
    # 24 600,00 zł to 2 460 000 groszy; znacznik 1 to odpowiedź „tak” zapisana przy rozdziale.
    assert json.loads(dane_przed)["przydzialy"] == [{"faktura_id": mpp, "kwota_grosze": 2460000, "zaplata_mpp": 1}]


@pytest.mark.parametrize(
    ("opis", "zaplacone", "bez_znacznika"),
    [
        # /VAT/ 8 050,00 zł to suma VAT obu faktur MPP (4 600,00 + 3 450,00): każda dostaje swój VAT.
        ("PRZELEW /VAT/8050,00", {"f1": "4600.00", "f2": "3450.00"}, set()),
        # /VAT/ 4 600,00 zł to VAT pierwszej faktury: tylko ona go dostaje, druga zostaje bez znacznika.
        ("PRZELEW /VAT/4600,00", {"f1": "4600.00"}, {"f2"}),
        # /VAT/ 1 000,00 zł nie pasuje do żadnej faktury ani do sumy: żadna nie dostaje VAT.
        ("PRZELEW /VAT/1000,00", {}, {"f1", "f2"}),
        # Bez podpola /VAT/ przelew nie rozstrzyga progu dla żadnej faktury.
        ("PRZELEW ZA FV", {}, {"f1", "f2"}),
    ],
)
def test_jpk_przydzialy_mpp_rozdzielaja_vat_przelewu_na_faktury(conn, tmp_path, opis, zaplacone, bez_znacznika):
    # Jeden przelew 43 050,00 zł na dwie faktury MPP: 24 600,00 zł (VAT 4 600,00) i 18 450,00 zł (VAT 3 450,00).
    f1 = _faktura_zakupu_p18a(conn, tmp_path, nr="JP-1", brutto="24600.00", vat="4600.00", p18a="1")
    f2 = _faktura_zakupu_p18a(conn, tmp_path, nr="JP-2", brutto="18450.00", vat="3450.00", p18a="1")
    pozycja = _wydatek(conn, kwota="-43050.00", data="2027-01-05", opis=opis)
    dop.rozdziel_zaplate_zakupu(
        conn, pozycja, przydzialy=[(f1, Decimal("24600.00")), (f2, Decimal("18450.00"))], zaplata_mpp=True
    )
    ids = {"f1": f1, "f2": f2}

    zaplaty = {z.faktura_zakupu_id: (z.vat_mpp, z.vat_faktury) for z in jpk_dane._zaplaty_mpp(conn)}
    assert zaplaty == {ids[nazwa]: (Decimal(vat), Decimal(vat)) for nazwa, vat in zaplacone.items()}
    assert set(jpk_dane._zakupy_bez_znacznika_mpp(conn)) == {ids[nazwa] for nazwa in bez_znacznika}


def test_znacznik_mpp_rozdzielonej_zaplaty_zmienia_tylko_wskazany_przydzial(conn, tmp_path):
    # Przelew 24 830,00 zł: faktura MPP 24 600,00 zł (P_18A = 1) i zwykła 230,00 zł (P_18A = 0). Odpowiedź „tak”
    # daje znacznik 1 obu, bo przelew jest jeden. Zmiana na „nie” dotyczy tylko wskazanej: druga zostaje z 1.
    mpp = _faktura_zakupu_p18a(conn, tmp_path, nr="UZ-1", brutto="24600.00", vat="4600.00", p18a="1")
    zwykla = _faktura_zakupu_p18a(conn, tmp_path, nr="UZ-2", brutto="230.00", vat="39.76", p18a="0")
    pozycja = _wydatek(conn, kwota="-24830.00", data="2027-01-05")
    dop.rozdziel_zaplate_zakupu(
        conn, pozycja, przydzialy=[(mpp, Decimal("24600.00")), (zwykla, Decimal("230.00"))], zaplata_mpp=True
    )
    assert _znaczniki(conn) == [(mpp, 1), (zwykla, 1)]

    dop.ustaw_znacznik_mpp(conn, pozycja, zaplata_mpp=False, faktura_id=mpp)

    assert _znaczniki(conn) == [(mpp, 0), (zwykla, 1)]
    dane_przed, dane_po = conn.execute(
        "SELECT dane_przed, dane_po FROM dziennik_zdarzen WHERE operacja = 'znacznik_mpp_ustawiony' "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert json.loads(dane_przed) == {"id": pozycja, "faktura_id": mpp, "zaplata_mpp": 1}
    assert json.loads(dane_po) == {"id": pozycja, "faktura_id": mpp, "zaplata_mpp": 0}

    with pytest.raises(BankError) as bez_faktury:
        dop.ustaw_znacznik_mpp(conn, pozycja, zaplata_mpp=True)
    assert bez_faktury.value.kod == "bank.mpp_rozdzial_bez_faktury"

    with pytest.raises(BankError) as obca:
        dop.ustaw_znacznik_mpp(conn, pozycja, zaplata_mpp=True, faktura_id=999999)
    assert obca.value.kod == "bank.mpp_nie_przydzial"
    assert _znaczniki(conn) == [(mpp, 0), (zwykla, 1)]

    # Wskazana faktura bez obowiązku MPP też przyjmuje odpowiedź, tak jak pojedyncza zapłata.
    dop.ustaw_znacznik_mpp(conn, pozycja, zaplata_mpp=False, faktura_id=zwykla)
    assert _znaczniki(conn) == [(mpp, 0), (zwykla, 0)]


def test_prognoza_zostawia_reszte_po_przydziale_a_oplacona_znika(conn):
    # Faktura 1 230,00 zł, przydział 230,00 zł: zostaje reszta 1 000,00 zł. Faktura 500,00 zł opłacona przydziałem
    # w całości znika z nieopłaconych. Wydatek 730,00 zł = 230,00 + 500,00.
    czesciowa = _faktura_zakupu(conn, nr="PR-1", brutto="1230.00")
    calosc = _faktura_zakupu(conn, nr="PR-2", brutto="500.00")
    pozycja = _wydatek(conn, kwota="-730.00", data="2026-09-05")
    dop.rozdziel_zaplate_zakupu(
        conn, pozycja, przydzialy=[(czesciowa, Decimal("230.00")), (calosc, Decimal("500.00"))]
    )

    zakupy = prognoza_gotowki._zakupy_prognozy(conn, date(2026, 9, 10))

    assert [(z.numer, z.brutto) for z in zakupy] == [("FZ/PR-1", Decimal("1000.00"))]


def test_klient_przekazuje_odpowiedz_mpp_do_rozdzialu(conn, monkeypatch):
    # Wrapper klienta niesie `zaplata_mpp` do usługi; bez odpowiedzi przekazuje None, a nie wartość domyślną.
    przekazane: dict[str, object] = {}

    def _zapamietaj(cfg_, conn_, pozycja_id, **kwargs):
        przekazane.clear()
        przekazane.update(kwargs, pozycja_id=pozycja_id)

    monkeypatch.setattr(klienci_polecenia.uslugi_bank, "rozdziel_zaplate_zakupu", _zapamietaj)
    klienci_polecenia.rozdziel_zaplate_zakupu(
        None, conn, 7, przydzialy=[(3, "230,00")], kontekst=kontekst_testowy("odpowiedz MPP"), zaplata_mpp=False
    )
    assert przekazane["zaplata_mpp"] is False
    assert przekazane["pozycja_id"] == 7
    assert przekazane["przydzialy"] == [(3, Decimal("230.00"))]

    klienci_polecenia.rozdziel_zaplate_zakupu(
        None, conn, 7, przydzialy=[(3, "230,00")], kontekst=kontekst_testowy("bez odpowiedzi")
    )
    assert przekazane["zaplata_mpp"] is None


def test_gotowka_domyka_fakture_zaplacona_przelewem_i_gotowka(conn):
    # Faktura 1 230,00 zł: przelew 1 000,00 zł z wyciągu i gotówka 230,00 zł. Z samym przelewem zostaje 230,00 zł,
    # a po gotówce nic: faktura znika z prognozy i z reszty.
    faktura = _faktura_zakupu(conn, nr="MIX-1", brutto="1230.00")
    pozycja = _wydatek(conn, kwota="-1000.00", data="2026-09-05")
    dop.rozdziel_zaplate_zakupu(conn, pozycja, przydzialy=[(faktura, Decimal("1000.00"))])

    assert bank_rozrachunki.reszta_zakupu_do_zaplaty(conn, faktura, Decimal("1230.00"), "PLN") == Decimal("230.00")
    zakupy = prognoza_gotowki._zakupy_prognozy(conn, date(2026, 9, 10))
    assert [(z.numer, z.brutto) for z in zakupy] == [("FZ/MIX-1", Decimal("230.00"))]

    uslugi_kontrahenci.zapisz_zaplate_bez_rachunku(
        conn,
        faktura_zakupu_id=faktura,
        data=date(2026, 9, 6),
        kwota_tekst="230,00",
        kontekst=kontekst_testowy("gotowka domyka fakture"),
    )

    assert bank_rozrachunki.reszta_zakupu_do_zaplaty(conn, faktura, Decimal("1230.00"), "PLN") is None
    assert not prognoza_gotowki._zakupy_prognozy(conn, date(2026, 9, 10))
    assert uslugi_kontrahenci._zaplacono(conn, faktura) == Decimal("1230.00")


def test_reczna_zaplata_kasowa_zmniejsza_reszte_tak_jak_w_jpk(conn):
    # Zakup 1 230,00 zł na metodzie kasowej: ręczna zapłata 1 000,00 zł z vat_kasowy_zaplata_zakup i gotówka 230,00 zł.
    # Reszta liczy obie tabele, tak jak `zaplaty_zakupu` w JPK, więc po obu zapłatach nic nie zostaje.
    faktura = _faktura_zakupu(conn, nr="KAS-1", brutto="1230.00")
    conn.execute(
        "INSERT INTO vat_kasowy_zaplata_zakup (faktura_zakupu_id, data_zaplaty, kwota_brutto) "
        "VALUES (?, '2026-09-05', '1000.00')",
        (faktura,),
    )
    conn.commit()
    assert bank_rozrachunki.reszta_zakupu_do_zaplaty(conn, faktura, Decimal("1230.00"), "PLN") == Decimal("230.00")

    uslugi_kontrahenci.zapisz_zaplate_bez_rachunku(
        conn,
        faktura_zakupu_id=faktura,
        data=date(2026, 9, 6),
        kwota_tekst="230,00",
        kontekst=kontekst_testowy("gotowka i kasowa"),
    )

    assert bank_rozrachunki.reszta_zakupu_do_zaplaty(conn, faktura, Decimal("1230.00"), "PLN") is None


def test_wplata_z_wyciagu_rowna_recznej_zaplacie_kasowej_odmawia_wskazaniem_cofnij(conn):
    # Faktura 4 000,00 zł, ręczna zapłata kasowa 4 000,00 zł z 5.01.2027 i ten sam przelew z wyciągu. Ręczna zapłata
    # już zjadła resztę, więc bez wcześniejszego sprawdzenia duplikatu odmowa byłaby „już opłacona” bez wskazówki.
    faktura = _faktura_zakupu(conn, nr="DUP-1", brutto="4000.00")
    conn.execute(
        "INSERT INTO vat_kasowy_zaplata_zakup (faktura_zakupu_id, data_zaplaty, kwota_brutto) "
        "VALUES (?, '2027-01-05', '4000.00')",
        (faktura,),
    )
    conn.commit()
    pozycja = _wydatek(conn, kwota="-4000.00", data="2027-01-05")

    with pytest.raises(BankError) as blad:
        dop.zatwierdz_dopasowanie(conn, pozycja, faktura_id=faktura, typ="zakup")

    assert blad.value.kod == "bank.kasowa_reczna_ta_sama_wplata"
    assert conn.execute("SELECT faktura_zakupu_id FROM wyciag_pozycja WHERE id = ?", (pozycja,)).fetchone()[0] is None


def test_przelew_z_vat_rownym_sumie_vat_faktur_rozdzialu_odmawia_nie_i_daje_1_bez_odpowiedzi(conn, tmp_path):
    # Przelew 43 050,00 zł, /VAT/8050,00 = 4 600,00 + 3 450,00: jedna zapłata w MPP. Odpowiedź „nie” odmawia przed
    # zapisem, a brak odpowiedzi daje znacznik 1 każdej fakturze.
    f1 = _faktura_zakupu_p18a(conn, tmp_path, nr="SM-1", brutto="24600.00", vat="4600.00", p18a="1")
    f2 = _faktura_zakupu_p18a(conn, tmp_path, nr="SM-2", brutto="18450.00", vat="3450.00", p18a="1")
    pozycja = _wydatek(conn, kwota="-43050.00", data="2027-01-05", opis="PRZELEW /VAT/8050,00")
    przydzialy = [(f1, Decimal("24600.00")), (f2, Decimal("18450.00"))]

    with pytest.raises(BankError) as blad:
        dop.rozdziel_zaplate_zakupu(conn, pozycja, przydzialy=przydzialy, zaplata_mpp=False)
    assert blad.value.kod == "bank.mpp_sprzeczne"
    assert _liczba_przydzialow(conn) == 0

    dop.rozdziel_zaplate_zakupu(conn, pozycja, przydzialy=przydzialy)
    assert _znaczniki(conn) == [(f1, 1), (f2, 1)]

    # Odpowiedź „nie” przy przydziale już zapisanym też odmawia, a znacznik zostaje bez zmian.
    with pytest.raises(BankError) as nie_po_zapisie:
        dop.ustaw_znacznik_mpp(conn, pozycja, zaplata_mpp=False, faktura_id=f1)
    assert nie_po_zapisie.value.kod == "bank.mpp_sprzeczne"
    assert _znaczniki(conn) == [(f1, 1), (f2, 1)]
