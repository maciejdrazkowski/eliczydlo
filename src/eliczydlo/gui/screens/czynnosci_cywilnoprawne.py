"""Ekran „Czynności cywilnoprawne (PCC)”: zakup rzeczy ruchomych od osoby prywatnej i pożyczka
zaciągnięta przez JDG albo spółkę cywilną, z podatkiem i terminem zapłaty.

Ekran niczego nie liczy: wpis i odmowy idą z adapterów `gui.polecenia`, ten sam co strona
i CLI. Stawki i kwoty zwolnień są w rejestrze reguł, a termin 14 dni liczy skrzynka.
"""

from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.pole_daty import PoleDatyBezWartosciPoczatkowej
from eliczydlo.gui.powloka import NakladkaZajetosci, naglowek_ekranu
from eliczydlo.gui.watek_zdalny import potwierdzone_w_dialogu
from eliczydlo.uslugi import czynnosci_cywilnoprawne as uslugi_czynnosci

_POL_STAN = "czynnosci_cywilnoprawne.stan"
_POL_ZAPIS = "czynnosci_cywilnoprawne.zapis"
_POL_WYCOFANIE = "czynnosci_cywilnoprawne.wycofanie"


class EkranCzynnosciCywilnoprawne(QWidget):
    def __init__(self, cfg: Konfiguracja, watek, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._kontekst = PowlokaEkranu(self, watek, cfg.firma_nip, self._podmiot_zmieniony)
        self._zaslona = NakladkaZajetosci(self)

        self._naglowek = naglowek_ekranu("Czynności cywilnoprawne (PCC)")
        self._etykieta = QLabel(
            "Program liczy PCC z reguł na dzień czynności. Zakup rzeczy ruchomych od osoby prywatnej "
            "płaci kupujący, pożyczkę zaciągniętą płaci biorący. Termin 14 dni przesuwa się na dzień "
            "roboczy i trafia do skrzynki. Pożyczka od osoby z I grupy podatkowej nie jest liczona. Pożyczka od wspólnika "
            "spółki cywilnej to zmiana umowy spółki: 0,5 % od całej kwoty, płacą wspólnicy."
        )
        self._etykieta.setWordWrap(True)

        self._rodzaj = QComboBox()
        for kod, opis in uslugi_czynnosci.RODZAJE.items():
            self._rodzaj.addItem(opis, userData=kod)
        # Data startuje pusta: program nie podstawia dnia, który właściciel mógłby zapisać bez patrzenia.
        self._data = PoleDatyBezWartosciPoczatkowej()
        self._wartosc = QLineEdit()
        self._wartosc.setPlaceholderText("w złotych, np. 3500,00")
        self._pozyczkodawca = QComboBox()
        self._pozyczkodawca.addItem("nie dotyczy", userData="")
        for kod, opis in uslugi_czynnosci.pozyczkodawcy_dla(cfg).items():
            self._pozyczkodawca.addItem(opis, userData=kod)
        self._rodzaj.currentIndexChanged.connect(self._rodzaj_zmieniony)
        self._rodzaj_zmieniony(0)

        formularz = QFormLayout()
        formularz.addRow("Rodzaj czynności", self._rodzaj)
        formularz.addRow("Data czynności", self._data)
        formularz.addRow("Wartość (zł)", self._wartosc)
        formularz.addRow("Kto pożycza", self._pozyczkodawca)

        self._przycisk_zapisz = QPushButton("Zapisz czynność")
        self._przycisk_zapisz.setProperty("rola", "glowny")

        # Numer czynności bierze się z tej listy, bo tekst wpisu nie pokazuje numeru. Pusta lista wyłącza przycisk.
        self._wybor_wycofania = QComboBox()
        # Pozycje pochodzą z bazy: bez tego najdłuższa z nich rozpycha całe okno.
        self._wybor_wycofania.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self._wybor_wycofania.setMinimumContentsLength(24)
        self._przycisk_wycofaj = QPushButton("Wycofaj wybraną czynność")
        self._przycisk_wycofaj.setEnabled(False)

        self._wynik = QPlainTextEdit()
        self._wynik.setReadOnly(True)

        uklad = QVBoxLayout(self)
        uklad.addWidget(self._naglowek)
        uklad.addWidget(self._etykieta)
        uklad.addLayout(formularz)
        uklad.addWidget(self._przycisk_zapisz)
        uklad.addWidget(QLabel("Wpisane czynności:"))
        uklad.addWidget(self._wynik)
        uklad.addWidget(QLabel("Wycofaj błędnie wpisaną czynność (usuwa ją z rejestru i ze skrzynki, ślad zostaje w dzienniku):"))
        uklad.addWidget(self._wybor_wycofania)
        uklad.addWidget(self._przycisk_wycofaj)

        self._przycisk_zapisz.clicked.connect(self._zapisz)
        self._przycisk_wycofaj.clicked.connect(self._wycofaj)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        router.zarejestruj(_POL_STAN, self._blad)
        router.zarejestruj(_POL_ZAPIS, self._blad)
        router.zarejestruj(_POL_WYCOFANIE, self._blad)

    # --- zlecenia ---

    def showEvent(self, zdarzenie) -> None:  # noqa: N802, nazwa Qt
        super().showEvent(zdarzenie)
        self.odswiez_stan()

    def odswiez_stan(self) -> None:
        self._zaslona.pokaz("Czytanie czynności…")
        self._kontekst.wyslij(self._watek, _POL_STAN, polecenia.stan_czynnosci_cywilnoprawnych)

    def _zapisz(self) -> None:
        self._zaslona.pokaz("Zapisywanie czynności…")
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAPIS,
            polecenia.zapisz_czynnosc_cywilnoprawna,
            rodzaj=self._rodzaj.currentData(),
            data=self._data.wartosc(),
            wartosc=self._wartosc.text(),
            pozyczkodawca=self._pozyczkodawca.currentData() or None,
            opis="Czynność cywilnoprawna",
        )

    def _wycofaj(self) -> None:
        numer = self._wybor_wycofania.currentData()
        if numer is None:
            return
        odpowiedz = QMessageBox.question(
            self,
            "Wycofanie czynności",
            f"Wycofać czynność nr {numer} z rejestru i ze skrzynki? Termin PCC znika, a ślad zostaje w dzienniku.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._zaslona.pokaz("Wycofywanie czynności…")
        self._kontekst.wyslij(
            self._watek,
            _POL_WYCOFANIE,
            potwierdzone_w_dialogu(self._watek, polecenia.wycofaj_czynnosc_cywilnoprawna),
            czynnosc_id=numer,
            opis=f"Wycofanie czynności cywilnoprawnej nr {numer}",
        )

    def _rodzaj_zmieniony(self, _indeks: int) -> None:
        # Pole kto pożycza dotyczy tylko pożyczki zaciągniętej: przy innych czynnościach
        # wybór jest zablokowany, żeby nie wyszła odmowa za pole, którego nie ma sens wpisywać.
        pozyczka = self._rodzaj.currentData() == "pozyczka_zaciagnieta"
        self._pozyczkodawca.setEnabled(pozyczka)
        if not pozyczka:
            self._pozyczkodawca.setCurrentIndex(0)

    # --- odpowiedzi ---

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._zaslona.ukryj()
        if id_polecenia == _POL_STAN:
            self._pokaz_stan(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_ZAPIS:
            self._wartosc.clear()
            self._data.wyczysc_wybor()
            self.odswiez_stan()
        elif id_polecenia == _POL_WYCOFANIE:
            self.odswiez_stan()

    def _pokaz_stan(self, czynnosci: tuple[uslugi_czynnosci.Czynnosc, ...]) -> None:
        self._wybor_wycofania.clear()
        for czynnosc in czynnosci:
            self._wybor_wycofania.addItem(
                f"nr {czynnosc.id}: {czynnosc.data:%d.%m.%Y}, {uslugi_czynnosci.nazwa_czynnosci(czynnosc)}",
                userData=czynnosc.id,
            )
        self._przycisk_wycofaj.setEnabled(bool(czynnosci))
        if not czynnosci:
            self._wynik.setPlainText("Nie ma wpisanych czynności cywilnoprawnych.")
            return
        linie = []
        for czynnosc in czynnosci:
            podatek = f"PCC {czynnosc.podatek_zl} zł" if czynnosc.termin else "PCC brak do zapłaty"
            linie.append(
                f"{czynnosc.data:%d.%m.%Y}: {uslugi_czynnosci.nazwa_czynnosci(czynnosc)}, "
                f"wartość {formatuj_kwote(czynnosc.wartosc)} zł, {podatek}"
            )
        self._wynik.setPlainText("\n".join(linie))

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._zaslona.ukryj()
        pokaz_blad_domenowy(self, wyjatek)

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        self._wartosc.clear()
        self._wynik.setPlainText("")
        self._zaslona.ukryj()
