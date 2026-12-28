"""Ekran „Kartoteki > Postępowania podatkowe".

Kontrole i postępowania podatkowe (art. 81b Ordynacji) dotyczą każdej formy: osoby fizycznej, spółki cywilnej
i spółki z o.o. Dlatego są na osobnym ekranie dostępnym dla obu torów, a nie na ekranie profili podatkowych,
który jest tylko dla JDG. Program nie zna kontroli urzędu, więc wpis zakłada człowiek. Walidację robi
`uslugi.postepowania`, a okno i strona wołają te same funkcje co CLI (`podatki postepowanie`).
"""

from __future__ import annotations

from datetime import date

from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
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

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.powloka import Karta, NakladkaZajetosci, naglowek_ekranu, zastosuj_wyglad_tabeli
from eliczydlo.gui.uklady import RzadZawijany
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.podatki import rejestr_regul

_POL_LISTA = "postepowania_podatkowe_lista"
_POL_DODAJ = "postepowania_podatkowe_dodaj"
_POL_ZAKONCZ = "postepowania_podatkowe_zakoncz"
_POL_DORECZENIE = "postepowania_podatkowe_doreczenie"
_POL_ANULUJ_ZAKONCZENIE = "postepowania_podatkowe_anuluj_zakonczenie"
_RODZAJE_POSTEPOWAN = (
    ("kontrola", "Kontrola podatkowa"),
    ("postepowanie", "Postępowanie podatkowe"),
    ("postepowanie_119g", "Postępowanie z art. 119g (unikanie opodatkowania)"),
)
_KOLUMNY_POSTEPOWAN = ("Nr", "Rodzaj", "Podatek", "Organ", "Okresy", "Wszczęcie", "Zakończenie", "Decyzja")


class _PostepowanieDialog(QDialog):
    """Wpis kontroli albo postępowania podatkowego (art. 81b Ordynacji). Program nie zna kontroli
    urzędu, więc dane wpisuje człowiek; walidację robi `uslugi.postepowania`."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Kontrola albo postępowanie podatkowe")
        self._rodzaj = QComboBox()
        for kod, opis in _RODZAJE_POSTEPOWAN:
            self._rodzaj.addItem(opis, kod)
        self._rodzaj.setPlaceholderText("wybierz")
        self._rodzaj.setCurrentIndex(-1)
        self._organ = QLineEdit()
        self._organ.setPlaceholderText("np. nazwa urzędu skarbowego")
        self._podatek = QComboBox()
        for podatek in ("VAT", "PIT", "CIT"):
            self._podatek.addItem(podatek, podatek)
        self._podatek.setPlaceholderText("wybierz")
        self._podatek.setCurrentIndex(-1)
        self._okres_od = QLineEdit()
        self._okres_od.setPlaceholderText("RRRR-MM")
        self._okres_do = QLineEdit()
        self._okres_do.setPlaceholderText("RRRR-MM")
        self._data_wszczecia = QLineEdit()
        self._data_wszczecia.setPlaceholderText("RRRR-MM-DD")
        formularz = QFormLayout()
        formularz.addRow("Rodzaj", self._rodzaj)
        formularz.addRow("Organ", self._organ)
        formularz.addRow("Podatek", self._podatek)
        formularz.addRow("Okres od", self._okres_od)
        formularz.addRow("Okres do", self._okres_do)
        formularz.addRow("Data wszczęcia", self._data_wszczecia)
        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)
        self._przycisk_ok = przyciski.button(QDialogButtonBox.StandardButton.Ok)
        self._rodzaj.currentIndexChanged.connect(self._odswiez_ok)
        self._podatek.currentIndexChanged.connect(self._odswiez_ok)
        self._odswiez_ok()
        uklad = QVBoxLayout(self)
        uklad.addLayout(formularz)
        uklad.addWidget(przyciski)

    def _odswiez_ok(self, *_: object) -> None:
        # Wpis bez rodzaju albo bez podatku nie wychodzi z dialogu, więc zapis nie dostaje pustego wyboru.
        self._przycisk_ok.setEnabled(self._rodzaj.currentIndex() >= 0 and self._podatek.currentIndex() >= 0)

    def wartosci(self) -> dict[str, str]:
        return {
            "rodzaj": self._rodzaj.currentData(),
            "organ": self._organ.text(),
            "podatek": self._podatek.currentData(),
            "okres_od": self._okres_od.text().strip(),
            "okres_do": self._okres_do.text().strip(),
            "data_wszczecia": self._data_wszczecia.text().strip(),
        }


class EkranPostepowanPodatkowych(QWidget):
    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._kontekst = PowlokaEkranu(self, watek, cfg.firma_nip, self._podmiot_zmieniony)
        self._postepowania: tuple = ()

        self._naglowek = naglowek_ekranu("Kartoteki — Postępowania podatkowe")

        # zasłona zajętości, wzorzec `profile_podatkowe.py` i `bank.py::NakladkaZajetosci`
        self._zaslona = NakladkaZajetosci(self)

        self._tabela_postepowan = QTableWidget(0, len(_KOLUMNY_POSTEPOWAN))
        self._tabela_postepowan.setHorizontalHeaderLabels(_KOLUMNY_POSTEPOWAN)
        zastosuj_wyglad_tabeli(self._tabela_postepowan)
        self._tabela_postepowan.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._tabela_postepowan.selectionModel().selectionChanged.connect(self._postepowanie_zaznaczone)
        self._postepowania_puste = QLabel("Brak wpisanych kontroli i postępowań.")
        self._postepowania_puste.setWordWrap(True)
        self._tabela_postepowan.setVisible(False)
        self._postepowania_puste.setVisible(False)
        self._przycisk_postepowanie = QPushButton("Dodaj kontrolę albo postępowanie…")
        self._przycisk_postepowanie.clicked.connect(self._dodaj_postepowanie)
        self._przycisk_zakoncz_postepowanie = QPushButton("Zakończ zaznaczony wpis…")
        self._przycisk_zakoncz_postepowanie.setEnabled(False)
        self._przycisk_zakoncz_postepowanie.clicked.connect(self._zakoncz_postepowanie)
        self._przycisk_doreczenie_postepowania = QPushButton("Wpisz doręczenie zawiadomienia…")
        self._przycisk_doreczenie_postepowania.setEnabled(False)
        self._przycisk_doreczenie_postepowania.clicked.connect(self._doreczenie_postepowania)
        self._przycisk_anuluj_zakonczenie = QPushButton("Anuluj zakończenie…")
        self._przycisk_anuluj_zakonczenie.setEnabled(False)
        self._przycisk_anuluj_zakonczenie.clicked.connect(self._anuluj_zakonczenie)
        pojemnik_paska = QWidget()
        # Cztery przyciski razem są szersze niż 928 px, więc rząd zawija się zamiast rozpychać okno.
        pasek = RzadZawijany(pojemnik_paska)
        pasek.addWidget(self._przycisk_postepowanie)
        pasek.addWidget(self._przycisk_zakoncz_postepowanie)
        pasek.addWidget(self._przycisk_doreczenie_postepowania)
        pasek.addWidget(self._przycisk_anuluj_zakonczenie)
        karta = Karta("Kontrole i postępowania podatkowe")
        karta.dodaj(self._tabela_postepowan)
        karta.dodaj(self._postepowania_puste)
        karta.dodaj(pojemnik_paska)

        uklad = QVBoxLayout(self)
        uklad.addWidget(self._naglowek)
        uklad.addWidget(karta)
        uklad.addStretch()

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        for id_polecenia in (_POL_LISTA, _POL_DODAJ, _POL_ZAKONCZ, _POL_DORECZENIE, _POL_ANULUJ_ZAKONCZENIE):
            router.zarejestruj(id_polecenia, self._blad)

        # Dopiero TERAZ, po podłączeniu `connect` i rejestracji routera (kolejność jak w `profile_podatkowe.py`).
        self._pokaz()

    # --- pobieranie danych ---

    def odswiez(self) -> None:
        """Ponowne czytanie listy, gdy zmienił się podmiot, rok albo zapis w innym ekranie."""
        self._pokaz()

    def _pokaz(self) -> None:
        self._ustaw_zajety(True)
        self._kontekst.wyslij(self._watek, _POL_LISTA, polecenia.lista_postepowan_podatkowych)

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        # Zlecenie w locie z opuszczonego podmiotu nie wraca na ten ekran (`przyjmij` je odrzuca), więc zasłona
        # musi zejść tutaj, a tabela pokazuje się pusta, bez twierdzenia o wpisach nowego podmiotu.
        self._zaslona.ukryj()
        self._postepowania = ()
        self._tabela_postepowan.setRowCount(0)
        self._tabela_postepowan.setVisible(False)
        self._postepowania_puste.setVisible(False)
        self._ustaw_stan_przyciskow()

    # --- routing wyników ---

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_LISTA:
            self._ustaw_zajety(False)
            self._pokaz_postepowania(wynik)  # type: ignore[arg-type]
        elif id_polecenia in (_POL_DODAJ, _POL_ZAKONCZ, _POL_DORECZENIE, _POL_ANULUJ_ZAKONCZENIE):
            self._pokaz()

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._ustaw_zajety(False)
        pokaz_blad_domenowy(self, wyjatek)

    # --- selekcja i stan przycisków ---

    def _zaznaczone_postepowanie(self):
        indeksy = self._tabela_postepowan.selectionModel().selectedRows()
        if not indeksy:
            return None
        wiersz = indeksy[0].row()
        return self._postepowania[wiersz] if wiersz < len(self._postepowania) else None

    def _doreczenie_mozliwe(self) -> bool:
        wpis = self._zaznaczone_postepowanie()
        return wpis is not None and wpis.rodzaj == "postepowanie_119g" and wpis.data_doreczenia is None

    def _zakonczenie_do_anulowania(self) -> bool:
        wpis = self._zaznaczone_postepowanie()
        return wpis is not None and wpis.data_zakonczenia is not None

    def _postepowanie_zaznaczone(self, *_: object) -> None:
        self._przycisk_zakoncz_postepowanie.setEnabled(self._zaznaczone_postepowanie() is not None)
        self._przycisk_doreczenie_postepowania.setEnabled(self._doreczenie_mozliwe())
        self._przycisk_anuluj_zakonczenie.setEnabled(self._zakonczenie_do_anulowania())

    def _ustaw_stan_przyciskow(self, zajety: bool = False) -> None:
        self._przycisk_postepowanie.setEnabled(not zajety)
        self._przycisk_zakoncz_postepowanie.setEnabled(not zajety and self._zaznaczone_postepowanie() is not None)
        self._przycisk_doreczenie_postepowania.setEnabled(not zajety and self._doreczenie_mozliwe())
        self._przycisk_anuluj_zakonczenie.setEnabled(not zajety and self._zakonczenie_do_anulowania())

    def _ustaw_zajety(self, zajety: bool) -> None:
        self._ustaw_stan_przyciskow(zajety)
        if zajety:
            self._zaslona.pokaz("Wczytywanie danych…")
        else:
            self._zaslona.ukryj()

    def _pokaz_postepowania(self, wpisy: tuple) -> None:
        self._postepowania = wpisy
        self._tabela_postepowan.setRowCount(len(wpisy))
        for wiersz, w in enumerate(wpisy):
            wartosci = (
                str(w.id),
                dict(_RODZAJE_POSTEPOWAN)[w.rodzaj],
                w.podatek,
                w.organ,
                f"{w.okres_od} do {w.okres_do}",
                w.data_wszczecia.isoformat(),
                w.data_zakonczenia.isoformat() if w.data_zakonczenia else "trwa",
                "tak" if w.decyzja else "nie",
            )
            for kolumna, tekst in enumerate(wartosci):
                self._tabela_postepowan.setItem(wiersz, kolumna, QTableWidgetItem(tekst))
        self._postepowania_puste.setVisible(not wpisy)
        self._tabela_postepowan.setVisible(bool(wpisy))
        self._postepowanie_zaznaczone()

    # --- akcje ---

    def _dodaj_postepowanie(self) -> None:
        dialog = _PostepowanieDialog(parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        wpis = dialog.wartosci()
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_DODAJ,
            polecenia.zapisz_postepowanie_podatkowe,
            opis=f"Wpis kontroli albo postępowania ({wpis['podatek']}, od {wpis['data_wszczecia']}).",
            rodzaj=wpis["rodzaj"],
            organ=wpis["organ"],
            podatek=wpis["podatek"],
            okres_od=wpis["okres_od"],
            okres_do=wpis["okres_do"],
            data_wszczecia=wpis["data_wszczecia"],
        )

    def _zakoncz_postepowanie(self) -> None:
        wpis = self._zaznaczone_postepowanie()
        if wpis is None or wpis.data_zakonczenia is not None:
            return
        data, ok = QInputDialog.getText(
            self,
            "Zakończenie kontroli albo postępowania",
            "Data zakończenia, RRRR-MM-DD",
        )
        if not ok or not data.strip():
            return
        pytanie = QMessageBox(self)
        pytanie.setWindowTitle("Zakończenie kontroli albo postępowania")
        pytanie.setText(
            f"Wpis nr {wpis.id} ({wpis.organ}). Czy postępowanie zakończyła decyzja określająca "
            "zobowiązanie? Tak: prawo do korekty nie wraca w tym zakresie (art. 81b § 1 pkt 2 lit. b "
            "Ordynacji). Nie: prawo do korekty wraca. Dla kontroli wybierz Nie."
        )
        przycisk_tak = pytanie.addButton("Tak", QMessageBox.ButtonRole.YesRole)
        przycisk_nie = pytanie.addButton("Nie", QMessageBox.ButtonRole.NoRole)
        pytanie.addButton("Anuluj", QMessageBox.ButtonRole.RejectRole)
        pytanie.exec()
        if pytanie.clickedButton() is przycisk_tak:
            decyzja = True
        elif pytanie.clickedButton() is przycisk_nie:
            decyzja = False
        else:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAKONCZ,
            polecenia.zakoncz_postepowanie_podatkowe,
            opis=f"Zakończenie wpisu nr {wpis.id} z dnia {data.strip()}.",
            wpis_id=wpis.id,
            data_zakonczenia=data.strip(),
            decyzja=decyzja,
        )

    def _anuluj_zakonczenie(self) -> None:
        wpis = self._zaznaczone_postepowanie()
        if wpis is None or wpis.data_zakonczenia is None:
            return
        powod, ok = QInputDialog.getText(
            self,
            "Anulowanie zakończenia",
            f"Dlaczego zakończenie wpisu nr {wpis.id} było błędne? Powód zapisze się w dzienniku.",
        )
        if not ok or not powod.strip():
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ANULUJ_ZAKONCZENIE,
            polecenia.anuluj_zakonczenie_postepowania,
            opis=f"Anulowanie zakończenia wpisu nr {wpis.id}.",
            wpis_id=wpis.id,
            powod=powod.strip(),
        )

    def _doreczenie_postepowania(self) -> None:
        wpis = self._zaznaczone_postepowanie()
        if wpis is None or not self._doreczenie_mozliwe():
            return
        dni = rejestr_regul.liczba_tekst(rejestr_regul.KOREKTA_119G_TERMIN_DNI, date.today())
        data, ok = QInputDialog.getText(
            self,
            "Doręczenie zawiadomienia z art. 200 § 3",
            f"Data doręczenia zawiadomienia, RRRR-MM-DD. Od następnego dnia liczy się {dni} dni na korektę "
            "(art. 81b § 1a Ordynacji).",
        )
        if not ok or not data.strip():
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_DORECZENIE,
            polecenia.zapisz_doreczenie_postepowania,
            opis=f"Doręczenie zawiadomienia dla wpisu nr {wpis.id} z dnia {data.strip()}.",
            wpis_id=wpis.id,
            data_doreczenia=data.strip(),
        )
