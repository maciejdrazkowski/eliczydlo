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

from collections.abc import Callable
from datetime import date
from typing import Any

import httpx
from PySide6.QtCore import Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.bledy import OssError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.faktury.model import STAWKI_DOPUSZCZONE
from eliczydlo.gui import polecenia, powloka
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy, potwierdz_nieodwracalne
from eliczydlo.gui.dialogi_faktury import ModalProguOssDialog
from eliczydlo.gui.formularz_zapisu import FormularzZapisu, Pole
from eliczydlo.uslugi.faktury import zastrzezenie_po_wysylce
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.gui.watek_zdalny import potwierdzone_w_dialogu

_POL_LISTA = "plany_faktur_lista"
_POL_PODGLAD = "plany_faktur_podglad"
_POL_WYSTAW = "plany_faktur_wystaw"
_POL_ODRZUC = "plany_faktur_odrzuc"
_POL_PODOBNA = "plany_faktur_podobna"
_POL_CYKLICZNE = "plany_faktur_cykliczne"
_POL_ZALEGLE = "plany_faktur_zalegle"
_POL_PRZED_WYSTAWIENIEM = "plany_faktur_przed_wystawieniem"
_POL_WZNOW = "plany_faktur_wznow"
_POLECENIA_OKNA = (
    _POL_LISTA, _POL_PODGLAD, _POL_WYSTAW, _POL_ODRZUC, _POL_PODOBNA, _POL_CYKLICZNE, _POL_ZALEGLE,
    _POL_PRZED_WYSTAWIENIEM, _POL_WZNOW,
)

_NAGLOWKI = ("Nr", "Skąd", "Nabywca", "Data wystawienia", "Termin płatności", "Stan")

# To samo zdanie co w kreatorze faktury (`kreator_faktury._blad`), tylko z odesłaniem do wznowienia
# planu zamiast do przerwanych wysyłek: tu rozstrzyga `Wznów przerwane wystawienie`.
_ZDANIE_TRANSPORT_PLAN = (
    "Połączenie z KSeF zerwane. NIE WIADOMO, czy faktura została przyjęta. "
    "Zerwane połączenie wygląda po tej stronie tak samo niezależnie od tego, co zdążył "
    "zrobić serwer. Nie wystawiaj tego planu drugi raz, to grozi duplikatem w rejestrze KSeF. "
    "Jeśli plan ma stan „wystawiana”, użyj „Wznów przerwane wystawienie”: zapyta KSeF o stan "
    "tej faktury i nie wyśle jej ponownie."
)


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
        # Dane kroku pośredniego, zanim plan dostanie wynik z wątku roboczego.
        self._oczekujace_wystawienie: tuple[Any, date | None, date | None] | None = None
        # Okres i potwierdzenie wywozu z pól zatwierdzenia: idą do zlecenia po podglądzie, nie do krotki planu.
        self._dodatki_wystawienia: tuple[date | None, date | None, bool] = (None, None, False)
        # Argumenty ostatniego zlecenia wystawienia: ponowienie po modalu progu OSS idzie tymi samymi danymi.
        self._zlecenie_wystawienia: dict[str, Any] | None = None
        self._oczekujace_cykliczne: date | None = None
        # Wysyłka albo wznowienie czeka na odpowiedź wątku: wtedy okno nie może się zamknąć.
        self._zajety = False

        self.setWindowTitle("Plany faktur do zatwierdzenia")
        self.resize(860, 460)

        self._tabela = QTableWidget(0, len(_NAGLOWKI))
        self._tabela.setHorizontalHeaderLabels(_NAGLOWKI)
        powloka.zastosuj_wyglad_tabeli(self._tabela)
        self._tabela.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._tabela.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._tabela.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._tabela.horizontalHeader().setSectionResizeMode(
            2, QHeaderView.ResizeMode.ResizeToContents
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
        self._przycisk_wznow = QPushButton("Wznów przerwane wystawienie")
        self._przycisk_wznow.setToolTip(
            "Plan ma fakturę, której wysyłka została przerwana. Pyta KSeF o numer: "
            "jeśli faktura doszła, domyka księgi; jeśli nie, cofa plan do czekających. "
            "Nie wysyła faktury ponownie."
        )
        self._pole_data_sprzedazy = QLineEdit()
        self._pole_data_sprzedazy.setPlaceholderText("RRRR-MM-DD, puste = data z planu")
        for przycisk in (
            self._przycisk_podglad,
            self._przycisk_wystaw,
            self._przycisk_odrzuc,
            self._przycisk_wznow,
        ):
            przycisk.setEnabled(False)

        pasek = QHBoxLayout()
        pasek.addWidget(self._przycisk_podglad)
        pasek.addWidget(QLabel("Data sprzedaży:"))
        pasek.addWidget(self._pole_data_sprzedazy)
        pasek.addWidget(self._przycisk_wystaw)
        pasek.addWidget(self._przycisk_wznow)
        pasek.addWidget(self._przycisk_odrzuc)
        pasek.addStretch()
        pasek.addWidget(self._przycisk_odswiez)
        pasek.addWidget(self._przycisk_zamknij)

        self._pole_okres_od = QLineEdit()
        self._pole_okres_od.setPlaceholderText("RRRR-MM-DD")
        self._pole_okres_do = QLineEdit()
        self._pole_okres_do.setPlaceholderText("RRRR-MM-DD, równy dacie sprzedaży")
        self._pole_potwierdzenie_wywozu = QCheckBox("Potwierdzam wywóz poza UE (0 EX do nabywcy z UE)")
        #: Plan, dla którego wpisano okres i wywóz: zmiana zaznaczenia na inny plan je czyści.
        self._plan_id_pol: int | None = None
        zatwierdzenie = QHBoxLayout()
        zatwierdzenie.addWidget(QLabel("Okres rozliczeniowy od (art. 19a ust. 3 i 4 albo 5 pkt 4):"))
        zatwierdzenie.addWidget(self._pole_okres_od)
        zatwierdzenie.addWidget(QLabel("do:"))
        zatwierdzenie.addWidget(self._pole_okres_do)
        zatwierdzenie.addWidget(self._pole_potwierdzenie_wywozu)
        zatwierdzenie.addStretch()

        self._pole_numer = QLineEdit()
        self._pole_numer.setPlaceholderText("numer faktury źródłowej")
        self._pole_data_wystawienia = QLineEdit()
        self._pole_data_wystawienia.setPlaceholderText("RRRR-MM-DD, puste = dziś")
        self._pole_gtu = QLineEdit()
        self._pole_gtu.setPlaceholderText("GTU, np. 12,01")
        self._pole_tp = QCheckBox("TP")
        self._przycisk_podobna = QPushButton("Przygotuj plan podobnej")
        self._przycisk_podobna.setToolTip(
            "Szkic planu z faktury źródłowej: numer nie jest rezerwowany, nic nie idzie do KSeF."
        )
        podobna = QHBoxLayout()
        podobna.addWidget(QLabel("Wystaw podobną:"))
        podobna.addWidget(self._pole_numer)
        podobna.addWidget(self._pole_data_wystawienia)
        podobna.addWidget(self._pole_gtu)
        podobna.addWidget(self._pole_tp)
        podobna.addWidget(self._przycisk_podobna)

        self._pole_do_dnia = QLineEdit()
        self._pole_do_dnia.setPlaceholderText("RRRR-MM-DD, puste = dziś")
        self._przycisk_cykliczne = QPushButton("Przygotuj plany cykliczne")
        self._przycisk_cykliczne.setToolTip(
            "Szkice planów z aktywnych szablonów do dnia; nic nie idzie do KSeF."
        )
        cykliczne = QHBoxLayout()
        cykliczne.addWidget(QLabel("Faktury cykliczne do dnia:"))
        cykliczne.addWidget(self._pole_do_dnia)
        cykliczne.addWidget(self._przycisk_cykliczne)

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
        uklad.addLayout(zatwierdzenie)
        uklad.addLayout(podobna)
        uklad.addLayout(cykliczne)

        self._przycisk_podglad.clicked.connect(self._podglad)
        self._przycisk_wystaw.clicked.connect(self._wystaw)
        self._przycisk_wznow.clicked.connect(self._wznow)
        self._przycisk_odrzuc.clicked.connect(self._odrzuc)
        self._przycisk_podobna.clicked.connect(self._podobna)
        self._przycisk_cykliczne.clicked.connect(self._cykliczne)
        self._przycisk_odswiez.clicked.connect(self.odswiez)
        self._przycisk_zamknij.clicked.connect(self.reject)
        self._tabela.selectionModel().selectionChanged.connect(self._selekcja_zmieniona)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        for id_polecenia in _POLECENIA_OKNA:
            self._watek.router_bledow.zarejestruj(id_polecenia, self._blad)
        # Okno żyje krócej niż aplikacja: bez wyrejestrowania drugie otwarcie rzuciłoby ValueError.
        self.finished.connect(self._wyrejestruj_bledy)
        self.odswiez()

    def _wyrejestruj_bledy(self) -> None:
        for id_polecenia in _POLECENIA_OKNA:
            self._watek.router_bledow.wyrejestruj(id_polecenia)

    # --- wczytywanie listy ---

    def odswiez(self) -> None:
        self._kontekst.wyslij(self._watek, _POL_LISTA, polecenia.pobierz_plany_faktur)

    def _ustaw_wiersze(self, plany) -> None:
        # Zaznaczenie idzie za planem po id, nie za numerem wiersza: po odświeżeniu nowy plan
        # nie może przejąć wiersza, na którym stał właściciel.
        zaznaczony = self._zaznaczony_plan()
        self._tabela.clearSelection()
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
            self._tabela.setItem(wiersz, 5, QTableWidgetItem(str(plan.status)))
        if zaznaczony is not None:
            for wiersz, plan in enumerate(self._plany):
                if plan.id == zaznaczony.id:
                    self._tabela.selectRow(wiersz)
                    break
        self._selekcja_zmieniona()

    def _zaznaczony_plan(self):
        indeksy = self._tabela.selectionModel().selectedRows()
        if not indeksy:
            return None
        return self._plany[indeksy[0].row()]

    def _selekcja_zmieniona(self) -> None:
        plan = self._zaznaczony_plan()
        if plan is not None:
            if plan.id != self._plan_id_pol:
                # Okres i wywóz wpisane dla jednego planu nie idą na fakturę innego. Odświeżenie tego samego planu ich nie rusza.
                self._pole_okres_od.clear()
                self._pole_okres_do.clear()
                self._pole_potwierdzenie_wywozu.setChecked(False)
                self._plan_id_pol = plan.id
            self._pole_data_sprzedazy.setText(str(plan.pola["data_sprzedazy"]))
        # Zajętość okna (trwa zlecenie) nie zależy od zaznaczenia: bez niej wznowienie innego planu odblokowałoby się w trakcie wysyłki.
        self._odswiez_przyciski(self._zajety)

    def _odswiez_przyciski(self, zajety: bool = False) -> None:
        """Przyciski zależą od stanu planu: wystawić i odrzucić można plan czekający,
        wznowić wyłącznie plan `wystawiana` (przerwane wystawienie)."""
        plan = self._zaznaczony_plan()
        aktywny = not zajety and plan is not None
        self._przycisk_podglad.setEnabled(aktywny)
        self._przycisk_odrzuc.setEnabled(aktywny)
        self._przycisk_wystaw.setEnabled(aktywny and plan.status == "czeka")
        self._przycisk_wznow.setEnabled(aktywny and plan.status == "wystawiana")

    def _ustaw_zajety(self, zajety: bool, komunikat: str = "") -> None:
        self._zajety = zajety
        self._odswiez_przyciski(zajety)
        self._przycisk_odswiez.setEnabled(not zajety)
        self._przycisk_zamknij.setEnabled(not zajety)
        self._etykieta_status.setText(komunikat)

    def reject(self) -> None:
        # Zamknięcie w trakcie wysyłki zostawiłoby wynik bez okna: sukces ginie po cichu,
        # a odmowa trafia do dialogu, który już zniknął. Okno zamyka się po odpowiedzi.
        if self._zajety:
            return
        super().reject()

    def closeEvent(self, zdarzenie: QCloseEvent) -> None:
        if self._zajety:
            zdarzenie.ignore()
            return
        super().closeEvent(zdarzenie)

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
            f"JST: {podglad.jst.opis()}; GV: {podglad.gv.opis()}\n"
            f"Data wystawienia: {plan.pola['data_wystawienia']}, "
            f"data sprzedaży: {plan.pola['data_sprzedazy']}\n"
            f"Termin płatności: "
            + (
                "faktura bez terminu"
                if plan.termin_platnosci_dni is None
                else f"{plan.termin_platnosci_dni} dni od daty wystawienia"
            )
            + f"\nGTU: {plan.gtu or 'brak'}, TP: {'tak' if plan.tp else 'nie'}, "
            f"usługa budowlana: {'tak' if plan.usluga_budowlana else 'nie'}, "
            f"usługa z art. 19a ust. 5 pkt 4: {'tak' if plan.pola.get('usluga_art19a_5pkt4') else 'nie'}, "
            f"usługa z art. 19a ust. 3 i 4: {'tak' if plan.pola.get('usluga_art19a_ust3_4') else 'nie'}, "
            f"usługa okresowa: {'tak' if plan.pola.get('usluga_okresowa') else 'nie'}\n\n"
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
        sprzedaz = self._pole_data_sprzedazy.text().strip()
        nadpisana_sprzedazy: date | None = None
        if sprzedaz and sprzedaz != str(plan.pola["data_sprzedazy"]):
            try:
                nadpisana_sprzedazy = date.fromisoformat(sprzedaz)
            except ValueError:
                QMessageBox.warning(
                    self,
                    "Zła data sprzedaży",
                    "Data sprzedaży nie jest napisem RRRR-MM-DD — nic nie zostało zlecone.",
                )
                return
        okresy: list[date | None] = []
        for pole, nazwa in ((self._pole_okres_od, "Okres od"), (self._pole_okres_do, "Okres do")):
            tekst = pole.text().strip()
            if not tekst:
                okresy.append(None)
                continue
            try:
                okresy.append(date.fromisoformat(tekst))
            except ValueError:
                QMessageBox.warning(
                    self,
                    "Zła data okresu",
                    f"{nazwa} nie jest napisem RRRR-MM-DD — nic nie zostało zlecone.",
                )
                return
        self._dodatki_wystawienia = (okresy[0], okresy[1], self._pole_potwierdzenie_wywozu.isChecked())
        # Podgląd planu idzie przed pytaniem o wysyłkę: ostrzeżenie art. 9a jest
        # z niego, a zlecenie wysyłki dopiero po odpowiedzi na nie.
        self._oczekujace_wystawienie = (plan, nadpisana, nadpisana_sprzedazy)
        self._ustaw_zajety(True, f"Sprawdzanie planu nr {plan.id} przed wystawieniem…")
        self._kontekst.wyslij(
            self._watek,
            _POL_PRZED_WYSTAWIENIEM,
            polecenia.pobierz_plan_faktury,
            plan.id,
            opis=f"Podgląd planu nr {plan.id} przed wystawieniem",
        )

    def _dokoncz_wystawienie(self, podglad) -> None:
        """Drugi krok `_wystaw`: ostrzeżenie art. 9a z podglądu, potem pytanie o wysyłkę.
        Bez zgody na każdym kroku nic nie idzie do wątku roboczego."""
        oczekujace = self._oczekujace_wystawienie
        if oczekujace is None:
            return
        plan, nadpisana, nadpisana_sprzedazy = oczekujace
        self._oczekujace_wystawienie = None
        okres_od, okres_do, potwierdzenie_wywozu = self._dodatki_wystawienia
        self._dodatki_wystawienia = (None, None, False)
        self._ustaw_zajety(False)
        potwierdzono_9a = False
        if podglad.ostrzezenie_9a:
            odpowiedz9a = QMessageBox.question(
                self,
                "Art. 9a: kontrahent z listy pracodawców",
                f"{podglad.ostrzezenie_9a}\n\nWystawić fakturę mimo ostrzeżenia? "
                "Potwierdzasz art. 9a dopiero po ocenie zakresu usług.",
            )
            if odpowiedz9a != QMessageBox.StandardButton.Yes:
                return
            potwierdzono_9a = True
        # Czerwone potwierdzenie z tym, co faktycznie pójdzie do KSeF: sumy z podglądu
        # i daty po nadpisaniu (nadpisana data wystawienia nie rusza sprzedaży).
        data_wystawienia = nadpisana or date.fromisoformat(str(plan.pola["data_wystawienia"]))
        data_sprzedazy = nadpisana_sprzedazy or date.fromisoformat(str(plan.pola["data_sprzedazy"]))
        okres_zdanie = (
            f"Okres rozliczeniowy od {okres_od.isoformat() if okres_od else 'brak'} do "
            f"{okres_do.isoformat() if okres_do else 'brak'}.\n"
            if okres_od or okres_do
            else ""
        )
        wywoz_zdanie = "Potwierdzony wywóz poza UE (0 EX).\n" if potwierdzenie_wywozu else ""
        skutki = (
            f"Plan nr {plan.id} ({_zrodlo_planu(plan)}) dla {plan.pola['nabywca_nazwa']} "
            f"(NIP {plan.nabywca_nip}) zostanie wystawiony i WYSŁANY do KSeF "
            f"w środowisku {self._stan.ksef_srodowisko.upper()}.\n"
            f"Data wystawienia: {data_wystawienia.isoformat()}, "
            f"data sprzedaży: {data_sprzedazy.isoformat()}.\n"
            f"JST: {podglad.jst.opis()}; GV: {podglad.gv.opis()}.\n"
            f"{okres_zdanie}{wywoz_zdanie}"
            f"Netto {formatuj_kwote(podglad.netto)} zł, VAT {formatuj_kwote(podglad.vat)} zł, "
            f"brutto {formatuj_kwote(podglad.brutto)} zł.\n"
            "Wysłanej do KSeF faktury nie da się cofnąć."
        )
        if not potwierdz_nieodwracalne(
            self,
            "Wystawić fakturę z planu i wysłać do KSeF?",
            skutki=skutki,
            napis_potwierdzenia="Wystaw i wyślij",
        ):
            return
        self._ustaw_zajety(True, f"Wystawianie faktury z planu nr {plan.id}…")
        self._zlecenie_wystawienia = {
            "opis": f"Zatwierdzenie planu nr {plan.id}",
            "plan_id": plan.id,
            "srodowisko": self._stan.ksef_srodowisko,
            "potwierdzono_9a": potwierdzono_9a,
            "data_wystawienia_nadpisana": nadpisana,
            "data_sprzedazy_nadpisana": nadpisana_sprzedazy,
            "okres_od": okres_od,
            "okres_do": okres_do,
            "potwierdzenie_wywozu": potwierdzenie_wywozu,
        }
        self._wyslij_wystawienie()

    def _wyslij_wystawienie(self, *, potwierdzono_przesuniecie_progu_oss: bool = False) -> None:
        """Zleca wystawienie tymi argumentami, które właściciel widział w potwierdzeniu. Ponowienie po modalu progu OSS
        idzie tym samym zleceniem z flagą: odmowa pada przed rezerwacją numeru, więc nic się nie dubluje."""
        zlecenie = self._zlecenie_wystawienia
        assert zlecenie is not None
        self._kontekst.wyslij(
            self._watek,
            _POL_WYSTAW,
            potwierdzone_w_dialogu(self._watek, polecenia.wystaw_fakture_z_planu),
            **zlecenie,
            potwierdzono_przesuniecie_progu_oss=potwierdzono_przesuniecie_progu_oss,
        )

    def _potwierdz_prog_oss(self, wyjatek: OssError) -> None:
        """Odmowa progu: pokazuje treść odmowy w `ModalProguOssDialog`. Po zaznaczeniu zleca to samo wystawienie
        z flagą. Anulowanie zostawia plan w stanie czekającym."""
        self._ustaw_zajety(False)
        modal = ModalProguOssDialog(str(wyjatek), parent=self)
        if modal.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True, "Wystawianie faktury z planu po potwierdzeniu progu OSS…")
        self._wyslij_wystawienie(potwierdzono_przesuniecie_progu_oss=True)

    def _pokaz_wznowienie(self, wynik) -> None:
        QMessageBox.information(self, "Wznowienie planu", wynik.opis)

    def _pokaz_wynik_wystawienia(self, wynik) -> None:
        wystawienie = wynik.wystawienie
        zdanie = (
            f"Wystawiono fakturę {wystawienie.numer} — status: {wystawienie.status}."
        )
        if wystawienie.nr_ksef:
            zdanie += f"\nNumer KSeF: {wystawienie.nr_ksef}"
        if wynik.sciezka_pdf is not None:
            zdanie += f"\nPDF: {wynik.sciezka_pdf}"
        # Tytuł „zatwierdzony” tylko, gdy zapis po wysyłce się dopełnił; przy zastrzeżeniu mówi o tym ostrzeżenie niżej.
        zastrzezenie = zastrzezenie_po_wysylce(wynik)
        tytul = "Plan zatwierdzony" if zastrzezenie is None else "Plan w KSeF"
        QMessageBox.information(self, tytul, zdanie)
        ostrzezenia = [
            *wystawienie.ostrzezenia_limitu_vat,
            *wystawienie.ostrzezenia_bialej_listy,
            *wystawienie.ostrzezenia_vat_ue,
            *wystawienie.ostrzezenia_terminu,
            *wystawienie.ostrzezenia_bezpieczenstwa,
        ]
        # Zapis UPO po wysyłce może się nie udać (brak miejsca, uprawnień): faktura w KSeF zostaje, plik czeka na ponowienie.
        if wystawienie.ostrzezenie_pliku_upo is not None:
            ostrzezenia.append(wystawienie.ostrzezenie_pliku_upo)
        zapis = getattr(wynik, "ostrzezenie_zapisu", None)
        if zapis:
            ostrzezenia.append(zapis)
        if ostrzezenia:
            QMessageBox.warning(self, "Faktura wystawiona: ostrzeżenia", "\n\n".join(ostrzezenia))
        # Faktura z planu jest już w KSeF: odmowa KPiR albo niedokończony zapis wraca tu, nie jako sukces.
        if zastrzezenie is not None:
            QMessageBox.warning(self, "Plan w KSeF: zapis niedokończony", zastrzezenie)

    def _odrzuc(self) -> None:
        plan = self._zaznaczony_plan()
        if plan is None:
            return
        skutki = (
            f"Plan nr {plan.id} ({_zrodlo_planu(plan)}) dla {plan.pola['nabywca_nazwa']} "
            f"(NIP {plan.nabywca_nip}) przestanie być do zatwierdzenia. Treść zostaje w bazie do wglądu."
        )
        if plan.zrodlo == "cykliczna":
            skutki += (
                "\nOdrzucony termin nie wróci: przy kolejnym przygotowaniu planów cyklicznych "
                "program go nie utworzy."
            )
        if not potwierdz_nieodwracalne(
            self,
            "Odrzucić plan?",
            skutki=skutki,
            napis_potwierdzenia="Odrzuć plan",
        ):
            return
        self._ustaw_zajety(True, f"Odrzucanie planu nr {plan.id}…")
        self._kontekst.wyslij(
            self._watek,
            _POL_ODRZUC,
            polecenia.porzuc_plan,
            plan.id,
            opis=f"Odrzucenie planu nr {plan.id}",
        )

    # --- plany z faktury podobnej i cykliczne: ta sama usługa co CLI ---

    def _podobna(self) -> None:
        numer = self._pole_numer.text().strip()
        if not numer:
            QMessageBox.warning(self, "Brak numeru", "Podaj numer faktury źródłowej.")
            return
        wystawienie = self._data_pola(self._pole_data_wystawienia.text(), date.today())
        if wystawienie is None:
            return
        # Odpowiedzi JST i GV pyta człowiek (te same pola co przy szablonie cyklicznym): stara faktura ich nie niesie.
        formularz = FormularzZapisu(f"Odpowiedzi JST i GV planu podobnej do {numer}", _POLA_ZNACZNIKOW_PODMIOTU, self)
        if formularz.exec() != QDialog.DialogCode.Accepted:
            return
        w = formularz.wartosci()
        self._przycisk_podobna.setEnabled(False)
        self._ustaw_zajety(True, f"Przygotowanie planu podobnej do {numer}…")
        self._kontekst.wyslij(
            self._watek,
            _POL_PODOBNA,
            polecenia.zaplanuj_podobna,
            numer_zrodlowy=numer,
            data_wystawienia=wystawienie,
            data_sprzedazy=wystawienie,
            gtu=self._pole_gtu.text().strip(),
            tp=self._pole_tp.isChecked(),
            jst=w["jst"],
            jst_nip=w["jst_nip"],
            jst_nazwa=w["jst_nazwa"],
            gv=w["gv"],
            gv_nip=w["gv_nip"],
            gv_nazwa=w["gv_nazwa"],
            opis=f"Plan podobnej do {numer}",
        )

    def _cykliczne(self) -> None:
        do_dnia = self._data_pola(self._pole_do_dnia.text(), date.today())
        if do_dnia is None:
            return
        self._przycisk_cykliczne.setEnabled(False)
        # Zaległe terminy są pokazywane PRZED zapisem planów: zgody na nie nie ma
        # w samym zapisie, więc najpierw czytamy je i pytamy.
        self._oczekujace_cykliczne = do_dnia
        self._ustaw_zajety(True, f"Zaległe terminy szablonów do {do_dnia.isoformat()}…")
        self._kontekst.wyslij(
            self._watek,
            _POL_ZALEGLE,
            polecenia.pobierz_zalegle_terminy,
            do_dnia=do_dnia,
            opis=f"Zaległe terminy do {do_dnia.isoformat()}",
        )

    def _po_zalegle(self, zalegle) -> None:
        """Ostrzeżenie o zaległych terminach przed zapisem planów cyklicznych."""
        do_dnia = self._oczekujace_cykliczne
        if do_dnia is None:
            return
        self._oczekujace_cykliczne = None
        if zalegle:
            opis = "\n".join(
                f"szablon nr {z.szablon_id} ({z.szablon_nazwa}): {z.liczba} zaległych terminów bez planu: "
                f"od {z.pierwszy_dzien_miesiaca.isoformat()}, najstarszy {z.najstarszy.isoformat()}"
                for z in zalegle
            )
            odpowiedz = QMessageBox.question(
                self,
                "Zaległe terminy szablonów",
                f"{opis}\n\nProgram nie wie, czy te faktury wystawiono poza nim, więc przygotuje "
                "plan na każdy z nich. Przygotować plany?",
            )
            if odpowiedz != QMessageBox.StandardButton.Yes:
                self._przycisk_cykliczne.setEnabled(True)
                self._ustaw_zajety(False, "Plany cykliczne nie zostały przygotowane.")
                return
        self._ustaw_zajety(True, f"Plany cykliczne do {do_dnia.isoformat()}…")
        self._kontekst.wyslij(
            self._watek,
            _POL_CYKLICZNE,
            polecenia.przygotuj_plany_cykliczne,
            do_dnia=do_dnia,
            opis=f"Plany cykliczne do {do_dnia.isoformat()}",
        )

    def _wznow(self) -> None:
        plan = self._zaznaczony_plan()
        if plan is None:
            return
        odpowiedz = QMessageBox.question(
            self,
            "Wznowić wystawienie?",
            f"Plan nr {plan.id} ma wysyłkę przerwaną po otwarciu żądania do KSeF. Program zapyta KSeF "
            "o numer tej faktury: jeśli dotarła, domknie księgi, jeśli nie, cofnie plan do czekających. "
            "Nie wysyła faktury ponownie. Kontynuować?",
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._ustaw_zajety(True, f"Wznawianie planu nr {plan.id}…")
        self._kontekst.wyslij(
            self._watek,
            _POL_WZNOW,
            potwierdzone_w_dialogu(self._watek, polecenia.wznow_plan_faktury),
            opis=f"Wznowienie planu nr {plan.id}",
            plan_id=plan.id,
        )

    def _data_pola(self, tekst: str, domyslna: date) -> date | None:
        if not tekst.strip():
            return domyslna
        try:
            return date.fromisoformat(tekst.strip())
        except ValueError:
            QMessageBox.warning(self, "Zła data", f"Data {tekst.strip()!r} nie ma postaci RRRR-MM-DD.")
            return None

    # --- routing wyników wątku roboczego ---

    def _wynik_gotowy(self, id_polecenia: object, wynik: Any) -> None:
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
            QMessageBox.information(
                self, "Plan odrzucony", f"Plan nr {wynik.id} odrzucony. Treść zostaje w bazie do wglądu."
            )
            self.odswiez()
            self.plan_rozstrzygniety.emit()
        elif id_polecenia == _POL_PRZED_WYSTAWIENIEM:
            self._dokoncz_wystawienie(wynik)
        elif id_polecenia == _POL_ZALEGLE:
            self._po_zalegle(wynik)
        elif id_polecenia == _POL_WZNOW:
            self._ustaw_zajety(False)
            self._pokaz_wznowienie(wynik)
            self.odswiez()
            self.plan_rozstrzygniety.emit()
        elif id_polecenia == _POL_PODOBNA:
            self._przycisk_podobna.setEnabled(True)
            self._ustaw_zajety(False)
            QMessageBox.information(
                self,
                "Plan zapisany",
                f"Plan nr {wynik} zapisany (stan: czeka). Nic nie wysłano, numer nie został zarezerwowany.",
            )
            self.odswiez()
        elif id_polecenia == _POL_CYKLICZNE:
            self._przycisk_cykliczne.setEnabled(True)
            self._ustaw_zajety(False)
            QMessageBox.information(
                self,
                "Plany przygotowane",
                "Szkice planów zapisane (stan: czeka). Nic nie wysłano, numery nie zostały zarezerwowane.",
            )
            self.odswiez()

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_PODOBNA:
            self._przycisk_podobna.setEnabled(True)
        if id_polecenia in (_POL_CYKLICZNE, _POL_ZALEGLE):
            self._przycisk_cykliczne.setEnabled(True)
        if id_polecenia == _POL_PRZED_WYSTAWIENIEM:
            self._oczekujace_wystawienie = None
        self._ustaw_zajety(False)
        # Odmowa progu OSS pada przed numerem, więc plan został czeka: zamiast błędu pytamy o potwierdzenie
        # i ponawiamy zlecenie tymi samymi danymi z flagą. Lista i sygnał nie są potrzebne, plan nie zmienił stanu.
        if id_polecenia == _POL_WYSTAW and isinstance(wyjatek, OssError) and wyjatek.kod == "oss.prog_przesuniety":
            self._potwierdz_prog_oss(wyjatek)
            return
        # Przy wystawianiu i wznawianiu plan może zostać w stanie `wystawiana`, więc lista ma
        # pokazać stan z bazy, a ekran sygnalizuje rozstrzygnięcie tak samo jak po sukcesie.
        if id_polecenia in (_POL_WYSTAW, _POL_WZNOW):
            self.odswiez()
            self.plan_rozstrzygniety.emit()
        # Zerwane połączenie nie mówi, czy KSeF przyjął fakturę, i w tym miejscu nie wolno
        # zgadywać tego z surowego komunikatu transportu. Zdanie jak w kreatorze faktury.
        if id_polecenia in (_POL_WYSTAW, _POL_WZNOW) and isinstance(wyjatek, httpx.TransportError):
            QMessageBox.warning(self, "Wysyłka niedokończona", _ZDANIE_TRANSPORT_PLAN)
            return
        pokaz_blad_domenowy(self, wyjatek)


# Kartoteka pozycji i szablony cykliczne to dwa okna z przycisków obok planów faktur. Pola wpisuje
# człowiek, bez wartości domyślnych, a zapisy idą tymi samymi usługami co `pozycje ...` i
# `faktury cykliczne ...` oraz strona.
_POL_KARTOTEKA_LISTA = "kartoteka_pozycji_lista"
_POL_KARTOTEKA_DODAJ = "kartoteka_pozycji_dodaj"
_POL_KARTOTEKA_CENA = "kartoteka_pozycji_cena"
_POL_KARTOTEKA_STAN = "kartoteka_pozycji_stan"
_POL_SZABLONY_LISTA = "szablony_cykliczne_lista"
_POL_SZABLONY_DODAJ = "szablony_cykliczne_dodaj"
_POL_SZABLONY_ZATRZYMAJ = "szablony_cykliczne_zatrzymaj"
_POL_SZABLONY_WZNOW = "szablony_cykliczne_wznow"
_POL_SZABLONY_ZNACZNIKI = "szablony_cykliczne_znaczniki"
#: Jedna lista dla rejestracji i wyrejestrowania okna szablonów: brak któregoś id przy wyrejestrowaniu
#: zostawia go zarejestrowanego, a drugie otwarcie okna rzuca ValueError w `RouterBledow.zarejestruj`.
_POLECENIA_SZABLONOW = (
    _POL_SZABLONY_LISTA,
    _POL_SZABLONY_DODAJ,
    _POL_SZABLONY_ZATRZYMAJ,
    _POL_SZABLONY_WZNOW,
    _POL_SZABLONY_ZNACZNIKI,
)

_WYBORY_TAK_NIE: tuple[tuple[str, str], ...] = (("tak", "tak"), ("nie", "nie"))
_WYBORY_STAWEK: tuple[tuple[str, str], ...] = tuple((stawka, stawka) for stawka in STAWKI_DOPUSZCZONE)
_WYBORY_TRYBU_VAT: tuple[tuple[str, str], ...] = (("vat", "vat"), ("zwolniony_113", "zwolniony_113"))
_WYBORY_ROD_ZAL15: tuple[tuple[str, str], ...] = (("towar", "towar"), ("usluga", "usługa"))

_NAGLOWKI_KARTOTEKI = ("Nr", "Nazwa", "JM", "Cena netto", "Stawka VAT", "Załącznik 15", "Stan")
_POLA_POZYCJI_KARTOTEKI = (
    Pole("nazwa", "Nazwa", "np. Usługa programistyczna"),
    Pole("jm", "Jednostka miary", "np. szt, godz"),
    Pole("cena_netto", "Cena netto", "np. 150,00"),
    Pole("stawka_vat", "Stawka VAT", wybory=_WYBORY_STAWEK),
    Pole("zalacznik_15", "Załącznik 15", wybory=_WYBORY_TAK_NIE),
    Pole("towar_zal15", "Rodzaj z załącznika 15", "puste: nie podano", wybory=_WYBORY_ROD_ZAL15, opcjonalne=True),
)
_POLA_CENY_POZYCJI = (Pole("cena_netto", "Nowa cena netto", "np. 150,00"),)

_NAGLOWKI_SZABLONOW = (
    "Nr", "Nazwa", "Nabywca", "NIP nabywcy", "Co ile mies.", "Dzień", "Od", "Stan", "JST i GV",
)
# Odpowiedzi na JST i GV z Podmiot3 jak w formularzu faktury: wybór tak/nie jest wymagany, NIP i nazwa tylko przy „tak”.
_POLA_ZNACZNIKOW_PODMIOTU = (
    Pole("jst", "Jednostka podrzędna JST (wymagane: tak albo nie)", wybory=_WYBORY_TAK_NIE),
    Pole("jst_nip", "NIP jednostki JST (przy tak; Podmiot3, rola 8)", "bez myślników", opcjonalne=True),
    Pole("jst_nazwa", "Nazwa jednostki JST (przy tak)", opcjonalne=True),
    Pole("gv", "Faktura dotyczy członka grupy VAT (wymagane: tak albo nie)", wybory=_WYBORY_TAK_NIE),
    Pole("gv_nip", "NIP członka grupy VAT (przy tak; Podmiot3, rola 10)", "bez myślników", opcjonalne=True),
    Pole("gv_nazwa", "Nazwa członka grupy VAT (przy tak)", opcjonalne=True),
)
_POLA_SZABLONU_CYKLICZNEGO = (
    Pole("nazwa", "Nazwa szablonu", "np. Abonament miesięczny"),
    Pole("nabywca_nip", "NIP nabywcy", "bez myślników"),
    Pole("nabywca_nazwa", "Nazwa nabywcy"),
    Pole("nabywca_adres_l1", "Adres nabywcy, linia 1"),
    Pole("nabywca_adres_l2", "Adres nabywcy, linia 2", "kod i miejscowość"),
    Pole("tryb_vat", "Tryb VAT", wybory=_WYBORY_TRYBU_VAT),
    # GTU, TP i znaczniki usługi (budowlana, art. 19a ust. 5 pkt 4, okresowa) idą do planu i do rejestru VAT;
    # nie są wartościami domyślnymi.
    # Pola tak/nie bez zaznaczenia są wymagane, więc program nie zakłada „nie” za człowieka.
    Pole("gtu", "Kody GTU", "np. 12 albo 12,13; puste: bez GTU", opcjonalne=True),
    Pole("tp", "Nabywca jest podmiotem powiązanym (TP)", wybory=_WYBORY_TAK_NIE),
    Pole("usluga_budowlana", "Usługa budowlana lub budowlano-montażowa", wybory=_WYBORY_TAK_NIE),
    Pole(
        "usluga_art19a_5pkt4",
        "Usługa z art. 19a ust. 5 pkt 4 (najem, dzierżawa, obsługa prawna i biurowa, telekomunikacja)",
        wybory=_WYBORY_TAK_NIE,
    ),
    Pole(
        "usluga_art19a_ust3_4",
        "Usługa z art. 19a ust. 3 i 4 (rozliczana okresami, wymaga reguły okresu)",
        wybory=_WYBORY_TAK_NIE,
    ),
    Pole("usluga_okresowa", "Usługa rozliczana w okresach (art. 14 ust. 1e PIT)", wybory=_WYBORY_TAK_NIE),
    # Reguła okresu jest wymagana przy usłudze z art. 19a ust. 5 pkt 4 albo ust. 3 i 4; bez niej szablon odmawia (program nie zgaduje).
    Pole("okres_regula", "Reguła okresu (art. 19a ust. 5 pkt 4 albo ust. 3 i 4)", "miesiac-sprzedazy albo puste", opcjonalne=True),
    *_POLA_ZNACZNIKOW_PODMIOTU,
    Pole("miejsce_wystawienia", "Miejsce wystawienia"),
    Pole("sprzedawca_adres_l1", "Adres sprzedawcy, linia 1"),
    Pole("sprzedawca_adres_l2", "Adres sprzedawcy, linia 2", "kod i miejscowość"),
    Pole("co_ile_miesiecy", "Co ile miesięcy", "np. 1"),
    Pole("dzien_wystawienia", "Dzień wystawienia", "np. 10"),
    Pole("od", "Pierwszy termin", "RRRR-MM-DD"),
    Pole("termin_platnosci_dni", "Termin płatności (dni)", "puste: faktura bez terminu", opcjonalne=True),
    Pole("pozycja_nazwa", "Pozycja: nazwa"),
    Pole("pozycja_ilosc", "Pozycja: ilość", "np. 1"),
    Pole("pozycja_jm", "Pozycja: jednostka miary", "np. szt"),
    Pole("pozycja_cena_netto", "Pozycja: cena netto", "np. 500,00"),
    Pole("pozycja_stawka_vat", "Pozycja: stawka VAT", wybory=_WYBORY_STAWEK),
    Pole("pozycja_zalacznik_15", "Pozycja: załącznik 15", wybory=_WYBORY_TAK_NIE),
    Pole("pozycja_towar_zal15", "Pozycja: rodzaj z załącznika 15", "puste: nie podano", wybory=_WYBORY_ROD_ZAL15, opcjonalne=True),
)


def _liczba_calkowita(tekst: str, pole: str) -> int:
    try:
        return int(tekst)
    except ValueError:
        raise ValueError(f"Pole „{pole}” ma być liczbą całkowitą.") from None


def _data_rrrr_mm_dd(tekst: str, pole: str) -> date:
    try:
        return date.fromisoformat(tekst)
    except ValueError:
        raise ValueError(f"Pole „{pole}” ma postać RRRR-MM-DD.") from None


class KartotekaPozycjiDialog(QDialog):
    """Kartoteka pozycji faktury sprzedaży: definicje z ceną netto, które przy wystawianiu wpisuje
    się na fakturę. Dodanie, zmiana ceny i wycofanie to te same usługi co `pozycje dodaj|cena|
    aktywuj|dezaktywuj`. Wycofana pozycja nie zmienia wystawionych faktur."""

    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._watek = watek
        self._kontekst = PowlokaEkranu(self, watek, cfg.firma_nip)
        self._pozycje: tuple[Any, ...] = ()
        self._zajety = False

        self.setWindowTitle("Kartoteka pozycji faktur")
        self.resize(900, 460)

        self._tabela = QTableWidget(0, len(_NAGLOWKI_KARTOTEKI))
        self._tabela.setHorizontalHeaderLabels(_NAGLOWKI_KARTOTEKI)
        powloka.zastosuj_wyglad_tabeli(self._tabela)
        self._przycisk_dodaj = QPushButton("Dodaj pozycję…")
        self._przycisk_dodaj.clicked.connect(self._dodaj)
        self._przycisk_cena = QPushButton("Zmień cenę…")
        self._przycisk_cena.clicked.connect(self._zmien_cene)
        self._przycisk_stan = QPushButton("Wycofaj z użycia")
        self._przycisk_stan.clicked.connect(self._zmien_stan)
        self._przycisk_odswiez = QPushButton("Odśwież")
        self._przycisk_odswiez.clicked.connect(self.odswiez)
        przycisk_zamknij = QPushButton("Zamknij")
        przycisk_zamknij.clicked.connect(self.reject)
        self._etykieta = QLabel()
        self._etykieta.setWordWrap(True)

        pasek = QHBoxLayout()
        for przycisk in (self._przycisk_dodaj, self._przycisk_cena, self._przycisk_stan):
            pasek.addWidget(przycisk)
        pasek.addStretch()
        for przycisk in (self._przycisk_odswiez, przycisk_zamknij):
            pasek.addWidget(przycisk)

        uklad = QVBoxLayout(self)
        uklad.addWidget(self._tabela)
        uklad.addWidget(self._etykieta)
        uklad.addLayout(pasek)

        self._zaslona = powloka.NakladkaZajetosci(self)
        self._tabela.selectionModel().selectionChanged.connect(self._selekcja_zmieniona)
        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        for id_polecenia in (
            _POL_KARTOTEKA_LISTA,
            _POL_KARTOTEKA_DODAJ,
            _POL_KARTOTEKA_CENA,
            _POL_KARTOTEKA_STAN,
        ):
            self._watek.router_bledow.zarejestruj(id_polecenia, self._blad)
        # Dialog otwiera się na każde kliknięcie nową instancją z tymi samymi id: bez wyrejestrowania
        # drugie otwarcie rzuciłoby ValueError w RouterBledow.zarejestruj.
        self.finished.connect(self._wyrejestruj_bledy)
        self._selekcja_zmieniona()
        self.odswiez()

    def _wyrejestruj_bledy(self) -> None:
        router = self._watek.router_bledow
        for id_polecenia in (
            _POL_KARTOTEKA_LISTA,
            _POL_KARTOTEKA_DODAJ,
            _POL_KARTOTEKA_CENA,
            _POL_KARTOTEKA_STAN,
        ):
            router.wyrejestruj(id_polecenia)

    def odswiez(self) -> None:
        self._kontekst.wyslij(self._watek, _POL_KARTOTEKA_LISTA, polecenia.lista_pozycji_kartoteki)

    def _pokaz(self, pozycje) -> None:
        self._pozycje = tuple(pozycje)
        self._tabela.setRowCount(len(self._pozycje))
        for wiersz, pozycja in enumerate(self._pozycje):
            wartosci = (
                str(pozycja.id),
                pozycja.nazwa,
                pozycja.jm,
                formatuj_kwote(pozycja.cena_netto),
                pozycja.stawka_vat,
                "nie" if not pozycja.zalacznik_15 else ("tak" if pozycja.towar_zal15 is None else f"tak, {pozycja.towar_zal15}"),
                "aktywna" if pozycja.aktywna else "wycofana",
            )
            for kolumna, tekst in enumerate(wartosci):
                self._tabela.setItem(wiersz, kolumna, QTableWidgetItem(tekst))
        if self._pozycje:
            self._etykieta.setText(f"Pozycji w kartotece: {len(self._pozycje)}.")
        else:
            self._etykieta.setText("Kartoteka jest pusta. Dodaj pozycję przyciskiem na dole okna.")
        self._selekcja_zmieniona()

    def _zaznaczona_pozycja(self):
        indeksy = self._tabela.selectionModel().selectedRows()
        if not indeksy:
            return None
        wiersz = indeksy[0].row()
        return self._pozycje[wiersz] if wiersz < len(self._pozycje) else None

    def _selekcja_zmieniona(self) -> None:
        pozycja = self._zaznaczona_pozycja()
        zaznaczona = pozycja is not None and not self._zajety
        self._przycisk_cena.setEnabled(zaznaczona)
        self._przycisk_stan.setEnabled(zaznaczona)
        wycofana = pozycja is not None and not pozycja.aktywna
        self._przycisk_stan.setText("Przywróć do użycia" if wycofana else "Wycofaj z użycia")

    def _ustaw_zajety(self, zajety: bool) -> None:
        self._zajety = zajety
        self._przycisk_dodaj.setEnabled(not zajety)
        self._przycisk_odswiez.setEnabled(not zajety)
        self._selekcja_zmieniona()
        if zajety:
            self._zaslona.pokaz("Zapisywanie…")
        else:
            self._zaslona.ukryj()

    def _wyslij(
        self, id_polecenia: str, polecenie: Callable[..., Any], *args: Any, opis: str, **wartosci: Any
    ) -> None:
        self._ustaw_zajety(True)
        self._kontekst.wyslij(self._watek, id_polecenia, polecenie, *args, opis=opis, **wartosci)

    def _dodaj(self) -> None:
        dialog = FormularzZapisu("Dodaj pozycję kartoteki", _POLA_POZYCJI_KARTOTEKI, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        wartosci = dialog.wartosci()
        self._wyslij(
            _POL_KARTOTEKA_DODAJ,
            polecenia.dodaj_pozycje_kartoteki,
            opis=f"Dodanie pozycji kartoteki: {wartosci['nazwa']}.",
            nazwa=wartosci["nazwa"],
            jm=wartosci["jm"],
            cena_netto=wartosci["cena_netto"],
            stawka_vat=wartosci["stawka_vat"],
            zalacznik_15=wartosci["zalacznik_15"] == "tak",
            towar_zal15=wartosci["towar_zal15"] or None,
        )

    def _zmien_cene(self) -> None:
        pozycja = self._zaznaczona_pozycja()
        if pozycja is None:
            return
        dialog = FormularzZapisu(f"Zmień cenę pozycji nr {pozycja.id}", _POLA_CENY_POZYCJI, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._wyslij(
            _POL_KARTOTEKA_CENA,
            polecenia.ustaw_cene_pozycji_kartoteki,
            pozycja.id,
            dialog.wartosci()["cena_netto"],
            opis=f"Zmiana ceny pozycji kartoteki nr {pozycja.id}.",
        )

    def _zmien_stan(self) -> None:
        pozycja = self._zaznaczona_pozycja()
        if pozycja is None:
            return
        self._wyslij(
            _POL_KARTOTEKA_STAN,
            polecenia.zmien_stan_pozycji_kartoteki,
            pozycja.id,
            aktywna=not pozycja.aktywna,
            opis=f"Zmiana stanu pozycji kartoteki nr {pozycja.id}.",
        )

    def _wynik_gotowy(self, id_polecenia: object, wynik: Any) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_KARTOTEKA_LISTA:
            self._pokaz(wynik)
            return
        self._ustaw_zajety(False)
        if id_polecenia == _POL_KARTOTEKA_DODAJ:
            QMessageBox.information(self, "Kartoteka pozycji", f"Pozycja nr {wynik} dodana do kartoteki.")
        elif id_polecenia == _POL_KARTOTEKA_CENA:
            QMessageBox.information(
                self,
                "Kartoteka pozycji",
                f"Cena pozycji nr {wynik.id} ustawiona na {formatuj_kwote(wynik.cena_netto)} zł netto.",
            )
        elif id_polecenia == _POL_KARTOTEKA_STAN:
            stan = "aktywna" if wynik.aktywna else "wycofana z użycia"
            QMessageBox.information(self, "Kartoteka pozycji", f"Pozycja nr {wynik.id} jest {stan}.")
        self.odswiez()

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._ustaw_zajety(False)
        pokaz_blad_domenowy(self, wyjatek)


class SzablonyCykliczneDialog(QDialog):
    """Szablony faktur powtarzanych co stały rytm miesięczny. Zatrzymanie zostawia zapis szablonu,
    nowe plany z niego przestają powstawać. Plany przygotowuje „Plany do zatwierdzenia”; nic nie
    idzie do KSeF bez osobnego wystawienia."""

    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._watek = watek
        self._kontekst = PowlokaEkranu(self, watek, cfg.firma_nip)
        self._szablony: tuple[Any, ...] = ()
        self._zajety = False

        self.setWindowTitle("Szablony faktur cyklicznych")
        self.resize(980, 460)

        self._tabela = QTableWidget(0, len(_NAGLOWKI_SZABLONOW))
        self._tabela.setHorizontalHeaderLabels(_NAGLOWKI_SZABLONOW)
        powloka.zastosuj_wyglad_tabeli(self._tabela)
        self._przycisk_dodaj = QPushButton("Dodaj szablon…")
        self._przycisk_dodaj.clicked.connect(self._dodaj)
        self._przycisk_zatrzymaj = QPushButton("Zatrzymaj")
        self._przycisk_zatrzymaj.clicked.connect(self._zatrzymaj)
        self._przycisk_wznow = QPushButton("Wznów")
        self._przycisk_wznow.clicked.connect(self._wznow)
        self._przycisk_znaczniki = QPushButton("Znaczniki JST i GV…")
        self._przycisk_znaczniki.clicked.connect(self._znaczniki)
        self._przycisk_odswiez = QPushButton("Odśwież")
        self._przycisk_odswiez.clicked.connect(self.odswiez)
        przycisk_zamknij = QPushButton("Zamknij")
        przycisk_zamknij.clicked.connect(self.reject)
        self._etykieta = QLabel()
        self._etykieta.setWordWrap(True)

        pasek = QHBoxLayout()
        for przycisk in (
            self._przycisk_dodaj,
            self._przycisk_zatrzymaj,
            self._przycisk_wznow,
            self._przycisk_znaczniki,
        ):
            pasek.addWidget(przycisk)
        pasek.addStretch()
        for przycisk in (self._przycisk_odswiez, przycisk_zamknij):
            pasek.addWidget(przycisk)

        uklad = QVBoxLayout(self)
        uklad.addWidget(self._tabela)
        uklad.addWidget(self._etykieta)
        uklad.addLayout(pasek)

        self._zaslona = powloka.NakladkaZajetosci(self)
        self._tabela.selectionModel().selectionChanged.connect(self._selekcja_zmieniona)
        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        for id_polecenia in _POLECENIA_SZABLONOW:
            self._watek.router_bledow.zarejestruj(id_polecenia, self._blad)
        # Dialog otwiera się na każde kliknięcie nową instancją z tymi samymi id: bez wyrejestrowania
        # drugie otwarcie rzuciłoby ValueError w RouterBledow.zarejestruj.
        self.finished.connect(self._wyrejestruj_bledy)
        self._selekcja_zmieniona()
        self.odswiez()

    def _wyrejestruj_bledy(self) -> None:
        router = self._watek.router_bledow
        for id_polecenia in _POLECENIA_SZABLONOW:
            router.wyrejestruj(id_polecenia)

    def odswiez(self) -> None:
        self._kontekst.wyslij(self._watek, _POL_SZABLONY_LISTA, polecenia.lista_szablonow_cyklicznych)

    def _pokaz(self, szablony) -> None:
        self._szablony = tuple(szablony)
        self._tabela.setRowCount(len(self._szablony))
        for wiersz, szablon in enumerate(self._szablony):
            wartosci = (
                str(szablon.id),
                szablon.nazwa,
                szablon.nabywca_nazwa,
                szablon.nabywca_nip,
                str(szablon.co_ile_miesiecy),
                str(szablon.dzien_wystawienia),
                szablon.od.isoformat(),
                "aktywny" if szablon.aktywny else "zatrzymany",
                f"JST {polecenia.opis_odpowiedzi(szablon.jst, szablon.jst_nip, szablon.jst_nazwa)}; "
                f"GV {polecenia.opis_odpowiedzi(szablon.gv, szablon.gv_nip, szablon.gv_nazwa)}",
            )
            for kolumna, tekst in enumerate(wartosci):
                self._tabela.setItem(wiersz, kolumna, QTableWidgetItem(tekst))
        if self._szablony:
            self._etykieta.setText(f"Szablonów: {len(self._szablony)}.")
        else:
            self._etykieta.setText("Brak szablonów faktur cyklicznych. Dodaj szablon przyciskiem na dole okna.")
        self._selekcja_zmieniona()

    def _zaznaczony_szablon(self):
        indeksy = self._tabela.selectionModel().selectedRows()
        if not indeksy:
            return None
        wiersz = indeksy[0].row()
        return self._szablony[wiersz] if wiersz < len(self._szablony) else None

    def _selekcja_zmieniona(self) -> None:
        szablon = self._zaznaczony_szablon()
        wolny = not self._zajety
        self._przycisk_zatrzymaj.setEnabled(wolny and szablon is not None and szablon.aktywny)
        self._przycisk_wznow.setEnabled(wolny and szablon is not None and not szablon.aktywny)
        self._przycisk_znaczniki.setEnabled(wolny and szablon is not None)

    def _ustaw_zajety(self, zajety: bool) -> None:
        self._zajety = zajety
        self._przycisk_dodaj.setEnabled(not zajety)
        self._przycisk_odswiez.setEnabled(not zajety)
        self._selekcja_zmieniona()
        if zajety:
            self._zaslona.pokaz("Zapisywanie…")
        else:
            self._zaslona.ukryj()

    def _wyslij(
        self, id_polecenia: str, polecenie: Callable[..., Any], *args: Any, opis: str, **wartosci: Any
    ) -> None:
        self._ustaw_zajety(True)
        self._kontekst.wyslij(self._watek, id_polecenia, polecenie, *args, opis=opis, **wartosci)

    def _dodaj(self) -> None:
        dialog = FormularzZapisu("Dodaj szablon faktury cyklicznej", _POLA_SZABLONU_CYKLICZNEGO, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        w = dialog.wartosci()
        try:
            termin = (
                _liczba_calkowita(w["termin_platnosci_dni"], "Termin płatności (dni)")
                if w["termin_platnosci_dni"]
                else None
            )
            co_ile = _liczba_calkowita(w["co_ile_miesiecy"], "Co ile miesięcy")
            dzien = _liczba_calkowita(w["dzien_wystawienia"], "Dzień wystawienia")
            od = _data_rrrr_mm_dd(w["od"], "Pierwszy termin")
        except ValueError as e:
            QMessageBox.warning(self, "Nieprawidłowa wartość", str(e))
            return
        pozycja = {
            "nazwa": w["pozycja_nazwa"],
            "ilosc": w["pozycja_ilosc"],
            "jm": w["pozycja_jm"],
            "cena_netto": w["pozycja_cena_netto"],
            "stawka_vat": w["pozycja_stawka_vat"],
            "zalacznik_15": w["pozycja_zalacznik_15"] == "tak",
            "towar_zal15": w["pozycja_towar_zal15"] or None,
        }
        self._wyslij(
            _POL_SZABLONY_DODAJ,
            polecenia.dodaj_szablon_cykliczny,
            opis=f"Dodanie szablonu cyklicznego: {w['nazwa']}.",
            nazwa=w["nazwa"],
            nabywca_nip=w["nabywca_nip"],
            nabywca_nazwa=w["nabywca_nazwa"],
            nabywca_adres_l1=w["nabywca_adres_l1"],
            nabywca_adres_l2=w["nabywca_adres_l2"],
            tryb_vat=w["tryb_vat"],
            miejsce_wystawienia=w["miejsce_wystawienia"],
            sprzedawca_adres_l1=w["sprzedawca_adres_l1"],
            sprzedawca_adres_l2=w["sprzedawca_adres_l2"],
            termin_platnosci_dni=termin,
            pozycje=[pozycja],
            co_ile_miesiecy=co_ile,
            dzien_wystawienia=dzien,
            od=od,
            gtu=w["gtu"],
            tp=w["tp"] == "tak",
            usluga_budowlana=w["usluga_budowlana"] == "tak",
            usluga_art19a_5pkt4=w["usluga_art19a_5pkt4"] == "tak",
            usluga_art19a_ust3_4=w["usluga_art19a_ust3_4"] == "tak",
            usluga_okresowa=w["usluga_okresowa"] == "tak",
            okres_regula=w["okres_regula"].strip().replace("-", "_") or None,
            jst=w["jst"],
            jst_nip=w["jst_nip"],
            jst_nazwa=w["jst_nazwa"],
            gv=w["gv"],
            gv_nip=w["gv_nip"],
            gv_nazwa=w["gv_nazwa"],
        )

    def _znaczniki(self) -> None:
        szablon = self._zaznaczony_szablon()
        if szablon is None:
            return
        dialog = FormularzZapisu(
            f"Znaczniki JST i GV szablonu nr {szablon.id}", _POLA_ZNACZNIKOW_PODMIOTU, self
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        w = dialog.wartosci()
        self._wyslij(
            _POL_SZABLONY_ZNACZNIKI,
            polecenia.ustaw_znaczniki_szablonu_cyklicznego,
            szablon.id,
            opis=f"Odpowiedzi JST i GV szablonu cyklicznego nr {szablon.id}.",
            jst=w["jst"],
            jst_nip=w["jst_nip"],
            jst_nazwa=w["jst_nazwa"],
            gv=w["gv"],
            gv_nip=w["gv_nip"],
            gv_nazwa=w["gv_nazwa"],
        )

    def _zatrzymaj(self) -> None:
        szablon = self._zaznaczony_szablon()
        if szablon is None:
            return
        self._wyslij(
            _POL_SZABLONY_ZATRZYMAJ,
            polecenia.zatrzymaj_szablon_cykliczny,
            szablon.id,
            opis=f"Zatrzymanie szablonu cyklicznego nr {szablon.id}.",
        )

    def _wznow(self) -> None:
        szablon = self._zaznaczony_szablon()
        if szablon is None:
            return
        self._wyslij(
            _POL_SZABLONY_WZNOW,
            polecenia.wznow_szablon_cykliczny,
            szablon.id,
            opis=f"Wznowienie szablonu cyklicznego nr {szablon.id}.",
        )

    def _wynik_gotowy(self, id_polecenia: object, wynik: Any) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_SZABLONY_LISTA:
            self._pokaz(wynik)
            return
        self._ustaw_zajety(False)
        if id_polecenia == _POL_SZABLONY_DODAJ:
            QMessageBox.information(self, "Szablon cykliczny", f"Zapisano szablon cykliczny nr {wynik}.")
        elif id_polecenia == _POL_SZABLONY_ZATRZYMAJ:
            QMessageBox.information(
                self,
                "Szablon cykliczny",
                f"Szablon nr {wynik.id} ({wynik.nazwa}) zatrzymany. Nowe plany z niego nie powstaną.",
            )
        elif id_polecenia == _POL_SZABLONY_WZNOW:
            QMessageBox.information(
                self, "Szablon cykliczny", f"Szablon nr {wynik.id} ({wynik.nazwa}) wznowiony."
            )
        elif id_polecenia == _POL_SZABLONY_ZNACZNIKI:
            QMessageBox.information(self, "Szablon cykliczny", polecenia.opis_zapisu_znacznikow(wynik))
        self.odswiez()

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._ustaw_zajety(False)
        pokaz_blad_domenowy(self, wyjatek)
