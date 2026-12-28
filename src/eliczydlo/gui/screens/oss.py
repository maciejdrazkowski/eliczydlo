"""Ekran „OSS”: procedura OSS przy sprzedaży na odległość do konsumentów w innych państwach UE
(art. 130a-130d ustawy o VAT): próg i rejestracja, kurs EBC, deklaracja VIU-DO za kwartał z
kwotami do przepisania i odnotowanie złożenia.

Ekran niczego nie liczy: stan, rejestracja, kurs, wydruk i złożenie idą przez `polecenia.*_oss`
(te same funkcje co `oss` w CLI i strona „/oss”). Każde wywołanie biegnie w wątku bazy
(`WatekBazy`), a wynik wraca sygnałem. Program niczego nie wysyła do urzędu.
"""

from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QWidget,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy, potwierdz_nieodwracalne
from eliczydlo.gui.powloka import Karta, NakladkaZajetosci, naglowek_ekranu
from eliczydlo.gui.uklady import PoleWyboruZawijane, RzadZawijany, napis_zawijany, uklad_przewijany
from eliczydlo.gui.watek_bazy import WatekBazy

_POL_STAN = "oss_stan"
_POL_REJESTRACJA = "oss_rejestracja"
_POL_KOREKTA = "oss_korekta_rejestracji"
_POL_PRZELICZ = "oss_przelicz_wiersze"
_POL_KURS = "oss_kurs_ebc"
_POL_KWOTA_SPOZA = "oss_kwota_spoza_faktur"
_POL_KWOTA_USUN = "oss_kwota_spoza_faktur_usun"
_POL_DEKLARACJA = "oss_deklaracja"
_POL_ZLOZENIE = "oss_zlozenie"
_POL_IOSS_STAN = "ioss_stan"
_POL_IOSS_ZGLOSZENIE = "ioss_zgloszenie"
_POL_IOSS_KONIEC_ZAPIS = "ioss_koniec_zapis"
_POL_IOSS_KONIEC_COFNIJ = "ioss_koniec_cofnij"
_POL_IOSS_DEKLARACJA = "ioss_deklaracja"
_POL_IOSS_EWIDENCJA = "ioss_ewidencja"
_POL_IOSS_ZLOZENIE = "ioss_zlozenie"
_POL_IOSS_ZESTAWIENIE_LISTA = "ioss_zestawienie_lista"
_POL_IOSS_ZESTAWIENIE_DODAJ = "ioss_zestawienie_dodaj"
_POL_IOSS_ZESTAWIENIE_USUN = "ioss_zestawienie_usun"
_POL_IOSS_ZESTAWIENIE_OPIS = "ioss_zestawienie_opis"
_POL_IOSS_BRAK_SPRZEDAZY = "ioss_brak_sprzedazy"
_POL_IOSS_BRAK_COFNIECIE = "ioss_brak_sprzedazy_cofnij"


def _kontener(uklad: QLayout) -> QWidget:
    """Pasek poziomy jako widget, bo karta przyjmuje widgety, nie układy."""
    kontener = QWidget()
    kontener.setLayout(uklad)
    return kontener


def _kwartaly() -> QComboBox:
    wybor = QComboBox()
    wybor.addItems(["1", "2", "3", "4"])
    return wybor


def _kwartaly_zlozenia() -> QComboBox:
    """Bez wstępnie wybranego kwartału: odnotowanie złożenia za domyślny kwartał zapisałoby zły okres."""
    wybor = QComboBox()
    wybor.addItems(["", "1", "2", "3", "4"])
    return wybor


_NAPIS_WYBIERZ_MIESIAC = "— wybierz —"


def _miesiace() -> QComboBox:
    """Lista miesięcy IOSS: pierwsza pozycja to „— wybierz —”, bez wartości domyślnej. Program nie zgaduje
    miesiąca deklaracji, więc bez wyboru nie idzie żadne zlecenie."""
    wybor = QComboBox()
    wybor.addItem(_NAPIS_WYBIERZ_MIESIAC, None)
    for m in range(1, 13):
        wybor.addItem(str(m), m)
    return wybor


def _rok_i_miesiac_ioss(rok_tekst: str, miesiac: QComboBox) -> tuple[int, int] | str:
    """Rok i miesiąc IOSS z pól okna. Zwraca krotkę albo komunikat, który mówi, czego brakuje.
    Brak miesiąca i brak roku to dwa różne komunikaty, żeby właściciel wiedział, co wpisać."""
    rok = rok_tekst.strip()
    if not rok.isdigit():
        return "Podaj rok deklaracji IOSS (liczbę, np. 2027)."
    numer = miesiac.currentData()
    if numer is None:
        return "Wybierz miesiąc deklaracji IOSS z listy (1-12)."
    return int(rok), int(numer)


class EkranOss(QWidget):
    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        # Wpis czekający na zgodę przed usunięciem: numer z pola i opis z usługi, potem usunięcie po zgodzie.
        self._usuwany_ioss_id: int | None = None
        self._opis_usuwanego_ioss = ""
        self._kontekst = PowlokaEkranu(self, watek, cfg.firma_nip, self._podmiot_zmieniony)
        # Dane zlecenia w toku, żeby komunikat po zapisie podał, co naprawdę zapisano.
        self._data_rejestracji_w_toku = ""
        self._zlozenie_w_toku: tuple[int, int] = (0, 0)

        self._naglowek = naglowek_ekranu("OSS")

        # --- próg i rejestracja ---
        self._dzien_stanu = QLineEdit()
        self._dzien_stanu.setPlaceholderText("RRRR-MM-DD")
        self._przycisk_stan = QPushButton("Pokaż stan")
        self._przycisk_stan.clicked.connect(self.pokaz_stan)
        pasek_stan = QHBoxLayout()
        pasek_stan.addWidget(QLabel("Stan na dzień"))
        pasek_stan.addWidget(self._dzien_stanu)
        pasek_stan.addWidget(self._przycisk_stan)
        pasek_stan.addStretch()
        self._karta_stan = Karta("Próg 10 000 euro i rejestracja")
        self._karta_stan.dodaj(napis_zawijany(
            "Próg liczy się osobno za rok bieżący i poprzedni (art. 22a ust. 1 pkt 3 ustawy o VAT). "
            "Po przekroczeniu albo po zgłoszeniu sprzedaż WSTO/TBE idzie w kraju konsumenta."
        ))
        self._karta_stan.dodaj(_kontener(pasek_stan))

        self._dzien_rejestracji = QLineEdit()
        self._dzien_rejestracji.setPlaceholderText("RRRR-MM-DD")
        self._potwierdz_zamkniete_rejestracja = PoleWyboruZawijane("Zapisz też, gdy dotyczy zamkniętego okresu (wiersze bez zmian)")
        self._przycisk_rejestracja = QPushButton("Zarejestruj w OSS")
        self._przycisk_rejestracja.clicked.connect(self.zarejestruj)
        pasek_rejestracja = QHBoxLayout()
        pasek_rejestracja.addWidget(QLabel("Od dnia"))
        pasek_rejestracja.addWidget(self._dzien_rejestracji)
        pasek_rejestracja.addWidget(self._potwierdz_zamkniete_rejestracja)
        pasek_rejestracja.addWidget(self._przycisk_rejestracja)
        pasek_rejestracja.addStretch()
        self._karta_rejestracja = Karta("Zgłoszenie do procedury")
        self._karta_rejestracja.dodaj(napis_zawijany(
            "Jedna otwarta rejestracja na podmiot; po zakończeniu identyfikacji można zarejestrować kolejny okres. "
            "Program niczego nie wysyła: zgłoszenie składa się w e-Urzędzie Skarbowym."
        ))
        self._karta_rejestracja.dodaj(_kontener(pasek_rejestracja))

        self._korekta_rejestracji = QLineEdit()
        self._korekta_rejestracji.setObjectName("oss_korekta_rejestracji")
        self._korekta_rejestracji.setPlaceholderText("RRRR-MM-DD")
        self._korekta_rejestracji.setToolTip("Puste pole oznacza brak zmiany daty rejestracji.")
        self._korekta_zakonczenia = QLineEdit()
        self._korekta_zakonczenia.setObjectName("oss_korekta_zakonczenia")
        self._korekta_zakonczenia.setPlaceholderText("RRRR-MM-DD")
        self._korekta_zakonczenia.setToolTip("Puste pole oznacza brak zmiany daty zakończenia identyfikacji.")
        self._przycisk_korekta = QPushButton("Popraw w OSS")
        self._przycisk_korekta.clicked.connect(self.popraw_rejestracje)
        pasek_korekta = RzadZawijany()
        pasek_korekta.addWidget(QLabel("Rejestracja od"))
        pasek_korekta.addWidget(self._korekta_rejestracji)
        pasek_korekta.addWidget(QLabel("Zakończenie"))
        self._korekta_usun_zakonczenie = QCheckBox("Usuń zakończenie")
        pasek_korekta.addWidget(self._korekta_zakonczenia)
        pasek_korekta.addWidget(self._korekta_usun_zakonczenie)
        self._korekta_potwierdz_zamkniete = PoleWyboruZawijane("Zapisz też, gdy dotyczy zamkniętego okresu (wiersze bez zmian)")
        pasek_korekta.addWidget(self._korekta_potwierdz_zamkniete)
        pasek_korekta.addWidget(self._przycisk_korekta)
        pasek_korekta.addStretch()
        self._karta_korekta = Karta("Korekta rejestracji")
        self._karta_korekta.dodaj(napis_zawijany(
            "Poprawka daty rejestracji i daty zakończenia identyfikacji (pierwszy dzień bez rejestracji). "
            "Zmiana idzie do dziennika zdarzeń i przelicza wiersze rejestru VAT."
        ))
        self._karta_korekta.dodaj(_kontener(pasek_korekta))
        self._przycisk_przelicz = QPushButton("Przelicz wiersze rejestru VAT")
        self._przycisk_przelicz.clicked.connect(self.przelicz_wiersze)
        pasek_przelicz = QHBoxLayout()
        pasek_przelicz.addWidget(self._przycisk_przelicz)
        pasek_przelicz.addStretch()
        self._karta_korekta.dodaj(_kontener(pasek_przelicz))

        # --- kurs EBC ---
        self._dzien_kursu = QLineEdit()
        self._dzien_kursu.setPlaceholderText("RRRR-MM-DD (ostatni dzień kwartału)")
        self._kurs = QLineEdit()
        self._kurs.setPlaceholderText("zł za euro, np. 4,25")
        self._zrodlo_kursu = QLineEdit()
        self._zrodlo_kursu.setPlaceholderText("adres publikacji EBC")
        self._przycisk_kurs = QPushButton("Zapisz kurs EBC")
        self._przycisk_kurs.clicked.connect(self.zapisz_kurs)
        pasek_kurs = QHBoxLayout()
        for etykieta, pole in (("Dzień", self._dzien_kursu), ("Kurs", self._kurs), ("Źródło", self._zrodlo_kursu)):
            pasek_kurs.addWidget(QLabel(etykieta))
            pasek_kurs.addWidget(pole)
        pasek_kurs.addWidget(self._przycisk_kurs)
        self._karta_kurs = Karta("Kurs EBC do przeliczenia kwot VIU-DO")
        self._karta_kurs.dodaj(_kontener(pasek_kurs))

        # --- kwota sprzedaży spoza faktur w progu ---
        self._rok_kwoty = QLineEdit()
        self._rok_kwoty.setPlaceholderText("RRRR")
        self._kwota_spoza = QLineEdit()
        self._kwota_spoza.setPlaceholderText("zł, np. 41000,00")
        self._do_dnia_kwoty = QLineEdit()
        self._do_dnia_kwoty.setPlaceholderText("RRRR-MM-DD")
        self._przycisk_kwota_spoza = QPushButton("Zapisz kwotę")
        self._przycisk_kwota_spoza.clicked.connect(self.zapisz_kwote_spoza_faktur)
        self._przycisk_kwota_usun = QPushButton("Cofnij wpis za dzień")
        self._przycisk_kwota_usun.clicked.connect(self.usun_kwote_spoza_faktur)
        pasek_kwota = QHBoxLayout()
        for etykieta, pole in (
            ("Rok", self._rok_kwoty), ("Kwota", self._kwota_spoza), ("Obejmuje do dnia", self._do_dnia_kwoty)
        ):
            pasek_kwota.addWidget(QLabel(etykieta))
            pasek_kwota.addWidget(pole)
        pasek_kwota.addWidget(self._przycisk_kwota_spoza)
        pasek_kwota.addWidget(self._przycisk_kwota_usun)
        self._karta_kwota_spoza = Karta("Sprzedaż spoza faktur w progu OSS")
        self._karta_kwota_spoza.dodaj(napis_zawijany(
            "Roczna kwota sprzedaży WSTO i TBE sprzed programu albo z paragonów, wpisana przez człowieka, bez sprzedaży, na którą wystawiono fakturę w programie (także fakturę do paragonu). Próg dolicza "
            "ją od dnia, do którego obejmuje sprzedaż; przed tym dniem nie liczy jej wcale. Zero znaczy, że takiej "
            "sprzedaży nie było. Zapis nadpisuje kwotę za ten rok, a poprzednia zostaje w dzienniku."
        ))
        self._karta_kwota_spoza.dodaj(_kontener(pasek_kwota))

        # --- deklaracja VIU-DO ---
        self._rok_deklaracji = QLineEdit()
        self._rok_deklaracji.setPlaceholderText("RRRR")
        self._kwartal_deklaracji = _kwartaly()
        self._przycisk_deklaracja = QPushButton("Pokaż deklarację")
        self._przycisk_deklaracja.clicked.connect(self.pokaz_deklaracje)
        pasek_deklaracja = QHBoxLayout()
        pasek_deklaracja.addWidget(QLabel("Rok"))
        pasek_deklaracja.addWidget(self._rok_deklaracji)
        pasek_deklaracja.addWidget(QLabel("Kwartał"))
        pasek_deklaracja.addWidget(self._kwartal_deklaracji)
        pasek_deklaracja.addWidget(self._przycisk_deklaracja)
        pasek_deklaracja.addStretch()
        self._karta_deklaracja = Karta("Deklaracja VIU-DO za kwartał")
        self._karta_deklaracja.dodaj(napis_zawijany(
            "Kwoty w euro do przepisania do e-formularza VIU-DO. Program niczego nie wysyła."
        ))
        self._karta_deklaracja.dodaj(_kontener(pasek_deklaracja))

        # --- złożenie VIU-DO ---
        self._rok_zlozenia = QLineEdit()
        self._rok_zlozenia.setPlaceholderText("RRRR")
        self._kwartal_zlozenia = _kwartaly_zlozenia()
        self._dzien_zlozenia = QLineEdit()
        self._dzien_zlozenia.setPlaceholderText("RRRR-MM-DD")
        self._identyfikator = QLineEdit()
        self._identyfikator.setObjectName("oss_identyfikator")
        self._identyfikator.setPlaceholderText("numer z UPO")
        self._identyfikator.setToolTip("Identyfikator z UPO po złożeniu. Pole nieobowiązkowe.")
        self._przycisk_zlozenie = QPushButton("Odnotuj złożenie")
        self._przycisk_zlozenie.clicked.connect(self.odnotuj_zlozenie)
        pasek_zlozenie = QHBoxLayout()
        pasek_zlozenie.addWidget(QLabel("Rok"))
        pasek_zlozenie.addWidget(self._rok_zlozenia)
        pasek_zlozenie.addWidget(QLabel("Kwartał"))
        pasek_zlozenie.addWidget(self._kwartal_zlozenia)
        pasek_zlozenie.addWidget(QLabel("Złożono"))
        pasek_zlozenie.addWidget(self._dzien_zlozenia)
        pasek_zlozenie.addWidget(self._identyfikator)
        pasek_zlozenie.addWidget(self._przycisk_zlozenie)
        self._karta_zlozenie = Karta("Odnotowanie złożenia VIU-DO")
        self._karta_zlozenie.dodaj(_kontener(pasek_zlozenie))

        # --- IOSS: procedura importu (art. 138a-138h), te same adaptery co CLI `oss ioss-*` ---
        self._numer_im = QLineEdit()
        self._numer_im.setPlaceholderText("IMxxxyyyyyyz")
        self._dzien_zgloszenia_ioss = QLineEdit()
        self._dzien_zgloszenia_ioss.setPlaceholderText("RRRR-MM-DD")
        self._posrednik_ioss = QLineEdit()
        self._posrednik_ioss.setPlaceholderText("pośrednik: nieobsługiwany, zostaw puste")
        self._przycisk_ioss_zgloszenie = QPushButton("Zgłoś IOSS")
        self._przycisk_ioss_zgloszenie.clicked.connect(self.zarejestruj_ioss)
        pasek_ioss_zgloszenie = QHBoxLayout()
        for etykieta, pole in (
            ("Numer IM", self._numer_im),
            ("Od dnia", self._dzien_zgloszenia_ioss),
            ("Pośrednik", self._posrednik_ioss),
        ):
            pasek_ioss_zgloszenie.addWidget(QLabel(etykieta))
            pasek_ioss_zgloszenie.addWidget(pole)
        pasek_ioss_zgloszenie.addWidget(self._przycisk_ioss_zgloszenie)

        # Koniec identyfikacji: data zakończenia i jej cofnięcie. Ten sam adapter co CLI `oss ioss-koniec` i strona.
        self._dzien_konca_ioss = QLineEdit()
        self._dzien_konca_ioss.setPlaceholderText("RRRR-MM-DD")
        self._przycisk_ioss_koniec = QPushButton("Zapisz koniec IOSS")
        self._przycisk_ioss_koniec.clicked.connect(self.zapisz_koniec_ioss)
        self._przycisk_ioss_koniec_cofnij = QPushButton("Cofnij koniec IOSS")
        self._przycisk_ioss_koniec_cofnij.clicked.connect(self.cofnij_koniec_ioss)
        pasek_ioss_koniec = QHBoxLayout()
        pasek_ioss_koniec.addWidget(QLabel("Ostatni dzień identyfikacji"))
        pasek_ioss_koniec.addWidget(self._dzien_konca_ioss)
        pasek_ioss_koniec.addWidget(self._przycisk_ioss_koniec)
        pasek_ioss_koniec.addWidget(self._przycisk_ioss_koniec_cofnij)
        pasek_ioss_koniec.addStretch()

        self._dzien_stanu_ioss = QLineEdit()
        self._dzien_stanu_ioss.setPlaceholderText("RRRR-MM-DD")
        self._przycisk_ioss_stan = QPushButton("Pokaż zgłoszenie i próg")
        self._przycisk_ioss_stan.clicked.connect(self.pokaz_ioss_stan)
        pasek_ioss_stan = QHBoxLayout()
        pasek_ioss_stan.addWidget(QLabel("Stan na dzień"))
        pasek_ioss_stan.addWidget(self._dzien_stanu_ioss)
        pasek_ioss_stan.addWidget(self._przycisk_ioss_stan)
        pasek_ioss_stan.addStretch()

        self._rok_ioss = QLineEdit()
        self._rok_ioss.setPlaceholderText("RRRR")
        self._miesiac_ioss = _miesiace()
        self._przycisk_ioss_deklaracja = QPushButton("Pokaż deklarację")
        self._przycisk_ioss_deklaracja.clicked.connect(self.pokaz_ioss_deklaracje)
        self._przycisk_ioss_ewidencja = QPushButton("Pokaż zestawienie IOSS za rok")
        self._przycisk_ioss_ewidencja.clicked.connect(self.pokaz_ioss_ewidencje)
        pasek_ioss_okres = QHBoxLayout()
        pasek_ioss_okres.addWidget(QLabel("Rok"))
        pasek_ioss_okres.addWidget(self._rok_ioss)
        pasek_ioss_okres.addWidget(QLabel("Miesiąc"))
        pasek_ioss_okres.addWidget(self._miesiac_ioss)
        pasek_ioss_okres.addWidget(self._przycisk_ioss_deklaracja)
        pasek_ioss_okres.addWidget(self._przycisk_ioss_ewidencja)
        pasek_ioss_okres.addStretch()

        self._dzien_zlozenia_ioss = QLineEdit()
        self._dzien_zlozenia_ioss.setPlaceholderText("RRRR-MM-DD")
        self._identyfikator_ioss = QLineEdit()
        self._identyfikator_ioss.setObjectName("oss_identyfikator_ioss")
        self._identyfikator_ioss.setPlaceholderText("numer z UPO")
        self._identyfikator_ioss.setToolTip("Identyfikator z UPO po złożeniu VIOSS-DO. Pole nieobowiązkowe.")
        self._przycisk_ioss_zlozenie = QPushButton("Odnotuj złożenie VIOSS-DO")
        self._przycisk_ioss_zlozenie.clicked.connect(self.odnotuj_ioss_zlozenie)
        pasek_ioss_zlozenie = QHBoxLayout()
        pasek_ioss_zlozenie.addWidget(QLabel("Złożono"))
        pasek_ioss_zlozenie.addWidget(self._dzien_zlozenia_ioss)
        pasek_ioss_zlozenie.addWidget(self._identyfikator_ioss)
        pasek_ioss_zlozenie.addWidget(self._przycisk_ioss_zlozenie)

        self._karta_ioss = Karta("Procedura importu IOSS (art. 138a-138h)")
        self._karta_ioss.dodaj(napis_zawijany(
            "Przesyłki do 150 euro, sprzedaż konsumentom z UE. Zgłoszenie z numerem IM. Próg 150 euro w złotych "
            "program liczy z kursu EBC z pierwszego dnia roboczego października roku poprzedniego i pokazuje w stanie IOSS. "
            "Wartości przesyłki z progiem nie porównuje: sprawdź ją przed wpisem. Faktur IOSS program nie wystawia: sprzedaż wpisuje się "
            "w zestawieniu miesięcznym. Program niczego nie wysyła."
        ))
        self._karta_ioss.dodaj(_kontener(pasek_ioss_zgloszenie))
        self._karta_ioss.dodaj(_kontener(pasek_ioss_stan))
        self._karta_ioss.dodaj(_kontener(pasek_ioss_okres))
        self._karta_ioss.dodaj(_kontener(pasek_ioss_zlozenie))

        # Zestawienie miesięczne: sprzedaż IOSS wpisuje się z miesiąca (państwo, stawka, netto w walucie, kurs
        # dla PLN), bo program nie wystawia faktury IOSS. Rok i miesiąc są z pól procedury wyżej.
        self._kraj_ioss = QLineEdit()
        self._kraj_ioss.setPlaceholderText("DE")
        self._stawka_ioss = QLineEdit()
        self._stawka_ioss.setPlaceholderText("np. 19")
        self._netto_ioss = QLineEdit()
        self._netto_ioss.setPlaceholderText("np. 120,50")
        self._waluta_ioss = QComboBox()
        self._waluta_ioss.addItems(["EUR", "PLN"])
        self._kurs_ioss = QLineEdit()
        self._kurs_ioss.setPlaceholderText("tylko PLN: zł za euro, np. 4,25")
        self._przycisk_ioss_dodaj = QPushButton("Dodaj wpis")
        self._przycisk_ioss_dodaj.clicked.connect(self.dodaj_ioss_zestawienie)
        pasek_ioss_wpis = RzadZawijany()
        kontrolka: QWidget
        for etykieta, kontrolka in (
            ("Państwo", self._kraj_ioss),
            ("Stawka %", self._stawka_ioss),
            ("Netto", self._netto_ioss),
            ("Waluta", self._waluta_ioss),
            ("Kurs", self._kurs_ioss),
        ):
            pasek_ioss_wpis.addWidget(QLabel(etykieta))
            pasek_ioss_wpis.addWidget(kontrolka)
        pasek_ioss_wpis.addWidget(self._przycisk_ioss_dodaj)
        pasek_ioss_wpis.addStretch()

        self._przycisk_ioss_lista = QPushButton("Pokaż wpisy miesiąca")
        self._przycisk_ioss_lista.clicked.connect(self.pokaz_ioss_zestawienie)
        pasek_ioss_lista = QHBoxLayout()
        pasek_ioss_lista.addWidget(self._przycisk_ioss_lista)
        pasek_ioss_lista.addStretch()

        self._id_wpisu_ioss = QLineEdit()
        self._id_wpisu_ioss.setPlaceholderText("nr wpisu z listy")
        self._przycisk_ioss_usun = QPushButton("Usuń wpis")
        self._przycisk_ioss_usun.clicked.connect(self.usun_ioss_zestawienie)
        pasek_ioss_usun = QHBoxLayout()
        pasek_ioss_usun.addWidget(QLabel("Nr wpisu"))
        pasek_ioss_usun.addWidget(self._id_wpisu_ioss)
        pasek_ioss_usun.addWidget(self._przycisk_ioss_usun)
        pasek_ioss_usun.addStretch()

        self._dzien_braku_ioss = QLineEdit()
        self._dzien_braku_ioss.setPlaceholderText("RRRR-MM-DD, po końcu miesiąca, nie później niż dziś")
        self._przycisk_ioss_brak = QPushButton("Potwierdź brak sprzedaży")
        self._przycisk_ioss_brak.clicked.connect(self.potwierdz_ioss_brak_sprzedazy)
        pasek_ioss_brak = QHBoxLayout()
        pasek_ioss_brak.addWidget(QLabel("Potwierdzono"))
        pasek_ioss_brak.addWidget(self._dzien_braku_ioss)
        pasek_ioss_brak.addWidget(self._przycisk_ioss_brak)
        self._przycisk_ioss_brak_cofnij = QPushButton("Cofnij potwierdzenie")
        self._przycisk_ioss_brak_cofnij.clicked.connect(self.cofnij_ioss_brak_sprzedazy)
        pasek_ioss_brak.addWidget(self._przycisk_ioss_brak_cofnij)
        pasek_ioss_brak.addStretch()

        self._karta_ioss.dodaj(napis_zawijany(
            "Zestawienie miesięczne: wpis to państwo, stawka tego państwa i netto w walucie. Sprzedaż do "
            "konsumenta w Polsce wpisujesz z krajem PL, a nie fakturą krajową 23 %. Wpisuj tylko przesyłki do 150 euro każda, bez wyrobów akcyzowych; "
            "program nie sprawdza progu z sumy. Kurs złotego "
            "do euro jest jeden za miesiąc. Miesiąc bez wpisu nie daje deklaracji zerowej, dopóki nie "
            "potwierdzisz braku sprzedaży."
        ))
        self._karta_ioss.dodaj(_kontener(pasek_ioss_wpis))
        self._karta_ioss.dodaj(_kontener(pasek_ioss_lista))
        self._karta_ioss.dodaj(_kontener(pasek_ioss_usun))
        self._karta_ioss.dodaj(_kontener(pasek_ioss_brak))

        # --- wynik ---
        self._wynik = QPlainTextEdit()
        self._wynik.setReadOnly(True)
        self._karta_wynik = Karta("Wynik")
        self._karta_wynik.dodaj(self._wynik, 1)

        uklad = uklad_przewijany(self)
        uklad.addWidget(self._naglowek)
        uklad.addWidget(self._karta_stan)
        uklad.addWidget(self._karta_rejestracja)
        uklad.addWidget(self._karta_korekta)
        uklad.addWidget(self._karta_kurs)
        uklad.addWidget(self._karta_kwota_spoza)
        uklad.addWidget(self._karta_deklaracja)
        uklad.addWidget(self._karta_zlozenie)
        uklad.addWidget(self._karta_ioss)
        uklad.addWidget(self._karta_wynik, 1)

        self._zajetosc = NakladkaZajetosci(self)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        for pol in (
            _POL_STAN,
            _POL_REJESTRACJA,
            _POL_KOREKTA,
            _POL_PRZELICZ,
            _POL_KURS,
            _POL_KWOTA_SPOZA,
            _POL_KWOTA_USUN,
            _POL_DEKLARACJA,
            _POL_ZLOZENIE,
            _POL_IOSS_STAN,
            _POL_IOSS_ZGLOSZENIE,
            _POL_IOSS_KONIEC_ZAPIS,
            _POL_IOSS_KONIEC_COFNIJ,
            _POL_IOSS_DEKLARACJA,
            _POL_IOSS_EWIDENCJA,
            _POL_IOSS_ZLOZENIE,
            _POL_IOSS_ZESTAWIENIE_LISTA,
            _POL_IOSS_ZESTAWIENIE_DODAJ,
            _POL_IOSS_ZESTAWIENIE_OPIS,
            _POL_IOSS_ZESTAWIENIE_USUN,
            _POL_IOSS_BRAK_SPRZEDAZY,
            _POL_IOSS_BRAK_COFNIECIE,
        ):
            router.zarejestruj(pol, self._blad)

    # --- zlecenia ---

    def pokaz_stan(self) -> None:
        tekst = self._dzien_stanu.text().strip()
        if not tekst:
            self._wynik.setPlainText("Podaj dzień (RRRR-MM-DD), na który pokazać próg.")
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek, _POL_STAN, polecenia.stan_oss, na_dzien=tekst, opis="Stan progu OSS"
        )

    def zarejestruj(self) -> None:
        tekst = self._dzien_rejestracji.text().strip()
        if not tekst:
            self._wynik.setPlainText("Podaj dzień rejestracji w OSS (RRRR-MM-DD).")
            return
        # Rejestracji nie da się w programie zmienić ani usunąć, więc data idzie do potwierdzenia przed zapisem.
        if not potwierdz_nieodwracalne(
            self,
            f"Zarejestrować w OSS od {tekst}?",
            podtytul="Od tej daty sprzedaż WSTO i TBE do konsumentów w innych państwach UE idzie w kraju konsumenta.",
            skutki=(
                "Drugiej otwartej rejestracji program nie przyjmuje, a datę poprawia korekta poniżej. Zgłoszenie do procedury "
                "składa się w e-Urzędzie Skarbowym; program niczego nie wysyła."
            ),
        ):
            return
        self._data_rejestracji_w_toku = tekst
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_REJESTRACJA,
            polecenia.zarejestruj_oss,
            data_rejestracji=tekst,
            potwierdz_zamkniete=self._potwierdz_zamkniete_rejestracja.isChecked(),
            opis="Rejestracja w OSS",
        )

    def popraw_rejestracje(self) -> None:
        rejestracja = self._korekta_rejestracji.text().strip()
        zakonczenie = self._korekta_zakonczenia.text().strip()
        usun = self._korekta_usun_zakonczenie.isChecked()
        if not rejestracja and not zakonczenie and not usun:
            self._wynik.setPlainText(
                "Podaj datę rejestracji, datę zakończenia albo zaznacz usunięcie zakończenia (RRRR-MM-DD)."
            )
            return
        # Zmiana dat przelicza wiersze rejestru VAT, więc idzie do potwierdzenia przed zapisem (jak na stronie).
        if not potwierdz_nieodwracalne(
            self,
            "Poprawić rejestrację w OSS?",
            podtytul="Zmiana dat przelicza wiersze rejestru VAT sprzedaży.",
            skutki=(
                "Wiersz w okresie złożonego JPK albo VIU-DO się nie zmieni. Program odmówi i poda listę takich faktur, "
                "a przy zaznaczonym zapisie mimo zamkniętego okresu zapisze daty i wypisze te wiersze."
            ),
        ):
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_KOREKTA,
            polecenia.korekta_rejestracji_oss,
            data_rejestracji=rejestracja,
            data_zakonczenia=zakonczenie,
            usun_zakonczenie=usun,
            potwierdz_zamkniete=self._korekta_potwierdz_zamkniete.isChecked(),
            opis="Korekta rejestracji w OSS",
        )

    def przelicz_wiersze(self) -> None:
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_PRZELICZ,
            polecenia.przelicz_wiersze_oss,
            opis="Przeliczenie wierszy rejestru VAT OSS",
        )

    def zapisz_kurs(self) -> None:
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_KURS,
            polecenia.ustaw_kurs_ebc_oss,
            dzien=self._dzien_kursu.text().strip(),
            kurs=self._kurs.text().strip(),
            zrodlo=self._zrodlo_kursu.text().strip(),
            opis="Kurs EBC do OSS",
        )

    def zapisz_kwote_spoza_faktur(self) -> None:
        rok = self._rok_kwoty.text().strip()
        if not rok.isdigit():
            self._wynik.setPlainText("Podaj rok, za który wpisujesz kwotę (liczbę, np. 2027).")
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_KWOTA_SPOZA,
            polecenia.zapisz_kwote_spoza_faktur_oss,
            rok=int(rok),
            kwota=self._kwota_spoza.text().strip(),
            do_dnia=self._do_dnia_kwoty.text().strip(),
            opis="Kwota sprzedaży spoza faktur do progu OSS",
        )

    def usun_kwote_spoza_faktur(self) -> None:
        rok = self._rok_kwoty.text().strip()
        if not rok.isdigit():
            self._wynik.setPlainText("Podaj rok, za który cofasz wpis (liczbę, np. 2027).")
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_KWOTA_USUN,
            polecenia.usun_kwote_spoza_faktur_oss,
            rok=int(rok),
            do_dnia=self._do_dnia_kwoty.text().strip(),
            opis="Cofnięcie kwoty spoza faktur w progu OSS",
        )

    def pokaz_deklaracje(self) -> None:
        rok = self._rok_deklaracji.text().strip()
        if not rok.isdigit():
            self._wynik.setPlainText("Podaj rok deklaracji VIU-DO (liczbę, np. 2027).")
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_DEKLARACJA,
            polecenia.wydruk_viu_do,
            rok=int(rok),
            kwartal=int(self._kwartal_deklaracji.currentText()),
            opis="Deklaracja VIU-DO",
        )

    def odnotuj_zlozenie(self) -> None:
        rok = self._rok_zlozenia.text().strip()
        if not rok.isdigit():
            self._wynik.setPlainText("Podaj rok deklaracji VIU-DO, którą odnotować (liczbę, np. 2027).")
            return
        kwartal = self._kwartal_zlozenia.currentText()
        if kwartal not in ("1", "2", "3", "4"):
            self._wynik.setPlainText("Wybierz kwartał deklaracji VIU-DO, którą odnotować (1 do 4).")
            return
        self._zlozenie_w_toku = (int(rok), int(kwartal))
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZLOZENIE,
            polecenia.zloz_viu_do,
            rok=int(rok),
            kwartal=int(kwartal),
            zlozono=self._dzien_zlozenia.text().strip(),
            identyfikator=self._identyfikator.text().strip() or None,
            opis="Złożenie VIU-DO",
        )

    def pokaz_ioss_stan(self) -> None:
        tekst = self._dzien_stanu_ioss.text().strip()
        if not tekst:
            self._wynik.setPlainText("Podaj dzień (RRRR-MM-DD), na który pokazać zgłoszenie i próg IOSS.")
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek, _POL_IOSS_STAN, polecenia.stan_ioss, na_dzien=tekst, opis="Zgłoszenie i próg IOSS"
        )

    def zarejestruj_ioss(self) -> None:
        numer = self._numer_im.text().strip().upper()
        dzien = self._dzien_zgloszenia_ioss.text().strip()
        # Zgłoszenia nie da się w programie zmienić ani powtórzyć, więc numer IM i dzień idą do potwierdzenia
        # przed zapisem. Ten sam tekst, który usługa zapisze, pokazuje się właścicielowi.
        if not potwierdz_nieodwracalne(
            self,
            f"Zgłosić IOSS z numerem IM {numer} od {dzien}?",
            podtytul="Zgłoszenie do procedury importu IOSS jest jedno na podmiot.",
            skutki=(
                "Zgłoszenia nie da się w programie zmienić ani powtórzyć. Zgłoszenie do procedury składa się "
                "w e-Urzędzie Skarbowym; program niczego nie wysyła."
            ),
        ):
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_IOSS_ZGLOSZENIE,
            polecenia.zarejestruj_ioss,
            numer_im=numer,
            data_zgloszenia=dzien,
            posrednik_numer_im=self._posrednik_ioss.text().strip() or None,
            opis="Zgłoszenie IOSS",
        )

    def zapisz_koniec_ioss(self) -> None:
        """Koniec identyfikacji IOSS (jak CLI `oss ioss-koniec --data`). Odmowy pokazuje usługa, nie okno."""
        from datetime import date

        try:
            dzien = date.fromisoformat(self._dzien_konca_ioss.text().strip())
        except ValueError:
            QMessageBox.warning(self, "Koniec IOSS", "Data końca w formacie RRRR-MM-DD.")
            return
        potwierdzenie = QMessageBox.question(
            self,
            "Zapisać koniec IOSS?",
            f"Ustawić ostatni dzień identyfikacji IOSS na {dzien.isoformat()}? Od następnego miesiąca nie będzie deklaracji VIOSS-DO.",
        )
        if potwierdzenie != QMessageBox.StandardButton.Yes:
            return
        self._ustaw_zajety(True)
        self._dzien_konca_w_toku = dzien
        self._kontekst.wyslij(
            self._watek,
            _POL_IOSS_KONIEC_ZAPIS,
            polecenia.zapisz_date_zakonczenia_ioss,
            data_zakonczenia=dzien,
            opis="Koniec identyfikacji IOSS",
        )

    def cofnij_koniec_ioss(self) -> None:
        """Cofnięcie końca identyfikacji IOSS (jak CLI `oss ioss-koniec --cofnij`)."""
        potwierdzenie = QMessageBox.question(
            self,
            "Cofnąć koniec IOSS?",
            "Cofnąć koniec identyfikacji IOSS? Identyfikacja znów trwa, a karty deklaracji wracają.",
        )
        if potwierdzenie != QMessageBox.StandardButton.Yes:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_IOSS_KONIEC_COFNIJ,
            polecenia.cofnij_date_zakonczenia_ioss,
            opis="Cofnięcie końca identyfikacji IOSS",
        )

    def pokaz_ioss_deklaracje(self) -> None:
        okres = _rok_i_miesiac_ioss(self._rok_ioss.text(), self._miesiac_ioss)
        if isinstance(okres, str):
            self._wynik.setPlainText(okres)
            return
        rok, miesiac = okres
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_IOSS_DEKLARACJA,
            polecenia.wydruk_ioss,
            rok=rok,
            miesiac=miesiac,
            opis="Deklaracja IOSS",
        )

    def pokaz_ioss_ewidencje(self) -> None:
        rok = self._rok_ioss.text().strip()
        if not rok.isdigit():
            self._wynik.setPlainText("Podaj rok zestawienia IOSS (liczbę, np. 2027).")
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_IOSS_EWIDENCJA,
            polecenia.ewidencja_ioss,
            rok=int(rok),
            opis="Zestawienie IOSS",
        )

    def odnotuj_ioss_zlozenie(self) -> None:
        okres = _rok_i_miesiac_ioss(self._rok_ioss.text(), self._miesiac_ioss)
        if isinstance(okres, str):
            self._wynik.setPlainText(okres)
            return
        rok, miesiac = okres
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_IOSS_ZLOZENIE,
            polecenia.zloz_ioss,
            rok=rok,
            miesiac=miesiac,
            zlozono=self._dzien_zlozenia_ioss.text().strip(),
            identyfikator=self._identyfikator_ioss.text().strip() or None,
            opis="Złożenie VIOSS-DO",
        )

    def pokaz_ioss_zestawienie(self) -> None:
        okres = _rok_i_miesiac_ioss(self._rok_ioss.text(), self._miesiac_ioss)
        if isinstance(okres, str):
            self._wynik.setPlainText(okres)
            return
        rok, miesiac = okres
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_IOSS_ZESTAWIENIE_LISTA,
            polecenia.lista_zestawienia_ioss,
            rok=rok,
            miesiac=miesiac,
            opis="Zestawienie miesięczne IOSS",
        )

    def dodaj_ioss_zestawienie(self) -> None:
        okres = _rok_i_miesiac_ioss(self._rok_ioss.text(), self._miesiac_ioss)
        if isinstance(okres, str):
            self._wynik.setPlainText(okres)
            return
        rok, miesiac = okres
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_IOSS_ZESTAWIENIE_DODAJ,
            polecenia.zapisz_zestawienie_ioss,
            rok=rok,
            miesiac=miesiac,
            kraj=self._kraj_ioss.text().strip(),
            stawka_panstwa=self._stawka_ioss.text().strip(),
            netto=self._netto_ioss.text().strip(),
            waluta=self._waluta_ioss.currentText(),
            kurs_pln=self._kurs_ioss.text().strip() or None,
            opis="Wpis zestawienia IOSS",
        )

    def usun_ioss_zestawienie(self) -> None:
        numer = self._id_wpisu_ioss.text().strip()
        if not numer.isdigit():
            self._wynik.setPlainText("Podaj numer wpisu z listy zestawienia (liczbę).")
            return
        # Najpierw odczyt opisu, usunięcie dopiero po zgodzie: wpis nie znika po samym numerze.
        self._usuwany_ioss_id = int(numer)
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_IOSS_ZESTAWIENIE_OPIS,
            polecenia.opis_wpisu_zestawienia_ioss,
            id_wpisu=self._usuwany_ioss_id,
            opis="Odczyt wpisu zestawienia IOSS przed usunięciem",
        )

    def _potwierdz_usuniecie_ioss(self, opis: str) -> None:
        if self._usuwany_ioss_id is None:
            return
        if not potwierdz_nieodwracalne(
            self,
            f"Usunąć wpis zestawienia IOSS nr {self._usuwany_ioss_id}?",
            podtytul="Wpis znika z zestawienia. Ślad po nim zostaje w dzienniku zdarzeń.",
            skutki=opis,
        ):
            self._usuwany_ioss_id = None
            self._wynik.setPlainText("Usunięcie wpisu IOSS anulowane: wpis zostaje.")
            return
        self._opis_usuwanego_ioss = opis
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_IOSS_ZESTAWIENIE_USUN,
            polecenia.usun_zestawienie_ioss,
            id_wpisu=self._usuwany_ioss_id,
            pokazany_opis=opis,
            opis="Usunięcie wpisu zestawienia IOSS",
        )

    def potwierdz_ioss_brak_sprzedazy(self) -> None:
        okres = _rok_i_miesiac_ioss(self._rok_ioss.text(), self._miesiac_ioss)
        if isinstance(okres, str):
            self._wynik.setPlainText(okres)
            return
        rok, miesiac = okres
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_IOSS_BRAK_SPRZEDAZY,
            polecenia.potwierdz_brak_sprzedazy_ioss,
            rok=rok,
            miesiac=miesiac,
            potwierdzono=self._dzien_braku_ioss.text().strip(),
            opis="Potwierdzenie braku sprzedaży IOSS",
        )

    def cofnij_ioss_brak_sprzedazy(self) -> None:
        okres = _rok_i_miesiac_ioss(self._rok_ioss.text(), self._miesiac_ioss)
        if isinstance(okres, str):
            self._wynik.setPlainText(okres)
            return
        rok, miesiac = okres
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_IOSS_BRAK_COFNIECIE,
            polecenia.cofnij_brak_sprzedazy_ioss,
            rok=rok,
            miesiac=miesiac,
            opis="Cofnięcie potwierdzenia braku sprzedaży IOSS",
        )

    # --- wyniki ---

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._ustaw_zajety(False)
        if id_polecenia in (
            _POL_STAN,
            _POL_DEKLARACJA,
            _POL_IOSS_STAN,
            _POL_IOSS_DEKLARACJA,
            _POL_IOSS_EWIDENCJA,
            _POL_IOSS_ZESTAWIENIE_LISTA,
        ):
            self._wynik.setPlainText(str(wynik))
        elif id_polecenia == _POL_IOSS_ZGLOSZENIE:
            self._wynik.setPlainText("Zgłoszenie IOSS zapisane.")
        elif id_polecenia == _POL_IOSS_ZLOZENIE:
            self._wynik.setPlainText(f"Złożenie VIOSS-DO odnotowane: wpis rejestru złożeń id={wynik}.")
        elif id_polecenia == _POL_IOSS_ZESTAWIENIE_DODAJ:
            self._wynik.setPlainText(f"Zestawienie IOSS: wpis nr {wynik} zapisany.")
        elif id_polecenia == _POL_IOSS_ZESTAWIENIE_OPIS:
            self._potwierdz_usuniecie_ioss(str(wynik))
        elif id_polecenia == _POL_IOSS_ZESTAWIENIE_USUN:
            self._wynik.setPlainText(f"Zestawienie IOSS: usunięto {self._opis_usuwanego_ioss}.")
        elif id_polecenia == _POL_IOSS_BRAK_SPRZEDAZY:
            self._wynik.setPlainText("Brak sprzedaży IOSS potwierdzony.")
        elif id_polecenia == _POL_IOSS_BRAK_COFNIECIE:
            self._wynik.setPlainText("Potwierdzenie braku sprzedaży IOSS cofnięte.")
        elif id_polecenia == _POL_IOSS_KONIEC_ZAPIS:
            self._wynik.setPlainText(f"Koniec identyfikacji IOSS zapisany: {self._dzien_konca_w_toku.isoformat()}.")
        elif id_polecenia == _POL_IOSS_KONIEC_COFNIJ:
            self._wynik.setPlainText("Koniec identyfikacji IOSS cofnięty: identyfikacja trwa.")
        elif id_polecenia == _POL_REJESTRACJA:
            # Zgoda na zamknięty okres dotyczy jednego zapisu: po udanym zapisie pole się odznacza, więc następny zapis
            # bez zgody dostaje odmowę z listą wierszy.
            self._potwierdz_zamkniete_rejestracja.setChecked(False)
            # Tekst wymienia wiersze przeliczone i zostawione w zamkniętym okresie; pusty, gdy zmiana żadnego nie dotknęła.
            self._wynik.setPlainText(
                f"Rejestracja w OSS od {self._data_rejestracji_w_toku} zapisana.\n{wynik}".rstrip()
            )
        elif id_polecenia == _POL_KOREKTA:
            self._korekta_potwierdz_zamkniete.setChecked(False)
            self._wynik.setPlainText(f"Data rejestracji i zakończenia w OSS poprawiona.\n{wynik}".rstrip())
        elif id_polecenia == _POL_PRZELICZ:
            self._wynik.setPlainText(str(wynik))
        elif id_polecenia == _POL_KURS:
            self._wynik.setPlainText("Kurs EBC zapisany.")
        elif id_polecenia == _POL_KWOTA_SPOZA:
            self._wynik.setPlainText("Kwota sprzedaży spoza faktur zapisana.")
        elif id_polecenia == _POL_KWOTA_USUN:
            self._wynik.setPlainText("Wpis kwoty sprzedaży spoza faktur cofnięty.")
        elif id_polecenia == _POL_ZLOZENIE:
            rok_zlozenia, kwartal_zlozenia = self._zlozenie_w_toku
            self._wynik.setPlainText(
                f"Złożenie VIU-DO odnotowane za {kwartal_zlozenia}. kwartał {rok_zlozenia} r.: "
                f"wpis rejestru złożeń id={wynik}."
            )

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._ustaw_zajety(False)
        self._wynik.setPlainText(str(wyjatek))
        pokaz_blad_domenowy(self, wyjatek)

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        self._wynik.setPlainText("")

    def _ustaw_zajety(self, zajety: bool) -> None:
        self._przycisk_ioss_koniec.setEnabled(not zajety)
        self._przycisk_ioss_koniec_cofnij.setEnabled(not zajety)
        self._przycisk_stan.setEnabled(not zajety)
        self._przycisk_rejestracja.setEnabled(not zajety)
        self._przycisk_korekta.setEnabled(not zajety)
        self._przycisk_przelicz.setEnabled(not zajety)
        self._przycisk_kurs.setEnabled(not zajety)
        self._przycisk_kwota_spoza.setEnabled(not zajety)
        self._przycisk_kwota_usun.setEnabled(not zajety)
        self._przycisk_deklaracja.setEnabled(not zajety)
        self._przycisk_zlozenie.setEnabled(not zajety)
        self._przycisk_ioss_zgloszenie.setEnabled(not zajety)
        self._przycisk_ioss_stan.setEnabled(not zajety)
        self._przycisk_ioss_deklaracja.setEnabled(not zajety)
        self._przycisk_ioss_ewidencja.setEnabled(not zajety)
        self._przycisk_ioss_zlozenie.setEnabled(not zajety)
        self._przycisk_ioss_dodaj.setEnabled(not zajety)
        self._przycisk_ioss_lista.setEnabled(not zajety)
        self._przycisk_ioss_usun.setEnabled(not zajety)
        self._przycisk_ioss_brak.setEnabled(not zajety)
        self._przycisk_ioss_brak_cofnij.setEnabled(not zajety)
        if zajety:
            self._zajetosc.pokaz("Przetwarzanie…")
        else:
            self._zajetosc.ukryj()
