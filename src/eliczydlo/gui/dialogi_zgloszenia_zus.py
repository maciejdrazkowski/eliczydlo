"""Panel „Zgłoszenia ZUS (KEDU 5.7)” na ekranie „Osoby i umowy” (tor OBA: JDG i spółka).

Wybór: rodzaj (ZUA, ZZA albo ZWUA), osoba (właściciel albo umowa z kartoteki płacowej),
przy ZWUA kod przyczyny wyrejestrowania.
Przycisk woła `polecenia.zapisz_zgloszenie_zus` na wątku roboczym, czyli usługę `zgloszenie_zus`,
którą wołają też CLI `zus zgloszenie`, `zus wyrejestrowanie`, `zus zgloszenie-wspolnika` i `zus zgloszenie-platnika`. Okno niczego
nie liczy i nie składa XML: pokazuje ścieżkę pliku, SHA-256 i wydruk kontrolny bez PESEL-u
i nazwiska. Odmowa wraca wyjątkiem domenowym: router błędów pokazuje okno, a panel zostawia ten sam
komunikat pod przyciskiem.

Spółka z KRS nie zgłasza ZPA: dane uzupełniające idą do US (NIP-8), więc panel tego rodzaju nie oferuje.
Wysyłkę robi człowiek."""

from __future__ import annotations

from collections.abc import Iterable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QGroupBox,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.pliki_zdalne import PrzyciskPlikuSerwera, opis_pliku
from eliczydlo.gui.uklady import RzadZawijany
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi.place import UmowaPlacowa
from eliczydlo.uslugi.zus import PlikZgloszeniaKedu

_POL_ZGLOSZENIE = "zgloszenie_zus"

_OSOBA_WLASCICIEL = "wlasciciel"
#: Wspólnik jednoosobowej spółki z o.o.: kartoteka okresów wspólnika, bez umowy (ZUA, ZZA albo ZWUA).
_OSOBA_WSPOLNIK = "wspolnik"

_ZDANIE_PUSTE = (
    "Wybierz rodzaj zgłoszenia i osobę. Program zapisuje plik KEDU 5.7 z danymi z kartoteki, "
    "sprawdza go schematem XSD i pokazuje wydruk kontrolny. Wysyłkę robi człowiek."
)


class PanelZgloszeniaZus(QGroupBox):
    """Grupa „Zgłoszenia ZUS (KEDU 5.7)”: wybór, przycisk, komunikat, ścieżka, SHA-256 i wydruk."""

    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent: QWidget | None = None) -> None:
        super().__init__("Zgłoszenia ZUS (KEDU 5.7) do ePłatnika", parent)
        self._watek = watek
        self._kontekst = PowlokaEkranu(self, watek, cfg.firma_nip, lambda _entity_id: self.wyczysc())
        self.ostatni_plik: PlikZgloszeniaKedu | None = None

        self._wybor_rodzaju = QComboBox()
        self._wybor_rodzaju.setObjectName("zgloszenie_zus_rodzaj")
        # Najdłuższa pozycja nie rozpycha panelu: pole ma szerokość 20 znaków, a napis się przycina.
        self._wybor_rodzaju.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._wybor_rodzaju.setMinimumContentsLength(20)
        self._wybor_rodzaju.addItem("ZUA (ubezpieczenia społeczne i zdrowotne)", "ZUA")
        self._wybor_rodzaju.addItem("ZZA (tylko ubezpieczenie zdrowotne)", "ZZA")
        self._wybor_rodzaju.addItem("ZWUA (wyrejestrowanie)", "ZWUA")

        self._wybor_osoby = QComboBox()
        self._wybor_osoby.setObjectName("zgloszenie_zus_osoba")
        # Imię, nazwisko i numer umowy w jednej pozycji: pole nie rośnie za nimi ponad 20 znaków.
        self._wybor_osoby.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._wybor_osoby.setMinimumContentsLength(20)
        self._wybor_osoby.setToolTip("Właściciel z okresu ubezpieczenia albo osoba z umowy z kartoteki płacowej.")

        self._wybor_przyczyny = QComboBox()
        self._wybor_przyczyny.setObjectName("zgloszenie_zus_przyczyna")
        # Bez domyślnego kodu: przyczynę wyrejestrowania wybiera człowiek, program jej nie zgaduje.
        self._wybor_przyczyny.addItem("wybierz kod przyczyny", "")
        for kod, opis in polecenia.KODY_PRZYCZYN_WYREJESTROWANIA.items():
            self._wybor_przyczyny.addItem(f"kod {kod}: {opis}", kod)
        self._wybor_przyczyny.setToolTip("Kod przyczyny z wykazu załącznika nr 24 do DU/2026/518 (blok IV p3).")

        # Numer okresu właściciela z kartoteki (`OkresUbezpieczenia.id`). 0 to najnowszy zakończony tytuł. Odmowa ZWUA
        # wymienia starsze tytuły z numerami, więc wybiera je człowiek, a nie program.
        self._okres_id = QSpinBox()
        self._okres_id.setObjectName("zgloszenie_zus_okres")
        self._okres_id.setRange(0, 2147483647)
        self._okres_id.setSpecialValueText("najnowszy zakończony")
        self._okres_id.setToolTip(
            "Numer okresu właściciela z kartoteki ubezpieczeń (ZWUA). Podaj go, gdy najnowszy zakończony tytuł ma już złożone ZWUA."
        )

        self._przycisk = QPushButton("Zapisz plik zgłoszenia")
        self._przycisk.setObjectName("zgloszenie_zus_przycisk")

        self._komunikat = QLabel(_ZDANIE_PUSTE)
        self._komunikat.setWordWrap(True)
        self._komunikat.setObjectName("zgloszenie_zus_komunikat")
        self._komunikat.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        self._sciezka = QLabel()
        self._sciezka.setObjectName("zgloszenie_zus_sciezka")
        self._sciezka.setWordWrap(True)
        self._sciezka.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._sha256 = QLabel()
        self._sha256.setObjectName("zgloszenie_zus_sha256")
        self._sha256.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        self._wydruk = QPlainTextEdit()
        self._wydruk.setObjectName("zgloszenie_zus_wydruk")
        self._wydruk.setReadOnly(True)
        self._wydruk.setMinimumHeight(120)

        self._otworz_plik = PrzyciskPlikuSerwera(watek, self, nazwa_rodzaju="plik zgłoszenia ZUS")
        self._otworz_plik.setObjectName("zgloszenie_zus_otworz_plik")

        # Zawijany: w wąskim oknie pola przechodzą do następnej linii zamiast rozpychać ekran.
        uklad_wyboru = RzadZawijany()
        uklad_wyboru.addWidget(QLabel("Rodzaj:"))
        uklad_wyboru.addWidget(self._wybor_rodzaju)
        uklad_wyboru.addWidget(QLabel("Osoba:"))
        uklad_wyboru.addWidget(self._wybor_osoby)
        uklad_wyboru.addWidget(QLabel("Przyczyna (ZWUA):"))
        uklad_wyboru.addWidget(self._wybor_przyczyny)
        uklad_wyboru.addWidget(QLabel("Okres (ZWUA):"))
        uklad_wyboru.addWidget(self._okres_id)

        uklad = QVBoxLayout(self)
        uklad.addLayout(uklad_wyboru)
        uklad.addWidget(self._przycisk)
        uklad.addWidget(self._komunikat)
        uklad.addWidget(self._sciezka)
        uklad.addWidget(self._sha256)
        uklad.addWidget(self._otworz_plik)
        uklad.addWidget(self._wydruk)
        self._pokaz_wynik(False)
        self._aktualizuj_pola()

        self._wybor_rodzaju.currentIndexChanged.connect(self._aktualizuj_pola)
        self._przycisk.clicked.connect(self._zapisz)
        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        self._watek.router_bledow.zarejestruj(_POL_ZGLOSZENIE, self._blad)
        self.ustaw_osoby(())

    def wyczysc(self) -> None:
        """Stan jak tuż po zbudowaniu, też po przełączeniu podmiotu."""
        self.ostatni_plik = None
        self._komunikat.setText(_ZDANIE_PUSTE)
        self._sciezka.clear()
        self._sha256.clear()
        self._wydruk.clear()
        self._pokaz_wynik(False)
        self._przycisk.setEnabled(True)
        # Numer okresu i kod przyczyny należą do podmiotu: zostawione po zmianie trafiłyby do ZWUA cudzej firmy.
        self._okres_id.setValue(0)
        self._wybor_przyczyny.setCurrentIndex(0)
        self.ustaw_osoby(())

    def _pokaz_wynik(self, widoczny: bool) -> None:
        self._sciezka.setVisible(widoczny)
        self._sha256.setVisible(widoczny)
        self._wydruk.setVisible(widoczny)
        if not widoczny:
            self._otworz_plik.ustaw_plik(None)

    def _rodzaj(self) -> str:
        return str(self._wybor_rodzaju.currentData())

    def _aktualizuj_pola(self) -> None:
        rodzaj = self._rodzaj()
        self._wybor_przyczyny.setVisible(rodzaj == "ZWUA")
        self._okres_id.setVisible(rodzaj == "ZWUA")

    def _zapisz(self) -> None:
        rodzaj = self._rodzaj()
        osoba = self._wybor_osoby.currentData()
        self._przycisk.setEnabled(False)
        self.ostatni_plik = None
        self._otworz_plik.ustaw_plik(None)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZGLOSZENIE,
            polecenia.zapisz_zgloszenie_zus,
            rodzaj=rodzaj,
            umowa_id=None if osoba in (None, _OSOBA_WLASCICIEL, _OSOBA_WSPOLNIK) else int(osoba),
            wspolnik=osoba == _OSOBA_WSPOLNIK,
            kod_przyczyny=str(self._wybor_przyczyny.currentData() or ""),
            # Pole jest ukryte poza ZWUA, więc numer wpisany wcześniej nie może iść z ZUA ani ZZA.
            okres_id=(self._okres_id.value() or None) if rodzaj == "ZWUA" else None,
            opis=f"Zgłoszenie ZUS {rodzaj}",
        )

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if id_polecenia != _POL_ZGLOSZENIE or not self._kontekst.przyjmij(id_polecenia):
            return
        assert isinstance(wynik, PlikZgloszeniaKedu)
        self._przycisk.setEnabled(True)
        self.ostatni_plik = wynik
        self._komunikat.setText("Plik zapisany i zwalidowany schematem XSD KEDU 5.7. Sprawdź wydruk kontrolny poniżej.")
        plik = opis_pliku(wynik.sciezka, tryb_zdalny=self._watek.tryb_zdalny)
        self._sciezka.setText(f"Plik: {plik}")
        self._otworz_plik.ustaw_plik(wynik.sciezka)
        self._sha256.setText(f"SHA-256: {wynik.sha256}")
        self._wydruk.setPlainText(polecenia.wydruk_kontrolny_zgloszenia_zus(wynik))
        self._pokaz_wynik(True)

    def ustaw_osoby(self, umowy: Iterable[UmowaPlacowa]) -> None:
        """Lista osób: właściciel i wspólnik zawsze, potem umowy z kodem tytułu (nieodpłatne powołanie go nie ma).

        Ekran „Osoby i umowy” woła to po każdym wczytaniu umów, także po dodaniu i korekcie na tym samym ekranie,
        więc panel nie ma własnego odczytu i nie może rozjechać się z listą ekranu."""
        biezacy = self._wybor_osoby.currentData()
        self._wybor_osoby.clear()
        self._wybor_osoby.addItem("Właściciel", _OSOBA_WLASCICIEL)
        self._wybor_osoby.addItem("Wspólnik jednoosobowej spółki z o.o. (kod 05 43 00)", _OSOBA_WSPOLNIK)
        for umowa in umowy:
            if umowa.kod_tytulu is None:
                continue
            opis = f"{umowa.imie} {umowa.nazwisko}, umowa nr {umowa.id}, kod {umowa.kod_tytulu}"
            self._wybor_osoby.addItem(opis, umowa.id)
        indeks = self._wybor_osoby.findData(biezacy)
        self._wybor_osoby.setCurrentIndex(max(indeks, 0))

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._przycisk.setEnabled(True)
        self.ostatni_plik = None
        notatki = "".join(f" {n}" for n in getattr(wyjatek, "__notes__", ()))
        self._komunikat.setText(f"Zgłoszenie nie powstało. {wyjatek}{notatki}")
        self._sciezka.clear()
        self._sha256.clear()
        self._wydruk.clear()
        self._pokaz_wynik(False)
        pokaz_blad_domenowy(self, wyjatek)

