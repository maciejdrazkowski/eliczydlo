"""Ekran „Faktura zaliczkowa i rozliczeniowa” (ZAL i ROZ) dla KPiR i spółki.

Wystawienie idzie przez ten sam adapter co strona i CLI (`klienci.polecenia
.wystaw_zaliczke_z_formularza`), w wątku roboczym. Ekran nie zna kwot (`Decimal`
zakazany w `gui/`): przekazuje napisy formularza, a parsowanie i odmowę robi usługa.
Odmowa dla spółki pada w adapterze, PRZED numeracją.
"""

from __future__ import annotations

import httpx
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QWidget,
)

from datetime import date
from typing import Any

from PySide6.QtWidgets import QDialog

from eliczydlo.bledy import NieprawidloweDaneError, OssError, WynikNierozstrzygniety
from eliczydlo.core.config import Konfiguracja
from eliczydlo.faktury.model import PodgladZaliczki
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi import ZDANIE_WYSYLKA_NIEZNANA, PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.dialogi_faktury import ModalProguOssDialog, PotwierdzenieWysylkiDialog
from eliczydlo.gui.powloka import naglowek_ekranu
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.uklady import PoleWyboruZawijane, napis_zawijany, uklad_przewijany
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.gui.watek_zdalny import potwierdzone_w_dialogu
from eliczydlo.uslugi.faktury import (
    WynikCofnieciaWykonania,
    ZaliczkaZPrzychodem,
    tresc_wystawienia,
    zastrzezenie_po_wysylce,
)
from eliczydlo.uslugi.ksiegi_dokumenty import prowadzi_ksiegi_handlowe

_POL_PODGLAD = "faktury_zaliczkowe_podglad"
_POL_WYSTAW = "faktury_zaliczkowe_wystaw"
_POL_LISTA = "faktury_zaliczkowe_bez_przychodu"
_POL_WYKONANIE = "faktury_zaliczkowe_wykonanie"
_POL_LISTA_Z_PRZYCHODEM = "faktury_zaliczkowe_z_przychodem"
_POL_COFNIJ = "faktury_zaliczkowe_cofnij"
#: Odmiana rodzaju w tytule potwierdzenia, np. „Potwierdź wysyłkę faktury zaliczkowej do KSeF”.
_RODZAJ_DOKUMENTU = {"ZAL": "faktury zaliczkowej", "ROZ": "faktury rozliczeniowej"}
_ILOSC_Z_GORY = "1"
_JM_Z_GORY = "szt"
#: Identyfikatory, które ten ekran zleca. Sygnał `wynik_gotowy` idzie do wszystkich ekranów, więc cudzy wynik
#: nie wolno mu zdejmować z kolejki ani pokazywać jako swojego.
_POLECENIA_EKRANU = (_POL_PODGLAD, _POL_WYSTAW, _POL_LISTA, _POL_WYKONANIE, _POL_LISTA_Z_PRZYCHODEM, _POL_COFNIJ)


class EkranFakturyZaliczkowej(QWidget):
    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, stan: StanAplikacji, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._stan = stan
        self._kontekst = PowlokaEkranu(self, watek, cfg.firma_nip, self._podmiot_zmieniony)

        self._naglowek = naglowek_ekranu("Księgowość — Faktura zaliczkowa i rozliczeniowa")

        self._rodzaj = QComboBox()
        self._rodzaj.addItem("Faktura zaliczkowa (ZAL)", "ZAL")
        self._rodzaj.addItem("Faktura rozliczeniowa (ROZ)", "ROZ")
        self._nip = QLineEdit()
        self._nazwa = QLineEdit()
        self._adres_l1 = QLineEdit()
        self._adres_l2 = QLineEdit()
        self._sprzedawca_l1 = QLineEdit()
        self._sprzedawca_l2 = QLineEdit()
        self._miejsce = QLineEdit()
        self._data_wystawienia = QLineEdit()
        self._data_wystawienia.setPlaceholderText("RRRR-MM-DD")
        self._data_sprzedazy = QLineEdit()
        self._data_sprzedazy.setPlaceholderText("RRRR-MM-DD (ZAL: puste albo data otrzymania; ROZ: puste = data wystawienia)")
        self._pozycja_nazwa = QLineEdit()
        self._pozycja_ilosc = QLineEdit(_ILOSC_Z_GORY)
        self._pozycja_jm = QLineEdit(_JM_Z_GORY)
        self._pozycja_cena = QLineEdit()
        self._pozycja_stawka = QLineEdit()
        # Bez wartości z góry: stawka i tryb VAT decydują o JPK, więc program nie wybiera ich za użytkownika.
        self._tryb_vat = QComboBox()
        # Znaczniki JST i GV bez domyślnej wartości: pusty wybór odmawia przed numeracją (klienci.formularze_faktury).
        self._combo_jst = QComboBox()
        self._combo_jst.addItems(["", "tak", "nie"])
        self._pole_jst_nip = QLineEdit()
        self._pole_jst_nazwa = QLineEdit()
        self._combo_gv = QComboBox()
        self._combo_gv.addItems(["", "tak", "nie"])
        self._pole_gv_nip = QLineEdit()
        self._pole_gv_nazwa = QLineEdit()
        self._tryb_vat.addItems(["", "zwolniony_113", "vat"])
        self._kwota_zaplaty = QLineEdit()
        self._stawka_zaliczki = QLineEdit()
        self._forma_zaplaty = QComboBox()
        self._forma_zaplaty.addItems(["", "rachunek", "kasa", "mpp"])
        self._data_otrzymania = QLineEdit()
        self._data_otrzymania.setPlaceholderText("RRRR-MM-DD")
        self._zalacznik_15 = PoleWyboruZawijane("Towar albo usługa z załącznika nr 15")
        self._zalacznik_15.setToolTip("Powyżej 15 000 zł brutto taka faktura ma obowiązkową podzieloną płatność (P_18A).")
        self._usluga_budowlana = PoleWyboruZawijane("Usługa budowlana lub budowlano-montażowa")
        self._usluga_art19a_5pkt4 = PoleWyboruZawijane("Usługa z art. 19a ust. 5 pkt 4 (zaliczka jej nie przyjmuje)")
        self._usluga_art19a_ust3_4 = PoleWyboruZawijane("Usługa albo dostawa z art. 19a ust. 3 i 4 rozliczana okresami (tylko ROZ)")
        self._usluga_okresowa = PoleWyboruZawijane("Usługa rozliczana w okresach (art. 14 ust. 1e PIT): tylko ROZ, wymaga daty sprzedaży")
        # Okres usługi z art. 19a ust. 3 i 4 albo ust. 5 pkt 4 na ROZ wpisuje człowiek: program nie wyprowadza go z daty.
        self._okres_od = QLineEdit()
        self._okres_od.setPlaceholderText("RRRR-MM-DD, tylko ROZ z usługą z art. 19a ust. 3 i 4 albo ust. 5 pkt 4")
        self._okres_do = QLineEdit()
        self._okres_do.setPlaceholderText("RRRR-MM-DD, równy dacie sprzedaży")
        self._gtu = QLineEdit()
        self._gtu.setPlaceholderText("np. 12 albo 01,12 (puste: bez GTU)")
        self._tp = PoleWyboruZawijane("Podmiot powiązany (oznaczenie TP)")
        self._termin = QLineEdit()
        self._termin.setPlaceholderText("RRRR-MM-DD (ROZ; w spółce zawsze, przy art. 19a ust. 5 pkt 4 także w JDG)")
        self._zaliczki = QLineEdit()
        self._zaliczki.setPlaceholderText("numery ZAL po przecinku, np. ZAL/2026/1 (tylko ROZ)")

        formularz = QFormLayout()
        # Długa etykieta zawija się w swojej kolumnie, a nie rozpycha formularza; pole wyboru z długim napisem zawija się sam.
        formularz.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        formularz.addRow("Rodzaj", self._rodzaj)
        formularz.addRow("NIP nabywcy", self._nip)
        formularz.addRow("Nazwa nabywcy", self._nazwa)
        formularz.addRow("Adres nabywcy, linia 1", self._adres_l1)
        formularz.addRow("Adres nabywcy, linia 2", self._adres_l2)
        formularz.addRow("Adres sprzedawcy, linia 1", self._sprzedawca_l1)
        formularz.addRow("Adres sprzedawcy, linia 2", self._sprzedawca_l2)
        formularz.addRow("Miejsce wystawienia", self._miejsce)
        formularz.addRow("Data wystawienia", self._data_wystawienia)
        formularz.addRow("Data sprzedaży", self._data_sprzedazy)
        formularz.addRow("Nazwa usługi lub towaru", self._pozycja_nazwa)
        formularz.addRow("Ilość", self._pozycja_ilosc)
        formularz.addRow("Jednostka miary", self._pozycja_jm)
        formularz.addRow("Cena netto zamówienia", self._pozycja_cena)
        formularz.addRow("Stawka VAT", self._pozycja_stawka)
        formularz.addRow("Tryb VAT", self._tryb_vat)
        formularz.addRow("", self._zalacznik_15)
        formularz.addRow("", self._usluga_budowlana)
        formularz.addRow("", self._usluga_art19a_5pkt4)
        formularz.addRow("", self._usluga_art19a_ust3_4)
        formularz.addRow("", self._usluga_okresowa)
        formularz.addRow("Okres rozliczeniowy od:", self._okres_od)
        formularz.addRow("Okres rozliczeniowy do:", self._okres_do)
        formularz.addRow("Kody GTU", self._gtu)
        formularz.addRow("", self._tp)
        formularz.addRow("Jednostka podrzędna JST (JST)", self._combo_jst)
        formularz.addRow("NIP jednostki JST (przy tak)", self._pole_jst_nip)
        formularz.addRow("Nazwa jednostki JST (przy tak)", self._pole_jst_nazwa)
        formularz.addRow("Faktura dotyczy członka grupy VAT (GV)", self._combo_gv)
        formularz.addRow("NIP członka grupy VAT (przy tak)", self._pole_gv_nip)
        formularz.addRow("Nazwa członka grupy VAT (przy tak)", self._pole_gv_nazwa)
        formularz.addRow("Kwota otrzymanej zapłaty brutto (ZAL)", self._kwota_zaplaty)
        formularz.addRow("Stawka VAT zaliczki (ZAL)", self._stawka_zaliczki)
        formularz.addRow("Forma zapłaty zaliczki (ZAL w spółce)", self._forma_zaplaty)
        formularz.addRow("Data otrzymania zapłaty (wymagana dla ZAL)", self._data_otrzymania)
        formularz.addRow("Zaliczki do rozliczenia (ROZ)", self._zaliczki)
        formularz.addRow(napis_zawijany("Termin płatności (ROZ; przy art. 19a ust. 5 pkt 4 wymagany też w JDG)"), self._termin)

        self._przycisk_wystaw = QPushButton("Wystaw dokument")
        self._przycisk_wystaw.clicked.connect(self._wystaw)
        self._komunikat = QLabel("")
        self._komunikat.setWordWrap(True)

        uklad = uklad_przewijany(self)
        uklad.addWidget(self._naglowek)
        uklad.addLayout(formularz)
        uklad.addWidget(self._przycisk_wystaw)
        uklad.addWidget(self._komunikat)
        uklad.addWidget(self._sekcja_wykonania())
        uklad.addWidget(self._sekcja_cofniecia())
        uklad.addStretch(1)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        #: Argumenty zlecenia wystawienia, trzymane od podglądu do zgody w dialogu.
        self._zlecenie: dict[str, Any] | None = None
        #: Zgoda z art. 9a do tego zlecenia: ponowienie po modalu progu OSS niesie ją dalej, bo usługa sprawdza
        #: art. 9a przed progiem i bez zgody odmówiłaby każdego ponowienia.
        self._zgoda_9a = False
        router = self._watek.router_bledow
        router.zarejestruj(_POL_PODGLAD, self._blad)
        router.zarejestruj(_POL_WYSTAW, self._blad)
        router.zarejestruj(_POL_LISTA, self._blad)
        router.zarejestruj(_POL_WYKONANIE, self._blad)
        router.zarejestruj(_POL_LISTA_Z_PRZYCHODEM, self._blad)
        router.zarejestruj(_POL_COFNIJ, self._blad)

    def _sekcja_wykonania(self) -> QGroupBox:
        """Zaliczka na całość zamówienia nie ma faktury ROZ; przychód powstaje w dniu wykonania. Tylko KPiR."""
        self._ksiegi_handlowe = prowadzi_ksiegi_handlowe(self._cfg)
        # Zaliczki jednego zamówienia zaznacza się razem; wybór kilku trafia do usługi jedną krotką, jak w CLI.
        self._wykonanie_zaliczka = QListWidget()
        self._wykonanie_zaliczka.setSelectionMode(QAbstractItemView.SelectionMode.MultiSelection)
        self._wykonanie_zaliczka.setMaximumHeight(120)
        self._wykonanie_data = QLineEdit()
        self._wykonanie_data.setPlaceholderText("RRRR-MM-DD")
        self._przycisk_wykonanie = QPushButton("Zapisz przychód w KPiR")
        self._przycisk_wykonanie.clicked.connect(self._zapisz_wykonanie)
        self._komunikat_wykonania = QLabel("")
        self._komunikat_wykonania.setWordWrap(True)
        sekcja = QGroupBox("Zamówienie wykonane, zaliczka pokryła całość")
        pola = QFormLayout(sekcja)
        pola.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        pola.addRow(napis_zawijany("Faktury zaliczkowe (zaznacz jedną albo kilka tego samego zamówienia)"), self._wykonanie_zaliczka)
        pola.addRow("Dzień wykonania zamówienia", self._wykonanie_data)
        pola.addRow(self._przycisk_wykonanie)
        pola.addRow(self._komunikat_wykonania)
        sekcja.setVisible(not self._ksiegi_handlowe)
        return sekcja

    def _sekcja_cofniecia(self) -> QGroupBox:
        """Pomyłkowe wykonanie: storno przychodu w KPiR z powodem. Tylko KPiR, jak wykonanie."""
        self._z_przychodem: dict[int, ZaliczkaZPrzychodem] = {}
        self._cofniecie_zaliczka = QListWidget()
        self._cofniecie_zaliczka.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._cofniecie_zaliczka.setMaximumHeight(120)
        self._cofniecie_powod = QLineEdit()
        self._cofniecie_powod.setPlaceholderText("zapisuje się w dzienniku przy stornie")
        self._cofniecie_powod.textChanged.connect(self._powod_zmieniony)
        self._przycisk_cofnij = QPushButton("Cofnij wykonanie (storno w KPiR)")
        self._przycisk_cofnij.setEnabled(False)
        self._przycisk_cofnij.clicked.connect(self._cofnij)
        self._komunikat_cofniecia = QLabel("")
        self._komunikat_cofniecia.setWordWrap(True)
        sekcja = QGroupBox("Pomyłkowe wykonanie: cofnij przychód stornem")
        pola = QFormLayout(sekcja)
        pola.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        pola.addRow(napis_zawijany("Zaliczka z przychodem w KPiR (wybierz jedną)"), self._cofniecie_zaliczka)
        pola.addRow("Powód cofnięcia", self._cofniecie_powod)
        pola.addRow(self._przycisk_cofnij)
        pola.addRow(self._komunikat_cofniecia)
        sekcja.setVisible(not self._ksiegi_handlowe)
        return sekcja

    def _pokaz_z_przychodem(self, zaliczki) -> None:
        self._cofniecie_zaliczka.clear()
        self._z_przychodem = {}
        for zaliczka in zaliczki:
            self._z_przychodem[zaliczka.faktura_id] = zaliczka
            pozycja = QListWidgetItem(f"{zaliczka.numer}: {zaliczka.netto} zł netto, KPiR {zaliczka.miesiac}")
            pozycja.setData(Qt.ItemDataRole.UserRole, zaliczka.faktura_id)
            self._cofniecie_zaliczka.addItem(pozycja)

    def _powod_zmieniony(self, tekst: str) -> None:
        # Bez powodu przycisk jest wyłączony; zdanie o braku powodu wypowiada usługa, nie ekran.
        self._przycisk_cofnij.setEnabled(bool(tekst.strip()))

    def _cofnij(self) -> None:
        zaznaczone = self._cofniecie_zaliczka.selectedItems()
        if not zaznaczone:
            pokaz_blad_domenowy(
                self,
                NieprawidloweDaneError("Wybierz zaliczkę, której wykonanie cofasz.", kod="faktury.wykonanie_zaliczki"),
            )
            return
        powod = self._cofniecie_powod.text().strip()
        zaliczka = self._z_przychodem[int(zaznaczone[0].data(Qt.ItemDataRole.UserRole))]
        # Pytanie przed zapisem: kwota, dzień i miesiąc storna z listy; „Nie” nie zleca niczego.
        odpowiedz = QMessageBox.question(
            self,
            "Cofnąć wykonanie zaliczki?",
            f"Zaliczka {zaliczka.numer}: przychód {zaliczka.netto} zł netto zostanie stornowany w KPiR, "
            f"miesiąc {zaliczka.miesiac}, dzień {zaliczka.data_zdarzenia:%d.%m.%Y}. Wpis zostaje, storno idzie "
            f"ujemnym wierszem.\n\nPowód: {powod}.",
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._przycisk_cofnij.setEnabled(False)
        self._kontekst.wyslij(
            self._watek,
            _POL_COFNIJ,
            polecenia.cofnij_wykonanie_zaliczki,
            zaliczka_id=zaliczka.faktura_id,
            powod=powod,
            opis=f"Cofnięcie wykonania zaliczki {zaliczka.numer}.",
        )

    def showEvent(self, zdarzenie) -> None:  # noqa: N802, nazwa Qt
        super().showEvent(zdarzenie)
        self._odswiez_zaliczki()

    def _odswiez_zaliczki(self) -> None:
        if not self._ksiegi_handlowe:
            self._kontekst.wyslij(self._watek, _POL_LISTA, polecenia.lista_zaliczek_bez_przychodu)
            self._kontekst.wyslij(self._watek, _POL_LISTA_Z_PRZYCHODEM, polecenia.lista_zaliczek_z_przychodem)

    def _pokaz_zaliczki(self, zaliczki) -> None:
        self._wykonanie_zaliczka.clear()
        for zaliczka in zaliczki:
            pozycja = QListWidgetItem(zaliczka.numer)
            pozycja.setData(Qt.ItemDataRole.UserRole, zaliczka.faktura_id)
            self._wykonanie_zaliczka.addItem(pozycja)

    def _zapisz_wykonanie(self) -> None:
        zaznaczone = tuple(
            int(pozycja.data(Qt.ItemDataRole.UserRole))
            for pozycja in (self._wykonanie_zaliczka.item(i) for i in range(self._wykonanie_zaliczka.count()))
            if pozycja.isSelected()
        )
        if not zaznaczone:
            pokaz_blad_domenowy(
                self,
                NieprawidloweDaneError("Wybierz co najmniej jedną fakturę zaliczkową.", kod="faktury.wykonanie_zaliczki"),
            )
            return
        try:
            dzien = date.fromisoformat(self._wykonanie_data.text().strip())
        except ValueError:
            pokaz_blad_domenowy(
                self,
                NieprawidloweDaneError(
                    "Podaj dzień wykonania zamówienia w formacie RRRR-MM-DD.", kod="faktury.wykonanie_zaliczki"
                ),
            )
            return
        self._przycisk_wykonanie.setEnabled(False)
        self._kontekst.wyslij(
            self._watek,
            _POL_WYKONANIE,
            polecenia.zaksieguj_wykonanie_zaliczki,
            zaliczki_ids=zaznaczone,
            data_wykonania=dzien,
            opis="Przychód z zaliczki w dniu wykonania zamówienia.",
        )

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        self._komunikat.setText("")
        self._komunikat_wykonania.setText("")
        self._komunikat_cofniecia.setText("")

    def _wystaw(self) -> None:
        rodzaj = self._rodzaj.currentData()
        pozycje = [
            {
                "nazwa": self._pozycja_nazwa.text(),
                "ilosc": self._pozycja_ilosc.text(),
                "jm": self._pozycja_jm.text(),
                "cena_netto": self._pozycja_cena.text(),
                "stawka_vat": self._pozycja_stawka.text(),
                "zalacznik_15": self._zalacznik_15.isChecked(),
            }
        ]
        pola = {
            "data_wystawienia": self._data_wystawienia.text(),
            "data_sprzedazy": self._data_sprzedazy.text(),
            "miejsce_wystawienia": self._miejsce.text(),
            "sprzedawca_adres_l1": self._sprzedawca_l1.text(),
            "sprzedawca_adres_l2": self._sprzedawca_l2.text(),
            "nabywca_nazwa": self._nazwa.text(),
            "nabywca_adres_l1": self._adres_l1.text(),
            "nabywca_adres_l2": self._adres_l2.text(),
            "tryb_vat": self._tryb_vat.currentText(),
            "usluga_budowlana": self._usluga_budowlana.isChecked(),
            "usluga_art19a_5pkt4": self._usluga_art19a_5pkt4.isChecked(),
            "usluga_art19a_ust3_4": self._usluga_art19a_ust3_4.isChecked(),
            "usluga_okresowa": self._usluga_okresowa.isChecked(),
            "okres_od": self._okres_od.text().strip(),
            "okres_do": self._okres_do.text().strip(),
            "jst": self._combo_jst.currentText(),
            "jst_nip": self._pole_jst_nip.text(),
            "jst_nazwa": self._pole_jst_nazwa.text(),
            "gv": self._combo_gv.currentText(),
            "gv_nip": self._pole_gv_nip.text(),
            "gv_nazwa": self._pole_gv_nazwa.text(),
        }
        kwota_zaplaty = self._kwota_zaplaty.text() or None
        stawka = self._stawka_zaliczki.text() or None
        data_otrzymania = self._data_otrzymania.text() or None
        zaliczki = self._zaliczki.text()
        termin = self._termin.text().strip()
        nabywca_nip = self._nip.text()
        self._zlecenie = {
            "rodzaj": rodzaj,
            "rok": self._rok(),
            "nabywca_nip": nabywca_nip,
            "srodowisko": self._stan.ksef_srodowisko,
            "pola": pola,
            "pozycje": pozycje,
            "kwota_zaplaty": kwota_zaplaty,
            "stawka": stawka,
            "data_otrzymania": data_otrzymania,
            "zaliczki": zaliczki,
            "termin": termin,
            "gtu": self._gtu.text().strip(),
            "tp": self._tp.isChecked(),
            "forma_zaplaty": self._forma_zaplaty.currentText(),
        }
        # Najpierw kwoty z usługi, potem dialog. Zapis idzie dopiero po zgodzie (C136#1).
        self._przycisk_wystaw.setEnabled(False)
        self._kontekst.wyslij(
            self._watek,
            _POL_PODGLAD,
            polecenia.podsumuj_zaliczkowa_z_formularza,
            rodzaj=rodzaj,
            nabywca_nip=nabywca_nip,
            pola=pola,
            pozycje=pozycje,
            kwota_zaplaty=kwota_zaplaty,
            stawka=stawka,
            data_otrzymania=data_otrzymania,
            zaliczki=zaliczki,
            termin=termin,
            opis=f"Podgląd kwot {rodzaj}.",
        )

    def _rok(self) -> int:
        """Rok z daty wystawienia (ISO), a bez poprawnej daty rok bieżący, nie zero."""
        try:
            return date.fromisoformat(self._data_wystawienia.text()).year
        except ValueError:
            return date.today().year

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if id_polecenia not in _POLECENIA_EKRANU:
            return
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_PODGLAD:
            self._pokaz_potwierdzenie(wynik)
            return
        if id_polecenia == _POL_LISTA:
            self._pokaz_zaliczki(wynik)
            return
        if id_polecenia == _POL_LISTA_Z_PRZYCHODEM:
            self._pokaz_z_przychodem(wynik)
            return
        if id_polecenia == _POL_COFNIJ:
            self._przycisk_cofnij.setEnabled(True)
            # Wynik tego polecenia to zawsze `WynikCofnieciaWykonania` z usługi; zawężenie typu, nie rzutowanie.
            assert isinstance(wynik, WynikCofnieciaWykonania)
            self._komunikat_cofniecia.setText(
                f"Cofnięto wykonanie zaliczki {wynik.numer}: storno {wynik.netto} zł netto w KPiR, miesiąc {wynik.miesiac}."
            )
            self._cofniecie_powod.clear()
            self._odswiez_zaliczki()
            return
        if id_polecenia == _POL_WYKONANIE:
            self._przycisk_wykonanie.setEnabled(True)
            numery = ", ".join(zaliczka.numer for zaliczka in wynik.zaliczki)  # type: ignore[attr-defined]
            self._komunikat_wykonania.setText(f"Przychód z zaliczek {numery} zapisany w KPiR.")
            self._odswiez_zaliczki()
            return
        self._pokaz_wystawienie(wynik)
        # Wystawiona zaliczka jest już w bazie, więc lista zaliczek bez przychodu czyta się od nowa.
        self._odswiez_zaliczki()
        zastrzezenie = zastrzezenie_po_wysylce(wynik)
        if zastrzezenie is None:
            self._wyczysc_dane()
            self._przycisk_wystaw.setEnabled(True)
            return
        # Dokument jest już w KSeF: ponowne wysłanie dawałoby duplikat, więc przycisk zostaje wyłączony.
        self._przycisk_wystaw.setEnabled(False)
        self._komunikat.setText(
            self._komunikat.text() + "\nDokument jest w KSeF, ale zapis nie jest pełny. Nie wystawiaj go ponownie."
        )
        QMessageBox.warning(self, "Dokument w KSeF: zapis niedokończony", zastrzezenie)

    def _pokaz_wystawienie(self, wynik: Any) -> None:
        """Numer, status, numer KSeF i ostrzeżenia jak w kreatorze FV (`kreator_faktury._pokaz_sukces`)."""
        wystawienie = wynik.wystawienie
        self._komunikat.setText(tresc_wystawienia(wystawienie.numer, wystawienie.status, wystawienie.nr_ksef))
        ostrzezenia = [
            *wystawienie.ostrzezenia_bialej_listy,
            *wystawienie.ostrzezenia_vat_ue,
            *wystawienie.ostrzezenia_bezpieczenstwa,
            *wystawienie.ostrzezenia_limitu_vat,
            *wystawienie.ostrzezenia_terminu,
        ]
        # Faktura jest już w KSeF, a zapis UPO padł: okno mówi to samo co kreator i CLI.
        if wystawienie.ostrzezenie_pliku_upo is not None:
            ostrzezenia.append(f"Plik UPO nie zapisany (wystawienie zostaje): {wystawienie.ostrzezenie_pliku_upo}")
        # Termin zapisu w KPiR pilnuje tylko wynik z wpisem KPiR; bez wpisu pole jest puste (`uslugi.faktury`).
        ostrzezenie_zapisu = getattr(wynik, "ostrzezenie_zapisu", None)
        if ostrzezenie_zapisu:
            ostrzezenia.append(ostrzezenie_zapisu)
        if ostrzezenia:
            QMessageBox.warning(self, "Faktura wystawiona: ostrzeżenia", "\n\n".join(ostrzezenia))

    def _wyczysc_dane(self) -> None:
        """Po wystawieniu formularz jest pusty, więc kolejne kliknięcie nie wyśle tych samych danych jako nowej faktury."""
        self._zlecenie = None
        for pole in (
            self._nip,
            self._nazwa,
            self._adres_l1,
            self._adres_l2,
            self._sprzedawca_l1,
            self._sprzedawca_l2,
            self._miejsce,
            self._data_wystawienia,
            self._data_sprzedazy,
            self._okres_od,
            self._okres_do,
            self._pozycja_nazwa,
            self._pozycja_cena,
            self._pozycja_stawka,
            self._kwota_zaplaty,
            self._stawka_zaliczki,
            self._data_otrzymania,
            self._gtu,
            self._termin,
            self._zaliczki,
        ):
            pole.clear()
        self._pozycja_ilosc.setText(_ILOSC_Z_GORY)
        self._pozycja_jm.setText(_JM_Z_GORY)
        self._tryb_vat.setCurrentIndex(0)
        self._combo_jst.setCurrentIndex(0)
        self._pole_jst_nip.clear()
        self._pole_jst_nazwa.clear()
        self._combo_gv.setCurrentIndex(0)
        self._pole_gv_nip.clear()
        self._pole_gv_nazwa.clear()
        self._forma_zaplaty.setCurrentIndex(0)
        for pole_wyboru in (
            self._zalacznik_15,
            self._usluga_budowlana,
            self._usluga_art19a_5pkt4,
            self._usluga_art19a_ust3_4,
            self._usluga_okresowa,
            self._tp,
        ):
            pole_wyboru.setChecked(False)

    def _pokaz_potwierdzenie(self, wynik: object) -> None:
        """Okno z kwotami z usługi i środowiskiem. Anulowanie niczego nie zleca i oddaje przycisk."""
        zlecenie = self._zlecenie
        if zlecenie is None:
            self._przycisk_wystaw.setEnabled(True)
            return
        podglad: PodgladZaliczki = wynik  # type: ignore[assignment]
        dialog = PotwierdzenieWysylkiDialog(
            self._nazwa.text().strip(),
            zlecenie["nabywca_nip"],
            podglad,
            self._stan.ksef_srodowisko,
            parent=self,
            rodzaj=_RODZAJ_DOKUMENTU[zlecenie["rodzaj"]],
            # Ekran zaliczkowych nie ma wyboru trybu i wysyła online.
            tryb="online",
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            self._przycisk_wystaw.setEnabled(True)
            return
        potwierdzono_9a = False
        if podglad.ostrzezenie_9a:
            # Ostrzeżenie art. 9a z podglądu idzie przed zleceniem: bez zgody zlecenia nie ma.
            odpowiedz_9a = QMessageBox.question(
                self,
                "Art. 9a: kontrahent z listy pracodawców",
                f"{podglad.ostrzezenie_9a}\n\nWystawić fakturę mimo ostrzeżenia? "
                "Potwierdzasz art. 9a dopiero po ocenie zakresu usług.",
            )
            if odpowiedz_9a != QMessageBox.StandardButton.Yes:
                self._przycisk_wystaw.setEnabled(True)
                return
            potwierdzono_9a = True
        self._zgoda_9a = potwierdzono_9a
        self._wyslij_wystawienie()

    def _wyslij_wystawienie(self, *, potwierdzono_przesuniecie_progu_oss: bool = False) -> None:
        """Zleca wystawienie ZAL/ROZ tymi argumentami z formularza, które właściciel widział w potwierdzeniu. Ponowienie
        po modalu progu OSS idzie tym samym zleceniem z flagą: odmowa pada przed numerem, więc nic się nie dubluje."""
        zlecenie = self._zlecenie
        assert zlecenie is not None
        self._kontekst.wyslij(
            self._watek,
            _POL_WYSTAW,
            potwierdzone_w_dialogu(self._watek, polecenia.wystaw_zaliczke_z_formularza),
            **zlecenie,
            potwierdzono_9a=self._zgoda_9a,
            potwierdzono_przesuniecie_progu_oss=potwierdzono_przesuniecie_progu_oss,
            opis=f"Wystawienie {zlecenie['rodzaj']}.",
        )

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        # Przycisk wystawienia wraca tylko po błędzie podglądu albo samego wystawienia. Błąd innego polecenia tego
        # ekranu go nie włącza, bo wysyłka może już być w KSeF. Wynik nierozstrzygnięty zostawia przycisk wyłączony:
        # zapis mógł dojść do serwera, a ponowne wysłanie dałoby duplikat.
        if id_polecenia == _POL_WYSTAW and isinstance(wyjatek, OssError) and wyjatek.kod == "oss.prog_przesuniety":
            # Odmowa przed numerem: formularz zostaje, a potwierdzenie idzie tym samym zleceniem z flagą.
            self._przycisk_wystaw.setEnabled(True)
            modal = ModalProguOssDialog(str(wyjatek), parent=self)
            if modal.exec() == QDialog.DialogCode.Accepted:
                self._wyslij_wystawienie(potwierdzono_przesuniecie_progu_oss=True)
            return
        nierozstrzygniety = isinstance(wyjatek, WynikNierozstrzygniety)
        # Zerwane połączenie przy wystawieniu też nie mówi, czy serwer przyjął dokument: zdanie stałe, bez okna z surową treścią.
        zerwane = isinstance(wyjatek, httpx.TransportError)
        if id_polecenia == _POL_WYSTAW and (nierozstrzygniety or zerwane):
            self._przycisk_wystaw.setEnabled(False)
            self._komunikat.setText(
                ZDANIE_WYSYLKA_NIEZNANA
                if zerwane
                else "NIE WIADOMO, czy serwer wystawił dokument. Nie wystawiaj go ponownie, "
                "dopóki nie sprawdzisz w liście faktur sprzedaży, czy już istnieje."
            )
        elif id_polecenia in (_POL_PODGLAD, _POL_WYSTAW):
            self._przycisk_wystaw.setEnabled(True)
        if id_polecenia == _POL_COFNIJ:
            self._przycisk_cofnij.setEnabled(not nierozstrzygniety)
        if id_polecenia == _POL_WYKONANIE and nierozstrzygniety:
            self._przycisk_wykonanie.setEnabled(False)
        elif id_polecenia == _POL_WYKONANIE:
            self._przycisk_wykonanie.setEnabled(True)
        if id_polecenia == _POL_WYSTAW and zerwane:
            return
        pokaz_blad_domenowy(self, wyjatek)
