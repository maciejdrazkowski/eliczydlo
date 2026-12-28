"""Powłoka W EKRANACH: czy zapadka
`KontekstPowloki` faktycznie działa w KAŻDYM ekranie, który sam pyta
wątek bazy — a nie tylko w `OknoGlowne`, gdzie sprawdza ją
`test_gui_powloka.py`.

Dlaczego to jest osobny plik i dlaczego trzy ekrany, a nie jeden: samo
podstawienie `self._kontekst.wyslij` za `self._watek.wykonaj`
kompiluje się i przechodzi wszystkie dotychczasowe testy również wtedy,
gdy zapadka w `_wynik_gotowy` została pominięta albo wpięta po pierwszym
`setText`. Jedynym dowodem, że ekran jest podpięty, jest odegranie na nim
tej właśnie awarii: zlecenie dla podmiotu A, przełączenie podmiotu,
zaległa odpowiedź. Jeden ekran dowodziłby jednego ekranu.

Każdy scenariusz ma DWIE kontrole pozytywne — odpowiedź przed
przełączeniem i odpowiedź po przełączeniu. Bez nich test przechodziłby
także dla ekranu, który nie pokazuje niczego NIGDY, a to jest usterka
gorsza od tej, której szukamy.

Zlecenia idą przez ATRAPĘ zleceniodawcy, nie przez prawdziwy wątek:
rewizja ma zostać zapamiętana, ale żadna prawdziwa odpowiedź nie ma
prawa przyjść i zdjąć pozycji z kolejki w środku testu (ten sam powód i
ta sama atrapa co w części A `test_gui_powloka.py`). Wątek bazy jest tu
zbudowany, ale NIE uruchomiony — ekrany potrzebują go wyłącznie do
podłączenia sygnałów i `router_bledow`.

Część D bada `WatekBazy` osobno: koperta ma brać podmiot z powłoki
okna, a nie z `config.toml`. To jest sedno całej zmiany — bez tego
przełączenie podmiotu w nagłówku nie zmienia tego, czyja baza jest
stemplowana w dzienniku zdarzeń."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date
from decimal import Decimal
from typing import Any, Callable

import pytest
from PySide6.QtWidgets import QWidget

from eliczydlo.bledy import OknoError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.faktury.widok import WierszFaktury
from eliczydlo.gui.kontekst_powloki import KontekstPowloki
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.kontrahenci.cache import KontrahentCache
from eliczydlo.kpir.srodki_trwale import WierszSrodkaTrwalego

# Prywatne stałe modułów ekranów — importowane jawnie, bo te testy
# sprawdzają umowę WEWNĘTRZNĄ (którym id polecenia odpowiada która lista),
# tak samo jak `test_gui_powloka.py` importuje `_POL_KSIEGA`.
from eliczydlo.gui.screens.faktury_sprzedaz import (  # noqa: E402

    EkranFakturySprzedazy,
    _POL_LISTA as _POL_FAKTURY,
)
from eliczydlo.gui.screens.kontrahenci import (  # noqa: E402

    EkranKontrahenci,
    _POL_LISTA as _POL_KONTRAHENCI,
)
from eliczydlo.gui.screens.srodki_trwale import (  # noqa: E402

    EkranSrodkiTrwale,
    _POL_LISTA as _POL_SRODKI,
)

#: Podmiot startowy i podmiot po przełączeniu. Dwa różne NIP-y, bo
#: `przelacz_podmiot` na ten sam identyfikator celowo nie robi nic.
NIP_A = "1111111111"
NIP_B = "9999999999"


class _AtrapaZleceniodawcy:
    """Protokół `kontekst_powloki.Zleceniodawca` w kilku linijkach —
    zapamiętuje wywołania zamiast dotykać bazy."""

    def __init__(self) -> None:
        self.wywolania: list[tuple[object, Callable[..., Any], tuple, str, dict]] = []

    def wykonaj(
        self,
        id_zadania: object,
        polecenie: Callable[..., Any],
        *args: Any,
        opis: str = "",
        **kwargs: Any,
    ) -> None:
        self.wywolania.append((id_zadania, polecenie, args, opis, kwargs))


def _cfg(tmp_path) -> Konfiguracja:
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
def cfg(tmp_path) -> Konfiguracja:
    return _cfg(tmp_path)


@pytest.fixture
def watek(cfg, tmp_path, qapp) -> WatekBazy:
    """Wątek ZBUDOWANY, ale nieuruchomiony — patrz docstring modułu.

    Nie ma tu `zatrzymaj`/`wait`, bo nie ma czego zatrzymywać:
    `QThread.run` nigdy nie ruszył, a kolejka poleceń jest zwykłą
    `queue.Queue`, która nie trzyma żadnego zasobu systemowego."""
    return WatekBazy(cfg, tmp_path / "test.db")


@pytest.fixture
def okno_z_powloka(qtbot) -> QWidget:
    """Namiastka `OknoGlowne` — widżet-rodzic z atrybutem
    `kontekst_powloki`.

    Tyle wystarczy, bo `dialogi.znajdz_powloke` idzie w górę po łańcuchu
    rodziców i pyta o ten jeden atrybut. Prawdziwe `OknoGlowne`
    postawiłoby przy okazji dziewięć ekranów i prawdziwy wątek bazy, a
    żadna z tych rzeczy nie ma wpływu na regułę, którą te testy badają."""
    rodzic = QWidget()
    qtbot.addWidget(rodzic)
    rodzic.kontekst_powloki = KontekstPowloki(NIP_A, rodzic)
    return rodzic


def _sprawdz_zapadke(
    ekran,
    okno_z_powloka: QWidget,
    id_polecenia: object,
    ile_wierszy: Callable[[], int],
    wiersze: Callable[[int], tuple],
) -> None:
    """Jeden scenariusz zaległej odpowiedzi, wspólny dla wszystkich
    ekranów z listą. `wiersze(n)` buduje n wierszy typu, którego oczekuje
    model danego ekranu — liczba jest tu jedyną treścią, która ma
    znaczenie."""
    powloka = okno_z_powloka.kontekst_powloki
    atrapa = _AtrapaZleceniodawcy()

    # Kontrola pozytywna 1: zlecenie i odpowiedź w tej samej rewizji.
    # Bez niej dalsza część nie dowodziłaby niczego — przechodziłaby
    # również dla ekranu, który nie pokazuje danych nigdy.
    ekran._kontekst.wyslij(atrapa, id_polecenia, lambda: None)
    ekran._wynik_gotowy(id_polecenia, wiersze(1))
    assert ile_wierszy() == 1, (
        "odpowiedź bieżącej rewizji nie trafiła na ekran — kontrola "
        "pozytywna nie przechodzi, więc test zaległej odpowiedzi niżej "
        "nie mierzyłby niczego"
    )

    # Zlecenie, które będzie „w locie" w chwili przełączenia podmiotu.
    ekran._kontekst.wyslij(atrapa, id_polecenia, lambda: None)
    powloka.przelacz_podmiot(NIP_B)

    assert ile_wierszy() == 0, (
        "przełączenie podmiotu nie wyczyściło ekranu — dane podmiotu A "
        "leżą pod nazwą podmiotu B, choćby tylko do czasu odpowiedzi"
    )

    # Zaległa odpowiedź sprzed przełączenia. Inna liczba wierszy niż
    # przed i po, żeby asercja mierzyła skutek, a nie brak wyjątku.
    ekran._wynik_gotowy(id_polecenia, wiersze(3))
    assert ile_wierszy() == 0, (
        "zaległa odpowiedź sprzed przełączenia podmiotu wpadła na "
        "przełączony ekran — pokazuje cudze dane pod cudzą nazwą"
    )

    # Kontrola pozytywna 2: świeże zlecenie PO przełączeniu ma dojść.
    # Bez niej przechodziłby też ekran, który po pierwszym przełączeniu
    # unieważnia już wszystko na zawsze.
    ekran._kontekst.wyslij(atrapa, id_polecenia, lambda: None)
    ekran._wynik_gotowy(id_polecenia, wiersze(2))
    assert ile_wierszy() == 2, (
        "odpowiedź zlecona PO przełączeniu podmiotu została odrzucona — "
        "ekran unieważnia własne, świeże zlecenia"
    )


# --------------------------------------------------------------------
# Część A — Faktury sprzedaży
# --------------------------------------------------------------------


def _faktury(ile: int) -> tuple[WierszFaktury, ...]:
    return tuple(
        WierszFaktury(
            id=lp,
            numer=f"FV/{lp}/2026",
            data_wystawienia="2026-01-01",
            nabywca_nazwa="Nabywca",
            nabywca_nip="2222222222",
            brutto=Decimal("123.00"),
            status="wystawiona",
            status_opis="wystawiona",
            nr_ksef=None,
            sciezka_pdf=None,
        )
        for lp in range(1, ile + 1)
    )


def test_zalegla_odpowiedz_nie_wpada_na_przelaczony_ekran_faktur_sprzedazy(
    qtbot, cfg, watek, okno_z_powloka
):
    from eliczydlo.gui.stan_aplikacji import StanAplikacji

    stan = StanAplikacji(srodowisko_domyslne="test")
    ekran = EkranFakturySprzedazy(cfg, watek, stan, okno_z_powloka)
    _sprawdz_zapadke(
        ekran, okno_z_powloka, _POL_FAKTURY, ekran._model.rowCount, _faktury
    )


# --------------------------------------------------------------------
# Część B — Kontrahenci
# --------------------------------------------------------------------


def _kontrahenci(ile: int) -> tuple[KontrahentCache, ...]:
    return tuple(
        KontrahentCache(
            nip=f"111111111{lp}",
            nazwa=f"Kontrahent {lp}",
            adres="ul. Testowa 1",
            data_zapisu="2026-01-01",
            status_vat="Czynny",
        )
        for lp in range(1, ile + 1)
    )


def test_zalegla_odpowiedz_nie_wpada_na_przelaczony_ekran_kontrahentow(
    qtbot, cfg, watek, okno_z_powloka
):
    from eliczydlo.gui.stan_aplikacji import StanAplikacji

    stan = StanAplikacji(srodowisko_domyslne="test")
    ekran = EkranKontrahenci(cfg, watek, stan, okno_z_powloka)
    _sprawdz_zapadke(
        ekran, okno_z_powloka, _POL_KONTRAHENCI, ekran._model.rowCount, _kontrahenci
    )


# --------------------------------------------------------------------
# Część C — Środki trwałe
# --------------------------------------------------------------------


def _srodki(ile: int) -> tuple[WierszSrodkaTrwalego, ...]:
    zero = Decimal("0")
    return tuple(
        WierszSrodkaTrwalego(
            id=lp,
            nazwa=f"Środek {lp}",
            kst="491",
            data_przyjecia="2026-01-01",
            wartosc_poczatkowa=Decimal("1000.00"),
            metoda_amortyzacji="liniowa",
            stawka_amortyzacji_roczna=Decimal("0.20"),
            odpis_miesieczny=zero,
            dotychczasowe_odpisy=zero,
            wartosc_netto=Decimal("1000.00"),
        )
        for lp in range(1, ile + 1)
    )


def test_zalegla_odpowiedz_nie_wpada_na_przelaczony_ekran_srodkow_trwalych(
    qtbot, cfg, watek, okno_z_powloka
):
    ekran = EkranSrodkiTrwale(cfg, watek, okno_z_powloka)
    _sprawdz_zapadke(
        ekran, okno_z_powloka, _POL_SRODKI, ekran._model.rowCount, _srodki
    )


# --------------------------------------------------------------------
# Część D — kolejność slotów: ekran nie unieważnia własnego, świeżego
# zlecenia
# --------------------------------------------------------------------


def test_odswiezenie_zlecone_ze_slotu_okna_nie_uniewaznia_samo_siebie(
    qtbot, cfg, watek, okno_z_powloka
):
    """Pułapka kolejności, przez którą ekran mógłby wyczyścić się i już
    nigdy nie zapełnić.

    `OknoGlowne` podłącza się pod `podmiot_zmieniony` w swoim
    konstruktorze, czyli PRZED każdym ekranem, a Qt woła sloty w
    kolejności podłączania. Jego slot woła `ekran.odswiez`, więc ekran
    wysyła nowe zlecenie ZANIM dostanie własny sygnał o przełączeniu.
    Gdyby ekran podbijał rewizję dopiero z sygnału, to nowe zlecenie
    miałoby jeszcze starą rewizję i unieważniłoby SAMO SIEBIE — ekran
    czyściłby się przy każdym przełączeniu i zostawał pusty na zawsze.
    Stąd doganianie podmiotu w `wyslij` (`dialogi.PowlokaEkranu._dogon`),
    a nie z sygnału.

    Test odtwarza dokładnie tę kolejność podłączeń: slot udający
    `OknoGlowne._podmiot_zmieniony` podpina się PRZED pierwszym
    zleceniem ekranu, bo dopiero pierwsze zlecenie wiąże ekran z powłoką.

    Bez tego testu zapadka wyglądałaby na zdrową: pozostałe testy tego
    pliku przechodzą również z wyłączonym doganianiem, bo w nich ekran
    wiąże się z powłoką przed przełączeniem i wystarcza mu samo
    połączenie sygnałowe."""
    ekran = EkranSrodkiTrwale(cfg, watek, okno_z_powloka)
    powloka = okno_z_powloka.kontekst_powloki
    atrapa = _AtrapaZleceniodawcy()

    # Slot udający `OknoGlowne._podmiot_zmieniony` — PIERWSZY odbiorca
    # sygnału, tak jak w prawdziwym oknie.
    powloka.podmiot_zmieniony.connect(
        lambda _entity_id: ekran._kontekst.wyslij(atrapa, _POL_SRODKI, lambda: None)
    )

    # Zlecenie sprzed przełączenia. Wiąże ekran z powłoką, więc jego
    # własne połączenie sygnałowe powstaje PO slocie wyżej.
    ekran._kontekst.wyslij(atrapa, _POL_SRODKI, lambda: None)
    powloka.przelacz_podmiot(NIP_B)

    # Zaległa odpowiedź na pierwsze zlecenie — do odrzucenia.
    ekran._wynik_gotowy(_POL_SRODKI, _srodki(3))
    assert ekran._model.rowCount() == 0

    # Odpowiedź na zlecenie wysłane PRZEZ SLOT OKNA. Ta ma wejść — to
    # jest jedyne odświeżenie, jakie ekran po przełączeniu dostanie.
    ekran._wynik_gotowy(_POL_SRODKI, _srodki(2))
    assert ekran._model.rowCount() == 2, (
        "ekran odrzucił odpowiedź na odświeżenie zlecone przez okno przy "
        "przełączeniu podmiotu — unieważnił własne, świeże zlecenie i "
        "zostanie pusty do następnego kliknięcia użytkownika"
    )


# --------------------------------------------------------------------
# Część E — koperta stemplowana podmiotem z POWŁOKI, nie z pliku
# --------------------------------------------------------------------


def _polecenie_zbierajace(zebrane: list[str]):
    """Polecenie w kształcie, jakiego oczekuje `WatekBazy`: `cfg` i `conn`
    pozycyjnie, `kontekst` nazwanie. Nie dotyka bazy — interesuje nas
    wyłącznie, czym ostemplowano kopertę."""

    def polecenie(_cfg_, _conn, *, kontekst) -> None:
        zebrane.append(kontekst.entity_id)

    return polecenie


@pytest.fixture
def watek_uruchomiony(qtbot, cfg, tmp_path, pomost_zadan):
    watek = WatekBazy(cfg, tmp_path / "test.db")
    pomost_zadan.sledz(watek)
    try:
        # Gdy start nie zdąży w czasie, wyjątek idzie wyżej, a wątek musi i tak zginąć.
        with qtbot.waitSignal(watek.gotowy, timeout=5000):
            watek.start()
        yield watek
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_koperta_bierze_podmiot_z_powloki_i_nadaza_za_przelaczeniem(
    qtbot, watek_uruchomiony, pomost_zadan
):
    """Sedno zadania. `config.toml` zna wyłącznie podmiot, z którym
    program wystartował — gdyby koperta brała `entity_id` stamtąd,
    przełączenie podmiotu w nagłówku nie zmieniałoby tego, czyja księga
    jest stemplowana w dzienniku zdarzeń, i dziennik przypisywałby cudze
    operacje pierwszemu podmiotowi z pliku."""
    watek = watek_uruchomiony
    powloka = KontekstPowloki(NIP_A)
    watek.ustaw_powloke(powloka)

    zebrane: list[str] = []
    polecenie = _polecenie_zbierajace(zebrane)

    with pomost_zadan.czekaj_na(qtbot, "test_a", timeout=5000):
        watek.wykonaj("test_a", polecenie)
    assert zebrane == [NIP_A]

    powloka.przelacz_podmiot(NIP_B)

    with pomost_zadan.czekaj_na(qtbot, "test_b", timeout=5000):
        watek.wykonaj("test_b", polecenie)
    assert zebrane == [NIP_A, NIP_B], (
        "koperta drugiego zadania niesie podmiot sprzed przełączenia — "
        "wątek bazy bierze entity_id z config.toml zamiast z powłoki okna"
    )


def test_podmiot_z_chwili_ZLECENIA_a_nie_z_chwili_wykonania(
    qtbot, watek_uruchomiony, pomost_zadan
):
    """Zadanie MUTUJĄCE bazę (zaksięgowanie, wystawienie faktury) ma
    trafić do dziennika pod podmiotem, którego dotyczyło kliknięcie, a nie
    pod tym, który akurat jest na wierzchu, gdy kolejka do niego dojdzie.
    Stąd migawka `entity_id` w `wykonaj`, w wątku interfejsu, zamiast
    odczytu w `run`."""
    watek = watek_uruchomiony
    powloka = KontekstPowloki(NIP_A)
    watek.ustaw_powloke(powloka)

    zebrane: list[str] = []
    polecenie = _polecenie_zbierajace(zebrane)

    # Zlecenie i przełączenie w tym samym obrocie pętli zdarzeń: zadanie
    # leży już w kolejce, gdy podmiot się zmienia.
    watek.wykonaj("test", polecenie)
    powloka.przelacz_podmiot(NIP_B)

    qtbot.waitUntil(lambda: len(zebrane) == 1, timeout=5000)
    assert zebrane == [NIP_A], (
        "zadanie zlecone dla podmiotu A zostało ostemplowane podmiotem B — "
        "operacja zapisze się w dzienniku pod kimś, kto jej nie zlecił"
    )


def test_watek_bez_powloki_odmawia_zamiast_stemplowac_podmiotem_z_konfiguracji(
    qtbot, cfg, watek_uruchomiony, pomost_zadan
):
    """Ten test asertował wcześniej rzecz odwrotną: że wątek bez
    powłoki stempluje kopertę `cfg.firma_nip`. Przechodził — i był
    dowodem na WARTOŚĆ ZASTĘPCZĄ, czyli na to, czego zabrania
    zasada programu.

    Dopóki podmiot był jeden, ta wartość zastępcza była nieszkodliwa i
    NIEWIDOCZNA: `cfg.firma_nip` był tym samym NIP-em, który i tak
    wszedłby z powłoki. Maskowała za to błąd okablowania —
    `OknoGlowne.__init__` zlecał Pulpit i księgę, zanim jakikolwiek ekran
    zgłosił powłokę wątkowi. Po wprowadzeniu przełącznika podmiotu
    `self._cfg` opisuje firmę, na której okno WYSTARTOWAŁO, więc
    ta sama maska zaczęłaby stemplować dziennik zdarzeń firmą poprzednią.

    Odmowa idzie zwykłą drogą sygnału `blad`, nie wyjątkiem z wątku:
    właściciel ma zobaczyć komunikat tam, gdzie widzi każdy inny błąd
    zlecenia."""
    watek_uruchomiony.router_bledow.ustaw_domyslnego(lambda _id, _wyjatek: None)
    zebrane: list[str] = []

    with qtbot.waitSignal(pomost_zadan.blad, timeout=5000) as blok:
        watek_uruchomiony.wykonaj("test", _polecenie_zbierajace(zebrane))

    assert isinstance(blok.args[1], OknoError)
    assert zebrane == [], (
        "polecenie zostało WYKONANE mimo nieustalonego podmiotu — odmowa "
        "musi paść przed dotknięciem bazy, nie po"
    )
    assert cfg.firma_nip not in str(blok.args[1]), (
        "komunikat odmowy podaje NIP z config.toml, czyli podpowiada tę "
        "samą wartość zastępczą, którą właśnie usunięto"
    )


# --------------------------------------------------------------------
# Część E — odświeżona kopia z serwera czyści ekran z danymi z kopii
# --------------------------------------------------------------------


def test_odswiezona_kopia_nie_czysci_ekranu_tylko_czyta_od_nowa(
    qtbot, cfg, watek, okno_z_powloka, monkeypatch
):
    """Kopia z serwera tego samego podmiotu nie czyści ekranu: wybór, pola i operacja w toku zostają.
    Ekran podaje własne czytanie (`odswiez`), więc po `kopia_odswiezona` wysyła nowe zlecenie listy i
    nadal pokazuje dane, aż przyjdzie odpowiedź. Kontrola pozytywna: dwa wiersze z odpowiedzi bieżącej kopii."""
    ekran = EkranSrodkiTrwale(cfg, watek, okno_z_powloka)
    atrapa = _AtrapaZleceniodawcy()
    ekran._kontekst.wyslij(atrapa, _POL_SRODKI, lambda: None)
    ekran._wynik_gotowy(_POL_SRODKI, _srodki(2))
    assert ekran._model.rowCount() == 2, (
        "odpowiedź bieżącej kopii nie trafiła na ekran — kontrola pozytywna nie przechodzi"
    )
    zlecone: list[object] = []
    monkeypatch.setattr(
        watek, "wykonaj", lambda id_polecenia, *args, **kwargs: zlecone.append(id_polecenia)
    )

    okno_z_powloka.kontekst_powloki.kopia_odswiezona.emit()

    assert zlecone == [_POL_SRODKI], "po kopii ekran ma sam przeczytać listę, a nie wyczyścić się"
    assert ekran._model.rowCount() == 2, "kopia tego samego podmiotu nie może czyścić ekranu"


def test_ekran_zbudowany_bez_rodzica_wiaze_sie_przy_zleceniu_po_wpieciu_pod_okno(
    qtbot, cfg, watek, okno_z_powloka
):
    """B3: `OknoGlowne` buduje ekrany bez rodzica i wpina je pod okno dopiero potem. Wiązanie ma się
    ponawiać przy zleceniu, a nie zostać puste na zawsze. Przyłączenie podmiotu w oknie, które nastało przed
    pierwszym zleceniem, ma więc wyczyścić ekran przy pierwszym zleceniu, a kolejna zmiana podmiotu też."""
    ekran = EkranSrodkiTrwale(cfg, watek, None)
    atrapa = _AtrapaZleceniodawcy()
    ekran._kontekst.wyslij(atrapa, _POL_SRODKI, lambda: None)
    ekran._wynik_gotowy(_POL_SRODKI, _srodki(2))
    assert ekran._model.rowCount() == 2

    ekran.setParent(okno_z_powloka)
    okno_z_powloka.kontekst_powloki.przelacz_podmiot(NIP_B)
    assert ekran._model.rowCount() == 2, "przed pierwszym zleceniem ekran jeszcze nie wie o zmianie"

    ekran._kontekst.wyslij(atrapa, _POL_SRODKI, lambda: None)

    assert ekran._kontekst.entity_id == NIP_B
    assert ekran._model.rowCount() == 0, "zmiana podmiotu przed wiązaniem nie wyczyściła ekranu"

    ekran._wynik_gotowy(_POL_SRODKI, _srodki(1))
    assert ekran._model.rowCount() == 1, (
        "odpowiedź na zlecenie w nowym podmiocie nie trafiła na ekran — kontrola pozytywna nie przechodzi"
    )
    okno_z_powloka.kontekst_powloki.przelacz_podmiot(NIP_A)
    assert ekran._model.rowCount() == 0, "po związaniu zmiana podmiotu ma czyścić ekran jak dotąd"
    assert ekran._kontekst.entity_id == NIP_A
