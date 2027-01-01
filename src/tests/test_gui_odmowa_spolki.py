"""Odmowa toru KPiR DOCHODZI DO OKNA jako komunikat, nie jako ślad stosu

Do brama `uslugi.kpir.wymagaj_kpir` stała WYŁĄCZNIE w
dyspozytorze wiersza poleceń (`__main__._brama_kpir`), a `gui/polecenia.py`
— jedyny adapter, przez który okno woła usługi — nie wołał jej ani razu.
Skutek zmierzony w piaskownicy: ekran `Podatki` spółki z o.o. wypisywał
kartę „Składka zdrowotna — 432,54 zł", czyli minimalną składkę
PRZEDSIĘBIORCY z art. 81 ustawy o świadczeniach opieki zdrowotnej —
zobowiązanie, którego spółka nie ma w żadnej kwocie.

Ten plik mierzy TRZY rzeczy, których nie widać w tekście źródłowym:

1. `gui.polecenia.pobierz_dane_zaliczki` na konfiguracji spółki podnosi
   odmowę, a nie zwraca liczbę.
2. Ta odmowa, pokazana kontraktem `dialogi.pokaz_blad_domenowy`, ma
   tytuł = nazwa typu i treść = zdanie dla właściciela, bez śladu stosu
   (ten pokazuje wyłącznie `pokaz_blad_krytyczny`).
3. Ekran „Rozliczenie miesiąca > Wyliczenia" spółki NIE jest już
   odmową — po paczce liczy zaliczkę CIT i VAT.

Punkt 3 zastąpił dawny pomiar „odmowa dochodzi do okna jako jeden
komunikat". Ten test asertował na
`EkranWyliczeniaMiesiaca` odmowę `KonfiguracjaError`, którą 
z tego ekranu USUNĘŁA: na bramce nr 5 padał `TimeoutError` w oczekiwaniu
na sygnał `blad`, bo żaden błąd już nie przychodził. Granica `gui ->
uslugi` jest nadal zamknięta i nadal mierzona — punktem 1, na adapterze,
czyli tam, gdzie odmowa naprawdę stoi.

Droga okna mierzona jest na `EkranWyliczeniaMiesiaca`, a NIE na
`EkranPodatki` — poprawka. `EkranPodatki` istnieje
wyłącznie dla KPiR (`okno_glowne.py`: `EkranPodatki if kpir else
None`), więc cokolwiek mierzonego na nim opisywałoby ekran, którego okno
spółki w ogóle nie buduje. „Wyliczenia" są w nawigacji OBU form
prawnych.

Okno liczone jest zapadką `zapadka_okien_bledu` z `conftest.py`, która
podmienia `QMessageBox.exec` na prawdziwej klasie — ten sam mechanizm, co
w `test_gui_router_bledow.py`.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.ksiegi import osoba
from eliczydlo.bledy import KonfiguracjaError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi import pokaz_blad_domenowy
from eliczydlo.gui.okno_glowne import OknoGlowne
from eliczydlo.gui.screens.wyliczenia_miesiaca import EkranWyliczeniaMiesiaca
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.ksiegi.dziennik import PozycjaDekretu
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from tests.stare_fikstury import (
    NIP_TESTOWY,
    kontekst_testowy,
    potwierdz_stawke_cit_testowo,
    uzupelnij_braki_konfiguracji,
)

#: Rok 2026, bo `screens.podatki._przelicz_zaliczke` sprawdza
#: `stawki.czy_dostepne(rok)` PRZED zleceniem polecenia i dla roku bez
#: zakodowanych stawek pokazuje własne ostrzeżenie, nie wysyłając nic do
#: wątku roboczego — test na roku 2027 mierzyłby tamtą bramkę, nie tę.
_START = date(2026, 1, 1)
_MIESIAC = "2026-02"
_DZIEN_DEKRETU = date(2026, 2, 10)


@pytest.fixture
def spolka(tmp_path):
    """Spółka z o.o. założona PROCEDURĄ STARTU — gałąź `sp_zoo` szablonu
    `config.toml` nie ma sekcji `[podatnik]`, więc ręcznie zbudowana
    `Konfiguracja` przepuściłaby kod, który na prawdziwym configu spółki
    i tak by się wywrócił."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=_START,
        forma_prawna="sp_zoo",
    )
    # Szablon zostawia pola do uzupełnienia (m.in. status VAT); okno odmawia ich odczytu, więc podmiot
    # testowy ma być gotowy do pracy, jak w pozostałych testach okien.
    uzupelnij_braki_konfiguracji(wynik.plik_config)
    return core_config.wczytaj(sciezka_config=wynik.plik_config), wynik.sciezka_bazy


@pytest.fixture
def spolka_z_ksiegami(spolka):
    """Ta sama spółka, ale z KOMPLETEM przesłanek kroku 4: otwarty okres
    obrotowy 2026, zasiany plan kont, kartoteka podatkowa CIT i jeden
    zaksięgowany dekret w mierzonym miesiącu.

    Bez każdej z tych czterech rzeczy `stan_miesiaca` daje krokowi 4
    status „Zablokowane" albo „Oczekuje", ekran zatrzymuje się na
    banerze i nie dochodzi do `_pokaz_wyliczenia` — czyli mierzyłby
    bramkę, a nie rozgałęzienie kart. Dekret jest ZATWIERDZONY i
    ZAKSIĘGOWANY (`uslugi.ksiegi.zaksieguj_dekret` robi oba kroki
    naraz), bo dekret roboczy blokuje wysyłkę i zmieniłby stan
    kroku, o który tu nie chodzi."""
    cfg, sciezka_bazy = spolka
    conn = db.polacz(sciezka_bazy)
    try:
        kontekst = kontekst_testowy("przygotowanie ksiąg spółki")
        uslugi_ksiegi.otworz_okres_obrotowy(
            conn,
            kontekst=kontekst,
            nazwa="2026",
            data_od=_START,
            data_do=date(2026, 12, 31),
        )
        osoba.ustal(conn, nazwa="Anna Testowa", od=_START)
        uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=_START)
        uslugi_cit.ustal_profil(
            conn,
            kontekst=kontekst,
            obowiazuje_od=_START,
            status_podatnika="maly",
            czestotliwosc_zaliczek="miesieczna",
            podstawa="przychód 2025 poniżej limitu — protokół ZW nr 1/2026",
        )
        potwierdz_stawke_cit_testowo(conn)
        uslugi_ksiegi.zaksieguj_dekret(
            conn,
            kontekst=kontekst,
            data_operacji=_DZIEN_DEKRETU,
            data_zaksiegowania=_DZIEN_DEKRETU,
            opis="Sprzedaż usługi — dekret testowy",
            pozycje=[
                PozycjaDekretu(konto_numer="130", strona="Wn", kwota=Decimal("500.00")),
                PozycjaDekretu(konto_numer="700", strona="Ma", kwota=Decimal("500.00")),
            ],
        )
    finally:
        conn.close()
    return cfg, sciezka_bazy


def test_adapter_okna_odmawia_spolce_zamiast_liczyc_zaliczke(spolka):
    """Kryterium odbioru dla okna: `polecenia.pobierz_dane_zaliczki`
    na spółce ma ZWRÓCIĆ ODMOWĘ, a nie liczbę.

    Adapter jest wołany WPROST, z pominięciem wątku roboczego i ekranu —
    dokładnie po to, żeby dowód dotyczył granicy `gui -> uslugi`, a nie
    tego, czy jakiś ekran zdążył się narysować."""
    cfg, sciezka_bazy = spolka
    conn = db.polacz(sciezka_bazy)
    try:
        with pytest.raises(KonfiguracjaError) as odmowa:
            polecenia.pobierz_dane_zaliczki(
                cfg, conn, _MIESIAC, kontekst=kontekst_testowy("zaliczka")
            )
    finally:
        conn.close()

    tresc = str(odmowa.value)
    assert "sp_zoo" in tresc
    assert "CO ZROBIĆ" in tresc


def test_okno_spolki_z_okresem_pokazuje_zaliczke_cit_bez_okna_bledu(
    qtbot, spolka_z_ksiegami, pomost_zadan, zapadka_okien_bledu
):
    """Druga strona tej samej granicy — ekran „Wyliczenia" spółki NIE
    JEST już odmową.

    Do ten ekran liczył spółce PIT-36L i składkę zdrowotną
    (`uslugi.podatki.dane_zaliczki`), a po odmawiał. rozgałęziła
    `uslugi.rozliczenie.wyliczenia_miesiaca` po formie prawnej, więc
    spółka z otwartym okresem obrotowym, kartoteką CIT i dekretem
    dostaje tu DWIE karty (zaliczka CIT i VAT) plus zdania „nie
    dotyczy". Test odmowy w tym miejscu asertował zachowanie, którego
    program już nie ma — na bramce nr 5 padał `TimeoutError` w linii
    oczekiwania na sygnał `blad`, bo żaden błąd nie przychodził.

    Dowód ODMOWY zostaje tam, gdzie odmowa naprawdę stoi:
    `test_adapter_okna_odmawia_spolce_zamiast_liczyc_zaliczke` wyżej
    (`polecenia.pobierz_dane_zaliczki`, brama `uslugi.kpir.wymagaj_kpir`).

    Mierzone jest CZTERO rzeczy naraz, bo wszystkie cztery były zepsute
    albo niezmierzone:
    1. przyjście `wynik_gotowy`, nie `blad`;
    2. ZERO okien komunikatu (zapadka `zapadka_okien_bledu`) — zwłaszcza
       zero `ValueError`, którym kończyło się `pit, skladka, vat =
       wyliczenia.pozycje` na dwuelementowej krotce spółki;
    3. karta „Zaliczka CIT" widoczna, karta „Składka zdrowotna"
       SCHOWANA — nie pusta, tylko nieobecna;
    4. zdania `nie_dotyczy` wypisane pod kartami."""
    cfg, sciezka_bazy = spolka_z_ksiegami
    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    try:
        stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
        okno = OknoGlowne(cfg, watek, stan)
        qtbot.addWidget(okno)
        ekran = okno._ekran_wyliczenia_miesiaca
        assert isinstance(ekran, EkranWyliczeniaMiesiaca), (
            "okno spółki ma budować ekran Wyliczenia — krok 4 z siedmiu"
        )

        ekran._pole_okres.setText(_MIESIAC)
        # Dwa zlecenia idą po sobie (`_POL_STAN` -> `_POL_WYLICZENIA`)
        # przez jedną, kolejkowaną FIFO obsługę wątku bazy — czekamy
        # NAZWANE na drugie, żeby asercje nie czytały ekranu w połowie.
        with qtbot.waitSignal(
            pomost_zadan.wynik_gotowy,
            timeout=10000,
            check_params_cb=lambda id_p, _w: id_p == "wyliczenia_dane",
        ):
            ekran._przycisk_pokaz.click()

        assert not list(zapadka_okien_bledu), (
            "ekran Wyliczenia spółki ma się policzyć BEZ ani jednego okna "
            f"komunikatu — zapadka złapała: {list(zapadka_okien_bledu)}"
        )
        assert not zapadka_okien_bledu.statyczne, (
            f"i bez okien statycznych: {zapadka_okien_bledu.statyczne}"
        )

        wyliczenia = ekran._wyliczenia
        assert wyliczenia is not None
        assert [p.nazwa for p in wyliczenia.pozycje] == ["Zaliczka CIT", "VAT"]

        # Karty są SLOTAMI w kolejności rysowania, a nie nazwanymi
        # podatkami: tytuł przychodzi z `PozycjaWyliczenia.nazwa`, więc
        # dla spółki slot pierwszy niesie zaliczkę CIT, a drugi VAT.
        assert [k.title() for k in ekran._karty[:2]] == ["Zaliczka CIT", "VAT"]
        assert all(k.isVisibleTo(ekran) for k in ekran._karty[:2])
        # Trzeci slot jest SCHOWANY, nie pusty — puste miejsce po
        # składce zdrowotnej czytałoby się jak „program tego jeszcze nie
        # policzył".
        assert not ekran._karty[2].isVisibleTo(ekran)
        assert "Składka zdrowotna" not in [k.title() for k in ekran._karty[:2]]

        nie_dotyczy = ekran._etykieta_nie_dotyczy.text()
        assert ekran._etykieta_nie_dotyczy.isVisibleTo(ekran)
        assert "Składka zdrowotna — nie dotyczy spółki z o.o." in nie_dotyczy
        assert "PIT-36L — nie dotyczy spółki z o.o." in nie_dotyczy
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_okno_odmowy_nie_pokazuje_sladu_stosu(qapp, zapadka_okien_bledu):
    """Kontrakt `pokaz_blad_domenowy` sprawdzony wprost na odmowie toru KPiR:
    tytuł = kod przyczyny, treść = zdanie dla właściciela, zero
    `setDetailedText` ze śladem stosu (to ma tylko
    `pokaz_blad_krytyczny`)."""
    odmowa = KonfiguracjaError("Podmiot o forma_prawna = 'sp_zoo' ...", kod="konfiguracja.forma_prawna_bez_kpir")

    pokaz_blad_domenowy(None, odmowa)

    assert len(zapadka_okien_bledu) == 1
    assert zapadka_okien_bledu[0].tytul == "konfiguracja.forma_prawna_bez_kpir"
    assert zapadka_okien_bledu[0].tekst == "Podmiot o forma_prawna = 'sp_zoo' ..."
