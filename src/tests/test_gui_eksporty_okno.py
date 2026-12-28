"""Okno: przyciski wydruku i eksportów (KPiR, Środki trwałe, VAT i JPK, Bank).

Każdy przycisk idzie przez `WatekBazy` i tę samą funkcję co CLI. Dowód to plik na dysku
po kliknięciu, a odmowa to komunikat bez pliku. Komunikaty są modalne, więc je przechwytujemy.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6", reason="test okna wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtWidgets import QMessageBox  # noqa: E402

from eliczydlo.core import db  # noqa: E402
from eliczydlo.core.config import Konfiguracja  # noqa: E402
from eliczydlo.core.kwoty import parsuj_kwote, parsuj_procent  # noqa: E402
from eliczydlo.gui.kontekst_powloki import KontekstPowloki  # noqa: E402
from eliczydlo.gui.okno_glowne import OknoGlowne  # noqa: E402
from eliczydlo.gui.stan_aplikacji import StanAplikacji  # noqa: E402
from eliczydlo.gui.watek_bazy import WatekBazy  # noqa: E402
from eliczydlo.klienci import polecenia as polecenia_klienta  # noqa: E402
from eliczydlo.klienci import sesja as sesja_bazy  # noqa: E402
from eliczydlo.kpir import zamkniecie as kpir_zamkniecie  # noqa: E402
from eliczydlo.rejestr_vat import model as rv_model  # noqa: E402
from tests.conftest import NIP_TESTOWY, oznacz_podmiot  # noqa: E402
from tests.test_bank_dopasowanie import _dodaj_pozycje, _rachunek_wlasny  # noqa: E402
from tests.test_rejestr_vat_model import plik_xml_zakupu  # noqa: E402
from tests.web import dane_testowe  # noqa: E402

ROK = 2026


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"eksport": "eksport", "biezace": "biezace", "baza_danych": "test.db"},
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety-nieistniejace")},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {},
            "backup": {"zrzuty_katalog_lokalny": "dane/backup", "cele": []},
        },
    )


@pytest.fixture
def komunikaty(monkeypatch):
    """Komunikaty informacyjne i ostrzeżenia zamiast modalnych okien; test sprawdza tytuł i treść."""
    zebrane: list[tuple[str, str]] = []

    def pokaz(_rodzic, tytul, tresc, *_a, **_k):
        zebrane.append((tytul, tresc))
        return QMessageBox.StandardButton.Ok

    monkeypatch.setattr(QMessageBox, "information", staticmethod(pokaz))
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(pokaz))
    return zebrane


@pytest.fixture
def uruchom(qtbot, tmp_path, komunikaty):
    """Startuje `WatekBazy` na świeżej bazie (opcjonalnie z zasiewem) i buduje okno. Wątki sprząta po teście."""
    watki: list[WatekBazy] = []

    def _uruchom(zasiew=None):
        cfg = _cfg(tmp_path)
        sciezka_bazy = tmp_path / "test.db"
        conn = db.polacz(sciezka_bazy)
        db.migruj(conn)
        oznacz_podmiot(conn)
        if zasiew is not None:
            zasiew(cfg, conn)
        conn.close()
        watek = WatekBazy(cfg, sciezka_bazy)
        watek.ustaw_powloke(KontekstPowloki(cfg.firma_nip))
        watki.append(watek)
        with qtbot.waitSignal(watek.gotowy, timeout=60000):
            watek.start()
        glowne = OknoGlowne(cfg, watek, StanAplikacji(srodowisko_domyslne="test"))
        qtbot.addWidget(glowne)
        # Miesiąc przypięty w teście: bez tego rok okna idzie za zegarem i dane z 2026 znikają od 1 lutego 2027.
        glowne._zmien_okres(f"{ROK}-09")
        return SimpleNamespace(cfg=cfg, watek=watek, glowne=glowne)

    yield _uruchom
    for watek in watki:
        watek.zatrzymaj()
        watek.wait(30000)


def _czekaj_na_komunikat(qtbot, komunikaty, tytul: str) -> None:
    qtbot.waitUntil(lambda: any(t == tytul for t, _ in komunikaty), timeout=15000)


# --- KPiR: wydruk i zamknięcia ---


def test_wydruk_ksiegi_zapisuje_pdf_po_kliknieciu(qtbot, uruchom, komunikaty):
    okno = uruchom(zasiew=dane_testowe.zasiej_kpir)

    okno.glowne._ekran_ksiega.przycisk_wydruk.click()

    _czekaj_na_komunikat(qtbot, komunikaty, "Wydruk zapisany")
    pdf = okno.cfg.sciezka("biezace") / str(ROK) / "kpir" / f"kpir-{ROK}.pdf"
    assert pdf.read_bytes().startswith(b"%PDF")


def test_wydruk_ksiegi_bez_wpisow_odmawia_bez_pliku(qtbot, uruchom, komunikaty):
    okno = uruchom()

    okno.glowne._ekran_ksiega.przycisk_wydruk.click()

    _czekaj_na_komunikat(qtbot, komunikaty, "Nic do wydruku")
    assert not list(okno.cfg.sciezka("biezace").rglob("*.pdf"))


def test_eksport_ksiegi_bez_wpisow_odmawia_z_rokiem_zlecenia(qtbot, uruchom, komunikaty):
    """Pusta księga za rok z nagłówka: komunikat podaje ten rok i nie zapisuje pliku.
    Droga przez prawdziwy przycisk i prawdziwą odpowiedź wątku (`None` z usługi eksportu)."""
    okno = uruchom()

    okno.glowne._ekran_ksiega.przycisk_eksport.click()

    _czekaj_na_komunikat(qtbot, komunikaty, "Eksport księgi")
    tresc = next(t for tytul, t in komunikaty if tytul == "Eksport księgi")
    assert str(okno.glowne._okres[:4]) in tresc
    assert not list(okno.cfg.sciezka("eksport").rglob("*.csv"))


def test_eksport_zamkniec_bez_zamkniec_odmawia_bez_pliku(qtbot, uruchom, komunikaty):
    okno = uruchom()

    okno.glowne._ekran_ksiega.przycisk_eksport_zamkniec.click()

    _czekaj_na_komunikat(qtbot, komunikaty, "Nic do eksportu")
    assert "Brak zamknięć" in komunikaty[-1][1]
    assert not (okno.cfg.sciezka("eksport") / "zamkniecia.csv").exists()


# --- Środki trwałe: ewidencja ---


def _zasiej_srodek(cfg, conn) -> None:
    polecenia_klienta.przyjmij_srodek_trwaly(
        cfg,
        conn,
        kontekst=sesja_bazy.nowy_kontekst(cfg.firma_nip, zrodlo="test", powod="test"),
        nazwa="Laptop",
        kst="491",
        data_przyjecia=date(ROK, 1, 10),
        wartosc_poczatkowa=parsuj_kwote("6000,00"),
        stawka_amortyzacji_roczna=parsuj_procent("20"),
    )


def test_eksport_ewidencji_srodkow_zapisuje_csv_po_kliknieciu(qtbot, uruchom, komunikaty):
    okno = uruchom(zasiew=_zasiej_srodek)

    okno.glowne._ekran_srodki_trwale._przycisk_eksport.click()

    _czekaj_na_komunikat(qtbot, komunikaty, "Eksport zapisany")
    plik = okno.cfg.sciezka("eksport") / "srodki-trwale.csv"
    assert "Laptop" in plik.read_text(encoding="utf-8")


# --- VAT i JPK: rejestr sprzedaży ---


def _zasiej_sprzedaz(cfg, conn) -> None:
    cur = conn.execute(
        """
        INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy,
            sprzedawca_nip, nabywca_nip, nabywca_nazwa, nabywca_adres,
            tryb_vat, netto, vat, brutto, status, nr_ksef
        ) VALUES ('FV/2026/1', 2026, 1, '2026-08-10', '2026-08-10', ?, '1112223344',
                  'Odbiorca Testowy', 'ul. Testowa 1', 'vat', '1000', '230', '1230',
                  'przyjeta', '1234567890-20260810-ABCDEF123456-A1')
        """,
        (NIP_TESTOWY,),
    )
    faktura_id = db.wymagany_lastrowid(cur)
    conn.execute(
        """
        INSERT INTO pozycja_faktury_sprzedazy (
            faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto,
            stawka_vat, kwota_vat, wartosc_brutto
        ) VALUES (?, 1, 'Usługa testowa', '1', 'szt', '1000', '1000', '23', '230', '1230')
        """,
        (faktura_id,),
    )
    rv_model.zasilanie_sprzedaz(conn, faktura_id)
    conn.commit()


def test_eksport_rejestru_sprzedazy_zapisuje_csv_po_kliknieciu(qtbot, uruchom, komunikaty):
    okno = uruchom(zasiew=_zasiej_sprzedaz)

    okno.glowne._ekran_vat_jpk._przycisk_eksport_sprzedaz.click()

    _czekaj_na_komunikat(qtbot, komunikaty, "Rejestr VAT zapisany")
    plik = okno.cfg.sciezka("eksport") / f"rejestr-vat-sprzedaz-{ROK}.csv"
    assert "FV/2026/1" in plik.read_text(encoding="utf-8")


def test_eksport_rejestru_bez_pozycji_odmawia_bez_pliku(qtbot, uruchom, komunikaty):
    okno = uruchom()

    okno.glowne._ekran_vat_jpk._przycisk_eksport_sprzedaz.click()

    _czekaj_na_komunikat(qtbot, komunikaty, "Nic do eksportu")
    assert not list(okno.cfg.sciezka("eksport").glob("rejestr-vat-sprzedaz-*.csv"))


# --- Bank: wyciągi ---


def _zasiej_wyciag(cfg, conn) -> None:
    _rachunek_wlasny(conn, "PL0", "PLN")
    _dodaj_pozycje(conn, kwota=Decimal("500.00"), opis="przelew za fakture eksport", data_waluty=f"{ROK}-09-05")
    conn.commit()


def test_eksport_wyciagow_zapisuje_csv_po_kliknieciu(qtbot, uruchom, komunikaty):
    okno = uruchom(zasiew=_zasiej_wyciag)
    bank = okno.glowne._ekran_bank
    bank._pole_okres.setText(f"{ROK}-09")

    bank._przycisk_eksport_wyciagow.click()

    _czekaj_na_komunikat(qtbot, komunikaty, "Eksport zapisany")
    plik = okno.cfg.sciezka("eksport") / f"wyciagi-{ROK}.csv"
    assert "przelew za fakture eksport" in plik.read_text(encoding="utf-8")


def test_eksport_wyciagow_bez_okresu_odmawia_bez_pliku(uruchom, komunikaty):
    okno = uruchom()
    bank = okno.glowne._ekran_bank
    bank._pole_okres.setText("")

    bank._przycisk_eksport_wyciagow.click()

    assert [tytul for tytul, _ in komunikaty] == ["Brak danych"]
    assert not list(okno.cfg.sciezka("eksport").glob("wyciagi-*.csv"))


def test_eksport_wyciagow_bez_pozycji_odmawia_bez_pliku(qtbot, uruchom, komunikaty):
    okno = uruchom()
    bank = okno.glowne._ekran_bank
    bank._pole_okres.setText(f"{ROK}-09")

    bank._przycisk_eksport_wyciagow.click()

    _czekaj_na_komunikat(qtbot, komunikaty, "Nic do eksportu")
    assert not list(okno.cfg.sciezka("eksport").glob("wyciagi-*.csv"))


# --- VAT i JPK: rejestr zakupu i zamknięcia miesięcy (przyciski, nie tylko odmowa) ---


def _zasiej_zakup(cfg, conn) -> None:
    # Zakup z KSeF dostaje realny plik XML: bez niego zasilanie odmawia odliczenia.
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, status_walidacji_xsd
        ) VALUES ('NR-KSEF-ZAKUP-1', 'FV/ZAKUP/1', '1112223344', 'Dostawca Testowy', ?,
                  '2026-08-05', '2026-08-05', '2026-08-05', '2026-08-05',
                  '1000.00', '230.00', '1230.00', 'PLN', 'zakup.xml', 'ok')
        """,
        (NIP_TESTOWY,),
    )
    faktura_id = db.wymagany_lastrowid(cur)
    conn.execute(
        "UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?",
        (plik_xml_zakupu(conn, f"zakup-{faktura_id}"), faktura_id),
    )
    rv_model.zasilanie_zakup(conn, faktura_id)
    conn.commit()


def test_przycisk_eksportu_zakupu_zapisuje_rejestr_zakupu(qtbot, uruchom, komunikaty):
    okno = uruchom(zasiew=_zasiej_zakup)

    okno.glowne._ekran_vat_jpk._przycisk_eksport_zakup.click()

    _czekaj_na_komunikat(qtbot, komunikaty, "Rejestr VAT zapisany")
    eksport = okno.cfg.sciezka("eksport")
    assert "FV/ZAKUP/1" in (eksport / f"rejestr-vat-zakup-{ROK}.csv").read_text(encoding="utf-8")
    assert not (eksport / f"rejestr-vat-sprzedaz-{ROK}.csv").exists()


def test_eksport_zakupu_bierze_rok_z_selektora(qtbot, uruchom, komunikaty):
    okno = uruchom(zasiew=_zasiej_zakup)
    ekran = okno.glowne._ekran_vat_jpk
    eksport = okno.cfg.sciezka("eksport")

    ekran._selektor_rok_rejestrow.setValue(ROK - 1)
    ekran._przycisk_eksport_zakup.click()

    _czekaj_na_komunikat(qtbot, komunikaty, "Nic do eksportu")
    assert not (eksport / f"rejestr-vat-zakup-{ROK - 1}.csv").exists()

    ekran._selektor_rok_rejestrow.setValue(ROK)
    ekran._przycisk_eksport_zakup.click()

    _czekaj_na_komunikat(qtbot, komunikaty, "Rejestr VAT zapisany")
    assert "FV/ZAKUP/1" in (eksport / f"rejestr-vat-zakup-{ROK}.csv").read_text(encoding="utf-8")


def _zasiej_zamkniety_miesiac(cfg, conn) -> None:
    kpir_zamkniecie.zamknij_miesiac(conn, f"{ROK}-08")
    conn.commit()


def test_eksport_zamknietego_miesiaca_zapisuje_zamkniecia_csv(qtbot, uruchom, komunikaty):
    okno = uruchom(zasiew=_zasiej_zamkniety_miesiac)

    okno.glowne._ekran_ksiega.przycisk_eksport_zamkniec.click()

    _czekaj_na_komunikat(qtbot, komunikaty, "Eksport zamknięć zapisany")
    tekst = (okno.cfg.sciezka("eksport") / "zamkniecia.csv").read_text(encoding="utf-8")
    assert tekst.splitlines()[0] == "okres,zamknieto_ts,suma_kontrolna_kpir,zaliczka_pit,skladka_zdrowotna"
    assert tekst.splitlines()[1].startswith(f"{ROK}-08,")
