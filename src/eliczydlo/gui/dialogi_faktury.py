"""Okna dialogowe specyficzne dla faktur sprzedaży.

- `PotwierdzenieWysylkiDialog` — potwierdzenie PRZED wywołaniem
  wystawiającego (wysyłka do KSeF jest nieodwracalna). Karmiony
  WYŁĄCZNIE z `faktury.model.podsumuj_pozycje` — ten dialog
  sam niczego nie sumuje ani nie liczy P_18A (GUI jest
  cienkim klientem). Podklasa `dialogi.OknoPotwierdzenia` — to JEDYNE
  miejsce czerwonego przycisku w programie (`test_gui_komponenty
  .test_czerwony_przycisk_istnieje_tylko_w_oknie_potwierdzenia` pilnuje
  tego statycznie: rolę czerwonego przycisku wolno nadawać wyłącznie w
  `dialogi.py`), więc ten dialog dziedziczy czerwień zamiast ją
  powtarzać.

- `Modal9aDialog` — stop art. 9a ust. 3 ustawy o PIT. Sprostowanie do
  planu: to NIE jest blokada absolutna, tylko wymuszone,
  ŚWIADOME potwierdzenie — stąd checkbox, który musi zostać zaznaczony,
  zanim przycisk potwierdzający w ogóle da się kliknąć (nie samo "OK").
  Treść wyjątku (`str(wyjatek)`) jest już napisana pod odbiorcę w oknie
  przez `core.stop_9a.sprawdz` — ten dialog jej nie przerabia. Nie
  dziedziczy z `OknoPotwierdzenia` — `_przyciski` musi zostać
  `QDialogButtonBox` (kontrakt testu
  `test_modal_9a_wymaga_zaznaczenia_checkboxa_przed_potwierdzeniem`), a
  bramkowanie przycisku checkboxem nie ma odpowiednika w fundamencie.
  Zgodnie z makietami (`komunikat-11-stop-art-9a.png`,
  `okno-04-stop-art-9a.png`) i komentarzem w `styl.qss` przy roli
  `nieodwracalny` — czerwień stoi WYŁĄCZNIE pod operacją, której nie da
  się cofnąć, a to okno pyta o ŚWIADOME wystawienie, nie samo wysyła —
  przycisk potwierdzający jest więc `glowny` (niebieski), tak jak na obu
  makietach."""

from __future__ import annotations

from PySide6.QtWidgets import QCheckBox, QDialog, QDialogButtonBox, QLabel, QVBoxLayout, QWidget

from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.faktury.model import Sumy
from eliczydlo.gui.dialogi import OknoPotwierdzenia


class PotwierdzenieWysylkiDialog(OknoPotwierdzenia):
    def __init__(
        self,
        nabywca_nazwa: str,
        nabywca_nip: str,
        sumy: Sumy,
        srodowisko: str,
        parent: QWidget | None = None,
    ) -> None:
        skutki = (
            f"Kontrahent: {nabywca_nazwa} (NIP {nabywca_nip})\n"
            f"Kwota brutto: {formatuj_kwote(sumy.brutto)} zł\n"
            f"P_18A: {sumy.mpp_obowiazkowy_opis}\n"
            f"Środowisko: {srodowisko.upper()}\n"
            "Wysyłka do KSeF jest NIEODWRACALNA — faktury nie da się wycofać."
        )
        super().__init__(
            parent,
            "Potwierdź wysyłkę faktury do KSeF",
            skutki=skutki,
            napis_potwierdzenia="Wyślij fakturę do KSeF",
        )


class Modal9aDialog(QDialog):
    def __init__(self, tresc_wyjatku: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Art. 9a ust. 3 ustawy o PIT — ryzyko utraty podatku liniowego")

        uklad = QVBoxLayout(self)

        naglowek = QLabel("Ryzyko utraty prawa do podatku liniowego")
        naglowek.setProperty("rola", "tytul-modala")
        naglowek.setWordWrap(True)
        uklad.addWidget(naglowek)

        etykieta = QLabel(tresc_wyjatku)
        etykieta.setWordWrap(True)
        etykieta.setObjectName("modal_9a_tresc")
        etykieta.setProperty("blad", "true")
        uklad.addWidget(etykieta)

        self._checkbox = QCheckBox(
            "Potwierdzam świadomie, że zakres świadczonych usług NIE pokrywa się "
            "z czynnościami wykonywanymi w ramach stosunku pracy u tego kontrahenta."
        )
        self._checkbox.setObjectName("modal_9a_checkbox")
        uklad.addWidget(self._checkbox)

        self._przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok
        )
        self._przycisk_ok = self._przyciski.button(QDialogButtonBox.StandardButton.Ok)
        self._przycisk_ok.setText("Wystaw fakturę mimo to")
        # Rola czerwonego przycisku jest zastrzeżona dla
        # `dialogi.OknoPotwierdzenia` (patrz docstring modułu) — obie
        # makiety tego ekranu pokazują tu przycisk niebieski.
        self._przycisk_ok.setProperty("rola", "glowny")
        self._przyciski.button(QDialogButtonBox.StandardButton.Cancel).setText("Anuluj")
        # Sedno: NIE samo "OK" — przycisk potwierdzający jest
        # nieaktywny, dopóki checkbox nie zostanie świadomie zaznaczony.
        self._przycisk_ok.setEnabled(False)
        self._checkbox.toggled.connect(self._przycisk_ok.setEnabled)
        self._przyciski.accepted.connect(self.accept)
        self._przyciski.rejected.connect(self.reject)
        uklad.addWidget(self._przyciski)
