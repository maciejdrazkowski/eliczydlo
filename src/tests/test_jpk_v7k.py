"""Testy `jpk.v7k` — generator JPK_V7K(3): kwartalna deklaracja VAT z
miesięczną ewidencją (schemat MF z CRD 2025/12/19/14089, art. 99 ust. 2 i 3
ustawy o VAT).

Każdy test waliduje XML wobec PRAWDZIWEJ schemy MF (`JPK_V7K(3)_schemat.xsd`,
nie mock) — plik niewalidujący się nie wychodzi z generatora, więc bieg XSD
jest tu jednocześnie dowodem zgodności z wzorem urzędu. Kwoty oczekiwane
liczone są RĘCZNIE w komentarzach, niezależnie od `jpk.dane`."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from lxml import etree

from eliczydlo.jpk.dane import zapisz_nadwyzke_otwarcia as _zapisz_nadwyzke_otwarcia_testu
from eliczydlo.bledy import KonfiguracjaError, PodatkiError, VatJpkError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.jpk import podglad as jpk_podglad
from eliczydlo.jpk import v7k
from eliczydlo.rejestr_vat import model as rv
from tests.conftest import REPO_ROOT
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy, _dodaj_fakture_zakupu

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

    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-12", Decimal("0"))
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

    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-12", Decimal("0"))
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


def test_ostrzezenie_nie_pada_przy_rejestracji_przed_oknem_miesiecznym(conn):
    """Rejestracja w tym samym miesiącu co 12 miesięcy przed kwartałem
    (15.10.2025 wobec października 2026) leży POZA wyłączeniem: okno R..R+11
    kończy się przed kwartałem. Porównanie dzienne dałoby tu fałszywe ostrzeżenie."""
    _profil_od(conn, obowiazuje_od=date(2025, 10, 15))
    assert v7k.ostrzezenie_kwartalne(conn, "2026-10", date(2025, 10, 15)) == ""


def test_ostrzezenie_przy_rejestracji_w_oknie_12_miesiecy(conn):
    _profil_od(conn, obowiazuje_od=date(2025, 11, 1))
    tekst = v7k.ostrzezenie_kwartalne(conn, "2026-10", date(2025, 11, 1))
    assert "12 miesięcy" in tekst
    assert "2025-11-01" in tekst


def test_ostrzezenie_przy_profilu_nieczynnym_nie_zwraca_pustego_napisu(conn):
    """Profil nieczynny na początku kwartału: program nie wie, od kiedy podatnik jest
    czynny, więc ma to powiedzieć wprost. Pusty napis oznaczałby "sprawdzono, jest w porządku"."""
    _profil_od(conn, obowiazuje_od=date(2025, 1, 1), status_vat="niezarejestrowany")
    tekst = v7k.ostrzezenie_kwartalne(conn, "2026-10", date(2025, 1, 1))
    assert tekst != ""
    assert "niezarejestrowany" in tekst


def test_ostrzezenie_bez_profilu_mowi_o_profilu(conn):
    tekst = v7k.ostrzezenie_kwartalne(conn, "2026-10", date(2025, 1, 1))
    assert "żaden profil" in tekst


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
