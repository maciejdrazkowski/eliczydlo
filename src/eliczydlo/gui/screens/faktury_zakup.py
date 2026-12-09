"""Ekran Faktury zakupu (wiersz 4):
lista faktur pobranych z KSeF, pull na żądanie z raportem "co nowego",
zaksięgowanie do KPIR przez `uslugi`, podgląd XML.

Wątek interfejsu (ten moduł) NIGDY nie dotyka bazy — pobranie listy,
pull z KSeF i zaksięgowanie idą przez `self._kontekst.wyslij`
(kolejka do wątku roboczego, ze znacznikiem podmiotu — patrz
`gui.dialogi.PowlokaEkranu`), ten sam wzorzec co
`screens.faktury_sprzedaz.EkranFakturySprzedazy`."""

from __future__ import annotations

from functools import partial

import httpx
from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (

    QHBoxLayout,
    QHeaderView,
    QMessageBox,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.dialogi_ksef import (

    PobierzZKSeFDialog,
    PominFaktureZakupuDialog,
    RaportPullDialog,
    ZadekretujFaktureZakupuDialog,
    ZaksiegujZakupDialog,
    ZakupZagranicznyDialog,
)
from eliczydlo.gui.model_faktur_zakupu import ModelFakturZakupu
from eliczydlo.gui.pliki_zdalne import PobieraczPlikow
from eliczydlo.gui.powloka import (

    STAN_INFORMACJA,
    STAN_WYMAGA_UWAGI,
    NakladkaZajetosci,
    PustyStan,
    naglowek_ekranu,
    zastosuj_wyglad_tabeli,
)
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi.ksiegi_dokumenty import prowadzi_ksiegi_handlowe

_POL_LISTA = "faktury_zakupu_lista"
_POL_PULL = "faktury_zakupu_pull"
_POL_ZAKSIEGUJ = "faktury_zakupu_zaksieguj"
_POL_ZADEKRETUJ = "faktury_zakupu_zadekretuj"
_POL_POMIN = "faktury_zakupu_pomin"
_POL_ZAGRANICZNY = "faktury_zakupu_zagraniczny"

#: Etykiety JEDNEGO przycisku przełączającego (nie dwóch obok siebie).
#: Droga powrotna musi być w oknie: ekran, który wchodzi w stan i sam
#: z niego nie wychodzi, zmusza właściciela do otwarcia konsoli po
#: pomyłkowym kliknięciu — reguła 4 działa w obie strony.
_ETYKIETA_POMIN = "Nie księguję"
_ETYKIETA_COFNIJ = "Jednak księguję"

#: Kolumna "Sprzedawca" (indeks 2 — patrz `ModelFakturZakupu._NAGLOWKI`)
#: jest jedyną o nieprzewidywalnie długiej treści; reszta dopasowuje
#: szerokość do zawartości (nagłówki nie mogą się ucinać w
#: połowie słowa; ten sam wzorzec co `EkranFakturySprzedazy`).
_KOLUMNA_ROZCIAGANA = 2


class EkranFakturyZakupu(QWidget):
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
        #: Tryb zdalny: XML leży na serwerze i jest pobierany przed otwarciem.
        self._pobieracz = PobieraczPlikow(watek, self) if watek.tryb_zdalny else None
        #: Powłoka okna — wiązana LENIWIE, przy pierwszym
        #: zleceniu (patrz `dialogi.PowlokaEkranu`). Od tej pory każde
        #: zlecenie idzie przez `self._kontekst.wyslij(self._watek, ...)`
        #: zamiast `self._watek.wykonaj`, a każda odpowiedź jest
        #: sprawdzana `przyjmij` — inaczej wynik zlecony dla podmiotu A
        #: wpadałby na ekran opisany podmiotem B.
        self._kontekst = PowlokaEkranu(
            self, watek, cfg.firma_nip, self._podmiot_zmieniony
        )
        self._stan = stan
        #: Stan 6 (usługa zewnętrzna niedostępna)
        #: — KSeF nie odpowiada na PULL. Dane lokalne (tabela
        #: niżej) zostają widoczne i użyteczne; wyszarza się WYŁĄCZNIE
        #: przycisk, który wymaga sieci. Zdejmowane przez `odswiez`
        #: (gest „spróbuj ponownie" z komunikatu) i przez udany PULL.
        self._siec_niedostepna = False
        #: Lista pusta wg ostatniego wyniku `_POL_LISTA` — patrz
        #: `_pokaz_pusto_lub_nie`/`_odswiez_widocznosc_stanow`. Trzymana
        # osobno od widoczności widżetu: (bramka
        #: „drugi_bloków-naraz") wymaga, żeby stan 6 mógł ZDECYDOWAĆ o
        #: chowaniu stanu 3 niezależnie od tego, czy lista naprawdę jest
        #: pusta.
        self._lista_pusta = False
        #: Zlecenie w locie — jedyny stan przycisków, którego nie da się
        #: odczytać z modelu ani z zaznaczenia, więc jako jedyny jest
        #: PAMIĘTANY. Reszta stanu przycisków jest wyliczana za każdym
        #: razem, patrz `_ustaw_stan_przyciskow`.
        self._zajety = False

        # `naglowek_ekranu` (rola `tytul-ekranu`) zamiast
        # gołego `QLabel` + `<h2>` w `setText` niżej — stopień, grubość
        # i kolor tytułu mają brać się ze `styl.qss`, nie z domyślnej
        # skali HTML Qt.
        self._naglowek = naglowek_ekranu()
        self._model = ModelFakturZakupu()
        self._tabela = QTableView()
        self._tabela.setModel(self._model)
        # Wygląd wspólny dla KAŻDEJ tabeli programu — patrz
        # `powloka.zastosuj_wyglad_tabeli`. Wołane PRZED nadaniem trybów
        # zmiany szerokości poszczególnym kolumnom, bo ustawia domyślny
        # tryb dla całego nagłówka; pętla niżej go nadpisuje.
        zastosuj_wyglad_tabeli(self._tabela)
        naglowek_tabeli = self._tabela.horizontalHeader()
        for kolumna in range(self._model.columnCount()):
            naglowek_tabeli.setSectionResizeMode(
                kolumna,
                QHeaderView.ResizeMode.Stretch
                if kolumna == _KOLUMNA_ROZCIAGANA
                else QHeaderView.ResizeMode.ResizeToContents,
            )

        self._przycisk_pobierz = QPushButton("Pobierz z KSeF")
        self._przycisk_zaksieguj = QPushButton("Zaksięguj do KPIR")
        self._przycisk_zaksieguj.setEnabled(False)
        self._przycisk_zadekretuj = QPushButton("Zadekretuj")
        self._przycisk_zadekretuj.setEnabled(False)
        # Reguła 4 w obie strony: jeden podmiot widzi
        # WYŁĄCZNIE przycisk swojego toru księgowego. KPIR i dekret to
        # dwie różne funkcje usługowe (`uslugi.kpir` kontra
        # `uslugi.ksiegi_dokumenty`) i dwie różne bramy — pokazanie obu
        # naraz pozwoliłoby kliknąć przycisk cudzego toru.
        self._ksiegi_handlowe = prowadzi_ksiegi_handlowe(cfg)
        self._przycisk_zaksieguj.setVisible(not self._ksiegi_handlowe)
        self._przycisk_zadekretuj.setVisible(self._ksiegi_handlowe)
        self._przycisk_zagraniczny = QPushButton("Dodaj fakturę zagraniczną")
        # Import usług księguje się do KPiR (`uslugi.zakupy_zagraniczne`);
        # tor ksiąg handlowych nie ma jeszcze dekretu importu usług.
        self._przycisk_zagraniczny.setVisible(not self._ksiegi_handlowe)
        self._przycisk_pomin = QPushButton(_ETYKIETA_POMIN)
        self._przycisk_pomin.setEnabled(False)
        self._przycisk_xml = QPushButton("Otwórz XML")
        self._przycisk_xml.setEnabled(False)
        self._przycisk_odswiez = QPushButton("Odśwież")

        pasek = QHBoxLayout()
        pasek.addWidget(self._przycisk_pobierz)
        pasek.addWidget(self._przycisk_zaksieguj)
        pasek.addWidget(self._przycisk_zadekretuj)
        pasek.addWidget(self._przycisk_zagraniczny)
        pasek.addWidget(self._przycisk_pomin)
        pasek.addWidget(self._przycisk_xml)
        pasek.addStretch()
        pasek.addWidget(self._przycisk_odswiez)

        # Stan 6: KSeF niedostępny — ilustracja `usluga-niedostepna` +
        # plakietka bursztynowa (`STAN_WYMAGA_UWAGI`) zamiast okna błędu,
        # patrz `_ustaw_siec_niedostepna`/`_wyczysc_siec_niedostepna`.
        # Ukryta na starcie i przez cały czas, gdy połączenie działa; gdy
        # widoczna, tabela NIE znika pod nią — w stanie 6 dane lokalne
        # zostają widoczne, więc ten `PustyStan` stoi
        # NAD tabelą jako pasek, nie zamiast niej.
        #
        # na PUSTEJ bazie oba `PustyStan` (ten i `_pusty_stan`
        # niżej) chciały się pokazać NARAZ — dwie pełne ilustracje jedna
        # pod drugą przepychały okno do 868 px, a długie zdanie wciśnięte
        # w rolę `naglowek` (duży, pogrubiony styl nagłówka, nie akapitu)
        # kolidowało z przyciskiem pod spodem. Naprawa idzie DWIEMA
        # drogami naraz: `_odswiez_widocznosc_stanow` pokazuje wyłącznie
        # JEDEN blok na raz (stan 6 wygrywa z stanem 3 — patrz metoda), a
        # `_ustaw_siec_niedostepna` przenosi długie zdanie z `naglowek` do
        # `opis` (mniejsza czcionka, więcej miejsca na zawinięcie).
        self._pusty_stan_siec = PustyStan(STAN_WYMAGA_UWAGI, "usluga-niedostepna")
        self._pusty_stan_siec.setVisible(False)
        przycisk_ponow = QPushButton("Ponów próbę")
        przycisk_ponow.clicked.connect(self.odswiez)
        self._pusty_stan_siec.dodaj_przycisk(przycisk_ponow, glowny=True)

        # Stan 3 (pusta ewidencja) — ilustracja + plakietka + zdanie
        # prowadzące do akcji zamiast gołej pustej tabeli (`PustyStan`,
        # wzorzec `platnosci_miesiaca.py`). Ustawiane wyłącznie po
        # odebraniu wyniku `_POL_LISTA`, nigdy z domysłu — patrz
        # `_podmiot_zmieniony`. Chowany, gdy stan 6 jest aktywny (patrz
        # `_odswiez_widocznosc_stanow`) — dwa pełne `PustyStan` naraz są
        # dokładnie bramka opisana wyżej.
        self._pusty_stan = PustyStan(STAN_INFORMACJA, "pusty-dokumenty")
        przycisk_pusty_cta = QPushButton("Pobierz z KSeF")
        przycisk_pusty_cta.clicked.connect(self._pobierz_z_ksef)
        self._pusty_stan.dodaj_przycisk(przycisk_pusty_cta, glowny=True)

        uklad = QVBoxLayout(self)
        uklad.addWidget(self._naglowek)
        uklad.addLayout(pasek)
        uklad.addWidget(self._pusty_stan_siec)
        uklad.addWidget(self._pusty_stan)
        uklad.addWidget(self._tabela)
        self._odswiez_widocznosc_stanow()

        # Rodzic jest `self` (żyje tak długo, jak ekran) — patrz pułapka
        # opisana przy `NakladkaZajetosci` w `powloka.py`.
        self._zaslona = NakladkaZajetosci(self)

        self._przycisk_pobierz.clicked.connect(self._pobierz_z_ksef)
        self._przycisk_zaksieguj.clicked.connect(self._zaksieguj)
        self._przycisk_zadekretuj.clicked.connect(self._zadekretuj)
        self._przycisk_zagraniczny.clicked.connect(self._dodaj_zagraniczny)
        self._przycisk_pomin.clicked.connect(self._przelacz_pominiecie)
        self._przycisk_xml.clicked.connect(self._otworz_xml)
        self._przycisk_odswiez.clicked.connect(self.odswiez)
        self._tabela.selectionModel().selectionChanged.connect(
            self._ustaw_stan_przyciskow
        )

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        router.zarejestruj(_POL_LISTA, self._blad)
        router.zarejestruj(_POL_PULL, self._blad)
        router.zarejestruj(_POL_ZAKSIEGUJ, self._blad)
        router.zarejestruj(_POL_ZADEKRETUJ, self._blad)
        router.zarejestruj(_POL_POMIN, self._blad)
        router.zarejestruj(_POL_ZAGRANICZNY, self._blad)

    def odswiez(self) -> None:
        rok = self._stan.rok_podatkowy
        self._naglowek.setText(f"Faktury zakupu — rok {rok}")
        # "Odśwież" jest jedynym gestem "spróbuj ponownie" wskazanym w
        # komunikacie stanu 6 (`_ustaw_siec_niedostepna`) — kliknięcie
        # zdejmuje blokadę PRZED nowym odczytem, żeby przycisk PULL wrócił
        # do stanu klikalnego i kolejna próba mogła w ogóle wystartować.
        # Sam odczyt listy jest lokalny (baza), więc nie dowodzi powrotu
        # łączności — dowodzi go dopiero następny udany PULL.
        self._wyczysc_siec_niedostepna()
        self._kontekst.wyslij(
            self._watek, _POL_LISTA, polecenia.pobierz_faktury_zakupu, rok
        )

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        """Przełączenie podmiotu czyści listę NATYCHMIAST. Odświeżenie
        zleca `OknoGlowne`, ale odpowiedź przyjdzie dopiero za chwilę —
        przez tę chwilę pod nazwą nowego podmiotu leżałyby faktury
        poprzedniego.

        Stan 3 i 6 chowane tu WPROST, nie tylko nadpisywane przy kolejnym
        wyniku: `_pusty_stan` ustawiany przez `_pokaz_pusto_lub_nie`
        twierdzi "ewidencja pusta" o danych, które jeszcze nie wróciły
        dla NOWEGO podmiotu — zostawienie starego zdania byłoby fałszywym
        potwierdzeniem pustki. Stan łączności też jest per-podmiot tylko
        pozornie (to ten sam KSeF), ale nie ma powodu ciągnąć transparentu
        poprzedniego podmiotu na nowy."""
        self._model.ustaw_wiersze(())
        self._lista_pusta = False
        self._wyczysc_siec_niedostepna()
        # `_wyczysc_siec_niedostepna` powyżej odświeża widoczność TYLKO
        # gdy `_siec_niedostepna` było prawdą (wychodzi wcześnie w
        # przeciwnym razie) — wywołanie tu jest BEZWARUNKOWE, żeby
        # `_lista_pusta = False` zdjęte linijkę wyżej zawsze dotarło do
        # widżetów, niezależnie od stanu tamtej flagi.
        self._odswiez_widocznosc_stanow()
        # Bezwarunkowo, na końcu: `_ustaw_zajety(False)` jest jedyną
        # drogą do `_ustaw_stan_przyciskow`, więc to TU każdy przycisk
        # ekranu zostaje PRZELICZONY z pustego zaznaczenia zamiast zostać
        # zapamiętanym z poprzedniego podmiotu (klasa błędu „martwe
        # przyciski") — dotyczy to także `Nie księguję`.
        #
        #: zlecenie w
        # locie z ZWYKŁEGO powodu (PULL albo zaksięgowanie, nie awaria
        # sieci) zostawiało `_przycisk_pobierz`/`_przycisk_odswiez`
        # wyłączone NA ZAWSZE: zaległa odpowiedź ginie w `przyjmij` w
        # `_wynik_gotowy`, nic już ich nie odblokuje.
        self._ustaw_zajety(False)

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        # Zapadka na zaległe odpowiedzi — pierwsza instrukcja metody,
        # przed jakimkolwiek wpisem na ekran (patrz `kontekst_powloki.py`).
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_LISTA:
            self._model.ustaw_wiersze(wynik)  # type: ignore[arg-type]
            self._pokaz_pusto_lub_nie(wynik)
        elif id_polecenia == _POL_PULL:
            self._ustaw_zajety(False)
            # Wynik wrócił — KSeF odpowiedziało, więc ewentualna blokada
            # stanu 6 z poprzedniej próby przestała być prawdą.
            self._wyczysc_siec_niedostepna()
            dialog = RaportPullDialog(wynik, parent=self)  # type: ignore[arg-type]
            dialog.exec()
            self.odswiez()
        elif id_polecenia == _POL_ZAKSIEGUJ:
            self._ustaw_zajety(False)
            self._pokaz_wynik_zaksiegowania(wynik)
            self.odswiez()
        elif id_polecenia == _POL_ZADEKRETUJ:
            self._ustaw_zajety(False)
            self._pokaz_wynik_zadekretowania(wynik)
            self.odswiez()
        elif id_polecenia == _POL_ZAGRANICZNY:
            self._ustaw_zajety(False)
            self._pokaz_wynik_zagraniczny(wynik)
            self.odswiez()
        elif id_polecenia == _POL_POMIN:
            self._ustaw_zajety(False)
            # `odswiez` przeładowuje listę z bazy — dopiero wtedy
            # `wiersz.pominieta` i `status_opis` mówią prawdę, a przycisk
            # dostaje nową etykietę przez `_ustaw_stan_przyciskow`.
            # Bez tego ekran pokazywałby stan sprzed decyzji.
            self.odswiez()

    def _pokaz_pusto_lub_nie(self, wiersze) -> None:
        self._lista_pusta = not wiersze
        if self._lista_pusta:
            rok = self._stan.rok_podatkowy
            self._pusty_stan.ustaw(
                STAN_INFORMACJA,
                "pusty-dokumenty",
                "Pierwsze uruchomienie",
                f"Brak faktur zakupu w roku {rok}.",
                "Pobierz je z KSeF przyciskiem „Pobierz z KSeF” w pasku "
                "narzędzi powyżej albo przyciskiem obok ilustracji.",
            )
        self._odswiez_widocznosc_stanow()

    def _odswiez_widocznosc_stanow(self) -> None:
        """Jeden blok widoczny naraz, nigdy dwa: stan 6
        (`_siec_niedostepna`) WYGRYWA z stanem 3 (`_lista_pusta`) — gdy
        KSeF nie odpowiada, właściciel ma zobaczyć TO, nie powtórzone
        „pierwsze uruchomienie" obok. Tabela wraca na widok za każdym
        razem, gdy `_pusty_stan` (stan 3) schodzi — także wtedy, gdy
        schodzi z POWODU stanu 6, żeby ewentualne dane lokalne (stan 6:
        „dane lokalne pozostają widoczne") miały gdzie
        się pokazać."""
        stan3_widoczny = self._lista_pusta and not self._siec_niedostepna
        self._pusty_stan_siec.setVisible(self._siec_niedostepna)
        self._pusty_stan.setVisible(stan3_widoczny)
        self._tabela.setVisible(not stan3_widoczny)

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        #: `_wynik_gotowy` wyżej ma tę zapadkę, `_blad` jej nie
        # miała — błąd zaległego zlecenia (z podmiotu, który właściciel
        # już opuścił) wpisywałby stan 6 (KSeF niedostępny) albo pokazał
        # okno komunikatu opisujące podmiot, który nie jest już na
        # ekranie.
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia in (_POL_PULL, _POL_ZAKSIEGUJ, _POL_ZADEKRETUJ, _POL_ZAGRANICZNY):
            self._ustaw_zajety(False)
        if id_polecenia == _POL_PULL and isinstance(wyjatek, httpx.TransportError):
            # Stan 6, nie stan 5: `httpx.TransportError` (i jego podklasy —
            # `ConnectError`, `TimeoutException`, ...) znaczy "połączenie się
            # nie odbyło", inaczej niż `KsefError` (kod `ksef.pull`)/`HTTPStatusError`,
            # gdzie KSeF ODPOWIEDZIAŁO (choćby odmownie) — to zostaje
            # zwykłym błędem domenowym niżej. Świadomie ŻADNEGO okna
            # `pokaz_blad_domenowy` tutaj: w stanie 6 dane lokalne zostają
            # widoczne, a wyszarza się wyłącznie to, co
            # wymaga sieci — modalne okno błędu przesłoniłoby tabelę, którą
            # właściciel akurat ma prawo dalej czytać.
            self._ustaw_siec_niedostepna(
                "KSeF nie odpowiada — dane lokalne pozostają widoczne. "
                "Pobieranie nowych faktur jest wyłączone, dopóki połączenie nie "
                "wróci. Kliknij „Odśwież”, aby spróbować ponownie."
            )
            return
        pokaz_blad_domenowy(self, wyjatek)

    def _ustaw_siec_niedostepna(self, powod: str) -> None:
        self._siec_niedostepna = True
        # Nagłówek KRÓTKI (styl `pusty-stan-naglowek` jest duży i
        # pogrubiony — myślany na kilka słów, nie na trzy zdania), pełne
        # `powod` idzie do `opis` (mniejsza czcionka akapitu). Zadanie
        #: `powod` wciśnięty wprost w `naglowek` zawijał się na trzy
        # linie i kolidował z przyciskiem pod spodem.
        self._pusty_stan_siec.ustaw(
            STAN_WYMAGA_UWAGI,
            "usluga-niedostepna",
            "Usługa chwilowo niedostępna",
            "KSeF nie odpowiada",
            powod,
        )
        self._przycisk_pobierz.setToolTip(powod)
        self._odswiez_widocznosc_stanow()
        self._ustaw_zajety(False)

    def _wyczysc_siec_niedostepna(self) -> None:
        if not self._siec_niedostepna:
            return
        self._siec_niedostepna = False
        self._przycisk_pobierz.setToolTip("")
        self._odswiez_widocznosc_stanow()
        self._ustaw_zajety(False)

    def _ustaw_zajety(self, zajety: bool) -> None:
        self._zajety = zajety
        self._ustaw_stan_przyciskow()
        if zajety:
            self._zaslona.pokaz("Wczytywanie danych…")
        else:
            self._zaslona.ukryj()

    def _zaznaczony_wiersz(self):
        indeksy = self._tabela.selectionModel().selectedRows()
        if not indeksy:
            return None
        return self._model.wiersz(indeksy[0].row())

    def _ustaw_stan_przyciskow(self, *_argumenty) -> None:
        """JEDNO miejsce liczące stan KAŻDEGO przycisku tego ekranu.

        Wcześniej stan `Zaksięguj` powstawał w DWÓCH miejscach naraz
        (`_ustaw_zajety` i `_selekcja_zmieniona`), obu warunkowo i po
        różnych regułach: pierwsze włączało przycisk dla dowolnego
        zaznaczonego wiersza, drugie tylko dla `mozna_zaksiegowac`. Który
        wygrywał, zależało od kolejności zdarzeń. To jest klasa błędu
        „martwe przyciski" z 
        martwe-przyciski.md`, w którym ten ekran jest jednym z czterech
        potwierdzonych.

        Metoda jest WYLICZAJĄCA, nie zapamiętująca: czyta bieżące
        zaznaczenie i bieżące flagi za każdym razem. Dlatego wolno ją
        wołać BEZWARUNKOWO — i tak robi `_podmiot_zmieniony`, po
        wyczyszczeniu listy, żeby po przełączeniu podmiotu żaden przycisk
        nie został włączony pamięcią po poprzednim.

        `*_argumenty` pochłania parę `(selected, deselected)` z sygnału
        `selectionChanged`; ta metoda niczego z niej nie potrzebuje, bo
        pyta model o zaznaczenie sama."""
        wiersz = self._zaznaczony_wiersz()
        wolny = not self._zajety
        self._przycisk_pobierz.setEnabled(wolny and not self._siec_niedostepna)
        self._przycisk_zagraniczny.setEnabled(wolny)
        self._przycisk_odswiez.setEnabled(wolny)
        # Faktura spoza KSeF nie ma pliku XML.
        self._przycisk_xml.setEnabled(
            wolny and wiersz is not None and wiersz.zrodlo != "poza_ksef"
        )
        self._przycisk_zaksieguj.setEnabled(
            wolny and wiersz is not None and wiersz.mozna_zaksiegowac
        )
        self._przycisk_zadekretuj.setEnabled(
            wolny and wiersz is not None and wiersz.mozna_zaksiegowac
        )
        # Pominąć wolno tylko fakturę NIEZAKSIĘGOWANĄ (zaksięgowana jest
        # elementem KPiR — wypisanie jej stamtąd to storno, osobna
        # decyzja). Cofnąć wolno zawsze, gdy pominięcie istnieje. Ta sama
        # reguła co w `uslugi.ksef`, która i tak odmówi; tu jest po to,
        # żeby właściciel zobaczył wyszarzenie zamiast okna błędu.
        self._przycisk_pomin.setText(
            _ETYKIETA_COFNIJ if wiersz is not None and wiersz.pominieta else _ETYKIETA_POMIN
        )
        self._przycisk_pomin.setEnabled(
            wolny
            and wiersz is not None
            and (wiersz.pominieta or wiersz.status_ksiegowania == "niezaksiegowana")
        )

    def _otworz_xml(self) -> None:
        wiersz = self._zaznaczony_wiersz()
        if wiersz is None:
            return
        if self._pobieracz is not None:
            self._pobieracz.otworz(wiersz.sciezka_xml, nazwa_rodzaju="XML")
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(wiersz.sciezka_xml)):
            QMessageBox.warning(
                self, "Nie udało się otworzyć XML", f"Ścieżka: {wiersz.sciezka_xml}"
            )

    def _pobierz_z_ksef(self) -> None:
        dialog = PobierzZKSeFDialog(self._stan.ksef_srodowisko, parent=self)
        if dialog.exec() != PobierzZKSeFDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_PULL,
            polecenia.wykonaj_ksef_pull,
            opis="Pobranie faktur zakupu z KSeF",
            srodowisko=self._stan.ksef_srodowisko,
            od_daty=dialog.od_daty(),
        )

    def _zaksieguj(self) -> None:
        wiersz = self._zaznaczony_wiersz()
        if wiersz is None or not wiersz.mozna_zaksiegowac:
            return
        dialog = ZaksiegujZakupDialog(wiersz, parent=self)
        if dialog.exec() != ZaksiegujZakupDialog.DialogCode.Accepted:
            return
        if not dialog.miesiac():
            QMessageBox.warning(self, "Brak danych", "Podaj miesiąc księgi (RRRR-MM).")
            return
        try:
            proporcja = dialog.proporcja()
        except NieprawidloweDaneError as e:
            QMessageBox.warning(self, "Nieprawidłowa proporcja", str(e))
            return

        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAKSIEGUJ,
            polecenia.zaksieguj_fakture_zakupu,
            wiersz.id,
            opis=(
                f"Zaksięgowanie faktury zakupu (id {wiersz.id}) "
                f"w miesiącu {dialog.miesiac()}"
            ),
            miesiac=dialog.miesiac(),
            kolumna_kosztu=dialog.kolumna_kosztu(),
            odliczenie=dialog.odliczenie(),
            proporcja=proporcja,
            srodek_trwaly=dialog.srodek_trwaly(),
        )

    def _dodaj_zagraniczny(self) -> None:
        dialog = ZakupZagranicznyDialog(self._cfg, self._watek, parent=self)
        if dialog.exec() != ZakupZagranicznyDialog.DialogCode.Accepted:
            return
        parametry = dialog.parametry()
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAGRANICZNY,
            # `opis` z formularza (opis faktury) zderzyłby się z `opis`
            # zlecenia (powód w kopercie kontekstu), więc parametry polecenia
            # idą związane, nie przez `**kwargs` zlecenia.
            partial(
                polecenia.dodaj_zakup_zagraniczny,
                kolumna_kosztu=dialog.kolumna_kosztu(),
                srodek_trwaly=dialog.srodek_trwaly(),
                **parametry,
            ),
            opis=f"Dodanie faktury zagranicznej {parametry['numer_faktury']}",
        )

    def _zadekretuj(self) -> None:
        """Tor ksiąg handlowych: sklejka faktury z dziennikiem
        (`polecenia.zadekretuj_fakture_zakupu` → `uslugi.ksiegi_dokumenty
        .zadekretuj_fakture_zakupu`). Dialog nie startuje z
        żadną z trzech odpowiedzi podatkowych wybraną automatycznie —
        przycisk „Zadekretuj" w dialogu jest wyłączony, dopóki wszystkie
        trzy nie mają jednoznacznej wartości."""
        wiersz = self._zaznaczony_wiersz()
        if wiersz is None or not wiersz.mozna_zaksiegowac:
            return
        dialog = ZadekretujFaktureZakupuDialog(wiersz, parent=self)
        if dialog.exec() != ZadekretujFaktureZakupuDialog.DialogCode.Accepted:
            return
        try:
            proporcja = dialog.proporcja()
        except NieprawidloweDaneError as e:
            QMessageBox.warning(self, "Nieprawidłowa proporcja", str(e))
            return

        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZADEKRETUJ,
            polecenia.zadekretuj_fakture_zakupu,
            wiersz.id,
            opis=f"Zadekretowanie faktury zakupu (id {wiersz.id})",
            konto_kosztu=dialog.konto_kosztu(),
            termin=dialog.termin(),
            odliczenie=dialog.odliczenie(),
            proporcja=proporcja,
            srodek_trwaly=dialog.srodek_trwaly(),
        )

    def _przelacz_pominiecie(self) -> None:
        """Jeden przycisk, dwa kierunki — etykieta i akcja idą za
        `wiersz.pominieta`.

        Obie gałęzie wołają DOKŁADNIE te funkcje usługowe, które woła
        wiersz poleceń (`ksef pomin` / `ksef cofnij-pominiecie`) — okno
        nie liczy tu niczego samo (reguła 4). Odmowy (faktura
        zaksięgowana, miesiąc zamknięty) przychodzą stamtąd jako wyjątek
        i lądują w `_blad`; ekran ich nie powtarza własną logiką, żeby
        nie powstały dwie interpretacje jednej reguły."""
        wiersz = self._zaznaczony_wiersz()
        if wiersz is None:
            return

        if wiersz.pominieta:
            self._ustaw_zajety(True)
            self._kontekst.wyslij(
                self._watek,
                _POL_POMIN,
                polecenia.cofnij_pominiecie_faktury_zakupu,
                wiersz.id,
                opis=f"Cofnięcie pominięcia faktury zakupu (id {wiersz.id})",
            )
            return

        dialog = PominFaktureZakupuDialog(wiersz, parent=self)
        if dialog.exec() != PominFaktureZakupuDialog.DialogCode.Accepted:
            return
        # Przycisk „Zapisz decyzję" jest wyłączony przy pustym powodzie,
        # więc tu nie ma jak trafić z pustym — sprawdzenie zostaje jako
        # zapadka na wypadek zmiany dialogu, bo usługa i tak odmówi, a
        # nieme zlecenie kosztowałoby okno błędu zamiast wyszarzenia.
        if not dialog.powod():
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_POMIN,
            polecenia.pomin_fakture_zakupu,
            wiersz.id,
            opis=f"Pominięcie faktury zakupu (id {wiersz.id})",
            powod=dialog.powod(),
        )

    def _pokaz_wynik_zaksiegowania(self, wynik) -> None:
        if wynik.wpis_id is None:
            QMessageBox.information(
                self,
                "Faktura odfiltrowana",
                "Sprzedawca testowy (api-test) — faktura NIE została zaksięgowana.",
            )
            return
        tresc = f"Zaksięgowano jako kpir_wpis id={wynik.wpis_id}."
        if wynik.rejestr_vat_id is not None:
            tresc += f"\nZasilono rejestr VAT (zakup): id={wynik.rejestr_vat_id}."
        tresc += f"\n{wynik.opis_kosztu}"
        QMessageBox.information(self, "Zaksięgowano", tresc)

    def _pokaz_wynik_zagraniczny(self, wynik) -> None:
        QMessageBox.information(
            self,
            "Zaksięgowano",
            f"Zaksięgowano jako kpir_wpis id={wynik.kpir_wpis_id}, koszt {wynik.koszt_pln} zł.\n"
            f"Import usług w rejestrze VAT {wynik.okres}: {wynik.pola_jpk}, "
            f"VAT należny i naliczony {wynik.podatek_import_pln} zł.\n{wynik.opis_kosztu}",
        )

    def _pokaz_wynik_zadekretowania(self, wynik) -> None:
        tresc = f"Zadekretowano: dekret {wynik.dekret_id}."
        if wynik.rejestr_vat_id is not None:
            tresc += f"\nZasilono rejestr VAT (zakup): id={wynik.rejestr_vat_id}."
        else:
            tresc += (
                "\nRejestr VAT NIE zasilony — sprzedawca testowy "
                "(api-test.ksef.mf.gov.pl)."
            )
        QMessageBox.information(self, "Zadekretowano", tresc)
