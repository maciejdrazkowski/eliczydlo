"""Powłoka okna: `KontekstPowloki` (rewizja i unieważnianie
zaległych odpowiedzi wątku bazy), `StatusSynchronizacji`/`WyborPodmiotu`/
`NaglowekAplikacji` (`gui/powloka.py`) i umowa tych komponentów z
`styl.qss`.

Cztery rodziny zapadek:

A. `KontekstPowloki` na atrapie zleceniodawcy — bez Qt-owego okna, bez
   wątku bazy — czy rewizja rośnie i czy `przyjmij` odpowiada zgodnie
   z udokumentowanymi decyzjami (nieznane `id` = aktualne; kolejka
   rewizji wiąże N-tą odpowiedź z N-tym zleceniem).
B. `StatusSynchronizacji` — cztery stany, wygasanie `gotowe`, brak
   wygasania `blad`, i regresja opisana w `powloka.py` (timer na
   skasowanym widżecie).
C. `WyborPodmiotu`/`NaglowekAplikacji` — identyfikator w danych pozycji
   listy, nie w etykiecie; polityka rozmiaru nagłówka.
D. Umowa `powloka.STANY` <-> `styl.qss` — każdy stan ma selektor w
   arkuszu (poza `bezczynny`, który jest regułą bazową).

Piąta, integracyjna: PRAWDZIWE `OknoGlowne` dostaje zaległą odpowiedź
wątku bazy PO przełączeniu podmiotu i ma ją zignorować — to jest usterka
wątkowa, którą `KontekstPowloki` cały ten moduł rozwiązuje (patrz
docstring `gui/kontekst_powloki.py`)."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QSizePolicy

from eliczydlo import __version__
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.gui import okno_glowne, polecenia, powloka
from eliczydlo.gui.kontekst_powloki import KontekstPowloki
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.kpir.widok import WierszKpir
from tests.conftest import oznacz_podmiot, zasiej_zbieg_tytulow
from tests.test_podsumowanie_miesiaca import _wpis

# `_POL_KSIEGA` jest prywatną stałą modułu `okno_glowne` — importujemy ją
# jawnie, bo test E sprawdza umowę WEWNĘTRZNĄ tego modułu (którym id
# polecenia odpowiada któremu ekranowi), a nie tylko publiczne zachowanie.
from eliczydlo.gui.okno_glowne import OknoGlowne, _POL_KSIEGA, _POL_PULPIT
from eliczydlo.gui.screens import podsumowanie_miesiaca as ekran_podsumowania

_KATALOG_GUI = Path(__file__).resolve().parent.parent / "eliczydlo" / "gui"
_SCIEZKA_QSS = _KATALOG_GUI / "styl.qss"


# --------------------------------------------------------------------
# Część A — KontekstPowloki na atrapie zleceniodawcy
# --------------------------------------------------------------------


class _AtrapaZleceniodawcy:
    """Kilkulinijkowa atrapa protokołu `Zleceniodawca` — zamiast stawiać
    prawdziwy `WatekBazy` z prawdziwym plikiem bazy, zapamiętuje
    wywołania na liście, żeby test A4 mógł sprawdzić, CO dokładnie
    `KontekstPowloki.wyslij` przekazuje dalej."""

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


def test_kontekst_startuje_z_rewizja_zero_i_podanym_entity_id(qapp):
    kontekst = KontekstPowloki("111")
    assert kontekst.rewizja == 0
    assert kontekst.entity_id == "111"


def test_przelacz_podmiot_na_ten_sam_entity_id_nie_robi_nic(qapp):
    """MUTACJA, która by to złapała: usunięcie warunku `if entity_id ==
    self._entity_id: return False` w `przelacz_podmiot` — wtedy wybór tej
    samej pozycji na liście nagłówka podbijałby rewizję i unieważniał
    trwające zapytania bez żadnej faktycznej zmiany podmiotu."""
    kontekst = KontekstPowloki("111")
    odebrane: list[str] = []
    kontekst.podmiot_zmieniony.connect(odebrane.append)

    wynik = kontekst.przelacz_podmiot("111")

    assert wynik is False
    assert kontekst.rewizja == 0
    assert odebrane == []


def test_przelacz_podmiot_na_inny_entity_id_podbija_rewizje_i_emituje(qtbot):
    kontekst = KontekstPowloki("111")

    with qtbot.waitSignal(kontekst.podmiot_zmieniony, timeout=1000) as blocker:
        wynik = kontekst.przelacz_podmiot("222")

    assert wynik is True
    assert kontekst.rewizja == 1
    assert kontekst.entity_id == "222"
    assert blocker.args == ["222"]


def test_wyslij_przekazuje_te_same_argumenty_co_dostal(qapp):
    """Cała umowa `wyslij`: `watek.wykonaj` dostaje DOKŁADNIE `id`,
    `polecenie`, `*args`, `opis=` i `**kwargs`, które przyszły — patrz
    docstring metody w `kontekst_powloki.py`."""
    kontekst = KontekstPowloki("111")
    atrapa = _AtrapaZleceniodawcy()

    def polecenie_testowe(cfg, conn, rok):  # pragma: no cover — nigdy nie wołane
        raise AssertionError("atrapa nie ma prawa wykonać polecenia")

    kontekst.wyslij(atrapa, "id-1", polecenie_testowe, 2026, opis="opis testowy", dodatkowy=1)

    assert len(atrapa.wywolania) == 1
    id_zadania, polecenie, args, opis, kwargs = atrapa.wywolania[0]
    assert id_zadania == "id-1"
    assert polecenie is polecenie_testowe
    assert args == (2026,)
    assert opis == "opis testowy"
    assert kwargs == {"dodatkowy": 1}


def test_przyjmij_prawda_po_wyslij_falsz_po_przelaczeniu_prawda_po_ponownym_wyslij(qapp):
    """Sedno całego modułu: `przyjmij(id)` musi śledzić rewizję zlecenia,
    a nie samo istnienie wpisu w mapie."""
    kontekst = KontekstPowloki("111")
    atrapa = _AtrapaZleceniodawcy()

    kontekst.wyslij(atrapa, "zadanie", lambda: None)
    assert kontekst.przyjmij("zadanie") is True

    kontekst.wyslij(atrapa, "zadanie", lambda: None)
    kontekst.przelacz_podmiot("222")
    assert kontekst.przyjmij("zadanie") is False

    kontekst.wyslij(atrapa, "zadanie", lambda: None)
    assert kontekst.przyjmij("zadanie") is True


def test_przyjmij_wiaze_n_ta_odpowiedz_z_n_tym_zleceniem(qapp):
    """Zapadka na BŁĄD, który miała pierwsza wersja tego mechanizmu i
    który złapał dopiero test integracyjny na dole tego pliku.

    Mapa `id_polecenia -> jedna rewizja` była nie do uratowania, bo
    `id_polecenia` jest STAŁĄ (`"ksiega"`), a to samo polecenie potrafi
    być w locie dwa razy naraz: przełączenie podmiotu odświeża dane
    synchronicznie i zleca je ponownie, ZANIM wróci poprzednia odpowiedź.
    Drugie zlecenie nadpisywało wtedy wpis pierwszego i zaległa odpowiedź
    przechodziła jako aktualna.

    Tu jest to odtworzone wprost: jedno zlecenie sprzed przełączenia,
    jedno po. Pierwsza odpowiedź MUSI zostać odrzucona, druga przyjęta —
    kolejność, nie sam fakt istnienia wpisu.

    MUTACJA: w `kontekst_powloki.py` zamień kolejkę na przypisanie
    (`self._rewizje_w_locie[id_polecenia] = deque([self._rewizja])`) —
    pierwsza asercja musi spaść na czerwono."""
    kontekst = KontekstPowloki("111")
    atrapa = _AtrapaZleceniodawcy()

    kontekst.wyslij(atrapa, "ksiega", lambda: None)  # rewizja 0 — poleci odpowiedź zaległa
    kontekst.przelacz_podmiot("222")
    kontekst.wyslij(atrapa, "ksiega", lambda: None)  # rewizja 1 — odświeżenie po przełączeniu

    assert kontekst.przyjmij("ksiega") is False, (
        "pierwsza odpowiedź pochodzi ze zlecenia sprzed przełączenia i "
        "musi zostać odrzucona, mimo że po przełączeniu wysłano to samo id"
    )
    assert kontekst.przyjmij("ksiega") is True, (
        "druga odpowiedź pochodzi ze zlecenia PO przełączeniu i ma dojść"
    )


def test_przyjmij_nieznanego_id_polecenia_jest_prawda_udokumentowana_decyzja(qapp):
    """`KontekstPowloki` ręczy WYŁĄCZNIE za zlecenia, które sama wysłała
    przez `wyslij` (patrz docstring modułu `kontekst_powloki.py`,
    sekcja o nieznanym `id_polecenia`). Milczące odrzucanie odpowiedzi na
    identyfikator, którego nigdy nie widziała, byłoby dokładnie tą
    ciszą, przed którą broni się `RouterBledow` — gorszą od nadmiaru.
    Ekran, który chce ochrony, ma wysyłać przez `wyslij`, nie przez
    `watek.wykonaj` wprost."""
    kontekst = KontekstPowloki("111")

    assert kontekst.przyjmij("id_ktorego_powloka_nigdy_nie_wyslala") is True


def test_dwie_zalegle_odpowiedzi_o_tym_samym_id_obie_nieaktualne(qapp):
    """Jedno polecenie zlecone dwa razy PRZED przełączeniem daje dwie
    odpowiedzi i obie są tak samo zaległe. Kolejka trzyma dwie pozycje,
    więc oba `przyjmij` mówią „nie" — gdyby trzymała jedną, druga
    odpowiedź trafiłaby na „pusta kolejka", czyli na „przyjmij"."""
    kontekst = KontekstPowloki("111")
    atrapa = _AtrapaZleceniodawcy()

    kontekst.wyslij(atrapa, "zadanie", lambda: None)
    kontekst.wyslij(atrapa, "zadanie", lambda: None)  # to samo id, drugi raz, przed przełączeniem
    kontekst.przelacz_podmiot("222")

    assert kontekst.przyjmij("zadanie") is False
    assert kontekst.przyjmij("zadanie") is False, (
        "druga odpowiedź jest dokładnie tak samo zaległa jak pierwsza — "
        "kolejka musi pamiętać OBA zlecenia, nie tylko ostatnie"
    )


def test_koperta_niesie_aktualny_podmiot_i_swiezy_command_id_za_kazdym_razem(qapp):
    kontekst = KontekstPowloki("111")
    kontekst.przelacz_podmiot("222")

    koperta_1 = kontekst.koperta()
    koperta_2 = kontekst.koperta()

    assert isinstance(koperta_1, Kontekst)
    assert koperta_1.entity_id == "222"
    assert koperta_1.source == "gui"
    assert koperta_1.command_id != koperta_2.command_id


# --------------------------------------------------------------------
# Część B — StatusSynchronizacji: cztery stany
# --------------------------------------------------------------------


def test_kazde_przejscie_ustawia_stan_property_qt_i_tekst(qtbot):
    widget = powloka.StatusSynchronizacji()
    qtbot.addWidget(widget)

    widget.pracuje("Wczytywanie danych…")
    assert widget.stan() == powloka.STAN_PRACUJE
    assert widget.property("stan") == powloka.STAN_PRACUJE
    assert widget.text() == "Wczytywanie danych…"

    # `wygasnij_po_ms=0` — nie startujemy timera wygaszenia, żeby nie
    # mieszać się z kolejnymi asercjami tej samej metody testowej.
    widget.gotowe("Gotowe.", wygasnij_po_ms=0)
    assert widget.stan() == powloka.STAN_GOTOWE
    assert widget.property("stan") == powloka.STAN_GOTOWE
    assert widget.text() == "Gotowe."

    widget.blad("Coś poszło nie tak.")
    assert widget.stan() == powloka.STAN_BLAD
    assert widget.property("stan") == powloka.STAN_BLAD
    assert widget.text() == "Coś poszło nie tak."

    widget.bezczynny()
    assert widget.stan() == powloka.STAN_BEZCZYNNY
    assert widget.property("stan") == powloka.STAN_BEZCZYNNY
    # Wcześniej stało tu `== ""`. Stan bezczynny przestał być pusty i
    # to jest zmiana KONTRAKTU, nie poprawka testu pod implementację:
    # `wytyczne interfejsu` wymaga, żeby status synchronizacji był
    # widoczny STALE, a pusty napis nie jest widoczny. Pełne uzasadnienie
    # przy stałej `powloka.STATUS_BEZCZYNNY`.
    #
    # Sprawdzana jest TREŚĆ, nie tożsamość ze stałą.
    #
    # Do tego dnia stało tu `text == powloka.STATUS_BEZCZYNNY`, czyli
    # lustro stałej: asercja przechodziła dla KAŻDEJ jej wartości, więc
    # zmiana napisu na `"x"` albo na komunikat o błędzie nie ruszyłaby
    # testu, mimo że jedno i drugie łamie to, czego test pilnuje.
    # Komentarz obok sam mówił, że intencją jest „bezczynny cokolwiek
    # MÓWI" — a tożsamość ze stałą tego nie mierzy.
    #
    # Brzmienie zdania wolno zmienić bez zmiany zachowania, więc test nie
    # zamraża go co do znaku. Żąda dwóch rzeczy sprawdzalnych: napis
    # istnieje i jest zdaniem po polsku o stanie spoczynku, a nie
    # skrótem, znacznikiem czy komunikatem o pracy.
    napis = widget.text()
    assert napis != "", "stan bezczynny musi być widoczny, nie pusty"
    assert len(napis.split()) >= 2, (
        f"stan bezczynny ma MÓWIĆ, a nie sygnalizować skrótem: {napis!r}"
    )
    assert napis[0].isupper(), f"komunikat statusu zaczyna się wielką literą: {napis!r}"
    assert "…" not in napis, (
        f"wielokropek znaczy „w toku”; stan spoczynku nie jest w toku: {napis!r}"
    )


def test_gotowe_wygasa_do_bezczynny_po_uplywie_czasu(qtbot):
    widget = powloka.StatusSynchronizacji()
    qtbot.addWidget(widget)

    widget.gotowe("Gotowe.", wygasnij_po_ms=50)
    qtbot.waitUntil(lambda: widget.stan() == powloka.STAN_BEZCZYNNY, timeout=2000)


def test_blad_nie_wygasa_sam(qtbot):
    widget = powloka.StatusSynchronizacji()
    qtbot.addWidget(widget)

    widget.blad("Błąd.")
    # Sprawdzenie wprost: `blad` nie uruchamia wygaszacza. Samo czekanie 150 ms nie wykryje,
    # że ktoś dał mu domyślne `WYGASNIECIE_GOTOWE_MS` (3000 ms), bo wtedy błąd zgasłby po 3 s.
    assert not widget._wygaszacz.isActive()
    qtbot.wait(150)

    assert widget.stan() == powloka.STAN_BLAD


def test_nowy_komunikat_w_trakcie_odliczania_kasuje_odliczanie_poprzedniego(qtbot):
    """Gdyby zaległy `_wygaszacz` z komunikatu „A" zadziałał mimo
    nadejścia komunikatu „B", zgasiłby komunikat o błędzie z powrotem do
    bezczynnego — dokładnie usterka, przed którą broni `_ustaw`
    (zatrzymanie timera PRZED każdym przejściem, bezwarunkowo)."""
    widget = powloka.StatusSynchronizacji()
    qtbot.addWidget(widget)

    widget.gotowe("A", wygasnij_po_ms=50)
    widget.blad("B")
    assert not widget._wygaszacz.isActive(), "błąd nie może uruchomić wygaszacza z domyślnym czasem"
    qtbot.wait(200)  # dłużej niż wygaśnięcie „A", które nie ma prawa nadejść

    assert widget.stan() == powloka.STAN_BLAD


def test_widget_usuniety_przed_wygasnieciem_nie_wywraca_procesu(qtbot, capfd):
    """Regresja opisana w docstringu `StatusSynchronizacji.__init__`:
    pierwsza wersja używała `QTimer.singleShot(ms, lambda: ...)`, więc po
    zamknięciu okna Qt kasował stronę C++ widżetu, a odroczona lambda i
    tak się odpalała — skutek: `RuntimeError: libshiboken: Internal C++
    object (StatusSynchronizacji) already deleted`, wywracające trzy
    testy GUI (~1 na 5 biegów przed naprawą).

    Metoda złapania: Qt NIE propaguje wyjątków z pętli zdarzeń jako
    wyjątek Pythona (leci do `sys.excepthook`, domyślnie na stderr), więc
    `pytest.raises` nic by tu nie złapał. `capfd` (nie `capsys` — łapie
    też to, co piszą warstwy C++ Qt/shiboken, nie tylko `sys.stdout`)
    sprawdza, że w wyjściu procesu nie pojawił się ślad tej awarii."""
    widget = powloka.StatusSynchronizacji()
    widget.gotowe("Znika razem ze mną…", wygasnij_po_ms=30)

    widget.deleteLater()
    qtbot.wait(150)  # dłużej niż 30ms wygaśnięcia i dłużej niż samo deleteLater

    wyjscie = capfd.readouterr()
    assert "already deleted" not in wyjscie.err
    assert "already deleted" not in wyjscie.out


# --------------------------------------------------------------------
# Część C — WyborPodmiotu i NaglowekAplikacji
# --------------------------------------------------------------------


def test_wybor_podmiotu_z_pusta_lista_rzuca_value_error(qapp):
    with pytest.raises(ValueError):
        powloka.WyborPodmiotu([])


def test_wybor_podmiotu_z_jedna_pozycja(qtbot):
    widget = powloka.WyborPodmiotu([("111", "Firma A")])
    qtbot.addWidget(widget)

    assert widget.entity_id() == "111"
    # `WyborPodmiotu` nie ma publicznej metody zliczającej pozycje —
    # sięgamy po prywatną `_lista`, tak jak test E sięga po prywatne
    # stałe `okno_glowne`, bo sprawdzamy wewnętrzną spójność (lista ma
    # DOKŁADNIE jedną pozycję), nie tylko publiczne zachowanie.
    assert widget._lista.count() == 1


def test_zmiana_wyboru_na_liscie_dwoch_pozycji_emituje_entity_id_drugiej_pozycji(qtbot):
    """Sedno: identyfikator w sygnale ma pochodzić z DANYCH pozycji
    (`itemData`), nie z jej tekstu-etykiety — etykieta drugiej pozycji
    celowo NIE zawiera jej NIP-u, żeby test faktycznie odróżniał jedno
    od drugiego."""
    widget = powloka.WyborPodmiotu(
        [("111", "Firma A"), ("222", "Firma B — inna etykieta, nie NIP")]
    )
    qtbot.addWidget(widget)

    with qtbot.waitSignal(widget.podmiot_wybrany, timeout=1000) as blocker:
        widget._lista.setCurrentIndex(1)

    assert blocker.args == ["222"]


def test_ustaw_podmiot_nieznany_entity_id_nie_rzuca_i_nie_zmienia_wyboru(qtbot):
    widget = powloka.WyborPodmiotu([("111", "Firma A"), ("222", "Firma B")])
    qtbot.addWidget(widget)
    widget.ustaw_podmiot("222")

    widget.ustaw_podmiot("nip-ktorego-nie-ma-na-liscie")  # nie ma rzucić

    assert widget.entity_id() == "222"


def test_naglowek_przekazuje_podmiot_wybrany_i_ma_stala_polityke_pionowa(qtbot):
    """Polityka `QSizePolicy.Policy.Fixed` w pionie jest zapadką na wadę,
    przez którą `PasekSrodowiska` puchł do ~270px na krótkich ekranach —
    patrz `tests/test_gui_pasek_srodowiska.py` i komentarz w klasie
    `NaglowekAplikacji`."""
    naglowek = powloka.NaglowekAplikacji(
        "Firma testowa", [("111", "Firma A"), ("222", "Firma B")]
    )
    qtbot.addWidget(naglowek)

    with qtbot.waitSignal(naglowek.podmiot_wybrany, timeout=1000) as blocker:
        naglowek.wybor_podmiotu._lista.setCurrentIndex(1)

    assert blocker.args == ["222"]
    assert naglowek.sizePolicy().verticalPolicy() == QSizePolicy.Policy.Fixed


# --------------------------------------------------------------------
# Część D — umowa powloka.py <-> styl.qss
# --------------------------------------------------------------------


def test_kazdy_stan_status_synchronizacji_ma_selektor_w_arkuszu():
    """MUTACJA, która by to złapała: usuń z `styl.qss` regułę
    `[stan="blad"]` — test ma spaść, bo `STAN_BLAD` przestaje mieć
    odpowiadający selektor. Zweryfikowane ręcznie (patrz raport)."""
    tresc = _SCIEZKA_QSS.read_text(encoding="utf-8")

    for stan in powloka.STANY:
        if stan == powloka.STAN_BEZCZYNNY:
            # STAN_BEZCZYNNY jest stanem DOMYŚLNYM — arkusz maluje go
            # regułą bazową `QLabel[rola="status"]` BEZ `[stan=...]`,
            # więc szukamy tej reguły bazowej, nie selektora ze stanem.
            assert 'QLabel[rola="status"]' in tresc, (
                "brak reguły bazowej QLabel[rola=\"status\"] dla STAN_BEZCZYNNY"
            )
            continue
        selektor = f'[rola="status"][stan="{stan}"]'
        assert selektor in tresc, f"arkusz nie ma reguły dla stanu {stan!r}: brak {selektor!r}"


def test_role_naglowka_i_podmiotu_istnieja_w_arkuszu():
    tresc = _SCIEZKA_QSS.read_text(encoding="utf-8")

    assert 'QWidget[rola="naglowek"]' in tresc
    assert 'QComboBox[rola="podmiot"]' in tresc


# --------------------------------------------------------------------
# Część E — integracja: zaległa odpowiedź nie wpada na przełączony ekran
# --------------------------------------------------------------------


def _cfg(tmp_path) -> Konfiguracja:
    from datetime import date

    dane = {
        "baza": {"migracja_przy_starcie": True},
        "harmonogram": {"system": "schtasks"},
        "firma": {
            "nazwa": "Testowa Firma",
            "nip": "1111111111",
            "forma_prawna": "jdg",
        },
        "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
        "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
        "sciezki": {"eksport": "eksport"},
        "ksef": {"srodowisko_domyslne": "test"},
        "podatki": {},
        "jpk": {},
    }
    return Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane)


@pytest.fixture
def watek_gotowy(qtbot, tmp_path, pomost_zadan):
    cfg = _cfg(tmp_path)
    watek = WatekBazy(cfg, tmp_path / "test.db")
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    yield cfg, watek
    watek.zatrzymaj()
    watek.wait()


def _wiersz_kpir(lp: int) -> WierszKpir:
    """Minimalny wiersz KPIR do testu integracyjnego — treść liczbowa i
    tekstowa jest bez znaczenia, liczy się wyłącznie LICZBA wierszy, jaka
    trafia do modelu ekranu Księga."""
    zero = Decimal("0")
    return WierszKpir(
        id=lp,
        lp=lp,
        miesiac="styczeń",
        zamkniety=False,
        data_zdarzenia="2026-01-01",
        kol3_nr_ksef=None,
        kol4_nr_dowodu=None,
        kol5_id_podatkowy_kraj=None,
        kol6_nazwa=None,
        kol7_adres=None,
        kol8_opis="wiersz testowy",
        kol9_wartosc_sprzedanych_towarow=zero,
        kol10_pozostale_przychody=zero,
        kol11_razem_przychod=zero,
        kol12_zakup_towarow=zero,
        kol13_koszty_uboczne_zakupu=zero,
        kol14_wynagrodzenia=zero,
        kol15_pozostale_wydatki=zero,
        kol16_razem_wydatki=zero,
        kol18_koszty_br=zero,
        kol19_uwagi=None,
        przychod_narastajaco=zero,
        koszty_narastajaco=zero,
    )


def _uspokoj_kolejke_ksiegi(qtbot, okno) -> None:
    """Czeka, aż PRAWDZIWY wątek bazy odpowie na zlecenia wysłane przez
    konstruktor `OknoGlowne`.

    Bez tego testy niżej mierzyłyby wyścig, nie regułę: konstruktor woła
    `_odswiez_dane`, więc w kolejce rewizji `_POL_KSIEGA` leży już
    pozycja, a odpowiedź na nią przychodzi asynchronicznie i tę pozycję
    zdejmuje. Test, który wstawia własne zlecenia na niedomkniętą
    kolejkę, raz przechodzi, a raz nie — i to nie z powodu kodu, który
    bada. Sięgnięcie po prywatne `_rewizje_w_locie` jest tu świadome:
    to jedyny sposób, żeby zaczekać na STAN, a nie na upływ czasu."""
    qtbot.waitUntil(
        lambda: not okno.kontekst_powloki._rewizje_w_locie.get(_POL_KSIEGA),
        timeout=5000,
    )


def test_zalegla_odpowiedz_ksiegi_nie_wpada_na_przelaczony_ekran(qtbot, watek_gotowy):
    """Test najważniejszy w tym pliku — dowód na to, że `OknoGlowne`
    faktycznie korzysta z `KontekstPowloki.przyjmij` przed wpisaniem
    wyniku na ekran. Bez kontroli pozytywnej test przechodziłby też
    wtedy, gdyby okno nie pokazywało niczego NIGDY — dlatego pierwsza
    część mierzy, że odpowiedź BEZ przełączenia podmiotu na ekran
    dochodzi.

    Ten test w pierwszej wersji SPADAŁ i miał rację: mechanizm rewizji
    trzymał wtedy `id_polecenia -> jedna rewizja`, a `_podmiot_zmieniony`
    (wołane synchronicznie z sygnału `podmiot_zmieniony`) zlecało to samo
    `_POL_KSIEGA` ponownie i nadpisywało wpis, zanim zaległa odpowiedź
    zdążyła wrócić. Naprawa — kolejka rewizji zamiast jednej liczby —
    siedzi w `gui/kontekst_powloki.py`, sekcja "Dlaczego KOLEJKA rewizji".

    Zlecenia są tu wysyłane przez ATRAPĘ zleceniodawcy, nie przez
    prawdziwy wątek: rewizja ma zostać zapamiętana, ale żadna prawdziwa
    odpowiedź nie ma prawa przyjść i zdjąć pozycji z kolejki w środku
    testu. Odpowiedzi podajemy ręcznie, w tej samej kolejności, w jakiej
    wypuściłby je wątek (FIFO)."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    okno = OknoGlowne(cfg, watek, stan)
    qtbot.addWidget(okno)
    _uspokoj_kolejke_ksiegi(qtbot, okno)

    atrapa = _AtrapaZleceniodawcy()

    # Kontrola pozytywna: zlecenie i odpowiedź w TEJ SAMEJ rewizji —
    # musi dojść na ekran, inaczej dalsza część nic by nie dowodziła.
    okno.kontekst_powloki.wyslij(atrapa, _POL_KSIEGA, lambda: None)
    okno._wynik_gotowy(_POL_KSIEGA, (_wiersz_kpir(1),))
    # `_ekran_ksiega` jest opcjonalny (okno buduje ekrany leniwie), więc
    # bez tej asercji `._model` na `None` daje `AttributeError` zamiast
    # zdania o tym, co się nie udało. Asercja jest tu po to, żeby
    # niezbudowany ekran meldował się jako niezbudowany ekran.
    assert okno._ekran_ksiega is not None, "ekran Księgi nie został zbudowany"
    assert okno._ekran_ksiega._model.rowCount() == 1, (
        "odpowiedź bieżącej rewizji nie trafiła na ekran — kontrola "
        "pozytywna nie przechodzi"
    )

    # Zlecenie, które będzie „w locie" w chwili przełączenia podmiotu.
    okno.kontekst_powloki.wyslij(atrapa, _POL_KSIEGA, lambda: None)

    # Przełączenie podbija rewizję — i jednocześnie, synchronicznie,
    # zleca `_POL_KSIEGA` PONOWNIE przez `_podmiot_zmieniony`. To jest ta
    # druga pozycja w kolejce, która w pierwszej wersji mechanizmu
    # nadpisywała pierwszą.
    okno.kontekst_powloki.przelacz_podmiot("0000000000")

    # Zaległa odpowiedź sprzed przełączenia — inna liczba wierszy, żeby
    # asercja mierzyła skutek, a nie brak wyjątku.
    okno._wynik_gotowy(_POL_KSIEGA, (_wiersz_kpir(1), _wiersz_kpir(2), _wiersz_kpir(3)))

    assert okno._ekran_ksiega is not None, "ekran Księgi nie został zbudowany"
    assert okno._ekran_ksiega._model.rowCount() == 1, (
        "zaległa odpowiedź sprzed przełączenia podmiotu wpadła na "
        "przełączony ekran — pokazuje cudzą księgę pod cudzą nazwą"
    )


def test_zalegly_blad_nie_pokazuje_okna_komunikatu(qtbot, watek_gotowy, monkeypatch):
    """Analogiczna zapadka dla `OknoGlowne._blad` — błąd zaległego
    zlecenia nie ma prawa pokazać okna komunikatu, bo wskazywałby palcem
    na podmiot, który z tą awarią nie ma nic wspólnego.

    Inscenizacja jak w teście wyżej i z tego samego powodu (patrz
    `_uspokoj_kolejke_ksiegi` i komentarze tam)."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    okno = OknoGlowne(cfg, watek, stan)
    qtbot.addWidget(okno)
    _uspokoj_kolejke_ksiegi(qtbot, okno)

    atrapa = _AtrapaZleceniodawcy()
    wywolania: list[tuple] = []
    monkeypatch.setattr(
        "eliczydlo.gui.okno_glowne.pokaz_blad_domenowy",
        lambda *args, **kwargs: wywolania.append(args),
    )

    # Kontrola pozytywna: błąd w bieżącej rewizji MUSI pokazać okno.
    okno.kontekst_powloki.wyslij(atrapa, _POL_KSIEGA, lambda: None)
    okno._blad(_POL_KSIEGA, ValueError("błąd testowy — bieżąca rewizja"))
    assert len(wywolania) == 1, "błąd bieżącej rewizji nie pokazał okna komunikatu"

    okno.kontekst_powloki.wyslij(atrapa, _POL_KSIEGA, lambda: None)
    okno.kontekst_powloki.przelacz_podmiot("0000000000")
    okno._blad(_POL_KSIEGA, ValueError("błąd testowy — zaległa rewizja"))

    assert len(wywolania) == 1, (
        "zaległy błąd sprzed przełączenia podmiotu pokazał drugie okno "
        "komunikatu — miał zostać wyciszony przez kontekst_powloki.przyjmij()"
    )


def test_blad_pulpitu_pokazuje_stan_bledu_na_ekranie(qtbot, watek_gotowy, monkeypatch):
    """: błąd
    zlecenia `_POL_PULPIT` musi trafić na `EkranPulpit.pokaz_blad`, nie
    tylko do modalnego okna komunikatu. Bez tego wołania Pulpit zostaje
    po zamknięciu okna z treścią sprzed błędu (albo pustą, przy
    pierwszym otwarciu) — nie do odróżnienia od „sprawdzone, zero
    zaległości"."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    okno = OknoGlowne(cfg, watek, stan)
    qtbot.addWidget(okno)
    _uspokoj_kolejke_ksiegi(qtbot, okno)
    # Ten sam powód co `_uspokoj_kolejke_ksiegi`, dla `_POL_PULPIT`: bez
    # tego zlecenie prawdziwe (wysłane przez konstruktor) i zlecenie
    # testowe niżej mieszałyby się na jednej kolejce rewizji.
    qtbot.waitUntil(
        lambda: not okno.kontekst_powloki._rewizje_w_locie.get(_POL_PULPIT),
        timeout=5000,
    )

    monkeypatch.setattr(
        "eliczydlo.gui.okno_glowne.pokaz_blad_domenowy",
        lambda *args, **kwargs: None,
    )

    atrapa = _AtrapaZleceniodawcy()
    okno.kontekst_powloki.wyslij(atrapa, _POL_PULPIT, lambda: None)
    okno._blad(_POL_PULPIT, ValueError("błąd testowy pulpitu"))

    assert "NIE WIADOMO" in okno._ekran_pulpit._etykieta_remanent.text()


def test_blad_ksiegi_pokazuje_stan_bledu_na_ekranie(qtbot, watek_gotowy, monkeypatch):
    """Bliźniak testu wyżej dla KPiR. `EkranKsiega` ma `pokaz_blad`, ale samo jego
    istnienie nic nie daje, dopóki `OknoGlowne._blad` go nie woła — a to
    okno jest jedynym miejscem, z którego ten ekran w ogóle jest sterowany.

    Bez tej gałęzi nieudany odczyt księgi zostawiał tabelę sprzed błędu
    albo pustą — nie do odróżnienia od roku bez wpisów, czyli od obrazu
    zerowego przychodu."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    okno = OknoGlowne(cfg, watek, stan)
    qtbot.addWidget(okno)
    _uspokoj_kolejke_ksiegi(qtbot, okno)

    monkeypatch.setattr(
        "eliczydlo.gui.okno_glowne.pokaz_blad_domenowy",
        lambda *args, **kwargs: None,
    )

    atrapa = _AtrapaZleceniodawcy()
    okno.kontekst_powloki.wyslij(atrapa, _POL_KSIEGA, lambda: None)
    okno._blad(_POL_KSIEGA, ValueError("błąd testowy księgi"))

    assert okno._ekran_ksiega is not None, "ekran Księgi nie został zbudowany"
    assert "NIE WIADOMO" in okno._ekran_ksiega._etykieta_stan.text()
    assert okno._ekran_ksiega._model.rowCount() == 0


# --------------------------------------------------------------------
# Część F — słownik układu (ikony, stany, role przycisków)
#
# Te zapadki pilnują UMÓW MIĘDZY PLIKAMI, których żaden test funkcjonalny
# nie dotyka, bo każda z nich psuje się CICHO: zła nazwa ikony daje pustą
# bitmapę, brakujący selektor stanu daje pigułkę w kolorze domyślnym,
# rozjazd nawigacji ze stosem daje kliknięcie prowadzące na inny ekran.
# Wszystkie trzy przechodzą przez testy funkcjonalne bez mrugnięcia.
# --------------------------------------------------------------------


def test_kazdy_stan_kroku_ma_selektor_pigulki_i_wezla_w_arkuszu():
    """MUTACJA: usuń z `styl.qss` regułę
    `QLabel[rola="pigulka-tekst"][stan="zablokowane"]` — test spada, bo
    `STAN_ZABLOKOWANE` przestaje mieć swój kolor i pigułka „Zablokowane"
    zaczyna wyglądać dokładnie jak „Oczekuje".

    `STAN_OCZEKUJE` i `STAN_NIEZNANY` są w arkuszu wypisane jawnie (a nie
    zostawione regule bazowej), bo oba znaczą co innego dla człowieka —
    „sprawdzone, jeszcze nie czas" kontra „nie wiadomo" — i przyszła
    zmiana koloru jednego z nich nie ma prawa po cichu zmienić drugiego."""
    tresc = _SCIEZKA_QSS.read_text(encoding="utf-8")

    brakujace = []
    for stan in powloka.STANY_KROKU:
        for rola in ("pigulka", "pigulka-tekst"):
            selektor = f'[rola="{rola}"][stan="{stan}"]'
            if selektor not in tresc:
                brakujace.append(selektor)

    assert not brakujace, f"styl.qss nie ma reguł dla stanów kroku: {brakujace}"


def test_kazdy_wyglad_kroku_wskazuje_istniejaca_ikone_i_token_koloru():
    """`WYGLAD_KROKU` trzyma razem ikonę, kolor i napis. Nazwa ikony jest
    zwykłym stringiem, więc literówka nie jest błędem składni — daje
    pustą, przezroczystą bitmapę i nic więcej. MUTACJA: zmień w
    `WYGLAD_KROKU` `"sukces"` na `"sukcess"` — test spada."""
    from eliczydlo.gui import ikony, styl

    znane_ikony = set(ikony.nazwy())
    znane_kolory = set(styl.tokeny().values())

    for stan, (nazwa_ikony, kolor, napis) in powloka.WYGLAD_KROKU.items():
        assert stan in powloka.STANY_KROKU, f"{stan!r} spoza STANY_KROKU"
        assert nazwa_ikony in znane_ikony, (
            f"stan {stan!r} wskazuje nieistniejącą ikonę {nazwa_ikony!r}"
        )
        assert kolor in znane_kolory, (
            f"stan {stan!r} ma kolor {kolor!r} spoza tokenów styl.py"
        )
        assert napis.strip(), f"stan {stan!r} ma pusty napis"


def test_kazda_ikona_nawigacji_i_kroku_istnieje():
    """Nazwy ikon w `okno_glowne._GRUPY` i `screens.pulpit.KROKI` też są
    stringami — ta sama cicha usterka co wyżej, tylko w innym pliku."""
    from eliczydlo.gui import ikony
    from eliczydlo.gui.okno_glowne import _GRUPY, _GRUPY_DOLNE
    from eliczydlo.gui.screens.pulpit import KROKI

    znane = set(ikony.nazwy())
    nieznane = []
    for grupa in _GRUPY + _GRUPY_DOLNE:
        if grupa.ikona not in znane:
            nieznane.append(f"{grupa.etykieta}: {grupa.ikona}")
        for pozycja in grupa.dzieci:
            if pozycja.ikona not in znane:
                nieznane.append(f"{pozycja.etykieta}: {pozycja.ikona}")
    for _numer, _klucz, etykieta, nazwa_ikony in KROKI:
        if nazwa_ikony not in znane:
            nieznane.append(f"krok {etykieta}: {nazwa_ikony}")

    assert not nieznane, f"nawigacja/kroki wskazują nieistniejące ikony: {nieznane}"


def test_nawigacja_boczna_zachowuje_kontrakt_qlistwidget(qtbot):
    """`NawigacjaBoczna` zastąpiła `QListWidget`, ale `scripts/zrzuty_gui.py`
    i `tests/test_gui_pasek_srodowiska.py` nadal wołają `count`,
    `item(i).text` i `setCurrentRow(i)`. To jest zapadka na ten
    kontrakt — bez niej przebudowa nawigacji psuje skrypt zrzutów, o czym
    dowiedzielibyśmy się dopiero przy następnym zrzucie."""
    nawigacja = powloka.NawigacjaBoczna(
        [("Pulpit", "pulpit", []), ("Grupa", "bank", [("A", "bank"), ("B", "bank")])],
        [("Dół", "centrum", [("C", "centrum")])],
    )
    qtbot.addWidget(nawigacja)

    # Liczone są LIŚCIE (ekrany), nie wiersze widoczne w drzewie: „Grupa"
    # i „Dół" są gałęziami i ekranami nie są.
    assert nawigacja.count() == 4
    # `item` zwraca `PozycjaNawigacji | None` — i to jest częścią jego
    # kontraktu, bo tuż niżej ten sam test sprawdza, że numer spoza
    # zakresu oddaje `None`. Pętla z asercją zamiast wyrażenia listowego
    # rozróżnia więc dwie porażki, które inaczej wyglądałyby tak samo:
    # „nie ma pozycji o tym numerze" i „pozycja ma inną etykietę".
    etykiety = []
    for numer in range(4):
        pozycja = nawigacja.item(numer)
        assert pozycja is not None, f"brak pozycji nawigacji o numerze {numer}"
        etykiety.append(pozycja.text())
    assert etykiety == ["Pulpit", "A", "B", "C"]
    assert nawigacja.item(99) is None

    with qtbot.waitSignal(nawigacja.currentRowChanged, timeout=1000) as blocker:
        nawigacja.setCurrentRow(2)
    assert blocker.args == [2]
    assert nawigacja.currentRow() == 2

    # Przejście do drzewa dolnego kasuje zaznaczenie w górnym — inaczej
    # świeciłyby dwie pozycje naraz, a widoczny jest tylko jeden ekran.
    nawigacja.setCurrentRow(3)
    assert nawigacja.currentRow() == 3
    assert not nawigacja._gorne.selectedItems()
    assert nawigacja._dolne.selectedItems()


def test_galaz_grupy_nie_da_sie_zaznaczyc(qtbot):
    """Gałąź z dziećmi nie jest ekranem. Gdyby dała się zaznaczyć,
    `currentRowChanged` nie miałby co wyemitować i okno zostałoby z
    podświetloną pozycją, która niczego nie pokazuje."""
    nawigacja = powloka.NawigacjaBoczna(
        [("Grupa", "bank", [("A", "bank")])],
    )
    qtbot.addWidget(nawigacja)

    galaz = nawigacja._gorne.topLevelItem(0)
    assert galaz is not None, "drzewo nawigacji nie ma gałęzi najwyższego poziomu"
    assert not (galaz.flags() & Qt.ItemFlag.ItemIsSelectable), (
        "gałąź grupy da się zaznaczyć — kliknięcie zostawi okno bez ekranu"
    )


def test_pigulka_stanu_niesie_stan_do_arkusza_i_do_tekstu(qtbot):
    """Pigułka obiecuje kolor właściwością `stan`; sprawdzamy, że
    właściwość faktycznie ląduje na OBU widżetach (tle i napisie), bo
    arkusz koloruje je osobnymi regułami."""
    pigulka = powloka.PigulkaStanu()
    qtbot.addWidget(pigulka)

    pigulka.ustaw(powloka.STAN_ZABLOKOWANE, "KSeF PRODUKCJA")

    assert pigulka.stan() == powloka.STAN_ZABLOKOWANE
    assert pigulka.property("stan") == powloka.STAN_ZABLOKOWANE
    assert pigulka._tekst.property("stan") == powloka.STAN_ZABLOKOWANE
    assert pigulka.tekst() == "KSeF PRODUKCJA"

    # Bez tekstu pigułka bierze napis domyślny dla stanu — żeby nie dało
    # się dostać pustej, kolorowej plamki bez znaczenia.
    pigulka.ustaw(powloka.STAN_ZAKONCZONO)
    assert pigulka.tekst() == powloka.WYGLAD_KROKU[powloka.STAN_ZAKONCZONO][2]


# --------------------------------------------------------------------
# Część G — menu pod awatarem i pasek stanu
#
# Dwa ostatnie elementy powłoki z,
# których wcześniej nie było. Trzeci wymieniony tam element — panel
# powiadomień — świadomie nie powstaje i dlatego nie ma tu ani jednego
# testu: nie ma czego badać, a test na nieistnienie dzwonka byłby
# zapadką na czyjąś przyszłą decyzję, nie na regresję.
# --------------------------------------------------------------------


@pytest.mark.parametrize(
    "nazwa, oczekiwane",
    [
        ("Marek Nowak", "MN"),
        # Jeden człon daje JEDNĄ literę — i to jest poprawna odpowiedź, nie
        # połowa odpowiedzi. Podział po kropce dałby tu „KE", czyli
        # inicjały z końcówki domeny (patrz docstring `inicjaly`).
        ("Kowalski.example", "K"),
        # Trzeci człon jest odcinany: awatar ma 36 px, nie zmieści trzech
        # liter przy `ROZMIAR_DROBNY`.
        ("Jan Maria Kowalski", "JM"),
        ("  Anna   Nowak  ", "AN"),
        # Nazwa bez ani jednej litery — awatar mówi „nie wiem", zamiast
        # pokazać cyfrę albo znak interpunkcyjny jako inicjał.
        ("", powloka.INICJALY_NIEZNANE),
        ("   ", powloka.INICJALY_NIEZNANE),
        ("2026 /", powloka.INICJALY_NIEZNANE),
    ],
)
def test_inicjaly_z_nazwy(nazwa, oczekiwane):
    assert powloka.inicjaly(nazwa) == oczekiwane


_POZYCJE_TESTOWE: tuple[tuple[str, str] | None, ...] = (
    ("pierwszy", "Pierwszy"),
    ("drugi", "Drugi"),
    None,
    ("trzeci", "Trzeci"),
)


def test_menu_uzytkownika_zna_swoje_klucze_i_pomija_separator(qtbot):
    menu = powloka.MenuUzytkownika("Jan Kowalski", _POZYCJE_TESTOWE)
    qtbot.addWidget(menu)

    assert menu.klucze() == ("pierwszy", "drugi", "trzeci")
    # Separator jest w menu, ale nie jest pozycją — gdyby wpadł do
    # `klucze`, asercja w `okno_glowne` szukałaby dla niego ekranu.
    assert sum(1 for a in menu.menu().actions() if a.isSeparator()) == 1


def test_kazda_pozycja_menu_emituje_SWOJ_klucz(qtbot):
    """MUTACJA, która by to złapała: zamiana `partial(self._wybrano,
    klucz)` na `lambda *_: self._wybrano(klucz)` — pętla domyka się po
    zmiennej, więc WSZYSTKIE trzy akcje zaczynają emitować `"trzeci"`.
    Test wywołujący tylko jedną akcję (przypadkiem ostatnią) przechodzi
    mimo tego błędu; dlatego wywoływane są wszystkie."""
    menu = powloka.MenuUzytkownika("Jan Kowalski", _POZYCJE_TESTOWE)
    qtbot.addWidget(menu)

    zebrane: list[str] = []
    menu.pozycja_wybrana.connect(zebrane.append)

    for akcja in menu.menu().actions():
        if not akcja.isSeparator():
            akcja.trigger()

    assert zebrane == ["pierwszy", "drugi", "trzeci"]


def test_ustaw_pozycje_wymienia_menu_zamiast_dokladac(qtbot):
    """`OknoGlowne` woła `ustaw_pozycje` po zbudowaniu nagłówka, więc
    metoda musi być idempotentna — inaczej drugie wywołanie (np. po
    przebudowie nawigacji) dałoby menu z podwojonymi pozycjami i dwiema
    akcjami emitującymi ten sam klucz."""
    menu = powloka.MenuUzytkownika("Jan Kowalski", _POZYCJE_TESTOWE)
    qtbot.addWidget(menu)

    menu.ustaw_pozycje((("jedyny", "Jedyny"),))

    assert menu.klucze() == ("jedyny",)
    assert [a.text() for a in menu.menu().actions()] == ["Jedyny"]


def test_awatar_pokazuje_inicjaly_a_pelna_nazwe_w_podpowiedzi(qtbot):
    menu = powloka.MenuUzytkownika("", _POZYCJE_TESTOWE)
    qtbot.addWidget(menu)

    menu.ustaw_osobe("Marek Nowak")

    assert menu.text() == "MN"
    # Pełna nazwa MUSI być gdzieś dostępna — inicjały same w sobie nie
    # mówią, czyj to program, a to jest jedyne miejsce w pasku, gdzie
    # nazwisko właściciela w ogóle pada.
    assert menu.toolTip() == "Marek Nowak"
    assert menu.accessibleName() == "Marek Nowak"


def test_stopka_rozroznia_trzy_stany_i_formatuje_chwile(qtbot):
    """Trzy stany, nie dwa: „jeszcze nie wiadomo" i „odczyt się nie
    powiódł" muszą być odróżnialne od siebie NAWZAJEM i od daty. Gdyby
    stopka po błędzie zostawała na dacie ostatniego udanego odczytu,
    twierdziłaby, że pokazane dane są z tamtej chwili — a nie są."""
    stopka = powloka.StopkaOkna()
    qtbot.addWidget(stopka)

    # Stan startowy: nic jeszcze nie wróciło z wątku bazy.
    assert stopka.stan() == powloka.STAN_NIEZNANY
    assert stopka.tekst() == powloka.STOPKA_WCZYTYWANIE

    # 07:45 UTC w sierpniowym lecie to 09:45 czasu polskiego (+2 h).
    stopka.wczytano(datetime(2026, 9, 8, 7, 45, tzinfo=UTC))
    assert stopka.stan() == powloka.STAN_ZAKONCZONO
    assert stopka.tekst() == "Dane na dzień 08.09.2026, 09:45"
    assert stopka._tekst.property("stan") == powloka.STAN_ZAKONCZONO

    stopka.nie_udalo_sie()
    assert stopka.stan() == powloka.STAN_ZABLOKOWANE
    assert stopka.tekst() == powloka.STOPKA_BLAD
    assert stopka._tekst.property("stan") == powloka.STAN_ZABLOKOWANE

    stopka.wczytywanie()
    assert stopka.stan() == powloka.STAN_NIEZNANY


def test_role_awatara_i_stopki_istnieja_w_arkuszu():
    """MUTACJA, która by to złapała: usuń z `styl.qss` regułę
    `QToolButton[rola="awatar"]` — awatar przestaje być kółkiem i staje
    się zwykłym przyciskiem z ramką, czego żaden test funkcjonalny nie
    zauważy."""
    tresc = _SCIEZKA_QSS.read_text(encoding="utf-8")

    assert 'QToolButton[rola="awatar"]' in tresc
    assert 'QWidget[rola="stopka"]' in tresc
    assert 'QLabel[rola="stopka-pole"]' in tresc
    # Stan błędu jest JEDYNYM stanem stopki z własnym kolorem —
    # `nieznany` i `zakonczono` biorą regułę bazową, i tak ma zostać
    # (patrz komentarz przy tej sekcji w arkuszu).
    assert f'[rola="stopka-pole"][stan="{powloka.STAN_ZABLOKOWANE}"]' in tresc


def _okno_po_pierwszym_odczycie(qtbot, pomost_zadan, watek_gotowy):
    """PRAWDZIWE `OknoGlowne` na PRAWDZIWYM `WatekBazy`, po powrocie obu
    zleceń konstruktora. Nazwane oczekiwanie zamiast `waitUntil` na
    prywatnej kolejce rewizji, bo tu badamy skutek KONKRETNEGO handlera
    (`_POL_PULPIT` -> stopka), a nie samo uspokojenie kolejki."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    with pomost_zadan.czekaj_na(qtbot, _POL_PULPIT, _POL_KSIEGA):
        okno = OknoGlowne(cfg, watek, stan)
        qtbot.addWidget(okno)
    return okno


def test_stopka_datuje_czasem_polskim_jak_historia(qtbot):
    """Historia pokazuje czas polski (`czas_w_polsce`), więc stopka też. Chwila ze strefą UTC:
    w zimie 11:00 UTC to 12:00 (+1 h), a w lecie 07:45 UTC to 09:45 (+2 h). Stara stopka
    pokazywała godzinę strefy systemu, więc na serwerze z UTC była o godzinę za wczesna."""
    stopka = powloka.StopkaOkna()
    qtbot.addWidget(stopka)

    stopka.wczytano(datetime(2026, 1, 15, 11, 0, tzinfo=UTC))
    assert stopka.tekst() == "Dane na dzień 15.01.2026, 12:00"

    stopka.wczytano(datetime(2026, 9, 8, 7, 45, tzinfo=UTC))
    assert stopka.tekst() == "Dane na dzień 08.09.2026, 09:45"


def test_stopka_bez_chwili_datuje_teraz_w_czasie_polskim(qtbot, monkeypatch):
    """Okno lokalne woła `wczytano()` bez chwili, czyli „teraz”. Zegar UTC 15.01.2026 11:00
    to 12:00 czasu polskiego, niezależnie od strefy maszyny. Zegar podstawiony w `powloka`."""
    chwila_utc = datetime(2026, 1, 15, 11, 0, tzinfo=UTC)

    class _StalyZegar(datetime):
        @classmethod
        def now(cls, tz=None):
            # Jak prawdziwe `datetime.now`: bez strefy chwila naiwna, ze strefą chwila w tej strefie.
            if tz is None:
                return chwila_utc.replace(tzinfo=None)
            return chwila_utc.astimezone(tz)

    monkeypatch.setattr(powloka, "datetime", _StalyZegar)
    stopka = powloka.StopkaOkna()
    qtbot.addWidget(stopka)

    stopka.wczytano()
    assert stopka.tekst() == "Dane na dzień 15.01.2026, 12:00"


def test_udany_odczyt_pulpitu_datuje_stopke(qtbot, watek_gotowy, pomost_zadan):
    """Zapadka na WPIĘCIE, nie na sam komponent: `StopkaOkna` może mieć
    komplet zielonych testów jednostkowych i mimo to nigdy nie dostać
    daty, jeżeli `OknoGlowne._wynik_gotowy` jej nie zawoła. Bez tego
    testu pasek na dole okna pokazywałby „Dane: wczytywanie…" przez cały
    czas działania programu."""
    okno = _okno_po_pierwszym_odczycie(qtbot, pomost_zadan, watek_gotowy)

    assert okno._stopka.stan() == powloka.STAN_ZAKONCZONO
    assert okno._stopka.tekst().startswith("Dane na dzień ")


def test_nieudany_odczyt_pulpitu_oznacza_stopke_jako_nieaktualna(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Druga połowa tej samej umowy: po błędzie stopka NIE MA prawa
    zostać na dacie z udanego odczytu sprzed błędu, bo ta data mówiłaby o
    danych, których okno już nie pokazuje."""
    okno = _okno_po_pierwszym_odczycie(qtbot, pomost_zadan, watek_gotowy)
    assert okno._stopka.stan() == powloka.STAN_ZAKONCZONO, "kontrola pozytywna"

    monkeypatch.setattr(
        "eliczydlo.gui.okno_glowne.pokaz_blad_domenowy",
        lambda *args, **kwargs: None,
    )

    atrapa = _AtrapaZleceniodawcy()
    okno.kontekst_powloki.wyslij(atrapa, _POL_PULPIT, lambda: None)
    okno._blad(_POL_PULPIT, ValueError("błąd testowy pulpitu"))

    assert okno._stopka.stan() == powloka.STAN_ZABLOKOWANE
    assert okno._stopka.tekst() == powloka.STOPKA_BLAD


def test_odswiezenie_cofa_stopke_do_wczytywania(qtbot, watek_gotowy, pomost_zadan):
    """Przy zmianie roku i przy przełączeniu podmiotu data zostawiona na
    ekranie opisywałaby ZESTAW DANYCH, którego okno już nie pokazuje —
    dlatego `_odswiez_dane` cofa stopkę, zamiast zostawić ją do czasu
    powrotu nowego odczytu."""
    okno = _okno_po_pierwszym_odczycie(qtbot, pomost_zadan, watek_gotowy)
    assert okno._stopka.stan() == powloka.STAN_ZAKONCZONO, "kontrola pozytywna"

    with pomost_zadan.czekaj_na(qtbot, _POL_PULPIT, _POL_KSIEGA):
        okno._odswiez_dane()
        # Zmierzone NATYCHMIAST po zleceniu, jeszcze przed powrotem
        # wątku: to jest jedyna chwila, w której ta reguła w ogóle jest
        # widoczna.
        assert okno._stopka.stan() == powloka.STAN_NIEZNANY
        assert okno._stopka.tekst() == powloka.STOPKA_WCZYTYWANIE

    assert okno._stopka.stan() == powloka.STAN_ZAKONCZONO


def test_kazda_pozycja_menu_pod_awatarem_przelacza_na_istniejacy_ekran(
    qtbot, watek_gotowy, pomost_zadan
):
    """Umowa `_MENU_UZYTKOWNIKA` <-> `_GRUPY`. Asercja w konstruktorze
    `OknoGlowne` sprawdza samo ISTNIENIE klucza; ten test idzie dalej i
    mierzy, że kliknięcie faktycznie przestawia stos ekranów — czyli że
    sygnał jest podpięty, a nie tylko menu zbudowane."""
    okno = _okno_po_pierwszym_odczycie(qtbot, pomost_zadan, watek_gotowy)

    for klucz in okno._naglowek.menu_uzytkownika.klucze():
        if klucz in (okno_glowne._KLUCZ_O_PROGRAMIE, okno_glowne._KLUCZ_AKTUALIZACJA):
            continue
        okno._naglowek.menu_uzytkownika.pozycja_wybrana.emit(klucz)
        assert okno._stos_ekranow.currentIndex() == okno._numer_ekranu[klucz], (
            f"pozycja menu {klucz!r} nie przełączyła stosu ekranów"
        )


def test_o_programie_otwiera_jedno_okno_z_faktami(
    qtbot, watek_gotowy, pomost_zadan, zapadka_okien_bledu
):
    """„O programie" jest jedyną pozycją menu, która NIE jest ekranem —
    i dlatego jedyną, którą asercja w konstruktorze musi pomijać. Test
    pilnuje, że pomijanie nie zamieniło jej w pozycję, która nie robi nic.

    Treść mierzona na dwóch faktach, których nie da się wpisać z
    pamięci: wersji pakietu i NIP-u z konfiguracji testowej."""
    okno = _okno_po_pierwszym_odczycie(qtbot, pomost_zadan, watek_gotowy)
    przed = len(zapadka_okien_bledu.statyczne)

    okno._naglowek.menu_uzytkownika.pozycja_wybrana.emit(
        okno_glowne._KLUCZ_O_PROGRAMIE
    )

    nowe = zapadka_okien_bledu.statyczne[przed:]
    assert len(nowe) == 1, 'pozycja „O programie…" nie otworzyła okna'
    assert nowe[0].metoda == "about"
    assert __version__ in nowe[0].tekst
    assert "1111111111" in nowe[0].tekst
    # Zdanie o braku kont jest jedynym miejscem, w którym program prostuje
    # to, co obiecuje kształt awatara.
    assert "jednostanowiskowy" in nowe[0].tekst


def test_awatar_bierze_osobe_z_konfiguracji_a_nie_nazwe_firmy(
    qtbot, watek_gotowy, pomost_zadan
):
    """Konfiguracja testowa ma firmę „Testowa Firma" i podatnika „Jan
    Testowy". Inicjały MUSZĄ być z podatnika — inaczej awatar
    powtarzałby markę, która stoi w tym samym pasku pięć centymetrów
    obok."""
    okno = _okno_po_pierwszym_odczycie(qtbot, pomost_zadan, watek_gotowy)

    assert okno._naglowek.menu_uzytkownika.text() == "JT"
    assert okno._naglowek.menu_uzytkownika.toolTip() == "Jan Testowy"


def test_osoba_z_konfiguracji_bez_sekcji_podatnik_spada_na_nazwe_firmy(tmp_path):
    """Brak sekcji `podatnik` nie ma prawa zostawić pustego kółka —
    przy jednoosobowej działalności inicjały z nazwy firmy są
    przybliżeniem, nie zmyśleniem."""
    cfg = _cfg(tmp_path)
    cfg.dane_surowe.pop("podatnik")

    assert okno_glowne._osoba_z_konfiguracji(cfg, "Testowa Firma") == "Testowa Firma"


def test_cta_pustej_ksiegi_przelacza_okno_na_dokumenty(
    qtbot, watek_gotowy, pomost_zadan
):
    """Zapadka na WPIĘCIE, nie na sam sygnał.

    `EkranKsiega.krok_wybrany` ma własny test na poziomie ekranu
    (`test_gui_ksiega.test_przycisk_pierwszego_kroku_emituje_krok_wybrany
    _dokumenty`), ale sygnał bez odbiorcy to przycisk, który nic nie
    robi — a wygląda dokładnie tak samo jak działający. Bez linii
    `connect` CTA pustej księgi byłby no-opem.

    MUTACJA: usuń `self._ekran_ksiega.krok_wybrany.connect(self.
    _pokaz_ekran)` z `okno_glowne.py` — test spada, bo nawigacja zostaje
    na Księdze.
    """
    okno = _okno_po_pierwszym_odczycie(qtbot, pomost_zadan, watek_gotowy)
    assert okno._ekran_ksiega is not None, "ekran Księgi nie został zbudowany"

    # Księga PUSTA — to jest stan, w którym CTA w ogóle się pokazuje.
    okno._ekran_ksiega.ustaw_wiersze(2026, ())

    numer_ksiegi = okno._numer_ekranu["ksiega"]
    numer_dokumentow = okno._numer_ekranu["dokumenty"]
    assert numer_ksiegi != numer_dokumentow, (
        "test przestał cokolwiek mierzyć — oba klucze prowadzą na ten sam "
        "ekran, więc przełączenie byłoby nierozróżnialne od jego braku"
    )

    okno._nawigacja.setCurrentRow(numer_ksiegi)
    assert okno._nawigacja.currentRow() == numer_ksiegi

    okno._ekran_ksiega._przycisk_pierwszy_krok.click()

    assert okno._nawigacja.currentRow() == numer_dokumentow, (
        "kliknięcie „Przejdź do pierwszego kroku” nie przełączyło okna — "
        "sygnał `krok_wybrany` nie ma odbiorcy w `okno_glowne.py`"
    )


def test_panel_szczegolow_pokazuje_dane_z_zewnatrz_jako_zwykly_tekst(qtbot):
    """Nazwa kontrahenta z KSeF z znacznikami w treści ma być pokazana tak jak w bazie.
    `text()` zwraca napis niezależnie od formatu, więc sprawdzamy format wartości.
    Bez `setTextFormat(PlainText)` `QLabel` ma `AutoText`, a ten zgadłby HTML.
    """
    from PySide6.QtCore import Qt

    panel = powloka.PanelSzczegolow()
    qtbot.addWidget(panel)
    panel.ustaw([("Kontrahent", "ACME <br> 12 34 <span style='x'>")])

    _etykieta, wartosc = panel._wiersze[0]
    assert wartosc.text() == "ACME <br> 12 34 <span style='x'>"
    assert wartosc.textFormat() == Qt.TextFormat.PlainText


#: Pierwszy miesiąc działalności z `_cfg` (14.07.2026). Okres wcześniejszy to odmowa sprzed działalności.
OKRES_PODSUMOWANIA = "2026-07"


def _zasiej_podsumowanie(sciezka_bazy) -> None:
    """Wpis KPiR za miesiąc podsumowania, zanim okno wystartuje, jak w teście ekranu Podsumowania."""
    conn = db.polacz(sciezka_bazy)
    try:
        db.migruj(conn)
        zasiej_zbieg_tytulow(conn)
        oznacz_podmiot(conn)
        _wpis(conn, okres=OKRES_PODSUMOWANIA, przychod="1000.00")
        conn.commit()
    finally:
        conn.close()


def test_podsumowanie_i_kontrahenci_czytaja_stan_przy_wejsciu(
    qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch
):
    """Wejście na Podsumowanie miesiąca czyta podsumowanie od nowa, gdy coś jest pokazane, a wejście na Kontrahentów
    odświeża listę. Bez tego zapis zrobiony na innym ekranie zostaje niewidoczny do czasu ręcznego odświeżenia.
    Przed poprawką oba liczniki zostają na 1 i 0: przejście nie zleca żadnego odczytu.

    Okres z pierwszego miesiąca działalności, bo wcześniejszy odrzuca usługa (`KonfiguracjaError`). Odmowa idzie
    przez `blad`, którego `czekaj_na` nie czeka, więc test wisiałby do limitu czasu."""
    _zasiej_podsumowanie(tmp_path / "test.db")
    okno = _okno_po_pierwszym_odczycie(qtbot, pomost_zadan, watek_gotowy)
    ekran = okno._ekran_podsumowanie_miesiaca
    assert ekran is not None, "Podsumowanie istnieje tylko dla JDG, a konfiguracja testowa jest JDG"
    liczniki = {"podsumowanie": 0, "kontrahenci": 0}

    oryginalne_podsumowanie = polecenia.pobierz_podsumowanie

    def podsumowanie_liczone(*args, **kwargs):
        liczniki["podsumowanie"] += 1
        return oryginalne_podsumowanie(*args, **kwargs)

    monkeypatch.setattr(polecenia, "pobierz_podsumowanie", podsumowanie_liczone)
    oryginalny_odswiez = okno._ekran_kontrahenci.odswiez

    def kontrahenci_liczone():
        liczniki["kontrahenci"] += 1
        oryginalny_odswiez()

    monkeypatch.setattr(okno._ekran_kontrahenci, "odswiez", kontrahenci_liczone)

    ekran._pole_okres.setText(OKRES_PODSUMOWANIA)
    with pomost_zadan.czekaj_na(qtbot, ekran_podsumowania._POL_DANE, timeout=5000):
        ekran._przycisk_pokaz.click()
    assert liczniki["podsumowanie"] == 1

    okno._przelacz_ekran_nawigacji(okno._stos_ekranow.indexOf(okno._ekran_pulpit))
    with pomost_zadan.czekaj_na(qtbot, ekran_podsumowania._POL_DANE, timeout=5000):
        okno._przelacz_ekran_nawigacji(okno._stos_ekranow.indexOf(ekran))
    assert liczniki["podsumowanie"] == 2, "powrót na Podsumowanie ma przeczytać podsumowanie od nowa"

    okno._przelacz_ekran_nawigacji(okno._stos_ekranow.indexOf(okno._ekran_kontrahenci))
    assert liczniki["kontrahenci"] == 1, "wejście na Kontrahentów ma odświeżyć listę raz"
    assert liczniki["podsumowanie"] == 2


def test_kroki_i_przycisk_pustego_stanu_pulpitu_przelaczaja_okno(
    qtbot, watek_gotowy, pomost_zadan
):
    """Siedem kroków procesu na Pulpicie i przycisk „Przejdź do pierwszego kroku” w pustym stanie mają zmieniać ekran.

    Połączenia są w `screens/pulpit.py` (`krok.klikniety`, `_przycisk_pierwszy_krok`) i w `okno_glowne.py`
    (`_ekran_pulpit.krok_wybrany` -> `_pokaz_ekran`). Bez tego testu odłączenie któregokolwiek sygnału zostawia
    przycisk, który nic nie robi.

    MUTACJA: usuń `self._ekran_pulpit.krok_wybrany.connect(self._pokaz_ekran)` z `okno_glowne.py` — test spada,
    bo nawigacja zostaje na Pulpicie.
    """
    okno = _okno_po_pierwszym_odczycie(qtbot, pomost_zadan, watek_gotowy)
    ekran = okno._ekran_pulpit
    numer_pulpitu = okno._numer_ekranu["pulpit"]
    numer_banku = okno._numer_ekranu["bank"]
    numer_dokumentow = okno._numer_ekranu["dokumenty"]
    assert len({numer_pulpitu, numer_banku, numer_dokumentow}) == 3, (
        "test przestał cokolwiek mierzyć — kroki prowadzą na ten sam ekran co Pulpit"
    )

    okno._nawigacja.setCurrentRow(numer_pulpitu)
    qtbot.mouseClick(ekran._kroki["bank"], Qt.MouseButton.LeftButton)
    assert okno._nawigacja.currentRow() == numer_banku, (
        "klik w krok „Bank” nie przełączył okna — `KrokProcesu.klikniety` nie ma odbiorcy"
    )

    okno._nawigacja.setCurrentRow(numer_pulpitu)
    ekran._przycisk_pierwszy_krok.click()
    assert okno._nawigacja.currentRow() == numer_dokumentow, (
        "przycisk pierwszego kroku na Pulpicie nie przełączył okna"
    )
