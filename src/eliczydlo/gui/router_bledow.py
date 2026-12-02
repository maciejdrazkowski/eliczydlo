"""Router błędów `WatekBazy.blad` — jedyny mechanizm dozwolony do
reagowania na ten sygnał (patrz `gui/README.md`, sekcja "Wzorzec
błędów").

Naprawiony błąd: WSZYSTKIE ekrany łączyły się z `watek.blad` naraz
(`watek.blad.connect(self._blad)` na każdym ekranie z osobna), a sygnał
jest globalny — jeden błąd domenowy trafiał do każdego podłączonego
slotu naraz i pokazywał cztery-pięć identycznych okien komunikatu.

Odwrotna, "naiwna" naprawa — każdy ekran sam filtruje `id_polecenia` i
wychodzi wcześniej dla cudzych (tak jak już robiły `screens.podatki` i
`screens.vat_jpk` przed tą naprawą) — psuje coś gorszego, jeśli
zastosowana WSZĘDZIE bez centralnego punktu: błąd polecenia, którego
akurat żaden żywy ekran nie rozpozna (literówka w stałej `_POL_*`,
ekran zamknięty zanim wynik wrócił), znika bez śladu — cisza jest
gorsza niż pięć okien.

Rozwiązanie: `WatekBazy.blad` ma DOKŁADNIE JEDNEGO odbiorcę w całej
aplikacji — `WatekBazy.router_bledow`, zbudowany i podłączony raz, w
`WatekBazy.__init__`. Ekran, który wysyła polecenie przez
`watek.wykonaj(id, ...)`, rejestruje się jako JAWNY WŁAŚCICIEL tego
`id` przez `zarejestruj` — router woła WYŁĄCZNIE zarejestrowanego
właściciela, więc jeden błąd = jedno okno, niezależnie od tego, ile
innych ekranów akurat żyje albo jest aktualnie widoczne.

`id_polecenia` bez zarejestrowanego właściciela trafia do odbiorcy
ostatniej instancji (`ustaw_domyslnego`) — `OknoGlowne` ustawia się w
tej roli, bo żyje przez cały czas działania aplikacji. Jeśli nikt nie
ustawił odbiorcy domyślnego, `obsluz` rzuca `RuntimeError` zamiast
połknąć błąd cicho — to jest zamierzone: w produkcji `OknoGlowne` zawsze
woła `ustaw_domyslnego`, więc taki wyjątek oznacza błąd konstrukcji
aplikacji/testu, wykryty od razu, nie ciche zniknięcie komunikatu.

Rejestracja tego samego `id_polecenia` drugi raz (literówka, dwa ekrany
przez pomyłkę dzielące jedną stałą) rzuca `ValueError` NATYCHMIAST,
zamiast po cichu nadpisać poprzedniego właściciela — to jest mechanizm,
który ma nie pozwolić przyszłemu ekranowi przypadkiem zdublować okno.
Ekran/dialog o życiu krótszym niż aplikacja (np. `KreatorFakturyDialog`,
otwierany i zamykany wielokrotnie w tej samej sesji z tymi samymi
stałymi `_POL_*`) MUSI wyrejestrować swoje id przy zamknięciu
(`wyrejestruj`) — inaczej ponowne otwarcie rzuci `ValueError` przy
próbie ponownej rejestracji."""

from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QObject

#: `(id_polecenia, wyjątek) -> None` — ten sam kształt co dotychczasowy
#: slot `_blad` na każdym ekranie.
ObslugaBledu = Callable[[object, BaseException], None]


class RouterBledow(QObject):
    """Zbudowany w wątku UI (patrz `WatekBazy.__init__`, wywoływany z
    wątku interfejsu) — dzięki temu połączenie `WatekBazy.blad ->
    RouterBledow.obsluz` jest automatycznie kolejkowane do wątku UI
    (powinowactwo wątkowe QObject-u decyduje, w którym wątku Qt
    faktycznie wykona slot), tak samo jak dotychczasowe bezpośrednie
    połączenia `watek.blad.connect(self._blad)` na ekranach — ekrany
    nigdy nie widzą tego sygnału z wątku roboczego."""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._wlasciciele: dict[object, ObslugaBledu] = {}
        self._domyslny: ObslugaBledu | None = None

    def zarejestruj(self, id_polecenia: object, obsluga: ObslugaBledu) -> None:
        """Wywoływane raz przez każdy ekran/dialog dla KAŻDEGO `id`, które
        wysyła do `watek.wykonaj` — bez tego błąd tego polecenia
        trafi do odbiorcy domyślnego zamiast do właściwego ekranu."""
        if id_polecenia in self._wlasciciele:
            raise ValueError(
                f"RouterBledow: id_polecenia {id_polecenia!r} ma już zarejestrowanego "
                "właściciela — dwa miejsca nie mogą dzielić jednego id (literówka albo "
                "skopiowana stała _POL_*?)."
            )
        self._wlasciciele[id_polecenia] = obsluga

    def wyrejestruj(self, id_polecenia: object) -> None:
        """Dla właścicieli o krótszym życiu niż aplikacja (np. dialog
        modalny `KreatorFakturyDialog`) — wołane przy zamknięciu, żeby
        (a) ponowne otwarcie mogło zarejestrować te same `id` bez
        `ValueError`, (b) spóźniony wynik polecenia sprzed zamknięcia
        trafił do odbiorcy domyślnego zamiast do usuniętego już obiektu.
        Nieznane `id_polecenia` jest ciche (`dict.pop` z wartością
        domyślną) — wyrejestrowanie czegoś, co nigdy nie było
        zarejestrowane, nie jest błędem."""
        self._wlasciciele.pop(id_polecenia, None)

    def ustaw_domyslnego(self, obsluga: ObslugaBledu) -> None:
        """Odbiorca ostatniej instancji dla `id_polecenia` bez
        zarejestrowanego właściciela — patrz docstring modułu."""
        self._domyslny = obsluga

    def obsluz(self, id_polecenia: object, wyjatek: BaseException) -> None:
        """Podłączone WYŁĄCZNIE do `WatekBazy.blad` (`WatekBazy.__init__`).
        Nigdy nie woła więcej niż jednego odbiorcy — jeden błąd, jedno
        okno."""
        obsluga = self._wlasciciele.get(id_polecenia, self._domyslny)
        if obsluga is None:
            raise RuntimeError(
                f"RouterBledow: id_polecenia {id_polecenia!r} nie ma właściciela ani nie "
                "ustawiono odbiorcy domyślnego (ustaw_domyslnego) — błąd zostałby "
                "połknięty bez śladu zamiast się pokazać."
            )
        obsluga(id_polecenia, wyjatek)
