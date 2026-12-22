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
from tests.conftest import kontekst_testowy, oznacz_podmiot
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


def _faktura_leasingu(conn: sqlite3.Connection, netto: str) -> int:
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru, data_trwalego_zapisu,
            netto, vat, brutto, waluta, sciezka_xml, zrodlo, status_walidacji_xsd
        ) VALUES (?, ?, ?, 'Leasing Testowy', '1122003017', '2026-08-05', '2026-08-05',
                  '2026-08-05', '2026-08-05', ?, '0.00', ?, 'PLN', 'leasing.xml', 'ksef', 'ok')
        """,
        ("LEASING-1", "LS/1/2026", NIP_SPRZEDAWCY, netto, netto),
    )
    # Zakup z KSeF dostaje realny plik XML: bez niego zasilanie odmawia odliczenia.
    faktura_id = db.wymagany_lastrowid(cur)
    conn.execute(
        "UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?",
        (plik_xml_zakupu(conn, f"zakup-{faktura_id}"), faktura_id),
    )
    conn.commit()
    return faktura_id


def _ksieguj_leasing(conn, cfg, faktura_id: int, leasing):
    return uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg,
        conn,
        faktura_id,
        kontekst=kontekst_testowy(),
        miesiac="2026-08",
        kolumna_kosztu="15",
        odliczenie="brak",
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
