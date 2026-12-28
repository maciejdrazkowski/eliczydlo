"""Ekran „Wspólnicy spółki cywilnej” w oknie: widzi go tylko spółka cywilna, a ekrany PIT-u
osoby fizycznej nie powstają przy spółce cywilnej (PIT płacą wspólnicy).

`QT_QPA_PLATFORM=offscreen` ustawione domyślnie w `conftest.py`. Podmiot powstaje procedurą
`uslugi.inicjacja.zaloz_podmiot`, tak jak w `test_gui_nawigacja_forma_prawna.py`.

Okno i jego testy idą tylko w Actions (`tests.yml`), lokalnie wystarczy `py_compile`.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.gui.okno_glowne import OknoGlowne
from eliczydlo.gui import dialogi_wspolnik as panel_modul
from eliczydlo.gui.screens import wspolnicy_spolki as wspolnicy_modul
from eliczydlo.gui.screens.wspolnicy_spolki import _POL_DODAJ, _POL_WSPOLNICY, EkranWspolnicySpolki
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.kpir import model as kpir_model
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import spolka_cywilna as uslugi_spolka
from tests.conftest import NIP_TESTOWY, kontekst_testowy

NIP_SPOLKA_CYWILNA = "6312000059"
ROK = 2026


def _zaloz(katalog: Path, nip: str, nazwa: str, rejestr: Path, forma: str):
    return inicjacja.zaloz_podmiot(
        katalog,
        kontekst=kontekst_testowy(reason="test wspólników", nip=nip),
        nip=nip,
        nazwa=nazwa,
        data_rozpoczecia=date(2026, 1, 1),
        sekrety_katalog=(katalog.parent / "sekrety").as_posix(),
        rejestr=rejestr,
        forma_prawna=forma,
    )


@pytest.fixture
def podmioty(tmp_path, _rejestr_podmiotow_pod_tmp):
    """JDG i spółka cywilna obok siebie, każda z własną bazą i `config.toml`."""
    (tmp_path / "sekrety").mkdir()
    jdg = _zaloz(tmp_path / "firma-jdg", NIP_TESTOWY, "Firma JDG", _rejestr_podmiotow_pod_tmp, "jdg")
    cywilna = _zaloz(
        tmp_path / "firma-cywilna", NIP_SPOLKA_CYWILNA, "Spółka cywilna", _rejestr_podmiotow_pod_tmp, "sp_cywilna"
    )
    return jdg, cywilna


def _okno(qtbot, pomost_zadan, wynik) -> tuple[OknoGlowne, WatekBazy]:
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    watek = WatekBazy(cfg, cfg.sciezka("baza_danych"))
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    stan = StanAplikacji(srodowisko_domyslne="test")
    okno = OknoGlowne(cfg, watek, stan)
    qtbot.addWidget(okno)
    return okno, watek


def test_okno_spolki_cywilnej_ma_ekran_wspolnikow_i_kpir(qtbot, podmioty, pomost_zadan):
    """Spółka cywilna dostaje swój ekran wspólników i KPiR (tę samą księgę co JDG)."""
    _jdg, cywilna = podmioty
    okno, watek = _okno(qtbot, pomost_zadan, cywilna)
    try:
        assert okno._ekran_wspolnicy_spolki is not None
        assert isinstance(okno._ekran_wspolnicy_spolki, EkranWspolnicySpolki)
        assert "wspolnicy_spolki" in okno._numer_ekranu
        assert "ksiega" in okno._numer_ekranu
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_okno_spolki_cywilnej_nie_buduje_ekranow_pit(qtbot, podmioty, pomost_zadan):
    """PIT osoby fizycznej należy do JDG. Przy spółce cywilnej ekran nie powstaje, więc
    nawigacja go nie pokazuje i nikt nie dojdzie do odmowy po kliknięciu."""
    _jdg, cywilna = podmioty
    okno, watek = _okno(qtbot, pomost_zadan, cywilna)
    try:
        assert okno._ekran_podatki is None
        assert okno._ekran_ryczalt is None
        assert okno._ekran_podsumowanie_miesiaca is None
        assert okno._ekran_rozliczenie_roczne is None
        assert okno._ekran_pit11_danina is None
        assert okno._ekran_profile_podatkowe is None
        assert okno._ekran_profile_ubezpieczeniowe is None
        for klucz in ("podatki", "ryczalt", "podsumowanie_miesiaca", "rozliczenie_roczne", "pit11_danina"):
            assert klucz not in okno._numer_ekranu, klucz
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_okno_jdg_nie_ma_ekranu_wspolnikow(qtbot, podmioty, pomost_zadan):
    """Ekran wspólników jest tylko dla spółki cywilnej, a JDG ma swoje ekrany PIT-u."""
    jdg, _cywilna = podmioty
    okno, watek = _okno(qtbot, pomost_zadan, jdg)
    try:
        assert okno._ekran_wspolnicy_spolki is None
        assert "wspolnicy_spolki" not in okno._numer_ekranu
        assert okno._ekran_podatki is not None
        assert "podatki" in okno._numer_ekranu
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_dopisanie_wspolnika_z_ekranu_zapisuje_wiersz_i_pokazuje_liste(qtbot, podmioty, pomost_zadan):
    """Okno dopisuje wspólnika tą samą usługą co CLI: wiersz w bazie, a lista na ekranie
    odświeża się z bazy, nie z tego, co wpisano w polu."""
    _jdg, cywilna = podmioty
    cfg = core_config.wczytaj(sciezka_config=cywilna.plik_config)
    watek = WatekBazy(cfg, cfg.sciezka("baza_danych"))
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    try:
        ekran = EkranWspolnicySpolki(cfg, watek)
        qtbot.addWidget(ekran)
        ekran._nazwa.setText("Anna Testowa")
        ekran._udzial.setText("1/2")
        ekran._od.setText("2027-01-01")
        ekran._forma.setCurrentIndex(ekran._forma.findData("liniowy"))
        # Dopisanie zleca odczyt listy po swoim wyniku, więc czekamy na oba: lista ma pokazać wspólnika.
        with pomost_zadan.czekaj_na(qtbot, _POL_DODAJ, _POL_WSPOLNICY, timeout=5000):
            ekran._dodaj()
        qtbot.waitUntil(lambda: "Anna Testowa" in ekran._lista.toPlainText(), timeout=5000)
        assert "1/2" in ekran._lista.toPlainText()
        assert "liniowy" in ekran._lista.toPlainText()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_po_dopisaniu_forma_wraca_do_wybierz_formy(qtbot, podmioty, pomost_zadan):
    """Po dopisaniu wspólnika na skali pole formy wraca do pozycji „wybierz formę”. Następny wpis bez wyboru
    odmawia w usłudze (pusta forma), zamiast cicho dostać „skala” od poprzedniego wspólnika."""
    _jdg, cywilna = podmioty
    cfg = core_config.wczytaj(sciezka_config=cywilna.plik_config)
    watek = WatekBazy(cfg, cfg.sciezka("baza_danych"))
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    try:
        ekran = EkranWspolnicySpolki(cfg, watek)
        qtbot.addWidget(ekran)
        ekran._nazwa.setText("Anna Testowa")
        ekran._udzial.setText("1/2")
        ekran._od.setText("2027-01-01")
        ekran._forma.setCurrentIndex(ekran._forma.findData("skala"))
        with pomost_zadan.czekaj_na(qtbot, _POL_DODAJ, _POL_WSPOLNICY, timeout=5000):
            ekran._dodaj()
        qtbot.waitUntil(lambda: "Anna Testowa" in ekran._lista.toPlainText(), timeout=5000)
        assert ekran._forma.currentIndex() == 0
        assert ekran._forma.currentData() == ""
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_zakoncz_wspolnika_z_ekranu_zapisuje_koniec_udzialu(qtbot, podmioty, pomost_zadan):
    """Zakończenie udziału z ekranu idzie tą samą usługą co CLI: koniec okresu trafia do bazy."""
    _jdg, cywilna = podmioty
    cfg = core_config.wczytaj(sciezka_config=cywilna.plik_config)
    conn = db.polacz(cywilna.sciezka_bazy)
    try:
        uslugi_spolka.dodaj_wspolnika(
            cfg,
            conn,
            kontekst=kontekst_testowy("test ekranu"),
            nazwa="Anna Testowa",
            udzial=Fraction(1, 2),
            forma_opodatkowania="liniowy",
            obowiazuje_od=date(2027, 1, 1),
        )
    finally:
        conn.close()

    watek = WatekBazy(cfg, cfg.sciezka("baza_danych"))
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    try:
        ekran = EkranWspolnicySpolki(cfg, watek)
        qtbot.addWidget(ekran)
        with pomost_zadan.czekaj_na(qtbot, wspolnicy_modul._POL_WSPOLNICY, timeout=10000):
            ekran.odswiez_liste()
        qtbot.waitUntil(lambda: ekran._wybor.count() == 1, timeout=5000)
        ekran._do.setText("2027-06-30")
        with pomost_zadan.czekaj_na(qtbot, wspolnicy_modul._POL_ZAKONCZ, wspolnicy_modul._POL_WSPOLNICY, timeout=10000):
            ekran._zakoncz()

        conn = db.polacz(cywilna.sciezka_bazy)
        try:
            do = conn.execute("SELECT obowiazuje_do FROM wspolnik_spolki").fetchone()[0]
        finally:
            conn.close()
        assert do == "2027-06-30"
        qtbot.waitUntil(lambda: "do 2027-06-30" in ekran._lista.toPlainText(), timeout=5000)
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_policz_zaliczki_z_ekranu_zapisuje_zaliczke_kazdego_wspolnika(qtbot, podmioty, pomost_zadan):
    # Przychód spółki 20 000 zł netto w styczniu 2027, dwóch wspólników po 1/2 na liniowym: dochód udziału
    # 10 000 zł, zaliczka 19 % = 1 900 zł każdemu (art. 30c ust. 1 PIT). Wiersze zaliczek to skutek przycisku.
    _jdg, cywilna = podmioty
    cfg = core_config.wczytaj(sciezka_config=cywilna.plik_config)
    conn = db.polacz(cywilna.sciezka_bazy)
    try:
        kpir_model.zapisz_remanent_poczatkowy(conn, rok=2027, data_spisu=date(2027, 1, 1), wartosc=Decimal("0"))
        kpir_model.zaksieguj_przychod(
            conn,
            rok=2027,
            miesiac="2027-01",
            data_zdarzenia=date(2027, 1, 15),
            kraj_kontrahenta="PL",
            nip_kontrahenta="1111111111",
            nazwa_kontrahenta="Kontrahent Testowy",
            opis="Usługa",
            kwota_netto=Decimal("20000.00"),
            nip_pracodawcow=[],
        )
        for nazwa in ("Wspólnik A", "Wspólnik B"):
            uslugi_spolka.dodaj_wspolnika(
                cfg,
                conn,
                kontekst=kontekst_testowy("test spółki"),
                nazwa=nazwa,
                udzial=Fraction(1, 2),
                forma_opodatkowania="liniowy",
                obowiazuje_od=date(2027, 1, 1),
            )
        for wspolnik in uslugi_spolka.wspolnicy(cfg, conn):
            uslugi_spolka.zapisz_skladki_z_napisu(
                cfg,
                conn,
                kontekst=kontekst_testowy("test spółki"),
                wspolnik_id=wspolnik.id,
                miesiac="2027-01",
                spoleczne="0",
                zdrowotna="0",
            )
    finally:
        conn.close()

    watek = WatekBazy(cfg, cfg.sciezka("baza_danych"))
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    try:
        ekran = EkranWspolnicySpolki(cfg, watek)
        qtbot.addWidget(ekran)
        ekran._miesiac.setText("2027-01")
        with pomost_zadan.czekaj_na(qtbot, wspolnicy_modul._POL_POLICZ, wspolnicy_modul._POL_ZALICZKI, timeout=10000):
            ekran._przycisk_policz.click()
        qtbot.waitUntil(lambda: "Wspólnik B" in ekran._zaliczki.toPlainText(), timeout=5000)

        conn = db.polacz(cywilna.sciezka_bazy)
        try:
            wiersze = conn.execute(
                "SELECT miesiac, dochod_udzialu_grosze, zaliczka_grosze FROM zaliczka_wspolnika ORDER BY wspolnik_id"
            ).fetchall()
        finally:
            conn.close()
        assert [tuple(w) for w in wiersze] == [("2027-01", 1000000, 190000), ("2027-01", 1000000, 190000)]
        assert "Wspólnik A (udział 1/2)" in ekran._zaliczki.toPlainText()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_ustaw_okres_wpisuje_miesiac_bez_odczytu_a_odswiez_czyta_zaliczki(qtbot, podmioty, pomost_zadan, monkeypatch):
    """Miesiąc z nagłówka wchodzi do pola i nic nie czyta; zaliczki zleca dopiero `odswiez`."""
    _jdg, cywilna = podmioty
    cfg = core_config.wczytaj(sciezka_config=cywilna.plik_config)
    watek = WatekBazy(cfg, cfg.sciezka("baza_danych"))
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    try:
        ekran = EkranWspolnicySpolki(cfg, watek)
        qtbot.addWidget(ekran)
        odczyty: list[tuple[object, ...]] = []
        wyslij_oryginalny = ekran._kontekst.wyslij

        def licznik(*a, **k):
            odczyty.append(a)
            return wyslij_oryginalny(*a, **k)

        monkeypatch.setattr(ekran._kontekst, "wyslij", licznik)

        ekran.ustaw_okres("2027-01")

        assert ekran._miesiac.text() == "2027-01"
        assert odczyty == []

        with pomost_zadan.czekaj_na(qtbot, wspolnicy_modul._POL_ZALICZKI, timeout=10000):
            ekran.odswiez()
        assert len(odczyty) == 1
        assert "2027-01" in ekran._zaliczki.toPlainText()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_poprawka_w_oknie_pokazuje_dane_wybranego_wspolnika_i_nie_zgaduje_formy(qtbot, podmioty, pomost_zadan):
    # Wspólnik na skali: poprawka ma pokazać jego udział, datę i formę, a forma dopisania nie ma wartości domyślnej.
    _jdg, cywilna = podmioty
    cfg = core_config.wczytaj(sciezka_config=cywilna.plik_config)
    conn = db.polacz(cywilna.sciezka_bazy)
    try:
        uslugi_spolka.dodaj_wspolnika(
            cfg,
            conn,
            kontekst=kontekst_testowy("test ekranu"),
            nazwa="Anna Testowa",
            udzial=Fraction(1, 2),
            forma_opodatkowania="skala",
            obowiazuje_od=date(2027, 1, 1),
        )
    finally:
        conn.close()

    watek = WatekBazy(cfg, cfg.sciezka("baza_danych"))
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    try:
        ekran = EkranWspolnicySpolki(cfg, watek)
        qtbot.addWidget(ekran)
        with pomost_zadan.czekaj_na(qtbot, wspolnicy_modul._POL_WSPOLNICY, timeout=10000):
            ekran.odswiez_liste()
        qtbot.waitUntil(lambda: ekran._wybor.count() == 1, timeout=5000)
        assert ekran._popraw_udzial.text() == "1/2"
        assert ekran._popraw_forma.currentData() == "skala"
        assert ekran._popraw_od.text() == "2027-01-01"
        assert "nr 1" in ekran._wybor.itemText(0)
        assert ekran._forma.currentData() == ""
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_odmowa_cofniecia_zaliczek_odblokowuje_ekran(qtbot, podmioty, pomost_zadan, monkeypatch):
    """Odmowa cofnięcia (miesiąc bez zaliczek) wraca do ekranu: zasłona znika, przyciski są znów aktywne.
    Bez trasy błędu dla polecenia cofnięcia odmowa szła do okna głównego, a zasłona zostawała na ekranie."""
    _jdg, cywilna = podmioty
    cfg = core_config.wczytaj(sciezka_config=cywilna.plik_config)
    watek = WatekBazy(cfg, cfg.sciezka("baza_danych"))
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    bledy: list[str] = []
    monkeypatch.setattr(wspolnicy_modul, "pokaz_blad_domenowy", lambda _rodzic, wyjatek: bledy.append(str(wyjatek)))
    try:
        ekran = EkranWspolnicySpolki(cfg, watek)
        qtbot.addWidget(ekran)
        ekran._miesiac.setText("2027-01")
        ekran._przycisk_cofnij.click()
        qtbot.waitUntil(lambda: len(bledy) == 1, timeout=5000)
        assert "Za 2027-01 nie ma zapisanych zaliczek wspólników." in bledy[0]
        assert ekran._zaslona.isHidden()
        assert ekran._przycisk_cofnij.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()


def _dwaj_wspolnicy(cywilna, cfg):
    conn = db.polacz(cywilna.sciezka_bazy)
    try:
        a = uslugi_spolka.dodaj_wspolnika(
            cfg,
            conn,
            kontekst=kontekst_testowy("test ekranu"),
            nazwa="Wspólnik A",
            udzial=Fraction(1, 2),
            forma_opodatkowania="liniowy",
            obowiazuje_od=date(2027, 1, 1),
        )
        b = uslugi_spolka.dodaj_wspolnika(
            cfg,
            conn,
            kontekst=kontekst_testowy("test ekranu"),
            nazwa="Wspólnik B",
            udzial=Fraction(1, 2),
            forma_opodatkowania="liniowy",
            obowiazuje_od=date(2027, 1, 1),
        )
    finally:
        conn.close()
    return a, b


def test_odswiezenie_listy_zostawia_wybranego_wspolnika(qtbot, podmioty, pomost_zadan):
    """Odświeżenie listy zostawia wybranego wspólnika i jego wpisane kwoty. Bez tego składki wpisane dla B
    po odświeżeniu lądowały na A, który był pierwszy na liście."""
    _jdg, cywilna = podmioty
    cfg = core_config.wczytaj(sciezka_config=cywilna.plik_config)
    _a, b = _dwaj_wspolnicy(cywilna, cfg)
    watek = WatekBazy(cfg, cfg.sciezka("baza_danych"))
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    try:
        ekran = EkranWspolnicySpolki(cfg, watek)
        qtbot.addWidget(ekran)
        with pomost_zadan.czekaj_na(qtbot, wspolnicy_modul._POL_WSPOLNICY, timeout=10000):
            ekran.odswiez_liste()
        qtbot.waitUntil(lambda: ekran._wybor.count() == 2, timeout=5000)
        ekran._wybor.setCurrentIndex(ekran._wybor.findData(b.id))
        ekran._skladki_spoleczne.setText("1234,56")
        ekran._do.setText("2027-06-30")
        with pomost_zadan.czekaj_na(qtbot, wspolnicy_modul._POL_WSPOLNICY, timeout=10000):
            ekran.odswiez_liste()
        qtbot.waitUntil(lambda: ekran._zaslona.isHidden(), timeout=5000)
        assert ekran._wybor.currentData() == b.id
        assert ekran._skladki_spoleczne.text() == "1234,56"
        assert ekran._do.text() == "2027-06-30"
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_zniknieciu_wybranego_wspolnika_czysci_skladki_i_do(qtbot, podmioty, pomost_zadan):
    """Gdy wybrany wspólnik zniknie z listy, wybór przechodzi na pierwszego, a kwoty składek i data „Do”
    nie zostają: nie mogą pójść na innego wspólnika."""
    _jdg, cywilna = podmioty
    cfg = core_config.wczytaj(sciezka_config=cywilna.plik_config)
    a, b = _dwaj_wspolnicy(cywilna, cfg)
    watek = WatekBazy(cfg, cfg.sciezka("baza_danych"))
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    try:
        ekran = EkranWspolnicySpolki(cfg, watek)
        qtbot.addWidget(ekran)
        with pomost_zadan.czekaj_na(qtbot, wspolnicy_modul._POL_WSPOLNICY, timeout=10000):
            ekran.odswiez_liste()
        qtbot.waitUntil(lambda: ekran._wybor.count() == 2, timeout=5000)
        ekran._wybor.setCurrentIndex(ekran._wybor.findData(b.id))
        ekran._skladki_spoleczne.setText("1234,56")
        ekran._skladki_zdrowotna.setText("500,00")
        ekran._do.setText("2027-06-30")

        conn = db.polacz(cywilna.sciezka_bazy)
        try:
            uslugi_spolka.usun_wspolnika(
                cfg, conn, kontekst=kontekst_testowy("test ekranu"), wspolnik_id=b.id
            )
        finally:
            conn.close()

        with pomost_zadan.czekaj_na(qtbot, wspolnicy_modul._POL_WSPOLNICY, timeout=10000):
            ekran.odswiez_liste()
        qtbot.waitUntil(lambda: ekran._zaslona.isHidden(), timeout=5000)
        assert ekran._wybor.count() == 1
        assert ekran._wybor.currentData() == a.id
        assert ekran._skladki_spoleczne.text() == ""
        assert ekran._skladki_zdrowotna.text() == ""
        assert ekran._do.text() == ""
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_panel_wspolnika_zmiana_miesiaca_czysci_komunikat_i_odrzuca_spozniona_skladke(
    qtbot, podmioty, pomost_zadan
):
    """Składka policzona za sierpień nie zostaje w komunikacie po przejściu na wrzesień, a spóźniona odpowiedź
    składki za sierpień nie wpisuje się pod nowy miesiąc (jak w dialogach DRA)."""
    from eliczydlo.gui.dialogi_wspolnik import PanelWspolnika

    _jdg, cywilna = podmioty
    cfg = core_config.wczytaj(sciezka_config=cywilna.plik_config)
    watek = WatekBazy(cfg, cfg.sciezka("baza_danych"))
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    try:
        panel = PanelWspolnika(cfg, watek, okres="2026-08")
        qtbot.addWidget(panel)

        panel._komunikat.setText("Składka zdrowotna za sierpień: 432,54 zł")
        panel._zlecony_okres_skladki = "2026-08"

        panel.ustaw_okres("2026-09")

        assert panel._komunikat.text() == ""
        assert panel._pole_miesiac.text() == "2026-09"

        # Spóźniona odpowiedź składki za sierpień, już po przejściu na wrzesień: nie wpisuje się.
        panel._wynik_gotowy(panel_modul._POL_SKLADKA, "Składka za sierpień: 999,99 zł")
        assert panel._komunikat.text() == ""
    finally:
        watek.zatrzymaj()
        watek.wait()
