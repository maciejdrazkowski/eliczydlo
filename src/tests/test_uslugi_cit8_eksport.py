"""CIT-8 end-to-end: baza spółki za 2026 r. -> eksport XML -> zgodność z zestawieniem.

Liczby ręcznie: sprzedaż netto 100 000 zł, koszt netto 60 000 zł, dochód 40 000 zł,
podatek 9% (mały podatnik, stawka z kartoteki) = 3 600 zł, zaliczek zero, brak strat.
Wartości w XML muszą być tymi liczbami, a wiersze zestawienia (CSV) muszą mówić to samo."""

from __future__ import annotations

import dataclasses
import hashlib
import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from lxml import etree

from eliczydlo.bledy import KonfiguracjaError, PodatkiError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.ksiegi import osoba
from eliczydlo.podatki import cit8_odpowiedzi, wplaty
from eliczydlo.podatki.wzory_cit8 import wzor_dla_roku
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import cit8 as uslugi_cit8
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from eliczydlo.zlozenia import model as zlozenia_model
from eliczydlo.uslugi.ksiegi import PozycjaBilansuOtwarcia, PozycjaDekretu
from tests.conftest import NIP_TESTOWY, kontekst_testowy, potwierdz_stawke_cit_testowo

_START = date(2026, 1, 1)
_KONIEC = date(2026, 12, 31)
_ADRES = {
    "siedziba_wojewodztwo": "mazowieckie",
    "siedziba_powiat": "warszawski",
    "siedziba_gmina": "Warszawa",
    "siedziba_miejscowosc": "Warszawa",
    "siedziba_kod_pocztowy": "00-001",
    "siedziba_ulica": "Przykładowa",
    "siedziba_nr_domu": "1",
    "siedziba_nr_lokalu": "",
}
_ODPOWIEDZI_NIE = {pole: "2" for pole in cit8_odpowiedzi.POLA_WYMAGANE_DO_EKSPORTU}
_ODPOWIEDZI_NIE.update({"blok_wolne": "1", "blok_doliczenia": "1", "blok_1994": "1"})


def _cfg(katalog: Path, *, adres: dict[str, str] | None = None):
    cfg = core_config.wczytaj(katalog)
    firma = {k: v for k, v in cfg.dane_surowe["firma"].items() if not k.startswith("siedziba_")}
    firma.update(_ADRES if adres is None else adres)
    jpk = {**cfg.dane_surowe.get("jpk", {}), "kod_urzedu_skarbowego": "1471"}
    return dataclasses.replace(cfg, dane_surowe={**cfg.dane_surowe, "firma": firma, "jpk": jpk})


def _zaloz_spolke_2026(
    tmp_path: Path,
    status_podatnika: str,
    *,
    start: date = _START,
    koniec: date = _KONIEC,
    uchwala: date = date(2025, 12, 15),
):
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=start,
        forma_prawna="sp_zoo",
    )
    conn = db.polacz(wynik.sciezka_bazy)
    kontekst = kontekst_testowy("przygotowanie ksiąg")
    okres_id = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa=str(koniec.year), data_od=start, data_do=koniec
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=start)
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=start)
    uslugi_ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst_testowy("polityka rachunkowości"),
        obowiazuje_od=start,
        uchwala_data=uchwala,
        uchwala_oznaczenie="Uchwała nr 1/2026 Zgromadzenia Wspólników",
        zalacznik_sprawozdania="5",
        wariant_rzis="porownawczy",
        odroczony_podatek="pominiety",
        amortyzacja_bilansowa="wlasna",
        prog_istotnosci_rmk=Decimal("500.00"),
        leasing="podatkowy",
        rachunek_przeplywow="pominiety",
    )
    uslugi_ksiegi.wprowadz_bilans_otwarcia(
        conn,
        kontekst=kontekst,
        okres_id=okres_id,
        pozycje=[
            PozycjaBilansuOtwarcia(konto_numer="130", strona="Wn", kwota=Decimal("20000.00")),
            PozycjaBilansuOtwarcia(konto_numer="800", strona="Ma", kwota=Decimal("20000.00")),
        ],
    )
    uslugi_ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst,
        data_operacji=date(2026, 3, 10),
        data_zaksiegowania=date(2026, 3, 10),
        opis="Sprzedaż usługi netto 100 000 zł",
        pozycje=[
            PozycjaDekretu(konto_numer="200", strona="Wn", kwota=Decimal("123000.00")),
            PozycjaDekretu(konto_numer="700", strona="Ma", kwota=Decimal("100000.00")),
            PozycjaDekretu(konto_numer="221", strona="Ma", kwota=Decimal("23000.00")),
        ],
    )
    uslugi_ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst,
        data_operacji=date(2026, 4, 5),
        data_zaksiegowania=date(2026, 4, 5),
        opis="Koszt usługi obcej netto 60 000 zł",
        pozycje=[
            PozycjaDekretu(konto_numer="402", strona="Wn", kwota=Decimal("60000.00")),
            PozycjaDekretu(konto_numer="210", strona="Ma", kwota=Decimal("60000.00")),
        ],
    )
    uslugi_cit.ustal_profil(
        conn,
        kontekst=kontekst_testowy("kartoteka CIT"),
        obowiazuje_od=start,
        status_podatnika=status_podatnika,
        czestotliwosc_zaliczek="miesieczna",
        podstawa="przychód 2026 poniżej limitu — protokół ZW nr 3/2026",
    )
    potwierdz_stawke_cit_testowo(conn, okres_id)
    for pole, wartosc in _ODPOWIEDZI_NIE.items():
        uslugi_cit8.odpowiedz(
            _cfg(tmp_path / "spolka"),
            conn,
            kontekst=kontekst_testowy("odpowiedź CIT-8"),
            rok=2026,
            pole=pole,
            wartosc=wartosc,
        )
    return conn, tmp_path / "spolka"


@pytest.fixture
def spolka_2026(tmp_path: Path):
    conn, katalog = _zaloz_spolke_2026(tmp_path, "maly")
    yield conn, katalog
    conn.close()


@pytest.fixture
def spolka_lipiec_2025(tmp_path: Path):
    conn, katalog = _zaloz_spolke_2026(
        tmp_path, "maly", start=date(2025, 7, 1), koniec=date(2026, 6, 30), uchwala=date(2025, 6, 20)
    )
    yield conn, katalog
    conn.close()


def _pozycja(xml: bytes, nazwa: str) -> str | None:
    root = etree.fromstring(xml)
    ns = {"d": wzor_dla_roku(2026).przestrzen_nazw}
    wynik = root.xpath(f"//d:PozycjeSzczegolowe/d:{nazwa}", namespaces=ns)
    return wynik[0].text if wynik else None


def test_eksport_zapisuje_xml_z_liczbami_ksiag_i_zgodny_z_zestawieniem(spolka_2026):
    conn, katalog = spolka_2026
    cfg = _cfg(katalog)
    wynik = uslugi_cit8.eksport(cfg, conn, kontekst=kontekst_testowy("eksport CIT-8"), rok=2026)

    xml = wynik.sciezka.read_bytes()
    assert hashlib.sha256(xml).hexdigest() == wynik.sha256
    assert wynik.podatek == Decimal("3600.00")
    assert wynik.dochod == Decimal("40000.00")
    assert not wynik.zalacznik_cit8o
    # Liczby w pliku = liczby z ksiąg (dochód 40 000 zł, stawka 9%, podatek 3 600 zł).
    assert _pozycja(xml, "P_79") == "40000.00"
    assert _pozycja(xml, "P_140") == "40000"  # typ TKwotaCNieujemna: pełne złote
    assert _pozycja(xml, "P_142_2") == "1"
    assert _pozycja(xml, "P_144") == "3600.00"
    assert _pozycja(xml, "P_139") is None
    assert _pozycja(xml, "P_146") == "3600.00"
    assert _pozycja(xml, "P_259") == "3600"  # typ TKwotaCNieujemna: pełne złote
    # Zestawienie (CSV) mówi to samo co XML.
    zestawienie = {pozycja: kwota for pozycja, _tytul, kwota in wynik.wiersze}
    assert zestawienie["PODATEK"] == "3600.00"
    assert zestawienie["DO_ZAPLATY"] == "3600.00"
    # Eksport zostaje w dzienniku zdarzeń.
    wpisy = conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'cit8_eksport'"
    ).fetchone()[0]
    assert wpisy == 1


def test_korzystanie_ze_zwolnienia_z_zaliczek_zapisuje_p_26_1(spolka_2026):
    # Odpowiedź „korzysta” (art. 25 ust. 11–16) zapisuje P_26 = 1 w XML. Podatek ręcznie jak wyżej: 40 000 zł × 9 % = 3 600 zł.
    conn, katalog = spolka_2026
    uslugi_cit8.odpowiedz(
        _cfg(katalog),
        conn,
        kontekst=kontekst_testowy("odpowiedź CIT-8"),
        rok=2026,
        pole="P_26_korzysta",
        wartosc="1",
    )
    wynik = uslugi_cit8.eksport(_cfg(katalog), conn, kontekst=kontekst_testowy("eksport CIT-8"), rok=2026)
    assert _pozycja(wynik.sciezka.read_bytes(), "P_26") == "1"
    assert wynik.podatek == Decimal("3600.00")


def test_brak_odpowiedzi_odmawia_bez_pliku(spolka_2026):
    conn, katalog = spolka_2026
    conn.execute("DELETE FROM cit8_odpowiedz WHERE rok = 2026 AND pole = 'P_315'")
    conn.commit()
    with pytest.raises(PodatkiError) as blad:
        uslugi_cit8.eksport(_cfg(katalog), conn, kontekst=kontekst_testowy("eksport"), rok=2026)
    assert blad.value.kod == "podatki.cit8_brak_odpowiedzi"
    assert "P_315" in str(blad.value)
    assert not (katalog / "dane" / "eksport" / "2026-cit8.xml").exists()


def test_brak_pola_adresu_odmawia_z_lista_kluczy(spolka_2026):
    conn, katalog = spolka_2026
    adres = {k: v for k, v in _ADRES.items() if k != "siedziba_gmina"}
    with pytest.raises(KonfiguracjaError) as blad:
        uslugi_cit8.eksport(_cfg(katalog, adres=adres), conn, kontekst=kontekst_testowy("eksport"), rok=2026)
    assert blad.value.kod == "konfiguracja.firma_siedziba"
    assert "siedziba_gmina" in str(blad.value)


def test_odmowa_nie_zostawia_wpisu_w_dzienniku(spolka_2026):
    conn, katalog = spolka_2026
    with pytest.raises(PodatkiError):
        uslugi_cit8.eksport(_cfg(katalog), conn, kontekst=kontekst_testowy("eksport"), rok=2025)
    wpisy = conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'cit8_eksport'"
    ).fetchone()[0]
    assert wpisy == 0


def test_eksport_z_odliczeniem_straty_z_2025_przechodzi_xsd_z_zalacznikiem(spolka_2026):
    # Liczby ręcznie: dochód 2026 r. 40 000 zł. Strata z 2025 r. 30 000 zł wpisana ręcznie; w 2026 r.
    # odliczenie 50% straty = 15 000 zł (art. 7 ust. 5 pkt 1). Podstawa 40 000 - 15 000 = 25 000 zł,
    # podatek 9% = 2 250 zł. Załącznik CIT-8/O powstaje, bo odliczenie jest w roku.
    conn, katalog = spolka_2026
    cfg = _cfg(katalog)
    uslugi_cit8.zapisz_strate(
        cfg, conn, kontekst=kontekst_testowy("strata CIT z 2025"), rok_powstania=2025, kwota_tekst="30000,00"
    )
    uslugi_cit8.odlicz_strate(
        cfg,
        conn,
        kontekst=kontekst_testowy("odliczenie straty CIT"),
        rok_powstania=2025,
        rok=2026,
        kwota_tekst="15000,00",
        jednorazowe=False,
    )
    wynik = uslugi_cit8.eksport(cfg, conn, kontekst=kontekst_testowy("eksport CIT-8"), rok=2026)

    assert wynik.zalacznik_cit8o
    assert wynik.odliczenie_straty == Decimal("15000.00")
    assert wynik.podstawa == Decimal("25000.00")
    assert wynik.podatek == Decimal("2250.00")
    # Termin z art. 27 ust. 1 CIT: koniec trzeciego miesiąca po roku 2026.
    assert wynik.termin == date(2027, 3, 31)
    xml = wynik.sciezka.read_bytes()
    assert _pozycja(xml, "P_109") == "15000.00"
    assert _pozycja(xml, "P_113") == "15000.00"
    assert _pozycja(xml, "P_146") == "2250.00"


class _DzisPoKoncuRoku(date):
    """Eksport bierze „dziś” z `date.today()`; strata z roku zapisuje się dopiero po końcu okresu."""

    @classmethod
    def today(cls) -> _DzisPoKoncuRoku:
        return cls(2027, 1, 5)


def test_eksport_po_koncu_roku_zapisuje_strate_w_tabeli_strat(spolka_2026, monkeypatch):
    """Liczby ręcznie: sprzedaż netto 100 000 zł, koszty 60 000 zł + 100 000 zł, dochód −60 000 zł.

    Eksport 5.01.2027 r. zapisuje stratę 60 000 zł (6 000 000 gr) jako `zamkniety_rok`, bo okres 2026
    się skończył."""
    conn, katalog = spolka_2026
    cfg = _cfg(katalog)
    uslugi_ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst_testowy("koszt dodatkowy"),
        data_operacji=date(2026, 5, 5),
        data_zaksiegowania=date(2026, 5, 5),
        opis="Koszt usługi obcej netto 100 000 zł",
        pozycje=[
            PozycjaDekretu(konto_numer="402", strona="Wn", kwota=Decimal("100000.00")),
            PozycjaDekretu(konto_numer="210", strona="Ma", kwota=Decimal("100000.00")),
        ],
    )
    monkeypatch.setattr(uslugi_cit8, "date", _DzisPoKoncuRoku)

    wynik = uslugi_cit8.eksport(cfg, conn, kontekst=kontekst_testowy("eksport CIT-8"), rok=2026)

    assert wynik.dochod == Decimal("-60000.00")
    # `fetchall()` zwraca `sqlite3.Row`, które nie są równe krotkom: wiersze zamieniamy na krotki.
    wiersze = conn.execute("SELECT rok_powstania, kwota_grosze, zrodlo FROM cit_strata").fetchall()
    assert [tuple(w) for w in wiersze] == [(2026, 6000000, "zamkniety_rok")]
    # Dochód ujemny idzie w pozycje straty 81, 87, 115 i 132 (po 60 000 zł), a pozycji 79 (dochód) nie ma.
    xml = wynik.sciezka.read_bytes()
    assert _pozycja(xml, "P_79") is None
    assert _pozycja(xml, "P_81") == "60000.00"
    assert _pozycja(xml, "P_87") == "60000.00"
    assert _pozycja(xml, "P_115") == "60000.00"
    assert _pozycja(xml, "P_132") == "60000.00"


def _zalacznik(xml: bytes, nazwa: str) -> str | None:
    root = etree.fromstring(xml)
    ns = {"c": wzor_dla_roku(2026).przestrzen_nazw_cit8o}
    wynik = root.xpath(f"//c:Zalacznik_CIT-8_O/c:PozycjeSzczegolowe/c:{nazwa}", namespaces=ns)
    return wynik[0].text if wynik else None


def test_zalacznik_cit8o_niesie_kazda_kolumne_straty_wlasna_kwota(spolka_2026):
    # Liczby ręcznie: strata z 2024 r. 30 000 zł. W 2025 r. odliczono 15 000 zł (50%, art. 7 ust. 5 pkt 1),
    # w 2026 r. kolejne 10 000 zł (50% straty to 15 000 zł, zostaje 15 000 zł). Dochód 2026 r. 40 000 zł,
    # podstawa 40 000 - 10 000 = 30 000 zł, podatek 9% = 2 700 zł.
    # Załącznik CIT-8/O w 2026 r.: rok 2024 (poz. 120), poniesiona 30 000,00 (poz. 121), odliczona w latach
    # wcześniejszych 15 000,00 (poz. 122), do odliczenia 10 000,00 (poz. 123); poz. 140 i 159 po 10 000,00.
    conn, katalog = spolka_2026
    cfg = _cfg(katalog)
    uslugi_cit8.zapisz_strate(
        cfg, conn, kontekst=kontekst_testowy("strata CIT z 2024"), rok_powstania=2024, kwota_tekst="30000,00"
    )
    uslugi_cit8.odlicz_strate(
        cfg,
        conn,
        kontekst=kontekst_testowy("odliczenie straty CIT"),
        rok_powstania=2024,
        rok=2025,
        kwota_tekst="15000,00",
        jednorazowe=False,
    )
    uslugi_cit8.odlicz_strate(
        cfg,
        conn,
        kontekst=kontekst_testowy("odliczenie straty CIT"),
        rok_powstania=2024,
        rok=2026,
        kwota_tekst="10000,00",
        jednorazowe=False,
    )
    wynik = uslugi_cit8.eksport(cfg, conn, kontekst=kontekst_testowy("eksport CIT-8"), rok=2026)

    xml = wynik.sciezka.read_bytes()
    assert wynik.zalacznik_cit8o
    ns = {"c": wzor_dla_roku(2026).przestrzen_nazw_cit8o}
    assert etree.fromstring(xml).xpath("//c:Zalacznik_CIT-8_O", namespaces=ns)
    assert wynik.odliczenie_straty == Decimal("10000.00")
    assert wynik.podatek == Decimal("2700.00")
    assert _pozycja(xml, "P_109") == "10000.00"
    assert _pozycja(xml, "P_146") == "2700.00"
    assert _zalacznik(xml, "P_120") == "2024"
    assert _zalacznik(xml, "P_121") == "30000.00"
    assert _zalacznik(xml, "P_122") == "15000.00"
    assert _zalacznik(xml, "P_123") == "10000.00"
    assert _zalacznik(xml, "P_140") == "10000.00"
    assert _zalacznik(xml, "P_159") == "10000.00"


def _zaliczka_cit(conn, *, okres: str, kwota: str) -> None:
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_ZALICZKA_CIT,
        data_wplaty=date(2026, 4, 20),
        okres=okres,
        kwota=Decimal(kwota),
    )


def test_zaliczka_cit_nizsza_od_podatku_zostaje_do_zaplaty(spolka_2026):
    # Liczby ręcznie: podatek 9% z 40 000 zł = 3 600 zł. Zaliczka za marzec 2026 r. 3 000 zł: do zapłaty
    # 3 600 - 3 000 = 600 zł (poz. 259), nadpłaty nie ma. Poz. 250 (suma wpłat) = 3 000 zł.
    conn, katalog = spolka_2026
    _zaliczka_cit(conn, okres="2026-03", kwota="3000.00")
    wynik = uslugi_cit8.eksport(_cfg(katalog), conn, kontekst=kontekst_testowy("eksport CIT-8"), rok=2026)

    xml = wynik.sciezka.read_bytes()
    assert wynik.zaliczki == Decimal("3000.00")
    assert wynik.do_zaplaty == Decimal("600.00")
    assert wynik.nadplata == Decimal("0")
    assert _pozycja(xml, "P_250") == "3000"
    assert _pozycja(xml, "P_259") == "600"
    assert _pozycja(xml, "P_260") is None
    zestawienie = {pozycja: kwota for pozycja, _tytul, kwota in wynik.wiersze}
    assert zestawienie["ZALICZKI"] == "3000.00"
    assert zestawienie["DO_ZAPLATY"] == "600.00"
    assert zestawienie["NADPLATA"] == "0.00"


def test_zaliczka_cit_wyzsza_od_podatku_daje_nadplate(spolka_2026):
    # Liczby ręcznie: podatek 3 600 zł, zaliczki wpłacone 5 000 zł: nadpłata 5 000 - 3 600 = 1 400 zł (poz. 260),
    # do zapłaty zero, poz. 259 pusta. Poz. 250 = 5 000 zł.
    conn, katalog = spolka_2026
    _zaliczka_cit(conn, okres="2026-03", kwota="5000.00")
    wynik = uslugi_cit8.eksport(_cfg(katalog), conn, kontekst=kontekst_testowy("eksport CIT-8"), rok=2026)

    xml = wynik.sciezka.read_bytes()
    assert wynik.do_zaplaty == Decimal("0")
    assert wynik.nadplata == Decimal("1400.00")
    assert _pozycja(xml, "P_250") == "5000"
    assert _pozycja(xml, "P_259") is None
    assert _pozycja(xml, "P_260") == "1400"
    zestawienie = {pozycja: kwota for pozycja, _tytul, kwota in wynik.wiersze}
    assert zestawienie["ZALICZKI"] == "5000.00"
    assert zestawienie["DO_ZAPLATY"] == "0.00"
    assert zestawienie["NADPLATA"] == "1400.00"


def test_odmowa_strata_niezgodna_z_ksiegami_nie_zostawia_pliku_ani_wpisu(spolka_2026, monkeypatch):
    # Liczby ręcznie: sprzedaż netto 100 000 zł, koszty 60 000 zł + 100 000 zł, dochód -60 000 zł.
    # Strata wpisana ręcznie 100 000 zł (10 000 000 gr) nie zgadza się z księgami (60 000 zł), więc
    # `_uzgodnij_strate_zamknietego_roku` odmawia w transakcji eksportu: nie ma pliku CIT-8, nie ma wpisu
    # `cit8_eksport`, a wiersz straty zostaje jak był.
    conn, katalog = spolka_2026
    cfg = _cfg(katalog)
    uslugi_ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst_testowy("koszt dodatkowy"),
        data_operacji=date(2026, 5, 5),
        data_zaksiegowania=date(2026, 5, 5),
        opis="Koszt usługi obcej netto 100 000 zł",
        pozycje=[
            PozycjaDekretu(konto_numer="402", strona="Wn", kwota=Decimal("100000.00")),
            PozycjaDekretu(konto_numer="210", strona="Ma", kwota=Decimal("100000.00")),
        ],
    )
    uslugi_cit8.zapisz_strate(
        cfg, conn, kontekst=kontekst_testowy("strata CIT wpisana ręcznie"), rok_powstania=2026, kwota_tekst="100000,00"
    )
    monkeypatch.setattr(uslugi_cit8, "date", _DzisPoKoncuRoku)

    with pytest.raises(PodatkiError) as blad:
        uslugi_cit8.eksport(cfg, conn, kontekst=kontekst_testowy("eksport CIT-8"), rok=2026)

    assert blad.value.kod == "podatki.cit_strata_niezgodna"
    assert not (katalog / "dane" / "eksport" / "2026-cit8.xml").exists()
    wpisy = conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'cit8_eksport'").fetchone()[0]
    assert wpisy == 0
    wiersze = conn.execute("SELECT rok_powstania, kwota_grosze, zrodlo FROM cit_strata").fetchall()
    assert [tuple(w) for w in wiersze] == [(2026, 10000000, "wpis_czlowieka")]


def test_eksport_stawka_19_proc_wpisuje_pozycje_139_142_143(tmp_path):
    # Liczby ręcznie: ten sam dochód 40 000 zł, ale spółka „pozostała” płaci 19% (art. 19 ust. 1 pkt 1).
    # Podstawa 40 000 zł idzie do poz. 139, wybór 19% do poz. 142.1, podatek 40 000 × 19% = 7 600 zł do poz. 143.
    conn, katalog = _zaloz_spolke_2026(tmp_path, "pozostaly")
    try:
        wynik = uslugi_cit8.eksport(_cfg(katalog), conn, kontekst=kontekst_testowy("eksport CIT-8"), rok=2026)
    finally:
        conn.close()

    xml = wynik.sciezka.read_bytes()
    assert wynik.podatek == Decimal("7600.00")
    assert _pozycja(xml, "P_139") == "40000"
    assert _pozycja(xml, "P_142_1") == "1"
    assert _pozycja(xml, "P_143") == "7600.00"
    assert _pozycja(xml, "P_140") is None
    assert _pozycja(xml, "P_142_2") is None
    assert _pozycja(xml, "P_144") is None
    assert _pozycja(xml, "P_146") == "7600.00"
    assert _pozycja(xml, "P_259") == "7600"


def test_drugi_eksport_bez_nadpisz_odmawia_i_nie_rusza_pliku(spolka_2026):
    # Podatek 3 600 zł jak w `test_eksport_zapisuje_xml...`. Plik za 2026 r. już jest, więc drugi eksport
    # bez zgody ma odmówić i zostawić bajty z pierwszego zapisu.
    conn, katalog = spolka_2026
    cfg = _cfg(katalog)
    pierwszy = uslugi_cit8.eksport(cfg, conn, kontekst=kontekst_testowy("eksport CIT-8"), rok=2026)
    bajty_przed = pierwszy.sciezka.read_bytes()

    with pytest.raises(PodatkiError) as blad:
        uslugi_cit8.eksport(cfg, conn, kontekst=kontekst_testowy("eksport CIT-8"), rok=2026)

    assert blad.value.kod == "podatki.cit8_plik_istnieje"
    assert pierwszy.sciezka.read_bytes() == bajty_przed
    assert conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'cit8_eksport'").fetchone()[0] == 1


def test_eksport_z_nadpisz_zastepuje_plik_i_zaznacza_to_w_dzienniku(spolka_2026):
    conn, katalog = spolka_2026
    cfg = _cfg(katalog)
    uslugi_cit8.eksport(cfg, conn, kontekst=kontekst_testowy("eksport CIT-8"), rok=2026)

    drugi = uslugi_cit8.eksport(cfg, conn, kontekst=kontekst_testowy("eksport CIT-8"), rok=2026, nadpisz=True)

    assert hashlib.sha256(drugi.sciezka.read_bytes()).hexdigest() == drugi.sha256
    wpisy = conn.execute(
        "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'cit8_eksport' ORDER BY id"
    ).fetchall()
    assert [json.loads(w[0])["nadpisano"] for w in wpisy] == [False, True]


def test_pobranie_z_cudzym_skrotem_nie_zastepuje_pliku(spolka_2026):
    # Dochód spada o 1 000 zł (100 000 − 60 000 − 1 000 = 39 000 zł), podatek 9% = 3 510 zł: treść XML się
    # zmienia, więc skrót z wydruku sprzed zmiany nie pasuje. Plik na dysku ma zostać bez zmian.
    conn, katalog = spolka_2026
    cfg = _cfg(katalog)
    pierwszy = uslugi_cit8.eksport(cfg, conn, kontekst=kontekst_testowy("eksport CIT-8"), rok=2026)
    bajty_przed = pierwszy.sciezka.read_bytes()
    uslugi_ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst_testowy("koszt dodatkowy"),
        data_operacji=date(2026, 5, 5),
        data_zaksiegowania=date(2026, 5, 5),
        opis="Koszt usługi obcej netto 1 000 zł",
        pozycje=[
            PozycjaDekretu(konto_numer="402", strona="Wn", kwota=Decimal("1000.00")),
            PozycjaDekretu(konto_numer="210", strona="Ma", kwota=Decimal("1000.00")),
        ],
    )

    with pytest.raises(PodatkiError) as blad:
        uslugi_cit8.eksport(
            cfg,
            conn,
            kontekst=kontekst_testowy("eksport CIT-8"),
            rok=2026,
            nadpisz=True,
            oczekiwany_sha256=pierwszy.sha256,
        )

    assert blad.value.kod == "podatki.cit8_dane_zmienione"
    assert pierwszy.sciezka.read_bytes() == bajty_przed
    assert conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'cit8_eksport'").fetchone()[0] == 1


def test_pobranie_z_pasujacym_skrotem_odtwarza_ten_sam_plik(spolka_2026):
    conn, katalog = spolka_2026
    cfg = _cfg(katalog)
    pierwszy = uslugi_cit8.eksport(cfg, conn, kontekst=kontekst_testowy("eksport CIT-8"), rok=2026)

    odtworzony = uslugi_cit8.eksport(
        cfg,
        conn,
        kontekst=kontekst_testowy("pobranie CIT-8"),
        rok=2026,
        nadpisz=True,
        oczekiwany_sha256=pierwszy.sha256,
    )

    assert odtworzony.sha256 == pierwszy.sha256
    assert hashlib.sha256(odtworzony.sciezka.read_bytes()).hexdigest() == pierwszy.sha256


class _DzisSierpien2026(date):
    """Zegar 10.08.2026: okres 1.07.2025–30.06.2026 już się skończył, a złożenie CIT-8 za 2025 jest odnotowane."""

    @classmethod
    def today(cls) -> _DzisSierpien2026:
        return cls(2026, 8, 10)


def _cel_zlozenia(xml: bytes) -> str:
    root = etree.fromstring(xml)
    ns = {"d": wzor_dla_roku(2026).przestrzen_nazw}
    return root.xpath("//d:Naglowek/d:CelZlozenia", namespaces=ns)[0].text


def test_ponowny_eksport_po_zlozeniu_cit8_jest_korekta(spolka_2026, monkeypatch):
    # Okres 2026 kończy się 31.12.2026, zegar stoi po końcu roku. Pierwszy XML to złożenie pierwotne (kod 1).
    # Po odnotowaniu złożenia CIT-8 za 2026 ponowny eksport to korekta (kod 2). `buduj_xml` waliduje XSD,
    # więc eksport z kodem 2 przechodzi tylko wtedy, gdy schemat go przyjmuje.
    conn, katalog = spolka_2026
    cfg = _cfg(katalog)
    monkeypatch.setattr(uslugi_cit8, "date", _DzisPoKoncuRoku)
    pierwszy = uslugi_cit8.eksport(cfg, conn, kontekst=kontekst_testowy("eksport CIT-8"), rok=2026)
    zlozenia_model.zapisz(conn, kanal="inny", rodzaj="CIT-8", zlozono="2027-03-02", okres="2026")

    # Oba eksporty piszą do tego samego pliku `RRRR-cit8.xml`, więc kod pierwszego zapisu czytamy PRZED drugim eksportem.
    cel_pierwszego_pliku = _cel_zlozenia(pierwszy.sciezka.read_bytes())
    drugi = uslugi_cit8.eksport(cfg, conn, kontekst=kontekst_testowy("eksport CIT-8"), rok=2026, nadpisz=True)

    assert cel_pierwszego_pliku == "1"
    assert _cel_zlozenia(drugi.sciezka.read_bytes()) == "2"
    assert (pierwszy.cel, drugi.cel) == ("1", "2")
    assert "Cel złożenia: pierwotne" in uslugi_cit8.wydruk_kontrolny(pierwszy)
    assert "Cel złożenia: korekta" in uslugi_cit8.wydruk_kontrolny(drugi)


def test_zlozenie_cit8_z_rokiem_poczatku_okresu_przypisuje_sie_do_okresu(spolka_lipiec_2025, monkeypatch):
    """Okres 1.07.2025–30.06.2026 ma w rejestrze złożeń rok początku 2025. Złożenie CIT-8 z okresem "2025"
    przypisuje się do tego okresu (`okresy_zlozone`), a nie do roku końca 2026.

    Eksport tego okresu za 2026 odmawia: wór CIT-8(35) za 2026 wymaga OkresOd >= 2026-01-01, a okres zaczyna się
    2025-07-01. Program nie ma wór za 2025 r. (`WZORY` ma tylko 2026), więc plik nie powstaje. Test sprawdza przypisanie
    i tę odmowę, nie kod celu, bo XML dla tego okresu nie może powstać na obecnym wzorze."""
    conn, katalog = spolka_lipiec_2025
    cfg = _cfg(katalog)
    monkeypatch.setattr(uslugi_cit8, "date", _DzisSierpien2026)
    okres_id = next(o.id for o in ksiegi_model.okresy(conn) if o.data_od == date(2025, 7, 1))
    zlozenia_model.zapisz(conn, kanal="inny", rodzaj="CIT-8", zlozono="2026-08-05", okres="2025")

    assert okres_id in uslugi_skrzynka.okresy_zlozone(conn, zlozenia_model.WARUNEK_CIT8)
    with pytest.raises(PodatkiError) as blad:
        uslugi_cit8.eksport(cfg, conn, kontekst=kontekst_testowy("eksport CIT-8"), rok=2026)
    assert blad.value.kod == "podatki.zeznanie_niezgodne_z_schematem"
    assert not (cfg.sciezka("eksport") / "2026-cit8.xml").exists()


def test_cel_zlozenia_przed_walidacja_xsd_zalezy_od_odnotowanego_cit8(spolka_2026, monkeypatch):
    """Kod celu pochodzi z `okresy_zlozone`, a nie z roku zapisu. Test przechwytuje `DaneCit8` tuż przed `buduj_xml`,
    czyli przed walidacją XSD: wtedy widać wartość, którą program wpisałby do XML, także gdyby schemat ją odrzucił.

    Okres 2026 (1.01–31.12.2026) ma wzór CIT-8(35), więc eksport idzie normalnie. Przed złożeniem cel „1”, po
    złożeniu z okresem „2026” cel „2”. Stary kod (kod celu „1” na stałe) dałby „1” w obu przypadkach.
    """
    conn, katalog = spolka_2026
    cfg = _cfg(katalog)
    monkeypatch.setattr(uslugi_cit8, "date", _DzisPoKoncuRoku)
    przechwycone: list[str] = []
    prawdziwy = uslugi_cit8.cit8_xml.buduj_xml

    def przechwytuj(dane, *, katalog_xsd):
        przechwycone.append(dane.cel_zlozenia)
        return prawdziwy(dane, katalog_xsd=katalog_xsd)

    monkeypatch.setattr(uslugi_cit8.cit8_xml, "buduj_xml", przechwytuj)
    uslugi_cit8.eksport(cfg, conn, kontekst=kontekst_testowy("eksport CIT-8"), rok=2026)
    zlozenia_model.zapisz(conn, kanal="inny", rodzaj="CIT-8", zlozono="2027-03-02", okres="2026")
    uslugi_cit8.eksport(cfg, conn, kontekst=kontekst_testowy("eksport CIT-8"), rok=2026, nadpisz=True)

    assert przechwycone == ["1", "2"]


def test_odliczenie_straty_wieksze_od_dochodu_odmawia_bez_pliku(spolka_2026):
    # Liczby ręcznie: dochód 2026 r. 40 000 zł. Strata z 2025 r. 100 000 zł wpisana ręcznie; 50% straty to
    # 50 000 zł, więc odliczenie za 2026 r. mieści się w limicie z art. 7 ust. 5 pkt 1, ale 50 000 zł > 40 000 zł.
    conn, katalog = spolka_2026
    cfg = _cfg(katalog)
    uslugi_cit8.zapisz_strate(
        cfg, conn, kontekst=kontekst_testowy("strata CIT z 2025"), rok_powstania=2025, kwota_tekst="100000,00"
    )
    uslugi_cit8.odlicz_strate(
        cfg,
        conn,
        kontekst=kontekst_testowy("odliczenie straty CIT"),
        rok_powstania=2025,
        rok=2026,
        kwota_tekst="50000,00",
        jednorazowe=False,
    )
    with pytest.raises(PodatkiError) as blad:
        uslugi_cit8.eksport(cfg, conn, kontekst=kontekst_testowy("eksport CIT-8"), rok=2026)
    assert blad.value.kod == "podatki.cit8_odliczenie_ponad_dochod"
    assert not (katalog / "dane" / "eksport" / "2026-cit8.xml").exists()
    assert conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'cit8_eksport'").fetchone()[0] == 0


def test_odliczenie_straty_przy_dochodzie_ujemnym_odmawia_bez_pliku(spolka_2026):
    # Liczby ręcznie: sprzedaż netto 100 000 zł, koszty 60 000 zł + 100 000 zł, dochód 2026 r. -60 000 zł.
    # Strata z 2025 r. 30 000 zł, odliczenie 50% = 15 000 zł za 2026 r. Strata z lat ubiegłych obniża wyłącznie
    # dochód dodatni, więc eksport odmawia zamiast wpisać 15 000 zł do P_113.
    conn, katalog = spolka_2026
    cfg = _cfg(katalog)
    uslugi_ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst_testowy("koszt dodatkowy"),
        data_operacji=date(2026, 5, 5),
        data_zaksiegowania=date(2026, 5, 5),
        opis="Koszt usługi obcej netto 100 000 zł",
        pozycje=[
            PozycjaDekretu(konto_numer="402", strona="Wn", kwota=Decimal("100000.00")),
            PozycjaDekretu(konto_numer="210", strona="Ma", kwota=Decimal("100000.00")),
        ],
    )
    uslugi_cit8.zapisz_strate(
        cfg, conn, kontekst=kontekst_testowy("strata CIT z 2025"), rok_powstania=2025, kwota_tekst="30000,00"
    )
    uslugi_cit8.odlicz_strate(
        cfg,
        conn,
        kontekst=kontekst_testowy("odliczenie straty CIT"),
        rok_powstania=2025,
        rok=2026,
        kwota_tekst="15000,00",
        jednorazowe=False,
    )
    with pytest.raises(PodatkiError) as blad:
        uslugi_cit8.eksport(cfg, conn, kontekst=kontekst_testowy("eksport CIT-8"), rok=2026)
    assert blad.value.kod == "podatki.cit8_odliczenie_bez_dochodu"
    assert not (katalog / "dane" / "eksport" / "2026-cit8.xml").exists()
    assert conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'cit8_eksport'").fetchone()[0] == 0
