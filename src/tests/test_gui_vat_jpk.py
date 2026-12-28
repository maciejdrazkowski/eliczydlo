"""Ekran "VAT i JPK": baner
statusu VAT, rejestry, generowanie JPK_V7M/JPK_PKPiR, uzgodnienie
KPIR<->JPK, wysyłka do e-bramki na atrapie transportu.

Wzorzec fixture'ów (`_zapisz_config`, `_dodaj_fakture_sprzedazy`) —
ten sam co `tests/test_jpk_v7m.py` i `tests/test_rejestr_vat_model.py`,
bo generowanie JPK_V7M waliduje naprawdę wobec `JPK_V7M(3)_schemat.xsd`
("XML niewalidujący się nigdy nie
wychodzi z programu") — atrapa tylko po stronie transportu HTTP."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from PySide6.QtWidgets import QDialog, QFileDialog, QLabel, QMessageBox, QPushButton

from eliczydlo.bledy import VatJpkError
from eliczydlo.core import config as core_config
from PySide6.QtWidgets import QDialog

from eliczydlo.core import db
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi_jpk import PodgladJPKDialog, PotwierdzenieWysylkiJPKDialog
from eliczydlo.gui.screens import vat_jpk as vat_modul
from eliczydlo.gui.screens.vat_jpk import EkranVatJpk, OknoPodgladuJpk
from eliczydlo.kursy import nbp
from eliczydlo.kursy.nbp import WynikKursu
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.jpk.dane import zapisz_nadwyzke_otwarcia as _zapisz_nadwyzke_otwarcia_testu
from eliczydlo.klienci import sesja as sesja_bazy
from eliczydlo.kpir import model as kpir_model
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.uslugi import jpk as uslugi_jpk
from eliczydlo.uslugi.jpk import PodgladV7
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from tests.conftest import REPO_ROOT, XSD_DIR, oznacz_profil_vat
from tests.test_gui_faktury_zakup import _z_dysku
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy, _dodaj_fakture_zakupu
from tests.test_uslugi_zwolnienie_vat import _sprzedaz_przed_i_po_15_wrzesnia
from tests.test_jpk_podglad import (
    _UPO as _UPO_TESTOWE,
    _jpk as _jpk_reczny,
    _pola_rekeczne,
    _SPRZEDAZ_23,
    _SPRZEDAZ_ZW,
    _ZAKUP,
)

_XSD_KATALOG = XSD_DIR
_KOD_URZEDU_TESTOWY = "0202"
_REF = "REF-JPK-GUI-0001"
_UPO_BYTES = b"<UPO>tresc-testowa</UPO>"


def _zapisz_config(tmp_path: Path, *, status_vat: str = "niezarejestrowany") -> Path:
    plik = tmp_path / "config.toml"
    plik.write_text(
        f"""
[baza]
migracja_przy_starcie = true

[harmonogram]
system = 'schtasks'

[firma]
nazwa = "Testowa Firma"
nip = "1122003017"
# generator JPK_V7M czyta formę prawną, żeby wybrać gałąź Podmiot1
# (OsobaFizyczna / OsobaNiefizyczna). Bez tego pola odmawia — decyzja 
# bez domyślnika. Ten config opisuje JDG, tak jak przed.
forma_prawna = "jdg"

[podatnik]
imie = "Jan"
nazwisko = "Testowy"
data_urodzenia = "1990-01-01"
email = "test@example.com"

[dzialalnosc]
data_rozpoczecia = 2026-07-14
status_vat = "{status_vat}"

[sciezki]
baza_danych = "dane/eliczydlo.db"
eksport = "eksport"
biezace = "biezace"
xsd = "{_XSD_KATALOG.as_posix()}"

[sekrety]
zrodlo = 'dpapi'
katalog = "{(tmp_path / "sekrety").as_posix()}"

[ksef]
srodowisko_domyslne = "test"

[ksef.srodowiska.test]
base_url = "https://api-test.ksef.mf.gov.pl/api/v2"

[jpk]
kwota_przychodu_{date.today().year - 2} = "50000.00"
kod_urzedu_skarbowego = "{_KOD_URZEDU_TESTOWY}"
srodowisko_domyslne = "test"

[jpk.bramka]
base_url_test = "https://mock-bramka.test"
""",
        encoding="utf-8",
    )
    return plik


def _cfg(tmp_path, **kwargs):
    return core_config.wczytaj(sciezka_config=_zapisz_config(tmp_path, **kwargs))


def _wstaw_wiszaca_probe(watek, okres: str = "2026-10") -> None:
    """Próba wysyłki, której nikt nie rozstrzygnął (jak po restarcie programu). Próba wisi za
    deklaracją: `proba_wysylki_jpk.okres` odwołuje się do `jpk_v7m_deklaracja`, więc wiersz
    deklaracji idzie pierwszy, tak jak po generacji w programie."""
    watek.conn.execute(
        "INSERT INTO jpk_v7m_deklaracja (okres, sciezka_xml, p_37_suma_podstaw, p_38_podatek_nalezny, "
        "p_48_podatek_naliczony, p_51_do_zaplaty, p_53_nadwyzka_naliczonego, p_62_do_przeniesienia) "
        "VALUES (?, 'JPK_V7M.xml', '0', '0', '0', '0', '0', '0')",
        (okres,),
    )
    watek.conn.execute(
        "INSERT INTO proba_wysylki_jpk (okres, srodowisko, tryb_autoryzacji, szczegoly) "
        "VALUES (?, 'test', 'dane_autoryzujace', 'TimeoutError')",
        (okres,),
    )
    watek.conn.commit()


def _pokaz_okres(qtbot, ekran, okres: str) -> None:
    """Ustawia okres i naciska „Pokaż rejestry”, czyli jedyne miejsce, gdzie
    ekran pyta o metodę JPK (`_POL_METODA`). Do tego czasu generacja jest
    wyłączona, więc test czeka, aż metoda dla okresu wróci."""
    ekran._pole_okres.setText(okres)
    ekran._przycisk_pokaz.click()
    qtbot.waitUntil(lambda: ekran._kwartalna is not None, timeout=5000)


def _nadwyzka_zero(watek, cfg, *okresy: str) -> None:
    """Firma czynna bez deklaracji JPK w programie: P_39 okresu to nadwyżka wpisana jawnie przez usługę jako zero,
    a nie domyślne zero. Bez wpisu odczyt P_39 odmawia (`jpk.brak_nadwyzki_otwarcia`) i generacja nie dochodzi do pliku."""
    for okres in okresy:
        uslugi_jpk.ustaw_nadwyzke_otwarcia(
            cfg, watek.conn, okres, "0", kontekst=sesja_bazy.nowy_kontekst(cfg.firma_nip, zrodlo="test", powod="test")
        )


@pytest.fixture(autouse=True)
def _potwierdz_podglad_jpk(monkeypatch):
    """Generowanie JPK otwiera najpierw okno podglądu (modalne). Testy ścieżki zapisu akceptują je od razu,
    a okno zostaje do własnego testu."""
    monkeypatch.setattr(OknoPodgladuJpk, "exec", lambda self: QDialog.DialogCode.Accepted)


@pytest.fixture
def watek_gotowy(qtbot, tmp_path, pomost_zadan):
    yield from _zbuduj_watek_gotowy(qtbot, tmp_path, pomost_zadan, z_profilem=False)


@pytest.fixture
def watek_z_profilem(qtbot, tmp_path, pomost_zadan):
    """Jak `watek_gotowy`, ale z profilem VAT (miesięczna). Bez profilu metoda
    JPK jest nieznana i generowanie odmawia, więc testy generacji go biorą."""
    yield from _zbuduj_watek_gotowy(qtbot, tmp_path, pomost_zadan, z_profilem=True)


@pytest.fixture
def watek_kwartalny(qtbot, tmp_path, pomost_zadan):
    """Jak `watek_z_profilem`, ale profil kwartalny: JPK_V7K za ostatni miesiąc kwartału niesie deklarację."""
    yield from _zbuduj_watek_gotowy(
        qtbot, tmp_path, pomost_zadan, z_profilem=True, czestotliwosc_jpk="kwartalna"
    )


def _zbuduj_watek_gotowy(
    qtbot, tmp_path, pomost_zadan, *, z_profilem: bool, czestotliwosc_jpk: str = "miesieczna"
):
    cfg = _cfg(tmp_path)
    sciezka_bazy = tmp_path / "test.db"
    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    # Limit VAT roku 2026 wymaga potwierdzonego kursu (art. 2 pkt 25 ustawy o VAT): 2 000 000 euro × 4,2000 = 8 400 000 zł.
    conn_setup.execute(
        "INSERT INTO maly_podatnik_kurs (rok, dzien_kursu, kurs, tabela, data_publikacji) "
        "VALUES (2026, '2025-10-01', '4.2000', '193/A/NBP/2025', '2025-10-01')"
    )
    conn_setup.commit()
    if z_profilem:
        oznacz_profil_vat(conn_setup, czestotliwosc_jpk=czestotliwosc_jpk)
    conn_setup.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    yield cfg, watek
    watek.zatrzymaj()
    watek.wait()


def _mock_handler_sukces(request: httpx.Request) -> httpx.Response:
    """Kontrakt usługi e-Dokumenty MF (`jpk.bramka`): InitUploadSigned ->
    Put Blob -> FinishUpload -> Status z UPO w polu `Upo`."""
    sciezka = request.url.path
    if sciezka == "/api/Storage/InitUploadSigned":
        return httpx.Response(
            200,
            json={
                "ReferenceNumber": _REF,
                "RequestToUploadFileList": [
                    {
                        "BlobName": f"blob-{_REF}",
                        "FileName": "czesc1.zip",
                        "Url": f"https://magazyn.test/{_REF}/czesc1.zip",
                        "Method": "PUT",
                        "HeaderList": [{"Key": "x-ms-blob-type", "Value": "BlockBlob"}],
                    }
                ],
            },
        )
    if sciezka.endswith(".zip"):
        return httpx.Response(201)
    if sciezka == "/api/Storage/FinishUpload":
        return httpx.Response(200, json={})
    if sciezka.startswith("/api/Storage/Status/"):
        return httpx.Response(
            200,
            json={"Code": 200, "Description": "Przyjęto", "Details": "", "Upo": _UPO_BYTES.decode()},
        )
    raise AssertionError(f"nieoczekiwane wywołanie: {request.method} {request.url}")


def test_baner_pokazuje_ze_firma_nie_jest_podatnikiem_vat(qtbot, watek_gotowy):
    """Baner idzie dziś przez `polecenia.pobierz_status_vat_biezacy`
    zamiast czytać `cfg.status_vat`
    synchronicznie w konstruktorze — stąd `waitUntil`, nie odczyt
    natychmiastowy po budowie ekranu. Tabela `profil_podatkowy` jest tu
    pusta, więc `status_vat_biezacy` spada na `cfg.status_vat` i wynik
    jest ten sam co przed — to jest test zachowania zapasowego, nie
    profilu (ten jest niżej, `test_baner_czyta_profil_gdy_istnieje...`)."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranVatJpk(cfg, watek, stan)
    qtbot.addWidget(ekran)

    qtbot.waitUntil(
        lambda: "Sprawdzanie statusu VAT" not in ekran._etykieta_status_vat.text(),
        timeout=5000,
    )
    tekst = ekran._etykieta_status_vat.text()
    assert "Dziś firma nie jest czynnym podatnikiem VAT." in tekst
    assert "Rejestry poniżej są puste" not in tekst


def test_ekran_ma_dokladnie_jeden_przycisk_glowny(qtbot, watek_gotowy):
    """dokładnie JEDEN przycisk na ekranie ma
    `rola="glowny"` — „Wyślij do e-bramki", czyn kończący workflow JPK."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranVatJpk(cfg, watek, stan)
    qtbot.addWidget(ekran)

    glowne = [
        p for p in ekran.findChildren(QPushButton) if p.property("rola") == "glowny"
    ]
    assert len(glowne) == 1, (
        f"oczekiwano dokładnie 1 przycisku z rola=glowny, jest {len(glowne)}"
    )
    assert glowne[0] is ekran._przycisk_wyslij


def test_ustaw_metode_tri_stan_wylacza_jpk_i_nie_zgaduje_miesiecznej(qtbot, watek_gotowy):
    """Tri-stan `_ustaw_metode`: „nie dotyczy” (VAT nie dotyczy) i „nieznana”
    (brak profilu) wyłączają przyciski JPK i nie podają miesięcznego formularza;
    metoda z profilu nazywa formularz, który powstanie (JPK_V7K albo JPK_V7M)."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranVatJpk(cfg, watek, stan)
    qtbot.addWidget(ekran)

    ekran._ustaw_metode("nie_dotyczy")
    assert ekran._grupa_okres.title() == "Rejestry VAT za okres (VAT nie dotyczy)"
    assert not ekran._przycisk_generuj_v7m.isEnabled()
    assert not ekran._przycisk_wyslij.isEnabled()
    assert ekran._przycisk_generuj_v7m.toolTip().startswith("Wyłączony: VAT za ten okres")

    ekran._ustaw_metode(None)
    assert ekran._grupa_okres.title() == "Rejestry VAT za okres (metoda JPK nieznana)"
    assert not ekran._przycisk_generuj_v7m.isEnabled()
    assert ekran._przycisk_generuj_v7m.toolTip().startswith("Wyłączony, dopóki profil")

    ekran._ustaw_metode("kwartalna")
    assert ekran._przycisk_generuj_v7m.text() == "Generuj JPK_V7K"

    ekran._ustaw_metode("miesieczna")
    assert ekran._przycisk_generuj_v7m.text() == "Generuj JPK_V7M"


def test_przyciski_jpk_wylaczone_do_pokaz_rejestry_i_po_zmianie_okresu(qtbot, watek_z_profilem):
    """Świeży ekran nie zna metody JPK, więc „Generuj” i „Podgląd” są wyłączone, zanim „Pokaż rejestry”
    pobierze metodę z profilu. Zmiana okresu wyłącza je ponownie, bo metoda była dla innego miesiąca.
    Dawniej klik po otwarciu ekranu dał fałszywy komunikat „Brak profilu” przy profilu poprawnym."""
    cfg, watek = watek_z_profilem
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranVatJpk(cfg, watek, stan)
    qtbot.addWidget(ekran)

    assert not ekran._przycisk_generuj_v7m.isEnabled()
    assert not ekran._przycisk_podglad_jpk.isEnabled()

    _pokaz_okres(qtbot, ekran, "2026-10")
    assert ekran._przycisk_generuj_v7m.isEnabled()

    ekran._pole_okres.setText("2026-11")
    assert not ekran._przycisk_generuj_v7m.isEnabled()
    assert not ekran._przycisk_podglad_jpk.isEnabled()


def test_metoda_jeszcze_nieodczytana_nie_mowi_o_braku_profilu(qtbot, watek_z_profilem):
    """Firma ma profil. Po otwarciu ekranu, zmianie okresu i zmianie firmy metody jeszcze nie czytano, więc ekran
    odsyła do „Pokaż rejestry” i nie każe dopisywać profilu. Przyciski JPK są wyłączone. Dopiero odpowiedź
    „brak profilu” z bazy (None) daje zdanie o profilu."""
    cfg, watek = watek_z_profilem
    ekran = EkranVatJpk(cfg, watek, StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)

    def sprawdz_nieodczytana() -> None:
        tekst = ekran._etykieta_status_vat.text()
        assert "po kliknięciu „Pokaż rejestry”" in tekst
        assert "nie może rozstrzygnąć metody JPK" not in tekst
        assert ekran._grupa_okres.title() == "Rejestry VAT za okres"
        assert ekran._przycisk_generuj_v7m.toolTip().startswith("Wyłączony: najpierw kliknij")
        for przycisk in (ekran._przycisk_generuj_v7m, ekran._przycisk_podglad_jpk, ekran._przycisk_wyslij):
            assert not przycisk.isEnabled()

    sprawdz_nieodczytana()

    _pokaz_okres(qtbot, ekran, "2026-10")
    assert ekran._przycisk_generuj_v7m.isEnabled()
    ekran._pole_okres.setText("2026-11")
    sprawdz_nieodczytana()

    _pokaz_okres(qtbot, ekran, "2026-10")
    ekran._podmiot_zmieniony(cfg.firma_nip)
    sprawdz_nieodczytana()

    ekran._ustaw_metode(None)
    assert "nie może rozstrzygnąć metody JPK" in ekran._etykieta_status_vat.text()
    assert not ekran._przycisk_generuj_v7m.isEnabled()


def test_okres_pokazany_po_restarcie_pokazuje_wiszaca_probe_z_bazy(qtbot, watek_z_profilem):
    """Po restarcie programu nie ma pamięci o wysyłce: pokazanie okresu czyta nierozstrzygniętą próbę z bazy,
    więc zdanie, zamknięcie i zablokowana wysyłka wracają same."""
    cfg, watek = watek_z_profilem
    _wstaw_wiszaca_probe(watek)
    ekran = EkranVatJpk(cfg, watek, StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)

    _pokaz_okres(qtbot, ekran, "2026-10")
    qtbot.waitUntil(lambda: not ekran._etykieta_stan_wysylki.isHidden(), timeout=5000)

    assert "JPK_V7M" in ekran._etykieta_stan_wysylki.text()
    assert not ekran._przycisk_zamknij_probe.isHidden()
    assert not ekran._przycisk_wyslij.isEnabled()


def test_timeout_bramki_przy_wiszacej_probie_pokazuje_zdanie_bez_okna_bledu(qtbot, watek_z_profilem, monkeypatch):
    """Timeout pollingu zostawia próbę otwartą (`uslugi.jpk`), więc zamiast modalnego okna błędu jest trwałe zdanie,
    a wysyłka zostaje zablokowana. Sam typ wyjątku nie mówi, czy próba wisi: decyduje baza."""
    from eliczydlo.gui.screens import vat_jpk as vat_modul

    cfg, watek = watek_z_profilem
    ekran = EkranVatJpk(cfg, watek, StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    _wstaw_wiszaca_probe(watek)
    _pokaz_okres(qtbot, ekran, "2026-10")
    okna: list[tuple] = []
    monkeypatch.setattr(vat_modul, "pokaz_blad_domenowy", lambda *a, **k: okna.append(a))
    monkeypatch.setattr(ekran._kontekst, "przyjmij", lambda _id: True)

    # Klik „Wyślij” zleca wysyłkę za okres i wyłącza przycisk, zanim wróci błąd bramki.
    ekran._zlecona_wysylka = ("2026-10", "JPK_V7M")
    ekran._przycisk_wyslij.setEnabled(False)
    ekran._blad(vat_modul._POL_WYSLIJ, TimeoutError("bramka nie zwróciła statusu"))
    qtbot.waitUntil(lambda: not ekran._etykieta_stan_wysylki.isHidden(), timeout=5000)

    assert okna == []
    assert not ekran._przycisk_wyslij.isEnabled()


def test_blad_bez_wiszacej_proby_wraca_do_okna_i_odblokowuje_wysylke(qtbot, watek_z_profilem, monkeypatch):
    """Awaria przed wysłaniem żądania nie zostawia próby: okno błędu się pokazuje, a wysyłka wraca."""
    from eliczydlo.gui.screens import vat_jpk as vat_modul

    cfg, watek = watek_z_profilem
    ekran = EkranVatJpk(cfg, watek, StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    _pokaz_okres(qtbot, ekran, "2026-10")
    okna: list[tuple] = []
    monkeypatch.setattr(vat_modul, "pokaz_blad_domenowy", lambda *a, **k: okna.append(a))
    monkeypatch.setattr(ekran._kontekst, "przyjmij", lambda _id: True)

    # Klik „Wyślij” zleca wysyłkę za okres, więc błąd trafia na sprawdzenie stanu prób.
    ekran._zlecona_wysylka = ("2026-10", "JPK_V7M")
    ekran._przycisk_wyslij.setEnabled(False)
    ekran._blad(vat_modul._POL_WYSLIJ, RuntimeError("przed sesją"))
    qtbot.waitUntil(lambda: len(okna) == 1, timeout=5000)

    assert ekran._przycisk_wyslij.isEnabled()
    assert ekran._etykieta_stan_wysylki.isHidden()


def test_baner_pokazuje_status_czynny_gdy_skonfigurowany(qtbot, tmp_path):
    cfg = _cfg(tmp_path, status_vat="czynny")
    sciezka_bazy = tmp_path / "test.db"
    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    conn_setup.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    try:
        stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
        ekran = EkranVatJpk(cfg, watek, stan)
        qtbot.addWidget(ekran)

        qtbot.waitUntil(
            lambda: "Sprawdzanie statusu VAT" not in ekran._etykieta_status_vat.text(),
            timeout=5000,
        )
        tekst = ekran._etykieta_status_vat.text()
        assert "NIE jest zarejestrowana" not in tekst
        assert "czynny podatnik VAT" in tekst
    finally:
        watek.zatrzymaj()
        watek.wait()


#: Dzień, na który skrzynka liczy pozycję limitu w testach banera (jak w `test_uslugi_zwolnienie_vat`).
_DZIS_SKRZYNKI = date(2026, 9, 20)


def _baner_nieustalonego_statusu(qtbot, tmp_path, monkeypatch, *, status_vat: str, przygotuj):
    """Baner ekranu VAT i JPK na świeżej bazie. `przygotuj(conn)` zasila bazę przed startem wątku.
    Zwraca tekst banera, konfigurację i ścieżkę bazy, żeby test mógł zapytać skrzynkę.

    Okno liczy status na dziś z zegara, więc baner dostaje ten sam zamrożony dzień co Skrzynka w teście.
    Bez tego test porównywałby dwa różne dni i zrobiłby się czerwony po zmianie roku."""
    oryginal_status = polecenia.pobierz_status_vat_biezacy
    monkeypatch.setattr(
        polecenia,
        "pobierz_status_vat_biezacy",
        lambda cfg, conn, *, kontekst: oryginal_status(cfg, conn, kontekst=kontekst, dzisiaj=_DZIS_SKRZYNKI),
    )
    cfg = _cfg(tmp_path, status_vat=status_vat)
    sciezka_bazy = tmp_path / "test.db"
    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    przygotuj(conn_setup)
    conn_setup.commit()
    conn_setup.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    try:
        stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
        ekran = EkranVatJpk(cfg, watek, stan)
        qtbot.addWidget(ekran)
        qtbot.waitUntil(
            lambda: "Sprawdzanie statusu VAT" not in ekran._etykieta_status_vat.text(),
            timeout=5000,
        )
        tekst = ekran._etykieta_status_vat.text()
    finally:
        watek.zatrzymaj()
        watek.wait()
    return tekst, cfg, sciezka_bazy


def _pozycje_limitu_skrzynki(cfg, sciezka_bazy) -> list:
    conn = db.polacz(sciezka_bazy)
    try:
        wynik = uslugi_skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=_DZIS_SKRZYNKI)
    finally:
        conn.close()
    return [p for p in wynik.pozycje if p.identyfikator.startswith("vat-limit")]


def test_nieustalony_bez_przekroczenia_prosi_o_profil_i_nie_mowi_o_limicie(qtbot, tmp_path, monkeypatch):
    """Config bez statusu, profilu brak, sprzedaży brak: usługa nie wie, czym firma jest, ale niczego
    nie stwierdziła. Baner prosi o profil, a zdanie o przekroczeniu jest tylko warunkowe. Skrzynka nie ma
    pozycji limitu, więc nie ma czego wskazać."""
    tekst, cfg, sciezka = _baner_nieustalonego_statusu(
        qtbot, tmp_path, monkeypatch, status_vat="", przygotuj=lambda conn: None
    )
    assert "Status VAT firmy na dziś jest nieustalony" in tekst
    assert "Jeśli brakuje profilu podatkowego, uzupełnij go." in tekst
    assert "Jeśli Skrzynka pracy pokazuje pozycję „Do decyzji” ze źródłem VAT" in tekst
    assert "w dniu przekroczenia" not in tekst
    # Bez stwierdzonego przekroczenia Skrzynka nie ma pozycji o przekroczeniu (ani tej dla nieustalonej utraty).
    assert not [
        p for p in _pozycje_limitu_skrzynki(cfg, sciezka)
        if "przekroczył" in p.tytul or p.tytul.startswith("Nie wiadomo, od kiedy")
    ]


def test_nieustalony_z_przekroczeniem_wskazuje_pozycje_skrzynki(qtbot, tmp_path, monkeypatch):
    """Config mówi „czynny”, ale żaden profil nie obejmuje dnia utraty, a sprzedaż 2026 przekracza limit
    (FV/2026/1 z 20.08.2026 na 200 000 zł). Limit po proporcji od 14.07.2026: 240 000 × 171 / 365 = 112 438,36 zł
    (171 dni od 14.07 do 31.12 włącznie, 365 dni roku), więc 200 000 zł go przekracza. Usługa stwierdziła
    przekroczenie, więc Skrzynka ma pozycję `vat-limit:2026`, a baner ją wskazuje. Status ten sam co bez
    przekroczenia, więc tekst też."""
    tekst, cfg, sciezka = _baner_nieustalonego_statusu(
        qtbot, tmp_path, monkeypatch, status_vat="czynny", przygotuj=_sprzedaz_przed_i_po_15_wrzesnia
    )
    assert "Status VAT firmy na dziś jest nieustalony" in tekst
    assert "Jeśli brakuje profilu podatkowego, uzupełnij go." in tekst
    assert "Jeśli Skrzynka pracy pokazuje pozycję „Do decyzji” ze źródłem VAT" in tekst
    pozycja = next(p for p in _pozycje_limitu_skrzynki(cfg, sciezka) if p.identyfikator == "vat-limit:2026")
    assert pozycja.tytul == "Nie wiadomo, od kiedy firma jest czynnym podatnikiem VAT"
    # Baner ma wymieniać dosłowny tytuł pozycji, którą Skrzynka pokazuje, a nie jej opis.
    assert pozycja.tytul in tekst


def test_baner_zwolnienia_przy_wpisach_w_okresie_nie_twierdzi_ze_rejestry_sa_puste(qtbot, tmp_path):
    """Firma dziś zwolniona, a wybrany okres ma jedną pozycję sprzedaży. Baner mówi, że status dotyczy dziś,
    i że rejestry wybranego miesiąca mają wpisy. Zdania „Rejestry poniżej są puste” nie ma.
    Przed poprawką baner mówi o pustych rejestrach bez słowa „Dziś”, więc asercja o „Dziś” pada.
    Wpisy podstawiamy własnym obiektem z jedną pozycją, bo test sprawdza regułę banera, a nie odczyt rejestru."""
    from types import SimpleNamespace

    from eliczydlo.podatki import profil as podatki_profil

    cfg = _cfg(tmp_path)
    sciezka_bazy = tmp_path / "test.db"
    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    podatki_profil.zapisz(
        conn_setup,
        obowiazuje_od=date(2020, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="zwolniony",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1",
    )
    conn_setup.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    try:
        stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
        ekran = EkranVatJpk(cfg, watek, stan)
        qtbot.addWidget(ekran)
        qtbot.waitUntil(
            lambda: "Sprawdzanie statusu VAT" not in ekran._etykieta_status_vat.text(),
            timeout=5000,
        )
        ekran._dane_okresu = SimpleNamespace(sprzedaz=[object()], zakup=[])
        ekran._przelicz_etykieta_status()
        tekst = ekran._etykieta_status_vat.text()
        assert "Dziś" in tekst
        assert "Rejestry wybranego miesiąca mają wpisy i liczą się według jego zasad." in tekst
        assert "Rejestry poniżej są puste" not in tekst
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_baner_czyta_profil_gdy_istnieje_mimo_innej_wartosci_w_config_toml(
    qtbot, tmp_path
):
    """Dowód na: gdy istnieje profil podatkowy obejmujący dziś, baner
    ma pokazać JEGO `status_vat`, nie `cfg.status_vat` — nawet gdy oba
    źródła się różnią. `config.toml` mówi tu `"niezarejestrowany"`
    (fixture `_cfg` bez argumentu), profil mówi `"zwolniony"`; fixture
    RÓŻNICUJE oba źródła na wartości `status_vat` samej, którą test
    sprawdza — to jest dokładnie ta wartość, na której wywróciło się
    przed poprawką (zob. `podatki/profil.py::status_vat_biezacy`)."""
    cfg = _cfg(tmp_path)
    sciezka_bazy = tmp_path / "test.db"
    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    from eliczydlo.podatki import profil as podatki_profil

    podatki_profil.zapisz(
        conn_setup,
        obowiazuje_od=date(2020, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="zwolniony",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1",
    )
    conn_setup.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    try:
        stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
        ekran = EkranVatJpk(cfg, watek, stan)
        qtbot.addWidget(ekran)

        qtbot.waitUntil(
            lambda: "Sprawdzanie statusu VAT" not in ekran._etykieta_status_vat.text(),
            timeout=5000,
        )
        tekst = ekran._etykieta_status_vat.text()
        # Profil ("zwolniony"), NIE config.toml ("niezarejestrowany"):
        assert "zwolnienia podmiotowego" in tekst
        assert "NIE jest zarejestrowana" not in tekst
        assert "czynny podatnik VAT" not in tekst
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_generowanie_jpk_v7m_i_wysylka_z_potwierdzeniem(
    qtbot, tmp_path, watek_z_profilem, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    cfg, watek = watek_z_profilem
    _nadwyzka_zero(watek, cfg, "2026-10")
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")

    f_sprzedaz = _dodaj_fakture_sprzedazy(
        watek.conn, numer="FV/2026/1", data="2026-10-05", pozycje=(("23", "10000.00", "2300.00"),)
    )
    f_zakup = _dodaj_fakture_zakupu(watek.conn, netto="1000.00", vat="230.00", data="2026-10-10")
    rv.zasilanie_sprzedaz(watek.conn, f_sprzedaz)
    rv.zasilanie_zakup(watek.conn, f_zakup, prawo_do_odliczenia="pelne")

    # Od V-14 `uslugi.rozliczenie.waliduj_gotowosc_wysylki` odmawia wysyłki
    # JPK_V7M, gdy faktura sprzedaży zasilająca rejestr VAT nie ma
    # odpowiadającego wpisu w KPIR — a "odpowiadający" to konkretnie
    # `kpir_wpis.zrodlo_typ='faktura_sprzedazy' AND zrodlo_id=<id tej
    # faktury>` (`uslugi.faktury.niezaksiegowane`, JOIN po `zrodlo_id`).
    # `uslugi.kpir.zaksieguj_przychod_i_eksportuj` (kompozycja pod ręczne
    # `kpir zaksieguj przychod` z CLI) NIE przyjmuje `zrodlo_id` — użyta
    # tu, zostawiłaby wpis osierocony i bramka nadal by odmawiała, mimo
    # księgowania przez usługę. Fixture woła więc `kpir.model
    # .zaksieguj_przychod` wprost, z `zrodlo_id=f_sprzedaz` — dokładnie
    # ten sam, ustalony już wzorzec co `test_jpk_uzgodnienie.py`
    # (`_zaksieguj_przychod_z_faktury`), który wiąże wpis z fakturą tak,
    # jak realnie wiąże go `uslugi.faktury.zaksieguj_przychod_z_faktury`.
    # To nie jest surowy `INSERT` — `kpir_model.zaksieguj_przychod`
    # przechodzi te same reguły (stop 9a, remanent, otwartość miesiąca),
    # co ścieżka produkcyjna.
    kpir_model.zapisz_remanent_poczatkowy(
        watek.conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    kpir_model.zaksieguj_przychod(
        watek.conn,
        rok=2026,
        miesiac="2026-10",
        data_zdarzenia=date(2026, 10, 5),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Gmina Testowa",
        opis="Faktura FV/2026/1",
        kwota_netto=Decimal("10000.00"),
        nip_pracodawcow=[],
        nr_ksef=None,
        zrodlo_id=f_sprzedaz,
    )
    # Bramka wysyłki czyta też KPiR zakupu: zakup zasilony, ale niezaksięgowany, blokuje wysyłkę przed urzędem.
    kpir_model.zaksieguj_fakture_zakupu(watek.conn, f_zakup, miesiac="2026-10")

    # Wysyłka idzie danymi autoryzującymi z configu (`[podatnik]`,
    # `[jpk] kwota_przychodu_<rok - 2>`) — bramka e-Dokumenty nie czyta
    # sekretów, więc `secrets.toml` nie jest tu potrzebny.
    monkeypatch.setattr(
        "eliczydlo.gui.screens.vat_jpk.QMessageBox.information", lambda *a, **k: None
    )

    with httpx.Client(transport=httpx.MockTransport(_mock_handler_sukces)) as client:
        ekran = EkranVatJpk(cfg, watek, stan, http_klient_testowy=client)
        qtbot.addWidget(ekran)
        # Zapytanie o status VAT idzie w konstruktorze przez ten
        # sam wątek roboczy — bez odsączenia go tu, `waitSignal` niżej
        # mógłby złapać TĘ odpowiedź zamiast odpowiedzi generacji JPK_V7M
        # (ta sama klasa wyścigu co przy wielu zleceniach na raz gdzie
        # indziej w zmiany).
        qtbot.waitUntil(
            lambda: "Sprawdzanie statusu VAT" not in ekran._etykieta_status_vat.text(),
            timeout=5000,
        )

        _pokaz_okres(qtbot, ekran, "2026-10")
        with pomost_zadan.czekaj_na(qtbot, "vat_jpk_generuj_v7m"):
            ekran._przycisk_generuj_v7m.click()

        assert ekran._ostatni_wynik_v7m is not None
        assert ekran._ostatni_wynik_v7m.dane.p_51_do_zaplaty == Decimal("2070.00")
        assert ekran._przycisk_wyslij.isEnabled()

        monkeypatch.setattr(PotwierdzenieWysylkiJPKDialog, "exec", lambda self: QDialog.DialogCode.Accepted)

        with pomost_zadan.czekaj_na(qtbot, "vat_jpk_wyslij"):
            ekran._przycisk_wyslij.click()
        # Bramka przyjęła plik: w tooltipie wysyłki jest zdanie o nowej generacji (C098#8). Przed poprawką po
        # wysłaniu został tooltip z ustawienia metody, a przycisk wracał do aktywnego.
        qtbot.waitUntil(lambda: "nowej generacji" in ekran._przycisk_wyslij.toolTip(), timeout=5000)
        assert not ekran._przycisk_wyslij.isEnabled()

    import sqlite3

    # `watek.conn` bezpośrednio: `_POL_GENERUJ_V7M` i `_POL_WYSLIJ`
    # (`screens/vat_jpk.py`) są, każdy, JEDYNYM zadaniem swojego kliknięcia
    # — żaden `_wynik_gotowy` tego ekranu nie zleca kolejnego `self.
    # _kontekst.wyslij` (w przeciwieństwie do ekranów z `self.
    # odswiez` w handlerze, gdzie ten sam odczyt byłby wyścigiem — patrz
    # `_z_dysku` gdzie indziej w zmiany). Skoro oba sygnały już doszły,
    # wątek roboczy stoi na `self._kolejka.get`.
    watek.conn.row_factory = sqlite3.Row
    wiersz = watek.conn.execute(
        "SELECT * FROM jpk_v7m_wysylka WHERE okres = ?", ("2026-10",)
    ).fetchone()
    assert wiersz is not None
    assert wiersz["status"] == "przetworzone"
    assert wiersz["numer_referencyjny"] == _REF


def test_okno_wysyla_skrot_pokazanego_pliku(
    qtbot, tmp_path, watek_z_profilem, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """Okno wysyła skrót bajtów, które pokazało w potwierdzeniu. Plik podmieniony na dysku po generacji (inna,
    poprawna deklaracja za ten sam okres) nie idzie do bramki: usługa odmawia przed wierszem próby i żądaniem.
    Ta sama treść bajtów co w oknie to wysyłka; inny plik to odmowa, bez wpisu w `proba_wysylki_jpk`."""
    import hashlib
    from pathlib import Path

    from lxml import etree

    from eliczydlo.jpk import do_bajtow

    cfg, watek = watek_z_profilem
    _nadwyzka_zero(watek, cfg, "2026-10")
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")

    f_sprzedaz = _dodaj_fakture_sprzedazy(
        watek.conn, numer="FV/2026/1", data="2026-10-05", pozycje=(("23", "10000.00", "2300.00"),)
    )
    f_zakup = _dodaj_fakture_zakupu(watek.conn, netto="1000.00", vat="230.00", data="2026-10-10")
    rv.zasilanie_sprzedaz(watek.conn, f_sprzedaz)
    rv.zasilanie_zakup(watek.conn, f_zakup, prawo_do_odliczenia="pelne")
    kpir_model.zapisz_remanent_poczatkowy(
        watek.conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    kpir_model.zaksieguj_przychod(
        watek.conn,
        rok=2026,
        miesiac="2026-10",
        data_zdarzenia=date(2026, 10, 5),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Gmina Testowa",
        opis="Faktura FV/2026/1",
        kwota_netto=Decimal("10000.00"),
        nip_pracodawcow=[],
        nr_ksef=None,
        zrodlo_id=f_sprzedaz,
    )
    kpir_model.zaksieguj_fakture_zakupu(watek.conn, f_zakup, miesiac="2026-10")

    monkeypatch.setattr("eliczydlo.gui.screens.vat_jpk.QMessageBox.information", lambda *a, **k: None)
    zadania_http: list[str] = []

    def _liczy_zadania(request: httpx.Request) -> httpx.Response:
        zadania_http.append(request.url.path)
        return _mock_handler_sukces(request)

    przechwycone: list[str | None] = []
    oryginalna_wysylka = uslugi_jpk.wyslij_v7m_i_zapisz

    def _przechwyc_wysylke(*args, **kwargs):
        przechwycone.append(kwargs.get("oczekiwany_sha256"))
        return oryginalna_wysylka(*args, **kwargs)

    monkeypatch.setattr(uslugi_jpk, "wyslij_v7m_i_zapisz", _przechwyc_wysylke)

    with httpx.Client(transport=httpx.MockTransport(_liczy_zadania)) as client:
        ekran = EkranVatJpk(cfg, watek, stan, http_klient_testowy=client)
        qtbot.addWidget(ekran)
        qtbot.waitUntil(
            lambda: "Sprawdzanie statusu VAT" not in ekran._etykieta_status_vat.text(),
            timeout=5000,
        )
        _pokaz_okres(qtbot, ekran, "2026-10")
        with pomost_zadan.czekaj_na(qtbot, "vat_jpk_generuj_v7m"):
            ekran._przycisk_generuj_v7m.click()
        assert ekran._ostatni_wynik_v7m is not None
        xml_pokazany = ekran._ostatni_wynik_v7m.xml_bytes
        skrot_pokazany = hashlib.sha256(xml_pokazany).hexdigest()

        # Po generacji, a przed potwierdzeniem, plik na dysku dostaje inne bajty: ta sama deklaracja za ten okres,
        # tylko z inną datą wytworzenia. Zapis idzie przez `do_bajtow` jak w generatorze, więc plik przechodzi
        # kontrolę zgodności z rejestrami i zatrzymuje go wyłącznie skrót (`etree.tostring` daje apostrofy w
        # deklaracji i wtedy odmowa wypadłaby na `jpk.plik_nieaktualny`, a test nic by nie dowodził).
        plik = Path(ekran._ostatni_wynik_v7m.sciezka_xml)
        drzewo = etree.fromstring(plik.read_bytes())
        drzewo.find(".//{*}DataWytworzeniaJPK").text = "2026-10-31T23:59:58Z"
        plik.write_bytes(do_bajtow(drzewo))
        assert hashlib.sha256(plik.read_bytes()).hexdigest() != skrot_pokazany

        monkeypatch.setattr(PotwierdzenieWysylkiJPKDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
        with qtbot.waitSignal(pomost_zadan.blad, timeout=5000):
            ekran._przycisk_wyslij.click()
        qtbot.waitUntil(lambda: len(zapadka_okien_bledu) > 0, timeout=5000)

    assert przechwycone == [skrot_pokazany]
    assert zadania_http == []
    assert any("zmienił się od potwierdzenia" in okno.tekst for okno in zapadka_okien_bledu)
    assert watek.conn.execute("SELECT COUNT(*) FROM proba_wysylki_jpk").fetchone()[0] == 0


def _mock_handler_polaczenie_zerwane(request: httpx.Request) -> httpx.Response:
    """Symuluje bramkę NIEODPOWIADAJĄCĄ już po FinishUpload: sesja jest domknięta, a wynik
    nieznany (stan 6). Zerwanie na InitUpload albo Put Blob nie jest stanem nierozstrzygniętym,
    bo deklaracja nie została zgłoszona, więc próba zamyka się sama (C033#4). `httpx.MockTransport`
    przepuszcza wyjątek podniesiony w handlerze tak samo, jak prawdziwy transport przy zerwaniu TCP."""
    if request.url.path == "/api/Storage/InitUploadSigned":
        return httpx.Response(
            200,
            json={
                "ReferenceNumber": "REF-ZERWANE",
                "RequestToUploadFileList": [
                    {"BlobName": "blob-1", "FileName": "JPK.xml", "Url": "https://magazyn.test/blob-1",
                     "Method": "PUT", "HeaderList": []}
                ],
            },
        )
    if request.url.path == "/api/Storage/FinishUpload":
        raise httpx.ConnectError("Connection refused", request=request)
    if request.method == "PUT":
        return httpx.Response(201)
    raise AssertionError(f"nieoczekiwane wywołanie: {request.method} {request.url}")


def test_wysylka_bez_odpowiedzi_bramki_pokazuje_stan_nierozstrzygniety_i_blokuje_ponowna_probe(
    qtbot, tmp_path, watek_z_profilem, pomost_zadan, monkeypatch
):
    """Stan 6: bramka JPK
    nie odpowiada. `uslugi.jpk.wyslij_v7m_i_zapisz` zostawia
    `proba_wysylki_jpk` OTWARTĄ (`zakonczono_ts IS NULL`) i oddaje
    `VatJpkError` z kodem `KOD_WYNIK_NIEZNANY` — dokładnie ta ścieżka, którą
    `EkranVatJpk._blad` musi odróżnić od zwykłego błędu domenowego.

    Sprawdzone: (1) żadne modalne okno błędu się NIE pokazuje — trwałe
    zdanie na ekranie zastępuje je; (2) zdanie mówi o BRAKU
    rozstrzygnięcia, nigdy „nie wysłano"; (3) przycisk wysyłki zostaje
    wyłączony, z tooltipem tłumaczącym dlaczego; (4) rejestry VAT
    wygenerowane wcześniej zostają na ekranie bez zmian — dane lokalne
    nie znikają, bo bramka nie odpowiedziała."""
    cfg, watek = watek_z_profilem
    _nadwyzka_zero(watek, cfg, "2026-10")
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")

    f_sprzedaz = _dodaj_fakture_sprzedazy(
        watek.conn, numer="FV/2026/1", data="2026-10-05", pozycje=(("23", "10000.00", "2300.00"),)
    )
    f_zakup = _dodaj_fakture_zakupu(watek.conn, netto="1000.00", vat="230.00", data="2026-10-10")
    rv.zasilanie_sprzedaz(watek.conn, f_sprzedaz)
    rv.zasilanie_zakup(watek.conn, f_zakup, prawo_do_odliczenia="pelne")

    kpir_model.zapisz_remanent_poczatkowy(
        watek.conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    kpir_model.zaksieguj_fakture_zakupu(watek.conn, f_zakup, miesiac="2026-10")
    kpir_model.zaksieguj_przychod(
        watek.conn,
        rok=2026,
        miesiac="2026-10",
        data_zdarzenia=date(2026, 10, 5),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Gmina Testowa",
        opis="Faktura FV/2026/1",
        kwota_netto=Decimal("10000.00"),
        nip_pracodawcow=[],
        nr_ksef=None,
        zrodlo_id=f_sprzedaz,
    )

    monkeypatch.setattr(
        "eliczydlo.gui.screens.vat_jpk.QMessageBox.information", lambda *a, **k: None
    )

    with httpx.Client(transport=httpx.MockTransport(_mock_handler_polaczenie_zerwane)) as client:
        ekran = EkranVatJpk(cfg, watek, stan, http_klient_testowy=client)
        qtbot.addWidget(ekran)
        qtbot.waitUntil(
            lambda: "Sprawdzanie statusu VAT" not in ekran._etykieta_status_vat.text(),
            timeout=5000,
        )

        _pokaz_okres(qtbot, ekran, "2026-10")
        with pomost_zadan.czekaj_na(qtbot, "vat_jpk_generuj_v7m"):
            ekran._przycisk_generuj_v7m.click()
        assert ekran._przycisk_wyslij.isEnabled()
        # `ekran` nigdy nie jest `.show`-owany w tym teście (offscreen,
        # bez okna) — `isVisible` byłoby zawsze `False` niezależnie od
        # `setVisible`, bo zależy też od widoczności przodków. `isHidden`
        # czyta WYŁĄCZNIE własną flagę tego widgetu, ustawianą explicite
        # przez `setVisible`/`_wyczysc_stan_wysylki`.
        assert ekran._etykieta_stan_wysylki.isHidden()

        monkeypatch.setattr(PotwierdzenieWysylkiJPKDialog, "exec", lambda self: QDialog.DialogCode.Accepted)

        # `pokaz_blad_domenowy` (gui.dialogi) buduje `QMessageBox(rodzic)` i
        # woła `.exec` — gdyby stan 6 PRZEZ POMYŁKĘ spadł na tę ścieżkę
        # zamiast na trwałe zdanie, ten monkeypatch łapie to jako wpis na
        # liście zamiast zawieszenia testu na modalnej pętli zdarzeń
        # (offscreen Qt nie ma kto kliknąć „OK").
        wywolania_okien: list[str] = []
        monkeypatch.setattr(
            "eliczydlo.gui.dialogi.QMessageBox.exec",
            lambda self: (wywolania_okien.append(self.text()), QMessageBox.StandardButton.Ok)[1],
        )
        with qtbot.waitSignal(pomost_zadan.blad, timeout=5000):
            ekran._przycisk_wyslij.click()

    assert wywolania_okien == [], (
        f"stan 6 pokazał modalne okno zamiast trwałego zdania: {wywolania_okien}"
    )

    assert ekran._przycisk_wyslij.isEnabled() is False, (
        "wysyłka ma zostać wyłączona, dopóki stan się nie wyjaśni — ponowna "
        "próba na ślepo grozi drugą deklaracją w urzędzie"
    )
    assert "nie odpowiedziała" in ekran._przycisk_wyslij.toolTip()

    tekst_stanu = ekran._etykieta_stan_wysylki.text()
    assert not ekran._etykieta_stan_wysylki.isHidden()
    assert "nie ma rozstrzygnięcia" in tekst_stanu
    assert "nie wysłano" not in tekst_stanu.lower()
    assert "2026-10" in tekst_stanu

    # Dane lokalne — rejestry pokazane przy generacji — bez zmian.
    assert ekran._model_sprzedaz.rowCount() == 1
    assert ekran._model_zakup.rowCount() == 1
    assert "P_38" in ekran._etykieta_sumy.text()

    import sqlite3

    # `watek.conn` bezpośrednio: to kliknięcie kończy się `_blad` (bramka
    # nie odpowiedziała), a `_blad` dla `_POL_WYSLIJ` w `screens/vat_jpk.py`
    # (gałąź `KOD_WYNIK_NIEZNANY`) tylko ustawia trwałe zdanie na ekranie —
    # nie zleca żadnego kolejnego zadania. Patrz komentarz przy
    # analogicznym odczycie wyżej w tym pliku.
    watek.conn.row_factory = sqlite3.Row
    proba = watek.conn.execute(
        "SELECT * FROM proba_wysylki_jpk WHERE okres = ? ORDER BY id DESC LIMIT 1", ("2026-10",)
    ).fetchone()
    assert proba is not None
    assert proba["zakonczono_ts"] is None, "próba miała zostać OTWARTA, nie zamknięta"
    wysylka = watek.conn.execute(
        "SELECT * FROM jpk_v7m_wysylka WHERE okres = ?", ("2026-10",)
    ).fetchone()
    assert wysylka is None, "bramka nie odpowiedziała — nie ma czego zapisać jako rozstrzygnięte"


def test_brak_konfiguracji_przy_generowaniu_v7m_pokazuje_komunikat_a_nie_wywala_okna(
    qtbot, tmp_path, pomost_zadan, monkeypatch
):
    """`podatnik_data_urodzenia`/`email`/`kod_urzedu_skarbowego` brakujące
    w config.toml podnoszą `KonfiguracjaError` (już napisany pod odbiorcę
    w oknie, `core.config`) — ekran musi to pokazać w oknie komunikatu i
    zostać w stanie używalnym, nie wywalić się (blokady konfiguracyjne
    mają być czytelne; wywalony stos wywołań w oknie to porażka)."""
    plik = tmp_path / "config.toml"
    plik.write_text(
        f"""
[baza]
migracja_przy_starcie = true

[harmonogram]
system = 'schtasks'

[firma]
nazwa = "Testowa Firma"
nip = "1122003017"
# generator JPK_V7M czyta formę prawną, żeby wybrać gałąź Podmiot1
# (OsobaFizyczna / OsobaNiefizyczna). Bez tego pola odmawia — decyzja 
# bez domyślnika. Ten config opisuje JDG, tak jak przed.
forma_prawna = "jdg"

[podatnik]
imie = "Jan"
nazwisko = "Testowy"

[dzialalnosc]
data_rozpoczecia = 2026-07-14

[sciezki]
baza_danych = "dane/eliczydlo.db"
eksport = "eksport"
biezace = "biezace"
xsd = "{_XSD_KATALOG.as_posix()}"

[sekrety]
zrodlo = 'dpapi'
katalog = "{(tmp_path / "sekrety").as_posix()}"

[ksef]
srodowisko_domyslne = "test"

[ksef.srodowiska.test]
base_url = "https://api-test.ksef.mf.gov.pl/api/v2"

[jpk]
srodowisko_domyslne = "test"
""",
        encoding="utf-8",
    )
    cfg = core_config.wczytaj(sciezka_config=plik)
    sciezka_bazy = tmp_path / "test.db"
    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    oznacz_profil_vat(conn_setup)
    conn_setup.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()

    try:
        stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
        ekran = EkranVatJpk(cfg, watek, stan)
        qtbot.addWidget(ekran)
        qtbot.waitUntil(
            lambda: "Sprawdzanie statusu VAT" not in ekran._etykieta_status_vat.text(),
            timeout=5000,
        )

        wywolania = []
        monkeypatch.setattr(
            QMessageBox, "exec", lambda self: wywolania.append(self.text()) or QMessageBox.StandardButton.Ok
        )

        _nadwyzka_zero(watek, cfg, "2026-10")
        _pokaz_okres(qtbot, ekran, "2026-10")
        with qtbot.waitSignal(pomost_zadan.blad, timeout=5000):
            ekran._przycisk_generuj_v7m.click()

        qtbot.wait(50)
        assert len(wywolania) == 1
        assert "data_urodzenia" in wywolania[0]
        assert ekran._przycisk_generuj_v7m.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_uzgodnienie_pokazuje_raport_pozycja_po_pozycji(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranVatJpk(cfg, watek, stan)
    qtbot.addWidget(ekran)
    qtbot.waitUntil(
        lambda: "Sprawdzanie statusu VAT" not in ekran._etykieta_status_vat.text(),
        timeout=5000,
    )

    # Sprzedaż zaksięgowana w KPIR, ale NIE zasilona do rejestru VAT za
    # ten okres -> uzgodnienie musi to wypisać jako rozbieżność konkretnej
    # pozycji, nie samą liczbą różnicy.
    from eliczydlo.kpir import model as kpir_model

    kpir_model.zapisz_remanent_poczatkowy(
        watek.conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    faktura = _dodaj_fakture_sprzedazy(watek.conn, numer="FV/2026/1", data="2026-10-05")
    kpir_model.zaksieguj_przychod(
        watek.conn,
        rok=2026,
        miesiac="2026-10",
        data_zdarzenia=date(2026, 10, 5),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Gmina Testowa",
        opis="Faktura testowa",
        kwota_netto=Decimal("500.00"),
        nip_pracodawcow=[],
        zrodlo_id=faktura,
    )

    wywolania = []
    monkeypatch.setattr(
        QMessageBox, "exec", lambda self: wywolania.append(self.text()) or QMessageBox.StandardButton.Ok
    )

    ekran._pole_okres.setText("2026-10")
    with pomost_zadan.czekaj_na(qtbot, "vat_jpk_uzgodnij"):
        ekran._przycisk_uzgodnij.click()

    qtbot.wait(50)
    assert len(wywolania) == 1
    tekst = wywolania[0]
    assert "ROZBIEŻNOŚĆ" in tekst
    # Linia konkretnej pozycji, a nie sama kwota: kwotę 500 niesie też nagłówek sumy KPiR.
    assert f"kpir_wpis faktura_sprzedazy_id={faktura} (FV/2026/1): 500.00 zł — BRAK w rejestrze VAT" in tekst


def test_generowanie_jpk_st_pisze_plik(qtbot, watek_gotowy, pomost_zadan):
    """Trzeci przycisk generacji — mirror `generuj_v7m`/
    `generuj_pkpir`: ewidencja pusta, więc `jpk.st.generuj` nie ma czego
    odrzucić (`_wymagaj_dane` iteruje po zerowej liczbie wierszy) — sam
    zapis pliku i aktualizacja etykiety są tym, co ten test dowodzi."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranVatJpk(cfg, watek, stan)
    qtbot.addWidget(ekran)
    qtbot.waitUntil(
        lambda: "Sprawdzanie statusu VAT" not in ekran._etykieta_status_vat.text(),
        timeout=5000,
    )

    ekran._selektor_rok_st.setValue(2026)
    with pomost_zadan.czekaj_na(qtbot, "vat_jpk_generuj_st"):
        ekran._przycisk_generuj_st.click()

    assert ekran._przycisk_generuj_st.isEnabled()
    assert "Zapisano" in ekran._etykieta_st.text()
    assert (cfg.sciezka("biezace") / "2026" / "jpk" / "JPK_ST_2026.xml").is_file()


def test_podglad_jpk_pokazuje_kontrole_p_wobec_k(
    qtbot, watek_z_profilem, pomost_zadan, monkeypatch
):
    """Podgląd czyta PLIK wygenerowany przez program (`jpk_v7m_deklaracja`
    -> sciezka_xml), nie stan bazy: to, co pokaże, jest tym, co pójdzie
    do urzędu. Kontrola zgodności jest częścią tekstu, nie osobnym
    komunikatem."""
    cfg, watek = watek_z_profilem
    _nadwyzka_zero(watek, cfg, "2026-10")
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")

    f_sprzedaz = _dodaj_fakture_sprzedazy(
        watek.conn,
        numer="FV/2026/1",
        data="2026-10-05",
        pozycje=(("23", "10000.00", "2300.00"),),
    )
    rv.zasilanie_sprzedaz(watek.conn, f_sprzedaz)

    ekran = EkranVatJpk(cfg, watek, stan)
    qtbot.addWidget(ekran)
    qtbot.waitUntil(
        lambda: "Sprawdzanie statusu VAT" not in ekran._etykieta_status_vat.text(),
        timeout=5000,
    )

    _pokaz_okres(qtbot, ekran, "2026-10")
    with pomost_zadan.czekaj_na(qtbot, "vat_jpk_generuj_v7m"):
        ekran._przycisk_generuj_v7m.click()

    monkeypatch.setattr(
        "eliczydlo.gui.screens.vat_jpk.QMessageBox.information", lambda *a, **k: None
    )
    przechwycone: list[PodgladJPKDialog] = []
    monkeypatch.setattr(
        PodgladJPKDialog,
        "exec",
        lambda self: przechwycone.append(self) or QDialog.DialogCode.Accepted,
    )

    with pomost_zadan.czekaj_na(qtbot, "vat_jpk_podglad_jpk"):
        ekran._przycisk_podglad_jpk.click()

    assert len(przechwycone) == 1
    tekst = przechwycone[0]._pole.toPlainText()
    assert "Kontrola: sprawdzone pola P_ i sumy kontrolne zgadzają się z ewidencją." in tekst
    assert "P_19" in tekst and "10000" in tekst
    assert "P_51" in tekst and "2300" in tekst
    assert ekran._przycisk_podglad_jpk.isEnabled()


def test_podglad_jpk_z_pliku_uzytkownika_pokazuje_rozbieznosc(
    qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch
):
    """Plik wskazany przez użytkownika idzie tą samą drogą co wygenerowany,
    tylko jako bajty (`podglad_jpk_z_bajtow`): jedna zła suma w P_38
    zamyka plik z rozbieżnością wskazującą to pole."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranVatJpk(cfg, watek, stan)
    qtbot.addWidget(ekran)
    qtbot.waitUntil(
        lambda: "Sprawdzanie statusu VAT" not in ekran._etykieta_status_vat.text(),
        timeout=5000,
    )

    plik = tmp_path / "cudzy-jpk.xml"
    plik.write_bytes(
        _jpk_reczny(
            pola={**_pola_rekeczne(), "P_38": "9999"},
            sprzedaz=[_SPRZEDAZ_23, _SPRZEDAZ_ZW],
            zakup=[_ZAKUP],
            podatek_nalezny="2300.00",
            podatek_naliczony="230.00",
        )
    )
    monkeypatch.setattr(
        QFileDialog, "getOpenFileName", lambda *a, **k: (str(plik), "Pliki XML (*.xml)")
    )
    przechwycone: list[PodgladJPKDialog] = []
    monkeypatch.setattr(
        PodgladJPKDialog,
        "exec",
        lambda self: przechwycone.append(self) or QDialog.DialogCode.Accepted,
    )

    with pomost_zadan.czekaj_na(qtbot, "vat_jpk_podglad_jpk_plik"):
        ekran._przycisk_podglad_jpk_plik.click()

    assert len(przechwycone) == 1
    tekst = przechwycone[0]._pole.toPlainText()
    assert "P_38" in tekst and "9999" in tekst
    assert "ROZBIEŻNOŚCI" in tekst
    assert ekran._przycisk_podglad_jpk_plik.isEnabled()


def test_podglad_upo_bez_wysylki_pokazuje_informacje(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """UPO dla okresu bez wysyłki to `None` z usługi: okno mówi to
    zdaniem, nie błędem."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranVatJpk(cfg, watek, stan)
    qtbot.addWidget(ekran)
    qtbot.waitUntil(
        lambda: "Sprawdzanie statusu VAT" not in ekran._etykieta_status_vat.text(),
        timeout=5000,
    )

    komunikaty: list[tuple[object, ...]] = []
    monkeypatch.setattr(
        QMessageBox,
        "information",
        lambda *a, **k: komunikaty.append(a) or QMessageBox.StandardButton.Ok,
    )

    ekran._pole_okres.setText("2026-10")
    with pomost_zadan.czekaj_na(qtbot, "vat_jpk_podglad_upo"):
        ekran._przycisk_podglad_upo.click()

    assert len(komunikaty) == 1
    assert "Brak UPO" in str(komunikaty[0][1])
    assert "nie ma jeszcze UPO" in str(komunikaty[0][2])
    assert ekran._przycisk_podglad_upo.isEnabled()


def test_podglad_upo_z_pliku_uzytkownika(
    qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch
):
    """UPO wskazane plikiem pokazuje numer referencyjny i skrót dokumentu
    — to one są dowodem złożenia."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranVatJpk(cfg, watek, stan)
    qtbot.addWidget(ekran)
    qtbot.waitUntil(
        lambda: "Sprawdzanie statusu VAT" not in ekran._etykieta_status_vat.text(),
        timeout=5000,
    )

    plik = tmp_path / "upo-podpisane.xml"
    plik.write_bytes(_UPO_TESTOWE)
    monkeypatch.setattr(
        QFileDialog, "getOpenFileName", lambda *a, **k: (str(plik), "Pliki XML (*.xml)")
    )
    przechwycone: list[PodgladJPKDialog] = []
    monkeypatch.setattr(
        PodgladJPKDialog,
        "exec",
        lambda self: przechwycone.append(self) or QDialog.DialogCode.Accepted,
    )

    with pomost_zadan.czekaj_na(qtbot, "vat_jpk_podglad_upo_plik"):
        ekran._przycisk_podglad_upo_plik.click()

    assert len(przechwycone) == 1
    tekst = przechwycone[0]._pole.toPlainText()
    assert "ABCD1234567890EFGH234567890IJKL" in tekst
    assert "0123456789abcdef" in tekst
    assert ekran._przycisk_podglad_upo_plik.isEnabled()


def test_generowanie_v7m_pokazuje_pozycje_poza_jpk(qtbot, watek_z_profilem, pomost_zadan, zapadka_okien_bledu):
    """WDT bez dowodu i bez stawki krajowej wchodzi za okres ze stawką krajową: JPK za ten okres odmawia z numerem
    dokumentu i poleceniem uzupełnienia, zamiast pominąć dostawę po cichu."""
    cfg, watek = watek_z_profilem
    _nadwyzka_zero(watek, cfg, "2026-12")
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")

    f_wdt = _dodaj_fakture_sprzedazy(
        watek.conn,
        numer="WDT/2026/1",
        data="2026-10-05",
        pozycje=(("0 WDT", "1000.00", "0.00"),),
    )
    rv.zasilanie_sprzedaz(watek.conn, f_wdt)

    ekran = EkranVatJpk(cfg, watek, stan)
    qtbot.addWidget(ekran)
    qtbot.waitUntil(
        lambda: "Sprawdzanie statusu VAT" not in ekran._etykieta_status_vat.text(),
        timeout=5000,
    )

    # Dostawa z października bez dowodu wypada w grudniu (art. 42 ust. 12 pkt 2): tam bez stawki.
    _pokaz_okres(qtbot, ekran, "2026-12")
    # Odmowa okresu wraca sygnałem `blad`, a nie `wynik_gotowy`.
    with qtbot.waitSignal(pomost_zadan.blad, timeout=5000):
        ekran._przycisk_generuj_v7m.click()

    # `pokaz_blad_domenowy` otwiera `QMessageBox.exec` na instancji, więc treść odmowy łapie fikstura okien błędu.
    assert any(
        "nie można złożyć JPK" in okno.tekst and "rejestr-vat stawka-krajowa" in okno.tekst
        for okno in zapadka_okien_bledu
    )


def test_korekta_jpk_v7m_przekazuje_uzasadnienie_z_pola_do_adaptera(
    qtbot, watek_z_profilem, pomost_zadan, monkeypatch
):
    """Pole „Uzasadnienie korekty” trafia do `polecenia.generuj_jpk_v7m` (art. 81 § 2b OP).
    Adapter dostaje przycięty tekst i kończy błędem, więc żadna deklaracja nie
    powstaje; test sprawdza to, co adapter dostał."""
    cfg, watek = watek_z_profilem
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranVatJpk(cfg, watek, stan)
    qtbot.addWidget(ekran)
    qtbot.waitUntil(
        lambda: "Sprawdzanie statusu VAT" not in ekran._etykieta_status_vat.text(),
        timeout=5000,
    )
    przyjete: list[tuple[str, object]] = []

    def atrapa(cfg_, conn, okres, **kwargs):
        przyjete.append((okres, kwargs["uzasadnienie"]))
        raise VatJpkError("atrapa adaptera: generowanie zatrzymane")

    monkeypatch.setattr(polecenia, "generuj_jpk_v7m", atrapa)

    def podglad_atrapa(cfg_, conn, okres, **kwargs):
        # Podgląd jest osobnym krokiem przed zapisem. Ten test sprawdza przekazanie uzasadnienia, więc podgląd
        # zwraca je bez walidacji korekty (scenariusz nie ma złożenia, a przy pierwszym złożeniu uzasadnienie odmawia).
        return PodgladV7(
            okres=okres,
            rodzaj="JPK_V7M",
            data_wytworzenia="2026-09-05T10:00:00+02:00",
            sha256="0" * 64,
            cel_zlozenia=2,
            p_38=None,
            p_48=None,
            p_51=None,
            p_53=None,
            zwrot_termin=None,
            uzasadnienie=kwargs["uzasadnienie"],
            uwagi=(),
        )

    monkeypatch.setattr(polecenia, "podglad_przed_jpk_v7m", podglad_atrapa)
    _pokaz_okres(qtbot, ekran, "2026-10")
    ekran._pole_uzasadnienia.setText("  Zawyżony podatek naliczony ")

    with qtbot.waitSignal(pomost_zadan.blad, timeout=5000):
        ekran._przycisk_generuj_v7m.click()

    assert przyjete == [("2026-10", "Zawyżony podatek naliczony")]



def test_zwrot_wybrany_w_oknie_idzie_do_v7k_i_do_potwierdzenia(
    qtbot, watek_kwartalny, pomost_zadan, monkeypatch
):
    """Zwrot wybrany w oknie (`rozliczeniowy-25`) dociera do generatora JPK_V7K i do potwierdzenia wysyłki.
    Kwartał 4: sprzedaż 1000,00 netto + VAT 230,00 (październik), zakup 5000,00 + VAT 1150,00 (grudzień).
    Nadwyżka 1150 - 230 = 920,00 idzie w P_54 na rachunek, P_62 = 0. Potwierdzenie pokazuje wiersz
    „Zwrot nadwyżki (P_54): 920,00 zł, wskazany w polu P_56” i nie pokazuje przeniesienia (P_62).
    Potwierdzenie nie wysyła nic: użytkownik je odrzuca, więc bramka e-Dokumenty nie jest wołana.

    MUTACJA-DOWOD: usunięcie `zwrot_termin=` przy `polecenia.generuj_jpk_v7k` w oknie — P_54 znika,
    a 920,00 wraca do P_62 i do potwierdzenia.
    """
    cfg, watek = watek_kwartalny
    _nadwyzka_zero(watek, cfg, "2026-12")
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")

    f_sprzedaz = _dodaj_fakture_sprzedazy(
        watek.conn, numer="FV/2026/1", data="2026-10-05", pozycje=(("23", "1000.00", "230.00"),)
    )
    rv.zasilanie_sprzedaz(watek.conn, f_sprzedaz)
    f_zakup = _dodaj_fakture_zakupu(watek.conn, netto="5000.00", vat="1150.00", data="2026-12-10")
    rv.zasilanie_zakup(watek.conn, f_zakup, prawo_do_odliczenia="pelne")

    ekran = EkranVatJpk(cfg, watek, stan)
    qtbot.addWidget(ekran)
    qtbot.waitUntil(
        lambda: "Sprawdzanie statusu VAT" not in ekran._etykieta_status_vat.text(),
        timeout=5000,
    )
    _pokaz_okres(qtbot, ekran, "2026-12")
    ekran._wybor_zwrotu.setCurrentIndex(ekran._wybor_zwrotu.findData("rozliczeniowy-25"))

    with pomost_zadan.czekaj_na(qtbot, "vat_jpk_generuj_v7m"):
        ekran._przycisk_generuj_v7m.click()

    assert ekran._ostatni_wynik_v7k is not None
    kwoty = ekran._ostatni_wynik_v7k.dane.kwartal_dane
    assert kwoty.p_54_zwrot == Decimal("920")
    assert kwoty.p_62_do_przeniesienia == Decimal("0")

    pokazane: list[PotwierdzenieWysylkiJPKDialog] = []
    monkeypatch.setattr(
        PotwierdzenieWysylkiJPKDialog,
        "exec",
        lambda self: pokazane.append(self) or QDialog.DialogCode.Rejected,
    )
    ekran._przycisk_wyslij.click()

    assert len(pokazane) == 1
    tresc = "\n".join(etykieta.text() for etykieta in pokazane[0].findChildren(QLabel))
    assert "Zwrot nadwyżki (P_54): 920,00 zł, wskazany w polu P_56" in tresc
    assert "(P_62)" not in tresc


@pytest.mark.parametrize(
    ("cel_zlozenia", "z_deklaracja", "korekta"),
    [(1, True, False), (2, True, True), (2, False, True)],
    ids=["pierwszy_plik_z_deklaracja", "korekta_z_deklaracja", "korekta_v7k_bez_deklaracji"],
)
def test_potwierdzenie_nazywa_korekte_po_celu_zlozenia(qtbot, cel_zlozenia, z_deklaracja, korekta):
    """Potwierdzenie nieodwracalnej wysyłki mówi, że plik jest korektą, gdy CelZlozenia == 2, i nie mówi tego przy
    pierwszym pliku. Liczby policzone ręcznie: należny 230,00 minus naliczony 150,00 = do zapłaty 80,00 zł.
    Atrapa `DaneOkresuJPK` niesie tylko pola, które czyta okno."""
    from types import SimpleNamespace

    dane = SimpleNamespace(
        cel_zlozenia=cel_zlozenia,
        p_38_podatek_nalezny=Decimal("230.00"),
        p_48_podatek_naliczony=Decimal("150.00"),
        p_51_do_zaplaty=Decimal("80.00"),
        zwrot_termin=None,
        p_54_zwrot=Decimal("0"),
        p_62_do_przeniesienia=Decimal("0"),
    )
    okno = PotwierdzenieWysylkiJPKDialog(
        "2026-09", dane, "test", forma_prawna="jdg", rodzaj="JPK_V7M", z_deklaracja=z_deklaracja
    )
    qtbot.addWidget(okno)

    tresc = "\n".join(etykieta.text() for etykieta in okno.findChildren(QLabel))
    if z_deklaracja:
        assert "Do zapłaty (P_51): 80,00 zł" in tresc
    assert ("To jest KOREKTA" in tresc) is korekta


def test_potwierdzenie_pokazuje_zerowy_p51_gdy_plik_niesie_deklaracje(qtbot):
    """Plik z deklaracją niesie P_51 także wtedy, gdy wynosi zero, bo należny równa się naliczonemu. Potwierdzenie
    pokazuje go zawsze, zgodnie z treścią pliku, a nie tylko wtedy, gdy kwota jest niezerowa. Ręcznie: należny
    230,00 minus naliczony 230,00 daje 0,00 zł do zapłaty."""
    from types import SimpleNamespace

    dane = SimpleNamespace(
        cel_zlozenia=1,
        p_38_podatek_nalezny=Decimal("230.00"),
        p_48_podatek_naliczony=Decimal("230.00"),
        p_51_do_zaplaty=Decimal("0"),
        zwrot_termin=None,
        p_54_zwrot=Decimal("0"),
        p_62_do_przeniesienia=Decimal("0"),
    )
    okno = PotwierdzenieWysylkiJPKDialog(
        "2026-09", dane, "test", forma_prawna="jdg", rodzaj="JPK_V7M", z_deklaracja=True
    )
    qtbot.addWidget(okno)

    tresc = "\n".join(etykieta.text() for etykieta in okno.findChildren(QLabel))
    assert "Do zapłaty (P_51): 0,00 zł" in tresc


@pytest.mark.parametrize("rodzaj", ["JPK_V7M", "JPK_V7K"])
def test_potwierdzenie_nazywa_plik_z_metody_i_mowi_przyszlym_czasem(qtbot, rodzaj):
    """Przed wysyłką na bramkę testową potwierdzenie nazywa plik metodą okresu (tytuł, zdanie i przycisk), a zdanie
    może mieć tylko czas przyszły: wysyłka dopiero pójdzie. Atrapa `DaneOkresuJPK` jak w teście korekty; za
    kwartał (V7K) plik za miesiąc 1 albo 2 nie niesie deklaracji, więc `z_deklaracja=False`."""
    from types import SimpleNamespace

    dane = SimpleNamespace(
        cel_zlozenia=1,
        p_38_podatek_nalezny=Decimal("230.00"),
        p_48_podatek_naliczony=Decimal("150.00"),
        p_51_do_zaplaty=Decimal("80.00"),
        zwrot_termin=None,
        p_54_zwrot=Decimal("0"),
        p_62_do_przeniesienia=Decimal("0"),
    )
    okno = PotwierdzenieWysylkiJPKDialog(
        "2026-09", dane, "test", forma_prawna="jdg", rodzaj=rodzaj, z_deklaracja=(rodzaj == "JPK_V7M")
    )
    qtbot.addWidget(okno)

    assert okno.windowTitle() == f"Potwierdź wysyłkę {rodzaj} do e-bramki"
    assert okno.przycisk_potwierdz.text() == f"Wyślij {rodzaj}"
    teksty = " ".join(etykieta.text() for etykieta in okno.findChildren(QLabel))
    assert f"wysyłka pójdzie na bramkę testową MF i nie będzie złożeniem deklaracji {rodzaj}." in teksty
    assert "poszła" not in teksty
    drugi = "JPK_V7K" if rodzaj == "JPK_V7M" else "JPK_V7M"
    assert drugi not in teksty


def test_kwartalna_generacja_i_wysylka_v7k_z_okna(
    qtbot, watek_kwartalny, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """Okno kwartalnika za grudzień (ostatni miesiąc kwartału): przycisk „Generuj JPK_V7K” zapisuje plik, potwierdzenie
    pokazuje kwotę kwartału (P_51 = 230,00 zł), a wysyłka idzie adapterem `wyslij_jpk_v7k` do atrapy bramki i zapisuje
    wiersz `jpk_v7k_wysylka` ze statusem przetworzone i numerem z bramki. Sprzedaż 1000,00 zł netto + 230,00 zł VAT
    w grudniu, bez zakupów, więc P_38 = 230,00 zł i P_51 = 230,00 zł (C293#3)."""
    import sqlite3

    cfg, watek = watek_kwartalny
    # P_39 grudnia niesie nadwyżkę z deklaracji za wrzesień; bez zapisu zerowej generacja odmawia (jpk.brak_nadwyzki_otwarcia).
    _nadwyzka_zero(watek, cfg, "2026-12")
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")

    f_sprzedaz = _dodaj_fakture_sprzedazy(
        watek.conn, numer="FV/2026/1", data="2026-12-05", pozycje=(("23", "1000.00", "230.00"),)
    )
    rv.zasilanie_sprzedaz(watek.conn, f_sprzedaz)
    # Wysyłka sprawdza, czy miesiąc ma księgę KPiR zgodną z ewidencją (jak przy V7M).
    kpir_model.zapisz_remanent_poczatkowy(
        watek.conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    kpir_model.zaksieguj_przychod(
        watek.conn,
        rok=2026,
        miesiac="2026-12",
        data_zdarzenia=date(2026, 12, 5),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Gmina Testowa",
        opis="Faktura FV/2026/1",
        kwota_netto=Decimal("1000.00"),
        nip_pracodawcow=[],
        nr_ksef=None,
        zrodlo_id=f_sprzedaz,
    )

    monkeypatch.setattr("eliczydlo.gui.screens.vat_jpk.QMessageBox.information", lambda *a, **k: None)
    pokazane: list[PotwierdzenieWysylkiJPKDialog] = []
    monkeypatch.setattr(
        PotwierdzenieWysylkiJPKDialog,
        "exec",
        lambda self: pokazane.append(self) or QDialog.DialogCode.Accepted,
    )

    with httpx.Client(transport=httpx.MockTransport(_mock_handler_sukces)) as client:
        ekran = EkranVatJpk(cfg, watek, stan, http_klient_testowy=client)
        qtbot.addWidget(ekran)
        qtbot.waitUntil(
            lambda: "Sprawdzanie statusu VAT" not in ekran._etykieta_status_vat.text(),
            timeout=5000,
        )
        _pokaz_okres(qtbot, ekran, "2026-12")
        with pomost_zadan.czekaj_na(qtbot, "vat_jpk_generuj_v7m"):
            ekran._przycisk_generuj_v7m.click()

        assert ekran._ostatni_wynik_v7k is not None
        assert ekran._ostatni_wynik_v7k.dane.kwartal_dane.p_51_do_zaplaty == Decimal("230.00")

        with pomost_zadan.czekaj_na(qtbot, "vat_jpk_wyslij"):
            ekran._przycisk_wyslij.click()
        qtbot.waitUntil(lambda: "nowej generacji" in ekran._przycisk_wyslij.toolTip(), timeout=5000)
        assert not ekran._przycisk_wyslij.isEnabled()

    assert len(pokazane) == 1
    tresc = "\n".join(etykieta.text() for etykieta in pokazane[0].findChildren(QLabel))
    assert "230,00 zł" in tresc

    watek.conn.row_factory = sqlite3.Row
    wiersz = watek.conn.execute(
        "SELECT * FROM jpk_v7k_wysylka WHERE okres = ?", ("2026-12",)
    ).fetchone()
    assert wiersz is not None
    assert wiersz["status"] == "przetworzone"
    assert wiersz["numer_referencyjny"] == _REF


def test_napis_pola_uzasadnienia_niesie_prog_z_uslugi(qtbot, watek_gotowy, monkeypatch):
    """Próg w napisie pola idzie z usługi: po podmianie odczytu pokazuje nową kwotę."""
    monkeypatch.setattr(
        polecenia, "pobierz_prog_uzasadnienia_korekty", lambda cfg, conn, *, kontekst: Decimal("12345.67")
    )
    cfg, watek = watek_gotowy
    ekran = EkranVatJpk(cfg, watek, StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)

    qtbot.waitUntil(lambda: "12345,67" in ekran._pole_uzasadnienia.placeholderText(), timeout=5000)
    assert ekran._pole_uzasadnienia.placeholderText() == (
        "Uzasadnienie korekty (tylko przy nadpłacie ponad 12345,67 zł)"
    )


def test_zamkniecie_probe_po_nierozstrzygnietej_wysylce_wola_adapter_po_potwierdzeniu(
    qtbot, watek_gotowy, monkeypatch
):
    """Przycisk „Zamknij próbę wysyłki” pojawia się przy nierozstrzygniętej wysyłce. Adapter
    `zamknij_probe_jpk` wołany jest dopiero po „Tak” w dialogu, z okresem ostatniej wysyłki i pustym
    numerem referencyjnym (pusty numer znaczy deklarację odrzuconą)."""
    from eliczydlo.gui.screens import vat_jpk as vat_modul
    from eliczydlo.uslugi.jpk import srodowisko_wysylki_jpk

    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranVatJpk(cfg, watek, stan)
    qtbot.addWidget(ekran)
    ekran._pokaz_wysylke_nierozstrzygnieta(
        RuntimeError("bramka nie odpowiedziała"), okres="2026-08", rodzaj="JPK_V7M"
    )
    assert not ekran._przycisk_zamknij_probe.isHidden()

    wolania: list[dict] = []

    def _spy_adapter(cfg_, conn, *, kontekst, okres, srodowisko, numer_referencyjny, rodzaj=None):
        wolania.append(
            {"okres": okres, "srodowisko": srodowisko, "numer_referencyjny": numer_referencyjny, "rodzaj": rodzaj}
        )
        return 5

    monkeypatch.setattr(polecenia, "zamknij_probe_jpk", _spy_adapter)
    monkeypatch.setattr(vat_modul.QInputDialog, "getText", staticmethod(lambda *_a, **_k: ("", True)))
    monkeypatch.setattr(vat_modul.QMessageBox, "question", staticmethod(lambda *_a, **_k: QMessageBox.StandardButton.Yes))
    monkeypatch.setattr(vat_modul.QMessageBox, "information", staticmethod(lambda *_a, **_k: None))

    ekran._przycisk_zamknij_probe.click()
    qtbot.waitUntil(lambda: ekran._przycisk_zamknij_probe.isEnabled() and bool(wolania), timeout=10000)

    assert wolania == [
        {"okres": "2026-08", "srodowisko": srodowisko_wysylki_jpk(cfg), "numer_referencyjny": "", "rodzaj": None}
    ]


def test_zamkniecie_probe_odpowiedz_nie_nie_wola_adaptera_i_zostawia_przycisk(qtbot, watek_gotowy, monkeypatch):
    """Odpowiedź „Nie” w dialogu zamknięcia próby nie zamyka jej: adapter `zamknij_probe_jpk` nie dostaje wywołania,
    a przycisk zostaje aktywny i widoczny. Bez tej gałęzi kliknięcie zamykałoby próbę jako odrzuconą i odblokowywało
    drugą wysyłkę za ten sam okres. Test pilnuje strażnika `if odpowiedz != Yes: return` (C293#2)."""
    from eliczydlo.gui.screens import vat_jpk as vat_modul

    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranVatJpk(cfg, watek, stan)
    qtbot.addWidget(ekran)
    ekran._pokaz_wysylke_nierozstrzygnieta(
        RuntimeError("bramka nie odpowiedziała"), okres="2026-08", rodzaj="JPK_V7M"
    )
    assert not ekran._przycisk_zamknij_probe.isHidden()
    assert ekran._przycisk_zamknij_probe.isEnabled()

    wolania: list[dict] = []
    monkeypatch.setattr(polecenia, "zamknij_probe_jpk", lambda *_a, **k: wolania.append(k) or 5)
    monkeypatch.setattr(vat_modul.QInputDialog, "getText", staticmethod(lambda *_a, **_k: ("", True)))
    monkeypatch.setattr(
        vat_modul.QMessageBox, "question", staticmethod(lambda *_a, **_k: QMessageBox.StandardButton.No)
    )

    ekran._przycisk_zamknij_probe.click()
    qtbot.wait(100)

    assert wolania == []
    assert ekran._przycisk_zamknij_probe.isEnabled()
    assert not ekran._przycisk_zamknij_probe.isHidden()


def test_nadwyzka_zapisuje_okres_z_formularza_a_nie_z_nierozstrzygnietej_proby(
    qtbot, watek_gotowy, monkeypatch
):
    """P_39 zapisuje się za okres z pola okresu, tak jak na stronie i w CLI. Nierozstrzygnięta próba za październik
    zostawia `_okres_stanu`, a zapis po zmianie pola na listopad nie może pójść za październik."""
    from eliczydlo.gui.screens import vat_jpk as vat_modul

    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranVatJpk(cfg, watek, stan)
    qtbot.addWidget(ekran)
    ekran._pokaz_wysylke_nierozstrzygnieta(
        RuntimeError("bramka nie odpowiedziała"), okres="2026-10", rodzaj="JPK_V7M"
    )
    ekran._pole_okres.setText("2026-11")
    ekran._pole_nadwyzki.setText("250,00")

    wyslane: list[dict] = []
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *a, **k: wyslane.append(k))

    ekran._zapisz_nadwyzke_otwarcia()

    assert [k["okres"] for k in wyslane] == ["2026-11"]
    assert wyslane[0]["kwota"] == "250,00"


def test_blad_decyzji_o_zakupie_i_listy_zakupow_idzie_do_okna(qtbot, watek_z_profilem, monkeypatch):
    """Odmowa decyzji o zakupie (np. art. 91 ust. 7a przy środku trwałym) i błąd pobrania listy zakupów
    mają dojść do okna. Przed poprawką `_blad` nie miał gałęzi dla tych poleceń i kończył się `else: return`,
    więc odmowa i błąd bazy znikały bez komunikatu."""
    from eliczydlo.bledy import NieprawidloweDaneError
    from eliczydlo.gui.screens import vat_jpk as vat_modul

    cfg, watek = watek_z_profilem
    ekran = EkranVatJpk(cfg, watek, StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    okna: list[tuple] = []
    monkeypatch.setattr(vat_modul, "pokaz_blad_domenowy", lambda *a, **k: okna.append(a))
    monkeypatch.setattr(ekran._kontekst, "przyjmij", lambda _id: True)
    odmowa = NieprawidloweDaneError("Zakup FV/Z1 ma już decyzję z dnia 2026-08-03 (art. 91 ust. 7a).")
    blad_bazy = RuntimeError("baza zablokowana")

    ekran._blad(vat_modul._POL_ZWIAZEK, odmowa)
    ekran._blad(vat_modul._POL_ZAKUPY, blad_bazy)

    assert [a[1] for a in okna] == [odmowa, blad_bazy]


def test_odrzucenie_okna_potwierdzenia_nie_zleca_wysylki_jpk(qtbot, watek_z_profilem, monkeypatch):
    """Kliknięcie „Wyślij do e-bramki” z odrzuconym oknem potwierdzenia nie zleca wysyłki: zero zleceń
    `vat_jpk_wyslij`, zero wierszy w `proba_wysylki_jpk` i `jpk_v7m_wysylka`, przycisk zostaje aktywny.
    Dialog jest podmieniony na taki, który zwraca Rejected, bo prawdziwy potrzebuje pełnego planu deklaracji.
    Test pilnuje strażnika `if dialog.exec() != Accepted: return` w `_wyslij`; bez niego zlecenie poszłoby do wątku."""
    from types import SimpleNamespace

    from eliczydlo.gui.screens import vat_jpk as vat_modul

    otwarte: list[str] = []

    class _DialogOdrzucony:
        DialogCode = QDialog.DialogCode

        def __init__(self, okres, _dane, _srodowisko, **_k) -> None:
            otwarte.append(okres)

        def exec(self):
            return QDialog.DialogCode.Rejected

        def tryb_autoryzacji(self):
            return "dane_autoryzujace"

    monkeypatch.setattr(vat_modul, "PotwierdzenieWysylkiJPKDialog", _DialogOdrzucony)

    cfg, watek = watek_z_profilem
    ekran = EkranVatJpk(cfg, watek, StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    _pokaz_okres(qtbot, ekran, "2026-10")
    assert ekran._kwartalna is False
    ekran._ostatni_wynik_v7m = SimpleNamespace(okres="2026-10", dane=None, xml_bytes=b"")
    ekran._przycisk_wyslij.setEnabled(True)

    wolania: list[tuple] = []
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *a, **k: wolania.append(a))

    ekran._przycisk_wyslij.click()

    assert otwarte == ["2026-10"]
    assert [a for a in wolania if a[1] == vat_modul._POL_WYSLIJ] == []
    assert ekran._przycisk_wyslij.isEnabled()
    assert watek.conn.execute("SELECT COUNT(*) FROM proba_wysylki_jpk").fetchone()[0] == 0
    assert watek.conn.execute("SELECT COUNT(*) FROM jpk_v7m_wysylka").fetchone()[0] == 0


def test_zdanie_o_wiszacej_probie_nazywa_wyslany_okres_a_nie_wygenerowany(qtbot, watek_z_profilem, monkeypatch):
    """Wysyłka za 2026-10 odpada zerwanym połączeniem, a w tym czasie wygenerowano plik za 2026-11. Zdanie stanu 6
    i zamknięcie próby mają mówić o 2026-10, bo tam wisi próba. Okres bierze się z wysyłanej próby, a nie z ostatnio
    wygenerowanego pliku."""
    from types import SimpleNamespace

    from eliczydlo.gui.screens import vat_jpk as vat_modul

    class _DialogZaakceptowany:
        DialogCode = QDialog.DialogCode

        def __init__(self, *_a, **_k) -> None:
            pass

        def exec(self):
            return QDialog.DialogCode.Accepted

        def tryb_autoryzacji(self):
            return "dane_autoryzujace"

    monkeypatch.setattr(vat_modul, "PotwierdzenieWysylkiJPKDialog", _DialogZaakceptowany)
    cfg, watek = watek_z_profilem
    ekran = EkranVatJpk(cfg, watek, StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    _pokaz_okres(qtbot, ekran, "2026-10")
    ekran._ostatni_wynik_v7m = SimpleNamespace(okres="2026-10", dane=None, xml_bytes=b"")
    ekran._przycisk_wyslij.setEnabled(True)
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *a, **k: None)
    ekran._przycisk_wyslij.click()
    assert ekran._zlecona_wysylka == ("2026-10", "JPK_V7M")

    # W trakcie wysyłki wygenerowano inny miesiąc: zmienia to wygenerowany plik, nie okres próby.
    ekran._ostatni_wynik_v7m = SimpleNamespace(okres="2026-11", dane=None, xml_bytes=b"")
    monkeypatch.setattr(ekran._kontekst, "przyjmij", lambda _id: True)
    ekran._blad(
        vat_modul._POL_WYSLIJ,
        VatJpkError("Wynik wysyłki JPK za 2026-10 jest nieznany.", kod=uslugi_jpk.KOD_WYNIK_NIEZNANY),
    )

    assert ekran._okres_stanu == "2026-10"
    tekst = ekran._etykieta_stan_wysylki.text()
    assert "2026-10" in tekst
    assert "2026-11" not in tekst


def test_decyzja_o_zakupie_uniewaznia_wygenerowany_plik(qtbot, watek_z_profilem, monkeypatch):
    """Po ustawieniu albo cofnięciu decyzji o zakupie plik wygenerowany wcześniej nie idzie do bramki: wysyłka
    wyłączona, plik zdjęty z ekranu, rejestry odświeżone. Plik ze starymi kwotami (bez VAT z zakupu w P_48,
    co zawyżałoby podatek do zapłaty) nie może pójść do bramki."""
    from types import SimpleNamespace

    from eliczydlo.gui.screens import vat_jpk as vat_modul

    cfg, watek = watek_z_profilem
    ekran = EkranVatJpk(cfg, watek, StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    _pokaz_okres(qtbot, ekran, "2026-10")
    ekran._ostatni_wynik_v7m = SimpleNamespace(okres="2026-10", dane=None, xml_bytes=b"")
    ekran._przycisk_wyslij.setEnabled(True)
    monkeypatch.setattr(ekran._kontekst, "przyjmij", lambda _id: True)
    wolania: list[tuple] = []
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *a, **k: wolania.append(a))

    ekran._wynik_gotowy(vat_modul._POL_ZWIAZEK, None)

    assert ekran._ostatni_wynik_v7m is None
    assert not ekran._przycisk_wyslij.isEnabled()
    assert "wygeneruj JPK ponownie" in ekran._przycisk_wyslij.toolTip()
    assert any(a[1] == vat_modul._POL_REJESTRY for a in wolania)


def test_suma_podatnika_kwartalnego_nie_nazywa_p51_kwota_do_zaplaty(qtbot, watek_kwartalny):
    """Kwartalnik ogląda rejestry za grudzień: sprzedaż 1000,00 zł netto i 230,00 zł VAT. Suma za miesiąc to P_38
    230,00 zł. Okno nie może podać P_51 jako „do zapłaty” za miesiąc, bo kwota do zapłaty idzie z deklaracji
    kwartalnej (C098#6)."""
    cfg, watek = watek_kwartalny
    f_sprzedaz = _dodaj_fakture_sprzedazy(
        watek.conn, numer="FV/2026/7", data="2026-12-05", pozycje=(("23", "1000.00", "230.00"),)
    )
    rv.zasilanie_sprzedaz(watek.conn, f_sprzedaz)

    ekran = EkranVatJpk(cfg, watek, StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    _pokaz_okres(qtbot, ekran, "2026-12")
    qtbot.waitUntil(lambda: "Ewidencja miesiąca" in ekran._etykieta_sumy.text(), timeout=5000)

    tekst = ekran._etykieta_sumy.text()
    assert "P_51" not in tekst
    assert "P_38 (należny) za miesiąc: 230,00 zł" in tekst


def test_metoda_nieustalona_nie_pokazuje_p51_do_zaplaty(qtbot, watek_kwartalny):
    """Gdy metoda rozliczenia VAT nie jest ustalona (`None`, na przykład po zmianie okresu), napis sum ma
    tylko P_37 i P_38. P_48, P_51, P_53 i P_62 to kwoty deklaracji, których bez metody nie wolno podać jako
    „do zapłaty”. Ręcznie: sprzedaż 1000,00 zł netto z VAT 230,00 zł daje P_37 = 1000,00 zł i P_38 = 230,00 zł.

    MUTACJA: przywrócenie `if self._kwartalna:` przed gałęzią `None` w `_odswiez_sumy` — ten test czerwienieje (pojawia się P_51).
    """
    cfg, watek = watek_kwartalny
    f_sprzedaz = _dodaj_fakture_sprzedazy(
        watek.conn, numer="FV/2026/7", data="2026-12-05", pozycje=(("23", "1000.00", "230.00"),)
    )
    rv.zasilanie_sprzedaz(watek.conn, f_sprzedaz)

    ekran = EkranVatJpk(cfg, watek, StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    _pokaz_okres(qtbot, ekran, "2026-12")
    qtbot.waitUntil(lambda: "Ewidencja miesiąca" in ekran._etykieta_sumy.text(), timeout=5000)

    ekran._ustaw_metode(None)

    tekst = ekran._etykieta_sumy.text()
    assert "P_51" not in tekst
    assert "P_48" not in tekst
    assert tekst == "P_37 (podstawa): 1000,00 zł — P_38 (należny): 230,00 zł"


def test_kwartalnik_ogladajacy_miesiac_widzi_naliczony_miesiaca_bez_p39(qtbot, watek_kwartalny):
    """Kwartalnik ogląda grudzień bez wpisu nadwyżki z poprzedniego kwartału. Nadwyżka do miesiąca nie należy, więc
    okno nie pokazuje powodu o nieznanym P_39 ani nie prosi o wpis za miesiąc. Ręcznie: sprzedaż 1000,00 zł netto
    z VAT 230,00 zł daje należny 230,00 zł; zakup 1000,00 zł netto z VAT 230,00 zł z pełnym prawem do odliczenia
    daje podatek naliczony miesiąca 230,00 zł. Bez P_48, P_51, P_53 i P_62 (to kwoty kwartału)."""
    cfg, watek = watek_kwartalny
    f_sprzedaz = _dodaj_fakture_sprzedazy(
        watek.conn, numer="FV/2026/7", data="2026-12-05", pozycje=(("23", "1000.00", "230.00"),)
    )
    rv.zasilanie_sprzedaz(watek.conn, f_sprzedaz)
    f_zakup = _dodaj_fakture_zakupu(watek.conn, netto="1000.00", vat="230.00", data="2026-12-10")
    rv.zasilanie_zakup(watek.conn, f_zakup, prawo_do_odliczenia="pelne")

    ekran = EkranVatJpk(cfg, watek, StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    _pokaz_okres(qtbot, ekran, "2026-12")
    qtbot.waitUntil(lambda: "Ewidencja miesiąca" in ekran._etykieta_sumy.text(), timeout=5000)

    tekst = ekran._etykieta_sumy.text()
    assert "nieznane" not in tekst
    assert "P_39" not in tekst
    assert "P_48" not in tekst
    assert "P_51" not in tekst
    assert "P_53" not in tekst
    assert "P_62" not in tekst
    assert "P_37 (podstawa): 1000,00 zł" in tekst
    assert "P_38 (należny) za miesiąc: 230,00 zł" in tekst
    assert "Podatek naliczony miesiąca (bez nadwyżki z poprzedniego kwartału): 230,00 zł" in tekst


def test_zmiana_okresu_czysci_zwrot_i_uzasadnienie(qtbot, watek_kwartalny):
    """Zwrot nadwyżki i uzasadnienie korekty są dla jednego okresu. Zmiana okresu wraca je do pustych, żeby nie
    przeszły do pliku za inny miesiąc (C098#7)."""
    cfg, watek = watek_kwartalny
    ekran = EkranVatJpk(cfg, watek, StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    ekran._pole_okres.setText("2026-12")
    ekran._wybor_zwrotu.setCurrentIndex(ekran._wybor_zwrotu.findData("rozliczeniowy-25"))
    ekran._pole_uzasadnienia.setText("korekta po fakturze")

    ekran._pole_okres.setText("2026-11")

    assert ekran._wybor_zwrotu.currentData() is None
    assert ekran._pole_uzasadnienia.text() == ""


def test_zmiana_okresu_czysci_nadwyzke(qtbot, watek_kwartalny):
    """Nadwyżka z P_39 dotyczy jednego miesiąca. Po zmianie okresu pole jest puste: inaczej zapis za maj
    poszedłby z kwotą wpisaną w marcu, tak jak zwrot i uzasadnienie.

    MUTACJA-DOWOD: usunięcie `self._pole_nadwyzki.clear()` z `_okres_zmieniony` czerwieni ostatnią asercję."""
    cfg, watek = watek_kwartalny
    ekran = EkranVatJpk(cfg, watek, StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    ekran._pole_okres.setText("2026-03")
    ekran._pole_nadwyzki.setText("500")

    ekran._pole_okres.setText("2026-05")

    assert ekran._pole_nadwyzki.text() == ""


def test_zapis_nadwyzki_podaje_poprzednia_i_nowa_kwote_i_czysci_pole(
    qtbot, watek_z_profilem, pomost_zadan, monkeypatch
):
    """Drugi zapis P_39 za ten sam miesiąc nadpisuje pierwszy. Komunikat ma podać okres, kwotę sprzed zmiany
    (1200,00 zł) i nową (120 zł), jak CLI, a pole po zapisie wraca do pustego.

    MUTACJA-DOWOD: przekazanie wyniku usługi bez `_nadwyzka_wyslana` albo zostawienie kwoty w polu po zapisie
    czerwieni asercje o treści i polu."""
    from eliczydlo.gui.screens import vat_jpk as vat_modul

    cfg, watek = watek_z_profilem
    ekran = EkranVatJpk(cfg, watek, StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    ekran._pole_okres.setText("2026-10")

    komunikaty: list[str] = []
    monkeypatch.setattr(
        "eliczydlo.gui.screens.vat_jpk.QMessageBox.information",
        lambda *a, **k: komunikaty.append(a[2]),
    )
    ekran._pole_nadwyzki.setText("1200.00")
    with pomost_zadan.czekaj_na(qtbot, vat_modul._POL_NADWYZKA_OTWARCIA, timeout=10000):
        ekran._zapisz_nadwyzke_otwarcia()

    ekran._pole_nadwyzki.setText("120")
    with pomost_zadan.czekaj_na(qtbot, vat_modul._POL_NADWYZKA_OTWARCIA, timeout=10000):
        ekran._zapisz_nadwyzke_otwarcia()

    assert len(komunikaty) == 2
    assert "Nadwyżka za 2026-10 była 1200" in komunikaty[1]
    assert "została zmieniona na 120 zł" in komunikaty[1]
    assert ekran._pole_nadwyzki.text() == ""


def test_przyciski_jpk_wylaczone_bez_metody_rozliczenia(qtbot, watek_kwartalny):
    """Po odczycie stanu albo podglądzie UPO odświeżenie przycisków nie włącza „Generuj JPK” ani „Podgląd JPK”, dopóki
    profil nie rozstrzygnął metody. Klik bez metody pokazałby fałszywy powód odmowy.

    MUTACJA-DOWOD: powrót do `setEnabled(True)` dla obu przycisków w `_ustaw_przyciski_generowania` czerwieni asercje."""
    cfg, watek = watek_kwartalny
    ekran = EkranVatJpk(cfg, watek, StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    ekran._ustaw_metode(None)

    ekran._ustaw_przyciski_generowania()

    assert not ekran._przycisk_generuj_v7m.isEnabled()
    assert not ekran._przycisk_podglad_jpk.isEnabled()
    assert ekran._przycisk_uzgodnij.isEnabled()


def test_blad_odczytu_stanu_nie_kasuje_bledu_wysylki(qtbot, watek_kwartalny, monkeypatch):
    """Wysyłka padła, a zaraz potem odczyt stanu prób też. Pierwotny błąd wysyłki musi być pokazany, bo
    bez niego użytkownik nie wie, co się z wysyłką stało. Kolejność: najpierw wysyłka, potem odczyt.

    MUTACJA-DOWOD: usunięcie pokazania `blad_wysylki` z `_blad_stanu_prob` zostawia jeden komunikat i asercja czerwieni."""
    cfg, watek = watek_kwartalny
    ekran = EkranVatJpk(cfg, watek, StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    from eliczydlo.gui.screens import vat_jpk as vat_modul

    bledy: list[str] = []
    monkeypatch.setattr(vat_modul, "pokaz_blad_domenowy", lambda _rodzic, wyjatek: bledy.append(str(wyjatek)))
    monkeypatch.setattr(ekran._kontekst, "przyjmij", lambda _id: True)
    ekran._blad_wysylki_oczekujacy = ValueError("Wysyłka nie doszła do bramki.")

    ekran._blad_stanu_prob(vat_modul._POL_STAN_PROB, ValueError("Odczyt stanu prób nie powiódł się."))

    assert bledy == ["Wysyłka nie doszła do bramki.", "Odczyt stanu prób nie powiódł się."]
    assert ekran._blad_wysylki_oczekujacy is None
    assert not ekran._przycisk_wyslij.isEnabled()


def test_komunikat_po_generacji_pokazuje_p54_z_terminem(qtbot, watek_z_profilem, pomost_zadan, monkeypatch):
    """Zakup 1000,00 zł netto z VAT 230,00 zł, bez sprzedaży: P_53 wynosi 230,00 zł. Zwrot na rachunek w 25 dni
    idzie cały do P_54 (230,00 zł) i jest wskazany w polu P_56. Komunikat po generacji mówi to samo co
    potwierdzenie wysyłki (C098#7)."""
    cfg, watek = watek_z_profilem
    f_zakup = _dodaj_fakture_zakupu(watek.conn, netto="1000.00", vat="230.00", data="2026-10-10")
    rv.zasilanie_zakup(watek.conn, f_zakup, prawo_do_odliczenia="pelne")
    _zapisz_nadwyzke_otwarcia_testu(watek.conn, "2026-10", Decimal("0"))

    ekran = EkranVatJpk(cfg, watek, StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    qtbot.waitUntil(
        lambda: "Sprawdzanie statusu VAT" not in ekran._etykieta_status_vat.text(),
        timeout=5000,
    )
    _pokaz_okres(qtbot, ekran, "2026-10")
    ekran._wybor_zwrotu.setCurrentIndex(ekran._wybor_zwrotu.findData("rozliczeniowy-25"))

    komunikaty: list[str] = []
    monkeypatch.setattr(
        "eliczydlo.gui.screens.vat_jpk.QMessageBox.information",
        lambda *a, **k: komunikaty.append(a[2]),
    )
    with pomost_zadan.czekaj_na(qtbot, "vat_jpk_generuj_v7m"):
        ekran._przycisk_generuj_v7m.click()

    assert any("Zwrot nadwyżki (P_54): 230,00 zł, wskazany w polu P_56" in tekst for tekst in komunikaty)


def test_dwie_probe_za_okres_pytaja_o_rodzaj_i_przekazuja_go_do_zamkniecia(qtbot, watek_gotowy, monkeypatch):
    """Za okres wiszą próby V7M i V7K naraz. Program nie zgaduje, którą zamknąć: okno pyta o rodzaj przed
    potwierdzeniem i przekazuje wybór do adaptera. Ta sama funkcja co `jpk zamknij-probe --rodzaj`.
   """
    from eliczydlo.gui.screens import vat_jpk as vat_modul

    cfg, watek = watek_gotowy
    _wstaw_wiszaca_probe(watek, "2026-08")
    watek.conn.execute(
        "INSERT INTO jpk_v7k_deklaracja (okres, z_deklaracja, sciezka_xml) VALUES ('2026-08', 1, 'JPK_V7K.xml')"
    )
    watek.conn.execute(
        "INSERT INTO proba_wysylki_jpk_v7k (okres, srodowisko, tryb_autoryzacji) "
        "VALUES ('2026-08', 'test', 'dane_autoryzujace')"
    )
    watek.conn.commit()
    ekran = EkranVatJpk(cfg, watek, StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    ekran._pole_okres.setText("2026-08")
    ekran._okres_zapytania_stanu = "2026-08"
    ekran._pokaz_stan_prob(("JPK_V7M", "JPK_V7K"))

    wolania: list[dict] = []

    def _spy_adapter(cfg_, conn, *, kontekst, okres, srodowisko, numer_referencyjny, rodzaj=None):
        wolania.append({"okres": okres, "numer_referencyjny": numer_referencyjny, "rodzaj": rodzaj})
        return 5

    monkeypatch.setattr(polecenia, "zamknij_probe_jpk", _spy_adapter)
    monkeypatch.setattr(vat_modul.QInputDialog, "getItem", staticmethod(lambda *_a, **_k: ("JPK_V7K", True)))
    monkeypatch.setattr(vat_modul.QInputDialog, "getText", staticmethod(lambda *_a, **_k: ("", True)))
    monkeypatch.setattr(vat_modul.QMessageBox, "question", staticmethod(lambda *_a, **_k: QMessageBox.StandardButton.Yes))
    monkeypatch.setattr(vat_modul.QMessageBox, "information", staticmethod(lambda *_a, **_k: None))

    ekran._przycisk_zamknij_probe.click()
    qtbot.waitUntil(lambda: ekran._przycisk_zamknij_probe.isEnabled() and bool(wolania), timeout=10000)

    assert wolania == [{"okres": "2026-08", "numer_referencyjny": "", "rodzaj": "JPK_V7K"}]


def test_anuluj_podglad_nie_zapisuje_i_nie_rusza_przycisku_wyslij(
    qtbot, watek_z_profilem, pomost_zadan, monkeypatch
):
    """„Anuluj” w oknie podglądu nic nie zapisuje (ani pliku, ani wiersza) i zostawia „Wyślij” tak, jak był przed
    podglądem. Podgląd nie wyłącza „Wyślij”, a po anulowaniu nic go nie zmienia."""
    cfg, watek = watek_z_profilem
    _zapisz_nadwyzke_otwarcia_testu(watek.conn, "2026-10", Decimal("0"))
    f_zakup = _dodaj_fakture_zakupu(watek.conn, netto="1000.00", vat="230.00", data="2026-10-10")
    rv.zasilanie_zakup(watek.conn, f_zakup, prawo_do_odliczenia="pelne")

    ekran = EkranVatJpk(cfg, watek, StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    qtbot.waitUntil(
        lambda: "Sprawdzanie statusu VAT" not in ekran._etykieta_status_vat.text(),
        timeout=5000,
    )
    _pokaz_okres(qtbot, ekran, "2026-10")
    ekran._przycisk_wyslij.setEnabled(True)
    monkeypatch.setattr(OknoPodgladuJpk, "exec", lambda self: QDialog.DialogCode.Rejected)

    with pomost_zadan.czekaj_na(qtbot, "vat_jpk_podglad_zapisu"):
        ekran._przycisk_generuj_v7m.click()

    qtbot.waitUntil(lambda: ekran._przycisk_generuj_v7m.isEnabled(), timeout=5000)
    assert ekran._przycisk_wyslij.isEnabled()
    assert watek.conn.execute("SELECT COUNT(*) FROM jpk_v7m_deklaracja").fetchone()[0] == 0
    assert list(cfg.sciezka("biezace").rglob("*.xml")) == []


def test_okno_podgladu_pokazuje_cel_zwrot_i_kwoty_z_zl_raz(qtbot):
    """Okno podglądu pokazuje cel złożenia (korekta), termin zwrotu z listy usługi i kwoty z jedną jednostką „zł”.
    Te same wartości co strona i CLI."""
    from PySide6.QtWidgets import QLabel

    from eliczydlo.core.kwoty import formatuj_kwote
    from eliczydlo.uslugi.korekty_vat import OPCJE_ZWROTU

    podglad = PodgladV7(
        okres="2026-10",
        rodzaj="JPK_V7M",
        data_wytworzenia="2026-11-05T10:00:00+01:00",
        sha256="ab" * 32,
        cel_zlozenia=2,
        p_38=Decimal("230"),
        p_48=Decimal("0"),
        p_51=Decimal("230"),
        p_53=Decimal("0"),
        zwrot_termin="vat-25",
        uzasadnienie="Zawyżony podatek naliczony",
        uwagi=(),
    )
    okno = OknoPodgladuJpk(None, podglad)
    qtbot.addWidget(okno)

    teksty = [etykieta.text() for etykieta in okno.findChildren(QLabel)]
    assert any("korekta" in tekst for tekst in teksty)
    assert dict(OPCJE_ZWROTU)["vat-25"] in teksty
    assert f"{formatuj_kwote(Decimal('230'))} zł" in teksty
    assert not any("zł zł" in tekst for tekst in teksty)


def test_odrzucenie_przy_dopytaniu_odswieza_stan_z_bazy(qtbot, watek_gotowy, monkeypatch):
    """Dopytanie zwraca odrzucenie: bramka zamyka próbę w bazie. Okno dalej pokazywało „nie ma rozstrzygnięcia”
    i blokowało wysyłkę. Po błędzie okno czyta stan z bazy, tak jak po błędzie wysyłki, a wyjątek idzie na ekran."""
    from eliczydlo.bledy import VatJpkError
    from eliczydlo.gui.screens import vat_jpk as vat_modul

    cfg, watek = watek_gotowy
    ekran = EkranVatJpk(cfg, watek, StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    ekran._pokaz_wysylke_nierozstrzygnieta(
        RuntimeError("bramka nie odpowiedziała"), okres="2026-08", rodzaj="JPK_V7M"
    )
    zapytania: list[str | None] = []
    monkeypatch.setattr(ekran, "_zapytaj_o_stan_prob", lambda okres=None: zapytania.append(okres))
    monkeypatch.setattr(ekran._kontekst, "przyjmij", lambda _id: True)
    odrzucenie = VatJpkError("Bramka odrzuciła deklarację.", kod="jpk.bramka.odrzucenie")

    ekran._blad_dopytania_status(vat_modul._POL_DOPYTAJ_STATUS, odrzucenie)

    assert zapytania == ["2026-08"]
    assert ekran._blad_wysylki_oczekujacy is odrzucenie
    assert ekran._przycisk_dopytaj_status.isEnabled()

    # Próba jest już zamknięta w bazie: odczyt stanu nie pokazuje nic, zdejmuje zdanie i pokazuje odrzucenie.
    pokazane: list[tuple] = []
    monkeypatch.setattr(vat_modul, "pokaz_blad_domenowy", lambda *a, **k: pokazane.append(a))
    ekran._pole_okres.setText("2026-08")
    ekran._okres_zapytania_stanu = "2026-08"
    ekran._pokaz_stan_prob(())

    assert pokazane == [(ekran, odrzucenie)]
    assert ekran._etykieta_stan_wysylki.isHidden()
    assert ekran._przycisk_wyslij.isEnabled()


@pytest.mark.parametrize(
    ("nr_ksef", "znacznik", "oczekiwany"),
    [(None, "BFK", "BFK"), (None, "DI", "DI"), (None, None, "brak znacznika"), ("KSEF-TEST-1", None, "KSEF-TEST-1")],
)
def test_rejestry_pokazuja_znacznik_dokumentu_spoza_ksef_zamiast_off(qtbot, nr_ksef, znacznik, oczekiwany):
    """Dokument spoza KSeF pokazuje w kolumnie KSeF swój znacznik BFK albo DI, a nie „(OFF)”. Bez numeru KSeF i bez
    znacznika widać „brak znacznika”, z numerem KSeF sam numer. Dane fikcyjne, kwoty bez znaczenia dla tej kolumny.

    Przed poprawką kolumna zwraca „(OFF)” dla każdego wiersza bez numeru KSeF, więc przypadki BFK, DI i „brak znacznika”
    padają na asercji `== oczekiwany` z tekstem „(OFF)”. Przypadek z numerem KSeF przechodzi na starym kodzie.
    """
    from eliczydlo.gui.screens.vat_jpk import _ModelRejestruSprzedaz, _ModelRejestruZakup
    from eliczydlo.jpk import dane as jpk_dane

    sprzedaz = jpk_dane.WierszSprzedazy(
        lp=1, nr_kontrahenta="BRAK", nazwa_kontrahenta="Nabywca testowy", dowod_sprzedazy="FV/1",
        data_wystawienia="2026-12-10", data_sprzedazy=None, nr_ksef=nr_ksef, typ_dokumentu=None,
        gtu=(), tp=False, kwoty={"k_19": Decimal("100.00")}, znacznik=znacznik,
    )
    zakup = jpk_dane.WierszZakupu(
        lp=1, nr_dostawcy="1234567890", nazwa_dostawcy="Dostawca testowy", dowod_zakupu="FZ/1",
        data_zakupu="2026-12-10", data_wplywu=None, nr_ksef=nr_ksef, dokument_zakupu=None,
        imp=False, srodek_trwaly=False, kwoty={"k_40": Decimal("0.00")}, znacznik=znacznik,
    )
    model_sprzedazy = _ModelRejestruSprzedaz((sprzedaz,))
    model_zakupu = _ModelRejestruZakup((zakup,))
    kolumna_ksef = 5

    assert model_sprzedazy.data(model_sprzedazy.index(0, kolumna_ksef)) == oczekiwany
    assert model_zakupu.data(model_zakupu.index(0, kolumna_ksef)) == oczekiwany


def _ekran_vat(qtbot, watek_gotowy):
    """Ekran VAT i JPK na świeżej bazie; czeka na koniec sprawdzenia statusu VAT w konstruktorze."""
    cfg, watek = watek_gotowy
    ekran = EkranVatJpk(cfg, watek, StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    qtbot.waitUntil(lambda: "Sprawdzanie statusu VAT" not in ekran._etykieta_status_vat.text(), timeout=5000)
    return ekran


def test_okno_potwierdza_kurs_przez_watek_z_cfg(qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch):
    ekran = _ekran_vat(qtbot, watek_gotowy)

    monkeypatch.setattr(vat_modul.QInputDialog, "getInt", lambda *a, **k: (2027, True))
    monkeypatch.setattr(vat_modul.QMessageBox, "information", lambda *a, **k: None)
    monkeypatch.setattr(
        nbp,
        "kurs_dnia",
        lambda waluta, dzien, client=None: WynikKursu(
            waluta="EUR",
            na_dzien=dzien,
            kurs=Decimal("4.3770"),
            tabela="193/A/NBP/2026",
            data_publikacji=dzien,
        ),
    )

    with pomost_zadan.czekaj_na(qtbot, vat_modul._POL_KURS, timeout=5000):
        ekran._potwierdz_kurs()

    wiersz = _z_dysku(
        tmp_path / "test.db",
        lambda c: c.execute("SELECT rok, kurs, tabela FROM maly_podatnik_kurs WHERE rok = 2027").fetchone(),
    )
    assert tuple(wiersz) == (2027, "4.3770", "193/A/NBP/2026")


def test_okno_potwierdza_i_cofa_zerowa_sprzedaz_przez_watek(
    qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch
):
    """Okno zapisuje zerową sprzedaż za rok przez wątek tą samą funkcją co CLI i cofa ją tak samo."""
    ekran = _ekran_vat(qtbot, watek_gotowy)
    monkeypatch.setattr(vat_modul.QInputDialog, "getInt", lambda *a, **k: (2026, True))
    # Po zapisie okno pokazuje komunikat z rokiem; prawdziwe okno modalne zatrzymałoby test.
    monkeypatch.setattr(vat_modul.QMessageBox, "information", lambda *a, **k: None)

    with pomost_zadan.czekaj_na(qtbot, vat_modul._POL_ZEROWA, timeout=5000):
        ekran._potwierdz_zerowa_sprzedaz()
    lata = _z_dysku(tmp_path / "test.db", lambda c: c.execute("SELECT rok FROM zerowa_sprzedaz_vat").fetchall())
    assert [tuple(wiersz) for wiersz in lata] == [(2026,)]

    with pomost_zadan.czekaj_na(qtbot, vat_modul._POL_ZEROWA_COFNIJ, timeout=5000):
        ekran._cofnij_zerowa_sprzedaz()
    assert _z_dysku(tmp_path / "test.db", lambda c: c.execute("SELECT COUNT(*) FROM zerowa_sprzedaz_vat").fetchone()[0]) == 0


def test_okno_mowi_za_ktory_rok_zapisano_i_cofnieto_zerowa_sprzedaz(
    qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch
):
    """Po zapisaniu i cofnięciu zerowej sprzedaży okno mówi, za który rok, jak CLI. Ekran nie ma tabeli
    ani kafelka, który by to pokazał, więc bez komunikatu nie widać, czy i za jaki rok zapisano potwierdzenie.

    MUTACJA-DOWÓD: usunięcie gałęzi `_POL_ZEROWA` w `_wynik_gotowy` zostawia `pokazane` puste i asercja czerwieni się."""
    ekran = _ekran_vat(qtbot, watek_gotowy)
    pokazane: list[str] = []
    monkeypatch.setattr(vat_modul.QInputDialog, "getInt", lambda *a, **k: (2026, True))
    monkeypatch.setattr(vat_modul.QMessageBox, "information", lambda *a, **k: pokazane.append(a[2]))

    with pomost_zadan.czekaj_na(qtbot, vat_modul._POL_ZEROWA, timeout=5000):
        ekran._potwierdz_zerowa_sprzedaz()
    qtbot.waitUntil(lambda: len(pokazane) == 1, timeout=5000)
    assert pokazane[-1] == "Zerowa sprzedaż VAT za 2026 r. zapisana. Rozliczenie kwartalne liczy ją jako zero."

    with pomost_zadan.czekaj_na(qtbot, vat_modul._POL_ZEROWA_COFNIJ, timeout=5000):
        ekran._cofnij_zerowa_sprzedaz()
    qtbot.waitUntil(lambda: len(pokazane) == 2, timeout=5000)
    assert pokazane[-1] == "Potwierdzenie zerowej sprzedaży za 2026 r. cofnięte."


def test_okno_pokazuje_zapisany_kurs_i_brak_kursu(qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch):
    # Odczyt kursu idzie przez wątek tą samą funkcją co CLI `maly-podatnik kurs pokaz`; brak wpisu to zdanie.
    ekran = _ekran_vat(qtbot, watek_gotowy)
    pokazane: list[str] = []
    monkeypatch.setattr(vat_modul.QMessageBox, "information", lambda *a, **k: pokazane.append(a[2]))
    monkeypatch.setattr(vat_modul.QInputDialog, "getInt", lambda *a, **k: (2027, True))
    monkeypatch.setattr(
        nbp,
        "kurs_dnia",
        lambda waluta, dzien, client=None: WynikKursu(
            waluta="EUR",
            na_dzien=dzien,
            kurs=Decimal("4.3770"),
            tabela="193/A/NBP/2026",
            data_publikacji=dzien,
        ),
    )
    with pomost_zadan.czekaj_na(qtbot, vat_modul._POL_KURS, timeout=5000):
        ekran._potwierdz_kurs()

    with pomost_zadan.czekaj_na(qtbot, vat_modul._POL_KURS_ODCZYT, timeout=5000):
        ekran._pokaz_kurs()
    assert "Kurs euro na 2027 r.: 4.3770 zł (tabela 193/A/NBP/2026" in pokazane[-1]

    monkeypatch.setattr(vat_modul.QInputDialog, "getInt", lambda *a, **k: (2028, True))
    with pomost_zadan.czekaj_na(qtbot, vat_modul._POL_KURS_ODCZYT, timeout=5000):
        ekran._pokaz_kurs()
    assert pokazane[-1] == "Nie ma potwierdzonego kursu euro za 2028 r."


def test_zmiana_podmiotu_w_trakcie_kursu_wlacza_przyciski_kursu_i_zerowej(qtbot, watek_gotowy):
    """Przyciski kursu i zerowej sprzedaży są wyłączone na czas zlecenia. Po zmianie podmiotu zaległa
    odpowiedź jest odrzucana przez `przyjmij`, więc bez włączenia przyciski zostałyby martwe bez komunikatu.
    Przed poprawką `_podmiot_zmieniony` ich nie włączał i ten test pada."""
    cfg, watek = watek_gotowy
    ekran = EkranVatJpk(cfg, watek, StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    qtbot.waitUntil(lambda: "Sprawdzanie statusu VAT" not in ekran._etykieta_status_vat.text(), timeout=5000)

    ekran._ustaw_zajetosc_kursu(True)
    assert not any(przycisk.isEnabled() for przycisk in ekran._przyciski_kursu_i_zerowej)

    ekran._podmiot_zmieniony("222")

    assert all(przycisk.isEnabled() for przycisk in ekran._przyciski_kursu_i_zerowej)
