"""Ekran „Księgowość > Polityka rachunkowości" (tylko księgi handlowe).

Okno zapisuje przez tę samą funkcję co strona i CLI (`polecenia.ustal_polityke_rachunkowosci`)
i czyta przez `pobierz_polityke_rachunkowosci`. Dowody: zapis wiersza z domknięciem poprzedniej
polityki, odmowa usługi jako komunikat bez zapisu, formularz, który nie wysyła pustego pola, i
brak wartości domyślnej w polach wyboru.

Wartości z przepisu: zmiana obowiązuje od pierwszego dnia roku obrotowego (UoR art. 8 ust. 2),
a amortyzacja bilansowa spółki kapitałowej nie może być równa podatkowej (UoR art. 32 ust. 7
i 8 pkt 2).
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date

from PySide6.QtWidgets import QDialog

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kwoty import parsuj_kwote
from eliczydlo.gui import polecenia
from eliczydlo.gui.screens import ksiegi_polityka
from eliczydlo.gui.screens.ksiegi_polityka import EkranPolityka, _PolitykaDialog
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from tests.stare_fikstury import NIP_TESTOWY_SPOLKA, kontekst_testowy, oznacz_podmiot

ROK = 2026

WARTOSCI_2027 = {
    "obowiazuje_od_tekst": "2027-01-01",
    "uchwala_data_tekst": "2026-12-15",
    "uchwala_oznaczenie": "Uchwała nr 2/2026 Zgromadzenia Wspólników",
    "zalacznik_sprawozdania": "5",
    "wariant_rzis": "kalkulacyjny",
    "odroczony_podatek": "pominiety",
    "amortyzacja_bilansowa": "wlasna",
    "prog_istotnosci_tekst": "500,00",
    "leasing": "podatkowy",
    "rachunek_przeplywow": "pominiety",
    "konto_emerytalne": "",
}


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa sp. z o.o.", "nip": NIP_TESTOWY_SPOLKA, "forma_prawna": "sp_zoo"},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
            "dzialalnosc": {"data_rozpoczecia": date(ROK, 1, 1)},
            "sciezki": {"eksport": "eksport", "baza_danych": "test.db"},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {},
        },
    )


def _zasiej_ksiegi(conn) -> None:
    """Okresy 2026 i 2027 (bez polityki na 2027) oraz polityka od 1 stycznia 2026,
    z uchwałą z grudnia 2025. Polityki na 2027 nie zakłada nikt poza testem."""
    kontekst = kontekst_testowy("zasiew okna polityki", nip=NIP_TESTOWY_SPOLKA)
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa=str(ROK), data_od=date(ROK, 1, 1), data_do=date(ROK, 12, 31)
    )
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa=str(ROK + 1), data_od=date(ROK + 1, 1, 1), data_do=date(ROK + 1, 12, 31)
    )
    uslugi_ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst,
        obowiazuje_od=date(ROK, 1, 1),
        uchwala_data=date(ROK - 1, 12, 15),
        uchwala_oznaczenie="Uchwała nr 1/2025 Zgromadzenia Wspólników",
        zalacznik_sprawozdania="5",
        wariant_rzis="porownawczy",
        odroczony_podatek="pominiety",
        amortyzacja_bilansowa="wlasna",
        prog_istotnosci_rmk=parsuj_kwote("500,00"),
        leasing="podatkowy",
        rachunek_przeplywow="pominiety",
    )


@pytest.fixture
def watek_spolki(qtbot, tmp_path, pomost_zadan):
    cfg = _cfg(tmp_path)
    sciezka_bazy = tmp_path / "test.db"
    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    oznacz_podmiot(conn_setup, nip=NIP_TESTOWY_SPOLKA, nazwa="Testowa sp. z o.o.")
    _zasiej_ksiegi(conn_setup)
    conn_setup.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    yield cfg, watek, sciezka_bazy
    watek.zatrzymaj()
    watek.wait()


def _wiersze_polityki(sciezka_bazy) -> list[tuple]:
    conn = db.polacz(sciezka_bazy)
    try:
        return [
            tuple(w)
            for w in conn.execute(
                "SELECT obowiazuje_od, obowiazuje_do, wariant_rzis FROM polityka_rachunkowosci "
                "ORDER BY obowiazuje_od"
            ).fetchall()
        ]
    finally:
        conn.close()


# --- adaptery `polecenia.py` (zapis i odczyt wprost, bez ekranu) ---


def test_adapter_ustal_zapisuje_i_domyka_poprzednia(watek_spolki):
    cfg, _watek, sciezka_bazy = watek_spolki
    conn = db.polacz(sciezka_bazy)
    try:
        polityka_id = polecenia.ustal_polityke_rachunkowosci(
            cfg, conn, kontekst=kontekst_testowy("ustalenie", nip=NIP_TESTOWY_SPOLKA), **WARTOSCI_2027
        )
    finally:
        conn.close()
    assert polityka_id > 0
    assert _wiersze_polityki(sciezka_bazy) == [
        ("2026-01-01", "2026-12-31", "porownawczy"),
        ("2027-01-01", None, "kalkulacyjny"),
    ]


def test_adapter_odczyt_historii_i_komunikatu(watek_spolki):
    cfg, _watek, sciezka_bazy = watek_spolki
    conn = db.polacz(sciezka_bazy)
    try:
        dane = polecenia.pobierz_polityke_rachunkowosci(
            cfg, conn, kontekst=kontekst_testowy(nip=NIP_TESTOWY_SPOLKA), na_dzien=date(ROK, 6, 1)
        )
    finally:
        conn.close()
    assert dane.biezaca_id is not None
    assert len(dane.wiersze) == 1
    wiersz = dane.wiersze[0]
    assert wiersz.prog_rmk == "500,00 zł"
    assert wiersz.uchwala == "Uchwała nr 1/2025 Zgromadzenia Wspólników z 2025-12-15"


def test_adapter_zla_wartosc_wyboru_odmawia_bez_zapisu(watek_spolki):
    cfg, _watek, sciezka_bazy = watek_spolki
    conn = db.polacz(sciezka_bazy)
    try:
        with pytest.raises(NieprawidloweDaneError, match="nie wybiera tej wartości"):
            polecenia.ustal_polityke_rachunkowosci(
                cfg,
                conn,
                kontekst=kontekst_testowy("odmowa", nip=NIP_TESTOWY_SPOLKA),
                **{**WARTOSCI_2027, "amortyzacja_bilansowa": "rowna_podatkowej"},
            )
    finally:
        conn.close()
    assert len(_wiersze_polityki(sciezka_bazy)) == 1


# --- formularz ---


def test_formularz_nie_podstawia_zadnej_wartosci(qtbot):
    dialog = _PolitykaDialog()
    qtbot.addWidget(dialog)
    assert dialog._obowiazuje_od.text() == ""
    assert dialog._uchwala_data.text() == ""
    assert dialog._zalacznik.currentIndex() == -1
    assert dialog._wariant.currentIndex() == -1
    assert dialog._amortyzacja.currentIndex() == -1
    assert dialog._przeplywy.currentIndex() == -1
    assert dialog.wartosci()["zalacznik_sprawozdania"] == ""


def test_pusty_formularz_nie_przechodzi_walidacji(qtbot, monkeypatch):
    dialog = _PolitykaDialog()
    qtbot.addWidget(dialog)
    ostrzezenia: list[str] = []
    monkeypatch.setattr(
        ksiegi_polityka.QMessageBox,
        "warning",
        lambda _rodzic, _tytul, tresc: ostrzezenia.append(tresc),
    )
    dialog._sprobuj_zaakceptowac()
    assert dialog.result() != QDialog.DialogCode.Accepted
    assert ostrzezenia and ostrzezenia[0].startswith("Uzupełnij: ")
    assert "załącznik sprawozdania" in ostrzezenia[0]


# --- ekran ---


def _pokaz_i_czekaj(qtbot, ekran: EkranPolityka) -> None:
    qtbot.waitUntil(lambda: ekran._dane is not None, timeout=5000)


def _monkeypatch_dialog(monkeypatch, wartosci: dict[str, str]) -> None:
    monkeypatch.setattr(_PolitykaDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(_PolitykaDialog, "wartosci", lambda self: dict(wartosci))


def test_ekran_pokazuje_historie_z_adaptera(qtbot, watek_spolki):
    cfg, watek, _sciezka = watek_spolki
    ekran = EkranPolityka(cfg, watek)
    qtbot.addWidget(ekran)
    _pokaz_i_czekaj(qtbot, ekran)
    assert ekran._tabela.rowCount() == 1
    assert ekran._tabela.item(0, 0).text() == "2026-01-01"
    assert ekran._tabela.item(0, 1).text() == "nadal"
    assert ekran._tabela.item(0, 5).text() == "500,00 zł"


def test_ustal_z_ekranu_domyka_poprzednia_i_zapisuje_nowa(qtbot, watek_spolki, monkeypatch):
    cfg, watek, sciezka_bazy = watek_spolki
    ekran = EkranPolityka(cfg, watek)
    qtbot.addWidget(ekran)
    _pokaz_i_czekaj(qtbot, ekran)

    _monkeypatch_dialog(monkeypatch, WARTOSCI_2027)
    ekran._ustal()
    qtbot.waitUntil(lambda: ekran._tabela.rowCount() == 2, timeout=5000)

    assert _wiersze_polityki(sciezka_bazy) == [
        ("2026-01-01", "2026-12-31", "porownawczy"),
        ("2027-01-01", None, "kalkulacyjny"),
    ]


def test_odmowa_uslugi_pokazuje_komunikat_bez_zapisu(qtbot, watek_spolki, monkeypatch):
    cfg, watek, sciezka_bazy = watek_spolki
    ekran = EkranPolityka(cfg, watek)
    qtbot.addWidget(ekran)
    _pokaz_i_czekaj(qtbot, ekran)

    odmowy: list[str] = []
    monkeypatch.setattr(
        ksiegi_polityka,
        "pokaz_blad_domenowy",
        lambda _rodzic, wyjatek: odmowy.append(str(wyjatek)),
    )
    _monkeypatch_dialog(monkeypatch, {**WARTOSCI_2027, "obowiazuje_od_tekst": "2027-03-01"})
    ekran._ustal()
    qtbot.waitUntil(lambda: bool(odmowy), timeout=5000)

    assert "pierwszego dnia roku obrotowego" in odmowy[0]
    assert len(_wiersze_polityki(sciezka_bazy)) == 1


def test_szczegoly_wersji_w_oknie_pokazuja_metode_wyceny_z_formularza(qtbot, watek_spolki, monkeypatch):
    """Metoda wyceny wpisana w formularzu okna trafia do szczegółów wersji, tak jak na stronie
    (wiersz „Metody wyceny” w `web/szablony/ksiegi/polityka.html`). Bez wiersza w
    `_selekcja_zmieniona` okno zapisuje metodę, której potem nie pokazuje.

    MUTACJA: usuń wiersz „Metody wyceny” z `_selekcja_zmieniona` — `KeyError` na
    etykiecie, bo panel nie ma wiersza o tej nazwie."""
    cfg, watek, _sciezka = watek_spolki
    ekran = EkranPolityka(cfg, watek)
    qtbot.addWidget(ekran)
    _pokaz_i_czekaj(qtbot, ekran)

    metoda = "FIFO dla zapasów; koszt wytworzenia dla produkcji własnej"
    _monkeypatch_dialog(monkeypatch, {**WARTOSCI_2027, "metoda_wyceny": metoda})
    ekran._ustal()
    qtbot.waitUntil(lambda: ekran._tabela.rowCount() == 2, timeout=5000)

    numer = next(i for i, w in enumerate(ekran._dane.wiersze) if w.obowiazuje_od == "2027-01-01")
    ekran._tabela.selectRow(numer)
    panel = ekran._panel_szczegolow
    szczegoly = dict(panel.wiersz(i) for i in range(panel.liczba_wierszy()))
    assert szczegoly["Metody wyceny"] == metoda
