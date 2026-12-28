"""Okna komunikatów — wyjątek domenowy (złapany z sygnału `blad`
`watek_bazy.WatekBazy`) albo nieobsłużony wyjątek (`sys.excepthook`,
`logowanie.zainstaluj_excepthook`) trafia tu jako gotowy obiekt
wyjątku, BEZ zmiany typu — ten moduł tylko pokazuje
`str(wyjatek)`, nigdy nie interpretuje ani nie liczy niczego z jego
treści.

Drugi mieszkaniec tego modułu — `zwiaz_z_powloka` — nie jest
oknem komunikatu i mieszka tu z jednego powodu: KAŻDY ekran i KAŻDY
dialog, który zleca coś wątkowi bazy, już importuje `gui.dialogi` po
`pokaz_blad_domenowy`. Wiązanie z powłoką jest potrzebne dokładnie w tym
samym zbiorze plików, a osiem kopii siedmiu linii szukających kontekstu
byłoby ośmioma miejscami do poprawienia, gdy zmieni się sposób
docierania do powłoki (a zmieni się: „`entity_id`
czy baza per podmiot")."""

from __future__ import annotations

import traceback
from types import TracebackType
from typing import Callable

from PySide6.QtCore import QObject, Qt
from PySide6.QtWidgets import (

    QDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.bledy import nazwa_bledu
from eliczydlo.gui import powloka, styl
from eliczydlo.gui.kontekst_powloki import KontekstPowloki
from eliczydlo.gui.watek_bazy import WatekBazy

#: Zdanie o zerwanym połączeniu przy wysyłce do KSeF: nie wiadomo, czy faktura została przyjęta.
ZDANIE_WYSYLKA_NIEZNANA = (
    "Połączenie z KSeF zerwane. NIE WIADOMO, czy faktura została przyjęta. "
    "Nie wystawiaj jej ponownie; rozstrzygnij w „Przerwane wysyłki” na ekranie Faktury sprzedaży."
)


def pokaz_blad_domenowy(rodzic: QWidget | None, wyjatek: BaseException) -> None:
    """Wyjątek domenowy złapany z `WatekBazy.blad` — treść (`str(e)`)
    jest już napisana pod odbiorcę w oknie (przegląd komunikatów,
   ); to okno jej nie przerabia."""
    okno = QMessageBox(rodzic)
    # Ginie z zamknięciem, nie z rodzicem — patrz `OknoPotwierdzenia`.
    okno.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
    okno.setIcon(QMessageBox.Icon.Warning)
    okno.setWindowTitle(nazwa_bledu(wyjatek))
    # Notatki usługi (`Exception.add_note`), np. o pliku zeznania zmienionym na
    # „.nieaktualny” po odmowie — odmowa bez nich ukrywałaby skutek na dysku.
    notatki = "".join(f"\n\n{n}" for n in getattr(wyjatek, "__notes__", ()))
    okno.setText(str(wyjatek) + notatki)
    okno.setStandardButtons(QMessageBox.StandardButton.Ok)
    okno.exec()


def pokaz_blad_krytyczny(
    typ: type[BaseException],
    wartosc: BaseException,
    tb: TracebackType | None,
    sciezka_log,
    rodzic: QWidget | None = None,
) -> None:
    """Nieobsłużony wyjątek złapany przez `sys.excepthook` — inaczej niż
    `pokaz_blad_domenowy`, to jest awaria PROGRAMU (błąd w kodzie GUI
    albo coś, czego żadna warstwa nie przewidziała), nie sytuacja
    domenowa. Log już zawiera pełny traceback (`logowanie`) — okno
    pokazuje skrót i wskazuje, gdzie szukać szczegółów."""
    okno = QMessageBox(rodzic)
    # Ginie z zamknięciem, nie z rodzicem — patrz `OknoPotwierdzenia`.
    okno.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
    okno.setIcon(QMessageBox.Icon.Critical)
    okno.setWindowTitle("Nieoczekiwany błąd")
    okno.setText(
        f"Wystąpił nieoczekiwany błąd: {typ.__name__}: {wartosc}\n\n"
        + (
            f"Szczegóły zapisano w pliku log:\n{sciezka_log}"
            if sciezka_log is not None
            else "Program nie ma gdzie zapisać pliku logu, więc szczegóły są tylko poniżej."
        )
    )
    okno.setDetailedText("".join(traceback.format_exception(typ, wartosc, tb)))
    okno.setStandardButtons(QMessageBox.StandardButton.Ok)
    okno.exec()


#: Napisy przycisków okna potwierdzenia. Wyciągnięte na wierzch, bo są
#: częścią gwarancji, a nie tekstem ozdobnym: przycisk zatwierdzający musi
#: nazywać SKUTEK („Zamknij miesiąc"), a nie zgodę („OK"). Domyślny napis
#: niżej jest ostatnią linią obrony, gdy wołający nie poda własnego.
POTWIERDZENIE_ANULUJ = "Anuluj"
POTWIERDZENIE_DOMYSLNE = "Potwierdź operację"
#: Nagłówek bannera w oknie potwierdzenia. Zawsze ten sam, bo zawsze
#: zapowiada to samo: listę tego, co się stanie po kliknięciu.
POTWIERDZENIE_CO_ZROBI = "Co zrobi program"


class OknoPotwierdzenia(QDialog):
    """Okno potwierdzenia operacji NIEODWRACALNEJ — zamknięcie miesiąca,
    zamknięcie roku, wysyłka do KSeF.

    ## Dlaczego osobne okno, a nie `QMessageBox.question`

    Trzy powody, wszystkie funkcjonalne:

    1. **Czerwony przycisk.** Zasada programu: operacja nieodwracalna
       ma własne, czerwone potwierdzenie.
       `QMessageBox` maluje przyciski stylem systemu i nie ma miejsca, w
       które dałoby się wstawić rolę `nieodwracalny` bez sięgania do jego
       wnętrza.
    2. **Banner „Co zrobi program".** Nad przyciskami stoi wyliczenie
       skutków. To nie jest ozdoba: „Zamknąć miesiąc?" bez
       listy tego, co zostanie zablokowane, jest pytaniem, na które nie da
       się odpowiedzialnie odpowiedzieć.
    3. **Przycisk anulowania jest domyślny.** W `QMessageBox` domyślnym
       bywa ten, który stoi pierwszy. Tutaj `Escape` i `Enter` prowadzą
       do ANULOWANIA, a operacja nieodwracalna wymaga świadomego
       kliknięcia albo przejścia tabem — nie samego przytrzymania Entera
       po poprzednim oknie.

    ## Czego to okno NIE robi

    Nie decyduje, czy operacja jest nieodwracalna — wie to wołający. Nie
    wykonuje jej i nie zna domeny. Zwraca `True` albo `False`.
    """

    def __init__(
        self,
        rodzic: QWidget | None,
        tytul: str,
        podtytul: str = "",
        skutki: str = "",
        napis_potwierdzenia: str = POTWIERDZENIE_DOMYSLNE,
    ) -> None:
        super().__init__(rodzic)
        self.setWindowTitle(tytul)
        self.setModal(True)
        # Okno ginie razem z zamknięciem, a nie razem z RODZICEM.
        #
        # Bez tego każde potwierdzenie zostawało jako dziecko okna
        # głównego do końca życia programu — a to okno pojawia się przy
        # każdym zamknięciu miesiąca, zamknięciu roku i wysyłce do KSeF,
        # więc w ciągu jednej sesji księgowej zbiera się ich tyle, ile
        # operacji. Widżet niewidoczny nadal trzyma swoje dzieci, swoje
        # połączenia sygnałów i swoją stronę C++.
        #
        # `exec` zwraca kod PRZED usunięciem (usunięcie idzie przez
        # `deleteLater`), więc `potwierdz_nieodwracalne` czyta wynik
        # bezpiecznie. Czego po `exec` robić NIE wolno, to sięgać po
        # pola tego okna — i nikt tego nie robi, bo funkcja zwraca `bool`,
        # nie okno.
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)

        naglowek = QLabel(tytul)
        naglowek.setProperty("rola", "tytul-modala")
        naglowek.setWordWrap(True)

        opis = QLabel(podtytul)
        opis.setProperty("rola", "podtytul-modala")
        opis.setWordWrap(True)
        opis.setVisible(bool(podtytul))

        # Banner w stanie `zablokowane` (czerwień), nie `wymaga-uwagi`
        # (bursztyn): przy zamknięciu miesiąca wystarczyłby bursztyn, ale ten sam
        # komponent obsługuje też wysyłkę do KSeF, a tam skutek jest
        # nieodwracalny w sensie mocniejszym niż „uważaj". Jeden stan dla
        # wszystkich operacji nieodwracalnych jest uczciwszy niż dwa
        # odcienie tej samej ostateczności.
        self.banner = powloka.Banner(
            powloka.STAN_ZABLOKOWANE, POTWIERDZENIE_CO_ZROBI, skutki
        )
        self.banner.setVisible(bool(skutki))

        self.przycisk_anuluj = QPushButton(POTWIERDZENIE_ANULUJ)
        self.przycisk_anuluj.setDefault(True)
        self.przycisk_anuluj.clicked.connect(self.reject)

        self.przycisk_potwierdz = QPushButton(napis_potwierdzenia)
        self.przycisk_potwierdz.setProperty("rola", "nieodwracalny")
        self.przycisk_potwierdz.setAutoDefault(False)
        self.przycisk_potwierdz.clicked.connect(self.accept)

        przyciski = QHBoxLayout()
        przyciski.setContentsMargins(0, 0, 0, 0)
        przyciski.setSpacing(styl.ODSTEP_S)
        przyciski.addStretch(1)
        przyciski.addWidget(self.przycisk_anuluj)
        przyciski.addWidget(self.przycisk_potwierdz)

        uklad = QVBoxLayout(self)
        uklad.setContentsMargins(
            styl.ODSTEP_XL, styl.ODSTEP_XL, styl.ODSTEP_XL, styl.ODSTEP_L
        )
        uklad.setSpacing(styl.ODSTEP_M)
        uklad.addWidget(naglowek)
        uklad.addWidget(opis)
        uklad.addWidget(self.banner)
        uklad.addStretch(1)
        uklad.addLayout(przyciski)

        # Układ wystawiony jako pole, bo dwa dialogi potomne
        # (`dialogi_jpk`, `dialogi_srodki_trwale`) wstawiają swój
        # formularz MIĘDZY banner a rozpychacz. Sięgały po niego przez
        # `self.layout`, które w typach zwraca `QLayout | None` — a
        # `insertLayout`/`insertWidget` należą dopiero do `QBoxLayout`,
        # więc każde takie wywołanie było błędem typowania (6 sztuk,
        # cały ówczesny dług mypy poza `core`/`uslugi`). Pole trzyma
        # konkretny `QVBoxLayout` i problem znika u źródła, zamiast być
        # tłumiony `# type: ignore` w dwóch miejscach.
        self.uklad = uklad

        # Fokus na ANULUJ, nie na potwierdzeniu — patrz punkt 3
        # docstringu.
        self.przycisk_anuluj.setFocus(Qt.FocusReason.OtherFocusReason)


def potwierdz_nieodwracalne(
    rodzic: QWidget | None,
    tytul: str,
    podtytul: str = "",
    skutki: str = "",
    napis_potwierdzenia: str = POTWIERDZENIE_DOMYSLNE,
) -> bool:
    """`True`, gdy użytkownik potwierdził operację nieodwracalną.

    Jedyna droga do czerwonego przycisku w tym programie. Wołający ma
    podać `skutki` — zdanie albo wyliczenie tego, co dokładnie się stanie
    — bo bez nich okno pyta o zgodę, nie informując, na co."""
    okno = OknoPotwierdzenia(rodzic, tytul, podtytul, skutki, napis_potwierdzenia)
    return okno.exec() == QDialog.DialogCode.Accepted


def znajdz_powloke(widget: QObject) -> KontekstPowloki | None:
    """Kontekst powłoki tego okna, szukany w GÓRĘ po łańcuchu rodziców.

    `QWidget.window` tutaj NIE wystarcza, choć byłoby krótsze: dla
    `QDialog` (kreator faktury, przerwane wysyłki) `window` zwraca sam
    dialog, bo dialog jest oknem systemowym — a `kontekst_powloki`
    trzyma `OknoGlowne` piętro wyżej. Łańcuch `parent` przechodzi przez
    dialog do ekranu, przez ekran do `QStackedWidget` i dalej do okna,
    więc jedna reguła obsługuje ekrany i dialogi tak samo.

    `None` znaczy „ten widżet nie wisi pod oknem z powłoką" — tak jest w
    testach, które budują pojedynczy ekran bez `OknoGlowne`, i tak było
    w całym programie wcześniej."""
    biezacy: QObject | None = widget
    while biezacy is not None:
        kontekst = getattr(biezacy, "kontekst_powloki", None)
        if isinstance(kontekst, KontekstPowloki):
            return kontekst
        biezacy = biezacy.parent()
    return None


class PowlokaEkranu:
    """Powłoka okna widziana przez JEDEN ekran albo dialog:
    `wyslij` i `przyjmij` o sygnaturach `KontekstPowloki`, plus
    wiązanie z oknem odłożone do pierwszego użycia.

    ## Dlaczego ekran dostaje WŁASNY `KontekstPowloki`, a nie ten z okna

    `KontekstPowloki.przyjmij` ZUŻYWA pozycję z kolejki FIFO i wolno je
    wywołać dokładnie raz na jedną odebraną odpowiedź (patrz docstring
    tamtego modułu, sekcja o kolejce rewizji). Tymczasem
    `WatekBazy.wynik_gotowy` jest sygnałem ROZGŁOSZENIOWYM: podłączone są
    pod niego wszystkie ekrany, każdy otwarty dialog i samo `OknoGlowne`,
    więc KAŻDA odpowiedź dociera do kilkunastu odbiorców. Gdyby wszyscy
    pytali ten sam kontekst, jedna odpowiedź zdejmowałaby kilkanaście
    pozycji i mechanizm rozjeżdżałby się dokładnie tam, gdzie ma chronić:
    przy dwóch zleceniach tego samego `id` w locie w chwili przełączenia
    podmiotu (np. użytkownik kliknął „Odśwież" dwa razy) pierwsza,
    zaległa odpowiedź zjadałaby wpis drugiej, a druga — również zaległa —
    trafiałaby na pustą kolejkę i zostawała WPUSZCZONA na ekran.

    Własny kontekst rozcina to bez zmiany czyjegokolwiek kodu: kolejki są
    prywatne, więc cudza odpowiedź trafia na nieznane `id` i nie rusza
    niczego (udokumentowana decyzja `przyjmij`: nieznane `id` jest
    aktualne).

    Kontekst okna zostaje JEDYNYM źródłem prawdy o podmiocie — ten tutaj
    tylko go dogania i nigdy nie przełącza podmiotu z własnej woli.

    ## Dlaczego doganianie przy każdym użyciu, a nie z sygnału

    `OknoGlowne` podłącza się pod `podmiot_zmieniony` w swoim
    konstruktorze, czyli PRZED każdym ekranem, a Qt woła sloty w
    kolejności podłączania. Jego slot odświeża ekrany, więc ekran zleca
    nowe pobranie ZANIM dostałby własny sygnał o przełączeniu — podbiwszy
    rewizję dopiero z sygnału, unieważniłby swoje własne, świeże
    zlecenie. To jest ta sama pułapka kolejności, o której mówi
    `OknoGlowne._podmiot_zmieniony`, tylko o piętro niżej.

    Dlatego rewizja dogania podmiot okna w `wyslij`/`przyjmij`, a sygnał
    z okna zostaje podłączony wyłącznie po to, żeby wyczyścił się też
    ekran, którego `OknoGlowne._odswiez_dane` nie odświeża (dziś: „VAT i
    JPK"). Dla ekranów odświeżanych to podłączenie jest już wtedy
    bezczynne — `przelacz_podmiot` na ten sam podmiot nie robi nic.

    ## Dlaczego wiązanie jest leniwe i ponawiane

    `OknoGlowne` buduje ekrany BEZ rodzica i dopiero potem wkłada je do
    `QStackedWidget`. W chwili wykonywania `__init__` ekranu łańcuch
    rodziców nie sięga jeszcze okna, więc `znajdz_powloke` zwraca `None`.
    Wiązanie z oknem (sygnały `podmiot_zmieniony` i `kopia_odswiezona`)
    ponawia się więc przy każdym zleceniu, aż okno się znajdzie. Ekran,
    którego wiązanie zostałoby puste, nie dostawałby nigdy zmiany podmiotu.

    ## Kopia odświeżona to nie zmiana podmiotu

    `kopia_odswiezona` zastępuje dane tego samego podmiotu. Ekran się przy
    nim NIE czyści: wybrana osoba, okres, wpisane pola i operacja w toku
    zostają, a odpowiedzi na nie wracają jak dotąd. Ekran podaje tylko
    własne ponowne czytanie (`na_odswiezenie_kopii`), jeśli ma co czytać.
    Zmiana podmiotu czyści ekran przez `na_zmiane_podmiotu`, jak dotąd."""

    def __init__(
        self,
        widget: QWidget,
        watek: WatekBazy,
        entity_id_awaryjny: str,
        na_zmiane_podmiotu: Callable[[str], None] | None = None,
        na_odswiezenie_kopii: Callable[[], None] | None = None,
    ) -> None:
        """`entity_id_awaryjny` (w praktyce `cfg.firma_nip`) jest używany
        tylko wtedy, gdy widżet nie wisi pod oknem z powłoką — czyli w
        testach budujących pojedynczy ekran. Rewizja takiego kontekstu
        nigdy nie drgnie, bo nie ma jej co podbić, więc `przyjmij`
        zawsze przepuszcza: zachowanie sprzed co do jednego
        wywołania."""
        self._widget = widget
        self._watek = watek
        self._entity_id_awaryjny = entity_id_awaryjny
        self._na_zmiane_podmiotu = na_zmiane_podmiotu
        self._na_odswiezenie_kopii = na_odswiezenie_kopii
        self._wlasny: KontekstPowloki | None = None
        self._okno: KontekstPowloki | None = None

    # --- sygnatury `KontekstPowloki`, żeby podmiana wywołania w ekranie
    #     była podmianą wywołania, a nie przepisywaniem logiki ---

    def wyslij(
        self,
        watek: WatekBazy,
        id_polecenia: object,
        polecenie: Callable[..., object],
        *args: object,
        opis: str = "",
        **kwargs: object,
    ) -> None:
        self._dogon().wyslij(watek, id_polecenia, polecenie, *args, opis=opis, **kwargs)

    def przyjmij(self, id_polecenia: object) -> bool:
        return self._dogon().przyjmij(id_polecenia)

    @property
    def entity_id(self) -> str:
        return self._dogon().entity_id

    # --- środek ---

    def _dogon(self) -> KontekstPowloki:
        """Kontekst własny, doprowadzony do podmiotu okna. Dopóki okno nie obejmuje ekranu,
        wiązanie ponawia się przy każdym wywołaniu."""
        if self._okno is None:
            self._zwiaz()
        assert self._wlasny is not None
        if self._okno is not None:
            self._wlasny.przelacz_podmiot(self._okno.entity_id)
        return self._wlasny

    def _po_odswiezeniu_kopii(self) -> None:
        """Kopia z serwera zastąpiła dane tego samego podmiotu. Ekran się nie czyści (patrz
        moduł: kopia to nie zmiana podmiotu). Czyta od nowa tylko to, co podał w `na_odswiezenie_kopii`."""
        if self._na_odswiezenie_kopii is not None and self._wlasny is not None:
            self._na_odswiezenie_kopii()

    def _zwiaz(self) -> None:
        okno = znajdz_powloke(self._widget)
        if self._wlasny is None:
            podmiot = okno.entity_id if okno is not None else self._entity_id_awaryjny
            # Rodzicem jest widżet, więc kontekst ginie razem z ekranem albo
            # dialogiem — a Qt rozłącza wtedy oba połączenia niżej samo.
            # Bez tego zamknięty dialog zostawałby przy życiu, trzymany przez
            # połączenie z sygnałem okna: ten sam wyciek, przed którym broni
            # `deleteLater` w `screens/faktury_sprzedaz._otworz_kreator`.
            self._wlasny = KontekstPowloki(podmiot, self._widget)
            if self._na_zmiane_podmiotu is not None:
                self._wlasny.podmiot_zmieniony.connect(self._na_zmiane_podmiotu)
            if okno is None:
                # Ekran jeszcze nie wisi pod oknem; `OknoGlowne` podmieni tę powłokę na swoją.
                self._watek.ustaw_powloke(self._wlasny)
        if okno is not None and self._okno is None:
            self._okno = okno
            self._okno.podmiot_zmieniony.connect(self._wlasny.przelacz_podmiot)
            self._okno.kopia_odswiezona.connect(self._po_odswiezeniu_kopii)
            # Wątek dostaje kontekst OKNA, nie ten własny: koperta ma być
            # stemplowana podmiotem, który użytkownik widzi w nagłówku, a
            # `OknoGlowne` zleca pobrania pulpitu i księgi zanim którykolwiek
            # ekran zdąży dogonić przełączenie.
            self._watek.ustaw_powloke(okno)
