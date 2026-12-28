"""Okno w trybie zdalnym jako całość: stopka pulpitu mówi o kopii z serwera,
a start bez sieci daje jeden komunikat (pasek kopii) zamiast okna błędu z
każdego ekranu, który czyta dane serwera.

Serwerem jest baza testu za udawanym łączem (`tests/udawane_lacze_zdalne.py`),
okno to prawdziwe `OknoGlowne` na `WatekZdalnyTestowy`. Tryb lokalny ekranu
sprawdza ten sam widżet bez stanu kopii."""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import tomlkit

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtWidgets import QMessageBox, QWidget

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import styl
from eliczydlo.gui.okno_glowne import _POL_AKTUALIZACJA_KOPIA, OknoGlowne
from eliczydlo.gui.przelaczanie import PrzelacznikPodmiotu
from eliczydlo.gui.screens import pulpit as pulpit_modul
from eliczydlo.gui.screens.historia import EkranHistoria
from eliczydlo.gui.screens.pulpit import EkranPulpit
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.stan_kopii import StanKopii
from eliczydlo.uslugi.aktualizacje import WynikSprawdzenia
from eliczydlo.klienci.zdalny_klient import OdmowaSerweraError
from eliczydlo.kpir.stan import StanKsiegi
from eliczydlo.podatki.momenty import czas_w_polsce
from eliczydlo.uslugi.pulpit import DanePulpitu
from tests.conftest import NIP_TESTOWY, NIP_TESTOWY_SPOLKA, oznacz_podmiot, oznacz_profil_vat
from tests.udawane_lacze_zdalne import WatekZdalnyTestowy

ROK = 2026


def _cfg(tmp_path: Path, forma_prawna: str = "jdg", nip: str = NIP_TESTOWY) -> Konfiguracja:
    dane = {
        "baza": {"migracja_przy_starcie": True},
        "harmonogram": {"system": "schtasks"},
        "firma": {"nazwa": "Testowa Firma", "nip": nip, "forma_prawna": forma_prawna},
        "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
        "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 13)},
        "sciezki": {"eksport": "eksport", "biezace": "biezace", "baza_danych": "test.db"},
        "ksef": {"srodowisko_domyslne": "test"},
        "podatki": {},
        "jpk": {},
        "backup": {"zrzuty_katalog_lokalny": "dane/backup"},
    }
    # Program nie startuje bez `config.toml` na dysku (`aplikacja.py` czyta go pierwszy), więc scena zapisuje ten
    # sam plik. Bez niego ekran firmy przy otwarciu okna zgłasza „konfiguracja.nieczytelny”.
    (tmp_path / "config.toml").write_text(tomlkit.dumps(dane), encoding="utf-8")
    return Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane)


class Serwer:
    """Baza testu jako serwer; każdy `uruchom` to nowy start okna na tej
    samej kopii, jak kolejne uruchomienia programu na laptopie."""

    def __init__(self, qtbot: Any, tmp_path: Path, forma_prawna: str = "jdg", nip: str = NIP_TESTOWY) -> None:
        self.qtbot = qtbot
        self.cfg = _cfg(tmp_path, forma_prawna, nip)
        self.sciezka_bazy = tmp_path / "test.db"
        conn = db.polacz(self.sciezka_bazy)
        db.migruj(conn)
        oznacz_podmiot(conn, nip=nip)
        conn.close()
        self.watki: list[WatekZdalnyTestowy] = []

    def uruchom(self, *, rozlaczone: bool = False) -> WatekZdalnyTestowy:
        watek = WatekZdalnyTestowy(self.cfg, self.sciezka_bazy)
        watek.lacze.rozlaczone = rozlaczone
        self.watki.append(watek)
        with self.qtbot.waitSignal(watek.gotowy, timeout=60000):
            watek.start()
        return watek

    def okno(self, watek: WatekZdalnyTestowy) -> OknoGlowne:
        stan = StanAplikacji(srodowisko_domyslne="test")
        okno = OknoGlowne(watek.cfg_okna, watek, stan)
        self.qtbot.addWidget(okno)
        # Rok przypięty w teście, żeby nie zależał od zegara maszyny (od 1.02.2027 okno idzie za nim).
        okno._zmien_okres("2026-12")
        return okno

    def zatrzymaj(self, watek: WatekZdalnyTestowy) -> None:
        watek.zatrzymaj()
        watek.wait(30000)
        self.watki.remove(watek)


@pytest.fixture
def serwer(qtbot, tmp_path):
    s = Serwer(qtbot, tmp_path)
    yield s
    for watek in list(s.watki):
        s.zatrzymaj(watek)


@pytest.fixture
def serwer_spolki(qtbot, tmp_path):
    s = Serwer(qtbot, tmp_path, forma_prawna="sp_zoo", nip=NIP_TESTOWY_SPOLKA)
    yield s
    for watek in list(s.watki):
        s.zatrzymaj(watek)


def _dane_pulpitu() -> DanePulpitu:
    return DanePulpitu(
        rok=ROK,
        stan=StanKsiegi(rok=ROK, remanent_istnieje=True, miesiace=()),
        terminy=(),
        miesiace_bez_wpisow=(),
        blokady=(),
        automat_pobierania=None,
        rodzaj_ksiegi="kpir",
    )


def _godzina(chwila: datetime) -> str:
    # Czas polski, tak jak stopka i pigułka programu, a nie strefa maszyny, na której biegnie test.
    return czas_w_polsce(chwila.isoformat()).strftime("%H:%M")


def _czas_kopii(chwila: datetime) -> str:
    """Godzina kopii w napisie: HH:MM, a gdy kopia jest z innego dnia lokalnego
    niż chwila odczytu, dopisek „dd.mm” (`stan_kopii._chwila`). Regułę dnia
    pinują testy `test_gui_stan_kopii.py` na stałym czasie. Tu kopia z serwera
    ma czas realny, więc bieg przechodzący północ zmieniłby tylko ten dopisek."""
    return r"(?:\d{2}\.\d{2} )?" + re.escape(_godzina(chwila))


# 12:00 UTC to 13:00 czasu polskiego: kopia sprzed 3 minut jest tego samego dnia polskiego, więc napis stopki
# nie zależy od godziny biegu testu ani od strefy maszyny.
_TERAZ_PULPITU = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


@pytest.fixture
def staly_zegar_pulpitu(monkeypatch):
    class _StalyZegar(datetime):
        @classmethod
        def now(cls, tz=None):
            return _TERAZ_PULPITU.astimezone(tz)

    monkeypatch.setattr(pulpit_modul, "datetime", _StalyZegar)


# --- stopka pulpitu ----------------------------------------------------------


def test_stopka_pulpitu_na_lokalnej_bazie_mowi_o_lokalnej_bazie(qtbot):
    ekran = EkranPulpit()
    qtbot.addWidget(ekran)
    assert ekran._etykieta_zrodla.text() == "Źródło: lokalna baza programu. Ładowanie…"
    ekran.pokaz_dane(_dane_pulpitu())
    assert ekran._etykieta_zrodla.text() == (
        "Źródło: lokalna baza programu, rok 2026. Bez odpytywania KSeF, e-US ani białej listy."
    )


def test_stopka_pulpitu_z_kopia_serwera_idzie_za_stanem_kopii(qtbot, staly_zegar_pulpitu):
    ekran = EkranPulpit()
    qtbot.addWidget(ekran)
    pobrano = _TERAZ_PULPITU - timedelta(minutes=3)
    ekran.ustaw_stan_kopii(StanKopii(pobrano=pobrano))
    assert ekran._etykieta_zrodla.text() == f"Źródło: kopia ksiąg z serwera z {_godzina(pobrano)}. Ładowanie…"
    ekran.pokaz_dane(_dane_pulpitu())
    assert ekran._etykieta_zrodla.text() == (
        f"Źródło: kopia ksiąg z serwera z {_godzina(pobrano)}, rok 2026. "
        "Bez odpytywania KSeF, e-US ani białej listy."
    )
    # Zmiana stanu kopii bez nowych danych pulpitu też zmienia stopkę.
    ekran.ustaw_stan_kopii(StanKopii(pobrano=pobrano, bez_polaczenia=True))
    assert ", bez połączenia, tylko do odczytu, rok 2026." in ekran._etykieta_zrodla.text()
    assert "lokalna baza" not in ekran._etykieta_zrodla.text()


def test_stopka_pulpitu_po_bledzie_nie_jest_nadpisywana_stanem_kopii(qtbot):
    ekran = EkranPulpit()
    qtbot.addWidget(ekran)
    ekran.pokaz_dane(_dane_pulpitu())
    ekran.pokaz_blad(RuntimeError("odczyt padł"))
    ekran.ustaw_stan_kopii(StanKopii(pobrano=datetime.now(UTC)))
    assert ekran._etykieta_zrodla.text() == "Nie udało się wczytać danych (RuntimeError)."
    ekran.pokaz_dane(_dane_pulpitu())
    assert ekran._etykieta_zrodla.text().startswith("Źródło: kopia ksiąg z serwera z ")
    # Po nowych danych stopka znowu idzie za stanem kopii.
    ekran.ustaw_stan_kopii(StanKopii(pobrano=datetime.now(UTC), bez_polaczenia=True))
    assert ", bez połączenia, tylko do odczytu, rok 2026." in ekran._etykieta_zrodla.text()


def test_okno_zdalne_pokazuje_w_stopce_pulpitu_kopie_z_serwera_jak_pasek(serwer: Serwer):
    watek = serwer.uruchom()
    okno = serwer.okno(watek)
    etykieta = okno._ekran_pulpit._etykieta_zrodla
    serwer.qtbot.waitUntil(lambda: "rok 2026" in etykieta.text(), timeout=60000)
    pobrano = watek.aktualny_stan_kopii.pobrano
    assert pobrano is not None
    assert re.match(rf"Źródło: kopia ksiąg z serwera z {_czas_kopii(pobrano)}, rok 2026\.", etykieta.text())
    assert re.search(rf"Kopia z {_czas_kopii(pobrano)}", okno.tekst_kopii())
    # Zerwane połączenie przy „Odśwież kopię”: pasek i stopka mówią to samo.
    watek.lacze.rozlaczone = True
    okno.odswiez_kopie_z_pasa()
    serwer.qtbot.waitUntil(lambda: "Bez połączenia" in okno.tekst_kopii(), timeout=60000)
    assert ", bez połączenia, tylko do odczytu, rok 2026." in etykieta.text()


def test_stopka_okna_zdalnego_datuje_dane_chwila_kopii_a_nie_odczytu(serwer: Serwer):
    """Pulpit w oknie zdalnym czyta kopię ksiąg (`odczyt_lokalny`), więc podpowiedź statusu
    „Dane z …” ma mówić o chwili pobrania kopii. Kopia z 10.12.2026 12:00 czasu lokalnego daje
    „Dane z 10.12.2026, 12:00” (data i godzina). Bez poprawki pokazałaby dzisiejszą datę.
    Kopia to 11:00 UTC, czyli 12:00 czasu polskiego (zima, +1 h), więc wynik nie zależy od strefy maszyny.
    """
    watek = serwer.uruchom()
    watek._stan_kopii = StanKopii(pobrano=datetime(2026, 12, 10, 11, 0, tzinfo=UTC))
    okno = serwer.okno(watek)
    etykieta = okno._ekran_pulpit._etykieta_zrodla
    serwer.qtbot.waitUntil(lambda: "rok 2026" in etykieta.text(), timeout=60000)
    # Po odczycie pasek pokazuje komunikat „gotowe" (podpowiedź = jego treść) przez 3 s, potem wraca data danych.
    serwer.qtbot.waitUntil(lambda: okno._naglowek.status.toolTip() == "Dane z 10.12.2026, 12:00", timeout=10000)
    assert okno._naglowek.status.toolTip() == "Dane z 10.12.2026, 12:00"


def test_odswiezenie_zdalnego_okna_zeruje_date_danych(serwer: Serwer):
    """Data danych zdalnego Pulpitu zostaje zdjęta zaraz po zleceniu odświeżenia,
    zanim wróci wątek: nie może opisywać danych, których okno już nie pokazuje."""
    watek = serwer.uruchom()
    okno = serwer.okno(watek)
    etykieta = okno._ekran_pulpit._etykieta_zrodla
    serwer.qtbot.waitUntil(lambda: "rok 2026" in etykieta.text(), timeout=60000)
    assert okno._chwila_pulpitu is not None
    okno._odswiez_dane()
    assert okno._chwila_pulpitu is None


def test_okno_zdalne_bez_sieci_mowi_w_stopce_o_trybie_tylko_do_odczytu(serwer: Serwer):
    serwer.zatrzymaj(serwer.uruchom())
    watek = serwer.uruchom(rozlaczone=True)
    okno = serwer.okno(watek)
    etykieta = okno._ekran_pulpit._etykieta_zrodla
    serwer.qtbot.waitUntil(lambda: "rok 2026" in etykieta.text(), timeout=60000)
    assert ", bez połączenia, tylko do odczytu, rok 2026." in etykieta.text()
    assert "Bez połączenia, tylko do odczytu" in okno.tekst_kopii()


def test_okno_bez_sieci_nie_rosnie_ponad_ekran(serwer: Serwer, qapp):
    # 928 px to miejsce na ekran w oknie 1180 px (jak w `test_gui_rozmiar_okna.py`). Komunikaty o braku połączenia są
    # dłuższe niż zwykłe napisy: jeden bez zawijania rozpychał okno do 1518 px.
    qapp.setStyleSheet(styl.arkusz())
    try:
        serwer.zatrzymaj(serwer.uruchom())
        okno = serwer.okno(serwer.uruchom(rozlaczone=True))
        okno.resize(1180, 820)
        okno.show()
        etykieta = okno._ekran_pulpit._etykieta_zrodla
        serwer.qtbot.waitUntil(lambda: "rok 2026" in etykieta.text(), timeout=60000)
        serwer.qtbot.wait(1500)
        szerokie = [
            f"{klucz}: {okno._stos_ekranow.widget(numer).minimumSizeHint().width()} px"
            for klucz, numer in okno._numer_ekranu.items()
            if okno._stos_ekranow.widget(numer).minimumSizeHint().width() > 928
        ]
        winne = [
            f"{type(w).__name__} {w.minimumSizeHint().width()} px {str(getattr(w, 'text', str)())[:90]!r}"
            for w in okno.findChildren(QWidget)
            if w.minimumSizeHint().width() > 928
        ]
        assert (okno.width(), szerokie) == (1180, []), "\n".join(winne)
    finally:
        qapp.setStyleSheet("")


@pytest.mark.parametrize("rozlaczone", [False, True])
def test_okno_z_przelacznika_ma_1180_na_820_z_wpisami_w_dzienniku(serwer: Serwer, qapp, tmp_path, rozlaczone: bool):
    # Droga startu jak w programie: `PrzelacznikPodmiotu`, a bez sieci także przypięte ostrzeżenie o liście podmiotów.
    # Listy filtrów Historii biorą pozycje z dziennika, więc na pustej bazie szerokość okna niczego nie dowodzi.
    conn = db.polacz(serwer.sciezka_bazy)
    for operacja in ("zdalne.rezerwacja", "zdalne.zakonczenie", "zaksiegowanie_faktury_rozliczeniowej.nieudana"):
        conn.execute(
            "INSERT INTO dziennik_zdarzen (ts, operacja, encja, source, reason) VALUES (?, ?, ?, ?, ?)",
            ("2026-08-01T11:00:00.000Z", operacja, "faktura_zaliczkowa_rozliczenie_pozycja", "gui", "test"),
        )
    conn.commit()
    conn.close()
    qapp.setStyleSheet(styl.arkusz())
    try:
        if rozlaczone:
            serwer.zatrzymaj(serwer.uruchom())
        watek = serwer.uruchom(rozlaczone=rozlaczone)
        przelacznik = PrzelacznikPodmiotu(serwer.cfg, watek, rejestr=tmp_path / "podmioty.toml")
        okno = przelacznik.zbuduj_okno()
        serwer.qtbot.addWidget(okno)
        okno.resize(1180, 820)
        okno.show()
        historia = okno.findChild(EkranHistoria)
        assert historia is not None
        for numer in range(okno._nawigacja.count()):
            pozycja = okno._nawigacja.item(numer)
            if pozycja is not None and pozycja.text() == "Historia":
                okno._nawigacja.setCurrentRow(numer)
        serwer.qtbot.waitUntil(
            lambda: historia._filtr_operacja.findData("zdalne.rezerwacja") >= 0, timeout=60000
        )
        serwer.qtbot.wait(500)
        minima = {
            klucz: okno._stos_ekranow.widget(numer).minimumSizeHint().toTuple()
            for klucz, numer in okno._numer_ekranu.items()
        }
        najwieksze = sorted(minima.items(), key=lambda para: para[1], reverse=True)[:3]
        assert (okno.width(), okno.height()) == (1180, 820), najwieksze
    finally:
        qapp.setStyleSheet("")


# --- start bez sieci -----------------------------------------------------------


def _ekrany_serwera(okno: OknoGlowne) -> tuple[Any, ...]:
    """Ekrany odświeżane przy starcie okna, które czytają dane serwera."""
    return (okno._ekran_centrum_podmioty, okno._ekran_centrum_ustawienia_firmy, okno._ekran_centrum_backup)


def _licz_proby_lacza(watek: WatekZdalnyTestowy) -> list[str]:
    """Nazwy poleceń, z którymi okno próbowało połączyć się z serwerem."""
    proby: list[str] = []
    wykonaj = watek.lacze.wykonaj

    def _licz(podmiot: str, nazwa: str, *args: Any, **kwargs: Any) -> Any:
        proby.append(nazwa)
        return wykonaj(podmiot, nazwa, *args, **kwargs)

    watek.lacze.wykonaj = _licz  # type: ignore[method-assign]
    return proby


def _czekaj_na_dane_startowe(serwer: Serwer, okno: OknoGlowne) -> None:
    """Wszystkie odczyty serwera ze startu okna wróciły, także Skrzynki pracy (test zmienia
    łącze dopiero po nich, żeby żaden nie trafił na zmienione łącze)."""
    serwer.qtbot.waitUntil(
        lambda: okno._ekran_centrum_podmioty._tabela.rowCount() == 1
        and okno._ekran_centrum_ustawienia_firmy._dane_biezace is not None
        and okno._ekran_centrum_backup._stan_biezacy is not None
        and not okno._ekran_skrzynka._zajety,
        timeout=60000,
    )


def test_start_bez_sieci_nie_pokazuje_okien_bledu_a_ekrany_serwera_mowia_ze_wymagaja_polaczenia(
    serwer: Serwer, zapadka_okien_bledu
):
    serwer.zatrzymaj(serwer.uruchom())
    watek = serwer.uruchom(rozlaczone=True)
    proby = _licz_proby_lacza(watek)
    okno = serwer.okno(watek)
    serwer.qtbot.waitUntil(
        lambda: all(not e._banner_polaczenia.isHidden() for e in _ekrany_serwera(okno)), timeout=60000
    )
    serwer.qtbot.waitUntil(lambda: "rok 2026" in okno._ekran_pulpit._etykieta_zrodla.text(), timeout=60000)
    # Jeden komunikat o braku połączenia: pasek kopii; żadnego okna błędu.
    assert list(zapadka_okien_bledu) == [] and zapadka_okien_bledu.statyczne == []
    assert "Bez połączenia, tylko do odczytu" in okno.tekst_kopii()
    for ekran in _ekrany_serwera(okno):
        assert ekran._banner_polaczenia._tytul.text() == "Wymaga połączenia z serwerem"
        assert "Odśwież kopię" in ekran._banner_polaczenia.tresc()
    # Okno wie, że serwera nie ma: ekrany nie łączą się z nim osobno.
    assert proby == []

    # Diagnostyka (wczytywana na żądanie) też pokazuje stan, nie okno błędu.
    diagnostyka = okno._ekran_centrum_diagnostyka
    assert diagnostyka._banner_polaczenia.isHidden()
    diagnostyka.odswiez()
    serwer.qtbot.waitUntil(lambda: not diagnostyka._banner_polaczenia.isHidden(), timeout=60000)
    assert list(zapadka_okien_bledu) == [] and proby == []

    # Zapis kliknięty bez połączenia nadal kończy się oknem błędu (czynność użytkownika).
    okno._ekran_centrum_backup._przycisk_kopia.click()
    serwer.qtbot.waitUntil(lambda: len(zapadka_okien_bledu) == 1, timeout=60000)
    assert zapadka_okien_bledu[0].tytul == "okno.tylko_do_odczytu"


def test_start_bez_sieci_w_bazie_spolki_sekcja_przeksztalcenia_mowi_ze_wymaga_polaczenia(
    serwer_spolki: Serwer, zapadka_okien_bledu
):
    """Skrzynka bazy spółki czyta stan przekształcenia z serwera. Start bez sieci ma dać stan w sekcji,
    a nie okno błędu, także przy kolejnym „Pokaż” (`EkranSkrzynka.odswiez`)."""
    serwer = serwer_spolki
    serwer.zatrzymaj(serwer.uruchom())
    watek = serwer.uruchom(rozlaczone=True)
    proby = _licz_proby_lacza(watek)
    okno = serwer.okno(watek)
    skrzynka = okno._ekran_skrzynka
    sekcja = skrzynka._przeksztalcenie
    serwer.qtbot.waitUntil(lambda: not sekcja._banner_polaczenia.isHidden(), timeout=60000)
    assert "jest na serwerze" in sekcja._opis.text()
    assert not sekcja._przycisk_zapisz.isEnabled()
    assert list(zapadka_okien_bledu) == [] and zapadka_okien_bledu.statyczne == []
    assert proby == []

    skrzynka.odswiez()
    serwer.qtbot.waitUntil(lambda: not skrzynka._zajety, timeout=60000)
    assert not sekcja._banner_polaczenia.isHidden()
    assert list(zapadka_okien_bledu) == [] and zapadka_okien_bledu.statyczne == []


def test_po_odzyskaniu_polaczenia_odswiez_kopie_zdejmuje_stan_bez_polaczenia(serwer: Serwer, zapadka_okien_bledu):
    serwer.zatrzymaj(serwer.uruchom())
    watek = serwer.uruchom(rozlaczone=True)
    okno = serwer.okno(watek)
    serwer.qtbot.waitUntil(
        lambda: all(not e._banner_polaczenia.isHidden() for e in _ekrany_serwera(okno)), timeout=60000
    )
    watek.lacze.rozlaczone = False
    okno.odswiez_kopie_z_pasa()
    serwer.qtbot.waitUntil(
        lambda: all(e._banner_polaczenia.isHidden() for e in _ekrany_serwera(okno)), timeout=60000
    )
    assert okno._ekran_centrum_podmioty._tabela.rowCount() == 1
    assert okno._ekran_centrum_ustawienia_firmy._pole_nip.text() == NIP_TESTOWY
    assert list(zapadka_okien_bledu) == []


def test_zerwanie_polaczenia_w_trakcie_pracy_daje_stan_ekranu_a_nie_okno_bledu(serwer: Serwer, zapadka_okien_bledu):
    watek = serwer.uruchom()
    okno = serwer.okno(watek)
    podmioty = okno._ekran_centrum_podmioty
    _czekaj_na_dane_startowe(serwer, okno)
    assert podmioty._banner_polaczenia.isHidden()
    watek.lacze.rozlaczone = True
    proby = _licz_proby_lacza(watek)
    podmioty._przycisk_odswiez.click()
    serwer.qtbot.waitUntil(lambda: not podmioty._banner_polaczenia.isHidden(), timeout=60000)
    # Pierwszy odczyt po zerwaniu próbuje połączenia; od niego okno wie, że serwera nie ma.
    assert proby == ["pobierz_opis_srodowiska"]
    serwer.qtbot.waitUntil(lambda: "Bez połączenia" in okno.tekst_kopii(), timeout=60000)
    assert list(zapadka_okien_bledu) == []


def test_inna_odmowa_odczytu_serwera_zostaje_oknem_bledu(serwer: Serwer, zapadka_okien_bledu):
    """Stan „wymaga połączenia” jest tylko dla braku połączenia; odmowa
    serwera z innego powodu idzie oknem błędu jak dotąd."""
    watek = serwer.uruchom()
    okno = serwer.okno(watek)
    podmioty = okno._ekran_centrum_podmioty
    _czekaj_na_dane_startowe(serwer, okno)

    def _odmowa(podmiot: str, nazwa: str, *args: Any, **kwargs: Any) -> Any:
        raise OdmowaSerweraError("odmowa_testowa", "Serwer odmówił odczytu w teście.")

    watek.lacze.wykonaj = _odmowa  # type: ignore[method-assign]
    podmioty._przycisk_odswiez.click()
    serwer.qtbot.waitUntil(lambda: len(zapadka_okien_bledu) == 1, timeout=60000)
    assert zapadka_okien_bledu[0].tytul == "OdmowaSerweraError"
    assert podmioty._banner_polaczenia.isHidden()


def test_odmowa_roku_niekompletnego_liczona_z_kopii_pokazuje_sie_pod_danina_bez_okna_bledu(serwer: Serwer, zapadka_okien_bledu):
    """Rok bez remanentu: danina i PIT-11 czytają kopię laptopa (`klienci/zdalne.py`, ODCZYTY_LOKALNE,
    wiersze 115 i 188), więc odmowa `kpir.rok_niekompletny` (`KpirError`) powstaje lokalnie, bez
    łącza i kodeka. Test sprawdza, że ekran PIT-11 pokazuje tę odmowę pod wynikiem daniny
    i nie zgłasza jej oknem błędu. Przejście klasy przez kodek nie jest tu sprawdzane. Ekran czyta dane
    przy pokazaniu, nie przy starcie okna, więc sam start nie zgłasza tej odmowy."""
    watek = serwer.uruchom()
    okno = serwer.okno(watek)
    okno.show()
    assert list(zapadka_okien_bledu) == []
    okno._pokaz_ekran("pit11_danina")
    ekran = okno._ekran_pit11_danina
    serwer.qtbot.waitUntil(lambda: "Danina nie została policzona" in ekran._danina_tresc.text(), timeout=60000)
    assert f"Brak remanentu początkowego dla roku {ROK}." in ekran._danina_tresc.text()
    assert list(zapadka_okien_bledu) == []


def test_skrzynka_bez_sieci_liczy_sie_z_kopii_i_mowi_ze_certyfikat_niesprawdzony(serwer: Serwer, zapadka_okien_bledu):
    """Skrzynka bez połączenia: certyfikat KSeF leży na serwerze, więc pozycje idą z kopii, a pas źródeł
    mówi wprost, że certyfikat nie został sprawdzony. Bez okna błędu i bez stanu 5. Po odzyskaniu połączenia
    („Odśwież kopię”) okno czyta skrzynkę z serwera, więc pas znika.

    Pas znika tylko wtedy, gdy na serwerze liczy się KAŻDE źródło, więc serwer tego testu ma pełny config
    i profil VAT (jak w `test_uslugi_skrzynka.py`). Bez sekcji [sekrety] źródło „Certyfikat KSeF” odmawia
    także po odzyskaniu połączenia i pas zostaje."""
    dane = serwer.cfg.dane_surowe
    serwer.cfg = replace(
        serwer.cfg,
        dane_surowe={
            **dane,
            "podatnik": {**dane["podatnik"], "data_urodzenia": date(1980, 1, 1), "email": "jan@testowy.pl"},
            "podatki": {"kod_urzedu_skarbowego": "2213", "nip_pracodawcow": ["9999999999"]},
            "jpk": {"kwota_przychodu_2024": "1000"},
            "sekrety": {"zrodlo": "dpapi", "katalog": "sekrety"},
        },
    )
    conn = db.polacz(serwer.sciezka_bazy)
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    conn.close()
    serwer.zatrzymaj(serwer.uruchom())
    watek = serwer.uruchom(rozlaczone=True)
    okno = serwer.okno(watek)
    skrzynka = okno._ekran_skrzynka
    serwer.qtbot.waitUntil(lambda: skrzynka._skrzynka is not None and not skrzynka._zajety, timeout=60000)
    assert not skrzynka._pas_zrodel.isHidden()
    assert "Certyfikat KSeF: nie został sprawdzony" in skrzynka._pas_zrodel.text()
    assert list(zapadka_okien_bledu) == []

    watek.lacze.rozlaczone = False
    okno.odswiez_kopie_z_pasa()
    serwer.qtbot.waitUntil(
        lambda: any(w[1] == "pobierz_skrzynke_pracy" for w in watek.lacze.wywolania) and not skrzynka._zajety,
        timeout=60000,
    )
    assert skrzynka._pas_zrodel.isHidden(), skrzynka._pas_zrodel.text()
    assert list(zapadka_okien_bledu) == []


def _komunikaty_kopii_przed_aktualizacja(okno: OknoGlowne, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Atrapa `QMessageBox.information`: zwraca treści komunikatów, a wynik kopii idzie do okna jak z wątku."""
    komunikaty: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "information", lambda _rodzic, _tytul, tekst, *_a, **_k: komunikaty.append(tekst)
    )
    monkeypatch.setattr(okno.kontekst_powloki, "przyjmij", lambda _id: True)
    okno._wynik_gotowy(_POL_AKTUALIZACJA_KOPIA, SimpleNamespace(nazwa_pliku="kopia.db", sha256="ab12"))
    return komunikaty


def test_kopia_przed_aktualizacja_w_oknie_zdalnym_kaze_najpierw_wdrozyc_serwer(serwer, monkeypatch):
    """Po kopii przed aktualizacją okno zdalne mówi, że najpierw trzeba wdrożyć nową wersję na serwerze,
    a nowe okno zainstalować obok starego. Okno lokalne tego zdania nie ma."""
    watek = serwer.uruchom()
    okno = serwer.okno(watek)
    _czekaj_na_dane_startowe(serwer, okno)

    komunikaty = _komunikaty_kopii_przed_aktualizacja(okno, monkeypatch)

    assert len(komunikaty) == 1
    assert "serwer" in komunikaty[0]
    assert "Najpierw wdróż tę wersję na serwerze, a nowe okno zainstaluj obok starego" in komunikaty[0]
    assert komunikaty[0].index("Najpierw") < komunikaty[0].index("Możesz uruchomić instalator")


def test_kopia_przed_aktualizacja_w_oknie_lokalnym_nie_wspomina_serwera(serwer, monkeypatch):
    watek = serwer.uruchom()
    okno = serwer.okno(watek)
    _czekaj_na_dane_startowe(serwer, okno)
    monkeypatch.setattr(okno._watek, "tryb_zdalny", False)

    komunikaty = _komunikaty_kopii_przed_aktualizacja(okno, monkeypatch)

    assert len(komunikaty) == 1
    assert "serwer" not in komunikaty[0]
    assert "Możesz uruchomić instalator nowej wersji." in komunikaty[0]


def _wynik_nowej_wersji() -> WynikSprawdzenia:
    return WynikSprawdzenia(
        lokalna="0.2.0",
        najnowsza="0.3.0",
        nazwa_wydania=None,
        adres="https://example.invalid/wydanie",
        opublikowana=None,
        jest_nowa=True,
        blad=None,
    )


def _tresci_modala_wyniku(okno: OknoGlowne, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Atrapa `QMessageBox.exec`: zapamiętuje treść okna wyniku i zamyka je bez kliknięć."""
    tresci: list[str] = []
    monkeypatch.setattr(QMessageBox, "exec", lambda self: tresci.append(self.text()) or 0)
    return tresci


def test_nowa_wersja_w_oknie_zdalnym_kaze_najpierw_wdrozyc_serwer(serwer, monkeypatch):
    """Okno „Nowa wersja programu” i pasek przy starcie w oknie zdalnym mówią, że po zrobieniu kopii trzeba wdrożyć serwer."""
    watek = serwer.uruchom()
    okno = serwer.okno(watek)
    _czekaj_na_dane_startowe(serwer, okno)
    tresci = _tresci_modala_wyniku(okno, monkeypatch)

    okno._pokaz_wynik_aktualizacji(_wynik_nowej_wersji(), przy_starcie=False)
    okno._pokaz_wynik_aktualizacji(_wynik_nowej_wersji(), przy_starcie=True)

    assert len(tresci) == 1
    assert "Po zrobieniu kopii wdróż tę wersję na serwerze, a nowe okno zainstaluj obok starego (docs/INSTALACJA-SERWERA.md)." in tresci[0]
    assert "Najpierw" not in tresci[0]
    # Pasek skraca napis wielokropkiem; pełny tekst zostaje w `pelny_tekst()`, a to on niesie zdanie.
    assert "Po zrobieniu kopii wdróż tę wersję na serwerze" in okno._naglowek.status.pelny_tekst()


def test_nowa_wersja_w_oknie_lokalnym_nie_wspomina_serwera(serwer, monkeypatch):
    watek = serwer.uruchom()
    okno = serwer.okno(watek)
    _czekaj_na_dane_startowe(serwer, okno)
    monkeypatch.setattr(okno._watek, "tryb_zdalny", False)
    tresci = _tresci_modala_wyniku(okno, monkeypatch)

    okno._pokaz_wynik_aktualizacji(_wynik_nowej_wersji(), przy_starcie=False)
    okno._pokaz_wynik_aktualizacji(_wynik_nowej_wersji(), przy_starcie=True)

    assert len(tresci) == 1
    assert "serwer" not in tresci[0]
    assert "serwer" not in okno._naglowek.status.pelny_tekst()
