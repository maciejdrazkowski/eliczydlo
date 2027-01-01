"""Okno w trybie zdalnym: pliki idą na serwer jako bajty, pliki serwera są
pobierane do katalogu podręcznego i otwierane stamtąd.

Serwerem jest udawane łącze z tymi samymi regułami argumentów co wykonawca
(`tests/udawane_lacze_zdalne.py`): ścieżka z laptopa w argumencie to odmowa,
plik serwera musi leżeć w katalogach danych podmiotu. „Laptop” to katalog
`laptop/` obok katalogów serwera, poza ich korzeniami.
"""

from __future__ import annotations

import hashlib
import logging
from functools import partial
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtWidgets import QDialog, QFileDialog, QMessageBox

from eliczydlo.bledy import OknoError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import pliki_zdalne
from eliczydlo.gui.screens import bank as bank_modul
from eliczydlo.gui.screens.bank import EkranBank, _ImportCsvDialog
from eliczydlo.gui.screens import centrum_backup as backup_modul
from eliczydlo.gui.screens import faktury_zakup as zakup_modul
from eliczydlo.gui.screens import podatki as podatki_modul
from eliczydlo.gui.screens import dokumenty as dokumenty_modul
from eliczydlo.gui.screens.centrum_backup import EkranCentrumBackup
from eliczydlo.gui.screens.dokumenty import EkranDokumenty
from eliczydlo.gui.screens.faktury_sprzedaz import EkranFakturySprzedazy
from eliczydlo.gui.screens.faktury_zakup import EkranFakturyZakupu
from eliczydlo.gui.screens.podatki import EkranPodatki
from eliczydlo.gui.kontekst_powloki import KontekstPowloki
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_zdalny import PlikZLaptopa, _bez_argumentow_serwera, _Wywolanie
from eliczydlo.klienci import polecenia
from eliczydlo.klienci.wykonawca_zdalny import KOD_PLIK_POZA_KORZENIAMI
from eliczydlo.klienci.zdalny_klient import OdmowaSerweraError
from eliczydlo.uslugi import edeklaracje as uslugi_edeklaracje
from eliczydlo.uslugi import dokumenty as uslugi_dokumenty
from tests.stare_fikstury import NIP_TESTOWY, oznacz_podmiot
from tests.test_edeklaracje_bramka import _IMIE, _KWOTA, _NAZWISKO, _UPO, _XML_ZEZNANIA, Atrapa
from tests.udawane_lacze_zdalne import WatekZdalnyTestowy

ROK = 2026
PDF = b"%PDF-1.4 faktura testowa"
WYCIAG_MT940 = Path(__file__).resolve().parent / "fixtures" / "wyciag_syntetyczny_20.sta"
WYCIAG_CSV = (
    "Data operacji;Data księgowania;Opis operacji;Kwota;Saldo po operacji;"
    "Nazwa kontrahenta;Rachunek kontrahenta;Nr referencyjny\n"
    "2026-09-01;2026-09-01;Zaplata FV/2026/1;1230,00;11230,00;"
    "Kontrahent Sp. z o.o.;PL61109010140000071219812874;REF001\n"
).encode("utf-8")
RACHUNEK_WLASNY_CSV = "PL27114020040000300201355387"


def _cfg(tmp_path: Path) -> Konfiguracja:
    dane = {
        "baza": {"migracja_przy_starcie": True},
        "harmonogram": {"system": "schtasks"},
        "firma": {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
        "podatnik": {"imie": _IMIE, "nazwisko": _NAZWISKO, "data_urodzenia": date(1980, 1, 1)},
        "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 13)},
        "sciezki": {"eksport": "eksport", "biezace": "biezace", "baza_danych": "test.db"},
        "ksef": {"srodowisko_domyslne": "test"},
        "podatki": {},
        "jpk": {},
        "backup": {"zrzuty_katalog_lokalny": "dane/backup"},
    }
    return Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane)


@pytest.fixture
def okno(qtbot, tmp_path, pomost_zadan):
    cfg = _cfg(tmp_path)
    sciezka_bazy = tmp_path / "test.db"
    conn = db.polacz(sciezka_bazy)
    db.migruj(conn)
    conn.close()
    watek = WatekZdalnyTestowy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    watek.ustaw_powloke(KontekstPowloki(cfg.firma_nip))
    # Błędy zleceń z `_wyslij` czyta test z pomostu, nie okno.
    watek.router_bledow.ustaw_domyslnego(lambda _id, _wyjatek: None)
    with qtbot.waitSignal(watek.gotowy, timeout=60000):
        watek.start()
    yield SimpleNamespace(cfg=cfg, watek=watek, lacze=watek.lacze, tmp=tmp_path, pomost=pomost_zadan)
    watek.zatrzymaj()
    watek.wait(30000)


@pytest.fixture
def laptop(tmp_path) -> Path:
    katalog = tmp_path / "laptop"
    katalog.mkdir()
    return katalog


@pytest.fixture
def otwarte(monkeypatch) -> list[str]:
    """Pliki, które okno chciało otworzyć programem systemu."""
    lista: list[str] = []
    monkeypatch.setattr(
        pliki_zdalne.QDesktopServices, "openUrl", staticmethod(lambda url: lista.append(url.toLocalFile()) or True)
    )
    return lista


def _plik_serwera(okno: Any, *czesci: str, tresc: bytes = PDF) -> Path:
    plik = okno.tmp / "biezace" / Path(*czesci)
    plik.parent.mkdir(parents=True, exist_ok=True)
    plik.write_bytes(tresc)
    return plik


def _katalog_podreczny(okno: Any) -> Path:
    return okno.watek.katalog_podreczny_pliku("x").parent.parent


def _wyslij(okno: Any, qtbot, id_zadania: str, polecenie: Any, *args: Any, **kwargs: Any) -> tuple[str, Any]:
    okno.watek.wykonaj(id_zadania, polecenie, *args, opis="test pliku zdalnego", **kwargs)

    def _jest() -> bool:
        return any(w[0] == id_zadania for w in okno.pomost.wyniki + okno.pomost.bledy)

    qtbot.waitUntil(_jest, timeout=60000)
    for numer, wartosc in okno.pomost.wyniki:
        if numer == id_zadania:
            return "wynik", wartosc
    return "blad", next(w for n, w in okno.pomost.bledy if n == id_zadania)


def _wszystkie_teksty(wartosc: Any) -> list[str]:
    """Wszystkie napisy w argumentach przesłanych łączem (ścieżki też)."""
    if isinstance(wartosc, (str, Path)):
        return [str(wartosc)]
    if isinstance(wartosc, dict):
        return [t for k, v in wartosc.items() for t in (*_wszystkie_teksty(k), *_wszystkie_teksty(v))]
    if isinstance(wartosc, (list, tuple)):
        return [t for element in wartosc for t in _wszystkie_teksty(element)]
    return []


def _nie_ma_sciezki_laptopa(okno: Any, laptop: Path) -> None:
    for _podmiot, nazwa, argumenty, nazwane, _potw in okno.lacze.wywolania:
        for tekst in _wszystkie_teksty([argumenty, nazwane]):
            assert str(laptop) not in tekst, f"ścieżka laptopa w wywołaniu {nazwa}: {tekst}"


# --- otwieranie plików serwera ---------------------------------------------


def test_pdf_faktury_jest_pobierany_przy_kazdym_otwarciu(qtbot, okno, otwarte):
    pdf = _plik_serwera(okno, "2026", "faktury", "FV-1.pdf")
    ekran = EkranFakturySprzedazy(okno.cfg, okno.watek, StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    ekran._zaznaczony_wiersz = lambda: SimpleNamespace(sciezka_pdf=str(pdf))  # type: ignore[method-assign]

    ekran._otworz_pdf()
    qtbot.waitUntil(lambda: len(otwarte) == 1, timeout=60000)
    ekran._otworz_pdf()
    qtbot.waitUntil(lambda: len(otwarte) == 2, timeout=60000)

    assert okno.lacze.pobrania_plikow == [str(pdf)] * 2
    assert otwarte[0] == otwarte[1] != str(pdf)
    assert Path(otwarte[0]).is_relative_to(_katalog_podreczny(okno))
    assert Path(otwarte[0]).name == "FV-1.pdf" and Path(otwarte[0]).read_bytes() == PDF


def test_drugi_wydruk_faktury_rr_bierze_swiezy_plik_z_serwera(qtbot, okno, otwarte):
    """Serwer zapisuje PDF faktury RR pod stałą nazwą `<rok>/vat-rr/<numer>.pdf`, więc po zapłacie drugi wydruk
    ma otworzyć świeży plik. Kopia z katalogu podręcznego to wydruk sprzed zapłaty."""
    pdf = _plik_serwera(okno, "2026", "vat-rr", "RR_2026_0001.pdf", tresc=PDF + b" przed zaplata")
    ekran = EkranFakturyZakupu(okno.cfg, okno.watek, StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    ekran._otworz_plik_rr(str(pdf))
    qtbot.waitUntil(lambda: len(otwarte) == 1, timeout=60000)

    pdf.write_bytes(PDF + b" po zaplacie")
    ekran._otworz_plik_rr(str(pdf))
    qtbot.waitUntil(lambda: len(otwarte) == 2, timeout=60000)

    assert okno.lacze.pobrania_plikow == [str(pdf)] * 2
    assert Path(otwarte[1]).read_bytes().endswith(b" po zaplacie")


def test_xml_faktury_zakupu_jest_otwierany_z_katalogu_podrecznego(qtbot, okno, otwarte):
    xml = _plik_serwera(okno, "2026", "ksef", "zakup.xml", tresc=b"<Faktura/>")
    ekran = EkranFakturyZakupu(okno.cfg, okno.watek, StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    ekran._zaznaczony_wiersz = lambda: SimpleNamespace(sciezka_xml=str(xml))  # type: ignore[method-assign]

    ekran._otworz_xml()
    qtbot.waitUntil(lambda: len(otwarte) == 1, timeout=60000)

    assert okno.lacze.pobrania_plikow == [str(xml)]
    assert Path(otwarte[0]).is_relative_to(_katalog_podreczny(okno)) and Path(otwarte[0]).read_bytes() == b"<Faktura/>"


def test_dwa_pliki_o_tej_samej_nazwie_z_roznych_katalogow_nie_nadpisuja_sie(qtbot, okno, otwarte):
    a = _plik_serwera(okno, "2026", "a", "faktura.pdf", tresc=PDF + b" A")
    b = _plik_serwera(okno, "2026", "b", "faktura.pdf", tresc=PDF + b" B")
    ekran = EkranFakturySprzedazy(okno.cfg, okno.watek, StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    for plik in (a, b):
        ekran._zaznaczony_wiersz = lambda plik=plik: SimpleNamespace(sciezka_pdf=str(plik))  # type: ignore[method-assign]
        ekran._otworz_pdf()
    qtbot.waitUntil(lambda: len(otwarte) == 2, timeout=60000)

    assert otwarte[0] != otwarte[1]
    assert Path(otwarte[0]).read_bytes().endswith(b" A") and Path(otwarte[1]).read_bytes().endswith(b" B")


def test_plik_wygenerowany_ponownie_pod_ta_sama_nazwa_jest_pobierany_od_nowa(qtbot, okno):
    eksport = _plik_serwera(okno, "2026", "eksport.csv", tresc=b"stary")
    wynik: list[Any] = []
    okno.watek.plik_pobrany.connect(lambda _t, plik: wynik.append(Path(plik)))
    okno.watek.pobierz_plik("p1", eksport)
    qtbot.waitUntil(lambda: len(wynik) == 1, timeout=60000)
    assert wynik[0].read_bytes() == b"stary"

    # Serwer generuje ten sam plik od nowa (np. QR po wpłacie): drugie pobranie
    # ma być z nowej zawartości, a nie z kopii z pierwszego pobrania.
    eksport.write_bytes(b"nowy")
    okno.watek.pobierz_plik("p2", eksport)
    qtbot.waitUntil(lambda: len(wynik) == 2, timeout=60000)
    assert hashlib.sha256(wynik[1].read_bytes()).digest() == hashlib.sha256(b"nowy").digest()
    assert okno.lacze.pobrania_plikow == [str(eksport)] * 2


def test_plik_poza_katalogami_danych_jest_odmowa_i_nic_sie_nie_otwiera(qtbot, okno, laptop, otwarte, monkeypatch):
    obcy = laptop / "obcy.pdf"
    obcy.write_bytes(PDF)
    ekran = EkranFakturySprzedazy(okno.cfg, okno.watek, StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    ekran._zaznaczony_wiersz = lambda: SimpleNamespace(sciezka_pdf=str(obcy))  # type: ignore[method-assign]
    bledy: list[BaseException] = []
    monkeypatch.setattr(pliki_zdalne, "pokaz_blad_domenowy", lambda _r, wyjatek: bledy.append(wyjatek))

    ekran._otworz_pdf()
    qtbot.waitUntil(lambda: bool(bledy), timeout=60000)

    assert isinstance(bledy[0], OdmowaSerweraError) and bledy[0].kod == KOD_PLIK_POZA_KORZENIAMI
    assert otwarte == [] and okno.lacze.pobrania_plikow == []


# --- plik z laptopa idzie jako bajty --------------------------------------------


def test_zalacznik_roczny_z_laptopa_idzie_jako_bajty_bez_sciezki_laptopa(qtbot, okno, laptop):
    zalacznik = laptop / "umowa.pdf"
    zalacznik.write_bytes(PDF + b" umowa")

    rodzaj, wynik = _wyslij(
        okno, qtbot, "z1", polecenia.zarejestruj_zalacznik_roczny, PlikZLaptopa(zalacznik), ROK, f"{ROK}-03-15"
    )

    assert rodzaj == "wynik", wynik
    ostatnie = okno.lacze.wywolania[-1]
    assert ostatnie[1] == "zarejestruj_zalacznik_roczny_z_bajtow"
    assert ostatnie[2] == ()
    assert ostatnie[3] == {
        "rok": ROK,
        "data_dokumentu": f"{ROK}-03-15",
        "nazwa": "umowa.pdf",
        "zawartosc": PDF + b" umowa",
    }
    _nie_ma_sciezki_laptopa(okno, laptop)
    zapisane = list((okno.tmp / "biezace" / str(ROK) / "zalaczniki-roczne").glob("*-umowa.pdf"))
    assert len(zapisane) == 1
    assert zapisane[0].read_bytes() == PDF + b" umowa"


def _umowy(okno: Any) -> list[tuple[str, str]]:
    conn = db.polacz(okno.tmp / "test.db")
    try:
        return [tuple(wiersz) for wiersz in conn.execute("SELECT rodzaj, nazwa FROM umowa ORDER BY id").fetchall()]
    finally:
        conn.close()


def test_umowa_ze_skanem_z_laptopa_idzie_bajtami_do_dodaj_umowe_z_bajtow(qtbot, okno, laptop):
    skan = laptop / "polisa-oc.pdf"
    skan.write_bytes(PDF + b" polisa")

    rodzaj, wynik = _wyslij(
        okno,
        qtbot,
        "u1",
        polecenia.dodaj_umowe,
        rodzaj="polisa",
        nazwa="OC działalności",
        data_wygasniecia_tekst="2027-06-30",
        bezterminowa=False,
        kontrahent="Ubezpieczyciel Testowy",
        numer="POL-1",
        uwagi=None,
        plik=PlikZLaptopa(skan),
    )

    assert rodzaj == "wynik", wynik
    ostatnie = okno.lacze.wywolania[-1]
    assert ostatnie[1] == "dodaj_umowe_z_bajtow"
    assert ostatnie[2] == ()
    # `nazwa` to nazwa umowy, a nazwa pliku idzie osobno: stad parametr `nazwa_pliku`.
    assert ostatnie[3] == {
        "rodzaj": "polisa",
        "nazwa": "OC działalności",
        "data_wygasniecia_tekst": "2027-06-30",
        "bezterminowa": False,
        "kontrahent": "Ubezpieczyciel Testowy",
        "numer": "POL-1",
        "uwagi": None,
        "nazwa_pliku": "polisa-oc.pdf",
        "zawartosc": PDF + b" polisa",
    }
    _nie_ma_sciezki_laptopa(okno, laptop)
    assert _umowy(okno) == [("polisa", "OC działalności")]


def test_ekran_dokumenty_w_trybie_zdalnym_wysyla_skan_bajtami(qtbot, okno, laptop, monkeypatch):
    skan = laptop / "polisa-ekran.pdf"
    skan.write_bytes(PDF + b" ekran")
    monkeypatch.setattr(dokumenty_modul._DodajUmoweDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(
        dokumenty_modul._DodajUmoweDialog,
        "wartosci",
        lambda self: {
            "rodzaj": "polisa",
            "nazwa": "OC ekran",
            "wygasa": "",
            "bezterminowa": "tak",
            "kontrahent": "",
            "numer": "",
            "uwagi": "",
        },
    )
    monkeypatch.setattr(dokumenty_modul._DodajUmoweDialog, "plik", lambda self: skan)
    monkeypatch.setattr(dokumenty_modul.QMessageBox, "information", lambda *a, **k: None)
    monkeypatch.setattr(dokumenty_modul.QMessageBox, "warning", lambda *a, **k: None)
    ekran = EkranDokumenty(okno.cfg, okno.watek)
    qtbot.addWidget(ekran)

    ekran._dodaj_umowe()

    qtbot.waitUntil(lambda: _umowy(okno) == [("polisa", "OC ekran")], timeout=60000)
    ostatnie = okno.lacze.wywolania[-1]
    assert ostatnie[1] == "dodaj_umowe_z_bajtow"
    assert ostatnie[3]["nazwa_pliku"] == "polisa-ekran.pdf" and ostatnie[3]["zawartosc"] == PDF + b" ekran"
    _nie_ma_sciezki_laptopa(okno, laptop)


def test_umowa_bez_skanu_idzie_z_plikiem_none_do_dodaj_umowe(qtbot, okno):
    rodzaj, wynik = _wyslij(
        okno,
        qtbot,
        "u2",
        polecenia.dodaj_umowe,
        rodzaj="umowa",
        nazwa="Najem biura",
        data_wygasniecia_tekst=None,
        bezterminowa=True,
        kontrahent=None,
        numer=None,
        uwagi=None,
        plik=None,
    )

    assert rodzaj == "wynik", wynik
    ostatnie = okno.lacze.wywolania[-1]
    assert ostatnie[1] == "dodaj_umowe"
    assert ostatnie[3]["plik"] is None
    assert _umowy(okno) == [("umowa", "Najem biura")]


def test_umowa_ze_zwykla_sciezka_w_trybie_zdalnym_jest_odmowa_przed_polaczeniem(qtbot, okno, laptop):
    skan = laptop / "polisa.pdf"
    skan.write_bytes(PDF)

    rodzaj, blad = _wyslij(
        okno,
        qtbot,
        "u3",
        polecenia.dodaj_umowe,
        rodzaj="polisa",
        nazwa="OC",
        data_wygasniecia_tekst=None,
        bezterminowa=True,
        kontrahent=None,
        numer=None,
        uwagi=None,
        plik=skan,
    )

    assert rodzaj == "blad" and isinstance(blad, OknoError)
    assert okno.lacze.wywolania == []


def test_zalacznik_roczny_ze_zwykla_sciezka_jest_odmowa_przed_polaczeniem(qtbot, okno, laptop):
    zalacznik = laptop / "umowa.pdf"
    zalacznik.write_bytes(PDF)

    rodzaj, blad = _wyslij(okno, qtbot, "z2", polecenia.zarejestruj_zalacznik_roczny, str(zalacznik))

    assert rodzaj == "blad" and isinstance(blad, OknoError)
    assert okno.lacze.wywolania == []


def test_brak_pliku_na_laptopie_jest_odmowa_przed_polaczeniem(qtbot, okno, laptop):
    rodzaj, blad = _wyslij(
        okno, qtbot, "z3", polecenia.zarejestruj_zalacznik_roczny, PlikZLaptopa(laptop / "brak.pdf")
    )

    assert rodzaj == "blad" and isinstance(blad, OknoError)
    assert "brak.pdf" in str(blad)
    assert okno.lacze.wywolania == []


def test_plik_z_laptopa_w_argumencie_nieplikowym_jest_odmowa(qtbot, okno, laptop):
    plik = laptop / "x.xml"
    plik.write_bytes(_XML_ZEZNANIA)

    rodzaj, blad = _wyslij(
        okno,
        qtbot,
        "z4",
        polecenia.wyslij_zeznanie_testowo_edeklaracje,
        plik,
        kwota_przychodu=PlikZLaptopa(plik, ROK),
    )

    assert rodzaj == "blad" and isinstance(blad, OknoError)
    assert okno.lacze.wywolania == []


def _bramka(monkeypatch: pytest.MonkeyPatch, atrapa: Atrapa) -> None:
    from eliczydlo.edeklaracje import bramka

    prawdziwy = httpx.Client
    monkeypatch.setattr(bramka.httpx, "Client", lambda **_kw: prawdziwy(transport=httpx.MockTransport(atrapa)))
    monkeypatch.setitem(uslugi_edeklaracje.wyslij_zeznanie.__kwdefaults__, "spij", lambda _s: None)


def _formularz(monkeypatch: pytest.MonkeyPatch, plik: Path) -> None:
    class Formularz:
        def __init__(self, **_kw: Any) -> None:
            self._kwota = _KWOTA

        def exec(self) -> QDialog.DialogCode:
            return QDialog.DialogCode.Accepted

        def sciezka_xml(self) -> Path:
            return plik

        def kwota_przychodu(self) -> str:
            return self._kwota

        def okres(self) -> str:
            return str(ROK)

        def wyczysc_kwote(self) -> None:
            self._kwota = ""

    monkeypatch.setattr(podatki_modul, "WysylkaTestowaEDeklaracjiDialog", Formularz)


def test_zeznanie_z_laptopa_idzie_na_serwer_jako_bajty_a_kwota_nie_trafia_do_logu(
    qtbot, okno, laptop, monkeypatch, caplog
):
    xml = laptop / "PIT-36L_2026.xml"
    xml.write_bytes(_XML_ZEZNANIA)
    _formularz(monkeypatch, xml)
    _bramka(monkeypatch, Atrapa((301, "w trakcie"), [(200, "pobierz UPO", _UPO)]))
    ekran = EkranPodatki(okno.cfg, okno.watek, StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    ekran._selektor_rok_pit36l.setValue(ROK)
    caplog.set_level(logging.DEBUG)

    with okno.pomost.czekaj_na(qtbot, podatki_modul._POL_EDEKLARACJE_WYSLIJ, timeout=60000):
        ekran._przycisk_edeklaracje_wyslij.click()

    nazwy = [w[1] for w in okno.lacze.wywolania]
    assert nazwy == ["zapisz_plik_zeznania_z_bajtow", "wyslij_zeznanie_testowo_edeklaracje"]
    wgranie, wyslanie = okno.lacze.wywolania
    assert wgranie[2] == (ROK, "PIT-36L_2026.xml", _XML_ZEZNANIA)
    serwerowy = okno.tmp / "biezace" / str(ROK) / "deklaracje" / "PIT-36L_2026.xml"
    assert Path(wyslanie[2][0]) == serwerowy and serwerowy.read_bytes() == _XML_ZEZNANIA
    _nie_ma_sciezki_laptopa(okno, laptop)
    assert "przyjęła dokument" in ekran._etykieta_edeklaracje.text()
    # Kwota autoryzująca nie zostaje w logu okna ani w opisie zlecenia.
    assert _KWOTA not in caplog.text
    assert all(_KWOTA not in str(w.getMessage()) for w in caplog.records)
    assert "kwota_przychodu" in wyslanie[3]
    # Opis zlecenia idzie na serwer jako `powod` i trafia do `Kontekst.reason`, czyli do dziennika serwera.
    assert okno.lacze.powody[-1] and _KWOTA not in okno.lacze.powody[-1]
    conn_serwera = okno.lacze._otworz_serwer()
    try:
        slady = [w[0] or "" for w in conn_serwera.execute("SELECT reason FROM dziennik_zdarzen").fetchall()]
    finally:
        conn_serwera.close()
    assert all(_KWOTA not in slad for slad in slady)


# --- kopie zapasowe -----------------------------------------------------------


def test_test_odtworzenia_nie_wysyla_katalogu_z_laptopa(qtbot, okno, monkeypatch):
    ekran = EkranCentrumBackup(okno.cfg, okno.watek)
    qtbot.addWidget(ekran)
    monkeypatch.setattr(backup_modul, "potwierdz_nieodwracalne", lambda *a, **k: True)
    with okno.pomost.czekaj_na(
        qtbot, backup_modul._POL_KOPIA, backup_modul._POL_STAN, timeout=60000
    ):
        ekran._przycisk_kopia.click()
    qtbot.waitUntil(lambda: ekran._model.rowCount() == 1, timeout=60000)

    with okno.pomost.czekaj_na(qtbot, backup_modul._POL_ODTWORZENIE, timeout=60000):
        ekran._przycisk_odtworzenie.click()

    odtworzenie = [w for w in okno.lacze.wywolania if w[1] == "testuj_odtworzenie_kopii"]
    assert len(odtworzenie) == 1 and odtworzenie[0][2] == () and odtworzenie[0][3] == {}


def test_zrzut_do_wyslania_jest_podany_nazwa_a_serwer_dokłada_katalog(qtbot, okno, monkeypatch):
    zrzut = okno.tmp / "dane" / "backup" / "eliczydlo-20260101T000000Z.db"
    zrzut.parent.mkdir(parents=True)
    zrzut.write_bytes(b"zrzut")
    odebrane: list[Path] = []

    def wyslij_kopie_do_celow(cfg, conn, zrzut, *, kontekst):
        odebrane.append(zrzut)
        return ("cel",)

    monkeypatch.setattr(polecenia, "wyslij_kopie_do_celow", wyslij_kopie_do_celow)
    ekran = EkranCentrumBackup(okno.cfg, okno.watek)
    qtbot.addWidget(ekran)
    wiersz = SimpleNamespace(nazwa_pliku=zrzut.name)

    rodzaj, wynik = _wyslij(
        okno, qtbot, "b1", polecenia.wyslij_kopie_do_celow, ekran._sciezka_wybranego_zrzutu(wiersz)
    )

    assert rodzaj == "wynik", wynik
    assert okno.lacze.wywolania[-1][2] == (Path(zrzut.name),)
    assert odebrane == [zrzut.resolve()]


# --- argumenty dokładane przez serwer -------------------------------------------


def test_wydruk_daniny_zdalny_podaje_nazwe_i_pobiera_plik(qtbot, okno, otwarte, zapadka_okien_bledu):
    """Wydruk daniny z okna zdalnego: komunikat podaje nazwę pliku „na serwerze”, bez ścieżki serwera,
    a przycisk obok pobiera plik z serwera i otwiera go programem systemu."""
    from eliczydlo.gui.screens.pit11_danina import EkranPit11Danina

    wydruk = _plik_serwera(okno, "2026", "deklaracje", "2026-danina-solidarnosciowa.md", tresc=b"# Danina")
    ekran = EkranPit11Danina(okno.cfg, okno.watek)
    qtbot.addWidget(ekran)
    ekran._pokaz_wydruk(wydruk)

    qtbot.waitUntil(lambda: len(zapadka_okien_bledu.statyczne) == 1, timeout=5000)
    komunikat = zapadka_okien_bledu.statyczne[0]
    assert komunikat.tytul == "Wydruk zapisany"
    assert komunikat.tekst == "Plik: 2026-danina-solidarnosciowa.md (na serwerze)"
    assert str(wydruk) not in komunikat.tekst

    ekran._panel_wydruku._przyciski[0].click()
    qtbot.waitUntil(lambda: len(otwarte) == 1, timeout=60000)
    assert okno.lacze.pobrania_plikow == [str(wydruk)]
    assert Path(otwarte[0]).name == "2026-danina-solidarnosciowa.md"


def test_klient_http_okna_nie_przechodzi_przez_lacze():
    z_klientem = _Wywolanie(polecenia.wyslij_jpk_v7m, "wyslij_jpk_v7m", ("2026-01",), {"client": object()}, True)
    bez_klienta = _Wywolanie(
        polecenia.wyslij_jpk_v7m, "wyslij_jpk_v7m", ("2026-01",), {"client": None, "srodowisko": "test"}, True
    )

    with pytest.raises(OknoError):
        _bez_argumentow_serwera(z_klientem)
    assert _bez_argumentow_serwera(bez_klienta) == {"srodowisko": "test"}


# --- potwierdzenia ------------------------------------------------------------


def test_polecenie_z_potwierdzeniem_bez_dialogu_jest_odmowa_a_po_dialogu_przechodzi(qtbot, okno):
    from eliczydlo.gui.watek_zdalny import potwierdzone_w_dialogu

    rodzaj, blad = _wyslij(okno, qtbot, "p1", polecenia.zamknij_rok, ROK)
    assert rodzaj == "blad" and okno.lacze.wywolania == []

    rodzaj, wynik = _wyslij(okno, qtbot, "p2", potwierdzone_w_dialogu(okno.watek, polecenia.zamknij_rok), ROK)
    ostatnie = okno.lacze.wywolania[-1]
    assert ostatnie[1] == "zamknij_rok" and ostatnie[4] is True, (rodzaj, wynik)


def test_zapis_z_command_id_idzie_do_serwera_z_tym_identyfikatorem(qtbot, okno, monkeypatch):
    # Ponowienie po `brak` niesie `command_id` poprzedniej próby. Serwer rezerwuje ten identyfikator i odmawia
    # drugiego wykonania. Bez przekazania łącze dostawało nowy UUID, czyli drugie wykonanie by przeszło.
    from eliczydlo.gui.watek_zdalny import potwierdzone_w_dialogu

    widziane: list[object] = []
    oryginalne = okno.lacze.wykonaj

    def wykonaj(podmiot, nazwa, argumenty=(), nazwane=None, **kwargs):
        widziane.append(kwargs.get("command_id"))
        return oryginalne(podmiot, nazwa, argumenty, nazwane, **kwargs)

    monkeypatch.setattr(okno.lacze, "wykonaj", wykonaj)
    identyfikator = "6f1d2c3e-4a5b-4c6d-8e9f-0a1b2c3d4e5f"
    _wyslij(
        okno, qtbot, "p3", potwierdzone_w_dialogu(okno.watek, polecenia.zamknij_rok), ROK, command_id=identyfikator
    )
    assert widziane == [identyfikator]


def test_potwierdzone_w_dialogu_nie_zmienia_polecenia_w_trybie_lokalnym():
    from eliczydlo.gui.watek_zdalny import potwierdzone_w_dialogu

    lokalny = SimpleNamespace(tryb_zdalny=False)
    assert potwierdzone_w_dialogu(lokalny, polecenia.zamknij_rok) is polecenia.zamknij_rok  # type: ignore[arg-type]


def test_anulowanie_wewnetrznego_z_okna_zdalnego_idzie_z_potwierdzeniem(qtbot, okno, monkeypatch):
    """Przycisk „Anuluj dokument wewnętrzny…” w oknie zdalnym: użytkownik podaje numer i powód
    i klika Tak, więc polecenie z listy potwierdzeń ma dojść do serwera z `potwierdzenie: true`.
    Bez owinięcia w `potwierdzone_w_dialogu` wątek odmawia przed połączeniem, a dokument zostaje
    w JPK. Asercja na stan bazy serwera: wpis w rejestrze ma powód anulowania."""
    conn = db.polacz(okno.tmp / "test.db")
    try:
        oznacz_podmiot(conn)
    finally:
        conn.close()
    rodzaj, wynik = _wyslij(
        okno,
        qtbot,
        "zapis-wew",
        partial(
            polecenia.zapisz_dokument_wewnetrzny,
            rodzaj="przekazanie",
            data_zdarzenia="2026-12-10",
            nazwa_odbiorcy="Anna Nowak",
            wartosc="500,00",
            stawka="23",
            ilosc=None,
            odliczenie="tak",
            ewidencja=None,
        ),
    )
    assert rodzaj == "wynik", wynik

    ekran = EkranFakturyZakupu(okno.cfg, okno.watek, StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    odpowiedzi = iter(["WEW/2026/0001", "pomyłka przy wpisie"])
    monkeypatch.setattr(
        zakup_modul.QInputDialog, "getText", staticmethod(lambda *a, **k: (next(odpowiedzi), True))
    )
    monkeypatch.setattr(
        zakup_modul.QMessageBox,
        "question",
        staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes),
    )
    with okno.pomost.czekaj_na(qtbot, zakup_modul._POL_ANULUJ_WEWNETRZNY, timeout=60000):
        ekran._anuluj_wewnetrzny()

    ostatnie = okno.lacze.wywolania[-1]
    assert ostatnie[1] == "anuluj_dokument_wewnetrzny" and ostatnie[4] is True, ostatnie
    assert ostatnie[3]["dowod"] == "WEW/2026/0001"

    conn = db.polacz(okno.tmp / "test.db")
    try:
        powod = conn.execute(
            "SELECT anulowany_powod FROM rejestr_vat_wewnetrzny WHERE dowod_sprzedazy = 'WEW/2026/0001'"
        ).fetchone()[0]
    finally:
        conn.close()
    assert powod == "pomyłka przy wpisie"


# --- ustawienia: środowisko KSeF (A.3.7) ------------------------------------------


def test_srodowisko_ksef_okna_zdalnego_startuje_z_configu_serwera_a_nie_z_qsettings_laptopa():
    from eliczydlo.gui.stan_aplikacji import StanAplikacji

    stary_laptop = StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test", entity_id="1111111111")
    stary_laptop.ksef_srodowisko = "prod"
    stary_laptop.zsynchronizuj()

    okno_zdalne = StanAplikacji(
        rok_domyslny=ROK, srodowisko_domyslne="test", entity_id="1111111111", srodowisko_tylko_w_sesji=True
    )
    assert okno_zdalne.ksef_srodowisko == "test"
    okno_zdalne.ksef_srodowisko = "prod"
    assert okno_zdalne.ksef_srodowisko == "prod"
    with pytest.raises(ValueError):
        okno_zdalne.ksef_srodowisko = "produkcja"
    assert okno_zdalne.ksef_srodowisko == "prod"

    # Wybór na czas pracy okna: nie ląduje w QSettings laptopa.
    inny = StanAplikacji(
        rok_domyslny=ROK, srodowisko_domyslne="test", entity_id="2222222222", srodowisko_tylko_w_sesji=True
    )
    inny.ksef_srodowisko = "prod"
    inny.zsynchronizuj()
    assert StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test", entity_id="2222222222").ksef_srodowisko == "test"


def test_okno_zdalne_zbudowane_przez_przelacznik_startuje_z_serwera_mimo_prod_na_laptopie(qtbot, okno):
    """Stary wybór „prod” w QSettings laptopa dla tej firmy nie przesłania „test” z configu serwera,
    gdy okno zdalne buduje `gui/przelaczanie.PrzelacznikPodmiotu.zbuduj_okno`. To przełącznik ustawia
    `srodowisko_tylko_w_sesji=self._watek.tryb_zdalny`. Bez tej flagi faktura z okna mogłaby pójść do KSeF
    produkcyjnego. Config fikstury ma `ksef.srodowisko_domyslne = "test"`."""
    from eliczydlo.gui.przelaczanie import PrzelacznikPodmiotu

    nip = okno.cfg.firma_nip
    stary_laptop = StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test", entity_id=nip)
    stary_laptop.ksef_srodowisko = "prod"
    stary_laptop.zsynchronizuj()

    przelacznik = PrzelacznikPodmiotu(okno.cfg, okno.watek)
    try:
        przelacznik.zbuduj_okno()
        assert przelacznik.okno is not None
        assert przelacznik._stan.ksef_srodowisko == "test"
    finally:
        if przelacznik.okno is not None:
            przelacznik.okno.close()
            przelacznik.okno.deleteLater()


def test_zmiana_srodowiska_w_ustawieniach_idzie_zdalnie_a_laptop_nic_nie_zapamietuje(qtbot, okno, monkeypatch):
    from eliczydlo.gui.screens import ustawienia as ustawienia_modul
    from eliczydlo.gui.stan_aplikacji import StanAplikacji

    stan = StanAplikacji(
        rok_domyslny=ROK, srodowisko_domyslne="test", entity_id=okno.cfg.firma_nip, srodowisko_tylko_w_sesji=True
    )
    ekran = ustawienia_modul.EkranUstawienia(okno.cfg, okno.watek, stan)
    qtbot.addWidget(ekran)
    monkeypatch.setattr(
        ustawienia_modul.PotwierdzenieZmianySrodowiskaDialog, "exec", lambda self: QDialog.DialogCode.Accepted
    )

    with okno.pomost.czekaj_na(qtbot, ustawienia_modul._POL_ZMIEN_SRODOWISKO, timeout=60000):
        ekran._selektor_srodowiska.setCurrentText("prod")

    zapisy = [w for w in okno.lacze.wywolania if w[1] == "zmien_srodowisko_ksef"]
    assert len(zapisy) == 1 and zapisy[0][2] == ("test", "prod")
    assert stan.ksef_srodowisko == "prod"
    stan.zsynchronizuj()
    assert StanAplikacji(
        rok_domyslny=ROK, srodowisko_domyslne="test", entity_id=okno.cfg.firma_nip
    ).ksef_srodowisko == "test"


def test_import_mt940_z_okna_zdalnego_idzie_bajtami_i_zostawia_kopie_na_serwerze(
    qtbot, okno, laptop, monkeypatch
):
    """Wyciąg MT940 z dysku laptopa idzie na serwer jako bajty (`importuj_mt940_z_bajtow`), bez ścieżki
    laptopa w wywołaniu. Dwadzieścia pozycji trafia do bazy serwera, a oryginał zostaje w `biezace/bank/wyciagi`."""
    plik = laptop / WYCIAG_MT940.name
    plik.write_bytes(WYCIAG_MT940.read_bytes())
    pokazane: list[str] = []
    monkeypatch.setattr(
        QFileDialog, "getOpenFileName", lambda *args, **kwargs: (str(plik), "Wyciąg MT940 (*.mt940 *.sta)")
    )
    monkeypatch.setattr(QMessageBox, "information", lambda parent, tytul, tekst, *a, **kw: pokazane.append(tekst))
    ekran = EkranBank(okno.cfg, okno.watek)
    qtbot.addWidget(ekran)

    with okno.pomost.czekaj_na(qtbot, bank_modul._POL_IMPORT_MT940, timeout=60000):
        ekran._importuj_mt940()
    qtbot.waitUntil(lambda: bool(pokazane), timeout=5000)

    assert "Zaimportowane: 20" in pokazane[0]
    zapisy = [w for w in okno.lacze.wywolania if w[1] == "importuj_mt940_z_bajtow"]
    assert len(zapisy) == 1 and zapisy[0][2] == (plik.name, plik.read_bytes())
    _nie_ma_sciezki_laptopa(okno, laptop)
    assert (okno.tmp / "biezace" / "bank" / "wyciagi" / plik.name).is_file()
    conn = db.polacz(okno.tmp / "test.db")
    try:
        assert conn.execute("SELECT count(*) FROM wyciag_pozycja WHERE typ_zrodla = 'mt940'").fetchone()[0] == 20
    finally:
        conn.close()


def test_import_csv_z_okna_zdalnego_idzie_bajtami_z_rachunkiem(qtbot, okno, laptop, monkeypatch):
    """Wyciąg CSV z laptopa idzie bajtami do `importuj_csv_wyciagu_z_bajtow` z numerem rachunku z dialogu.
    Zdalnie nie ma ścieżki laptopa w wywołaniu, a pozycja trafia do bazy serwera."""
    plik = laptop / "wyciag.csv"
    plik.write_bytes(WYCIAG_CSV)
    pokazane: list[str] = []
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args, **kwargs: (str(plik), "Wyciąg CSV (*.csv)"))
    monkeypatch.setattr(_ImportCsvDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(_ImportCsvDialog, "rachunek", lambda self: RACHUNEK_WLASNY_CSV)
    monkeypatch.setattr(QMessageBox, "information", lambda parent, tytul, tekst, *a, **kw: pokazane.append(tekst))
    ekran = EkranBank(okno.cfg, okno.watek)
    qtbot.addWidget(ekran)

    with okno.pomost.czekaj_na(qtbot, bank_modul._POL_IMPORT_CSV, timeout=60000):
        ekran._importuj_csv()
    qtbot.waitUntil(lambda: bool(pokazane), timeout=5000)

    assert "Zaimportowane: 1" in pokazane[0]
    zapisy = [w for w in okno.lacze.wywolania if w[1] == "importuj_csv_wyciagu_z_bajtow"]
    assert len(zapisy) == 1
    assert zapisy[0][2] == (plik.name, WYCIAG_CSV)
    assert zapisy[0][3] == {"rachunek_wlasny": RACHUNEK_WLASNY_CSV}
    _nie_ma_sciezki_laptopa(okno, laptop)
    conn = db.polacz(okno.tmp / "test.db")
    try:
        assert conn.execute("SELECT count(*) FROM wyciag_pozycja WHERE typ_zrodla = 'csv'").fetchone()[0] == 1
    finally:
        conn.close()
