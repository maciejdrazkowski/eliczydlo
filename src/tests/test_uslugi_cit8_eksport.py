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
from eliczydlo.ksiegi import osoba
from eliczydlo.podatki import cit8_odpowiedzi
from eliczydlo.podatki.wzory_cit8 import wzor_dla_roku
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import cit8 as uslugi_cit8
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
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


@pytest.fixture
def spolka_2026(tmp_path: Path):
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=_START,
        forma_prawna="sp_zoo",
    )
    conn = db.polacz(wynik.sciezka_bazy)
    kontekst = kontekst_testowy("przygotowanie ksiąg")
    okres_id = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2026", data_od=_START, data_do=_KONIEC
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=_START)
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=_START)
    uslugi_ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst_testowy("polityka rachunkowości"),
        obowiazuje_od=_START,
        uchwala_data=date(2025, 12, 15),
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
        obowiazuje_od=_START,
        status_podatnika="maly",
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
    yield conn, tmp_path / "spolka"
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
