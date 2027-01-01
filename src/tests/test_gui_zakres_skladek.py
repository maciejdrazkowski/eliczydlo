"""Ekran Podatki w oknie przy okresie ubezpieczenia bez zbiegu tytułów:
przycisk „Przelicz” kończy się oknem odmowy z tym samym tekstem, który
usługa podaje stronie i CLI, a pola zaliczki zostają puste. Kod 05 10 xx
liczy jak dotąd."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date
from decimal import Decimal

from PySide6.QtWidgets import QMessageBox

from eliczydlo.core import db
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.gui.screens import podatki as podatki_modul
from eliczydlo.gui.screens.podatki import EkranPodatki
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.kpir import model as kpir_model
from eliczydlo.podatki import ubezpieczenie as podatki_ubezpieczenie
from eliczydlo.uslugi import podatki as uslugi_podatki
from tests.stare_fikstury import oznacz_profil_vat, zasiej_zbieg_tytulow
from tests.test_gui_podatki import _cfg


@pytest.fixture
def bez_okien(monkeypatch):
    """`pokaz_blad_domenowy` otwiera modalne okno; w teście zbieramy jego tekst."""
    okna: list[str] = []
    monkeypatch.setattr(QMessageBox, "exec", lambda self: okna.append(self.text()) or 0)
    return okna


@pytest.fixture
def ekran_z_kodem(qtbot, tmp_path, pomost_zadan):
    watki: list[WatekBazy] = []

    def zbuduj(kod: str | None, kod_od_wrzesnia: str | None = None):
        cfg = _cfg(tmp_path)
        sciezka_bazy = tmp_path / "test.db"
        conn = db.polacz(sciezka_bazy)
        db.migruj(conn)
        oznacz_profil_vat(conn)
        kpir_model.zapisz_remanent_poczatkowy(
            conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
        )
        kpir_model.zaksieguj_przychod(
            conn,
            rok=2026,
            miesiac="2026-08",
            data_zdarzenia=date(2026, 8, 20),
            kraj_kontrahenta="PL",
            nip_kontrahenta="1111111111",
            nazwa_kontrahenta="Kontrahent Testowy",
            opis="Faktura testowa",
            kwota_netto=Decimal("10000.00"),
            nip_pracodawcow=[],
        )
        if kod is not None:
            okres_id = zasiej_zbieg_tytulow(conn, od=date(2026, 7, 14), kod_tytulu=kod)
            if kod_od_wrzesnia is not None:
                # Ten sam ubezpieczony od września ma inny tytuł: pierwszy okres kończy się w sierpniu.
                conn.execute(
                    "UPDATE okres_ubezpieczenia SET obowiazuje_do = ? WHERE id = ?",
                    ("2026-08-31", okres_id),
                )
                conn.commit()
                (uid,) = conn.execute(
                    "SELECT ubezpieczony_id FROM okres_ubezpieczenia WHERE id = ?", (okres_id,)
                ).fetchone()
                podatki_ubezpieczenie.zapisz_okres(
                    conn,
                    ubezpieczony_id=uid,
                    kod_tytulu=kod_od_wrzesnia,
                    obowiazuje_od=date(2026, 9, 1),
                    obowiazuje_do=None,
                    podstawa_zdrowotnej="dochod",
                    zakres_skladek=("zdrowotne",),
                    podstawa_deklarowana=None,
                )
        conn.close()
        watek = WatekBazy(cfg, sciezka_bazy)
        pomost_zadan.sledz(watek)
        with qtbot.waitSignal(watek.gotowy, timeout=5000):
            watek.start()
        watki.append(watek)
        ekran = EkranPodatki(cfg, watek, StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"))
        qtbot.addWidget(ekran)
        return cfg, watek, ekran

    yield zbuduj
    for watek in watki:
        watek.zatrzymaj()
        watek.wait()


def _odmowa_uslugi(cfg, watek) -> str:
    with pytest.raises((RuntimeError, ValueError)) as blad:
        uslugi_podatki.dane_zaliczki(cfg, watek.conn, "2026-08")
    return str(blad.value)


@pytest.mark.parametrize(
    ("kod", "fragment"),
    [
        ("05 70 00", "preferencyjne_skladki"),
        ("05 11 00", podatki_ubezpieczenie.ZAKRES_SKLADEK),
        (None, podatki_ubezpieczenie.ZAKRES_SKLADEK),
    ],
)
def test_przelicz_bez_zbiegu_tytulow_pokazuje_odmowe_uslugi(
    qtbot, ekran_z_kodem, bez_okien, kod, fragment
):
    cfg, watek, ekran = ekran_z_kodem(kod)

    ekran._pole_miesiac.setText("2026-08")
    ekran._przycisk_przelicz.click()
    qtbot.waitUntil(lambda: len(bez_okien) == 1, timeout=10000)
    qtbot.waitUntil(ekran._przycisk_przelicz.isEnabled, timeout=5000)

    assert bez_okien == [_odmowa_uslugi(cfg, watek)]
    assert fragment in bez_okien[0]
    assert "zbieg tytułów" not in ekran._etykieta_skladki_spoleczne.text().lower()
    for etykieta in (
        ekran._etykieta_przychod,
        ekran._etykieta_koszty,
        ekran._etykieta_dochod,
        ekran._etykieta_zaliczka_do_zaplaty,
    ):
        assert etykieta.text() == "—"


def test_przelicz_przy_kodzie_0510_liczy_bez_okna_odmowy(qtbot, ekran_z_kodem, bez_okien, pomost_zadan):
    cfg, watek, ekran = ekran_z_kodem("05 10 00")

    ekran._pole_miesiac.setText("2026-08")
    with pomost_zadan.czekaj_na(qtbot, podatki_modul._POL_ZALICZKA, timeout=5000):
        ekran._przycisk_przelicz.click()

    oczekiwane = uslugi_podatki.dane_zaliczki(cfg, watek.conn, "2026-08")
    assert bez_okien == []
    assert ekran._etykieta_przychod.text() == f"{formatuj_kwote(oczekiwane.wynik.przychod_narastajaco)} zł"
    assert ekran._etykieta_skladki_spoleczne.text() == oczekiwane.skladki_spoleczne_wyjasnienie


def test_odmowa_dla_innego_miesiaca_czysci_wynik_poprzedniego(
    qtbot, ekran_z_kodem, bez_okien, pomost_zadan
):
    """Sierpień (05 10) liczy się, wrzesień (05 70) odmawia. Po odmowie pola zaliczki nie mogą pokazywać
    kwot sierpnia pod miesiącem wrześniowym. Przychód sierpnia to 10 000 zł (jedna faktura netto)."""
    cfg, watek, ekran = ekran_z_kodem("05 10 00", kod_od_wrzesnia="05 70 00")

    ekran._pole_miesiac.setText("2026-08")
    with pomost_zadan.czekaj_na(qtbot, podatki_modul._POL_ZALICZKA, timeout=5000):
        ekran._przycisk_przelicz.click()
    assert bez_okien == []
    assert ekran._etykieta_przychod.text() == f"{formatuj_kwote(Decimal('10000.00'))} zł"
    assert ekran._etykieta_zaliczka_do_zaplaty.text() != "—"

    ekran._pole_miesiac.setText("2026-09")
    ekran._przycisk_przelicz.click()
    qtbot.waitUntil(lambda: len(bez_okien) == 1, timeout=10000)
    qtbot.waitUntil(ekran._przycisk_przelicz.isEnabled, timeout=5000)

    assert "preferencyjne_skladki" in bez_okien[0]
    for etykieta in (
        ekran._etykieta_przychod,
        ekran._etykieta_koszty,
        ekran._etykieta_dochod,
        ekran._etykieta_zaliczka_do_zaplaty,
    ):
        assert etykieta.text() == "—"
