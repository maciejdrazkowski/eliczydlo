"""Kreator faktury w oknie: pola OSS pozycji (rodzaj, stawka państwa, źródło stawki) bez wartości
domyślnych.

Wiersz zbierany z tabeli niesie oznaczenie OSS do `pozycje_z_wierszy`, a wznowiony szkic przywraca
je z `PozycjaFaktury.oss`, bo bez tego wiersz wyszedłby jako poza OSS. Państwo konsumenta to kraj
nabywcy z nagłówka, bez osobnego pola w wierszu.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtCore import QDate  # noqa: E402
from PySide6.QtWidgets import QComboBox  # noqa: E402

from eliczydlo.gui import kreator_faktury as kreator_modul  # noqa: E402
from eliczydlo.gui.kreator_faktury import KreatorFakturyDialog  # noqa: E402
from eliczydlo.uslugi.faktury import tresc_wystawienia  # noqa: E402
from eliczydlo.gui.stan_aplikacji import StanAplikacji  # noqa: E402
from eliczydlo.faktury import numeracja  # noqa: E402
from tests.test_faktury_widok import _zapisz_naglowek_i_pozycje  # noqa: E402
from tests.test_gui_faktury_sprzedaz import watek_gotowy  # noqa: E402,F401 (fikstura)


def _kreator(qtbot, pomost_zadan, cfg, watek) -> KreatorFakturyDialog:
    stan = StanAplikacji(srodowisko_domyslne="test")
    with pomost_zadan.czekaj_na(qtbot, kreator_modul._POL_SZKIC):
        dialog = KreatorFakturyDialog(cfg, watek, stan)
        qtbot.addWidget(dialog)
    return dialog


def test_wiersz_z_wybranym_oss_niesie_oznaczenie_do_zbierania(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek = watek_gotowy
    dialog = _kreator(qtbot, pomost_zadan, cfg, watek)
    dialog._dodaj_pozycje()
    tabela = dialog._tabela_pozycji
    wiersz = tabela.rowCount() - 1
    combo = tabela.cellWidget(wiersz, kreator_modul._INDEKS_OSS_RODZAJ)
    assert isinstance(combo, QComboBox)
    combo.setCurrentIndex(combo.findData("wsto"))
    tabela.item(wiersz, kreator_modul._INDEKS_OSS_STAWKA).setText("19")
    tabela.item(wiersz, kreator_modul._INDEKS_OSS_ZRODLO).setText("DE: 19 %")

    zebrane = dialog._zbierz_wiersze()[wiersz]
    assert (zebrane.oss_rodzaj, zebrane.oss_stawka_panstwa, zebrane.oss_zrodlo_stawki) == (
        "wsto",
        "19",
        "DE: 19 %",
    )
    # Wiersz, którego nikt nie oznaczył, niesie pusty rodzaj: to brak oznaczenia, nie wartość domyślna.
    assert dialog._zbierz_wiersze()[0].oss_rodzaj == ""


def test_pusty_rodzaj_oss_to_pozycja_poza_oss_a_nie_zgadniete_wsto(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek = watek_gotowy
    dialog = _kreator(qtbot, pomost_zadan, cfg, watek)
    dialog._dodaj_pozycje()
    tabela = dialog._tabela_pozycji
    wiersz = tabela.rowCount() - 1
    tabela.item(wiersz, kreator_modul._INDEKS_NAZWA).setText("Usługa doradcza")
    tabela.item(wiersz, kreator_modul._INDEKS_CENA).setText("100,00")
    # Stawka VAT nie ma wartości z góry (program jej nie zgaduje), więc pozycję wybiera człowiek.
    stawka = tabela.cellWidget(wiersz, kreator_modul._INDEKS_STAWKA)
    assert isinstance(stawka, QComboBox)
    stawka.setCurrentIndex(stawka.findText("23"))
    combo = tabela.cellWidget(wiersz, kreator_modul._INDEKS_OSS_RODZAJ)
    assert combo.currentData() == ""

    (pozycja,) = [p for p in dialog._zbierz_pozycje() if p.nazwa == "Usługa doradcza"]
    assert pozycja.oss is None


def test_wznowienie_szkicu_przywraca_oznaczenie_oss(qtbot, watek_gotowy, pomost_zadan):
    """Przerwany szkic z pozycją TBE w bazie wraca z oznaczeniem OSS przez prawdziwe otwarcie kreatora
    (`_pokaz_wznowienie` czyta `pozycja.oss`). Ręczne `_wstaw_wiersz_pozycji` nie sprawdza tej drogi."""
    cfg, watek = watek_gotowy
    conn = watek.conn
    szkic = numeracja.zarezerwuj_numer(conn, 2026)
    _zapisz_naglowek_i_pozycje(
        conn,
        szkic.id,
        nabywca_nip="1111111111",
        nabywca_nazwa="Kontrahent OSS",
        nabywca_adres_l1="ul. Testowa 9",
        nabywca_adres_l2="00-900 Testowo",
        brutto="100.00",
    )
    conn.execute(
        "UPDATE pozycja_faktury_sprzedazy SET oss_rodzaj = 'tbe', oss_stawka_panstwa = '21', "
        "oss_zrodlo_stawki = 'DE: 21 %' WHERE faktura_id = ?",
        (szkic.id,),
    )
    conn.commit()

    stan = StanAplikacji(srodowisko_domyslne="test")
    with pomost_zadan.czekaj_na(qtbot, kreator_modul._POL_SZKIC):
        dialog = KreatorFakturyDialog(cfg, watek, stan)
        qtbot.addWidget(dialog)

    (wiersz,) = [w for w in dialog._zbierz_wiersze() if w.nazwa == "Laptop"]
    assert (wiersz.oss_rodzaj, wiersz.oss_stawka_panstwa, wiersz.oss_zrodlo_stawki) == ("tbe", "21", "DE: 21 %")


def test_etykieta_panstwa_oss_pokazuje_kraj_z_naglowka(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek = watek_gotowy
    dialog = _kreator(qtbot, pomost_zadan, cfg, watek)
    dialog._pole_kraj_nabywcy.setText("DE")
    assert "DE" in dialog._etykieta_panstwa_oss.text()
    dialog._pole_kraj_nabywcy.setText("")
    assert "nie podano" in dialog._etykieta_panstwa_oss.text()


def test_tresc_wystawienia_online_bez_numeru_nie_mowi_o_trybie_offline():
    """Status `wyslana` to online czekający na numer z sesji; przed poprawką okno pisało „tryb offline”."""
    assert tresc_wystawienia("FV/2026/2", "wyslana", None) == (
        "Wystawiono fakturę FV/2026/2 — status: wyslana.\n"
        "Numer KSeF: (brak — wysłana, numeru jeszcze brak, nie wysyłaj ponownie)"
    )


def test_tresc_wystawienia_offline_bez_numeru_zostaje_trybem_offline():
    assert tresc_wystawienia("FV/2026/3", "offline", None) == (
        "Wystawiono fakturę FV/2026/3 — status: offline.\n"
        "Numer KSeF: (brak — tryb offline)"
    )


def _szkic_2026(watek) -> numeracja.SzkicFaktury:
    """Przerwany szkic w roku 2026 z datą wystawienia 2026-08-20 i jedną pozycją za 100,00."""
    conn = watek.conn
    szkic = numeracja.zarezerwuj_numer(conn, 2026)
    _zapisz_naglowek_i_pozycje(
        conn,
        szkic.id,
        nabywca_nip="1111111111",
        nabywca_nazwa="Kontrahent szkicu",
        nabywca_adres_l1="ul. Testowa 9",
        nabywca_adres_l2="00-900 Testowo",
        brutto="100.00",
    )
    conn.commit()
    return szkic


def test_zmiana_daty_w_tym_samym_roku_nie_nadpisuje_wpisanych_wartosci(qtbot, watek_gotowy, pomost_zadan, monkeypatch):
    """Szkic 2026 z datą 2026-08-20. Użytkownik zmienia datę wystawienia na 2026-08-25 i wpisuje inną cenę.
    Zmiana dnia w tym samym roku nie zleca szukania szkicu: podsłuch wysyłki pokazuje, że żadne zapytanie o szkic
    nie idzie, a wpisane wartości zostają."""
    cfg, watek = watek_gotowy
    _szkic_2026(watek)
    dialog = _kreator(qtbot, pomost_zadan, cfg, watek)
    dialog.show()  # `isVisible` odzwierciedla łańcuch widoczności tylko dla pokazanego okna
    assert dialog._data_wystawienia.date() == QDate(2026, 8, 20)
    rok_zapytania = dialog._rok_szkicu_zapytanie

    wyslane: list[object] = []
    oryginalne_wyslij = dialog._kontekst.wyslij

    def podsluchuj(watek_, id_polecenia, *args, **kwargs):
        wyslane.append(id_polecenia)
        return oryginalne_wyslij(watek_, id_polecenia, *args, **kwargs)

    monkeypatch.setattr(dialog._kontekst, "wyslij", podsluchuj)
    dialog._data_wystawienia.setDate(QDate(2026, 8, 25))
    dialog._data_wystawienia.userDateChanged.emit(QDate(2026, 8, 25))
    dialog._tabela_pozycji.item(0, kreator_modul._INDEKS_CENA).setText("250,00")
    qtbot.wait(50)

    assert kreator_modul._POL_SZKIC not in wyslane
    assert dialog._rok_szkicu_zapytanie == rok_zapytania == 2026
    assert dialog._data_wystawienia.date() == QDate(2026, 8, 25)
    assert dialog._tabela_pozycji.item(0, kreator_modul._INDEKS_CENA).text() == "250,00"
    assert dialog._banner_wznowienie.isVisible()


def test_przejscie_na_rok_bez_szkicu_pokazuje_szkic_poprzedniego_roku_bez_wypelniania(
    qtbot, watek_gotowy, pomost_zadan
):
    """Szkic w 2026, potem data w 2027 bez szkicu 2027: baner pokazuje szkic 2026 jako przerwaną fakturę, ale
    formularz nie dostaje jego treści, a baner tego nie udaje. Wpisana data zostaje."""
    cfg, watek = watek_gotowy
    numer_2026 = _szkic_2026(watek).numer
    dialog = _kreator(qtbot, pomost_zadan, cfg, watek)
    dialog.show()  # `isVisible` odzwierciedla łańcuch widoczności tylko dla pokazanego okna
    assert dialog._banner_wznowienie.isVisible()
    assert dialog._numer_wznawiany is not None

    # Zmiana roku przez właściciela idzie sygnałem `userDateChanged` (tak jak w prawdziwym oknie).
    with pomost_zadan.czekaj_na(qtbot, kreator_modul._POL_SZKIC):
        dialog._data_wystawienia.setDate(QDate(2027, 1, 5))
        dialog._data_wystawienia.userDateChanged.emit(QDate(2027, 1, 5))

    assert dialog._banner_wznowienie.isVisible()
    assert numer_2026 in dialog._banner_wznowienie.text()
    # Szkic z innego roku nie zostaje w serii 2027: baner mówi to wprost i nie obiecuje zachowania numeru.
    tekst = dialog._banner_wznowienie.text()
    assert "zostaje nietknięta" in tekst
    assert "nie zastąpi szkicu" in tekst
    assert "Numer zostanie zachowany" not in tekst
    assert dialog._przycisk_wczytaj_szkic.isVisibleTo(dialog)
    assert dialog._data_wystawienia.date() == QDate(2027, 1, 5)


def test_wczytaj_szkic_z_poprzedniego_roku_przenosi_tresc_i_date(qtbot, watek_gotowy, pomost_zadan):
    """Po zmianie roku na 2027 szkic 2026 wczytany przyciskiem wraca do swojej daty 2026-08-20, więc seria
    zgadza się z numerem, a baner mówi już, że formularz niesie treść szkicu."""
    cfg, watek = watek_gotowy
    szkic = _szkic_2026(watek)
    dialog = _kreator(qtbot, pomost_zadan, cfg, watek)
    dialog.show()
    with pomost_zadan.czekaj_na(qtbot, kreator_modul._POL_SZKIC):
        dialog._data_wystawienia.setDate(QDate(2027, 1, 5))
        dialog._data_wystawienia.userDateChanged.emit(QDate(2027, 1, 5))

    dialog._przycisk_wczytaj_szkic.click()

    assert dialog._data_wystawienia.date() == QDate(2026, 8, 20)
    assert dialog._rok_serii() == 2026
    assert szkic.numer in dialog._banner_wznowienie.text()
    assert "Dane poniżej wypełniono treścią przerwanego szkicu" in dialog._banner_wznowienie.text()
    assert not dialog._przycisk_wczytaj_szkic.isVisibleTo(dialog)


def test_odpowiedz_szkicu_za_inny_rok_nie_pokazuje_banera(qtbot, watek_gotowy, pomost_zadan):
    """Szkic 2026 i szkic 2027 w bazie. Kreator startuje na 2026, a właściciel zmienia rok na 2027 zanim
    odpowiedź za 2026 przyjdzie. Ta odpowiedź nie może pokazać numeru szkicu 2026 pod rokiem 2027:
    baner pokazuje wtedy szkic 2027.

    Odpowiedź przychodzi prawdziwym sygnałem wątku, bez wołania `_pokaz_wznowienie_z_odpowiedzi` ręcznie."""
    cfg, watek = watek_gotowy
    numer_2026 = _szkic_2026(watek).numer
    conn = watek.conn
    szkic_2027 = numeracja.zarezerwuj_numer(conn, 2027)
    _zapisz_naglowek_i_pozycje(
        conn,
        szkic_2027.id,
        nabywca_nip="2222222222",
        nabywca_nazwa="Kontrahent 2027",
        nabywca_adres_l1="ul. Nowa 1",
        nabywca_adres_l2="00-901 Nowo",
        brutto="50.00",
    )
    conn.commit()
    numer_2027 = szkic_2027.numer

    with pomost_zadan.czekaj_na(qtbot, kreator_modul._POL_SZKIC):
        dialog = KreatorFakturyDialog(cfg, watek, StanAplikacji(srodowisko_domyslne="test"))
        qtbot.addWidget(dialog)
    assert numer_2026 in dialog._banner_wznowienie.text()

    with pomost_zadan.czekaj_na(qtbot, kreator_modul._POL_SZKIC):
        dialog._data_wystawienia.setDate(QDate(2027, 1, 5))
        dialog._data_wystawienia.userDateChanged.emit(QDate(2027, 1, 5))

    assert numer_2027 in dialog._banner_wznowienie.text()
    assert numer_2026 not in dialog._banner_wznowienie.text()
