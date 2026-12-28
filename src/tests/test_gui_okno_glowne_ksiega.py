"""Okno główne przy księdze KPiR: „Wynagrodzenie w naturze” i „Korekta VAT po utracie zwolnienia”.

Ekran KPiR tylko emituje sygnał, a `okno_glowne` woła te same funkcje co CLI i strona
(`polecenia.ustaw_wynagrodzenie_natura`, `polecenia.korekta_vat_po_utracie`). Test przechodzi
przez prawdziwy `WatekBazy` i sprawdza dwie rzeczy: wiersz w bazie oraz to, że księga dostała
odpowiedź z bazy (przy korekcie wiersz, którego przed zapisem w księdze nie było).

Wartości liczone ręcznie, tak jak w `test_kpir_korekta_vat_utrata.py` i `test_gui_ksiega_natura.py`:
- natura: 4 826,00 zł z listy płac za sierpień, równe kolumnie 14 wpisu, więc dopuszczalne,
- korekta za wrzesień 2026: VAT 115,00 zł z zakupu Z0 (netto 500,00 zł), bez kosztów w miesiącu,
  czyli przychód 115,00 zł i redukcja kosztów 0,00 zł.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from eliczydlo.core import db  # noqa: E402
from eliczydlo.core.config import Konfiguracja  # noqa: E402
from eliczydlo.gui import polecenia  # noqa: E402
from eliczydlo.gui.okno_glowne import (  # noqa: E402
    _POL_KOREKTA_VAT,
    _POL_KSIEGA,
    _POL_NATURA,
    _POL_PULPIT,
    OknoGlowne,
)
from PySide6.QtWidgets import QMessageBox  # noqa: E402
from eliczydlo.gui.stan_aplikacji import StanAplikacji  # noqa: E402
from eliczydlo.gui.watek_bazy import WatekBazy  # noqa: E402
from eliczydlo.kpir import model as kpir_model  # noqa: E402
from eliczydlo.podatki import profil as podatki_profil  # noqa: E402
from eliczydlo.uslugi import zwolnienie_vat as uslugi_zwolnienie_vat  # noqa: E402
from tests.conftest import (  # noqa: E402
    NIP_TESTOWY,
    kontekst_testowy,
    oznacz_podmiot,
    zasiej_zbieg_tytulow,
)
from tests.test_kpir_korekta_vat_utrata import _zaksieguj_zakup_zwolniony  # noqa: E402
from tests.test_vat_utrata_cd import _scenariusz_utraty  # noqa: E402

ROK = 2026


def _cfg(tmp_path: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
            "dzialalnosc": {"data_rozpoczecia": date(2025, 1, 1)},
            "sciezki": {"eksport": "eksport", "baza_danych": "test.db"},
            "backup": {"zrzuty_katalog_lokalny": "dane/backup", "cele": []},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {"kod_urzedu_skarbowego": "0202"},
        },
    )


def _baza_z_wynagrodzeniem(conn) -> int:
    """Remanent początkowy i jeden wpis kolumny 14 za sierpień. Zwraca id wpisu KPiR."""
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=ROK, data_spisu=date(ROK, 7, 14), wartosc=Decimal("0")
    )
    return kpir_model.zaksieguj_wynagrodzenia_listy(
        conn,
        rok=ROK,
        miesiac="2026-08",
        data_zdarzenia=date(2026, 8, 31),
        numer_dowodu="Lista płac nr 1",
        opis="Lista płac nr 1 za 08.2026",
        kol14=Decimal("4826.00"),
        zrodlo_id=1,
    )


def _baza_z_utrata_zwolnienia(cfg, conn) -> None:
    """Profil z utratą zwolnienia w sierpniu, zakup Z0 z marca ustalony jako związany ze sprzedażą.
    Ten sam scenariusz co w `test_kpir_korekta_vat_utrata.py`."""
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="zwolniony",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy W Bolesławcu",
        adres_urzedu="ul. Testowa 1",
    )
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=ROK, data_spisu=date(ROK, 7, 14), wartosc=Decimal("0")
    )
    _scenariusz_utraty(conn)
    # Korekta zdejmuje tylko VAT, który wszedł do kosztu, więc zakup księguje usługa KPiR (brutto).
    z0 = _zaksieguj_zakup_zwolniony(
        cfg, conn, numer="F/Z0", wplyw="2026-03-10", netto="500.00", vat="115.00"
    )
    uslugi_zwolnienie_vat.ustaw_zwiazek_zakupu(cfg, conn, z0, kontekst=kontekst_testowy("zakup z marca"))


def _kwota_natury(sciezka_bazy: Path, wpis_id: int) -> str:
    conn = db.polacz(sciezka_bazy)
    try:
        return conn.execute(
            "SELECT kwota FROM wynagrodzenie_natura WHERE kpir_wpis_id = ?", (wpis_id,)
        ).fetchone()[0]
    finally:
        conn.close()


def _wpis_korekty(sciezka_bazy: Path, miesiac: str) -> tuple[Decimal, Decimal]:
    conn = db.polacz(sciezka_bazy)
    try:
        wiersze = conn.execute(
            "SELECT kol10_pozostale_przychody, kol15_pozostale_wydatki FROM kpir_wpis "
            "WHERE miesiac = ? AND zrodlo_typ = 'dowod_wewnetrzny' AND kol8_opis LIKE 'Korekta kosztu o VAT%'",
            (miesiac,),
        ).fetchall()
    finally:
        conn.close()
    assert len(wiersze) == 1
    przychod, koszt = (Decimal(x) for x in wiersze[0])
    return przychod, koszt


@pytest.fixture
def okno_ksiegi(qtbot, pomost_zadan):
    """Fabryka okna głównego na świeżej bazie. `przygotuj(cfg, conn)` zasiewa bazę przed startem
    wątku; okno otwiera się na roku 2026 i czeka, aż pulpit i księga dostaną pierwsze dane."""
    watki: list[WatekBazy] = []

    def fabryka(tmp_path: Path, przygotuj):
        cfg = _cfg(tmp_path)
        sciezka_bazy = tmp_path / "test.db"
        conn = db.polacz(sciezka_bazy)
        try:
            db.migruj(conn)
            zasiej_zbieg_tytulow(conn)
            oznacz_podmiot(conn)
            wynik = przygotuj(cfg, conn)
        finally:
            conn.close()

        watek = WatekBazy(cfg, sciezka_bazy)
        watki.append(watek)
        pomost_zadan.sledz(watek)
        with qtbot.waitSignal(watek.gotowy, timeout=5000):
            watek.start()

        stan = StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test")
        with pomost_zadan.czekaj_na(qtbot, _POL_PULPIT, _POL_KSIEGA):
            okno = OknoGlowne(cfg, watek, stan)
            qtbot.addWidget(okno)
        return okno, sciezka_bazy, wynik

    yield fabryka
    for watek in watki:
        watek.zatrzymaj()
        watek.wait()


def test_wejscie_na_ksiege_czyta_wiersze_od_nowa(qtbot, tmp_path, pomost_zadan, okno_ksiegi, monkeypatch):
    """Przejście na Księgę zleca odczyt wierszy KPiR i nie pokazuje stanu z chwili budowy okna. Zapis zrobiony na
    innym ekranie po starcie musi być widoczny od razu. Przed poprawką przejście nie zlecało żadnego odczytu, więc
    licznik zostałby na zerze."""
    okno, sciezka_bazy, _ = okno_ksiegi(tmp_path, lambda _cfg, conn: _baza_z_wynagrodzeniem(conn))
    ekran = okno._ekran_ksiega
    assert ekran is not None
    przed = len(ekran._wszystkie_wiersze)

    # Wiersz dopisany już po otwarciu okna, innym połączeniem, jak zapis z innego ekranu.
    conn = db.polacz(sciezka_bazy)
    try:
        kpir_model.zaksieguj_wynagrodzenia_listy(
            conn,
            rok=ROK,
            miesiac="2026-09",
            data_zdarzenia=date(2026, 9, 30),
            numer_dowodu="Lista płac nr 2",
            opis="Lista płac nr 2 za 09.2026",
            kol14=Decimal("100.00"),
            zrodlo_id=1,
        )
        conn.commit()
    finally:
        conn.close()

    odczyty: list[str] = []
    oryginal = polecenia.pobierz_wiersze_ksiegi

    def liczony(*args, **kwargs):
        odczyty.append("ksiega")
        return oryginal(*args, **kwargs)

    monkeypatch.setattr(polecenia, "pobierz_wiersze_ksiegi", liczony)

    with pomost_zadan.czekaj_na(qtbot, _POL_KSIEGA):
        okno._przelacz_ekran_nawigacji(okno._stos_ekranow.indexOf(ekran))

    assert odczyty == ["ksiega"]
    assert len(ekran._wszystkie_wiersze) == przed + 1


def test_natura_z_ksiegi_zapisuje_kwote_i_odswieza_ksiege(qtbot, tmp_path, pomost_zadan, okno_ksiegi):
    okno, sciezka_bazy, wpis_id = okno_ksiegi(
        tmp_path, lambda _cfg, conn: _baza_z_wynagrodzeniem(conn)
    )
    ekran = okno._ekran_ksiega
    assert ekran is not None

    with pomost_zadan.czekaj_na(qtbot, _POL_NATURA, _POL_KSIEGA):
        ekran.natura_zadana.emit(wpis_id, "4826,00")

    assert _kwota_natury(sciezka_bazy, wpis_id) == "4826.00"
    assert any(w.id == wpis_id for w in ekran._wszystkie_wiersze)


def test_korekta_vat_z_ksiegi_zapisuje_wpis_i_odswieza_ksiege(
    qtbot, tmp_path, pomost_zadan, okno_ksiegi, monkeypatch
):
    okno, sciezka_bazy, _ = okno_ksiegi(tmp_path, _baza_z_utrata_zwolnienia)
    ekran = okno._ekran_ksiega
    assert ekran is not None
    # Przed zapisem w księdze nie ma wiersza korekty, więc jego obecność po odpowiedzi to dowód odświeżenia.
    assert not any(w.kol8_opis.startswith("Korekta kosztu o VAT") for w in ekran._wszystkie_wiersze)
    pokazane: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "information", lambda parent, tytul, tekst, *a, **kw: pokazane.append(tekst)
    )

    with pomost_zadan.czekaj_na(qtbot, _POL_KOREKTA_VAT, _POL_KSIEGA):
        ekran.korekta_vat_zadana.emit(ROK)

    przychod, koszt = _wpis_korekty(sciezka_bazy, "2026-09")
    assert przychod == Decimal("115.00")
    assert koszt == Decimal("0")
    assert any(w.kol8_opis.startswith("Korekta kosztu o VAT") for w in ekran._wszystkie_wiersze)
    # Ręcznie: VAT 115,00 zł (netto 500,00 zł × 23 %), bez kosztów w miesiącu, redukcja 0,00 zł,
    # przychód 115,00 zł. Okno ma pokazać to samo, co CLI i strona, bez szukania w księdze.
    assert pokazane == [
        "Korekta kosztu o VAT zapisana za 2026-09: VAT 115,00 zł, "
        "koszty zmniejszone o 0,00 zł, przychód 115,00 zł."
    ]


def test_ostrzezenie_natury_pokazuje_sie_w_karcie_ksiegi_i_chowa_sie_bez_wpisow(qtbot):
    """Etykieta ostrzeżenia o wpisach listy z naturą liczonej dwa razy: tekst widoczny, gdy `ustaw_ostrzezenie` dostaje
    zdanie, i ukryty, gdy dostaje `None` (wszystkie wpisy poprawne). Wpisy wykrywa `uslugi.place`; tu sprawdza się tylko
    wyświetlenie. Przed dodaniem etykiety ekran nie miał `ustaw_ostrzezenie` i test pada na atrybucie."""
    from eliczydlo.gui.screens.ksiega import EkranKsiega

    ekran = EkranKsiega()
    qtbot.addWidget(ekran)
    ekran.ustaw_ostrzezenie("Wpisy KPiR listy płac nr #7 są zaksięgowane przed poprawką natury.")
    assert ekran._etykieta_ostrzezenia.isVisibleTo(ekran)
    assert "#7" in ekran._etykieta_ostrzezenia.text()

    ekran.ustaw_ostrzezenie(None)
    assert not ekran._etykieta_ostrzezenia.isVisibleTo(ekran)
    assert ekran._etykieta_ostrzezenia.text() == ""
