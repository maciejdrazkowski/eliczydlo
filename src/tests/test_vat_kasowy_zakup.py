"""Metoda kasowa po stronie zakupu (art. 86 ust. 10e ustawy o VAT).

Mały podatnik na metodzie kasowej odlicza VAT naliczony z zakupu dopiero w okresie zapłaty. Liczby
policzone ręcznie: faktura zakupu netto 10 000,00 zł, VAT 2 300,00 zł, brutto 12 300,00 zł. Zapłata
6 150,00 zł, czyli 50 %, daje:
- VAT do odliczenia 2 300 × 6 150 / 12 300 = 1 150,00 zł (K_43; dla środka trwałego K_41),
- netto w ewidencji 10 000 × 6 150 / 12 300 = 5 000,00 zł (K_42; dla środka trwałego K_40).
Bez zapłaty nie ma odliczenia. Zakup z części zapłat niesie DokumentZakupu MK tylko wtedy, gdy dostawca sam jest na
metodzie kasowej (P_16 = 1); zakup nabywcy z fakturą od zwykłego dostawcy idzie częściami bez MK.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from lxml import etree

from eliczydlo.faktury.fa3 import buduj_fa3
from eliczydlo.faktury.model import DaneFaktury, Podmiot, PozycjaFaktury
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.jpk.dane import zapisz_nadwyzke_otwarcia as _zapisz_nadwyzke_otwarcia_testu
from eliczydlo.bledy import NieprawidloweDaneError, VatJpkError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.jpk import v7k
from eliczydlo.kpir import model as kpir_model
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import vat_kasowy
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.klienci import polecenia
from eliczydlo.uslugi import kontrahenci as uslugi_kontrahenci
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import prawo_odliczenia
from eliczydlo.uslugi import vat_kasowy as uslugi_vat_kasowy
from tests.conftest import kontekst_testowy, oznacz_podmiot
from tests.test_jpk_v7k import _WYTWORZENIE, _zapisz_config
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy, _dodaj_fakture_zakupu, plik_xml_zakupu

_NS = "{http://crd.gov.pl/wzor/2025/12/19/14089/}"
NETTO = Decimal("10000.00")
VAT = Decimal("2300.00")
BRUTTO = Decimal("12300.00")


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    # Limit VAT roku wymaga potwierdzonego kursu (art. 2 pkt 25 ustawy o VAT): 2 000 000 euro × 4,3000 = 8 600 000 zł.
    for rok in (2026, 2027):
        polaczenie.execute(
            "INSERT INTO maly_podatnik_kurs (rok, dzien_kursu, kurs, tabela, data_publikacji) "
            "VALUES (?, ?, '4.3000', '193/A/NBP/2025', ?)",
            (rok, f"{rok - 1}-10-01", f"{rok - 1}-10-01"),
        )
    polaczenie.commit()
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def cfg(tmp_path: Path):
    return core_config.wczytaj(sciezka_config=_zapisz_config(tmp_path))


def _profil(conn, *, metoda_kasowa: bool) -> None:
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 7, 14),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="kwartalna",
        metoda_kasowa=metoda_kasowa,
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )


def _krotki(conn, sql: str) -> list[tuple]:
    """Wiersze jako krotki: `zasilanie_zakup` przełącza połączenie na `sqlite3.Row`."""
    return [tuple(wiersz) for wiersz in conn.execute(sql).fetchall()]


def test_reczna_zaplata_zakupu_odmawia_gdy_niedopasowany_przelew_tego_dnia_ma_ta_sama_kwote(conn, cfg):
    """Zakup kasowy 6150,00 zł brutto. Na wyciągu 10.05.2027 jest niedopasowany przelew -2000,00 zł. Ręczna zapłata
    2000,00 zł tego dnia policzyłaby się dwa razy po dopasowaniu wyciągu, więc odmowa wskazuje pozycję (brutto nie zadziała: 4000 < 6150)."""
    faktura_id = _zakup_kasowy(conn)
    conn.execute(
        "INSERT INTO wyciag_pozycja (rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku, typ_zrodla, hash_pozycji) "
        "VALUES ('PL0', '2027-05-10', '-2000.00', 'przelew', 'wyciag.csv', 'csv', 'h-zakup-wyciag-1')"
    )
    conn.commit()

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_vat_kasowy.zaplac_zakup(
            cfg, conn, kontekst=kontekst_testowy(), faktura_zakupu_id=faktura_id,
            data_zaplaty=date(2027, 5, 10), kwota="2000,00",
        )

    assert blad.value.kod == "podatki.vat_kasowy_wplata_na_wyciagu"
    assert conn.execute("SELECT COUNT(*) FROM vat_kasowy_zaplata_zakup").fetchone()[0] == 0


def test_reczna_zaplata_zakupu_przechodzi_gdy_pozycja_wyciagu_ma_rozstrzygnieta_propozycje(conn, cfg):
    """Przelew -2000,00 zł z 10.05.2027 ma odrzucona propozycje wpisu z regul bankowych. Taka pozycja nie da sie
    juz dopasowac do faktury, wiec odmowa "dopasuj pozycje" nie ma sensu: zapis reczny przechodzi. Przed poprawka
    blokada ja liczyla i odmawiala bez wyjscia."""
    faktura_id = _zakup_kasowy(conn)
    kursor = conn.execute(
        "INSERT INTO wyciag_pozycja (rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku, typ_zrodla, hash_pozycji) "
        "VALUES ('PL0', '2027-05-10', '-2000.00', 'przelew', 'wyciag.csv', 'csv', 'h-zakup-wyciag-2')"
    )
    conn.execute(
        "INSERT INTO bank_propozycja_decyzja (pozycja_id, decyzja) VALUES (?, 'odrzucona')",
        (kursor.lastrowid,),
    )
    conn.commit()

    uslugi_vat_kasowy.zaplac_zakup(
        cfg, conn, kontekst=kontekst_testowy(), faktura_zakupu_id=faktura_id,
        data_zaplaty=date(2027, 5, 10), kwota="2000,00",
    )

    assert conn.execute("SELECT COUNT(*) FROM vat_kasowy_zaplata_zakup").fetchone()[0] == 1


def test_zaplata_zakupu_z_przyszlosci_odmawia_przed_zapisem(conn, cfg, monkeypatch):
    """Zakup kasowy z `_zakup_kasowy` (brutto 12 300 zł). Zapłata z 01.01.2072 jest w przyszłości: odmowa
    `rejestr_vat.data_zaplaty_przyszla` przed jakimkolwiek zapisem, więc wiersz zapłaty nie powstaje. Przed poprawką
    zapis przechodził."""
    faktura_id = _zakup_kasowy(conn)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_vat_kasowy.zaplac_zakup(
            cfg, conn, kontekst=kontekst_testowy(), faktura_zakupu_id=faktura_id,
            data_zaplaty=date(2072, 1, 1), kwota="6150,00",
        )

    assert blad.value.kod == "rejestr_vat.data_zaplaty_przyszla"
    assert conn.execute("SELECT COUNT(*) FROM vat_kasowy_zaplata_zakup").fetchone()[0] == 0


def test_zaplata_sprzedazy_z_przyszlosci_odmawia_przed_zapisem(conn, cfg, monkeypatch):
    """Zapłata sprzedaży na metodzie kasowej jutro (dzień bramki zamrożony na 31.12.2027). Odmowa `rejestr_vat.data_zaplaty_przyszla`
    idzie przed sprawdzeniem metody kasowej, więc wiersz zapłaty nie powstaje. Faktura jest zwykła, bez wiersza kasowego:
    przed poprawką program odmawiał innym kodem (`podatki.vat_kasowy_nie_kasowa`), a zapłaty nie zapisywał."""
    faktura_id = _dodaj_fakture_sprzedazy(conn)
    dzis = date(2027, 12, 31)
    monkeypatch.setattr(prawo_odliczenia, "dzisiaj", lambda: dzis)
    jutro = dzis + timedelta(days=1)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_vat_kasowy.zaplac_fakture(
            cfg, conn, kontekst=kontekst_testowy(), faktura_id=faktura_id,
            data_zaplaty=jutro, kwota="100,00",
        )

    assert blad.value.kod == "rejestr_vat.data_zaplaty_przyszla"
    assert conn.execute("SELECT COUNT(*) FROM vat_kasowy_zaplata").fetchone()[0] == 0


def test_reczna_zaplata_zakupu_w_innym_dniu_niz_przelew_z_wyciagu_przechodzi(conn, cfg):
    """Ta sama rata 2000,00 zł, ale zapłacona 11.05.2027, a przelew z 10.05.2027 to inna wpłata: zapis przechodzi."""
    faktura_id = _zakup_kasowy(conn)
    conn.execute(
        "INSERT INTO wyciag_pozycja (rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku, typ_zrodla, hash_pozycji) "
        "VALUES ('PL0', '2027-05-10', '-2000.00', 'przelew', 'wyciag.csv', 'csv', 'h-zakup-wyciag-2')"
    )
    conn.commit()

    uslugi_vat_kasowy.zaplac_zakup(
        cfg, conn, kontekst=kontekst_testowy(), faktura_zakupu_id=faktura_id,
        data_zaplaty=date(2027, 5, 11), kwota="2000,00",
    )

    assert conn.execute("SELECT COUNT(*) FROM vat_kasowy_zaplata_zakup").fetchone()[0] == 1


def test_cofniecie_recznej_zaplaty_zakupu_przez_polecenie_usuwa_wiersz_i_zostawia_slad(conn, cfg):
    faktura_id = _zakup_kasowy(conn)
    uslugi_vat_kasowy.zaplac_zakup(
        cfg, conn, kontekst=kontekst_testowy(), faktura_zakupu_id=faktura_id,
        data_zaplaty=date(2027, 5, 10), kwota="6150,00",
    )
    (zaplata_id,) = conn.execute("SELECT id FROM vat_kasowy_zaplata_zakup").fetchone()

    polecenia.cofnij_zaplate_kasowa(
        cfg, conn, kontekst=kontekst_testowy(), rodzaj="zakup", zaplata_id=zaplata_id,
    )

    assert conn.execute("SELECT COUNT(*) FROM vat_kasowy_zaplata_zakup").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'vat_kasowy_zaplata_cofnieta'").fetchone()[0] == 1


def _zaplata_gotowka(conn, faktura_id: int) -> int:
    """Zapis gotowki 6150,00 z 10.05.2027 (`zaplata_bez_rachunku`), tak jak zapisuje go `kontrahenci zaplata-bez-rachunku`."""
    conn.execute(
        "INSERT INTO zaplata_bez_rachunku (faktura_zakupu_id, data, kwota) VALUES (?, '2027-05-10', '6150.00')",
        (faktura_id,),
    )
    (zaplata_id,) = conn.execute("SELECT id FROM zaplata_bez_rachunku").fetchone()
    return zaplata_id


def test_lista_zaplat_pokazuje_gotowke_za_zakup_obok_recznych(conn):
    faktura_id = _zakup_kasowy(conn)
    _zaplata_gotowka(conn, faktura_id)

    zaplaty = uslugi_vat_kasowy.lista_zaplat(conn)

    assert [(z.rodzaj, z.data_zaplaty, z.kwota_brutto) for z in zaplaty] == [
        ("bez_rachunku", "2027-05-10", Decimal("6150.00"))
    ]


def test_cofniecie_zaplaty_gotowka_usuwa_wiersz_i_zostawia_slad_z_data_i_kwota(conn, cfg):
    """C158#5: wycofanie błędnego wpisu gotowki idzie tą samą usługą co ręczna zapłata. Wiersz znika, a dziennik
    niesie rodzaj, datę i kwotę sprzed cofnięcia: 6150,00 zł z 10.05.2027."""
    faktura_id = _zakup_kasowy(conn)
    zaplata_id = _zaplata_gotowka(conn, faktura_id)

    polecenia.cofnij_zaplate_kasowa(
        cfg, conn, kontekst=kontekst_testowy(), rodzaj="bez_rachunku", zaplata_id=zaplata_id,
    )

    assert conn.execute("SELECT COUNT(*) FROM zaplata_bez_rachunku").fetchone()[0] == 0
    (dane_przed,) = conn.execute(
        "SELECT dane_przed FROM dziennik_zdarzen WHERE operacja = 'vat_kasowy_zaplata_cofnieta'"
    ).fetchone()
    assert '"bez_rachunku"' in dane_przed
    assert '"2027-05-10"' in dane_przed
    assert '"6150.00"' in dane_przed


def test_cofniecie_zaplaty_gotowka_zakupu_w_kpir_przechodzi_i_zdejmuje_odliczenie(conn, cfg):
    """Zakup w KPiR (zwykły koszt z dnia wystawienia, art. 22 ust. 6b PIT) z gotowką 6150,00 zł wpisaną z pomyłką.
    Cofnięcie przechodzi: wiersz zapłaty znika, a odliczenie z 10.05.2027 znika z okresu. Ręcznie: 6150 zł z 12300 zł
    daje 1150,00 zł VAT (K_43) i 5000,00 zł netto (K_42); po cofnięciu nic."""
    faktura_id = _zakup_kasowy(conn)
    zaplata_id = _zaplata_gotowka(conn, faktura_id)
    conn.execute(
        "INSERT INTO kpir_wpis (rok, lp, miesiac, data_zdarzenia, kol8_opis, zrodlo_typ, zrodlo_id) "
        "VALUES (2027, 1, '2027-05', '2027-05-10', 'Faktura zakupu', 'faktura_zakupu', ?)",
        (faktura_id,),
    )
    assert [kwoty for _, kwoty in vat_kasowy.zakupy_okresu(conn, "2027-05")] == [
        {"k_42": Decimal("5000.00"), "k_43": Decimal("1150.00")}
    ]

    polecenia.cofnij_zaplate_kasowa(
        cfg, conn, kontekst=kontekst_testowy(), rodzaj="bez_rachunku", zaplata_id=zaplata_id,
    )

    assert conn.execute("SELECT COUNT(*) FROM zaplata_bez_rachunku").fetchone()[0] == 0
    assert vat_kasowy.zakupy_okresu(conn, "2027-05") == []


@pytest.mark.parametrize(
    ("netto", "vat", "z_uwaga"),
    [("20000.00", "4600.00", True), ("10000.00", "2300.00", False)],
)
def test_cofniecie_gotowki_przypomina_o_korekcie_kosztu_tylko_ponad_prog(conn, cfg, netto, vat, z_uwaga):
    """Próg 15 000 zł: gotówka za 24 600,00 zł brutto wymagała korekty kosztu w KPiR, więc po cofnięciu człowiek ma ją
    wycofać. Przy 12 300,00 zł korekty nie było i program o niej nie mówi."""
    faktura_id = _dodaj_fakture_zakupu(conn, netto=netto, vat=vat, data="2027-03-15", przyjecie_ksef="2027-03-15")
    conn.execute(
        "INSERT INTO kpir_wpis (rok, lp, miesiac, data_zdarzenia, kol8_opis, zrodlo_typ, zrodlo_id) "
        "VALUES (2027, 1, '2027-03', '2027-03-15', 'Faktura zakupu', 'faktura_zakupu', ?)",
        (faktura_id,),
    )
    zaplata_id = _zaplata_gotowka(conn, faktura_id)

    usunieta = polecenia.cofnij_zaplate_kasowa(
        cfg, conn, kontekst=kontekst_testowy(), rodzaj="bez_rachunku", zaplata_id=zaplata_id,
    )

    assert ("KPiR za 2027-05" in usunieta.uwaga and "art. 22p" in usunieta.uwaga) is z_uwaga
    assert bool(usunieta.uwaga) is z_uwaga


def test_cofniecie_zaplaty_gotowka_odmawia_w_zamknietym_miesiacu(conn, cfg):
    """C158#5: zapłata z zamkniętego miesiąca nie wraca po cichu. Miesiąc 2027-05 zamknięty: odmowa, wiersz zostaje."""
    faktura_id = _zakup_kasowy(conn)
    zaplata_id = _zaplata_gotowka(conn, faktura_id)
    conn.execute("INSERT INTO zamkniecie_miesiaca (okres) VALUES ('2027-05')")

    with pytest.raises(NieprawidloweDaneError, match="zamknięt"):
        polecenia.cofnij_zaplate_kasowa(
            cfg, conn, kontekst=kontekst_testowy(), rodzaj="bez_rachunku", zaplata_id=zaplata_id,
        )

    assert conn.execute("SELECT COUNT(*) FROM zaplata_bez_rachunku").fetchone()[0] == 1


def _profil_miesieczny(conn) -> None:
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2027, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        metoda_kasowa=None,
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )


def _xml_zakupu(tmp_path: Path, nazwa: str, *, metoda_kasowa: bool) -> Path:
    """XML FA(3) faktury od dostawcy `Dostawca Sp. z o.o.`. `P_16` = 1, gdy dostawca rozlicza się metodą kasową."""
    dane = DaneFaktury(
        jst=False,
        gv=False,
        numer=nazwa,
        data_wystawienia=date(2027, 11, 10),
        data_sprzedazy=date(2027, 11, 10),
        miejsce_wystawienia="Warszawa",
        sprzedawca=Podmiot(nip="1112223344", nazwa="Dostawca Sp. z o.o.", adres_l1="ul. A 1", adres_l2="00-001 A"),
        nabywca=Podmiot(nip="1122003017", nazwa="Testowa Spółka", adres_l1="ul. B 2", adres_l2="00-002 B"),
        tryb_vat="vat",
        metoda_kasowa=metoda_kasowa,
        pozycje=(
            PozycjaFaktury(
                nazwa="Usługa", ilosc=Decimal("1"), jm="szt", cena_netto=Decimal("1000.00"), stawka_vat="23"
            ),
        ),
    )
    xml = tmp_path / f"{nazwa.replace('/', '_')}.xml"
    xml.write_bytes(buduj_fa3(dane))
    return xml


def _zakup_od_dostawcy(conn, tmp_path: Path, *, dostawca_kasowy: bool) -> int:
    """Zakup z 10.11.2027, netto 1000,00 zł, VAT 230,00 zł, z XML dostawcy pod `sciezka_xml`."""
    faktura_id = _dodaj_fakture_zakupu(
        conn, netto="1000.00", vat="230.00", data="2027-11-10", przyjecie_ksef="2027-11-10"
    )
    xml = _xml_zakupu(tmp_path, f"ZAK-{faktura_id}", metoda_kasowa=dostawca_kasowy)
    conn.execute("UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?", (str(xml), faktura_id))
    conn.commit()
    return faktura_id


def test_zakup_od_dostawcy_kasowego_niesie_mk_u_nabywcy_miesiecznego(conn, cfg, tmp_path):
    """Nabywca miesięczny (V7M), faktura od dostawcy na metodzie kasowej (P_16 = 1), 1000,00 zł netto i 230,00 zł VAT,
    wpływ w listopadzie 2027, zapłata 615,00 zł w grudniu. Ręcznie: 615 / 1230 = 1/2, więc grudzień daje
    K_42 = 1000 × 1/2 = 500,00 zł i K_43 = 230 × 1/2 = 115,00 zł, z MK. Listopad nie ma wiersza zakupu."""
    _profil_miesieczny(conn)
    faktura_id = _zakup_od_dostawcy(conn, tmp_path, dostawca_kasowy=True)
    rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="pelne")
    assert _krotki(conn, "SELECT okres, kasowa, dokument_zakupu FROM rejestr_vat_zakup") == [("2027-11", 1, "MK")]
    conn.execute(
        "INSERT INTO vat_kasowy_zaplata_zakup (faktura_zakupu_id, data_zaplaty, kwota_brutto) "
        "VALUES (?, '2027-12-05', '615.00')",
        (faktura_id,),
    )
    conn.commit()

    listopad = jpk_dane.zbierz(conn, "2027-11", cfg=cfg)
    grudzien = jpk_dane.zbierz(conn, "2027-12", cfg=cfg)

    assert listopad.zakup == ()
    assert [(w.dokument_zakupu, w.kwoty) for w in grudzien.zakup] == [
        ("MK", {"k_42": Decimal("500.00"), "k_43": Decimal("115.00")})
    ]


def test_zakup_nabywcy_kasowego_z_faktura_zwyklego_dostawcy_idzie_bez_mk(conn, cfg, tmp_path):
    """Nabywca na metodzie kasowej (kwartalny profil), dostawca zwykły (P_16 = 2). Zapłata 615,00 zł w grudniu daje
    części 500,00 zł (K_42) i 115,00 zł (K_43) bez oznaczenia MK."""
    _profil(conn, metoda_kasowa=True)
    faktura_id = _zakup_od_dostawcy(conn, tmp_path, dostawca_kasowy=False)
    rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="pelne")
    assert _krotki(conn, "SELECT kasowa, dokument_zakupu FROM rejestr_vat_zakup") == [(1, None)]
    conn.execute(
        "INSERT INTO vat_kasowy_zaplata_zakup (faktura_zakupu_id, data_zaplaty, kwota_brutto) "
        "VALUES (?, '2027-12-05', '615.00')",
        (faktura_id,),
    )
    conn.commit()

    grudzien = jpk_dane.zbierz(conn, "2027-12", cfg=cfg)

    assert [(w.dokument_zakupu, w.kwoty) for w in grudzien.zakup] == [
        (None, {"k_42": Decimal("500.00"), "k_43": Decimal("115.00")})
    ]


def test_zwykla_faktura_nabywcy_miesiecznego_bez_kasowej_idzie_bez_mk(conn, cfg, tmp_path):
    """Dostawca z P_16 = 2 i nabywca miesięczny: zwykły wiersz bez kasowej i bez MK, w okresie wpływu."""
    _profil_miesieczny(conn)
    faktura_id = _zakup_od_dostawcy(conn, tmp_path, dostawca_kasowy=False)
    rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="pelne")
    assert _krotki(conn, "SELECT okres, kasowa, dokument_zakupu FROM rejestr_vat_zakup") == [("2027-11", 0, None)]

    listopad = jpk_dane.zbierz(conn, "2027-11", cfg=cfg)

    assert [w.dokument_zakupu for w in listopad.zakup] == [None]
    assert listopad.zakup[0].kwoty["k_43"] == Decimal("230.00")


def test_stary_wiersz_z_p16_1_bez_mk_nie_przechodzi_po_cichu_do_jpk(conn, cfg, tmp_path):
    """Wiersz zapisany przed tą regułą: faktura P_16 = 1, `kasowa = 0`, bez MK. JPK za jego okres odmawia, a ponowne
    zasilenie tego wiersza też odmawia, zamiast zwrócić stary wiersz jako poprawny."""
    _profil_miesieczny(conn)
    faktura_id = _zakup_od_dostawcy(conn, tmp_path, dostawca_kasowy=True)
    rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="pelne")
    conn.execute(
        "UPDATE rejestr_vat_zakup SET kasowa = 0, dokument_zakupu = NULL WHERE faktura_zakupu_id = ?",
        (faktura_id,),
    )
    conn.commit()

    with pytest.raises(NieprawidloweDaneError) as blad:
        jpk_dane.zbierz(conn, "2027-11", cfg=cfg)
    assert blad.value.kod == "jpk.zakup_bez_mk"
    assert "F/1" in str(blad.value)
    assert "2027-11" in str(blad.value)

    with pytest.raises(VatJpkError, match="ma już wiersz rejestru VAT zakupu"):
        rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="pelne")


def test_zakup_w_walucie_od_dostawcy_kasowego_odmawia_z_nazwa_dostawcy(conn, tmp_path):
    """Faktura w EUR od dostawcy na metodzie kasowej: odmowa wskazuje dostawcę, a nie nabywcę. Brak wpisu."""
    _profil_miesieczny(conn)
    faktura_id = _zakup_od_dostawcy(conn, tmp_path, dostawca_kasowy=True)
    conn.execute("UPDATE faktura_zakupu SET waluta = 'EUR' WHERE id = ?", (faktura_id,))
    conn.commit()

    with pytest.raises(VatJpkError, match="dostawca rozlicza się w metodzie kasowej") as blad:
        rv.zasilanie_zakup(
            conn, faktura_id, prawo_do_odliczenia="pelne", kwoty_pln=(Decimal("1000.00"), Decimal("230.00"))
        )
    assert blad.value.kod == "rejestr_vat.kasowy_zakup_waluta"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zakup").fetchone()[0] == 0


def test_mk_podany_dla_faktury_spoza_ksef_niesie_metode_kasowa_dostawcy(conn):
    """Faktura spoza KSeF nie ma XML, więc dostawcę na metodzie kasowej wskazuje wołający `dokument_zakupu='MK'`.
    Ręcznie: netto 1000,00 zł, VAT 230,00 zł, wpływ 10.11.2027. Wiersz dostaje `kasowa = 1` i MK."""
    _profil_miesieczny(conn)
    faktura_id = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2027-11-10", przyjecie_ksef="2027-11-10")
    # Pomocnik zakłada zakup z KSeF z P_16 = 2; spoza KSeF pliku nie ma (pusta ścieżka).
    conn.execute("UPDATE faktura_zakupu SET zrodlo = 'poza_ksef', sciezka_xml = '' WHERE id = ?", (faktura_id,))
    conn.commit()
    rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="pelne", dokument_zakupu="MK")
    assert _krotki(conn, "SELECT kasowa, dokument_zakupu FROM rejestr_vat_zakup") == [(1, "MK")]


def test_mk_podany_przy_p16_2_odmawia_bez_zapisu(conn, tmp_path):
    """XML mówi `P_16` = 2 (dostawca nie na metodzie kasowej), a wołający podaje MK. Program nie wybiera, która
    odpowiedź jest prawdziwa: odmowa przed zapisem."""
    _profil_miesieczny(conn)
    faktura_id = _zakup_od_dostawcy(conn, tmp_path, dostawca_kasowy=False)
    with pytest.raises(VatJpkError) as blad:
        rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="pelne", dokument_zakupu="MK")
    assert blad.value.kod == "rejestr_vat.mk_sprzeczne_z_xml"
    assert _krotki(conn, "SELECT count(*) FROM rejestr_vat_zakup") == [(0,)]


def _zakup_kasowy(conn) -> int:
    """Zakup z 15.03.2027 na metodzie kasowej nabywcy, zapisany w rejestrze zakupu."""
    _profil(conn, metoda_kasowa=True)
    faktura_id = _dodaj_fakture_zakupu(
        conn, netto="10000.00", vat="2300.00", data="2027-03-15", przyjecie_ksef="2027-03-15"
    )
    rv.zasilanie_zakup(conn, faktura_id)
    return faktura_id


def test_rozloz_zakup_polowa_zaplaty_daje_1150_zl_vat_i_5000_zl_netto():
    zdarzenia = vat_kasowy.rozloz_zakup(
        {"k_42": NETTO, "k_43": VAT}, BRUTTO, [(date(2027, 5, 10), Decimal("6150.00"))]
    )
    assert [z.okres for z in zdarzenia] == ["2027-05"]
    assert zdarzenia[0].kwoty == {"k_42": Decimal("5000.00"), "k_43": Decimal("1150.00")}


def test_rozloz_zakup_dwie_zaplaty_sumuja_sie_do_faktury_co_do_grosza():
    # 2 300 × 4 000 / 12 300 = 747,97; reszta 1 552,03. Netto: 10 000 × 4 000 / 12 300 = 3 252,03.
    zdarzenia = vat_kasowy.rozloz_zakup(
        {"k_42": NETTO, "k_43": VAT},
        BRUTTO,
        [(date(2027, 5, 10), Decimal("4000.00")), (date(2027, 6, 2), Decimal("8300.00"))],
    )
    assert [z.kwoty["k_43"] for z in zdarzenia] == [Decimal("747.97"), Decimal("1552.03")]
    assert sum((z.kwoty["k_42"] for z in zdarzenia), Decimal("0")) == NETTO
    assert sum((z.kwoty["k_43"] for z in zdarzenia), Decimal("0")) == VAT


def test_zakup_bez_zaplaty_nie_ma_odliczenia(conn):
    _zakup_kasowy(conn)
    assert _krotki(conn, "SELECT kasowa FROM rejestr_vat_zakup") == [(1,)]
    assert vat_kasowy.zakupy_okresu(conn, "2027-03") == []
    assert vat_kasowy.zakupy_okresu(conn, "2027-05") == []


def test_zaplata_z_gotowki_liczy_sie_jako_zaplata_zakupu(conn):
    faktura_id = _zakup_kasowy(conn)
    conn.execute(
        "INSERT INTO zaplata_bez_rachunku (faktura_zakupu_id, data, kwota) VALUES (?, '2027-05-10', '6150.00')",
        (faktura_id,),
    )
    wiersze = vat_kasowy.zakupy_okresu(conn, "2027-05")
    assert [kwoty for _, kwoty in wiersze] == [{"k_42": Decimal("5000.00"), "k_43": Decimal("1150.00")}]


def _zakup_p16_memorialowy(conn) -> int:
    """Zakup z KSeF od sprzedawcy na metodzie kasowej (P_16 = 1): netto 1000,00 zł, VAT 230,00 zł, wpływ 20.11.2026.
    Nabywca jest memoriałowy (profil bez metody kasowej), więc wiersz dostaje `kasowa = 1` tylko z P_16."""
    _profil(conn, metoda_kasowa=False)
    faktura_id = _dodaj_fakture_zakupu(
        conn, netto="1000.00", vat="230.00", data="2026-11-20", przyjecie_ksef="2026-11-20"
    )
    conn.execute(
        "UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?", (plik_xml_zakupu(conn, "zakup-p16", "1"), faktura_id)
    )
    conn.commit()
    return faktura_id


def test_nabywca_memorialowy_z_zakupem_p16_odlicza_z_zaplat(conn, cfg):
    """Ręcznie: brutto 1230,00 (netto 1000,00 + VAT 230,00), P_16 = 1, ujête w listopadzie 2026. Zapłata 615,00
    w grudniu to połowa brutto: VAT 230 × 615 / 1230 = 115,00 i netto 1000 × 615 / 1230 = 500,00. Odliczenie idzie
    w grudniu, w listopadzie nic. Druga zapłata 615,00 w styczniu daje resztę tą samą kwotą. Bez poprawki wiersz się
    nie zapisywał (odmowa z P_16), więc test jest czerwony."""
    faktura_id = _zakup_p16_memorialowy(conn)

    rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="pelne")

    assert _krotki(conn, "SELECT kasowa FROM rejestr_vat_zakup") == [(1,)]
    assert vat_kasowy.zakupy_okresu(conn, "2026-11") == []
    uslugi_vat_kasowy.zaplac_zakup(
        cfg, conn, kontekst=kontekst_testowy(), faktura_zakupu_id=faktura_id,
        data_zaplaty=date(2026, 12, 10), kwota="615,00",
    )
    assert vat_kasowy.zakupy_okresu(conn, "2026-11") == []
    assert [kwoty for _, kwoty in vat_kasowy.zakupy_okresu(conn, "2026-12")] == [
        {"k_42": Decimal("500.00"), "k_43": Decimal("115.00")}
    ]
    uslugi_vat_kasowy.zaplac_zakup(
        cfg, conn, kontekst=kontekst_testowy(), faktura_zakupu_id=faktura_id,
        data_zaplaty=date(2027, 1, 8), kwota="615,00",
    )
    assert [kwoty for _, kwoty in vat_kasowy.zakupy_okresu(conn, "2027-01")] == [
        {"k_42": Decimal("500.00"), "k_43": Decimal("115.00")}
    ]


def test_koszt_kpir_zakupu_p16_ksieguje_sie_od_razu_netto(conn, cfg):
    """Koszt w KPiR idzie od razu w miesiącu wpływu, netto 1000,00 zł. VAT wchodzi z zapłat (test wyżej). Odmowa
    z rejestru cofała księgowanie KPiR w tej samej transakcji, więc bez poprawki koszt nie był zapisany."""
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0"))
    faktura_id = _zakup_p16_memorialowy(conn)

    wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg,
        conn,
        faktura_id,
        kontekst=kontekst_testowy(),
        miesiac="2026-11",
        kolumna_kosztu="13",
        odliczenie="pelne",
        srodek_trwaly=False,
    )

    assert Decimal(str(wynik.koszt_w_kpir)) == Decimal("1000.00")


def test_zaplac_zakup_zapisuje_zaplate_i_odlicza_w_jej_miesiacu(conn, cfg):
    faktura_id = _zakup_kasowy(conn)
    uslugi_vat_kasowy.zaplac_zakup(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        faktura_zakupu_id=faktura_id,
        data_zaplaty=date(2027, 5, 10),
        kwota="6150,00",
    )
    wiersze = vat_kasowy.zakupy_okresu(conn, "2027-05")
    assert len(wiersze) == 1
    wiersz, kwoty = wiersze[0]
    assert wiersz["dowod_zakupu"] == "F/1"
    assert kwoty == {"k_42": Decimal("5000.00"), "k_43": Decimal("1150.00")}
    assert vat_kasowy.zakupy_okresu(conn, "2027-03") == []
    assert _krotki(
        conn, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'vat_kasowy_zaplata_zakup'"
    ) == [(1,)]


def test_zaplac_zakup_odmawia_nadplaty(conn, cfg):
    faktura_id = _zakup_kasowy(conn)
    uslugi_vat_kasowy.zaplac_zakup(
        cfg, conn, kontekst=kontekst_testowy(), faktura_zakupu_id=faktura_id,
        data_zaplaty=date(2027, 5, 10), kwota="6150,00",
    )
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_vat_kasowy.zaplac_zakup(
            cfg, conn, kontekst=kontekst_testowy(), faktura_zakupu_id=faktura_id,
            data_zaplaty=date(2027, 5, 11), kwota="6150,01",
        )
    assert blad.value.kod == "podatki.vat_kasowy_zakup_nadplata"
    assert _krotki(conn, "SELECT count(*) FROM vat_kasowy_zaplata_zakup") == [(1,)]


def _zaplata_gotowka_zakupu(conn, faktura_id: int, data: date, kwota: str) -> None:
    uslugi_kontrahenci.zapisz_zaplate_bez_rachunku(
        conn, faktura_zakupu_id=faktura_id, data=data, kwota_tekst=kwota, kontekst=kontekst_testowy(),
    )


def test_gotowka_potem_reczna_ta_sama_odmawia_i_nie_dopisuje_wiersza(conn, cfg):
    # Zakup 12 300,00 zł brutto, VAT 2 300,00 zł. Gotówka 6 150,00 zł z 10.05.2027 zapisana najpierw. Ta sama kwota
    # ręcznie tego dnia to ta sama zapłata, która liczy się raz. VAT do odliczenia: 2 300 × 6 150 / 12 300 = 1 150,00 zł.
    faktura_id = _zakup_kasowy(conn)
    _zaplata_gotowka_zakupu(conn, faktura_id, date(2027, 5, 10), "6150,00")
    (id_gotowki,) = conn.execute("SELECT id FROM zaplata_bez_rachunku").fetchone()

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_vat_kasowy.zaplac_zakup(
            cfg, conn, kontekst=kontekst_testowy(), faktura_zakupu_id=faktura_id,
            data_zaplaty=date(2027, 5, 10), kwota="6150,00",
        )

    assert blad.value.kod == "podatki.vat_kasowy_juz_zapisana_gotowka"
    assert f"wpis nr {id_gotowki}" in str(blad.value)
    assert f"podatki vat-kasowy cofnij --rodzaj bez_rachunku --id {id_gotowki}" in str(blad.value)
    assert _krotki(conn, "SELECT count(*) FROM vat_kasowy_zaplata_zakup") == [(0,)]
    assert _krotki(conn, "SELECT count(*) FROM zaplata_bez_rachunku") == [(1,)]
    assert [kwoty for _, kwoty in vat_kasowy.zakupy_okresu(conn, "2027-05")] == [
        {"k_42": Decimal("5000.00"), "k_43": Decimal("1150.00")}
    ]


def test_reczna_potem_gotowka_ta_sama_odmawia_i_nie_dopisuje_wiersza(conn, cfg):
    # Ta sama zapłata 6 150,00 zł z 10.05.2027, najpierw ręcznie na metodzie kasowej, potem gotówką tego dnia.
    # VAT do odliczenia nadal 2 300 × 6 150 / 12 300 = 1 150,00 zł, bo drugi wiersz nie powstaje.
    faktura_id = _zakup_kasowy(conn)
    uslugi_vat_kasowy.zaplac_zakup(
        cfg, conn, kontekst=kontekst_testowy(), faktura_zakupu_id=faktura_id,
        data_zaplaty=date(2027, 5, 10), kwota="6150,00",
    )
    (id_wpisu,) = conn.execute("SELECT id FROM vat_kasowy_zaplata_zakup").fetchone()

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zaplata_gotowka_zakupu(conn, faktura_id, date(2027, 5, 10), "6150,00")

    assert blad.value.kod == "zaplata.juz_zapisana_reczna"
    assert f"wpis nr {id_wpisu}" in str(blad.value)
    assert f"podatki vat-kasowy cofnij --rodzaj zakup --id {id_wpisu}" in str(blad.value)
    assert _krotki(conn, "SELECT count(*) FROM zaplata_bez_rachunku") == [(0,)]
    assert _krotki(conn, "SELECT count(*) FROM vat_kasowy_zaplata_zakup") == [(1,)]
    assert [kwoty for _, kwoty in vat_kasowy.zakupy_okresu(conn, "2027-05")] == [
        {"k_42": Decimal("5000.00"), "k_43": Decimal("1150.00")}
    ]


@pytest.mark.parametrize(("dzien", "kwota"), [(date(2027, 5, 11), "6150,00"), (date(2027, 5, 10), "1000,00")])
def test_gotowka_potem_reczna_inny_dzien_albo_kwota_przechodzi(conn, cfg, dzien, kwota):
    faktura_id = _zakup_kasowy(conn)
    _zaplata_gotowka_zakupu(conn, faktura_id, date(2027, 5, 10), "6150,00")

    uslugi_vat_kasowy.zaplac_zakup(
        cfg, conn, kontekst=kontekst_testowy(), faktura_zakupu_id=faktura_id,
        data_zaplaty=dzien, kwota=kwota,
    )

    assert _krotki(conn, "SELECT count(*) FROM vat_kasowy_zaplata_zakup") == [(1,)]
    assert _krotki(conn, "SELECT count(*) FROM zaplata_bez_rachunku") == [(1,)]


@pytest.mark.parametrize(("dzien", "kwota"), [(date(2027, 5, 11), "6150,00"), (date(2027, 5, 10), "1000,00")])
def test_reczna_potem_gotowka_inny_dzien_albo_kwota_przechodzi(conn, cfg, dzien, kwota):
    faktura_id = _zakup_kasowy(conn)
    uslugi_vat_kasowy.zaplac_zakup(
        cfg, conn, kontekst=kontekst_testowy(), faktura_zakupu_id=faktura_id,
        data_zaplaty=date(2027, 5, 10), kwota="6150,00",
    )

    _zaplata_gotowka_zakupu(conn, faktura_id, dzien, kwota)

    assert _krotki(conn, "SELECT count(*) FROM vat_kasowy_zaplata_zakup") == [(1,)]
    assert _krotki(conn, "SELECT count(*) FROM zaplata_bez_rachunku") == [(1,)]


def test_zapis_napisem_porownuje_kwote_liczbowo(conn, cfg):
    # Ręczna zapłata zapisana jako "6150" bez groszy i gotówka "6150,00" zapisana jako "6150.00" to ta sama kwota.
    faktura_id = _zakup_kasowy(conn)
    uslugi_vat_kasowy.zaplac_zakup(
        cfg, conn, kontekst=kontekst_testowy(), faktura_zakupu_id=faktura_id,
        data_zaplaty=date(2027, 5, 10), kwota="6150",
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zaplata_gotowka_zakupu(conn, faktura_id, date(2027, 5, 10), "6150,00")

    assert blad.value.kod == "zaplata.juz_zapisana_reczna"
    assert _krotki(conn, "SELECT count(*) FROM zaplata_bez_rachunku") == [(0,)]


def test_zwrot_z_kwota_ujemna_nie_jest_powtorka_dodatniej_zaplaty(conn, cfg):
    # Zwrot -6 150,00 zł z tego samego dnia nie jest powtórką zapłaty 6 150,00 zł: znak wchodzi do porównania.
    faktura_id = _zakup_kasowy(conn)
    conn.execute(
        "INSERT INTO vat_kasowy_zaplata_zakup (faktura_zakupu_id, data_zaplaty, kwota_brutto) "
        "VALUES (?, '2027-05-10', '-6150.00')",
        (faktura_id,),
    )
    conn.commit()

    uslugi_vat_kasowy.zaplac_zakup(
        cfg, conn, kontekst=kontekst_testowy(), faktura_zakupu_id=faktura_id,
        data_zaplaty=date(2027, 5, 10), kwota="6150,00",
    )

    assert _krotki(conn, "SELECT count(*) FROM vat_kasowy_zaplata_zakup") == [(2,)]


def test_zaplac_zakup_spoza_metody_kasowej_odmawia(conn, cfg):
    _profil(conn, metoda_kasowa=True)
    faktura_id = _dodaj_fakture_zakupu(conn, data="2027-03-15", przyjecie_ksef="2027-03-15")
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_vat_kasowy.zaplac_zakup(
            cfg, conn, kontekst=kontekst_testowy(), faktura_zakupu_id=faktura_id,
            data_zaplaty=date(2027, 5, 10), kwota="100,00",
        )
    assert blad.value.kod == "podatki.vat_kasowy_zakup_nie_kasowy"


def test_zakup_bez_profilu_kasowego_nie_dostaje_wiersza_kasowego(conn):
    _profil(conn, metoda_kasowa=False)
    _dodaj_fakture_zakupu(conn, data="2027-03-15", przyjecie_ksef="2027-03-15")
    faktura_id = conn.execute("SELECT id FROM faktura_zakupu").fetchone()[0]
    rv.zasilanie_zakup(conn, faktura_id)
    assert _krotki(conn, "SELECT kasowa FROM rejestr_vat_zakup") == [(0,)]


def test_zakup_w_walucie_na_metodzie_kasowej_odmawia_wpisu(conn):
    _profil(conn, metoda_kasowa=True)
    faktura_id = _dodaj_fakture_zakupu(conn, data="2027-03-15", przyjecie_ksef="2027-03-15")
    # Kurs jest zapisany, więc odmowa dotyczy metody kasowej, a nie braku kursu.
    conn.execute("UPDATE faktura_zakupu SET waluta = 'EUR', kurs_nbp = '4.2500' WHERE id = ?", (faktura_id,))
    with pytest.raises(VatJpkError) as blad:
        rv.zasilanie_zakup(conn, faktura_id)
    assert blad.value.kod == "rejestr_vat.kasowy_zakup_waluta"
    assert _krotki(conn, "SELECT count(*) FROM rejestr_vat_zakup") == [(0,)]


def _sprzedaz_2026_w_ewidencji(conn) -> None:
    # Działalność zaczęła się przed 2027 r., więc limit małego podatnika za 2026 r. wymaga ewidencji sprzedaży.
    # Jeden raport kasy 1 000,00 zł netto (1 230,00 zł brutto) to obrót daleko pod limitem, bez wpływu na JPK 2027.
    conn.execute(
        "INSERT INTO rejestr_vat_raport_kasy (okres, dowod_sprzedazy, data_raportu, stawka, brutto, netto, "
        "podatek, k_19, k_20) VALUES ('2026-12', 'RO/2026/0001', '2026-12-31', '23', '1230.00', '1000.00', "
        "'230.00', '1000.00', '230.00')"
    )


def test_jpk_v7k_wykazuje_zakup_nabywcy_w_okresie_zaplaty_bez_mk(conn, cfg):
    faktura_id = _zakup_kasowy(conn)
    _sprzedaz_2026_w_ewidencji(conn)
    uslugi_vat_kasowy.zaplac_zakup(
        cfg, conn, kontekst=kontekst_testowy(), faktura_zakupu_id=faktura_id,
        data_zaplaty=date(2027, 5, 10), kwota="6150,00",
    )
    # Ewidencja pliku to miesiąc pliku: w marcu zakup bez zapłaty nie ma żadnego wiersza zakupu w ogóle.
    # Zwykły wiersz (bez metody kasowej) nie ma DokumentZakupu, więc sprawdzenie po tym elemencie go nie widzi.
    _zapisz_nadwyzke_otwarcia_testu(conn, "2027-03", Decimal("0"))
    marzec = etree.fromstring(v7k.generuj(conn, cfg, "2027-03", data_wytworzenia=_WYTWORZENIE).xml_bytes)
    assert list(marzec.iter(f"{_NS}ZakupWiersz")) == []

    # Maj: dokładnie jeden wiersz zakupu w całym pliku, część z zapłaty 10.05, oznaczona MK, z K_42 i K_43.
    _zapisz_nadwyzke_otwarcia_testu(conn, "2027-05", Decimal("0"))
    maj = etree.fromstring(v7k.generuj(conn, cfg, "2027-05", data_wytworzenia=_WYTWORZENIE).xml_bytes)
    wiersze = list(maj.iter(f"{_NS}ZakupWiersz"))
    assert len(wiersze) == 1
    # Dostawca ma XML z P_16 = 2 (`plik_xml_zakupu`), nie jest na metodzie kasowej, więc zakup nabywcy idzie bez MK.
    assert wiersze[0].find(f"{_NS}DokumentZakupu") is None
    assert wiersze[0].find(f"{_NS}K_43").text == "1150.00"
    assert wiersze[0].find(f"{_NS}K_42").text == "5000.00"


def test_przedplata_przed_otrzymaniem_faktury_odlicza_sie_w_okresie_wplywu(conn):
    # Zapłata 28.02, faktura 15.03: prawo do odliczenia nie powstaje przed otrzymaniem faktury
    # (art. 86 ust. 10b pkt 1 ustawy o VAT), więc część z lutego wchodzi do marca razem z marcową.
    faktura_id = _zakup_kasowy(conn)
    conn.executemany(
        "INSERT INTO zaplata_bez_rachunku (faktura_zakupu_id, data, kwota) VALUES (?, ?, ?)",
        [(faktura_id, "2027-02-28", "6150.00"), (faktura_id, "2027-03-20", "6150.00")],
    )
    assert vat_kasowy.zakupy_okresu(conn, "2027-02") == []
    assert [kwoty for _, kwoty in vat_kasowy.zakupy_okresu(conn, "2027-03")] == [{"k_42": NETTO, "k_43": VAT}]


def _zakup_kasowy_srodek(conn) -> int:
    """Zakup środka trwałego z 15.03.2027 na metodzie kasowej nabywcy: netto w K_40, VAT w K_41."""
    _profil(conn, metoda_kasowa=True)
    faktura_id = _dodaj_fakture_zakupu(
        conn, netto="10000.00", vat="2300.00", data="2027-03-15", przyjecie_ksef="2027-03-15"
    )
    rv.zasilanie_zakup(conn, faktura_id, srodek_trwaly=True)
    return faktura_id


def test_zakup_srodka_trwalego_na_metodzie_kasowej_idzie_do_k_40_i_k_41(conn, cfg):
    # Netto 10 000,00 zł, VAT 2 300,00 zł, brutto 12 300,00 zł. Zapłata 6 150,00 zł to połowa:
    # K_40 = 10 000 × 6 150 / 12 300 = 5 000,00 zł, K_41 = 2 300 × 6 150 / 12 300 = 1 150,00 zł.
    faktura_id = _zakup_kasowy_srodek(conn)
    _sprzedaz_2026_w_ewidencji(conn)
    uslugi_vat_kasowy.zaplac_zakup(
        cfg, conn, kontekst=kontekst_testowy(), faktura_zakupu_id=faktura_id,
        data_zaplaty=date(2027, 5, 10), kwota="6150,00",
    )
    wiersze = vat_kasowy.zakupy_okresu(conn, "2027-05")
    assert [kwoty for _, kwoty in wiersze] == [{"k_40": Decimal("5000.00"), "k_41": Decimal("1150.00")}]

    _zapisz_nadwyzke_otwarcia_testu(conn, "2027-05", Decimal("0"))
    maj = etree.fromstring(v7k.generuj(conn, cfg, "2027-05", data_wytworzenia=_WYTWORZENIE).xml_bytes)
    (wiersz,) = list(maj.iter(f"{_NS}ZakupWiersz"))
    assert wiersz.find(f"{_NS}DokumentZakupu") is None
    assert wiersz.find(f"{_NS}K_40").text == "5000.00"
    assert wiersz.find(f"{_NS}K_41").text == "1150.00"
    assert wiersz.find(f"{_NS}K_42") is None
    assert wiersz.find(f"{_NS}K_43") is None


def test_zaplata_zakupu_czyta_sume_w_tej_samej_transakcji_co_zapis(conn, cfg, monkeypatch):
    # Suma zapłat i jej sprawdzenie idą w transakcji z INSERT. Czytane przed `BEGIN`, dwie równoległe zapłaty
    # 6 150,00 zł mogłyby obie zobaczyć 0 zł wpłaconych i przejść (2 × 6 150 > 12 300 zł brutto).
    faktura_id = _zakup_kasowy(conn)
    oryginal = vat_kasowy.zaplaty_zakupu
    stan_transakcji = []

    def szpieg(polaczenie, faktura):
        stan_transakcji.append(polaczenie.in_transaction)
        return oryginal(polaczenie, faktura)

    monkeypatch.setattr(vat_kasowy, "zaplaty_zakupu", szpieg)
    uslugi_vat_kasowy.zaplac_zakup(
        cfg, conn, kontekst=kontekst_testowy(), faktura_zakupu_id=faktura_id,
        data_zaplaty=date(2027, 5, 10), kwota="6150,00",
    )
    assert stan_transakcji == [True]


def test_zaplata_sprzedazy_czyta_sume_w_tej_samej_transakcji_co_zapis(conn, cfg, monkeypatch):
    # Sprzedaż 1230,00 zł brutto (netto 1000,00 + VAT 230,00) na metodzie kasowej, nabywca niezarejestrowany.
    # Suma zapłat ma być czytana w BEGIN IMMEDIATE razem z INSERT, tak jak przy zakupie (C226#6).
    faktura_id = _dodaj_fakture_sprzedazy(conn)
    _ustaw_sume_sprzedazy(conn, faktura_id)
    rv.zasilanie_sprzedaz(conn, faktura_id)
    conn.execute(
        "UPDATE rejestr_vat_sprzedaz SET kasowa = 1, nabywca_czynny = 0 WHERE faktura_sprzedazy_id = ?",
        (faktura_id,),
    )
    oryginal = vat_kasowy.zaplaty_sprzedazy
    stan_transakcji = []

    def szpieg(polaczenie, faktura):
        stan_transakcji.append(polaczenie.in_transaction)
        return oryginal(polaczenie, faktura)

    monkeypatch.setattr(vat_kasowy, "zaplaty_sprzedazy", szpieg)
    uslugi_vat_kasowy.zaplac_fakture(
        cfg, conn, kontekst=kontekst_testowy(), faktura_id=faktura_id,
        data_zaplaty=date(2026, 9, 20), kwota="600,00",
    )
    assert stan_transakcji == [True]
    assert _krotki(conn, "SELECT count(*) FROM vat_kasowy_zaplata") == [(1,)]


def _ustaw_sume_sprzedazy(conn, faktura_id: int) -> None:
    """Helper `_dodaj_fakture_sprzedazy` z test_rejestr_vat_model zapisuje sumy nagłówka jako 0, a sprzedaż kasowa
    liczy próg brutto i nadpłatę z nagłówka. Ustawiamy go jak pozycję: netto 1000,00, VAT 230,00, brutto 1230,00."""
    conn.execute(
        "UPDATE faktura_sprzedazy SET netto = '1000.00', vat = '230.00', brutto = '1230.00' WHERE id = ?",
        (faktura_id,),
    )
    conn.commit()


def _sprzedaz_kasowa(conn, numer: str = "FV/2026/1") -> int:
    """Sprzedaż 1230,00 zł brutto (netto 1000,00 + VAT 230,00) na metodzie kasowej, nabywca niezarejestrowany."""
    faktura_id = _dodaj_fakture_sprzedazy(conn, numer=numer)
    _ustaw_sume_sprzedazy(conn, faktura_id)
    rv.zasilanie_sprzedaz(conn, faktura_id)
    conn.execute(
        "UPDATE rejestr_vat_sprzedaz SET kasowa = 1, nabywca_czynny = 0 WHERE faktura_sprzedazy_id = ?",
        (faktura_id,),
    )
    conn.commit()
    return faktura_id


def _pozycja_wyciagu(conn, *, data: str, kwota: str, hash_pozycji: str) -> int:
    return conn.execute(
        "INSERT INTO wyciag_pozycja (rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku, "
        "typ_zrodla, hash_pozycji) VALUES ('PL61', ?, ?, 'wpłata', 'w.mt940', 'mt940', ?)",
        (data, kwota, hash_pozycji),
    ).lastrowid


def test_reczna_zaplata_uwzglednia_przydzial_rozdzielonej_wplaty(conn, cfg):
    """Wpłata 1000,00 zł z wyciągu rozdzielona przydziałem 1000,00 zł na fakturę 1230,00 zł brutto.
    Zapłacone to 1000,00 zł (przydział, FK na pozycji jest NULL). Ręczna zapłata 300,00 zł daje
    1000,00 + 300,00 = 1300,00 zł, czyli 70,00 zł ponad brutto: odmowa, bo nadpłata blokuje JPK."""
    faktura_id = _sprzedaz_kasowa(conn)
    pozycja_id = _pozycja_wyciagu(conn, data="2026-09-10", kwota="1000.00", hash_pozycji="hash-u5-nadplata")
    conn.execute(
        "INSERT INTO wyciag_pozycja_przypisanie (pozycja_id, faktura_sprzedazy_id, kwota_grosze) VALUES (?, ?, 100000)",
        (pozycja_id, faktura_id),
    )
    conn.commit()

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_vat_kasowy.zaplac_fakture(
            cfg, conn, kontekst=kontekst_testowy(), faktura_id=faktura_id,
            data_zaplaty=date(2026, 9, 20), kwota="300,00",
        )
    assert blad.value.kod == "podatki.vat_kasowy_nadplata"
    assert _krotki(conn, "SELECT count(*) FROM vat_kasowy_zaplata") == [(0,)]


def test_reczna_zaplata_nie_traktuje_rozdzielonej_pozycji_jak_niedopasowanej(conn, cfg):
    """Wpłata 600,00 zł z wyciągu rozdzielona na inną fakturę (przydział 60000 gr) nie jest niedopasowaną
    pozycją. Ręczna zapłata 600,00 zł za fakturę 1230,00 zł tego samego dnia to inna wpłata: zapisuje się."""
    faktura_id = _sprzedaz_kasowa(conn)
    inna_id = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/2", nr_ksef=None)
    _ustaw_sume_sprzedazy(conn, inna_id)
    pozycja_id = _pozycja_wyciagu(conn, data="2026-09-20", kwota="600.00", hash_pozycji="hash-u5-rozdzial")
    conn.execute(
        "INSERT INTO wyciag_pozycja_przypisanie (pozycja_id, faktura_sprzedazy_id, kwota_grosze) VALUES (?, ?, 60000)",
        (pozycja_id, inna_id),
    )
    conn.commit()

    uslugi_vat_kasowy.zaplac_fakture(
        cfg, conn, kontekst=kontekst_testowy(), faktura_id=faktura_id,
        data_zaplaty=date(2026, 9, 20), kwota="600,00",
    )

    assert _krotki(conn, "SELECT count(*) FROM vat_kasowy_zaplata") == [(1,)]

def _zakup_bez_mk_w_kpir(conn, tmp_path: Path, cfg) -> int:
    """JDG na miesięcznym JPK: zakup od dostawcy na metodzie kasowej (P_16 = 1), wpływ w listopadzie 2027, wiersz
    zapisany PRZED regułą MK (`dokument_zakupu` NULL, `kasowa` 0), a zakup zaksięgowany w KPiR.

    Ręcznie: netto 1000,00 zł, VAT 230,00 zł, brutto 1230,00 zł; zapłata 615,00 zł w grudniu = połowa brutto, więc
    K_42 = 1000 × 615 / 1230 = 500,00 zł i K_43 = 230 × 615 / 1230 = 115,00 zł.

    Rejestr VAT zasila tylko zaksięgowanie KPiR, tak jak w zwykłym zakupie. Stan sprzed reguły MK powstaje dopiero po
    nim: zasilenie wiersza drugi raz z `kasowa` 1 i MK zmieniałoby go przy istniejącym wierszu, a to jest odmowa."""
    _profil_miesieczny(conn)
    # KPiR roku zaczyna się remanentem początkowym (pozycja 1), bez niego zakup się nie zaksięguje.
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2027, data_spisu=date(2027, 1, 1), wartosc=Decimal("0"))
    faktura_id = _zakup_od_dostawcy(conn, tmp_path, dostawca_kasowy=True)
    uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg,
        conn,
        faktura_id,
        kontekst=kontekst_testowy(),
        miesiac="2027-11",
        kolumna_kosztu="13",
        odliczenie="pelne",
        srodek_trwaly=False,
    )
    conn.execute(
        "UPDATE rejestr_vat_zakup SET kasowa = 0, dokument_zakupu = NULL WHERE faktura_zakupu_id = ?", (faktura_id,)
    )
    conn.commit()
    return faktura_id


def test_jdg_z_wpisem_kpir_naprawa_mk_nie_rusza_kwot_ani_kpir(conn, cfg, tmp_path):
    """Naprawa wiersza sprzed reguły MK w JDG z wpisem KPiR: zmienia `kasowa` i `dokument_zakupu`, nic więcej.
    Kwoty K_42/K_43 i wpis KPiR zostają takie same, a zmiana idzie do dziennika z wartościami przed i po."""
    faktura_id = _zakup_bez_mk_w_kpir(conn, tmp_path, cfg)
    kpir_przed = _krotki(conn, "SELECT lp, kol8_opis FROM kpir_wpis ORDER BY id")
    kwoty_przed = _krotki(conn, "SELECT k_42, k_43, prawo_do_odliczenia FROM rejestr_vat_zakup")

    zdanie = uslugi_vat_kasowy.uzupelnij_mk_zakupu(
        cfg, conn, kontekst=kontekst_testowy(), faktura_zakupu_id=faktura_id
    )

    assert "MK" in zdanie
    assert _krotki(conn, "SELECT kasowa, dokument_zakupu FROM rejestr_vat_zakup") == [(1, "MK")]
    assert _krotki(conn, "SELECT k_42, k_43, prawo_do_odliczenia FROM rejestr_vat_zakup") == kwoty_przed
    assert _krotki(conn, "SELECT lp, kol8_opis FROM kpir_wpis ORDER BY id") == kpir_przed
    wpis = conn.execute(
        "SELECT dane_przed, dane_po FROM dziennik_zdarzen WHERE operacja = 'rejestr_vat_zakup_mk_uzupelnij'"
    ).fetchone()
    assert wpis is not None
    assert '"dokument_zakupu": null' in wpis[0] and '"kasowa": false' in wpis[0]
    assert '"dokument_zakupu": "MK"' in wpis[1] and '"kasowa": true' in wpis[1]


def test_jdg_naprawa_mk_odblokowuje_jpk_za_okres_zaplaty(conn, cfg, tmp_path):
    """Po naprawie JPK za grudzień bierze część z zapłaty 615,00 zł z DokumentZakupu MK: K_42 500,00 zł, K_43 115,00 zł.
    Listopad, okres wpływu, nie ma wiersza zakupu. Przed naprawą JPK za listopad odmawiał, a za grudzień nie miał MK."""
    faktura_id = _zakup_bez_mk_w_kpir(conn, tmp_path, cfg)
    conn.execute(
        "INSERT INTO vat_kasowy_zaplata_zakup (faktura_zakupu_id, data_zaplaty, kwota_brutto) "
        "VALUES (?, '2027-12-05', '615.00')",
        (faktura_id,),
    )
    conn.commit()
    with pytest.raises(NieprawidloweDaneError) as blad:
        jpk_dane.zbierz(conn, "2027-11", cfg=cfg)
    assert blad.value.kod == "jpk.zakup_bez_mk"
    assert "korekty-vat mk uzupelnij" in str(blad.value)

    uslugi_vat_kasowy.uzupelnij_mk_zakupu(cfg, conn, kontekst=kontekst_testowy(), faktura_zakupu_id=faktura_id)

    listopad = jpk_dane.zbierz(conn, "2027-11", cfg=cfg)
    grudzien = jpk_dane.zbierz(conn, "2027-12", cfg=cfg)
    assert listopad.zakup == ()
    assert [(w.dokument_zakupu, w.kwoty) for w in grudzien.zakup] == [
        ("MK", {"k_42": Decimal("500.00"), "k_43": Decimal("115.00")})
    ]


def test_naprawa_mk_odmawia_zakupu_bez_p16_w_xml(conn, cfg, tmp_path):
    """Zakup z XML bez P_16 = 1 (dostawca nie na metodzie kasowej) nie dostaje MK poleceniem. Program nie zgaduje."""
    _profil_miesieczny(conn)
    faktura_id = _zakup_od_dostawcy(conn, tmp_path, dostawca_kasowy=False)
    rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="pelne")
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_vat_kasowy.uzupelnij_mk_zakupu(cfg, conn, kontekst=kontekst_testowy(), faktura_zakupu_id=faktura_id)
    assert blad.value.kod == "rejestr_vat.mk_bez_p16"
    assert _krotki(conn, "SELECT kasowa, dokument_zakupu FROM rejestr_vat_zakup") == [(0, None)]


def test_naprawa_mk_odmawia_zakupu_w_walucie_obcej(conn, cfg, tmp_path):
    """Zakup w EUR od dostawcy na metodzie kasowej nie dostaje MK poleceniem: kurs zapłaty program nie zna."""
    _profil_miesieczny(conn)
    faktura_id = _zakup_od_dostawcy(conn, tmp_path, dostawca_kasowy=True)
    rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="pelne")
    conn.execute(
        "UPDATE rejestr_vat_zakup SET kasowa = 0, dokument_zakupu = NULL WHERE faktura_zakupu_id = ?", (faktura_id,)
    )
    conn.execute("UPDATE faktura_zakupu SET waluta = 'EUR' WHERE id = ?", (faktura_id,))
    conn.commit()
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_vat_kasowy.uzupelnij_mk_zakupu(cfg, conn, kontekst=kontekst_testowy(), faktura_zakupu_id=faktura_id)
    assert blad.value.kod == "rejestr_vat.mk_nienaprawialne"
    assert "walucie obcej" in str(blad.value)


def test_okres_zlozony_nie_odmawia_jpk_tylko_idzie_z_uwaga(conn, cfg, tmp_path):
    """JPK za okres wpływu już złożony: budowa korekty nie odmawia. Wiersz idzie jak dotąd, bez MK, a pozycja trafia
    do `uwagi_pozycji` z powodem i zdaniem, że korektę rozlicza człowiek. Naprawy poleceniem nie ma."""
    faktura_id = _zakup_bez_mk_w_kpir(conn, tmp_path, cfg)
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) VALUES "
        "('inny', 'JPK_V7M', '2027-11', '2027-12-20', 'przyjete', 'recznie')"
    )
    conn.commit()

    dane = jpk_dane.zbierz(conn, "2027-11", cfg=cfg)

    assert [w.dokument_zakupu for w in dane.zakup] == [None]
    assert any("korektę rozlicza człowiek" in uwaga for uwaga in dane.uwagi_pozycji)
    assert any("złożono już JPK" in uwaga for uwaga in dane.uwagi_pozycji)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_vat_kasowy.uzupelnij_mk_zakupu(cfg, conn, kontekst=kontekst_testowy(), faktura_zakupu_id=faktura_id)
    assert "złożono już JPK" in str(blad.value)
    assert _krotki(conn, "SELECT kasowa, dokument_zakupu FROM rejestr_vat_zakup") == [(0, None)]


def test_lista_zakupow_bez_mk_pokazuje_naprawialne_i_zablokowane(conn, cfg, tmp_path):
    """Odczyt bez argumentu: wiersz naprawialny dostaje polecenie, zakup za złożony okres dostaje powód. Zakup spoza
    P_16 = 1 nie trafia na listę. Pusta lista to jedno zdanie, a nie pusta odpowiedź."""
    assert uslugi_vat_kasowy.zdania_zakupow_bez_mk(conn) == (uslugi_vat_kasowy.ZDANIE_BRAK_ZAKUPOW_BEZ_MK,)

    naprawialny = _zakup_bez_mk_w_kpir(conn, tmp_path, cfg)
    zdania = uslugi_vat_kasowy.zdania_zakupow_bez_mk(conn)
    assert len(zdania) == 1
    assert f"korekty-vat mk uzupelnij --faktura-zakup {naprawialny}" in zdania[0]

    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) VALUES "
        "('inny', 'JPK_V7M', '2027-11', '2027-12-20', 'przyjete', 'recznie')"
    )
    conn.commit()
    zdania = uslugi_vat_kasowy.zdania_zakupow_bez_mk(conn)
    assert len(zdania) == 1
    assert "Poleceniem się nie naprawi" in zdania[0]
    assert "złożono już JPK" in zdania[0]


def test_zakup_z_ksef_bez_xml_odmawia_przy_prawie_do_odliczenia(conn):
    """Zakup z KSeF bez pliku XML: bez XML nie wiadomo, czy sprzedawca ma P_16, więc zasilanie odmawia
    `faktury.zakup_bez_xml` i nic nie zapisuje. Ręcznie: netto 1000,00 zł, VAT 230,00 zł, zakup z KSeF."""
    faktura_id = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2027-11-10")
    conn.execute("UPDATE faktura_zakupu SET sciezka_xml = '' WHERE id = ?", (faktura_id,))
    conn.commit()

    with pytest.raises(VatJpkError) as blad:
        rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="pelne")
    assert blad.value.kod == "faktury.zakup_bez_xml"
    assert _krotki(conn, "SELECT COUNT(*) FROM rejestr_vat_zakup") == [(0,)]


def test_zakup_z_ksef_bez_xml_przy_prawie_brak_przechodzi(conn):
    """Prawo `brak` nie wchodzi do JPK, więc brak XML go nie zatrzymuje: wiersz powstaje bez kwot i bez MK."""
    faktura_id = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2027-11-10")
    conn.execute("UPDATE faktura_zakupu SET sciezka_xml = '' WHERE id = ?", (faktura_id,))
    conn.commit()

    rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="brak")

    assert _krotki(conn, "SELECT prawo_do_odliczenia, dokument_zakupu FROM rejestr_vat_zakup") == [("brak", None)]


def test_zakup_spoza_ksef_bez_xml_idzie_bez_mk(conn):
    """Faktura spoza KSeF nie ma XML z zasady, więc nie odmawia, a P_16 nie zna. Program nie zgaduje MK:
    wiersz dostaje `dokument_zakupu` NULL (bez odpowiedzi MK od wołającego)."""
    faktura_id = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2027-11-10")
    conn.execute(
        "UPDATE faktura_zakupu SET zrodlo = 'poza_ksef', sciezka_xml = '' WHERE id = ?", (faktura_id,)
    )
    conn.commit()

    rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="pelne")

    assert _krotki(conn, "SELECT kasowa, dokument_zakupu FROM rejestr_vat_zakup") == [(0, None)]


def test_zakup_w_eur_od_dostawcy_kasowego_bez_prawa_wchodzi_bez_kasowej_i_mk(conn, tmp_path):
    """Zakup bez prawa do odliczenia nie wchodzi do JPK. P_16 = 1 w XML nie daje mu więc `kasowa` ani MK, a waluta
    obca nie odmawia (odmowa dotyczy odliczenia z zapłat). Ręcznie: 1000,00 zł netto i 230,00 zł VAT podane przez
    wołającego jako kwoty PLN, bo kursu VAT program dla EUR nie zna."""
    _profil_miesieczny(conn)
    faktura_id = _zakup_od_dostawcy(conn, tmp_path, dostawca_kasowy=True)
    conn.execute("UPDATE faktura_zakupu SET waluta = 'EUR' WHERE id = ?", (faktura_id,))
    conn.commit()

    rv.zasilanie_zakup(
        conn, faktura_id, prawo_do_odliczenia="brak", kwoty_pln=(Decimal("1000.00"), Decimal("230.00"))
    )

    assert _krotki(conn, "SELECT prawo_do_odliczenia, kasowa, dokument_zakupu FROM rejestr_vat_zakup") == [
        ("brak", 0, None)
    ]


def test_zakup_z_ksef_z_nieczytelnym_xml_odmawia_przy_prawie_do_odliczenia(conn, tmp_path):
    """Plik XML zakupu z KSeF, którego nie da się czytać jako FA(3): bez tego nie wiadomo, czy sprzedawca ma P_16,
    więc zasilanie odmawia `faktury.zakup_xml_nieczytelny` i nic nie zapisuje."""
    faktura_id = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2027-11-10")
    zly = tmp_path / "zly.xml"
    zly.write_bytes(b"to nie jest xml")
    conn.execute("UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?", (str(zly), faktura_id))
    conn.commit()

    with pytest.raises(VatJpkError) as blad:
        rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="pelne")
    assert blad.value.kod == "faktury.zakup_xml_nieczytelny"
    assert _krotki(conn, "SELECT COUNT(*) FROM rejestr_vat_zakup") == [(0,)]


def test_zakup_z_ksef_z_nieczytelnym_xml_przy_prawie_brak_przechodzi(conn, tmp_path):
    """Przy prawie `brak` XML nie jest czytany, więc nieczytelny plik nie zatrzymuje wpisu."""
    faktura_id = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2027-11-10")
    zly = tmp_path / "zly.xml"
    zly.write_bytes(b"to nie jest xml")
    conn.execute("UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?", (str(zly), faktura_id))
    conn.commit()

    rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="brak")

    assert _krotki(conn, "SELECT prawo_do_odliczenia, dokument_zakupu FROM rejestr_vat_zakup") == [("brak", None)]
