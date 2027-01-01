"""Limit kosztu z art. 23 ust. 1 pkt 47a przy fakturze leasingu samochodu i kurs z art. 22k ust. 12
przy jednorazowym odpisie. Sprawdzamy wiersz KPiR i odmowy, nie same funkcje."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import KpirError, NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import srodki_trwale as kpir_srodki_trwale
from eliczydlo.kursy import nbp
from eliczydlo.uslugi import kpir as uslugi_kpir
from tests.stare_fikstury import kontekst_testowy, oznacz_podmiot
from tests.test_rejestr_vat_model import plik_xml_zakupu

NIP_SPRZEDAWCY = "1112223344"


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


def _faktura_leasingu(conn: sqlite3.Connection, netto: str, vat: str = "0.00") -> int:
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru, data_trwalego_zapisu,
            netto, vat, brutto, waluta, sciezka_xml, zrodlo, status_walidacji_xsd
        ) VALUES (?, ?, ?, 'Leasing Testowy', '1122003017', '2026-08-05', '2026-08-05',
                  '2026-08-05', '2026-08-05', ?, ?, ?, 'PLN', 'leasing.xml', 'ksef', 'ok')
        """,
        ("LEASING-1", "LS/1/2026", NIP_SPRZEDAWCY, netto, vat, str(Decimal(netto) + Decimal(vat))),
    )
    # Zakup z KSeF dostaje realny plik XML: bez niego zasilanie odmawia odliczenia.
    faktura_id = db.wymagany_lastrowid(cur)
    conn.execute(
        "UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?",
        (plik_xml_zakupu(conn, f"zakup-{faktura_id}"), faktura_id),
    )
    conn.commit()
    return faktura_id


def _ksieguj_leasing(
    conn, cfg, faktura_id: int, leasing, *, odliczenie="brak", proporcja=None, podstawa_czesciowego=None
):
    return uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg,
        conn,
        faktura_id,
        kontekst=kontekst_testowy(),
        miesiac="2026-08",
        kolumna_kosztu="15",
        odliczenie=odliczenie,
        proporcja=proporcja,
        podstawa_czesciowego=podstawa_czesciowego,
        leasing_samochodu=leasing,
    )


def _kol15(conn: sqlite3.Connection, wpis_id: int) -> Decimal:
    wiersz = conn.execute("SELECT kol15_pozostale_wydatki FROM kpir_wpis WHERE id = ?", (wpis_id,)).fetchone()
    return Decimal(wiersz[0])


def test_leasing_zmniejsza_koszt_wpisu_kpir(conn: sqlite3.Connection, cfg: Konfiguracja):
    # Faktura 4 000 zł, samochód 200 000 zł, lit. b (150 000 zł), spłata wartości 3 000 zł:
    # poza kosztem 3 000 × 0,25 = 750 zł, w KPiR 3 250 zł.
    faktura_id = _faktura_leasingu(conn, "4000.00")
    leasing = kpir_srodki_trwale.LeasingSamochodu(Decimal("200000"), "b", Decimal("3000"))
    wynik = _ksieguj_leasing(conn, cfg, faktura_id, leasing)
    assert wynik.koszt_w_kpir == Decimal("3250.00")
    assert _kol15(conn, wynik.wpis_id) == Decimal("3250.00")


def test_leasing_z_vat_nieodliczonym_w_limicie_przy_odliczeniu_brak(conn: sqlite3.Connection, cfg: Konfiguracja):
    # Art. 23 ust. 5a PIT: kwoty z pkt 47a obejmują VAT, którego nie odlicza się. Faktura 4 000 zł netto i VAT 920 zł,
    # odliczenie brak: koszt 4 000 + 920 = 4 920 zł. Spłata z harmonogramu 3 000 zł netto ma VAT 690 zł, więc w limicie
    # jest 3 690 zł. Udział 150 000 / 200 000 = 0,75, poza kosztem 3 690 × 0,25 = 922,50 zł, w KPiR 4 920 − 922,50 = 3 997,50 zł.
    # Wpisanie samej spłaty netto 3 000 zł dałoby poza kosztem 750 zł i koszt 4 170 zł.
    faktura_id = _faktura_leasingu(conn, "4000.00", "920.00")
    leasing = kpir_srodki_trwale.LeasingSamochodu(Decimal("200000"), "b", Decimal("3690"))
    wynik = _ksieguj_leasing(conn, cfg, faktura_id, leasing)
    assert wynik.koszt_w_kpir == Decimal("3997.50")
    assert _kol15(conn, wynik.wpis_id) == Decimal("3997.50")


def test_leasing_z_vat_nieodliczonym_w_limicie_przy_odliczeniu_czesciowym(conn: sqlite3.Connection, cfg: Konfiguracja):
    # Ta sama faktura, odliczenie 50 %: VAT nieodliczony 920 × 0,5 = 460 zł, koszt 4 000 + 460 = 4 460 zł.
    # Spłata 3 000 zł netto ma VAT 690 zł, z tego nieodliczone połowa, 345 zł: w limicie 3 000 + 345 = 3 345 zł.
    # Poza kosztem 3 345 × 0,25 = 836,25 zł, w KPiR 4 460 − 836,25 = 3 623,75 zł.
    faktura_id = _faktura_leasingu(conn, "4000.00", "920.00")
    leasing = kpir_srodki_trwale.LeasingSamochodu(Decimal("200000"), "b", Decimal("3345"))
    wynik = _ksieguj_leasing(
        conn, cfg, faktura_id, leasing,
        odliczenie="czesciowe", proporcja=Decimal("0.5"), podstawa_czesciowego="art90",
    )
    assert wynik.koszt_w_kpir == Decimal("3623.75")
    assert _kol15(conn, wynik.wpis_id) == Decimal("3623.75")


def test_bez_leasingu_koszt_faktury_pelny(conn: sqlite3.Connection, cfg: Konfiguracja):
    faktura_id = _faktura_leasingu(conn, "4000.00")
    wynik = _ksieguj_leasing(conn, cfg, faktura_id, None)
    assert _kol15(conn, wynik.wpis_id) == Decimal("4000.00")


def test_czesc_objeta_limitem_wieksza_niz_faktura_odmowa(conn: sqlite3.Connection, cfg: Konfiguracja):
    faktura_id = _faktura_leasingu(conn, "4000.00")
    leasing = kpir_srodki_trwale.LeasingSamochodu(Decimal("200000"), "b", Decimal("4001"))
    with pytest.raises(ValueError):
        _ksieguj_leasing(conn, cfg, faktura_id, leasing)


def test_leasing_samochodu_z_pol_wszystkie_albo_zadne():
    assert uslugi_kpir.leasing_samochodu_z_pol(None, None, None) is None
    gotowe = uslugi_kpir.leasing_samochodu_z_pol(Decimal("200000"), "c", Decimal("3000"))
    assert gotowe == kpir_srodki_trwale.LeasingSamochodu(Decimal("200000"), "c", Decimal("3000"))
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_kpir.leasing_samochodu_z_pol(Decimal("200000"), None, Decimal("3000"))
    assert blad.value.kod == "kpir.leasing_dane_niepelne"


def _ksieguj_samochod(conn, cfg, faktura_id: int, samochod):
    return uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg,
        conn,
        faktura_id,
        kontekst=kontekst_testowy(),
        miesiac="2026-08",
        kolumna_kosztu="15",
        odliczenie="brak",
        samochod=samochod,
    )


def test_skladka_ubezpieczenia_ponad_150_tys_obcieta_w_kpir(conn: sqlite3.Connection, cfg: Konfiguracja):
    # Art. 23 ust. 1 pkt 47: składka 3 000 zł, wartość samochodu przyjęta dla ubezpieczenia 200 000 zł.
    # Udział limitu 150 000 / 200 000 = 0,75, koszt 3 000 × 0,75 = 2 250 zł (a nie 3 000 zł).
    faktura_id = _faktura_leasingu(conn, "3000.00")
    samochod = kpir_srodki_trwale.SamochodZakupu("ubezpieczenie", Decimal("200000"))
    wynik = _ksieguj_samochod(conn, cfg, faktura_id, samochod)
    assert wynik.koszt_w_kpir == Decimal("2250.00")
    assert _kol15(conn, wynik.wpis_id) == Decimal("2250.00")


def test_skladka_ubezpieczenia_do_limitu_bez_obciecia(conn: sqlite3.Connection, cfg: Konfiguracja):
    # Wartość 100 000 zł jest poniżej 150 000 zł: udział 1, cała składka 3 000 zł idzie do kosztu.
    faktura_id = _faktura_leasingu(conn, "3000.00")
    samochod = kpir_srodki_trwale.SamochodZakupu("ubezpieczenie", Decimal("100000"))
    wynik = _ksieguj_samochod(conn, cfg, faktura_id, samochod)
    assert _kol15(conn, wynik.wpis_id) == Decimal("3000.00")


def test_uzywanie_mieszane_pkt_46a_wylacza_25_proc(conn: sqlite3.Connection, cfg: Konfiguracja):
    # Art. 23 ust. 1 pkt 46a: koszt używania w użytku mieszanym, 25 % nie jest kosztem. 1 000 zł × 0,75 = 750 zł.
    faktura_id = _faktura_leasingu(conn, "1000.00")
    samochod = kpir_srodki_trwale.SamochodZakupu("uzywanie_mieszane")
    wynik = _ksieguj_samochod(conn, cfg, faktura_id, samochod)
    assert _kol15(conn, wynik.wpis_id) == Decimal("750.00")


def test_poza_majatkiem_pkt_46_koszt_w_20_proc(conn: sqlite3.Connection, cfg: Konfiguracja):
    # Art. 23 ust. 1 pkt 46: samochód spoza majątku firmy, koszty i składki w 20 %. 1 000 zł × 0,20 = 200 zł.
    faktura_id = _faktura_leasingu(conn, "1000.00")
    samochod = kpir_srodki_trwale.SamochodZakupu("poza_majatkiem")
    wynik = _ksieguj_samochod(conn, cfg, faktura_id, samochod)
    assert _kol15(conn, wynik.wpis_id) == Decimal("200.00")


def test_samochod_razem_z_leasingiem_to_odmowa(conn: sqlite3.Connection, cfg: Konfiguracja):
    faktura_id = _faktura_leasingu(conn, "4000.00")
    leasing = kpir_srodki_trwale.LeasingSamochodu(Decimal("200000"), "b", Decimal("3000"))
    samochod = kpir_srodki_trwale.SamochodZakupu("poza_majatkiem")
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn, faktura_id, kontekst=kontekst_testowy(), miesiac="2026-08", kolumna_kosztu="15",
            odliczenie="brak", leasing_samochodu=leasing, samochod=samochod,
        )
    assert blad.value.kod == "kpir.samochod_z_leasingiem"
    # Remanent początkowy z fixture też jest wpisem KPiR, więc liczy się tylko wpis zakupu.
    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu'").fetchone()[0] == 0


def test_samochod_z_pol_wymaga_wartosci_przy_skladce(conn):
    with pytest.raises(NieprawidloweDaneError) as brak:
        uslugi_kpir.samochod_zakupu_z_pol("ubezpieczenie", None)
    assert brak.value.kod == "kpir.samochod_wartosc_brak"
    with pytest.raises(NieprawidloweDaneError) as zbedna:
        uslugi_kpir.samochod_zakupu_z_pol("poza_majatkiem", Decimal("200000"))
    assert zbedna.value.kod == "kpir.samochod_wartosc_zbedna"
    with pytest.raises(NieprawidloweDaneError) as zly:
        uslugi_kpir.samochod_zakupu_z_pol("leasing", None)
    assert zly.value.kod == "kpir.samochod_rodzaj_zly"
    assert uslugi_kpir.samochod_zakupu_z_pol(None, None) is None


def test_kurs_jednorazowego_z_pierwszego_dnia_roboczego_pazdziernika(monkeypatch):
    # Art. 22k ust. 12: kurs z pierwszego dnia roboczego października roku poprzedzającego rok
    # odpisu. 1 października 2025 to środa, nie święto, więc dzień to 1.10.2025.
    pytane: list[date] = []

    def falszywy_kurs(waluta: str, dzien: date, client=None) -> nbp.WynikKursu:
        pytane.append(dzien)
        return nbp.WynikKursu(waluta=waluta, na_dzien=dzien, kurs=Decimal("4.3770"), tabela="x", data_publikacji=dzien)

    monkeypatch.setattr(nbp, "kurs_dnia", falszywy_kurs)
    assert uslugi_kpir._kurs_euro_jednorazowego(2026) == Decimal("4.3770")
    assert pytane == [date(2025, 10, 1)]


@pytest.mark.parametrize(
    ("rok", "oczekiwany_dzien"),
    [
        # 1.10.2023 to niedziela: pierwszy dzień roboczy to poniedziałek 2.10.2023.
        (2024, date(2023, 10, 2)),
        # 1.10.2028 to niedziela: pierwszy dzień roboczy to poniedziałek 2.10.2028.
        (2029, date(2028, 10, 2)),
    ],
)
def test_kurs_jednorazowego_gdy_1_pazdziernika_wypada_w_weekend(monkeypatch, rok, oczekiwany_dzien):
    # Art. 22k ust. 12: kurs z pierwszego dnia roboczego października. Gdy 1 października jest w weekend,
    # kurs bierze się z najbliższego dnia roboczego po nim, a nie z 1 października.
    pytane: list[date] = []

    def falszywy_kurs(waluta: str, dzien: date, client=None) -> nbp.WynikKursu:
        pytane.append(dzien)
        return nbp.WynikKursu(waluta=waluta, na_dzien=dzien, kurs=Decimal("4.3770"), tabela="x", data_publikacji=dzien)

    monkeypatch.setattr(nbp, "kurs_dnia", falszywy_kurs)
    assert uslugi_kpir._kurs_euro_jednorazowego(rok) == Decimal("4.3770")
    assert pytane == [oczekiwany_dzien]


def test_kurs_jednorazowego_bez_kursu_odmowa(monkeypatch):
    def brak_kursu(waluta: str, dzien: date, client=None) -> nbp.WynikKursu:
        return nbp.WynikKursu(waluta=waluta, na_dzien=dzien, blad="brak sieci")

    monkeypatch.setattr(nbp, "kurs_dnia", brak_kursu)
    with pytest.raises(KpirError) as blad:
        uslugi_kpir._kurs_euro_jednorazowego(2026)
    assert blad.value.kod == "kpir.limit_euro_brak_kursu"


def test_przyjecie_jednorazowe_pobiera_kurs_z_nbp(monkeypatch, conn: sqlite3.Connection, cfg: Konfiguracja):
    def kurs_z_dnia(waluta: str, dzien: date, client=None) -> nbp.WynikKursu:
        return nbp.WynikKursu(waluta=waluta, na_dzien=dzien, kurs=Decimal("4.3770"), tabela="x", data_publikacji=dzien)

    monkeypatch.setattr(nbp, "kurs_dnia", kurs_z_dnia)
    wynik = uslugi_kpir.przyjmij_srodek_trwaly_i_eksportuj(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        nazwa="Maszyna",
        kst="491",
        data_przyjecia=date(2026, 7, 15),
        wartosc_poczatkowa=Decimal("9000"),
        metoda="jednorazowa",
        uprawnienie_jednorazowe=True,
    )
    assert wynik.srodek_trwaly_id > 0


def test_jednorazowy_bez_uprawnienia_odmawia_bez_pytania_nbp(monkeypatch, conn: sqlite3.Connection, cfg: Konfiguracja):
    # Art. 22k ust. 7: bez potwierdzenia uprawnienia odmowa pada przed kursem. NBP jest zepsuty (brak sieci),
    # więc gdyby był pytany, odmowa wyszłaby jako brak kursu, a nie jako brak uprawnienia. Kwota 120 000 zł
    # jest poniżej limitu 50 000 euro (219 000 zł przy kursie 4,3770), więc o odmowie decyduje sam brak uprawnienia.
    pytane: list[date] = []

    def brak_sieci(waluta: str, dzien: date, client=None) -> nbp.WynikKursu:
        pytane.append(dzien)
        return nbp.WynikKursu(waluta=waluta, na_dzien=dzien, blad="brak sieci")

    monkeypatch.setattr(nbp, "kurs_dnia", brak_sieci)
    with pytest.raises(KpirError) as blad:
        uslugi_kpir.przyjmij_srodek_trwaly_i_eksportuj(
            cfg,
            conn,
            kontekst=kontekst_testowy(),
            nazwa="Maszyna",
            kst="491",
            data_przyjecia=date(2026, 7, 15),
            wartosc_poczatkowa=Decimal("120000"),
            metoda="jednorazowa",
            uprawnienie_jednorazowe=False,
        )
    assert blad.value.kod == "kpir.jednorazowy_bez_uprawnienia"
    assert pytane == []
    assert conn.execute("SELECT count(*) FROM srodek_trwaly").fetchone()[0] == 0


def test_cli_zaksieguj_zakup_z_limitem_leasingu(tmp_path, capsys):
    # Ta sama droga, którą uruchamia właściciel: `kpir zaksieguj zakup` z polami leasingu.
    from eliczydlo.__main__ import main

    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        '[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\n'
        'nip = "1122003017"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n[dzialalnosc]\n'
        "data_rozpoczecia = 2026-07-14\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\nbiezace = "biezace"\n',
        encoding="utf-8",
    )
    konfiguracja = str(tmp_path / "config.toml")
    assert main(
        ["--config", konfiguracja, "kpir", "remanent", "--rok", "2026", "--data", "2026-07-14",
         "--wartosc", "0", "--spis-pusty"]
    ) == 0
    polaczenie = db.polacz(tmp_path / "dane" / "k.db")
    faktura_id = _faktura_leasingu(polaczenie, "4000.00")
    polaczenie.close()
    capsys.readouterr()

    kod = main(
        ["--config", konfiguracja, "kpir", "zaksieguj", "zakup", "--faktura-id", str(faktura_id),
         "--miesiac", "2026-08", "--kolumna", "15", "--odliczenie", "brak",
         "--leasing-wartosc-samochodu", "200000", "--leasing-kategoria", "b",
         "--leasing-czesc-objeta-limitem", "3000"]
    )
    wyjscie = capsys.readouterr().out
    assert kod == 0, wyjscie
    assert "Koszt w KPiR: 3250.00 zł." in wyjscie
    # Wpis 1 to remanent początkowy; wpis faktury ma zrodlo_typ = 'faktura_zakupu'.
    polaczenie = db.polacz(tmp_path / "dane" / "k.db")
    koszt = polaczenie.execute(
        "SELECT kol15_pozostale_wydatki FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu'"
    ).fetchone()[0]
    polaczenie.close()
    assert Decimal(koszt) == Decimal("3250.00")


def test_cli_zakup_bez_kolumny_albo_odliczenia_odmawia_bez_wpisu(tmp_path, capsys):
    """C250#10: bez `--kolumna` albo `--odliczenie` CLI nie wybiera wartości za człowieka (dawniej: kolumna 15
    i prawo z przepisu). Faktura netto 1000,00 zł, VAT 230,00 zł: bez wyboru nic nie trafia do KPiR."""
    from eliczydlo.__main__ import main

    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        '[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\n'
        'nip = "1122003017"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n[dzialalnosc]\n'
        "data_rozpoczecia = 2026-07-14\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\nbiezace = "biezace"\n',
        encoding="utf-8",
    )
    konfiguracja = str(tmp_path / "config.toml")
    assert main(
        ["--config", konfiguracja, "kpir", "remanent", "--rok", "2026", "--data", "2026-07-14",
         "--wartosc", "0", "--spis-pusty"]
    ) == 0
    polaczenie = db.polacz(tmp_path / "dane" / "k.db")
    faktura_id = _faktura_leasingu(polaczenie, "1000.00")
    polaczenie.close()
    capsys.readouterr()

    bez_odliczenia = main(
        ["--config", konfiguracja, "kpir", "zaksieguj", "zakup", "--faktura-id", str(faktura_id),
         "--miesiac", "2026-08", "--kolumna", "15"]
    )
    wyjscie_odliczenia = capsys.readouterr().out
    bez_kolumny = main(
        ["--config", konfiguracja, "kpir", "zaksieguj", "zakup", "--faktura-id", str(faktura_id),
         "--miesiac", "2026-08", "--odliczenie", "pelne"]
    )
    wyjscie_kolumny = capsys.readouterr().out

    assert bez_odliczenia == 1 and "--odliczenie" in wyjscie_odliczenia
    assert bez_kolumny == 1 and "--kolumna" in wyjscie_kolumny
    polaczenie = db.polacz(tmp_path / "dane" / "k.db")
    wpisy = polaczenie.execute(
        "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu'"
    ).fetchone()[0]
    polaczenie.close()
    assert wpisy == 0
