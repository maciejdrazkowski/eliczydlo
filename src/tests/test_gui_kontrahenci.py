"""Ekran Kontrahenci.
`QT_QPA_PLATFORM=offscreen` ustawione domyślnie w `conftest.py`.

Sprawdzenie NIP w testach end-to-end idzie przez `httpx.MockTransport`
(ten sam wzorzec co `test_gui_faktury_sprzedaz.py` i
`test_uslugi_kontrahenci.py`) — bez mockowania kreator/ekran wołałby
`sprawdz_kontrahenta` -> `uslugi.kontrahenci.sprawdz_i_zapisz_cache`
domyślnie z `client=None`, czyli prawdziwą sieć."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date, timedelta

import httpx
import pytest
from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import QDialog, QMessageBox

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.model_kontrahenci import ModelKontrahenci
from eliczydlo.gui.screens import kontrahenci as ekran_modul
from eliczydlo.gui.screens.kontrahenci import EkranKontrahenci, _DodajKontrahentaDialog
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.kontrahenci import cache as kontrahenci_cache
from eliczydlo.kontrahenci.gus import WynikGus
from eliczydlo.uslugi import kontrahenci as uslugi_kontrahenci
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot
from tests.test_kontrahenci_gus import _SID_ATRAPA, _koperta, _mtom, _raport_podmiotu
from tests.test_kontrahenci_vies import _odpowiedz_wazna
from tests.test_uslugi_kontrahenci_koszt import _zasiej_wpis_kpir_zakupu


def _stan() -> StanAplikacji:
    return StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": "1122003017", "forma_prawna": "jdg"},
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
    # Bez zapisanego podmiotu warstwa usług odmawia każdej mutacji 
    # — a sprawdzenie rachunku jest mutacją, bo zapisuje dowód.
    oznacz_podmiot(conn_setup)
    conn_setup.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    yield cfg, watek
    watek.zatrzymaj()
    watek.wait()


def _z_dysku(sciezka_bazy, odczyt):
    """Czyta stan bazy ŚWIEŻYM, krótkotrwałym połączeniem — nigdy przez
    `watek.conn` w chwili, gdy wątek roboczy może mieć własne zlecenie w
    locie.

    `WatekBazy.conn` jest wyłączną własnością wątku roboczego, otwartą z
    `check_same_thread=False` — wyjątek dopuszczający JEDEN dodatkowy
    wątek, nie dwa naraz. `EkranKontrahenci.odswiez` zleca CZTERY
    niezależne zadania naraz (`kontrahenci_lista`, `_do_zaplaty`,
    `_wiersze`, `_liczniki_bialej_listy` — patrz docstring
    `_odswiez_wiersze_i_poczekaj` niżej), a `_POL_SPRAWDZ`/
    `_POL_SPRAWDZ_RACHUNEK` wołają je z handlera PO WŁASNYM wyniku.
    Czekanie na sygnał JEDNEGO z tych zadań (albo na sam trigger, przed
    kaskadą) nie dowodzi, że pozostałe już się skończyły — dokładnie ten
    kształt wyścigu dawał w `test_gui_zamkniecia.py` ~29 tys. `sqlite3.
    InterfaceError: bad parameter or other API misuse` w 3 sekundy przy
    dwóch wątkach na jednym połączeniu (pomiar osobny, poza projektem).
    Osobne połączenie do tego samego pliku jest bezpieczne — baza chodzi
    w WAL z `busy_timeout` (`core.db.polacz`), a wyłączone niejawne
    transakcje (`isolation_level=None`) sprawiają, że każdy odczyt widzi
    ostatni commit wątku roboczego."""
    conn = db.polacz(sciezka_bazy)
    try:
        return odczyt(conn)
    finally:
        conn.close()


def test_lista_pusta_na_starcie(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek = watek_gotowy
    ekran = EkranKontrahenci(cfg, watek, _stan())
    qtbot.addWidget(ekran)

    with pomost_zadan.czekaj_na(
        qtbot,
        ekran_modul._POL_LISTA,
        ekran_modul._POL_DO_ZAPLATY,
        ekran_modul._POL_WIERSZE_KONTRAHENTOW,
        ekran_modul._POL_LICZNIKI,
        timeout=5000,
    ):
        ekran.odswiez()

    assert ekran._model.rowCount() == 0


def test_lista_pusta_pokazuje_zdanie_nie_nic(qtbot, watek_gotowy, pomost_zadan):
    """Stan 3: pusta
    tabela kontrahentów sama w sobie nie mówi nic — wyglądałaby
    identycznie, gdyby coś nie zadziałało. `TOKENS.json`
    (`empty_table_replaced_by_guidance`): stan pusty pokazuje `PustyStan`
    (`_pusty_stan`) zamiast pustej tabeli — dowód czyta ZDANIE widoczne w
    `_stos_lista`, nie liczbę wierszy."""
    cfg, watek = watek_gotowy
    ekran = EkranKontrahenci(cfg, watek, _stan())
    qtbot.addWidget(ekran)

    with pomost_zadan.czekaj_na(
        qtbot,
        ekran_modul._POL_LISTA,
        ekran_modul._POL_DO_ZAPLATY,
        ekran_modul._POL_WIERSZE_KONTRAHENTOW,
        ekran_modul._POL_LICZNIKI,
        timeout=5000,
    ):
        ekran.odswiez()

    assert ekran._model.rowCount() == 0
    assert ekran._stos_lista.currentWidget() is ekran._pusty_stan
    tekst = ekran._pusty_stan.naglowek()
    assert tekst != ""
    assert "brak" in tekst.lower()


def test_lista_pokazuje_zapisanych_kontrahentow(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek = watek_gotowy
    kontrahenci_cache.zapisz(
        watek.conn,
        nip="1112223344",
        nazwa="Dostawca Sp. z o.o.",
        adres="ul. Przemysłowa 14, 05-500 Piaseczno",
        status_vat="Czynny",
    )

    ekran = EkranKontrahenci(cfg, watek, _stan())
    qtbot.addWidget(ekran)

    with pomost_zadan.czekaj_na(
        qtbot,
        ekran_modul._POL_LISTA,
        ekran_modul._POL_DO_ZAPLATY,
        ekran_modul._POL_WIERSZE_KONTRAHENTOW,
        ekran_modul._POL_LICZNIKI,
        timeout=5000,
    ):
        ekran.odswiez()

    assert ekran._model.rowCount() == 1
    wiersz = ekran._model.wiersz(0)
    assert wiersz.nip == "1112223344"
    assert wiersz.status_vat == "Czynny"
    # Niepusty stan pokazuje TABELĘ, nie `_pusty_stan` — inaczej „Brak…”
    # wisiałoby nad tabelą, która akurat pokazuje wiersz.
    assert ekran._stos_lista.currentWidget() is ekran._tabela


def test_sprawdz_nip_bez_pola_pokazuje_ostrzezenie(qtbot, watek_gotowy, monkeypatch):
    """Połowa pierwsza (rozdzielone z dawnego
    `..._pokazuje_ostrzezenie_i_nie_woła_watku"): DOWÓD OSTRZEŻENIA.
    Dowód „nie woła wątku" jest w
    `test_sprawdz_nip_bez_pola_nie_wola_watku` niżej."""
    cfg, watek = watek_gotowy
    ekran = EkranKontrahenci(cfg, watek, _stan())
    qtbot.addWidget(ekran)

    wywolania = []
    monkeypatch.setattr(
        "eliczydlo.gui.screens.kontrahenci.QMessageBox.warning",
        lambda *a, **k: wywolania.append(a),
    )
    ekran._pole_nip.setText("")
    ekran._przycisk_sprawdz.click()

    assert len(wywolania) == 1


def test_sprawdz_nip_bez_pola_nie_wola_watku(qtbot, watek_gotowy, monkeypatch):
    """Połowa druga:
    DOWÓD „NIE WOŁA WĄTKU". Dawny test kończył się na ostrzeżeniu
    — „nie woła wątku" nie miało ŻADNEJ asercji za sobą: żadnego
    licznika na `self._kontekst.wyslij`, żadnego sprawdzenia `_ustaw_
    zajety`. Regresja, która pokazałaby ostrzeżenie I ZLECIŁA zadanie
    mimo pustego pola, przeszłaby dawny test bez czerwieni. Produkcyjny
    kod (`gui/screens/kontrahenci.py:325`, `_sprawdz_nip`) dziś wraca
    PRZED zleceniem — to nie żywy błąd, to dowód bez mechanizmu za nim."""
    cfg, watek = watek_gotowy
    ekran = EkranKontrahenci(cfg, watek, _stan())
    qtbot.addWidget(ekran)

    monkeypatch.setattr(
        "eliczydlo.gui.screens.kontrahenci.QMessageBox.warning",
        lambda *a, **k: None,
    )
    zlecenia = []
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *a, **k: zlecenia.append((a, k)))

    ekran._pole_nip.setText("")
    ekran._przycisk_sprawdz.click()

    assert zlecenia == []
    assert ekran._przycisk_sprawdz.isEnabled()


def _mock_handler_znaleziony(request: httpx.Request) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "result": {
                "subject": {
                    "name": "Gmina Testowa",
                    "statusVat": "Czynny",
                    "workingAddress": "ul. Urzędowa 5, 00-002 Testowo",
                    "accountNumbers": [],
                }
            }
        },
    )


def _mock_handler_blad_sieci(request: httpx.Request) -> httpx.Response:
    """Symuluje stan 6 (usługa zewnętrzna niedostępna): `httpx.Client`
    łapie `ConnectError` w `bialalista.sprawdz`/`sprawdz_rachunek`
    dokładnie tak samo jak prawdziwy błąd sieci — MockTransport, który
    RZUCA zamiast zwracać `httpx.Response`, jest jedynym sposobem
    wywołania tej gałęzi bez prawdziwej sieci."""
    raise httpx.ConnectError("Connection refused", request=request)


def _sprawdz_nip_z_mockiem(
    qtbot, pomost_zadan, monkeypatch, ekran, nip="1111111111", czekaj_na="kontrahenci_lista"
) -> None:
    """Rdzeń współdzielony przez dwa testy niżej — rozdzielone z dawnego
    `test_sprawdz_nip_zapisuje_do_cache_i_odswieza_liste`:
    koniunkcja w nazwie maskowała, że połowę
    „odświeża listę" dowodził wyłącznie fakt NADEJŚCIA sygnału
    `kontrahenci_lista`, nigdy treść `ekran._model` po nim — dokładnie
    ten sam kształt defektu co (zapis do bazy poprawny, widok pokazuje
    stan sprzed zapisu, a test tego nie odróżnia).

    `czekaj_na` decyduje, na który z DWÓCH zleconych zadań test czeka:
    `kontrahenci_sprawdz` (zapis już zaszedł, wątek roboczy commituje
    PRZED emisją wyniku — dalszy ciąg łańcucha go nie dotyczy) dla testu
    zapisu, `kontrahenci_lista` (chained refresh) dla testu odświeżenia —
    inaczej test zapisu zależałby od mechanizmu odświeżenia, którego
    wprost NIE bada, i mutacja w `self.odswiez` fałszywie czerwieniłaby
    OBA testy zamiast tylko tego, który to sprawdza."""
    with httpx.Client(transport=httpx.MockTransport(_mock_handler_znaleziony)) as mock_client:

        # Sygnatura co do znaku jak w `polecenia.sprawdz_kontrahenta` —
        # ekran przekazuje kopertę kontekstu, więc podmieniona funkcja
        # musi ją przyjąć i podać dalej, inaczej zadanie wątku pada na
        # `TypeError` zamiast sprawdzić to, o co w teście chodzi.
        def _sprawdz_z_mockiem(cfg, conn, nip, na_dzien, *, kontekst, client=None):
            return polecenia.uslugi_kontrahenci.sprawdz_i_zapisz_cache(
                cfg, conn, nip, na_dzien, kontekst=kontekst, client=mock_client
            )

        # Podmiana `polecenia.sprawdz_kontrahenta` na wersję z wstrzykniętym
        # mockiem HTTP — ekran nie ma własnego punktu wstrzyknięcia klienta
        # (w przeciwieństwie do kreatora faktur), więc test podmienia samo
        # polecenie, tak jak `test_gui_faktury_zakup.py` robi to dla pull-a.
        monkeypatch.setattr(polecenia, "sprawdz_kontrahenta", _sprawdz_z_mockiem)
        monkeypatch.setattr(
            "eliczydlo.gui.screens.kontrahenci.QMessageBox.information", lambda *a, **k: None
        )

        ekran._pole_nip.setText(nip)
        # Kliknięcie zleca DWA zadania: `kontrahenci_sprawdz`, a po jego
        # wyniku ekran sam odświeża listę (`kontrahenci_lista`). Dawne
        # `qtbot.wait(200)` zgadywało czas; `czekaj_na` wybiera, na które
        # z dwóch naprawdę czekamy (patrz docstring wyżej).
        with qtbot.waitSignal(
            pomost_zadan.wynik_gotowy,
            timeout=5000,
            check_params_cb=lambda id_p, _w: id_p == czekaj_na,
        ):
            ekran._przycisk_sprawdz.click()


def test_sprawdz_nip_zapisuje_do_cache(qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch):
    """Połowa pierwsza (rozdzielone z
    `..._i_odswieza_liste"): DOWÓD ZAPISU. Widoku ekranu ten test celowo
    NIE dotyka — patrz `test_sprawdz_nip_odswieza_liste` niżej."""
    # `tmp_path` jest tym samym obiektem, którego `watek_gotowy` użył do
    # zbudowania `sciezka_bazy` (fixture funkcyjny — jeden `tmp_path` na
    # test) — odtworzone tu wyłącznie do odczytu przez `_z_dysku`.
    sciezka_bazy = tmp_path / "test.db"
    cfg, watek = watek_gotowy
    ekran = EkranKontrahenci(cfg, watek, _stan())
    qtbot.addWidget(ekran)

    # `czekaj_na="kontrahenci_sprawdz"` czeka wyłącznie na TRIGGER —
    # `_POL_SPRAWDZ`, którego handler dopiero POTEM woła `self.odswiez`
    # (cztery kolejne zadania). `watek.conn` czytany zaraz po tym
    # sygnale trafiałby więc w wątek roboczy w trakcie tamtej kaskady —
    # `_z_dysku` niżej czyta świeżym połączeniem, patrz jego docstring.
    _sprawdz_nip_z_mockiem(
        qtbot, pomost_zadan, monkeypatch, ekran, czekaj_na="kontrahenci_sprawdz"
    )

    rekord = _z_dysku(sciezka_bazy, lambda c: kontrahenci_cache.pobierz(c, "1111111111"))
    assert rekord is not None
    assert rekord.status_vat == "Czynny"


def test_sprawdz_nip_odswieza_liste(qtbot, watek_gotowy, pomost_zadan, monkeypatch):
    """Połowa druga: DOWÓD ODŚWIEŻENIA
    WIDOKU. Lista startuje NIEPUSTA (jeden wcześniej zapisany kontrahent)
    — gdyby startowała pusta, przejście 0 -> 1 wiersz nie odróżniałoby
    „ekran naprawdę doszedł do drugiego pobrania" od „to było jego
    PIERWSZE pobranie w ogóle, przypadkiem z jednym wierszem" (ten sam
    powód, dla którego /`gui/README.md` żąda dowodu od strony
    WIDGETU, nie sygnału: sam fakt nadejścia `kontrahenci_lista` nie mówi
    nic o tym, co ekran w odpowiedzi na niego POKAZAŁ)."""
    cfg, watek = watek_gotowy
    kontrahenci_cache.zapisz(
        watek.conn,
        nip="9999999999",
        nazwa="Kontrahent wcześniejszy",
        adres="ul. Zastana 1",
        status_vat="Czynny",
    )
    ekran = EkranKontrahenci(cfg, watek, _stan())
    qtbot.addWidget(ekran)
    with pomost_zadan.czekaj_na(
        qtbot,
        ekran_modul._POL_LISTA,
        ekran_modul._POL_DO_ZAPLATY,
        ekran_modul._POL_WIERSZE_KONTRAHENTOW,
        ekran_modul._POL_LICZNIKI,
        timeout=5000,
    ):
        ekran.odswiez()
    assert ekran._model.rowCount() == 1

    _sprawdz_nip_z_mockiem(qtbot, pomost_zadan, monkeypatch, ekran)

    assert ekran._model.rowCount() == 2
    nipy = {ekran._model.wiersz(i).nip for i in range(ekran._model.rowCount())}
    assert "1111111111" in nipy


def test_sprawdz_nip_usluga_niedostepna_pokazuje_stan_6_nie_nieznaleziony(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Stan 6:
    zanim ten test istniał, awaria sieci pokazywała TĘ SAMĄ treść co
    naprawdę „NIEZNALEZIONY na białej liście" — twierdzenie, na które
    zapytanie w ogóle nie odpowiedziało (`WynikWeryfikacji.blad` był
    ustawiony, ale `_pokaz_wynik_sprawdzenia` czytał tylko `znaleziony`).
    Dowód po stronie właściciela: (1) treść okna NIE mówi „NIEZNALEZIONY”,
    (2) na ekranie zostaje TRWAŁY ślad awarii (`_status_bialej_listy`),
    (3) kontrahent zapisany wcześniej w cache NIE znika z tabeli — dane
    lokalne mają zostać widoczne niezależnie od tego, czy MF odpowiada."""
    cfg, watek = watek_gotowy
    kontrahenci_cache.zapisz(
        watek.conn,
        nip="9999999999",
        nazwa="Kontrahent już w cache",
        adres="ul. Zastana 1",
        status_vat="Czynny",
    )
    ekran = EkranKontrahenci(cfg, watek, _stan())
    qtbot.addWidget(ekran)
    with pomost_zadan.czekaj_na(
        qtbot,
        ekran_modul._POL_LISTA,
        ekran_modul._POL_DO_ZAPLATY,
        ekran_modul._POL_WIERSZE_KONTRAHENTOW,
        ekran_modul._POL_LICZNIKI,
        timeout=5000,
    ):
        ekran.odswiez()
    assert ekran._model.rowCount() == 1
    assert ekran._status_bialej_listy.text() == ""

    komunikaty: list[str] = []
    monkeypatch.setattr(
        "eliczydlo.gui.screens.kontrahenci.QMessageBox.information",
        lambda parent, tytul, tresc, *a, **k: komunikaty.append(tresc),
    )

    with httpx.Client(transport=httpx.MockTransport(_mock_handler_blad_sieci)) as mock_client:

        def _sprawdz_z_mockiem(cfg, conn, nip, na_dzien, *, kontekst, client=None):
            return polecenia.uslugi_kontrahenci.sprawdz_i_zapisz_cache(
                cfg, conn, nip, na_dzien, kontekst=kontekst, client=mock_client
            )

        monkeypatch.setattr(polecenia, "sprawdz_kontrahenta", _sprawdz_z_mockiem)

        ekran._pole_nip.setText("1111111111")
        with qtbot.waitSignal(
            pomost_zadan.wynik_gotowy,
            timeout=5000,
            check_params_cb=lambda id_p, _w: id_p == "kontrahenci_lista",
        ):
            ekran._przycisk_sprawdz.click()

    assert len(komunikaty) == 1
    tresc = komunikaty[0]
    assert "NIEZNALEZIONY" not in tresc
    assert "NIE SPRAWDZONO" in tresc

    status = ekran._status_bialej_listy.text()
    assert status != ""
    assert "niedostępna" in status.lower()

    # Dane lokalne (kontrahent zapisany PRZED awarią) pozostają widoczne —
    # `_POL_LISTA` jest czystym odczytem z cache, nigdy nie idzie przez
    # sieć, więc awaria MF go nie dotyka.
    assert ekran._model.rowCount() == 1

    # Przycisk sprawdzania NIE jest trwale zablokowany — `kontrahenci.
    # bialalista` (docstring modułu) ma zasadę „ostrzegać, nie blokować";
    # patrz `_ustaw_status_bialej_listy`.
    assert ekran._przycisk_sprawdz.isEnabled()


def test_sprawdz_nip_status_bialej_listy_czysci_sie_po_udanym_sprawdzeniu(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Odwrotność testu wyżej: gdy MF znów odpowiada, TRWAŁY ślad awarii
    (`_status_bialej_listy`) ma zniknąć — inaczej właściciel widziałby
    stary komunikat „niedostępna” już po powrocie usługi."""
    cfg, watek = watek_gotowy
    ekran = EkranKontrahenci(cfg, watek, _stan())
    qtbot.addWidget(ekran)
    monkeypatch.setattr(
        "eliczydlo.gui.screens.kontrahenci.QMessageBox.information", lambda *a, **k: None
    )
    ekran._ustaw_status_bialej_listy("stary błąd sprzed chwili")
    assert ekran._status_bialej_listy.text() != ""

    _sprawdz_nip_z_mockiem(qtbot, pomost_zadan, monkeypatch, ekran)

    assert ekran._status_bialej_listy.text() == ""


def test_model_oznacza_wpis_zweryfikowany_dawno(qtbot):
    from eliczydlo.kontrahenci.cache import KontrahentLista

    dawno = (date.today() - timedelta(days=60)).isoformat()
    wiersz = KontrahentLista(
        nip="1112223344", nazwa="Stary Kontrahent", adres="ul. Stara 1",
        data_zapisu=dawno, status_vat="Czynny", data_statusu=dawno,
    )
    model = ModelKontrahenci((wiersz,))
    tlo = model.data(model.index(0, 4), Qt.ItemDataRole.BackgroundRole)
    assert tlo is not None
    tekst = model.data(model.index(0, 4), Qt.ItemDataRole.DisplayRole)
    assert "dni temu" in tekst


_NIP_DOSTAWCY = "1111111111"
_RACHUNEK = "61 1090 1014 0000 0712 1981 2874"
_REQUEST_ID = "MF-GUI-0001"


def _zasiej_fakture_zakupu(conn, brutto: str = "18450.00", numer: str = "FZ/1", nip: str = _NIP_DOSTAWCY) -> int:
    # Faktura datowana na DZIŚ, nie na zaszyty dzień sierpnia 2026.
    # `liczniki_bialej_listy` liczy WYŁĄCZNIE faktury z bieżącego
    # miesiąca (ekran wysyła `date.today` jako okres), więc stała data
    # psuła test samym upływem czasu — wynik zależałby od dnia
    # uruchomienia.
    data = date.today().isoformat()
    kursor = conn.execute(
        """
        INSERT INTO faktura_zakupu
            (nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa,
             nabywca_nip, data_wystawienia, data_przyjecia_ksef,
             data_nadania_numeru, data_trwalego_zapisu, waluta,
             netto, vat, brutto,
             sciezka_xml, hash_sha256_ksef, status_walidacji_xsd)
        VALUES (?, ?, ?, 'Dostawca sp. z o.o.', ?, ?,
                ?, ?,
                ?, 'PLN', ?, '0.00', ?,
                'x.xml', 'hash', 'ok')
        """,
        (
            f"KSEF-{numer}",
            numer,
            nip,
            NIP_TESTOWY,
            data,
            f"{data}T10:00:00Z",
            f"{data}T10:00:00Z",
            f"{data}T10:00:00Z",
            brutto,
            brutto,
        ),
    )
    conn.commit()
    return int(kursor.lastrowid)


def _transport_mf(odpowiedz: str) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "result": {
                    "accountAssigned": odpowiedz,
                    "requestId": _REQUEST_ID,
                    "requestDateTime": "27-08-2026 09:15:00",
                }
            },
        )

    return httpx.MockTransport(handler)


def _odswiez_i_poczekaj(qtbot, pomost_zadan, ekran) -> None:
    """`EkranKontrahenci.odswiez` zleca CZTERY niezależne zadania
    (`kontrahenci_lista`, `kontrahenci_do_zaplaty`, `kontrahenci_wiersze`,
    `kontrahenci_liczniki_bialej_listy` — patrz docstring `_z_dysku`
    wyżej). `check_params_cb` filtrujący WYŁĄCZNIE `kontrahenci_do_
    zaplaty` łapał pierwsze nadejście TEGO jednego identyfikatora i
    wracał do testu, choć pozostałe trzy zadania mogły być jeszcze w
    kolejce wątku bazy — bezpośrednio nie szkodzi to samej asercji o
    `_tabela_do_zaplaty` (za nią odpowiada właśnie `_POL_DO_ZAPLATY`),
    ale te same cztery identyfikatory wraca RAZ JESZCZE `_POL_SPRAWDZ_
    RACHUNEK`, gdy jego handler sam woła `self.odswiez` — niedoczekane
    zadania z PIERWSZEGO wywołania zostają wtedy w TEJ SAMEJ kolejce FIFO
    przed nowymi, więc `check_params_cb` kolejnego `waitSignal` z tym samym
    filtrem (`test_potwierdzenie_zdejmuje_fakture_z_listy_do_zaplaty`)
    może złapać nie tę generację, na którą liczy test — złapane stress-
    runem w pomiarze (`assert ekran._tabela_do_zaplaty.rowCount
    == 0` padło 1/20). Ten sam kształt wyścigu i ta sama naprawa co
    `_odswiez_wiersze_i_poczekaj` niżej: czekamy na WSZYSTKIE cztery
    identyfikatory zbiorem, niezależnie od kolejności ich nadejścia —
    dzięki temu kolejka jest ZAWSZE pusta, zanim `_odswiez_i_poczekaj`
    odda sterowanie testowi."""
    widziane: set[str] = set()
    oczekiwane = {
        "kontrahenci_lista",
        "kontrahenci_do_zaplaty",
        "kontrahenci_wiersze",
        "kontrahenci_liczniki_bialej_listy",
        "kontrahenci_zaplaty_do_cofniecia",
    }

    def _wszystkie_dotarly(id_polecenia: str, _wynik: object) -> bool:
        if id_polecenia in oczekiwane:
            widziane.add(id_polecenia)
        return widziane == oczekiwane

    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy, timeout=5000, check_params_cb=_wszystkie_dotarly
    ):
        ekran.odswiez()


def test_sekcja_do_zaplaty_pokazuje_wszystkie_faktury_zakupu(qtbot, watek_gotowy, pomost_zadan):
    """Lista „Do zapłaty” ma każdą fakturę zakupu, także poniżej progu: art. 108g nie ma progu, a próg 15 000 zł
    tylko oznacza, kiedy sprawdzenie rachunku jest obowiązkowe. Faktura 9 000 zł nie jest pominięta, ma zdanie
    „nieobowiązkowe”."""
    cfg, watek = watek_gotowy
    _zasiej_fakture_zakupu(watek.conn)
    _zasiej_fakture_zakupu(watek.conn, brutto="9000.00", numer="FZ/2")

    ekran = EkranKontrahenci(cfg, watek, _stan())
    qtbot.addWidget(ekran)
    _odswiez_i_poczekaj(qtbot, pomost_zadan, ekran)

    assert ekran._tabela_do_zaplaty.rowCount() == 2
    assert ekran._tabela_do_zaplaty.item(0, 0).text() == "FZ/1"
    assert ekran._tabela_do_zaplaty.item(0, 2).text() == _NIP_DOSTAWCY
    assert ekran._tabela_do_zaplaty.item(0, 3).text() == "18450,00 zł"
    assert ekran._tabela_do_zaplaty.item(1, 0).text() == "FZ/2"
    assert "sprawdzenie rachunku nieobowiązkowe" in ekran._tabela_do_zaplaty.item(1, 7).text()
    # niepusty stan ma PUSTE zdanie — inaczej „Żadna faktura…"
    # wisiałoby nad tabelą, która akurat pokazuje fakturę.
    assert ekran._werdykt_do_zaplaty.text() == ""


def test_sekcja_do_zaplaty_pusta_pokazuje_zdanie(qtbot, watek_gotowy, pomost_zadan):
    """Pusta
    tabela wygląda tak samo w „nic do zrobienia" i „coś nie działa" —
    dowód od strony właściciela czyta ZDANIE widoczne w widoku, nie
    liczbę wierszy (wzorzec `test_gui_dokumenty.py::test_panele_lezace_
    i_duplikaty_puste_pokazuja_zdanie_nie_pusta_tabele`)."""
    cfg, watek = watek_gotowy
    ekran = EkranKontrahenci(cfg, watek, _stan())
    qtbot.addWidget(ekran)
    _odswiez_i_poczekaj(qtbot, pomost_zadan, ekran)

    assert ekran._tabela_do_zaplaty.rowCount() == 0
    assert "żadna faktura" in ekran._werdykt_do_zaplaty.text().lower()


def test_sprawdzenie_bez_zaznaczonej_faktury_ostrzega(qtbot, watek_gotowy, monkeypatch):
    cfg, watek = watek_gotowy
    ekran = EkranKontrahenci(cfg, watek, _stan())
    qtbot.addWidget(ekran)

    ostrzezenia = []
    monkeypatch.setattr(
        "eliczydlo.gui.screens.kontrahenci.QMessageBox.warning",
        lambda *a, **k: ostrzezenia.append(a),
    )
    ekran._pole_rachunek.setText(_RACHUNEK)
    ekran._przycisk_sprawdz_rachunek.click()

    assert len(ostrzezenia) == 1


def _sprawdzenie_z_mockiem(monkeypatch, mock_client):
    def _adapter(
        cfg, conn, nip, rachunek, *, kontekst, na_dzien=None,
        faktura_zakupu_id=None, kwota=None, client=None,
    ):
        return polecenia.uslugi_kontrahenci.sprawdz_rachunek_i_zapisz(
            cfg, conn, nip, rachunek, kontekst=kontekst, na_dzien=na_dzien,
            faktura_zakupu_id=faktura_zakupu_id, kwota=kwota, client=mock_client,
        )

    monkeypatch.setattr(polecenia, "sprawdz_rachunek_dostawcy", _adapter)


def test_odmowa_pokazuje_caly_komunikat_i_nie_zdejmuje_faktury(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Okno ma pokazać komunikat W CAŁOŚCI: instrukcja ZAW-NR i
    identyfikator zapytania są jedynym, co zostaje właścicielowi po
    zamknięciu programu."""
    cfg, watek = watek_gotowy
    _zasiej_fakture_zakupu(watek.conn)
    ekran = EkranKontrahenci(cfg, watek, _stan())
    qtbot.addWidget(ekran)
    _odswiez_i_poczekaj(qtbot, pomost_zadan, ekran)

    komunikaty: list[str] = []
    monkeypatch.setattr(
        "eliczydlo.gui.screens.kontrahenci.QMessageBox.information",
        lambda parent, tytul, tresc, *a, **k: komunikaty.append(tresc),
    )

    with httpx.Client(transport=_transport_mf("NIE")) as mock_client:
        _sprawdzenie_z_mockiem(monkeypatch, mock_client)
        ekran._tabela_do_zaplaty.selectRow(0)
        ekran._pole_rachunek.setText(_RACHUNEK)
        with qtbot.waitSignal(
            pomost_zadan.wynik_gotowy,
            timeout=5000,
            check_params_cb=lambda id_p, _w: id_p == "kontrahenci_do_zaplaty",
        ):
            ekran._przycisk_sprawdz_rachunek.click()

    assert len(komunikaty) == 1
    tresc = komunikaty[0]
    assert "ZAW-NR" in tresc
    assert "7 dni" in tresc
    assert _REQUEST_ID in tresc
    assert ekran._tabela_do_zaplaty.rowCount() == 1, (
        "odmowa jest powodem, żeby o fakturze pamiętać, a nie żeby ją odhaczyć"
    )


def test_dowod_rachunku_trafia_do_zaznaczonej_faktury_a_nie_do_pierwszej(
    qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch
):
    """Dwie faktury od progu: FZ/1 za 18 450,00 zł od 1111111111 (pierwszy wiersz) i FZ/2 za 21 000,00 zł od
    2222222222 (drugi wiersz). Zaznaczona jest FZ/2, więc dowód ma nieść jej id i kwotę 21000.00, a obie faktury zostają na liście."""
    sciezka_bazy = tmp_path / "test.db"
    cfg, watek = watek_gotowy
    _zasiej_fakture_zakupu(watek.conn, brutto="18450.00", numer="FZ/1")
    id_drugiej = _zasiej_fakture_zakupu(watek.conn, brutto="21000.00", numer="FZ/2", nip="2222222222")
    ekran = EkranKontrahenci(cfg, watek, _stan())
    qtbot.addWidget(ekran)
    _odswiez_i_poczekaj(qtbot, pomost_zadan, ekran)

    numery = [ekran._tabela_do_zaplaty.item(i, 0).text() for i in range(ekran._tabela_do_zaplaty.rowCount())]
    # Warunek wstępny testu: zaznaczona faktura nie jest pierwszym wierszem, inaczej wybór „pierwszego” przechodzi.
    assert numery == ["FZ/1", "FZ/2"]
    monkeypatch.setattr("eliczydlo.gui.screens.kontrahenci.QMessageBox.information", lambda *a, **k: None)
    ekran._tabela_do_zaplaty.selectRow(numery.index("FZ/2"))
    with httpx.Client(transport=_transport_mf("TAK")) as mock_client:
        _sprawdzenie_z_mockiem(monkeypatch, mock_client)
        ekran._pole_rachunek.setText(_RACHUNEK)
        with qtbot.waitSignal(
            pomost_zadan.wynik_gotowy,
            timeout=5000,
            check_params_cb=lambda id_p, _w: id_p == "kontrahenci_do_zaplaty",
        ):
            ekran._przycisk_sprawdz_rachunek.click()

    def _odczyt(c):
        c.row_factory = None
        return c.execute(
            "SELECT faktura_zakupu_id, kwota_transakcji, request_id FROM weryfikacja_rachunku"
        ).fetchone()

    assert _z_dysku(sciezka_bazy, _odczyt) == (id_drugiej, "21000.00", _REQUEST_ID)
    # Sprawdzenie nie zdejmuje faktury z listy: obie zostają, a FZ/2 niesie dzień ostatniego sprawdzenia.
    assert ekran._tabela_do_zaplaty.rowCount() == 2
    assert ekran._tabela_do_zaplaty.item(0, 0).text() == "FZ/1"
    assert ekran._tabela_do_zaplaty.item(1, 0).text() == "FZ/2"
    assert "ostatnie pozytywne sprawdzenie rachunku" in ekran._tabela_do_zaplaty.item(1, 7).text()


def test_potwierdzenie_zostawia_fakture_na_liscie_z_dniem_sprawdzenia(
    qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch
):
    # `tmp_path` jest tym samym obiektem, którego `watek_gotowy` użył do
    # zbudowania `sciezka_bazy` (fixture funkcyjny — jeden `tmp_path` na
    # test) — odtworzone tu wyłącznie do odczytu przez `_z_dysku`.
    sciezka_bazy = tmp_path / "test.db"
    cfg, watek = watek_gotowy
    id_faktury = _zasiej_fakture_zakupu(watek.conn)
    ekran = EkranKontrahenci(cfg, watek, _stan())
    qtbot.addWidget(ekran)
    _odswiez_i_poczekaj(qtbot, pomost_zadan, ekran)

    monkeypatch.setattr(
        "eliczydlo.gui.screens.kontrahenci.QMessageBox.information",
        lambda *a, **k: None,
    )
    with httpx.Client(transport=_transport_mf("TAK")) as mock_client:
        _sprawdzenie_z_mockiem(monkeypatch, mock_client)
        ekran._tabela_do_zaplaty.selectRow(0)
        ekran._pole_rachunek.setText(_RACHUNEK)
        with qtbot.waitSignal(
            pomost_zadan.wynik_gotowy,
            timeout=5000,
            check_params_cb=lambda id_p, _w: id_p == "kontrahenci_do_zaplaty",
        ):
            ekran._przycisk_sprawdz_rachunek.click()

    # Pozytywne sprawdzenie nie zdejmuje faktury: wiersz zostaje z dniem ostatniego sprawdzenia.
    assert ekran._tabela_do_zaplaty.rowCount() == 1
    assert "ostatnie pozytywne sprawdzenie rachunku" in ekran._tabela_do_zaplaty.item(0, 7).text()

    # `_z_dysku`, NIE `watek.conn`: `check_params_cb` wyżej czeka na
    # `kontrahenci_do_zaplaty`, DRUGIE z czterech zadań, które
    # `_POL_SPRAWDZ_RACHUNEK` zleca przez `self.odswiez` — pozostałe
    # dwa (`kontrahenci_wiersze`, `_liczniki_bialej_listy`) mogą być
    # jeszcze w locie (patrz docstring `_z_dysku`).
    def _odczyt(c):
        c.row_factory = None
        return c.execute(
            "SELECT faktura_zakupu_id, kwota_transakcji, request_id "
            "FROM weryfikacja_rachunku"
        ).fetchone()

    wiersz = _z_dysku(sciezka_bazy, _odczyt)
    assert wiersz == (id_faktury, "18450.00", _REQUEST_ID), (
        "ekran ma zapisać dowód razem z fakturą i kwotą, a nie samo „sprawdzone”"
    )


def test_sprawdzenie_rachunku_usluga_niedostepna_ustawia_status_bialej_listy(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Stan 6 po DRUGIEJ ścieżce sieciowej tego ekranu — sprawdzenie
    rachunku (`bialalista.sprawdz_rachunek`, inny adres tego samego
    `wykazpodatnikowvat.mf.gov.pl`). `WynikRachunku.komunikat` już rozróżnia awarię
    słowem („NIE UDAŁO SIĘ sprawdzić...") — to jest stan 6 zaadresowany
    PRZEZ WARSTWĘ DOMENY (patrz `_pokaz_wynik_rachunku`); ten test dowodzi
    dodatkowo TRWAŁEGO śladu na ekranie, którego domena sama nie daje."""
    cfg, watek = watek_gotowy
    _zasiej_fakture_zakupu(watek.conn)
    ekran = EkranKontrahenci(cfg, watek, _stan())
    qtbot.addWidget(ekran)
    _odswiez_i_poczekaj(qtbot, pomost_zadan, ekran)

    komunikaty: list[str] = []
    monkeypatch.setattr(
        "eliczydlo.gui.screens.kontrahenci.QMessageBox.information",
        lambda parent, tytul, tresc, *a, **k: komunikaty.append(tresc),
    )

    with httpx.Client(transport=httpx.MockTransport(_mock_handler_blad_sieci)) as mock_client:
        _sprawdzenie_z_mockiem(monkeypatch, mock_client)
        ekran._tabela_do_zaplaty.selectRow(0)
        ekran._pole_rachunek.setText(_RACHUNEK)
        with qtbot.waitSignal(
            pomost_zadan.wynik_gotowy,
            timeout=5000,
            check_params_cb=lambda id_p, _w: id_p == "kontrahenci_do_zaplaty",
        ):
            ekran._przycisk_sprawdz_rachunek.click()

    assert len(komunikaty) == 1
    assert "NIE UDAŁO SIĘ" in komunikaty[0]
    status = ekran._status_bialej_listy.text()
    assert status != ""
    assert "niedostępna" in status.lower()
    # Faktura zostaje na liście „do zapłaty" — awaria nie jest odpowiedzią
    # negatywną, więc nie wolno jej odhaczyć (ten sam warunek co przy
    # odmowie, `test_odmowa_pokazuje_caly_komunikat_i_nie_zdejmuje_faktury`).
    assert ekran._tabela_do_zaplaty.rowCount() == 1


def _zapisz_weryfikacje(
    conn,
    *,
    nip: str,
    rachunek: str,
    data_sprawdzenia: str,
    przypisany,
    request_id: str | None = None,
    blad: str | None = None,
    faktura_zakupu_id: int | None = None,
) -> None:
    """Wstawia wiersz `weryfikacja_rachunku` wprost — ten sam wzorzec co
    `tests/test_uslugi_kontrahenci_przeglad.py::_zapisz_weryfikacje`,
    tylko z dołożonymi `request_id`/`blad`/`faktura_zakupu_id`, potrzebnymi
    tu do sprawdzenia treści okna historii i liczników."""
    conn.execute(
        "INSERT INTO weryfikacja_rachunku "
        "(nip, rachunek, rachunek_znormalizowany, data_sprawdzenia, "
        " przypisany, request_id, blad, faktura_zakupu_id) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            nip,
            rachunek,
            "".join(z for z in rachunek if z.isdigit()),
            data_sprawdzenia,
            przypisany,
            request_id,
            blad,
            faktura_zakupu_id,
        ),
    )
    conn.commit()


def _odswiez_wiersze_i_poczekaj(qtbot, pomost_zadan, ekran) -> None:
    """`odswiez` zleca CZTERY niezależne zadania (`kontrahenci_lista`,
    `_do_zaplaty`, `_wiersze`, `_liczniki_bialej_listy`) — kolejność ich
    ZAKOŃCZENIA nie jest gwarantowana kolejnością zlecenia. Czekanie na
    tylko jeden sygnał (`kontrahenci_wiersze`) było źródłem prawdziwego
    wyścigu: asercja o treści `_etykieta_liczniki` czasem trafiała, zanim
    drugie zadanie zdążyło wrócić z wątku (złapane stress-runem 15x, nie
    czytaniem kodu). Czekamy więc na OBA identyfikatory, niezależnie od
    kolejności ich nadejścia."""
    widziane: set[str] = set()
    oczekiwane = {"kontrahenci_wiersze", "kontrahenci_liczniki_bialej_listy"}

    def _oba_dotarly(id_polecenia: str, _wynik: object) -> bool:
        if id_polecenia in oczekiwane:
            widziane.add(id_polecenia)
        return widziane == oczekiwane

    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy, timeout=5000, check_params_cb=_oba_dotarly
    ):
        ekran.odswiez()


def test_sekcja_rachunkow_pokazuje_sprawdzona_pare_i_liczniki(
    qtbot, watek_gotowy, pomost_zadan
):
    """panel „Rachunki i biała lista VAT" jest AUDYTEM (patrz
    docstring modułu ekranu): kontrahent z jednym sprawdzonym rachunkiem
    ma dać dokładnie jeden wiersz płaskiej tabeli, z etykietą stanu po
    polsku, a licznik nad sekcją „Do zapłaty" ma policzyć go jako
    „sprawdzone”."""
    cfg, watek = watek_gotowy
    kontrahenci_cache.zapisz(
        watek.conn,
        nip=_NIP_DOSTAWCY,
        nazwa="Dostawca Sp. z o.o.",
        adres="ul. Przemysłowa 14",
        status_vat="Czynny",
    )
    # `liczniki_bialej_listy` liczy WYŁĄCZNIE weryfikacje spięte z fakturą
    # zakupu od progu, wystawioną w liczonym miesiącu (patrz jej własny
    # docstring) — inaczej niż płaska tabela rachunków, która pokazuje
    # KAŻDĄ sprawdzoną parę. `_zasiej_fakture_zakupu` (zdefiniowana wyżej
    # w tym pliku) datuje fakturę na DZIŚ, czyli ten sam miesiąc, który
    # ekran wysyła jako `okres` — niezależnie od dnia biegu testu.
    id_faktury = _zasiej_fakture_zakupu(watek.conn)
    dzis = date.today().isoformat()
    _zapisz_weryfikacje(
        watek.conn,
        nip=_NIP_DOSTAWCY,
        rachunek=_RACHUNEK,
        data_sprawdzenia=dzis,
        przypisany=1,
        request_id=_REQUEST_ID,
        faktura_zakupu_id=id_faktury,
    )

    ekran = EkranKontrahenci(cfg, watek, _stan())
    qtbot.addWidget(ekran)
    _odswiez_wiersze_i_poczekaj(qtbot, pomost_zadan, ekran)

    assert ekran._tabela_rachunkow.rowCount() == 1
    assert ekran._tabela_rachunkow.item(0, 0).text() == _NIP_DOSTAWCY
    assert ekran._tabela_rachunkow.item(0, 1).text() == "Dostawca Sp. z o.o."
    assert ekran._tabela_rachunkow.item(0, 3).text() == "Zweryfikowany"
    assert ekran._werdykt_rachunkow.text() == ""
    assert "sprawdzone 1" in ekran._etykieta_liczniki.text()


def test_sekcja_rachunkow_kontrahent_bez_sprawdzenia_nie_dostaje_wiersza(
    qtbot, watek_gotowy, pomost_zadan
):
    """Kontrahent w kartotece bez ŻADNEGO sprawdzonego rachunku to brak
    wiedzy, nie zero — sekcja świadomie NIE dostaje wiersza-zaślepki dla
    niego (patrz docstring `_ustaw_rachunki`)."""
    cfg, watek = watek_gotowy
    kontrahenci_cache.zapisz(
        watek.conn,
        nip=_NIP_DOSTAWCY,
        nazwa="Dostawca bez sprawdzenia",
        adres="ul. Nieznana 1",
        status_vat="Czynny",
    )

    ekran = EkranKontrahenci(cfg, watek, _stan())
    qtbot.addWidget(ekran)
    _odswiez_wiersze_i_poczekaj(qtbot, pomost_zadan, ekran)

    assert ekran._tabela_rachunkow.rowCount() == 0
    assert "nie został jeszcze sprawdzony" in ekran._werdykt_rachunkow.text()
    assert "sprawdzone 0" in ekran._etykieta_liczniki.text()


def test_zaznaczenie_rachunku_wlacza_i_wylacza_przycisk_historii(
    qtbot, watek_gotowy, pomost_zadan
):
    cfg, watek = watek_gotowy
    kontrahenci_cache.zapisz(
        watek.conn, nip=_NIP_DOSTAWCY, nazwa="Dostawca", adres="ul. X 1",
        status_vat="Czynny",
    )
    _zapisz_weryfikacje(
        watek.conn, nip=_NIP_DOSTAWCY, rachunek=_RACHUNEK,
        data_sprawdzenia=date.today().isoformat(), przypisany=1,
    )
    ekran = EkranKontrahenci(cfg, watek, _stan())
    qtbot.addWidget(ekran)
    _odswiez_wiersze_i_poczekaj(qtbot, pomost_zadan, ekran)

    assert ekran._przycisk_historia_rachunku.isEnabled() is False
    ekran._tabela_rachunkow.selectRow(0)
    assert ekran._przycisk_historia_rachunku.isEnabled() is True
    ekran._tabela_rachunkow.clearSelection()
    assert ekran._przycisk_historia_rachunku.isEnabled() is False


def test_historia_bez_zaznaczenia_nic_nie_zleca(qtbot, watek_gotowy, monkeypatch):
    cfg, watek = watek_gotowy
    ekran = EkranKontrahenci(cfg, watek, _stan())
    qtbot.addWidget(ekran)

    zlecenia = []
    monkeypatch.setattr(
        ekran._kontekst, "wyslij", lambda *a, **k: zlecenia.append((a, k))
    )
    ekran._historia_rachunku()
    assert zlecenia == []


def test_historia_rachunku_pokazuje_wpisy_z_request_id_i_stanem(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Okno historii ma pokazać KAŻDY wpis — dokładnie to pytanie, na
    które ta sekcja odpowiada: czy rachunek był na białej liście W DNIU
    ZAPŁATY, nie dziś (patrz docstring modułu)."""
    cfg, watek = watek_gotowy
    kontrahenci_cache.zapisz(
        watek.conn, nip=_NIP_DOSTAWCY, nazwa="Dostawca", adres="ul. X 1",
        status_vat="Czynny",
    )
    _zapisz_weryfikacje(
        watek.conn, nip=_NIP_DOSTAWCY, rachunek=_RACHUNEK,
        data_sprawdzenia="2026-07-01", przypisany=0,
    )
    _zapisz_weryfikacje(
        watek.conn, nip=_NIP_DOSTAWCY, rachunek=_RACHUNEK,
        data_sprawdzenia="2026-08-01", przypisany=1, request_id=_REQUEST_ID,
    )
    _zapisz_weryfikacje(
        watek.conn, nip=_NIP_DOSTAWCY, rachunek=_RACHUNEK,
        data_sprawdzenia="2026-09-01", przypisany=None, blad="MF niedostępne",
    )

    ekran = EkranKontrahenci(cfg, watek, _stan())
    qtbot.addWidget(ekran)
    _odswiez_wiersze_i_poczekaj(qtbot, pomost_zadan, ekran)

    komunikaty: list[str] = []
    monkeypatch.setattr(
        "eliczydlo.gui.screens.kontrahenci.QMessageBox.information",
        lambda parent, tytul, tresc, *a, **k: komunikaty.append(tresc),
    )
    ekran._tabela_rachunkow.selectRow(0)
    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=5000,
        check_params_cb=lambda id_p, _w: id_p == "kontrahenci_historia_rachunku",
    ):
        ekran._przycisk_historia_rachunku.click()

    assert len(komunikaty) == 1
    linie = komunikaty[0].splitlines()
    # Każdy wpis to cała linia (data, stan, powód), a nie podciąg: odwrócenie stanu albo gałąź błędu muszą być widoczne.
    assert "2026-07-01  POZA wykazem" in linie
    assert "2026-08-01  w wykazie (zweryfikowany)" in linie
    assert "2026-09-01  BŁĄD zapytania: MF niedostępne" in linie
    assert f"    request_id: {_REQUEST_ID}" in linie


def test_pokaz_historie_rachunku_pusta_pokazuje_komunikat(qtbot, watek_gotowy, monkeypatch):
    """Gałąź obronna — w normalnej nawigacji nieosiągalna (wiersz w
    `_tabela_rachunkow` istnieje tylko dla par już choć raz sprawdzonych,
    patrz `wiersze_kontrahentow`), ale sprawdzana wprost, bo kod istnieje
    i ma być poprawny niezależnie od dzisiejszej osiągalności."""
    cfg, watek = watek_gotowy
    ekran = EkranKontrahenci(cfg, watek, _stan())
    qtbot.addWidget(ekran)

    komunikaty: list[str] = []
    monkeypatch.setattr(
        "eliczydlo.gui.screens.kontrahenci.QMessageBox.information",
        lambda parent, tytul, tresc, *a, **k: komunikaty.append(tresc),
    )
    ekran._pokaz_historie_rachunku(())
    assert len(komunikaty) == 1
    assert "Brak wpisów" in komunikaty[0]


def test_ustaw_zajety_nie_przemalowuje_tabeli_rachunkow(qtbot, watek_gotowy, pomost_zadan):
    """Regresja reguły `gui/README.md`, „Przemalowanie widgetu zależnego
    od zaznaczenia": przełączenie stanu zajętości NIE wolno
    mu ruszać zawartości/zaznaczenia tabeli — wolno mu ruszać wyłącznie
    `enabled` przycisku."""
    cfg, watek = watek_gotowy
    kontrahenci_cache.zapisz(
        watek.conn, nip=_NIP_DOSTAWCY, nazwa="Dostawca", adres="ul. X 1",
        status_vat="Czynny",
    )
    _zapisz_weryfikacje(
        watek.conn, nip=_NIP_DOSTAWCY, rachunek=_RACHUNEK,
        data_sprawdzenia=date.today().isoformat(), przypisany=1,
    )
    ekran = EkranKontrahenci(cfg, watek, _stan())
    qtbot.addWidget(ekran)
    _odswiez_wiersze_i_poczekaj(qtbot, pomost_zadan, ekran)
    ekran._tabela_rachunkow.selectRow(0)

    ekran._ustaw_zajety(True)
    assert ekran._tabela_rachunkow.rowCount() == 1
    assert ekran._tabela_rachunkow.item(0, 0).text() == _NIP_DOSTAWCY
    ekran._ustaw_zajety(False)
    assert ekran._tabela_rachunkow.rowCount() == 1
    assert ekran._przycisk_historia_rachunku.isEnabled() is True


def test_podmiot_zmieniony_czysci_widok(qtbot, watek_gotowy, pomost_zadan):
    """Przełączenie podmiotu ma czyścić
    KAŻDĄ tabelę i KAŻDE zdanie-werdykt do stanu „jeszcze nic nie
    wiadomo", nie do „potwierdzone puste". `_werdykt_do_zaplaty`/
    `_werdykt_rachunkow` muszą wrócić do `""`, NIE do gotowego zdania
    „Brak faktur…"/„Żaden rachunek…" — to byłoby twierdzeniem o NOWYM
    podmiocie, zanim program go w ogóle sprawdził (ten sam błąd co
    /: ogłoszenie stanu przed jego zweryfikowaniem). Ten sam
    wzorzec co `test_gui_dokumenty.py::test_podmiot_zmieniony_czysci_
    widok`, który dla `EkranDokumenty` czyści analogiczne etykiety do
    pustego tekstu, nie do zdania."""
    cfg, watek = watek_gotowy
    kontrahenci_cache.zapisz(
        watek.conn, nip=_NIP_DOSTAWCY, nazwa="Dostawca", adres="ul. X 1",
        status_vat="Czynny",
    )
    _zasiej_fakture_zakupu(watek.conn)
    _zapisz_weryfikacje(
        watek.conn, nip=_NIP_DOSTAWCY, rachunek=_RACHUNEK,
        data_sprawdzenia=date.today().isoformat(), przypisany=1,
    )
    ekran = EkranKontrahenci(cfg, watek, _stan())
    qtbot.addWidget(ekran)
    _odswiez_wiersze_i_poczekaj(qtbot, pomost_zadan, ekran)
    assert ekran._model.rowCount() == 1
    assert ekran._tabela_do_zaplaty.rowCount() == 1
    assert ekran._tabela_rachunkow.rowCount() == 1

    ekran._podmiot_zmieniony(NIP_TESTOWY)

    assert ekran._model.rowCount() == 0
    assert ekran._tabela_do_zaplaty.rowCount() == 0
    assert ekran._werdykt_do_zaplaty.text() == ""
    assert ekran._tabela_rachunkow.rowCount() == 0
    assert ekran._werdykt_rachunkow.text() == ""
    assert ekran._etykieta_liczniki.text() == ""


def test_zawiadomienia_zaw_nr_czyszcza_sie_przy_zmianie_podmiotu_i_blokuja_sie_z_reszta(qtbot, watek_gotowy, pomost_zadan):
    # Lista zapisanych ZAW-NR jest z podmiotu: po zmianie firmy znika od razu, a przycisk usuwania blokuje się razem z resztą
    # formularzy, gdy trwa zadanie. Przed poprawką lista zostawała i przycisk nie blokował się.
    cfg, watek = watek_gotowy
    uslugi_kontrahenci.zapisz_zawiadomienie_zaw_nr(
        watek.conn,
        nip=_NIP_DOSTAWCY,
        rachunek=_RACHUNEK,
        data_zlozenia=date(2026, 10, 5),
        kontekst=kontekst_testowy("zaw-nr w widoku"),
    )
    ekran = EkranKontrahenci(cfg, watek, _stan())
    qtbot.addWidget(ekran)
    _odswiez_wiersze_i_poczekaj(qtbot, pomost_zadan, ekran)
    qtbot.waitUntil(lambda: ekran._tabela_zaw_nr.rowCount() == 1, timeout=5000)

    ekran._ustaw_zajety(True)
    assert not ekran._przycisk_usun_zaw_nr.isEnabled()
    ekran._ustaw_zajety(False)
    assert ekran._przycisk_usun_zaw_nr.isEnabled()

    ekran._podmiot_zmieniony(NIP_TESTOWY)
    assert ekran._tabela_zaw_nr.rowCount() == 0


def test_model_nie_oznacza_wpis_zweryfikowany_niedawno(qtbot):
    from eliczydlo.kontrahenci.cache import KontrahentLista

    niedawno = (date.today() - timedelta(days=2)).isoformat()
    wiersz = KontrahentLista(
        nip="1112223344", nazwa="Swiezy Kontrahent", adres="ul. Nowa 1",
        data_zapisu=niedawno, status_vat="Czynny", data_statusu=niedawno,
    )
    model = ModelKontrahenci((wiersz,))
    tlo = model.data(model.index(0, 4), Qt.ItemDataRole.BackgroundRole)
    assert tlo is None


# ---: Rejestry urzędowe: GUS i VIES -----------------------------------------

_NIP_GUS = "1111111111"


def _handler_gus_znaleziony(request: httpx.Request) -> httpx.Response:
    # Ten sam kształt odpowiedzi co tests/test_kontrahenci_gus.py: Zaloguj
    # daje SID, każde inne wywołanie (szukanie, wylogowanie) dostaje raport
    # podmiotu zawinięty w MTOM.
    tresc = request.content.decode("utf-8")
    if "Zaloguj</" in tresc:
        return _mtom(
            _koperta(
                '<ZalogujResponse xmlns="http://CIS/BIR/PUBL/2014/07">'
                f"<ZalogujResult>{_SID_ATRAPA}</ZalogujResult></ZalogujResponse>",
                "ZalogujResponse",
            )
        )
    return _mtom(_raport_podmiotu(_NIP_GUS))


def _sprawdz_gus_z_mockiem(
    qtbot, pomost_zadan, monkeypatch, ekran, czekaj_na="kontrahenci_lista"
) -> None:
    """Rdzeń testów GUS: podmienia `polecenia.sprawdz_kontrahenta_gus` na
    wersję z wstrzykniętym mockiem HTTP, sygnatura co do znaku jak w
    adapterze (ekran przekazuje `srodowisko` i kopertę kontekstu)."""
    with httpx.Client(transport=httpx.MockTransport(_handler_gus_znaleziony)) as mock_client:

        def _gus_z_mockiem(cfg, conn, nip, *, srodowisko, kontekst, client=None):
            # Combo na starcie pokazuje środowisko testowe — tę deklarację
            # sprawdzamy u odbiorcy, nie na etykiecie widgetu.
            assert srodowisko == "test"
            return polecenia.uslugi_kontrahenci.sprawdz_gus_i_zapisz_cache(
                cfg, conn, nip, srodowisko=srodowisko, kontekst=kontekst, client=mock_client
            )

        monkeypatch.setattr(polecenia, "sprawdz_kontrahenta_gus", _gus_z_mockiem)
        monkeypatch.setattr(
            "eliczydlo.gui.screens.kontrahenci.QMessageBox.information", lambda *a, **k: None
        )

        ekran._pole_nip_gus.setText(_NIP_GUS)
        with qtbot.waitSignal(
            pomost_zadan.wynik_gotowy,
            timeout=5000,
            check_params_cb=lambda id_p, _w: id_p == czekaj_na,
        ):
            ekran._przycisk_sprawdz_gus.click()


def test_dodaj_kontrahenta_z_ekranu_zapisuje_do_cache_i_dziennika(qtbot, watek_gotowy, pomost_zadan, monkeypatch):
    """Okno woła `polecenia.zapisz_kontrahenta` przez prawdziwy `WatekBazy`: wiersz w cache
    z nazwą i adresem z PRAWDZIWYCH pól dialogu oraz wpis `kontrahent_zapisany_recznie`."""
    cfg, watek = watek_gotowy
    ekran = EkranKontrahenci(cfg, watek, _stan())
    qtbot.addWidget(ekran)
    qtbot.waitUntil(lambda: ekran._model.rowCount() == 0 and not ekran._zaslona.isVisible(), timeout=5000)

    def _wypelnij_i_zatwierdz(self):
        # Teksty wpisane w prawdziwe pola dialogu: zamiana nazwy z adresem zmieni wynik testu.
        self._nip.setText("1112223344")
        self._nazwa.setText("Ręczny Kontrahent")
        self._adres.setText("ul. Ręczna 2")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(_DodajKontrahentaDialog, "exec", _wypelnij_i_zatwierdz)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **kw: None)

    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_DODAJ, timeout=5000):
        ekran._dodaj_kontrahenta()

    sciezka_bazy = cfg.katalog_glowny / "test.db"
    wpisy = _z_dysku(
        sciezka_bazy,
        lambda c: c.execute("SELECT nip, nazwa, adres FROM kontrahenci_cache WHERE nip = '1112223344'").fetchall(),
    )
    assert wpisy == [("1112223344", "Ręczny Kontrahent", "ul. Ręczna 2")]
    dziennik = _z_dysku(
        sciezka_bazy,
        lambda c: c.execute(
            "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'kontrahent_zapisany_recznie'"
        ).fetchone()[0],
    )
    assert dziennik == 1


def test_przycisk_dodaj_kontrahenta_jest_w_ukladzie_ekranu(qtbot, watek_gotowy):
    """Przycisk „Dodaj kontrahenta…” musi należeć do ekranu i trafić do układu. Bez tego właściciel
    nie widzi przycisku i nie doda karty z okna. Test sprawdza, że przycisk jest potomkiem ekranu."""
    cfg, watek = watek_gotowy
    ekran = EkranKontrahenci(cfg, watek, _stan())
    qtbot.addWidget(ekran)

    assert ekran.isAncestorOf(ekran._przycisk_dodaj)
    assert ekran._przycisk_dodaj.isVisibleTo(ekran)


def test_blad_dodania_kontrahenta_odblokowuje_przyciski(qtbot, watek_gotowy, monkeypatch):
    """NIP z dziewięcioma cyframi odrzuca usługa. Po błędzie przyciski mają wrócić do stanu aktywnego,
    bo `_ustaw_zajety(True)` wyłączył je przy zleceniu. Bez zdjęcia zajętości dla `_POL_DODAJ` zostają wyłączone."""
    cfg, watek = watek_gotowy
    ekran = EkranKontrahenci(cfg, watek, _stan())
    qtbot.addWidget(ekran)
    qtbot.waitUntil(lambda: ekran._model.rowCount() == 0 and not ekran._zaslona.isVisible(), timeout=5000)

    monkeypatch.setattr(_DodajKontrahentaDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(_DodajKontrahentaDialog, "nip", lambda self: "111222334")
    monkeypatch.setattr(_DodajKontrahentaDialog, "nazwa", lambda self: "Kontrahent z błędnym NIP")
    monkeypatch.setattr(_DodajKontrahentaDialog, "adres", lambda self: "ul. Testowa 2")
    monkeypatch.setattr(ekran_modul, "pokaz_blad_domenowy", lambda *a, **kw: None)

    ekran._dodaj_kontrahenta()

    qtbot.waitUntil(lambda: ekran._przycisk_odswiez.isEnabled(), timeout=5000)
    assert ekran._przycisk_dodaj.isEnabled()
    assert ekran._przycisk_sprawdz.isEnabled()


def test_sprawdz_gus_testowy_nie_zapisuje_do_cache(qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch):
    """DOWÓD BRAKU ZAPISU: okno domyślnie działa na środowisku testowym GUS, więc
    wynik nie trafia do `kontrahenci_cache`, czytany świeżym połączeniem."""
    sciezka_bazy = tmp_path / "test.db"
    cfg, watek = watek_gotowy
    ekran = EkranKontrahenci(cfg, watek, _stan())
    qtbot.addWidget(ekran)

    _sprawdz_gus_z_mockiem(qtbot, pomost_zadan, monkeypatch, ekran, czekaj_na="kontrahenci_sprawdz_gus")

    rekord = _z_dysku(sciezka_bazy, lambda c: kontrahenci_cache.pobierz(c, _NIP_GUS))
    assert rekord is None


def test_sprawdz_gus_testowy_nie_zmienia_listy(qtbot, watek_gotowy, pomost_zadan, monkeypatch):
    """DOWÓD: lista startuje z jednym kontrahentem; po sprawdzeniu w środowisku
    testowym nie przybywa wiersz z NIP-em z raportu GUS."""
    cfg, watek = watek_gotowy
    kontrahenci_cache.zapisz(
        watek.conn,
        nip="9999999999",
        nazwa="Kontrahent wcześniejszy",
        adres="ul. Zastana 1",
        status_vat="Czynny",
    )
    ekran = EkranKontrahenci(cfg, watek, _stan())
    qtbot.addWidget(ekran)
    with pomost_zadan.czekaj_na(
        qtbot,
        ekran_modul._POL_LISTA,
        ekran_modul._POL_DO_ZAPLATY,
        ekran_modul._POL_WIERSZE_KONTRAHENTOW,
        ekran_modul._POL_LICZNIKI,
        timeout=5000,
    ):
        ekran.odswiez()
    assert ekran._model.rowCount() == 1

    _sprawdz_gus_z_mockiem(qtbot, pomost_zadan, monkeypatch, ekran)

    assert ekran._model.rowCount() == 1
    nipy = {ekran._model.wiersz(i).nip for i in range(ekran._model.rowCount())}
    assert _NIP_GUS not in nipy


def test_sprawdz_gus_wysyla_do_adaptera_srodowisko_wybrane_w_oknie(qtbot, watek_gotowy, pomost_zadan, monkeypatch):
    """Combo GUS ma wpływ na zlecenie: po wyborze „prod” adapter dostaje `srodowisko="prod"`, a nie na sztywno
    „test”. Adapter jest podmieniony stubem bez sieci i sekretów; zwraca wynik prod, więc okno pisze „Środowisko: prod.”."""
    cfg, watek = watek_gotowy
    ekran = EkranKontrahenci(cfg, watek, _stan())
    qtbot.addWidget(ekran)
    wywolania: list[str] = []

    def _adapter(cfg_, conn, nip, *, srodowisko, kontekst, client=None):
        wywolania.append(srodowisko)
        return WynikGus(nip=nip, srodowisko=srodowisko, znaleziony=False)

    komunikaty: list[str] = []
    monkeypatch.setattr(polecenia, "sprawdz_kontrahenta_gus", _adapter)
    monkeypatch.setattr(
        "eliczydlo.gui.screens.kontrahenci.QMessageBox.information",
        lambda parent, tytul, tresc, *a, **k: komunikaty.append(tresc),
    )
    ekran._srodowisko_gus.setCurrentText("prod")
    ekran._pole_nip_gus.setText(_NIP_GUS)
    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=5000,
        check_params_cb=lambda id_p, _w: id_p == "kontrahenci_sprawdz_gus",
    ):
        ekran._przycisk_sprawdz_gus.click()

    assert wywolania == ["prod"]
    assert komunikaty == ["Środowisko: prod.\nNIP 1111111111: NIEZNALEZIONY w rejestrze REGON (GUS)."]


def test_sprawdz_vies_pokazuje_wynik_i_zostawia_dowod_w_dzienniku(
    qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch
):
    """VIES nie pisze do cache: dowód sprawdzenia to dialog z pełnym
    `komunikat` oraz wpis `sprawdzenie_vies` w dzienniku zdarzeń."""
    sciezka_bazy = tmp_path / "test.db"
    cfg, watek = watek_gotowy
    ekran = EkranKontrahenci(cfg, watek, _stan())
    qtbot.addWidget(ekran)
    pokazane = []

    with httpx.Client(transport=httpx.MockTransport(lambda r: _odpowiedz_wazna())) as mock_client:

        def _vies_z_mockiem(cfg, conn, kod_vat, *, kontekst, client=None):
            return polecenia.uslugi_kontrahenci.sprawdz_vies(
                cfg, conn, kod_vat, kontekst=kontekst, client=mock_client
            )

        monkeypatch.setattr(polecenia, "sprawdz_vies_kontrahenta", _vies_z_mockiem)
        monkeypatch.setattr(
            "eliczydlo.gui.screens.kontrahenci.QMessageBox.information",
            lambda *a: pokazane.append(a),
        )

        ekran._pole_kod_vat.setText("IE6388047V")
        with qtbot.waitSignal(
            pomost_zadan.wynik_gotowy,
            timeout=5000,
            check_params_cb=lambda id_p, _w: id_p == "kontrahenci_sprawdz_vies",
        ):
            ekran._przycisk_sprawdz_vies.click()

    assert len(pokazane) == 1
    tresc = pokazane[0][-1]
    assert "IE6388047V jest zarejestrowany jako podatnik VAT UE" in tresc
    assert "GOOGLE IRELAND LIMITED" in tresc

    wpisy = _z_dysku(
        sciezka_bazy,
        lambda c: c.execute(
            "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'sprawdzenie_vies'"
        ).fetchone()[0],
    )
    assert wpisy == 1


def test_sprawdz_gus_i_vies_bez_pola_nie_wola_watku(qtbot, watek_gotowy, monkeypatch):
    """Puste pole to ostrzeżenie i NIE zlecenie — dowód licznikiem na
    `_kontekst.wyslij`, nie tylko oknem komunikatu."""
    cfg, watek = watek_gotowy
    ekran = EkranKontrahenci(cfg, watek, _stan())
    qtbot.addWidget(ekran)
    monkeypatch.setattr(
        "eliczydlo.gui.screens.kontrahenci.QMessageBox.warning", lambda *a, **k: None
    )
    zlecenia = []
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *a, **k: zlecenia.append((a, k)))

    ekran._pole_nip_gus.setText("   ")
    ekran._przycisk_sprawdz_gus.click()
    ekran._pole_kod_vat.setText("")
    ekran._przycisk_sprawdz_vies.click()

    assert zlecenia == []
    assert ekran._przycisk_sprawdz_gus.isEnabled()
    assert ekran._przycisk_sprawdz_vies.isEnabled()


def _zaplata_wybrana_faktura(watek) -> int:
    """Faktura z listy „Do zapłaty” (brutto ponad 15 000 zł, bez sprawdzonego rachunku)."""
    return _zasiej_fakture_zakupu(watek.conn, brutto="18450.00")


def test_zaw_nr_bez_zaznaczenia_albo_bez_daty_ostrzega_i_nic_nie_zapisuje(
    qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch
):
    cfg, watek = watek_gotowy
    sciezka_bazy = tmp_path / "test.db"
    _zaplata_wybrana_faktura(watek)
    ekran = EkranKontrahenci(cfg, watek, _stan())
    qtbot.addWidget(ekran)
    _odswiez_i_poczekaj(qtbot, pomost_zadan, ekran)

    ostrzezenia: list[str] = []
    monkeypatch.setattr(
        "eliczydlo.gui.screens.kontrahenci.QMessageBox.warning",
        lambda parent, tytul, tresc, *a, **k: ostrzezenia.append(tytul),
    )
    ekran._pole_rachunek.setText(_RACHUNEK)
    ekran._data_zaw_nr.setDate(QDate(2026, 10, 5))
    ekran._przycisk_zaw_nr.click()
    assert ostrzezenia == ["Nie wybrano faktury"]

    ekran._tabela_do_zaplaty.selectRow(0)
    # Wybór faktury czyści pole rachunku i datę, więc rachunek wpisuje się po nim.
    ekran._pole_rachunek.setText(_RACHUNEK)
    ekran._data_zaw_nr.setDate(ekran._data_zaw_nr.minimumDate())
    ekran._przycisk_zaw_nr.click()
    assert ostrzezenia == ["Nie wybrano faktury", "Brak daty"]

    assert _z_dysku(sciezka_bazy, lambda c: c.execute("SELECT COUNT(*) FROM zawiadomienie_zaw_nr").fetchone()[0]) == 0


def test_zapis_zaw_nr_zapisuje_wiersz_i_pokazuje_komunikat_kosztu(
    qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch
):
    cfg, watek = watek_gotowy
    sciezka_bazy = tmp_path / "test.db"
    _zaplata_wybrana_faktura(watek)
    ekran = EkranKontrahenci(cfg, watek, _stan())
    qtbot.addWidget(ekran)
    _odswiez_i_poczekaj(qtbot, pomost_zadan, ekran)

    komunikaty: list[str] = []
    monkeypatch.setattr(
        "eliczydlo.gui.screens.kontrahenci.QMessageBox.information",
        lambda parent, tytul, tresc, *a, **k: komunikaty.append(tresc),
    )
    ekran._tabela_do_zaplaty.selectRow(0)
    ekran._pole_rachunek.setText(_RACHUNEK)
    ekran._data_zaw_nr.setDate(QDate(2026, 10, 5))
    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_ZAW_NR, timeout=5000):
        ekran._przycisk_zaw_nr.click()

    assert komunikaty == ["Zapisano złożenie ZAW-NR dla rachunku dostawcy."]
    # Po zapisie ekran pokazuje koszt tej faktury: liczy go usługa, okno tylko wyświetla tekst.
    qtbot.waitUntil(lambda: ekran._werdykt_kosztu.text() != "", timeout=5000)
    assert "Faktura wystawiona" in ekran._werdykt_kosztu.text()
    # Po zapisie tabela zapisanych ZAW-NR pokazuje nowy wpis bez odświeżania całego okna.
    qtbot.waitUntil(lambda: ekran._tabela_zaw_nr.rowCount() == 1, timeout=5000)

    def _odczyt(c):
        c.row_factory = None
        return c.execute(
            "SELECT nip, rachunek_znormalizowany, data_zlozenia FROM zawiadomienie_zaw_nr"
        ).fetchone()

    assert _z_dysku(sciezka_bazy, _odczyt) == (_NIP_DOSTAWCY, "61109010140000071219812874", "2026-10-05")


def test_faktura_bez_nip_sprzedawcy_ma_pusta_komorke_i_nie_zleca_sprawdzenia(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Faktura bez NIP sprzedawcy zostaje na liście z pustą komórką NIP. Sprawdzenie rachunku nic nie zleca
    i pokazuje ostrzeżenie, bo wykaz nie ma o co zapytać."""
    cfg, watek = watek_gotowy
    _zasiej_fakture_zakupu(watek.conn, brutto="500.00", numer="FZ/BEZ-NIP", nip=None)
    ekran = EkranKontrahenci(cfg, watek, _stan())
    qtbot.addWidget(ekran)
    _odswiez_i_poczekaj(qtbot, pomost_zadan, ekran)
    assert ekran._tabela_do_zaplaty.item(0, 2).text() == ""

    ostrzezenia: list[tuple] = []
    monkeypatch.setattr(
        "eliczydlo.gui.screens.kontrahenci.QMessageBox.warning", lambda *a, **k: ostrzezenia.append(a)
    )
    wyslane: list[dict] = []
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *a, **k: wyslane.append(k))
    ekran._tabela_do_zaplaty.selectRow(0)
    ekran._pole_rachunek.setText(_RACHUNEK)
    ekran._sprawdz_rachunek()

    assert len(ostrzezenia) == 1
    assert "NIP sprzedawcy" in ostrzezenia[0][2]
    assert wyslane == []


def test_zaplata_gotowka_zapisuje_wiersz_i_pokazuje_zmniejszenie_kosztow(
    qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch
):
    cfg, watek = watek_gotowy
    sciezka_bazy = tmp_path / "test.db"
    id_faktury = _zaplata_wybrana_faktura(watek)
    ekran = EkranKontrahenci(cfg, watek, _stan())
    qtbot.addWidget(ekran)
    _odswiez_i_poczekaj(qtbot, pomost_zadan, ekran)

    komunikaty: list[str] = []
    monkeypatch.setattr(
        "eliczydlo.gui.screens.kontrahenci.QMessageBox.information",
        lambda parent, tytul, tresc, *a, **k: komunikaty.append(tresc),
    )
    dzis = QDate.currentDate()
    ekran._tabela_do_zaplaty.selectRow(0)
    ekran._pole_kwota_zaplaty.setText("18450,00")
    ekran._data_zaplaty.setDate(dzis)
    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_ZAPLATA_BEZ_RACHUNKU, timeout=5000):
        ekran._przycisk_zaplata.click()

    # Potwierdzenie mówi, za którą fakturę poszła zapłata, i pola zapisu są puste, więc drugi klik nic nie dopisze.
    numer = ekran._pozycje_do_zaplaty[0].numer_faktury
    assert komunikaty == [f"Zapisano zapłatę bez rachunku 18450,00 zł za fakturę {numer}."]
    assert ekran._pole_kwota_zaplaty.text() == ""
    assert ekran._data_zaplaty.wartosc() is None
    qtbot.waitUntil(lambda: "o 18450,00 zł" in ekran._werdykt_kosztu.text(), timeout=5000)

    assert _z_dysku(
        sciezka_bazy,
        lambda c: c.execute("SELECT faktura_zakupu_id, kwota FROM zaplata_bez_rachunku").fetchall(),
    ) == [(id_faktury, "18450.00")]


def test_zmiana_zaznaczenia_czysci_pola_zapisu_zaplaty(qtbot, watek_gotowy, pomost_zadan):
    """Kwota i data wpisane przy jednej fakturze nie przechodzą na inną po zmianie zaznaczenia: inaczej
    zapłata 18 450,00 zł z 24.10 trafiłaby do faktury, której nikt nie wybrał."""
    cfg, watek = watek_gotowy
    _zaplata_wybrana_faktura(watek)
    ekran = EkranKontrahenci(cfg, watek, _stan())
    qtbot.addWidget(ekran)
    _odswiez_i_poczekaj(qtbot, pomost_zadan, ekran)

    ekran._tabela_do_zaplaty.selectRow(0)
    ekran._pole_kwota_zaplaty.setText("18450,00")
    ekran._data_zaplaty.setDate(QDate(2026, 10, 24))
    ekran._tabela_do_zaplaty.clearSelection()

    assert ekran._pole_kwota_zaplaty.text() == ""
    assert ekran._data_zaplaty.wartosc() is None
    assert ekran._zaznaczona_pozycja() is None


def test_zaplata_gotowka_za_fakture_w_walucie_obcej_pokazuje_ostrzezenie(
    qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch
):
    """C038#9: po zapisie gotówki za fakturę w EUR okno pokazuje ostrzeżenie o różnicy kursowej, której program nie liczy."""
    cfg, watek = watek_gotowy
    id_faktury = _zaplata_wybrana_faktura(watek)
    # Data wykonania jest w bazie, jak przy każdej fakturze pobranej dziś: bez niej kurs VAT wymagałby pliku XML.
    watek.conn.execute(
        "UPDATE faktura_zakupu SET waluta = 'EUR', kurs_nbp = '4.0000', data_wykonania = data_wystawienia WHERE id = ?",
        (id_faktury,),
    )
    watek.conn.commit()
    ekran = EkranKontrahenci(cfg, watek, _stan())
    qtbot.addWidget(ekran)
    _odswiez_i_poczekaj(qtbot, pomost_zadan, ekran)

    komunikaty: list[str] = []
    monkeypatch.setattr(
        "eliczydlo.gui.screens.kontrahenci.QMessageBox.information",
        lambda parent, tytul, tresc, *a, **k: komunikaty.append(tresc),
    )
    ekran._tabela_do_zaplaty.selectRow(0)
    ekran._pole_kwota_zaplaty.setText("18450,00")
    ekran._data_zaplaty.setDate(QDate.currentDate())
    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_ZAPLATA_BEZ_RACHUNKU, timeout=5000):
        ekran._przycisk_zaplata.click()

    assert komunikaty == ["Zapisano zapłatę bez rachunku 18450,00 zł za fakturę FZ/1."]
    qtbot.waitUntil(lambda: "w walucie EUR" in ekran._werdykt_kosztu.text(), timeout=5000)
    assert "program nie liczy różnicy kursowej" in ekran._werdykt_kosztu.text()


def test_zaplata_z_zla_kwota_pokazuje_blad_i_nic_nie_zapisuje(
    qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch
):
    cfg, watek = watek_gotowy
    sciezka_bazy = tmp_path / "test.db"
    _zaplata_wybrana_faktura(watek)
    ekran = EkranKontrahenci(cfg, watek, _stan())
    qtbot.addWidget(ekran)
    _odswiez_i_poczekaj(qtbot, pomost_zadan, ekran)

    bledy: list[BaseException] = []
    monkeypatch.setattr(
        ekran_modul, "pokaz_blad_domenowy", lambda parent, wyjatek: bledy.append(wyjatek)
    )
    ekran._tabela_do_zaplaty.selectRow(0)
    ekran._pole_kwota_zaplaty.setText("12,345")
    ekran._data_zaplaty.setDate(QDate.currentDate())
    ekran._przycisk_zaplata.click()

    qtbot.waitUntil(lambda: len(bledy) == 1, timeout=5000)
    assert "groszach" in str(bledy[0])
    assert _z_dysku(
        sciezka_bazy, lambda c: c.execute("SELECT COUNT(*) FROM zaplata_bez_rachunku").fetchone()[0]
    ) == 0


def test_komunikat_kosztu_przycisk_pokazuje_tekst_zaznaczonej_faktury(
    qtbot, watek_gotowy, pomost_zadan
):
    cfg, watek = watek_gotowy
    _zaplata_wybrana_faktura(watek)
    ekran = EkranKontrahenci(cfg, watek, _stan())
    qtbot.addWidget(ekran)
    _odswiez_i_poczekaj(qtbot, pomost_zadan, ekran)

    ekran._tabela_do_zaplaty.selectRow(0)
    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_KOMUNIKAT_KOSZTU, timeout=5000):
        ekran._przycisk_komunikat_kosztu.click()

    assert ekran._werdykt_kosztu.text().startswith("Koszt faktury FZ/1: Faktura wystawiona")


def test_werdykt_kosztu_znika_po_wyborze_innej_faktury(qtbot, watek_gotowy, pomost_zadan):
    """Werdykt o koszcie niesie numer faktury, do której się odnosi, i znika, gdy na liście wybrana zostaje inna faktura.
    Dwie faktury po 18 450,00 zł brutto, obie bez rachunku: obie są na liście „Do zapłaty”."""
    cfg, watek = watek_gotowy
    _zaplata_wybrana_faktura(watek)
    _zasiej_fakture_zakupu(watek.conn, brutto="18450.00", numer="FZ/2")
    ekran = EkranKontrahenci(cfg, watek, _stan())
    qtbot.addWidget(ekran)
    _odswiez_i_poczekaj(qtbot, pomost_zadan, ekran)

    ekran._tabela_do_zaplaty.selectRow(0)
    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_KOMUNIKAT_KOSZTU, timeout=5000):
        ekran._przycisk_komunikat_kosztu.click()
    assert ekran._werdykt_kosztu.text().startswith("Koszt faktury FZ/")

    ekran._tabela_do_zaplaty.selectRow(1)

    assert ekran._werdykt_kosztu.text() == ""


def test_opis_bramki_do_zaplaty_z_rejestru(qtbot, monkeypatch, watek_gotowy):
    """Próg 15 000 zł idzie z rejestru reguł: opis zlecenia „do zapłaty” pokazuje wartość z rejestru."""
    from dataclasses import replace
    from decimal import Decimal

    from eliczydlo.podatki import rejestr_regul

    nowe = tuple(
        replace(r, wartosc=Decimal("20000")) if r.klucz == rejestr_regul.PRAWO_PRZEDS_PROG_TRANSAKCJI else r
        for r in rejestr_regul.REGULY
    )
    monkeypatch.setattr(rejestr_regul, "REGULY", nowe)
    cfg, watek = watek_gotowy
    ekran = EkranKontrahenci(cfg, watek, _stan())
    qtbot.addWidget(ekran)
    wyslane: list[dict] = []
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *a, **k: wyslane.append(k))
    ekran.odswiez()
    opisy = [k.get("opis") for k in wyslane]
    assert "Faktury zakupu do zapłaty, próg sprawdzenia rachunku 20 000 zł" in opisy


def test_pomylkowa_zaplata_ponizej_progu_cofa_sie_z_listy_do_cofniecia(
    qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch
):
    """Faktura 14 999,99 zł poniżej progu, opłacona w całości przez pomyłkę: wypada z „Do zapłaty”, ale okno pokazuje ją
    na liście do cofnięcia i cofnięcie zdejmuje wpis. Przed poprawką cofnięcie brało fakturę z „Do zapłaty”, więc tej
    faktury nie dawało się cofnąć. Po cofnięciu lista „Do zapłaty” odświeża się i faktura wraca."""
    cfg, watek = watek_gotowy
    sciezka_bazy = tmp_path / "test.db"
    _zasiej_fakture_zakupu(watek.conn, brutto="14999.99", numer="FZ/3")
    ekran = EkranKontrahenci(cfg, watek, _stan())
    qtbot.addWidget(ekran)
    _odswiez_i_poczekaj(qtbot, pomost_zadan, ekran)
    monkeypatch.setattr("eliczydlo.gui.screens.kontrahenci.QMessageBox.information", lambda *a, **k: None)

    ekran._tabela_do_zaplaty.selectRow(0)
    ekran._pole_kwota_zaplaty.setText("14999,99")
    ekran._data_zaplaty.setDate(QDate.currentDate())
    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_ZAPLATA_BEZ_RACHUNKU, timeout=5000):
        ekran._przycisk_zaplata.click()
    # Po pełnej zapłacie faktura poniżej progu znika z „Do zapłaty” i ma być na liście do cofnięcia.
    qtbot.waitUntil(
        lambda: ekran._tabela_do_zaplaty.rowCount() == 0 and ekran._combo_cofniecia.count() == 1, timeout=5000
    )
    assert "FZ/3" in ekran._combo_cofniecia.itemText(0)

    pytania: list[tuple] = []

    def pytaj(*a, **k):
        pytania.append(a)
        return ("pomyłka", True)

    monkeypatch.setattr("eliczydlo.gui.screens.kontrahenci.QInputDialog.getText", pytaj)
    ekran._combo_cofniecia.setCurrentIndex(0)
    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_COFNIJ_ZAPLATE_BEZ_RACHUNKU, timeout=5000):
        ekran._przycisk_cofnij_zaplate.click()

    # Dialog podaje datę i kwotę cofanego wpisu, tak jak lista, z której okno wybrało pozycję.
    dzien = QDate.currentDate().toString("yyyy-MM-dd")
    assert f"z {dzien} w kwocie 14999,99 zł za fakturę FZ/3" in pytania[0][2]

    # Cofnięcie zdejmuje wpis, a odswiez() przywraca fakture na listę „Do zapłaty” i czyści listę do cofnięcia.
    qtbot.waitUntil(
        lambda: ekran._tabela_do_zaplaty.rowCount() == 1 and ekran._combo_cofniecia.count() == 0, timeout=5000
    )
    assert _z_dysku(
        sciezka_bazy, lambda c: c.execute("SELECT COUNT(*) FROM zaplata_bez_rachunku").fetchone()[0]
    ) == 0


def test_cofniecie_gotowki_ponad_prog_z_wpisem_kpir_pokazuje_uwage_o_korekcie_kosztu(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Gotówka 20 000 zł ponad próg za zakup z wpisem w KPiR: po cofnięciu okno pokazuje w oknie informacji uwagę
    o korekcie kosztu (art. 22p ust. 2 PIT), bo program jej w KPiR nie cofa. Bez wpisu w KPiR uwagi by nie było."""
    cfg, watek = watek_gotowy
    faktura = _zasiej_fakture_zakupu(watek.conn, brutto="20000.00", numer="FZ/KOSZT-OKNO")
    uslugi_kontrahenci.zapisz_zaplate_bez_rachunku(
        watek.conn,
        faktura_zakupu_id=faktura,
        data=date(2026, 12, 10),
        kwota_tekst="20000,00",
        kontekst=kontekst_testowy("okno: gotowka ponad prog"),
    )
    _zasiej_wpis_kpir_zakupu(watek.conn, faktura)
    ekran = EkranKontrahenci(cfg, watek, _stan())
    qtbot.addWidget(ekran)
    _odswiez_i_poczekaj(qtbot, pomost_zadan, ekran)
    qtbot.waitUntil(lambda: ekran._combo_cofniecia.count() == 1, timeout=5000)

    komunikaty: list[tuple] = []
    monkeypatch.setattr(
        "eliczydlo.gui.screens.kontrahenci.QMessageBox.information", lambda *a, **k: komunikaty.append(a)
    )
    monkeypatch.setattr(
        "eliczydlo.gui.screens.kontrahenci.QInputDialog.getText", lambda *a, **k: ("pomyłka", True)
    )
    ekran._combo_cofniecia.setCurrentIndex(0)
    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_COFNIJ_ZAPLATE_BEZ_RACHUNKU, timeout=5000):
        ekran._przycisk_cofnij_zaplate.click()

    qtbot.waitUntil(lambda: len(komunikaty) == 1, timeout=5000)
    tytul, tresc = komunikaty[0][1], komunikaty[0][2]
    assert tytul == "Cofnięcie zapłaty bez rachunku"
    assert "Cofnięto zapłatę bez rachunku" in tresc
    assert "art. 22p ust. 2" in tresc


def test_model_data_z_historii_a_nie_z_karty(qtbot):
    """Karta edytowana dziś, a sprawdzona 60 dni temu: komórka i tło są według daty sprawdzenia (`data_statusu`).

    MUTACJA-DOWOD: `_dni_temu_wiersza` liczący z `data_zapisu` — komórka pokazuje „(dziś)” i nie ma tła.
    """
    from eliczydlo.kontrahenci.cache import KontrahentLista

    dzis = date.today().isoformat()
    sprawdzono = (date.today() - timedelta(days=60)).isoformat()
    wiersz = KontrahentLista(
        nip="1112223344", nazwa="Edytowany", adres="ul. Nowa 2",
        data_zapisu=dzis, status_vat="Czynny", data_statusu=sprawdzono,
    )
    model = ModelKontrahenci((wiersz,))

    assert model.data(model.index(0, 4), Qt.ItemDataRole.BackgroundRole) is not None
    tekst = model.data(model.index(0, 4), Qt.ItemDataRole.DisplayRole)
    assert tekst.startswith(sprawdzono)
    assert "dni temu" in tekst


def test_model_karta_bez_historii_ze_statusem_nie_udaje_daty(qtbot):
    """Karta ze statusem sprzed historii (bez `data_statusu`): komórka mówi „data nieznana”, a nie „nie sprawdzano”,
    i jest oznaczona jako przestarzała, bo status jest, a jego data nie.

    MUTACJA-DOWOD: powrót do `data_zapisu` przy braku `data_statusu` — komórka pokazuje datę z karty jako sprawdzenie.
    """
    from eliczydlo.kontrahenci.cache import KontrahentLista

    wiersz = KontrahentLista(
        nip="1112223344", nazwa="Stara karta", adres="ul. Stara 3",
        data_zapisu="2025-10-01", status_vat="Czynny", data_statusu=None,
    )
    model = ModelKontrahenci((wiersz,))

    assert model.data(model.index(0, 4), Qt.ItemDataRole.DisplayRole) == "data nieznana"
    assert model.data(model.index(0, 4), Qt.ItemDataRole.BackgroundRole) is not None
    assert "Nie wiadomo, kiedy sprawdzono status" in model.data(model.index(0, 4), Qt.ItemDataRole.ToolTipRole)


def test_model_bez_statusu_i_bez_daty_to_nie_sprawdzano(qtbot):
    """Brak statusu i brak daty: „nie sprawdzano”, bez tła i bez podpowiedzi o przestarzałości."""
    from eliczydlo.kontrahenci.cache import KontrahentLista

    wiersz = KontrahentLista(
        nip="1112223344", nazwa="Nowa", adres="ul. Nowa 4",
        data_zapisu=None, status_vat=None, data_statusu=None,
    )
    model = ModelKontrahenci((wiersz,))

    assert model.data(model.index(0, 4), Qt.ItemDataRole.DisplayRole) == "nie sprawdzano"
    assert model.data(model.index(0, 4), Qt.ItemDataRole.BackgroundRole) is None
