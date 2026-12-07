"""Dialog wezwania do zapłaty dla ekranu Faktury sprzedaży.

`WezwanieDoZaplatyDialog` przyjmuje GOTOWE wyliczenie
(`uslugi.wezwania.PropozycjaWezwania` — ekran liczy je adapterem
`przygotuj_wezwanie_do_zaplaty`, zanim dialog się otworzy) i zbiera
decyzje człowieka: czy doliczyć rekompensatę za koszty odzyskiwania
należności (art. 10 ustawy o przeciwdziałaniu nadmiernym opóźnieniom),
który kurs euro zatwierdza i czy potwierdza założenia wezwania (recenzja
07.12, R3: dłużnik jest przedsiębiorcą, nie jest podmiotem publicznym ani
leczniczym, wierzyciel spełnił świadczenie). Przycisk „Pobierz z NBP"
woła ten sam adapter co CLI i strona (`polecenia.pobierz_kurs_nbp`)
WYŁĄCZNIE na kliknięcie, dla waluty EUR i dnia podanego przez wyliczenie
(`dzien_pobrania_kursu`), i PODSTAWIA propozycję do pól kursu, tabeli i
dnia publikacji z odpowiedzi NBP. Wystawienie dokumentu następuje dopiero
po „Wystaw wezwanie"; program sam z siebie nie wpisuje pobranego kursu
nigdzie."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QDate
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.gui.dialogi import PowlokaEkranu
from eliczydlo.gui.pole_daty import PoleDatyBezWartosciPoczatkowej
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.klienci import polecenia
from eliczydlo.kursy.nbp import WynikKursu
from eliczydlo.uslugi.wezwania import PropozycjaWezwania


class WezwanieDoZaplatyDialog(QDialog):
    """Zbiera decyzje PRZED wywołaniem `polecenia.wystaw_wezwanie_do_zaplaty`
    (ta sama funkcja co `faktury wezwanie-wystaw` i strona; reguła 4).
    Rekompensata wymaga trzech pól kursu — przycisk zatwierdzenia odmawia
    pracy z pustym kursem albo tabelą, zamiast liczyć „po cichu" bez
    źródła. Wystawienie wymaga potwierdzenia założeń wezwania."""

    def __init__(
        self,
        cfg: Konfiguracja,
        watek: WatekBazy,
        propozycja: PropozycjaWezwania,
        parent: Any | None = None,
        *,
        client_testowy: object | None = None,
    ) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._propozycja = propozycja
        self._client = client_testowy
        self._id_kurs_nbp = "wezwanie_kurs_nbp"
        self._kontekst = PowlokaEkranu(self, watek, cfg.firma_nip)
        self.setWindowTitle(f"Wezwanie do zapłaty — {propozycja.numer}")

        uklad = QVBoxLayout(self)
        podsumowanie = QLabel(
            f"Faktura: {propozycja.numer} ({propozycja.nabywca_nazwa}, "
            f"NIP {propozycja.nabywca_nip})\n"
            f"Zaległość główna: {formatuj_kwote(propozycja.zaleglosc)} zł, "
            f"termin płatności {propozycja.termin_platnosci.isoformat()}, "
            f"naliczenie na {propozycja.na_dzien.isoformat()}\n"
            f"Odsetki ustawowe za opóźnienie w transakcjach handlowych: "
            f"{formatuj_kwote(propozycja.odsetki.suma)} zł "
            f"({propozycja.odsetki.dni} dni)\n"
            f"Rachunek do zapłaty: {propozycja.rachunek}"
        )
        podsumowanie.setWordWrap(True)
        uklad.addWidget(podsumowanie)
        for uwaga in propozycja.ostrzezenia:
            ostrzezenie = QLabel(f"Uwaga: {uwaga}")
            ostrzezenie.setWordWrap(True)
            uklad.addWidget(ostrzezenie)
        zalozenia = QLabel(
            "Założenia do potwierdzenia (program ich z faktury nie stwierdza):\n"
            + "\n".join(f"• {zalozenie}" for zalozenie in propozycja.zalozenia)
        )
        zalozenia.setWordWrap(True)
        uklad.addWidget(zalozenia)

        formularz = QFormLayout()
        self._zalozenia = QCheckBox("Potwierdzam założenia wezwania powyżej")
        self._rekompensata = QCheckBox(
            f"Dolicz rekompensatę: {int(propozycja.rekompensata_euro)} euro "
            f"({propozycja.rekompensata_prog})"
        )
        self._kurs = QLineEdit()
        self._kurs.setPlaceholderText("np. 4,3200")
        self._tabela = QLineEdit()
        self._tabela.setPlaceholderText("np. 041/A/NBP/2026")
        self._data_kursu = PoleDatyBezWartosciPoczatkowej()
        self._termin_dni = QLineEdit("7")
        self._przycisk_nbp = QPushButton("Pobierz z NBP")
        self._etykieta_nbp = QLabel("")
        self._etykieta_nbp.setWordWrap(True)
        self._etykieta_nbp.setObjectName("kurs_nbp_wynik")
        formularz.addRow(self._zalozenia)
        formularz.addRow(self._rekompensata)
        pasek_kurs = QHBoxLayout()
        pasek_kurs.addWidget(self._kurs)
        pasek_kurs.addWidget(self._przycisk_nbp)
        formularz.addRow("Kurs euro NBP (zatwierdzony):", pasek_kurs)
        formularz.addRow("Numer tabeli NBP:", self._tabela)
        formularz.addRow("Dzień publikacji tabeli:", self._data_kursu)
        formularz.addRow("Termin zapłaty z wezwania (dni):", self._termin_dni)
        formularz.addRow("", self._etykieta_nbp)
        uklad.addLayout(formularz)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.button(QDialogButtonBox.StandardButton.Ok).setText("Wystaw wezwanie")
        przyciski.accepted.connect(self._zatwierdz)
        przyciski.rejected.connect(self.reject)
        uklad.addWidget(przyciski)

        self._przycisk_nbp.clicked.connect(self._pobierz_kurs_nbp)
        self._przycisk_nbp.setToolTip(
            "Pobiera kurs średni EUR z tabeli A NBP, z ostatniego dnia roboczego "
            "miesiąca poprzedzającego wymagalność (art. 10 ust. 1a ustawy o "
            "przeciwdziałaniu nadmiernym opóźnieniom). Podstawia PROPOZYCJĘ do "
            "pól kursu, tabeli i dnia publikacji; do dokumentu trafia dopiero po "
            "„Wystaw wezwanie”."
        )
        # Odpowiedzi wątku przychodzą ROZGŁOSZENIOWO; własny id + `przyjmij`
        # odsiewają cudze (ten sam wzorzec co dialog zakupu zagranicznego).
        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        router.zarejestruj(self._id_kurs_nbp, self._blad)
        # Dialog o życiu krótszym niż aplikacja: bez wyrejestrowania ponowne
        # otwarcie rzuciłoby `ValueError` w `RouterBledow.zarejestruj`.
        self.finished.connect(self._wyrejestruj_bledy)

    def _pobierz_kurs_nbp(self) -> None:
        """Pobranie kursu WYŁĄCZNIE na kliknięcie: waluta EUR jest tu
        stała (rekompensata liczy się w euro), a dzień podaje wyliczenie.
        Wynik to podmiana pól kursu, tabeli i dnia publikacji — wystawienie
        i tak wymaga zatwierdzenia dialogu."""
        self._przycisk_nbp.setEnabled(False)
        self._etykieta_nbp.setText("Pobieranie z api.nbp.pl…")
        dzien = self._propozycja.dzien_pobrania_kursu
        self._kontekst.wyslij(
            self._watek,
            self._id_kurs_nbp,
            polecenia.pobierz_kurs_nbp,
            waluta="EUR",
            na_dzien=dzien,
            client=self._client,
            opis=(
                "Pobranie kursu euro NBP dla rekompensaty (art. 10 ust. 1a) "
                f"na dzień {dzien.isoformat()}"
            ),
        )

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if id_polecenia != self._id_kurs_nbp:
            return
        # Zapadka na zaległe odpowiedzi (patrz `kontekst_powloki.py`).
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._przycisk_nbp.setEnabled(True)
        assert isinstance(wynik, WynikKursu)
        if wynik.blad is None:
            # Podmiana pól to PROPOZYCJA od kliknięcia użytkownika: kurs
            # wchodzi do wezwania dopiero z zatwierdzonym dialogiem. Dzień
            # publikacji idzie z tej samej odpowiedzi, żeby nie wpisać go ręcznie.
            self._kurs.setText(wynik.kurs_do_wpisania or "")
            self._tabela.setText(wynik.tabela or "")
            if wynik.data_publikacji is not None:
                self._data_kursu.setDate(
                    QDate(
                        wynik.data_publikacji.year,
                        wynik.data_publikacji.month,
                        wynik.data_publikacji.day,
                    )
                )
        self._etykieta_nbp.setText(wynik.komunikat)

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        self._przycisk_nbp.setEnabled(True)
        self._etykieta_nbp.setText(
            f"NIE POBRANO kursu: {wyjatek} Nic nie zostało wpisane; spróbuj "
            "ponownie albo wpisz kurs, numer tabeli i dzień publikacji z tabeli A NBP ręcznie."
        )

    def _wyrejestruj_bledy(self) -> None:
        self._watek.router_bledow.wyrejestruj(self._id_kurs_nbp)

    def _zatwierdz(self) -> None:
        """Wystawienie bez potwierdzenia założeń jest odmową okna. Rekompensata
        bez kompletu trzech pól kursu jest odmową okna, nie cichym pominięciem
        rekompensaty: właściciel ZAZNACZYŁ checkbox — puste pola to raczej
        brak pobrania niż decyzja."""
        if not self._zalozenia.isChecked():
            self._etykieta_nbp.setText(
                "Wystawienie wezwania wymaga potwierdzenia założeń (zaznacz pole powyżej)."
            )
            return
        if self._rekompensata.isChecked():
            if not self._kurs.text().strip() or not self._tabela.text().strip():
                self._etykieta_nbp.setText(
                    "Rekompensata wymaga kursu i numeru tabeli NBP — pobierz "
                    "kurs z NBP albo wpisz obie wartości z tabeli A ręcznie."
                )
                return
            if self._data_kursu.wartosc() is None:
                self._etykieta_nbp.setText(
                    "Rekompensata wymaga dnia publikacji tabeli NBP, z której "
                    "pochodzi kurs."
                )
                return
        if not self._termin_dni.text().strip().isdigit() or int(
            self._termin_dni.text().strip()
        ) < 1:
            self._etykieta_nbp.setText(
                "Termin zapłaty z wezwania liczy się w pełnych dniach od "
                "wystawienia i nie może być mniejszy niż 1."
            )
            return
        self.accept()

    def wartosci(self) -> dict[str, Any]:
        """Pola dla `polecenia.wystaw_wezwanie_do_zaplaty`; kwoty idą jako
        napisy — parsuje je `core.kwoty` w warstwie usług."""
        dzien = self._data_kursu.wartosc()
        return {
            "na_dzien": self._propozycja.na_dzien,
            "z_rekompensata": self._rekompensata.isChecked(),
            "kurs_tekst": self._kurs.text().strip(),
            "tabela": self._tabela.text().strip(),
            "data_kursu_tekst": dzien.isoformat() if dzien else "",
            "termin_dni": int(self._termin_dni.text().strip()),
            "zalozenia_potwierdzone": self._zalozenia.isChecked(),
        }
