"""Preferencje GUI trwałe między uruchomieniami — rok podatkowy wybrany
w Ustawieniach i środowisko KSeF
pokazywane w pasku.

To NIE jest konfiguracja domenowa (`core.config`/`config.toml`) — to
preferencja UI, więc mieszka w `QSettings` (mechanizm natywny Qt), nie w
żadnym pliku domenowym. `core.config.Konfiguracja.ksef_srodowisko_domyslne`
pozostaje jedynym źródłem PRAWDY o środowisku domyślnym; `StanAplikacji`
tylko pamięta, które z dwóch (`test`/`prod`) użytkownik ostatnio wybrał w
oknie, zainicjowane tą wartością domyślną.

## Segment podmiotu

`QSettings` jest JEDEN na użytkownika systemu, więc bez segmentu podmiotu
rok podatkowy i środowisko KSeF przenosiły się między firmami: wybór
zrobiony w oknie podmiotu A pokazywał się w oknie podmiotu B, a po
przełączniku podmiotu w oknie świeży `StanAplikacji` nadal
niósłby wartości poprzedniej firmy. To nie są dane księgowe, ale jest to
stan interfejsu KŁAMIĄCY o tym, czyj rok i czyje środowisko widać.

Stąd `entity_id`: klucze idą pod `podmiot/{NIP}/…`. `None` znaczy
„magazyn wspólny, bez segmentu" i jest przewidziane wyłącznie dla
testów budujących pojedynczy ekran bez podmiotu — każde wejście
produkcyjne (`gui.aplikacja`, `gui.przelaczanie`, `scripts/zrzuty_gui.py`)
podaje NIP jawnie."""

from __future__ import annotations

from PySide6.QtCore import QSettings

_ORGANIZACJA = "kowalski.example"
_APLIKACJA = "eliczydlo-gui"

_KLUCZ_ROK = "rok_podatkowy"
_KLUCZ_SRODOWISKO = "ksef_srodowisko"

#: Środowiska KSeF dopuszczone w pasku — dokładnie te
#: dwie nazwy sekcji `config.toml [ksef.srodowiska.*]`.
SRODOWISKA = ("test", "prod")

#: Najstarszy rok, do którego sięga selektor roku przy firmie, która zaczęła działalność
#: w 2020 r. lub później. Starsza firma dostaje niższą dolną granicę (`dolna_granica_roku`).
ROK_NAJSTARSZY_SELEKTORA = 2020


def dolna_granica_roku(rok: int, rok_rozpoczecia: int | None = None) -> int:
    """Dolna granica selektora roku, który ma pokazać `rok`.

    Sztywne 2020 przycinało rok firmy zaczętej wcześniej (np. 2015) przy `setValue`,
    więc pasek pokazywał inny rok niż ten, z którego program liczy. Firma zaczęta przed 2020 musi
    mieć w selektorze swój rok rozpoczęcia, a nie tylko rok zapamiętany: inaczej po wyborze
    roku z dawnego okresu lata przed 2020 znikają z zakresu. Bez `rok_rozpoczecia` granica jak dotychczas."""
    granica = min(ROK_NAJSTARSZY_SELEKTORA, rok)
    if rok_rozpoczecia is not None:
        granica = min(granica, rok_rozpoczecia)
    return granica


class StanAplikacji:
    """Cienka otoczka na `QSettings` — żadnej logiki domenowej, tylko
    odczyt/zapis dwóch preferencji UI."""

    def __init__(
        self,
        rok_domyslny: int,
        srodowisko_domyslne: str,
        *,
        entity_id: str | None = None,
        srodowisko_tylko_w_sesji: bool = False,
    ) -> None:
        """`srodowisko_tylko_w_sesji` (okno zdalne, A.3.7): środowisko KSeF
        startuje z `srodowisko_domyslne` (config serwera), żyje do końca
        pracy okna i nie czyta ani nie zapisuje QSettings laptopa — stary
        wybór z laptopa nie przesłania configu serwera."""
        self._ustawienia = QSettings(_ORGANIZACJA, _APLIKACJA)
        self._srodowisko_sesji: str | None = srodowisko_domyslne if srodowisko_tylko_w_sesji else None
        self._rok_domyslny = rok_domyslny
        self._srodowisko_domyslne = srodowisko_domyslne
        self._entity_id = entity_id

    def _klucz(self, nazwa: str) -> str:
        """Klucz `QSettings` z segmentem podmiotu — patrz docstring
        modułu, sekcja o segmencie podmiotu."""
        if self._entity_id is None:
            return nazwa
        return f"podmiot/{self._entity_id}/{nazwa}"

    def zsynchronizuj(self) -> None:
        """Dopisuje zaległe zapisy do magazynu i zwalnia je z pamięci Qt.

        Wołane w jednym miejscu i z jednego powodu: `gui.przelaczanie.
        PrzelacznikPodmiotu.przelacz` PORZUCA stary obiekt przy każdym
        przełączeniu podmiotu, a `QSettings` do tej chwili trzyma zapisy
        wyłącznie w pamięci. Zmierzone sondą w biegu:

            stan.rok_podatkowy = 2087
            PRZED sync: <BRAK PLIKU>
            PO sync: [podmiot] | 1122003017\\rok_podatkowy=2087

        Bez tego wywołania zaległy zapis trafia na dysk dopiero z
        destruktora porzuconego obiektu — a ten idzie przez zbieranie
        cykli, bo porzucony `StanAplikacji` wisi na oknie, które wisi na
        własnych sygnałach. Chwila zapisu jest więc nie do przewidzenia:
        wszystkie instancje `QSettings` tej samej pary
        organizacja/aplikacja dzielą JEDEN magazyn, więc spóźniony
        `sync` obcego, dawno porzuconego obiektu miesza się z pracą
        obiektu bieżącego.

        NIE jest to zamknięcie obiektu: po `zsynchronizuj` wolno go
        dalej czytać i zapisywać, a drugie wywołanie nic nie robi.
        Świadomie NIE ma tu `deleteLater` na `QSettings` — to jest
        `QObject`, więc skasowanie strony C++ zostawiłoby żywą otoczkę
        pythonową, a stare okno (skasowane `deleteLater`, lecz z żywym
        obiektem pythonowym do najbliższego zbierania cykli) sięga po
        `_stan` ze swoich slotów. `sync` tej wady nie ma."""
        self._ustawienia.sync()

    @property
    def entity_id(self) -> str | None:
        """Podmiot, którego preferencje ten obiekt czyta i zapisuje.
        `None` = magazyn wspólny (test pojedynczego ekranu)."""
        return self._entity_id

    @property
    def rok_podatkowy(self) -> int:
        wartosc = self._ustawienia.value(self._klucz(_KLUCZ_ROK), self._rok_domyslny)
        if not isinstance(wartosc, (int, float, str)):
            return self._rok_domyslny
        try:
            return int(wartosc)
        except (TypeError, ValueError):
            return self._rok_domyslny

    @rok_podatkowy.setter
    def rok_podatkowy(self, rok: int) -> None:
        self._ustawienia.setValue(self._klucz(_KLUCZ_ROK), int(rok))

    @property
    def ksef_srodowisko(self) -> str:
        if self._srodowisko_sesji is not None:
            return self._srodowisko_sesji
        wartosc = self._ustawienia.value(
            self._klucz(_KLUCZ_SRODOWISKO), self._srodowisko_domyslne
        )
        return wartosc if wartosc in SRODOWISKA else self._srodowisko_domyslne

    @ksef_srodowisko.setter
    def ksef_srodowisko(self, srodowisko: str) -> None:
        if srodowisko not in SRODOWISKA:
            raise ValueError(f"Nieznane środowisko KSeF: {srodowisko!r} — dozwolone: {SRODOWISKA}")
        if self._srodowisko_sesji is not None:
            self._srodowisko_sesji = srodowisko
            return
        self._ustawienia.setValue(self._klucz(_KLUCZ_SRODOWISKO), srodowisko)
