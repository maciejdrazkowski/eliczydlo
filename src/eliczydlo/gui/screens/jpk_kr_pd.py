"""Ekran „JPK_KR_PD”: plik JPK_KR_PD(1) spółki z o.o. za zamknięty okres
obrotowy, potwierdzenie zer w RPD i podgląd sum z pliku.

Ekran niczego nie liczy: kwoty, zera i odmowy idą z adapterów
`gui.polecenia` (ten sam co strona i CLI). Zapis pliku i potwierdzenie zer
idą przez wątek roboczy. Odmowa generatora pokazuje się jako komunikat,
a pytanie o nadpisanie pliku pada dopiero po odmowie „plik istnieje”.
"""

from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.bledy import KsiegiError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.pliki_zdalne import PrzyciskPlikuSerwera, opis_pliku
from eliczydlo.gui.powloka import NakladkaZajetosci, naglowek_ekranu
from eliczydlo.gui.uklady import RzadZawijany
from eliczydlo.uslugi.jpk_kr_pd import ZAKRESY_NIEWYKRYWALNE

_POL_OKRESY = "jpk_kr_pd.okresy"
_POL_STAN = "jpk_kr_pd.stan"
_POL_PODGLAD = "jpk_kr_pd.podglad"
_POL_GENERUJ = "jpk_kr_pd.generuj"
_POL_ZERA = "jpk_kr_pd.zera"
_POL_ZAKRES = "jpk_kr_pd.zakres"

_KOD_BRAK_PLIKU = "ksiegi.jpk_kr_pd_brak_pliku"
_KOD_PLIK_ISTNIEJE = "ksiegi.jpk_kr_pd_plik_istnieje"


class EkranJpkKrPd(QWidget):
    def __init__(self, cfg: Konfiguracja, watek, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._kontekst = PowlokaEkranu(self, watek, cfg.firma_nip, self._podmiot_zmieniony)
        self._zaslona = NakladkaZajetosci(self)
        self._okres_id: int | None = None
        self._ostatnie_pola: list[str] = []

        self._naglowek = naglowek_ekranu("JPK_KR_PD")
        self._wybor_okresu = QComboBox()
        # Pozycje to pełne etykiety okresów: bez tego minimum combo rośnie do najdłuższej z nich.
        self._wybor_okresu.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._wybor_okresu.setMinimumContentsLength(20)
        self._wybor_okresu.currentIndexChanged.connect(self._okres_wybrany)
        self._etykieta_zer = QLabel("Wybierz zamknięty okres obrotowy.")
        self._etykieta_zer.setWordWrap(True)
        self._przycisk_potwierdz = QPushButton("Potwierdź zera w dzienniku")
        self._przycisk_potwierdz.setEnabled(False)
        self._przycisk_potwierdz.clicked.connect(self._potwierdz_zera)
        self._przycisk_zakres = QPushButton("Potwierdź zakres spółki")
        self._przycisk_zakres.setEnabled(False)
        self._przycisk_zakres.clicked.connect(self._potwierdz_zakres)
        self._checkbox_korekta = QCheckBox("Korekta złożonego pliku (CelZlozenia 2)")
        self._przycisk_generuj = QPushButton("Wygeneruj JPK_KR_PD")
        self._przycisk_generuj.setEnabled(False)
        self._przycisk_generuj.clicked.connect(self._generuj)
        self._etykieta_zapisu = QLabel()
        self._etykieta_zapisu.setWordWrap(True)
        self._otworz_plik = PrzyciskPlikuSerwera(watek, self, nazwa_rodzaju="plik JPK_KR_PD")
        self._wynik = QPlainTextEdit()
        self._wynik.setReadOnly(True)

        pasek = RzadZawijany()
        pasek.addWidget(QLabel("Okres obrotowy:"))
        pasek.addWidget(self._wybor_okresu)
        pasek.addStretch()
        pasek.addWidget(self._przycisk_potwierdz)
        pasek.addWidget(self._przycisk_zakres)
        pasek.addWidget(self._checkbox_korekta)
        pasek.addWidget(self._przycisk_generuj)

        uklad = QVBoxLayout(self)
        uklad.addWidget(self._naglowek)
        uklad.addLayout(pasek)
        uklad.addWidget(self._etykieta_zer)
        uklad.addWidget(self._etykieta_zapisu)
        uklad.addWidget(self._otworz_plik)
        uklad.addWidget(self._wynik)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        for polecenie in (_POL_OKRESY, _POL_STAN, _POL_PODGLAD, _POL_GENERUJ, _POL_ZERA, _POL_ZAKRES):
            router.zarejestruj(polecenie, self._blad)

    # --- zlecenia ---

    def showEvent(self, zdarzenie) -> None:  # noqa: N802 — nazwa Qt
        super().showEvent(zdarzenie)
        if self._wybor_okresu.count() == 0:
            self.odswiez_okresy()

    def odswiez_okresy(self) -> None:
        self._kontekst.wyslij(self._watek, _POL_OKRESY, polecenia.pobierz_okresy_obrotowe)

    def _okres_wybrany(self, _indeks: int) -> None:
        okres_id = self._wybor_okresu.currentData()
        self._okres_id = okres_id
        self._przycisk_potwierdz.setEnabled(False)
        self._przycisk_zakres.setEnabled(okres_id is not None)
        self._wyczysc_plik()
        # Wynik poprzedniego okresu nie zostaje na ekranie, nawet gdy podgląd nowego okresu odmówi.
        self._wynik.setPlainText("")
        self._przycisk_generuj.setEnabled(okres_id is not None)
        if okres_id is None:
            self._etykieta_zer.setText("Wybierz zamknięty okres obrotowy.")
            return
        self._odswiez_stan(okres_id)

    def _wyczysc_plik(self) -> None:
        # Plik i korekta należą do jednego okresu i jednego podmiotu. Po zmianie któregoś z nich przycisk
        # „Otwórz plik” nie może otworzyć pliku z poprzedniego wyboru, a zaznaczona korekta nie może przejść dalej.
        self._etykieta_zapisu.setText("")
        self._otworz_plik.ustaw_plik(None)
        self._checkbox_korekta.setChecked(False)

    def _odswiez_stan(self, okres_id: int) -> None:
        self._zaslona.pokaz("Czytanie zer w RPD…")
        self._kontekst.wyslij(self._watek, _POL_STAN, polecenia.stan_zer_jpk_kr_pd, okres_id)
        self._kontekst.wyslij(self._watek, _POL_PODGLAD, polecenia.podglad_jpk_kr_pd, okres_id)

    def _generuj(self) -> None:
        if self._okres_id is None:
            return
        self._zaslona.pokaz("Generowanie JPK_KR_PD…")
        self._kontekst.wyslij(
            self._watek,
            _POL_GENERUJ,
            polecenia.generuj_jpk_kr_pd,
            self._okres_id,
            korekta=self._checkbox_korekta.isChecked(),
        )

    def _potwierdz_zera(self) -> None:
        if self._okres_id is None or not self._ostatnie_pola:
            return
        odpowiedz = QMessageBox.question(
            self,
            "Potwierdzenie zer",
            "Zero w polach " + ", ".join(self._ostatnie_pola) + " zostanie zapisane w dzienniku zdarzeń.\n"
            "Potwierdzać można wyłącznie zero, a nie kwotę. Kontynuować?",
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._zaslona.pokaz("Zapisywanie potwierdzenia zer…")
        self._kontekst.wyslij(
            self._watek, _POL_ZERA, polecenia.potwierdz_zera_jpk_kr_pd, self._okres_id, list(self._ostatnie_pola)
        )

    def _potwierdz_zakres(self) -> None:
        if self._okres_id is None:
            return
        odpowiedz = QMessageBox.question(
            self,
            "Potwierdzenie zakresu",
            "Potwierdzasz, że spółka nie jest w zakresie, którego program nie wykrywa: "
            "jednostka z Załącznika nr 3 (PPP). Zapis trafi do dziennika zdarzeń.\n"
            "Bez tego potwierdzenia plik nie powstanie. Kontynuować?",
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._zaslona.pokaz("Zapisywanie potwierdzenia zakresu…")
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAKRES,
            polecenia.potwierdz_zakres_jpk_kr_pd,
            self._okres_id,
            list(ZAKRESY_NIEWYKRYWALNE),
        )

    # --- wyniki ---

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_OKRESY:
            self._wybor_okresu.blockSignals(True)
            self._wybor_okresu.clear()
            self._wybor_okresu.addItem("— wybierz okres —", None)
            for okres in wynik:  # type: ignore[attr-defined]
                self._wybor_okresu.addItem(okres.etykieta, okres.okres_id)
            self._wybor_okresu.blockSignals(False)
        elif id_polecenia == _POL_STAN:
            self._zaslona.ukryj()
            self._pokaz_stan(wynik)
        elif id_polecenia == _POL_PODGLAD:
            self._zaslona.ukryj()
            self._pokaz_podglad(wynik)
        elif id_polecenia == _POL_GENERUJ:
            self._zaslona.ukryj()
            self._pokaz_zapis(wynik)
            self._odswiez_stan(self._okres_id)  # type: ignore[arg-type]
        elif id_polecenia == _POL_ZERA:
            self._zaslona.ukryj()
            self._pokaz_stan(wynik)
        elif id_polecenia == _POL_ZAKRES:
            self._zaslona.ukryj()
            self._etykieta_zer.setText("Zakres spółki potwierdzony w dzienniku.")

    def _pokaz_stan(self, stan) -> None:
        self._ostatnie_pola = list(stan.do_potwierdzenia)
        zera = ", ".join(stan.zera) if stan.zera else "brak"
        tekst = f"Pola RPD równe zero: {zera}."
        if stan.do_potwierdzenia:
            tekst += f" Do potwierdzenia w dzienniku: {', '.join(stan.do_potwierdzenia)}."
        elif stan.zera:
            tekst += " Wszystkie zera są potwierdzone w dzienniku."
        self._etykieta_zer.setText(tekst)
        self._przycisk_potwierdz.setEnabled(bool(stan.do_potwierdzenia))

    def _pokaz_podglad(self, podglad) -> None:
        linie = [
            f"JPK_KR_PD: {podglad.okres_od} – {podglad.okres_do}, urząd {podglad.kod_urzedu}",
            f"Dekrety: {podglad.liczba_dekretow}, zapisy: {podglad.liczba_zapisow}",
            f"C_1={podglad.c_1} C_2={podglad.c_2} C_3={podglad.c_3} C_4={podglad.c_4} C_5={podglad.c_5}",
        ]
        linie += [f"RPD {pole} = {wartosc}" for pole, wartosc in podglad.rpd.items()]
        linie += [f"NIEZGODNOŚĆ: {n}" for n in podglad.niezgodnosci] or ["Sumy kontrolne zgodne z zapisami."]
        self._wynik.setPlainText("\n".join(linie))

    def _pokaz_zapis(self, wynik) -> None:
        linie = [f"Zapisano {opis_pliku(wynik.sciezka_xml, tryb_zdalny=self._watek.tryb_zdalny)}"]
        linie += [f"OSTRZEŻENIE: {o}" for o in wynik.ostrzezenia]
        self._etykieta_zapisu.setText("\n".join(linie))
        self._otworz_plik.ustaw_plik(wynik.sciezka_xml)

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._zaslona.ukryj()
        if isinstance(wyjatek, KsiegiError) and wyjatek.kod == _KOD_BRAK_PLIKU:
            self._wynik.setPlainText("Nie ma jeszcze pliku JPK_KR_PD za ten okres. Wygeneruj go.")
            return
        if isinstance(wyjatek, KsiegiError) and wyjatek.kod == _KOD_PLIK_ISTNIEJE:
            odpowiedz = QMessageBox.question(
                self,
                "Plik istnieje",
                f"{wyjatek}\n\nNadpisać plik? Nadpisanie zostanie zapisane w dzienniku zdarzeń.",
            )
            if odpowiedz == QMessageBox.StandardButton.Yes and self._okres_id is not None:
                self._zaslona.pokaz("Generowanie JPK_KR_PD…")
                self._kontekst.wyslij(
                    self._watek,
                    _POL_GENERUJ,
                    polecenia.generuj_jpk_kr_pd,
                    self._okres_id,
                    nadpisz=True,
                    korekta=self._checkbox_korekta.isChecked(),
                )
            return
        pokaz_blad_domenowy(self, wyjatek)

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        self._zaslona.ukryj()
        self._okres_id = None
        self._wyczysc_plik()
        self._ostatnie_pola = []
        self._etykieta_zer.setText("Wybierz zamknięty okres obrotowy.")
        self._wynik.setPlainText("")
        self._przycisk_potwierdz.setEnabled(False)
        self._przycisk_zakres.setEnabled(False)
        self._przycisk_generuj.setEnabled(False)
        self._wybor_okresu.blockSignals(True)
        self._wybor_okresu.clear()
        self._wybor_okresu.blockSignals(False)
