"""Ekran „Podatki lokalne”: decyzje i deklaracje podatku od nieruchomości i od środków
transportowych (JDG i spółki cywilnej) z ratami.

Ekran niczego nie liczy: wpis i odmowy idą z adapterów `gui.polecenia`, ten sam co strona
i CLI. Program nie zna stawek. Kwoty i terminy rat wpisuje człowiek z decyzji albo deklaracji.
"""

from __future__ import annotations

from datetime import date

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.powloka import NakladkaZajetosci, naglowek_ekranu
from eliczydlo.gui.uklady import RzadZawijany
from eliczydlo.gui.watek_zdalny import potwierdzone_w_dialogu
from eliczydlo.uslugi import podatki_lokalne as uslugi_podatki_lokalne

_POL_STAN = "podatki_lokalne.stan"
_POL_ZAPIS = "podatki_lokalne.zapis"
_POL_USUNIECIE = "podatki_lokalne.usuniecie"


class EkranPodatkiLokalne(QWidget):
    def __init__(self, cfg: Konfiguracja, watek, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._kontekst = PowlokaEkranu(self, watek, cfg.firma_nip, self._podmiot_zmieniony)
        self._zaslona = NakladkaZajetosci(self)

        self._naglowek = naglowek_ekranu("Podatki lokalne")
        self._etykieta = QLabel(
            "Program nie liczy stawek i nie sprawdza górnych granic. Kwoty i terminy rat "
            "wpisujesz z decyzji gminy albo deklaracji. Rata przypadająca w dzień wolny "
            "przesuwa się na dzień roboczy."
        )
        self._etykieta.setWordWrap(True)

        self._rok = QSpinBox()
        self._rok.setRange(2000, 2100)
        self._rok.setValue(date.today().year)
        self._podatek = QComboBox()
        for kod, nazwa in uslugi_podatki_lokalne.PODATKI.items():
            self._podatek.addItem(nazwa, userData=kod)
        self._dokument = QComboBox()
        for kod, nazwa in uslugi_podatki_lokalne.DOKUMENTY.items():
            self._dokument.addItem(nazwa, userData=kod)
        self._korekta = QCheckBox("Korekta: zastępuje wszystkie raty tego podatku za rok")
        self._raty = QPlainTextEdit()
        self._raty.setPlaceholderText("Jedna rata w wierszu, np. 15.05.2027;1234,56")

        self._przycisk_zapisz = QPushButton("Zapisz decyzję albo deklarację")
        self._przycisk_zapisz.setProperty("rola", "glowny")
        self._przycisk_odswiez = QPushButton("Odśwież")

        # Wpisy wybranego roku, z numerem jako danymi pozycji: nie da się usunąć wpisu, którego nie widać na liście.
        self._decyzje: dict[int, uslugi_podatki_lokalne.Decyzja] = {}
        self._wybor_wpisu = QComboBox()
        self._przycisk_usun = QPushButton("Usuń wybrany wpis")
        self._przycisk_usun.setEnabled(False)

        self._wynik = QPlainTextEdit()
        self._wynik.setReadOnly(True)

        # Sześć elementów w jednej linii przekracza szerokość okna, więc rząd zawija się.
        pasek = RzadZawijany()
        pasek.addWidget(QLabel("Rok:"))
        pasek.addWidget(self._rok)
        pasek.addWidget(self._podatek)
        pasek.addWidget(self._dokument)
        pasek.addWidget(self._korekta)
        pasek.addStretch()
        pasek.addWidget(self._przycisk_odswiez)

        uklad = QVBoxLayout(self)
        uklad.addWidget(self._naglowek)
        uklad.addWidget(self._etykieta)
        uklad.addLayout(pasek)
        uklad.addWidget(QLabel("Raty, jedna na wiersz (termin;kwota):"))
        uklad.addWidget(self._raty)
        uklad.addWidget(self._przycisk_zapisz)
        uklad.addWidget(QLabel("Usuń błędnie wpisany wpis (usuwa też raty z terminów, ślad zostaje w dzienniku). Wybierz wpis z listy:"))
        uklad.addWidget(self._wybor_wpisu)
        uklad.addWidget(self._przycisk_usun)
        uklad.addWidget(QLabel("Wpisane za wybrany rok:"))
        uklad.addWidget(self._wynik)

        self._przycisk_zapisz.clicked.connect(self._zapisz)
        self._przycisk_usun.clicked.connect(self._usun)
        self._przycisk_odswiez.clicked.connect(self.odswiez_stan)
        self._rok.valueChanged.connect(self._decyzja_zmieniona)
        self._podatek.currentIndexChanged.connect(self._decyzja_zmieniona)
        self._dokument.currentIndexChanged.connect(self._decyzja_zmieniona)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        router.zarejestruj(_POL_STAN, self._blad)
        router.zarejestruj(_POL_ZAPIS, self._blad)
        router.zarejestruj(_POL_USUNIECIE, self._blad)

    # --- zlecenia ---

    def showEvent(self, zdarzenie) -> None:  # noqa: N802 — nazwa Qt
        super().showEvent(zdarzenie)
        self.odswiez_stan()

    def odswiez_stan(self) -> None:
        self._zaslona.pokaz("Czytanie decyzji…")
        self._kontekst.wyslij(self._watek, _POL_STAN, polecenia.stan_podatkow_lokalnych, self._rok.value())

    def _decyzja_zmieniona(self, *_: object) -> None:
        """Korekta dotyczy jednej decyzji: podatku za rok i rodzaju dokumentu. Po zmianie któregokolwiek z tych
        pól zaznaczenie z poprzedniej decyzji zostaje odznaczone, zanim właściciel zapisze nową."""
        self._korekta.setChecked(False)
        self.odswiez_stan()

    def _zapisz(self) -> None:
        self._zaslona.pokaz("Zapisywanie decyzji…")
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAPIS,
            polecenia.zapisz_decyzje_podatku_lokalnego,
            self._rok.value(),
            self._podatek.currentData(),
            self._dokument.currentData(),
            self._raty.toPlainText(),
            korekta=self._korekta.isChecked(),
            opis=f"Podatek lokalny za {self._rok.value()} r.",
        )

    def _usun(self) -> None:
        numer = self._wybor_wpisu.currentData()
        if numer is None:
            return
        decyzja = self._decyzje[numer]
        odpowiedz = QMessageBox.question(
            self,
            "Usunięcie wpisu",
            f"Usunąć wpis nr {numer}: {uslugi_podatki_lokalne.PODATKI[decyzja.podatek]}, "
            f"{uslugi_podatki_lokalne.DOKUMENTY[decyzja.dokument]}, rok {decyzja.rok}, rat: {len(decyzja.raty)}? "
            "Terminy tych rat znikną, a ślad zostaje w dzienniku.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._zaslona.pokaz("Usuwanie wpisu…")
        self._kontekst.wyslij(
            self._watek,
            _POL_USUNIECIE,
            potwierdzone_w_dialogu(self._watek, polecenia.usun_decyzje_podatku_lokalnego),
            numer,
            opis=f"Usunięcie wpisu podatku lokalnego nr {numer}",
        )

    # --- odpowiedzi ---

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._zaslona.ukryj()
        if id_polecenia == _POL_STAN:
            self._pokaz_stan(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_ZAPIS:
            self._raty.clear()
            self._korekta.setChecked(False)
            self.odswiez_stan()
        elif id_polecenia == _POL_USUNIECIE:
            self.odswiez_stan()

    def _pokaz_stan(self, decyzje: tuple[uslugi_podatki_lokalne.Decyzja, ...]) -> None:
        self._decyzje = {decyzja.id: decyzja for decyzja in decyzje}
        self._wybor_wpisu.clear()
        for decyzja in decyzje:
            self._wybor_wpisu.addItem(
                f"nr {decyzja.id}: {uslugi_podatki_lokalne.PODATKI[decyzja.podatek]}, "
                f"{uslugi_podatki_lokalne.DOKUMENTY[decyzja.dokument]}, rok {decyzja.rok}",
                userData=decyzja.id,
            )
        self._przycisk_usun.setEnabled(bool(decyzje))
        if not decyzje:
            self._wynik.setPlainText(f"Za {self._rok.value()} r. nie ma wpisanej decyzji ani deklaracji.")
            return
        linie: list[str] = []
        for decyzja in decyzje:
            linie.append(
                f"nr {decyzja.id}: {uslugi_podatki_lokalne.PODATKI[decyzja.podatek]}: "
                f"{uslugi_podatki_lokalne.DOKUMENTY[decyzja.dokument]}, rok {decyzja.rok}"
            )
            for rata in decyzja.raty:
                linie.append(f"  rata {rata.termin:%d.%m.%Y}: {formatuj_kwote(rata.kwota)} zł")
        self._wynik.setPlainText("\n".join(linie))

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._zaslona.ukryj()
        pokaz_blad_domenowy(self, wyjatek)

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        self._decyzje = {}
        self._wybor_wpisu.clear()
        self._przycisk_usun.setEnabled(False)
        self._raty.clear()
        self._korekta.setChecked(False)
        self._wynik.setPlainText("")
        self._zaslona.ukryj()
