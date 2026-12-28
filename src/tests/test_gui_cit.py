"""Ekran „Podatki i deklaracje > Podatek CIT".
`QT_QPA_PLATFORM=offscreen` domyślnie
w `conftest.py`.

Dwa kryteria odbioru:
1. Kliknięcie „Policz zaliczkę" woła `uslugi.cit.zaliczka` — podwójny
   `polecenia`-spy: pierwszy owija `polecenia.policz_zaliczke_cit` (dowód,
   że ekran woła WŁAŚNIE ten adapter), drugi podmienia
   `uslugi.cit.zaliczka` (dowód, że adapter faktycznie woła usługę, a nie
   liczy sam) — a ekran (`screens/cit.py`) NIE importuje `decimal` (test
   lokalny niżej ORAZ reguła 3 w `test_architektura.py`).
2. Budowa okna dla `rodzaj_ksiegi = "kpir"` NIE tworzy `EkranCit` — pięć
   asercji zupełności nawigacji w `OknoGlowne.__init__` (ok. :694-738)
   pilnuje, żeby pozycja i zbudowany ekran nigdy się nie rozjechały.

MUTACJA-DOWOD — dwa cele, każdy do zmierzenia (mutacja, bieg czerwony,
cofnięcie, bieg zielony):
  1. Dopisanie `from decimal import Decimal` do `screens/cit.py` —
     czerwieni `test_ekran_nie_importuje_decimal` w tym pliku ORAZ
     `test_regula_3_gui_nie_importuje_decimal_ani_stawek_podatkowych` w
     `test_architektura.py`.
  2. `okno_glowne.OknoGlowne.__init__` — `EkranCit(cfg, watek)` budowany
     bezwarunkowo (bez `if ksiegi_handlowe`) — czerwieni asercję „okno
     zbudowało ekrany spoza nawigacji" przy budowie okna JDG w
     `test_okno_jdg_nie_buduje_ekranu_cit`.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

import ast
import inspect
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from eliczydlo.ksiegi import osoba
from eliczydlo.core import db
from eliczydlo.gui import okno_glowne as okno_glowne_modul
from eliczydlo.gui import polecenia
from eliczydlo.gui.okno_glowne import OknoGlowne
from eliczydlo.gui.screens import cit as cit_modul
from eliczydlo.gui.screens.cit import EkranCit
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.podatki import cit as podatki_cit
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from tests.conftest import kontekst_testowy, potwierdz_stawke_cit_testowo


# --- reguła architektury, zmierzona lokalnie na tym jednym pliku -------


def test_ekran_nie_importuje_decimal():
    """Stawka, dochód i kwoty przychodzą już sformatowane napisami z
    `gui.polecenia`, ekran tylko je pokazuje. Import `decimal` tutaj
    byłby dowodem, że ekran zaczął liczyć sam."""
    sciezka = Path(inspect.getfile(EkranCit))
    drzewo = ast.parse(sciezka.read_text(encoding="utf-8"), filename=str(sciezka))
    naruszenia = []
    for node in ast.walk(drzewo):
        if isinstance(node, ast.Import):
            naruszenia.extend(
                a.name for a in node.names if a.name.startswith("decimal")
            )
        elif isinstance(node, ast.ImportFrom) and node.module == "decimal":
            naruszenia.append("decimal")
    assert not naruszenia, f"{sciezka} importuje decimal: {naruszenia}"


# --- budowa okna: fixture dwóch podmiotów istnieje już w conftest -----


def _okno(qtbot, pomost_zadan, wynik) -> tuple[OknoGlowne, WatekBazy]:
    from eliczydlo.core import config as core_config

    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    watek = WatekBazy(cfg, cfg.sciezka("baza_danych"))
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    stan = StanAplikacji(rok_domyslny=2027, srodowisko_domyslne="test")
    okno = OknoGlowne(cfg, watek, stan)
    qtbot.addWidget(okno)
    return okno, watek


def _etykiety(okno: OknoGlowne) -> list[str]:
    return [okno._nawigacja.item(i).text() for i in range(okno._nawigacja.count())]


def _otworz_okres(sciezka_bazy: Path, nip: str) -> None:
    """Jeden okres obrotowy 2027 — bez niego adaptery zaliczki i
    zestawienia rocznego odmawiają (`_okres_ostatni` zwraca `None`)."""
    conn = db.polacz(sciezka_bazy)
    try:
        uslugi_ksiegi.otworz_okres_obrotowy(
            conn,
            kontekst=kontekst_testowy(reason="test ekranu CIT", nip=nip),
            nazwa="2027",
            data_od=date(2027, 1, 1),
            data_do=date(2027, 12, 31),
        )
        osoba.ustal(conn, nazwa="Anna Testowa", od=date(2027, 1, 1))
        # Zestawienie roczne i zaliczka odmawiają bez potwierdzenia warunków stawki 9%.
        potwierdz_stawke_cit_testowo(conn)
    finally:
        conn.close()


# --- zupełność nawigacji: ekran istnieje TYLKO dla ksiąg handlowych ----


def test_okno_jdg_nie_buduje_ekranu_cit(qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan):
    """Świeża JDG nie ma pozycji „Podatek CIT" i okno w ogóle nie
    zbudowało dla niej tego ekranu — asercje zupełności nawigacji w
    `OknoGlowne.__init__` (ok. :694-738) przechodzą milcząco, ten test
    mierzy ich SKUTEK."""
    dwa = dwa_podmioty_jdg_i_spolka
    okno, watek = _okno(qtbot, pomost_zadan, dwa.jdg)
    try:
        assert okno._ekran_cit is None
        assert "cit" not in okno._numer_ekranu
        assert "Podatek CIT" not in _etykiety(okno)
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_okno_spolki_buduje_i_pokazuje_ekran_cit(qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan):
    """Odwrotna strona tej samej reguły: spółka MA pozycję i ekran, i
    ekran jest osiągalny przez stos widoków pod swoim kluczem."""
    dwa = dwa_podmioty_jdg_i_spolka
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        assert isinstance(okno._ekran_cit, EkranCit)
        assert "Podatek CIT" in _etykiety(okno)
        okno._stos_ekranow.setCurrentIndex(okno._numer_ekranu["cit"])
        assert isinstance(okno._stos_ekranow.currentWidget(), EkranCit)
    finally:
        watek.zatrzymaj()
        watek.wait()


# --- profil: brak kartoteki mówi, co zrobić, nie pustą ramkę -----------


def test_profil_pusty_mowi_co_zrobic(qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan):
    dwa = dwa_podmioty_jdg_i_spolka
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        ekran = okno._ekran_cit
        assert ekran is not None
        # `odswiez_profil` wysyła DWA polecenia (profil + historia) do
        # jednej, kolejkowanej FIFO obsługi wątku bazy — `cit_historia`
        # jest zlecone jako drugie, więc jego odpowiedź gwarantuje, że
        # odpowiedź `cit_profil` już przyszła.
        with qtbot.waitSignal(
            pomost_zadan.wynik_gotowy,
            timeout=10000,
            check_params_cb=lambda id_p, _w: id_p == "cit_historia",
        ):
            ekran.odswiez_profil()

        assert ekran._stos_profil.currentWidget() is ekran._pusty_profil
        assert "cit profil ustal" in ekran._pusty_profil.opis()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_roznice_bez_okresu_mowi_co_zrobic(qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan):
    dwa = dwa_podmioty_jdg_i_spolka
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        ekran = okno._ekran_cit
        assert ekran is not None
        # Po identyfikatorze: okno w konstruktorze zleca własne zadania
        # startowe, a gołe `waitSignal` puszcza na pierwszym z nich.
        with pomost_zadan.czekaj_na(qtbot, cit_modul._POL_ROZNICE, timeout=10000):
            ekran.odswiez_roznice()

        assert ekran._stos_roznice.currentWidget() is ekran._pusty_roznice
        assert "ksiegi okres otworz" in ekran._pusty_roznice.opis()
    finally:
        watek.zatrzymaj()
        watek.wait()


# --- mutacja: klik "Policz zaliczkę" dochodzi do uslugi.cit.zaliczka -


def test_klikniecie_policz_zaliczke_wola_usluge_cit(
    qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan, monkeypatch
):
    """Kryterium odbioru, punkt 1 z docstringu modułu: podwójny
    `polecenia`-spy dowodzi, że przycisk woła NAZWANY adapter, a adapter
    faktycznie woła `uslugi.cit.zaliczka` — nie liczy zaliczki sam."""
    dwa = dwa_podmioty_jdg_i_spolka
    _otworz_okres(dwa.spolka.sciezka_bazy, dwa.spolka.entity_id)

    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        ekran = okno._ekran_cit
        assert ekran is not None

        wolania_adaptera: list[str] = []
        oryginalny_adapter = polecenia.policz_zaliczke_cit

        def _spy_adapter(cfg, conn, *, kontekst, miesiac):
            wolania_adaptera.append(miesiac)
            return oryginalny_adapter(cfg, conn, kontekst=kontekst, miesiac=miesiac)

        monkeypatch.setattr(polecenia, "policz_zaliczke_cit", _spy_adapter)

        wolania_uslugi: list[tuple[int, str]] = []
        falszywy_dochod = SimpleNamespace(
            wynik_rachunkowy=Decimal("0.00"),
            suma_korekt=Decimal("0.00"),
            dochod=Decimal("0.00"),
        )
        falszywa_zaliczka = SimpleNamespace(
            miesiac="2027-01",
            dochod=falszywy_dochod,
            stawka=Decimal("0.19"),
            status_podatnika="pozostaly",
            podatek_narastajaco=Decimal("0.00"),
            zaplacono=Decimal("0.00"),
            do_zaplaty=Decimal("0.00"),
            podstawa=Decimal("0.00"),
            wersja_regul="v-test",
        )

        def _spy_usluga(cfg, conn, *, okres_id, miesiac):
            wolania_uslugi.append((okres_id, miesiac))
            return falszywa_zaliczka

        monkeypatch.setattr(polecenia.uslugi_cit, "zaliczka", _spy_usluga)

        ekran._pole_miesiac.setText("2027-01")
        assert ekran._przycisk_zaliczka.isEnabled()

        with pomost_zadan.czekaj_na(qtbot, cit_modul._POL_ZALICZKA, timeout=10000):
            ekran._przycisk_zaliczka.click()

        assert wolania_adaptera == ["2027-01"]
        assert len(wolania_uslugi) == 1
        assert wolania_uslugi[0][1] == "2027-01"
        assert ekran._panel_zaliczka.liczba_wierszy() > 0
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_zaliczka_odmowa_po_udanym_miesiacu_czysci_panel(
    qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan, monkeypatch
):
    """Styczeń 2027 mieści się w okresie obrotowym i liczy się (usługa podmieniona na stałą),
    maj 2030 jest poza każdym okresem i odmawia. Po odmowie panel zaliczki nie może pokazywać
    wierszy stycznia pod polem maja."""
    dwa = dwa_podmioty_jdg_i_spolka
    _otworz_okres(dwa.spolka.sciezka_bazy, dwa.spolka.entity_id)

    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    bledy: list[str] = []
    monkeypatch.setattr(
        cit_modul,
        "pokaz_blad_domenowy",
        lambda _rodzic, wyjatek: bledy.append(str(wyjatek)),
    )
    try:
        ekran = okno._ekran_cit
        assert ekran is not None

        falszywy_dochod = SimpleNamespace(
            wynik_rachunkowy=Decimal("0.00"),
            suma_korekt=Decimal("0.00"),
            dochod=Decimal("0.00"),
        )
        falszywa_zaliczka = SimpleNamespace(
            miesiac="2027-01",
            dochod=falszywy_dochod,
            stawka=Decimal("0.19"),
            status_podatnika="pozostaly",
            podatek_narastajaco=Decimal("0.00"),
            zaplacono=Decimal("0.00"),
            do_zaplaty=Decimal("0.00"),
            podstawa=Decimal("0.00"),
            wersja_regul="v-test",
        )
        monkeypatch.setattr(
            polecenia.uslugi_cit, "zaliczka", lambda *_a, **_k: falszywa_zaliczka
        )

        ekran._pole_miesiac.setText("2027-01")
        with pomost_zadan.czekaj_na(qtbot, cit_modul._POL_ZALICZKA, timeout=10000):
            ekran._przycisk_zaliczka.click()
        assert ekran._panel_zaliczka.liczba_wierszy() > 0

        ekran._pole_miesiac.setText("2030-05")
        ekran._policz_zaliczke()
        qtbot.waitUntil(lambda: len(bledy) == 1, timeout=10000)

        assert "2030-05" in bledy[0]
        assert ekran._panel_zaliczka.liczba_wierszy() == 0
    finally:
        watek.zatrzymaj()
        watek.wait()


# --- okres obrotowy: rozwiązywany Z MIESIĄCA, nie „ostatni otwarty" ----
#


def _otworz_drugi_okres(sciezka_bazy: Path, nip: str) -> None:
    """Drugi okres obrotowy (2028) — późniejszy niż 2027, więc to on
    jest „ostatni" w rozumieniu dawnego `_okres_ostatni`."""
    conn = db.polacz(sciezka_bazy)
    try:
        uslugi_ksiegi.otworz_okres_obrotowy(
            conn,
            kontekst=kontekst_testowy(reason="drugi okres", nip=nip),
            nazwa="2028",
            data_od=date(2028, 1, 1),
            data_do=date(2028, 12, 31),
        )
        osoba.ustal(conn, nazwa="Anna Testowa", od=date(2028, 1, 1))
    finally:
        conn.close()


def test_zaliczka_bierze_okres_miesiaca_a_nie_ostatni(
    dwa_podmioty_jdg_i_spolka, monkeypatch
):
    """Adapter `policz_zaliczke_cit` rozwiązuje okres obrotowy Z
    MIESIĄCA, tak jak robi to `uslugi.rozliczenie`.

    Przy DWÓCH okresach dawny `_okres_ostatni` (`max` po `data_od`)
    zwracał 2028 także dla miesiąca roku 2027 — zaliczka szła do urzędu
    policzona w cudzym roku podatkowym. Test mierzy `okres_id` przekazany
    do `uslugi.cit.zaliczka`, bo to jedyne miejsce, w którym ta pomyłka
    jest widoczna.

    MUTACJA-DOWOD: przywróć `okres = _okres_ostatni(conn)` w
    `gui/polecenia.py::policz_zaliczke_cit` — `okres_id` przestaje być
    identyfikatorem okresu 2027 i asercja czerwienieje."""
    from eliczydlo.core import config as core_config

    dwa = dwa_podmioty_jdg_i_spolka
    _otworz_okres(dwa.spolka.sciezka_bazy, dwa.spolka.entity_id)
    _otworz_drugi_okres(dwa.spolka.sciezka_bazy, dwa.spolka.entity_id)

    cfg = core_config.wczytaj(sciezka_config=dwa.spolka.plik_config)
    conn = db.polacz(dwa.spolka.sciezka_bazy)
    try:
        okresy = {o.nazwa: o.id for o in uslugi_ksiegi.okresy(conn)}
        assert set(okresy) == {"2027", "2028"}

        wolania: list[int] = []

        def _spy_usluga(cfg, conn_, *, okres_id, miesiac):
            wolania.append(okres_id)
            return SimpleNamespace(
                miesiac=miesiac,
                dochod=SimpleNamespace(
                    wynik_rachunkowy=Decimal("0.00"),
                    suma_korekt=Decimal("0.00"),
                    dochod=Decimal("0.00"),
                ),
                stawka=Decimal("0.09"),
                status_podatnika="maly",
                podatek_narastajaco=Decimal("0.00"),
                zaplacono=Decimal("0.00"),
                do_zaplaty=Decimal("0.00"),
                podstawa=Decimal("0.00"),
                wersja_regul="v-test",
            )

        monkeypatch.setattr(polecenia.uslugi_cit, "zaliczka", _spy_usluga)

        polecenia.policz_zaliczke_cit(
            cfg, conn, kontekst=kontekst_testowy("zaliczka 2027"), miesiac="2027-05"
        )
        polecenia.policz_zaliczke_cit(
            cfg, conn, kontekst=kontekst_testowy("zaliczka 2028"), miesiac="2028-05"
        )

        assert wolania == [okresy["2027"], okresy["2028"]]
    finally:
        conn.close()


def test_zaliczka_za_miesiac_poza_okresami_odmawia_z_powodem(
    dwa_podmioty_jdg_i_spolka,
):
    """Miesiąc spoza wszystkich okresów to ODMOWA ze zdaniem naprawczym,
    nigdy podstawienie okresu najbliższego (reguła 5)."""
    from eliczydlo.core import config as core_config

    dwa = dwa_podmioty_jdg_i_spolka
    _otworz_okres(dwa.spolka.sciezka_bazy, dwa.spolka.entity_id)

    cfg = core_config.wczytaj(sciezka_config=dwa.spolka.plik_config)
    conn = db.polacz(dwa.spolka.sciezka_bazy)
    try:
        with pytest.raises(RuntimeError) as blad:
            polecenia.policz_zaliczke_cit(
                cfg,
                conn,
                kontekst=kontekst_testowy("zaliczka poza okresem"),
                miesiac="2030-05",
            )
    finally:
        conn.close()

    assert "2030-05" in str(blad.value)
    assert "ksiegi okres otworz" in str(blad.value)


def test_zaliczka_za_miesiac_z_okresem_zaczynajacym_sie_w_polowie_miesiaca_liczy_sie(
    dwa_podmioty_jdg_i_spolka, monkeypatch
):
    """Okres 2026-03-15 do 2026-12-31 nie obejmuje 1 marca. Dawne rozwiązanie
    okresu z pierwszego dnia miesiąca odmawiało zaliczki za marzec, choć CLI
    i ekran wyliczeń liczą ją w tym okresie. Okres ma 10 miesięcy, więc mieści
    się bez podstawy (limit bez podstawy to 12).

    Oczekiwany `okres_id` to id jedynego okresu spółki; kwoty tu nie są
    przedmiotem testu, bo usługa jest podmieniona.

    MUTACJA-DOWOD: przywróć `okres = ksiegi_model.okres_dla_daty(conn,
    date.fromisoformat(f"{miesiac}-01"))` w `klienci/polecenia.py::
    policz_zaliczke_cit` — adapter rzuca `RuntimeError` przed wywołaniem usługi."""
    from eliczydlo.core import config as core_config

    dwa = dwa_podmioty_jdg_i_spolka
    cfg = core_config.wczytaj(sciezka_config=dwa.spolka.plik_config)
    conn = db.polacz(dwa.spolka.sciezka_bazy)
    try:
        uslugi_ksiegi.otworz_okres_obrotowy(
            conn,
            kontekst=kontekst_testowy(reason="okres od połowy marca", nip=dwa.spolka.entity_id),
            nazwa="2026 od 15.03",
            data_od=date(2026, 3, 15),
            data_do=date(2026, 12, 31),
        )
        okres_id = uslugi_ksiegi.okresy(conn)[0].id

        wolania: list[tuple[int, str]] = []

        def _spy_usluga(cfg, conn_, *, okres_id, miesiac):
            wolania.append((okres_id, miesiac))
            return SimpleNamespace(
                miesiac=miesiac,
                dochod=SimpleNamespace(
                    wynik_rachunkowy=Decimal("0.00"),
                    suma_korekt=Decimal("0.00"),
                    dochod=Decimal("0.00"),
                ),
                stawka=Decimal("0.09"),
                status_podatnika="maly",
                podatek_narastajaco=Decimal("0.00"),
                zaplacono=Decimal("0.00"),
                do_zaplaty=Decimal("0.00"),
                podstawa=Decimal("0.00"),
                wersja_regul="v-test",
            )

        monkeypatch.setattr(polecenia.uslugi_cit, "zaliczka", _spy_usluga)

        wynik = polecenia.policz_zaliczke_cit(
            cfg, conn, kontekst=kontekst_testowy("zaliczka marzec"), miesiac="2026-03"
        )
    finally:
        conn.close()

    assert wolania == [(okres_id, "2026-03")]
    assert wynik.miesiac == "2026-03"


def test_dziennik_idzie_za_wskazanym_okresem_a_nie_ostatnim(dwa_podmioty_jdg_i_spolka):
    """Dziennik księgowań pokazuje okres wybrany na ekranie. Dwa okresy: 2027 i 2028 (ostatni).
    Wskazany `okres_id` 2027 musi dać dziennik 2027, a nie 2028, bo przy zamknięciu 2026 wpis z 2027 r.
    trzeba można obejrzeć właśnie tam, gdzie go zaksięgowano.

    MUTACJA-DOWOD: przywróć `okres = _okres_ostatni(conn)` w `klienci/polecenia.py::pobierz_dziennik`;
    `okres_nazwa` wraca jako "2028" i asercja jest czerwona."""
    from eliczydlo.core import config as core_config

    dwa = dwa_podmioty_jdg_i_spolka
    _otworz_okres(dwa.spolka.sciezka_bazy, dwa.spolka.entity_id)
    _otworz_drugi_okres(dwa.spolka.sciezka_bazy, dwa.spolka.entity_id)

    cfg = core_config.wczytaj(sciezka_config=dwa.spolka.plik_config)
    conn = db.polacz(dwa.spolka.sciezka_bazy)
    try:
        okresy = {o.nazwa: o.id for o in uslugi_ksiegi.okresy(conn)}
        dziennik = polecenia.pobierz_dziennik(
            cfg, conn, kontekst=kontekst_testowy("dziennik 2027"), okres_id=okresy["2027"]
        )
    finally:
        conn.close()

    assert dziennik.okres_nazwa == "2027"
    assert dziennik.okres_id == okresy["2027"]


# --- zestawienie roczne: lista okresów BEZ wartości początkowej --------


def _ustal_kartoteke(
    sciezka_bazy: Path, nip: str, dzialalnosc_38ae: str | None = None, *, od: date = date(2026, 1, 1)
) -> None:
    """Kartoteka podatkowa spółki — bez niej `uslugi.cit.ewidencja_roczna`
    odmawia, bo nie wiadomo, czy stawka to 9% czy 19%.

    Domyślnie obowiązuje od 2026-01-01, żeby była w mocy w dniu biegu testu (zegar CI bywa przed 2027).
    Stawka 9 % za rok 2027 wymaga osobnej kartoteki z początkiem w tym roku (`od`).
    `dzialalnosc_38ae` to odpowiedź o działalność z art. 38ae; bez niej spółka istniejąca przed
    rokiem bez ksiąg roku poprzedniego odmawia z poleceniem."""
    from eliczydlo.uslugi import cit as uslugi_cit

    conn = db.polacz(sciezka_bazy)
    try:
        kontekst = kontekst_testowy(reason="kartoteka CIT", nip=nip)
        karta_id = uslugi_cit.ustal_profil(
            conn,
            kontekst=kontekst,
            obowiazuje_od=od,
            status_podatnika="maly",
            czestotliwosc_zaliczek="miesieczna",
            podstawa="przychód 2026 poniżej limitu — protokół ZW nr 1/2027",
        )
        if dzialalnosc_38ae is not None:
            uslugi_cit.ustaw_dzialalnosc_art38ae(
                conn,
                kontekst=kontekst_testowy(reason="odpowiedź art. 38ae", nip=nip),
                profil_id=karta_id,
                odpowiedz=dzialalnosc_38ae,
            )
    finally:
        conn.close()


def test_zestawienie_roczne_czeka_na_wybor_okresu(
    qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan
):
    """Kryterium odbioru: rok podatkowy CIT-8
    wybiera właściciel, nie okno.

    Lista startuje na pozycji „— wybierz okres obrotowy —" z `userData`
    `None`, przycisk jest wyłączony, a po wyborze adapter dostaje
    DOKŁADNIE ten `okres_id`, który stoi na liście.

    MUTACJA-DOWOD: przywróć `okres = _okres_ostatni(conn)` w
    `gui/polecenia.py::pobierz_ewidencje_roczna_cit` i usuń parametr
    `okres_id` — wywołanie z ekranu kończy się `TypeError`, a wcześniej
    czerwienieje asercja o wyłączonym przycisku, jeśli usunie się samą
    listę."""
    dwa = dwa_podmioty_jdg_i_spolka
    _otworz_okres(dwa.spolka.sciezka_bazy, dwa.spolka.entity_id)
    _otworz_drugi_okres(dwa.spolka.sciezka_bazy, dwa.spolka.entity_id)
    # Spółka z 2026-01-01 bez ksiąg 2026 musi odpowiedzieć o działalność z art. 38ae; „nie”
    # zostawia zestawienie liczone jak dotąd.
    _ustal_kartoteke(dwa.spolka.sciezka_bazy, dwa.spolka.entity_id, dzialalnosc_38ae="nie")
    # Status małego podatnika potwierdza się na każdy rok podatkowy: bez kartoteki od 2027 zestawienie odmawia.
    _ustal_kartoteke(
        dwa.spolka.sciezka_bazy, dwa.spolka.entity_id, dzialalnosc_38ae="nie", od=date(2027, 1, 1)
    )

    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        ekran = okno._ekran_cit
        assert ekran is not None

        # Stan początkowy: jedna pozycja (pusta), przycisk wyłączony.
        assert ekran._lista_okresow.count() == 1
        assert ekran._lista_okresow.currentData() is None
        assert not ekran._przycisk_roczne.isEnabled()

        with qtbot.waitSignal(
            pomost_zadan.wynik_gotowy,
            timeout=10000,
            check_params_cb=lambda id_p, _w: id_p == "cit_okresy",
        ):
            ekran.odswiez_okresy()

        assert ekran._lista_okresow.count() == 3
        # Wciąż nikt nie wybrał — lista nie ustawia się sama na żaden
        # okres, więc przycisk nadal jest wyłączony.
        assert ekran._lista_okresow.currentIndex() == 0
        assert ekran._lista_okresow.currentData() is None
        assert not ekran._przycisk_roczne.isEnabled()

        # Najnowszy okres stoi na górze listy, ale jako POZYCJA, nie jako
        # wartość początkowa.
        assert "2028" in ekran._lista_okresow.itemText(1)
        assert "2027" in ekran._lista_okresow.itemText(2)

        ekran._lista_okresow.setCurrentIndex(2)
        okres_id = ekran._lista_okresow.currentData()
        assert isinstance(okres_id, int)
        assert ekran._przycisk_roczne.isEnabled()

        with qtbot.waitSignal(
            pomost_zadan.wynik_gotowy,
            timeout=10000,
            check_params_cb=lambda id_p, _w: id_p == "cit_roczne",
        ) as blok:
            ekran._przycisk_roczne.click()

        _id, dane = blok.args
        assert dane.okres_nazwa == "2027", (
            "zestawienie ma dotyczyć okresu WYBRANEGO, nie ostatniego"
        )
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_brak_kartoteki_wyszarza_akcje_zaliczki_z_powodem(
    qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan
):
    """ spółka bez kartoteki podatkowej dostaje
    ZDANIE z dosłownym poleceniem naprawczym, nie wyjątek po kliknięciu.

    Kartoteki ta spółka nie ma (fixture jej nie zakłada), więc po
    odczycie profilu obie akcje zakładki „Zaliczka" są wyłączone, a
    powód stoi w podpowiedzi i w widocznej etykiecie.

    MUTACJA-DOWOD: usuń `self._profil_obecny = dane is not None` z
    `_pokaz_profil` — przyciski zostają włączone i test czerwienieje."""
    dwa = dwa_podmioty_jdg_i_spolka
    _otworz_okres(dwa.spolka.sciezka_bazy, dwa.spolka.entity_id)

    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        ekran = okno._ekran_cit
        assert ekran is not None
        # `isHidden`, nie `isVisibleTo`: etykieta siedzi w zakładce
        # „Zaliczka", a niebieżąca strona `QTabWidget` jest ukryta jako
        # całość — `isVisibleTo` mierzyłoby wtedy stan ZAKŁADKI, nie
        # własną flagę widoczności etykiety.
        assert ekran._etykieta_brak_profilu.isHidden()

        with qtbot.waitSignal(
            pomost_zadan.wynik_gotowy,
            timeout=10000,
            check_params_cb=lambda id_p, _w: id_p == "cit_historia",
        ):
            ekran.odswiez_profil()

        assert ekran._profil_obecny is False
        assert not ekran._etykieta_brak_profilu.isHidden()
        assert "cit profil ustal" in ekran._etykieta_brak_profilu.text()

        ekran._pole_miesiac.setText("2027-01")
        assert not ekran._przycisk_zaliczka.isEnabled()
        assert "cit profil ustal" in ekran._przycisk_zaliczka.toolTip()
        assert not ekran._przycisk_roczne.isEnabled()
        assert "cit profil ustal" in ekran._przycisk_roczne.toolTip()
    finally:
        watek.zatrzymaj()
        watek.wait()


# --- nkup ręczny w zakładce „Różnice”: formularz wiąże się z okresem ekranu ---


def _id_okresu(sciezka_bazy: Path, nazwa: str) -> int:
    conn = db.polacz(sciezka_bazy)
    try:
        return next(o.id for o in uslugi_ksiegi.okresy(conn) if o.nazwa == nazwa)
    finally:
        conn.close()


def _wybierz_okres_roznice(qtbot, pomost_zadan, ekran) -> int:
    """Zakładka Różnice nie zgaduje okresu: lista najpierw dostaje okresy, potem właściciel wybiera
    pozycję (tu jedyną, czyli pierwszą po „nie wybrano”), dopiero wtedy idzie odczyt ewidencji."""
    with pomost_zadan.czekaj_na(qtbot, cit_modul._POL_OKRESY, timeout=10000):
        ekran.odswiez_okresy()
    with pomost_zadan.czekaj_na(qtbot, cit_modul._POL_ROZNICE, timeout=10000):
        ekran._lista_okresow_roznice.setCurrentIndex(1)
    okres_id = ekran._okres_roznice_id
    assert okres_id is not None
    return okres_id


def _wypelnij_nkup(ekran, *, data: str, dra: str) -> None:
    ekran._wybor_rodzaju.setCurrentIndex(ekran._wybor_rodzaju.findData("nkup"))
    ekran._pole_roznica_data.setText(data)
    ekran._pole_roznica_kwota.setText("1769,70")
    ekran._pole_roznica_opis.setText("nkup ręczny: składki płatnika")
    ekran._pole_roznica_podstawa.setText("art. 15 ust. 4h ustawy o CIT")
    ekran._pole_dra.setText(dra)


def test_formularz_nkupu_czeka_na_okres_i_komplet_pol(qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan):
    """Przycisk „Ujmij nkup” działa dopiero przy okresie z ewidencji i wszystkich polach daty, kwoty
    i opisu. Puste DRA nie blokuje: to nkup bez DRA, a nie brak danych (reguła 5 AGENTS.md)."""
    dwa = dwa_podmioty_jdg_i_spolka
    _otworz_okres(dwa.spolka.sciezka_bazy, dwa.spolka.entity_id)
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        ekran = okno._ekran_cit
        assert ekran is not None
        assert not ekran._przycisk_dodaj_roznice.isEnabled()

        with pomost_zadan.czekaj_na(qtbot, cit_modul._POL_ROZNICE, timeout=10000):
            ekran.odswiez_roznice()
        assert ekran._okres_roznice_id is None, "bez wyboru na liście nie ma okresu"
        assert not ekran._przycisk_dodaj_roznice.isEnabled()

        _wybierz_okres_roznice(qtbot, pomost_zadan, ekran)
        assert isinstance(ekran._okres_roznice_id, int)
        assert not ekran._przycisk_dodaj_roznice.isEnabled()

        _wypelnij_nkup(ekran, data="2027-01-15", dra="2027-01")
        assert ekran._przycisk_dodaj_roznice.isEnabled()
        ekran._pole_roznica_kwota.clear()
        assert not ekran._przycisk_dodaj_roznice.isEnabled()
        ekran._pole_roznica_kwota.setText("1769,70")
        assert ekran._przycisk_dodaj_roznice.isEnabled()
        ekran._pole_dra.clear()
        assert ekran._przycisk_dodaj_roznice.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_korekta_z_okna_przekazuje_numer_dekretu_odpisu(
    qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan, monkeypatch
):
    """Pole „Numer dekretu odpisu” idzie do adaptera jako `dekret_id`, a puste pole daje `None`. Ten sam numer
    wypisuje zdanie po zapisie napędu, więc okno nie zgaduje dekretu, tylko przekazuje to, co wpisał właściciel."""
    dwa = dwa_podmioty_jdg_i_spolka
    _otworz_okres(dwa.spolka.sciezka_bazy, dwa.spolka.entity_id)
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        ekran = okno._ekran_cit
        assert ekran is not None
        _wybierz_okres_roznice(qtbot, pomost_zadan, ekran)
        _wypelnij_nkup(ekran, data="2027-01-15", dra="")

        wolania: list[dict] = []

        def _spy_adapter(cfg, conn, *, kontekst, **kwargs):
            wolania.append(kwargs)
            return 78

        monkeypatch.setattr(polecenia, "dodaj_roznice_cit", _spy_adapter)

        ekran._pole_dekret_odpisu.setText("123")
        with pomost_zadan.czekaj_na(
            qtbot, cit_modul._POL_ROZNICA_DODAJ, cit_modul._POL_ROZNICE, timeout=10000
        ):
            ekran._ujmij_korekte()
        assert wolania[-1]["dekret_id"] == 123

        # Po udanym zapisie okno czyści formularz, więc drugi zapis wymaga ponownego wypełnienia; pole dekretu zostaje puste.
        _wypelnij_nkup(ekran, data="2027-01-15", dra="")
        ekran._pole_dekret_odpisu.clear()
        with pomost_zadan.czekaj_na(
            qtbot, cit_modul._POL_ROZNICA_DODAJ, cit_modul._POL_ROZNICE, timeout=10000
        ):
            ekran._ujmij_korekte()
        assert wolania[-1]["dekret_id"] is None
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_pole_dekretu_odpisu_dziala_tylko_przy_nkup(qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan):
    """Pole „Numer dekretu odpisu” jest aktywne tylko przy rodzaju nkup, tak jak pole DRA. Przy innym rodzaju
    nie idzie do adaptera, więc okno nie wysyła numeru, którego nie widać jako ważnego."""
    dwa = dwa_podmioty_jdg_i_spolka
    _otworz_okres(dwa.spolka.sciezka_bazy, dwa.spolka.entity_id)
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        ekran = okno._ekran_cit
        assert ekran is not None
        _wybierz_okres_roznice(qtbot, pomost_zadan, ekran)
        ekran._wybor_rodzaju.setCurrentIndex(ekran._wybor_rodzaju.findData("nkup"))
        assert ekran._pole_dekret_odpisu.isEnabled()
        ekran._wybor_rodzaju.setCurrentIndex(ekran._wybor_rodzaju.findData("koszt_podatkowy_spoza_ksiag"))
        assert not ekran._pole_dekret_odpisu.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_potwierdzenie_innego_kosztu_widoczne_tylko_przy_nkup_i_idzie_do_uslugi(
    qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan, monkeypatch
):
    """Pole „To inny koszt niż limit odpisu samochodu” jest widoczne tylko przy nkup. Zaznaczone idzie do adaptera jako
    `inny_koszt_niz_limit_samochodu`. Przy innym rodzaju pole chowa się razem z zaznaczeniem, więc usługa go nie dostaje."""
    dwa = dwa_podmioty_jdg_i_spolka
    _otworz_okres(dwa.spolka.sciezka_bazy, dwa.spolka.entity_id)
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        ekran = okno._ekran_cit
        assert ekran is not None
        okres_id = _wybierz_okres_roznice(qtbot, pomost_zadan, ekran)

        ekran._wybor_rodzaju.setCurrentIndex(ekran._wybor_rodzaju.findData("koszt_podatkowy_spoza_ksiag"))
        assert ekran._potwierdzenie_inny_koszt.isHidden()

        ekran._wybor_rodzaju.setCurrentIndex(ekran._wybor_rodzaju.findData("nkup"))
        assert not ekran._potwierdzenie_inny_koszt.isHidden()
        ekran._potwierdzenie_inny_koszt.setChecked(True)

        ekran._wybor_rodzaju.setCurrentIndex(ekran._wybor_rodzaju.findData("koszt_podatkowy_spoza_ksiag"))
        assert ekran._potwierdzenie_inny_koszt.isHidden()
        assert not ekran._potwierdzenie_inny_koszt.isChecked()

        ekran._wybor_rodzaju.setCurrentIndex(ekran._wybor_rodzaju.findData("nkup"))
        ekran._potwierdzenie_inny_koszt.setChecked(True)
        _wypelnij_nkup(ekran, data="2027-01-15", dra="")

        wolania: list[dict] = []

        def _spy_adapter(cfg, conn, *, kontekst, **kwargs):
            wolania.append(kwargs)
            return 43

        monkeypatch.setattr(polecenia, "dodaj_roznice_cit", _spy_adapter)
        with pomost_zadan.czekaj_na(
            qtbot, cit_modul._POL_ROZNICA_DODAJ, cit_modul._POL_ROZNICE, timeout=10000
        ):
            ekran._ujmij_korekte()
        assert wolania[-1]["okres_obrotowy_id"] == okres_id
        assert wolania[-1]["inny_koszt_niz_limit_samochodu"] is True
        assert not ekran._potwierdzenie_inny_koszt.isChecked()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_roznice_pokazuja_okres_wybrany_na_liscie(
    qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan, monkeypatch
):
    """Zakładka Różnice czyta ewidencję okresu wybranego na liście, a nie ostatniego okresu. Bez wyboru
    nie ma odczytu, więc korekta nie trafi do okresu, którego właściciel nie wskazał.

    MUTACJA-DOWÓD: przywróć `okres = _okres_ostatni(conn)` w `klienci/polecenia.py::pobierz_roznice_cit`
    albo wróć `okres_obrotowy_id` do ekranu bez listy — etykieta „Okres obrotowy: 2027” czerwienieje."""
    dwa = dwa_podmioty_jdg_i_spolka
    _otworz_okres(dwa.spolka.sciezka_bazy, dwa.spolka.entity_id)
    _otworz_drugi_okres(dwa.spolka.sciezka_bazy, dwa.spolka.entity_id)
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    wolania: list[int | None] = []
    oryginalny_odczyt = polecenia.pobierz_roznice_cit

    def _spy_odczyt(cfg, conn, *, kontekst, okres_obrotowy_id):
        wolania.append(okres_obrotowy_id)
        return oryginalny_odczyt(cfg, conn, kontekst=kontekst, okres_obrotowy_id=okres_obrotowy_id)

    monkeypatch.setattr(polecenia, "pobierz_roznice_cit", _spy_odczyt)
    try:
        ekran = okno._ekran_cit
        assert ekran is not None
        id_2027 = _id_okresu(dwa.spolka.sciezka_bazy, "2027")
        id_2028 = _id_okresu(dwa.spolka.sciezka_bazy, "2028")
        with pomost_zadan.czekaj_na(qtbot, cit_modul._POL_OKRESY, timeout=10000):
            ekran.odswiez_okresy()
        assert ekran._lista_okresow_roznice.findData(id_2027) > 0
        assert ekran._lista_okresow_roznice.findData(id_2028) > 0

        numer_2027 = ekran._lista_okresow_roznice.findData(id_2027)
        with pomost_zadan.czekaj_na(qtbot, cit_modul._POL_ROZNICE, timeout=10000):
            ekran._lista_okresow_roznice.setCurrentIndex(numer_2027)
        assert wolania[-1] == id_2027
        assert ekran._etykieta_okres_roznice.text() == "Okres obrotowy: 2027"

        with pomost_zadan.czekaj_na(qtbot, cit_modul._POL_ROZNICE, timeout=10000):
            ekran._lista_okresow_roznice.setCurrentIndex(0)
        assert wolania[-1] is None
        assert ekran._etykieta_okres_roznice.text() == "Okres obrotowy: —"
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_przycisk_nkupu_przekazuje_napisy_do_adaptera(
    qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan, monkeypatch
):
    """Formularz woła NAZWANY adapter `polecenia.dodaj_roznice_cit` (ten sam co CLI i strona)
    z napisami 1:1, rodzajem, okresem z ekranu i dzisiejszą datą. Spy zastępuje tylko adapter; po
    wyniku formularz pokazuje numer różnicy, czyści pola i odświeża ewidencję."""
    dwa = dwa_podmioty_jdg_i_spolka
    _otworz_okres(dwa.spolka.sciezka_bazy, dwa.spolka.entity_id)
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        ekran = okno._ekran_cit
        assert ekran is not None
        okres_id = _wybierz_okres_roznice(qtbot, pomost_zadan, ekran)

        wolania: list[dict] = []

        def _spy_adapter(cfg, conn, *, kontekst, **kwargs):
            wolania.append(kwargs)
            return 42

        monkeypatch.setattr(polecenia, "dodaj_roznice_cit", _spy_adapter)

        _wypelnij_nkup(ekran, data="2027-01-15", dra="2027-01")
        with pomost_zadan.czekaj_na(
            qtbot, cit_modul._POL_ROZNICA_DODAJ, cit_modul._POL_ROZNICE, timeout=10000
        ):
            ekran._przycisk_dodaj_roznice.click()

        assert len(wolania) == 1
        assert isinstance(wolania[0].pop("dzisiaj"), date)
        assert wolania[0] == {
            "okres_obrotowy_id": okres_id,
            "data_tekst": "2027-01-15",
            "rodzaj": "nkup",
            "kwota_tekst": "1769,70",
            "opis": "nkup ręczny: składki płatnika",
            "podstawa_prawna": "art. 15 ust. 4h ustawy o CIT",
            "dra": "2027-01",
            # Pola z formularza korekty (charakter przychodu, rok ujęcia K_6) bez wyboru są puste.
            "charakter": None,
            "rok_ujecia_w_ksiegach": None,
            # Pole numeru dekretu odpisu jest puste, więc adapter dostaje None.
            "dekret_id": None,
            # Pole potwierdzenia innego kosztu nie jest zaznaczone.
            "inny_koszt_niz_limit_samochodu": False,
        }
        assert "nr 42" in ekran._etykieta_roznica_stan.text()
        assert ekran._pole_roznica_data.text() == ""
        assert not ekran._przycisk_dodaj_roznice.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_przycisk_nkupu_bez_dra_przekazuje_pusty_dra_i_zwykly_komunikat(
    qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan, monkeypatch
):
    """Nkup bez DRA (np. mandat w kosztach) idzie tym samym adapterem z pustym `dra`, a po zapisie
    formularz nie wspomina DRA, bo wiersz nie jest z nim związany."""
    dwa = dwa_podmioty_jdg_i_spolka
    _otworz_okres(dwa.spolka.sciezka_bazy, dwa.spolka.entity_id)
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        ekran = okno._ekran_cit
        assert ekran is not None
        # Zakładka Różnice nie zgaduje okresu: właściciel wybiera go z listy, dopiero wtedy idzie odczyt.
        _wybierz_okres_roznice(qtbot, pomost_zadan, ekran)

        wolania: list[dict] = []

        def _spy_adapter(cfg, conn, *, kontekst, **kwargs):
            wolania.append(kwargs)
            return 43

        monkeypatch.setattr(polecenia, "dodaj_roznice_cit", _spy_adapter)

        _wypelnij_nkup(ekran, data="2027-01-15", dra="")
        assert ekran._przycisk_dodaj_roznice.isEnabled()
        with pomost_zadan.czekaj_na(
            qtbot, cit_modul._POL_ROZNICA_DODAJ, cit_modul._POL_ROZNICE, timeout=10000
        ):
            ekran._przycisk_dodaj_roznice.click()

        assert len(wolania) == 1
        assert wolania[0]["rodzaj"] == "nkup"
        assert wolania[0]["dra"] == ""
        assert "nr 43" in ekran._etykieta_roznica_stan.text()
        assert "DRA" not in ekran._etykieta_roznica_stan.text()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_odmowa_nkupu_na_ekranie_nie_zostawia_wiersza(
    qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan, monkeypatch
):
    """Odmowa usługi (DRA 2027-01 bez zatwierdzonej listy płatnika) zostaje pod przyciskiem, a nie w
    dialogu. W bazie nie ma wiersza nkup ani wiązania `nkup_dra`, a przycisk wraca, żeby poprawić DRA."""
    dwa = dwa_podmioty_jdg_i_spolka
    _otworz_okres(dwa.spolka.sciezka_bazy, dwa.spolka.entity_id)
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    bledy_dialogu: list[str] = []
    monkeypatch.setattr(
        cit_modul,
        "pokaz_blad_domenowy",
        lambda _rodzic, wyjatek: bledy_dialogu.append(str(wyjatek)),
    )
    try:
        ekran = okno._ekran_cit
        assert ekran is not None
        _wybierz_okres_roznice(qtbot, pomost_zadan, ekran)

        _wypelnij_nkup(ekran, data="2027-01-15", dra="2027-01")
        ekran._przycisk_dodaj_roznice.click()
        qtbot.waitUntil(lambda: "Odmowa:" in ekran._etykieta_roznica_stan.text(), timeout=10000)

        assert "Brak zatwierdzonej listy z wypłatą w 2027-01" in ekran._etykieta_roznica_stan.text()
        assert bledy_dialogu == []
        assert ekran._przycisk_dodaj_roznice.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()

    conn = db.polacz(dwa.spolka.sciezka_bazy)
    try:
        assert conn.execute(
            "SELECT COUNT(*) FROM roznica_podatkowa WHERE rodzaj = 'nkup'"
        ).fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM nkup_dra").fetchone()[0] == 0
    finally:
        conn.close()


def test_warunki_stawki_wysylaja_adapter_z_trzema_odpowiedziami(
    qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan, monkeypatch
):
    """Przycisk „Potwierdź warunki” nie działa, dopóki którekolwiek z trzech pytań nie ma
    odpowiedzi. Po wyborze woła nazwany adapter `polecenia.potwierdz_stawke_cit` (ten sam
    co CLI i strona) z trzema odpowiedziami i pokazuje zapisane potwierdzenie."""
    dwa = dwa_podmioty_jdg_i_spolka
    _otworz_okres(dwa.spolka.sciezka_bazy, dwa.spolka.entity_id)
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    wywolania: list[dict[str, object]] = []

    def adapter(cfg, conn, *, kontekst, okres_id, ust_1a, ust_1c, zyski_kapitalowe, client=None):
        wywolania.append(
            {"okres_id": okres_id, "ust_1a": ust_1a, "ust_1c": ust_1c, "zyski_kapitalowe": zyski_kapitalowe}
        )
        return polecenia.DanePotwierdzeniaStawkiCit(
            ust_1a=ust_1a,
            ust_1c=ust_1c,
            zyski_kapitalowe=zyski_kapitalowe,
            dzien_kursu="2027-01-04",
            kurs="4,2763",
            tabela="001/A/NBP/2027",
            data_publikacji="2027-01-04",
        )

    monkeypatch.setattr(polecenia, "potwierdz_stawke_cit", adapter)
    try:
        ekran = okno._ekran_cit
        with pomost_zadan.czekaj_na(qtbot, cit_modul._POL_OKRESY, timeout=10000):
            ekran.odswiez_okresy()
        ekran._lista_okresow.setCurrentIndex(1)  # jedyny okres: pozycja 0 to „nie wybrano”
        okres_id = ekran._wybrany_okres_id()
        assert okres_id is not None
        assert not ekran._przycisk_stawka.isEnabled()

        ekran._wybory_stawki["ust_1a"].setCurrentIndex(1)  # nie
        ekran._wybory_stawki["ust_1c"].setCurrentIndex(2)  # tak
        assert not ekran._przycisk_stawka.isEnabled(), "brak odpowiedzi na zyski: przycisk zamknięty"
        ekran._wybory_stawki["zyski_kapitalowe"].setCurrentIndex(1)  # nie
        assert ekran._przycisk_stawka.isEnabled()

        ekran._przycisk_stawka.click()
        qtbot.waitUntil(lambda: "Potwierdzone" in ekran._etykieta_stawka.text(), timeout=10000)
        assert wywolania[-1] == {
            "okres_id": okres_id,
            "ust_1a": False,
            "ust_1c": True,
            "zyski_kapitalowe": False,
        }
        assert "Kurs EUR z dnia 2027-01-04: 4,2763" in ekran._etykieta_stawka.text()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_odmowa_potwierdzenia_stawki_zdejmuje_zaslone(
    qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan, monkeypatch
):
    """Odmowa potwierdzenia warunków stawki 9% (tu brak kursu NBP) wraca na ekran CIT: błąd trafia do
    `EkranCit._blad`, zasłona „Zapisywanie warunków stawki…” znika, a przycisk wraca. Bez rejestracji
    `_POL_STAWKA` błąd trafiał do `OknoGlowne._blad`, które zasłony nie zdejmuje, i ekran zostawał zablokowany."""
    dwa = dwa_podmioty_jdg_i_spolka
    _otworz_okres(dwa.spolka.sciezka_bazy, dwa.spolka.entity_id)
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    bledy: list[str] = []
    monkeypatch.setattr(
        cit_modul,
        "pokaz_blad_domenowy",
        lambda _rodzic, wyjatek: bledy.append(str(wyjatek)),
    )
    monkeypatch.setattr(
        okno_glowne_modul,
        "pokaz_blad_domenowy",
        lambda _rodzic, wyjatek: bledy.append(f"OknoGlowne: {wyjatek}"),
    )

    def adapter(cfg, conn, *, kontekst, okres_id, ust_1a, ust_1c, zyski_kapitalowe, client=None):
        raise RuntimeError("Brak kursu NBP z pierwszego dnia roku: spróbuj ponownie później.")

    monkeypatch.setattr(polecenia, "potwierdz_stawke_cit", adapter)
    try:
        ekran = okno._ekran_cit
        assert ekran is not None
        with pomost_zadan.czekaj_na(qtbot, cit_modul._POL_OKRESY, timeout=10000):
            ekran.odswiez_okresy()
        ekran._lista_okresow.setCurrentIndex(1)  # jedyny okres: pozycja 0 to „nie wybrano”
        ekran._wybory_stawki["ust_1a"].setCurrentIndex(1)  # nie
        ekran._wybory_stawki["ust_1c"].setCurrentIndex(2)  # tak
        ekran._wybory_stawki["zyski_kapitalowe"].setCurrentIndex(1)  # nie
        assert ekran._przycisk_stawka.isEnabled()

        ekran._przycisk_stawka.click()
        qtbot.waitUntil(lambda: len(bledy) == 1, timeout=10000)

        assert bledy == ["Brak kursu NBP z pierwszego dnia roku: spróbuj ponownie później."]
        assert ekran._zaslona.isHidden()
        assert ekran._przycisk_stawka.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()


# --- koszt samochodu osobowego i ulga z art. 18f: okno wola te same adaptery co CLI i strona ---


class _FalszywyDialog:
    """Zastępuje `QInputDialog` w oknie: odpowiedzi idą kolejką, bez modalnego okna w teście."""

    wybor: list[tuple[str, bool]] = []
    teksty: list[tuple[str, bool]] = []

    @classmethod
    def getItem(cls, *_args, **_kwargs):
        return cls.wybor.pop(0)

    @classmethod
    def getText(cls, *_args, **_kwargs):
        return cls.teksty.pop(0)


def test_nkup_samochodu_z_okna_przekazuje_odpowiedzi_do_adaptera(
    qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan, monkeypatch
):
    """Kreator „Nkup z limitu samochodu”: używanie (pkt 51) pyta o datę, kwotę i opis, a napęd
    i CO2 zostają puste. Adapter `polecenia.ujmij_koszt_samochodu` dostaje napisy 1:1."""
    dwa = dwa_podmioty_jdg_i_spolka
    _otworz_okres(dwa.spolka.sciezka_bazy, dwa.spolka.entity_id)
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        ekran = okno._ekran_cit
        assert ekran is not None
        okres_id = _wybierz_okres_roznice(qtbot, pomost_zadan, ekran)

        wolania: list[dict] = []

        def _spy_adapter(cfg, conn, *, kontekst, **kwargs):
            wolania.append(kwargs)
            return 77

        monkeypatch.setattr(polecenia, "ujmij_koszt_samochodu", _spy_adapter)
        _FalszywyDialog.wybor = [("uzywanie", True)]
        _FalszywyDialog.teksty = [
            ("2027-01-15", True),
            ("1000,00", True),
            ("Paliwo samochodu służbowego i prywatnego", True),
        ]
        monkeypatch.setattr(cit_modul, "QInputDialog", _FalszywyDialog)

        with pomost_zadan.czekaj_na(
            qtbot, cit_modul._POL_NKUP_SAMOCHODU, cit_modul._POL_ROZNICE, timeout=10000
        ):
            ekran._ujmij_nkup_samochodu()

        assert wolania == [
            {
                "okres_obrotowy_id": okres_id,
                "rodzaj": "uzywanie",
                "kwota_tekst": "1000,00",
                "data_tekst": "2027-01-15",
                "opis": "Paliwo samochodu służbowego i prywatnego",
                "naped": None,
                "emisja_co2_tekst": "",
                "wartosc_tekst": "",
                "czesc_tekst": "",
            }
        ]
        assert "nr 77" in ekran._etykieta_roznica_stan.text()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_odmowa_nkupu_samochodu_zostaje_pod_przyciskiem(
    qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan, monkeypatch
):
    """Odmowa kreatora „Nkup z limitu samochodu” zostaje w etykiecie pod przyciskiem, a nie w oknie
    błędu zasłaniającym formularz. Bez tej trasy błąd szedł do `pokaz_blad_domenowy`, a zasłona zostawała."""
    dwa = dwa_podmioty_jdg_i_spolka
    _otworz_okres(dwa.spolka.sciezka_bazy, dwa.spolka.entity_id)
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    bledy_dialogu: list[str] = []
    monkeypatch.setattr(cit_modul, "pokaz_blad_domenowy", lambda _rodzic, wyjatek: bledy_dialogu.append(str(wyjatek)))
    try:
        ekran = okno._ekran_cit
        assert ekran is not None
        _wybierz_okres_roznice(qtbot, pomost_zadan, ekran)

        def _odmowa_adaptera(cfg, conn, *, kontekst, **kwargs):
            raise RuntimeError("Brak kartoteki samochodu za ten okres.")

        monkeypatch.setattr(polecenia, "ujmij_koszt_samochodu", _odmowa_adaptera)
        _FalszywyDialog.wybor = [("uzywanie", True)]
        _FalszywyDialog.teksty = [("2027-01-15", True), ("1000,00", True), ("Paliwo", True)]
        monkeypatch.setattr(cit_modul, "QInputDialog", _FalszywyDialog)

        ekran._ujmij_nkup_samochodu()
        qtbot.waitUntil(lambda: "Odmowa:" in ekran._etykieta_roznica_stan.text(), timeout=10000)

        assert "Brak kartoteki samochodu za ten okres." in ekran._etykieta_roznica_stan.text()
        assert bledy_dialogu == []
        assert not ekran._zaslona.isVisibleTo(ekran)
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_zmiana_podmiotu_czysci_pola_ulgi_art_18f(
    qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan
):
    """Numer rozrachunku, potwierdzenie, koszt i dzień zeznania należą do podmiotu. Po przełączeniu
    na inną firmę nie mogą zostać w formularzu art. 18f."""
    from PySide6.QtGui import QShowEvent

    dwa = dwa_podmioty_jdg_i_spolka
    _otworz_okres(dwa.spolka.sciezka_bazy, dwa.spolka.entity_id)
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        ekran = okno._ekran_cit
        assert ekran is not None
        # Pola wpisuje się tylko na pokazanym ekranie. Pokazanie czyta kartotekę (`showEvent`), a to pierwsze
        # zlecenie wiąże ekran z podmiotem okna, więc zmiana podmiotu ma do niego dotrzeć. Bez tego kroku
        # test wpisywał pola na ekranie, który nigdy nie został pokazany, czego użytkownik zrobić nie może.
        with pomost_zadan.czekaj_na(
            qtbot,
            cit_modul._POL_PROFIL,
            cit_modul._POL_OKRESY,
            cit_modul._POL_ROZNICE,
            cit_modul._POL_ZLE_DLUGI_LISTA,
            timeout=10000,
        ):
            ekran.showEvent(QShowEvent())
        ekran._pole_zle_dlugi.setText("3")
        ekran._potwierdzenie_zle_dlugi.setChecked(True)
        ekran._pole_koszt_zle_dlugi.setText("1000,00")
        ekran._pole_zlozenie_zle_dlugi.setText("2027-03-01")
        assert ekran._pole_zle_dlugi.text() == "3", "kontrola pozytywna: numer rozrachunku nie został wpisany"

        okno.kontekst_powloki.przelacz_podmiot(dwa.jdg.entity_id)

        assert ekran._pole_zle_dlugi.text() == "", "zmiana podmiotu zostawiła numer rozrachunku"
        assert not ekran._potwierdzenie_zle_dlugi.isChecked(), "zmiana podmiotu zostawiła potwierdzenie"
        assert ekran._pole_koszt_zle_dlugi.text() == "", "zmiana podmiotu zostawiła koszt"
        assert ekran._pole_zlozenie_zle_dlugi.text() == "", "zmiana podmiotu zostawiła dzień zeznania"
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_karta_zle_dlugi_nie_wpisuje_bez_numeru_i_potwierdzenia(
    qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan
):
    """Przycisk „Ujmij korektę z art. 18f” działa dopiero przy numerze rozrachunku i zaznaczonych
    warunkach ust. 9, 10 i 18. Bez któregokolwiek z nich nie ma wiersza ani wywołania usługi."""
    dwa = dwa_podmioty_jdg_i_spolka
    _otworz_okres(dwa.spolka.sciezka_bazy, dwa.spolka.entity_id)
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        ekran = okno._ekran_cit
        assert ekran is not None
        with pomost_zadan.czekaj_na(qtbot, cit_modul._POL_ROZNICE, timeout=10000):
            ekran.odswiez_roznice()
        assert not ekran._przycisk_zle_dlugi.isEnabled()

        ekran._pole_zle_dlugi.setText("3")
        assert not ekran._przycisk_zle_dlugi.isEnabled()
        ekran._potwierdzenie_zle_dlugi.setChecked(True)
        assert ekran._przycisk_zle_dlugi.isEnabled()
        ekran._pole_zle_dlugi.setText("")
        assert not ekran._przycisk_zle_dlugi.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_przycisk_zle_dlugi_wola_usluge_z_potwierdzeniem(
    qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan, monkeypatch
):
    """Wpis przekazuje numer rozrachunku jako liczbę i potwierdzenie jako `True`. Po wyniku okno
    czyści pola i odświeża listę kandydatów, żeby ujęty rozrachunek zniknął z niej."""
    dwa = dwa_podmioty_jdg_i_spolka
    _otworz_okres(dwa.spolka.sciezka_bazy, dwa.spolka.entity_id)
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        ekran = okno._ekran_cit
        assert ekran is not None
        with pomost_zadan.czekaj_na(qtbot, cit_modul._POL_ROZNICE, timeout=10000):
            ekran.odswiez_roznice()

        wolania: list[dict] = []

        def _spy_adapter(cfg, conn, *, kontekst, **kwargs):
            wolania.append(kwargs)
            return 58

        monkeypatch.setattr(polecenia, "ujmij_zly_dlug", _spy_adapter)
        ekran._pole_zle_dlugi.setText("3")
        ekran._potwierdzenie_zle_dlugi.setChecked(True)
        ekran._pole_koszt_zle_dlugi.setText("1000,00")
        with pomost_zadan.czekaj_na(
            qtbot, cit_modul._POL_ZLE_DLUGI, cit_modul._POL_ZLE_DLUGI_LISTA, timeout=10000
        ):
            ekran._przycisk_zle_dlugi.click()

        # Pole złożenia zeznania puste: okno przekazuje brak daty, a usługa decyduje, czy go potrzebuje.
        assert wolania == [
            {
                "rozrachunek_id": 3,
                "potwierdzam_warunki": True,
                "koszt_tekst": "1000,00",
                "zlozenie_zeznania": None,
            }
        ]
        assert "nr 58" in ekran._etykieta_zle_dlugi_stan.text()
        assert ekran._pole_zle_dlugi.text() == ""
        assert not ekran._potwierdzenie_zle_dlugi.isChecked()
        assert ekran._pole_koszt_zle_dlugi.text() == ""
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_ujecie_ulgi_odswieza_roznice_gdy_okres_wybrany(qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan, monkeypatch):
    """N5: po ujęciu korekty z art. 18f przy wybranym okresie ewidencja różnic czyta się od nowa, więc korekta jest
    na niej widoczna, a ponowne kliknięcie nie wpisze jej drugi raz. Bez poprawki ekran odświeżał tylko karty ulg,
    a ewidencja pokazywała stan sprzed ujęcia."""
    dwa = dwa_podmioty_jdg_i_spolka
    _otworz_okres(dwa.spolka.sciezka_bazy, dwa.spolka.entity_id)
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        ekran = okno._ekran_cit
        assert ekran is not None
        _wybierz_okres_roznice(qtbot, pomost_zadan, ekran)
        odswiezenia: list[str] = []
        monkeypatch.setattr(ekran, "odswiez_roznice", lambda: odswiezenia.append("roznice"))
        monkeypatch.setattr(ekran, "odswiez_zle_dlugi", lambda: odswiezenia.append("zle_dlugi"))

        ekran._wynik_gotowy(cit_modul._POL_ZLE_DLUGI, 58)

        assert odswiezenia == ["roznice"]
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_ujecie_ulgi_bez_okresu_odswieza_tylko_karty_ulg(qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan, monkeypatch):
    """N5: bez wybranego okresu nie ma ewidencji do odczytu, więc po ujęciu odświeżają się tylko karty z art. 18f."""
    dwa = dwa_podmioty_jdg_i_spolka
    _otworz_okres(dwa.spolka.sciezka_bazy, dwa.spolka.entity_id)
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        ekran = okno._ekran_cit
        assert ekran is not None
        assert ekran._okres_roznice_id is None
        odswiezenia: list[str] = []
        monkeypatch.setattr(ekran, "odswiez_roznice", lambda: odswiezenia.append("roznice"))
        monkeypatch.setattr(ekran, "odswiez_zle_dlugi", lambda: odswiezenia.append("zle_dlugi"))

        ekran._wynik_gotowy(cit_modul._POL_ZLE_DLUGI, 58)

        assert odswiezenia == ["zle_dlugi"]
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_odmowa_zle_dlugi_wraca_do_okna_bez_wiersza(
    qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan, monkeypatch
):
    """Rozrachunek, którego nie ma w księgach: usługa odmawia, okno pokazuje błąd, przycisk wraca
    do stanu „do poprawy”, a w bazie nie ma wpisu w `zly_dlug_cit`."""
    dwa = dwa_podmioty_jdg_i_spolka
    _otworz_okres(dwa.spolka.sciezka_bazy, dwa.spolka.entity_id)
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    bledy: list[str] = []
    monkeypatch.setattr(
        cit_modul,
        "pokaz_blad_domenowy",
        lambda _rodzic, wyjatek: bledy.append(str(wyjatek)),
    )
    try:
        ekran = okno._ekran_cit
        assert ekran is not None
        with pomost_zadan.czekaj_na(qtbot, cit_modul._POL_ROZNICE, timeout=10000):
            ekran.odswiez_roznice()

        ekran._pole_zle_dlugi.setText("999")
        ekran._potwierdzenie_zle_dlugi.setChecked(True)
        ekran._przycisk_zle_dlugi.click()
        qtbot.waitUntil(lambda: len(bledy) == 1, timeout=10000)

        assert "Nie ma rozrachunku o identyfikatorze 999" in bledy[0]
        assert ekran._przycisk_zle_dlugi.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()

    conn = db.polacz(dwa.spolka.sciezka_bazy)
    try:
        assert conn.execute("SELECT COUNT(*) FROM zly_dlug_cit").fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM roznica_podatkowa WHERE rodzaj IN ('nkup', 'przychod_niepodatkowy')"
        ).fetchone()[0] == 0
    finally:
        conn.close()


def test_dzialalnosc_art38ae_wola_adapter_z_odpowiedzia_wybrana_w_oknie(
    qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan, monkeypatch
):
    """Przycisk „Działalność z art. 38ae…” jest wyłączony, dopóki kartoteka nie istnieje. Gdy
    istnieje, pyta tak albo nie i woła nazwany adapter `polecenia.ustaw_dzialalnosc_art38ae_cit`
    z kartoteką i odpowiedzią, ten sam co CLI i strona."""
    dwa = dwa_podmioty_jdg_i_spolka
    _otworz_okres(dwa.spolka.sciezka_bazy, dwa.spolka.entity_id)
    _ustal_kartoteke(dwa.spolka.sciezka_bazy, dwa.spolka.entity_id)
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    wywolania: list[dict[str, object]] = []

    def adapter(cfg, conn, *, kontekst, profil_id, odpowiedz):
        wywolania.append({"profil_id": profil_id, "odpowiedz": odpowiedz})

    monkeypatch.setattr(polecenia, "ustaw_dzialalnosc_art38ae_cit", adapter)
    monkeypatch.setattr(
        cit_modul.QInputDialog,
        "getItem",
        staticmethod(lambda *_a, **_k: ("tak", True)),
    )
    try:
        ekran = okno._ekran_cit
        with pomost_zadan.czekaj_na(qtbot, cit_modul._POL_PROFIL, timeout=10000):
            ekran.odswiez_profil()
        qtbot.waitUntil(lambda: ekran._profil_id is not None, timeout=10000)
        # Zasłona wczytywania zostaje do odczytu historii, a ona blokuje przyciski; przycisk czeka na jej zdjęcie.
        qtbot.waitUntil(ekran._przycisk_art38ae.isEnabled, timeout=10000)
        assert ekran._przycisk_art38ae.isEnabled()

        ekran._przycisk_art38ae.click()
        qtbot.waitUntil(lambda: len(wywolania) == 1, timeout=10000)
        assert wywolania[0] == {"profil_id": ekran._profil_id, "odpowiedz": "tak"}
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_dzialalnosc_art38ae_bez_kartoteki_jest_wylaczona(
    qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan
):
    dwa = dwa_podmioty_jdg_i_spolka
    _otworz_okres(dwa.spolka.sciezka_bazy, dwa.spolka.entity_id)
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        ekran = okno._ekran_cit
        with pomost_zadan.czekaj_na(qtbot, cit_modul._POL_PROFIL, timeout=10000):
            ekran.odswiez_profil()
        qtbot.waitUntil(lambda: ekran._stos_profil.currentWidget() is ekran._pusty_profil, timeout=10000)
        assert ekran._profil_id is None
        assert not ekran._przycisk_art38ae.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()


# --- kartoteka i korekty: wybory bez wartości domyślnej, adaptery z napisami 1:1 ---


def test_ustalenie_kartoteki_bez_wyboru_nie_wola_adaptera(
    qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan, monkeypatch
):
    """Status zostawiony na „— wybierz —” zatrzymuje zapis: okno nie ma wartości domyślnej
    (reguła 5 AGENTS.md), więc adapter `ustal_profil_cit` nie dostaje żadnego wywołania."""
    dwa = dwa_podmioty_jdg_i_spolka
    _otworz_okres(dwa.spolka.sciezka_bazy, dwa.spolka.entity_id)
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    wolania: list[dict] = []
    monkeypatch.setattr(polecenia, "ustal_profil_cit", lambda *_a, **kw: wolania.append(kw) or 1)
    try:
        ekran = okno._ekran_cit
        assert ekran is not None
        _FalszywyDialog.teksty = [("2027-01-01", True), ("podstawa", True)]
        _FalszywyDialog.wybor = [(cit_modul._NAPIS_WYBIERZ, True)]
        monkeypatch.setattr(cit_modul, "QInputDialog", _FalszywyDialog)

        ekran._ustal_kartoteke()

        assert wolania == []
        assert _FalszywyDialog.wybor == []
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_ustalenie_kartoteki_przekazuje_wybory_do_adaptera(
    qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan, monkeypatch
):
    """Pełne wybory z dialogów idą do adaptera `polecenia.ustal_profil_cit` 1:1: data, status,
    zaliczki i podstawa jako napisy, bez wartości domyślnej po stronie okna."""
    dwa = dwa_podmioty_jdg_i_spolka
    _otworz_okres(dwa.spolka.sciezka_bazy, dwa.spolka.entity_id)
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    wolania: list[dict] = []

    def _spy_adapter(cfg, conn, *, kontekst, **kwargs):
        wolania.append(kwargs)
        return 9

    monkeypatch.setattr(polecenia, "ustal_profil_cit", _spy_adapter)
    try:
        ekran = okno._ekran_cit
        assert ekran is not None
        _FalszywyDialog.teksty = [("2027-01-01", True), ("uchwała wspólników", True)]
        _FalszywyDialog.wybor = [("Mały podatnik", True), ("Miesięczna", True)]
        monkeypatch.setattr(cit_modul, "QInputDialog", _FalszywyDialog)
        monkeypatch.setattr(cit_modul, "potwierdz_nieodwracalne", lambda *_a, **_k: True)

        with pomost_zadan.czekaj_na(qtbot, cit_modul._POL_PROFIL_USTAL, timeout=10000):
            ekran._ustal_kartoteke()

        assert wolania == [
            {
                "obowiazuje_od_tekst": "2027-01-01",
                "status_podatnika": "maly",
                "czestotliwosc_zaliczek": "miesieczna",
                "podstawa": "uchwała wspólników",
            }
        ]
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_usuniecie_korekty_bez_potwierdzenia_nie_wola_adaptera(
    qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan, monkeypatch
):
    """Pytanie o usunięcie ma domyślną odpowiedź „Nie”: bez wyraźnego „Tak” wpis zostaje."""
    dwa = dwa_podmioty_jdg_i_spolka
    _otworz_okres(dwa.spolka.sciezka_bazy, dwa.spolka.entity_id)
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    wolania: list[dict] = []
    monkeypatch.setattr(polecenia, "usun_roznice_cit", lambda *_a, **kw: wolania.append(kw))
    try:
        ekran = okno._ekran_cit
        assert ekran is not None
        ekran._wiersze_roznic = (
            polecenia.WierszRoznicyCit(
                id=5, data_ujecia="2027-05-12", kwota="500,00", kierunek="zmniejsza",
                rodzaj="przychod_niepodatkowy", opis="Dywidenda", podstawa_prawna="art. 12 ust. 1",
            ),
        )
        ekran._tabela_roznice.setRowCount(1)
        ekran._tabela_roznice.setCurrentCell(0, 0)
        ekran._ustaw_stan_usuwania()
        assert ekran._przycisk_usun_roznice.isEnabled()
        pytania: list[tuple] = []

        def pytanie(*args, **_k):
            pytania.append(args)
            return cit_modul.QMessageBox.StandardButton.No

        monkeypatch.setattr(cit_modul.QMessageBox, "question", staticmethod(pytanie))

        ekran._usun_roznice()
        # Wątek bazy wykonuje zadania po kolei: wynik odświeżenia wraca dopiero po ewentualnym usunięciu.
        with pomost_zadan.czekaj_na(qtbot, cit_modul._POL_ROZNICE, timeout=10000):
            ekran.odswiez_roznice()

        assert len(pytania) == 1
        # Argumenty QMessageBox.question: rodzic, tytuł, tekst, przyciski, przycisk domyślny.
        assert pytania[0][4] == cit_modul.QMessageBox.StandardButton.No
        assert wolania == []
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_usuniecie_korekty_po_tak_wola_adapter_z_numerem_zaznaczonego_wiersza(
    qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan, monkeypatch
):
    """Odpowiedź „Tak” zleca usunięcie korekty z numerem zaznaczonego wiersza (tu nr 5) przez prawdziwy
    `WatekBazy` i ten sam adapter co CLI `cit roznica usun`."""
    dwa = dwa_podmioty_jdg_i_spolka
    _otworz_okres(dwa.spolka.sciezka_bazy, dwa.spolka.entity_id)
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    wolania: list[dict] = []
    monkeypatch.setattr(polecenia, "usun_roznice_cit", lambda *_a, **kw: wolania.append(kw))
    try:
        ekran = okno._ekran_cit
        assert ekran is not None
        ekran._wiersze_roznic = (
            polecenia.WierszRoznicyCit(
                id=5, data_ujecia="2027-05-12", kwota="500,00", kierunek="zmniejsza",
                rodzaj="przychod_niepodatkowy", opis="Dywidenda", podstawa_prawna="art. 12 ust. 1",
            ),
        )
        ekran._tabela_roznice.setRowCount(1)
        ekran._tabela_roznice.setCurrentCell(0, 0)
        ekran._ustaw_stan_usuwania()
        monkeypatch.setattr(
            cit_modul.QMessageBox, "question", staticmethod(lambda *_a, **_k: cit_modul.QMessageBox.StandardButton.Yes)
        )
        with pomost_zadan.czekaj_na(qtbot, cit_modul._POL_ROZNICA_USUN, timeout=10000):
            ekran._usun_roznice()

        assert [w["roznica_id"] for w in wolania] == [5]
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_odmowa_uzupelnienia_roznicy_zdejmuje_zaslone_i_zostaje_pod_przyciskiem(
    qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan, monkeypatch
):
    """Odmowa odpowiedzi na wpis sprzed rozróżnienia zdejmuje zasłonę i zostaje pod przyciskiem. Bez trasy błędu
    szła do okna głównego, a ekran CIT zostawał zablokowany napisem „Zapisywanie odpowiedzi…”."""
    dwa = dwa_podmioty_jdg_i_spolka
    _otworz_okres(dwa.spolka.sciezka_bazy, dwa.spolka.entity_id)
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)

    def _odmowa_adaptera(*_a, **_k):
        raise RuntimeError("Ten wpis ma już odpowiedź.")

    monkeypatch.setattr(polecenia, "uzupelnij_roznice_cit", _odmowa_adaptera)
    monkeypatch.setattr(cit_modul, "_wybierz_z_listy", lambda *_a, **_k: "trwaly")
    monkeypatch.setattr(
        cit_modul.QMessageBox, "question", staticmethod(lambda *_a, **_k: cit_modul.QMessageBox.StandardButton.Yes)
    )
    try:
        ekran = okno._ekran_cit
        assert ekran is not None
        ekran._wiersze_roznic = (
            polecenia.WierszRoznicyCit(
                id=5, data_ujecia="2027-05-12", kwota="500,00", kierunek="zmniejsza",
                rodzaj="przychod_niepodatkowy", opis="Dywidenda", podstawa_prawna="art. 12 ust. 1",
                czego_brakuje="charakter",
            ),
        )
        ekran._tabela_roznice.setRowCount(1)
        ekran._tabela_roznice.setCurrentCell(0, 0)

        ekran._uzupelnij_roznice()
        qtbot.waitUntil(lambda: "Odmowa:" in ekran._etykieta_roznica_stan.text(), timeout=10000)

        assert "Ten wpis ma już odpowiedź." in ekran._etykieta_roznica_stan.text()
        assert not ekran._zaslona.isVisibleTo(ekran)
        assert ekran._przycisk_uzupelnij_roznice.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_tabela_roznic_pokazuje_nr_i_brakuje_z_wiersza(qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan):
    """Tabela „Ewidencja różnic” ma kolumnę „Nr” (id wpisu) i „Brakuje” (`czego_brakuje`). Wpis sprzed rozróżnienia
    bez charakteru pokazuje „charakter”, a wpis z odpowiedzią ma puste pole. Okno tego nie liczy, tylko pokazuje."""
    dwa = dwa_podmioty_jdg_i_spolka
    _otworz_okres(dwa.spolka.sciezka_bazy, dwa.spolka.entity_id)
    okres_id = _id_okresu(dwa.spolka.sciezka_bazy, "2027")
    conn = db.polacz(dwa.spolka.sciezka_bazy)
    try:
        # Wpis sprzed migracji 0336: charakter wyzerowany, znacznik pytania zostaje (tak jak w test_jpk_kr_pd).
        bez_odpowiedzi = podatki_cit.zapisz_roznice(
            conn, okres_id=okres_id, data_ujecia=date(2027, 3, 10), rodzaj="przychod_niepodatkowy",
            kwota=Decimal("500.00"), opis="Dywidenda bez odpowiedzi",
            podstawa_prawna="art. 12 ust. 1 (dane testowe)", charakter="przejsciowy",
        )
        conn.execute(
            "UPDATE roznica_podatkowa SET charakter = NULL, wymaga_odpowiedzi = 1 WHERE id = ?", (bez_odpowiedzi,)
        )
        z_odpowiedzia = podatki_cit.zapisz_roznice(
            conn, okres_id=okres_id, data_ujecia=date(2027, 4, 10), rodzaj="przychod_niepodatkowy",
            kwota=Decimal("200.00"), opis="Dywidenda z odpowiedzią",
            podstawa_prawna="art. 12 ust. 1 (dane testowe)", charakter="trwaly",
        )
    finally:
        conn.close()

    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        ekran = okno._ekran_cit
        assert ekran is not None
        _wybierz_okres_roznice(qtbot, pomost_zadan, ekran)

        tabela = ekran._tabela_roznice
        assert tabela.rowCount() == 2
        naglowki = [tabela.horizontalHeaderItem(k).text() for k in range(tabela.columnCount())]
        kol_nr = naglowki.index("Nr")
        kol_brakuje = naglowki.index("Brakuje")
        wiersz_po_nr = {tabela.item(r, kol_nr).text(): r for r in range(tabela.rowCount())}
        assert tabela.item(wiersz_po_nr[str(bez_odpowiedzi)], kol_brakuje).text() == "charakter"
        assert tabela.item(wiersz_po_nr[str(z_odpowiedzia)], kol_brakuje).text() == ""
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_wydruk_zestawienia_rocznego_wola_adapter_z_okresem_z_listy(
    qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan, monkeypatch
):
    """Przycisk wydruku zestawienia zleca `zapisz_wydruk_ewidencji_rocznej_cit` z okresem wybranym
    na liście (nie z wartości domyślnej) przez prawdziwy `WatekBazy`; ten sam adapter co CLI `cit roczne --wydruk`."""
    dwa = dwa_podmioty_jdg_i_spolka
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    wolania: list[int] = []

    def _spy_adapter(cfg, conn, *, kontekst, okres_id):
        wolania.append(okres_id)
        return Path("zestawienie.md")

    monkeypatch.setattr(polecenia, "zapisz_wydruk_ewidencji_rocznej_cit", _spy_adapter)
    monkeypatch.setattr(cit_modul.QMessageBox, "information", staticmethod(lambda *_a, **_k: None))
    try:
        ekran = okno._ekran_cit
        assert ekran is not None
        ekran._lista_okresow.addItem("2026", 7)
        ekran._lista_okresow.setCurrentIndex(ekran._lista_okresow.count() - 1)
        with pomost_zadan.czekaj_na(qtbot, cit_modul._POL_WYDRUK_ROCZNE, timeout=10000):
            ekran._zapisz_wydruk_roczne()
        assert wolania == [7]
    finally:
        watek.zatrzymaj()
        watek.wait()


def _odpowiedz_nie_i_kurs(ekran) -> None:
    """Stan po potwierdzeniu w jednym okresie: trzy „nie” i napis kursu z tego roku."""
    for pole in ekran._wybory_stawki.values():
        pole.setCurrentIndex(pole.findData(False))
    ekran._etykieta_kurs_38ae.setText("Kurs EUR 4,2 z dnia 2027-01-04 (tabela 1/A/NBP/2027).")


def test_zmiana_okresu_i_podmiotu_czysci_odpowiedzi_stawki_i_kurs(
    qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan
):
    """Odpowiedzi o warunkach stawki 9% i napis kursu art. 38ae należą do okresu, który je potwierdził.
    Po przełączeniu listy na 2028 trzy pytania wracają na „— wybierz —” i napis kursu znika, więc
    „Potwierdź warunki” nie zapisze odpowiedzi roku 2027 dla roku 2028. Zmiana podmiotu czyści to samo."""
    dwa = dwa_podmioty_jdg_i_spolka
    _otworz_okres(dwa.spolka.sciezka_bazy, dwa.spolka.entity_id)
    _otworz_drugi_okres(dwa.spolka.sciezka_bazy, dwa.spolka.entity_id)
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        ekran = okno._ekran_cit
        assert ekran is not None
        with pomost_zadan.czekaj_na(qtbot, cit_modul._POL_OKRESY, timeout=10000):
            ekran.odswiez_okresy()
        lista = ekran._lista_okresow
        with pomost_zadan.czekaj_na(qtbot, cit_modul._POL_STAWKA, timeout=10000):
            lista.setCurrentIndex(lista.findData(_id_okresu(dwa.spolka.sciezka_bazy, "2027")))

        _odpowiedz_nie_i_kurs(ekran)
        with pomost_zadan.czekaj_na(qtbot, cit_modul._POL_STAWKA, timeout=10000):
            lista.setCurrentIndex(lista.findData(_id_okresu(dwa.spolka.sciezka_bazy, "2028")))
        assert [pole.currentData() for pole in ekran._wybory_stawki.values()] == [None, None, None]
        assert ekran._etykieta_kurs_38ae.text() == ""
        assert not ekran._przycisk_stawka.isEnabled()

        _odpowiedz_nie_i_kurs(ekran)
        ekran._podmiot_zmieniony(dwa.spolka.entity_id)
        assert [pole.currentData() for pole in ekran._wybory_stawki.values()] == [None, None, None]
        assert ekran._etykieta_kurs_38ae.text() == ""
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_pokazanie_ekranu_czyta_kartoteke_okresy_i_ewidencje_od_nowa(
    qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan
):
    """Wejście na ekran CIT czyta kartotekę, listę okresów i ewidencję (C110#5). Okres otwarty w Księgach
    po pierwszym pokazaniu ma się pojawić na liście przy następnym, a zakładka Różnice bez wybranego okresu
    mówi, że trzeba go wybrać, zamiast zostawiać pustą tabelę bez zdania."""
    from PySide6.QtGui import QShowEvent

    dwa = dwa_podmioty_jdg_i_spolka
    _otworz_okres(dwa.spolka.sciezka_bazy, dwa.spolka.entity_id)
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        ekran = okno._ekran_cit
        assert ekran is not None
        with pomost_zadan.czekaj_na(
            qtbot, cit_modul._POL_PROFIL, cit_modul._POL_OKRESY, cit_modul._POL_ROZNICE, timeout=10000
        ):
            ekran.showEvent(QShowEvent())
        assert ekran._lista_okresow.count() == 2
        assert ekran._lista_okresow_roznice.count() == 2
        assert ekran._stos_roznice.currentWidget() is ekran._pusty_roznice
        assert ekran._pusty_roznice._naglowek.text() == "Nie wybrano okresu obrotowego"

        _otworz_drugi_okres(dwa.spolka.sciezka_bazy, dwa.spolka.entity_id)
        with pomost_zadan.czekaj_na(
            qtbot, cit_modul._POL_PROFIL, cit_modul._POL_OKRESY, cit_modul._POL_ROZNICE, timeout=10000
        ):
            ekran.showEvent(QShowEvent())
        assert ekran._lista_okresow.count() == 3
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_zestawienie_roczne_pokazuje_kwoty_w_swoich_polach(qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan):
    """Panel i tabela zestawienia rocznego (dane do CIT-8, C111#8) pokazują każdą kwotę przy własnej
    etykiecie. Kwoty są wpisane w teście ręcznie, a ekran ich nie liczy: dopłata 400,00 zł, nadpłata 0,00 zł.
    Zamiana pól w `_pokaz_roczne` albo brak tabeli czerwieni test."""
    dwa = dwa_podmioty_jdg_i_spolka
    _otworz_okres(dwa.spolka.sciezka_bazy, dwa.spolka.entity_id)
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        ekran = okno._ekran_cit
        assert ekran is not None
        dane = polecenia.DaneEwidencjiRocznejCit(
            okres_nazwa="2027",
            status_podatnika="podatnik pozostały",
            czestotliwosc_zaliczek="miesięczna",
            podstawa_statusu="kartoteka",
            stawka="9%",
            dochod="10 000,00 zł",
            podstawa_opodatkowania="10 000,00 zł",
            podatek_nalezny="900,00 zł",
            zaliczki_zaplacone="500,00 zł",
            do_zaplaty="400,00 zł",
            nadplata="0,00 zł",
            strata_podatkowa="0,00 zł",
            wersja_regul="2027-01",
            wiersze=(
                polecenia.WierszEwidencjiCit("A", "Dopłata", "400,00 zł"),
                polecenia.WierszEwidencjiCit("B", "Nadpłata", "0,00 zł"),
            ),
        )
        ekran._pokaz_roczne(dane)

        panel = {etykieta.text(): wartosc.text() for etykieta, wartosc in ekran._panel_roczne._wiersze}
        assert panel["Dopłata"] == "400,00 zł"
        assert panel["Nadpłata"] == "0,00 zł"
        assert panel["Podatek należny"] == "900,00 zł"
        assert panel["Dochód podatkowy"] == "10 000,00 zł"
        tabela = [
            [ekran._tabela_roczne.item(wiersz, kolumna).text() for kolumna in range(3)]
            for wiersz in range(ekran._tabela_roczne.rowCount())
        ]
        assert tabela == [["A", "Dopłata", "400,00 zł"], ["B", "Nadpłata", "0,00 zł"]]
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_ustalenie_kartoteki_bez_potwierdzenia_nie_wola_adaptera(
    qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan, monkeypatch
):
    """Cztery okienka wypełnione, potem `potwierdz_nieodwracalne` zwraca False: kartoteka się nie zapisuje, adapter
    nie dostaje wywołania. Ręcznie: zero wywołań. Przed poprawką zapis szedł bez pytania, więc asercja pada na
    niepustej liście wywołań."""
    dwa = dwa_podmioty_jdg_i_spolka
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    wolania: list[dict] = []

    def _spy_adapter(cfg, conn, *, kontekst, **kwargs):
        wolania.append(kwargs)
        return 9

    monkeypatch.setattr(polecenia, "ustal_profil_cit", _spy_adapter)
    monkeypatch.setattr(cit_modul, "potwierdz_nieodwracalne", lambda *_a, **_k: False)
    try:
        ekran = okno._ekran_cit
        assert ekran is not None
        _FalszywyDialog.teksty = [("2027-01-01", True), ("uchwała wspólników", True)]
        _FalszywyDialog.wybor = [("Mały podatnik", True), ("Miesięczna", True)]
        monkeypatch.setattr(cit_modul, "QInputDialog", _FalszywyDialog)
        ekran._ustal_kartoteke()
        assert wolania == []
        # Anulowanie nie wyłącza przycisku: wyłączenie idzie dopiero po potwierdzeniu, więc przycisk zostaje aktywny.
        assert ekran._przycisk_ustal_profil.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_usuniecie_kartoteki_bez_potwierdzenia_nie_wola_adaptera(qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan, monkeypatch):
    """Przycisk „Usuń ostatnią kartotekę” z odmowanym potwierdzeniem nie wola adaptera. Ręcznie: zero wywołań.
    Przed zmianą przycisku nie było, więc asercja na `_przycisk_usun_profil` pada na AttributeError."""
    from eliczydlo.gui.polecenia import DaneProfiluCit

    dwa = dwa_podmioty_jdg_i_spolka
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    wolania: list[dict] = []
    monkeypatch.setattr(polecenia, "usun_profil_cit", lambda cfg, conn, *, kontekst: wolania.append({}))
    monkeypatch.setattr(cit_modul, "potwierdz_nieodwracalne", lambda *_a, **_k: False)
    try:
        ekran = okno._ekran_cit
        assert ekran is not None
        ekran._pokaz_otwarta(
            DaneProfiluCit(
                id=1,
                obowiazuje_od="2027-01-01",
                status_podatnika="maly",
                czestotliwosc_zaliczek="miesieczna",
                podstawa="test",
                dzialalnosc_38ae="brak odpowiedzi",
            )
        )
        assert ekran._przycisk_usun_profil.isEnabled()
        ekran._usun_kartoteke()
        assert wolania == []
        assert ekran._przycisk_usun_profil.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_usuniecie_kartoteki_po_odmowie_przycisk_znow_dziala(qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan, monkeypatch):
    """Usługa odmawia (kartoteka w zamkniętym roku): przycisk wraca do aktywnego, a etykieta pokazuje odmowę.
    Ręcznie: jedna odmowa, po niej przycisk aktywny. Przed rejestracją polecenia w routerze błędów przycisk
    zostawał wyłączony, bo błąd szedł do odbiorcy domyślnego."""
    from eliczydlo.bledy import PodatkiError
    from eliczydlo.gui.polecenia import DaneProfiluCit

    dwa = dwa_podmioty_jdg_i_spolka
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)

    def _odmowa(cfg, conn, *, kontekst):
        raise PodatkiError("Kartoteka należy do zamkniętego roku.", kod="podatki.cit_profil_okres_zamkniety")

    monkeypatch.setattr(polecenia, "usun_profil_cit", _odmowa)
    monkeypatch.setattr(cit_modul, "potwierdz_nieodwracalne", lambda *_a, **_k: True)
    try:
        ekran = okno._ekran_cit
        assert ekran is not None
        ekran._pokaz_otwarta(
            DaneProfiluCit(
                id=1,
                obowiazuje_od="2026-01-01",
                status_podatnika="maly",
                czestotliwosc_zaliczek="miesieczna",
                podstawa="test",
                dzialalnosc_38ae="brak odpowiedzi",
            )
        )
        ekran._usun_kartoteke()
        qtbot.waitUntil(
            lambda: ekran._przycisk_usun_profil.isEnabled() and "Odmowa" in ekran._etykieta_profil_stan.text(),
            timeout=10000,
        )
        assert "zamkniętego roku" in ekran._etykieta_profil_stan.text()
    finally:
        watek.zatrzymaj()
        watek.wait()


def _dodaj_kartoteke_cit(sciezka_bazy, *, od: str, status: str) -> None:
    """Kartoteka wpisana usługą `ustal_profil`, jak w oknie. Usługa zamyka poprzednią dniem przed nową."""
    from eliczydlo.uslugi import cit as uslugi_cit

    conn = db.polacz(sciezka_bazy)
    try:
        uslugi_cit.ustal_profil(
            conn,
            kontekst=kontekst_testowy("kartoteka CIT okna"),
            obowiazuje_od=date.fromisoformat(od),
            status_podatnika=status,
            czestotliwosc_zaliczek="miesieczna",
            podstawa="test okna",
        )
    finally:
        conn.close()


def test_usuniecie_kartoteki_pyta_o_otwarta_a_nie_o_dzisiejsza(qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan, monkeypatch):
    """Dwie kartoteki: od 2026-01-01 (maly), obowiązująca dziś, i od 2062-01-01 (pozostały), otwarta. Usługa kasuje
    otwartą, więc przycisk jest aktywny, a dialog podaje 2062-01-01 i nie wspomina 2026-01-01. Ręcznie: poprzednia
    kartoteka kończy się dzień przed 2062-01-01, czyli 2061-12-31, więc dzisiejsza data należy do pierwszej.
    Przed poprawką okno brało datę z kartoteki obowiązującej dziś, czyli dialog podawałby 2026-01-01."""
    dwa = dwa_podmioty_jdg_i_spolka
    _dodaj_kartoteke_cit(dwa.spolka.sciezka_bazy, od="2026-01-01", status="maly")
    _dodaj_kartoteke_cit(dwa.spolka.sciezka_bazy, od="2062-01-01", status="pozostaly")
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    zapytania: list[str] = []
    monkeypatch.setattr(
        cit_modul, "potwierdz_nieodwracalne", lambda *a, **k: zapytania.append(" ".join(map(str, a))) or False
    )
    try:
        ekran = okno._ekran_cit
        assert ekran is not None
        with pomost_zadan.czekaj_na(
            qtbot, cit_modul._POL_PROFIL, cit_modul._POL_OTWARTA, cit_modul._POL_HISTORIA, timeout=10000
        ):
            ekran.odswiez_profil()
        qtbot.waitUntil(ekran._przycisk_usun_profil.isEnabled, timeout=10000)
        ekran._usun_kartoteke()
        assert len(zapytania) == 1
        assert "2062-01-01" in zapytania[0]
        assert "2026-01-01" not in zapytania[0]
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_jedyna_kartoteka_z_data_przyszla_daje_przycisk_usuniecia(qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan, monkeypatch):
    """Jedyna kartoteka ma przez pomyłkę datę przyszłą (2062-01-01). Nie obowiązuje dziś, więc kartoteka obowiązująca
    dziś nie istnieje, a przycisk usuwania musi być aktywny, bo usługa tę kartotekę kasuje. Przed poprawką przycisk
    był wyłączony, choć właśnie po to powstał."""
    dwa = dwa_podmioty_jdg_i_spolka
    _dodaj_kartoteke_cit(dwa.spolka.sciezka_bazy, od="2062-01-01", status="pozostaly")
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    zapytania: list[str] = []
    monkeypatch.setattr(
        cit_modul, "potwierdz_nieodwracalne", lambda *a, **k: zapytania.append(" ".join(map(str, a))) or False
    )
    try:
        ekran = okno._ekran_cit
        assert ekran is not None
        with pomost_zadan.czekaj_na(
            qtbot, cit_modul._POL_PROFIL, cit_modul._POL_OTWARTA, cit_modul._POL_HISTORIA, timeout=10000
        ):
            ekran.odswiez_profil()
        qtbot.waitUntil(ekran._przycisk_usun_profil.isEnabled, timeout=10000)
        ekran._usun_kartoteke()
        assert len(zapytania) == 1
        assert "2062-01-01" in zapytania[0]
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_bez_kartoteki_przycisk_usuniecia_jest_wylaczony(qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan):
    """Spółka bez kartotek: przycisk usuwania wyłączony, a ekran pokazuje pusty widok kartoteki."""
    dwa = dwa_podmioty_jdg_i_spolka
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        ekran = okno._ekran_cit
        assert ekran is not None
        with pomost_zadan.czekaj_na(
            qtbot, cit_modul._POL_PROFIL, cit_modul._POL_OTWARTA, cit_modul._POL_HISTORIA, timeout=10000
        ):
            ekran.odswiez_profil()
        qtbot.waitUntil(lambda: ekran._stos_profil.currentWidget() is ekran._pusty_profil, timeout=10000)
        assert not ekran._przycisk_usun_profil.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()
