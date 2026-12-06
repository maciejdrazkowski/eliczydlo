"""Plany faktur (`plan_faktury`) do zatwierdzenia z poziomu ekranu
Faktury sprzedaży — ta sama trójka akcji co w wierszu poleceń
(`faktury plan lista`, `podgląd`, `odrzuc`, `wystaw-z-planu`) i na
stronie (`/faktury-sprzedaz/plany`).

Plan to przygotowany szkic faktury: nie ma numeru, nie ma wiersza w
`faktura_sprzedazy` i nic nie wyszło do KSeF. Wystawienie planu biegnie
JEDNYM adapterem (`klienci.polecenia.wystaw_fakture_z_planu`), którym
idzie też CLI i strona (reguła 4), i w oknie zdalnym wymaga jawnego
potwierdzenia (`zdalne.WYMAGAJA_POTWIERDZENIA`): kliknięcie w dialogu
potwierdzenia wysyłki jest tym potwierdzeniem, więc wywołanie idzie w
`potwierdzone_w_dialogu`. Plany są wierszami bazy, więc lista i podgląd
czytają lokalną kopię okna zdalnego tak samo jak bazę lokalną."""

from __future__ import annotations

from datetime import date

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia, powloka
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.gui.watek_zdalny import potwierdzone_w_dialogu

_POL_LISTA = "plany_faktur_lista"
_POL_PODGLAD = "plany_faktur_podglad"
_POL_WYSTAW = "plany_faktur_wystaw"
_POL_ODRZUC = "plany_faktur_odrzuc"

_NAGLOWKI = ("Nr", "Skąd", "Nabywca", "Data wystawienia", "Termin płatności")


def _zrodlo_planu(plan) -> str:
    if plan.zrodlo == "cykliczna":
        return f"cykliczna (szablon nr {plan.szablon_id}, termin {plan.termin})"
    return f"podobna z {plan.numer_zrodlowy}"


class PlanyFakturDialog(QDialog):
    #: Emitowany po wystawieniu ALBO odrzuceniu planu — ekran listy
    #: faktur nasłuchuje i odświeża się.
    plan_rozstrzygniety = Signal()

    def __init__(
        self,
        cfg: Konfiguracja,
        watek: WatekBazy,
        stan: StanAplikacji,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._stan = stan
        self._kontekst = PowlokaEkranu(self, watek, cfg.firma_nip)
        self._plany: list = []

        self.setWindowTitle("Plany faktur do zatwierdzenia")
        self.resize(860, 460)

        self._tabela = QTableWidget(0, len(_NAGLOWKI))
        self._tabela.setHorizontalHeaderLabels(_NAGLOWKI)
        powloka.zastosuj_wyglad_tabeli(self._tabela)
        self._tabela.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._tabela.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._tabela.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._tabela.horizontalHeader().setSectionResizeMode(
            2, QHeaderView.ResizeMode.Stretch
        )

        self._etykieta_status = QLabel()
        self._etykieta_status.setObjectName("plany_faktur_status")

        self._przycisk_podglad = QPushButton("Podgląd treści")
        self._przycisk_podglad.setToolTip(
            "Pokazuje nabywcę, daty, termin płatności, pozycje z sumami oraz "
            "oznaczenia GTU i TP, które pójdą na fakturę."
        )
        self._przycisk_wystaw = QPushButton("Wystaw i wyślij")
        self._przycisk_wystaw.setToolTip(
            "Wystawia fakturę z planu tą samą drogą co kreator i wysyła ją "
            "do KSeF w środowisku z paska. Rezerwacja numeru i wysyłka "
            "odmawiają przed krokiem, gdy plan ma datę wsteczną albo miesiąc "
            "przychodu jest zamknięty."
        )
        self._przycisk_odrzuc = QPushButton("Odrzuć plan")
        self._przycisk_odrzuc.setToolTip(
            "Plan traci stan „czeka”; treść zostaje w bazie do wglądu."
        )
        self._przycisk_odswiez = QPushButton("Odśwież")
        self._przycisk_zamknij = QPushButton("Zamknij")
        for przycisk in (self._przycisk_podglad, self._przycisk_wystaw, self._przycisk_odrzuc):
            przycisk.setEnabled(False)

        pasek = QHBoxLayout()
        pasek.addWidget(self._przycisk_podglad)
        pasek.addWidget(self._przycisk_wystaw)
        pasek.addWidget(self._przycisk_odrzuc)
        pasek.addStretch()
        pasek.addWidget(self._przycisk_odswiez)
        pasek.addWidget(self._przycisk_zamknij)

        uklad = QVBoxLayout(self)
        uklad.addWidget(
            QLabel(
                "Plany czekają na zatwierdzenie: żadna faktura z tej listy "
                "nie ma numeru i nic nie poszło do KSeF."
            )
        )
        uklad.addWidget(self._tabela)
        uklad.addWidget(self._etykieta_status)
        uklad.addLayout(pasek)

        self._przycisk_podglad.clicked.connect(self._podglad)
        self._przycisk_wystaw.clicked.connect(self._wystaw)
        self._przycisk_odrzuc.clicked.connect(self._odrzuc)
        self._przycisk_odswiez.clicked.connect(self.odswiez)
        self._przycisk_zamknij.clicked.connect(self.reject)
        self._tabela.selectionModel().selectionChanged.connect(self._selekcja_zmieniona)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        self._watek.router_bledow.zarejestruj(_POL_LISTA, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_PODGLAD, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_WYSTAW, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_ODRZUC, self._blad)
        self.odswiez()

    # --- wczytywanie listy ---

    def odswiez(self) -> None:
        self._kontekst.wyslij(self._watek, _POL_LISTA, polecenia.pobierz_plany_faktur)

    def _ustaw_wiersze(self, plany) -> None:
        self._plany = list(plany)
        self._tabela.setRowCount(len(self._plany))
        for wiersz, plan in enumerate(self._plany):
            self._tabela.setItem(wiersz, 0, QTableWidgetItem(str(plan.id)))
            self._tabela.setItem(wiersz, 1, QTableWidgetItem(_zrodlo_planu(plan)))
            self._tabela.setItem(wiersz, 2, QTableWidgetItem(str(plan.pola["nabywca_nazwa"])))
            self._tabela.setItem(wiersz, 3, QTableWidgetItem(str(plan.pola["data_wystawienia"])))
            self._tabela.setItem(
                wiersz,
                4,
                QTableWidgetItem(
                    "bez terminu"
                    if plan.termin_platnosci_dni is None
                    else f"{plan.termin_platnosci_dni} dni od wystawienia"
                ),
            )
        self._selekcja_zmieniona()

    def _zaznaczony_plan(self):
        indeksy = self._tabela.selectionModel().selectedRows()
        if not indeksy:
            return None
        return self._plany[indeksy[0].row()]

    def _selekcja_zmieniona(self) -> None:
        zaznaczono = self._zaznaczony_plan() is not None
        for przycisk in (self._przycisk_podglad, self._przycisk_wystaw, self._przycisk_odrzuc):
            przycisk.setEnabled(zaznaczono)

    def _ustaw_zajety(self, zajety: bool, komunikat: str = "") -> None:
        for przycisk in (self._przycisk_podglad, self._przycisk_wystaw, self._przycisk_odrzuc):
            przycisk.setEnabled(not zajety and self._zaznaczony_plan() is not None)
        self._przycisk_odswiez.setEnabled(not zajety)
        self._etykieta_status.setText(komunikat)

    # --- akcje ---

    def _podglad(self) -> None:
        plan = self._zaznaczony_plan()
        if plan is None:
            return
        self._ustaw_zajety(True, f"Wczytywanie treści planu nr {plan.id}…")
        self._kontekst.wyslij(
            self._watek, _POL_PODGLAD, polecenia.pobierz_plan_faktury, plan.id
        )

    def _pokaz_podglad(self, podglad) -> None:
        plan = podglad.plan
        pozycje = "\n".join(
            f"  {numer}. {w['nazwa']} x {w['ilosc']} {w['jm']} po {w['cena_netto']} "
            f"netto (VAT {w['stawka_vat']})"
            for numer, w in enumerate(plan.pozycje, start=1)
        )
        QMessageBox.information(
            self,
            f"Plan nr {plan.id}",
            f"Skąd: {_zrodlo_planu(plan)}\n"
            f"Nabywca: {plan.pola['nabywca_nazwa']} (NIP {plan.nabywca_nip})\n"
            f"Adres: {plan.pola['nabywca_adres_l1']} / {plan.pola['nabywca_adres_l2']}\n"
            f"Data wystawienia: {plan.pola['data_wystawienia']}, "
            f"data sprzedaży: {plan.pola['data_sprzedazy']}\n"
            f"Termin płatności: "
            + (
                "faktura bez terminu"
                if plan.termin_platnosci_dni is None
                else f"{plan.termin_platnosci_dni} dni od daty wystawienia"
            )
            + f"\nGTU: {plan.gtu or 'brak'}, TP: {'tak' if plan.tp else 'nie'}, "
            f"usługa budowlana: {'tak' if plan.usluga_budowlana else 'nie'}\n\n"
            f"Pozycje:\n{pozycje}\n\n"
            f"netto {podglad.netto}, VAT {podglad.vat}, brutto {podglad.brutto}",
        )

    def _wystaw(self) -> None:
        plan = self._zaznaczony_plan()
        if plan is None:
            return
        data_planu = date.fromisoformat(str(plan.pola["data_wystawienia"]))
        nadpisana: date | None = None
        if data_planu != date.today():
            tekst, ok = QInputDialog.getText(
                self,
                "Data wystawienia",
                f"Plan ma datę wystawienia {data_planu.isoformat()}, a dziś jest "
                f"{date.today().isoformat()}. Zatwierdzenie wymaga JAWNEJ daty "
                "wystawienia (RRRR-MM-DD):",
            )
            if not ok:
                return
            try:
                nadpisana = date.fromisoformat(tekst.strip())
            except ValueError:
                QMessageBox.warning(
                    self,
                    "Zła data",
                    "Data nie jest napisem RRRR-MM-DD — nic nie zostało zlecone.",
                )
                return
        odpowiedz = QMessageBox.question(
            self,
            "Wystawić fakturę z planu?",
            f"Plan nr {plan.id} ({_zrodlo_planu(plan)}) dla {plan.pola['nabywca_nazwa']} "
            f"(NIP {plan.nabywca_nip}) zostanie wystawiony i WYSŁANY do KSeF "
            f"w środowisku {self._stan.ksef_srodowisko.upper()}. Kontynuować?",
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._ustaw_zajety(True, f"Wystawianie faktury z planu nr {plan.id}…")
        self._kontekst.wyslij(
            self._watek,
            _POL_WYSTAW,
            potwierdzone_w_dialogu(self._watek, polecenia.wystaw_fakture_z_planu),
            opis=f"Zatwierdzenie planu nr {plan.id}",
            plan_id=plan.id,
            srodowisko=self._stan.ksef_srodowisko,
            data_wystawienia_nadpisana=nadpisana,
        )

    def _pokaz_wynik_wystawienia(self, wynik) -> None:
        wystawienie = wynik.wystawienie
        zdanie = (
            f"Wystawiono fakturę {wystawienie.numer} — status: {wystawienie.status}."
        )
        if wystawienie.nr_ksef:
            zdanie += f"\nNumer KSeF: {wystawienie.nr_ksef}"
        zdanie += f"\nPDF: {wynik.sciezka_pdf}"
        QMessageBox.information(self, "Plan zatwierdzony", zdanie)

    def _odrzuc(self) -> None:
        plan = self._zaznaczony_plan()
        if plan is None:
            return
        self._ustaw_zajety(True, f"Odrzucanie planu nr {plan.id}…")
        self._kontekst.wyslij(
            self._watek,
            _POL_ODRZUC,
            polecenia.porzuc_plan,
            plan.id,
            opis=f"Odrzucenie planu nr {plan.id}",
        )

    # --- routing wyników wątku roboczego ---

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        # Zapadka na zaległe odpowiedzi — pierwsza instrukcja metody,
        # przed jakimkolwiek wpisem do interfejsu (patrz `kontekst_powloki.py`).
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_LISTA:
            self._ustaw_wiersze(wynik)
        elif id_polecenia == _POL_PODGLAD:
            self._ustaw_zajety(False)
            self._pokaz_podglad(wynik)
        elif id_polecenia == _POL_WYSTAW:
            self._ustaw_zajety(False)
            self._pokaz_wynik_wystawienia(wynik)
            self.odswiez()
            self.plan_rozstrzygniety.emit()
        elif id_polecenia == _POL_ODRZUC:
            self._ustaw_zajety(False)
            QMessageBox.information(self, "Plan odrzucony", str(wynik))
            self.odswiez()
            self.plan_rozstrzygniety.emit()

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._ustaw_zajety(False)
        pokaz_blad_domenowy(self, wyjatek)
