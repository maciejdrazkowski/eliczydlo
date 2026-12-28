"""Pulpit pokazuje realne dane z bazy fixture'owej (kryterium
przejścia: "pokazuje realny remanent i realne terminy").
Dane przechodzą przez `uslugi.pulpit.dane_pulpitu` (ta sama funkcja co
`gui.polecenia.pobierz_dane_pulpitu`) — ten test woła wątek roboczy
naprawdę (`WatekBazy`), nie mockuje go, żeby sprawdzić całą ścieżkę
UI <- sygnał <- wątek <- domena."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.kontekst_powloki import KontekstPowloki
from eliczydlo.gui.screens.pulpit import EkranPulpit
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.kpir import model as kpir_model


def _cfg(tmp_path) -> Konfiguracja:
    dane = {
        "baza": {"migracja_przy_starcie": True},
        "harmonogram": {"system": "schtasks"},
        "firma": {"nazwa": "Testowa Firma", "nip": "1111111111", "forma_prawna": "jdg"},
        "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
        "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
        "sciezki": {"eksport": "eksport"},
        "podatki": {},
        "jpk": {},
    }
    return Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane)


@pytest.fixture
def zamknij_watek():
    watki: list[WatekBazy] = []
    yield watki
    for watek in watki:
        watek.zatrzymaj()
        watek.wait()


def test_pulpit_pokazuje_realny_remanent_i_terminy(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    sciezka_bazy = tmp_path / "test.db"
    # Fixture DB przygotowana BEZPOŚREDNIO (poza wątkiem — test setup,
    # nie ścieżka produkcyjna) — remanent + jeden przychód.
    conn = db.polacz(sciezka_bazy)
    db.migruj(conn)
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
        nazwa_kontrahenta="Gmina Testowa",
        opis="Faktura testowa",
        kwota_netto=Decimal("1000.00"),
        nip_pracodawcow=[],
    )
    conn.close()

    cfg = _cfg(tmp_path)
    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    zamknij_watek.append(watek)
    # Powłoka PRZED startem: od zadanie zlecone
    # wątkowi, który nie wie o żadnym podmiocie, jest ODMAWIANE zamiast
    # stemplowane NIP-em z `config.toml`. Ten test woła `watek.wykonaj`
    # wprost, z pominięciem okna, więc powłokę musi zgłosić sam — tak samo
    # jak robi to `OknoGlowne.__init__` w programie.
    watek.ustaw_powloke(KontekstPowloki(cfg.firma_nip))
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()

    ekran = EkranPulpit()
    qtbot.addWidget(ekran)

    with pomost_zadan.czekaj_na(qtbot, "pulpit", timeout=5000) as blok:
        watek.wykonaj("pulpit", polecenia.pobierz_dane_pulpitu, 2026)
    _id, dane = blok.args
    ekran.pokaz_dane(dane)

    assert "Remanent początkowy: TAK" in ekran._etykieta_remanent.text()
    teksty_miesiecy = [
        ekran._lista_miesiecy.item(i).text() for i in range(ekran._lista_miesiecy.count())
    ]
    assert any("2026-08" in t and "1000,00" in t for t in teksty_miesiecy)

    teksty_terminow = [
        ekran._lista_terminy.item(i).text() for i in range(ekran._lista_terminy.count())
    ]
    assert len(teksty_terminow) >= 2  # dwa terminy cykliczne co najmniej


def test_pulpit_startuje_z_ladowaniem_nie_pustka(qtbot):
    """Stan 1:
    świeżo zbudowany ekran, PRZED pierwszą odpowiedzią wątku, ma pokazać
    jawne „Ładowanie…", nie pustą etykietę/listę — bo pusta etykieta
    wygląda identycznie jak stan 3 (sprawdzone: zero zaległości)."""
    ekran = EkranPulpit()
    qtbot.addWidget(ekran)

    assert "Ładowanie" in ekran._etykieta_remanent.text()
    for lista in (
        ekran._lista_miesiecy,
        ekran._lista_terminy,
        ekran._lista_luki,
        ekran._lista_blokady,
    ):
        assert lista.count() == 1
        assert "Ładowanie" in lista.item(0).text()


def test_pulpit_pokaz_blad_pisze_nie_wiadomo_nie_pustke_ani_brak(qtbot):
    """Stan 5 (Błąd odczytu): `pokaz_blad` (wołane z `OknoGlowne._blad`
    dla `_POL_PULPIT`) musi zostawić na ekranie zdanie „NIE WIADOMO",
    wyraźnie inne niż zdania „Brak …" pisane przez `pokaz_dane` dla
    stanu 3 — inaczej właściciel czyta pustą tabelę i pusty pulpit jako
    to samo twierdzenie, a to są dwa różne twierdzenia."""
    ekran = EkranPulpit()
    qtbot.addWidget(ekran)

    ekran.pokaz_blad(ValueError("awaria testowa"))

    assert "NIE WIADOMO" in ekran._etykieta_remanent.text()
    for lista in (
        ekran._lista_miesiecy,
        ekran._lista_terminy,
        ekran._lista_luki,
        ekran._lista_blokady,
    ):
        assert lista.count() == 1
        tekst = lista.item(0).text()
        assert "NIE WIADOMO" in tekst
        # Rozróżnienie od stanu 3 (`pokaz_dane` pisze "Brak ..."/"Brak
        # wpisów...") — "NIE WIADOMO" nie może wyglądać jak "Brak".
        assert not tekst.lower().startswith("brak")


def test_pulpit_krzyczy_o_niepobranych_fakturach(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    """Faktura kosztowa, której nikt nie pobrał, nie pojawi się w ŻADNEJ
    innej sekcji pulpitu — z punktu widzenia księgi ona nie istnieje.
    Dlatego milczenie automatu musi być widoczne na ekranie, a nie
    wyłącznie w wierszu poleceń, którego właściciel nie uruchamia."""
    from datetime import UTC, datetime

    sciezka_bazy = tmp_path / "test.db"
    conn = db.polacz(sciezka_bazy)
    db.migruj(conn)
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    conn.close()

    cfg = _cfg(tmp_path)
    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    zamknij_watek.append(watek)
    # Powłoka PRZED startem: od zadanie zlecone
    # wątkowi, który nie wie o żadnym podmiocie, jest ODMAWIANE zamiast
    # stemplowane NIP-em z `config.toml`. Ten test woła `watek.wykonaj`
    # wprost, z pominięciem okna, więc powłokę musi zgłosić sam — tak samo
    # jak robi to `OknoGlowne.__init__` w programie.
    watek.ustaw_powloke(KontekstPowloki(cfg.firma_nip))
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()

    ekran = EkranPulpit()
    qtbot.addWidget(ekran)

    with pomost_zadan.czekaj_na(qtbot, "pulpit", timeout=5000) as blok:
        watek.wykonaj("pulpit", polecenia.pobierz_dane_pulpitu, 2026)
    _id, dane = blok.args
    ekran.pokaz_dane(dane)

    assert "NIGDY" in ekran._etykieta_automat.text()
    assert "nieodliczony VAT" in ekran._etykieta_automat.text()

    # Po udanym pobraniu ostrzeżenie ma zniknąć — inaczej właściciel
    # nauczy się je pomijać wzrokiem i przegapi to prawdziwe.
    conn = db.polacz(sciezka_bazy)
    conn.execute(
        "INSERT INTO dziennik_zdarzen (ts, operacja, encja) "
        "VALUES (?, 'ksef_pull_koniec', 'ksef_pull')",
        (datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z"),),
    )
    conn.commit()
    conn.close()

    with pomost_zadan.czekaj_na(qtbot, "pulpit", timeout=5000) as blok:
        watek.wykonaj("pulpit", polecenia.pobierz_dane_pulpitu, 2026)
    _id, dane_po = blok.args
    ekran.pokaz_dane(dane_po)

    assert dane_po.automat_pobierania is None
    assert ekran._etykieta_automat.text() == ""


# --------------------------------------------------------------------
# Przebudowa wizualna — zapadki na ZMYŚLANIE
#
# Nowy układ (pasek procesu, kafelki KPI, stopka) dołożył na tym ekranie
# miejsca, w których łatwo pokazać liczbę albo stan, którego program nie
# zna. Testy niżej pilnują, że żadne z nich tego nie robi. To jest ta
# sama reguła, którą pilnują testy „Ładowanie…"/„NIE WIADOMO" wyżej,
# tylko zastosowana do elementów, których wtedy nie było.
# --------------------------------------------------------------------


def test_kroki_procesu_mowia_nie_wiadomo_a_nie_oczekuje(qtbot):
    """`uslugi.pulpit.DanePulpitu` NIE zawiera stanu żadnego z siedmiu
    kroków — sprawdzone polami tej struktury. Dopóki go nie zawiera, każdy
    krok ma mówić „NIE WIADOMO".

    „Oczekuje" znaczy „sprawdzone, jeszcze nie czas" i byłoby tu
    twierdzeniem, którego nikt nie sprawdził. MUTACJA: podmień w
    `KrokProcesu.__init__` `STAN_NIEZNANY` na `STAN_OCZEKUJE` — test
    spada."""
    from eliczydlo.gui.powloka import STAN_NIEZNANY
    from eliczydlo.gui.screens.pulpit import KROKI

    ekran = EkranPulpit()
    qtbot.addWidget(ekran)

    assert len(ekran._kroki) == len(KROKI) == 7
    for klucz, krok in ekran._kroki.items():
        assert krok._stan.property("stan") == STAN_NIEZNANY, (
            f"krok {klucz!r} twierdzi coś o swoim stanie, choć dane pulpitu "
            "stanu kroków nie zawierają"
        )
        assert "NIE WIADOMO" in krok._stan.text()


def test_kafelki_po_bledzie_nie_zostaja_z_kwota_sprzed_bledu(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    """Najgorszy możliwy wynik na tym ekranie: liczba wyglądająca na
    aktualną, opisująca stan sprzed awarii. Po `pokaz_blad` każdy
    kafelek ma mówić „NIE WIADOMO" — ani starej kwoty, ani zera.

    MUTACJA: usuń z `pokaz_blad` pętlę `for kafelek in ...
    ustaw_nieznana` — test spada, bo kafelek zostaje z kwotą
    wczytaną przed błędem."""
    sciezka_bazy = tmp_path / "test.db"
    conn = db.polacz(sciezka_bazy)
    db.migruj(conn)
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
        nazwa_kontrahenta="Gmina Testowa",
        opis="Faktura testowa",
        kwota_netto=Decimal("1234.00"),
        nip_pracodawcow=[],
    )
    conn.close()

    cfg = _cfg(tmp_path)
    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    zamknij_watek.append(watek)
    # Powłoka PRZED startem: od zadanie zlecone
    # wątkowi, który nie wie o żadnym podmiocie, jest ODMAWIANE zamiast
    # stemplowane NIP-em z `config.toml`. Ten test woła `watek.wykonaj`
    # wprost, z pominięciem okna, więc powłokę musi zgłosić sam — tak samo
    # jak robi to `OknoGlowne.__init__` w programie.
    watek.ustaw_powloke(KontekstPowloki(cfg.firma_nip))
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()

    ekran = EkranPulpit()
    qtbot.addWidget(ekran)

    with pomost_zadan.czekaj_na(qtbot, "pulpit", timeout=5000) as blok:
        watek.wykonaj("pulpit", polecenia.pobierz_dane_pulpitu, 2026)
    _id, dane = blok.args
    ekran.pokaz_dane(dane)

    # Najpierw dowód, że kwota tam W OGÓLE była — inaczej test przeszedłby
    # również na ekranie, który kafelków nie wypełnia nigdy.
    assert "1234,00" in ekran._kafelki["przychody"]._wartosc.text()

    ekran.pokaz_blad(ValueError("awaria testowa"))

    for klucz, kafelek in ekran._kafelki.items():
        tekst = kafelek._wartosc.text()
        assert tekst == "NIE WIADOMO", (
            f"kafelek {klucz!r} po błędzie pokazuje {tekst!r} zamiast NIE WIADOMO"
        )
        assert "1234,00" not in tekst


def test_kwota_kafelka_jest_polem_miesiaca_a_nie_suma_roku(qtbot):
    """Reguła 3 planu (`test_architektura.py`) zabrania `gui/**`
    importować `decimal`, bo GUI nie liczy. Kafelek pokazuje więc POLE
    ostatniego miesiąca, nie sumę wszystkich — i ten test to przybija,
    żeby ktoś kiedyś nie „poprawił" go na sumę, obchodząc regułę ręcznym
    dodawaniem napisów."""
    from eliczydlo.kpir.stan import StanKsiegi, StanMiesiaca
    from eliczydlo.uslugi.pulpit import DanePulpitu

    ekran = EkranPulpit()
    qtbot.addWidget(ekran)

    ekran.pokaz_dane(
        DanePulpitu(
            rok=2026,
            stan=StanKsiegi(
                rok=2026,
                remanent_istnieje=True,
                miesiace=(
                    StanMiesiaca("2026-07", True, Decimal("100.00"), Decimal("10.00")),
                    StanMiesiaca("2026-08", False, Decimal("200.00"), Decimal("20.00")),
                ),
            ),
            terminy=(),
            miesiace_bez_wpisow=(),
            blokady=(),
            automat_pobierania=None,
            rodzaj_ksiegi="kpir",
        )
    )

    # 200,00 (ostatni miesiąc), a NIE 300,00 (suma roku).
    assert ekran._kafelki["przychody"]._wartosc.text() == "200,00 zł"
    assert ekran._kafelki["koszty"]._wartosc.text() == "20,00 zł"
    assert "2026-08" in ekran._kafelki["przychody"]._podpis.text()


def test_pusta_ksiega_nie_daje_kafelka_z_zerem(qtbot):
    """Zero jest twierdzeniem („przychód wyniósł zero"), a księga bez ani
    jednego wpisu takiego twierdzenia nie uzasadnia — nie ma miesiąca, o
    którym można by cokolwiek powiedzieć."""
    from eliczydlo.kpir.stan import StanKsiegi
    from eliczydlo.uslugi.pulpit import DanePulpitu

    ekran = EkranPulpit()
    qtbot.addWidget(ekran)

    ekran.pokaz_dane(
        DanePulpitu(
            rok=2026,
            stan=StanKsiegi(rok=2026, remanent_istnieje=True, miesiace=()),
            terminy=(),
            miesiace_bez_wpisow=(),
            blokady=(),
            automat_pobierania=None,
            rodzaj_ksiegi="kpir",
        )
    )

    assert ekran._kafelki["przychody"]._wartosc.text() == "NIE WIADOMO"
    assert ekran._kafelki["koszty"]._wartosc.text() == "NIE WIADOMO"


def test_spolka_nie_dostaje_karty_stanu_ani_kafelkow_kpir(qtbot):
    """Spółka prowadzi księgi handlowe: dekrety, a nie wpisy KPiR. Karta „Stan księgi” (remanent, miesiące
    z przychodem i kosztem) oraz kafelki przychodu i kosztu są dla niej fałszem, więc się chowają. Kompletność
    miesięcy idzie z usługi. Ręcznie: 12 miesięcy okresu, 10 z dekretem, 12 − 10 = 2 bez dekretu."""
    from eliczydlo.kpir.stan import StanKsiegi
    from eliczydlo.uslugi.pulpit import DanePulpitu

    ekran = EkranPulpit()
    qtbot.addWidget(ekran)

    ekran.pokaz_dane(
        DanePulpitu(
            rok=2026,
            stan=StanKsiegi(rok=2026, remanent_istnieje=True, miesiace=()),
            terminy=(),
            miesiace_bez_wpisow=("2026-11", "2026-12"),
            blokady=(),
            automat_pobierania=None,
            rodzaj_ksiegi="ksiegi_handlowe",
            miesiace_w_zakresie=12,
            miesiace_z_dekretami=10,
        )
    )

    assert ekran._karta_stanu.isHidden()
    assert ekran._kafelki["przychody"].isHidden()
    assert ekran._kafelki["koszty"].isHidden()
    assert ekran._kafelki["miesiace"]._wartosc.text() == "10 z 12"
    assert "2 mies. bez dekretu" in ekran._kafelki["miesiace"]._podpis.text()


def test_baza_pusta_pokazuje_pusty_stan_mimo_terminow_kalendarzowych(qtbot):
    """`dane.terminy` NIE wchodzi do warunku stanu 3 —
    `uslugi.pulpit` liczy je z `terminarz.model.najblizsze` (reguły
    cykliczne ZUS/PIT/VAT), więc świeża instalacja ma je od razu i stary
    warunek `not dane.terminy` nigdy by się nie spełnił. Dowód, że
    `PustyStan` naprawdę się pokazuje mimo NIEPUSTYCH terminów."""
    from eliczydlo.kpir.stan import StanKsiegi
    from eliczydlo.terminarz.model import Termin
    from eliczydlo.uslugi.pulpit import DanePulpitu

    ekran = EkranPulpit()
    qtbot.addWidget(ekran)

    ekran.pokaz_dane(
        DanePulpitu(
            rok=2026,
            stan=StanKsiegi(rok=2026, remanent_istnieje=False, miesiace=()),
            terminy=(
                Termin(
                    data=date(2026, 9, 20),
                    opis="Składka ZUS",
                    data_ustawowa=date(2026, 9, 20),
                ),
            ),
            miesiace_bez_wpisow=(),
            blokady=(),
            automat_pobierania=None,
            rodzaj_ksiegi="kpir",
            nowy_podmiot=True,
        )
    )

    # `currentWidget is ekran._pusty_stan`, nie
    # `currentIndex == 1` — indeks jest szczegółem kolejności
    # `addWidget` w `_zbuduj_uklad`, milczący na przestawienie stron
    # stosu; nazwany widżet mówi WPROST, co ma być na wierzchu.
    assert ekran._stos_tresci.currentWidget() is ekran._pusty_stan
    assert ekran._pusty_stan.isVisibleTo(ekran)
    # tytuł „Pulpit — rok…” ma być
    # widoczny ZAWSZE, także w stanie 3, nad ilustracją. Wcześniej
    # siedział WEWNĄTRZ strony 0
    # `_stos_tresci`, więc znikał razem z całą normalną treścią, gdy
    # stos przełączał się na stronę `_pusty_stan` — jedyny z 28 ekranów
    # z tą wadą.
    assert ekran._naglowek_rok.isVisibleTo(ekran), (
        "tytuł ekranu zniknął razem ze schowaną treścią normalnego "
        "stanu — ma zostać nad stanem pustym"
    )
    assert ekran._naglowek_rok.text() == "Pulpit — rok 2026"


def test_baza_niepusta_nie_pokazuje_pustego_stanu(qtbot):
    """Kontrola dowodu: sam remanent (bez miesięcy) wystarcza, żeby
    `PustyStan` zszedł — inaczej mutacja usuwająca warunek w ogóle by nie
    czerwieniła żadnego testu."""
    from eliczydlo.kpir.stan import StanKsiegi
    from eliczydlo.uslugi.pulpit import DanePulpitu

    ekran = EkranPulpit()
    qtbot.addWidget(ekran)

    ekran.pokaz_dane(
        DanePulpitu(
            rok=2026,
            stan=StanKsiegi(rok=2026, remanent_istnieje=True, miesiace=()),
            terminy=(),
            miesiace_bez_wpisow=(),
            blokady=(),
            automat_pobierania=None,
            rodzaj_ksiegi="kpir",
        )
    )

    # patrz uzasadnienie w teście wyżej.
    assert ekran._stos_tresci.currentWidget() is not ekran._pusty_stan
    assert not ekran._pusty_stan.isVisibleTo(ekran)


def test_pusty_rok_dzialajacej_firmy_pokazuje_zaleglosci_a_stopka_ich_nie_przeczy(qtbot):
    """2 stycznia nie ma jeszcze remanentu ani wpisu 2027, a DRA za listopad 2026 jest po terminie:
    ekran pokazuje treść, a stopka liczy zaległość."""
    from eliczydlo.kpir.stan import StanKsiegi
    from eliczydlo.uslugi.pulpit import DanePulpitu
    from eliczydlo.uslugi.zaleglosci import Nieustalone, Zaleglosci

    ekran = EkranPulpit()
    qtbot.addWidget(ekran)

    ekran.pokaz_dane(
        DanePulpitu(
            rok=2027,
            stan=StanKsiegi(rok=2027, remanent_istnieje=False, miesiace=()),
            terminy=(),
            miesiace_bez_wpisow=(),
            blokady=(),
            automat_pobierania=None,
            rodzaj_ksiegi="kpir",
            zaleglosci=Zaleglosci(na_dzien=date(2027, 1, 2), pozycje=(), nie_sprawdzono=(Nieustalone("2026-11", "ZUS DRA", "brak danych"),)),
        )
    )

    assert ekran._stos_tresci.currentWidget() is not ekran._pusty_stan
    assert ekran.pigulka_stopki.tekst() == "1 do sprawdzenia"


def test_rok_inny_niz_biezacy_z_wpisami_nie_pokazuje_kompletnosci_ani_braku_luk(qtbot):
    """Rok 2025 z wpisami za dwa miesiące: okno nie liczy luk, więc kafelek może mieć NIE WIADOMO, a lista luk
    także. Nie „2 z 2” i nie „Brak luk do dziś.”, bo to byłoby twierdzenie o kompletności, której nie liczono."""
    from eliczydlo.kpir.stan import StanKsiegi, StanMiesiaca
    from eliczydlo.uslugi.pulpit import NAPIS_LUK_NIE_LICZONYCH, DanePulpitu

    ekran = EkranPulpit()
    qtbot.addWidget(ekran)

    ekran.pokaz_dane(
        DanePulpitu(
            rok=2025,
            stan=StanKsiegi(
                rok=2025,
                remanent_istnieje=True,
                miesiace=(
                    StanMiesiaca("2025-03", True, Decimal("1000"), Decimal("0")),
                    StanMiesiaca("2025-04", True, Decimal("0"), Decimal("0")),
                ),
            ),
            terminy=(),
            miesiace_bez_wpisow=(),
            blokady=(),
            automat_pobierania=None,
            rodzaj_ksiegi="kpir",
            miesiace_liczone=False,
        )
    )

    assert ekran._kafelki["miesiace"]._wartosc.text() == "NIE WIADOMO"
    assert ekran._lista_luki.count() == 1
    assert ekran._lista_luki.item(0).text() == NAPIS_LUK_NIE_LICZONYCH


def test_kazdy_krok_procesu_prowadzi_do_istniejacego_ekranu(qtbot, tmp_path):
    """Siedem kroków to siedem ekranów, które program ma. Klucz jest
    zwykłym stringiem, więc literówka daje krok, który po kliknięciu nic
    nie robi — i nikt się o tym nie dowie, bo brak reakcji wygląda jak
    brak reakcji.

    MUTACJA: zmień w `KROKI` klucz `"kontrola"` na `"kontrolla"` — test
    spada."""
    from eliczydlo.gui.okno_glowne import _GRUPY, _GRUPY_DOLNE
    from eliczydlo.gui.screens.pulpit import KROKI

    klucze_ekranow = set()
    for grupa in _GRUPY + _GRUPY_DOLNE:
        if grupa.klucz:
            klucze_ekranow.add(grupa.klucz)
        for pozycja in grupa.dzieci:
            klucze_ekranow.add(pozycja.klucz)

    brakujace = [k for _n, k, _e, _i in KROKI if k not in klucze_ekranow]
    assert not brakujace, (
        f"kroki procesu prowadzą do nieistniejących ekranów: {brakujace}"
    )


def test_pokaz_blad_zdejmuje_zaleglosci_i_uwage_sprzed_bledu(qtbot):
    """Zaległość ZUS i uwaga o terminach sprzed błędu odczytu nie mogą zostać obok „NIE WIADOMO”:
    właścicielka zobaczyłaby zaległość jako aktualną i mogłaby zapłacić drugi raz. `pokaz_blad` ma je schować.
    Kwota i termin z zaległości nie są tu liczone; test sprawdza, że tekst znika."""
    from eliczydlo.kpir.stan import StanKsiegi
    from eliczydlo.uslugi.pulpit import DanePulpitu
    from eliczydlo.uslugi.zaleglosci import Nieustalone, Zaleglosci

    ekran = EkranPulpit()
    qtbot.addWidget(ekran)
    ekran.pokaz_dane(
        DanePulpitu(
            rok=2027,
            stan=StanKsiegi(rok=2027, remanent_istnieje=True, miesiace=()),
            terminy=(),
            miesiace_bez_wpisow=(),
            blokady=(),
            automat_pobierania=None,
            rodzaj_ksiegi="kpir",
            terminy_uwaga="Terminów nie policzono: test",
            zaleglosci=Zaleglosci(
                na_dzien=date(2027, 1, 2),
                pozycje=(),
                nie_sprawdzono=(Nieustalone("2026-11", "ZUS DRA", "brak danych"),),
            ),
        )
    )
    assert ekran._po_terminie.text() == "Nie ustalono za 2026-11: brak danych"
    assert not ekran._uwaga_terminow.isHidden()

    ekran.pokaz_blad(ValueError("awaria testowa"))

    assert ekran._po_terminie.text() == ""
    assert ekran._po_terminie.isHidden()
    assert ekran._uwaga_terminow.text() == ""
    assert ekran._uwaga_terminow.isHidden()


def test_pokaz_dane_wypelnia_uwage_terminow_i_blokady(qtbot):
    """Uwaga o niepełnej liście terminów (spółka bez okresu obrotowego) i lista blokad muszą trafić na ekran.
    Bez tej asercji usunięcie `_uwaga_terminow.setVisible(...)` albo wypełniania `_lista_blokady` nie czerwieniłoby
    żadnego testu w tym pliku."""
    from eliczydlo.kpir.stan import StanKsiegi
    from eliczydlo.uslugi.pulpit import DanePulpitu

    ekran = EkranPulpit()
    qtbot.addWidget(ekran)
    # Najpierw pusta uwaga: etykieta ma być schowana. Bez tego kroku test nie odróżniłby „nie pokazano” od „pokazano”.
    ekran.pokaz_dane(
        DanePulpitu(
            rok=2026,
            stan=StanKsiegi(rok=2026, remanent_istnieje=True, miesiace=()),
            terminy=(),
            miesiace_bez_wpisow=(),
            blokady=(),
            automat_pobierania=None,
            rodzaj_ksiegi="kpir",
        )
    )
    assert ekran._uwaga_terminow.isHidden()

    ekran.pokaz_dane(
        DanePulpitu(
            rok=2026,
            stan=StanKsiegi(rok=2026, remanent_istnieje=True, miesiace=()),
            terminy=(),
            miesiace_bez_wpisow=(),
            blokady=("Brak numeru KRS w config.toml",),
            automat_pobierania=None,
            rodzaj_ksiegi="kpir",
            terminy_uwaga="Terminów nie policzono: brak okresu obrotowego",
        )
    )

    assert ekran._uwaga_terminow.text() == "Terminów nie policzono: brak okresu obrotowego"
    assert not ekran._uwaga_terminow.isHidden()
    assert ekran._lista_blokady.count() == 1
    assert ekran._lista_blokady.item(0).text() == "Brak numeru KRS w config.toml"


# ---------------------------------------------------------------------
# Nagłówek karty luk: „dekrety" dla ksiąg rachunkowych, „wpisy" dla KPiR
# (— rozgałęzienie istniało
# bez ani jednego testu)
# ---------------------------------------------------------------------


def _dane_pulpitu_podmiotu(qtbot, pomost_zadan, tmp_path, katalog: str, forma: str):
    """Dane pulpitu policzone PRAWDZIWĄ drogą okna: `WatekBazy` ->
    `polecenia.pobierz_dane_pulpitu` -> `uslugi.pulpit.dane_pulpitu`.

    Podmiot zakładany procedurą startu, nie ręcznym `Konfiguracja`:
    rozgałęzienie, o które tu chodzi, biegnie po polu formy prawnej
    z `config.toml`, więc config zbudowany obok szablonu mierzyłby
    fikstury, a nie program."""
    from eliczydlo.core import config as core_config
    from eliczydlo.uslugi import inicjacja
    from tests.conftest import kontekst_testowy

    wynik = inicjacja.zaloz_podmiot(
        tmp_path / katalog,
        kontekst=kontekst_testowy(f"założenie podmiotu {forma}"),
        nip="1122003017",
        nazwa=f"Podmiot {forma}",
        data_rozpoczecia=date(2026, 1, 1),
        forma_prawna=forma,
    )
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    watek = WatekBazy(cfg, wynik.sciezka_bazy)
    pomost_zadan.sledz(watek)
    watek.ustaw_powloke(KontekstPowloki(cfg.firma_nip))
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    try:
        with pomost_zadan.czekaj_na(qtbot, "pulpit", timeout=10000) as blok:
            watek.wykonaj("pulpit", polecenia.pobierz_dane_pulpitu, 2026)
        _id, dane = blok.args
    finally:
        watek.zatrzymaj()
        watek.wait()
    return dane


@pytest.mark.parametrize(
    ("forma", "oczekiwany_naglowek"),
    [("sp_zoo", "Miesiące bez dekretów"), ("jdg", "Miesiące bez wpisów")],
)
def test_naglowek_luk_nazywa_ksiege_tego_podmiotu(
    qtbot, tmp_path, pomost_zadan, _rejestr_podmiotow_pod_tmp, forma, oczekiwany_naglowek
):
    """Spółka `kpir_wpis` nie ma i mieć nie powinna, więc nagłówek
    „Miesiące bez wpisów" sugerowałby jej czytanie z rejestru, którego
    `uslugi.pulpit` dla tego toru świadomie nie dotyka.

    Rozgałęzienie (`gui/screens/pulpit.py`, `dane.rodzaj_ksiegi ==
    _KSIEGI_HANDLOWE`) istniało od bez ani jednego testu.
    Obie gałęzie są tu mierzone naraz, bo test jednej z nich
    przechodziłby także dla nagłówka zaszytego na stałe.

    MUTACJA-DOWOD: usuń warunek w `pokaz_dane` i zostaw sam napis
    „Miesiące bez wpisów" — przypadek `sp_zoo` czerwienieje."""
    dane = _dane_pulpitu_podmiotu(qtbot, pomost_zadan, tmp_path, f"firma-{forma}", forma)

    ekran = EkranPulpit()
    qtbot.addWidget(ekran)
    ekran.pokaz_dane(dane)

    assert ekran._naglowek_bez_wpisow.text() == oczekiwany_naglowek


def test_naglowek_luk_ryczaltu_nazywa_ewidencje(qtbot):
    """Ryczałt nie prowadzi KPiR, więc luki to miesiące bez przychodu w ewidencji przychodów, pod tym samym
    nagłówkiem co w CLI. Przed poprawką okno pisało „Miesiące bez wpisów”, bo gałąź zależała tylko od rodzaju księgi."""
    from eliczydlo.kpir.stan import StanKsiegi
    from eliczydlo.uslugi.pulpit import DanePulpitu
    from eliczydlo.uslugi.zaleglosci import Zaleglosci

    ekran = EkranPulpit()
    qtbot.addWidget(ekran)
    ekran.pokaz_dane(
        DanePulpitu(
            rok=2027,
            stan=StanKsiegi(rok=2027, remanent_istnieje=False, miesiace=()),
            terminy=(),
            miesiace_bez_wpisow=("2027-02",),
            blokady=(),
            automat_pobierania=None,
            rodzaj_ksiegi="kpir",
            zaleglosci=Zaleglosci(na_dzien=date(2027, 2, 15), pozycje=(), nie_sprawdzono=()),
            ryczalt=True,
        )
    )

    assert ekran._naglowek_bez_wpisow.text() == "Miesiące bez przychodu w ewidencji"
    assert ekran._lista_luki.count() == 1
    assert ekran._lista_luki.item(0).text() == "2027-02"


@pytest.mark.parametrize(
    ("miesiace_bez", "z_przychodem", "wszystkie", "podpis"),
    [
        (("2027-02",), 2, 3, "1 mies. bez przychodu w ewidencji."),
        ((), 3, 3, "Każdy miesiąc do dziś ma przychód w ewidencji."),
    ],
)
def test_kafelek_miesiecy_ryczaltu_liczy_z_ewidencji(qtbot, miesiace_bez, z_przychodem, wszystkie, podpis):
    """Ryczałtowiec: kafelek liczy z ewidencji przychodów (`miesiace_z_dekretami`, `miesiace_w_zakresie`), a nie z pustego
    stanu KPiR. Styczeń i marzec z przychodem przy dzisiejszym 15.03.2027 dają „2 z 3” i jeden miesiąc bez przychodu.
    Przed poprawką kafelek liczył z KPiR: „0 z 1”, a przy trzech miesiącach z przychodem „0 z 0”."""
    from eliczydlo.kpir.stan import StanKsiegi
    from eliczydlo.uslugi.pulpit import DanePulpitu
    from eliczydlo.uslugi.zaleglosci import Zaleglosci

    ekran = EkranPulpit()
    qtbot.addWidget(ekran)
    ekran.pokaz_dane(
        DanePulpitu(
            rok=2027,
            stan=StanKsiegi(rok=2027, remanent_istnieje=False, miesiace=()),
            terminy=(),
            miesiace_bez_wpisow=miesiace_bez,
            blokady=(),
            automat_pobierania=None,
            rodzaj_ksiegi="kpir",
            zaleglosci=Zaleglosci(na_dzien=date(2027, 3, 15), pozycje=(), nie_sprawdzono=()),
            ryczalt=True,
            miesiace_w_zakresie=wszystkie,
            miesiace_z_dekretami=z_przychodem,
        )
    )

    kafelek = ekran._kafelki["miesiace"]
    assert kafelek._wartosc.text() == f"{z_przychodem} z {wszystkie}"
    assert kafelek._podpis.text() == podpis


def test_pulpit_pokazuje_zaleglosci_i_okresy_nieustalone(qtbot):
    """Okres, którego program nie umiał rozstrzygnąć
    (`Zaleglosci.nie_sprawdzono`), jest w oknie jak zaległość — cisza
    wyglądałaby jak „nic nie zalega”."""
    from eliczydlo.kpir.stan import StanKsiegi
    from eliczydlo.uslugi.pulpit import DanePulpitu
    from eliczydlo.uslugi.zaleglosci import Nieustalone, Zaleglosc, Zaleglosci

    zaleglosc = Zaleglosc(
        obowiazek="ZUS DRA",
        czego_brak="złożenie",
        okres="2026-08",
        termin=date(2026, 9, 21),
        termin_ustawowy=date(2026, 9, 20),
        dni_po_terminie=10,
        brakuje=None,
        zdanie="ZUS DRA za 2026-08: brak złożenia w bazie.",
        naprawa="zlozenia dodaj",
    )
    ekran = EkranPulpit()
    qtbot.addWidget(ekran)

    ekran.pokaz_dane(
        DanePulpitu(
            rok=2026,
            stan=StanKsiegi(rok=2026, remanent_istnieje=True, miesiace=()),
            terminy=(),
            miesiace_bez_wpisow=(),
            blokady=(),
            automat_pobierania=None,
            rodzaj_ksiegi="kpir",
            zaleglosci=Zaleglosci(
                na_dzien=date(2026, 10, 1),
                pozycje=(zaleglosc,),
                nie_sprawdzono=(
                    Nieustalone(
                        "2026-07", "JPK_V7M", "JPK_V7M: brak profilu podatkowego"
                    ),
                ),
            ),
        )
    )

    tekst = ekran._po_terminie.text()
    assert "ZUS DRA za 2026-08: brak złożenia w bazie." in tekst
    assert "Po terminie od" not in tekst
    assert "Nie ustalono za 2026-07: JPK_V7M: brak profilu podatkowego" in tekst
    assert not ekran._po_terminie.isHidden()


def test_pulpit_pokazuje_odsetki_i_odmowe_odsetek(qtbot):
    """Okno pokazuje zdanie z `Zaleglosc.zdanie`, a odsetki i odmowa są w nim
    od usługi, więc kwota 89 zł i zdanie odmowy trafiają na ekran."""
    from eliczydlo.kpir.stan import StanKsiegi
    from eliczydlo.uslugi.pulpit import DanePulpitu
    from eliczydlo.uslugi.zaleglosci import Zaleglosc, Zaleglosci, _z_odsetkami

    def zaleglosc(brakuje: str, termin: date) -> Zaleglosc:
        return Zaleglosc(
            obowiazek="Zaliczka PIT-36L",
            czego_brak="wpłata",
            okres="2026-10",
            termin=termin,
            termin_ustawowy=termin,
            dni_po_terminie=0,
            brakuje=Decimal(brakuje),
            zdanie="Zaliczka PIT-36L za 2026-10: w ewidencji wpłat brakuje.",
            naprawa="",
        )

    ekran = EkranPulpit()
    qtbot.addWidget(ekran)
    ekran.pokaz_dane(
        DanePulpitu(
            rok=2026,
            stan=StanKsiegi(rok=2026, remanent_istnieje=True, miesiace=()),
            terminy=(),
            miesiace_bez_wpisow=(),
            blokady=(),
            automat_pobierania=None,
            rodzaj_ksiegi="kpir",
            zaleglosci=Zaleglosci(
                na_dzien=date(2026, 12, 21),
                pozycje=(
                    _z_odsetkami(zaleglosc("10000", date(2026, 11, 20)), date(2026, 12, 21)),
                    # Termin przed 8.05.2025: brak okna stawki w rejestrze, więc odsetki to odmowa.
                    _z_odsetkami(zaleglosc("500", date(2025, 5, 6)), date(2026, 3, 20)),
                ),
                nie_sprawdzono=(),
            ),
        )
    )

    tekst = ekran._po_terminie.text()
    assert "Odsetki za zwłokę do 21.12.2026: 89,00 zł." in tekst
    assert "Odsetek za zwłokę program nie liczy" in tekst
