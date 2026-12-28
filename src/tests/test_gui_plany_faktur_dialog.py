"""Okno „Plany faktur do zatwierdzenia”: potwierdzenie art. 9a, pole daty
sprzedaży, ostrzeżenie o zaległych terminach przed zapisem planów cyklicznych
i wznowienie planu `wystawiana`.

Test sprawdza, co okno zleca do wątku roboczego (`_kontekst.wyslij` jest
podmieniony na rejestrator) i o co pyta użytkownika. Bez bazy i bez sieci:
zgoda w dialogu ma skutek w zleceniu, odmowa nie zleca nic.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import httpx
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QDialog, QMessageBox, QWidget

from eliczydlo.bledy import OssError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import dialogi_plany_faktur as okno_planow
from eliczydlo.gui.kontekst_powloki import KontekstPowloki
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.klienci.polecenia import ZnacznikPlanu

NIP_A = "1111111111"
NIP_NABYWCY = "5250001009"
TAK = QMessageBox.StandardButton.Yes
NIE = QMessageBox.StandardButton.No


@pytest.fixture
def cfg(tmp_path) -> Konfiguracja:
    dane = {
        "baza": {"migracja_przy_starcie": True},
        "harmonogram": {"system": "schtasks"},
        "firma": {"nazwa": "Testowa Firma", "nip": NIP_A, "forma_prawna": "jdg"},
        "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
        "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
        "sciezki": {"eksport": "eksport"},
        "ksef": {"srodowisko_domyslne": "test"},
        "podatki": {},
        "jpk": {},
    }
    return Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane)


@pytest.fixture
def watek(cfg, tmp_path, qapp) -> WatekBazy:
    """Wątek zbudowany, nieuruchomiony: zlecenia tylko trafiają do kolejki."""
    return WatekBazy(cfg, tmp_path / "test.db")


@pytest.fixture
def okno_z_powloka(qtbot) -> QWidget:
    """Namiastka `OknoGlowne`: rodzic z `kontekst_powloki`, tyle ile szuka `dialogi.znajdz_powloke`."""
    rodzic = QWidget()
    qtbot.addWidget(rodzic)
    rodzic.kontekst_powloki = KontekstPowloki(NIP_A, rodzic)
    return rodzic


@pytest.fixture
def dialog(qtbot, cfg, watek, okno_z_powloka) -> okno_planow.PlanyFakturDialog:
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    okno = okno_planow.PlanyFakturDialog(cfg, watek, stan, parent=okno_z_powloka)
    qtbot.addWidget(okno)
    return okno


@pytest.fixture
def zlecenia(dialog, monkeypatch) -> list[tuple[object, object, tuple, dict]]:
    """Każde zlecenie do wątku roboczego: (id polecenia, funkcja, args, kwargs)."""
    zapis: list[tuple[object, object, tuple, dict]] = []

    def wyslij(_watek, id_polecenia, funkcja, *args, **kwargs):
        zapis.append((id_polecenia, funkcja, args, kwargs))

    monkeypatch.setattr(dialog._kontekst, "wyslij", wyslij)
    return zapis


def _pytania(monkeypatch, odpowiedzi) -> list[str]:
    """Podmienia `QMessageBox.question`: zwraca tytuły zadanych pytań, a odpowiedzi
    biorą się z kolejki `odpowiedzi` (po jednej na pytanie)."""
    zadane: list[str] = []
    kolejka = list(odpowiedzi)

    def pytanie(_rodzic, tytul, _tekst, *_args, **_kwargs):
        zadane.append(tytul)
        return kolejka.pop(0)

    monkeypatch.setattr(QMessageBox, "question", pytanie)
    return zadane


def _potwierdzenia_nieodwracalne(monkeypatch, odpowiedzi) -> list[tuple[str, str]]:
    """Podmienia `potwierdz_nieodwracalne` (czerwone potwierdzenie wysyłki do KSeF):
    zwraca (tytuł, skutki) każdego pytania, a odpowiedzi to kolejka `True`/`False`."""
    zadane: list[tuple[str, str]] = []
    kolejka = list(odpowiedzi)

    def potwierdzenie(_rodzic, tytul, **kwargs):
        zadane.append((tytul, kwargs.get("skutki", "")))
        return kolejka.pop(0)

    monkeypatch.setattr(okno_planow, "potwierdz_nieodwracalne", potwierdzenie)
    return zadane


def _podglad(ostrzezenie: str | None) -> SimpleNamespace:
    """Podgląd jak z adaptera z sumami `Decimal`. Ręcznie: 2 × 500,00 zł netto = 1000,00,
    VAT 23 % = 230,00, brutto 1230,00. Odpowiedzi JST i GV są jawne („nie”), tak jak w planie bez podmiotów."""
    return SimpleNamespace(
        ostrzezenie_9a=ostrzezenie,
        netto=Decimal("1000.00"),
        vat=Decimal("230.00"),
        brutto=Decimal("1230.00"),
        jst=ZnacznikPlanu(znacznik="JST", tak=False),
        gv=ZnacznikPlanu(znacznik="GV", tak=False),
    )


def _plan(**zmiany) -> SimpleNamespace:
    """Plan jak z adaptera: pola dla okna, bez bazy. Data wystawienia to dziś,
    więc okno nie pyta o datę wystawienia."""
    dane = {
        "id": 1,
        "zrodlo": "podobna",
        "numer_zrodlowy": "FV/2026/1",
        "szablon_id": None,
        "termin": None,
        "status": "czeka",
        "nabywca_nip": NIP_NABYWCY,
        "termin_platnosci_dni": 14,
        "gtu": "",
        "tp": False,
        "usluga_budowlana": False,
        "pozycje": [],
        "pola": {
            "nabywca_nazwa": "Najemca Sp. z o.o.",
            "nabywca_adres_l1": "ul. Najemcy 2",
            "nabywca_adres_l2": "00-002 Warszawa",
            "miejsce_wystawienia": "Warszawa",
            "data_wystawienia": date.today().isoformat(),
            "data_sprzedazy": date.today().isoformat(),
            # Flagi usług z nagłówka planu. Okno czyta je przez `.get`, więc brak klucza wyglądałby jak „nie” bez atrapy.
            "usluga_art19a_5pkt4": False,
            "usluga_art19a_ust3_4": False,
            "usluga_okresowa": False,
        },
    }
    dane.update(zmiany)
    return SimpleNamespace(**dane)


def test_przyciski_zaleza_od_stanu_planu(dialog):
    dialog._zaznaczony_plan = lambda: _plan(status="czeka")
    dialog._odswiez_przyciski()
    assert dialog._przycisk_wystaw.isEnabled()
    assert not dialog._przycisk_wznow.isEnabled()

    dialog._zaznaczony_plan = lambda: _plan(status="wystawiana")
    dialog._odswiez_przyciski()
    assert not dialog._przycisk_wystaw.isEnabled()
    assert dialog._przycisk_wznow.isEnabled()


def test_wystaw_najpierw_sprawdza_plan_bez_wysylki(dialog, zlecenia, monkeypatch):
    """Pierwszy krok `wystaw` czyta podgląd (ostrzeżenie art. 9a) i nie zleca wysyłki."""
    plan = _plan()
    dialog._zaznaczony_plan = lambda: plan
    dialog._pole_data_sprzedazy.setText("2026-07-03")
    pytania = _pytania(monkeypatch, [])

    dialog._wystaw()

    assert pytania == []
    assert [z[0] for z in zlecenia] == ["plany_faktur_przed_wystawieniem"]
    assert zlecenia[0][2] == (1,)
    assert dialog._oczekujace_wystawienie == (plan, None, date(2026, 7, 3))


def test_zla_data_sprzedazy_nic_nie_zleca(dialog, zlecenia, monkeypatch):
    dialog._zaznaczony_plan = lambda: _plan()
    dialog._pole_data_sprzedazy.setText("2026-13-45")
    ostrzezenia: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: ostrzezenia.append(a[1]))

    dialog._wystaw()

    assert ostrzezenia == ["Zła data sprzedaży"]
    assert zlecenia == []


def test_art_9a_bez_zgody_nie_zleca_wystawienia(dialog, zlecenia, monkeypatch):
    pytania = _pytania(monkeypatch, [NIE])
    dialog._oczekujace_wystawienie = (_plan(), None, None)

    dialog._dokoncz_wystawienie(SimpleNamespace(ostrzezenie_9a="Nabywca jest na liście pracodawców."))

    assert pytania == ["Art. 9a: kontrahent z listy pracodawców"]
    assert zlecenia == []


def test_art_9a_ze_zgoda_zleca_wystawienie_z_potwierdzeniem_i_data_sprzedazy(
    dialog, zlecenia, monkeypatch
):
    pytania = _pytania(monkeypatch, [TAK])
    potwierdzenia = _potwierdzenia_nieodwracalne(monkeypatch, [True])
    dialog._oczekujace_wystawienie = (_plan(), None, date(2026, 7, 3))

    dialog._dokoncz_wystawienie(_podglad("Nabywca jest na liście pracodawców."))

    assert pytania == ["Art. 9a: kontrahent z listy pracodawców"]
    assert len(potwierdzenia) == 1
    (id_polecenia, _funkcja, _args, kwargs) = zlecenia[0]
    assert id_polecenia == "plany_faktur_wystaw"
    assert kwargs["plan_id"] == 1
    assert kwargs["potwierdzono_9a"] is True
    assert kwargs["data_sprzedazy_nadpisana"] == date(2026, 7, 3)


def test_okres_i_wywoz_z_pol_zatwierdzenia_trafiaja_do_zlecenia(dialog, zlecenia, monkeypatch):
    """Okres art. 19a ust. 3 i 4 oraz potwierdzenie wywozu wpisane przy zatwierdzeniu idą do zlecenia tymi nazwami, które
    przyjmuje adapter `wystaw_fakture_z_planu`. Potwierdzenie pokazuje je przed wysyłką. Ręcznie: okres 1.06.2026 do 30.06.2026."""
    dialog._zaznaczony_plan = lambda: _plan()
    dialog._pole_okres_od.setText("2026-06-01")
    dialog._pole_okres_do.setText("2026-06-30")
    dialog._pole_potwierdzenie_wywozu.setChecked(True)
    _pytania(monkeypatch, [])
    potwierdzenia = _potwierdzenia_nieodwracalne(monkeypatch, [True])

    dialog._wystaw()
    dialog._dokoncz_wystawienie(_podglad(None))

    assert len(potwierdzenia) == 1
    skutki = potwierdzenia[0][1]
    assert "Okres rozliczeniowy od 2026-06-01 do 2026-06-30." in skutki
    assert "Potwierdzony wywóz poza UE (0 EX)." in skutki
    (id_polecenia, _funkcja, _args, kwargs) = zlecenia[-1]
    assert id_polecenia == "plany_faktur_wystaw"
    assert kwargs["okres_od"] == date(2026, 6, 1)
    assert kwargs["okres_do"] == date(2026, 6, 30)
    assert kwargs["potwierdzenie_wywozu"] is True


def test_zla_data_okresu_nic_nie_zleca(dialog, zlecenia, monkeypatch):
    dialog._zaznaczony_plan = lambda: _plan()
    dialog._pole_okres_do.setText("2026-02-30")
    ostrzezenia: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: ostrzezenia.append(a[1]))

    dialog._wystaw()

    assert ostrzezenia == ["Zła data okresu"]
    assert zlecenia == []


def _odmowa_progu_oss() -> OssError:
    return OssError(
        "Dostawa z 2027-03-01 przesuwa próg na wystawione wcześniej faktury: FV/2027/1 z 2027-03-31.",
        kod="oss.prog_przesuniety",
    )


def test_odmowa_progu_oss_pokazuje_modal_i_po_zgodzie_zleca_ponowienie_z_flaga(dialog, zlecenia, monkeypatch):
    """Odmowa `oss.prog_przesuniety` przy wystawieniu planu nie idzie do błędu: okno pokazuje `ModalProguOssDialog`
    z treścią odmowy. Po zgodzie to samo zlecenie wraca z `potwierdzono_przesuniecie_progu_oss=True` i tym samym
    `plan_id`, a odmowa padła przed numerem, więc nie ma drugiej rezerwacji."""
    modale: list[str] = []

    class _Modal:
        def __init__(self, tresc, parent=None):
            modale.append(tresc)

        def exec(self):
            return QDialog.DialogCode.Accepted

    monkeypatch.setattr(okno_planow, "ModalProguOssDialog", _Modal)
    bledy_domenowe: list[BaseException] = []
    monkeypatch.setattr(okno_planow, "pokaz_blad_domenowy", lambda _rodzic, wyjatek: bledy_domenowe.append(wyjatek))
    monkeypatch.setattr(dialog._kontekst, "przyjmij", lambda _id: True)
    # Zlecenie zapisuje ten sam krok co w produkcji (`_dokoncz_wystawienie`), nie ręczny słownik.
    _pytania(monkeypatch, [])
    _potwierdzenia_nieodwracalne(monkeypatch, [True])
    dialog._oczekujace_wystawienie = (_plan(), None, None)
    dialog._dokoncz_wystawienie(_podglad(None))
    zlecenia.clear()

    dialog._blad("plany_faktur_wystaw", _odmowa_progu_oss())

    assert modale == [str(_odmowa_progu_oss())]
    assert bledy_domenowe == []
    assert len(zlecenia) == 1
    (id_polecenia, _funkcja, _args, kwargs) = zlecenia[0]
    assert id_polecenia == "plany_faktur_wystaw"
    assert kwargs["plan_id"] == 1
    assert kwargs["potwierdzono_przesuniecie_progu_oss"] is True


def test_odmowa_progu_oss_bez_zgody_nic_nie_zleca_i_nie_pokazuje_bledu(dialog, zlecenia, monkeypatch):
    class _Modal:
        def __init__(self, tresc, parent=None):
            pass

        def exec(self):
            return QDialog.DialogCode.Rejected

    monkeypatch.setattr(okno_planow, "ModalProguOssDialog", _Modal)
    bledy_domenowe: list[BaseException] = []
    monkeypatch.setattr(okno_planow, "pokaz_blad_domenowy", lambda _rodzic, wyjatek: bledy_domenowe.append(wyjatek))
    monkeypatch.setattr(dialog._kontekst, "przyjmij", lambda _id: True)
    _pytania(monkeypatch, [])
    _potwierdzenia_nieodwracalne(monkeypatch, [True])
    dialog._oczekujace_wystawienie = (_plan(), None, None)
    dialog._dokoncz_wystawienie(_podglad(None))
    zlecenia.clear()

    dialog._blad("plany_faktur_wystaw", _odmowa_progu_oss())

    assert zlecenia == []
    assert bledy_domenowe == []


def test_plan_bez_ostrzezenia_9a_nie_pyta_o_9a(dialog, zlecenia, monkeypatch):
    pytania = _pytania(monkeypatch, [])
    potwierdzenia = _potwierdzenia_nieodwracalne(monkeypatch, [True])
    dialog._oczekujace_wystawienie = (_plan(), None, None)

    dialog._dokoncz_wystawienie(_podglad(None))

    assert pytania == []
    assert len(potwierdzenia) == 1
    assert zlecenia[0][3]["potwierdzono_9a"] is False


def test_wysylka_pokazuje_w_potwierdzeniu_sumy_i_daty_z_faktury(dialog, zlecenia, monkeypatch):
    """Potwierdzenie wysyłki niesie sumy z podglądu i daty, które pójdą na fakturę.
    Ręcznie: 2 × 500,00 zł netto = 1000,00; VAT 23 % = 230,00; brutto 1230,00.
    Data wystawienia nadpisana na 2026-07-03, sprzedaż na 2026-07-02."""
    pytania = _pytania(monkeypatch, [])
    potwierdzenia = _potwierdzenia_nieodwracalne(monkeypatch, [True])
    dialog._oczekujace_wystawienie = (_plan(), date(2026, 7, 3), date(2026, 7, 2))

    dialog._dokoncz_wystawienie(_podglad(None))

    assert pytania == []
    assert len(potwierdzenia) == 1
    tytul, skutki = potwierdzenia[0]
    assert tytul == "Wystawić fakturę z planu i wysłać do KSeF?"
    assert "Data wystawienia: 2026-07-03, data sprzedaży: 2026-07-02." in skutki
    assert "JST: nie; GV: nie." in skutki
    assert "Netto 1000,00 zł, VAT 230,00 zł, brutto 1230,00 zł." in skutki
    assert zlecenia[0][3]["data_wystawienia_nadpisana"] == date(2026, 7, 3)


def test_zalegle_terminy_bez_zgody_nie_zleca_planow(dialog, zlecenia, monkeypatch):
    pytania = _pytania(monkeypatch, [NIE])
    dialog._oczekujace_cykliczne = date(2026, 7, 31)
    zalegle = [
        SimpleNamespace(
            szablon_id=2,
            szablon_nazwa="Najem",
            liczba=3,
            pierwszy_dzien_miesiaca=date(2026, 5, 1),
            najstarszy=date(2026, 5, 10),
        )
    ]

    dialog._po_zalegle(zalegle)

    assert pytania == ["Zaległe terminy szablonów"]
    assert zlecenia == []


def test_zalegle_terminy_ze_zgoda_zleca_plany_cykliczne(dialog, zlecenia, monkeypatch):
    pytania = _pytania(monkeypatch, [TAK])
    dialog._oczekujace_cykliczne = date(2026, 7, 31)
    zalegle = [
        SimpleNamespace(
            szablon_id=2,
            szablon_nazwa="Najem",
            liczba=3,
            pierwszy_dzien_miesiaca=date(2026, 5, 1),
            najstarszy=date(2026, 5, 10),
        )
    ]

    dialog._po_zalegle(zalegle)

    assert len(pytania) == 1
    assert zlecenia[0][0] == "plany_faktur_cykliczne"
    assert zlecenia[0][3]["do_dnia"] == date(2026, 7, 31)


def test_brak_zaleglych_terminow_nie_pyta(dialog, zlecenia, monkeypatch):
    pytania = _pytania(monkeypatch, [])
    dialog._oczekujace_cykliczne = date(2026, 7, 31)

    dialog._po_zalegle([])

    assert pytania == []
    assert zlecenia[0][0] == "plany_faktur_cykliczne"


def test_wznow_ze_zgoda_zleca_wznowienie_bez_wysylki(dialog, zlecenia, monkeypatch):
    dialog._zaznaczony_plan = lambda: _plan(status="wystawiana")
    pytania = _pytania(monkeypatch, [TAK])

    dialog._wznow()

    assert len(pytania) == 1
    assert [z[0] for z in zlecenia] == ["plany_faktur_wznow"]
    assert zlecenia[0][3]["plan_id"] == 1


def test_wznow_bez_zgody_nic_nie_zleca(dialog, zlecenia, monkeypatch):
    dialog._zaznaczony_plan = lambda: _plan(status="wystawiana")
    _pytania(monkeypatch, [NIE])

    dialog._wznow()

    assert zlecenia == []


def test_odmowa_na_pytaniu_o_wysylke_bez_art_9a_nie_zleca_wystawienia(dialog, zlecenia, monkeypatch):
    """Plan bez ostrzeżenia art. 9a: jedyna zgoda przed KSeF to pytanie o wysyłkę.
    Odmowa na nim nie zleca nic, mimo że okno już wie, że plan jest czysty."""
    pytania = _pytania(monkeypatch, [])
    potwierdzenia = _potwierdzenia_nieodwracalne(monkeypatch, [False])
    dialog._oczekujace_wystawienie = (_plan(), None, None)

    dialog._dokoncz_wystawienie(_podglad(None))

    assert pytania == []
    assert len(potwierdzenia) == 1
    assert zlecenia == []


def test_odmowa_na_pytaniu_o_wysylke_po_zgodzie_na_9a_nie_zleca_wystawienia(
    dialog, zlecenia, monkeypatch
):
    """Zgoda na art. 9a nie zastępuje ostatniej zgody: odmowa przy wysyłce też nic nie zleca."""
    pytania = _pytania(monkeypatch, [TAK])
    potwierdzenia = _potwierdzenia_nieodwracalne(monkeypatch, [False])
    dialog._oczekujace_wystawienie = (_plan(), None, None)

    dialog._dokoncz_wystawienie(_podglad("Nabywca jest na liście pracodawców."))

    assert len(pytania) == 1
    assert len(potwierdzenia) == 1
    assert zlecenia == []


def test_wystawienie_zleca_srodowisko_z_paska_i_pokazuje_je_w_potwierdzeniu(
    dialog, zlecenia, monkeypatch
):
    """Zlecenie niesie środowisko z paska (`StanAplikacji`), nie na sztywno. Sesja
    z `srodowisko_tylko_w_sesji` omija QSettings, więc wynik nie zależy od maszyny."""
    dialog._stan = StanAplikacji(
        rok_domyslny=2026, srodowisko_domyslne="test", srodowisko_tylko_w_sesji=True
    )
    _pytania(monkeypatch, [])
    potwierdzenia = _potwierdzenia_nieodwracalne(monkeypatch, [True])
    dialog._oczekujace_wystawienie = (_plan(), None, None)

    dialog._dokoncz_wystawienie(_podglad(None))

    assert zlecenia[0][3]["srodowisko"] == "test"
    assert "w środowisku TEST" in potwierdzenia[0][1]


def _plan_wsteczny() -> SimpleNamespace:
    """Plan z datą wystawienia i sprzedaży wczorajszą, czyli inną niż dzisiejsza."""
    wczoraj = (date.today() - timedelta(days=1)).isoformat()
    return _plan(
        pola={
            "nabywca_nazwa": "Najemca Sp. z o.o.",
            "data_wystawienia": wczoraj,
            "data_sprzedazy": wczoraj,
        }
    )


def test_plan_wsteczny_anulowana_data_nic_nie_zleca(dialog, zlecenia, monkeypatch):
    dialog._zaznaczony_plan = lambda: _plan_wsteczny()
    monkeypatch.setattr(okno_planow.QInputDialog, "getText", lambda *a, **k: ("", False))

    dialog._wystaw()

    assert zlecenia == []
    assert dialog._oczekujace_wystawienie is None


def test_plan_wsteczny_zla_data_nic_nie_zleca(dialog, zlecenia, monkeypatch):
    dialog._zaznaczony_plan = lambda: _plan_wsteczny()
    monkeypatch.setattr(okno_planow.QInputDialog, "getText", lambda *a, **k: ("2026-02-30", True))
    ostrzezenia: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: ostrzezenia.append(a[1]))

    dialog._wystaw()

    assert ostrzezenia == ["Zła data"]
    assert zlecenia == []


def test_plan_wsteczny_jawna_data_trafia_do_zlecenia(dialog, zlecenia, monkeypatch):
    """Jawna data wystawienia wchodzi do zlecenia jako `data_wystawienia_nadpisana`,
    a data sprzedaży zostaje pusta, bo pole sprzedaży jest puste."""
    dialog._zaznaczony_plan = lambda: _plan_wsteczny()
    nadpisana = date.today() - timedelta(days=2)
    monkeypatch.setattr(
        okno_planow.QInputDialog, "getText", lambda *a, **k: (nadpisana.isoformat(), True)
    )
    dialog._wystaw()
    _pytania(monkeypatch, [])
    _potwierdzenia_nieodwracalne(monkeypatch, [True])

    dialog._dokoncz_wystawienie(_podglad(None))

    assert [z[0] for z in zlecenia] == ["plany_faktur_przed_wystawieniem", "plany_faktur_wystaw"]
    assert zlecenia[1][3]["data_wystawienia_nadpisana"] == nadpisana
    assert zlecenia[1][3]["data_sprzedazy_nadpisana"] is None


def test_przycisk_plany_cykliczne_zaczyna_od_zaleglych_terminow(dialog, zlecenia):
    """Klik „Przygotuj plany cykliczne” najpierw czyta zaległe terminy i nie zapisuje planów:
    jedyne zlecenie to `plany_faktur_zalegle` z dniem 2026-07-31 wpisanym w polu."""
    dialog._pole_do_dnia.setText("2026-07-31")

    dialog._przycisk_cykliczne.click()

    assert [z[0] for z in zlecenia] == ["plany_faktur_zalegle"]
    assert zlecenia[0][3]["do_dnia"] == date(2026, 7, 31)


def test_zamkniecie_w_trakcie_wysylki_jest_zablokowane(dialog):
    """Wysyłka czeka na odpowiedź wątku: Zamknij, Esc i zamknięcie okna nie kończą dialogu.
    Po odpowiedzi (`_ustaw_zajety(False)`) okno znowu zamyka się normalnie."""
    zamkniecia: list[int] = []
    dialog.finished.connect(lambda kod: zamkniecia.append(kod))
    dialog._ustaw_zajety(True, "Wystawianie faktury z planu nr 1…")

    dialog.reject()
    zdarzenie = QCloseEvent()
    dialog.closeEvent(zdarzenie)

    assert zamkniecia == []
    assert not zdarzenie.isAccepted()
    assert not dialog._przycisk_zamknij.isEnabled()

    dialog._ustaw_zajety(False)
    dialog.reject()

    assert zamkniecia == [0]


def test_odrzucenie_planu_cyklicznego_pyta_i_bez_zgody_nic_nie_zleca(dialog, zlecenia, monkeypatch):
    """Odrzucenie planu cyklicznego jest nieodwracalne: pytanie niesie numer, nabywcę
    i informację, że termin nie wróci. Bez zgody zlecenie nie idzie."""
    plan = _plan(id=5, zrodlo="cykliczna", szablon_id=2, termin=date(2026, 7, 31))
    dialog._zaznaczony_plan = lambda: plan
    potwierdzenia = _potwierdzenia_nieodwracalne(monkeypatch, [False])

    dialog._odrzuc()

    assert zlecenia == []
    tytul, skutki = potwierdzenia[0]
    assert tytul == "Odrzucić plan?"
    assert "Plan nr 5" in skutki
    assert "Najemca Sp. z o.o." in skutki
    assert "Odrzucony termin nie wróci" in skutki


def test_odrzucenie_planu_po_zgodzie_zleca_porzucenie_po_id(dialog, zlecenia, monkeypatch):
    plan = _plan(id=5, zrodlo="podobna")
    dialog._zaznaczony_plan = lambda: plan
    _potwierdzenia_nieodwracalne(monkeypatch, [True])

    dialog._odrzuc()

    assert [z[0] for z in zlecenia] == ["plany_faktur_odrzuc"]
    assert zlecenia[0][2] == (5,)


def test_odswiezenie_listy_zachowuje_zaznaczenie_po_id_planu(dialog):
    """Zaznaczony był plan nr 5 (wiersz 0). Po odświeżeniu wiersz 0 zajmuje nowy plan nr 6,
    a zaznaczenie wraca do planu nr 5 w wierszu 1."""
    dialog._ustaw_wiersze([_plan(id=5), _plan(id=7)])
    dialog._tabela.selectRow(0)

    dialog._ustaw_wiersze([_plan(id=6), _plan(id=5)])

    assert dialog._zaznaczony_plan().id == 5


def test_zerwana_wysylka_odswieza_liste_i_mowi_nie_wiadomo(dialog, zlecenia, monkeypatch):
    """Zerwane połączenie po wysyłce: plan może być w stanie `wystawiana`, więc lista się odwieża,
    sygnał idzie jak po sukcesie, a zdanie mówi, że NIE WIADOMO, czy KSeF przyjął fakturę.
    Zwykły błąd domenowy idzie dalej do `pokaz_blad_domenowy`."""
    monkeypatch.setattr(dialog._kontekst, "przyjmij", lambda _id: True)
    ostrzezenia: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: ostrzezenia.append(a[2]))
    bledy_domenowe: list[BaseException] = []
    monkeypatch.setattr(
        okno_planow, "pokaz_blad_domenowy", lambda _rodzic, wyjatek: bledy_domenowe.append(wyjatek)
    )
    emitowane: list[int] = []
    dialog.plan_rozstrzygniety.connect(lambda: emitowane.append(1))

    dialog._blad("plany_faktur_wystaw", httpx.ConnectError("zerwane"))

    assert bledy_domenowe == []
    assert len(ostrzezenia) == 1
    assert "NIE WIADOMO, czy faktura została przyjęta" in ostrzezenia[0]
    assert "Nie wystawiaj tego planu drugi raz" in ostrzezenia[0]
    assert emitowane == [1]
    assert [z[0] for z in zlecenia] == ["plany_faktur_lista"]


def test_blad_domenowy_wznowienia_odswieza_liste_i_pokazuje_komunikat(dialog, zlecenia, monkeypatch):
    monkeypatch.setattr(dialog._kontekst, "przyjmij", lambda _id: True)
    bledy_domenowe: list[BaseException] = []
    monkeypatch.setattr(
        okno_planow, "pokaz_blad_domenowy", lambda _rodzic, wyjatek: bledy_domenowe.append(wyjatek)
    )
    emitowane: list[int] = []
    dialog.plan_rozstrzygniety.connect(lambda: emitowane.append(1))
    odmowa = RuntimeError("KSeF odmówił wznowienia")

    dialog._blad("plany_faktur_wznow", odmowa)

    assert bledy_domenowe == [odmowa]
    assert emitowane == [1]
    assert [z[0] for z in zlecenia] == ["plany_faktur_lista"]


def _formularz_znacznikow(monkeypatch, *, zgoda: bool, wartosci: dict[str, str]) -> None:
    """Formularz JST i GV (te same pola co przy szablonie) zwraca zgodę albo anulowanie bez okna."""
    from PySide6.QtWidgets import QDialog

    from eliczydlo.gui.formularz_zapisu import FormularzZapisu

    wynik = QDialog.DialogCode.Accepted if zgoda else QDialog.DialogCode.Rejected
    monkeypatch.setattr(FormularzZapisu, "exec", lambda self: wynik)
    monkeypatch.setattr(FormularzZapisu, "wartosci", lambda self: dict(wartosci))


def test_podobna_pyta_o_jst_i_gv_i_zleca_z_odpowiedziami(dialog, zlecenia, monkeypatch):
    """„Przygotuj plan podobnej” pyta o JST i GV jak szablon cykliczny; odpowiedzi idą do zlecenia,
    a nie są przepisywane ze starej faktury."""
    _formularz_znacznikow(
        monkeypatch,
        zgoda=True,
        wartosci={
            "jst": "tak", "jst_nip": "1234563218", "jst_nazwa": "Gmina Testowa",
            "gv": "nie", "gv_nip": "", "gv_nazwa": "",
        },
    )
    dialog._pole_numer.setText("FV/2026/1")

    dialog._przycisk_podobna.click()

    assert [z[0] for z in zlecenia] == ["plany_faktur_podobna"]
    kwargs = zlecenia[0][3]
    assert (kwargs["jst"], kwargs["jst_nip"], kwargs["jst_nazwa"]) == ("tak", "1234563218", "Gmina Testowa")
    assert (kwargs["gv"], kwargs["gv_nip"], kwargs["gv_nazwa"]) == ("nie", "", "")


def test_podobna_bez_zgody_na_znaczniki_nic_nie_zleca(dialog, zlecenia, monkeypatch):
    _formularz_znacznikow(monkeypatch, zgoda=False, wartosci={})
    dialog._pole_numer.setText("FV/2026/1")

    dialog._przycisk_podobna.click()

    assert zlecenia == []


def test_niezapisany_plik_upo_po_wystawieniu_z_planu_jest_ostrzezeniem(dialog, monkeypatch):
    """Zapis UPO po wysyłce z planu nie uda się (np. brak miejsca): okno ma to powiedzieć, tak jak kreator i CLI."""
    ostrzezenia: list[str] = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: ostrzezenia.append(a[2]))
    wynik = SimpleNamespace(
        wystawienie=SimpleNamespace(
            numer="FV/3/2026",
            status="przyjeta",
            nr_ksef="KSEF-3",
            ostrzezenia_limitu_vat=(),
            ostrzezenia_bialej_listy=(),
            ostrzezenia_vat_ue=(),
            ostrzezenia_terminu=(),
            ostrzezenia_bezpieczenstwa=(),
            ostrzezenie_pliku_upo="Zapis pliku UPO nie powiodl sie: brak miejsca na dysku.",
        ),
        sciezka_pdf=Path("faktura.pdf"),
    )

    dialog._pokaz_wynik_wystawienia(wynik)

    assert ostrzezenia == ["Zapis pliku UPO nie powiodl sie: brak miejsca na dysku."]


def test_zmiana_zaznaczenia_w_trakcie_wysylki_nie_odblokowuje_wznowienia(dialog):
    """Wysyłka planu A trwa, a zaznaczenie przechodzi na plan B w stanie `wystawiana`: wznowienie B zostaje
    zablokowane do końca wysyłki, bo zajętość okna trzyma się w `self._zajety`, a nie w domyślnym argumencie."""
    dialog._zaznaczony_plan = lambda: _plan(status="wystawiana")
    dialog._ustaw_zajety(True, "Wystawianie faktury z planu nr 1…")
    assert not dialog._przycisk_wznow.isEnabled()

    dialog._selekcja_zmieniona()

    assert not dialog._przycisk_wznow.isEnabled()
    assert not dialog._przycisk_podglad.isEnabled()


def _wynik_wystawienia_z_planu(**zmiany) -> SimpleNamespace:
    """Wynik `wystaw_fakture_z_planu` bez ostrzeżeń: numer KSeF i ścieżka PDF jak po pełnym zapisie."""
    dane = {
        "wystawienie": SimpleNamespace(
            numer="FV/4/2026",
            status="przyjeta",
            nr_ksef="KSEF-4",
            ostrzezenia_limitu_vat=(),
            ostrzezenia_bialej_listy=(),
            ostrzezenia_vat_ue=(),
            ostrzezenia_terminu=(),
            ostrzezenia_bezpieczenstwa=(),
            ostrzezenie_pliku_upo=None,
        ),
        "sciezka_pdf": Path("faktura.pdf"),
    }
    dane.update(zmiany)
    return SimpleNamespace(**dane)


def test_pelny_zapis_po_wysylce_z_planu_ma_tytul_zatwierdzenia_i_pdf(dialog, monkeypatch):
    informacje: list[tuple[str, str]] = []
    monkeypatch.setattr(QMessageBox, "information", lambda _rodzic, tytul, tekst, *a, **k: informacje.append((tytul, tekst)))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)

    dialog._pokaz_wynik_wystawienia(_wynik_wystawienia_z_planu())

    tytul, tekst = informacje[0]
    assert tytul == "Plan zatwierdzony"
    assert "PDF: faktura.pdf" in tekst


def test_niedokonczony_zapis_po_wysylce_z_planu_bez_tytulu_zatwierdzenia_i_bez_linii_pdf(dialog, monkeypatch):
    informacje: list[tuple[str, str]] = []
    ostrzezenia: list[str] = []
    monkeypatch.setattr(QMessageBox, "information", lambda _rodzic, tytul, tekst, *a, **k: informacje.append((tytul, tekst)))
    monkeypatch.setattr(QMessageBox, "warning", lambda _rodzic, _tytul, tekst, *a, **k: ostrzezenia.append(tekst))

    dialog._pokaz_wynik_wystawienia(
        _wynik_wystawienia_z_planu(sciezka_pdf=None, nie_dokonczono="Zapis PDF nie dokonczony po wysylce.")
    )

    tytul, tekst = informacje[0]
    assert tytul == "Plan w KSeF"
    assert "PDF:" not in tekst
    assert "Wystawiono fakturę FV/4/2026" in tekst
    assert ostrzezenia == ["Zapis PDF nie dokonczony po wysylce."]


def test_odrzucony_plan_pokazuje_zdanie_a_nie_obiekt(dialog, monkeypatch):
    """Po odrzuceniu okno mówi zdaniem, który plan odrzucono, a nie pokazuje `repr` obiektu `PlanFaktury`."""
    informacje: list[tuple[str, str]] = []
    monkeypatch.setattr(QMessageBox, "information", lambda _rodzic, tytul, tekst, *a, **k: informacje.append((tytul, tekst)))
    monkeypatch.setattr(dialog, "odswiez", lambda: None)
    monkeypatch.setattr(dialog._kontekst, "przyjmij", lambda _id: True)

    dialog._wynik_gotowy(okno_planow._POL_ODRZUC, SimpleNamespace(id=7))

    assert informacje == [("Plan odrzucony", "Plan nr 7 odrzucony. Treść zostaje w bazie do wglądu.")]


def test_zmiana_planu_czysci_okres_i_wywoz_poprzedniego(dialog):
    """Okres 2026-10-01..2026-12-31 i wywóz wpisane dla planu nr 1 nie zostają przy zaznaczeniu planu nr 2.
    Po zmianie zaznaczenia pola okresu są puste, a potwierdzenie wywozu odznaczone."""
    dialog._ustaw_wiersze([_plan(id=1), _plan(id=2, numer_zrodlowy="FV/2026/2")])
    dialog._tabela.selectRow(0)
    dialog._pole_okres_od.setText("2026-10-01")
    dialog._pole_okres_do.setText("2026-12-31")
    dialog._pole_potwierdzenie_wywozu.setChecked(True)

    dialog._tabela.selectRow(1)

    assert dialog._zaznaczony_plan().id == 2
    assert dialog._pole_okres_od.text() == ""
    assert dialog._pole_okres_do.text() == ""
    assert not dialog._pole_potwierdzenie_wywozu.isChecked()


def test_odswiezenie_tego_samego_planu_zachowuje_okres_i_wywoz(dialog):
    """Lista odświeża się, a zaznaczony plan nr 1 zostaje ten sam: wpisany okres i wywóz nie znikają."""
    dialog._ustaw_wiersze([_plan(id=1)])
    dialog._tabela.selectRow(0)
    dialog._pole_okres_od.setText("2026-10-01")
    dialog._pole_potwierdzenie_wywozu.setChecked(True)

    dialog._ustaw_wiersze([_plan(id=1)])

    assert dialog._pole_okres_od.text() == "2026-10-01"
    assert dialog._pole_potwierdzenie_wywozu.isChecked()
