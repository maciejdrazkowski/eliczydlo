"""Predykat zamknięcia miesiąca dla obu torów (`uslugi.zamkniecie_okresu`).

Spółka pieczętuje okres obrotowy, więc jej miesiąc jest zamknięty, gdy
okres obrotowy, do którego należy, ma pieczęć. Miękkie domknięcie miesiąca
spółki zostawia ślad i miesiąca nie zamyka. JDG zachowuje odczyt z KPiR.

Odmowy mierzy skutek w bazie (dokument ma nadal brak daty, ustawienia nie
zmieniają się), a nie tylko wyjątek. Predykat pracuje na miesiącu, nie na
roku, więc okres obrotowy z innymi granicami niż rok kalendarzowy jest
odczytywany tak samo.
"""

from __future__ import annotations
import hashlib

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.ksiegi import osoba
from eliczydlo.ksiegi.dziennik import PozycjaDekretu
from eliczydlo.bledy import DokumentyError, KsiegiError, UstawieniaError
from eliczydlo.__main__ import main
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import dokumenty as uslugi_dokumenty
from eliczydlo.kursy import nbp as kursy_nbp
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksef as uslugi_ksef
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import ksiegi_dokumenty as uslugi_ksiegi_dokumenty
from eliczydlo.uslugi import likwidacja as uslugi_likwidacja
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from eliczydlo.uslugi import ustawienia as uslugi_ustawienia
from eliczydlo.uslugi import zamkniecie_okresu
from eliczydlo.uslugi import zdarzenia_podmiotu
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot, potwierdz_stawke_cit_testowo
from tests.test_rejestr_vat_model import plik_xml_zakupu

_START = date(2026, 1, 1)
_KONIEC = date(2026, 12, 31)
_OKRES_ZAMKNIETY = "2026-08"
_OKRES_NOWY = "2027-03"


class Spolka:
    def __init__(
        self, cfg: Konfiguracja, conn: sqlite3.Connection, plik_config: Path, sciezka_bazy: Path
    ) -> None:
        self.cfg = cfg
        self.conn = conn
        self.plik_config = plik_config
        self.sciezka_bazy = sciezka_bazy


@pytest.fixture
def spolka(tmp_path: Path):
    """Spółka z o.o. z okresem obrotowym 2026, założona procedurą startu
    (nie ręczną konfiguracją: gałąź `sp_zoo` szablonu ma własne sekcje)."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=_START,
        forma_prawna="sp_zoo",
    )
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    conn = db.polacz(wynik.sciezka_bazy)
    kontekst = kontekst_testowy("przygotowanie ksiąg")
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2026", data_od=_START, data_do=_KONIEC
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=_START)
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=_START)
    # Bez polityki rachunkowości `zamknij_okres` odmawia (program nie zgaduje wariantu).
    uslugi_ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst,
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
    uslugi_cit.ustal_profil(
        conn,
        kontekst=kontekst,
        obowiazuje_od=_START,
        status_podatnika="maly",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="przychód 2025 poniżej limitu — protokół ZW nr 1/2026",
    )
    potwierdz_stawke_cit_testowo(conn)
    yield Spolka(cfg, conn, wynik.plik_config, wynik.sciezka_bazy)
    conn.close()


def _zamknij_okres_2026(spolka: Spolka) -> None:
    okres = uslugi_ksiegi.okresy(spolka.conn)[0]
    uslugi_ksiegi.zamknij_okres(
        spolka.conn, kontekst=kontekst_testowy("zamknięcie okresu"), okres_id=okres.id
    )


def _dokument_bez_daty(spolka: Spolka, tmp_path: Path) -> int:
    plik = tmp_path / "faktura-bez-daty.pdf"
    plik.write_bytes(b"tresc-faktura-bez-daty")
    wynik = uslugi_dokumenty.zarejestruj_plik(
        spolka.conn,
        plik,
        rodzaj="faktura_zakupu",
        kontekst=kontekst_testowy("rejestracja dokumentu"),
        data_dokumentu=None,
    )
    return wynik.dokument_id


def _data_w_bazie(conn: sqlite3.Connection, dokument_id: int) -> str | None:
    return conn.execute(
        "SELECT data_dokumentu FROM dokument WHERE id = ?", (dokument_id,)
    ).fetchone()[0]


def test_jdg_predykat_czyta_znacznik_kpir(tmp_path: Path):
    """JDG: odczyt bez zmian — wiersz `zamkniecie_miesiaca` znaczy zamknięty."""
    cfg = Konfiguracja(
        katalog_glowny=tmp_path, dane_surowe={"firma": {"forma_prawna": "jdg"}}
    )
    conn = db.polacz(tmp_path / "jdg.db")
    try:
        db.migruj(conn)
        oznacz_podmiot(conn)
        conn.execute(
            "INSERT INTO zamkniecie_miesiaca (okres, suma_kontrolna_kpir, wersja_regul) "
            "VALUES (?, ?, ?)",
            (_OKRES_ZAMKNIETY, "przychod=0;koszty=0", None),
        )
        assert zamkniecie_okresu.czy_miesiac_zamkniety(cfg, conn, _OKRES_ZAMKNIETY)
        assert not zamkniecie_okresu.czy_miesiac_zamkniety(cfg, conn, "2026-09")
    finally:
        conn.close()


def test_spolka_miesiac_nie_jest_zamkniety_przed_pieczecia_okresu(spolka: Spolka):
    assert not zamkniecie_okresu.czy_miesiac_zamkniety(spolka.cfg, spolka.conn, _OKRES_ZAMKNIETY)


def test_spolka_miesiac_w_zamknietym_okresie_jest_zamkniety(spolka: Spolka):
    _zamknij_okres_2026(spolka)
    assert zamkniecie_okresu.czy_miesiac_zamkniety(spolka.cfg, spolka.conn, _OKRES_ZAMKNIETY)
    assert zamkniecie_okresu.czy_miesiac_zamkniety(spolka.cfg, spolka.conn, "2026-12")


def test_spolka_miesiac_w_otwartym_okresie_jest_otwarty(spolka: Spolka):
    """Drugi okres obrotowy nie jest pieczętowany, więc jego miesiące są otwarte."""
    _zamknij_okres_2026(spolka)
    uslugi_ksiegi.otworz_okres_obrotowy(
        spolka.conn,
        kontekst=kontekst_testowy("nowy okres"),
        nazwa="2027",
        data_od=date(2027, 1, 1),
        data_do=date(2027, 12, 31),
    )
    osoba.ustal(spolka.conn, nazwa="Anna Testowa", od=date(2027, 1, 1))
    assert not zamkniecie_okresu.czy_miesiac_zamkniety(spolka.cfg, spolka.conn, _OKRES_NOWY)
    assert zamkniecie_okresu.czy_miesiac_zamkniety(spolka.cfg, spolka.conn, _OKRES_ZAMKNIETY)


def test_spolka_miekkie_domkniecie_miesiaca_nie_zamyka_go(spolka: Spolka):
    """Miękkie domknięcie miesiąca spółki zostawia ślad w dzienniku, a predykat
    nie uznaje za to miesiąca za zamknięty: zamknięcie jest tylko pieczęcią okresu."""
    uslugi_rozliczenie.domknij_miesiac(
        spolka.cfg,
        spolka.conn,
        _OKRES_ZAMKNIETY,
        kontekst=kontekst_testowy("miękkie domknięcie sierpnia"),
        mimo_ostrzezen=True,
        uzasadnienie="test: miękkie domknięcie nie zamyka miesiąca",
    )
    assert not zamkniecie_okresu.czy_miesiac_zamkniety(spolka.cfg, spolka.conn, _OKRES_ZAMKNIETY)
    assert spolka.conn.execute("SELECT COUNT(*) FROM zamkniecie_miesiaca").fetchone()[0] == 0
    assert (
        spolka.conn.execute(
            "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = ?",
            (uslugi_rozliczenie.ZDARZENIE_DOMKNIECIE_MIESIACA,),
        ).fetchone()[0]
        == 1
    )


def test_spolka_miesiac_przeciety_granica_okresow_nalezy_do_okresu_konczacego(spolka: Spolka):
    """Okres I kończy się 15 czerwca, okres II zaczyna się 16 czerwca. Czerwiec
    należy do okresu, w którym się KOŃCZY (II, otwartego), nie do I (zamkniętego).
    Gdyby predykat patrzył na pierwszy dzień miesiąca, czerwiec byłby zamknięty."""
    _zamknij_okres_2026(spolka)
    # Okres I kończy się dniem przed otwarciem likwidacji, więc zamknięcie ksiąg jest znane i koniec wypada w połowie
    # miesiąca. Użytkownik takiego końca nie wpisze (`otworz_okres_obrotowy` odmawia), stąd model z flagą.
    ksiegi_model.otworz_okres(
        spolka.conn,
        nazwa="2027-I",
        data_od=date(2027, 1, 1),
        data_do=date(2027, 6, 15),
        zamkniecie_znane=True,
    )
    osoba.ustal(spolka.conn, nazwa="Anna Testowa", od=date(2027, 1, 1))
    uslugi_ksiegi.zamknij_okres(
        spolka.conn,
        kontekst=kontekst_testowy("zamknięcie okresu I"),
        okres_id=_okres_po_nazwie(spolka, "2027-I").id,
    )
    uslugi_ksiegi.otworz_okres_obrotowy(
        spolka.conn,
        kontekst=kontekst_testowy("okres II"),
        nazwa="2027-II",
        data_od=date(2027, 6, 16),
        data_do=date(2028, 6, 30),
        podstawa="okres po zmianie roku obrotowego (test)",
        pierwszy_po_zmianie_roku=True,
    )
    osoba.ustal(spolka.conn, nazwa="Anna Testowa", od=date(2027, 6, 16))
    czy = zamkniecie_okresu.czy_miesiac_zamkniety
    assert czy(spolka.cfg, spolka.conn, "2027-05")
    assert not czy(spolka.cfg, spolka.conn, "2027-06")
    assert not czy(spolka.cfg, spolka.conn, "2027-07")
    assert not czy(spolka.cfg, spolka.conn, "2028-06")
    assert not czy(spolka.cfg, spolka.conn, "2028-07")
    assert not czy(spolka.cfg, spolka.conn, "2025-03")


def test_spolka_zmiana_daty_dokumentu_w_zamknietym_okresie_odmowa(spolka: Spolka, tmp_path: Path):
    dokument_id = _dokument_bez_daty(spolka, tmp_path)
    _zamknij_okres_2026(spolka)

    with pytest.raises(DokumentyError, match="2026-08"):
        uslugi_dokumenty.ustaw_date(
            spolka.cfg,
            spolka.conn,
            dokument_id,
            data_dokumentu="2026-08-15",
            kontekst=kontekst_testowy("zmiana daty"),
        )
    assert _data_w_bazie(spolka.conn, dokument_id) is None


def test_spolka_zmiana_daty_dokumentu_w_otwartym_okresie_przechodzi(spolka: Spolka, tmp_path: Path):
    dokument_id = _dokument_bez_daty(spolka, tmp_path)
    uslugi_dokumenty.ustaw_date(
        spolka.cfg,
        spolka.conn,
        dokument_id,
        data_dokumentu="2026-08-15",
        kontekst=kontekst_testowy("zmiana daty"),
    )
    assert _data_w_bazie(spolka.conn, dokument_id) == "2026-08-15"


def test_spolka_zmiana_ustawien_w_zamknietym_okresie_odmowa(spolka: Spolka):
    _zamknij_okres_2026(spolka)
    with pytest.raises(UstawieniaError, match="jest już zamknięty"):
        uslugi_ustawienia.zapisz_dane_firmy(
            spolka.cfg,
            spolka.conn,
            (),
            kontekst=kontekst_testowy("zmiana ustawień"),
            obowiazuje_od_tekst="2026-08-01",
            oczekiwany_skrot=hashlib.sha256(spolka.plik_config.read_bytes()).hexdigest(),
        )


def test_spolka_cli_ustaw_date_w_zamknietym_okresie(spolka: Spolka, tmp_path: Path, capsys):
    dokument_id = _dokument_bez_daty(spolka, tmp_path)
    _zamknij_okres_2026(spolka)

    kod = main(
        [
            "--config",
            str(spolka.plik_config),
            "dokumenty",
            "ustaw-date",
            "--id",
            str(dokument_id),
            "--data",
            "2026-08-15",
        ]
    )
    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert "2026-08" in wyjscie

    conn = db.polacz(spolka.sciezka_bazy)
    try:
        assert _data_w_bazie(conn, dokument_id) is None
    finally:
        conn.close()


def test_zamkniecie_okresu_przed_jego_koncem_odmawia(spolka, monkeypatch):
    """Zamknięcia nie da się cofnąć, a księgi zamyka się na dzień kończący rok obrotowy (art. 12 ust. 2 UoR)."""
    monkeypatch.setattr(uslugi_ksiegi, "_dzis", lambda: _KONIEC)
    with pytest.raises(KsiegiError) as blad:
        _zamknij_okres_2026(spolka)
    assert blad.value.kod == "ksiegi.okres_trwa"
    assert uslugi_ksiegi.okresy(spolka.conn)[0].status == "otwarty"

    monkeypatch.setattr(uslugi_ksiegi, "_dzis", lambda: date(2027, 1, 1))
    _zamknij_okres_2026(spolka)
    assert uslugi_ksiegi.okresy(spolka.conn)[0].status == "zamkniety"


def _faktura_sprzedazy_bez_dekretu(conn: sqlite3.Connection) -> None:
    """Wysłana faktura sprzedaży z 10.08.2026 (1000,00 zł netto), której żaden dekret nie zaksięgował."""
    conn.execute(
        """
        INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy,
            sprzedawca_nip, nabywca_nip, nabywca_nazwa, tryb_vat,
            netto, vat, brutto, status, tryb_wystawienia, sciezka_xml
        ) VALUES ('FV/2026/1', 2026, 1, '2026-08-10', '2026-08-10', ?, '1111111111',
                  'Gmina Testowa', 'vat', '1000.00', '230.00', '1230.00', 'przyjeta', 'online',
                  '20_BIEZACE/2026/sprzedaz/FV_2026_1.xml')
        """,
        (NIP_TESTOWY,),
    )
    conn.commit()


def _srodek_ze_stawka_bilansowa(conn: sqlite3.Connection) -> int:
    """Serwer 12 000,00 zł, przyjęty 15.01.2026, stawka 20% podatkowa i bilansowa.

    Rata 12 000 x 20% / 12 = 200,00 zł za każdy miesiąc od lutego 2026 (60 rat w planie)."""
    cur = conn.execute(
        "INSERT INTO srodek_trwaly (nazwa, kst, data_przyjecia, wartosc_poczatkowa, "
        "stawka_amortyzacji_roczna, rodzaj_skladnika, metoda_amortyzacji) "
        "VALUES ('Serwer', '491', '2026-01-15', '12000.00', '0.20', 'srodek_trwaly', 'liniowa')"
    )
    conn.commit()
    srodek_id = int(cur.lastrowid or 0)
    uslugi_ksiegi.ustal_stawke_amortyzacji_bilansowej(
        conn,
        kontekst=kontekst_testowy("stawka bilansowa"),
        srodek_trwaly_id=srodek_id,
        stawka=Decimal("0.20"),
    )
    return srodek_id


def test_zamkniecie_odmawia_gdy_faktura_okresu_nie_ma_dekretu(spolka, monkeypatch):
    """Okres ma się zamknąć, a faktura sprzedaży z 2026 nie ma dekretu: program odmawia.

    Bez tej odmowy przychód 1000,00 zł netto nie da się już zaksięgować w 2026 roku, a bilans i CIT
    by go nie zobaczyły. Odmowa pada przed pieczęcią, więc okres zostaje otwarty."""
    monkeypatch.setattr(uslugi_ksiegi, "_dzis", lambda: date(2027, 1, 1))
    _faktura_sprzedazy_bez_dekretu(spolka.conn)
    with pytest.raises(KsiegiError) as blad:
        _zamknij_okres_2026(spolka)
    assert blad.value.kod == "ksiegi.okres_faktury_niezaksiegowane"
    assert "FV/2026/1" in str(blad.value)
    assert uslugi_ksiegi.okresy(spolka.conn)[0].status == "otwarty"


def test_zamkniecie_odmawia_gdy_faktura_zakupu_z_ksef_nie_zaksiegowana(spolka, monkeypatch):
    """Faktura zakupu pobrana z KSeF z 10.08.2026, bez dekretu: okres się nie zamyka.

    Koszt 123,00 zł brutto z tej faktury nie wejdzie do ksiąg 2026 roku po pieczęci, więc odmowa pada
    przed pieczęcią i okres zostaje otwarty."""
    monkeypatch.setattr(uslugi_ksiegi, "_dzis", lambda: date(2027, 1, 1))
    spolka.conn.execute(
        """
        INSERT INTO faktura_zakupu
            (nr_ksef, numer_faktury, data_wystawienia, data_przyjecia_ksef,
             data_nadania_numeru, data_trwalego_zapisu, netto, vat, brutto,
             waluta, sciezka_xml, status_walidacji_xsd, status_ksiegowania,
             sprzedawca_nip, sprzedawca_nazwa)
        VALUES ('KSEF-FZ/2026/7', 'FZ/2026/7', '2026-08-10', '2026-08-10', '2026-08-10',
                '2026-08-10', 100.0, 23.0, 123.0, 'PLN', 'x.xml', 'ok',
                'niezaksiegowana', '9999999999', 'Dostawca Testowy')
        """
    )
    spolka.conn.commit()
    with pytest.raises(KsiegiError) as blad:
        _zamknij_okres_2026(spolka)
    assert blad.value.kod == "ksiegi.okres_faktury_zakupu_niezaksiegowane"
    assert "FZ/2026/7" in str(blad.value)
    assert uslugi_ksiegi.okresy(spolka.conn)[0].status == "otwarty"


def _zakup_bez_dekretu(conn: sqlite3.Connection, *, numer: str, wystawienie: str, wykonanie: str) -> None:
    """Faktura zakupu z KSeF, netto 1000,00 zł, VAT 230,00 zł, bez dekretu. Dzień operacji to wykonanie."""
    conn.execute(
        """
        INSERT INTO faktura_zakupu
            (nr_ksef, numer_faktury, data_wystawienia, data_przyjecia_ksef,
             data_nadania_numeru, data_trwalego_zapisu, data_wykonania, netto, vat, brutto,
             waluta, sciezka_xml, status_walidacji_xsd, status_ksiegowania,
             sprzedawca_nip, sprzedawca_nazwa)
        VALUES (?, ?, ?, ?, ?, ?, ?, 1000.0, 230.0, 1230.0, 'PLN', ?, 'ok',
                'niezaksiegowana', '9999999999', 'Dostawca Testowy')
        """,
        (f"KSEF-{numer}", numer, wystawienie, wystawienie, wystawienie, wystawienie, wykonanie,
         plik_xml_zakupu(conn, f"zakup-{numer.replace('/', '_')}")),
    )
    conn.commit()


def _zakup_bez_xml(
    conn: sqlite3.Connection, *, numer: str, wystawienie: str, sciezka: Path, rodzaj: str | None = None
) -> None:
    """Faktura zakupu z KSeF, netto 1000,00 zł, VAT 230,00 zł, bez dekretu i bez daty wykonania. `sciezka` nie istnieje:
    dnia wykonania nie da się odczytać, więc nie wiadomo, w którym okresie leży koszt. `rodzaj` to rodzaj faktury
    z KSeF (ZAL, KOR_ZAL), a bez niego zwykła faktura."""
    conn.execute(
        """
        INSERT INTO faktura_zakupu
            (nr_ksef, numer_faktury, data_wystawienia, data_przyjecia_ksef,
             data_nadania_numeru, data_trwalego_zapisu, netto, vat, brutto,
             waluta, sciezka_xml, status_walidacji_xsd, status_ksiegowania,
             sprzedawca_nip, sprzedawca_nazwa, rodzaj_faktury)
        VALUES (?, ?, ?, ?, ?, ?, 1000.0, 230.0, 1230.0, 'PLN', ?, 'ok',
                'niezaksiegowana', '9999999999', 'Dostawca Testowy', ?)
        """,
        (f"KSEF-{numer}", numer, wystawienie, wystawienie, wystawienie, wystawienie, str(sciezka), rodzaj),
    )
    conn.commit()


def test_zamkniecie_odmawia_zakupu_bez_xml_wystawionego_po_koncu_roku(spolka, monkeypatch, tmp_path):
    """Faktura z 4.01.2027 bez pliku XML. P_6 mogło być z 28.12.2026, więc koszt może należeć do 2026. Program nie
    datuje go wystawieniem (wtedy 2026 przeszedłby bez niego), tylko odmawia zamknięcia przed pieczęcią. Okres zostaje
    otwarty, a komunikat może wskazać numer faktury i drogę wyjścia."""
    monkeypatch.setattr(uslugi_ksiegi, "_dzis", lambda: date(2027, 2, 1))
    _zakup_bez_xml(spolka.conn, numer="FZ/2027/30", wystawienie="2027-01-04", sciezka=tmp_path / "zniknal.xml")
    with pytest.raises(KsiegiError) as blad:
        _zamknij_okres_2026(spolka)
    assert blad.value.kod == "ksiegi.okres_faktury_zakupu_niezaksiegowane"
    assert "FZ/2027/30" in str(blad.value)
    assert "przywróć plik XML tej faktury" in str(blad.value)
    assert uslugi_ksiegi.okresy(spolka.conn)[0].status == "otwarty"


def test_zakup_bez_xml_zglasza_kazdy_miesiac_do_wystawienia(spolka, tmp_path):
    """Zakup bez dnia wykonania może leżeć w każdym miesiącu od początku do wystawienia (4.01.2027), więc stan każdego
    z nich go zgłasza, a luty 2027, już po wystawieniu, nie. Rozwiązanie każe najpierw przywrócić XML."""
    _zakup_bez_xml(spolka.conn, numer="FZ/2027/31", wystawienie="2027-01-04", sciezka=tmp_path / "zniknal.xml")
    for okres in ("2026-11", "2026-12", "2027-01"):
        stan = uslugi_rozliczenie.stan_miesiaca(spolka.cfg, spolka.conn, okres)
        assert _numery_zakupow_w_bramce(stan, "zakup_niezaksiegowany") == ["FZ/2027/31"], okres
    problem = next(p for p in stan.problemy if p.kod == "zakup_niezaksiegowany")
    assert "przywróć plik XML" in problem.rozwiazanie
    stan_lutego = uslugi_rozliczenie.stan_miesiaca(spolka.cfg, spolka.conn, "2027-02")
    assert _numery_zakupow_w_bramce(stan_lutego, "zakup_niezaksiegowany") == []


def test_zamknij_okres_obrotowy_wymienia_zakup_bez_xml_raz(spolka, monkeypatch, tmp_path):
    """Droga użytkownika (okno, strona, CLI) idzie przez `zamknij_okres_obrotowy`. Odmowa `rozliczenie.rok_niegotowy`
    wymienia fakturę bez XML raz, a nie pod każdym z dwunastu miesięcy okresu, i podaje obie drogi wyjścia.

    MUTACJA-DOWOD: bez deduplikacji w `_komunikat_rok_niegotowy` numer FZ/2027/40 pojawia się dwanaście razy: test czerwony."""
    monkeypatch.setattr(uslugi_ksiegi, "_dzis", lambda: date(2027, 2, 1))
    _zakup_bez_xml(spolka.conn, numer="FZ/2027/40", wystawienie="2027-01-04", sciezka=tmp_path / "zniknal.xml")
    okres_id = uslugi_ksiegi.okresy(spolka.conn)[0].id
    with pytest.raises(uslugi_rozliczenie.RozliczenieError) as blad:
        uslugi_rozliczenie.zamknij_okres_obrotowy(
            spolka.cfg,
            spolka.conn,
            okres_id,
            data_zatwierdzenia=date(2027, 2, 1),
            kontekst=kontekst_testowy("zamknięcie okresu 2026"),
        )
    assert blad.value.kod == "rozliczenie.rok_niegotowy"
    komunikat = str(blad.value)
    assert komunikat.count("FZ/2027/40") == 1
    assert "ten sam warunek też w miesiącach: 2026-02" in komunikat
    assert "ksiegi dekret zakup --faktura-id" in komunikat
    assert "ksef pomin --faktura-id" in komunikat
    assert "pobierz go z aplikacji KSeF" in komunikat
    assert uslugi_ksiegi.okresy(spolka.conn)[0].status == "otwarty"


def test_zaliczka_bez_xml_datowana_wystawieniem_nie_blokuje_roku_przed_nim(spolka, monkeypatch, tmp_path):
    """Zaliczka (ZAL) bez XML z 4.01.2027: spółka datuje ją dniem wystawienia, więc nie należy do nieustalonych. Rok 2026
    zamyka się przez `zamknij_okres_obrotowy`, grudzień 2026 jej nie zgłasza, a styczeń 2027 zgłasza."""
    monkeypatch.setattr(uslugi_ksiegi, "_dzis", lambda: date(2027, 2, 1))
    _zakup_bez_xml(
        spolka.conn, numer="ZAL/2027/1", wystawienie="2027-01-04", sciezka=tmp_path / "zniknal.xml", rodzaj="ZAL"
    )
    stan_grudnia = uslugi_rozliczenie.stan_miesiaca(spolka.cfg, spolka.conn, "2026-12")
    assert _numery_zakupow_w_bramce(stan_grudnia, "zakup_niezaksiegowany") == []
    stan_stycznia = uslugi_rozliczenie.stan_miesiaca(spolka.cfg, spolka.conn, "2027-01")
    assert _numery_zakupow_w_bramce(stan_stycznia, "zakup_niezaksiegowany") == ["ZAL/2027/1"]

    okres_id = uslugi_ksiegi.okresy(spolka.conn)[0].id
    uslugi_rozliczenie.zamknij_okres_obrotowy(
        spolka.cfg,
        spolka.conn,
        okres_id,
        data_zatwierdzenia=date(2027, 2, 1),
        kontekst=kontekst_testowy("zamknięcie okresu 2026"),
    )
    assert uslugi_ksiegi.okresy(spolka.conn)[0].status == "zamkniety"


def _uchwaly_w_dzienniku(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    return [
        (z.data.isoformat(), z.bilans.isoformat())
        for z in zdarzenia_podmiotu.odczytaj(conn, "uchwala_zatwierdzenia")
    ]


def test_zatwierdzenie_w_dniu_bilansowym_albo_wczesniej_odmawia(spolka, monkeypatch):
    """Sprawozdanie zatwierdza się po dniu bilansowym. Data równa dniu bilansowemu albo wcześniejsza
    odmawia przed bramką i przed pieczęcią, a nic nie zapisuje."""
    monkeypatch.setattr(uslugi_rozliczenie, "_dzis_do_zatwierdzenia", lambda: date(2027, 6, 20))
    okres_id = uslugi_ksiegi.okresy(spolka.conn)[0].id
    with pytest.raises(uslugi_rozliczenie.RozliczenieError) as odmowa:
        uslugi_rozliczenie.zamknij_okres_obrotowy(
            spolka.cfg, spolka.conn, okres_id, data_zatwierdzenia=_KONIEC, kontekst=kontekst_testowy("zamknięcie")
        )
    assert odmowa.value.kod == "rozliczenie.zatwierdzenie_sprawozdania"
    assert "2026-12-31" in str(odmowa.value)
    assert uslugi_ksiegi.okresy(spolka.conn)[0].status == "otwarty"
    assert _uchwaly_w_dzienniku(spolka.conn) == []


def test_zatwierdzenie_z_przyszlosci_odmawia(spolka, monkeypatch):
    monkeypatch.setattr(uslugi_rozliczenie, "_dzis_do_zatwierdzenia", lambda: date(2027, 6, 20))
    okres_id = uslugi_ksiegi.okresy(spolka.conn)[0].id
    with pytest.raises(uslugi_rozliczenie.RozliczenieError) as odmowa:
        uslugi_rozliczenie.zamknij_okres_obrotowy(
            spolka.cfg,
            spolka.conn,
            okres_id,
            data_zatwierdzenia=date(2027, 6, 21),
            kontekst=kontekst_testowy("zamknięcie"),
        )
    assert odmowa.value.kod == "rozliczenie.zatwierdzenie_sprawozdania"
    assert uslugi_ksiegi.okresy(spolka.conn)[0].status == "otwarty"
    assert _uchwaly_w_dzienniku(spolka.conn) == []


def test_zatwierdzenie_zapisuje_date_uchwaly_i_zamyka_okres(spolka, monkeypatch):
    monkeypatch.setattr(uslugi_rozliczenie, "_dzis_do_zatwierdzenia", lambda: date(2027, 6, 20))
    okres_id = uslugi_ksiegi.okresy(spolka.conn)[0].id
    uslugi_rozliczenie.zamknij_okres_obrotowy(
        spolka.cfg,
        spolka.conn,
        okres_id,
        data_zatwierdzenia=date(2027, 6, 20),
        kontekst=kontekst_testowy("zamknięcie"),
    )
    assert uslugi_ksiegi.okresy(spolka.conn)[0].status == "zamkniety"
    assert _uchwaly_w_dzienniku(spolka.conn) == [("2027-06-20", "2026-12-31")]


def test_zatwierdzenie_wybiera_najpozniejsza_uchwale_i_nie_dopisuje_trzeciej(spolka, monkeypatch):
    """Dwie uchwały dla tego samego bilansu: liczy się późniejsza. Zamknięcie z wcześniejszą datą odmawia,
    z późniejszą przechodzi, a żaden wpis nie dopisuje się trzeci raz."""
    monkeypatch.setattr(uslugi_rozliczenie, "_dzis_do_zatwierdzenia", lambda: date(2027, 6, 20))
    kontekst = kontekst_testowy("uchwały")
    for data in (date(2027, 6, 10), date(2027, 6, 20)):
        zdarzenia_podmiotu.zapisz_zdarzenie(
            spolka.conn,
            rodzaj="uchwala_zatwierdzenia",
            data=data,
            bilans_tekst="2026-12-31",
            kontekst=kontekst,
        )
    okres_id = uslugi_ksiegi.okresy(spolka.conn)[0].id
    with pytest.raises(uslugi_rozliczenie.RozliczenieError) as odmowa:
        uslugi_rozliczenie.zamknij_okres_obrotowy(
            spolka.cfg,
            spolka.conn,
            okres_id,
            data_zatwierdzenia=date(2027, 6, 10),
            kontekst=kontekst_testowy("zamknięcie"),
        )
    assert odmowa.value.kod == "rozliczenie.zatwierdzenie_sprawozdania"
    assert "2027-06-20" in str(odmowa.value)
    assert uslugi_ksiegi.okresy(spolka.conn)[0].status == "otwarty"

    uslugi_rozliczenie.zamknij_okres_obrotowy(
        spolka.cfg,
        spolka.conn,
        okres_id,
        data_zatwierdzenia=date(2027, 6, 20),
        kontekst=kontekst_testowy("zamknięcie"),
    )
    assert uslugi_ksiegi.okresy(spolka.conn)[0].status == "zamkniety"
    assert len(_uchwaly_w_dzienniku(spolka.conn)) == 2


def test_korekta_zaliczki_bez_xml_zachowuje_droge_reczna_w_komunikacie(spolka, monkeypatch, tmp_path):
    """Korekta zaliczki (KOR_ZAL) bez XML nie ma dekretu, więc odmowa okresu i bramka miesiąca dają drogę ręczną,
    a nie tylko przywrócenie pliku. Dotyczy to obu komunikatów: `ksiegi` i `zamknij_okres_obrotowy`."""
    monkeypatch.setattr(uslugi_ksiegi, "_dzis", lambda: date(2027, 2, 1))
    _zakup_bez_xml(
        spolka.conn, numer="FZ/2027/41", wystawienie="2027-01-04", sciezka=tmp_path / "zniknal.xml", rodzaj="KOR_ZAL"
    )
    with pytest.raises(KsiegiError) as blad:
        _zamknij_okres_2026(spolka)
    assert blad.value.kod == "ksiegi.okres_faktury_zakupu_niezaksiegowane"
    assert "Droga ręczna" in str(blad.value)

    okres_id = uslugi_ksiegi.okresy(spolka.conn)[0].id
    with pytest.raises(uslugi_rozliczenie.RozliczenieError) as odmowa:
        uslugi_rozliczenie.zamknij_okres_obrotowy(
            spolka.cfg,
            spolka.conn,
            okres_id,
            data_zatwierdzenia=date(2027, 2, 1),
            kontekst=kontekst_testowy("zamknięcie okresu 2026"),
        )
    assert odmowa.value.kod == "rozliczenie.rok_niegotowy"
    assert "Droga ręczna" in str(odmowa.value)


def test_zamkniety_okres_nie_zglasza_zakupu_bez_xml_z_nastepnego_roku(spolka, monkeypatch, tmp_path):
    """Okres 2026 już zamknięty: jego grudzień nie zgłasza zakupu bez XML z 2027, bo do zamkniętego okresu nic nie
    wejdzie. Styczeń 2027 go zgłasza."""
    monkeypatch.setattr(uslugi_ksiegi, "_dzis", lambda: date(2027, 1, 2))
    _zamknij_okres_2026(spolka)
    _otworz_okres_2027(spolka)
    _zakup_bez_xml(spolka.conn, numer="FZ/2027/42", wystawienie="2027-01-04", sciezka=tmp_path / "zniknal.xml")
    stan_grudnia = uslugi_rozliczenie.stan_miesiaca(spolka.cfg, spolka.conn, "2026-12")
    assert _numery_zakupow_w_bramce(stan_grudnia, "zakup_niezaksiegowany") == []
    stan_stycznia = uslugi_rozliczenie.stan_miesiaca(spolka.cfg, spolka.conn, "2027-01")
    assert _numery_zakupow_w_bramce(stan_stycznia, "zakup_niezaksiegowany") == ["FZ/2027/42"]


def test_zamkniecie_odmawia_gdy_usluga_z_2026_wystawiona_w_2027(spolka, monkeypatch):
    """Usługa wykonana 31.12.2026, faktura z 5.01.2027 bez dekretu: dzień operacji to 31.12.2026
    (wykonanie wcześniejsze od wystawienia), więc koszt należy do 2026 i okres się nie zamyka.
    Odmowa przed pieczęcią: po niej dekret do 2026 już by nie wszedł."""
    monkeypatch.setattr(uslugi_ksiegi, "_dzis", lambda: date(2027, 2, 1))
    _zakup_bez_dekretu(spolka.conn, numer="FZ/2027/5", wystawienie="2027-01-05", wykonanie="2026-12-31")
    with pytest.raises(KsiegiError) as blad:
        _zamknij_okres_2026(spolka)
    assert blad.value.kod == "ksiegi.okres_faktury_zakupu_niezaksiegowane"
    assert "FZ/2027/5" in str(blad.value)
    assert uslugi_ksiegi.okresy(spolka.conn)[0].status == "otwarty"


def test_zamkniecie_nie_blokuje_zakupu_wykonanego_w_2027(spolka, monkeypatch):
    """Zakup wykonany 4.01.2027 i wystawiony 5.01.2027 należy do 2027, więc nie blokuje zamknięcia 2026."""
    monkeypatch.setattr(uslugi_ksiegi, "_dzis", lambda: date(2027, 2, 1))
    _zakup_bez_dekretu(spolka.conn, numer="FZ/2027/6", wystawienie="2027-01-05", wykonanie="2027-01-04")
    _zamknij_okres_2026(spolka)
    assert uslugi_ksiegi.okresy(spolka.conn)[0].status == "zamkniety"


def test_zamkniecie_odmawia_gdy_sprzedaz_z_2026_wystawiona_w_2027(spolka, monkeypatch):
    """Sprzedaż z 31.12.2026 wystawiona 5.01.2027 bez dekretu: dekret datuje się sprzedażą (2026),
    więc wejdzie do ksiąg 2026 tylko przed pieczęcią. Samo wystawienie jej nie widzi."""
    monkeypatch.setattr(uslugi_ksiegi, "_dzis", lambda: date(2027, 2, 1))
    spolka.conn.execute(
        """
        INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy,
            sprzedawca_nip, nabywca_nip, nabywca_nazwa, tryb_vat,
            netto, vat, brutto, status, tryb_wystawienia, sciezka_xml
        ) VALUES ('FV/2027/1', 2027, 1, '2027-01-05', '2026-12-31', ?, '1111111111',
                  'Gmina Testowa', 'vat', '1000.00', '230.00', '1230.00', 'przyjeta', 'online',
                  '20_BIEZACE/2027/sprzedaz/FV_2027_1.xml')
        """,
        (NIP_TESTOWY,),
    )
    spolka.conn.commit()
    with pytest.raises(KsiegiError) as blad:
        _zamknij_okres_2026(spolka)
    assert blad.value.kod == "ksiegi.okres_faktury_niezaksiegowane"
    assert "FV/2027/1" in str(blad.value)
    assert uslugi_ksiegi.okresy(spolka.conn)[0].status == "otwarty"


def test_bramka_miesiaca_pokazuje_zakup_wykonany_w_grudniu_wystawiony_w_styczniu(spolka):
    """Bramka miesięczna spółki liczy zakup w miesiącu dnia operacji: grudzień 2026, nie styczeń 2027."""
    _zakup_bez_dekretu(spolka.conn, numer="FZ/2027/7", wystawienie="2027-01-05", wykonanie="2026-12-31")
    stan = uslugi_rozliczenie.stan_miesiaca(spolka.cfg, spolka.conn, "2026-12")
    assert "zakup_niezaksiegowany" in {p.kod for p in stan.problemy}


def _okres_po_nazwie(spolka: Spolka, nazwa: str):
    return next(o for o in uslugi_ksiegi.okresy(spolka.conn) if o.nazwa == nazwa)


def _otworz_okres_2027(spolka: Spolka) -> None:
    uslugi_ksiegi.otworz_okres_obrotowy(
        spolka.conn,
        kontekst=kontekst_testowy("okres 2027"),
        nazwa="2027",
        data_od=date(2027, 1, 1),
        data_do=date(2027, 12, 31),
    )


def _zamknij_okres_2027(spolka: Spolka) -> None:
    uslugi_ksiegi.zamknij_okres(
        spolka.conn,
        kontekst=kontekst_testowy("zamknięcie okresu 2027"),
        okres_id=_okres_po_nazwie(spolka, "2027").id,
    )


def _numery_zakupow_w_bramce(stan, kod: str) -> list[str]:
    return [p.numer_dokumentu for p in stan.problemy if p.kod == kod]


def test_zamkniecie_2027_odmawia_zakupu_wykonanego_w_2026_po_zamknieciu_i_wystawionego_w_2027(spolka, monkeypatch):
    """Okres 2026 już zamknięty, faktura wykonana 20.12.2026 i wystawiona 5.01.2027 pobrana po zamknięciu.
    Dekret datuje ją wystawieniem (w 2027), więc zamknięcie 2027 musi ją wymienić i odmówić. Bez poprawki
    kontrola liczy dzień operacji, który leży w zamkniętym 2026, i zamknięcie 2027 przechodzi bez odmowy."""
    monkeypatch.setattr(uslugi_ksiegi, "_dzis", lambda: date(2027, 1, 2))
    _zamknij_okres_2026(spolka)
    _otworz_okres_2027(spolka)
    _zakup_bez_dekretu(spolka.conn, numer="FZ/2027/8", wystawienie="2027-01-05", wykonanie="2026-12-20")
    monkeypatch.setattr(uslugi_ksiegi, "_dzis", lambda: date(2028, 1, 2))
    with pytest.raises(KsiegiError) as blad:
        _zamknij_okres_2027(spolka)
    assert blad.value.kod == "ksiegi.okres_faktury_zakupu_niezaksiegowane"
    assert "FZ/2027/8" in str(blad.value)
    assert _okres_po_nazwie(spolka, "2027").status == "otwarty"


def test_bramka_stycznia_2027_pokazuje_zakup_wykonany_w_zamknietym_2026(spolka, monkeypatch):
    """Ten sam zakup po zamknięciu 2026 wchodzi do ksiąg stycznia 2027 (dniem wystawienia), więc bramka stycznia
    musi go pokazać jako niezaksięgowany. Bez poprawki bramka liczy go w grudniu 2026, który już jest zamknięty."""
    monkeypatch.setattr(uslugi_ksiegi, "_dzis", lambda: date(2027, 1, 2))
    _zamknij_okres_2026(spolka)
    _otworz_okres_2027(spolka)
    _zakup_bez_dekretu(spolka.conn, numer="FZ/2027/9", wystawienie="2027-01-05", wykonanie="2026-12-20")
    stan = uslugi_rozliczenie.stan_miesiaca(spolka.cfg, spolka.conn, "2027-01")
    assert _numery_zakupow_w_bramce(stan, "zakup_niezaksiegowany") == ["FZ/2027/9"]


def test_zakup_z_otwartym_okresem_operacji_zostaje_przy_dniu_operacji(spolka, monkeypatch):
    """Okres 2026 otwarty: zakup wykonany 31.12.2026 i wystawiony 5.01.2027 należy do grudnia 2026 jak dotąd.
    Bramka grudnia go pokazuje, bramka stycznia nie, a zamknięcie 2026 odmawia z tym samym kodem co przedtem."""
    monkeypatch.setattr(uslugi_ksiegi, "_dzis", lambda: date(2027, 2, 1))
    _otworz_okres_2027(spolka)
    _zakup_bez_dekretu(spolka.conn, numer="FZ/2027/10", wystawienie="2027-01-05", wykonanie="2026-12-31")
    stan_stycznia = uslugi_rozliczenie.stan_miesiaca(spolka.cfg, spolka.conn, "2027-01")
    assert _numery_zakupow_w_bramce(stan_stycznia, "zakup_niezaksiegowany") == []
    stan_grudnia = uslugi_rozliczenie.stan_miesiaca(spolka.cfg, spolka.conn, "2026-12")
    assert _numery_zakupow_w_bramce(stan_grudnia, "zakup_niezaksiegowany") == ["FZ/2027/10"]
    with pytest.raises(KsiegiError) as blad:
        _zamknij_okres_2026(spolka)
    assert blad.value.kod == "ksiegi.okres_faktury_zakupu_niezaksiegowane"
    assert "FZ/2027/10" in str(blad.value)


def test_zaliczka_datowana_wystawieniem_nie_blokuje_zamkniecia_okresu_wykonania(spolka, monkeypatch):
    """Zaliczka (ZAL) wykonana 20.12.2026, wystawiona 5.01.2027: jej dekret idzie dniem wystawienia, więc przy
    otwartym 2026 nie należy do jego zamknięcia. Zamknięcie 2026 przechodzi, a zaliczka trafia do stycznia 2027."""
    monkeypatch.setattr(uslugi_ksiegi, "_dzis", lambda: date(2027, 1, 2))
    _otworz_okres_2027(spolka)
    _zakup_bez_dekretu(spolka.conn, numer="FZ/2027/12", wystawienie="2027-01-05", wykonanie="2026-12-20")
    spolka.conn.execute("UPDATE faktura_zakupu SET rodzaj_faktury = 'ZAL' WHERE numer_faktury = ?", ("FZ/2027/12",))
    spolka.conn.commit()
    _zamknij_okres_2026(spolka)
    assert _okres_po_nazwie(spolka, "2026").status == "zamkniety"
    stan = uslugi_rozliczenie.stan_miesiaca(spolka.cfg, spolka.conn, "2027-01")
    assert _numery_zakupow_w_bramce(stan, "zakup_niezaksiegowany") == ["FZ/2027/12"]


def test_po_zaksiegowaniu_w_biezacym_okresie_zamkniecie_2027_nie_odmawia(spolka, monkeypatch):
    """Ta sama faktura zadekretowana `w_biezacym_okresie` datą wystawienia wchodzi do 2027 i nie figuruje już jako
    niezaksięgowana: zamknięcie 2027 przechodzi, a okres się zamyka."""
    monkeypatch.setattr(uslugi_ksiegi, "_dzis", lambda: date(2027, 1, 2))
    _zamknij_okres_2026(spolka)
    _otworz_okres_2027(spolka)
    _zakup_bez_dekretu(spolka.conn, numer="FZ/2027/11", wystawienie="2027-01-05", wykonanie="2026-12-20")
    faktura_id = spolka.conn.execute(
        "SELECT id FROM faktura_zakupu WHERE numer_faktury = ?", ("FZ/2027/11",)
    ).fetchone()[0]
    _dowod_zakupu(spolka.conn, numer="FZ/2027/11", faktura_id=faktura_id)
    uslugi_ksiegi_dokumenty.zadekretuj_fakture_zakupu(
        spolka.cfg,
        spolka.conn,
        kontekst=kontekst_testowy("zakup w bieżącym okresie"),
        faktura_id=faktura_id,
        konto_kosztu="402",
        konto_zaliczek=None,
        termin=date(2027, 2, 10),
        odliczenie="pelne",
        proporcja=None,
        srodek_trwaly=False,
        w_biezacym_okresie=True,
    )
    monkeypatch.setattr(uslugi_ksiegi, "_dzis", lambda: date(2028, 1, 2))
    _zamknij_okres_2027(spolka)
    assert _okres_po_nazwie(spolka, "2027").status == "zamkniety"


def test_zamkniecie_odmawia_gdy_rata_bilansowa_nie_jest_zaksiegowana(spolka, monkeypatch):
    """Brakująca rata bilansowa blokuje zamknięcie: po pieczęci nie da się jej już wpisać.

    Liczba ręcznie: 12 000 x 20% / 12 = 200,00 zł miesięcznie, a od lutego do grudnia 2026 to 11 rat,
    czyli 2 200,00 zł. Żadna nie jest zaksięgowana, więc okres się nie zamyka."""
    monkeypatch.setattr(uslugi_ksiegi, "_dzis", lambda: date(2027, 1, 1))
    _srodek_ze_stawka_bilansowa(spolka.conn)
    with pytest.raises(KsiegiError) as blad:
        _zamknij_okres_2026(spolka)
    assert blad.value.kod == "ksiegi.okres_brak_raty_amortyzacji"
    assert "2026-02" in str(blad.value)
    assert "2026-12" in str(blad.value)
    assert uslugi_ksiegi.okresy(spolka.conn)[0].status == "otwarty"


def test_zamkniecie_przechodzi_po_zaksiegowaniu_wszystkich_rat(spolka, monkeypatch):
    """Ten sam składnik po zaksięgowaniu rat lutego-grudnia 2026 (11 x 200,00 zł) zamyka okres."""
    monkeypatch.setattr(uslugi_ksiegi, "_dzis", lambda: date(2027, 1, 1))
    srodek_id = _srodek_ze_stawka_bilansowa(spolka.conn)
    for numer in range(2, 13):
        miesiac = f"2026-{numer:02d}"
        uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
            spolka.conn,
            kontekst=kontekst_testowy(f"odpis {miesiac}"),
            srodek_trwaly_id=srodek_id,
            miesiac=miesiac,
        )
    _zamknij_okres_2026(spolka)
    assert uslugi_ksiegi.okresy(spolka.conn)[0].status == "zamkniety"


def _zakup_w_walucie(
    conn: sqlite3.Connection, *, numer: str, wystawienie: str, wykonanie: str, rodzaj: str = ""
) -> int:
    """Faktura zakupu w EUR: netto 1000,00 i VAT 230,00 EUR, bez dekretu, z dowodem w rejestrze dokumentów (tak jak
    po pobraniu z KSeF; bez dowodu dekret odmawia). Zwraca id faktury."""
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu
            (nr_ksef, numer_faktury, data_wystawienia, data_przyjecia_ksef,
             data_nadania_numeru, data_trwalego_zapisu, data_wykonania, netto, vat, brutto,
             waluta, sciezka_xml, status_walidacji_xsd, status_ksiegowania,
             sprzedawca_nip, sprzedawca_nazwa, rodzaj_faktury)
        VALUES (?, ?, ?, ?, ?, ?, ?, 1000.0, 230.0, 1230.0, 'EUR', '', 'ok',
                'niezaksiegowana', '9999999999', 'Dostawca Testowy', ?)
        """,
        (f"KSEF-{numer}", numer, wystawienie, wystawienie, wystawienie, wystawienie, wykonanie, rodzaj),
    )
    faktura_id = int(cur.lastrowid or 0)
    # Zakup z KSeF ma plik XML: bez niego zasilanie odmawia odliczenia. P_16 = 2, więc zakup nie jest kasowy.
    conn.execute(
        "UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?",
        (plik_xml_zakupu(conn, f"zakup-{numer.replace('/', '_')}"), faktura_id),
    )
    conn.commit()
    _dowod_zakupu(conn, numer=numer, faktura_id=faktura_id)
    return faktura_id


def _dowod_zakupu(conn: sqlite3.Connection, *, numer: str, faktura_id: int) -> int:
    """Dowód faktury zakupu w rejestrze dokumentów, jak po pobraniu z KSeF. Bez niego dekret odmawia."""
    sciezka = conn.execute("SELECT sciezka_xml FROM faktura_zakupu WHERE id = ?", (faktura_id,)).fetchone()[0]
    cur = conn.execute(
        "INSERT INTO dokument (rodzaj, numer_dokumentu, sciezka, zrodlo, encja_typ, encja_id) "
        "VALUES ('faktura_zakupu', ?, ?, 'ksef', 'faktura_zakupu', ?)",
        (numer, sciezka, faktura_id),
    )
    conn.commit()
    return int(cur.lastrowid or 0)


def _klient_nbp_eur(*, dzien: str, kurs: str) -> httpx.Client:
    """Atrapa api.nbp.pl: dla `dzien` podaje `kurs`, dla innych dni roboczych inny kurs, a w weekend 404 jak NBP."""

    def odpowiedz(request: httpx.Request) -> httpx.Response:
        dzien_zapytania = date.fromisoformat(request.url.path.rstrip("/").rsplit("/", 1)[-1])
        if dzien_zapytania.weekday() >= 5:
            return httpx.Response(404)
        kurs_dnia = kurs if dzien_zapytania.isoformat() == dzien else "9.9999"
        tresc = (
            f'[{{"table": "A", "no": "001/A/NBP/2026", "effectiveDate": "{dzien_zapytania.isoformat()}", '
            f'"rates": [{{"code": "EUR", "mid": {kurs_dnia}}}]}}]'
        )
        return httpx.Response(200, content=tresc, headers={"content-type": "application/json"})

    return httpx.Client(transport=httpx.MockTransport(odpowiedz))


def test_zamkniecie_2027_odmawia_faktury_w_walucie_wykonanej_w_zamknietym_2026(spolka, monkeypatch):
    """Faktura w EUR wykonana 22.12.2026 (okres 2026 zamknięty), wystawiona 5.01.2027 bez dekretu. Dekret datuje ją
    wystawieniem, więc zamknięcie 2027 musi ją wymienić i odmówić. Predykat nie wyklucza waluty, a kontrola
    nie liczy dnia operacji w zamkniętym 2026, bo wtedy faktura znikniełaby bez odmowy."""
    monkeypatch.setattr(uslugi_ksiegi, "_dzis", lambda: date(2027, 1, 2))
    _zamknij_okres_2026(spolka)
    _otworz_okres_2027(spolka)
    _zakup_w_walucie(spolka.conn, numer="FZ/2027/20", wystawienie="2027-01-05", wykonanie="2026-12-22")
    monkeypatch.setattr(uslugi_ksiegi, "_dzis", lambda: date(2028, 1, 2))
    with pytest.raises(KsiegiError) as blad:
        _zamknij_okres_2027(spolka)
    assert blad.value.kod == "ksiegi.okres_faktury_zakupu_niezaksiegowane"
    assert "FZ/2027/20" in str(blad.value)
    assert _okres_po_nazwie(spolka, "2027").status == "otwarty"


def test_bramka_stycznia_2027_pokazuje_faktury_w_walucie_wykonanej_w_zamknietym_2026(spolka, monkeypatch):
    """Ta sama faktura w EUR wchodzi do stycznia 2027 (dniem wystawienia), więc bramka stycznia ją pokazuje."""
    monkeypatch.setattr(uslugi_ksiegi, "_dzis", lambda: date(2027, 1, 2))
    _zamknij_okres_2026(spolka)
    _otworz_okres_2027(spolka)
    _zakup_w_walucie(spolka.conn, numer="FZ/2027/21", wystawienie="2027-01-05", wykonanie="2026-12-22")
    stan = uslugi_rozliczenie.stan_miesiaca(spolka.cfg, spolka.conn, "2027-01")
    assert _numery_zakupow_w_bramce(stan, "zakup_niezaksiegowany") == ["FZ/2027/21"]


def test_dekret_zakupu_w_walucie_z_zamknietego_okresu_idzie_wystawieniem_z_kursem_dnia_operacji(
    spolka, monkeypatch
):
    """Ta sama faktura w EUR z decyzją `w_biezacym_okresie`: dekret datą wystawienia 5.01.2027, a kurs NBP z dnia
    operacji (wtorek 22.12.2026, więc dzień kursu to poniedziałek 21.12.2026). Ręcznie: 1000,00 x 4,2950 = 4295,00 zł;
    230,00 x 4,2950 = 987,85 zł."""
    monkeypatch.setattr(uslugi_ksiegi, "_dzis", lambda: date(2027, 1, 2))
    monkeypatch.setattr(kursy_nbp, "_dzis", lambda: date(2027, 1, 2))
    _zamknij_okres_2026(spolka)
    _otworz_okres_2027(spolka)
    faktura_id = _zakup_w_walucie(spolka.conn, numer="FZ/2027/23", wystawienie="2027-01-05", wykonanie="2026-12-22")
    wynik = uslugi_ksiegi_dokumenty.zadekretuj_fakture_zakupu(
        spolka.cfg,
        spolka.conn,
        kontekst=kontekst_testowy("zakup w walucie z zamkniętego okresu"),
        faktura_id=faktura_id,
        konto_kosztu="402",
        termin=date(2027, 2, 10),
        odliczenie="pelne",
        proporcja=None,
        srodek_trwaly=False,
        w_biezacym_okresie=True,
        kursy_client=_klient_nbp_eur(dzien="2026-12-21", kurs="4.2950"),
    )
    data_operacji = spolka.conn.execute(
        "SELECT data_operacji FROM dekret WHERE id = ?", (wynik.dekret_id,)
    ).fetchone()[0]
    assert data_operacji == "2027-01-05"
    assert (wynik.kurs.zrodlo, wynik.kurs.data_kursu) == ("nbp", date(2026, 12, 21))
    kwoty = {
        (konto, strona): grosze
        for konto, strona, grosze in spolka.conn.execute(
            "SELECT konto_numer, strona, kwota_grosze FROM zapis WHERE dekret_id = ?", (wynik.dekret_id,)
        )
    }
    assert kwoty[("402", "Wn")] == 429500
    assert kwoty[("222", "Wn")] == 98785


def test_dekret_zakupu_w_walucie_z_zamknietego_okresu_bez_decyzji_odmawia(spolka, monkeypatch):
    """Bez `w_biezacym_okresie` odmowa kodem okresu wykonania i zero dekretów: przesunięcie wymaga decyzji."""
    monkeypatch.setattr(uslugi_ksiegi, "_dzis", lambda: date(2027, 1, 2))
    _zamknij_okres_2026(spolka)
    _otworz_okres_2027(spolka)
    faktura_id = _zakup_w_walucie(spolka.conn, numer="FZ/2027/24", wystawienie="2027-01-05", wykonanie="2026-12-22")
    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi_dokumenty.zadekretuj_fakture_zakupu(
            spolka.cfg,
            spolka.conn,
            kontekst=kontekst_testowy("zakup w walucie bez decyzji"),
            faktura_id=faktura_id,
            konto_kosztu="402",
            termin=date(2027, 2, 10),
            odliczenie="pelne",
            proporcja=None,
            srodek_trwaly=False,
        )
    assert blad.value.kod == "ksiegi.okres_wykonania_zamkniety"
    assert spolka.conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 0


def _korekta_zaliczki_2026(spolka: Spolka) -> int:
    """Korekta zaliczki (KOR_ZAL) od dostawcy z 20.12.2026, bez dekretu: program nie zadekretuje tego rodzaju."""
    _zakup_bez_dekretu(spolka.conn, numer="FZ/2026/30", wystawienie="2026-12-20", wykonanie="2026-12-20")
    spolka.conn.execute("UPDATE faktura_zakupu SET rodzaj_faktury = 'KOR_ZAL' WHERE numer_faktury = ?", ("FZ/2026/30",))
    spolka.conn.commit()
    return spolka.conn.execute("SELECT id FROM faktura_zakupu WHERE numer_faktury = ?", ("FZ/2026/30",)).fetchone()[0]


def test_zamkniecie_odmawia_korekty_zaliczki_i_nazywa_droge_reczna(spolka, monkeypatch):
    """Kontrola zamknięcia odmawia korekty zaliczki i podaje obie drogi ręczne. Bramka miesiąca podaje tę samą
    drogę zamiast polecenia `ksiegi dekret zakup`, które dla KOR_ZAL odmawia."""
    monkeypatch.setattr(uslugi_ksiegi, "_dzis", lambda: date(2027, 2, 1))
    _korekta_zaliczki_2026(spolka)
    with pytest.raises(KsiegiError) as blad:
        _zamknij_okres_2026(spolka)
    assert blad.value.kod == "ksiegi.okres_faktury_zakupu_niezaksiegowane"
    assert "FZ/2026/30" in str(blad.value)
    assert "ksiegi dekret ksieguj --dokument-id" in str(blad.value)
    assert "ksef pomin --faktura-id" in str(blad.value)
    assert uslugi_ksiegi.okresy(spolka.conn)[0].status == "otwarty"
    stan = uslugi_rozliczenie.stan_miesiaca(spolka.cfg, spolka.conn, "2026-12")
    rozwiazanie = next(p.rozwiazanie for p in stan.problemy if p.kod == "zakup_niezaksiegowany")
    assert "ksef pomin --faktura-id" in rozwiazanie
    assert "ksiegi dekret zakup" not in rozwiazanie


def test_rok_z_korekta_zaliczki_zamyka_sie_po_dekrecie_recznym_na_dowod_faktury(spolka, monkeypatch):
    """Droga ręczna z komunikatu: własny dekret na dowód tej faktury. Ręcznie: 100,00 netto i 23,00 VAT na 402 i 222,
    123,00 zł na rozrachunku z dostawcą 210. Zatwierdzony dekret wiąże fakturę z księgami, więc rok się zamyka."""
    monkeypatch.setattr(uslugi_ksiegi, "_dzis", lambda: date(2027, 2, 1))
    faktura_id = _korekta_zaliczki_2026(spolka)
    dokument_id = _dowod_zakupu(spolka.conn, numer="FZ/2026/30", faktura_id=faktura_id)
    uslugi_ksiegi.zaksieguj_dekret(
        spolka.conn,
        kontekst=kontekst_testowy("korekta zaliczki ręcznym dekretem"),
        data_operacji=date(2026, 12, 20),
        data_zaksiegowania=date(2026, 12, 20),
        opis="Korekta zaliczki FZ/2026/30",
        pozycje=[
            PozycjaDekretu("402", "Wn", Decimal("100.00")),
            PozycjaDekretu("222", "Wn", Decimal("23.00")),
            PozycjaDekretu("210", "Ma", Decimal("123.00")),
        ],
        dokument_id=dokument_id,
    )
    _zamknij_okres_2026(spolka)
    assert _okres_po_nazwie(spolka, "2026").status == "zamkniety"


def test_rok_z_korekta_zaliczki_zamyka_sie_po_pominieciu_z_powodem(spolka, monkeypatch):
    """Druga droga z komunikatu: odnotowana decyzja „nie księguję" z powodem. Pominięcie nie księguje kwoty,
    więc test sprawdza zamknięcie i to, że faktura zostaje w bazie."""
    monkeypatch.setattr(uslugi_ksiegi, "_dzis", lambda: date(2027, 2, 1))
    faktura_id = _korekta_zaliczki_2026(spolka)
    uslugi_ksef.pomin_fakture_zakupu(
        spolka.cfg,
        spolka.conn,
        faktura_id,
        powod="korekta zaliczki, decyzja właściciela: nie księguję jej w programie",
        kontekst=kontekst_testowy("pominięcie korekty zaliczki"),
    )
    _zamknij_okres_2026(spolka)
    assert _okres_po_nazwie(spolka, "2026").status == "zamkniety"
    assert spolka.conn.execute("SELECT COUNT(*) FROM faktura_zakupu WHERE id = ?", (faktura_id,)).fetchone()[0] == 1


def _okres_2026_id(spolka: Spolka) -> int:
    return uslugi_ksiegi.okresy(spolka.conn)[0].id


def _zamknij_z_zatwierdzeniem(spolka: Spolka, *, data_zatwierdzenia: date | None, bez_zatwierdzenia: bool = False):
    return uslugi_rozliczenie.zamknij_okres_obrotowy(
        spolka.cfg,
        spolka.conn,
        _okres_2026_id(spolka),
        data_zatwierdzenia=data_zatwierdzenia,
        bez_zatwierdzenia=bez_zatwierdzenia,
        kontekst=kontekst_testowy("zamknięcie okresu"),
    )


def _ustaw_podstawe_upadlosci(spolka: Spolka) -> None:
    """Okres ma podstawę zamknięcia „ogłoszenie upadłości”, czyli okres kończy się dzień przed ogłoszeniem."""
    spolka.conn.execute(
        "UPDATE okres_obrotowy SET podstawa_zamkniecia = 'ogloszenie_upadlosci' WHERE id = ?",
        (_okres_2026_id(spolka),),
    )


def _ustaw_likwidacje(spolka: Spolka) -> None:
    """Likwidacja otwarta 1.01.2027: okres 2026 staje się „okresem przed likwidacją”. Otwarcie idzie przez usługę
    `likwidacja.otworz`, bo baza nie pozwala zmieniać otwarcia zwykłym zapisem."""
    uslugi_likwidacja.otworz(
        spolka.cfg,
        spolka.conn,
        kontekst_testowy("otwarcie likwidacji"),
        data_tekst="2027-01-01",
        podstawa="uchwała 1/2027 o likwidacji",
        dzis=date(2027, 1, 2),
    )


def test_granica_zatwierdzenia_ma_wlasny_zegar(spolka, monkeypatch):
    """Górna granica daty zatwierdzenia korzysta z osobnej funkcji zegara. Zegar miesiąca (`_dzis`) jej nie dotyczy."""
    monkeypatch.setattr(uslugi_rozliczenie, "_dzis_do_zatwierdzenia", lambda: date(2027, 1, 10))
    okres = uslugi_ksiegi.okresy(spolka.conn)[0]
    with pytest.raises(uslugi_rozliczenie.RozliczenieError) as odmowa:
        uslugi_rozliczenie._sprawdz_zatwierdzenie_sprawozdania(
            spolka.conn, okres, date(2027, 1, 20), bez_zatwierdzenia=False
        )
    assert odmowa.value.kod == "rozliczenie.zatwierdzenie_sprawozdania"
    uslugi_rozliczenie._sprawdz_zatwierdzenie_sprawozdania(
        spolka.conn, okres, date(2027, 1, 10), bez_zatwierdzenia=False
    )


def test_okres_z_upadloscia_zamyka_sie_bez_daty_bez_uchwaly(spolka):
    """Okres przed ogłoszeniem upadłości zamyka się bez daty po świadomym potwierdzeniu. Program nie dopisuje
    uchwały, więc nie liczy od niej terminu na KRS."""
    _ustaw_podstawe_upadlosci(spolka)
    _zamknij_z_zatwierdzeniem(spolka, data_zatwierdzenia=None, bez_zatwierdzenia=True)
    assert _okres_po_nazwie(spolka, "2026").status == "zamkniety"
    assert _uchwaly_w_dzienniku(spolka.conn) == []


def test_okres_z_upadloscia_z_data_pisze_uchwale_jak_zwykly(spolka, monkeypatch):
    """Podana data działa jak przy zwykłym okresie: jest sprawdzana i zapisywana jako uchwała."""
    monkeypatch.setattr(uslugi_rozliczenie, "_dzis_do_zatwierdzenia", lambda: date(2027, 6, 20))
    _ustaw_podstawe_upadlosci(spolka)
    _zamknij_z_zatwierdzeniem(spolka, data_zatwierdzenia=date(2027, 6, 20))
    assert _okres_po_nazwie(spolka, "2026").status == "zamkniety"
    assert _uchwaly_w_dzienniku(spolka.conn) == [("2027-06-20", "2026-12-31")]


def test_okres_przed_likwidacja_bez_daty_zamyka_sie_bez_uchwaly(spolka):
    _ustaw_likwidacje(spolka)
    _zamknij_z_zatwierdzeniem(spolka, data_zatwierdzenia=None, bez_zatwierdzenia=True)
    assert _okres_po_nazwie(spolka, "2026").status == "zamkniety"
    assert _uchwaly_w_dzienniku(spolka.conn) == []


def test_okres_przed_likwidacja_z_data_pisze_uchwale_jak_zwykly(spolka, monkeypatch):
    monkeypatch.setattr(uslugi_rozliczenie, "_dzis_do_zatwierdzenia", lambda: date(2027, 6, 20))
    _ustaw_likwidacje(spolka)
    _zamknij_z_zatwierdzeniem(spolka, data_zatwierdzenia=date(2027, 6, 20))
    assert _okres_po_nazwie(spolka, "2026").status == "zamkniety"
    assert _uchwaly_w_dzienniku(spolka.conn) == [("2027-06-20", "2026-12-31")]


def test_okres_przed_likwidacja_bez_daty_i_bez_potwierdzenia_odmawia(spolka):
    """Bez daty i bez potwierdzenia odmowa mówi, że w tej sprawie źródła są rozbieżne i decyduje jednostka.
    Odmowa nie powołuje art. 12 ust. 4 dla tego okresu."""
    _ustaw_likwidacje(spolka)
    with pytest.raises(uslugi_rozliczenie.RozliczenieError) as odmowa:
        _zamknij_z_zatwierdzeniem(spolka, data_zatwierdzenia=None)
    assert odmowa.value.kod == "rozliczenie.zatwierdzenie_sprawozdania"
    assert "decyduje jednostka" in str(odmowa.value)
    assert "art. 12 ust. 4" not in str(odmowa.value)
    assert _okres_po_nazwie(spolka, "2026").status == "otwarty"


def test_zwykly_okres_bez_daty_odmawia_nawet_z_potwierdzeniem(spolka):
    """Potwierdzenie bez daty działa tylko dla okresu przed likwidacją albo upadłością. Pozostałe okresy wymagają daty."""
    with pytest.raises(uslugi_rozliczenie.RozliczenieError) as odmowa:
        _zamknij_z_zatwierdzeniem(spolka, data_zatwierdzenia=None, bez_zatwierdzenia=True)
    assert odmowa.value.kod == "rozliczenie.zatwierdzenie_sprawozdania"
    assert "art. 12 ust. 4" in str(odmowa.value)
    assert _okres_po_nazwie(spolka, "2026").status == "otwarty"
    assert _uchwaly_w_dzienniku(spolka.conn) == []


def test_zwykly_okres_bez_zadnej_decyzji_odmawia(spolka):
    with pytest.raises(uslugi_rozliczenie.RozliczenieError) as odmowa:
        _zamknij_z_zatwierdzeniem(spolka, data_zatwierdzenia=None)
    assert odmowa.value.kod == "rozliczenie.zatwierdzenie_sprawozdania"
    assert _okres_po_nazwie(spolka, "2026").status == "otwarty"


def test_data_i_bez_zatwierdzenia_razem_odmawia(spolka, monkeypatch):
    monkeypatch.setattr(uslugi_rozliczenie, "_dzis_do_zatwierdzenia", lambda: date(2027, 6, 20))
    _ustaw_podstawe_upadlosci(spolka)
    with pytest.raises(uslugi_rozliczenie.RozliczenieError) as odmowa:
        _zamknij_z_zatwierdzeniem(spolka, data_zatwierdzenia=date(2027, 6, 20), bez_zatwierdzenia=True)
    assert odmowa.value.kod == "rozliczenie.zatwierdzenie_sprawozdania"
    assert _okres_po_nazwie(spolka, "2026").status == "otwarty"
    assert _uchwaly_w_dzienniku(spolka.conn) == []
