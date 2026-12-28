"""Testy `jpk.v7k` — generator JPK_V7K(3): kwartalna deklaracja VAT z
miesięczną ewidencją (schemat MF z CRD 2025/12/19/14089, art. 99 ust. 2 i 3
ustawy o VAT).

Każdy test waliduje XML wobec PRAWDZIWEJ schemy MF (`JPK_V7K(3)_schemat.xsd`,
nie mock) — plik niewalidujący się nie wychodzi z generatora, więc bieg XSD
jest tu jednocześnie dowodem zgodności z wzorem urzędu. Kwoty oczekiwane
liczone są RĘCZNIE w komentarzach, niezależnie od `jpk.dane`."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from lxml import etree

from eliczydlo.bank import dopasowanie as dop
from eliczydlo.bledy import KonfiguracjaError, PodatkiError, VatJpkError
from eliczydlo.jpk.dane import zapisz_nadwyzke_otwarcia as _zapisz_nadwyzke_otwarcia_testu
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.transakcja import transakcja
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.jpk import podglad as jpk_podglad
from eliczydlo.jpk import v7k
from eliczydlo.rejestr_vat import model as rv
from tests.conftest import REPO_ROOT
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy, _dodaj_fakture_zakupu
from tests.test_bank_rozdzial_zakupu import _faktura_zakupu_p18a, _wydatek

_NS = "{http://crd.gov.pl/wzor/2025/12/19/14089/}"


def _dziecko(root: "etree._Element", tag: str):
    """Dziecko w przestrzeni nazw wzoru 2025/12/19/14089 (`find` bez prefixu
    zwraca None na dokumentach z xmlns — patrz wyniki pierwszego biegu)."""
    return root.find(f"{_NS}{tag}")


_XSD_SCIEZKA = REPO_ROOT / "src" / "eliczydlo" / "core" / "schematy_xsd" / "JPK_V7K(3)_schemat.xsd"
#: Kod poprawny WG SCHEMY (istnieje w enumeracji TKodUS) — sentinel do
#: testów kształtu XML, NIE rzeczywisty urząd właściwy dla podatnika.
_KOD_URZEDU_TESTOWY = "0202"

_WYTWORZENIE = datetime(2026, 12, 27, 8, 0, 0)


def _zapisz_config(tmp_path: Path) -> Path:
    plik = tmp_path / "config.toml"
    plik.write_text(
        f"""
[baza]
migracja_przy_starcie = true

[harmonogram]
system = 'schtasks'

[firma]
nazwa = "kowalski.example Jan Kowalski"
nip = "1122003017"
forma_prawna = "jdg"

[podatnik]
imie = "Jan"
nazwisko = "Kowalski"
data_urodzenia = "1990-01-01"
email = "test@example.com"

[dzialalnosc]
data_rozpoczecia = 2026-07-14

[sciezki]
baza_danych = "dane/eliczydlo.db"
eksport = "dane/eksport"
biezace = "20_BIEZACE"
xsd = "{(REPO_ROOT / "src" / "eliczydlo" / "core" / "schematy_xsd").as_posix()}"

[sekrety]
zrodlo = 'dpapi'
katalog = "{(tmp_path / "sekrety").as_posix()}"

[ksef]
srodowisko_domyslne = "test"

[ksef.srodowiska.test]
base_url = "https://api-test.ksef.mf.gov.pl/api/v2"

[jpk]
kwota_przychodu_2024 = "50000.00"
kod_urzedu_skarbowego = "{_KOD_URZEDU_TESTOWY}"
""",
        encoding="utf-8",
    )
    return plik


@pytest.fixture
def cfg(tmp_path):
    return core_config.wczytaj(sciezka_config=_zapisz_config(tmp_path))


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    # Limit VAT roku 2026 liczy się potwierdzonym kursem (art. 2 pkt 25 ustawy o VAT); bez niego generacja z obrotem
    # odmawia. Kurs 4,2000 z 1.10.2025: 2 000 000 euro × 4,2000 = 8 400 000 zł.
    polaczenie.execute(
        "INSERT INTO maly_podatnik_kurs (rok, dzien_kursu, kurs, tabela, data_publikacji) "
        "VALUES (2026, '2025-10-01', '4.2000', '193/A/NBP/2025', '2025-10-01')"
    )
    polaczenie.commit()
    yield polaczenie
    polaczenie.close()


@pytest.fixture(scope="module")
def walidator() -> WalidatorXSD:
    return WalidatorXSD(_XSD_SCIEZKA)


def _wiersz(conn: sqlite3.Connection, okres: str) -> sqlite3.Row:
    conn.row_factory = sqlite3.Row
    return conn.execute(
        "SELECT * FROM jpk_v7k_deklaracja WHERE okres = ?", (okres,)
    ).fetchone()


# --- kształt dokumentu: co niesie plik za miesiąc 1/2, a co za ostatni ---


def test_pierwszy_miesiac_kwartalu_ma_tylo_ewidencje(conn, cfg, walidator):
    """Plik za październik (miesiąc 1 kwartału) ma ewidencję października i
    NIE MA elementu Deklaracja (schemat: minOccurs="0") ani Kwartal; wiersz
    bazy odnotowuje `z_deklaracja = 0` i kwoty deklaracji NULL (nie zera!)."""
    f = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", data="2026-10-05", pozycje=(("23", "1000.00", "230.00"),)
    )
    rv.zasilanie_sprzedaz(conn, f)

    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-10", Decimal("0"))
    wynik = v7k.generuj(conn, cfg, "2026-10", data_wytworzenia=_WYTWORZENIE)

    assert walidator.waliduj(wynik.xml_bytes).ok is True
    assert wynik.kwartal == 4
    assert wynik.z_deklaracja is False
    root = etree.fromstring(wynik.xml_bytes)
    assert _dziecko(root, "Deklaracja") is None
    ewidencja = _dziecko(root, "Ewidencja")
    assert ewidencja is not None
    # Sumy kontrolne liczone z JEDNEGO miesiąca (ewidencji pliku), nie kwartału.
    ctrl = _dziecko(ewidencja, "SprzedazCtrl")
    assert ctrl.findtext(f"{_NS}LiczbaWierszySprzedazy") == "1"
    # Napis Decimala z rejestru (230.00), nie zaokrąglona kwota deklaracji;
    # ta sama konwencja co w testach V7M (PodatekNalezny 31.50).
    assert ctrl.findtext(f"{_NS}PodatekNalezny") == "230.00"
    assert wynik.sciezka_xml.name == "JPK_V7K_2026-10.xml"

    wiersz = _wiersz(conn, "2026-10")
    assert wiersz["z_deklaracja"] == 0
    assert wiersz["p_37_suma_podstaw"] is None
    assert wiersz["p_38_podatek_nalezny"] is None


def test_ostatni_miesiac_kwartalu_niesie_deklaracje_kwartalu(conn, cfg, walidator):
    """Plik za grudzień (ostatni miesiąc kwartału) ma Deklarację za CAŁY
    kwartał (Kwartal 4, VAT-7K (17), wariant 17) oraz ewidencję TYLKO
    grudnia — sumy kontrolne z ewidencji pliku, kwoty P_ z ewidencji
    kwartału. Scenariusz kwot: październik sprzedaż 10000/2300, grudzień
    sprzedaż 1000/230 + zakup grudniowy 1000/230 (pełne odliczenie):
    P_37 = 11000, P_38 = 2530, P_48 = 230, P_51 = 2300."""
    f1 = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", data="2026-10-05", pozycje=(("23", "10000.00", "2300.00"),)
    )
    rv.zasilanie_sprzedaz(conn, f1)
    f3 = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/2", data="2026-12-05", pozycje=(("23", "1000.00", "230.00"),)
    )
    rv.zasilanie_sprzedaz(conn, f3)
    fz = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2026-12-10")
    rv.zasilanie_zakup(conn, fz, prawo_do_odliczenia="pelne")

    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-12", Decimal("0"))
    wynik = v7k.generuj(conn, cfg, "2026-12", data_wytworzenia=_WYTWORZENIE)

    assert walidator.waliduj(wynik.xml_bytes).ok is True
    assert wynik.z_deklaracja is True
    root = etree.fromstring(wynik.xml_bytes)
    deklaracja = _dziecko(root, "Deklaracja")
    assert deklaracja is not None
    naglowek = _dziecko(deklaracja, "Naglowek")
    kod = _dziecko(naglowek, "KodFormularzaDekl")
    assert kod.text == "VAT-7K"
    assert kod.get("kodSystemowy") == "VAT-7K (17)"
    assert naglowek.findtext(f"{_NS}WariantFormularzaDekl") == "17"
    assert naglowek.findtext(f"{_NS}Kwartal") == "4"
    pozycje = _dziecko(deklaracja, "PozycjeSzczegolowe")
    assert pozycje.findtext(f"{_NS}P_37") == "11000"
    assert pozycje.findtext(f"{_NS}P_38") == "2530"
    assert pozycje.findtext(f"{_NS}P_48") == "230"
    assert pozycje.findtext(f"{_NS}P_51") == "2300"
    assert pozycje.findtext(f"{_NS}P_53") is None
    # Ewidencja pliku: TYLKO grudzień.
    ctrl = _dziecko(_dziecko(root, "Ewidencja"), "SprzedazCtrl")
    assert ctrl.findtext(f"{_NS}LiczbaWierszySprzedazy") == "1"
    assert ctrl.findtext(f"{_NS}PodatekNalezny") == "230.00"

    wiersz = _wiersz(conn, "2026-12")
    assert wiersz["z_deklaracja"] == 1
    assert Decimal(wiersz["p_37_suma_podstaw"]) == Decimal("11000")
    assert Decimal(wiersz["p_38_podatek_nalezny"]) == Decimal("2530")
    assert Decimal(wiersz["p_51_do_zaplaty"]) == Decimal("2300")


def test_zwrot_nadwyzki_w_kwartalniku_idzie_do_p_54_i_p_56(conn, cfg, walidator):
    """Kwartał 4: VAT należny 230,00 (sprzedaż 1000,00 netto przy 23 %), naliczony 1150,00 (zakup 5000,00
    netto, pełne odliczenie). Nadwyżka 920,00 (1150 - 230) zwracana na rachunek rozliczeniowy w 25 dni:
    P_53 = 920, P_54 = 920, P_56 = 1 i bez P_62. Wybrany zwrot ma dotrzeć do pliku, a nie zostać w P_62."""
    f1 = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", data="2026-10-05", pozycje=(("23", "1000.00", "230.00"),)
    )
    rv.zasilanie_sprzedaz(conn, f1)
    fz = _dodaj_fakture_zakupu(conn, netto="5000.00", vat="1150.00", data="2026-12-10")
    rv.zasilanie_zakup(conn, fz, prawo_do_odliczenia="pelne")

    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-12", Decimal("0"))
    wynik = v7k.generuj(
        conn, cfg, "2026-12", data_wytworzenia=_WYTWORZENIE, zwrot_termin="rozliczeniowy-25"
    )

    assert walidator.waliduj(wynik.xml_bytes).ok is True
    root = etree.fromstring(wynik.xml_bytes)
    pozycje = _dziecko(_dziecko(root, "Deklaracja"), "PozycjeSzczegolowe")
    assert pozycje.findtext(f"{_NS}P_53") == "920"
    assert pozycje.findtext(f"{_NS}P_54") == "920"
    assert pozycje.findtext(f"{_NS}P_56") == "1"
    assert pozycje.findtext(f"{_NS}P_62") is None


def test_zwrot_dla_miesiaca_przed_ostatnim_kwartalu_to_odmowa(conn, cfg):
    """Plik za październik nie niesie deklaracji kwartalnej, więc zwrot wybrany dla niego zostaje odrzucony,
    a nie zapisany bez wpływu na P_54 i P_56."""
    with pytest.raises(VatJpkError, match="ostatnim miesiącem kwartału"):
        _zapisz_nadwyzke_otwarcia_testu(conn, "2026-10", Decimal("0"))
        v7k.generuj(conn, cfg, "2026-10", data_wytworzenia=_WYTWORZENIE, zwrot_termin="rozliczeniowy-25")
    assert _wiersz(conn, "2026-10") is None


def test_potwierdzenie_v7k_pokazuje_zwrot_z_zapisanej_deklaracji(conn, cfg):
    """Potwierdzenie wysyłki na ekranie Wysyłek (`polecenia.pobierz_dane_kwartalu_v7k`) czyta zwrot
    zapisany przy generowaniu: P_54 = 920 i brak P_62, jak w pliku. Bez tego potwierdzenie pokazywało
    przeniesienie 920,00, którego w pliku nie ma. Ten sam scenariusz kwot co `test_zwrot_nadwyzki...`."""
    from eliczydlo.klienci import polecenia
    from tests.conftest import kontekst_testowy

    _profil_vat(conn, czestotliwosc="kwartalna")
    f1 = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", data="2026-10-05", pozycje=(("23", "1000.00", "230.00"),)
    )
    rv.zasilanie_sprzedaz(conn, f1)
    fz = _dodaj_fakture_zakupu(conn, netto="5000.00", vat="1150.00", data="2026-12-10")
    rv.zasilanie_zakup(conn, fz, prawo_do_odliczenia="pelne")
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-12", Decimal("0"))
    v7k.generuj(conn, cfg, "2026-12", data_wytworzenia=_WYTWORZENIE, zwrot_termin="rozliczeniowy-25")

    dane = polecenia.pobierz_dane_kwartalu_v7k(cfg, conn, "2026-12", kontekst=kontekst_testowy())

    assert dane.kwartal_dane.zwrot_termin == "rozliczeniowy-25"
    assert dane.kwartal_dane.p_54_zwrot == Decimal("920")
    assert dane.kwartal_dane.p_62_do_przeniesienia == Decimal("0")


def test_kwoty_kwartalu_nie_sa_suma_zaokraglonych_miesiecy(conn, cfg, walidator):
    """Zaokrąglenie kwot deklaracji dzieje się RAZ na kwartale, nie per
    miesiąc (ten sam wzór co V7M): październik 1000.50 netto@23 (VAT
    230.115), listopad 1000.50 (230.115), grudzień 0. Połówki netto
    zaokrąglone ODDZIELNIE dałyby P_37 = 1001 + 1001 = 2002; kwartał
    rozliczony naraz to 2001.00 -> `2001` (pola P_xx mają typ bez groszy,
    więc oczekiwany napis jest całkowity). Suma VAT w P_38 = 460.23 -> `460`
    tak samo w obu sposobach. Wiersz ewidencji przyjmuje kwoty
    niezamieszkane, bo rejestr przechowuje napisy z faktur."""
    f1 = _dodaj_fakture_sprzedazy(
        conn,
        numer="FV/2026/1",
        data="2026-10-05",
        pozycje=(("23", "1000.50", "230.115"),),
    )
    rv.zasilanie_sprzedaz(conn, f1)
    f2 = _dodaj_fakture_sprzedazy(
        conn,
        numer="FV/2026/2",
        data="2026-11-05",
        pozycje=(("23", "1000.50", "230.115"),),
    )
    rv.zasilanie_sprzedaz(conn, f2)

    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-12", Decimal("0"))
    wynik = v7k.generuj(conn, cfg, "2026-12", data_wytworzenia=_WYTWORZENIE)

    assert walidator.waliduj(wynik.xml_bytes).ok is True
    root = etree.fromstring(wynik.xml_bytes)
    pozycje = _dziecko(_dziecko(root, "Deklaracja"), "PozycjeSzczegolowe")
    assert pozycje.findtext(f"{_NS}P_37") == "2001"
    assert pozycje.findtext(f"{_NS}P_38") == "460"


def test_p39_czyta_p62_poprzedniej_deklaracji_v7k(conn, cfg, walidator):
    """Ciągłość kwartalna V7K->V7K: nadwyżka naliczonego z P_62 deklaracji
    poprzedniego kwartału idzie do P_39 bieżącej."""
    conn.execute(
        """
        INSERT INTO jpk_v7k_deklaracja (okres, z_deklaracja, sciezka_xml,
            p_62_do_przeniesienia) VALUES ('2026-09', 1, 'x.xml', '150.00')
        """
    )

    wynik = v7k.generuj(conn, cfg, "2026-12", data_wytworzenia=_WYTWORZENIE)

    root = etree.fromstring(wynik.xml_bytes)
    pozycje = _dziecko(_dziecko(root, "Deklaracja"), "PozycjeSzczegolowe")
    assert pozycje.findtext(f"{_NS}P_39") == "150"


def test_p39_czyta_v7m_przy_przejsciu_z_metody_miesiecznej(conn, cfg, walidator):
    """Przejście z metody miesięcznej (september: ostatni V7M kwartału III
    z P_62) na kwartalną: V7K grudnia czyta P_62 z `jpk_v7m_deklaracja`."""
    conn.execute(
        """
        INSERT INTO jpk_v7m_deklaracja (
            okres, sciezka_xml, p_37_suma_podstaw, p_38_podatek_nalezny,
            p_48_podatek_naliczony, p_51_do_zaplaty, p_53_nadwyzka_naliczonego,
            p_62_do_przeniesienia
        ) VALUES ('2026-09', 'x.xml', '0', '0', '0', '0', '0', '300.00')
        """
    )

    wynik = v7k.generuj(conn, cfg, "2026-12", data_wytworzenia=_WYTWORZENIE)

    root = etree.fromstring(wynik.xml_bytes)
    pozycje = _dziecko(_dziecko(root, "Deklaracja"), "PozycjeSzczegolowe")
    assert pozycje.findtext(f"{_NS}P_39") == "300"


def test_korekta_po_przyjetym_jpk_v7k(conn, cfg, walidator):
    """Złożony (przyjęty) JPK_V7K za ten okres: kolejna generacja idzie jako
    korekta — CelZlozenia 2 i osobny plik `_korekta`; plik pierwotny jest
    dowodem złożenia i nie zostaje nadpisany."""
    f = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", data="2026-12-05", pozycje=(("23", "1000.00", "230.00"),)
    )
    rv.zasilanie_sprzedaz(conn, f)
    conn.execute(
        """
        INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo)
        VALUES ('inny', 'JPK_V7K', '2026-12', '2026-12-20', 'przyjete', 'program')
        """
    )

    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-12", Decimal("0"))
    wynik = v7k.generuj(conn, cfg, "2026-12", data_wytworzenia=_WYTWORZENIE, uzasadnienie="Pominięta faktura")

    assert wynik.sciezka_xml.name == "JPK_V7K_2026-12_korekta.xml"
    root = etree.fromstring(wynik.xml_bytes)
    assert _dziecko(root, "Naglowek").findtext(f"{_NS}CelZlozenia") == "2"


def test_plik_za_miesiac_1_po_zlozonej_deklaracji_ostrzega_o_korekcie_miesiaca_3(conn, cfg, walidator):
    """Deklaracja IV kwartału (2026-12) złożona z P_38 = 230,00 zl (sama faktura z listopada 1000,00 zl + 23 %).
    Potem dopisano fakturę z października 1000,00 zl i generuje się plik za 2026-10: kwartał ma P_38 = 460,00 zl.
    Różnica 230,00 zl wobec zapisanej deklaracji musi dać ostrzeżenie o korekcie pliku za 2026-12. Przed poprawką
    plik za miesiąc 1 szedł bez słowa, więc test jest czerwony."""
    f_listopad = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/11", data="2026-11-05", pozycje=(("23", "1000.00", "230.00"),)
    )
    rv.zasilanie_sprzedaz(conn, f_listopad)
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-12", Decimal("0"))
    v7k.generuj(conn, cfg, "2026-12", data_wytworzenia=_WYTWORZENIE)
    conn.execute(
        """
        INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo)
        VALUES ('inny', 'JPK_V7K', '2026-12', '2026-12-20', 'przyjete', 'program')
        """
    )
    f_pazdziernik = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/10", data="2026-10-05", nr_ksef=None, pozycje=(("23", "1000.00", "230.00"),)
    )
    rv.zasilanie_sprzedaz(conn, f_pazdziernik)

    wynik = v7k.generuj(conn, cfg, "2026-10", data_wytworzenia=_WYTWORZENIE)

    assert wynik.z_deklaracja is False
    assert "za 2026-12" in wynik.ostrzezenie
    assert "skoryguj też plik za 2026-12" in wynik.ostrzezenie


def test_plik_za_miesiac_1_z_p39_bez_ostrzezenia_gdy_deklaracja_sie_zgadza(conn, cfg, walidator):
    """Ręcznie: deklaracja za wrzesień 2026 niesie P_62 = 100,00 zł, więc za grudzień P_39 = 100,00 zł. Sprzedaż
    października 1000,00 zł netto, VAT 230,00 zł, bez zakupów. Deklaracja za grudzień: P_38 = 230, P_48 = 100 (P_39),
    P_51 = 230 − 100 = 130, P_53 = 0. Plik za październik nie niesie P_39, więc bez poprawki liczy P_51 = 230 i fałszywie
    wzywa do korekty. Z poprawką porównanie idzie z kwartałem za grudzień z P_39 wrześniowej deklaracji: brak ostrzeżenia."""
    conn.execute(
        "INSERT INTO jpk_v7k_deklaracja (okres, z_deklaracja, sciezka_xml, p_62_do_przeniesienia) "
        "VALUES ('2026-09', 1, 'x.xml', '100.00')"
    )
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", data="2026-10-05", pozycje=(("23", "1000.00", "230.00"),)
    )
    rv.zasilanie_sprzedaz(conn, faktura_id)

    v7k.generuj(conn, cfg, "2026-12", data_wytworzenia=_WYTWORZENIE)
    assert Decimal(_wiersz(conn, "2026-12")["p_51_do_zaplaty"]) == Decimal("130")
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('inny', 'JPK_V7K', '2026-12', '2026-12-20', 'przyjete', 'program')"
    )
    conn.commit()

    wynik = v7k.generuj(conn, cfg, "2026-10", data_wytworzenia=_WYTWORZENIE)

    assert wynik.z_deklaracja is False
    assert "skoryguj też plik za 2026-12" not in wynik.ostrzezenie


def test_wysylka_z_programu_wlacza_ostrzezenie_o_korekcie_miesiaca_3(conn, cfg, walidator):
    """Ręcznie: deklaracja za grudzień zapisana z P_37 = 1000,00 zł (sprzedaż października 1000,00 zł netto).
    Plik za grudzień został wysłany z programu: wiersz `jpk_v7k_wysylka` o statusie przetworzone (v_zlozenie: przyjęte).
    Potem dopisano sprzedaż listopadową 500,00 zł netto. Plik za październik liczy P_37 = 1500,00 zł i P_38 = 345,00 zł,
    więc zapisana deklaracja jest do skorygowania. Przed poprawką tabela `zlozenie` była pusta i ostrzeżenia nie było."""
    f1 = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", data="2026-10-05", pozycje=(("23", "1000.00", "230.00"),)
    )
    rv.zasilanie_sprzedaz(conn, f1)
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-12", Decimal("0"))
    v7k.generuj(conn, cfg, "2026-12", data_wytworzenia=_WYTWORZENIE)

    conn.execute(
        "INSERT INTO jpk_v7k_wysylka (okres, tryb_autoryzacji, srodowisko, status) "
        "VALUES ('2026-12', 'dane_autoryzujace', 'prod', 'przetworzone')"
    )
    f2 = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/2", data="2026-11-05", pozycje=(("23", "500.00", "115.00"),)
    )
    rv.zasilanie_sprzedaz(conn, f2)
    conn.commit()

    wynik = v7k.generuj(conn, cfg, "2026-10", data_wytworzenia=_WYTWORZENIE)

    assert wynik.z_deklaracja is False
    assert "skoryguj też plik za 2026-12" in wynik.ostrzezenie


def test_generacja_v7k_zapisuje_plik_przez_dziennik(conn, cfg, walidator):
    """Plik JPK_V7K idzie jak V7M przez `core.plik_wyniku`: wpis `generacja_jpk_v7k` z SHA-256 i rozmiarem
    bajtów, a plik na dysku to dokładnie te bajty. Przed poprawką plik szedł przez zwykłe `write_bytes`
    i w dzienniku nie było po nim śladu, więc ten test jest czerwony bez poprawki (zero wierszy zamiast jednego)."""
    f = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", data="2026-12-05", pozycje=(("23", "1000.00", "230.00"),)
    )
    rv.zasilanie_sprzedaz(conn, f)

    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-12", Decimal("0"))
    wynik = v7k.generuj(conn, cfg, "2026-12", data_wytworzenia=_WYTWORZENIE)

    wiersze = conn.execute(
        "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'generacja_jpk_v7k'"
    ).fetchall()
    assert len(wiersze) == 1
    plik = json.loads(wiersze[0][0])["plik_wynikowy"]
    assert plik["sha256"] == hashlib.sha256(wynik.xml_bytes).hexdigest()
    assert plik["bajtow"] == len(wynik.xml_bytes)
    assert wynik.sciezka_xml.read_bytes() == wynik.xml_bytes


# --- podgląd plików V7K ---


def test_podglad_pierwszego_miesiaca_pokazuje_ewidencje_bez_deklaracji(conn, cfg):
    f = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", data="2026-10-05", pozycje=(("23", "1000.00", "230.00"),)
    )
    rv.zasilanie_sprzedaz(conn, f)
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-10", Decimal("0"))
    wynik = v7k.generuj(conn, cfg, "2026-10", data_wytworzenia=_WYTWORZENIE)

    podglad = jpk_podglad.przejrz_jpk(wynik.xml_bytes, nazwa_pliku="JPK_V7K_2026-10.xml")

    assert podglad.zgodne is True
    tekst = podglad.tekst()
    assert "zawiera tylko ewidencję" in tekst
    assert "P_38" not in tekst


def test_podglad_ostatniego_miesiaca_pokazuje_kwartal(conn, cfg):
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-12", Decimal("0"))
    wynik = v7k.generuj(conn, cfg, "2026-12", data_wytworzenia=_WYTWORZENIE)

    podglad = jpk_podglad.przejrz_jpk(wynik.xml_bytes, nazwa_pliku="JPK_V7K_2026-12.xml")

    assert "Kwartał: 4" in podglad.tekst()
    assert "VAT-7K (17)" in podglad.tekst()


def test_miesiac_kwartalnika_nie_zadaje_nadwyzki_z_poprzedniej_deklaracji(conn):
    """Kwartalnik w miesiącu 2 i 3 kwartału nie ma deklaracji za poprzedni miesiąc w programie i nie musi ją mieć:
    jego ewidencja nie niesie P_39. Dawniej `zbierz` odmawiał `jpk.brak_nadwyzki_otwarcia`, a ekran statusu padł. Kwoty
    kwartału i nadwężka deklaracji dalej liczą się w `zbierz_kwartal`."""
    _profil_vat(conn, czestotliwosc="kwartalna")
    f = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/5", data="2026-05-05", pozycje=(("23", "1000.00", "230.00"),)
    )
    rv.zasilanie_sprzedaz(conn, f)

    maj = jpk_dane.zbierz(conn, "2026-05")
    assert maj.p_39_nadwyzka_z_poprzedniej is None
    assert maj.p_39_powod != ""
    assert len(maj.sprzedaz) == 1
    czerwiec = jpk_dane.zbierz(conn, "2026-06")
    assert czerwiec.p_39_nadwyzka_z_poprzedniej is None
    assert czerwiec.p_39_powod != ""


def test_podglad_kwartalny_nie_porownuje_p_z_ewidencja_miesiaca(conn, cfg):
    """Faktura z października: netto 1000,00 zł i VAT 230,00 zł (23%). Plik za
    grudzień niesie deklarację za cały kwartał, więc ręcznie: P_19 = 1000,
    P_20 = 230, P_37 = 1000, P_38 = 230. Ewidencja samego grudnia jest pusta,
    więc porównanie P_19 z K_19 tego miesiąca dawałoby fałszywe rozbieżności
    („daje 0 zł"). Bez poprawki P_19 i P_20 mają zgodne=False, test jest czerwony."""
    f = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/10", data="2026-10-05", pozycje=(("23", "1000.00", "230.00"),)
    )
    rv.zasilanie_sprzedaz(conn, f)
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-12", Decimal("0"))
    wynik = v7k.generuj(conn, cfg, "2026-12", data_wytworzenia=_WYTWORZENIE)

    podglad = jpk_podglad.przejrz_jpk(wynik.xml_bytes, nazwa_pliku="JPK_V7K_2026-12.xml")

    assert podglad.zgodne is True, podglad.rozbieznosci
    pola = {p.kod: p for p in podglad.deklaracja}
    assert pola["P_19"].wartosc == "1000"
    assert pola["P_19"].zgodne is None
    assert pola["P_20"].wartosc == "230"
    assert pola["P_20"].zgodne is None
    assert pola["P_37"].wartosc == "1000"
    assert pola["P_37"].zgodne is True
    assert pola["P_38"].wartosc == "230"
    assert pola["P_38"].zgodne is True
    assert podglad.kontrola_kwartalna is not None
    assert podglad.kontrola_kwartalna in podglad.tekst()


def test_plik_bez_deklaracji_nie_v7k_zostaje_odmowa(conn, cfg):
    """Plik bez Deklaracji przechodzi tylko z kodem systemowym JPK_V7K (3)
    (miesiące 1 i 2 kwartału); ten sam kształt z kodem JPK_V7M (3) — odmowa
    jak dotąd. `przejrz_jpk` czyta kod z nagłówka pliku, nie z nazwy, więc
    podmieniony jest atrybut (mutation target gałęzi V7K)."""
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-10", Decimal("0"))
    root = etree.fromstring(
        v7k.generuj(conn, cfg, "2026-10", data_wytworzenia=_WYTWORZENIE).xml_bytes
    )
    _dziecko(_dziecko(root, "Naglowek"), "KodFormularza").set("kodSystemowy", "JPK_V7M (3)")
    obcy = etree.tostring(root, xml_declaration=True, encoding="UTF-8")
    with pytest.raises(VatJpkError) as odmowa:
        jpk_podglad.przejrz_jpk(obcy, nazwa_pliku="JPK_V7M_2026-10.xml")
    assert odmowa.value.kod == "jpk.podglad_nie_jpk"


def _profil_vat(conn, *, czestotliwosc: str) -> None:
    """Kartoteka czynnego podatnika VAT o podanej częstotliwości JPK,
    od początku działalności z configu (2026-07-14) — jedno miejsce dla
    testów bramki metody."""
    from datetime import date

    from eliczydlo.podatki import profil as podatki_profil
    from tests.conftest import oznacz_podmiot

    oznacz_podmiot(conn)
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 7, 14),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk=czestotliwosc,
        metoda_kasowa=False,
        kod_urzedu_skarbowego=_KOD_URZEDU_TESTOWY,
        nazwa_urzedu="Urząd Skarbowy w Bolesławcu",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )


def test_generacja_v7k_przy_profilu_miesiecznym_odmawia(conn, cfg):
    """Bramka metody (art. 99 ust. 3 ustawy o VAT): kwartalne okresy JPK
    przysługują tylko po zawiadomieniu naczelnika, więc profil czynny
    MIESIĘCZNY oznacza odmowę generacji JPK_V7K — plik nie powstaje w
    ogóle (mutacja: brak `raise` przy `not metoda` musi tu zgorzknieć)."""
    from eliczydlo.uslugi import jpk as uslugi_jpk
    from tests.conftest import kontekst_testowy

    _profil_vat(conn, czestotliwosc="miesieczna")
    with pytest.raises(VatJpkError):
        uslugi_jpk.generuj_v7k(cfg, conn, "2026-10", kontekst=kontekst_testowy())
    assert _wiersz(conn, "2026-10") is None  # ani wiersza w rejestrze


def test_generacja_v7k_bez_profilu_obejmujacego_okres_odmawia(conn, cfg):
    """Druga gałąź tej samej bramki: profilu brak — metody nie wolno
    wybrać, więc odmowa z komunikatem o kartotece, nigdy ciche
    założenie miesięczne (reguła twarda 5)."""
    from eliczydlo.uslugi import jpk as uslugi_jpk
    from tests.conftest import kontekst_testowy, oznacz_podmiot

    # Właściciel bazy jest, tylko kartoteka VAT nie — odmowa ma mówić o
    # profilu, nie o braku właściciela.
    oznacz_podmiot(conn)

    with pytest.raises(VatJpkError) as info:
        uslugi_jpk.generuj_v7k(cfg, conn, "2026-10", kontekst=kontekst_testowy())
    assert "profil" in str(info.value).lower()
    assert _wiersz(conn, "2026-10") is None


# --- ostrzeżenie 12 miesięcy (art. 99 ust. 3a pkt 1) -----------------------


# --- przesłanki odmowy kwartalnego JPK_V7K (art. 99 ust. 3a pkt 3 i ust. 5 ustawy o VAT) ----------------


def _zal15_w_fakturze(conn, *, numer: str, data: str, netto: str) -> None:
    """Faktura sprzedaży jednej pozycji z załącznikiem nr 15 o podanej wartości netto w PLN, zapisana w rejestrze."""
    fid = _dodaj_fakture_sprzedazy(
        conn, numer=numer, data=data, pozycje=(("23", netto, str(Decimal(netto) * Decimal("0.23"))),)
    )
    conn.execute("UPDATE pozycja_faktury_sprzedazy SET zalacznik_15 = 1 WHERE faktura_id = ?", (fid,))
    rv.zasilanie_sprzedaz(conn, fid)
    conn.commit()


def test_usluga_zal15_60000_w_listopadzie_nie_wylacza_kwartalu(conn, cfg, walidator):
    """Ręcznie: usługa z zał. 15 za 60 000,00 zł netto w listopadzie 2026, czyli w drugim miesiącu kwartału
    październik–grudzień. Art. 99 ust. 3a pkt 2 dotyczy dostaw towarów, nie usług, więc zał. 15 nie wyłącza tu
    kwartału: generacja za grudzień idzie jako deklaracja kwartalna, P_37 = 60 000, P_38 = 60 000 × 23 % = 13 800.
    Przed poprawką generacja padała na nieistniejącej funkcji `kwartalne_wylaczone_dostawami_zal15`."""
    _zal15_w_fakturze(conn, numer="FV/2026/2", data="2026-11-05", netto="60000.00")

    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-12", Decimal("0"))
    wynik = v7k.generuj(conn, cfg, "2026-12", data_wytworzenia=_WYTWORZENIE)

    assert walidator.waliduj(wynik.xml_bytes).ok is True
    assert wynik.z_deklaracja is True
    pozycje = _dziecko(_dziecko(etree.fromstring(wynik.xml_bytes), "Deklaracja"), "PozycjeSzczegolowe")
    assert pozycje.findtext(f"{_NS}P_37") == "60000"
    assert pozycje.findtext(f"{_NS}P_38") == "13800"
    assert _wiersz(conn, "2026-12")["z_deklaracja"] == 1


def test_import_33a_w_oknie_kwartalu_odmawia_a_starszy_nie(conn):
    """Import z art. 33a w sierpniu 2026 (drugi kwartał lipiec–wrzesień, pierwszy miesiąc kwartału ten sam rok)
    wyłącza kwartał październik–grudzień 2026 (art. 99 ust. 3d, 4a). Import we wrześniu 2025 nie: 12 miesięcy po
    kwartale wrzesień 2025 kończy się we wrześniu 2026, więc październik 2026 jest już kwartalny."""
    from eliczydlo.bledy import PodatkiError

    def wpisz_import(okres: str, dowod: str) -> None:
        conn.execute(
            "INSERT INTO rejestr_vat_nabycie_towarow (okres, rodzaj, kod_kraju_tin, nr_kontrahenta, nazwa_kontrahenta, "
            "dowod, data_wystawienia, data_obowiazku, waluta, kwota_waluty, kurs, tabela_nbp, netto_pln, "
            "stawka_vat, podatek_pln) VALUES (?, 'IMP', NULL, 'BRAK', 'Urząd Celny', ?, ?, ?, 'PLN', '1000.00', "
            "NULL, NULL, '1000.00', '23', '230.00')",
            (okres, dowod, f"{okres}-10", f"{okres}-10"),
        )
        conn.commit()

    wpisz_import("2025-09", "MRN-STARY")
    assert v7k._wymagaj_miesiecznego_nie_kwartalnego(conn, "2026-10") is None
    wpisz_import("2026-08", "MRN-NOWY")
    with pytest.raises(PodatkiError) as blad:
        v7k._wymagaj_miesiecznego_nie_kwartalnego(conn, "2026-10")
    assert blad.value.kod == "jpk.v7k_import_33a"


def test_korekta_importu_nie_wylacza_kwartalu(conn):
    """Import z art. 33a w wrześniu 2025 jest poza oknem kwartału październik 2026 (okno zaczyna się w październiku 2025).
    Jego korekta z przyczyną w sierpniu 2026 leży w oknie, ale to wiersz z kwotą ujemną i `koryguje_id`, a nie import,
    więc kontrola go nie liczy. Przed poprawką ta korekta odmawiała jak import."""
    conn.execute(
        "INSERT INTO rejestr_vat_nabycie_towarow (okres, rodzaj, kod_kraju_tin, nr_kontrahenta, nazwa_kontrahenta, "
        "dowod, data_wystawienia, data_obowiazku, waluta, kwota_waluty, kurs, tabela_nbp, netto_pln, "
        "stawka_vat, podatek_pln) VALUES ('2025-09', 'IMP', NULL, 'BRAK', 'Urząd Celny', 'MRN-STARY', "
        "'2025-09-10', '2025-09-10', 'PLN', '1000.00', NULL, NULL, '1000.00', '23', '230.00')"
    )
    pierwotny = conn.execute("SELECT id FROM rejestr_vat_nabycie_towarow WHERE dowod = 'MRN-STARY'").fetchone()[0]
    conn.execute(
        "INSERT INTO rejestr_vat_nabycie_towarow (okres, rodzaj, kod_kraju_tin, nr_kontrahenta, nazwa_kontrahenta, "
        "dowod, data_wystawienia, data_obowiazku, waluta, kwota_waluty, kurs, tabela_nbp, netto_pln, "
        "stawka_vat, podatek_pln, koryguje_id) VALUES ('2026-08', 'IMP', NULL, 'BRAK', 'Urząd Celny', 'MRN-STARY-KOR', "
        "'2026-08-10', '2026-08-10', 'PLN', '-100.00', NULL, NULL, '-100.00', '23', '-23.00', ?)",
        (pierwotny,),
    )
    conn.commit()
    assert v7k._wymagaj_miesiecznego_nie_kwartalnego(conn, "2026-10") is None


def _profil_od(conn, *, obowiazuje_od: date, status_vat: str = "czynny") -> None:
    """Kwartalny profil od `obowiazuje_od`; do ostrzeżenia wystarczy wiersz profilu."""
    from tests.conftest import oznacz_podmiot
    from eliczydlo.podatki import profil as podatki_profil

    oznacz_podmiot(conn)
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=obowiazuje_od,
        forma_opodatkowania="liniowy",
        status_vat=status_vat,
        czestotliwosc_jpk="kwartalna", metoda_kasowa=False,
        kod_urzedu_skarbowego=_KOD_URZEDU_TESTOWY,
        nazwa_urzedu="Urząd Skarbowy w Bolesławcu",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )


def test_ostrzezenie_nie_pada_przy_rejestracji_przed_oknem_miesiecznym(conn, cfg):
    """Rejestracja w tym samym miesiącu co 12 miesięcy przed kwartałem
    (15.10.2025 wobec października 2026) leży POZA wyłączeniem: okno R..R+11
    kończy się przed kwartałem. Porównanie dzienne dałoby tu fałszywe ostrzeżenie."""
    _profil_od(conn, obowiazuje_od=date(2025, 10, 15))
    assert v7k.ostrzezenie_kwartalne(cfg, conn, "2026-10", date(2025, 10, 15)) == ""


def test_ostrzezenie_przy_rejestracji_w_oknie_12_miesiecy(conn, cfg):
    _profil_od(conn, obowiazuje_od=date(2025, 11, 1))
    tekst = v7k.ostrzezenie_kwartalne(cfg, conn, "2026-10", date(2025, 11, 1))
    assert "12 miesięcy" in tekst
    assert "2025-11-01" in tekst


def test_ostrzezenie_przy_profilu_nieczynnym_nie_zwraca_pustego_napisu(conn, cfg):
    """Profil nieczynny na początku kwartału: program nie wie, od kiedy podatnik jest
    czynny, więc ma to powiedzieć wprost. Pusty napis oznaczałby "sprawdzono, jest w porządku"."""
    _profil_od(conn, obowiazuje_od=date(2025, 1, 1), status_vat="niezarejestrowany")
    tekst = v7k.ostrzezenie_kwartalne(cfg, conn, "2026-10", date(2025, 1, 1))
    assert tekst != ""
    assert "niezarejestrowany" in tekst


def test_ostrzezenie_bez_profilu_mowi_o_profilu(conn, cfg):
    tekst = v7k.ostrzezenie_kwartalne(cfg, conn, "2026-10", date(2025, 1, 1))
    assert "żadna kartoteka VAT nie obejmuje dnia 2026-10-01" in tekst
    assert "Uzupełnij profil" in tekst


def test_korekta_v7k_w_czasie_kontroli_odmawia_bez_pliku(conn, cfg):
    """Generator JPK_V7K wywołuje blokadę z art. 81b § 1 pkt 1 (`sprawdz_korekty`, jpk/v7k.py).
    Kwartał 10–12.2026, kontrola VAT od 1.12.2026 trwa 27.12.2026, więc korekta (CelZlozenia 2)
    ma dać odmowę i nie zostawić pliku. Konfiguracja jak w `test_korekta_po_przyjetym_jpk_v7k`,
    z jednym wpisem kontroli."""
    f = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", data="2026-12-05", pozycje=(("23", "1000.00", "230.00"),)
    )
    rv.zasilanie_sprzedaz(conn, f)
    conn.execute(
        """
        INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo)
        VALUES ('inny', 'JPK_V7K', '2026-12', '2026-12-20', 'przyjete', 'program')
        """
    )
    conn.execute(
        "INSERT INTO postepowanie_podatkowe (rodzaj, organ, podatek, okres_od, okres_do, data_wszczecia) "
        "VALUES ('kontrola', 'Urząd Skarbowy testowy', 'VAT', '2026-10', '2026-12', '2026-12-01')"
    )
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-12", Decimal("0"))

    with pytest.raises(PodatkiError) as blad:
        v7k.generuj(conn, cfg, "2026-12", data_wytworzenia=_WYTWORZENIE, uzasadnienie="Pominięta faktura")
    assert blad.value.kod == "podatki.korekta_zawieszona_postepowaniem"
    katalog = cfg.sciezka("biezace") / "2026" / "jpk"
    assert not (katalog / "JPK_V7K_2026-12_korekta.xml").exists()


def _sprzedaz_w_miesiacu(conn, *, numer: str, data: str, brutto: str, netto: str) -> None:
    """Faktura sprzedaży z jedną pozycją 23 %: brutto (netto + VAT) wchodzi do limitu roku."""
    vat = str(Decimal(brutto) - Decimal(netto))
    fid = _dodaj_fakture_sprzedazy(conn, numer=numer, data=data, pozycje=(("23", netto, vat),))
    rv.zasilanie_sprzedaz(conn, fid)


def test_sprzedaz_roku_powyzej_limitu_w_drugim_miesiacu_kwartalu_odmawia_v7k(conn, cfg):
    """Ręcznie: sprzedaż z VAT od stycznia do listopada 2026 to 9 000 000,00 zł, a limit to 2 000 000 euro × 4,2000
    = 8 400 000 zł. 9 000 000 > 8 400 000, więc kwartał październik–grudzień jest miesięczny (art. 99 ust. 5 pkt 1).
    Przed poprawką generacja sz ła dalej, bo odmowa sprawdzała tylko rok poprzedni."""
    _sprzedaz_w_miesiacu(conn, numer="FV/2026/1", data="2026-11-05", brutto="9000000.00", netto="7317073.17")
    with pytest.raises(PodatkiError) as blad:
        v7k.generuj(conn, cfg, "2026-10")
    assert blad.value.kod == "jpk.v7k_sprzedaz_roku_powyzej_limitu"
    assert _wiersz(conn, "2026-10") is None


def test_sprzedaz_roku_rowna_limitowi_nie_odmawia(conn):
    """Ręcznie: 8 400 000,00 zł brutto do końca listopada 2026 to dokładnie limit 8 400 000 zł. Przepis mówi
    „nie przekroczyła”, więc kwartał zostaje kwartalny."""
    _sprzedaz_w_miesiacu(conn, numer="FV/2026/2", data="2026-11-05", brutto="8400000.00", netto="6829268.29")
    v7k._wymagaj_sprzedazy_roku_w_limicie(conn, "2026-10")


def test_przekroczenie_w_trzecim_miesiacu_kwartalu_przenosi_zmiane_na_nastepny(conn):
    """Ręcznie: 9 000 000,00 zł we wrześniu 2026 (trzeci miesiąc lipiec–wrzesień). Ust. 5 pkt 2: deklaracje miesięczne
    zaczynają się od kwartału po przekroczeniu, czyli od października. Lipiec–wrzesień zostaje kwartalny (suma do sierpnia
    0 zł), a październik–grudzień odmawia (suma do listopada 9 000 000 zł)."""
    _sprzedaz_w_miesiacu(conn, numer="FV/2026/3", data="2026-09-05", brutto="9000000.00", netto="7317073.17")
    v7k._wymagaj_sprzedazy_roku_w_limicie(conn, "2026-07")
    with pytest.raises(PodatkiError) as blad:
        v7k._wymagaj_sprzedazy_roku_w_limicie(conn, "2026-10")
    assert blad.value.kod == "jpk.v7k_sprzedaz_roku_powyzej_limitu"


def test_sprzedaz_roku_bez_potwierdzonego_kursu_odmawia_nie_zgaduje(conn):
    """Bez kursu roku 2026 program nie wie, czy 9 000 000 zł przekracza limit, więc odmawia z komunikatem o kursie."""
    _sprzedaz_w_miesiacu(conn, numer="FV/2026/4", data="2026-11-05", brutto="9000000.00", netto="7317073.17")
    conn.execute("DELETE FROM maly_podatnik_kurs WHERE rok = 2026")
    with pytest.raises(PodatkiError) as blad:
        v7k._wymagaj_sprzedazy_roku_w_limicie(conn, "2026-10")
    assert blad.value.kod == "podatki.maly_podatnik_brak_kursu"


def test_zerowa_sprzedaz_roku_nie_wymaga_kursu(conn):
    conn.execute("DELETE FROM maly_podatnik_kurs WHERE rok = 2026")
    v7k._wymagaj_sprzedazy_roku_w_limicie(conn, "2026-10")


def test_wykluczenie_instrumentem_platniczym_cytuje_ust_3a_pkt_4_i_3e():
    """Naruszenie obowiązku z art. 19a Prawa przedsiębiorców to wyłączenie z art. 99 ust. 3a pkt 4 i ust. 3e VAT.
    Ust. 4b to odwrotność: po naruszeniu wolno wrócić do kwartału po 6 miesiącach. Przed poprawką zdanie
    o wyłączeniach cytowało ust. 4b."""
    assert "art. 99 ust. 3a pkt 4 i ust. 3e" in v7k.WYKLUCZENIA_KWARTALNE
    assert "ust. 4b" not in v7k.WYKLUCZENIA_KWARTALNE


def test_mpp_czytane_raz_na_miesiac_i_raz_na_kwartal(conn, tmp_path, monkeypatch):
    """Przelew MPP z przydziałem na dwie faktury zakupu w styczniu 2027: `/VAT/8050,00` = 4 600,00 + 3 450,00,
    więc każda faktura dostaje swój VAT. Historia zapłat ma być czytana raz na liczenie miesiąca i raz na kwartał,
    a nie osobno dla zapłaty bezpośredniej, przydziału i każdego miesiąca kwartału. Oczekiwane: 1 i 1 wywołanie."""
    f1 = _faktura_zakupu_p18a(conn, tmp_path, nr="SM-1", brutto="24600.00", vat="4600.00", p18a="1")
    f2 = _faktura_zakupu_p18a(conn, tmp_path, nr="SM-2", brutto="18450.00", vat="3450.00", p18a="1")
    # Rachunek własny PL0 w PLN musi być w kartotece, inaczej rozdział odmawia (jak w test_bank_rozdzial_zakupu).
    conn.execute(
        "INSERT INTO rachunek_bankowy (wlasciciel_typ, wlasciciel_nip, wlasciciel_nazwa, iban, nazwa_banku, "
        "waluta, zrodlo, aktywny, domyslny) VALUES ('wlasny', NULL, 'Testowa firma', 'PL0', NULL, 'PLN', 'recznie', 1, 0)"
    )
    conn.commit()
    pozycja = _wydatek(conn, kwota="-43050.00", data="2027-01-05", opis="PRZELEW /VAT/8050,00")
    dop.rozdziel_zaplate_zakupu(
        conn, pozycja, przydzialy=[(f1, Decimal("24600.00")), (f2, Decimal("18450.00"))]
    )

    wywolania: list[int] = []
    oryginalna = jpk_dane._przydzialy_mpp

    def licznik(polaczenie):
        wywolania.append(1)
        return oryginalna(polaczenie)

    monkeypatch.setattr(jpk_dane, "_przydzialy_mpp", licznik)

    miesiac = jpk_dane.zbierz(conn, "2027-01")
    assert len(wywolania) == 1
    oczekiwane = [(f1, Decimal("4600.00")), (f2, Decimal("3450.00"))]
    assert [(z.faktura_zakupu_id, z.vat_mpp) for z in miesiac.zaplacone_mpp] == oczekiwane

    wywolania.clear()
    kwartal = jpk_dane.zbierz_kwartal(conn, "2027-03")
    assert len(wywolania) == 1
    assert [(z.faktura_zakupu_id, z.vat_mpp) for z in kwartal.kwartal_dane.zaplacone_mpp] == oczekiwane
    assert kwartal.kwartal_dane.zakupy_bez_znacznika_mpp == ()


def test_dwie_korekty_tego_samego_okresu_w_jednej_transakcji_dostaja_osobne_pliki(conn, cfg, walidator):
    """Dwie korekty JPK_V7K za ten sam kwartał w jednej transakcji: osobne pliki `_korekta` i `_korekta2`
    z własną treścią. Zapis pierwszej czeka w `plik_oczekujacy`, więc druga nie może wziąć tej samej nazwy.
    Na starym kodzie obie dostają `_korekta`, a druga kasuje bajty pierwszej."""
    f = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", data="2026-12-05", pozycje=(("23", "1000.00", "230.00"),)
    )
    rv.zasilanie_sprzedaz(conn, f)
    conn.execute(
        """
        INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo)
        VALUES ('inny', 'JPK_V7K', '2026-12', '2026-12-20', 'przyjete', 'program')
        """
    )
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-12", Decimal("0"))
    with transakcja(conn):
        pierwsza = v7k.generuj(conn, cfg, "2026-12", data_wytworzenia=_WYTWORZENIE, uzasadnienie="Pominięta faktura")
        f_druga = _dodaj_fakture_sprzedazy(
            conn, numer="FV/2026/2", data="2026-12-06", pozycje=(("23", "500.00", "115.00"),)
        )
        rv.zasilanie_sprzedaz(conn, f_druga)
        druga = v7k.generuj(conn, cfg, "2026-12", data_wytworzenia=_WYTWORZENIE, uzasadnienie="Druga korekta")
    assert pierwsza.sciezka_xml.name == "JPK_V7K_2026-12_korekta.xml"
    assert druga.sciezka_xml.name == "JPK_V7K_2026-12_korekta2.xml"
    assert pierwsza.sciezka_xml.read_bytes() == pierwsza.xml_bytes
    assert druga.sciezka_xml.read_bytes() == druga.xml_bytes
    assert pierwsza.xml_bytes != druga.xml_bytes
