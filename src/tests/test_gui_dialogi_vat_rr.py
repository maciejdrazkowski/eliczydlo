"""Okno zapłaty faktury VAT RR: faktura idzie z zaznaczenia w tabeli. Tytuł przelewu zostaje pusty, a numer i data
faktury są podpowiedzią do przepisania z wyciągu (art. 116 ust. 6 pkt 3 ustawy o VAT). Gotówka nie wysyła rachunku ani tytułu."""

from __future__ import annotations

import inspect
from datetime import date

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtCore import QDate
from PySide6.QtWidgets import QMessageBox

from eliczydlo.gui.dialogi_vat_rr import (
    KorektaRRDialog,
    RolnikRRDialog,
    RozliczenieKorektyRRDialog,
    WystawRRDialog,
    ZaplataRRDialog,
    ZmienRolnikaRRDialog,
)
from eliczydlo.klienci import polecenia
from eliczydlo.uslugi.vat_rr import WierszRolnika, WierszRR


def test_dialog_rozliczenia_ok_czeka_tylko_na_dzien_i_przekazuje_potwierdzenie_numeru(qtbot):
    """OK zależy od dnia: zwrot gotówką bez tytułu jest dozwolony, a odliczenie dopłaty ocenia usługa. Pole
    „dokument zapłaty zawiera numer i datę korekty” jest domyślnie puste i idzie do usługi jako bool."""
    okno = RozliczenieKorektyRRDialog(_faktura(None))
    qtbot.addWidget(okno)

    assert okno._dokument_ma_numer.isChecked() is False
    assert okno._ok.isEnabled() is False

    okno._data_przeplywu.setDate(QDate(2027, 5, 3))

    assert okno._ok.isEnabled() is True
    assert okno.parametry() == {
        "korekta_id": 7,
        "data_przeplywu": date(2027, 5, 3),
        "rachunek": None,
        "tytul_przelewu": None,
        "dokument_zaplaty": None,
        "dokument_ma_numer_korekty": False,
    }

    okno._dokument_ma_numer.setChecked(True)

    assert okno.parametry()["dokument_ma_numer_korekty"] is True


def _faktura(podpowiedz: str | None) -> WierszRR:
    return WierszRR(
        id=7,
        numer="RR/2027/0001",
        rolnik_nazwa="Jan Kowalski",
        data_nabycia="2027-04-15",
        data_wystawienia="2027-04-15",
        wartosc_netto="10000.00",
        kwota_zwrotu="700.00",
        wartosc_brutto="10700.00",
        data_zaplaty=None,
        forma_zaplaty=None,
        ma_prawo_odliczenia=None,
        powod_odliczenia=None,
        tytul_przelewu_podpowiedz=podpowiedz,
        rodzaj="faktura",
        numer_korygowanej=None,
        do_rozliczenia=False,
        data_przeplywu=None,
    )


def test_zaplata_rr_przekazuje_id_z_zaznaczenia_i_zostawia_tytul_pusty(qtbot):
    okno = ZaplataRRDialog(_faktura("Zapłata faktury VAT RR/2027/0001 z 15.04.2027"))
    qtbot.addWidget(okno)

    assert okno.parametry()["faktura_rr_id"] == 7
    # Tytuł zapisuje fakt zapłaty, więc program go nie wpisuje: numer i data są tylko podpowiedzią obok.
    assert okno._tytul.text() == ""
    assert okno.parametry()["tytul_przelewu"] is None
    assert "Zapłata faktury VAT RR/2027/0001 z 15.04.2027" in okno._podpowiedz.text()

    okno._tytul.setText("Zapłata faktury VAT RR/2027/0001 z 15.04.2027 nr 3")

    assert okno.parametry()["tytul_przelewu"] == "Zapłata faktury VAT RR/2027/0001 z 15.04.2027 nr 3"


def test_korekta_rr_przekazuje_wybory_i_czeka_na_oczywista_omylke(qtbot):
    okno = KorektaRRDialog(_faktura(None))
    qtbot.addWidget(okno)
    okno._ilosc.setText("10")
    okno._cena.setText("100")
    okno._data_korekty.setDate(QDate(2027, 4, 16))

    # Bez wyboru oczywistej omyłki OK zostaje wyłączone: program nie zgaduje miesiąca w KPiR.
    assert okno._ok.isEnabled() is False

    okno._omylka.setCurrentIndex(1)

    assert okno._ok.isEnabled() is True
    assert okno.parametry() == {
        "faktura_rr_id": 7,
        "data_wystawienia_korekty": date(2027, 4, 16),
        "ilosc": "10",
        "cena": "100",
        "oczywista_omylka": False,
        "przyczyna": None,
    }


def test_zaplata_rr_gotowka_nie_wysyla_rachunku_ani_tytulu(qtbot):
    okno = ZaplataRRDialog(_faktura("Zapłata faktury VAT RR/2027/0001 z 15.04.2027"))
    qtbot.addWidget(okno)
    okno._rachunek.setText("10203040506070809010111213")
    okno._tytul.setText("Zapłata faktury VAT RR/2027/0001 z 15.04.2027")

    okno._forma.setCurrentIndex(1)  # gotówka

    assert okno.parametry()["forma"] == "gotowka"
    assert okno.parametry()["rachunek"] is None
    assert okno.parametry()["tytul_przelewu"] is None
    assert not okno._tytul.isEnabled()
    assert not okno._rachunek.isEnabled()

    okno._forma.setCurrentIndex(0)  # przelew

    assert okno._tytul.isEnabled()
    assert okno.parametry()["rachunek"] == "10203040506070809010111213"
    assert okno.parametry()["tytul_przelewu"] == "Zapłata faktury VAT RR/2027/0001 z 15.04.2027"


def test_zaplata_rr_bez_podpowiedzi_zostawia_tytul_pusty(qtbot):
    okno = ZaplataRRDialog(_faktura(None))
    qtbot.addWidget(okno)

    assert okno.parametry()["tytul_przelewu"] is None


def test_zaplata_rr_bez_dnia_zaplaty_nie_pozwala_zatwierdzic(qtbot):
    # Bez dnia zapłaty usługa dostałaby None i zgubiła się na `data_zaplaty.isoformat()` (C108#2).
    okno = ZaplataRRDialog(_faktura(None))
    qtbot.addWidget(okno)

    assert not okno._ok.isEnabled()
    okno._data_zaplaty.setDate(QDate(2027, 4, 20))

    assert okno._ok.isEnabled()
    assert okno.parametry()["data_zaplaty"] == date(2027, 4, 20)


def test_rolnik_rr_bez_daty_oswiadczenia_nie_pozwala_zatwierdzic(qtbot):
    okno = RolnikRRDialog()
    qtbot.addWidget(okno)

    assert not okno._ok.isEnabled()
    okno._data_oswiadczenia.setDate(QDate(2026, 1, 2))

    assert okno._ok.isEnabled()
    # Odpowiedź o KSeF też jest wymagana: bez niej `parametry` odmawia, więc test ją podaje.
    okno._wskazany_w_ksef.setCurrentIndex(1)
    assert okno.parametry()["data_oswiadczenia"] == date(2026, 1, 2)


def _rolnik_rr_z_data(qtbot) -> RolnikRRDialog:
    okno = RolnikRRDialog()
    qtbot.addWidget(okno)
    okno._nazwa.setText("Jan Kowalski")
    okno._adres.setText("Wieś 1, 00-001 Wieś")
    okno._pesel.setText("44051401458")
    okno._data_oswiadczenia.setDate(QDate(2027, 1, 2))
    return okno


def test_rolnik_rr_bez_odpowiedzi_ksef_nie_zatwierdza_sie(qtbot, monkeypatch):
    """Dane wypełnione, data oświadczenia wybrana, ale brak odpowiedzi o wskazanie w KSeF: `accept` odmawia i pokazuje
    komunikat. Wynik 0 to odrzucenie, 1 to zatwierdzenie. Atrapa `QMessageBox.warning` nie blokuje testu."""
    ostrzezenia: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _rodzic, _tytul, tekst, *_a, **_k: ostrzezenia.append(tekst))
    okno = _rolnik_rr_z_data(qtbot)

    okno.accept()

    assert okno.result() == 0
    assert len(ostrzezenia) == 1
    assert "KSeF" in ostrzezenia[0]


def test_rolnik_rr_parametry_bez_odpowiedzi_ksef_nie_oddaje_nie(qtbot):
    """Bez wyboru tak albo nie `parametry` odmawia. Zwrócona wartość `None` trafiłaby do usługi, a ta zapisuje `None` jako „nie” (`1 if wskazany_w_ksef else 0`)."""
    okno = _rolnik_rr_z_data(qtbot)

    with pytest.raises(ValueError):
        okno.parametry()


def test_rolnik_rr_z_odpowiedzia_ksef_przekazuje_wartosc_i_zatwierdza(qtbot):
    """Wybór „nie” w polu KSeF idzie do parametrów jako `False`, a dialog zatwierdza się (wynik 1)."""
    okno = _rolnik_rr_z_data(qtbot)
    okno._wskazany_w_ksef.setCurrentIndex(1)

    okno.accept()

    assert okno.result() == 1
    assert okno.parametry()["wskazany_w_ksef"] is False


def test_wystaw_rr_wymaga_rolnika_i_obu_dat(qtbot):
    okno = WystawRRDialog([WierszRolnika(id=3, nazwa="Jan Kowalski", nip=None, pesel_podany=True)])
    qtbot.addWidget(okno)

    okno._rolnik.setCurrentIndex(0)
    assert not okno._ok.isEnabled()
    okno._data_nabycia.setDate(QDate(2026, 4, 15))
    assert not okno._ok.isEnabled()
    okno._data_wystawienia.setDate(QDate(2026, 4, 16))

    assert okno._ok.isEnabled()
    assert okno.parametry()["data_nabycia"] == date(2026, 4, 15)
    assert okno.parametry()["data_wystawienia"] == date(2026, 4, 16)


def test_wystaw_rr_nie_ma_domyslnej_jednostki_ani_zwiazku_z_dostawa(qtbot):
    # Jednostka „t” i zaznaczone „związane” były wartościami startowymi: faktura szłaby z nimi do urzędu.
    okno = WystawRRDialog([WierszRolnika(id=3, nazwa="Jan Kowalski", nip=None, pesel_podany=True)])
    qtbot.addWidget(okno)

    okno._rolnik.setCurrentIndex(0)
    okno._data_nabycia.setDate(QDate(2026, 4, 15))
    okno._data_wystawienia.setDate(QDate(2026, 4, 16))

    assert okno.parametry()["jednostka"] == ""
    assert okno.parametry()["zwiazane_z_dostawa"] is None
    okno._zwiazane.setCurrentIndex(1)
    assert okno.parametry()["zwiazane_z_dostawa"] is False


def test_wystaw_rr_dostawa_ciagla_bez_wyboru_nie_jest_zgadywana(qtbot):
    # Dostawa ciągła zmienia termin wystawienia (art. 116 ust. 5b albo 5c), więc bez wyboru dialog nie podaje wartości.
    okno = WystawRRDialog([WierszRolnika(id=3, nazwa="Jan Kowalski", nip=None, pesel_podany=True)])
    qtbot.addWidget(okno)

    assert okno.parametry()["dostawa_ciagla"] is None
    okno._dostawa_ciagla.setCurrentIndex(0)
    assert okno.parametry()["dostawa_ciagla"] is True


def test_zaplata_rr_klucze_parametrow_sa_argumentami_uslugi(qtbot):
    # `**dialog.parametry()` idzie wprost do adaptera. Klucz o innej nazwie wywala się dopiero przy zapłacie,
    # więc porównujemy z podpisem `polecenia.zaplac_fakture_rr` bez kontekstu sterowanego przez adapter.
    okno = ZaplataRRDialog(_faktura(None))
    qtbot.addWidget(okno)
    okno._data_zaplaty.setDate(QDate(2027, 4, 20))

    podpis = set(inspect.signature(polecenia.zaplac_fakture_rr).parameters) - {"cfg", "conn", "kontekst"}
    assert set(okno.parametry()) == podpis
    assert okno.parametry()["data_zaplaty"] == date(2027, 4, 20)


def test_zmien_rolnika_nie_ma_wartosci_startowych_i_klucze_jak_usluga(qtbot):
    # Wskazanie KSeF bez wyboru nie ma wartości startowej: program nie zgaduje, czy rolnik wskazał nabywcę.
    okno = ZmienRolnikaRRDialog([WierszRolnika(id=3, nazwa="Jan Kowalski", nip=None, pesel_podany=True)])
    qtbot.addWidget(okno)

    assert not okno._ok.isEnabled()
    okno._rolnik.setCurrentIndex(0)
    okno._adres.setText("Wieś 2, 00-002 Wieś")
    assert not okno._ok.isEnabled()
    okno._wskazany.setCurrentIndex(1)

    assert okno._ok.isEnabled()
    assert okno.parametry() == {
        "rolnik_id": 3,
        "adres": "Wieś 2, 00-002 Wieś",
        "rachunek": None,
        "wskazany_w_ksef": False,
    }
    podpis = set(inspect.signature(polecenia.zmien_rolnika_rr).parameters) - {"cfg", "conn", "kontekst"}
    assert set(okno.parametry()) == podpis


def test_zmien_rolnika_wpisuje_zapisany_rachunek_a_pusty_zapis_go_nie_kasuje(qtbot):
    # Zapisany NRB wypełnia pole. Pusty zapis go zostawia; usuwa go dopiero zaznaczenie „Usuń zapisany rachunek”.
    numer = "10203040506070809010111213"
    rolnik = WierszRolnika(id=3, nazwa="Jan Kowalski", nip=None, pesel_podany=True, rachunek=numer)
    okno = ZmienRolnikaRRDialog([rolnik])
    qtbot.addWidget(okno)

    okno._rolnik.setCurrentIndex(0)
    assert okno._rachunek.text() == numer
    okno._adres.setText("Wieś 2, 00-002 Wieś")
    okno._wskazany.setCurrentIndex(1)
    okno._rachunek.clear()
    assert okno.parametry()["rachunek"] == numer

    okno._usun_rachunek.setChecked(True)
    assert not okno._rachunek.isEnabled()
    assert okno.parametry()["rachunek"] is None
