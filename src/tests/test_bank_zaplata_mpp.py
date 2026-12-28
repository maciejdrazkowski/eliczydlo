"""Zapłata za fakturę zakupu w MPP albo poza nią (art. 108a ust. 1a i 7 ustawy o VAT, art. 22p
ust. 1 pkt 3 ustawy o PIT, art. 15d ust. 1 pkt 3 ustawy o CIT).

Wartości oczekiwane liczone ręcznie:
- faktura 24 600,00 zł brutto, VAT 4 600,00 zł (netto 20 000,00 zł, 23 %), próg 15 000 zł:
  obowiązek MPP, bo P_18A = 1 i kwota należności powyżej progu;
- dodatkowe zobowiązanie z art. 108a ust. 7 dla płatności od 1.11.2019 (DU/2019/1751): 30 % × 4 600,00 zł = 1 380,00 zł;
- faktura 12 000,00 zł brutto (poniżej progu): brak obowiązku MPP, więc brak pozycji;
- koszt z art. 22p ust. 1 pkt 3 PIT i art. 15d ust. 1 pkt 3 CIT dotyczy tylko faktury wystawionej
  przed 1.01.2027 (DU/2026/1371 art. 3 ust. 2); wyłącza część kosztu zaksięgowanego z faktury
  (KPiR, kolumny 12-15) w stosunku zapłaty z pominięciem MPP do brutto, najwyżej 100 %.
  Bez wpisu w KPiR program nie podaje kwoty.
P_18A czyta się z dokumentu XML, więc każdy test zapisuje minimalny dokument FA(3) w katalogu tymczasowym.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bank import dopasowanie as dop
from eliczydlo.bank.przelew_mpp import kwoty_pln_zakupu
from eliczydlo.bledy import BankError, KsiegiError
from eliczydlo.faktury.odtworz import _NS, ZakupXmlError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.podatki import rejestr_regul
from eliczydlo.rejestr_vat import model as rv_model
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import skrzynka
from tests.conftest import kontekst_testowy, oznacz_podmiot
from tests.test_bank_dopasowanie import _dodaj_fakture_sprzedazy, _dodaj_pozycje, _rachunek_wlasny

_NIP = "1112223344"
_NAMESPACE = "http://crd.gov.pl/wzor/2025/06/25/13775/"


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    _rachunek_wlasny(polaczenie, "PL0", "PLN")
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


def _xml(tmp_path: Path, nazwa: str, p18a: str | None, p6: str | None = None) -> str:
    """Dokument FA(3) z polem P_18A. `p18a=None` to ścieżka do nieistniejącego pliku, czyli brak wiedzy o P_18A."""
    if p18a is None:
        return str(tmp_path / nazwa)
    pole_p6 = "" if p6 is None else f"<P_6>{p6}</P_6>"
    sciezka = tmp_path / nazwa
    sciezka.write_text(
        f'<?xml version="1.0" encoding="UTF-8"?>\n<Faktura xmlns="{_NAMESPACE}">'
        f"<Fa>{pole_p6}<Adnotacje><P_18A>{p18a}</P_18A></Adnotacje></Fa></Faktura>",
        encoding="utf-8",
    )
    return str(sciezka)


def _zakup(
    conn: sqlite3.Connection,
    tmp_path: Path,
    *,
    numer: str,
    brutto: str = "24600.00",
    vat: str = "4600.00",
    p18a: str | None = "1",
    data: str = "2027-01-04",
    sciezka_xml: str | None = None,
) -> int:
    netto = str(Decimal(brutto) - Decimal(vat))
    sciezka = sciezka_xml or _xml(tmp_path, f"{numer}.xml", p18a)
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, status_walidacji_xsd
        ) VALUES (?, ?, ?, 'Dostawca Sp. z o.o.', '1122003017', ?, ?, ?, ?, ?, ?, ?, 'PLN', ?, 'ok')
        """,
        (f"KSEF-{numer}", numer, _NIP, data, data, data, data, netto, vat, brutto, sciezka),
    )
    conn.commit()
    return db.wymagany_lastrowid(cur)


def _platnosc(conn: sqlite3.Connection, *, data: str, kwota: str = "-24600.00", opis: str = "PRZELEW ZA FV") -> int:
    return _dodaj_pozycje(conn, data_waluty=data, kwota=Decimal(kwota), opis=opis)


def _rozstrzygnij(conn, pozycja_id: int, faktura_id: int, zaplata_mpp: bool | None) -> None:
    dop.zatwierdz_dopasowanie(
        conn, pozycja_id, faktura_id=faktura_id, typ="zakup", zaplata_mpp=zaplata_mpp
    )


def _ksieguj(
    conn: sqlite3.Connection, cfg: Konfiguracja, faktura_id: int, *, odliczenie: str, srodek_trwaly: bool = False
) -> None:
    """Księguje zakup w KPiR za grudzień 2026 (ta sama ścieżka co `kpir zaksieguj`)."""
    uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg,
        conn,
        faktura_id,
        kontekst=kontekst_testowy(),
        miesiac="2026-12",
        kolumna_kosztu="13",
        odliczenie=odliczenie,
        srodek_trwaly=srodek_trwaly,
    )


def _znacznik(conn, pozycja_id: int) -> int | None:
    return conn.execute("SELECT zaplata_mpp FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)).fetchone()[0]


def _kwota_w_tekscie(tekst: str, kwota: str) -> bool:
    """Czy kwota stoi w tekście jako cała liczba. Podciąg nie wystarcza: "4600,00" jest też w "24600,00"
    (brutto faktury), więc bez granic liczby asercja „kwoty nie ma” padałaby na poprawnym zdaniu."""
    return re.search(rf"(?<!\d){re.escape(kwota)}(?!\d)", tekst) is not None


def test_data_zlecenia_zapisuje_sie_przy_zatwierdzeniu(conn, tmp_path):
    """Zapłata 5.01.2027 za zakup, zlecenie przelewu 4.01.2027 (potwierdzenie banku). Art. 22p ust. 1 pkt 2 i ust. 4 pkt 1 PIT:
    rachunek i status VAT dostawcy ocenia się na dzień zlecenia, więc data zapisuje się w pozycji wyciągu."""
    faktura = _zakup(conn, tmp_path, numer="FZ-ZL1")
    pozycja = _platnosc(conn, data="2027-01-05")

    dop.zatwierdz_dopasowanie(
        conn, pozycja, faktura_id=faktura, typ="zakup", zaplata_mpp=False, data_zlecenia=date(2027, 1, 4)
    )

    assert conn.execute("SELECT data_zlecenia FROM wyciag_pozycja WHERE id = ?", (pozycja,)).fetchone()[0] == "2027-01-04"


def test_data_zlecenia_pozniejsza_niz_waluta_odmawia_bez_zapisu(conn, tmp_path):
    """Zlecenie 6.01.2027 po dacie waluty 5.01.2027 jest sprzeczne (przelew nie może zostać zlecony po zaksięgowaniu).
    Odmowa wycofuje też przypisanie, więc pozycja zostaje nierozstrzygnięta."""
    faktura = _zakup(conn, tmp_path, numer="FZ-ZL2")
    pozycja = _platnosc(conn, data="2027-01-05")

    with pytest.raises(BankError) as blad:
        dop.zatwierdz_dopasowanie(
            conn, pozycja, faktura_id=faktura, typ="zakup", zaplata_mpp=False, data_zlecenia=date(2027, 1, 6)
        )

    assert blad.value.kod == "bank.data_zlecenia_po_walucie"
    assert conn.execute("SELECT faktura_zakupu_id FROM wyciag_pozycja WHERE id = ?", (pozycja,)).fetchone()[0] is None


def test_zwykly_przelew_zal15_powyzej_progu_daje_sankcje_1380_i_koszt_nie_wraca_w_2027(conn, tmp_path):
    """Przypadek 1 z zlecenia: faktura z 4.01.2027, zapłata zwykłym przelewem 5.01.2027. Sankcja
    z art. 108a ust. 7 to 30 % z 4 600,00 zł. Koszt nie jest wyłączony: od 1.01.2027 art. 22p ust. 1
    PIT i art. 15d ust. 1 CIT wyłączają koszt tylko przy płatności bez rachunku płatniczego."""
    faktura = _zakup(conn, tmp_path, numer="FZ-1")
    pozycja = _platnosc(conn, data="2027-01-05")
    _rozstrzygnij(conn, pozycja, faktura, zaplata_mpp=False)

    pozycje = skrzynka._pozycje_zaplat_poza_mpp(conn)

    assert [p.identyfikator for p in pozycje] == [f"zaplata-poza-mpp-sankcja:{pozycja}"]
    assert "1380,00" in pozycje[0].tytul
    assert "1380,00" in pozycje[0].zdanie
    # Program zna tylko VAT całej faktury, więc kwota to górna granica, a nie pewna sankcja.
    assert "ryzyko sankcji do 1380,00 zł" in pozycje[0].tytul
    assert "co najwyżej 1380,00 zł" in pozycje[0].zdanie


def test_zwykly_przelew_faktura_sprzed_2027_dodaje_koszt_w_miesiacu_zaplaty(conn, cfg, tmp_path):
    """Faktura z 20.12.2026 opłacona 5.01.2027 zwykłym przelewem, księgowana z odliczeniem pełnym:
    KPiR ma netto 20 000,00 zł (VAT odliczony nie jest kosztem). Zapłata 24 600,00 zł poza MPP wyłącza
    całe 20 000,00 zł kosztu i korekta idzie w miesiącu zapłaty, czyli 01.2027. Stara formuła podawała kwotę podatku
    (4 600,00 zł) i była błędna."""
    faktura = _zakup(conn, tmp_path, numer="FZ-2", data="2026-12-20")
    _ksieguj(conn, cfg, faktura, odliczenie="pelne")
    pozycja = _platnosc(conn, data="2027-01-05")
    _rozstrzygnij(conn, pozycja, faktura, zaplata_mpp=False)

    koszt = [p for p in skrzynka._pozycje_zaplat_poza_mpp(conn) if "koszt" in p.identyfikator]

    assert [p.identyfikator for p in koszt] == [f"zaplata-poza-mpp-koszt:{pozycja}"]
    assert "20000,00" in koszt[0].tytul
    assert "20000,00" in koszt[0].zdanie
    assert not _kwota_w_tekscie(koszt[0].zdanie, "4600,00")
    assert "01.2027" in koszt[0].zdanie
    assert "Koszt nie obejmuje korekt zakupu" in koszt[0].zdanie


def test_platnosc_w_grudniu_2026_ma_sankcje_i_koszt(conn, tmp_path):
    """Sankcja z art. 108a ust. 7 obowiązuje od 1.11.2019, więc płatność 30.12.2026 ją rodzi. Koszt z faktury
    sprzed 2027 wypada w grudniu 2026. Podstawa: VAT 4 600,00 zł, 30 % = 1 380,00 zł."""
    faktura = _zakup(conn, tmp_path, numer="FZ-3", data="2026-12-20")
    pozycja = _platnosc(conn, data="2026-12-30")
    _rozstrzygnij(conn, pozycja, faktura, zaplata_mpp=False)

    pozycje = skrzynka._pozycje_zaplat_poza_mpp(conn)

    assert [p.identyfikator for p in pozycje] == [
        f"zaplata-poza-mpp-sankcja:{pozycja}",
        f"zaplata-poza-mpp-koszt:{pozycja}",
    ]
    assert "1380,00" in pozycje[0].tytul
    assert "12.2026" in pozycje[1].zdanie


def test_okno_sankcji_zaczyna_sie_od_wejscia_w_zycie_ust_7():
    """Ust. 7 dodała ustawa z 9.08.2019 (DU/2019/1751), w życie 1.11.2019. Płatność 31.10.2019 sankcji jeszcze
    nie rodzi, 1.11.2019 już tak, a stawka pozostaje 30 % do dziś."""
    assert not rejestr_regul.obowiazuje_klucz(rejestr_regul.VAT_ZAPLATA_POZA_MPP_STAWKA, date(2019, 10, 31))
    assert rejestr_regul.obowiazuje_klucz(rejestr_regul.VAT_ZAPLATA_POZA_MPP_STAWKA, date(2019, 11, 1))
    assert rejestr_regul.wartosc(rejestr_regul.VAT_ZAPLATA_POZA_MPP_STAWKA, date(2026, 12, 30)) == Decimal("0.30")


def test_koszt_czesciowej_zaplaty_liczy_czesc_kosztu_zaksiegowanego(conn, cfg, tmp_path):
    """Czynny z pełnym odliczeniem: KPiR ma netto 20 000,00 zł, brutto 24 600,00 zł. Zapłata
    12 300,00 zł poza MPP to połowa brutto, więc wyłącza połowę kosztu: 10 000,00 zł.
    Stara formuła min(VAT, zapłata) dałaby 4 600,00 zł i ta asercja ją odrzuca."""
    faktura = _zakup(conn, tmp_path, numer="FZ-6", data="2026-12-20")
    _ksieguj(conn, cfg, faktura, odliczenie="pelne")
    pozycja = _platnosc(conn, data="2027-01-05", kwota="-12300.00")
    _rozstrzygnij(conn, pozycja, faktura, zaplata_mpp=False)

    koszt = [p for p in skrzynka._pozycje_zaplat_poza_mpp(conn) if "koszt" in p.identyfikator]

    assert [p.identyfikator for p in koszt] == [f"zaplata-poza-mpp-koszt:{pozycja}"]
    assert "10000,00" in koszt[0].tytul
    assert "10000,00" in koszt[0].zdanie
    assert not _kwota_w_tekscie(koszt[0].tytul, "4600,00")
    assert not _kwota_w_tekscie(koszt[0].zdanie, "4600,00")


def test_nieczynny_bez_odliczenia_koszt_to_caly_brutto(conn, cfg, tmp_path):
    """Nieczynny: KPiR ma cały brutto 24 600,00 zł (VAT nieodliczony idzie do kosztu). Zapłata
    24 600,00 zł poza MPP wyłącza całość: 24 600,00 zł."""
    faktura = _zakup(conn, tmp_path, numer="FZ-7", data="2026-12-20")
    _ksieguj(conn, cfg, faktura, odliczenie="brak")
    pozycja = _platnosc(conn, data="2027-01-05")
    _rozstrzygnij(conn, pozycja, faktura, zaplata_mpp=False)

    koszt = [p for p in skrzynka._pozycje_zaplat_poza_mpp(conn) if "koszt" in p.identyfikator]

    assert [p.identyfikator for p in koszt] == [f"zaplata-poza-mpp-koszt:{pozycja}"]
    assert "24600,00" in koszt[0].tytul
    assert "24600,00" in koszt[0].zdanie


def test_srodek_trwaly_powyzej_progu_zmniejsza_odpisy_i_obejmuje_nastepne(conn, cfg, tmp_path):
    """Środek trwały powyżej progu: KPiR ma w kolumnach 12-15 zero, bo koszt idzie przez odpisy. Płatność
    24 600,00 zł poza MPP za fakturę 24 600,00 zł brutto to udział 100 %. Odpisy już zaliczone zmniejsza się
    o ten udział w miesiącu płatności, a z każdego następnego odpisu tej części nie zalicza się do kosztów
    (art. 22p ust. 1 pkt 3 i ust. 3 pkt 1 PIT). Program księguje odpisy w pełnej kwocie, tej części sam nie wyłącza
    i nie podaje ich kwot."""
    faktura = _zakup(conn, tmp_path, numer="FZ-SR", data="2026-12-20")
    _ksieguj(conn, cfg, faktura, odliczenie="pelne", srodek_trwaly=True)
    pozycja = _platnosc(conn, data="2027-01-05")
    _rozstrzygnij(conn, pozycja, faktura, zaplata_mpp=False)

    koszt = [p for p in skrzynka._pozycje_zaplat_poza_mpp(conn) if "koszt" in p.identyfikator]

    assert [p.identyfikator for p in koszt] == [f"zaplata-poza-mpp-koszt:{pozycja}"]
    assert "odpis" in koszt[0].tytul
    assert "100,00 %" in koszt[0].zdanie
    assert "nie podaje ich kwot" in koszt[0].zdanie
    assert "Program księguje odpisy w pełnej kwocie" in koszt[0].zdanie
    assert "nie liczy odpisów" not in koszt[0].zdanie
    assert "Z każdego następnego odpisu tej części nie zaliczaj do kosztów" in koszt[0].zdanie
    assert "Korekta idzie" not in koszt[0].zdanie
    assert "art. 22p ust. 3 pkt 1" in koszt[0].zdanie
    assert "pozycji z załącznika nr 15" in koszt[0].zdanie
    assert "w miesiącu 01.2027" in koszt[0].zdanie
    assert "01.2027" in koszt[0].naprawa


def test_srodek_trwaly_czesciowa_zaplata_podaje_udzial_zamiast_calosci(conn, cfg, tmp_path):
    """Środek powyżej progu, zapłata 12 300,00 zł poza MPP za fakturę 24 600,00 zł brutto: udział 50 %, więc
    połowa każdego odpisu nie jest kosztem. Stara pozycja nie podawała udziału wcale."""
    faktura = _zakup(conn, tmp_path, numer="FZ-SR2", data="2026-12-20")
    _ksieguj(conn, cfg, faktura, odliczenie="pelne", srodek_trwaly=True)
    pozycja = _platnosc(conn, data="2027-01-05", kwota="-12300.00")
    _rozstrzygnij(conn, pozycja, faktura, zaplata_mpp=False)

    koszt = [p for p in skrzynka._pozycje_zaplat_poza_mpp(conn) if "koszt" in p.identyfikator]

    assert [p.identyfikator for p in koszt] == [f"zaplata-poza-mpp-koszt:{pozycja}"]
    assert "50,00 %" in koszt[0].zdanie
    assert "100,00 %" not in koszt[0].zdanie
    assert "Z każdego następnego odpisu tej części nie zaliczaj do kosztów" in koszt[0].zdanie
    assert "Udział dotyczy tylko tej części odpisu, która przypada na wartość z tej faktury" in koszt[0].zdanie
    assert "przypadającej na wartość z tej faktury" in koszt[0].naprawa


def test_zakup_nie_srodek_z_zerowym_kosztem_nie_mowi_o_odpisach(conn, cfg, tmp_path):
    """Zakup oznaczony jako środek i potem decyzją „to nie środek”: flaga w rejestrze VAT zostaje, a KPiR ma zero,
    bo księgowano go jako środek powyżej progu. Program nie może pisać o odpisach, których nie będzie, i nie zgaduje
    kwoty, bo nie wie, gdzie jest koszt."""
    faktura = _zakup(conn, tmp_path, numer="FZ-NS", data="2026-12-20")
    _ksieguj(conn, cfg, faktura, odliczenie="pelne", srodek_trwaly=True)
    uslugi_kpir.oznacz_zakup_jako_nie_srodek(
        conn, kontekst=kontekst_testowy("test"), faktura_zakupu_id=faktura, uzasadnienie="towar do sprzedaży"
    )
    pozycja = _platnosc(conn, data="2027-01-05")
    _rozstrzygnij(conn, pozycja, faktura, zaplata_mpp=False)

    koszt = [p for p in skrzynka._pozycje_zaplat_poza_mpp(conn) if "koszt" in p.identyfikator]

    assert [p.identyfikator for p in koszt] == [f"zaplata-poza-mpp-koszt:{pozycja}"]
    assert koszt[0].tytul.endswith("koszt do sprawdzenia")
    assert "odpis" not in koszt[0].tytul
    assert "odpis" not in koszt[0].zdanie
    assert "nie podaje kwoty" in koszt[0].zdanie


def test_srodek_bez_wpisu_w_kpir_pisze_o_odpisach_i_wydatku_jednorazowym(conn, tmp_path):
    """Spółka prowadząca księgi: flaga środka jest w rejestrze VAT, a KPiR nie ma wpisu z faktury. Program nie wie,
    czy koszt wszedł jednorazowo, czy przez odpisy, więc pisze o obu, podaje udział 100 % i nie podaje kwoty."""
    faktura = _zakup(conn, tmp_path, numer="FZ-SP", data="2026-12-20")
    rv_model.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="pelne", srodek_trwaly=True)
    pozycja = _platnosc(conn, data="2027-01-05")
    _rozstrzygnij(conn, pozycja, faktura, zaplata_mpp=False)

    koszt = [p for p in skrzynka._pozycje_zaplat_poza_mpp(conn) if "koszt" in p.identyfikator]

    assert [p.identyfikator for p in koszt] == [f"zaplata-poza-mpp-koszt:{pozycja}"]
    assert "czy koszt wszedł jednorazowo, czy przez odpisy" in koszt[0].zdanie
    assert "100,00 %" in koszt[0].zdanie
    assert "Z następnych odpisów i z wydatku, którego jeszcze nie zaliczono" in koszt[0].zdanie
    assert "z dekretu" not in koszt[0].zdanie
    assert "nie podaje kwoty korekty" in koszt[0].zdanie


@pytest.mark.parametrize("w_kpir", [True, False], ids=["z_wpisem_w_kpir", "bez_wpisu_w_kpir"])
def test_reprezentacja_nie_daje_pozycji_kosztu(conn, cfg, tmp_path, w_kpir):
    """Reprezentacja nie jest kosztem uzyskania przychodów (art. 23 ust. 1 pkt 23 ustawy o PIT), więc
    płatność poza MPP nie ma czego wyłączać: brak pozycji kosztu, także bez wpisu w KPiR. Drugi
    przypadek pilnuje, że warunek reprezentacji stoi przed gałęzią zerowego kosztu, a nie w niej."""
    faktura = _zakup(conn, tmp_path, numer="FZ-REP", data="2026-12-20")
    conn.execute("UPDATE faktura_zakupu SET reprezentacja = 1 WHERE id = ?", (faktura,))
    conn.commit()
    if w_kpir:
        _ksieguj(conn, cfg, faktura, odliczenie="pelne")
    pozycja = _platnosc(conn, data="2027-01-05")
    _rozstrzygnij(conn, pozycja, faktura, zaplata_mpp=False)

    koszt = [p for p in skrzynka._pozycje_zaplat_poza_mpp(conn) if "koszt" in p.identyfikator]

    assert koszt == []


def test_zaplata_z_rachunku_w_innej_walucie_niz_faktura_odmawia_bez_zapisu(conn, cfg, tmp_path):
    """Faktura w PLN, rachunek w EUR: przypisanie jest odmową (`bank.waluta_nie_zgadza`), bo zapłata i brutto
    są w dwóch walutach, a kursu płatności program nie zna. Odmowa nie zostawia pozycji, więc nie ma też
    pozycji kosztu bez kwoty."""
    conn.execute("UPDATE rachunek_bankowy SET waluta = 'EUR' WHERE iban = 'PL0'")
    conn.commit()
    faktura = _zakup(conn, tmp_path, numer="FZ-WAL", data="2026-12-20")
    _ksieguj(conn, cfg, faktura, odliczenie="pelne")
    pozycja = _platnosc(conn, data="2027-01-05", kwota="-12300.00")

    with pytest.raises(BankError) as blad:
        _rozstrzygnij(conn, pozycja, faktura, zaplata_mpp=False)

    assert blad.value.kod == "bank.waluta_nie_zgadza"
    koszt = [p for p in skrzynka._pozycje_zaplat_poza_mpp(conn) if "koszt" in p.identyfikator]
    assert koszt == []


def test_koszt_bez_wpisu_w_kpir_daje_pozycje_bez_kwoty(conn, tmp_path):
    """Faktura nieksięgowana w KPiR: program nie zna kosztu, więc pozycja jest bez kwoty."""
    faktura = _zakup(conn, tmp_path, numer="FZ-8", data="2026-12-20")
    pozycja = _platnosc(conn, data="2027-01-05")
    _rozstrzygnij(conn, pozycja, faktura, zaplata_mpp=False)

    koszt = [p for p in skrzynka._pozycje_zaplat_poza_mpp(conn) if "koszt" in p.identyfikator]

    assert [p.identyfikator for p in koszt] == [f"zaplata-poza-mpp-koszt:{pozycja}"]
    assert koszt[0].tytul.endswith("koszt do zmniejszenia")
    assert "nie podaje kwoty" in koszt[0].zdanie
    assert "z dekretu w księgach" in koszt[0].zdanie


def test_zaplata_w_mpp_nie_daje_pozycji(conn, tmp_path):
    """Przypadek 2 z zlecenia: ten sam zakup zapłacony w MPP. Brak pozycji ani sankcji, ani kosztu."""
    faktura = _zakup(conn, tmp_path, numer="FZ-4")
    pozycja = _platnosc(conn, data="2027-01-05")
    _rozstrzygnij(conn, pozycja, faktura, zaplata_mpp=True)

    assert _znacznik(conn, pozycja) == 1
    assert skrzynka._pozycje_zaplat_poza_mpp(conn) == ()


def test_zakup_ponizej_progu_zwyklym_przelewem_nie_daje_pozycji(conn, tmp_path):
    """Przypadek 3 z zlecenia: 12 000,00 zł brutto z P_18A = 1 jest poniżej progu, więc MPP nie
    obowiązuje i zwykły przelew nie rodzi ani sankcji, ani wyłączenia kosztu."""
    faktura = _zakup(conn, tmp_path, numer="FZ-5", brutto="12000.00", vat="2000.00", data="2026-12-20")
    pozycja = _platnosc(conn, data="2027-01-05", kwota="-12000.00")
    _rozstrzygnij(conn, pozycja, faktura, zaplata_mpp=False)

    assert skrzynka._pozycje_zaplat_poza_mpp(conn) == ()


def _xml_bez_p18a(tmp_path: Path, nazwa: str) -> str:
    """Czytelny dokument FA(3) bez adnotacji i bez P_18A: plik istnieje i da się go odczytać."""
    sciezka = tmp_path / nazwa
    sciezka.write_text(
        f'<?xml version="1.0" encoding="UTF-8"?>\n<Faktura xmlns="{_NAMESPACE}"><Fa></Fa></Faktura>',
        encoding="utf-8",
    )
    return str(sciezka)


def test_faktura_bez_p18a_nie_daje_pozycji_i_nie_wymaga_odpowiedzi(conn, tmp_path):
    """Brak pola P_18A w czytelnym XML to brak obowiązku w tym zapisie. Zatwierdzenie przechodzi bez odpowiedzi,
    a znacznik zostaje pusty."""
    faktura = _zakup(conn, tmp_path, numer="FZ-6", sciezka_xml=_xml_bez_p18a(tmp_path, "FZ-6.xml"))
    pozycja = _platnosc(conn, data="2027-01-05")
    _rozstrzygnij(conn, pozycja, faktura, zaplata_mpp=None)

    assert _znacznik(conn, pozycja) is None
    assert skrzynka._pozycje_zaplat_poza_mpp(conn) == ()


def test_nieczytelny_xml_ponad_progiem_pyta_o_mpp_i_nie_przypisuje(conn, tmp_path):
    """Brak pliku XML to nie brak obowiązku. Brutto 24 600,00 zł jest ponad progiem, więc program pyta o MPP
    z nazwą pliku i odmawia przypisania bez odpowiedzi."""
    faktura = _zakup(conn, tmp_path, numer="FZ-6", p18a=None)
    pozycja = _platnosc(conn, data="2027-01-05")

    with pytest.raises(BankError) as blad:
        _rozstrzygnij(conn, pozycja, faktura, zaplata_mpp=None)

    assert blad.value.kod == "bank.mpp_brak_odpowiedzi"
    assert "FZ-6.xml" in str(blad.value)
    assert conn.execute("SELECT faktura_zakupu_id FROM wyciag_pozycja WHERE id = ?", (pozycja,)).fetchone()[0] is None


def test_obowiazek_mpp_bez_odpowiedzi_i_bez_vat_w_opisie_odmawia(conn, tmp_path):
    """Brak wartości domyślnej: przy obowiązku program nie zgaduje, czy było MPP, i odmawia
    zatwierdzenia z kodem, który wskazuje odpowiedź. Pozycja zostaje do przejrzenia."""
    faktura = _zakup(conn, tmp_path, numer="FZ-7")
    pozycja = _platnosc(conn, data="2027-01-05")

    with pytest.raises(BankError) as blad:
        _rozstrzygnij(conn, pozycja, faktura, zaplata_mpp=None)

    assert blad.value.kod == "bank.mpp_brak_odpowiedzi"
    assert conn.execute("SELECT faktura_zakupu_id FROM wyciag_pozycja WHERE id = ?", (pozycja,)).fetchone()[0] is None


def test_vat_w_opisie_wyciagu_daje_mpp_bez_odpowiedzi(conn, tmp_path):
    """Podpole /VAT/ z kwotą podatku tej faktury w opisie wyciągu to dowód zapłaty w MPP."""
    faktura = _zakup(conn, tmp_path, numer="FZ-8")
    pozycja = _platnosc(conn, data="2027-01-05", opis="/VAT/4600,00/IDC/1112223344/INV/FZ-8/TXT/zaplata")
    _rozstrzygnij(conn, pozycja, faktura, zaplata_mpp=None)

    assert _znacznik(conn, pozycja) == 1
    assert skrzynka._pozycje_zaplat_poza_mpp(conn) == ()


def test_vat_w_opisie_przeczy_odpowiedzi_nie_zapisuje_zatwierdzenia(conn, tmp_path):
    """Opis mówi MPP, a człowiek odpowiada „nie”: sprzeczność to odmowa, a nie cicha decyzja."""
    faktura = _zakup(conn, tmp_path, numer="FZ-9")
    pozycja = _platnosc(conn, data="2027-01-05", opis="/VAT/4600,00/IDC/1112223344")

    with pytest.raises(BankError) as blad:
        _rozstrzygnij(conn, pozycja, faktura, zaplata_mpp=False)

    assert blad.value.kod == "bank.mpp_sprzeczne"
    assert conn.execute("SELECT faktura_zakupu_id FROM wyciag_pozycja WHERE id = ?", (pozycja,)).fetchone()[0] is None


def test_vat_w_opisie_z_inna_kwota_nie_jest_dowodem(conn, tmp_path):
    """Podpole /VAT/ z kwotą innej faktury nie dotyczy tej faktury: wtedy znowu trzeba odpowiedzi."""
    faktura = _zakup(conn, tmp_path, numer="FZ-10")
    pozycja = _platnosc(conn, data="2027-01-05", opis="/VAT/100,00/IDC/1112223344")

    with pytest.raises(BankError) as blad:
        _rozstrzygnij(conn, pozycja, faktura, zaplata_mpp=None)

    assert blad.value.kod == "bank.mpp_brak_odpowiedzi"


def test_oznaczenie_mpp_przy_fakturze_sprzedazy_odmawia(conn, tmp_path):
    """Sprzedawca nie płaci w MPP, więc znacznik ma sens tylko przy fakturze zakupu."""
    # Faktura sprzedaży brutto 1230,00 zł (1000,00 + 230,00). Wpłata tej kwoty mieści się w brutto, więc odmowa
    # dotyczy znacznika MPP przy sprzedaży, a nie nadpłaty.
    faktura_sprzedazy = _dodaj_fakture_sprzedazy(conn, data="2027-01-04")
    pozycja = _platnosc(conn, data="2027-01-05", kwota="1230.00")

    with pytest.raises(BankError) as blad:
        dop.zatwierdz_dopasowanie(
            conn, pozycja, faktura_id=faktura_sprzedazy, typ="sprzedaz", zaplata_mpp=True
        )

    assert blad.value.kod == "bank.mpp_nie_dotyczy"


# --- automat (`dopasuj_wszystkie`) przy zakupie z P_18A (C001#2) ---


def test_automat_zakup_ponizej_progu_z_dopiskiem_105a_nie_zapisuje_pewne(conn, tmp_path):
    """Faktura 12 000,00 zł brutto z P_18A = 1 zapłacona 5.01.2027 zwykłym przelewem. Próg MPP to 15 000 zł,
    więc MPP nie obowiązuje (`obowiazek_mpp` = False), ale od 1.01.2027 zapłata poza MPP przy P_18A = 1 niesie
    dopisek art. 105a. Dopisek ma obniżać pewność: automat nie zapisuje pary jako pewnej."""
    faktura = _zakup(conn, tmp_path, numer="FZ-A1", brutto="12000.00", vat="2000.00", data="2026-12-20")
    pozycja = _platnosc(conn, data="2027-01-05", kwota="-12000.00", opis="PRZELEW FZ-A1 KSEF-FZ-A1")

    raport = dop.dopasuj_wszystkie(conn)

    assert raport.dopasowane_automatycznie == ()
    assert len(raport.do_przejrzenia) == 1
    kandydat = raport.do_przejrzenia[0].kandydat
    assert (kandydat.faktura_id, kandydat.pewnosc) == (faktura, "niepewne")
    assert "art. 105a" in kandydat.powod
    assert conn.execute("SELECT faktura_zakupu_id FROM wyciag_pozycja WHERE id = ?", (pozycja,)).fetchone()[0] is None


def test_automat_zakup_bez_p18a_nie_zapisuje_pewne(conn, tmp_path):
    """Brak odczytu P_18A (brak XML) to brak odpowiedzi o MPP. Program nie zgaduje: para idzie do przejrzenia."""
    faktura = _zakup(conn, tmp_path, numer="FZ-A2", p18a=None)
    pozycja = _platnosc(conn, data="2027-01-05", opis="PRZELEW FZ-A2 KSEF-FZ-A2")

    raport = dop.dopasuj_wszystkie(conn)

    assert raport.dopasowane_automatycznie == ()
    kandydat = raport.do_przejrzenia[0].kandydat
    assert (kandydat.faktura_id, kandydat.pewnosc) == (faktura, "niepewne")
    assert "MPP" in kandydat.powod
    assert conn.execute("SELECT faktura_zakupu_id FROM wyciag_pozycja WHERE id = ?", (pozycja,)).fetchone()[0] is None


def test_zakup_bez_p18a_ponizej_progu_nie_pyta_o_mpp(conn, tmp_path):
    """Faktura spoza KSeF 100,00 zł brutto (netto 81,30 zł, VAT 18,70 zł), P_18A nieznane, numer faktury w tytule i kwota
    zgodna co do grosza. Brutto do 15 000 zł znaczy brak obowiązku MPP (art. 108a ust. 1a ustawy o VAT), więc pytanie
    o MPP nie jest potrzebne i automat zapisuje parę jako pewną."""
    faktura = _zakup(conn, tmp_path, numer="FZ-A4", brutto="100.00", vat="18.70", p18a=None, data="2027-01-04")
    pozycja = _platnosc(conn, data="2027-01-05", kwota="-100.00", opis="PRZELEW FZ-A4 KSEF-FZ-A4")

    raport = dop.dopasuj_wszystkie(conn)

    assert raport.dopasowane_automatycznie == (pozycja,)
    assert raport.do_przejrzenia == ()
    wiersz = conn.execute("SELECT faktura_zakupu_id, pewnosc_dopasowania FROM wyciag_pozycja WHERE id = ?", (pozycja,)).fetchone()
    assert wiersz[0] == faktura
    assert wiersz[1] == "pewne"


def test_zakup_w_euro_bez_p18a_bez_kursu_nadal_pyta_o_mpp(conn, tmp_path):
    """P_18A nieznane i brak kursu: nie wiadomo, czy brutto w złotych przekracza próg, więc program pyta o MPP
    (`_brak_odpowiedzi_mpp` = True), a nie zapisuje pary jako pewnej."""
    faktura = _zakup_w_euro(
        conn, tmp_path, numer="FZ-E4", netto="80.00", vat="18.40", brutto="98.40", kurs=None, p18a=None
    )
    pozycja = _platnosc(conn, data="2027-01-05", kwota="-98.40")
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute("SELECT * FROM wyciag_pozycja WHERE id = ?", (pozycja,)).fetchone()

    assert dop._brak_odpowiedzi_mpp(conn, wiersz, faktura) is True


def test_automat_vat_w_opisie_daje_pewne_bez_dopisku_105a(conn, tmp_path):
    """Faktura 24 600,00 zł brutto, VAT 4 600,00 zł, P_18A = 1. Opis niesie /VAT/ 4600,00 tej faktury, więc zapłata
    poszła w MPP: automat zapisuje parę jako pewną, znacznik MPP = 1 i nie dokłada dopisku 105a."""
    faktura = _zakup(conn, tmp_path, numer="FZ-A3", data="2027-01-04")
    pozycja = _platnosc(conn, data="2027-01-05", opis="/VAT/4600,00 PRZELEW FZ-A3 KSEF-FZ-A3")

    raport = dop.dopasuj_wszystkie(conn)

    assert raport.dopasowane_automatycznie == (pozycja,)
    assert raport.do_przejrzenia == ()
    assert conn.execute("SELECT faktura_zakupu_id FROM wyciag_pozycja WHERE id = ?", (pozycja,)).fetchone()[0] == faktura
    assert _znacznik(conn, pozycja) == 1


# --- faktura w walucie obcej: próg, /VAT/ i sankcja w złotych ---


def _zakup_w_euro(
    conn: sqlite3.Connection,
    tmp_path: Path,
    *,
    numer: str,
    netto: str,
    vat: str,
    brutto: str,
    kurs: str | None,
    p18a: str | None = "1",
) -> int:
    """Zakup w EUR z P_18A = 1 (albo `p18a`, np. None przy braku odczytu), wystawiony i wykonany 15.12.2026. Kurs NBP
    z dnia 14.12.2026 jest kursem PIT i VAT, więc wystarczy `kurs_nbp`. `kurs=None` to brak kursu w bazie."""
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, data_wykonania, netto, vat, brutto, waluta,
            kurs_nbp, tabela_nbp, sciezka_xml, status_walidacji_xsd
        ) VALUES (?, ?, ?, 'Dostawca GmbH', '1122003017', ?, ?, ?, ?, ?, ?, ?, ?, 'EUR', ?, ?, ?, 'ok')
        """,
        (
            f"KSEF-{numer}", numer, _NIP, "2026-12-15", "2026-12-15", "2026-12-15", "2026-12-15",
            "2026-12-15", netto, vat, brutto, kurs, "114/A/NBP/2026" if kurs else None,
            _xml(tmp_path, f"{numer}.xml", p18a),
        ),
    )
    conn.commit()
    return db.wymagany_lastrowid(cur)


def _rozstrzygnij_bez_roznicy(conn, pozycja_id: int, faktura_id: int, zaplata_mpp: bool | None) -> None:
    """Zatwierdzenie bez różnicy kursowej: te testy badają znacznik MPP, a nie KPiR."""
    dop.zatwierdz_dopasowanie(
        conn, pozycja_id, faktura_id=faktura_id, typ="zakup", zaplata_mpp=zaplata_mpp, roznica_w_kpir=False
    )


def test_vat_w_opisie_w_zlotych_daje_mpp_dla_faktury_w_euro(conn, tmp_path):
    # VAT 920,00 EUR po kursie 4,2000 to 3 864,00 zł. Bank w /VAT/ podaje złote, więc dowodem jest 3864,00.
    faktura = _zakup_w_euro(
        conn, tmp_path, numer="FZ-E1", netto="4000.00", vat="920.00", brutto="4920.00", kurs="4,2000"
    )
    pozycja = _platnosc(conn, data="2027-01-05", kwota="-20664.00", opis="/VAT/3864,00/IDC/1112223344")

    _rozstrzygnij_bez_roznicy(conn, pozycja, faktura, zaplata_mpp=None)

    assert _znacznik(conn, pozycja) == 1


def test_eur_powyzej_progu_w_zlotych_bez_odpowiedzi_odmawia(conn, tmp_path):
    # Brutto 4 920,00 EUR × 4,2000 = 20 664,00 zł przekracza 15 000 zł. Sama liczba 4 920 progu nie przekracza.
    faktura = _zakup_w_euro(
        conn, tmp_path, numer="FZ-E2", netto="4000.00", vat="920.00", brutto="4920.00", kurs="4,2000"
    )
    pozycja = _platnosc(conn, data="2027-01-05", kwota="-20664.00")

    with pytest.raises(BankError) as blad:
        _rozstrzygnij_bez_roznicy(conn, pozycja, faktura, zaplata_mpp=None)

    assert blad.value.kod == "bank.mpp_brak_odpowiedzi"


def test_eur_bez_kursu_bez_odpowiedzi_odmawia_i_mowi_co_uzupelnic(conn, tmp_path):
    # Bez kursu nie wiadomo, czy 4 920,00 EUR to ponad 15 000 zł. Program pyta, zamiast zgadywać.
    faktura = _zakup_w_euro(
        conn, tmp_path, numer="FZ-E3", netto="4000.00", vat="920.00", brutto="4920.00", kurs=None
    )
    pozycja = _platnosc(conn, data="2027-01-05", kwota="-4920.00")

    with pytest.raises(BankError) as blad:
        _rozstrzygnij_bez_roznicy(conn, pozycja, faktura, zaplata_mpp=None)

    assert blad.value.kod == "bank.mpp_brak_odpowiedzi"
    assert "brakuje kursu" in str(blad.value)
    assert "XML" not in str(blad.value)


def test_eur_z_nieczytelnym_xml_bez_odpowiedzi_mowi_o_xml_a_nie_o_kursie(conn, tmp_path):
    # Kurs 4,2000 jest, ale P_6 w XML nie jest datą: bez dnia wykonania nie wiadomo, który kurs VAT, więc przyczyną
    # jest plik, a nie kurs. Brutto 4 920,00 EUR × 4,2000 = 20 664,00 zł, ponad próg 15 000 zł.
    faktura = _zakup_w_euro(
        conn, tmp_path, numer="FZ-E4", netto="4000.00", vat="920.00", brutto="4920.00", kurs="4,2000"
    )
    sciezka = _xml(tmp_path, "FZ-E4-zla-data.xml", "1", p6="nie-data")
    conn.execute(
        "UPDATE faktura_zakupu SET data_wykonania = NULL, sciezka_xml = ? WHERE id = ?", (sciezka, faktura)
    )
    conn.commit()
    pozycja = _platnosc(conn, data="2027-01-05", kwota="-20664.00")

    with pytest.raises(BankError) as blad:
        _rozstrzygnij_bez_roznicy(conn, pozycja, faktura, zaplata_mpp=None)

    assert blad.value.kod == "bank.mpp_brak_odpowiedzi"
    assert "brakuje czytelnego pliku XML zakupu" in str(blad.value)
    assert "brakuje kursu" not in str(blad.value)


def test_naprawa_braku_kwoty_pln_nazywa_plik_gdy_przyczyna_to_xml():
    """Skrzynka mówi o pliku XML, a nie o kursie, gdy przyczyną braku kwoty w złotych jest XML (`__cause__` to
    `ZakupXmlError`). Brak kursu zostaje przy kursie. Test idzie przez wybór naprawy, bo pełna ścieżka wymaga P_18A
    odczytanego z pliku, którego FA(3) nie da się czytać."""
    z_xml = BankError("brak kwoty w złotych", kod="bank.mpp_brak_kursu")
    z_xml.__cause__ = ZakupXmlError("nie ma pliku", kod="faktury.zakup_bez_xml")
    naprawa = skrzynka._naprawa_braku_kwoty_pln(z_xml)
    assert "XML" in naprawa
    assert "kurs" not in naprawa

    z_kursem = BankError("brak kursu", kod="bank.mpp_brak_kursu")
    assert skrzynka._naprawa_braku_kwoty_pln(z_kursem) == (
        "Uzupełnij kurs tej faktury; wtedy program policzy próg i sankcję w złotych."
    )


def test_sankcja_za_zaplate_poza_mpp_w_euro_liczy_30_procent_w_zlotych(conn, tmp_path):
    # VAT 920,00 EUR × 4,2000 = 3 864,00 zł; sankcja 30 % = 1 159,20 zł. Liczba 920 × 30 % = 276,00 to kwota
    # w euro podpisana jako złote, czyli błąd, którego ta asercja szuka.
    faktura = _zakup_w_euro(
        conn, tmp_path, numer="FZ-E4", netto="4000.00", vat="920.00", brutto="4920.00", kurs="4,2000"
    )
    pozycja = _platnosc(conn, data="2027-01-05", kwota="-20664.00")
    _rozstrzygnij_bez_roznicy(conn, pozycja, faktura, zaplata_mpp=False)

    sankcja = [
        p for p in skrzynka._pozycje_zaplat_poza_mpp(conn) if p.identyfikator == f"zaplata-poza-mpp-sankcja:{pozycja}"
    ]

    assert len(sankcja) == 1
    assert "1159,20" in sankcja[0].tytul
    assert not _kwota_w_tekscie(sankcja[0].tytul, "276,00")


def test_dwie_platnosci_poza_mpp_daja_jedna_sankcje_i_koszt_z_kazdej_czesci(conn, cfg, tmp_path):
    """Faktura 24 600,00 zł brutto (VAT 4 600,00 zł, netto 20 000,00 zł), czynny z pełnym odliczeniem. Dwa przelewy
    po 12 300,00 zł poza MPP. Sankcja z art. 108a ust. 7 jest od faktury: 30 % z 4 600,00 zł = 1 380,00 zł, jedna
    pozycja, a nie dwie. Koszt wyłącza się z każdej płatności: 20 000 zł razy 12 300 / 24 600 = 10 000,00 zł, dwa razy."""
    faktura = _zakup(conn, tmp_path, numer="FZ-2P", data="2026-12-20")
    _ksieguj(conn, cfg, faktura, odliczenie="pelne")
    pierwsza = _platnosc(conn, data="2027-01-05", kwota="-12300.00")
    druga = _platnosc(conn, data="2027-01-06", kwota="-12300.00")
    _rozstrzygnij(conn, pierwsza, faktura, zaplata_mpp=False)
    _rozstrzygnij(conn, druga, faktura, zaplata_mpp=False)

    pozycje = skrzynka._pozycje_zaplat_poza_mpp(conn)
    sankcja = [p for p in pozycje if p.identyfikator.startswith("zaplata-poza-mpp-sankcja:")]
    koszt = [p for p in pozycje if p.identyfikator.startswith("zaplata-poza-mpp-koszt:")]

    assert [p.identyfikator for p in sankcja] == [f"zaplata-poza-mpp-sankcja:{pierwsza}"]
    assert "1380,00" in sankcja[0].tytul
    assert [p.identyfikator for p in koszt] == [f"zaplata-poza-mpp-koszt:{pierwsza}", f"zaplata-poza-mpp-koszt:{druga}"]
    assert all("10000,00" in p.tytul for p in koszt)


def test_platnosc_w_euro_ponad_brutto_nie_daje_kolejnej_sankcji_ani_kosztu(conn, tmp_path):
    """Faktura 4 920,00 EUR brutto (VAT 920,00 EUR, kurs 4,2000), rachunek w euro. Trzy przelewy po 2 460,00 EUR poza
    MPP. Sankcja raz od faktury: 30 % z 3 864,00 zł = 1 159,20 zł. Koszt z dwóch pierwszych przelewów wyczerpuje brutto
    (2 460 + 2 460 = 4 920 EUR), więc trzeci nie ma pozycji kosztu. Bez limitu ponad brutto trzeci dałby 3 pozycje."""
    _rachunek_wlasny(conn, "DE89370400440532013000", "EUR")
    faktura = _zakup_w_euro(
        conn, tmp_path, numer="FZ-E5", netto="4000.00", vat="920.00", brutto="4920.00", kurs="4,2000"
    )
    przelewy = [
        _dodaj_pozycje(
            conn,
            rachunek_wlasny="DE89370400440532013000",
            data_waluty=data,
            kwota=Decimal("-2460.00"),
            opis="PRZELEW ZA FV",
        )
        for data in ("2027-01-05", "2027-01-06", "2027-01-07")
    ]
    for pozycja in przelewy:
        _rozstrzygnij_bez_roznicy(conn, pozycja, faktura, zaplata_mpp=False)

    pozycje = skrzynka._pozycje_zaplat_poza_mpp(conn)
    sankcja = [p for p in pozycje if p.identyfikator.startswith("zaplata-poza-mpp-sankcja:")]
    koszt = [p for p in pozycje if p.identyfikator.startswith("zaplata-poza-mpp-koszt:")]

    assert [p.identyfikator for p in sankcja] == [f"zaplata-poza-mpp-sankcja:{przelewy[0]}"]
    assert "1159,20" in sankcja[0].tytul
    assert [p.identyfikator for p in koszt] == [
        f"zaplata-poza-mpp-koszt:{przelewy[0]}",
        f"zaplata-poza-mpp-koszt:{przelewy[1]}",
    ]


def test_zdanie_sankcji_podaje_zaplate_w_walucie_rachunku(conn, tmp_path):
    """Faktura 4 920,00 EUR brutto (VAT 920,00 EUR, kurs 4,2000), rachunek w euro, jeden przelew 2 460,00 EUR poza MPP.
    Kwota z wyciągu jest w walucie rachunku, więc zdanie ma „2460,00 EUR”, a nie „2460,00 zł”. Sankcja to
    30 % z VAT 3 864,00 zł (920 EUR x 4,2000) = 1 159,20 zł. Przed poprawką zdanie miało „2460,00 zł”."""
    _rachunek_wlasny(conn, "DE89370400440532013000", "EUR")
    faktura = _zakup_w_euro(
        conn, tmp_path, numer="FZ-E6", netto="4000.00", vat="920.00", brutto="4920.00", kurs="4,2000"
    )
    pozycja = _dodaj_pozycje(
        conn,
        rachunek_wlasny="DE89370400440532013000",
        data_waluty="2027-01-05",
        kwota=Decimal("-2460.00"),
        opis="PRZELEW ZA FV",
    )
    _rozstrzygnij_bez_roznicy(conn, pozycja, faktura, zaplata_mpp=False)

    sankcja = [p for p in skrzynka._pozycje_zaplat_poza_mpp(conn) if p.identyfikator.startswith("zaplata-poza-mpp-sankcja:")]

    assert len(sankcja) == 1
    assert "2460,00 EUR" in sankcja[0].zdanie
    assert "2460,00 zł" not in sankcja[0].zdanie
    assert "1159,20" in sankcja[0].tytul


def _identyfikatory_mpp(conn, prefiks: str) -> list[str]:
    return [p.identyfikator for p in skrzynka._pozycje_zaplat_poza_mpp(conn) if p.identyfikator.startswith(prefiks)]


def test_koszt_skorygowany_zdejmuje_karte_kosztu_a_sankcja_zostaje(conn, cfg, tmp_path):
    """Czynny z pełnym odliczeniem, faktura 24 600,00 zł brutto (VAT 4 600,00 zł, netto 20 000,00 zł). Jedna zapłata
    24 600,00 zł poza MPP daje kartę kosztu 20 000,00 zł (netto, bo VAT odliczony) i kartę sankcji 30 % z VAT:
    4 600,00 zł x 30 % = 1 380,00 zł. Rozstrzygnięcie „koszt skorygowany” zdejmuje kartę kosztu, sankcja zostaje.
    Przed zmianą nie było funkcji zapisu rozstrzygnięcia, więc test pada na jej braku."""
    faktura = _zakup(conn, tmp_path, numer="FZ-MPP-1", data="2026-12-20")
    _ksieguj(conn, cfg, faktura, odliczenie="pelne")
    pozycja = _platnosc(conn, data="2027-01-05")
    _rozstrzygnij(conn, pozycja, faktura, zaplata_mpp=False)
    assert _identyfikatory_mpp(conn, "zaplata-poza-mpp-koszt:") == [f"zaplata-poza-mpp-koszt:{pozycja}"]
    assert _identyfikatory_mpp(conn, "zaplata-poza-mpp-sankcja:") == [f"zaplata-poza-mpp-sankcja:{pozycja}"]

    dop.zapisz_rozstrzygniecie_mpp(conn, pozycja, faktura, rodzaj="koszt_skorygowany", data=date(2027, 1, 10))

    assert _identyfikatory_mpp(conn, "zaplata-poza-mpp-koszt:") == []
    sankcja = [p for p in skrzynka._pozycje_zaplat_poza_mpp(conn) if p.identyfikator.startswith("zaplata-poza-mpp-sankcja:")]
    assert [p.identyfikator for p in sankcja] == [f"zaplata-poza-mpp-sankcja:{pozycja}"]
    assert "1380,00" in sankcja[0].tytul


def test_dostawca_rozliczyl_vat_zdejmuje_sankcje_wszystkich_platnosci_faktury(conn, cfg, tmp_path):
    """Faktura 24 600,00 zł brutto (VAT 4 600,00 zł), dwie zapłaty po 12 300,00 zł poza MPP. Sankcja jest raz od faktury:
    30 % z 4 600,00 zł = 1 380,00 zł. Każda zapłata to połowa brutto, więc karta kosztu to połowa netto 20 000,00 zł,
    czyli 10 000,00 zł. Rozstrzygnięcie „dostawca rozliczył VAT” na jednej płatności zdejmuje sankcję całej faktury,
    a obie karty kosztu zostają. Przed zmianą nie było funkcji zapisu, więc test pada na jej braku."""
    faktura = _zakup(conn, tmp_path, numer="FZ-MPP-2", data="2026-12-20")
    _ksieguj(conn, cfg, faktura, odliczenie="pelne")
    p1 = _platnosc(conn, data="2027-01-05", kwota="-12300.00")
    p2 = _platnosc(conn, data="2027-01-06", kwota="-12300.00")
    _rozstrzygnij(conn, p1, faktura, zaplata_mpp=False)
    _rozstrzygnij(conn, p2, faktura, zaplata_mpp=False)
    assert _identyfikatory_mpp(conn, "zaplata-poza-mpp-sankcja:") == [f"zaplata-poza-mpp-sankcja:{p1}"]

    dop.zapisz_rozstrzygniecie_mpp(conn, p1, faktura, rodzaj="dostawca_rozliczyl_vat", data=date(2027, 1, 10))

    assert _identyfikatory_mpp(conn, "zaplata-poza-mpp-sankcja:") == []
    assert _identyfikatory_mpp(conn, "zaplata-poza-mpp-koszt:") == [
        f"zaplata-poza-mpp-koszt:{p1}",
        f"zaplata-poza-mpp-koszt:{p2}",
    ]


def test_pominieta_platnosc_dalej_wchodzi_do_limitu_kosztu(conn, cfg, tmp_path):
    """Faktura 24 600,00 zł brutto (netto 20 000,00 zł, VAT 4 600,00 zł), odliczona w całości. Dwie zapłaty poza MPP:
    pierwsza 12 300,00 zł, druga 20 000,00 zł. Program nie przyjmuje płatności ponad resztę na fakturze opłaconej, ale
    przy resztce 12 300,00 zł przyjmuje nadpłatę po zgodzie właściciela, więc druga płatność przekracza resztę o 7 700,00 zł.
    Pierwsza dostaje „koszt skorygowany”, więc jej karty kosztu nie ma. Druga wchodzi do limitu tylko na resztę 12 300,00 zł
    (24 600 − 12 300, bo pierwsza płatność jest w sumie poza MPP). Koszt do zmniejszenia to 20 000 × 12 300 / 24 600 =
    10 000,00 zł. Gdyby pominięta płatność nie liczyła się do limitu, druga dałaby 20 000 × 20 000 / 24 600 = 16 260,16 zł,
    więc asercja na 10000,00 odróżnia obie drogi."""
    faktura = _zakup(conn, tmp_path, numer="FZ-MPP-3", data="2026-12-20")
    _ksieguj(conn, cfg, faktura, odliczenie="pelne")
    p1 = _platnosc(conn, data="2027-01-05", kwota="-12300.00")
    p2 = _platnosc(conn, data="2027-01-06", kwota="-20000.00")
    _rozstrzygnij(conn, p1, faktura, zaplata_mpp=False)
    dop.zatwierdz_dopasowanie(
        conn, p2, faktura_id=faktura, typ="zakup", zaplata_mpp=False, zgoda_na_nadplate=True
    )
    dop.zapisz_rozstrzygniecie_mpp(conn, p1, faktura, rodzaj="koszt_skorygowany", data=date(2027, 1, 10))

    koszt = [p for p in skrzynka._pozycje_zaplat_poza_mpp(conn) if p.identyfikator.startswith("zaplata-poza-mpp-koszt:")]

    assert [p.identyfikator for p in koszt] == [f"zaplata-poza-mpp-koszt:{p2}"]
    assert "10000,00" in koszt[0].tytul


def test_cofniecie_przypisania_zdejmuje_rozstrzygniecie_mpp(conn, cfg, tmp_path):
    """Scena jak w teście koszt skorygowany. Cofnięcie przypisania zeruje znacznik MPP, więc rozstrzygnięcie musi zniknąć
    w tej samej transakcji, inaczej zostałoby po płatności, która już nie ma faktury. Przed zmianą tabeli i funkcji
    zapisu nie było, więc test pada wcześniej, na zapisie."""
    faktura = _zakup(conn, tmp_path, numer="FZ-MPP-4", data="2026-12-20")
    _ksieguj(conn, cfg, faktura, odliczenie="pelne")
    pozycja = _platnosc(conn, data="2027-01-05")
    _rozstrzygnij(conn, pozycja, faktura, zaplata_mpp=False)
    dop.zapisz_rozstrzygniecie_mpp(conn, pozycja, faktura, rodzaj="koszt_skorygowany", data=date(2027, 1, 10))
    assert conn.execute("SELECT COUNT(*) FROM mpp_rozstrzygniecie").fetchone()[0] == 1

    dop.cofnij_przypisanie(conn, pozycja)

    assert conn.execute("SELECT COUNT(*) FROM mpp_rozstrzygniecie").fetchone()[0] == 0


def test_przydzialy_rozdzialu_poza_mpp_licza_sankcje_od_swojej_kwoty_raz_od_faktury(conn, tmp_path):
    """Dwie faktury z P_18A = 1 powyżej progu: 24 600,00 zł (VAT 4 600,00 zł) i 18 450,00 zł (VAT 3 450,00 zł).
    Jeden przelew 43 050,00 zł rozdzielony na obie, odpowiedź „nie”: każdy przydział ma `zaplata_mpp = 0`.
    Sankcja to 30 % VAT każdej faktury z osobna: 1 380,00 zł i 1 035,00 zł, każda raz. Liczenie całego przelewu
    dałoby 2 415,00 zł przy każdej. Każda pozycja ma własny identyfikator (`pozycja-faktura`)."""
    f1 = _zakup(conn, tmp_path, numer="SP-1", brutto="24600.00", vat="4600.00")
    f2 = _zakup(conn, tmp_path, numer="SP-2", brutto="18450.00", vat="3450.00")
    pozycja = _platnosc(conn, data="2027-01-05", kwota="-43050.00")
    dop.rozdziel_zaplate_zakupu(
        conn, pozycja, przydzialy=[(f1, Decimal("24600.00")), (f2, Decimal("18450.00"))], zaplata_mpp=False
    )

    sankcje = [p for p in skrzynka._pozycje_zaplat_poza_mpp(conn) if "sankcja" in p.identyfikator]

    assert [p.identyfikator for p in sankcje] == [
        f"zaplata-poza-mpp-sankcja:{pozycja}-{f1}",
        f"zaplata-poza-mpp-sankcja:{pozycja}-{f2}",
    ]
    assert "1380,00" in sankcje[0].tytul
    assert "1035,00" in sankcje[1].tytul
    assert "24600,00" in sankcje[0].zdanie and not _kwota_w_tekscie(sankcje[0].zdanie, "43050,00")
    assert "18450,00" in sankcje[1].zdanie and not _kwota_w_tekscie(sankcje[1].zdanie, "43050,00")


def test_karta_sankcji_podaje_gotowe_polecenia_rozstrzygniecia_i_cofniecia(conn, tmp_path):
    """Karta sankcji za zapłatę poza MPP podaje id zapłaty i id faktury w gotowych poleceniach, żeby użytkownik nie
    szukał ich po numerze faktury. Przelew 24 600,00 zł za fakturę SP-3 (id z bazy) z odpowiedzią „nie”: polecenie
    rozstrzygnięcia z `--pozycja`, `--faktura`, `--rodzaj dostawca_rozliczyl_vat` i `--data`, oraz cofnięcie z tymi
    samymi trzema flagami, bez `--data`. Przed zmianą `naprawa` nie zawiera ani jednego polecenia."""
    faktura = _zakup(conn, tmp_path, numer="SP-3", brutto="24600.00", vat="4600.00")
    pozycja = _platnosc(conn, data="2027-01-05", kwota="-24600.00")
    dop.rozdziel_zaplate_zakupu(conn, pozycja, przydzialy=[(faktura, Decimal("24600.00"))], zaplata_mpp=False)

    sankcja = [p for p in skrzynka._pozycje_zaplat_poza_mpp(conn) if p.identyfikator.startswith("zaplata-poza-mpp-sankcja:")]

    assert len(sankcja) == 1
    naprawa = sankcja[0].naprawa
    assert f"bank mpp-rozstrzygnij --pozycja {pozycja} --faktura {faktura} --rodzaj dostawca_rozliczyl_vat --data " in naprawa
    assert f"bank mpp-cofnij --pozycja {pozycja} --faktura {faktura} --rodzaj dostawca_rozliczyl_vat" in naprawa


def test_drugie_rozstrzygniecie_dostawcy_dla_tej_samej_faktury_odmawia(conn, tmp_path):
    """Sankcja zamykana jest na fakturę, a wiersz rozstrzygnięcia na parę (zapłata, faktura). Dwa „dostawca rozliczył
    VAT” przy dwóch zapłatach tej samej faktury dają dwa wiersze, a cofnięcie jednego zdejmuje tylko jeden. Drugi zapis
    odmawia kodem `bank.mpp_rozstrzygniecie_jest_dla_faktury`. Liczby: faktura 24 600,00 zł, VAT 4 600,00 zł, sankcja
    30 % = 1 380,00 zł. Po cofnięciu pierwszego zapisu karta sankcji wraca (dla zapłaty p1). Na starym kodzie drugi zapis
    przechodzi, a po cofnięciu p1 sankcja pozostaje ukryta przez p2, więc asercje padają."""
    faktura = _zakup(conn, tmp_path, numer="SP-D", brutto="24600.00", vat="4600.00")
    p1 = _platnosc(conn, data="2027-01-05", kwota="-24600.00")
    _przypnij_do_faktury(conn, p1, faktura, zaplata_mpp=0)
    p2 = _platnosc(conn, data="2027-01-06", kwota="-100.00")
    _przypnij_do_faktury(conn, p2, faktura, zaplata_mpp=0)
    dop.zapisz_rozstrzygniecie_mpp(conn, p1, faktura, rodzaj="dostawca_rozliczyl_vat", data=date(2027, 1, 10))

    with pytest.raises(BankError) as blad:
        dop.zapisz_rozstrzygniecie_mpp(conn, p2, faktura, rodzaj="dostawca_rozliczyl_vat", data=date(2027, 1, 10))
    assert blad.value.kod == "bank.mpp_rozstrzygniecie_jest_dla_faktury"
    assert conn.execute("SELECT COUNT(*) FROM mpp_rozstrzygniecie WHERE faktura_zakupu_id = ?", (faktura,)).fetchone()[0] == 1

    dop.usun_rozstrzygniecie_mpp(conn, p1, faktura, rodzaj="dostawca_rozliczyl_vat")
    sankcje = [p.identyfikator for p in skrzynka._pozycje_zaplat_poza_mpp(conn) if "sankcja" in p.identyfikator]
    assert f"zaplata-poza-mpp-sankcja:{p1}-{faktura}" in sankcje


def test_karta_kosztu_podaje_polecenia_rozstrzygniecia_koszt_skorygowany(conn, cfg, tmp_path):
    """Karta kosztu zapłaty poza MPP zamyka się rozstrzygnięciem `koszt_skorygowany` tej płatności (`koszt_zamkniety`),
    więc podaje gotowe polecenia z tym rodzajem i id z bazy. Scena jak w teście po stornie, bez storna: zakup 20 000 zł
    netto z grudnia 2026, zapłata 5.01.2027 poza MPP. Na starym kodzie karta kosztu nie zawiera żadnego polecenia."""
    faktura = _zakup(conn, tmp_path, numer="FZ-KP", data="2026-12-20")
    _ksieguj(conn, cfg, faktura, odliczenie="pelne")
    pozycja = _platnosc(conn, data="2027-01-05")
    _rozstrzygnij(conn, pozycja, faktura, zaplata_mpp=False)

    koszt = [p for p in skrzynka._pozycje_zaplat_poza_mpp(conn) if p.identyfikator.startswith("zaplata-poza-mpp-koszt:")]

    assert len(koszt) == 1
    assert f"bank mpp-rozstrzygnij --pozycja {pozycja} --faktura {faktura} --rodzaj koszt_skorygowany --data " in koszt[0].naprawa
    assert f"bank mpp-cofnij --pozycja {pozycja} --faktura {faktura} --rodzaj koszt_skorygowany" in koszt[0].naprawa


def test_cofniecie_rozdzialu_zdejmuje_rozstrzygniecie_zaplaty(conn, tmp_path):
    """Rozstrzygnięcie zapisane na rozdzieloną zapłatę znika razem z rozdziałem (`cofnij_rozdzial_zakupu` kasuje
    `mpp_rozstrzygniecie` tej pozycji). Inaczej po ponownym rozdziale stary wpis ukryłby kartę. Liczby: faktura 24 600,00 zł,
    rozdział 24 600,00 zł na jedną fakturę, rozstrzygnięcie `koszt_skorygowany`. Po cofnięciu rozdziału zero wierszy.
    To test strażnika: kasowanie już jest w `cofnij_rozdzial_zakupu`, a test pilnuje, żeby nikt go nie usunął."""
    faktura = _zakup(conn, tmp_path, numer="SP-CR", brutto="24600.00", vat="4600.00")
    pozycja = _platnosc(conn, data="2027-01-05", kwota="-24600.00")
    dop.rozdziel_zaplate_zakupu(conn, pozycja, przydzialy=[(faktura, Decimal("24600.00"))], zaplata_mpp=False)
    dop.zapisz_rozstrzygniecie_mpp(conn, pozycja, faktura, rodzaj="koszt_skorygowany", data=date(2027, 1, 10))
    assert conn.execute("SELECT COUNT(*) FROM mpp_rozstrzygniecie WHERE wyciag_pozycja_id = ?", (pozycja,)).fetchone()[0] == 1

    dop.cofnij_rozdzial_zakupu(conn, pozycja)

    assert conn.execute("SELECT COUNT(*) FROM mpp_rozstrzygniecie WHERE wyciag_pozycja_id = ?", (pozycja,)).fetchone()[0] == 0


def test_wycofana_faktura_po_stornie_nie_daje_pozycji_kosztu(conn, cfg, tmp_path):
    """Zakup 20 000,00 zł netto w grudniu 2026, zapłata 5.01.2027 zwykłym przelewem poza MPP, a potem wycofanie.
    Storno w grudniu zdejmuje cały koszt z KPiR (kol. 13 = 0), więc skrzynka nie podaje kosztu do zmniejszenia.
    Przypisanie zapłaty zostaje, bo tak zostawiały je wycofania sprzed rozpinania zapłat: wtedy pozycja wisiała
    przy wycofanej fakturze i pokazywała koszt, którego już nie ma."""
    faktura = _zakup(conn, tmp_path, numer="FZ-9", data="2026-12-20")
    _ksieguj(conn, cfg, faktura, odliczenie="pelne")
    pozycja = _platnosc(conn, data="2027-01-05")
    _rozstrzygnij(conn, pozycja, faktura, zaplata_mpp=False)
    kpir_model.zaksieguj_storno_zakupu(
        conn, faktura_zakupu_id=faktura, data_zdarzenia=date(2026, 12, 28), opis_wycofania="dostawa wycofana"
    )
    conn.execute(
        "UPDATE faktura_zakupu SET anulowany_powod = 'błędna faktura', anulowano_data = '2026-12-28' WHERE id = ?",
        (faktura,),
    )
    conn.commit()

    koszt = [p for p in skrzynka._pozycje_zaplat_poza_mpp(conn) if "koszt" in p.identyfikator]

    assert koszt == []


def test_odczyt_zaplat_bez_daty_zlecenia_zwraca_zaplate_i_po_ustawieniu_nie(conn, tmp_path):
    """Zapłata 24 600,00 zł za zakup dopasowana bez daty zlecenia (tak zostawia dopasowanie) jest na liście.
    Zapłata za zakup z datą zlecenia i pozycja bez faktury na liście nie trafiają. Po ustawieniu daty
    4.01.2027 (przed datą waluty 5.01.2027) zapłata znika, a odczyt nic nie zapisuje."""
    faktura = _zakup(conn, tmp_path, numer="FZ-LST1")
    bez_daty = _platnosc(conn, data="2027-01-05")
    _rozstrzygnij(conn, bez_daty, faktura, zaplata_mpp=False)
    faktura_z_data = _zakup(conn, tmp_path, numer="FZ-LST2", brutto="12000.00", vat="2000.00")
    z_data = _platnosc(conn, data="2027-01-06", kwota="-12000.00")
    dop.zatwierdz_dopasowanie(
        conn, z_data, faktura_id=faktura_z_data, typ="zakup", zaplata_mpp=False, data_zlecenia=date(2027, 1, 4)
    )
    bez_faktury = _dodaj_pozycje(conn, data_waluty="2027-01-06", kwota=Decimal("-100.00"), opis="oplata bankowa")

    zaplaty = dop.zaplaty_bez_daty_zlecenia(conn)

    assert [z.pozycja_id for z in zaplaty] == [bez_daty]
    assert zaplaty[0].faktura_zakupu_id == faktura
    assert zaplaty[0].data_waluty == date(2027, 1, 5)
    assert zaplaty[0].kwota == Decimal("-24600.00")
    assert zaplaty[0].opis == "PRZELEW ZA FV"
    assert bez_faktury not in [z.pozycja_id for z in zaplaty]

    dop.ustaw_date_zlecenia(conn, bez_daty, data_zlecenia=date(2027, 1, 4))

    assert dop.zaplaty_bez_daty_zlecenia(conn) == ()
    assert _data_zlecenia_pozycji(conn, bez_daty) == "2027-01-04"


def _przypnij_do_faktury(conn, pozycja_id: int, faktura_id: int, zaplata_mpp: int = 0) -> None:
    conn.execute(
        "UPDATE wyciag_pozycja SET faktura_zakupu_id = ?, zaplata_mpp = ? WHERE id = ?",
        (faktura_id, zaplata_mpp, pozycja_id),
    )
    conn.commit()


def test_odczyt_zaplat_bez_daty_pomija_zwrot_mpp_i_fakture_do_progu(conn, tmp_path):
    """Lista bez daty zlecenia zostawia tylko zapłatę, przy której data zmienia ocenę. Zwrot (kwota dodatnia),
    zapłata MPP i zapłata za fakturę 10 000 zł (poniżej 15 000 zł) nie są na liście. Zapłata 24 600 zł za fakturę
    24 600 zł bez MPP zostaje."""
    zwrot = _platnosc(conn, data="2027-01-05", kwota="24600.00")
    _przypnij_do_faktury(conn, zwrot, _zakup(conn, tmp_path, numer="FZ-LST3"))
    mpp = _platnosc(conn, data="2027-01-06")
    _przypnij_do_faktury(conn, mpp, _zakup(conn, tmp_path, numer="FZ-LST4"), zaplata_mpp=1)
    mala = _platnosc(conn, data="2027-01-07", kwota="-10000.00")
    _przypnij_do_faktury(conn, mala, _zakup(conn, tmp_path, numer="FZ-LST5", brutto="10000.00", vat="1000.00"))
    wazna = _platnosc(conn, data="2027-01-08")
    _przypnij_do_faktury(conn, wazna, _zakup(conn, tmp_path, numer="FZ-LST6"))

    assert [z.pozycja_id for z in dop.zaplaty_bez_daty_zlecenia(conn)] == [wazna]


def _data_zlecenia_pozycji(conn, pozycja_id: int) -> str | None:
    return conn.execute("SELECT data_zlecenia FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)).fetchone()[0]


def test_kor_w_euro_bez_oryginalu_nie_ma_kwoty_w_zlotych(conn, tmp_path):
    """Korekta -100,00 EUR netto i -23,00 EUR VAT, kurs własny 4,5000, której oryginał `ZAK-NIEMA` nie jest w programie.
    Korekta w walucie przelicza się po kursie faktury pierwotnej (art. 31b ust. 1 ustawy o VAT), a tego kursu program
    nie ma, więc kwoty w złotych nie ma. Ręcznie, gdyby kurs był znany: -100 x 4,3100 = -431,00 zł. Program nie zgaduje:
    `kwoty_pln_zakupu` odmawia kodem `bank.mpp_brak_kursu`, a przyczyna w `__cause__` to `KsiegiError`. Dotyczy każdej
    firmy, która zapisuje korektę zakupu w walucie: spółki i JDG na KPiR."""
    korekta = _zakup_w_euro(conn, tmp_path, numer="FK-OBCY", netto="-100.00", vat="-23.00", brutto="-123.00", kurs="4.5000")
    sciezka = tmp_path / "FK-OBCY-kor.xml"
    sciezka.write_text(
        f'<Faktura xmlns="{_NS["f"]}"><Fa><RodzajFaktury>KOR</RodzajFaktury>'
        "<DaneFaKorygowanej><NrKSeFFaKorygowanej>ZAK-NIEMA</NrKSeFFaKorygowanej></DaneFaKorygowanej>"
        "<Adnotacje><P_16>2</P_16></Adnotacje></Fa></Faktura>",
        encoding="utf-8",
    )
    conn.execute(
        "UPDATE faktura_zakupu SET rodzaj_faktury = 'KOR', sciezka_xml = ? WHERE id = ?", (str(sciezka), korekta)
    )
    conn.commit()

    with pytest.raises(BankError) as blad:
        kwoty_pln_zakupu(conn, korekta)

    assert blad.value.kod == "bank.mpp_brak_kursu"
    assert isinstance(blad.value.__cause__, KsiegiError)
    assert blad.value.__cause__.kod == "ksiegi.korekta_waluta_bez_oryginalu"


@pytest.mark.parametrize(
    ("kod", "fraza"),
    [
        ("ksiegi.korekta_waluta_bez_xml", "XML"),
        ("ksiegi.korekta_waluta_inna_waluta", "waluty"),
        ("ksiegi.korekta_waluta_bez_oryginalu", "pierwotn"),
    ],
)
def test_naprawa_braku_kwoty_pln_korekty_nazywa_przyczyne_z_kodu(kod, fraza):
    """Korekta w walucie bez kwoty w złotych: naprawa nazywa to, co faktycznie brakuje (plik XML korekty, zgodna waluta
    faktury pierwotnej, sama faktura pierwotna), i nie mówi o kursie. Przed poprawką każdy z tych kodów dawał tę samą
    radę o fakturze pierwotnej, więc asercja na `XML` i `waluty` padała."""
    z_ksiegi = BankError("brak kwoty w z\u0142otych", kod="bank.mpp_brak_kursu")
    z_ksiegi.__cause__ = KsiegiError("przyczyna", kod=kod)

    naprawa = skrzynka._naprawa_braku_kwoty_pln(z_ksiegi)

    assert fraza in naprawa
    assert "kurs" not in naprawa


def test_naprawa_braku_oryginalu_podaje_numer_i_id_faktury_pierwotnej(conn, tmp_path):
    """Korekta w EUR wskazuje w XML fakturę pierwotną, której program nie ma. Skrzynka ma wtedy powiedzieć, którą fakturę
    zaksięgować, czyli podać jej numer KSeF i id korekty. Przed poprawką naprawa była stałym zdaniem bez numeru,
    więc asercja na `ZAK-BRAK` padała. Id korekty w tym teście to id wiersza, a numer oryginału to ten z XML."""
    korekta = _wstaw_korekte_eur_bez_oryginalu(conn, tmp_path, nr_ksef_oryginalu="ZAK-BRAK-KOR")
    z_ksiegi = BankError("brak kwoty w złotych", kod="bank.mpp_brak_kursu")
    z_ksiegi.__cause__ = KsiegiError("przyczyna", kod="ksiegi.korekta_waluta_bez_oryginalu")

    naprawa = skrzynka._naprawa_braku_kwoty_pln(z_ksiegi, faktura_id=korekta, conn=conn)

    assert "ZAK-BRAK-KOR" in naprawa
    assert f"id {korekta}" in naprawa
    assert "Uzupełnij kurs" not in naprawa


def _wstaw_korekte_eur_bez_oryginalu(conn, tmp_path, *, nr_ksef_oryginalu: str) -> int:
    """Korekta KOR w EUR z XML wskazującym `nr_ksef_oryginalu`, którego program nie zna."""
    sciezka = tmp_path / "kor-n8.xml"
    sciezka.write_text(
        f'<?xml version="1.0" encoding="UTF-8"?>\n<Faktura xmlns="{_NS["f"]}"><Fa><RodzajFaktury>KOR</RodzajFaktury>'
        f"<DaneFaKorygowanej><NrKSeFFaKorygowanej>{nr_ksef_oryginalu}</NrKSeFFaKorygowanej></DaneFaKorygowanej>"
        "<Adnotacje><P_16>2</P_16></Adnotacje></Fa></Faktura>",
        encoding="utf-8",
    )
    cur = conn.execute(
        "INSERT INTO faktura_zakupu (nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip, "
        "data_wystawienia, data_przyjecia_ksef, data_nadania_numeru, data_trwalego_zapisu, netto, vat, brutto, waluta, "
        "sciezka_xml, rodzaj_faktury, status_walidacji_xsd) VALUES ('KOR-BRAK', 'FK/BRAK', '1112223344', 'Dostawca', "
        "'1122003017', '2027-03-24', '2027-03-24T10:00:00+00:00', '2027-03-24', '2027-03-24', '-100.00', '-23.00', "
        "'-123.00', 'EUR', ?, 'KOR', 'ok')",
        (str(sciezka),),
    )
    conn.commit()
    return cur.lastrowid


@pytest.mark.parametrize(
    ("kod", "opis"),
    [
        ("ksiegi.korekta_waluta_bez_xml", "brakuje pliku XML tej korekty"),
        ("ksiegi.korekta_waluta_inna_waluta", "faktura pierwotna jest w innej walucie niż korekta"),
        ("ksiegi.korekta_waluta_bez_oryginalu", "brakuje faktury pierwotnej tej korekty"),
    ],
)
def test_dopasowanie_nazywa_przyczyne_korekty_z_kodu(kod, opis):
    """Dopasowanie w banku przy braku kwoty w złotych nazywa przyczynę z kodu `KsiegiError`: brak XML korekty, inną
    walutę oryginału albo brak oryginału. Przed poprawką wszystkie trzy dawały „brakuje faktury pierwotnej tej korekty”,
    więc asercje na pozostałe dwa opisy padały."""
    z_ksiegi = BankError("brak kwoty w złotych", kod="bank.mpp_brak_kursu")
    z_ksiegi.__cause__ = KsiegiError("przyczyna", kod=kod)

    assert dop._przyczyna_braku_kwoty_pln(z_ksiegi) == opis


def test_dopasowanie_bez_ksiegi_i_bez_xml_zostaje_przy_kursie():
    """Brak kursu VAT bez przyczyny z korekty to nadal kurs: przyczyna z kodu nie zmienia zwykłej faktury."""
    z_kursem = BankError("brak kursu", kod="bank.mpp_brak_kursu")
    assert dop._przyczyna_braku_kwoty_pln(z_kursem) == "brakuje kursu"


def _wstaw_oryginal_eur(conn, nr_ksef: str) -> int:
    """Faktura pierwotna w EUR w programie, bez kursu VAT (kolumna `kurs_vat` zostaje pusta)."""
    cur = conn.execute(
        "INSERT INTO faktura_zakupu (nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip, "
        "data_wystawienia, data_przyjecia_ksef, data_nadania_numeru, data_trwalego_zapisu, netto, vat, brutto, waluta, "
        "sciezka_xml, status_walidacji_xsd) VALUES (?, 'FZ/R3', '1112223344', 'Dostawca', '1122003017', '2027-03-10', "
        "'2027-03-10T10:00:00+00:00', '2027-03-10', '2027-03-10', '100.00', '23.00', '123.00', 'EUR', '', 'ok')",
        (nr_ksef,),
    )
    conn.commit()
    return cur.lastrowid


def test_naprawa_braku_kursu_vat_oryginalu_podaje_numer_i_polecenie(conn, tmp_path):
    """Korekta w EUR z fakturą pierwotną w programie, której brakuje kursu VAT. Naprawa wskazuje tę fakturę po numerze
    i id oraz polecenie `kurs uzupelnij --faktura <id> --z-nbp`, a nie kurs korekty, który by nic nie zmienił. Przed
    poprawką zdanie brzmiało „Uzupełnij kurs tej faktury”."""
    from eliczydlo.bledy import VatJpkError

    oryginal = _wstaw_oryginal_eur(conn, "ZAK-R3")
    korekta = _wstaw_korekte_eur_bez_oryginalu(conn, tmp_path, nr_ksef_oryginalu="ZAK-R3")
    z_kursem_vat = BankError("brak kwoty w złotych", kod="bank.mpp_brak_kursu")
    z_kursem_vat.__cause__ = VatJpkError("brak kursu VAT", kod="rejestr_vat.kurs_vat_brak")

    naprawa = skrzynka._naprawa_braku_kwoty_pln(z_kursem_vat, conn=conn, faktura_id=korekta)

    assert "FZ/R3" in naprawa
    assert f"id {oryginal}" in naprawa
    assert f"kurs uzupelnij --faktura {oryginal} --z-nbp" in naprawa
    assert "Uzupełnij kurs tej faktury" not in naprawa
