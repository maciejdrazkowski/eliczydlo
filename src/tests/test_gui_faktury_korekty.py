"""Ekran „Korekta faktury” w oknie (brief, pkt 1): przycisk zleca korektę adapterem z napisami,
tą samą funkcją co strona i CLI (`klienci.polecenia.koryguj_fakture_z_formularza`).

Trzy rzeczy dowodzone tutaj:
1. Po potwierdzeniu okno woła DOKŁADNIE adapter z napisami formularza, bez kwot w `gui/`.
2. Anulowanie potwierdzenia nie woła adaptera (nieodwracalne wysłanie wymaga zgody).
3. Okno niczego nie liczy: numer, pozycje i typ idą do adaptera tak, jak wpisano.
4. Typ korekty nie ma wartości domyślnej: bez wyboru nic nie idzie do adaptera.
5. Okno zdalne wysyła korektę jako potwierdzoną (`WYMAGAJA_POTWIERDZENIA`).
6. Wynik korekty pokazuje numer, status i ostrzeżenia; wynik cudzego polecenia nic nie zmienia.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from eliczydlo.bledy import WynikNierozstrzygniety
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.screens import faktury_korekty as ekran_modul
from eliczydlo.gui.screens.faktury_korekty import EkranFakturyKorekty
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.gui.watek_zdalny import Potwierdzone
from eliczydlo.kpir import model as kpir_model
from eliczydlo.uslugi.faktury import WynikWystawieniaIZaksiegowania

_NIP = "1122003017"


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": _NIP, "forma_prawna": "jdg"},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"eksport": "eksport"},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {},
        },
    )


@pytest.fixture
def watek_gotowy(qtbot, tmp_path, pomost_zadan):
    cfg = _cfg(tmp_path)
    sciezka_bazy = tmp_path / "test.db"
    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    kpir_model.zapisz_remanent_poczatkowy(
        conn_setup, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    conn_setup.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    yield cfg, watek
    watek.zatrzymaj()
    watek.wait()


def _ekran(qtbot, cfg, watek, srodowisko: str = "test") -> EkranFakturyKorekty:
    # Środowisko tylko w sesji: wybór nie trafia do QSettings i nie przecieka do innych testów.
    stan = StanAplikacji(
        rok_domyslny=2026, srodowisko_domyslne="test", entity_id=_NIP, srodowisko_tylko_w_sesji=True
    )
    stan.ksef_srodowisko = srodowisko
    ekran = EkranFakturyKorekty(cfg, watek, stan)
    qtbot.addWidget(ekran)
    return ekran


def _wypelnij(ekran: EkranFakturyKorekty) -> None:
    ekran._numer.setText("FV/2026/2")
    ekran._przyczyna.setText("Błędna cena na fakturze pierwotnej")
    ekran._data_wystawienia.setText("2026-10-19")
    ekran._pozycje.setPlainText("1:900,00")


def _wybierz_typ(ekran: EkranFakturyKorekty, typ: int) -> None:
    ekran._typ.setCurrentIndex(ekran._typ.findData(typ))


def _wystawienie(**zmiany: object) -> SimpleNamespace:
    pola: dict[str, object] = {
        "numer": "FK/2026/1",
        "status": "przyjeta",
        "nr_ksef": "TEST-KSEF-0001",
        "ostrzezenia_bialej_listy": [],
        "ostrzezenia_bezpieczenstwa": [],
        "ostrzezenia_vat_ue": [],
        "ostrzezenia_terminu": [],
        "ostrzezenie_pliku_upo": None,
    }
    pola.update(zmiany)
    return SimpleNamespace(**pola)


def _wynik(
    wystawienie: SimpleNamespace | None = None,
    ostrzezenie_zapisu: str | None = None,
    nie_dokonczono: str | None = None,
):
    return WynikWystawieniaIZaksiegowania(
        wystawienie=wystawienie or _wystawienie(),
        dane=None,
        sciezka_pdf=None,
        kpir_wpis_id=None,
        rejestr_vat_id=None,
        eksport=[],
        ostrzezenie_zapisu=ostrzezenie_zapisu,
        nie_dokonczono=nie_dokonczono,
    )


def test_potwierdzony_przycisk_zleca_korekte_adapterem_z_napisami(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    cfg, watek = watek_gotowy
    # „prod” to środowisko z dialogu, inne niż domyślne z configu („test”).
    ekran = _ekran(qtbot, cfg, watek, srodowisko="prod")
    _wypelnij(ekran)

    wolania: list[dict] = []

    def _przechwyc(*args, **kwargs):
        wolania.append(kwargs)
        return _wynik()

    monkeypatch.setattr(polecenia, "koryguj_fakture_z_formularza", _przechwyc)
    monkeypatch.setattr(ekran_modul, "potwierdz_nieodwracalne", lambda *a, **k: True)

    _wybierz_typ(ekran, 1)
    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_KORYGUJ, timeout=5000):
        ekran._przycisk_koryguj.click()

    assert len(wolania) == 1
    assert wolania[0]["numer_korygowanej"] == "FV/2026/2"
    assert wolania[0]["pozycje"] == ["1:900,00"]
    assert wolania[0]["typ_korekty"] == 1
    assert wolania[0]["przyczyna"] == "Błędna cena na fakturze pierwotnej"
    assert wolania[0]["data_wystawienia"] == "2026-10-19"
    assert wolania[0]["kwota_zaplaty"] is None
    assert wolania[0]["termin"] is None
    # Korekta idzie do środowiska wybranego w oknie, nie do tego z configu (nieodwracalna wysyłka).
    assert wolania[0]["srodowisko"] == "prod"


@pytest.mark.parametrize(
    "przyczyna_od_wystawienia, data_przyczyny, oczekiwana_przyczyna, oczekiwana_data",
    [("nie", "2026-10-15", False, "2026-10-15"), ("", "", None, None)],
)
def test_przyczyna_od_wystawienia_i_data_przyczyny_trafiaja_do_adaptera(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch,
    przyczyna_od_wystawienia, data_przyczyny, oczekiwana_przyczyna, oczekiwana_data,
):
    """Wybór „nie” w pytaniu o przyczynę od wystawienia i data, w której przyczyna powstała, idą z okna do adaptera:
    „nie” jako False, a pusty wybór i pusta data jako None (okno zamienia pusty napis na None)."""
    cfg, watek = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek, srodowisko="prod")
    _wypelnij(ekran)
    ekran._przyczyna_od_wystawienia.setCurrentIndex(ekran._przyczyna_od_wystawienia.findData(przyczyna_od_wystawienia))
    ekran._data_przyczyny.setText(data_przyczyny)

    wolania: list[dict] = []

    def _przechwyc(*args, **kwargs):
        wolania.append(kwargs)
        return _wynik()

    monkeypatch.setattr(polecenia, "koryguj_fakture_z_formularza", _przechwyc)
    monkeypatch.setattr(ekran_modul, "potwierdz_nieodwracalne", lambda *a, **k: True)

    _wybierz_typ(ekran, 2)
    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_KORYGUJ, timeout=5000):
        ekran._przycisk_koryguj.click()

    assert len(wolania) == 1
    assert wolania[0]["przyczyna_od_wystawienia"] is oczekiwana_przyczyna
    assert wolania[0]["data_przyczyny"] == oczekiwana_data


def test_anulowane_potwierdzenie_nie_zleca_korekty(qtbot, watek_gotowy, monkeypatch):
    cfg, watek = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek)
    _wypelnij(ekran)

    wolania: list[dict] = []
    monkeypatch.setattr(polecenia, "koryguj_fakture_z_formularza", lambda *a, **k: wolania.append(k))
    monkeypatch.setattr(ekran_modul, "potwierdz_nieodwracalne", lambda *a, **k: False)

    _wybierz_typ(ekran, 1)
    ekran._przycisk_koryguj.click()

    assert wolania == []
    assert ekran._przycisk_koryguj.isEnabled() is True


def test_bez_wyboru_typu_korekty_nie_zleca_i_mowi_co_zrobic(qtbot, watek_gotowy, monkeypatch):
    # Typ korekty przesuwa skutek w VAT i PIT, więc program go nie zgaduje (reguła 5).
    cfg, watek = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek)
    _wypelnij(ekran)

    wolania: list[dict] = []
    monkeypatch.setattr(polecenia, "koryguj_fakture_z_formularza", lambda *a, **k: wolania.append(k))
    monkeypatch.setattr(ekran_modul, "potwierdz_nieodwracalne", lambda *a, **k: True)

    ekran._przycisk_koryguj.click()

    assert wolania == []
    assert "typ korekty" in ekran._komunikat.text()


def test_korekta_z_okna_zdalnego_idzie_jako_potwierdzona(qtbot, watek_gotowy, monkeypatch):
    cfg, watek = watek_gotowy
    monkeypatch.setattr(watek, "tryb_zdalny", True)
    ekran = _ekran(qtbot, cfg, watek)
    _wypelnij(ekran)
    _wybierz_typ(ekran, 1)

    wyslane: list = []
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda _watek, _id, polecenie, **_: wyslane.append(polecenie))
    monkeypatch.setattr(ekran_modul, "potwierdz_nieodwracalne", lambda *a, **k: True)

    ekran._przycisk_koryguj.click()

    assert len(wyslane) == 1
    assert isinstance(wyslane[0], Potwierdzone)
    assert wyslane[0].polecenie is polecenia.koryguj_fakture_z_formularza


def test_przycisk_po_zapisie_z_zastrzezeniem_wraca_dopiero_po_zmianie_numeru(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Korekta FV/2026/2 przyjęta w KSeF, a eksport się nie udał (`nie_dokonczono`). Przycisk stoi dla tej
    faktury. Wskazanie innej faktury go odblokowuje, a powrót do FV/2026/2 znowu blokuje, bo ponowna korekta tej samej
    dawałaby duplikat. Wcześniej przycisk zostawał wyłączony dla każdej faktury, aż do restartu okna."""
    cfg, watek = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek, srodowisko="prod")
    _wypelnij(ekran)
    _wybierz_typ(ekran, 1)
    monkeypatch.setattr(ekran_modul, "potwierdz_nieodwracalne", lambda *a, **k: True)
    wynik = WynikWystawieniaIZaksiegowania(
        wystawienie=_wystawienie(),
        dane=None,
        sciezka_pdf=None,
        kpir_wpis_id=None,
        rejestr_vat_id=None,
        eksport=[],
        ostrzezenie_zapisu=None,
        nie_dokonczono="Eksport PDF nie powiódł się.",
    )
    monkeypatch.setattr(polecenia, "koryguj_fakture_z_formularza", lambda *a, **k: wynik)

    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_KORYGUJ, timeout=5000):
        ekran._przycisk_koryguj.click()
    qtbot.waitUntil(lambda: "Korekta jest w KSeF" in ekran._komunikat.text(), timeout=5000)

    assert ekran._przycisk_koryguj.isEnabled() is False
    ekran._numer.setText("FV/2026/3")
    assert ekran._przycisk_koryguj.isEnabled() is True
    ekran._numer.setText("FV/2026/2")
    assert ekran._przycisk_koryguj.isEnabled() is False


def test_wynik_nierozstrzygniety_korekty_zostawia_przycisk_wylaczony(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Okno zdalne: po `WynikNierozstrzygniety` korekta mogła dojść do KSeF, więc przycisk zostaje wyłączony dla
    tej faktury, jak w kreatorze faktury. Wcześniej błąd włączał go bez względu na wynik."""
    cfg, watek = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek, srodowisko="prod")
    _wypelnij(ekran)
    _wybierz_typ(ekran, 1)
    monkeypatch.setattr(ekran_modul, "potwierdz_nieodwracalne", lambda *a, **k: True)

    def _brak_odpowiedzi(*args, **kwargs):
        raise WynikNierozstrzygniety("Brak odpowiedzi serwera.", command_id="cmd-1", podmiot=_NIP, nazwa="korekta")

    monkeypatch.setattr(polecenia, "koryguj_fakture_z_formularza", _brak_odpowiedzi)

    ekran._przycisk_koryguj.click()
    qtbot.waitUntil(lambda: "NIE WIADOMO" in ekran._komunikat.text(), timeout=5000)

    assert ekran._przycisk_koryguj.isEnabled() is False
    ekran._numer.setText("FV/2026/3")
    assert ekran._przycisk_koryguj.isEnabled() is True


def test_zmiana_podmiotu_w_trakcie_wysylki_zostawia_blokade_tylko_dla_tej_faktury(qtbot, watek_gotowy):
    """Wynik zlecenia opuszczonego podmiotu nie wraca na ekran. Przycisk nie może czekać na niego bez końca,
    ale faktura, której korekta mogła dojść do KSeF, zostaje zablokowana."""
    cfg, watek = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek)
    ekran._numer.setText("FV/2026/2")
    ekran._numer_w_locie = "FV/2026/2"
    ekran._przycisk_koryguj.setEnabled(False)

    ekran._podmiot_zmieniony("podmiot-drugi")

    assert ekran._przycisk_koryguj.isEnabled() is False
    ekran._numer.setText("FV/2026/3")
    assert ekran._przycisk_koryguj.isEnabled() is True


def test_wynik_obcego_polecenia_nie_zmienia_ekranu(qtbot, watek_gotowy):
    cfg, watek = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek)
    ekran._przycisk_koryguj.setEnabled(False)

    watek.wynik_gotowy.emit("obce_polecenie", _wynik())

    assert ekran._komunikat.text() == ""
    assert ekran._przycisk_koryguj.isEnabled() is False


def test_wynik_korekty_pokazuje_numer_status_nr_ksef_i_ostrzezenia(qtbot, watek_gotowy, monkeypatch):
    cfg, watek = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek)
    okna: list[tuple[str, str]] = []
    monkeypatch.setattr(
        ekran_modul,
        "QMessageBox",
        SimpleNamespace(warning=lambda _rodzic, tytul, tresc: okna.append((tytul, tresc))),
    )

    watek.wynik_gotowy.emit(
        ekran_modul._POL_KORYGUJ,
        _wynik(
            _wystawienie(ostrzezenia_bialej_listy=["Kontrahent nie jest czynnym podatnikiem VAT."]),
            ostrzezenie_zapisu="Przychód z 19.10.2026 zapisany po terminie.",
        ),
    )

    assert "FK/2026/1" in ekran._komunikat.text()
    assert "status: przyjeta" in ekran._komunikat.text()
    assert "Numer KSeF: TEST-KSEF-0001." in ekran._komunikat.text()
    assert okna == [
        (
            "Korekta wystawiona: ostrzeżenia",
            "Kontrahent nie jest czynnym podatnikiem VAT.\n\nPrzychód z 19.10.2026 zapisany po terminie.",
        )
    ]

    watek.wynik_gotowy.emit(
        ekran_modul._POL_KORYGUJ,
        _wynik(_wystawienie(status="wyslana", nr_ksef=None)),
    )

    assert "jeszcze nie potwierdził" in ekran._komunikat.text()
    assert len(okna) == 1


def test_zapis_niepelny_po_wysylce_blokuje_ponowne_wyslanie(qtbot, watek_gotowy, monkeypatch):
    # Korekta przyjęta w KSeF, a zapis niepełny: przycisk ma zostać wyłączony, bo drugie wysłanie to duplikat.
    # Przed wynikiem przycisk jest włączony (domyślny stan), więc test sprawdza zmianę, nie stan startowy.
    cfg, watek = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek)
    okna: list[tuple[str, str]] = []
    monkeypatch.setattr(
        ekran_modul,
        "QMessageBox",
        SimpleNamespace(warning=lambda _rodzic, tytul, tresc: okna.append((tytul, tresc))),
    )
    assert ekran._przycisk_koryguj.isEnabled() is True
    # Stan po wysłaniu korekty FV/2026/2: blokada dotyczy numeru, który poszedł do KSeF.
    ekran._numer.setText("FV/2026/2")
    ekran._numer_w_locie = "FV/2026/2"

    watek.wynik_gotowy.emit(
        ekran_modul._POL_KORYGUJ,
        _wynik(nie_dokonczono="Rejestr VAT zapisany, PDF korekty nie powstał."),
    )

    assert ekran._przycisk_koryguj.isEnabled() is False
    assert "Nie wysyłaj jej ponownie." in ekran._komunikat.text()
    assert okna == [
        (
            "Korekta w KSeF: zapis niedokończony",
            "Rejestr VAT zapisany, PDF korekty nie powstał.",
        )
    ]


def test_udana_korekta_innej_faktury_nie_zdejmuje_blokady_z_poprzedniej(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Korekta FV/2026/2 jest w KSeF z niepełnym zapisem, a potem korekta FV/2026/3 udaje się w całości. Powrót do
    FV/2026/2 dalej blokuje przycisk, bo jej druga korekta byłaby duplikatem."""
    cfg, watek = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek, srodowisko="prod")
    _wypelnij(ekran)
    _wybierz_typ(ekran, 1)
    monkeypatch.setattr(ekran_modul, "potwierdz_nieodwracalne", lambda *a, **k: True)
    monkeypatch.setattr(ekran_modul, "QMessageBox", SimpleNamespace(warning=lambda *a: None))
    wyniki = [_wynik(nie_dokonczono="Eksport PDF nie powiódł się."), _wynik(_wystawienie(numer="FK/2026/2"))]
    monkeypatch.setattr(polecenia, "koryguj_fakture_z_formularza", lambda *a, **k: wyniki.pop(0))

    ekran._przycisk_koryguj.click()
    qtbot.waitUntil(lambda: "Korekta jest w KSeF" in ekran._komunikat.text(), timeout=5000)
    ekran._numer.setText("FV/2026/3")
    ekran._przycisk_koryguj.click()
    qtbot.waitUntil(lambda: "FK/2026/2" in ekran._komunikat.text(), timeout=5000)

    assert ekran._przycisk_koryguj.isEnabled() is True
    ekran._numer.setText("FV/2026/2")
    assert ekran._przycisk_koryguj.isEnabled() is False


def test_wynik_korekty_pokazuje_ostrzezenie_pliku_upo(qtbot, watek_gotowy, monkeypatch):
    """Korekta przyjęta w KSeF, a zapis UPO nie wyszedł. Okno ma to pokazać jak kreator FV i CLI. Przed
    poprawką lista ostrzeżeń okna tego pola nie miała, więc „Korekta wystawiona” nie mówiła o UPO."""
    cfg, watek = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek)
    okna: list[tuple[str, str]] = []
    monkeypatch.setattr(
        ekran_modul,
        "QMessageBox",
        SimpleNamespace(warning=lambda _rodzic, tytul, tresc: okna.append((tytul, tresc))),
    )

    watek.wynik_gotowy.emit(
        ekran_modul._POL_KORYGUJ,
        _wynik(_wystawienie(ostrzezenie_pliku_upo="Brak miejsca na dysku.")),
    )

    assert okna == [
        (
            "Korekta wystawiona: ostrzeżenia",
            "Plik UPO nie zapisany (wystawienie zostaje): Brak miejsca na dysku.",
        )
    ]


def test_placeholder_terminu_mowi_kiedy_termin_jest_wymagany(qtbot, watek_gotowy):
    """Termin korekty w oknie: w księgach spółki przy FV i ROZ, a przy art. 19a ust. 5 pkt 4 także w JDG
    (ten sam warunek co w `_polecenie_faktury_koryguj` i w `ksiegi_dokumenty`)."""
    cfg, watek = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek)
    assert ekran._termin.placeholderText() == (
        "RRRR-MM-DD (FV i ROZ w księgach spółki; FV i ROZ z art. 19a także w JDG)"
    )
