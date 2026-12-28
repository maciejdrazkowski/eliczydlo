"""Dialog danych zeznania PIT-36 i karta ulg na ekranie Podatki.

Pola dialogu idą do `polecenia.zapisz_dane_pit36` jako napisy pod nazwami
parametrów usługi. Test pilnuje, że dialog nie gubi i nie dokłada żadnego pola
względem adaptera, i że napis z pola wraca bez spacji na brzegach.

Karta ulg działa na prawdziwym `WatekBazy`: dodanie dziecka zapisuje wiersz i
wpis w dzienniku, IKZE ponad limit odmawia bez wiersza, a usunięcie kasuje wiersz.
Asercje idą na bazę, nie na tekst okna."""

from __future__ import annotations

import inspect
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtWidgets import QComboBox, QDialog, QMessageBox

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import pliki_zdalne, polecenia
from eliczydlo.gui.dialogi_pit36_xml import DialogDanePit36, DialogUlgaPit36
from eliczydlo.gui.screens.podatki import EkranPodatki
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.podatki import pit36_dane, pit36_xml
from eliczydlo.podatki import profil as podatki_profil

NIP_MALZONKA = "1111111111"
ROK = 2026


def test_dialog_oddaje_pola_pod_nazwami_parametrow_uslugi(qtbot):
    dialog = DialogDanePit36(2026)
    qtbot.addWidget(dialog)
    dialog._pola["wojewodztwo"].setText("  mazowieckie ")

    parametry = set(inspect.signature(polecenia.zapisz_dane_pit36).parameters) - {"cfg", "conn", "rok", "kontekst"}
    wartosci = dialog.wartosci()

    assert set(wartosci) == parametry
    assert wartosci["wojewodztwo"] == "mazowieckie"
    assert wartosci["ulica"] == ""


def test_dialog_ulgi_oddaje_pola_rodzaju_pod_nazwami_adaptera_bez_wartosci_domyslnych(qtbot):
    parametry = set(inspect.signature(polecenia.dodaj_ulge_pit36).parameters) - {
        "cfg",
        "conn",
        "rok",
        "rodzaj",
        "kontekst",
    }
    dialog = DialogUlgaPit36(2026)
    qtbot.addWidget(dialog)
    assert dialog.rodzaj() is None
    assert dialog.wartosci() == {}

    for rodzaj, oczekiwane in (
        (
            "dziecko",
            {"imie", "nazwisko", "data_urodzenia", "pesel", "miesiace", "odlicza", "samotnie_wychowuje", "ma_orzeczenie", "pelnoletnie_ust6"},
        ),
        ("ikze", {"data_wplaty", "kwota"}),
        ("darowizna", {"rodzaj_darowizny", "nazwa", "identyfikator", "kraj", "kwota"}),
        ("internet", {"wydatki", "rok_pierwszego"}),
    ):
        dialog._rodzaj.setCurrentIndex(dialog._rodzaj.findData(rodzaj))
        wartosci = dialog.wartosci()
        assert set(wartosci) == oczekiwane
        assert set(wartosci) <= parametry
        # Program nie zgaduje: żadne pole nie startuje z wartością (ani kraju, ani „podatnik”).
        assert set(wartosci.values()) == {""}


def _wypelnij(dialog: DialogUlgaPit36, rodzaj: str, pola: dict[str, str]) -> None:
    dialog._rodzaj.setCurrentIndex(dialog._rodzaj.findData(rodzaj))
    for klucz, wartosc in pola.items():
        widzet = dialog._pola[klucz]
        if isinstance(widzet, QComboBox):
            widzet.setCurrentIndex(widzet.findData(wartosc))
        else:
            widzet.setText(wartosc)


def _dialog_ulgi(monkeypatch: pytest.MonkeyPatch, rodzaj: str, pola: dict[str, str]) -> None:
    """Dialog wpisany jak przez człowieka, a potem zatwierdzony."""

    def exec_(self: DialogUlgaPit36) -> QDialog.DialogCode:
        _wypelnij(self, rodzaj, pola)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(DialogUlgaPit36, "exec", exec_)


_DZIECKO = {
    "imie": "Jan",
    "nazwisko": "Testowy",
    "data_urodzenia": "2015-05-01",
    "pesel": "",
    "miesiace": "12",
    "odlicza": "podatnik",
}
_IKZE_PIERWSZA = {"data_wplaty": "2026-03-01", "kwota": "16000,00"}
_IKZE_PONAD_LIMIT = {"data_wplaty": "2026-09-01", "kwota": "957,01"}


def _cfg(tmp_path: Path) -> Konfiguracja:
    dane = {
        "baza": {"migracja_przy_starcie": True},
        "harmonogram": {"system": "schtasks"},
        "firma": {"nazwa": "Testowa Firma", "nip": "1122003017", "forma_prawna": "jdg"},
        "podatnik": {"imie": "Jan", "nazwisko": "Testowy", "data_urodzenia": date(1990, 1, 1)},
        "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
        "sciezki": {"eksport": "eksport", "biezace": "biezace", "baza_danych": "test.db"},
        "ksef": {"srodowisko_domyslne": "test"},
        "podatki": {},
        "jpk": {"kod_urzedu_skarbowego": "0202"},
    }
    return Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane)


def _ekran(
    qtbot, tmp_path: Path, pomost_zadan, *, watek_klasa=WatekBazy
) -> tuple[Konfiguracja, WatekBazy, EkranPodatki]:
    cfg = _cfg(tmp_path)
    conn = db.polacz(cfg.sciezka("baza_danych"))
    db.migruj(conn)
    conn.close()

    watek = watek_klasa(cfg, cfg.sciezka("baza_danych"))
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    ekran = EkranPodatki(cfg, watek, StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    return cfg, watek, ekran


@pytest.fixture
def zamknij_watek():
    watki: list[WatekBazy] = []
    yield watki
    for watek in watki:
        watek.zatrzymaj()
        watek.wait()


def _zapytaj(cfg: Konfiguracja, sql: str) -> list[tuple[object, ...]]:
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        return [tuple(w) for w in conn.execute(sql).fetchall()]
    finally:
        conn.close()


def _wpisy_dziennika(cfg: Konfiguracja, operacja: str) -> int:
    return int(_zapytaj(cfg, f"SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = '{operacja}'")[0][0])


def test_dziecko_z_karty_ulg_zapisuje_wiersz_i_wpis_w_dzienniku(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch
):
    cfg, watek, ekran = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_xml_pit36
    _dialog_ulgi(monkeypatch, "dziecko", _DZIECKO)

    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=10000,
        check_params_cb=lambda id_p, _w: id_p == "podatki_pit36_ulga_dodaj",
    ):
        panel._przycisk_ulga_dodaj.click()
    qtbot.waitUntil(lambda: panel._tabela_ulg.rowCount() == 1, timeout=10000)

    assert _zapytaj(cfg, "SELECT imie, miesiace, odlicza FROM zeznanie_pit36_dziecko") == [
        ("Jan", 12, "podatnik")
    ]
    assert _wpisy_dziennika(cfg, "ulga_pit36_dodana") == 1
    assert panel._tabela_ulg.item(0, 0).text() == "Dziecko"


def test_ikze_ponad_limit_odmawia_bez_wiersza_i_pokazuje_powod(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch
):
    """Limit 16 956 zł w 2026: 16 000,00 zł + 957,01 zł = 16 957,01 zł. Druga wpłata
    odmawia, nie zostaje wiersz ani wpis w dzienniku, a komunikat podaje limit."""
    cfg, watek, ekran = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_xml_pit36
    monkeypatch.setattr(QMessageBox, "exec", lambda self: QMessageBox.StandardButton.Ok)

    _dialog_ulgi(monkeypatch, "ikze", _IKZE_PIERWSZA)
    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=10000,
        check_params_cb=lambda id_p, _w: id_p == "podatki_pit36_ulga_dodaj",
    ):
        panel._przycisk_ulga_dodaj.click()
    qtbot.waitUntil(lambda: panel._tabela_ulg.rowCount() == 1, timeout=10000)

    _dialog_ulgi(monkeypatch, "ikze", _IKZE_PONAD_LIMIT)
    with qtbot.waitSignal(pomost_zadan.blad, timeout=10000):
        panel._przycisk_ulga_dodaj.click()
    qtbot.waitUntil(lambda: "16956" in panel._komunikat_ulg.text(), timeout=10000)

    assert panel._przycisk_ulga_dodaj.isEnabled()
    assert len(_zapytaj(cfg, "SELECT id FROM zeznanie_pit36_ikze_wplata")) == 1
    assert _wpisy_dziennika(cfg, "ulga_pit36_dodana") == 1


def test_usuniecie_wybranej_ulgi_kasuje_wiersz_i_zostawia_wpis(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch
):
    cfg, watek, ekran = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_xml_pit36
    _dialog_ulgi(monkeypatch, "dziecko", _DZIECKO)
    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=10000,
        check_params_cb=lambda id_p, _w: id_p == "podatki_pit36_ulga_dodaj",
    ):
        panel._przycisk_ulga_dodaj.click()
    qtbot.waitUntil(lambda: panel._tabela_ulg.rowCount() == 1, timeout=10000)

    monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_k: QMessageBox.StandardButton.Yes)
    panel._tabela_ulg.setCurrentCell(0, 0)
    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=10000,
        check_params_cb=lambda id_p, _w: id_p == "podatki_pit36_ulga_usun",
    ):
        panel._przycisk_ulga_usun.click()
    qtbot.waitUntil(lambda: panel._tabela_ulg.rowCount() == 0, timeout=10000)

    assert _zapytaj(cfg, "SELECT COUNT(*) FROM zeznanie_pit36_dziecko")[0][0] == 0
    assert _wpisy_dziennika(cfg, "ulga_pit36_usunieta") == 1


def test_wydruk_pit36_bez_danych_odmawia_bez_pliku_i_odblokowuje_przycisk(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch
):
    """Bez skali i danych zeznania wydruk odmawia (usługa, przez prawdziwy `WatekBazy`):
    na dysku nie ma pliku, a przycisk wraca do stanu gotowego z powodem na ekranie."""
    cfg, watek, ekran = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_xml_pit36
    monkeypatch.setattr(QMessageBox, "exec", lambda self: QMessageBox.StandardButton.Ok)

    with qtbot.waitSignal(pomost_zadan.blad, timeout=10000):
        panel._przycisk_wydruk.click()
    qtbot.waitUntil(lambda: panel._przycisk_wydruk.isEnabled(), timeout=10000)

    assert "Nie zapisano wydruku" in panel._komunikat.text()
    assert not (cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36.md").exists()


def _zasiej_zeznanie(cfg: Konfiguracja) -> pit36_dane.DanePitZeznania:
    """Profil skali od 1.01 i zapisane dane zeznania z małżonkiem, jak po wcześniejszym wpisaniu w dialogu."""
    dane = pit36_dane.DanePitZeznania(
        adres=pit36_xml.AdresPolski(
            wojewodztwo="mazowieckie",
            powiat="Testowy",
            gmina="Testowo",
            miejscowosc="Testowo",
            kod_pocztowy="00-001",
            nr_domu="1",
            ulica="Testowa",
        ),
        malzonek=pit36_xml.DaneMalzonkaP36(
            identyfikator=NIP_MALZONKA,
            rodzaj_identyfikatora="nip",
            imie="Anna",
            nazwisko="Testowa",
            data_urodzenia=date(1982, 3, 4),
            przychod=Decimal("1200.50"),
            koszty=Decimal("200.00"),
            zaliczka_pobrana=Decimal("0"),
            skladki_spoleczne=Decimal("10968.00"),
            sposob_zaliczek="kwartalne",
        ),
    )
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        db.migruj(conn)
        podatki_profil.zapisz(
            conn,
            obowiazuje_od=date(2026, 1, 1),
            obowiazuje_do=None,
            forma_opodatkowania="skala",
            status_vat="czynny",
            czestotliwosc_jpk="miesieczna",
            metoda_kasowa=False,
            kod_urzedu_skarbowego="2210",
            nazwa_urzedu="Urząd Skarbowy Testowy",
            adres_urzedu="ul. Testowa 1",
        )
        pit36_dane.zapisz(conn, ROK, dane)
    finally:
        conn.close()
    return dane


def _wczytaj_zeznanie(cfg: Konfiguracja) -> pit36_dane.DanePitZeznania:
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        return pit36_dane.wczytaj(conn, ROK)
    finally:
        conn.close()


def test_dane_zeznania_otwieraja_sie_z_zapisanymi_i_zatwierdzone_bez_zmian_zostawiaja_wiersz(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch
):
    """Zapis zastępuje cały wiersz roku, więc dialog musi się otworzyć z danymi z bazy. Test
    sprawdza to dwa razy: dialog dostał wartości początkowe (a nie puste pola), a zatwierdzenie bez
    zmian nie zmienia wiersza w bazie."""
    cfg = _cfg(tmp_path)
    zapisane = _zasiej_zeznanie(cfg)
    cfg, watek, ekran = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_xml_pit36
    otwarte: dict[str, str] = {}

    def exec_(self: DialogDanePit36) -> QDialog.DialogCode:
        otwarte.update(self.wartosci())
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(DialogDanePit36, "exec", exec_)
    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=10000,
        check_params_cb=lambda id_p, _w: id_p == "podatki_pit36_dane",
    ):
        panel._przycisk_dane.click()

    assert otwarte["malzonek_nip"] == NIP_MALZONKA
    assert otwarte["malzonek_imie"] == "Anna"
    assert otwarte["malzonek_sposob_zaliczek"] == "kwartalne"
    assert otwarte["wojewodztwo"] == "mazowieckie"
    assert _wczytaj_zeznanie(cfg) == zapisane


def test_plik_xml_na_lokalnej_bazie_nie_pokazuje_przycisku_pobrania(
    qtbot, tmp_path, pomost_zadan, zamknij_watek
):
    """Na lokalnej bazie plik leży na tym komputerze, więc po zapisie XML (ustaw_plik, potem wynik) przycisk
    „Otwórz plik (pobierz z serwera)” zostaje ukryty, a wydruk widoczny. Przed poprawką `_pokaz_wynik(True)`
    wymuszał widoczność przycisku i klik nic nie robił."""
    cfg, watek, ekran = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_xml_pit36

    panel._otworz_plik.ustaw_plik(tmp_path / "2026-pit36.xml")
    panel._pokaz_wynik(True)

    assert not panel._otworz_plik.isVisibleTo(panel)
    assert panel._wydruk.isVisibleTo(panel)


def test_przyciski_panelu_wysylaja_wlasciwe_polecenia(qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch):
    """Każdy główny przycisk panelu PIT-36 idzie do swojego polecenia: XML, wydruk i dane zeznania."""
    cfg, watek, ekran = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_xml_pit36
    wyslane: list[object] = []
    monkeypatch.setattr(
        panel._kontekst,
        "wyslij",
        lambda _watek, _id, funkcja, *_args, **_kwargs: wyslane.append(funkcja),
    )

    panel._przycisk.click()
    panel._przycisk_wydruk.click()
    panel._przycisk_dane.click()

    assert wyslane == [polecenia.zapisz_xml_pit36, polecenia.zapisz_wydruk_pit36, polecenia.pola_danych_pit36]


def test_usuniecie_malzonka_osobno_wysyla_pola_puste_a_odznaczenie_przywraca_zapisane(qtbot):
    """Zapisany dochód i składki małżonka osobno wracają do formularza. Zaznaczone „Usuń” wysyła je puste, bo usługa
    odmawia, gdy usunięcie idzie razem z wartościami. Odznaczenie przywraca zapisane wartości."""
    zapisane = {"malzonek_osobno_dochod": "50000.00", "malzonek_osobno_skladki_spoleczne": "5000.00"}
    dialog = DialogDanePit36(ROK, zapisane=zapisane)
    qtbot.addWidget(dialog)
    assert dialog.wartosci()["malzonek_osobno_dochod"] == "50000.00"

    dialog._usun_osobno.setChecked(True)
    wartosci = dialog.wartosci()
    assert wartosci["usun_malzonka_osobno"] == "tak"
    assert wartosci["malzonek_osobno_dochod"] == ""
    assert wartosci["malzonek_osobno_skladki_spoleczne"] == ""

    dialog._usun_osobno.setChecked(False)
    assert dialog.wartosci()["malzonek_osobno_dochod"] == "50000.00"
    assert dialog.wartosci()["malzonek_osobno_skladki_spoleczne"] == "5000.00"


def test_stan_cywilny_ma_trzy_stany_i_zapisany_slub_wraca_jako_wybrany(qtbot):
    """Okno pokazuje „bez zmiany” i trzy stany; zapisany `slub_w_trakcie_roku` wraca jako wybrany i idzie do usługi."""
    dialog = DialogDanePit36(ROK, zapisane={"stan_cywilny": "slub_w_trakcie_roku"})
    qtbot.addWidget(dialog)

    wartosci_pozycji = [dialog._stan.itemData(i) for i in range(dialog._stan.count())]
    assert wartosci_pozycji == ["", "malzenstwo_caly_rok", "slub_w_trakcie_roku", "inny"]
    assert dialog._stan.currentData() == "slub_w_trakcie_roku"
    assert dialog.wartosci()["stan_cywilny"] == "slub_w_trakcie_roku"


def test_przycisk_xml_bez_danych_odmawia_i_nie_zapisuje_pliku(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch
):
    """Klik przycisku XML idzie do usługi `zapisz_xml_pit36`. Bez profilu i danych usługa odmawia,
    więc żaden plik XML nie powstaje, a przycisk wraca do stanu gotowego."""
    cfg, watek, ekran = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_xml_pit36
    monkeypatch.setattr(QMessageBox, "exec", lambda self: QMessageBox.StandardButton.Ok)

    with qtbot.waitSignal(pomost_zadan.blad, timeout=10000):
        panel._przycisk.click()
    qtbot.waitUntil(lambda: panel._przycisk.isEnabled(), timeout=10000)

    assert list(tmp_path.rglob("*.xml")) == []


def test_wydruk_pit36_w_trybie_zdalnym_pobiera_sie_z_serwera(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch
):
    """C126#4: wydruk PIT-36 zapisany przez serwer dostaje przycisk pobrania w trybie zdalnym (`ustaw_plik`).
    Przed poprawką panel chował przycisk i pokazywał tylko ścieżkę na serwerze. Pełny wydruk wymaga
    skali i danych, więc wynik wstawiony jest wprost: `przyjmij` przepuszcza go atrapą, a plik leży na serwerze.
    Oczekiwanie: po wyniku przycisk widoczny, a klik pobiera ten sam bajt-w-bajt plik i otwiera go."""
    from tests.udawane_lacze_zdalne import WatekZdalnyTestowy

    cfg, watek, ekran = _ekran(qtbot, tmp_path, pomost_zadan, watek_klasa=WatekZdalnyTestowy)
    zamknij_watek.append(watek)
    panel = ekran.panel_xml_pit36
    plik = cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36.md"
    plik.parent.mkdir(parents=True, exist_ok=True)
    plik.write_text("# Dane do PIT-36 + PIT/B za rok 2026\n", encoding="utf-8")
    otwarte: list[str] = []
    monkeypatch.setattr(
        pliki_zdalne.QDesktopServices, "openUrl", staticmethod(lambda url: otwarte.append(url.toLocalFile()) or True)
    )
    monkeypatch.setattr(panel._kontekst, "przyjmij", lambda _id_polecenia: True)
    assert panel._otworz_plik.isHidden()

    panel._wynik_gotowy("podatki_pit36_wydruk", str(plik))

    assert not panel._otworz_plik.isHidden()
    panel._otworz_plik.click()
    qtbot.waitUntil(lambda: len(otwarte) == 1, timeout=10000)
    assert Path(otwarte[0]).read_bytes() == plik.read_bytes()
    assert watek.lacze.pobrania_plikow == [str(plik)]


def test_dziecko_pelnoletnie_uczace_sie_zapisuje_odpowiedz_z_okna(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch
):
    """Dialog ulgi z dzieckiem urodzonym 15.07.2001, 7 miesięcy (styczeń–lipiec 2026, do 25. urodzin), odpowiedź
    „pkt 3” w polu `pelnoletnie_ust6`. Oczekiwane: jeden wiersz z wartością 3 w bazie, zgodnie z CHECK migracji 0508
    (0, 2, 3). Ręcznie: 92,67 zł × 7 miesięcy = 648,69 zł, ale w tym teście kwota nie jest sprawdzana, tylko zapis.
    Przed zmianą dialog nie miał pola `pelnoletnie_ust6`, więc `_wypelnij` rzucał KeyError i test nie dochodził
    do zapisu."""
    cfg, watek, ekran = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_xml_pit36
    _dialog_ulgi(
        monkeypatch,
        "dziecko",
        {
            "imie": "Anna",
            "nazwisko": "Testowa",
            "data_urodzenia": "2001-07-15",
            "pesel": "",
            "miesiace": "7",
            "odlicza": "podatnik",
            "pelnoletnie_ust6": "pkt3",
        },
    )

    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=10000,
        check_params_cb=lambda id_p, _w: id_p == "podatki_pit36_ulga_dodaj",
    ):
        panel._przycisk_ulga_dodaj.click()
    qtbot.waitUntil(lambda: panel._tabela_ulg.rowCount() == 1, timeout=10000)

    assert _zapytaj(cfg, "SELECT pelnoletnie_ust6 FROM zeznanie_pit36_dziecko") == [(3,)]


def test_pelnoletnie_pytanie_rozpisuje_pkt2_i_pkt3():
    """Pytanie o pełnoletnie dziecko (art. 27f ust. 6) opisuje oba przypadki z art. 6 ust. 4c. Pkt 2: zasiłek
    pielęgnacyjny albo renta socjalna, bez warunku nauki. Pkt 3: nauka do 25. roku życia, a dochody i przychody dziecka
    nie przekraczają 12-krotności renty socjalnej (art. 6 ust. 4e). Przed poprawką etykieta mówiła „uczące się” także
    przy pkt 2 i nie wymieniała warunku z ust. 4e."""
    from eliczydlo.gui.dialogi_pit36_xml import _ETYKIETY_POL_ULGI, _WYBORY_ULGI

    etykieta = _ETYKIETY_POL_ULGI["pelnoletnie_ust6"]
    wybory = dict(_WYBORY_ULGI["pelnoletnie_ust6"])
    assert "ust. 4e" in etykieta
    assert "zasiłek" in wybory["pkt2"] and "renta socjalna" in wybory["pkt2"]
    assert "uczy się" not in wybory["pkt2"]
    assert "uczy się do 25" in wybory["pkt3"] and "ust. 4e" in wybory["pkt3"]


def test_wiersz_dziecka_pokazuje_odpowiedz_o_pelnoletnim():
    """Lista ulg w oknie pokazuje odpowiedź o pełnoletnim dziecku, żeby błędnie wybranego pkt 3 było widać.
    Ręcznie: dziecko z odpowiedzią pkt 3 ma w opisie „pełnoletnie: pkt 3”."""
    from datetime import date as _data

    from eliczydlo.gui.dialogi_pit36_xml import _wiersze_ulg
    from eliczydlo.podatki import pit36_ulgi

    dziecko = pit36_ulgi.Dziecko(
        id=7,
        imie="Ola",
        nazwisko="Testowa",
        data_urodzenia=_data(2008, 6, 10),
        pesel=None,
        miesiace=12,
        odlicza=pit36_ulgi.ODLICZA_PODATNIK,
        pelnoletnie_ust6=3,
    )
    ulgi = pit36_ulgi.UlgiZeznania(dzieci=(dziecko,), ikze=(), darowizny=(), internet=None)
    ((rodzaj, _id, opis),) = _wiersze_ulg(ulgi)
    assert rodzaj == "dziecko"
    assert "pełnoletnie: pkt 3" in opis
