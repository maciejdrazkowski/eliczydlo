"""Ekran „Estoński CIT”: warunki wejścia w ryczałt, zawiadomienie ZAW-RD, podstawa, wpłaty i CIT-8E.

Ekran niczego nie liczy i nie zgaduje. Odpowiedzi na warunki, daty i kwoty wpisuje człowiek, a
zapis idzie przez adaptery `gui.polecenia`, te same co strona i CLI `estonski`. Odmowę (warunek
niespełniony, termin, nadpłata, brak imienia) wydaje usługa `uslugi.estonski`.
"""

from __future__ import annotations

import functools
from collections import deque
from datetime import date

from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QWidget,
)

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kwoty import formatuj_kwote, kwota_groszy, parsuj_kwote
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy, potwierdz_nieodwracalne
from eliczydlo.gui.pliki_zdalne import PrzyciskPlikuSerwera, opis_pliku
from eliczydlo.gui.powloka import NakladkaZajetosci, naglowek_ekranu
from eliczydlo.gui.uklady import PoleWyboruZawijane, napis_zawijany, uklad_przewijany
from eliczydlo.podatki import estonski as podatki_estonski

_POL_STAN = "estonski.stan"
_POL_STATUS = "estonski.status"
_POL_WARUNKI = "estonski.warunki"
_POL_ZAW = "estonski.zawiadomienie"
_POL_PODSTAWA = "estonski.podstawa"
_POL_USUN = "estonski.podstawa_usun"
_POL_ZAPLATA = "estonski.zaplata"
_POL_COFNIJ = "estonski.wplata_cofnij"
_POL_CIT8E = "estonski.cit8e"
_POL_OSW = "estonski.oswiadczenia"
_POL_OKRES = "estonski.okres"
_ZAPISY = (_POL_STATUS, _POL_WARUNKI, _POL_ZAW, _POL_PODSTAWA, _POL_USUN, _POL_ZAPLATA, _POL_COFNIJ, _POL_CIT8E)
# Zapisy pozycji niosą ostrzeżenia z usługi (CIT-8E za rok już wygenerowany); pozostałe zapisy ich nie mają.
_ZAPISY_Z_OSTRZEZENIAMI = (_POL_PODSTAWA, _POL_USUN, _POL_ZAPLATA, _POL_COFNIJ)


def _data(tekst: str, nazwa: str) -> date:
    try:
        return date.fromisoformat(tekst.strip())
    except ValueError as blad:
        raise NieprawidloweDaneError(
            f"Pole „{nazwa}”: {tekst.strip()!r} nie jest datą w zapisie RRRR-MM-DD.",
            kod="gui.estonski_data",
        ) from blad


def _liczba(tekst: str, nazwa: str) -> int:
    try:
        return int(tekst.strip())
    except ValueError as blad:
        raise NieprawidloweDaneError(f"Pole „{nazwa}” musi być liczbą całkowitą.", kod="gui.estonski_liczba") from blad


class EkranEstonski(QWidget):
    def __init__(self, cfg: Konfiguracja, watek, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._kontekst = PowlokaEkranu(self, watek, cfg.firma_nip, self._podmiot_zmieniony)
        self._zaslona = NakladkaZajetosci(self)

        self._naglowek = naglowek_ekranu("Estoński CIT")
        self._etykieta = QLabel(
            "Ryczałt od dochodów spółek. Program nie wybiera formy i nie zgaduje warunku ani stawki: "
            "każde oświadczenie i kwotę wpisujesz sam. Odmowa przychodzi przed zapisem."
        )
        self._etykieta.setWordWrap(True)

        self._rok = QSpinBox()
        self._rok.setRange(2000, 2100)
        self._rok.setValue(date.today().year)
        self._przycisk_odswiez = QPushButton("Odśwież")

        # 1. Warunki wejścia
        self._od_warunki = QLineEdit(f"{self._rok.value()}-01-01")
        self._od_warunki.setPlaceholderText("RRRR-MM-DD")
        self._warunki: dict[str, PoleWyboruZawijane] = {}
        for o in podatki_estonski.OSWIADCZENIA:
            pole = PoleWyboruZawijane(f"{o.tekst} ({o.podstawa})")
            self._warunki[o.kod] = pole
        self._przycisk_warunki = QPushButton("Zapisz odpowiedzi")

        # 2. Zawiadomienie ZAW-RD
        self._od_zaw = QLineEdit(f"{self._rok.value()}-01-01")
        self._data_zlozenia = QLineEdit()
        self._data_zlozenia.setPlaceholderText("RRRR-MM-DD, do końca pierwszego miesiąca")
        # Pozycje z pełnymi nazwami: minimum combo to 20 znaków, a nie najdłuższa pozycja.
        self._stawka = QComboBox()
        self._stawka.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._stawka.setMinimumContentsLength(20)
        self._stawka.addItem("— wybierz stawkę —", userData="")
        for kod, nazwa in podatki_estonski.ETYKIETY_STATUSU.items():
            self._stawka.addItem(nazwa, userData=kod)
        # Tylko spółka zaczynająca działalność bez kartoteki CIT przed ryczałtem podaje zaliczki; pusta pozycja to brak.
        self._zaliczki = QComboBox()
        self._zaliczki.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._zaliczki.setMinimumContentsLength(20)
        self._zaliczki.addItem("— bez wyboru (tylko start działalności) —", userData="")
        for kod, nazwa in (("miesieczna", "zaliczki miesięczne"), ("kwartalna", "zaliczki kwartalne")):
            self._zaliczki.addItem(nazwa, userData=kod)
        self._przycisk_zaw = QPushButton("Zapisz złożone ZAW-RD")
        # Bez domyślnego wyboru: pusta pozycja to brak stawki, a usługa odmawia z nazwą pola.
        self._status_roku = QComboBox()
        self._status_roku.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._status_roku.setMinimumContentsLength(20)
        self._status_roku.addItem("— wybierz status —", userData="")
        for kod, nazwa in podatki_estonski.ETYKIETY_STATUSU.items():
            self._status_roku.addItem(nazwa, userData=kod)
        self._przycisk_status = QPushButton("Zapisz status stawki za rok")

        # 3. Podstawa ryczałtu i wpłaty
        # Bez domyślnego wyboru, jak stawka: pozycja podstawy z pierwszym rodzajem zapisałaby się cicho.
        self._rodzaj = QComboBox()
        self._rodzaj.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._rodzaj.setMinimumContentsLength(20)
        self._rodzaj.addItem("— wybierz rodzaj —", userData="")
        for kod, nazwa in podatki_estonski.ETYKIETY_RODZAJU.items():
            self._rodzaj.addItem(nazwa, userData=kod)
        self._data_podstawy = QLineEdit()
        self._data_podstawy.setPlaceholderText("RRRR-MM-DD")
        self._kwota = QLineEdit()
        self._kwota.setPlaceholderText("np. 100000,00")
        self._rok_zysku = QLineEdit()
        self._rok_zysku.setPlaceholderText("tylko podział i pokrycie straty")
        self._opis = QLineEdit()
        self._przycisk_podstawa = QPushButton("Dodaj pozycję")
        self._nr_pozycji = QLineEdit()
        self._kwota_wplaty = QLineEdit()
        self._kwota_wplaty.setPlaceholderText("pełne złote")
        self._przycisk_zaplata = QPushButton("Zapisz wpłatę")
        self._przycisk_cofnij = QPushButton("Cofnij wpłatę")
        self._przycisk_cofnij.setToolTip("Cofa błędnie wpisaną wpłatę od pozycji; nie więcej, niż wpłacono.")
        self._przycisk_usun = QPushButton("Usuń pozycję")
        self._przycisk_usun.setToolTip("Usuwa pozycję bez wpłaty i bez dywidendy; zostaje w dzienniku.")

        # 4. CIT-8E
        self._imie = QLineEdit()
        self._nazwisko = QLineEdit()
        self._data_wypelnienia = QLineEdit()
        self._data_wypelnienia.setPlaceholderText("RRRR-MM-DD, po końcu roku")
        self._przycisk_cit8e = QPushButton("Przygotuj CIT-8E")
        self._etykieta_cit8e = QLabel()
        # Ostrzeżenia ostatniej zapisanej pozycji podstawy (np. zysk bez ksiąg); znikają przy zmianie podmiotu.
        self._ostrzezenia: tuple[str, ...] = ()
        # Początek okresu, dla którego odpowiedzi już wczytano: zmiana roku albo daty wczytuje je ponownie.
        self._wczytane_od: date | None = None
        # Odczyty ostatniego okresu w locie, po jednym na zapytanie, w kolejności odpowiedzi: rok i pole „od” z chwili wysłania.
        self._okresy_w_locie: deque[tuple[int, str]] = deque()
        # Ostatni okres czytany przy pierwszym pokazaniu ekranu; kolejne pokazania nie nadpisują tego, co wpisano.
        self._okres_po_otwarciu = False
        # Zaznaczenie kliknięte od ostatniego wczytania: odczyt nie nadpisuje wtedy pól, bo wygrałby stary stan.
        self._klikniete_od_wczytania = False
        self._etykieta_cit8e.setWordWrap(True)
        self._otworz_plik = PrzyciskPlikuSerwera(watek, self, nazwa_rodzaju="plik XML CIT-8E")

        self._wynik = QPlainTextEdit()
        self._wynik.setReadOnly(True)

        pasek = QHBoxLayout()
        pasek.addWidget(QLabel("Rok:"))
        pasek.addWidget(self._rok)
        pasek.addStretch()
        pasek.addWidget(self._przycisk_odswiez)

        uklad = uklad_przewijany(self)
        uklad.addWidget(self._naglowek)
        uklad.addWidget(self._etykieta)
        uklad.addLayout(pasek)
        uklad.addWidget(napis_zawijany("1. Warunki wejścia (zaznacz spełnione; niezaznaczony to „nie”)"))
        uklad.addWidget(QLabel("Początek pierwszego roku w ryczałcie (RRRR-MM-DD):"))
        uklad.addWidget(self._od_warunki)
        for pole in self._warunki.values():
            uklad.addWidget(pole)
        uklad.addWidget(self._przycisk_warunki)
        uklad.addWidget(napis_zawijany("Status stawki za rok z pola „Rok” u góry (ten sam zapis co `estonski status`)"))
        uklad.addWidget(self._status_roku)
        uklad.addWidget(self._przycisk_status)
        uklad.addWidget(QLabel("2. Zawiadomienie ZAW-RD"))
        uklad.addWidget(self._od_zaw)
        uklad.addWidget(self._data_zlozenia)
        uklad.addWidget(self._stawka)
        uklad.addWidget(self._zaliczki)
        uklad.addWidget(self._przycisk_zaw)
        uklad.addWidget(QLabel("3. Podstawa ryczałtu i wpłaty"))
        uklad.addWidget(self._rodzaj)
        uklad.addWidget(self._data_podstawy)
        uklad.addWidget(self._kwota)
        uklad.addWidget(self._rok_zysku)
        uklad.addWidget(self._opis)
        uklad.addWidget(self._przycisk_podstawa)
        uklad.addWidget(self._nr_pozycji)
        uklad.addWidget(self._kwota_wplaty)
        uklad.addWidget(self._przycisk_zaplata)
        uklad.addWidget(self._przycisk_cofnij)
        uklad.addWidget(self._przycisk_usun)
        uklad.addWidget(QLabel("4. Deklaracja CIT-8E (osoba do kontaktu)"))
        uklad.addWidget(self._imie)
        uklad.addWidget(self._nazwisko)
        uklad.addWidget(self._data_wypelnienia)
        uklad.addWidget(self._przycisk_cit8e)
        uklad.addWidget(self._etykieta_cit8e)
        uklad.addWidget(self._otworz_plik)
        uklad.addWidget(QLabel("Stan za wybrany rok:"))
        uklad.addWidget(self._wynik)

        self._przycisk_odswiez.clicked.connect(self.odswiez_stan)
        self._przycisk_warunki.clicked.connect(self._zapisz_warunki)
        self._przycisk_zaw.clicked.connect(self._zloz_zawiadomienie)
        self._przycisk_status.clicked.connect(self._zapisz_status)
        self._przycisk_podstawa.clicked.connect(self._dodaj_podstawe)
        self._przycisk_zaplata.clicked.connect(self._zaplac)
        self._przycisk_cofnij.clicked.connect(self._cofnij_wplate)
        self._przycisk_usun.clicked.connect(self._usun_pozycje)
        self._przycisk_cit8e.clicked.connect(self._cit8e)
        self._rok.valueChanged.connect(self._zmieniono_rok)
        self._od_warunki.editingFinished.connect(self._wczytaj_odpowiedzi)
        for pole in self._warunki.values():
            pole.clicked.connect(self._zaznaczono_warunek)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        router.zarejestruj(_POL_STAN, self._blad)
        router.zarejestruj(_POL_OSW, self._blad)
        router.zarejestruj(_POL_OKRES, self._blad)
        for pol in _ZAPISY:
            router.zarejestruj(pol, self._blad)

    # --- zlecenia ---

    def showEvent(self, zdarzenie) -> None:
        super().showEvent(zdarzenie)
        self.odswiez_stan()
        if not self._okres_po_otwarciu:
            self._okres_po_otwarciu = True
            self._wczytaj_okres()

    def odswiez_stan(self) -> None:
        self._zaslona.pokaz("Czytanie ryczałtu…")
        self._kontekst.wyslij(self._watek, _POL_STAN, polecenia.zestawienie_estonski, rok=self._rok.value())
        self._wczytaj_odpowiedzi()

    def _wczytaj_odpowiedzi(self) -> None:
        # Odpowiedzi czyta się tylko, gdy zmienił się początek okresu. Odświeżenie po zapisie zostawia pola
        # tak, jak są, więc nie kasuje kliknięć, które jeszcze nie poszły do zapisu.
        try:
            okres_od = _data(self._od_warunki.text(), "początek roku")
        except NieprawidloweDaneError:
            return
        if okres_od == self._wczytane_od:
            return
        self._wczytane_od = okres_od
        self._kontekst.wyslij(
            self._watek, _POL_OSW, polecenia.oswiadczenia_estonski, okres_od=okres_od,
            opis=f"Odpowiedzi na warunki od {okres_od.isoformat()}",
        )

    def _wczytaj_okres(self) -> None:
        # Ostatni zapisany okres roku podstawia pole „od” po otwarciu i po zmianie roku. Odczyt idzie w tle, a jego
        # odpowiedź wchodzi tylko wtedy, gdy człowiek nie zmienił po wysłaniu ani roku, ani pola.
        rok = self._rok.value()
        self._okresy_w_locie.append((rok, self._od_warunki.text()))
        self._kontekst.wyslij(
            self._watek, _POL_OKRES, polecenia.ostatni_okres_oswiadczen_estonski, rok=rok,
            opis=f"Ostatni okres odpowiedzi za {rok} r.",
        )

    def _zastosuj_okres(self, zadanie: tuple[int, str], ostatni: date | None) -> None:
        rok, pole_przed = zadanie
        if rok != self._rok.value() or self._od_warunki.text() != pole_przed:
            return
        self._od_warunki.setText((ostatni or date(rok, 1, 1)).isoformat())
        self._wczytaj_odpowiedzi()

    def _zapisz_warunki(self) -> None:
        try:
            okres_od = _data(self._od_warunki.text(), "początek roku")
        except NieprawidloweDaneError as blad:
            pokaz_blad_domenowy(self, blad)
            return
        odpowiedzi = {kod: pole.isChecked() for kod, pole in self._warunki.items()}
        self._zaslona.pokaz("Zapisywanie odpowiedzi…")
        self._kontekst.wyslij(
            self._watek, _POL_WARUNKI, polecenia.zapisz_oswiadczenia_estonski,
            okres_od=okres_od, odpowiedzi=odpowiedzi, opis=f"Warunki ryczałtu od {okres_od.isoformat()}",
        )

    def _zapisz_status(self) -> None:
        rok = self._rok.value()
        self._zaslona.pokaz("Zapisywanie statusu…")
        self._kontekst.wyslij(
            self._watek, _POL_STATUS, polecenia.zapisz_status_roku_estonski,
            rok=rok, status_stawki=self._status_roku.currentData(), opis=f"Status stawki za {rok} r.",
        )

    def _zloz_zawiadomienie(self) -> None:
        try:
            okres_od = _data(self._od_zaw.text(), "początek roku")
            zlozenie = _data(self._data_zlozenia.text(), "data złożenia")
        except NieprawidloweDaneError as blad:
            pokaz_blad_domenowy(self, blad)
            return
        if not self._stawka.currentData():
            # Zapisanego zawiadomienia nie da się zmienić, więc stawki nie wybiera program.
            pokaz_blad_domenowy(self, NieprawidloweDaneError("Wybierz stawkę do zawiadomienia ZAW-RD."))
            return
        # Program niczego nie wysyła do urzędu: zapisuje tylko, że zawiadomienie już złożono, i wpisu nie da się cofnąć.
        if not potwierdz_nieodwracalne(
            self,
            f"Zapisać złożone ZAW-RD za okres od {okres_od.isoformat()}?",
            podtytul="Program nie wysyła zawiadomienia do urzędu. Zapisuje tylko, że już złożono.",
            skutki=(
                f"Okres od {okres_od.isoformat()}, data złożenia {zlozenie.isoformat()}, "
                f"stawka: {podatki_estonski.ETYKIETY_STATUSU[self._stawka.currentData()]}. "
                "Wpisu nie da się cofnąć."
            ),
        ):
            return
        self._zaslona.pokaz("Zapisywanie zawiadomienia…")
        self._kontekst.wyslij(
            self._watek, _POL_ZAW, polecenia.zloz_zawiadomienie_estonski,
            okres_od=okres_od, data_zlozenia=zlozenie, status_stawki=self._stawka.currentData(),
            dzisiaj=date.today(), czestotliwosc_zaliczek=self._zaliczki.currentData() or None,
            opis=f"ZAW-RD od {okres_od.isoformat()}",
        )

    def _dodaj_podstawe(self) -> None:
        try:
            data = _data(self._data_podstawy.text(), "data")
            kwota = parsuj_kwote(self._kwota.text())
            rok_zysku = None if not self._rok_zysku.text().strip() else _liczba(self._rok_zysku.text(), "rok zysku")
        except (NieprawidloweDaneError, ValueError) as blad:
            pokaz_blad_domenowy(self, blad)
            return
        if not self._rodzaj.currentData():
            pokaz_blad_domenowy(self, NieprawidloweDaneError("Wybierz rodzaj pozycji ryczałtu."))
            return
        self._zaslona.pokaz("Zapisywanie pozycji…")
        polecenie = functools.partial(
            polecenia.dodaj_podstawe_estonski,
            rodzaj=self._rodzaj.currentData(), data=data, kwota=kwota, rok_zysku=rok_zysku,
            opis=self._opis.text(),
        )
        self._kontekst.wyslij(self._watek, _POL_PODSTAWA, polecenie, opis="Pozycja podstawy ryczałtu")

    def _zaplac(self) -> None:
        try:
            pozycja = _liczba(self._nr_pozycji.text(), "nr pozycji")
            kwota = _liczba(self._kwota_wplaty.text(), "kwota")
        except NieprawidloweDaneError as blad:
            pokaz_blad_domenowy(self, blad)
            return
        self._zaslona.pokaz("Zapisywanie wpłaty…")
        self._kontekst.wyslij(
            self._watek, _POL_ZAPLATA, polecenia.zaplac_podstawe_estonski,
            podstawa_id=pozycja, kwota_zl=kwota, opis=f"Wpłata ryczałtu, pozycja {pozycja}",
        )

    def _cofnij_wplate(self) -> None:
        try:
            pozycja = _liczba(self._nr_pozycji.text(), "nr pozycji")
            kwota = _liczba(self._kwota_wplaty.text(), "kwota")
        except NieprawidloweDaneError as blad:
            pokaz_blad_domenowy(self, blad)
            return
        self._zaslona.pokaz("Cofanie wpłaty…")
        self._kontekst.wyslij(
            self._watek, _POL_COFNIJ, polecenia.cofnij_wplate_estonski,
            podstawa_id=pozycja, kwota_zl=kwota, opis=f"Cofnięcie wpłaty ryczałtu, pozycja {pozycja}",
        )

    def _cit8e(self, *_args: object, nadpisz: bool = False) -> None:
        try:
            wypelnienie = _data(self._data_wypelnienia.text(), "data wypełnienia")
        except NieprawidloweDaneError as blad:
            pokaz_blad_domenowy(self, blad)
            return
        self._zaslona.pokaz("Przygotowywanie CIT-8E…")
        self._kontekst.wyslij(
            self._watek, _POL_CIT8E, polecenia.cit8e_estonski,
            rok=self._rok.value(), imie=self._imie.text(), nazwisko=self._nazwisko.text(),
            data_wypelnienia=wypelnienie, nadpisz=nadpisz, opis=f"CIT-8E za {self._rok.value()} r.",
        )

    # --- odpowiedzi ---

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if id_polecenia == _POL_OKRES:
            # Odczyt okresu nie zamyka nakładki. Kolejka odczytów idzie w kolejności odpowiedzi, więc zdjęcie
            # z przodu zawsze dotyczy tej odpowiedzi, także gdy podmiot się zmienił i odpowiedź nie jest już wolna.
            zadanie = self._okresy_w_locie.popleft()
            if self._kontekst.przyjmij(id_polecenia):
                self._zastosuj_okres(zadanie, wynik)  # type: ignore[arg-type]
            return
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_OSW:
            # Odpowiedzi nie zamykają nakładki: zestawienie może jeszcze czytać.
            self._pokaz_odpowiedzi(wynik)  # type: ignore[arg-type]
            return
        self._zaslona.ukryj()
        if id_polecenia == _POL_WARUNKI:
            # Po udanym zapisie pola zgadzają się z bazą, więc kolejny odczyt może je ustawić.
            self._klikniete_od_wczytania = False
        if id_polecenia == _POL_STAN:
            self._pokaz_stan(wynik)
            return
        if id_polecenia == _POL_CIT8E:
            plik = opis_pliku(wynik.sciezka, tryb_zdalny=self._watek.tryb_zdalny)  # type: ignore[attr-defined]
            self._etykieta_cit8e.setText(f"Zapisano {plik}. Plik przeszedł schemat MF, ale nie został wysłany.")
            self._otworz_plik.ustaw_plik(wynik.sciezka)  # type: ignore[attr-defined]
        if id_polecenia in _ZAPISY:
            # Ostrzeżenia opisują ostatni zapis pozycji. Kolejny zapis pozycji je zastępuje, a zapis bez pozycji
            # (status, warunki, ZAW-RD, CIT-8E) je zeruje.
            self._ostrzezenia = (
                tuple(wynik.ostrzezenia) if id_polecenia in _ZAPISY_Z_OSTRZEZENIAMI else ()  # type: ignore[attr-defined]
            )
            self._wyczysc_po_zapisie(id_polecenia)
            self.odswiez_stan()

    def _wyczysc_po_zapisie(self, id_polecenia: object) -> None:
        if id_polecenia == _POL_PODSTAWA:
            self._data_podstawy.clear()
            self._kwota.clear()
            self._rok_zysku.clear()
            self._opis.clear()
        elif id_polecenia in (_POL_ZAPLATA, _POL_COFNIJ):
            self._nr_pozycji.clear()
            self._kwota_wplaty.clear()
        elif id_polecenia == _POL_USUN:
            self._nr_pozycji.clear()

    def _usun_pozycje(self) -> None:
        try:
            pozycja = _liczba(self._nr_pozycji.text(), "nr pozycji")
        except NieprawidloweDaneError as blad:
            pokaz_blad_domenowy(self, blad)
            return
        self._zaslona.pokaz("Usuwanie pozycji…")
        self._kontekst.wyslij(
            self._watek, _POL_USUN, polecenia.usun_podstawe_estonski,
            podstawa_id=pozycja, opis=f"Usunięcie pozycji ryczałtu {pozycja}",
        )

    def _zaznaczono_warunek(self) -> None:
        self._klikniete_od_wczytania = True

    def _pokaz_odpowiedzi(self, odpowiedzi: dict[str, bool]) -> None:
        # Zaznaczenia kliknięte po wczytaniu zostają: odczyt nie nadpisuje ich, dopóki nie ma zapisu, zmiany roku
        # ani firmy.
        if self._klikniete_od_wczytania:
            return
        # Brak odpowiedzi na warunek to pole niezaznaczone, tak jak „nie” w zapisie.
        for kod, pole in self._warunki.items():
            pole.setChecked(bool(odpowiedzi.get(kod, False)))

    def _pokaz_stan(self, zestawienie) -> None:
        linie: list[str] = []
        if not zestawienie.zawiadomienia:
            linie.append(f"Za {zestawienie.rok} r. nie ma zawiadomienia ZAW-RD.")
        if zestawienie.status_stawki is None:
            linie.append(
                f"Za {zestawienie.rok} r. nie ma statusu stawki: program nie przenosi stawki z poprzedniego roku, "
                "potwierdź go polem „Status stawki za rok” albo poleceniem `estonski status`."
            )
        else:
            linie.append(
                f"Stawka za {zestawienie.rok} r.: {podatki_estonski.ETYKIETY_STATUSU[zestawienie.status_stawki]}."
            )
        for z in zestawienie.zawiadomienia:
            linie.append(f"ZAW-RD od {z.okres_od.isoformat()}: złożone {z.data_zlozenia.isoformat()}.")
            odpowiedzi = zestawienie.oswiadczenia.get(z.okres_od.isoformat(), {})
            for kod, spelnia in sorted(odpowiedzi.items()):
                linie.append(f"  {kod}: {'tak' if spelnia else 'nie'}")
        for p in zestawienie.podstawy:
            rok = "" if p.rok_zysku is None else f", rok zysku {p.rok_zysku}"
            # Opis odróżnia pozycje o tym samym dniu i kwocie, a numer w „Usuń” albo „Zapisz wpłatę” wybiera się po nim.
            opis = f", {p.opis}" if p.opis else ""
            linie.append(
                f"{p.id}: {podatki_estonski.ETYKIETY_RODZAJU[p.rodzaj]}, {p.data.isoformat()}{rok}, "
                f"kwota {formatuj_kwote(kwota_groszy(p.kwota_grosze))}, "
                f"ryczałt {formatuj_kwote(kwota_groszy(p.ryczalt_grosze))}, "
                f"zapłacono {formatuj_kwote(kwota_groszy(p.zaplacono_grosze))}, wpłata do {p.termin_wplaty.isoformat()}"
                f"{opis}"
            )
        linie.extend(f"UWAGA: {ostrzezenie}" for ostrzezenie in self._ostrzezenia)
        self._wynik.setPlainText("\n".join(linie))

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if id_polecenia == _POL_OKRES:
            # Błąd odczytu okresu zdejmuje zadanie z kolejki tak samo jak odpowiedź; nakładki nie ruszamy.
            self._okresy_w_locie.popleft()
            if self._kontekst.przyjmij(id_polecenia):
                pokaz_blad_domenowy(self, wyjatek)
            return
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_OSW:
            # Po odmowie odczytu następne wejście w pole daty ma spróbować ponownie.
            self._wczytane_od = None
        self._zaslona.ukryj()
        if getattr(wyjatek, "kod", None) == "podatki.cit8e_plik_istnieje":
            odpowiedz = QMessageBox.question(
                self, "Plik istnieje", "Plik CIT-8E za ten rok już istnieje. Zastąpić go nową deklaracją?"
            )
            if odpowiedz == QMessageBox.StandardButton.Yes:
                self._cit8e(nadpisz=True)
            return
        pokaz_blad_domenowy(self, wyjatek)

    def _zmieniono_rok(self, _wartosc: int) -> None:
        # Ostrzeżenie pozycji z innego roku zysku nie dotyczy zestawienia, które właśnie się pokazuje.
        self._ostrzezenia = ()
        # Odpowiedzi nowego roku wczytują się od nowa, więc zaznaczenia z poprzedniego roku nie zostają.
        self._klikniete_od_wczytania = False
        # Pole „od” warunków startuje od 1 stycznia wybranego roku; ostatni zapisany okres podstawi go odczyt.
        # ZAW-RD zostaje na 1 stycznia.
        poczatek = f"{self._rok.value()}-01-01"
        self._od_warunki.setText(poczatek)
        self._od_zaw.setText(poczatek)
        self.odswiez_stan()
        self._wczytaj_okres()

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        self._ostrzezenia = ()
        self._wczytane_od = None
        self._okres_po_otwarciu = False
        self._klikniete_od_wczytania = False
        self._wynik.setPlainText("")
        for pole in self._warunki.values():
            pole.setChecked(False)
        self._zaslona.ukryj()
