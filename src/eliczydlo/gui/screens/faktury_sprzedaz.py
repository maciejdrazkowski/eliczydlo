"""Ekran Faktury sprzedaży (wiersz 3):
lista ze statusem (robocza / przerwana — do dokończenia / wysłana /
przyjęta / offline), kreator wystawiania, podgląd PDF.

Wątek interfejsu (ten moduł) NIGDY nie dotyka bazy — pobranie listy
faktur idzie przez `self._kontekst.wyslij` (kolejka do wątku
roboczego, ze znacznikiem podmiotu — patrz `gui.dialogi.PowlokaEkranu`),
tak samo jak `okno_glowne.OknoGlowne` dla Pulpitu i Księgi.
"""

from __future__ import annotations

import sqlite3

import httpx
from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QHeaderView,
    QInputDialog,
    QMessageBox,
    QPushButton,
    QTableView,
    QWidget,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi import ZDANIE_WYSYLKA_NIEZNANA, PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.dialogi_faktury import WyslijFaktureMailaDialog
from eliczydlo.gui.dialogi_ksef import (
    DokonczenieKsiegowaniaDialog,
    PotwierdzenieDosylkiDialog,
    PotwierdzeniePonowieniaDialog,
    ZamknijSzkicDialog,
    PrzypadekOfflineDialog,
    RaportKasyDialog,
    ZadekretujFaktureSprzedazyDialog,
)
from eliczydlo.gui.dialogi_plany_faktur import (
    KartotekaPozycjiDialog,
    PlanyFakturDialog,
    SzablonyCykliczneDialog,
)
from eliczydlo.gui.dialogi_proby_ksef import PrzerwaneWysylkiDialog
from eliczydlo.gui.dialogi_vat_kasowy import ListaZaplatKasowychDialog, ZaplataKasowaDialog
from eliczydlo.gui.dialogi_wezwanie import WezwanieDoZaplatyDialog
from eliczydlo.gui.watek_zdalny import potwierdzone_w_dialogu
from eliczydlo.gui.kreator_faktury import KreatorFakturyDialog
from eliczydlo.gui.model_faktur import ModelFaktur
from eliczydlo.gui.pliki_zdalne import PobieraczPlikow
from eliczydlo.gui.powloka import (
    STAN_INFORMACJA,
    NakladkaZajetosci,
    PustyStan,
    naglowek_ekranu,
    zastosuj_wyglad_tabeli,
)
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.uklady import RzadZawijany, uklad_przewijany
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi.faktury import zastrzezenie_po_wysylce
from eliczydlo.uslugi.ksiegi_dokumenty import prowadzi_ksiegi_handlowe
from eliczydlo.uslugi.wezwania import opis_wyniku

_POL_LISTA = "faktury_sprzedazy_lista"
_POL_DOKONCZ = "faktury_sprzedazy_dokoncz_ksiegowanie"
_POL_KURS = "faktury_sprzedazy_uzupelnij_kurs"
_POL_PROBY_KSEF = "faktury_sprzedazy_otwarte_proby_ksef"
_POL_ZADEKRETUJ = "faktury_sprzedazy_zadekretuj"
_POL_EMAIL = "faktury_sprzedazy_email"
_POL_WEZWANIE_PRZYGOTUJ = "faktury_sprzedazy_wezwanie_przygotuj"
_POL_WEZWANIE_WYSTAW = "faktury_sprzedazy_wezwanie_wystaw"
_POL_RAPORT_KASY = "faktury_sprzedazy_raport_kasy"
_POL_USUN_RAPORT_KASY = "faktury_sprzedazy_usun_raport_kasy"
_POL_STORNO_RAPORT_KASY = "faktury_sprzedazy_storno_raportu_kasy"
_POL_DOSYLKA = "faktury_sprzedazy_dosylka"
_POL_PONOW = "faktury_sprzedazy_ponow_wysylke"
_POL_PODSUMOWANIE_PONOW = "faktury_sprzedazy_podsumowanie_ponowienia"
_POL_PRZYPADEK = "faktury_sprzedazy_przypadek_offline"
_POL_SRODOWISKO = "faktury_sprzedazy_srodowisko_offline"
_POL_RODZAJ_ZAL15 = "faktury_sprzedazy_rodzaj_zal15"
_POL_ZAMKNIJ_SZKIC = "faktury_sprzedazy_zamknij_szkic"
_POL_ZDEJMIJ_UJECIE = "faktury_sprzedazy_zdejmij_ujecie"
_POL_ZAPLATA_KASOWA = "faktury_sprzedazy_zaplata_kasowa"
_POL_LISTA_ZAPLAT = "faktury_sprzedazy_lista_zaplat_kasowych"
_POL_COFNIJ_ZAPLATE = "faktury_sprzedazy_cofnij_zaplate_kasowa"

#: Kolumna „Kontrahent” (indeks 2) ma stałą szerokość, nie resztę miejsca: nazwa
#: kontrahenta jest najdłuższą treścią tabeli, a rozciągana kolumna przy pozostałych
#: kolumnach dopasowanych do treści ściskała się do ~30 px i traciła nazwę.
#: Nazwa czyta się od ~160 px; 200 px daje zapas, a tabela przewija się w poziomie.
_KOLUMNA_KONTRAHENTA = 2
_SZEROKOSC_KONTRAHENTA = 200


class EkranFakturySprzedazy(QWidget):
    def __init__(
        self,
        cfg: Konfiguracja,
        watek: WatekBazy,
        stan: StanAplikacji,
        parent=None,
        *,
        http_klient_testowy: object | None = None,
    ) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        #: Tryb zdalny: PDF leży na serwerze i jest pobierany przed otwarciem.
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
        # Przekazywane dalej do kreatora WYŁĄCZNIE jako punkt wstrzyknięcia
        # klienta HTTP dla testów — patrz `KreatorFakturyDialog.__init__`.
        self._http_klient_testowy = http_klient_testowy
        self._stan = stan

        # `naglowek_ekranu` (rola `tytul-ekranu`) zamiast
        # gołego `QLabel` + `<h2>` w `setText` niżej — stopień, grubość
        # i kolor tytułu mają brać się ze `styl.qss`, nie z domyślnej
        # skali HTML Qt (patrz docstring `powloka.naglowek_ekranu`).
        self._naglowek = naglowek_ekranu()
        self._model = ModelFaktur()
        self._tabela = QTableView()
        self._tabela.setModel(self._model)
        # Ekran przewija się w całości (`uklad_przewijany`), więc tabela trzyma wysokość do czytania.
        self._tabela.setMinimumHeight(200)
        # Wygląd wspólny dla KAŻDEJ tabeli programu — patrz
        # `powloka.zastosuj_wyglad_tabeli`. Wołane PRZED nadaniem trybów
        # zmiany szerokości poszczególnym kolumnom, bo ustawia domyślny
        # tryb dla całego nagłówka; pętla niżej go nadpisuje.
        zastosuj_wyglad_tabeli(self._tabela)
        naglowek_tabeli = self._tabela.horizontalHeader()
        # Kolumny o zmiennej, czasem długiej treści (np. "przerwana — do
        # dokończenia" w Statusie) dopasowują szerokość do zawartości —
        # bez tego status obcinał się nieczytelnie.
        for kolumna in range(self._model.columnCount()):
            if kolumna == _KOLUMNA_KONTRAHENTA:
                naglowek_tabeli.setSectionResizeMode(kolumna, QHeaderView.ResizeMode.Interactive)
                naglowek_tabeli.resizeSection(kolumna, _SZEROKOSC_KONTRAHENTA)
            else:
                naglowek_tabeli.setSectionResizeMode(kolumna, QHeaderView.ResizeMode.ResizeToContents)

        self._przycisk_nowa = QPushButton("Nowa faktura")
        self._przycisk_nowa.setToolTip(
            "Otwiera kreator. Jeśli istnieje przerwana faktura tego roku, kreator "
            "pokaże to jawnie i pozwoli ją dokończyć zamiast cicho ją nadpisać."
        )
        self._przycisk_pdf = QPushButton("Otwórz PDF")
        self._przycisk_pdf.setEnabled(False)
        self._przycisk_email = QPushButton("Wyślij e-mailem…")
        self._przycisk_email.setEnabled(False)
        self._przycisk_email.setToolTip(
            "Wysyła fakturę (PDF i XML) e-mailem do kontrahenta przez SMTP. "
            "List idzie wyłącznie po potwierdzeniu w tym oknie; wpis w "
            "dzienniku zdarzeń jest dowodem wysyłki."
        )
        self._przycisk_dokoncz = QPushButton("Dokończ księgowanie")
        self._przycisk_dokoncz.setEnabled(False)
        self._przycisk_dokoncz.setToolTip(
            "Dopisuje brakujące wpisy do KPiR i rejestru VAT dla faktury, "
            "która wyszła do KSeF przed awarią. NIE wysyła jej ponownie — "
            "faktura już tam jest."
        )
        self._przycisk_odswiez = QPushButton("Odśwież")
        self._przycisk_dosylka = QPushButton("Doślij do KSeF…")
        self._przycisk_dosylka.setToolTip(
            "Dosyła do KSeF wszystkie faktury wystawione offline, które czekają na dosyłkę, "
            "w środowisku z ustawień okna. Potwierdzenie pokazuje środowisko przed wysyłką."
        )
        self._przycisk_ponow = QPushButton("Ponów wysyłkę…")
        self._przycisk_ponow.setEnabled(False)
        self._przycisk_ponow.setToolTip(
            "Dla zaznaczonego szkicu, którego próba wysyłki została zamknięta jako nie doszła: wysyła do KSeF "
            "dokładnie tę samą treść XML, bez formularza. Potwierdzenie pokazuje środowisko próby przed wysyłką."
        )
        self._przycisk_zamknij_szkic = QPushButton("Zamknij szkic…")
        self._przycisk_zamknij_szkic.setEnabled(False)
        self._przycisk_zamknij_szkic.setToolTip(
            "Dla zaznaczonego szkicu, który nie był wysyłany: zamyka go bez pytania KSeF. "
            "Dla zaznaczonego szkicu po próbie, której nie da się ponowić: program najpierw zapyta KSeF o każdą próbę "
            "tego szkicu. Gdy KSeF zna fakturę, nie odpowiada albo od próby nie minęło 30 minut, nic nie zapisze. "
            "Zamknięta faktura jest odrzucona z powodem i nie wchodzi do obrotu."
        )
        self._przycisk_przypadek = QPushButton("Przypadek offline…")
        self._przycisk_srodowisko = QPushButton("Środowisko offline…")
        self._przycisk_srodowisko.setToolTip(
            "Dla zaznaczonej faktury offline: wybierasz, w którym środowisku KSeF ją wystawiono, a dosyłka wysyła "
            "ją tylko tam. Program nie zgaduje. Zapisane środowisko okno pokazuje przed wyborem. Poprawić je można "
            "tylko przed pierwszą próbą wysyłki, po potwierdzeniu starego i nowego środowiska."
        )
        self._przycisk_przypadek.setEnabled(False)
        self._przycisk_zdejmij = QPushButton("Zdejmij ujęcie…")
        self._przycisk_zdejmij.setEnabled(False)
        self._przycisk_zdejmij.setToolTip(
            "Dla zaznaczonej faktury odrzuconej przez KSeF, której storno się nie udało: zdejmuje jej ujęcie z KPiR, "
            "rejestru VAT i dekretów. Sprzedaż się odbyła, więc potem wystaw fakturę zastępczą."
        )
        self._przycisk_przypadek.setToolTip(
            "Dla zaznaczonej faktury offline: awaria, niedostępność albo komunikat i data zakończenia "
            "przyczyny z komunikatu MF. Od tych danych zależy termin dosyłki (art. 106nha ustawy o VAT)."
        )
        self._przycisk_zaplaty_kasowe = QPushButton("Zapłaty kasowe…")
        self._przycisk_zaplaty_kasowe.setToolTip(
            "Lista zapłat spoza wyciągu wpisanych ręcznie (sprzedaż i zakup) z cofnięciem błędnej zapłaty."
        )
        #: Zapis rodzaju wysłany do usługi: (numer faktury, lp, rodzaj). Potwierdzenie po wyniku pokazuje to, co zapisano.
        self._zapis_rodzaju_zal15: tuple[str, int, str] | None = None
        self._przycisk_rodzaj_zal15 = QPushButton("Rodzaj z załącznika 15…")
        self._przycisk_rodzaj_zal15.setToolTip(
            "Dla zaznaczonej faktury wystawionej: wskazujesz numer pozycji z załącznikiem nr 15 i czy to towar, czy usługa. "
            "Bez tego rodzaju kwartalny JPK_V7K nie rozstrzygnie progu 50 000 zł. Zmienia tylko ten rodzaj, nie XML faktury."
        )
        self._przycisk_zaplata_kasowa = QPushButton("Zapłata kasowa…")
        self._przycisk_zaplata_kasowa.setEnabled(False)
        self._przycisk_zaplata_kasowa.setToolTip(
            "Zapisuje zapłatę spoza wyciągu za zaznaczoną fakturę na metodzie kasowej: dzień i kwotę brutto. "
            "Od zapłaty zależy odliczenie w JPK (art. 21 ust. 1 ustawy o VAT). Zapłata z wyciągu idzie sama."
        )
        self._przycisk_wezwanie = QPushButton("Wezwanie do zapłaty…")
        self._przycisk_wezwanie.setEnabled(False)
        self._przycisk_wezwanie.setToolTip(
            "Wystawia wezwanie do zapłaty dla nieopłaconej faktury po terminie: "
            "odsetki ustawowe za opóźnienie w transakcjach handlowych i (po "
            "zatwierdzeniu) rekompensata 40/70/100 euro z art. 10 ustawy o "
            "przeciwdziałaniu nadmiernym opóźnieniom. Pobranie kursu euro NBP "
            "działa wyłącznie na kliknięcie w dialogu i zawsze zostaje "
            "propozycją do zatwierdzenia. Dowód: wpis wezwanie_wystawiono "
            "w dzienniku zdarzeń."
        )
        self._przycisk_przerwane_wysylki = QPushButton("Przerwane wysyłki")
        self._przycisk_przerwane_wysylki.setEnabled(False)
        self._przycisk_przerwane_wysylki.setToolTip(
            "Przerwana wysyłka do KSeF (np. zerwane połączenie w trakcie) blokuje "
            "swoją fakturę, dopóki program nie ustali, czy dokument doszedł. "
            "Otwiera listę takich prób i pozwala je rozstrzygnąć."
        )
        self._przycisk_plany = QPushButton("Plany do zatwierdzenia")
        self._przycisk_plany.setToolTip(
            "Plany to przygotowane szkice faktur („wystaw podobną”, faktury "
            "cykliczne): żadna z nich nie ma numeru i nic nie poszło do KSeF. "
            "Otwiera listę z podglądem, wystawieniem i odrzuceniem."
        )
        self._przycisk_kartoteka = QPushButton("Kartoteka pozycji…")
        self._przycisk_kartoteka.setToolTip(
            "Definicje pozycji z ceną netto, które wpisuje się na fakturę. Wycofana pozycja "
            "nie zmienia wystawionych faktur."
        )
        self._przycisk_szablony = QPushButton("Szablony cykliczne…")
        self._przycisk_szablony.setToolTip(
            "Szablony faktur powtarzanych co miesiąc: dodanie, zatrzymanie i wznowienie. "
            "Plany z nich przygotowuje „Plany do zatwierdzenia”."
        )
        # Tor ksiąg handlowych: wystawienie
        # faktury spółki NIE księguje jej — to robi dopiero dekret,
        # osobnym krokiem właściciela. Dla JDG ten przycisk jest ukryty:
        # `uslugi.faktury.wystaw_i_zaksieguj` już zaksięgowała fakturę do
        # KPIR w chwili wystawienia.
        self._ksiegi_handlowe = prowadzi_ksiegi_handlowe(cfg)
        if self._ksiegi_handlowe:
            # Ten sam przycisk, DRUGA para funkcji pod spodem: w torze
            # ksiąg dopisywany jest dekret, nie wpis KPiR. Napis
            # o KPiR opisywałby księgę, której spółka nie prowadzi.
            self._przycisk_dokoncz.setToolTip(
                "Dopisuje brakujący DEKRET i wiersz rejestru VAT dla faktury, "
                "która wyszła do KSeF przed awarią. NIE wysyła jej ponownie — "
                "faktura już tam jest. Zapyta o termin płatności, bo dekret "
                "zakłada rozrachunek z odbiorcą."
            )
        self._przycisk_kurs = QPushButton("Uzupełnij kurs")
        self._przycisk_kurs.setEnabled(False)
        self._przycisk_kurs.setToolTip(
            "Pobiera z NBP kurs KPiR usługi okresowej w walucie wystawionej przed końcem okresu. "
            "Potem „Dokończ księgowanie” dopisuje wpis do KPiR."
        )
        self._przycisk_zadekretuj = QPushButton("Zadekretuj")
        self._przycisk_raport_kasy = QPushButton("Raport kasy (RO)…")
        self._przycisk_raport_kasy.setToolTip(
            "Raport dobowy z kasy rejestrującej: wpisujesz sumę brutto i stawkę VAT, program dopisuje RO do rejestru VAT."
        )
        self._przycisk_usun_raport_kasy = QPushButton("Usuń raport kasy…")
        self._przycisk_usun_raport_kasy.setToolTip(
            "Usuwa błędny raport kasy (RO) po numerze. Zamknięty miesiąc odmawia; ślad zostaje w dzienniku."
        )
        self._przycisk_storno_raportu_kasy = QPushButton("Storno raportu kasy…")
        self._przycisk_storno_raportu_kasy.setToolTip(
            "Storno błędnego raportu kasy (RO) po numerze, także z zamkniętego miesiąca: wpisuje ujemny wiersz w miesiącu raportu."
        )
        self._przycisk_zadekretuj.setEnabled(False)
        self._przycisk_zadekretuj.setVisible(self._ksiegi_handlowe)

        # Pasek przycisków w jednym wierszu rozpychał okno. `RzadZawijany` przenosi przyciski do następnej linii,
        # gdy nie mieszczą się w szerokości ekranu.
        pasek = RzadZawijany()
        pasek.addWidget(self._przycisk_nowa)
        pasek.addWidget(self._przycisk_pdf)
        pasek.addWidget(self._przycisk_email)
        pasek.addWidget(self._przycisk_wezwanie)
        pasek.addWidget(self._przycisk_kurs)
        pasek.addWidget(self._przycisk_dokoncz)
        pasek.addWidget(self._przycisk_zadekretuj)
        pasek.addWidget(self._przycisk_przerwane_wysylki)
        pasek.addWidget(self._przycisk_plany)
        pasek.addWidget(self._przycisk_kartoteka)
        pasek.addWidget(self._przycisk_szablony)
        pasek.addWidget(self._przycisk_raport_kasy)
        pasek.addWidget(self._przycisk_usun_raport_kasy)
        pasek.addWidget(self._przycisk_storno_raportu_kasy)
        pasek.addWidget(self._przycisk_dosylka)
        pasek.addWidget(self._przycisk_ponow)
        pasek.addWidget(self._przycisk_zamknij_szkic)
        pasek.addWidget(self._przycisk_przypadek)
        pasek.addWidget(self._przycisk_zdejmij)
        pasek.addWidget(self._przycisk_srodowisko)
        pasek.addWidget(self._przycisk_rodzaj_zal15)
        pasek.addWidget(self._przycisk_zaplata_kasowa)
        pasek.addWidget(self._przycisk_zaplaty_kasowe)
        pasek.addStretch()
        pasek.addWidget(self._przycisk_odswiez)

        # Stan 3 —
        # ilustracja + plakietka + zdanie prowadzące do akcji zamiast
        # gołej pustej tabeli (`PustyStan`, wzorzec `platnosci_miesiaca.
        # py`). Treść ustawiana wyłącznie po odebraniu wyniku `_POL_LISTA`
        # (patrz `_wynik_gotowy`), nigdy z domysłu — stąd jawne czyszczenie
        # w `_podmiot_zmieniony` zamiast pozostawienia zdania sprzed
        # przełączenia podmiotu.
        self._pusty_stan = PustyStan(STAN_INFORMACJA, "pusty-dokumenty")
        # Osobny przycisk, NIE `self._przycisk_nowa` ponownie — Qt
        # reparentowałby ten sam widget do układu `PustyStan`, zdejmując
        # go z paska narzędzi nad tabelą.
        przycisk_pusty_cta = QPushButton("Wystaw pierwszą fakturę")
        przycisk_pusty_cta.clicked.connect(self._otworz_kreator)
        self._pusty_stan.dodaj_przycisk(przycisk_pusty_cta, glowny=True)

        # Stan 1 (Ładowanie) — patrz `_ustaw_zajety`. Ustawiane PRZED
        # podłączeniem sygnałów niżej: `selectionChanged` potrafi wpaść
        # zanim `odswiez` cokolwiek zleci, a `_selekcja_zmieniona`
        # czyta `self._zajety`.
        self._zajety = False
        #: Ile zleceń wysłano i jeszcze nie wróciło (`odswiez` zleca dwa).
        self._zlecenia_w_locie = 0
        #: Ostatnio odebrana lista otwartych prób — patrz
        #: `_ustaw_przycisk_przerwane_wysylki`.
        self._otwarte_proby: list[sqlite3.Row] = []

        # Ekran wyższy niż okno przewija się w pionie, dzięki temu okno zostaje 1180 x 820 px.
        uklad = uklad_przewijany(self)
        uklad.addWidget(self._naglowek)
        uklad.addLayout(pasek)
        uklad.addWidget(self._pusty_stan)
        uklad.addWidget(self._tabela)
        self._pokazano_pusty_stan(False)

        # Rodzic jest `self` (żyje tak długo, jak ekran) — patrz pułapka
        # opisana przy `NakladkaZajetosci` w `powloka.py`.
        self._zaslona = NakladkaZajetosci(self)

        self._przycisk_nowa.clicked.connect(self._otworz_kreator)
        self._przycisk_pdf.clicked.connect(self._otworz_pdf)
        self._przycisk_email.clicked.connect(self._wyslij_email)
        self._przycisk_wezwanie.clicked.connect(self._wyslij_wezwanie)
        self._przycisk_dokoncz.clicked.connect(self._dokoncz_ksiegowanie)
        self._przycisk_kurs.clicked.connect(self._uzupelnij_kurs)
        self._przycisk_zadekretuj.clicked.connect(self._zadekretuj)
        self._przycisk_odswiez.clicked.connect(self.odswiez)
        self._przycisk_przerwane_wysylki.clicked.connect(self._otworz_przerwane_wysylki)
        self._przycisk_plany.clicked.connect(self._otworz_plany)
        self._przycisk_kartoteka.clicked.connect(self._otworz_kartoteke)
        self._przycisk_szablony.clicked.connect(self._otworz_szablony)
        self._przycisk_raport_kasy.clicked.connect(self._dodaj_raport_kasy)
        self._przycisk_usun_raport_kasy.clicked.connect(self._usun_raport_kasy)
        self._przycisk_storno_raportu_kasy.clicked.connect(self._storno_raportu_kasy)
        self._przycisk_dosylka.clicked.connect(self._doslij_do_ksef)
        self._przycisk_ponow.clicked.connect(self._ponow_wysylke)
        self._przycisk_zamknij_szkic.clicked.connect(self._zamknij_szkic)
        self._przycisk_przypadek.clicked.connect(self._przypadek_offline)
        self._przycisk_zdejmij.clicked.connect(self._zdejmij_ujecie)
        self._przycisk_srodowisko.clicked.connect(self._srodowisko_offline)
        self._przycisk_rodzaj_zal15.clicked.connect(self._rodzaj_zal15)
        self._przycisk_zaplata_kasowa.clicked.connect(self._zaplata_kasowa)
        self._przycisk_zaplaty_kasowe.clicked.connect(self._lista_zaplat_kasowych)
        self._tabela.selectionModel().selectionChanged.connect(self._selekcja_zmieniona)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        # Wcześniej ten ekran w ogóle nie łączył się z `watek.blad` — błąd
        # `pobierz_faktury_sprzedazy` "pokazywał się" wyłącznie jako efekt
        # uboczny innych ekranów łączących się z `blad` bezwarunkowo (ten
        # sam naprawiony błąd, patrz `gui/README.md`). Router wymaga
        # jawnego właściciela dla KAŻDEGO id, stąd rejestracja tutaj.
        self._watek.router_bledow.zarejestruj(_POL_LISTA, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_DOKONCZ, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_KURS, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_PROBY_KSEF, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_EMAIL, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_ZADEKRETUJ, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_WEZWANIE_PRZYGOTUJ, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_WEZWANIE_WYSTAW, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_DOSYLKA, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_PONOW, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_PODSUMOWANIE_PONOW, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_ZAMKNIJ_SZKIC, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_PRZYPADEK, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_ZDEJMIJ_UJECIE, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_ZAPLATA_KASOWA, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_LISTA_ZAPLAT, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_COFNIJ_ZAPLATE, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_RAPORT_KASY, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_USUN_RAPORT_KASY, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_STORNO_RAPORT_KASY, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_SRODOWISKO, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_RODZAJ_ZAL15, self._blad)

    @property
    def przycisk_nowa(self) -> QPushButton:
        return self._przycisk_nowa

    def odswiez(self) -> None:
        rok = self._stan.rok_podatkowy
        self._naglowek.setText(f"Faktury sprzedaży — rok {rok}")
        # Stan 1 (Ładowanie) — DWA zlecenia, więc licznik, nie flaga:
        # zdjęcie zajętości na pierwszej odpowiedzi odblokowywałoby ekran,
        # gdy drugie zadanie jeszcze biegnie (patrz `_zlecenia_w_locie`).
        self._zlecenia_w_locie += 2
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek, _POL_LISTA, polecenia.pobierz_faktury_sprzedazy, rok
        )
        self._kontekst.wyslij(
            self._watek, _POL_PROBY_KSEF, polecenia.pobierz_otwarte_proby_ksef
        )

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        """Przełączenie podmiotu czyści listę NATYCHMIAST. Odświeżenie
        zleca `OknoGlowne`, ale odpowiedź przyjdzie dopiero za chwilę —
        przez tę chwilę pod nazwą nowego podmiotu leżałyby faktury
        poprzedniego.

        `PustyStan` chowany tu WPROST, nie tylko nadpisywany przy kolejnym
        wyniku — inaczej zostawiałby zdanie "ewidencja pusta" o danych
        NOWEGO podmiotu, których jeszcze nie było jak sprawdzić (pułapka
        opisana w `_podmiot_zmieniony` innych ekranów zmiany: pomylenie
        "jeszcze nie wiadomo" z "sprawdzone i puste")."""
        self._model.ustaw_wiersze(())
        self._pokazano_pusty_stan(False)
        # Zlecenia poprzedniego podmiotu nigdy już nie przejdą przez
        # `przyjmij`, więc ich odpowiedzi NIE zmniejszą licznika —
        # bez tego zerowania ekran zostawałby zajęty na zawsze
        # (ta sama rodzina defektu co w `faktury_zakup.py`).
        self._zlecenia_w_locie = 0
        self._ustaw_zajety(False)
        self._ustaw_przycisk_przerwane_wysylki([])
        self._selekcja_zmieniona()

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        # Zapadka na zaległe odpowiedzi — pierwsza instrukcja metody,
        # przed jakimkolwiek wpisem na ekran (patrz `kontekst_powloki.py`).
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._zlecenie_wrocilo()
        if id_polecenia == _POL_LISTA:
            self._model.ustaw_wiersze(wynik)  # type: ignore[arg-type]
            self._pokaz_pusto_lub_nie(wynik)
            # Reset modelu czyści zaznaczenie, ale nie zawsze emituje
            # `selectionChanged` — bez tego wywołania przyciski zostawały
            # włączone dla wiersza, którego już nie ma na liście, i
            # działały na id sprzed odświeżenia.
            self._selekcja_zmieniona()
        if id_polecenia == _POL_DOKONCZ:
            self.odswiez()
            # Zapis po zatwierdzeniu bywa niepełny (KPiR, eksport, PDF). Każdy powód idzie do okna, nie tylko KPiR.
            powody = [
                tekst
                for tekst in (
                    zastrzezenie_po_wysylce(wynik),
                    getattr(getattr(wynik, "wizualizacja", None), "powod_odmowy", None),
                )
                if tekst
            ]
            if powody:
                QMessageBox.warning(self, "Księgowanie nie jest kompletne", "\n\n".join(powody))
        if id_polecenia == _POL_KURS:
            self._pokaz_wynik_kursu(wynik)
            self.odswiez()
        if id_polecenia == _POL_ZADEKRETUJ:
            self._pokaz_wynik_zadekretowania(wynik)
            self.odswiez()
        if id_polecenia == _POL_WEZWANIE_PRZYGOTUJ:
            self._pokaz_wezwanie(wynik)
        if id_polecenia == _POL_WEZWANIE_WYSTAW:
            self._pokaz_wynik_wezwania(wynik)
            # Wystawienie zostawia ślad w dzienniku, księgi zostawia w
            # spokoju — lista faktur się nie zmienia, odświeżanie tylko
            # męczy (ta sama zasada co przy liście).
        if id_polecenia == _POL_EMAIL:
            # Wysyłka niczego nie zmienia w księgach — odświeżanie listy
            # po liście tylko męczy; komunikat sam podaje dowód w dzienniku.
            self._pokaz_wynik_emaila(wynik)
        if id_polecenia == _POL_PROBY_KSEF:
            self._ustaw_przycisk_przerwane_wysylki(wynik)  # type: ignore[arg-type]
        if id_polecenia == _POL_RAPORT_KASY:
            self._pokaz_wynik_raportu_kasy(wynik)
        if id_polecenia == _POL_RODZAJ_ZAL15 and self._zapis_rodzaju_zal15 is not None:
            # Usługa zapisała rodzaj i nie zwraca nic: potwierdzenie pokazuje numer faktury, lp i rodzaj z wpisu.
            numer, lp, rodzaj = self._zapis_rodzaju_zal15
            QMessageBox.information(
                self,
                "Rodzaj z załącznika nr 15",
                f"Zapisano: pozycja {lp} faktury {numer} to {rodzaj}. Próg z załącznika nr 15 liczy się od tego rodzaju.",
            )
        if id_polecenia == _POL_USUN_RAPORT_KASY:
            # `polecenia.usun_raport_kasy` zwraca komunikat z numerem raportu (napis).
            assert isinstance(wynik, str)
            QMessageBox.information(self, "Usunięcie raportu kasy (RO)", wynik)
            self.odswiez()
        if id_polecenia == _POL_STORNO_RAPORT_KASY:
            # `polecenia.storno_raportu_kasy` zwraca komunikat z numerem storna (napis).
            assert isinstance(wynik, str)
            QMessageBox.information(self, "Storno raportu kasy (RO)", wynik)
            self.odswiez()
        if id_polecenia == _POL_DOSYLKA:
            self._pokaz_wynik_dosylki(wynik)
            self.odswiez()
        if id_polecenia == _POL_PODSUMOWANIE_PONOW:
            self._pokaz_potwierdzenie_ponowienia(wynik)
        if id_polecenia == _POL_PONOW:
            self._pokaz_wynik_ponowienia(wynik)
            self.odswiez()
        if id_polecenia == _POL_ZAMKNIJ_SZKIC:
            self._pokaz_wynik_zamkniecia_szkicu(wynik)
            self.odswiez()
        if id_polecenia == _POL_PRZYPADEK:
            self._pokaz_wynik_przypadku(wynik)
            self.odswiez()
        if id_polecenia == _POL_ZDEJMIJ_UJECIE:
            self._pokaz_wynik_zdjecia_ujecia(wynik)
            self.odswiez()
        if id_polecenia == _POL_SRODOWISKO:
            QMessageBox.information(
                self, "Środowisko offline", f"Zapisano środowisko {wynik} dla zaznaczonej faktury."
                " Dosyłka wyśle ją tylko do tego środowiska.",
            )
            self.odswiez()
        if id_polecenia == _POL_LISTA_ZAPLAT:
            self._pokaz_zaplaty_kasowe(wynik)
        if id_polecenia == _POL_COFNIJ_ZAPLATE:
            self._pokaz_cofniecie_zaplaty(wynik)
            self.odswiez()
        if id_polecenia == _POL_ZAPLATA_KASOWA:
            QMessageBox.information(
                self,
                "Zapłata na metodzie kasowej",
                "Zapisano zapłatę spoza wyciągu. Dowód: wpis w dzienniku zdarzeń.",
            )
            self.odswiez()

    def _ponow_wysylke(self) -> None:
        """Ponowienie wysyłki szkicu z zamkniętą próbą. Krok 1: odczyt przez wątek roboczy (`polecenia.podsumowanie_ponowienia`):
        numer, środowisko próby i data P_1 z zapisanej treści. Okno nie czyta bazy. Krok 2 po potwierdzeniu właściwa
        wysyłka, ta sama funkcja co `faktury ponow-wysylke` i strona (`polecenia.ponow_wysylke_zapisanej`). Akcja istnieje
        wyłącznie dla wiersza z `ponowienie_mozliwe`."""
        wiersz = self._zaznaczony_wiersz()
        if wiersz is None or not wiersz.ponowienie_mozliwe:
            return
        self._zlecenia_w_locie += 1
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_PODSUMOWANIE_PONOW,
            polecenia.podsumowanie_ponowienia,
            faktura_id=wiersz.id,
            opis=f"Podsumowanie ponowienia wysyłki faktury {wiersz.numer}",
        )

    def _pokaz_potwierdzenie_ponowienia(self, podsumowanie) -> None:
        """Krok 2: dialog z numerem, środowiskiem próby, datą P_1 i ostrzeżeniem z usługi. Po akceptacji zleca wysyłkę."""
        dialog = PotwierdzeniePonowieniaDialog(podsumowanie, parent=self)
        if dialog.exec() != PotwierdzeniePonowieniaDialog.DialogCode.Accepted:
            return
        self._zlecenia_w_locie += 1
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_PONOW,
            potwierdzone_w_dialogu(self._watek, polecenia.ponow_wysylke_zapisanej),
            opis=f"Ponowienie wysyłki faktury {podsumowanie.numer} ({podsumowanie.srodowisko or ''})",
            faktura_id=podsumowanie.faktura_id,
            forma_zaplaty=dialog.forma_zaplaty() or None,
        )

    def _pokaz_wynik_ponowienia(self, wynik) -> None:
        """Wynik ponowienia wysyłki: status i numer KSeF jak w CLI. Księgowanie domyka osobno, jak po każdej przyjętej fakturze."""
        linie = [f"Faktura {wynik.numer}: wysłano zapisaną treść bez zmian, status {wynik.status}."]
        if wynik.nr_ksef:
            linie.append(f"Numer KSeF: {wynik.nr_ksef}.")
        if wynik.ostrzezenie_pliku_upo:
            linie.append(f"UWAGA: UPO nie zapisano do pliku: {wynik.ostrzezenie_pliku_upo}")
        linie += [f"OSTRZEŻENIE (sekrety): {o}" for o in wynik.ostrzezenia_bezpieczenstwa]
        linie.append("Księgowanie domknij przyciskiem „Dokończ księgowanie”.")
        if wynik.plan_do_wznowienia is not None:
            linie.append(
                f"Plan cykliczny nr {wynik.plan_do_wznowienia} stoi w „wystawiana”: "
                f"domknij go poleceniem `python -m eliczydlo faktury plan wznow --id {wynik.plan_do_wznowienia}` (bez wysyłki)."
            )
        QMessageBox.information(
            self, "Ponowienie wysyłki", "\n".join(linie) + "\nDowód: wpisy w dzienniku zdarzeń."
        )

    def _zamknij_szkic(self) -> None:
        """Zamknięcie szkicu po próbie, której nie da się ponowić: ta sama usługa co `faktury zamknij-szkic` i strona
        (`polecenia.zamknij_szkic_nie_do_ponowienia`). Dialog zbiera uzasadnienie i pisemną frazę z numerem i środowiskiem
        próby; anulowanie nic nie zleca. Odpytanie KSeF idzie na wątku roboczym, a odmowę pokazuje usługa."""
        wiersz = self._zaznaczony_wiersz()
        if wiersz is None or not wiersz.zamkniecie_mozliwe:
            return
        srodowisko = wiersz.srodowisko_proby
        dialog = ZamknijSzkicDialog(
            wiersz.numer,
            srodowisko,
            polecenia.fraza_zamkniecia_szkicu(srodowisko, wiersz.numer),
            parent=self,
        )
        if dialog.exec() != ZamknijSzkicDialog.DialogCode.Accepted:
            return
        self._zlecenia_w_locie += 1
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAMKNIJ_SZKIC,
            potwierdzone_w_dialogu(self._watek, polecenia.zamknij_szkic_nie_do_ponowienia),
            opis=f"Zamknięcie szkicu {wiersz.numer}" + ("" if srodowisko is None else f" ({srodowisko})"),
            faktura_id=wiersz.id,
            uzasadnienie=dialog.uzasadnienie(),
            potwierdzono=True,
        )

    def _pokaz_wynik_zamkniecia_szkicu(self, wynik) -> None:
        """Wynik zamknięcia: faktura odrzucona z powodem, dowód w dzienniku. Pokazuje numer i powód z usługi."""
        r = wynik.rozstrzygniecie
        QMessageBox.information(
            self,
            "Zamknięcie szkicu",
            f"Szkic {r.numer} zamknięty jako odrzucony z powodem. Faktura nie jest w obrocie.\n"
            f"Powód: {r.powod}\n"
            f"{wynik.zamiast}\n"
            "Dowód: wpis faktura_szkic_zamkniety w dzienniku zdarzeń.",
        )

    def _doslij_do_ksef(self) -> None:
        """Dosyłka wszystkich faktur offline: ta sama funkcja co `ksef dosylka`
        (`polecenia.wykonaj_ksef_dosylke`). Środowisko bierze okno ze swoich ustawień,
        tak jak pobranie i wystawienie, a dialog pokazuje je przed wysyłką. Wysyłka idzie
        na wątku roboczym; w trybie zdalnym dostaje potwierdzenie z dialogu."""
        srodowisko = self._stan.ksef_srodowisko
        dialog = PotwierdzenieDosylkiDialog(srodowisko, parent=self)
        if dialog.exec() != PotwierdzenieDosylkiDialog.DialogCode.Accepted:
            return
        self._zlecenia_w_locie += 1
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_DOSYLKA,
            potwierdzone_w_dialogu(self._watek, polecenia.wykonaj_ksef_dosylke),
            opis=f"Dosłanie faktur offline do KSeF ({srodowisko})",
            srodowisko=srodowisko,
        )

    def _pokaz_wynik_dosylki(self, pozycje) -> None:
        if not pozycje:
            QMessageBox.information(
                self, "Doślij do KSeF", "Brak faktur w trybie offline czekających na dosłanie."
            )
            return
        QMessageBox.information(self, "Doślij do KSeF", self._tekst_wyniku_dosylki(pozycje))

    @staticmethod
    def _tekst_wyniku_dosylki(pozycje) -> str:
        """Tekst okna po dosyłce. Czyta te same pola co CLI (`__main__._wypisz_pozycje_dosylki`):
        brak wpisu KPiR, brak dekretu, błąd domknięcia, odmowa odświeżenia PDF i ostrzeżenia o sekretach
        są widoczne. Zdanie o kolumnie 3 pada tylko przy pozycji, w której kolumnę faktycznie uzupełniono."""
        linie: list[str] = []
        ostrzezenia = next(
            (p.dosylka.ostrzezenia_bezpieczenstwa for p in pozycje if p.dosylka.ostrzezenia_bezpieczenstwa),
            (),
        )
        linie += [f"OSTRZEŻENIE (sekrety): {o}" for o in ostrzezenia]
        for pozycja in pozycje:
            wynik = pozycja.dosylka
            if wynik.status == "pominieta":
                linie.append(f"{wynik.numer}: POMINIĘTA ({wynik.powod_pominiecia})")
                continue
            zdanie = f"{wynik.numer}: {wynik.status}"
            if wynik.nr_ksef:
                zdanie += f", numer KSeF {wynik.nr_ksef}"
            if wynik.powod_odrzucenia:
                zdanie += f" (odrzucona przez KSeF: {wynik.powod_odrzucenia})"
            if wynik.storno_nieudane:
                zdanie += f"; NIE UDAŁO SIĘ zdjąć ujęcia: {wynik.storno_nieudane}"
            linie.append(zdanie)
            if pozycja.nadrobienie and wynik.status == "odrzucona" and not wynik.storno_nieudane:
                linie.append("  Zdjęto zaległe ujęcie.")
            if wynik.status == "odrzucona" and pozycja.polecenie_zastepcze:
                linie.append(f"  Wystaw fakturę zastępczą poleceniem: {pozycja.polecenie_zastepcze}.")
            if pozycja.blad_domkniecia:
                linie.append(
                    f"  BŁĄD: kolumna 3 KPiR NIE uzupełniona: {pozycja.blad_domkniecia}. Ponów dosyłkę, nadrobi ją."
                )
            elif pozycja.blad_eksportu:
                linie.append(f"  BŁĄD: {pozycja.blad_eksportu}")
            elif wynik.nr_ksef and pozycja.brak_wpisu_kpir:
                linie.append(
                    "  UWAGA: brak wpisu KPiR — kolumna 3 NIE uzupełniona. "
                    "Dopisz wpisy przyciskiem „Dokończ księgowanie”."
                )
            elif wynik.nr_ksef and pozycja.brak_dekretu:
                linie.append(
                    "  UWAGA: faktury nie ma w księgach (brak dekretu) — kolumna 3 NIE uzupełniona. "
                    "Dokończ przyciskiem „Dokończ księgowanie”."
                )
            elif pozycja.uzupelniono_teraz:
                linie.append(f"  Kolumna 3 KPiR uzupełniona numerem KSeF {wynik.nr_ksef}.")
            elif pozycja.kolumna_juz_wypelniona:
                linie.append("  Kolumna 3 KPiR była już uzupełniona.")
            if pozycja.wizualizacja.zapisano:
                linie.append("  PDF odświeżony numerem KSeF.")
            elif pozycja.wizualizacja.powod_odmowy:
                linie.append(f"  UWAGA — PDF NIE ZOSTAŁ ODŚWIEŻONY: {pozycja.wizualizacja.powod_odmowy}")
        return "\n".join(linie) + "\nDowód: wpisy w dzienniku zdarzeń."

    def _przypadek_offline(self) -> None:
        """Przypadek i data zakończenia przyczyny dla zaznaczonej faktury offline:
        ta sama funkcja co `ksef przypadek`. Dialog nie ma wartości domyślnych,
        a anulowanie nie zleca niczego."""
        wiersz = self._zaznaczony_wiersz()
        if wiersz is None or wiersz.status != "offline":
            return
        dialog = PrzypadekOfflineDialog(wiersz.numer, parent=self)
        if dialog.exec() != PrzypadekOfflineDialog.DialogCode.Accepted:
            return
        przypadek = dialog.przypadek()
        zakonczono = dialog.zakonczono()
        poczatek = dialog.poczatek()
        self._zlecenia_w_locie += 1
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_PRZYPADEK,
            polecenia.zadeklaruj_przypadek_offline,
            faktura_id=wiersz.id,
            opis=f"Przypadek trybu offline faktury {wiersz.numer}",
            offline_przypadek=przypadek,
            zakonczono=zakonczono,
            poczatek=poczatek,
        )

    def _zdejmij_ujecie(self) -> None:
        """Zdjęcie ujęcia zaznaczonej faktury odrzuconej, której storno się nie udało: ta sama funkcja co
        `ksef zdejmij-ujecie` i strona (`polecenia.zdejmij_ujecie_odrzuconej`). Pytanie przed zleceniem; nic nie
        zleca, gdy właściciel odpowie nie."""
        wiersz = self._zaznaczony_wiersz()
        if wiersz is None or wiersz.status != "odrzucona":
            return
        odpowiedz = QMessageBox.question(
            self,
            "Zdjęcie ujęcia",
            f"Zdjąć ujęcie odrzuconej faktury {wiersz.numer} z ksiąg? Wpisy w KPiR, rejestrze VAT i dekrety zostaną "
            "wycofane. Sprzedaż się odbyła, więc potem wystaw fakturę zastępczą.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._zlecenia_w_locie += 1
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZDEJMIJ_UJECIE,
            potwierdzone_w_dialogu(self._watek, polecenia.zdejmij_ujecie_odrzuconej),
            faktura_id=wiersz.id,
            opis=f"Zdjęcie ujęcia faktury {wiersz.numer}",
        )

    def _pokaz_wynik_zdjecia_ujecia(self, wynik) -> None:
        """Wynik zdjęcia ujęcia: co zdjęto i czy eksport przeszedł. Sprzedaż zostaje, więc mówi o zastępczej."""
        zdania = [f"Ujęcie odrzuconej faktury {wynik.numer} zdjęte: wpisy w księgach wycofane."]
        if wynik.blad_eksportu:
            zdania.append(f"Eksport nie przeszedł: {wynik.blad_eksportu}")
        zdania.append(f"Wystaw fakturę zastępczą poleceniem: {wynik.polecenie_zastepcze}.")
        QMessageBox.information(self, "Zdjęcie ujęcia", "\n".join(zdania))

    def _srodowisko_offline(self) -> None:
        """Środowisko KSeF zaznaczonej faktury offline: ta sama funkcja co `ksef srodowisko-offline`.
        Pierwsza pozycja to „wybierz”, nie środowisko, więc Enter bez wyboru nic nie zapisuje. Anulowanie
        też nic nie zapisuje. Zmiana już zapisanego środowiska wymaga potwierdzenia starego i nowego; zapis
        można poprawić tylko przed pierwszą próbą wysyłki (potem usługa odmawia)."""
        wiersz = self._zaznaczony_wiersz()
        if wiersz is None or wiersz.status != "offline":
            return
        srodowisko, ok = QInputDialog.getItem(
            self,
            "Środowisko offline",
            f"W jakim środowisku KSeF wystawiono fakturę {wiersz.numer}? "
            f"Obecnie zapisane środowisko: {wiersz.srodowisko_offline or 'brak'}. "
            "Zapis można poprawić tylko przed pierwszą próbą wysyłki.",
            ["(wybierz środowisko)", "test", "prod"],
            0,
            False,
        )
        if not ok:
            return
        if srodowisko not in ("test", "prod"):
            QMessageBox.information(
                self, "Środowisko offline", "Nic nie zapisano. Wybierz test albo prod."
            )
            return
        zapisane = wiersz.srodowisko_offline
        zmiana = zapisane is not None and zapisane != srodowisko
        if zmiana:
            odpowiedz = QMessageBox.question(
                self,
                "Zmiana środowiska offline",
                f"Faktura {wiersz.numer} ma już zapisane środowisko.\n\n"
                f"Stare: {zapisane}\nNowe: {srodowisko}\n\n"
                "Dosyłka wyśle fakturę tylko do nowego środowiska. Jeśli faktura miała już próbę wysyłki, "
                "program zmiany nie zapisze.",
            )
            if odpowiedz != QMessageBox.StandardButton.Yes:
                return
        self._zlecenia_w_locie += 1
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_SRODOWISKO,
            polecenia.ustaw_srodowisko_offline,
            faktura_id=wiersz.id,
            opis=f"Środowisko offline faktury {wiersz.numer}",
            srodowisko=srodowisko,
            potwierdzono_zmiane=zmiana,
        )

    def _rodzaj_zal15(self) -> None:
        """Rodzaj (towar albo usługa) pozycji z załącznikiem nr 15 zaznaczonej faktury wystawionej: ta sama funkcja co
        `faktury rodzaj-zal15`. Numer pozycji i rodzaj wpisuje człowiek, bez wartości domyślnych; anulowanie nic nie
        zapisuje, a odmowę (pozycja bez załącznika nr 15, faktura niewystawiona) pokazuje usługa."""
        wiersz = self._zaznaczony_wiersz()
        if wiersz is None:
            return
        lp, ok = QInputDialog.getInt(
            self,
            "Rodzaj z załącznika nr 15",
            f"Numer pozycji (lp) na fakturze {wiersz.numer}:",
            0,
            0,
            9999,
        )
        if not ok:
            return
        if lp == 0:
            QMessageBox.information(self, "Rodzaj z załącznika nr 15", "Nic nie zapisano. Podaj numer pozycji.")
            return
        rodzaj, ok = QInputDialog.getItem(
            self,
            "Rodzaj z załącznika nr 15",
            f"Czy pozycja {lp} faktury {wiersz.numer} to towar, czy usługa? Program nie zgaduje.",
            ["(wybierz rodzaj)", "towar", "usluga"],
            0,
            False,
        )
        if not ok:
            return
        if rodzaj not in ("towar", "usluga"):
            QMessageBox.information(self, "Rodzaj z załącznika nr 15", "Nic nie zapisano. Wybierz towar albo usługę.")
            return
        self._zapis_rodzaju_zal15 = (wiersz.numer, lp, rodzaj)
        self._zlecenia_w_locie += 1
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_RODZAJ_ZAL15,
            polecenia.ustaw_rodzaj_zal15_faktury,
            faktura_id=wiersz.id,
            opis=f"Rodzaj pozycji {lp} z załącznika nr 15, faktura {wiersz.numer}",
            lp=lp,
            rodzaj=rodzaj,
        )

    def _pokaz_wynik_przypadku(self, wynik) -> None:
        zdania = [
            f"Faktura {wynik.numer}: przypadek "
            f"{wynik.offline_przypadek or 'offline24 (bez przypadku)'}."
        ]
        if wynik.zakonczono is not None:
            zdania.append(f"Zakończenie przyczyny z komunikatu MF: {wynik.zakonczono.isoformat()}.")
        if wynik.termin_dosylki is not None:
            zdania.append(f"Termin dosyłki: {wynik.termin_dosylki.isoformat()}.")
        zdania.append("Dowód: wpis faktura_offline_przypadek w dzienniku zdarzeń.")
        QMessageBox.information(self, "Przypadek trybu offline", "\n".join(zdania))

    def _zaplata_kasowa(self) -> None:
        """Zapłata spoza wyciągu za zaznaczoną fakturę na metodzie kasowej: ta sama funkcja co
        `podatki vat-kasowy zaplata` (`polecenia.zaplac_fakture_kasowo`). Dialog nie ma wartości
        domyślnych, a anulowanie nie zapisuje niczego."""
        wiersz = self._zaznaczony_wiersz()
        if wiersz is None:
            return
        dialog = ZaplataKasowaDialog(
            "Zapłata na metodzie kasowej",
            wiersz.numer,
            "Wpisz dzień otrzymania zapłaty i kwotę brutto. Usługa sprawdzi, czy faktura jest na metodzie "
            "kasowej i czy zapłaty nie przekraczają brutto.",
            parent=self,
        )
        if dialog.exec() != ZaplataKasowaDialog.DialogCode.Accepted:
            return
        dzien, kwota = dialog.zaplata()
        self._zlecenia_w_locie += 1
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAPLATA_KASOWA,
            polecenia.zaplac_fakture_kasowo,
            faktura_id=wiersz.id,
            data_zaplaty=dzien,
            kwota=kwota,
            opis=f"Zapłata na metodzie kasowej faktury {wiersz.numer}",
        )

    def _lista_zaplat_kasowych(self) -> None:
        """Lista zapłat wpisanych ręcznie: ta sama funkcja co `podatki vat-kasowy lista`. Wynik pokazuje dialog,
        z którego zaznaczoną zapłatę można cofnąć."""
        self._zlecenia_w_locie += 1
        self._ustaw_zajety(True)
        self._kontekst.wyslij(self._watek, _POL_LISTA_ZAPLAT, polecenia.lista_zaplat_kasowych)

    def _pokaz_zaplaty_kasowe(self, zaplaty):
        dialog = ListaZaplatKasowychDialog(zaplaty, parent=self)
        if dialog.exec() != ListaZaplatKasowychDialog.DialogCode.Accepted:
            return
        wybrana = dialog.wybrana()
        if wybrana is None:
            return
        rodzaj, zaplata_id = wybrana
        self._zlecenia_w_locie += 1
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_COFNIJ_ZAPLATE,
            potwierdzone_w_dialogu(self._watek, polecenia.cofnij_zaplate_kasowa),
            rodzaj=rodzaj,
            zaplata_id=zaplata_id,
            opis=f"Cofnięcie zapłaty kasowej nr {zaplata_id} ({rodzaj})",
        )

    def _pokaz_cofniecie_zaplaty(self, wynik):
        QMessageBox.information(
            self,
            "Cofnięcie zapłaty kasowej",
            f"Usunięto zapłatę {wynik.kwota_brutto} zł z dnia {wynik.data_zaplaty} za fakturę "
            f"{wynik.numer_faktury}. Ślad zostaje w dzienniku zdarzeń."
            + (f"\n\n{wynik.uwaga}" if wynik.uwaga else ""),
        )

    def _dodaj_raport_kasy(self) -> None:
        dialog = RaportKasyDialog(parent=self)
        if dialog.exec() != RaportKasyDialog.DialogCode.Accepted:
            return
        parametry = dialog.parametry()
        self._zlecenia_w_locie += 1
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_RAPORT_KASY,
            polecenia.zapisz_raport_kasy,
            data_raportu=parametry["data_raportu"],
            brutto=parametry["brutto"],
            stawka=parametry["stawka"],
            potwierdz_druga_kase=dialog.potwierdz_druga_kase(),
            opis=f"Raport kasy (RO) z dnia {parametry['data_raportu'] or 'bez daty'}",
        )

    def _usun_raport_kasy(self) -> None:
        numer, zatwierdzono = QInputDialog.getText(
            self,
            "Usunięcie raportu kasy (RO)",
            "Numer raportu do usunięcia, np. RO/2026/0003:",
        )
        if not zatwierdzono or not numer.strip():
            return
        self._zlecenia_w_locie += 1
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_USUN_RAPORT_KASY,
            potwierdzone_w_dialogu(self._watek, polecenia.usun_raport_kasy),
            dowod=numer.strip(),
            opis=f"Usunięcie raportu kasy {numer.strip()}",
        )

    def _storno_raportu_kasy(self) -> None:
        numer, zatwierdzono = QInputDialog.getText(
            self,
            "Storno raportu kasy (RO)",
            "Numer raportu do storna, np. RO/2026/0003:",
        )
        if not zatwierdzono or not numer.strip():
            return
        data, zatwierdzono = QInputDialog.getText(
            self,
            "Storno raportu kasy (RO)",
            "Dzień storna w formacie RRRR-MM-DD (nie przed dniem raportu):",
        )
        if not zatwierdzono or not data.strip():
            return
        self._zlecenia_w_locie += 1
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_STORNO_RAPORT_KASY,
            potwierdzone_w_dialogu(self._watek, polecenia.storno_raportu_kasy),
            dowod=numer.strip(),
            data_storna=data.strip(),
            opis=f"Storno raportu kasy {numer.strip()}",
        )

    def _pokaz_wynik_raportu_kasy(self, wynik) -> None:
        QMessageBox.information(self, "Raport kasy (RO)", wynik.opis)

    def _pokaz_pusto_lub_nie(self, faktury) -> None:
        if not faktury:
            rok = self._stan.rok_podatkowy
            self._pusty_stan.ustaw(
                STAN_INFORMACJA,
                "pusty-dokumenty",
                "Pierwsze uruchomienie",
                f"Brak faktur sprzedaży w roku {rok}.",
                "Wystaw pierwszą fakturę przyciskiem „Nowa faktura” w pasku "
                "narzędzi powyżej albo przyciskiem obok ilustracji.",
            )
            self._pokazano_pusty_stan(True)
        else:
            self._pokazano_pusty_stan(False)

    def _pokazano_pusty_stan(self, pokazano: bool) -> None:
        self._pusty_stan.setVisible(pokazano)
        self._tabela.setVisible(not pokazano)

    def _ustaw_przycisk_przerwane_wysylki(self, proby: list[sqlite3.Row]) -> None:
        # Lista zapamiętywana, bo `_ustaw_zajety` musi umieć przeliczyć
        # ten przycisk bez ponownego zapytania do bazy — inaczej zdjęcie
        # zajętości kasowałoby licznik w napisie.
        self._otwarte_proby = proby
        liczba = len(proby)
        self._przycisk_przerwane_wysylki.setEnabled(not self._zajety and liczba > 0)
        self._przycisk_przerwane_wysylki.setText(
            f"Przerwane wysyłki ({liczba})" if liczba else "Przerwane wysyłki"
        )

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        #: `_wynik_gotowy` wyżej ma tę zapadkę, `_blad` jej nie
        # miała — błąd zaległego zlecenia (z podmiotu, który właściciel
        # już opuścił) pokazywałby okno komunikatu opisujące podmiot,
        # który nie jest już na ekranie.
        if not self._kontekst.przyjmij(id_polecenia):
            return
        # Stan 1 schodzi RÓWNIEŻ po błędzie — inaczej nieudany odczyt
        # zostawiałby ekran zajęty i nie dałoby się nawet spróbować
        # ponownie („Odśwież" byłoby wyłączone).
        self._zlecenie_wrocilo()
        if id_polecenia in (_POL_PONOW, _POL_DOSYLKA) and isinstance(wyjatek, httpx.TransportError):
            # Zerwane połączenie nie mówi, czy KSeF przyjął fakturę: zdanie zamiast surowego wyjątku transportu.
            QMessageBox.warning(self, "Wysyłka niedokończona", ZDANIE_WYSYLKA_NIEZNANA)
        else:
            pokaz_blad_domenowy(self, wyjatek)
        # Po błędzie zapisu lista czyta stan od nowa, żeby pokazać, co zdążyło dojść do bazy.
        if id_polecenia in (_POL_PONOW, _POL_DOSYLKA, _POL_DOKONCZ, _POL_ZAMKNIJ_SZKIC):
            self.odswiez()

    def _zlecenie_wrocilo(self) -> None:
        """Jedna odpowiedź (wynik ALBO błąd) mniej w locie. Zajętość
        schodzi dopiero, gdy wróci komplet — `max(0, ...)` broni przed
        zejściem poniżej zera, gdyby licznik został wyzerowany przez
        `_podmiot_zmieniony` między zleceniem a odpowiedzią."""
        self._zlecenia_w_locie = max(0, self._zlecenia_w_locie - 1)
        if self._zlecenia_w_locie == 0:
            self._ustaw_zajety(False)

    def _ustaw_zajety(self, zajety: bool) -> None:
        """Stan 1 (Ładowanie) — wzorzec `faktury_zakup.py::_ustaw_zajety`.

        Bez niego w trakcie odczytu przyciski zostawałyby klikalne, a tabela
        wyglądałaby jak zaktualizowana: stan 1 byłby nieodróżnialny od stanu 2
        sprzed odświeżenia. Tabela CELOWO zostaje z poprzednią treścią
        — to przyciski
        niosą informację, że coś jest w toku, bo wyczyszczenie tabeli na
        czas ładowania mrugałoby pustką przy każdym odświeżeniu."""
        self._zajety = zajety
        self._przycisk_nowa.setEnabled(not zajety)
        self._przycisk_odswiez.setEnabled(not zajety)
        self._przycisk_raport_kasy.setEnabled(not zajety)
        self._przycisk_usun_raport_kasy.setEnabled(not zajety)
        self._przycisk_storno_raportu_kasy.setEnabled(not zajety)
        self._przycisk_dosylka.setEnabled(not zajety)
        self._przycisk_zaplaty_kasowe.setEnabled(not zajety)
        self._selekcja_zmieniona()
        self._ustaw_przycisk_przerwane_wysylki(self._otwarte_proby)
        if zajety:
            self._zaslona.pokaz("Wczytywanie danych…")
        else:
            self._zaslona.ukryj()

    def _selekcja_zmieniona(self) -> None:
        wiersz = self._zaznaczony_wiersz()
        self._przycisk_pdf.setEnabled(
            not self._zajety and wiersz is not None and wiersz.sciezka_pdf is not None
        )
        self._przycisk_dokoncz.setEnabled(
            not self._zajety and wiersz is not None and bool(wiersz.braki_ksiegowania)
        )
        self._przycisk_ponow.setEnabled(
            not self._zajety and wiersz is not None and wiersz.ponowienie_mozliwe
        )
        self._przycisk_zamknij_szkic.setEnabled(
            not self._zajety and wiersz is not None and wiersz.zamkniecie_mozliwe
        )
        self._przycisk_kurs.setEnabled(
            not self._zajety and wiersz is not None and wiersz.potrzebuje_kursu
        )
        self._przycisk_zadekretuj.setEnabled(not self._zajety and wiersz is not None)
        # Plików XML/PDF okno nie sprawdza (model ich nie niesie) — braki
        # i szkic odmawiają z usługi, która to wie (`uslugi.mail`).
        self._przycisk_email.setEnabled(not self._zajety and wiersz is not None)
        self._przycisk_wezwanie.setEnabled(not self._zajety and wiersz is not None)
        self._przycisk_przypadek.setEnabled(
            not self._zajety and wiersz is not None and wiersz.status == "offline"
        )
        self._przycisk_zdejmij.setEnabled(
            not self._zajety and wiersz is not None and wiersz.status == "odrzucona"
        )
        self._przycisk_srodowisko.setEnabled(
            not self._zajety and wiersz is not None and wiersz.status == "offline"
        )
        self._przycisk_rodzaj_zal15.setEnabled(
            not self._zajety and wiersz is not None and wiersz.status in ("wyslana", "przyjeta", "offline")
        )
        self._przycisk_zaplata_kasowa.setEnabled(not self._zajety and wiersz is not None)

    def _zaznaczony_wiersz(self):
        indeksy = self._tabela.selectionModel().selectedRows()
        if not indeksy:
            return None
        return self._model.wiersz(indeksy[0].row())

    def _otworz_pdf(self) -> None:
        wiersz = self._zaznaczony_wiersz()
        if wiersz is None or not wiersz.sciezka_pdf:
            return
        if self._pobieracz is not None:
            self._pobieracz.otworz(wiersz.sciezka_pdf, nazwa_rodzaju="PDF")
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(wiersz.sciezka_pdf)):
            QMessageBox.warning(
                self, "Nie udało się otworzyć PDF", f"Ścieżka: {wiersz.sciezka_pdf}"
            )

    def _wyslij_email(self) -> None:
        """Zlecenie wysyłki faktury e-mailem — ten sam adapter co CLI
        `faktury email` i POST strony (`polecenia.wyslij_fakture_email`).
        Dialog pyta o odbiorców i treść; anulowanie nie zleca niczego.
        Polecenie jest na liście `WYMAGAJA_POTWIERDZENIA`, bo list wychodzi
        poza księgę — w trybie zdalnym `potwierdzone_w_dialogu` dokłada
        potwierdzenie, w lokalnym potwierdzeniem jest sam dialog."""
        wiersz = self._zaznaczony_wiersz()
        if wiersz is None:
            return
        dialog = WyslijFaktureMailaDialog(wiersz.numer, parent=self)
        if dialog.exec() != WyslijFaktureMailaDialog.DialogCode.Accepted:
            return
        odbiorcy = dialog.odbiorcy()
        if not odbiorcy:
            return
        # Stan 1 również dla akcji sieciowej — dwukrotne kliknięcie nie
        # zleca tego samego listu dwa razy (wzorzec `_dokoncz_ksiegowanie`).
        self._zlecenia_w_locie += 1
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_EMAIL,
            potwierdzone_w_dialogu(self._watek, polecenia.wyslij_fakture_email),
            wiersz.id,
            opis=f"Wysyłka faktury sprzedaży {wiersz.numer} e-mailem",
            odbiorcy=odbiorcy,
            tresc=dialog.tresc(),
        )

    def _wyslij_wezwanie(self) -> None:
        """Krok 1 dwuetapowej akcji: Adapter okna przygotowuje wyliczenie
        (odczyt, nic nie zapisuje) — dialog otwiera się już z gotowymi
        odsetkami; wystawienie idzie drugim zleceniem dopiero po
        zatwierdzeniu (stan 1 jak w `_wyslij_email`)."""
        wiersz = self._zaznaczony_wiersz()
        if wiersz is None:
            return
        self._zlecenia_w_locie += 1
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_WEZWANIE_PRZYGOTUJ,
            polecenia.przygotuj_wezwanie_do_zaplaty,
            wiersz.id,
            None,
            opis=f"Przygotowanie wezwania do zapłaty (faktura id {wiersz.id})",
        )

    def _pokaz_wezwanie(self, propozycja) -> None:
        """Krok 2: dialog zbiera decyzje (rekompensata, kurs euro,
        termin); wystawienie idzie przez wątek roboczy dopiero po
        `Accepted`, jak każde zlecenie ekranu."""
        dialog = WezwanieDoZaplatyDialog(
            self._cfg,
            self._watek,
            propozycja,
            parent=self,
            client_testowy=self._http_klient_testowy,
        )
        kod = dialog.exec()
        if kod != WezwanieDoZaplatyDialog.DialogCode.Accepted:
            dialog.deleteLater()
            return
        wartosci = dialog.wartosci()
        dialog.deleteLater()
        wiersz = self._zaznaczony_wiersz()
        if wiersz is None:
            return
        self._zlecenia_w_locie += 1
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_WEZWANIE_WYSTAW,
            polecenia.wystaw_wezwanie_do_zaplaty,
            wiersz.id,
            opis=(
                f"Wystawienie wezwania do zapłaty dla faktury {propozycja.numer}"
            ),
            **wartosci,
        )

    def _pokaz_wynik_wezwania(self, wynik) -> None:
        QMessageBox.information(
            self,
            "Wezwanie do zapłaty",
            opis_wyniku(wynik),
        )

    def _pokaz_wynik_emaila(self, wynik) -> None:
        QMessageBox.information(
            self,
            "Wysłano e-mailem",
            f"Faktura {wynik.numer} poszła do: {', '.join(wynik.odbiorcy)}\n"
            f"Załączniki: {', '.join(wynik.zalaczniki)}\n"
            "Dowód: wpis faktura_email_wyslana w dzienniku zdarzeń.",
        )

    def _uzupelnij_kurs(self) -> None:
        """Kurs KPiR z NBP faktury sprzedaży w walucie bez kursu: ta sama funkcja co CLI
        `kurs uzupelnij --sprzedaz` i strona. Odmowy (brak tabeli, kurs już jest) wpadają w `_blad`."""
        wiersz = self._zaznaczony_wiersz()
        if wiersz is None or not wiersz.potrzebuje_kursu:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_KURS,
            polecenia.uzupelnij_kurs_sprzedazy,
            wiersz.id,
            opis=f"Uzupełnienie kursu faktury sprzedaży {wiersz.numer}",
            z_nbp=True,
        )

    def _pokaz_wynik_kursu(self, wynik) -> None:
        QMessageBox.information(
            self,
            "Kurs uzupełniony",
            f"Uzupełniono kurs KPiR faktury sprzedaży {wynik.numer_faktury}: {wynik.kurs} "
            f"(z NBP, tabela {wynik.tabela} z dnia {wynik.data_publikacji.isoformat()}).\n"
            f"Netto w złotych dla KPiR: {wynik.netto_pln_kpir} zł.\n"
            "Wpis do KPiR dopisuje „Dokończ księgowanie”.",
        )

    def _dokoncz_ksiegowanie(self) -> None:
        """Tor KPiR dopisuje wpis KPiR, tor ksiąg DEKRET — rozgałęzia
        adapter `polecenia.dokoncz_ksiegowanie` (reguła 4, ta sama para
        funkcji, co `faktury dokoncz-ksiegowanie`).

        Dekret zakłada rozrachunek z odbiorcą, więc tor ksiąg pyta
        najpierw o termin płatności — dialogiem z polem BEZ wartości
        początkowej. Faktura sprzed awarii nie niesie terminu, z którego
        dałoby się go odczytać, a dzisiejsza data znaczyłaby „płatne
        natychmiast" (reguła 5). Anulowanie dialogu nie zleca niczego.

        GTU i TP pyta tylko faktura bez zapisanych oznaczeń (sprzed migracji 0316), bez zaznaczonej wartości
        domyślnej. Zapisane oznaczenia obowiązują i ekran ich nie podsuwa."""
        wiersz = self._zaznaczony_wiersz()
        if wiersz is None or not wiersz.braki_ksiegowania:
            return
        termin = None
        gtu = None
        tp = None
        forma_zaplaty = None
        if self._ksiegi_handlowe or wiersz.oznaczenia_brak:
            dialog = DokonczenieKsiegowaniaDialog(
                wiersz.numer,
                parent=self,
                termin=self._ksiegi_handlowe,
                oznaczenia=wiersz.oznaczenia_brak,
                forma=wiersz.forma_zaplaty_wymagana,
            )
            if dialog.exec() != DokonczenieKsiegowaniaDialog.DialogCode.Accepted:
                return
            if self._ksiegi_handlowe:
                termin = dialog.termin()
            if wiersz.oznaczenia_brak:
                gtu = dialog.gtu()
                tp = dialog.tp()
            forma_zaplaty = dialog.forma_zaplaty() or None
        # Stan 1 również dla akcji zapisującej — bez tego dwukrotne
        # kliknięcie zlecało księgowanie tej samej faktury dwa razy.
        self._zlecenia_w_locie += 1
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_DOKONCZ,
            polecenia.dokoncz_ksiegowanie,
            wiersz.id,
            opis=f"Dokończenie księgowania faktury sprzedaży (id {wiersz.id})",
            termin=termin,
            gtu=gtu,
            tp=tp,
            forma_zaplaty=forma_zaplaty,
        )

    def _zadekretuj(self) -> None:
        """Tor ksiąg handlowych: sklejka faktury sprzedaży z dziennikiem
        (`polecenia.zadekretuj_fakture_sprzedazy` → `uslugi
        .ksiegi_dokumenty.zadekretuj_fakture_sprzedazy`).
        Faktura już zadekretowana odmawia z warstwy usług
        (`ksiegi.dokument_juz_zadekretowany`) — ekran jej nie powtarza własną
        kontrolą, tylko pokazuje odmowę przez `pokaz_blad_domenowy`
        (reguła 5)."""
        wiersz = self._zaznaczony_wiersz()
        if wiersz is None:
            return
        dialog = ZadekretujFaktureSprzedazyDialog(
            wiersz.numer, str(wiersz.brutto or ""), parent=self
        )
        if dialog.exec() != ZadekretujFaktureSprzedazyDialog.DialogCode.Accepted:
            return

        self._zlecenia_w_locie += 1
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZADEKRETUJ,
            polecenia.zadekretuj_fakture_sprzedazy,
            wiersz.id,
            opis=f"Zadekretowanie faktury sprzedaży (id {wiersz.id})",
            konto_przychodu=dialog.konto_przychodu(),
            termin=dialog.termin(),
            forma_zaplaty=dialog.forma_zaplaty(),
        )

    def _pokaz_wynik_zadekretowania(self, wynik) -> None:
        QMessageBox.information(
            self, "Zadekretowano", f"Zadekretowano: dekret {wynik.dekret_id}."
        )

    def _otworz_kreator(self) -> None:
        rok = self._stan.rok_podatkowy
        dialog = KreatorFakturyDialog(
            self._cfg,
            self._watek,
            self._stan,
            rok,
            parent=self,
            http_klient_testowy=self._http_klient_testowy,
        )
        dialog.faktura_wystawiona.connect(self.odswiez)
        dialog.exec()
        # Rozłącza sygnały wątku roboczego od tego (zamkniętego już)
        # dialogu natychmiast — inaczej kolejne "Nowa faktura" w tej samej
        # sesji zostawiałoby żywe, niewidoczne dialogi nadal nasłuchujące
        # `wynik_gotowy`/`blad` (wyciek połączeń Qt, nie tylko pamięci).
        dialog.deleteLater()
        self.odswiez()

    def _otworz_przerwane_wysylki(self) -> None:
        dialog = PrzerwaneWysylkiDialog(
            self._cfg,
            self._watek,
            parent=self,
            http_klient_testowy=self._http_klient_testowy,
        )
        dialog.rozstrzygnieto.connect(self.odswiez)
        dialog.exec()
        # Ten sam powód co przy `KreatorFakturyDialog` w `_otworz_kreator`:
        # rozłącza sygnały wątku roboczego od tego (zamkniętego już)
        # dialogu natychmiast, żeby kolejne otwarcie w tej samej sesji nie
        # zostawiało żywych, niewidocznych dialogów nadal nasłuchujących
        # `wynik_gotowy`/`blad`.
        dialog.deleteLater()
        self.odswiez()

    def _otworz_kartoteke(self) -> None:
        dialog = KartotekaPozycjiDialog(self._cfg, self._watek, parent=self)
        dialog.exec()
        dialog.deleteLater()

    def _otworz_szablony(self) -> None:
        dialog = SzablonyCykliczneDialog(self._cfg, self._watek, parent=self)
        dialog.exec()
        dialog.deleteLater()

    def _otworz_plany(self) -> None:
        dialog = PlanyFakturDialog(self._cfg, self._watek, self._stan, parent=self)
        dialog.plan_rozstrzygniety.connect(self.odswiez)
        dialog.exec()
        # Ten sam powód co przy `KreatorFakturyDialog` w `_otworz_kreator`:
        # rozłącza sygnały wątku roboczego od tego (zamkniętego już)
        # dialogu natychmiast, żeby kolejne otwarcie w tej samej sesji nie
        # zostawiało żywych, niewidocznych dialogów nadal nasłuchujących
        # `wynik_gotowy`/`blad`.
        dialog.deleteLater()
        self.odswiez()
