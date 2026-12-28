"""Wątek okna na kopii z serwera (`gui.watek_zdalny`) na udawanym łączu.

Serwerem jest baza testowa założona produkcyjną procedurą (`podmiot zaloz`,
NIP fikcyjny z poprawną sumą kontrolną), łączem `UdawaneLacze` z tymi samymi
regułami co wykonawca (listy wywołań, znacznik kopii, potwierdzenie, kodek).
Testy mierzą skutki widoczne dla okna: skąd idzie odczyt, co dociera do
łącza, w jakiej kolejności wracają kopia i wynik, co robi okno bez sieci."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

import functools
import sqlite3
import uuid
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Qt, Slot

from eliczydlo.bledy import KpirError, OknoError, WynikNierozstrzygniety
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui import watek_zdalny as modul_watku_zdalnego
from eliczydlo.gui.kontekst_powloki import KontekstPowloki
from eliczydlo.gui.stan_kopii import StanKopii
from eliczydlo.gui.watek_zdalny import WatekZdalny, _rozpakuj, potwierdzone, utworz_watek
from eliczydlo.klienci import polecenia as klienci_polecenia
from eliczydlo.klienci import zdalne
from eliczydlo.klienci.wykonawca_zdalny import (
    KOD_COMMAND_ID_ZREALIZOWANY,
    KOD_KOPIA_NIEAKTUALNA,
    KOD_PODMIOT,
    znacznik_swiezosci,
)
from eliczydlo.klienci.zdalne_kodek import OdmowaZdalnaError
from eliczydlo.klienci.zdalny_klient import OdmowaSerweraError
from tests.udawane_lacze_zdalne import UdawaneLacze, config_laptopa
from tests.conftest import kontekst_testowy

ROK = 2027


class Zapis(QObject):
    """Odbiornik sygnałów wątku w wątku testu (połączenie kolejkowane)."""

    def __init__(self) -> None:
        super().__init__()
        self.stany: list[StanKopii] = []
        self.odswiezenia = 0
        self.bledy_startu: list[BaseException] = []
        self.gotowy = 0

    @Slot(object)
    def na_stan(self, stan: object) -> None:
        assert isinstance(stan, StanKopii)
        self.stany.append(stan)

    @Slot()
    def na_odswiezenie(self) -> None:
        self.odswiezenia += 1

    @Slot(object)
    def na_blad_startu(self, blad: object) -> None:
        assert isinstance(blad, BaseException)
        self.bledy_startu.append(blad)

    @Slot()
    def na_gotowy(self) -> None:
        self.gotowy += 1


class Stanowisko:
    """Wątek zdalny na udawanym łączu z bazą jednego podmiotu."""

    def __init__(self, qtbot: Any, pomost: Any, wynik: Any, katalog_kopii: Path) -> None:
        self.qtbot = qtbot
        self.pomost = pomost
        self.wynik = wynik
        self.cfg_serwera: Konfiguracja = core_config.wczytaj(sciezka_config=wynik.plik_config)
        self.cfg_laptopa = config_laptopa(self.cfg_serwera, katalog_kopii)
        self.lacze = UdawaneLacze(self.cfg_serwera, wynik.sciezka_bazy, self.cfg_laptopa)
        self.watki: list[WatekZdalny] = []
        self.zapis = Zapis()
        self.powloka = KontekstPowloki(wynik.entity_id)
        self._numer = 0

    def nowy_watek(self, *, entity_id: str | None = None) -> WatekZdalny:
        watek = WatekZdalny(self.cfg_laptopa, entity_id, fabryka_lacza=lambda _cfg: self.lacze)
        self.watki.append(watek)
        watek.stan_kopii.connect(self.zapis.na_stan)
        watek.kopia_odswiezona.connect(self.zapis.na_odswiezenie)
        watek.blad_startu.connect(self.zapis.na_blad_startu)
        watek.gotowy.connect(self.zapis.na_gotowy)
        watek.ustaw_powloke(self.powloka)
        # błędy domenowe zbiera pomost; router dostaje cichego odbiorcę domyślnego
        watek.router_bledow.ustaw_domyslnego(lambda _id, _blad: None)
        self.pomost.sledz(watek)
        return watek

    def uruchom(self, *, entity_id: str | None = None) -> WatekZdalny:
        """Wątek wystartowany i gotowy (kopia otwarta)."""
        watek = self.nowy_watek(entity_id=entity_id)
        gotowy = self.zapis.gotowy
        watek.start()
        self.qtbot.waitUntil(lambda: self.zapis.gotowy > gotowy or bool(self.zapis.bledy_startu), timeout=60000)
        assert not self.zapis.bledy_startu, self.zapis.bledy_startu
        return watek

    def zlec(self, watek: WatekZdalny, polecenie: Any, *args: Any, **kwargs: Any) -> tuple[str, Any]:
        """Zlecenie i czekanie na jego wynik: ("wynik", wartość) albo ("blad", wyjątek)."""
        self._numer += 1
        id_zadania = f"zlecenie-{self._numer}"
        watek.wykonaj(id_zadania, polecenie, *args, opis="test okna zdalnego", **kwargs)

        def _jest() -> bool:
            return any(w[0] == id_zadania for w in self.pomost.wyniki + self.pomost.bledy)

        self.qtbot.waitUntil(_jest, timeout=60000)
        for numer, wartosc in self.pomost.wyniki:
            if numer == id_zadania:
                return "wynik", wartosc
        for numer, wyjatek in self.pomost.bledy:
            if numer == id_zadania:
                return "blad", wyjatek
        raise AssertionError("brak odpowiedzi")

    def zatrzymaj(self) -> None:
        for watek in self.watki:
            watek.zatrzymaj()
            watek.wait(30000)


@pytest.fixture
def stanowisko(qtbot, pomost_zadan, dwa_podmioty_jdg_i_spolka, tmp_path):
    s = Stanowisko(qtbot, pomost_zadan, dwa_podmioty_jdg_i_spolka.jdg, tmp_path / "laptop-kopie")
    yield s
    s.zatrzymaj()


def _liczba_wpisow_dziennika(conn: sqlite3.Connection) -> int:
    return int(conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen").fetchone()[0])


def _dziennik_serwera(s: Stanowisko) -> int:
    conn = db.polacz(s.wynik.sciezka_bazy)
    try:
        return _liczba_wpisow_dziennika(conn)
    finally:
        conn.close()


def _zmien_serwer(s: Stanowisko) -> None:
    """Cudzy zapis na serwerze (strona, worker): kopia okna się starzeje."""
    conn = db.polacz(s.wynik.sciezka_bazy)
    try:
        polecenia.sprawdz_integralnosc_bazy(
            s.cfg_serwera, conn, kontekst=kontekst_testowy(reason="cudzy zapis", nip=s.wynik.entity_id)
        )
    finally:
        conn.close()


# --- start i odczyty ---------------------------------------------------------


def test_start_pobiera_kopie_i_oddaje_config_serwera_oknu(stanowisko: Stanowisko):
    watek = stanowisko.uruchom()
    assert stanowisko.lacze.pobrania_kopii == 1
    stan = watek.aktualny_stan_kopii
    assert stan.pobrano is not None and not stan.bez_polaczenia and not stan.nieaktualna
    assert stanowisko.zapis.stany[-1] == stan
    # config okna to config serwera z kopii: baza to plik kopii w katalogu laptopa
    assert watek.cfg_okna is not stanowisko.cfg_laptopa
    assert watek.cfg_okna.sciezka("baza_danych").is_relative_to(stanowisko.cfg_laptopa.sciezka("baza_danych").parent) or str(
        watek.cfg_okna.sciezka("baza_danych")
    ).startswith(str(stanowisko.cfg_laptopa.dane_surowe["zdalny"]["katalog_kopii"]))
    assert [p.entity_id for p in watek.podmioty_serwera or ()] == [stanowisko.wynik.entity_id]


def test_odczyt_lokalny_liczy_na_kopii_i_nie_dotyka_lacza(stanowisko: Stanowisko):
    watek = stanowisko.uruchom()
    rodzaj, wynik = stanowisko.zlec(watek, polecenia.pobierz_dane_pulpitu_z_kopii, ROK)
    assert rodzaj == "wynik"
    conn = db.polacz(stanowisko.wynik.sciezka_bazy)
    try:
        oczekiwany = polecenia.pobierz_dane_pulpitu_z_kopii(
            stanowisko.cfg_serwera, conn, ROK, kontekst=kontekst_testowy(nip=stanowisko.wynik.entity_id)
        )
    finally:
        conn.close()
    assert wynik == oczekiwany
    assert stanowisko.lacze.wywolania == []


def test_pulpit_z_serwera_wraca_przez_lacze(stanowisko: Stanowisko):
    """Pulpit okna z połączeniem liczy serwer, a wynik przechodzi przez kodek: każdy jego typ musi być w rejestrze."""
    watek = stanowisko.uruchom()
    rodzaj, wynik = stanowisko.zlec(watek, polecenia.pobierz_dane_pulpitu, ROK)
    assert rodzaj == "wynik", wynik
    assert wynik.rok == ROK
    assert [w[1] for w in stanowisko.lacze.wywolania] == ["pobierz_dane_pulpitu"]


def test_odczyt_serwera_idzie_przez_lacze_w_imieniu_podmiotu(stanowisko: Stanowisko):
    watek = stanowisko.uruchom()
    rodzaj, wynik = stanowisko.zlec(watek, polecenia.pobierz_dane_firmy)
    assert rodzaj == "wynik"
    assert wynik.nip == stanowisko.wynik.entity_id
    assert [(w[0], w[1]) for w in stanowisko.lacze.wywolania] == [
        (stanowisko.wynik.entity_id, "pobierz_dane_firmy")
    ]


def test_partial_z_argumentami_nazwanymi_jest_rozpakowany(stanowisko: Stanowisko):
    watek = stanowisko.uruchom()
    rodzaj, wynik = stanowisko.zlec(watek, functools.partial(polecenia.pobierz_dane_pulpitu_z_kopii, rok=ROK))
    assert rodzaj == "wynik"
    assert stanowisko.lacze.wywolania == []
    assert wynik is not None


def test_rozpakuj_scala_argumenty_partial_z_wywolaniem_i_wola_adapter():
    wywolanie = _rozpakuj(
        functools.partial(polecenia.zadekretuj_fakture_zakupu, kolumna="11"), (5,), {"proporcja": "1"}
    )
    assert wywolanie.funkcja is polecenia.zadekretuj_fakture_zakupu
    assert wywolanie.nazwa == "zadekretuj_fakture_zakupu"
    assert wywolanie.args == (5,)
    assert wywolanie.kwargs == {"kolumna": "11", "proporcja": "1"}
    assert not wywolanie.potwierdzone


def test_rozpakuj_argument_wywolania_wygrywa_z_zwiazanym_w_partial():
    wywolanie = _rozpakuj(functools.partial(polecenia.zadekretuj_fakture_zakupu, kolumna="11"), (), {"kolumna": "22"})
    assert wywolanie.kwargs == {"kolumna": "22"}


def test_rozpakuj_odmawia_argumentu_pozycyjnego_zwiazanego_w_partial():
    with pytest.raises(OknoError):
        _rozpakuj(functools.partial(polecenia.zadekretuj_fakture_zakupu, 5), (), {})


def test_rozpakuj_widzi_potwierdzenie_pod_partial_i_nad_nim():
    pod = _rozpakuj(potwierdzone(functools.partial(polecenia.zamknij_miesiac, okres="2027-01")), (), {})
    nad = _rozpakuj(functools.partial(potwierdzone(polecenia.zamknij_miesiac), okres="2027-01"), (), {})
    assert pod.potwierdzone and nad.potwierdzone
    assert pod.nazwa == nad.nazwa == "zamknij_miesiac"


# --- funkcje spoza list ------------------------------------------------------


def test_funkcja_zastepowana_zdalnie_daje_odmowe_bez_wykonania(stanowisko: Stanowisko):
    watek = stanowisko.uruchom()
    rodzaj, blad = stanowisko.zlec(watek, polecenia.wystaw_fakture)
    assert rodzaj == "blad"
    assert isinstance(blad, OknoError)
    assert "wystaw_fakture_z_formularza" in str(blad)
    assert stanowisko.lacze.wywolania == []


def test_dowolna_funkcja_spoza_list_daje_odmowe(stanowisko: Stanowisko):
    watek = stanowisko.uruchom()
    wykonano: list[str] = []

    def cos_wlasnego(cfg, conn, *, kontekst):
        wykonano.append("lokalnie")

    rodzaj, blad = stanowisko.zlec(watek, cos_wlasnego)
    assert rodzaj == "blad"
    assert isinstance(blad, OknoError)
    assert wykonano == [] and stanowisko.lacze.wywolania == []


def test_funkcja_o_nazwie_adaptera_z_innego_modulu_nie_staje_sie_wywolaniem_adaptera(stanowisko: Stanowisko):
    watek = stanowisko.uruchom()

    def zapisz_wplate(cfg, conn, *, kontekst):  # nazwa z `ZAPISY`, ale to nie adapter
        raise AssertionError("nie wolno wykonać lokalnie")

    rodzaj, blad = stanowisko.zlec(watek, zapisz_wplate)
    assert rodzaj == "blad"
    assert isinstance(blad, OknoError)
    assert stanowisko.lacze.wywolania == []


# --- zapis -------------------------------------------------------------------


def test_zapis_idzie_na_serwer_a_nowa_kopia_wraca_przed_wynikiem(stanowisko: Stanowisko):
    watek = stanowisko.uruchom()
    kolejnosc: list[str] = []
    pobierz = stanowisko.lacze.pobierz_kopie
    wykonaj = stanowisko.lacze.wykonaj

    def _pobierz(*a: Any, **k: Any) -> Any:
        kolejnosc.append("kopia")
        return pobierz(*a, **k)

    def _wykonaj(*a: Any, **k: Any) -> Any:
        kolejnosc.append("zapis")
        return wykonaj(*a, **k)

    stanowisko.lacze.pobierz_kopie = _pobierz  # type: ignore[method-assign]
    stanowisko.lacze.wykonaj = _wykonaj  # type: ignore[method-assign]
    # połączenie bezpośrednie: slot idzie w chwili emisji, w wątku roboczym
    watek.wynik_gotowy.connect(lambda *_: kolejnosc.append("wynik"), Qt.ConnectionType.DirectConnection)

    przed_serwer = _dziennik_serwera(stanowisko)
    rodzaj, wynik = stanowisko.zlec(watek, polecenia.sprawdz_integralnosc_bazy)
    assert rodzaj == "wynik"
    assert kolejnosc == ["zapis", "kopia", "wynik"]
    # skutek zapisu jest w nowej kopii, na której ekran czyta po zapisie
    assert _dziennik_serwera(stanowisko) > przed_serwer
    assert watek.conn is not None
    assert _liczba_wpisow_dziennika(watek.conn) == _dziennik_serwera(stanowisko)


def test_zapis_dla_serwera_niesie_znacznik_kopii_a_odczyt_go_nie_potrzebuje(stanowisko: Stanowisko):
    watek = stanowisko.uruchom()
    wersje: list[str | None] = []
    wykonaj = stanowisko.lacze.wykonaj

    def _wykonaj(*a: Any, **k: Any) -> Any:
        wersje.append(k.get("wersja_kopii"))
        return wykonaj(*a, **k)

    stanowisko.lacze.wykonaj = _wykonaj  # type: ignore[method-assign]
    znacznik = str(watek._kopia.metadane.znacznik_swiezosci)  # type: ignore[union-attr]
    stanowisko.zlec(watek, polecenia.pobierz_dane_firmy)
    stanowisko.zlec(watek, polecenia.sprawdz_integralnosc_bazy)
    assert wersje == [None, znacznik]


def test_zapis_po_cudzym_zapisie_odswieza_kopie_i_zwraca_odmowe(stanowisko: Stanowisko):
    watek = stanowisko.uruchom()
    _zmien_serwer(stanowisko)
    odswiezenia = stanowisko.zapis.odswiezenia
    rodzaj, blad = stanowisko.zlec(watek, polecenia.sprawdz_integralnosc_bazy)
    assert rodzaj == "blad"
    assert isinstance(blad, OdmowaSerweraError) and blad.kod == KOD_KOPIA_NIEAKTUALNA
    assert stanowisko.lacze.pobrania_kopii == 2
    stanowisko.qtbot.waitUntil(lambda: stanowisko.zapis.odswiezenia > odswiezenia, timeout=30000)
    # drugi klik użytkownika, już na świeżej kopii
    rodzaj, _ = stanowisko.zlec(watek, polecenia.sprawdz_integralnosc_bazy)
    assert rodzaj == "wynik"


def test_odmowa_adaptera_przeladowuje_kopie_i_nastepny_zapis_przechodzi_od_razu(stanowisko: Stanowisko):
    watek = stanowisko.uruchom()
    # Pusta nazwa wspólnika odmawia w usłudze już po rezerwacji command_id, więc dziennik serwera rośnie i kopia się starzeje.
    rodzaj, blad = stanowisko.zlec(
        watek,
        polecenia.dodaj_wspolnika_spolki,
        nazwa="",
        udzial="1/2",
        forma_opodatkowania="liniowy",
        obowiazuje_od="2027-01-01",
    )
    assert rodzaj == "blad" and not isinstance(blad, OdmowaSerweraError)
    # Bez poprawki drugi klik dostaje „Kopia nieaktualna” i dopiero trzeci przechodzi.
    rodzaj, _ = stanowisko.zlec(watek, polecenia.sprawdz_integralnosc_bazy)
    assert rodzaj == "wynik"


def test_nieudane_odswiezenie_po_zapisie_nie_gubi_wyniku_i_zostawia_kopie_do_odczytu(stanowisko: Stanowisko):
    watek = stanowisko.uruchom()
    wykonaj = stanowisko.lacze.wykonaj

    def _wykonaj(*a: Any, **k: Any) -> Any:
        wynik = wykonaj(*a, **k)
        stanowisko.lacze.rozlaczone = True  # po zapisie zrywa się sieć
        return wynik

    stanowisko.lacze.wykonaj = _wykonaj  # type: ignore[method-assign]
    rodzaj, _ = stanowisko.zlec(watek, polecenia.sprawdz_integralnosc_bazy)
    assert rodzaj == "wynik"
    stanowisko.qtbot.waitUntil(lambda: stanowisko.zapis.stany[-1].nieaktualna, timeout=30000)
    assert "Zapis się udał" in stanowisko.zapis.stany[-1].przyczyna
    rodzaj, wynik = stanowisko.zlec(watek, polecenia.pobierz_dane_pulpitu_z_kopii, ROK)
    assert rodzaj == "wynik" and wynik is not None


def test_zerwanie_po_wyslaniu_zapisu_to_wynik_nierozstrzygniety_bez_zmiany_typu(stanowisko: Stanowisko):
    watek = stanowisko.uruchom()

    def _wykonaj(*a: Any, **k: Any) -> Any:
        raise WynikNierozstrzygniety("Zapis wysłany, odpowiedzi brak.", command_id="c-1", podmiot="p", nazwa="n")

    stanowisko.lacze.wykonaj = _wykonaj  # type: ignore[method-assign]
    rodzaj, blad = stanowisko.zlec(watek, polecenia.sprawdz_integralnosc_bazy)
    assert rodzaj == "blad"
    assert isinstance(blad, WynikNierozstrzygniety) and blad.command_id == "c-1"
    stanowisko.qtbot.waitUntil(lambda: stanowisko.zapis.stany[-1].nieaktualna, timeout=30000)


def test_wynik_nierozstrzygniety_pobiera_swieza_kopie_i_oznacza_wynik_jako_nieznany(stanowisko: Stanowisko):
    """Serwer zapisał, a odpowiedź nie doszła: okno pobiera świeżą kopię (1 pobranie, 1 emisja), zostawia
    stan „wynik zapisu nieznany”, a błąd dalej idzie do ekranu z tym samym typem.

    MUTACJA-DOWOD: usunięcie gałęzi `except WynikNierozstrzygniety` w `_wykonaj_zapis` — pobrań i emisji zostaje 0,
    a kopia nie zawiera zapisu.
    """
    watek = stanowisko.uruchom()
    pobrania_przed = stanowisko.lacze.pobrania_kopii
    odswiezenia = stanowisko.zapis.odswiezenia
    wykonaj = stanowisko.lacze.wykonaj

    def _wykonaj(*a: Any, **k: Any) -> Any:
        wykonaj(*a, **k)  # serwer wykonuje zapis
        raise WynikNierozstrzygniety("Zapis wysłany, odpowiedzi brak.", command_id="c-2", podmiot="p", nazwa="n")

    stanowisko.lacze.wykonaj = _wykonaj  # type: ignore[method-assign]
    rodzaj, blad = stanowisko.zlec(watek, polecenia.sprawdz_integralnosc_bazy)
    assert rodzaj == "blad"
    assert isinstance(blad, WynikNierozstrzygniety) and blad.command_id == "c-2"
    assert stanowisko.lacze.pobrania_kopii == pobrania_przed + 1
    stanowisko.qtbot.waitUntil(lambda: stanowisko.zapis.odswiezenia > odswiezenia, timeout=30000)
    stanowisko.qtbot.waitUntil(
        lambda: bool(stanowisko.zapis.stany)
        and stanowisko.zapis.stany[-1].przyczyna == "wynik zapisu nieznany, serwer może jeszcze pracować",
        timeout=30000,
    )
    assert stanowisko.zapis.stany[-1].nieaktualna
    assert watek.conn is not None and _liczba_wpisow_dziennika(watek.conn) == _dziennik_serwera(stanowisko)


def test_wyjatek_adaptera_wraca_do_ekranu_z_tym_samym_typem(stanowisko: Stanowisko):
    watek = stanowisko.uruchom()
    # Zapis z potwierdzeniem dochodzi do łącza, a adapter odrzuca okres „zly” wyjątkiem KpirError.
    rodzaj, blad = stanowisko.zlec(watek, potwierdzone(polecenia.zamknij_miesiac), "zly")
    assert rodzaj == "blad"
    assert type(blad) is KpirError
    assert [w[1] for w in stanowisko.lacze.wywolania] == ["zamknij_miesiac"]
    assert stanowisko.lacze.wywolania[0][4] is True


def test_zapis_dla_innego_podmiotu_niz_watek_jest_odmowiony_przed_laczem(stanowisko: Stanowisko):
    watek = stanowisko.uruchom()
    watek.ustaw_powloke(KontekstPowloki("1111111111"))
    rodzaj, blad = stanowisko.zlec(watek, polecenia.sprawdz_integralnosc_bazy)
    assert rodzaj == "blad"
    assert isinstance(blad, RuntimeError) and "1111111111" in str(blad)
    assert stanowisko.lacze.wywolania == []


# --- potwierdzenie -----------------------------------------------------------


def test_zapis_wymagajacy_potwierdzenia_bez_potwierdzenia_jest_odmowiony_przed_laczem(stanowisko: Stanowisko):
    watek = stanowisko.uruchom()
    for nazwa in sorted(zdalne.WYMAGAJA_POTWIERDZENIA):
        funkcja = getattr(polecenia, nazwa, None)
        if funkcja is None:  # zdalny odpowiednik, którego nie ma jako funkcji okna
            continue
        rodzaj, blad = stanowisko.zlec(watek, funkcja)
        assert rodzaj == "blad", nazwa
        assert isinstance(blad, OknoError), nazwa
    assert stanowisko.lacze.wywolania == []


def test_potwierdzone_polecenie_idzie_do_lacza_z_potwierdzeniem(stanowisko: Stanowisko):
    watek = stanowisko.uruchom()
    stanowisko.zlec(watek, potwierdzone(polecenia.zamknij_miesiac), "2027-01")
    assert len(stanowisko.lacze.wywolania) == 1
    podmiot, nazwa, argumenty, _nazwane, potwierdzenie = stanowisko.lacze.wywolania[0]
    assert (podmiot, nazwa, argumenty, potwierdzenie) == (stanowisko.wynik.entity_id, "zamknij_miesiac", ("2027-01",), True)


def test_potwierdzenie_nie_jest_dosylane_zapisom_ktore_go_nie_wymagaja(stanowisko: Stanowisko):
    watek = stanowisko.uruchom()
    stanowisko.zlec(watek, potwierdzone(polecenia.sprawdz_integralnosc_bazy))
    assert [w[4] for w in stanowisko.lacze.wywolania] == [False]


def test_potwierdzone_polecenie_wykonuje_sie_lokalnie_jak_zwykle():
    wywolano: list[tuple[Any, ...]] = []

    def adapter(cfg: Any, conn: Any, *, kontekst: Any) -> str:
        wywolano.append((cfg, conn, kontekst))
        return "ok"

    owiniete = potwierdzone(adapter)
    assert owiniete("c", "k", kontekst="x") == "ok" and wywolano == [("c", "k", "x")]
    assert owiniete.__name__ == "adapter"


# --- znacznik kopii z chwili zlecenia ------------------------------------------


def _znacznik_serwera(stanowisko: Stanowisko) -> str:
    conn = db.polacz(stanowisko.wynik.sciezka_bazy)
    try:
        return znacznik_swiezosci(conn)
    finally:
        conn.close()


def test_zapis_idzie_ze_znacznikiem_z_chwili_zlecenia_nie_z_odswiezonej_kopii(stanowisko: Stanowisko):
    watek = stanowisko.uruchom()
    znacznik_okna = _znacznik_serwera(stanowisko)
    # Inny klient zapisuje na serwerze, a kopia okna zostaje na starym znaczniku.
    stanowisko.lacze.wykonaj(
        stanowisko.wynik.entity_id, "sprawdz_integralnosc_bazy", (), {}, powod="inny klient", wersja_kopii=znacznik_okna
    )
    assert _znacznik_serwera(stanowisko) != znacznik_okna
    # Zapis zlecony na kopii sprzed zmiany: wątek odświeży kopię przed wykonaniem, ale zapis niesie stary znacznik.
    rodzaj, blad = stanowisko.zlec(watek, polecenia.sprawdz_integralnosc_bazy)
    assert rodzaj == "blad" and isinstance(blad, OdmowaSerweraError)
    assert blad.kod == KOD_KOPIA_NIEAKTUALNA


def test_udany_zapis_sygnalizuje_odswiezona_kopie_ekranom(stanowisko: Stanowisko):
    watek = stanowisko.uruchom()
    with stanowisko.qtbot.waitSignal(watek.kopia_odswiezona, timeout=30000):
        rodzaj, _ = stanowisko.zlec(watek, polecenia.sprawdz_integralnosc_bazy)
    assert rodzaj == "wynik"


# --- bez sieci ---------------------------------------------------------------


def test_start_bez_sieci_z_zapisana_kopia_otwiera_okno_tylko_do_odczytu(stanowisko: Stanowisko):
    stanowisko.uruchom()
    stanowisko.zatrzymaj()
    stanowisko.lacze.rozlaczone = True
    watek = stanowisko.uruchom()
    stan = watek.aktualny_stan_kopii
    assert stan.bez_polaczenia and stan.pobrano is not None and "Nie połączono" in stan.przyczyna
    assert watek.podmioty_serwera is None
    # odczyt lokalny działa, zapis jest odmówiony w oknie, bez próby połączenia
    rodzaj, _ = stanowisko.zlec(watek, polecenia.pobierz_dane_pulpitu_z_kopii, ROK)
    assert rodzaj == "wynik"
    wejscia: list[str] = []
    wykonaj = stanowisko.lacze.wykonaj

    def _policz_wejscia(*a: Any, **k: Any) -> Any:
        # każde wejście do łącza, także nieudane: odmowa z samego okna nie może dojść do łącza
        wejscia.append(a[1])
        return wykonaj(*a, **k)

    stanowisko.lacze.wykonaj = _policz_wejscia  # type: ignore[method-assign]
    rodzaj, blad = stanowisko.zlec(watek, polecenia.sprawdz_integralnosc_bazy)
    assert rodzaj == "blad" and isinstance(blad, OknoError)
    # kod odmowy okna, nie ogólny błąd łącza (ten rzucany przed `wywolania.append`)
    assert blad.kod == "okno.tylko_do_odczytu"
    assert wejscia == [] and stanowisko.lacze.wywolania == []


def test_start_bez_sieci_i_bez_kopii_daje_blad_startu_z_przyczyna(stanowisko: Stanowisko):
    stanowisko.lacze.rozlaczone = True
    watek = stanowisko.nowy_watek()
    watek.start()
    stanowisko.qtbot.waitUntil(lambda: bool(stanowisko.zapis.bledy_startu), timeout=60000)
    blad = stanowisko.zapis.bledy_startu[0]
    assert isinstance(blad, OknoError)
    assert "Nie ma połączenia z serwerem" in str(blad) and "zapisanej kopii" in str(blad)
    assert "Nie połączono z serwerem" in str(blad)
    assert stanowisko.zapis.gotowy == 0


def test_zly_config_zdalny_daje_blad_startu_z_nazwa_klucza(stanowisko: Stanowisko):
    from dataclasses import replace

    zdalny = {k: v for k, v in stanowisko.cfg_laptopa.dane_surowe["zdalny"].items() if k != "host"}
    cfg = replace(stanowisko.cfg_laptopa, dane_surowe={**stanowisko.cfg_laptopa.dane_surowe, "zdalny": zdalny})
    from eliczydlo.klienci.zdalny_klient import KlientZdalny

    watek = WatekZdalny(cfg, None, fabryka_lacza=KlientZdalny)
    stanowisko.watki.append(watek)
    watek.blad_startu.connect(stanowisko.zapis.na_blad_startu)
    watek.start()
    stanowisko.qtbot.waitUntil(lambda: bool(stanowisko.zapis.bledy_startu), timeout=60000)
    blad = stanowisko.zapis.bledy_startu[0]
    assert isinstance(blad, OknoError) and "[zdalny] host" in str(blad)


def test_odzyskanie_polaczenia_przez_odswiez_kopie_przywraca_zapisy(stanowisko: Stanowisko):
    stanowisko.uruchom()
    stanowisko.zatrzymaj()
    stanowisko.lacze.rozlaczone = True
    watek = stanowisko.uruchom()
    assert watek.aktualny_stan_kopii.bez_polaczenia
    stanowisko.lacze.rozlaczone = False
    odswiezenia = stanowisko.zapis.odswiezenia
    watek.odswiez_kopie()
    stanowisko.qtbot.waitUntil(lambda: stanowisko.zapis.odswiezenia > odswiezenia, timeout=60000)
    assert not watek.aktualny_stan_kopii.bez_polaczenia
    assert [p.entity_id for p in watek.podmioty_serwera or ()] == [stanowisko.wynik.entity_id]
    rodzaj, _ = stanowisko.zlec(watek, polecenia.sprawdz_integralnosc_bazy)
    assert rodzaj == "wynik"


def test_zerwanie_sieci_w_trakcie_pracy_przelacza_okno_na_odczyt(stanowisko: Stanowisko):
    watek = stanowisko.uruchom()
    stanowisko.lacze.rozlaczone = True
    rodzaj, blad = stanowisko.zlec(watek, polecenia.pobierz_dane_firmy)
    assert rodzaj == "blad" and isinstance(blad, OknoError)
    stanowisko.qtbot.waitUntil(lambda: stanowisko.zapis.stany[-1].bez_polaczenia, timeout=30000)
    rodzaj, blad = stanowisko.zlec(watek, polecenia.sprawdz_integralnosc_bazy)
    assert isinstance(blad, OknoError)


# --- odśwież kopię -----------------------------------------------------------


def test_odswiez_kopie_pobiera_dane_serwera_i_zapowiada_odswiezenie_ekranow(stanowisko: Stanowisko):
    watek = stanowisko.uruchom()
    _zmien_serwer(stanowisko)
    assert watek.conn is not None and _liczba_wpisow_dziennika(watek.conn) < _dziennik_serwera(stanowisko)
    odswiezenia = stanowisko.zapis.odswiezenia
    watek.odswiez_kopie()
    stanowisko.qtbot.waitUntil(lambda: stanowisko.zapis.odswiezenia > odswiezenia, timeout=60000)
    assert watek.conn is not None and _liczba_wpisow_dziennika(watek.conn) == _dziennik_serwera(stanowisko)
    stany = stanowisko.zapis.stany
    assert any(s.odswiezanie for s in stany) and not stany[-1].odswiezanie


def test_nieudane_odswiezenie_kopii_zostawia_poprzednia_i_mowi_dlaczego(stanowisko: Stanowisko):
    watek = stanowisko.uruchom()
    stanowisko.lacze.rozlaczone = True
    watek.odswiez_kopie()
    stanowisko.qtbot.waitUntil(lambda: stanowisko.zapis.stany[-1].bez_polaczenia, timeout=60000)
    stan = stanowisko.zapis.stany[-1]
    assert not stan.odswiezanie and "Nie połączono" in stan.przyczyna and stan.pobrano is not None
    assert stanowisko.zapis.odswiezenia == 0
    rodzaj, _ = stanowisko.zlec(watek, polecenia.pobierz_dane_pulpitu_z_kopii, ROK)
    assert rodzaj == "wynik"


# --- fabryka ------------------------------------------------------------------


def test_fabryka_wybiera_tryb_wedlug_sekcji_zdalny(qapp, stanowisko: Stanowisko):
    zdalny = utworz_watek(stanowisko.cfg_laptopa)
    lokalny = utworz_watek(stanowisko.cfg_serwera)
    assert isinstance(zdalny, WatekZdalny)
    # Klasa z modułu fabryki, nie z `watek_bazy`: opt-in testów ekranów
    # podstawia tam wątek zdalny pod nazwę `WatekBazy`.
    assert type(lokalny) is modul_watku_zdalnego.WatekBazy
    assert zdalny.entity_id == stanowisko.wynik.entity_id


def test_fabryka_podmiot_z_wywolania_wygrywa_z_podmiotem_configu(qapp, stanowisko: Stanowisko):
    watek = utworz_watek(stanowisko.cfg_laptopa, "1111111111")
    assert isinstance(watek, WatekZdalny) and watek.entity_id == "1111111111"


def test_wiek_kopii_z_pliku_jest_w_strefie_utc(stanowisko: Stanowisko):
    watek = stanowisko.uruchom()
    pobrano = watek.aktualny_stan_kopii.pobrano
    assert pobrano is not None and pobrano.utcoffset() is not None
    assert pobrano.utcoffset().total_seconds() == 0  # type: ignore[union-attr]


# --- udawane łącze bez wątku: wyjątki, stan, podmiot, powtórzony command_id ---

_NAZWA_ZAPISU = "zapisz_zmiane_danych_podmiotu"
_OGOLNA_ODMOWA = "operacja nie powiodła się na serwerze, szczegóły w dzienniku serwera"


@pytest.fixture
def lacze_bez_watku(dwa_podmioty_jdg_i_spolka, tmp_path):
    """Łącze udawanego serwera (jedna baza JDG) bez wątku okna: test woła `wykonaj`, `stan` i `pobierz_kopie` wprost."""
    wynik = dwa_podmioty_jdg_i_spolka.jdg
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    return UdawaneLacze(cfg, wynik.sciezka_bazy, config_laptopa(cfg, tmp_path / "laptop-kopie"))


def _wersja_kopii(lacze: UdawaneLacze) -> str:
    conn = db.polacz(lacze.sciezka_bazy)
    try:
        return znacznik_swiezosci(conn)
    finally:
        conn.close()


def _zapis_zmiany(lacze: UdawaneLacze, wersja: str, *, podmiot: str, command_id: str) -> Any:
    return lacze.wykonaj(
        podmiot,
        _NAZWA_ZAPISU,
        (),
        {"data_zmiany": "2027-03-03"},
        powod="test udawanego łącza",
        wersja_kopii=wersja,
        potwierdzenie=True,
        command_id=command_id,
    )


def _awaria_zapisu(cfg: Any, conn: Any, data_zmiany: Any, *, kontekst: Any) -> None:
    raise OSError("/srv/eliczydlo/eksport/tajny-eksport.csv: brak miejsca na dysku")


def test_wyjatek_zapisu_na_serwerze_nie_niesie_sciezki_do_okna(lacze_bez_watku, monkeypatch):
    """Błąd systemu na serwerze dochodzi do okna jak na serwerze: typ i ogólne zdanie, bez ścieżki z dysku."""
    monkeypatch.setattr(klienci_polecenia, _NAZWA_ZAPISU, _awaria_zapisu)
    lacze = lacze_bez_watku
    with pytest.raises(OdmowaZdalnaError) as blad:
        _zapis_zmiany(lacze, _wersja_kopii(lacze), podmiot=lacze.cfg.firma_nip, command_id=str(uuid.uuid4()))
    assert str(blad.value) == f"OSError: {_OGOLNA_ODMOWA}"


def test_stan_po_nieudanym_zapisie_jest_zakonczone_jak_na_serwerze(lacze_bez_watku, monkeypatch):
    """Serwer zamyka polecenie wpisem zakończenia także po błędzie adaptera, więc stan to `zakonczone`."""
    monkeypatch.setattr(klienci_polecenia, _NAZWA_ZAPISU, _awaria_zapisu)
    lacze = lacze_bez_watku
    cid = str(uuid.uuid4())
    with pytest.raises(OdmowaZdalnaError):
        _zapis_zmiany(lacze, _wersja_kopii(lacze), podmiot=lacze.cfg.firma_nip, command_id=cid)
    stan = lacze.stan(lacze.cfg.firma_nip, cid)
    assert stan["stan"] == "zakonczone"
    assert [w["operacja"] for w in stan["wpisy"]] == ["zdalne.rezerwacja", "zdalne.zakonczenie"]


def test_powtorzony_command_id_odmawia_kodem_zrealizowanego_polecenia(lacze_bez_watku, monkeypatch):
    """Ponowienie z tym samym `command_id` i starą kopią: serwer odmawia za zrealizowane polecenie, nie za kopię."""
    monkeypatch.setattr(klienci_polecenia, _NAZWA_ZAPISU, lambda cfg, conn, data_zmiany, *, kontekst: None)
    lacze = lacze_bez_watku
    cid = str(uuid.uuid4())
    wersja = _wersja_kopii(lacze)
    _zapis_zmiany(lacze, wersja, podmiot=lacze.cfg.firma_nip, command_id=cid)
    with pytest.raises(OdmowaSerweraError) as blad:
        _zapis_zmiany(lacze, wersja, podmiot=lacze.cfg.firma_nip, command_id=cid)
    assert blad.value.kod == KOD_COMMAND_ID_ZREALIZOWANY


def test_zlecenie_dla_innego_podmiotu_odmawia_zamiast_trafic_w_baze(lacze_bez_watku, monkeypatch, tmp_path):
    """Udawany serwer ma jedną bazę: każdy inny podmiot w `wykonaj`, `stan`, `plik` i `pobierz_kopie` to odmowa."""
    wywolania: list[str] = []
    monkeypatch.setattr(
        klienci_polecenia, _NAZWA_ZAPISU, lambda cfg, conn, data_zmiany, *, kontekst: wywolania.append("zapis")
    )
    lacze = lacze_bez_watku
    obcy = "1111111111"
    with pytest.raises(OdmowaSerweraError) as blad:
        _zapis_zmiany(lacze, _wersja_kopii(lacze), podmiot=obcy, command_id=str(uuid.uuid4()))
    assert blad.value.kod == KOD_PODMIOT and wywolania == []
    with pytest.raises(OdmowaSerweraError) as blad:
        lacze.stan(obcy, str(uuid.uuid4()))
    assert blad.value.kod == KOD_PODMIOT
    with pytest.raises(OdmowaSerweraError) as blad:
        lacze.pobierz_plik(obcy, "/srv/eliczydlo/eksport/tajny.csv", tmp_path / "pliki")
    assert blad.value.kod == KOD_PODMIOT
    with pytest.raises(OdmowaSerweraError) as blad:
        lacze.pobierz_kopie(obcy)
    assert blad.value.kod == KOD_PODMIOT



# --- zapis z plikiem z laptopa ------------------------------------------------

_WGRANIE_PLIKU = "zapisz_testowy_z_bajtami"
_ZAPIS_Z_PLIKIEM = "zapis_testowy_z_plikiem"
_WGRANIA: list[tuple[str, bytes]] = []
_ZAPISY_Z_PLIKIEM: list[Path] = []


def zapisz_testowy_z_bajtami(cfg: Any, conn: Any, rok: int, nazwa: str, zawartosc: bytes, *, kontekst: Any) -> Path:
    """Zastępca wgrania: serwer zapisuje bajty i oddaje swoją ścieżkę. Zapis w dzienniku zmienia znacznik kopii."""
    _WGRANIA.append((nazwa, zawartosc))
    # Jak `zapisz_plik_zeznania_z_bajtow`: plik istnieje w katalogu podmiotu, bo serwer odmawia ścieżki spoza niego.
    sciezka = cfg.sciezka("biezace") / str(rok) / nazwa
    sciezka.parent.mkdir(parents=True, exist_ok=True)
    sciezka.write_bytes(zawartosc)
    return sciezka


def zapis_testowy_z_plikiem(cfg: Any, conn: Any, sciezka: Path, *, kontekst: Any) -> str:
    """Właściwy zapis: dostaje ścieżkę, którą zwrócił wgrany plik."""
    _ZAPISY_Z_PLIKIEM.append(sciezka)
    return "zapisano"


@pytest.fixture
def zapis_z_plikiem(monkeypatch):
    _WGRANIA.clear()
    _ZAPISY_Z_PLIKIEM.clear()
    # Obu adapterów w programie nie ma: test je dokłada na czas jednego przebiegu.
    monkeypatch.setattr(klienci_polecenia, _WGRANIE_PLIKU, zapisz_testowy_z_bajtami, raising=False)
    monkeypatch.setattr(klienci_polecenia, _ZAPIS_Z_PLIKIEM, zapis_testowy_z_plikiem, raising=False)
    opisy = {
        **zdalne.ZAPISY,
        _ZAPIS_Z_PLIKIEM: zdalne.OpisZapisu(
            pliki=(zdalne.ArgumentPlikowy("sciezka", zdalne.BAJTY_PRZEZ_ZAPIS, _WGRANIE_PLIKU),)
        ),
        _WGRANIE_PLIKU: zdalne.OpisZapisu(),
    }
    monkeypatch.setattr(zdalne, "ZAPISY", opisy)
    return opisy


def test_zapis_z_plikiem_idzie_ze_znacznikiem_kopii_pobranej_po_wgraniu(stanowisko, zapis_z_plikiem, tmp_path):
    """Wgranie zmienia bazę serwera, więc właściwy zapis dostaje znacznik kopii z chwili PO wgraniu. Ze znacznikiem
    sprzed wgrania serwer odmawiałby jako „Kopia nieaktualna”, a plik leżałby już na serwerze."""
    watek = stanowisko.uruchom()
    plik = tmp_path / "wyciag.xml"
    plik.write_bytes(b"<Faktura/>")

    rodzaj, wynik = stanowisko.zlec(watek, zapis_testowy_z_plikiem, modul_watku_zdalnego.PlikZLaptopa(plik, ROK))

    assert rodzaj == "wynik", wynik
    assert wynik == "zapisano"
    assert _WGRANIA == [("wyciag.xml", b"<Faktura/>")]
    na_serwerze = stanowisko.cfg_serwera.sciezka("biezace") / str(ROK) / "wyciag.xml"
    assert _ZAPISY_Z_PLIKIEM == [na_serwerze.resolve()]


def test_brak_odswiezenia_kopii_po_wgraniu_to_odmowa_bez_zapisu(stanowisko, zapis_z_plikiem, monkeypatch, tmp_path):
    """Gdy kopii po wgraniu nie da się pobrać, właściwy zapis nie idzie na starym znaczniku: okno mówi to wprost."""
    watek = stanowisko.uruchom()
    plik = tmp_path / "wyciag.xml"
    plik.write_bytes(b"<Faktura/>")

    def bez_kopii(self):
        raise OSError("test: kopii nie da się pobrać")

    monkeypatch.setattr(modul_watku_zdalnego.WatekZdalny, "_przeladuj_kopie", bez_kopii)
    rodzaj, blad = stanowisko.zlec(watek, zapis_testowy_z_plikiem, modul_watku_zdalnego.PlikZLaptopa(plik, ROK))

    assert rodzaj == "blad" and isinstance(blad, OknoError)
    assert blad.kod == "okno.kopia_po_wgraniu"
    assert _WGRANIA == [("wyciag.xml", b"<Faktura/>")]
    assert _ZAPISY_Z_PLIKIEM == []


def test_znacznik_kopii_nie_zeruje_sie_podczas_pobierania_nowej(stanowisko, monkeypatch):
    """Znacznik trzymany osobno: w trakcie pobierania nowej kopii zlecenie zapisu nadal zna wersję, na której
    ekran pracuje, a nie dostaje pustego znacznika (wcześniej znacznik był czytany z kopii, która w tym czasie znika)."""
    watek = stanowisko.uruchom()
    przed = watek._wersja_kopii_zlecenia()
    widziane: list[str | None] = []
    oryginalne = watek._lacze.pobierz_kopie

    def pobierz_kopie(podmiot, *args, **kwargs):
        widziane.append(watek._wersja_kopii_zlecenia())
        return oryginalne(podmiot, *args, **kwargs)

    monkeypatch.setattr(watek._lacze, "pobierz_kopie", pobierz_kopie)
    odswiezenia = stanowisko.zapis.odswiezenia
    watek.odswiez_kopie()
    stanowisko.qtbot.waitUntil(lambda: stanowisko.zapis.odswiezenia > odswiezenia, timeout=60000)

    assert przed is not None
    assert widziane == [przed]
