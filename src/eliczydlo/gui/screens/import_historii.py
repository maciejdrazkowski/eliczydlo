"""Ekran „Import historii" (Kartoteki): faktury z plików XML FA(3) innego
programu, do rejestru `faktura_import`.

Rytm ekranu = rytm usługi: najpierw PODGLĄD partii (czytanie plików i bazy,
nic nie zapisuje), potem jawne ZATWIERDZENIE wybranej partii (wstawienie do
rejestru z wpisem w dzienniku zdarzeń). Okno, w przeciwieństwie do strony,
trzyma bajty wybranych plików w pamięci, więc zatwierdzenie używa DOKŁADNIE
tych samych plików, których dotyczył podgląd — użytkownik niczego nie wskazuje
drugi raz, a część zatwierdzająca i tak ponawia wszystkie sprawdzenia
(`uslugi.import_historii.zatwierdz_faktury_fa3`). Import nigdy nie wysyła
niczego do KSeF.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia, styl
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.powloka import (
    NakladkaZajetosci,
    naglowek_ekranu,
    zastosuj_wyglad_tabeli,
)
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi.import_historii import PodgladImportu, WynikZatwierdzenia

_POL_PODGLAD = "import_historii_podglad"
_POL_ZATWIERDZ = "import_historii_zatwierdz"
_POL_LISTA = "import_historii_lista"

_NAGLOWKI_PODGLADU = (
    "Plik",
    "Stan",
    "Numer",
    "Wystawiono",
    "Nabywca",
    "Netto",
    "VAT",
    "Brutto",
    "Szczegół",
)
_NAGLOWKI_REJESTRU = (
    "Numer",
    "Rok",
    "Wystawiono",
    "Nabywca",
    "Netto",
    "VAT",
    "Brutto",
    "Waluta",
)

_PODPISEK = (
    "Podgląd czyta pliki i rejestr, niczego nie zapisuje. Duplikat (ten sam plik "
    "już w rejestrze) zostaje przy zatwierdzeniu pominięty; ten sam numer, nabywca "
    "i data z inną treścią oraz plik nieczytelny odmawiają całego zatwierdzenia. "
    "Import nie wysyła niczego do KSeF."
)


def _tabela(naglowki: tuple[str, ...]) -> QTableWidget:
    tabela = QTableWidget(0, len(naglowki))
    tabela.setHorizontalHeaderLabels(naglowki)
    tabela.verticalHeader().setVisible(False)
    tabela.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    tabela.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
    # `zastosuj_wyglad_tabeli` ustawia tryb WSZYSTKICH sekcji, więc idzie PRZED trybem kolumn.
    zastosuj_wyglad_tabeli(tabela)
    # Bez kolumny rozciągania: każda kolumna ma szerokość swojej treści, a nadmiar przewija się w bok.
    # Rozciągnięta kolumna zwijałaby się do zera w wąskim panelu, jak w Historii.
    tabela.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    return tabela


def _wypelnij(tabela: QTableWidget, wiersze: list[tuple[str, ...]]) -> None:
    tabela.setRowCount(len(wiersze))
    for numer, wiersz in enumerate(wiersze):
        for kolumna, wartosc in enumerate(wiersz):
            tabela.setItem(numer, kolumna, QTableWidgetItem(wartosc))


class EkranImportHistorii(QWidget):
    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._kontekst = PowlokaEkranu(self, watek, cfg.firma_nip, self._podmiot_zmieniony)
        #: Partia z podglądu: pary (nazwa pliku, bajty). Zatwierdzenie używa
        #: jej WYŁĄCZNIE po udanym podglądzie tej samej listy.
        self._partia: list[tuple[str, bytes]] = []

        self._naglowek = naglowek_ekranu("Import historii")
        self._podpis = QLabel(_PODPISEK)
        self._podpis.setWordWrap(True)
        self._podpis.setProperty("rola", "podpis")

        self._przycisk_wybierz = QPushButton("Wybierz pliki FA(3) i pokaż podgląd…")
        self._przycisk_wybierz.clicked.connect(self._wybierz_pliki)
        self._przycisk_zatwierdz = QPushButton("Zatwierdź tę partię")
        self._przycisk_zatwierdz.setEnabled(False)
        self._przycisk_zatwierdz.clicked.connect(self._zatwierdz)
        self._przycisk_odswiez = QPushButton("Odśwież rejestr")
        self._przycisk_odswiez.clicked.connect(self._odswiez)

        pasek = QHBoxLayout()
        pasek.addWidget(self._przycisk_wybierz)
        pasek.addWidget(self._przycisk_zatwierdz)
        pasek.addStretch(1)
        pasek.addWidget(self._przycisk_odswiez)

        self._etykieta_podglad = QLabel("Podglądu nie ma — wybierz pliki.")
        self._etykieta_podglad.setWordWrap(True)
        self._tabela_podglad = _tabela(_NAGLOWKI_PODGLADU)
        self._etykieta_rejestr = QLabel("Rejestr: —")
        self._tabela_rejestr = _tabela(_NAGLOWKI_REJESTRU)

        self._tresc = QWidget()
        uklad_tresci = QVBoxLayout(self._tresc)
        uklad_tresci.setContentsMargins(0, 0, 0, 0)
        uklad_tresci.setSpacing(styl.ODSTEP_L)
        uklad_tresci.addWidget(self._etykieta_podglad)
        uklad_tresci.addWidget(self._tabela_podglad)
        uklad_tresci.addWidget(self._etykieta_rejestr)
        uklad_tresci.addWidget(self._tabela_rejestr)

        self._przewijanie = QScrollArea()
        self._przewijanie.setWidget(self._tresc)
        self._przewijanie.setWidgetResizable(True)
        self._przewijanie.setFrameShape(QScrollArea.Shape.NoFrame)

        uklad = QVBoxLayout(self)
        uklad.setContentsMargins(
            styl.ODSTEP_XL, styl.ODSTEP_XL, styl.ODSTEP_XL, styl.ODSTEP_XL
        )
        uklad.setSpacing(styl.ODSTEP_M)
        uklad.addWidget(self._naglowek)
        uklad.addWidget(self._podpis)
        uklad.addLayout(pasek)
        uklad.addWidget(self._przewijanie, 1)

        self._zaslona = NakladkaZajetosci(self)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        self._watek.router_bledow.zarejestruj(_POL_PODGLAD, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_ZATWIERDZ, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_LISTA, self._blad)

    # --- akcje ------------------------------------------------------------

    def _wybierz_pliki(self) -> None:
        sciezki, _ = QFileDialog.getOpenFileNames(
            self, "Pliki XML FA(3) do importu", "", "Faktury FA(3) (*.xml)"
        )
        if not sciezki:
            return
        partia: list[tuple[str, bytes]] = []
        for sciezka in sciezki:
            partia.append((Path(sciezka).name, Path(sciezka).read_bytes()))
        self._podglad_partii(partia)

    def _podglad_partii(self, partia: list[tuple[str, bytes]]) -> None:
        self._przycisk_wybierz.setEnabled(False)
        self._przycisk_zatwierdz.setEnabled(False)
        self._zaslona.pokaz("Czytanie plików…")
        self._partia = partia
        self._kontekst.wyslij(
            self._watek,
            _POL_PODGLAD,
            polecenia.podglad_importu_faktur,
            partia,
            opis=f"podgląd importu historii FA(3): {len(partia)} plików",
        )

    def _zatwierdz(self) -> None:
        if not self._partia:
            QMessageBox.information(
                self, "Nie ma partii", "Najpierw wybierz pliki i pokaż podgląd."
            )
            return
        odpowiedz = QMessageBox.question(
            self,
            "Zatwierdzić import?",
            "Program wstawi faktury z podglądanej partii do rejestru importu "
            "(z wpisem w dzienniku zdarzen) i zachowa kopie plików. Nic nie "
            "idzie do KSeF. Duplikaty zostaną pominięte. Zatwierdzić?",
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._przycisk_zatwierdz.setEnabled(False)
        self._przycisk_wybierz.setEnabled(False)
        self._zaslona.pokaz("Zatwierdzanie importu…")
        self._kontekst.wyslij(
            self._watek,
            _POL_ZATWIERDZ,
            polecenia.zatwierdz_import_faktur,
            self._partia,
            opis=f"zatwierdzenie importu historii FA(3): {len(self._partia)} plików",
        )

    def _odswiez(self) -> None:
        self._przycisk_odswiez.setEnabled(False)
        self._zaslona.pokaz("Wczytywanie rejestru…")
        self._kontekst.wyslij(self._watek, _POL_LISTA, polecenia.pobierz_import_historii, None)

    # --- odpowiedzi -------------------------------------------------------

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._zaslona.ukryj()
        if id_polecenia == _POL_PODGLAD:
            self._przycisk_wybierz.setEnabled(True)
            self._pokaz_podglad(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_ZATWIERDZ:
            self._przycisk_wybierz.setEnabled(True)
            self._pokaz_zatwierdzenie(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_LISTA:
            self._przycisk_odswiez.setEnabled(True)
            self._pokaz_rejestr(wynik)  # type: ignore[arg-type]

    def _pokaz_podglad(self, podglad: PodgladImportu) -> None:
        wiersze: list[tuple[str, ...]] = []
        for w in podglad.wiersze:
            if w.stan == "odmowa":
                wiersze.append((w.nazwa_pliku, "ODMOWA", "", "", "", "", "", "", w.powod or ""))
                continue
            nip = w.nabywca_nip or "(bez NIP)"
            wiersze.append(
                (
                    w.nazwa_pliku,
                    w.stan,
                    w.numer,
                    w.data_wystawienia.isoformat() if w.data_wystawienia else "",
                    f"{w.nabywca_nazwa} ({nip})",
                    str(w.netto),
                    str(w.vat),
                    str(w.brutto),
                    w.powod or f"pozycji: {w.liczba_pozycji}",
                )
            )
        _wypelnij(self._tabela_podglad, wiersze)
        self._etykieta_podglad.setText(
            f"Podgląd partii ({len(self._partia)} plików): {podglad.liczba_nowych} nowych, "
            f"{podglad.liczba_duplikatow} duplikatów, {podglad.liczba_odmow} odmów."
        )
        self._przycisk_zatwierdz.setEnabled(podglad.liczba_odmow == 0)

    def _pokaz_zatwierdzenie(self, wynik: WynikZatwierdzenia) -> None:
        tresc = f"Zaimportowano faktur: {len(wynik.importowane)}."
        if wynik.pominiete_duplikaty:
            tresc += f" Pominięte duplikaty: {', '.join(wynik.pominiete_duplikaty)}."
        QMessageBox.information(self, "Import zatwierdzony", tresc)
        self._partia = []
        self._tabela_podglad.setRowCount(0)
        self._etykieta_podglad.setText("Podglądu nie ma — wybierz pliki.")
        self._przycisk_zatwierdz.setEnabled(False)
        self._odswiez()

    def _pokaz_rejestr(self, wiersze: tuple) -> None:
        _wypelnij(
            self._tabela_rejestr,
            [
                (
                    w.numer,
                    str(w.rok),
                    w.data_wystawienia.isoformat(),
                    f"{w.nabywca_nazwa} ({w.nabywca_nip or '(bez NIP)'})",
                    str(w.netto),
                    str(w.vat),
                    str(w.brutto),
                    w.waluta,
                )
                for w in wiersze
            ],
        )
        self._etykieta_rejestr.setText(f"Rejestr importu: {len(wiersze)} faktur.")

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._zaslona.ukryj()
        self._przycisk_wybierz.setEnabled(True)
        self._przycisk_odswiez.setEnabled(True)
        if id_polecenia == _POL_PODGLAD:
            self._etykieta_podglad.setText("Podgląd nieudany — patrz komunikat.")
        elif id_polecenia == _POL_ZATWIERDZ:
            self._przycisk_zatwierdz.setEnabled(True)
        pokaz_blad_domenowy(self, wyjatek)

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        self._partia = []
        self._tabela_podglad.setRowCount(0)
        self._tabela_rejestr.setRowCount(0)
        self._etykieta_podglad.setText("Podglądu nie ma — wybierz pliki.")
        self._etykieta_rejestr.setText("Rejestr: —")
        self._przycisk_wybierz.setEnabled(True)
        self._przycisk_zatwierdz.setEnabled(False)
        self._przycisk_odswiez.setEnabled(True)
        self._zaslona.ukryj()
