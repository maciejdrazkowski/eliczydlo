"""Zapłata na metodzie kasowej w oknie: dialog i obie drogi zapisu (faktura sprzedaży i zakupu).

Dialog zbiera dzień i kwotę; zapis robi usługa `uslugi.vat_kasowy`. Zatwierdzenie bez dnia zostaje
w dialogu, bo program nie zgaduje daty zapłaty (reguła 5).

Testy okien przechodzą całą drogę przycisku: zaznaczenie faktury, dialog (podstawiony, bo jest modalny),
adapter `klienci.polecenia` w wątku bazy, wiersz zapłaty w bazie i odświeżenie listy. Dowodem jest baza
i przechwycone wywołanie adaptera, nie napis na ekranie. Odmowa usługi wraca do okna jako błąd domenowy,
a ekran odblokowuje się i nic nie zapisuje.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date  # noqa: E402
from pathlib import Path  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from PySide6.QtWidgets import QDialog, QMessageBox  # noqa: E402

from eliczydlo.core import db  # noqa: E402
from eliczydlo.core.config import Konfiguracja  # noqa: E402
from eliczydlo.gui import polecenia  # noqa: E402
from eliczydlo.gui.dialogi_vat_kasowy import ZaplataKasowaDialog  # noqa: E402
from eliczydlo.gui.screens import faktury_sprzedaz as ekran_sprzedaz  # noqa: E402
from eliczydlo.gui.screens import faktury_zakup as ekran_zakup  # noqa: E402
from eliczydlo.gui.stan_aplikacji import StanAplikacji  # noqa: E402
from eliczydlo.gui.watek_bazy import WatekBazy  # noqa: E402
from eliczydlo.podatki import profil as podatki_profil  # noqa: E402
from eliczydlo.rejestr_vat import model as rv  # noqa: E402
from tests.conftest import NIP_TESTOWY, oznacz_podmiot  # noqa: E402
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy, _dodaj_fakture_zakupu  # noqa: E402

ROK = 2027
_DZIEN_ZAPLATY = date(2027, 5, 10)


def _dialog(qtbot) -> ZaplataKasowaDialog:
    dialog = ZaplataKasowaDialog("Zapłata na metodzie kasowej", "FV/2027/1", "Wpisz dzień i kwotę.")
    qtbot.addWidget(dialog)
    return dialog


def test_dialog_zaplaty_kasowej_nie_ma_wartosci_domyslnych(qtbot):
    assert _dialog(qtbot).zaplata() == (None, "")


def test_zatwierdzenie_bez_dnia_nie_zamyka_dialogu(qtbot, monkeypatch):
    ostrzezenia: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _okno, _tytul, tekst: ostrzezenia.append(tekst))
    dialog = _dialog(qtbot)
    dialog._kwota.setText("4000,00")

    dialog._zatwierdz()

    assert dialog.result() != QDialog.DialogCode.Accepted
    assert ostrzezenia == ["Podaj dzień zapłaty."]
    assert dialog.zaplata() == (None, "4000,00")


# --- okna: podmiot z fakturami kasowymi i zwykłymi -----------------------------------------------


def _cfg(tmp_path: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"eksport": "eksport"},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {},
        },
    )


def _profil_kasowy(conn) -> None:
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="kwartalna",
        metoda_kasowa=True,
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )


def _faktura_sprzedazy_kasowa(conn) -> int:
    """Faktura 10 000 zł netto + 2 300 zł VAT z 15.03.2027 z wierszem kasowym w rejestrze sprzedaży.
    Wiersz rejestru zapisuje się tu ręcznie, bo test nie zależy od tego, jak program go wylicza."""
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2027/1", data="2027-03-15", pozycje=(("23", "10000.00", "2300.00"),)
    )
    conn.execute(
        "UPDATE faktura_sprzedazy SET netto = '10000.00', vat = '2300.00', brutto = '12300.00' WHERE id = ?",
        (faktura_id,),
    )
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute(
        "INSERT INTO rejestr_vat_sprzedaz (okres, faktura_sprzedazy_id, nr_kontrahenta, "
        "nazwa_kontrahenta, dowod_sprzedazy, data_wystawienia, data_sprzedazy, k_19, k_20, "
        "kasowa, nabywca_czynny) VALUES ('2027-03', ?, 'BRAK', 'Osoba prywatna', 'FV/2027/1', "
        "'2027-03-15', '2027-03-15', '10000.00', '2300.00', 1, 0)",
        (faktura_id,),
    )
    conn.execute("PRAGMA foreign_keys = ON")
    return faktura_id


def _zasiej(conn) -> SimpleNamespace:
    """Dwie faktury sprzedaży (kasowa i zwykła) i dwa zakupy (kasowy i zwykły) w roku 2027.

    Zakup kasowy dostaje wiersz kasowy z programu (`zasilanie_zakup` przy profilu kasowym), zwykły
    nie dostaje żadnego, więc usługa ma go odmówić."""
    _profil_kasowy(conn)
    sprzedaz_kasowa = _faktura_sprzedazy_kasowa(conn)
    sprzedaz_zwykla = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2027/2", data="2027-03-16", nr_ksef=None
    )
    zakup_kasowy = _dodaj_fakture_zakupu(
        conn,
        nr_ksef="KSEF-ZAKUP-KASOWY",
        netto="10000.00",
        vat="2300.00",
        data="2027-03-15",
        przyjecie_ksef="2027-03-15",
    )
    conn.execute("UPDATE faktura_zakupu SET numer_faktury = 'FZ/2027/1' WHERE id = ?", (zakup_kasowy,))
    rv.zasilanie_zakup(conn, zakup_kasowy)
    zakup_zwykly = _dodaj_fakture_zakupu(
        conn,
        nr_ksef="KSEF-ZAKUP-ZWYKLY",
        netto="500.00",
        vat="115.00",
        data="2027-03-16",
        przyjecie_ksef="2027-03-16",
    )
    conn.execute("UPDATE faktura_zakupu SET numer_faktury = 'FZ/2027/2' WHERE id = ?", (zakup_zwykly,))
    conn.commit()
    return SimpleNamespace(
        sprzedaz_kasowa=sprzedaz_kasowa,
        sprzedaz_zwykla=sprzedaz_zwykla,
        zakup_kasowy=zakup_kasowy,
        zakup_zwykly=zakup_zwykly,
    )


@pytest.fixture
def podmiot(tmp_path) -> SimpleNamespace:
    cfg = _cfg(tmp_path)
    sciezka = tmp_path / "test.db"
    conn = db.polacz(sciezka)
    db.migruj(conn)
    oznacz_podmiot(conn)
    ids = _zasiej(conn)
    conn.close()
    return SimpleNamespace(cfg=cfg, sciezka=sciezka, **vars(ids))


@pytest.fixture
def watek_podmiotu(qtbot, podmiot, pomost_zadan):
    watek = WatekBazy(podmiot.cfg, podmiot.sciezka)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    yield watek
    watek.zatrzymaj()
    watek.wait()


def _ekran_sprzedazy(qtbot, podmiot, watek, pomost_zadan) -> ekran_sprzedaz.EkranFakturySprzedazy:
    stan = StanAplikacji(srodowisko_domyslne="test", entity_id=NIP_TESTOWY)
    ekran = ekran_sprzedaz.EkranFakturySprzedazy(podmiot.cfg, watek, stan)
    ekran.ustaw_okres("2027-03")
    qtbot.addWidget(ekran)
    with pomost_zadan.czekaj_na(qtbot, ekran_sprzedaz._POL_LISTA, ekran_sprzedaz._POL_PROBY_KSEF):
        ekran.odswiez()
    return ekran


def _ekran_zakupu(qtbot, podmiot, watek, pomost_zadan) -> ekran_zakup.EkranFakturyZakupu:
    stan = StanAplikacji(srodowisko_domyslne="test", entity_id=NIP_TESTOWY)
    ekran = ekran_zakup.EkranFakturyZakupu(podmiot.cfg, watek, stan)
    ekran.ustaw_okres("2027-03")
    qtbot.addWidget(ekran)
    with pomost_zadan.czekaj_na(qtbot, ekran_zakup._POL_LISTA):
        ekran.odswiez()
    return ekran


def _zaznacz(ekran, faktura_id: int) -> None:
    for indeks in range(ekran._model.rowCount()):
        if ekran._model.wiersz(indeks).id == faktura_id:
            ekran._tabela.selectRow(indeks)
            return
    raise AssertionError(f"faktury id={faktura_id} nie ma na liście ekranu")


def _podstaw_dialog(
    monkeypatch, modul, kwota: str, wynik=QDialog.DialogCode.Accepted
) -> list[tuple[str, str]]:
    """Atrapa `ZaplataKasowaDialog` w module ekranu: zwraca zadane dzień i kwotę jak zatwierdzony dialog.

    Zapamiętuje (tytuł, numer faktury), żeby test wiedział, z którą fakturą okno otworzyło dialog."""
    otwarte: list[tuple[str, str]] = []

    class _Atrapa:
        DialogCode = QDialog.DialogCode

        def __init__(self, tytul: str, numer: str, opis: str, parent=None) -> None:
            otwarte.append((tytul, numer))

        def exec(self):
            return wynik

        def zaplata(self):
            return _DZIEN_ZAPLATY, kwota

    monkeypatch.setattr(modul, "ZaplataKasowaDialog", _Atrapa)
    return otwarte


def _szpieg(monkeypatch, nazwa: str) -> list[dict]:
    """Woła prawdziwy adapter `klienci.polecenia` i zapisuje jego argumenty (z kontekstem)."""
    oryginal = getattr(polecenia, nazwa)
    wolania: list[dict] = []

    def _przechwyc(cfg, conn, *args, **kwargs):
        wolania.append(kwargs)
        return oryginal(cfg, conn, *args, **kwargs)

    monkeypatch.setattr(polecenia, nazwa, _przechwyc)
    return wolania


def _wiersze(sciezka: Path, zapytanie: str, *params) -> list[tuple]:
    conn = db.polacz(sciezka)
    try:
        return [tuple(w) for w in conn.execute(zapytanie, params).fetchall()]
    finally:
        conn.close()


# --- Faktury sprzedaży --------------------------------------------------------------------------


def _atrapa_listy_zaplat(monkeypatch, wybor: tuple[str, int] | None) -> list[int]:
    """Atrapa `ListaZaplatKasowychDialog`: zwraca `wybor` jak zatwierdzony dialog i zapamiętuje, ile zapłat dostał."""
    pokazane: list[int] = []

    class _Atrapa:
        DialogCode = QDialog.DialogCode

        def __init__(self, zaplaty, parent=None) -> None:
            pokazane.append(len(tuple(zaplaty)))

        def exec(self):
            return self.DialogCode.Accepted

        def wybrana(self):
            return wybor

    monkeypatch.setattr(ekran_sprzedaz, "ListaZaplatKasowychDialog", _Atrapa)
    return pokazane


def test_lista_zaplat_pokazuje_zapisana_zaplate_i_cofa_wybrana(
    qtbot, podmiot, watek_podmiotu, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """Zapłata 4 000,00 zł wpisana w oknie trafia na listę (jedna pozycja) i po wybraniu znika z bazy,
    zostawiając wpis cofnięcia w dzienniku. Liczby zapisuje test, nie program."""
    _podstaw_dialog(monkeypatch, ekran_sprzedaz, "4000,00")
    ekran = _ekran_sprzedazy(qtbot, podmiot, watek_podmiotu, pomost_zadan)
    _zaznacz(ekran, podmiot.sprzedaz_kasowa)
    with pomost_zadan.czekaj_na(qtbot, ekran_sprzedaz._POL_ZAPLATA_KASOWA):
        ekran._przycisk_zaplata_kasowa.click()
    (zaplata_id,) = [w[0] for w in _wiersze(podmiot.sciezka, "SELECT id FROM vat_kasowy_zaplata")]

    pokazane = _atrapa_listy_zaplat(monkeypatch, ("sprzedaz", zaplata_id))
    cofniecia = _szpieg(monkeypatch, "cofnij_zaplate_kasowa")
    # Po zapłacie ekran sam odświeża listę i próby KSeF: przycisk jest wyłączony, dopóki wrócą.
    qtbot.waitUntil(ekran._przycisk_zaplaty_kasowe.isEnabled, timeout=5000)
    # Cofnięcie rusza z odpowiedzi listy (dialog z atrapą wyboru), a komunikat pokazuje
    # dopiero obsługa jego wyniku, więc czekamy na oba zlecenia.
    with pomost_zadan.czekaj_na(
        qtbot, ekran_sprzedaz._POL_LISTA_ZAPLAT, ekran_sprzedaz._POL_COFNIJ_ZAPLATE
    ):
        ekran._przycisk_zaplaty_kasowe.click()
    qtbot.waitUntil(
        lambda: _wiersze(podmiot.sciezka, "SELECT COUNT(*) FROM vat_kasowy_zaplata") == [(0,)],
        timeout=5000,
    )

    assert pokazane == [1]
    assert len(cofniecia) == 1
    assert cofniecia[0]["rodzaj"] == "sprzedaz"
    assert cofniecia[0]["zaplata_id"] == zaplata_id
    assert _wiersze(
        podmiot.sciezka,
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'vat_kasowy_zaplata_cofnieta'",
    ) == [(1,)]
    assert list(zapadka_okien_bledu) == []
    assert any("Usunięto zapłatę 4000.00 zł" in w.tekst for w in zapadka_okien_bledu.statyczne)


def test_przycisk_zaplaty_kasowej_sprzedazy_wylaczony_bez_zaznaczenia(qtbot, podmiot, watek_podmiotu, pomost_zadan):
    ekran = _ekran_sprzedazy(qtbot, podmiot, watek_podmiotu, pomost_zadan)

    assert ekran._przycisk_zaplata_kasowa.isEnabled() is False

    _zaznacz(ekran, podmiot.sprzedaz_kasowa)
    assert ekran._przycisk_zaplata_kasowa.isEnabled() is True


def test_zaplata_kasowa_sprzedazy_zapisuje_wiersz_i_odswieza_liste(
    qtbot, podmiot, watek_podmiotu, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    otwarte = _podstaw_dialog(monkeypatch, ekran_sprzedaz, "4000,00")
    adapter = _szpieg(monkeypatch, "zaplac_fakture_kasowo")
    listy = _szpieg(monkeypatch, "pobierz_faktury_sprzedazy")
    ekran = _ekran_sprzedazy(qtbot, podmiot, watek_podmiotu, pomost_zadan)
    lista_przed = len(listy)
    _zaznacz(ekran, podmiot.sprzedaz_kasowa)

    with pomost_zadan.czekaj_na(
        qtbot, ekran_sprzedaz._POL_ZAPLATA_KASOWA, ekran_sprzedaz._POL_LISTA
    ):
        ekran._przycisk_zaplata_kasowa.click()

    assert otwarte == [("Zapłata na metodzie kasowej", "FV/2027/1")]
    assert len(adapter) == 1
    assert adapter[0]["faktura_id"] == podmiot.sprzedaz_kasowa
    assert adapter[0]["data_zaplaty"] == _DZIEN_ZAPLATY
    assert adapter[0]["kwota"] == "4000,00"
    kontekst = adapter[0]["kontekst"]
    assert kontekst.source == "gui"
    assert kontekst.reason == "Zapłata na metodzie kasowej faktury FV/2027/1"

    assert _wiersze(
        podmiot.sciezka,
        "SELECT faktura_sprzedazy_id, data_zaplaty, kwota_brutto FROM vat_kasowy_zaplata",
    ) == [(podmiot.sprzedaz_kasowa, "2027-05-10", "4000.00")]
    assert _wiersze(
        podmiot.sciezka,
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'vat_kasowy_zaplata'",
    ) == [(1,)]
    assert len(listy) == lista_przed + 1, "po zapisie lista ma się przeładować z bazy"
    assert list(zapadka_okien_bledu) == []
    assert any("Zapisano zapłatę spoza wyciągu" in w.tekst for w in zapadka_okien_bledu.statyczne)


def test_zaplata_kasowa_sprzedazy_dla_faktury_zwyklej_jest_odmowa_bez_zapisu(
    qtbot, podmiot, watek_podmiotu, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """Przycisk nie zna metody kasowej faktury, więc jest włączony także dla zwykłej. Odmowę daje usługa:
    komunikat błędu domenowego, zero wierszy zapłaty i ekran odblokowany."""
    _podstaw_dialog(monkeypatch, ekran_sprzedaz, "4000,00")
    adapter = _szpieg(monkeypatch, "zaplac_fakture_kasowo")
    ekran = _ekran_sprzedazy(qtbot, podmiot, watek_podmiotu, pomost_zadan)
    _zaznacz(ekran, podmiot.sprzedaz_zwykla)
    assert ekran._przycisk_zaplata_kasowa.isEnabled() is True

    ekran._przycisk_zaplata_kasowa.click()
    qtbot.waitUntil(lambda: len(zapadka_okien_bledu) == 1, timeout=10000)

    assert len(adapter) == 1
    assert adapter[0]["faktura_id"] == podmiot.sprzedaz_zwykla
    assert "nie jest na metodzie kasowej" in zapadka_okien_bledu[0].tekst
    assert _wiersze(podmiot.sciezka, "SELECT COUNT(*) FROM vat_kasowy_zaplata") == [(0,)]
    assert ekran._zajety is False
    assert ekran._przycisk_zaplata_kasowa.isEnabled() is True


# --- Faktury zakupu ------------------------------------------------------------------------------


def test_przycisk_zaplaty_kasowej_zakupu_wylaczony_bez_zaznaczenia(qtbot, podmiot, watek_podmiotu, pomost_zadan):
    ekran = _ekran_zakupu(qtbot, podmiot, watek_podmiotu, pomost_zadan)

    assert ekran._przycisk_zaplata_kasowa.isEnabled() is False

    _zaznacz(ekran, podmiot.zakup_kasowy)
    assert ekran._przycisk_zaplata_kasowa.isEnabled() is True


def test_zaplata_kasowa_zakupu_zapisuje_wiersz_i_odswieza_liste(
    qtbot, podmiot, watek_podmiotu, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    otwarte = _podstaw_dialog(monkeypatch, ekran_zakup, "6150,00")
    adapter = _szpieg(monkeypatch, "zaplac_zakup_kasowo")
    listy = _szpieg(monkeypatch, "pobierz_faktury_zakupu")
    ekran = _ekran_zakupu(qtbot, podmiot, watek_podmiotu, pomost_zadan)
    lista_przed = len(listy)
    _zaznacz(ekran, podmiot.zakup_kasowy)

    with pomost_zadan.czekaj_na(qtbot, ekran_zakup._POL_ZAPLATA_KASOWA, ekran_zakup._POL_LISTA):
        ekran._przycisk_zaplata_kasowa.click()

    assert otwarte == [("Zapłata za zakup na metodzie kasowej", "FZ/2027/1")]
    assert len(adapter) == 1
    assert adapter[0]["faktura_zakupu_id"] == podmiot.zakup_kasowy
    assert adapter[0]["data_zaplaty"] == _DZIEN_ZAPLATY
    assert adapter[0]["kwota"] == "6150,00"
    kontekst = adapter[0]["kontekst"]
    assert kontekst.source == "gui"
    assert kontekst.reason == "Zapłata za zakup na metodzie kasowej FZ/2027/1"

    assert _wiersze(
        podmiot.sciezka,
        "SELECT faktura_zakupu_id, data_zaplaty, kwota_brutto FROM vat_kasowy_zaplata_zakup",
    ) == [(podmiot.zakup_kasowy, "2027-05-10", "6150.00")]
    assert _wiersze(
        podmiot.sciezka,
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'vat_kasowy_zaplata_zakup'",
    ) == [(1,)]
    assert len(listy) == lista_przed + 1, "po zapisie lista zakupów ma się przeładować z bazy"
    assert list(zapadka_okien_bledu) == []
    assert any("Zapisano zapłatę spoza wyciągu" in w.tekst for w in zapadka_okien_bledu.statyczne)


def test_zaplata_kasowa_zakupu_bez_wiersza_kasowego_jest_odmowa_i_odblokowuje_ekran(
    qtbot, podmiot, watek_podmiotu, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """Zakup bez wiersza kasowego: usługa odmawia, nic nie zapisuje, a ekran ma wrócić do stanu gotowego,
    z włączonym przyciskiem (inaczej po jednej odmowie ekran zostaje zajęty do zamknięcia okna)."""
    _podstaw_dialog(monkeypatch, ekran_zakup, "6150,00")
    adapter = _szpieg(monkeypatch, "zaplac_zakup_kasowo")
    ekran = _ekran_zakupu(qtbot, podmiot, watek_podmiotu, pomost_zadan)
    _zaznacz(ekran, podmiot.zakup_zwykly)

    ekran._przycisk_zaplata_kasowa.click()
    qtbot.waitUntil(lambda: len(zapadka_okien_bledu) == 1, timeout=10000)

    assert len(adapter) == 1
    assert adapter[0]["faktura_zakupu_id"] == podmiot.zakup_zwykly
    assert "nie jest na metodzie kasowej nabywcy" in zapadka_okien_bledu[0].tekst
    assert _wiersze(podmiot.sciezka, "SELECT COUNT(*) FROM vat_kasowy_zaplata_zakup") == [(0,)]
    assert ekran._zajety is False
    assert ekran._przycisk_zaplata_kasowa.isEnabled() is True


def test_zaplata_kasowa_sprzedazy_anulowana_nie_zapisuje_niczego(
    qtbot, podmiot, watek_podmiotu, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """Dialog zamknięty „Anuluj” mimo wpisanych dnia i kwoty (10.05.2027, 4 000,00 zł): usługa nie idzie,
    zero wierszy zapłaty, ekran nie zajęty. Zajętość ustawiana jest synchronicznie przed zleceniem, więc
    usunięcie strażnika `!= Accepted` czerwieni asercję `_zajety` od razu, bez czekania na wątek."""
    otwarte = _podstaw_dialog(monkeypatch, ekran_sprzedaz, "4000,00", wynik=QDialog.DialogCode.Rejected)
    adapter = _szpieg(monkeypatch, "zaplac_fakture_kasowo")
    ekran = _ekran_sprzedazy(qtbot, podmiot, watek_podmiotu, pomost_zadan)
    _zaznacz(ekran, podmiot.sprzedaz_kasowa)

    ekran._przycisk_zaplata_kasowa.click()

    assert otwarte == [("Zapłata na metodzie kasowej", "FV/2027/1")]
    assert adapter == []
    assert _wiersze(podmiot.sciezka, "SELECT COUNT(*) FROM vat_kasowy_zaplata") == [(0,)]
    assert ekran._zajety is False
    assert list(zapadka_okien_bledu) == []


def test_zaplata_kasowa_zakupu_anulowana_nie_zapisuje_niczego(
    qtbot, podmiot, watek_podmiotu, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """To samo dla zakupu: dialog zamknięty „Anuluj” (6 150,00 zł, 10.05.2027) nie zleca zapisu."""
    otwarte = _podstaw_dialog(monkeypatch, ekran_zakup, "6150,00", wynik=QDialog.DialogCode.Rejected)
    adapter = _szpieg(monkeypatch, "zaplac_zakup_kasowo")
    ekran = _ekran_zakupu(qtbot, podmiot, watek_podmiotu, pomost_zadan)
    _zaznacz(ekran, podmiot.zakup_kasowy)

    ekran._przycisk_zaplata_kasowa.click()

    assert otwarte == [("Zapłata za zakup na metodzie kasowej", "FZ/2027/1")]
    assert adapter == []
    assert _wiersze(podmiot.sciezka, "SELECT COUNT(*) FROM vat_kasowy_zaplata_zakup") == [(0,)]
    assert ekran._zajety is False
    assert list(zapadka_okien_bledu) == []


# --- Podział zbiorczej korekty zakupu (art. 86 ust. 19a) ----------------------------------------


def _atrapa_podzialu(monkeypatch, tekst: str | None) -> list[str]:
    """Atrapa `QInputDialog.getText`: zwraca `(tekst, True)` jak zatwierdzony dialog albo `(\"\", False)` przy anulowaniu.
    Zapamiętuje etykietę, żeby test widział, że okno pyta o części w formacie ID=KWOTA."""
    pytania: list[str] = []

    def _getText(_okno, _tytul, etykieta, *args, **kwargs):
        pytania.append(etykieta)
        return (tekst, True) if tekst is not None else ("", False)

    monkeypatch.setattr(ekran_zakup.QInputDialog, "getText", _getText)
    return pytania


def test_przycisk_podzialu_korekty_wylaczony_bez_zaznaczenia(qtbot, podmiot, watek_podmiotu, pomost_zadan):
    ekran = _ekran_zakupu(qtbot, podmiot, watek_podmiotu, pomost_zadan)

    assert ekran._przycisk_podzial_korekty.isEnabled() is False

    _zaznacz(ekran, podmiot.zakup_kasowy)
    assert ekran._przycisk_podzial_korekty.isEnabled() is True


def test_podzial_korekty_zapisuje_czesci_przez_ta_sama_funkcje_co_cli(
    qtbot, podmiot, watek_podmiotu, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """Zatwierdzony dialog niesie części `ID=KWOTA`; okno woła `polecenia.podziel_korekte_zakupu_kasowo` z `korekta_id`
    i `czesci`. Walidacja (suma, brutto faktur, czy to korekta) jest w usłudze, więc ten test sprawdza przekazanie,
    a odmowę usługi (zakup nie jest korektą) sprawdza osobno."""
    pytania = _atrapa_podzialu(monkeypatch, f"{podmiot.zakup_kasowy}=6150,00")
    adapter = _szpieg(monkeypatch, "podziel_korekte_zakupu_kasowo")
    ekran = _ekran_zakupu(qtbot, podmiot, watek_podmiotu, pomost_zadan)
    _zaznacz(ekran, podmiot.zakup_kasowy)

    ekran._przycisk_podzial_korekty.click()
    qtbot.waitUntil(lambda: len(adapter) == 1 or len(zapadka_okien_bledu) == 1, timeout=10000)

    assert len(pytania) == 1
    assert "ID=KWOTA" in pytania[0]
    assert len(adapter) == 1
    assert adapter[0]["korekta_id"] == podmiot.zakup_kasowy
    assert adapter[0]["czesci"] == f"{podmiot.zakup_kasowy}=6150,00"


def test_podzial_korekty_anulowany_nie_wola_adaptera(qtbot, podmiot, watek_podmiotu, pomost_zadan, monkeypatch, zapadka_okien_bledu):
    _atrapa_podzialu(monkeypatch, None)
    adapter = _szpieg(monkeypatch, "podziel_korekte_zakupu_kasowo")
    ekran = _ekran_zakupu(qtbot, podmiot, watek_podmiotu, pomost_zadan)
    _zaznacz(ekran, podmiot.zakup_kasowy)

    ekran._przycisk_podzial_korekty.click()

    assert adapter == []
    assert ekran._zajety is False
    assert list(zapadka_okien_bledu) == []


def test_podzial_zwyklej_faktury_zakupu_jest_odmowa_i_odblokowuje_ekran(
    qtbot, podmiot, watek_podmiotu, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """Zakup, który nie jest zbiorczą korektą, nie ma czego dzielić: usługa odmawia, a ekran wraca do stanu gotowego."""
    _atrapa_podzialu(monkeypatch, f"{podmiot.zakup_zwykly}=115,00")
    adapter = _szpieg(monkeypatch, "podziel_korekte_zakupu_kasowo")
    ekran = _ekran_zakupu(qtbot, podmiot, watek_podmiotu, pomost_zadan)
    _zaznacz(ekran, podmiot.zakup_zwykly)

    ekran._przycisk_podzial_korekty.click()
    qtbot.waitUntil(lambda: len(zapadka_okien_bledu) == 1, timeout=10000)

    assert len(adapter) == 1
    assert "nie ma czego dzielić" in zapadka_okien_bledu[0].tekst
    assert ekran._zajety is False
    assert ekran._przycisk_podzial_korekty.isEnabled() is True
