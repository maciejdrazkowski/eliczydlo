"""Ekran Ustawienia — w  wyłącznie selektor roku podatkowego i
środowiska KSeF (zakres zadania punkt 7: "Selektor roku
podatkowego w Ustawieniach, wybór widoczny na Pulpicie"). Reszta
docelowej zawartości (wiersz 9: ścieżki, dane firmy,
stan certyfikatu i tokenów) jest poza zakresem  — patrz raport.

`_odswiez_status_stawek` woła `podatki.stawki.czy_dostepne(rok)`
(funkcja domenowa: "Brak modułu stawek dla wybranego
roku ma dawać komunikat domenowy, nie wyjątek na ekranie") — ten ekran
tylko pokazuje wynik jako napis, nie interpretuje ŻADNEJ stawki
samodzielnie i nie importuje `eliczydlo.podatki.stawki_*` (test
architektury, reguła 3).

## Potwierdzenie zmiany środowiska KSeF

Przełącznik zostaje na tym ekranie (mówi inaczej — patrz
poprawka do dokumentu w
tym samym zadaniu). `_srodowisko_zmienione` NIE zapisuje wyboru od razu:
pyta `PotwierdzenieZmianySrodowiskaDialog` (oba kierunki, `test->prod`
i `prod->test` — cichy powrót na `test` jest tak samo groźny jak wejście
na `prod`, bo właściciel może wystawić fakturę przekonany, że poszła do
urzędu). Odmowa cofa wybór w `QComboBox` (`blockSignals`, żeby cofnięcie
nie odpaliło tego samego slotu w pętli) i NIE rusza `StanAplikacji`.
Przyjęcie zapisuje `StanAplikacji.ksef_srodowisko` i zleca
`polecenia.zmien_srodowisko_ksef` przez wątek bazy — to samo, dziennik-
only, wejście co `uslugi.ustawienia.zmien_srodowisko_ksef` (reguła 4:
CLI woła tę samą funkcję decyzji — `ostrzezenie_zmiany_srodowiska` — w
`ksef pull`, `ksef dosylka`, `faktury wystaw` i `jpk wyslij` z jawnym
`--srodowisko`; sam ślad CLI ma osobną nazwę operacji, bo jednorazowe
nadpisanie na jeden bieg nie jest tym samym co trwałe przełączenie
stąd — patrz `uslugi.ustawienia.zapisz_srodowisko_jednorazowe`).
Gdy zlecony zapis śladu PADNIE, `_blad` cofa i `StanAplikacji`, i combo
do wartości sprzed przełączenia: program przełączony na
`prod` bez wiersza w dzienniku byłby ekranem twierdzącym coś, czego baza
nie potwierdza. Ekran sam nie liczy treści ostrzeżenia — to
`uslugi.ustawienia.ostrzezenie_zmiany_srodowiska` (domena), pokazywane
przez dialog."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QLabel,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.dialogi_ksef import PotwierdzenieZmianySrodowiskaDialog
from eliczydlo.gui.powloka import Karta, naglowek_ekranu
from eliczydlo.gui.stan_aplikacji import SRODOWISKA, StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.podatki.stawki import czy_dostepne

#: Identyfikator zlecenia wątku bazy — unikalny w skali programu (patrz
#: `kontekst_powloki.KontekstPowloki.przyjmij`: zaległa odpowiedź obcego
#: polecenia o tym samym `id` zostałaby przyjęta jako własna).
_POL_ZMIEN_SRODOWISKO = "ustawienia_zmien_srodowisko_ksef"


class EkranUstawienia(QWidget):
    rok_zmieniony = Signal(int)
    srodowisko_zmienione = Signal(str)

    def __init__(
        self,
        cfg: Konfiguracja,
        watek: WatekBazy,
        stan: StanAplikacji,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._stan = stan
        #: Powłoka okna — patrz `dialogi.PowlokaEkranu`. Ten
        #: ekran zleca WYŁĄCZNIE zapis śladu zmiany środowiska, nigdy
        #: odczytu, więc nie potrzebuje `na_zmiane_podmiotu`.
        self._kontekst = PowlokaEkranu(self, watek, cfg.firma_nip)

        self._selektor_roku = QSpinBox()
        self._selektor_roku.setRange(2020, 2100)
        self._selektor_roku.setValue(stan.rok_podatkowy)

        self._status_stawek = QLabel()

        self._selektor_srodowiska = QComboBox()
        self._selektor_srodowiska.addItems(list(SRODOWISKA))
        self._selektor_srodowiska.setCurrentText(stan.ksef_srodowisko)
        #: Środowisko sprzed zleconego przełączenia — jedyne miejsce, z
        #: którego `_blad` wie, dokąd cofnąć `StanAplikacji` i combo, gdy
        # zapis śladu padnie. `None` = nie ma zleconego
        #: przełączenia w locie, więc nie ma czego cofać.
        self._srodowisko_przed_zleceniem: str | None = None

        formularz = QFormLayout()
        formularz.addRow("Rok podatkowy:", self._selektor_roku)
        formularz.addRow("Stawki podatkowe:", self._status_stawek)
        formularz.addRow("Środowisko KSeF:", self._selektor_srodowiska)

        karta = Karta("Rok podatkowy i środowisko")
        pojemnik_formularz = QWidget()
        pojemnik_formularz.setLayout(formularz)
        karta.dodaj(pojemnik_formularz)

        uklad = QVBoxLayout(self)
        uklad.addWidget(naglowek_ekranu("Ustawienia"))
        uklad.addWidget(karta)
        uklad.addStretch()

        self._selektor_roku.valueChanged.connect(self._rok_zmieniony)
        self._selektor_srodowiska.currentTextChanged.connect(self._srodowisko_zmienione)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        self._watek.router_bledow.zarejestruj(_POL_ZMIEN_SRODOWISKO, self._blad)

        self._odswiez_status_stawek(stan.rok_podatkowy)

    def _odswiez_status_stawek(self, rok: int) -> None:
        if czy_dostepne(rok):
            self._status_stawek.setText(f"dostępne dla {rok}")
        else:
            self._status_stawek.setText(
                f"BRAK modułu stawek dla {rok} — ekran Podatki będzie dla tego "
                "roku niedostępny, dopóki nie zostaną dodane"
            )

    def _rok_zmieniony(self, rok: int) -> None:
        self._stan.rok_podatkowy = rok
        self._odswiez_status_stawek(rok)
        self.rok_zmieniony.emit(rok)

    def _srodowisko_zmienione(self, srodowisko: str) -> None:
        poprzednie = self._stan.ksef_srodowisko
        if srodowisko == poprzednie:
            return

        dialog = PotwierdzenieZmianySrodowiskaDialog(poprzednie, srodowisko, parent=self)
        if dialog.exec() != PotwierdzenieZmianySrodowiskaDialog.DialogCode.Accepted:
            # Cofnięcie wyboru MUSI iść przez `blockSignals` — inaczej
            # `setCurrentText` odpala ten sam `currentTextChanged` i
            # otwiera drugi dialog w nieskończonej pętli (ryzyko
            # zmierzone w 
            self._selektor_srodowiska.blockSignals(True)
            self._selektor_srodowiska.setCurrentText(poprzednie)
            self._selektor_srodowiska.blockSignals(False)
            return

        self._stan.ksef_srodowisko = srodowisko
        self._srodowisko_przed_zleceniem = poprzednie
        self.srodowisko_zmienione.emit(srodowisko)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZMIEN_SRODOWISKO,
            polecenia.zmien_srodowisko_ksef,
            poprzednie,
            srodowisko,
            opis=f"Zmiana środowiska KSeF w Ustawieniach: {poprzednie} -> {srodowisko}",
        )

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        # `_POL_ZMIEN_SRODOWISKO`: ślad już zapisany w dzienniku, nic do
        # pokazania na ekranie — `StanAplikacji`/`QComboBox` zmienione
        # od razu przy potwierdzeniu, patrz `_srodowisko_zmienione`.
        self._srodowisko_przed_zleceniem = None

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        """Zapis śladu padł — przełączenie MUSI się cofnąć.

        `_srodowisko_zmienione` zapisuje `StanAplikacji.ksef_srodowisko`
        (czyli `QSettings`) od razu po potwierdzeniu w dialogu, PRZED
        zleceniem wpisu do dziennika. Samo pokazanie okna błędu
        zostawiałoby program przełączony na `prod` bez ani jednego
        wiersza w `dziennik_zdarzen` — dokładnie ten stan, którego reguła
        3 zabrania: ekran twierdziłby jedno, baza nie potwierdzałaby
        niczego."""
        if not self._kontekst.przyjmij(id_polecenia):
            return

        poprzednie = self._srodowisko_przed_zleceniem
        if poprzednie is not None:
            self._srodowisko_przed_zleceniem = None
            self._stan.ksef_srodowisko = poprzednie
            # `blockSignals` z tego samego powodu co przy odmowie w
            # dialogu (`_srodowisko_zmienione`): `setCurrentText` bez
            # blokady odpaliłby ten slot jeszcze raz i otworzył dialog.
            self._selektor_srodowiska.blockSignals(True)
            self._selektor_srodowiska.setCurrentText(poprzednie)
            self._selektor_srodowiska.blockSignals(False)
            # Pasek i plakietka okna dostały już nową wartość sygnałem
            # w `_srodowisko_zmienione`; bez tej linii okno mówiłoby
            # PRODUKCJA, a `StanAplikacji` `test`.
            self.srodowisko_zmienione.emit(poprzednie)

        pokaz_blad_domenowy(self, wyjatek)
